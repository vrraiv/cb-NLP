"""Machine translation of the Spanish segments into English, with a local model.

    uv run python -m cb_nlp.normalize.translate --dry-run    # counts only; loads no model
    uv run python -m cb_nlp.normalize.translate              # model must already be on disk
    uv run python -m cb_nlp.normalize.translate --allow-download   # may fetch the model

Banco de México statements and minutes exist only in Spanish before 2018-05. This step writes
``data/processed/segments_translated.parquet`` (one row per translated segment and model). It
reads ``segments.parquet`` and never writes to it or to ``documents.parquet``: the Spanish text
stays where it is, and a translation is always marked as one.

Unit of translation: the sentence, so that a translation keeps the ``segment_id`` and character
offsets of its source. A sentence longer than the model's limit is cut at clause boundaries
(``;`` then ``:`` then ``,`` then any space), the pieces are translated and rejoined, and
``n_pieces`` records it. Nothing is ever truncated silently: an input over the limit raises, and
an output that stops at the length cap instead of at the end-of-sentence token is retried in
smaller pieces and otherwise flagged in ``output_truncated``.

The run is resumable. A segment is skipped when a row exists for the same model name, model
revision and ``translator_version`` whose ``text_source`` and ``doc_sha256`` are unchanged. The
file is rewritten atomically after every ``checkpoint`` segments.

The model is loaded from the local Hugging Face cache only, unless ``--allow-download`` is given.

Later stages should read English text through :func:`english_text`.

Memory. On Windows the NVIDIA driver lets a process that fills the card carry on in "shared
GPU memory", which is system RAM: the run slows down and commits tens of gigabytes. The first
full run did this (28 GB committed, 9.7 GB shared, for a 2.5 GB model), because beam search over
the longest sentences leaves PyTorch's allocator holding many freed blocks of different sizes.
The translator therefore caps PyTorch at the dedicated memory that is free when it starts, less
``GPU_HEADROOM_GB``; at the cap PyTorch releases its cached blocks, and if that is not enough
the batch is halved and retried.

Dependencies: torch and transformers (MarianMT models also need sentencepiece), imported
only when a model is loaded. ``--num-beams`` and ``--max-tokens`` are not part of the resume
key: change them together with ``TRANSLATOR_VERSION``.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from cb_nlp.normalize import glossary
from cb_nlp.paths import PROCESSED

TRANSLATOR_VERSION = "1"  # bump when splitting, joining or generation settings change
SOURCE_LANGUAGE = "es"
# NLLB-200 distilled, 600M parameters (Meta). Licence CC-BY-NC-4.0: non-commercial use only.
DEFAULT_MODEL = "facebook/nllb-200-distilled-600M"
# Order in which english_text() picks a translation when several models have one. Hy-MT2
# (through Ollama, see translate_ollama) covers the canonical, labelable sentences only.
PREFERRED_MODELS = ("hf.co/tencent/Hy-MT2-7B-GGUF:Q4_K_M", DEFAULT_MODEL)
SUSPECT_VERSION = "1"  # bump when suspect() changes
SUSPECT_RATIO = 1.5  # English characters per Spanish character; the median is 0.9
DEFAULT_REVISION: str | None = "f8d333a098d19b4fd9a8b18f94170487ad3f821d"
# Language tags of multilingual models (NLLB); ignored by single-pair models such as MarianMT.
SOURCE_TAG, TARGET_TAG = "spa_Latn", "eng_Latn"
# Source pieces are kept well under the model's positions (512 for MarianMT, 1,024 for NLLB),
# which leaves the output room to be longer than the input without reaching the cap.
MAX_SOURCE_TOKENS = 256
MODEL_POSITIONS = 512
# Dedicated GPU memory left unused, so that nothing goes to shared (system) memory.
GPU_HEADROOM_GB = 1.0

SEGMENTS = PROCESSED / "segments.parquet"
TRANSLATED = PROCESSED / "segments_translated.parquet"

KEY = ["model_name", "model_revision", "translator_version"]
COLUMNS = [
    "segment_id", "doc_id", "doc_sha256", "char_start", "char_end", "source_language",
    "text_source", "text_en", *KEY, "n_pieces", "output_truncated",
]  # fmt: skip


class Translator(Protocol):
    """A deterministic Spanish-to-English translator."""

    name: str
    revision: str
    max_tokens: int  # longest input, in the model's own tokens, that ``translate`` accepts

    def count_tokens(self, text: str) -> int: ...

    def translate(self, texts: Sequence[str]) -> list[tuple[str, bool]]:
        """One ``(english, complete)`` per text; ``complete`` is False if the output was cut."""
        ...


class Seq2SeqTranslator:
    """A translation model from the local Hugging Face cache; beam search, no sampling.

    Works for multilingual models that take language tags (NLLB) and for single-pair models
    (MarianMT).
    """

    def __init__(
        self,
        name: str = DEFAULT_MODEL,
        revision: str | None = DEFAULT_REVISION,
        *,
        max_tokens: int = MAX_SOURCE_TOKENS,
        num_beams: int = 4,
        device: str | None = None,
        allow_download: bool = False,
    ) -> None:
        try:
            import torch
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        except ImportError as exc:
            raise SystemExit(
                f"{exc}\nThe translation model needs torch and transformers: "
                "uv sync --extra transformers."
            ) from exc
        source = {"revision": revision, "local_files_only": not allow_download}
        try:
            self._tokenizer = AutoTokenizer.from_pretrained(name, src_lang=SOURCE_TAG, **source)
            self._model = AutoModelForSeq2SeqLM.from_pretrained(name, **source)
        except OSError as exc:
            raise SystemExit(
                f"{exc}\n{name} is not in the local cache. Downloading it needs approval; "
                "then run once with --allow-download."
            ) from exc
        self._torch = torch
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        if str(device).startswith("cuda"):
            free, total = torch.cuda.mem_get_info()
            fraction = (free - GPU_HEADROOM_GB * 2**30) / total
            if fraction <= 0:
                raise SystemExit(
                    "less than GPU_HEADROOM_GB of GPU memory is free; use --device cpu"
                )
            torch.cuda.set_per_process_memory_fraction(fraction)
        self._model.to(device).eval()
        # Multilingual models are told the output language by a forced first token.
        target = self._tokenizer.convert_tokens_to_ids(TARGET_TAG)
        known = isinstance(target, int) and target != self._tokenizer.unk_token_id
        self._forced_bos = target if known else None
        self._device = device
        self._num_beams = num_beams
        config = self._model.config
        self._positions = int(getattr(config, "max_position_embeddings", MODEL_POSITIONS))
        self._eos, self._pad = config.eos_token_id, config.pad_token_id
        self.name = name
        # The commit actually loaded, so that a moved "main" starts a new set of rows.
        commit = getattr(config, "_commit_hash", None) or revision
        if not commit:
            raise SystemExit(
                f"cannot tell which commit of {name} was loaded; pass --revision <commit hash>"
            )
        self.revision = commit
        self.max_tokens = min(max_tokens, self._positions)

    def count_tokens(self, text: str) -> int:
        return len(self._tokenizer(text, truncation=False)["input_ids"])

    def translate(self, texts: Sequence[str]) -> list[tuple[str, bool]]:
        try:
            return self._translate(texts)
        except RuntimeError as exc:  # torch.OutOfMemoryError is a RuntimeError
            if "out of memory" not in str(exc).lower() or len(texts) < 2:
                raise
        # Over the memory cap: drop the cached blocks and try again in two halves.
        self._torch.cuda.empty_cache()
        half = len(texts) // 2
        return self.translate(texts[:half]) + self.translate(texts[half:])

    def _translate(self, texts: Sequence[str]) -> list[tuple[str, bool]]:
        batch = self._tokenizer(list(texts), return_tensors="pt", padding=True, truncation=False)
        width = batch["input_ids"].shape[1]
        if width > self._positions:
            raise ValueError(f"input of {width} tokens exceeds the model's {self._positions}")
        cap = min(self._positions, 2 * width + 16)
        with self._torch.inference_mode():
            out = self._model.generate(
                **batch.to(self._device),
                num_beams=self._num_beams,
                do_sample=False,
                max_new_tokens=cap,
                forced_bos_token_id=self._forced_bos,
            )
        # Cut if the end-of-sentence token is missing, or if the cap was reached (some
        # generation configs force that token at the cap, so its presence proves nothing).
        length = (out != self._pad).sum(dim=1)
        complete = ((out == self._eos).any(dim=1) & (length < cap)).tolist()
        english = self._tokenizer.batch_decode(out, skip_special_tokens=True)
        return [(t.strip(), bool(c)) for t, c in zip(english, complete, strict=True)]


# Where a long sentence may be cut, from the best place to the worst.
_BOUNDARIES = tuple(re.compile(p) for p in (r"(?<=;)\s+", r"(?<=:)\s+", r"(?<=,)\s+", r"\s+"))


def split_long(
    text: str, count_tokens: Callable[[str], int], max_tokens: int, _level: int = 0
) -> list[str]:
    """Cut ``text`` into pieces of at most ``max_tokens``, at the best boundary available.

    Neighbouring clauses are packed together up to the limit. All the words survive, in order;
    only the white space at a cut is dropped. Raises if a single word is over the limit.
    """
    text = text.strip()
    if count_tokens(text) <= max_tokens:
        return [text]
    if _level == len(_BOUNDARIES):
        raise ValueError(f"cannot split below {max_tokens} tokens: {text[:60]!r}")
    pieces: list[str] = []
    current = ""
    for part in _BOUNDARIES[_level].split(text):
        joined = f"{current} {part}" if current else part
        if count_tokens(joined) <= max_tokens:
            current = joined
            continue
        if current:
            pieces.append(current)
        current = part
        if count_tokens(part) > max_tokens:
            pieces.extend(split_long(part, count_tokens, max_tokens, _level + 1))
            current = ""
    if current:
        pieces.append(current)
    return pieces


def _translate_pieces(
    pieces: list[str], translator: Translator, batch_size: int
) -> list[tuple[str, bool, int]]:
    """``(english, complete, n_pieces)`` per piece, batched by length."""
    out: list[tuple[str, bool, int]] = [("", True, 1)] * len(pieces)
    order = sorted(range(len(pieces)), key=lambda k: len(pieces[k]))
    for a in range(0, len(order), batch_size):
        idx = order[a : a + batch_size]
        for k, (english, complete) in zip(
            idx, translator.translate([pieces[k] for k in idx]), strict=True
        ):
            out[k] = (english, complete, 1)
    for k, (_, complete, _) in enumerate(out):
        if complete:
            continue
        # The output was cut: try again in pieces of half the size.
        try:
            half = max(translator.count_tokens(pieces[k]) // 2, 1)
            smaller = split_long(pieces[k], translator.count_tokens, half)
        except ValueError:
            continue
        if len(smaller) > 1:
            again = translator.translate(smaller)
            out[k] = (" ".join(t for t, _ in again), all(c for _, c in again), len(smaller))
    return out


def translate_texts(
    texts: Sequence[str], translator: Translator, batch_size: int = 16
) -> list[tuple[str, int, bool]]:
    """``(english, n_pieces, output_truncated)`` for each text."""
    owner: list[int] = []
    pieces: list[str] = []
    for i, text in enumerate(texts):
        parts = split_long(text, translator.count_tokens, translator.max_tokens)
        owner.extend([i] * len(parts))
        pieces.extend(parts)
    english: list[list[str]] = [[] for _ in texts]
    n_pieces = [0] * len(texts)
    cut = [False] * len(texts)
    for i, (text, complete, n) in zip(
        owner, _translate_pieces(pieces, translator, batch_size), strict=True
    ):
        english[i].append(text)
        n_pieces[i] += n
        cut[i] |= not complete
    return [(" ".join(e), n, c) for e, n, c in zip(english, n_pieces, cut, strict=True)]


def select(
    segments: pd.DataFrame, *, labelable_only: bool = False, canonical_only: bool = True
) -> pd.DataFrame:
    """The Spanish prose segments to translate (a copy; ``segments`` is not changed)."""
    mask = (segments["language"] == SOURCE_LANGUAGE) & (segments["seg_type"] == "text")
    if canonical_only:
        mask &= segments["canonical"]
    if labelable_only:
        mask &= segments["labelable"]
    return segments[mask].copy()


def estimate_tokens(text: str) -> int:
    """Upper estimate without a tokenizer: 3 characters per token (Spanish runs at about 4)."""
    return math.ceil(len(text) / 3)


def summary(segments: pd.DataFrame) -> pd.DataFrame:
    """Counts for each choice of selection; token counts are estimates (no model is loaded)."""
    rows = []
    for canonical_only in (True, False):
        for labelable_only in (False, True):
            sel = select(segments, labelable_only=labelable_only, canonical_only=canonical_only)
            tokens = sel["text"].map(estimate_tokens)
            rows.append(
                {
                    "documents": "canonical" if canonical_only else "all",
                    "segments": "labelable" if labelable_only else "text",
                    "n_segments": len(sel),
                    "n_docs": sel["doc_id"].nunique(),
                    "n_chars": int(sel["text"].str.len().sum()),
                    "max_chars": int(sel["text"].str.len().max()) if len(sel) else 0,
                    f"est_over_{MAX_SOURCE_TOKENS}": int((tokens > MAX_SOURCE_TOKENS).sum()),
                    f"est_over_{MODEL_POSITIONS}": int((tokens > MODEL_POSITIONS).sum()),
                }
            )
    return pd.DataFrame(rows)


def read_translations(path: Path = TRANSLATED) -> pd.DataFrame:
    """The translations written so far; an empty table if there are none."""
    if Path(path).exists():
        return pd.read_parquet(path)
    dtypes = {"char_start": "int64", "char_end": "int64", "n_pieces": "int64",
              "output_truncated": "bool"}  # fmt: skip
    return pd.DataFrame({c: pd.Series(dtype=dtypes.get(c, "str")) for c in COLUMNS})


def _same_run(translations: pd.DataFrame, translator: Translator) -> pd.Series:
    return (
        (translations["model_name"] == translator.name)
        & (translations["model_revision"] == translator.revision)
        & (translations["translator_version"] == TRANSLATOR_VERSION)
    )


def pending(
    selected: pd.DataFrame, translations: pd.DataFrame, translator: Translator
) -> pd.DataFrame:
    """Selected segments without an up-to-date translation by this model and version."""
    have = translations[_same_run(translations, translator)]
    done = {
        s: (t, h)
        for s, t, h in zip(have["segment_id"], have["text_source"], have["doc_sha256"], strict=True)
    }
    todo = [
        done.get(s) != (t, h)
        for s, t, h in zip(
            selected["segment_id"], selected["text"], selected["doc_sha256"], strict=True
        )
    ]
    return selected[todo]


def _write(table: pd.DataFrame, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    table.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def translate_segments(
    selected: pd.DataFrame,
    translator: Translator,
    out_path: Path = TRANSLATED,
    *,
    batch_size: int = 16,
    checkpoint: int = 512,
    log: Callable[[str], None] = print,
) -> pd.DataFrame:
    """Translate what is still pending, add it to ``out_path``, and return the whole table.

    Rows of other models, revisions or versions are kept. A row of this model whose source text
    has changed since is replaced.
    """
    out_path = Path(out_path)
    table = read_translations(out_path)
    todo = pending(selected, table, translator)
    log(f"{len(selected):,} selected; {len(selected) - len(todo):,} done; {len(todo):,} to do")
    # Longest first: any failure on a long sentence shows up at once, and the rate only improves.
    todo = todo.iloc[todo["text"].str.len().argsort()[::-1]]
    started = time.monotonic()
    for a in range(0, len(todo), checkpoint):
        chunk = todo.iloc[a : a + checkpoint]
        results = translate_texts(chunk["text"].tolist(), translator, batch_size)
        new = pd.DataFrame(
            {
                "segment_id": chunk["segment_id"].to_numpy(),
                "doc_id": chunk["doc_id"].to_numpy(),
                "doc_sha256": chunk["doc_sha256"].to_numpy(),
                "char_start": chunk["char_start"].to_numpy(),
                "char_end": chunk["char_end"].to_numpy(),
                "source_language": chunk["language"].to_numpy(),
                "text_source": chunk["text"].to_numpy(),
                "text_en": [r[0] for r in results],
                "model_name": translator.name,
                "model_revision": translator.revision,
                "translator_version": TRANSLATOR_VERSION,
                "n_pieces": [r[1] for r in results],
                "output_truncated": [r[2] for r in results],
            }
        )[COLUMNS]
        table = pd.concat([table, new], ignore_index=True).drop_duplicates(
            subset=["segment_id", *KEY], keep="last", ignore_index=True
        )
        _write(table, out_path)
        n = a + len(chunk)
        log(f"  {n:,}/{len(todo):,}  {n / max(time.monotonic() - started, 1e-9):.1f} segments/s")
    mine = table[_same_run(table, translator)]
    log(
        f"{len(mine):,} rows for {translator.name}@{translator.revision}; split into pieces "
        f"(over {translator.max_tokens} tokens): {int((mine['n_pieces'] > 1).sum()):,}; "
        f"output cut at the length cap: {int(mine['output_truncated'].sum()):,}"
    )
    return table


_INVENTED = re.compile(
    r"Union industry|\bGOC\b|Commission (?:shall|considers|notes)|Member States?\b"
    r"|implementing acts?|delegated acts?|Official Journal|this (?:Regulation|Directive)\b"
    r"|anti-dumping|dumped imports|exporting producers?|Regulation \((?:EC|EU)",
    flags=re.IGNORECASE,
)
_INVENTED_BASIS = re.compile(
    r"Comisi[oó]n Europea|(?:Estados?|pa[ií]ses) miembros?|Uni[oó]n Europea|Diario Oficial|antidumping",
    flags=re.IGNORECASE,
)


def _loops(text: str) -> bool:
    words = text.lower().split()
    counts: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - 3):
        gram = tuple(words[i : i + 4])
        counts[gram] = counts.get(gram, 0) + 1
    return max(counts.values(), default=0) >= 4


def suspect(spanish: str, english: str, truncated: bool = False) -> str:
    """Why a translation should not be used, or ``""``. Bump ``SUSPECT_VERSION`` on a change.

    These are the failures seen in the two runs that no wording fix can repair: the output
    stopped at the length cap; it is more than 1.5 times as long as the Spanish (invented
    text); it has the vocabulary of EU legal acts, which the model falls back on, where the
    Spanish has none; or it repeats four words four times where the Spanish does not.
    """
    if truncated:
        return "cut at the length cap"
    if len(english) > SUSPECT_RATIO * len(spanish):
        return "much longer than the source"
    if _INVENTED.search(english) and not _INVENTED_BASIS.search(spanish):
        return "EU legal wording with no basis in the source"
    if _loops(english) and not _loops(spanish):
        return "repetition loop"
    return ""


def english_text(
    segments: pd.DataFrame,
    translations: pd.DataFrame | None = None,
    *,
    model_name: str | None = None,
    model_revision: str | None = None,
    translator_version: str | None = None,
    prefer: Sequence[str] = PREFERRED_MODELS,
    use_glossary: bool = True,
    skip_suspect: bool = True,
) -> pd.DataFrame:
    """English text for every row of ``segments``, in the same order.

    Columns: ``segment_id``, ``text_en``, ``translated``, ``text_en_raw``, ``model_name``,
    ``suspect``. English segments return their own text with ``translated`` False. Other
    segments return a translation with ``translated`` True and the model that made it, or a
    missing ``text_en`` with ``translated`` False when there is none (or when the segment's
    text has changed since it was translated); the Spanish is never returned.

    Several models may have translated a segment. The first model in ``prefer`` that has a
    usable translation of the segment wins, so a model that covers only part of the corpus
    falls back to the next one. A translation that :func:`suspect` rejects is not usable
    (unless ``skip_suspect`` is False); if every translation of a segment is rejected,
    ``text_en`` is missing and ``suspect`` gives the reason for the preferred one.

    A translation has Banco de México's terms applied (:mod:`cb_nlp.normalize.glossary`)
    unless ``use_glossary`` is False; ``text_en_raw`` is the model's output, missing for
    English segments.

    ``translations`` defaults to the file on disk. The keyword arguments narrow it to one
    model, revision or version. It is an error if a model has more than one revision or
    version left, or if more than one model is left that ``prefer`` does not rank.
    """
    if translations is None:
        translations = read_translations()
    wanted = {"model_name": model_name, "model_revision": model_revision,
              "translator_version": translator_version}  # fmt: skip
    for col, value in wanted.items():
        if value is not None:
            translations = translations[translations[col] == value]
    runs = translations[KEY].drop_duplicates()
    names = list(dict.fromkeys(runs["model_name"]))
    unranked = [n for n in names if n not in prefer]
    if runs["model_name"].duplicated().any() or len(unranked) > 1:
        raise ValueError(f"several translations to choose from:\n{runs.to_string(index=False)}")
    order = [n for n in prefer if n in names] + unranked

    is_en = (segments["language"] == "en").to_numpy()
    spanish = segments["text"].to_numpy(dtype=object)
    n = len(segments)
    text_en = segments["text"].where(is_en).to_numpy(dtype=object)
    raw = np.full(n, None, dtype=object)
    model = np.full(n, None, dtype=object)
    reasons = np.full(n, "", dtype=object)
    translated = np.zeros(n, dtype=bool)
    for name in order:
        cols = ["segment_id", "text_source", "text_en"]
        if "output_truncated" in translations.columns:
            cols.append("output_truncated")
        found = segments[["segment_id", "text"]].merge(
            translations.loc[translations["model_name"] == name, cols],
            on="segment_id",
            how="left",
            validate="m:1",
        )
        english = found["text_en"].to_numpy(dtype=object)
        cut = found.get("output_truncated", pd.Series(False, index=found.index))
        cut = cut.astype(object).fillna(False).to_numpy(dtype=bool)
        current = ~is_en & (found["text_source"] == found["text"]).to_numpy(
            dtype=bool, na_value=False
        )
        for i in (current & ~translated).nonzero()[0]:
            reason = suspect(spanish[i], english[i], cut[i]) if skip_suspect else ""
            if reason:
                reasons[i] = reasons[i] or reason
                continue
            raw[i] = english[i]
            text_en[i] = glossary.apply(spanish[i], english[i])[0] if use_glossary else english[i]
            translated[i], model[i], reasons[i] = True, name, ""
    return pd.DataFrame(
        {
            "segment_id": segments["segment_id"].to_numpy(),
            "text_en": pd.array(text_en, dtype="str"),
            "translated": translated,
            "text_en_raw": pd.array(raw, dtype="str"),
            "model_name": pd.array(model, dtype="str"),
            "suspect": pd.array(reasons, dtype="str"),
        }
    )


def main(argv: list[str] | None = None, translator: Translator | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print counts; load no model")
    parser.add_argument("--labelable-only", action="store_true", help="skip unlabelable prose")
    parser.add_argument(
        "--all-documents",
        action="store_true",
        help="also the Spanish documents that have an English version (not canonical)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--revision", default=DEFAULT_REVISION, help="commit hash to pin")
    parser.add_argument("--allow-download", action="store_true", help="may fetch the model")
    parser.add_argument("--max-tokens", type=int, default=MAX_SOURCE_TOKENS)
    parser.add_argument("--num-beams", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--device", default=None, help="cuda or cpu; default: cuda if present")
    parser.add_argument("--limit", type=int, help="translate at most this many (smoke test)")
    parser.add_argument("--segments", type=Path, default=SEGMENTS)
    parser.add_argument("--out", type=Path, default=TRANSLATED)
    args = parser.parse_args(argv)

    segments = pd.read_parquet(args.segments)
    selected = select(
        segments, labelable_only=args.labelable_only, canonical_only=not args.all_documents
    )
    if args.dry_run:
        print(f"{int((segments['language'] == SOURCE_LANGUAGE).sum()):,} Spanish segments in all")
        print(summary(segments).to_string(index=False))
        print("est_over_N: segments above N tokens at 3 characters per token (an upper estimate)")
        done = read_translations(args.out)
        done = done[done["segment_id"].isin(selected["segment_id"])]
        print(
            f"this selection: {len(selected):,} segments, "
            f"{int(selected['text'].str.len().sum()):,} characters; "
            f"already in {args.out.name}: {done['segment_id'].nunique():,}"
        )
        print(f"model: {args.model} (not loaded; nothing written)")
        return 0

    if translator is None:
        translator = Seq2SeqTranslator(
            args.model,
            args.revision,
            max_tokens=args.max_tokens,
            num_beams=args.num_beams,
            device=args.device,
            allow_download=args.allow_download,
        )
    if args.limit is not None:
        selected = pending(selected, read_translations(args.out), translator).head(args.limit)
    translate_segments(selected, translator, args.out, batch_size=args.batch_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
