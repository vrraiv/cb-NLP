"""Add BIS speeches to the hand-labelling sample.

    uv run python -m cb_nlp.normalize.sample_speeches            # any speech
    uv run python -m cb_nlp.normalize.sample_speeches --outlook  # outlook and policy speeches

Writes ``data/labels/hand_sample_v<codebook version>_speeches.csv`` with the same columns as
the main sample (``cb_nlp.normalize.sample``), numbered after it. With ``--outlook`` it writes
``..._speeches_outlook.csv`` instead: speeches whose title is about the economic outlook,
inflation or monetary policy, leaving out speeches already used by the first file. The main sample is not
redrawn. Speeches are not in ``segments.parquet``: only the drawn speeches are segmented here.

A speech belongs to a bank when the speaker's own title names it; the event host and other
institutions named later in the description do not count. Interviews (which include the
journalist's questions) and press-conference statements (already in the corpus) are left out,
as are duplicate texts and speeches with a suspect date. ``PER_BANK`` speeches are drawn per
bank, spread over the years, and one sentence from each.

``char_start`` and ``char_end`` are offsets into ``bis_speeches.text``, and ``doc_sha256`` is
the SHA-256 of that text. Older speeches are spaced out for justified print, so ``text`` and
the context columns are shown with runs of whitespace collapsed:
``" ".join(speech[char_start:char_end].split()) == text``.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import re

import numpy as np
import pandas as pd

from cb_nlp.normalize import sample
from cb_nlp.normalize.segments import seg_type
from cb_nlp.normalize.sentences import VERSION, paragraphs, sentences
from cb_nlp.paths import DATA, PROCESSED

SEED = 20261206
PER_BANK = 2
START = "2015-01-01"

BANKS = {
    "banxico": r"Bank of Mexico|Banco de M[eé]xico",
    "boc": r"Bank of Canada",
    "boe": r"Bank of England",
    "boj": r"Bank of Japan",
    "bok": r"Bank of Korea",
    "ecb": r"European Central Bank",
    "fed": r"Federal Reserve",
    "norges": r"Norges Bank|Central Bank of Norway",
    "rba": r"Reserve Bank of Australia",
    "rbi": r"Reserve Bank of India",
    "snb": r"Swiss National Bank",
}
# Where the speaker's title ends and the occasion begins.
_OCCASION = re.compile(r", (?:at|to|before|in|on|for|during|via|with|prepared|delivered|as)\b")
_EXCLUDE = re.compile(r"^Interview|press conference", re.IGNORECASE)
_STARS = re.compile(r"^\*(?:\s+\*){2}\s*$", re.MULTILINE)
# Titles of speeches about the economy or monetary policy, as opposed to regulation, payments,
# financial stability, history or ceremony.
_OUTLOOK = re.compile(
    r"outlook|monetary policy|inflation|price stability|interest rates?|policy rate"
    r"|econom(?:y|ic) (?:and|developments|situation|activity|prospects|conditions|update)"
    r"|(?:the|'s) economy|recent (?:economic )?developments|rate decision",
    re.IGNORECASE,
)
# A reference list entry: "Smith, J. (2015), ..." or a journal citation.
_REFERENCE = re.compile(
    r"\((?:19|20)\d{2}[a-z]?\)[,.:]|\bJournal of\b|Working Paper|\bpp\.\s?\d|\b\d+\s?:\s?\d+-\d+"
)
_REFERENCES_HEADING = re.compile(
    r"^[#* ]*(?:References|Bibliography|Literature|Sources|Endnotes|Footnotes)[* ]*$",
    re.IGNORECASE | re.MULTILINE,
)
_TAIL = "The views expressed in this speech are those of the speaker"
_LIST_OR_NOTE = re.compile(r"^(?:[-*•]|\[?\d{1,3}\]?[.)]?\s)")
_NOT_PROSE = re.compile(
    r"\]\(|https?://|^#|\||^(?:Charts?|Figures?|Tables?|Sources?|Notes?|Graph|Slide)\b[^.]{0,40}[:.]"
)


def speech_bank(description: str | None) -> str | None:
    """Bank code of the speaker's institution, or None if it is not one of the 11 banks."""
    if not isinstance(description, str) or _EXCLUDE.search(description):
        return None
    m = _OCCASION.search(description)
    title = description[: m.start()] if m else description
    hits = [bank for bank, pat in BANKS.items() if re.search(pat, title)]
    return hits[0] if len(hits) == 1 else None


def speech_body(text: str, description: str | None = "") -> tuple[int, int]:
    """Offsets of the speech itself, without the title block and the BIS page furniture."""
    start, end = 0, len(text)
    stars = _STARS.search(text, 0, 3000)
    head = text.find(description[:80]) if isinstance(description, str) and description else -1
    if stars:
        start = stars.end()
    elif head >= 0:
        nl = text.find("\n", head)
        start = nl if nl >= 0 else start
    tail = text.find(_TAIL, start)
    if tail >= 0:
        end = tail
    refs = _REFERENCES_HEADING.search(text, start, end)
    if refs and refs.start() > start + (end - start) // 2:  # a list at the back, not a section
        end = refs.start()
    return start, end


def _clean(s: str) -> str:
    return " ".join(s.split())


def speech_sentences(text: str, description: str = "") -> pd.DataFrame:
    """Prose sentences of one speech with offsets and neighbours; empty if none qualify."""
    a0, b0 = speech_body(text, description)
    rows = []
    for p, (a, b) in enumerate(paragraphs(text)):
        if a < a0 or b > b0:
            continue
        note = bool(_LIST_OR_NOTE.match(text[a:b]))
        spans = sentences(text, a, b)
        for s, (i, j) in enumerate(spans):
            seg = _clean(text[i:j])
            ok = (
                not note
                and seg_type(seg, whole_paragraph=len(spans) == 1) == "text"
                and not _NOT_PROSE.search(seg)
                and not _REFERENCE.search(seg)
                and seg.rstrip("\"'”’»)]")[-1:] in ".!?"
                and seg[:1].isupper()
                and sample.MIN_CHARS <= len(seg) <= sample.MAX_CHARS
            )
            rows.append({"para_idx": p, "sent_idx": s, "char_start": i, "char_end": j,
                         "text": seg, "ok": ok})  # fmt: skip
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["context_before"] = out["text"].shift(1, fill_value="")
    out["context_after"] = out["text"].shift(-1, fill_value="")
    return out[out["ok"]].drop(columns="ok")


def draw(
    speeches: pd.DataFrame,
    first_item: int = 1,
    per_bank: int = PER_BANK,
    seed: int = SEED,
    outlook: bool = False,
    exclude: frozenset[str] = frozenset(),
) -> pd.DataFrame:
    """``per_bank`` sentences per bank; ``outlook`` keeps only outlook and policy speeches."""
    rng = np.random.default_rng(seed)
    sp = speeches[(speeches["date"] >= START) & ~speeches["duplicate_text"]].copy()
    sp = sp[~sp["date_suspect"] & sp["speech_id"].notna()]  # no id: cannot be referenced
    sp["bank"] = sp["description"].map(speech_bank)
    sp = sp.dropna(subset=["bank"]).sort_values(["bank", "date", "speech_id"])
    sp = sp[~sp["speech_id"].isin(exclude)]
    if outlook:
        sp = sp[sp["title"].fillna("").str.contains(_OUTLOOK)]
    rows = []
    for bank, cell in sp.groupby("bank", sort=True):
        # One speech from each of ``per_bank`` equal stretches of the bank's speeches, in time.
        edges = np.linspace(0, len(cell), min(per_bank, len(cell)) + 1).astype(int)
        for a, b in itertools.pairwise(edges):
            for k in rng.permutation(np.arange(a, b)):  # next speech if one has no prose
                doc = cell.iloc[int(k)]
                sents = speech_sentences(doc["text"], doc["description"])
                if len(sents):
                    break
            else:
                continue
            pick = sents.iloc[int(rng.integers(len(sents)))]
            rows.append(
                {
                    "bank": bank,
                    "doc_subtype": "bis_speech",
                    "doc_role": "speech",
                    "language": "en",
                    "release_date": doc["date"].date().isoformat(),
                    "heading": doc["title"],
                    "context_before": pick["context_before"],
                    "text": pick["text"],
                    "context_after": pick["context_after"],
                    "note": "BIS speech, outlook or policy" if outlook else "BIS speech",
                    "segment_id": f"bis_{doc['speech_id']}_p{pick['para_idx']:04d}"
                    f"_s{pick['sent_idx']:03d}",
                    "doc_sha256": hashlib.sha256(doc["text"].encode("utf-8")).hexdigest(),
                    "char_start": int(pick["char_start"]),
                    "char_end": int(pick["char_end"]),
                }
            )
    out = pd.DataFrame(rows).sample(frac=1, random_state=seed).reset_index(drop=True)
    out.insert(0, "item", range(first_item, first_item + len(out)))
    for col in sample.LABELS:
        out[col] = ""
    out["segmenter_version"] = VERSION
    out["codebook_version"] = sample.CODEBOOK_VERSION
    return out[
        ["item", "bank", "doc_subtype", "doc_role", "language", "release_date", "heading",
         "context_before", "text", "context_after", *sample.LABELS, "note", "segment_id",
         "doc_sha256", "char_start", "char_end", "segmenter_version", "codebook_version"]
    ]  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--per-bank", type=int, default=PER_BANK, help="speeches per bank")
    ap.add_argument("--outlook", action="store_true", help="outlook and policy speeches only")
    args = ap.parse_args(argv)
    labels = DATA / "labels"
    stem = f"hand_sample_v{sample.CODEBOOK_VERSION}"
    earlier = [labels / f"{stem}.csv"] + ([labels / f"{stem}_speeches.csv"] if args.outlook else [])
    path = labels / (f"{stem}_speeches_outlook.csv" if args.outlook else f"{stem}_speeches.csv")
    if path.exists():
        raise SystemExit(f"{path} exists; it may hold labels. Move it before redrawing.")
    first, used = 1, set()
    for prev in earlier:
        if prev.exists():
            old = pd.read_csv(prev, usecols=["item", "segment_id"])
            first = max(first, int(old["item"].max()) + 1)
            used |= set(old["segment_id"].str.extract(r"^bis_(.+)_p\d+_s\d+$")[0].dropna())
    out = draw(
        pd.read_parquet(PROCESSED / "bis_speeches.parquet"),
        first,
        args.per_bank,
        seed=SEED + int(args.outlook),
        outlook=args.outlook,
        exclude=frozenset(used),
    )
    labels.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"{len(out)} sentences from {out['bank'].nunique()} banks -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
