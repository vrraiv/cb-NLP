"""Label sentences by the codebook with Claude (track B, step 6).

    uv run python -m cb_nlp.classify.llm_label --dry-run              # the prompt; no request
    uv run --extra llm python -m cb_nlp.classify.llm_label --hand-sample 10 --labels labels.json

Prompt. The system prompt is the labelling codebook itself (``docs/labelling_codebook.md``,
from "Unit" through "Choices made", and the clarifications), read when the prompt is built, so
the model and the person labelling read the same rules. It is identical for every sentence
and is cached. The user message gives one sentence with the sentences before and after it,
the bank (and so whose economy is "domestic"), the kind of document and its date.

Answer. The response must match a JSON schema whose fields take only the codebook's values,
so every answer is a valid label. :func:`violations` then lists the codebook's consistency
rules that an answer breaks (a risk with no ``risk_to``, a direction on a policy sentence).

Credentials. ``anthropic.Anthropic()`` with no arguments: ``ANTHROPIC_API_KEY`` or the profile
written by ``ant auth login``. A profile signed in under WSL is found from Windows by setting
``ANTHROPIC_CONFIG_DIR`` to its folder (for example ``//wsl.localhost/Ubuntu/home/<user>/.config/anthropic``).
No key is read or stored by this module.

Every request is billed to the Anthropic organisation of that credential; :func:`cost` prices
the token counts each response reports.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import pandas as pd

from cb_nlp.paths import ROOT

CODEBOOK = ROOT / "docs" / "labelling_codebook.md"
OUT_DIR = ROOT / "data" / "labels" / "llm"
MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 4000  # thinking counts toward it

FIELDS: dict[str, tuple[str, ...]] = {
    "subject": ("domestic", "global", "both", "none"),
    "topic": ("activity", "labour", "inflation", "financial", "policy", "other"),
    "direction": ("stronger", "weaker", "unchanged", "mixed", "none"),
    "risk": ("none", "upside", "downside", "balanced", "unspecified"),
    "risk_to": ("", "activity", "labour", "inflation", "financial", "other"),
}
SCHEMA = {
    "type": "object",
    "properties": {
        **{name: {"type": "string", "enum": list(values)} for name, values in FIELDS.items()},
        "unsure": {"type": "boolean"},
        "note": {"type": "string"},
    },
    "required": [*FIELDS, "unsure", "note"],
    "additionalProperties": False,
}
# US dollars per million tokens: input, output, cache read, 5-minute cache write (a 1-hour write
# costs twice the input price; it happens once or a few times per batch).
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
BANKS = {
    "fed": ("Federal Reserve", "the United States"),
    "ecb": ("European Central Bank", "the euro area and its member states"),
    "boe": ("Bank of England", "the United Kingdom"),
    "boj": ("Bank of Japan", "Japan"),
    "boc": ("Bank of Canada", "Canada"),
    "rba": ("Reserve Bank of Australia", "Australia"),
    "snb": ("Swiss National Bank", "Switzerland"),
    "norges": ("Norges Bank", "Norway"),
    "bok": ("Bank of Korea", "Korea"),
    "rbi": ("Reserve Bank of India", "India"),
    "banxico": ("Banco de México", "Mexico"),
}
_SECTIONS = ("Unit", "Fields", "Rules of precedence", "Worked examples", "Choices made",
             "Clarifications within 0.2")  # fmt: skip

INSTRUCTIONS = """\
You label sentences from central bank communications (policy statements, minutes, press \
conferences, speeches) by the codebook below. The codebook is the only authority: where your \
own reading of a sentence and the codebook differ, follow the codebook.

For each sentence you are given the bank, so you know whose economy is "domestic", the kind \
of document, its date, and the sentences immediately before and after. Label the sentence \
marked SENTENCE only, read in the context of its neighbours as the codebook's "Unit" section says.

Answer with the five labels, `unsure` (true when you would not defend the labels), and \
`note`: one short sentence when something about the sentence should be flagged (it is not \
prose, it is a journalist's question, the labels hinge on a rule you had to choose between), \
otherwise an empty string. `risk_to` is the empty string when `risk` is `none`.

The codebook follows.
"""


def codebook_text(path: Path = CODEBOOK) -> tuple[str, str]:
    """``(the codebook sections used in the prompt, its version)``."""
    text = path.read_text(encoding="utf-8")
    version = re.search(r"Version \*\*([\d.]+)\*\*", text)
    parts = re.split(r"(?m)^## ", text)
    keep = [p for p in parts[1:] if p.split("\n", 1)[0].strip() in _SECTIONS]
    missing = set(_SECTIONS) - {p.split("\n", 1)[0].strip() for p in keep}
    if missing:
        raise ValueError(f"codebook sections not found: {sorted(missing)}")
    return "".join("## " + p for p in keep).strip() + "\n", version.group(1) if version else "?"


def system_prompt(path: Path = CODEBOOK, ttl: str | None = None) -> tuple[list[dict], str, str]:
    """``(system blocks, codebook version, prompt hash)``. The codebook block is cached, for
    five minutes or for ``ttl`` ("1h": a batch runs for longer and is not reached in order)."""
    book, version = codebook_text(path)
    blocks = [
        {"type": "text", "text": INSTRUCTIONS},
        {
            "type": "text",
            "text": book,
            "cache_control": {"type": "ephemeral", **({"ttl": ttl} if ttl else {})},
        },
    ]
    digest = hashlib.sha256(
        (INSTRUCTIONS + book + json.dumps(SCHEMA, sort_keys=True)).encode()
    ).hexdigest()
    return blocks, version, digest[:12]


def user_message(row: dict) -> str:
    """One sentence in context. ``row`` needs bank, doc_subtype, release_date, text and,
    optionally, context_before, context_after, heading and translated."""
    name, economy = BANKS[row["bank"]]
    lines = [
        f"Bank: {name} (domestic means {economy})",
        f"Document: {str(row.get('doc_subtype', '')).replace('_', ' ')} ({str(row.get('doc_role', '')).replace('_', ' ')}), released {row.get('release_date', '')}",
    ]
    if row.get("translated"):
        lines.append("The text is an English machine translation of the Spanish original.")
    if row.get("heading"):
        lines.append(f"Section heading: {row['heading']}")
    lines.append(f"Sentence before: {row.get('context_before') or '(none)'}")
    lines.append(f"SENTENCE: {row['text']}")
    lines.append(f"Sentence after: {row.get('context_after') or '(none)'}")
    return "\n".join(lines)


def request_params(
    row: dict, system: list[dict], *, model: str = MODEL, effort: str = EFFORT
) -> dict:
    """Arguments for ``client.messages.create`` (and for one request of a batch)."""
    return {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": user_message(row)}],
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
    }


def violations(label: dict) -> list[str]:
    """The codebook's consistency rules that ``label`` breaks."""
    out = []
    if label["risk"] == "none" and label["risk_to"]:
        out.append("risk_to without a risk")
    if label["risk"] != "none" and not label["risk_to"]:
        out.append("risk without risk_to")
    if label["topic"] in ("policy", "other") and label["direction"] != "none":
        out.append("direction on a policy or other sentence")
    return out


def parse(message) -> dict:
    """The label in a response, with the response's bookkeeping."""
    usage = message.usage
    found = {
        "stop_reason": message.stop_reason,
        "request_id": getattr(message, "_request_id", None),
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
        "cache_write_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
    }
    if message.stop_reason != "end_turn":
        return {**found, "error": f"stopped: {message.stop_reason}"}
    text = next((b.text for b in message.content if b.type == "text"), "")
    label = json.loads(text)
    return {**found, **label, "violations": "; ".join(violations(label))}


def cost(rows: pd.DataFrame, model: str = MODEL, batch: bool = False) -> float:
    """US dollars for the token counts in ``rows`` (half price in a batch)."""
    p_in, p_out, p_read, p_write = PRICES[model]
    total = (rows["input_tokens"].sum() * p_in + rows["output_tokens"].sum() * p_out
             + rows["cache_read_tokens"].sum() * p_read + rows["cache_write_tokens"].sum() * p_write) / 1e6  # fmt: skip
    return total * (0.5 if batch else 1.0)


def hand_sample(labels_path: Path | None = None) -> pd.DataFrame:
    """The hand-sample sentences (all three files) with their English and, where given, the
    hand labels (a JSON list of ``{"item", "subject", "topic", ...}``)."""
    labels_dir = ROOT / "data" / "labels"
    frames = [pd.read_csv(labels_dir / f, dtype=str).fillna("") for f in
              ("hand_sample_v0.2.csv", "hand_sample_v0.2_speeches.csv", "hand_sample_v0.2_speeches_outlook.csv")]  # fmt: skip
    rows = pd.concat(frames, ignore_index=True)
    rows = rows.drop(columns=[c for c in (*FIELDS, "unsure", "comment") if c in rows.columns])
    rows["item"] = rows["item"].astype(int)
    rows["release_date"] = pd.to_datetime(rows["release_date"], format="mixed").dt.date.astype(str)
    tr = pd.read_csv(labels_dir / "hand_sample_v0.2_translations.csv", dtype=str)
    english = dict(zip(tr["item"].astype(int), tr["text_en"], strict=True))
    rows["translated"] = rows["item"].isin(english)
    rows["text"] = [english.get(i, t) for i, t in zip(rows["item"], rows["text"], strict=True)]
    if labels_path is not None:
        hand = pd.DataFrame(json.loads(Path(labels_path).read_text(encoding="utf-8")))
        hand = hand.rename(columns={c: f"hand_{c}" for c in hand.columns if c != "item"})
        rows = rows.merge(hand, on="item", how="left")
    return rows


def label_rows(
    rows: pd.DataFrame, *, model: str = MODEL, effort: str = EFFORT, client=None, log=print
) -> pd.DataFrame:
    """Label each row with one request (for small runs; a large run goes through a batch)."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    system, version, digest = system_prompt()
    out = []
    for row in rows.to_dict("records"):
        started = time.time()
        message = client.messages.create(**request_params(row, system, model=model, effort=effort))
        found = parse(message)
        out.append({"item": row.get("item"), "segment_id": row.get("segment_id"), **found,
                    "seconds": round(time.time() - started, 1)})  # fmt: skip
        log(
            f"  {row.get('item')}: "
            + (found.get("error") or " / ".join(str(found[f]) for f in FIELDS))
        )
    frame = pd.DataFrame(out)
    frame["model"], frame["effort"], frame["codebook_version"], frame["prompt"] = (
        model,
        effort,
        version,
        digest,
    )
    return frame


def agreement(rows: pd.DataFrame, labelled: pd.DataFrame) -> pd.DataFrame:
    """Share of items where the model's field equals the hand label, per field."""
    both = rows.merge(labelled, on="item")
    out = {}
    for field in FIELDS:
        hand = f"hand_{field}"
        if hand in both:
            keep = both[hand].fillna("").ne("") | (field == "risk_to")
            sub = both[keep & both["hand_subject"].fillna("").ne("")]
            out[field] = {
                "n": len(sub),
                "agree": float((sub[field].fillna("") == sub[hand].fillna("")).mean()),
            }
    return pd.DataFrame(out).T


# --------------------------------------------------------------------------------------------
# The labelling run: a sample of the corpus, labelled through the Message Batches API
# --------------------------------------------------------------------------------------------

SAMPLE_SEED = 20261207
# Words that mark a sentence as likely to state a risk; a second run is drawn from such sentences
# because risks are rare (about one sentence in eight).
RISK_TERMS = re.compile(
    r"(?i)\b(?:risks?|uncertain(?:ty|ties)?|could|might|scenarios?|upside|downside|vulnerab\w*"
    r"|tail|threats?|balance of risks|were to|should .{0,40} (?:prove|turn out)|in the event)\b"
)


def training_sample(segments: pd.DataFrame, n: int = 5000, seed: int = SAMPLE_SEED,
                    exclude: set[str] = frozenset()) -> pd.DataFrame:  # fmt: skip
    """``n`` labelable sentences of canonical statements and minutes, for training labels.

    Strata are bank x document role. A stratum gets a share of ``n`` proportional to the square
    root of its size, so that the Fed's minutes do not crowd out the Bank of Korea's statements
    and no stratum is left with a handful; ``weight`` is the number of sentences each sampled
    sentence stands for, for estimates over the whole corpus. Sentences in ``exclude`` (the
    hand sample) are never drawn.
    """
    pool = segments[segments["labelable"] & segments["canonical"] & segments["in_scope_v1"]]
    pool = pool[~pool["segment_id"].isin(exclude)]
    sizes = pool.groupby(["bank", "doc_role"]).size()
    share = (sizes.pow(0.5) / sizes.pow(0.5).sum() * n).round().astype(int).clip(upper=sizes)
    parts = []
    for (bank, role), k in share.items():
        stratum = pool[(pool["bank"] == bank) & (pool["doc_role"] == role)]
        drawn = stratum.sample(int(k), random_state=seed)
        parts.append(drawn.assign(weight=len(stratum) / int(k)))
    return pd.concat(parts, ignore_index=True)


def with_context(sample: pd.DataFrame, segments: pd.DataFrame) -> pd.DataFrame:
    """``sample`` with ``context_before``, ``context_after``, English ``text`` and ``translated``.

    The neighbours are the segments just before and after in the same document, in English
    where a translation exists (otherwise as written).
    """
    docs = segments[segments["doc_id"].isin(sample["doc_id"])].sort_values(
        ["doc_id", "para_idx", "sent_idx"]
    )
    docs = docs.reset_index(drop=True)
    from cb_nlp.normalize import translate

    english = translate.english_text(docs)
    text = english["text_en"].where(english["text_en"].notna(), docs["text"])
    docs = docs.assign(text_en=text.to_numpy(), translated=english["translated"].to_numpy())
    same_prev = docs["doc_id"].eq(docs["doc_id"].shift(1))
    same_next = docs["doc_id"].eq(docs["doc_id"].shift(-1))
    docs["context_before"] = docs["text_en"].shift(1).where(same_prev, "")
    docs["context_after"] = docs["text_en"].shift(-1).where(same_next, "")
    cols = ["segment_id", "text_en", "translated", "context_before", "context_after"]
    out = sample.drop(columns=[c for c in ("text", "translated") if c in sample]).merge(
        docs[cols], on="segment_id"
    )
    return out.rename(columns={"text_en": "text"})


def batch_requests(rows: pd.DataFrame, *, model: str = MODEL, effort: str = EFFORT) -> list[dict]:
    """One batch request per row; ``custom_id`` is the segment id."""
    system, _, _ = system_prompt(ttl="1h")
    return [{"custom_id": r["segment_id"], "params": request_params(r, system, model=model, effort=effort)}
            for r in rows.to_dict("records")]  # fmt: skip


def take(
    rows: pd.DataFrame, how: str, done: set[str] = frozenset(), seed: int = SAMPLE_SEED
) -> pd.DataFrame:
    """The part of the drawn sample to send: ``first:K`` (in sample order), ``random:K``, or
    ``rest`` (every row not yet labelled). Rows in ``done`` are never sent again."""
    pending = rows[~rows["segment_id"].isin(done)]
    kind, _, k = how.partition(":")
    if kind == "first":
        return pending.head(int(k))
    if kind == "random":
        return pending.sample(min(int(k), len(pending)), random_state=seed)
    if kind == "rest":
        return pending
    raise ValueError(f"unknown part {how!r}: first:K, random:K or rest")


def submit(
    rows: pd.DataFrame, folder: Path, *, model: str = MODEL, effort: str = EFFORT, client=None
) -> str:
    """Create one batch and write ``folder/batch.json`` and the rows it covers."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    _, version, digest = system_prompt()
    batch = client.messages.batches.create(
        requests=batch_requests(rows, model=model, effort=effort)
    )
    folder.mkdir(parents=True, exist_ok=True)
    rows.to_parquet(folder / "sample.parquet", index=False)
    meta = {"batch_id": batch.id, "model": model, "effort": effort, "codebook_version": version,
            "prompt": digest, "n": len(rows), "created": time.strftime("%Y-%m-%dT%H:%M:%S")}  # fmt: skip
    (folder / "batch.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return batch.id


def collect(folder: Path, client=None) -> pd.DataFrame | None:
    """The labels of a finished batch (``folder/labels.parquet``), or None while it is running."""
    if (folder / "labels.parquet").exists():
        return pd.read_parquet(folder / "labels.parquet")
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    meta = json.loads((folder / "batch.json").read_text(encoding="utf-8"))
    batch = client.messages.batches.retrieve(meta["batch_id"])
    if batch.processing_status != "ended":
        return None
    out = []
    for result in client.messages.batches.results(meta["batch_id"]):
        kind = result.result.type
        if kind == "succeeded":
            out.append({"segment_id": result.custom_id, **parse(result.result.message)})
        else:
            out.append({"segment_id": result.custom_id, "error": kind})
    frame = pd.DataFrame(out)
    for key in ("model", "effort", "codebook_version", "prompt"):
        frame[key] = meta[key]
    frame.to_parquet(folder / "labels.parquet", index=False)
    return frame


def model_labels(run: Path, model: str, client=None) -> tuple[pd.DataFrame, int]:
    """Every collected label of ``model`` in ``run`` (all its parts), and how many parts are
    still running. A part is a folder ``run/<model>/<part>/``."""
    frames, running = [], 0
    for folder in sorted((run / model).glob("*/")):
        if not (folder / "batch.json").exists():
            continue
        found = collect(folder, client)
        if found is None:
            running += 1
        else:
            frames.append(found.assign(part=folder.name))
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), running


def compare(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """Share of sentences labelled by both on which the two agree, per field and on all five."""
    ok = lambda f: f[f["error"].isna()] if "error" in f else f
    both = ok(a).merge(ok(b), on="segment_id", suffixes=("_a", "_b"))
    same = pd.DataFrame({f: both[f"{f}_a"].fillna("") == both[f"{f}_b"].fillna("") for f in FIELDS})
    out = same.mean().to_dict()
    out["all five"] = float(same.all(axis=1).mean())
    return pd.DataFrame({"agree": out, "n": len(both)})


def final_labels(run: Path, first: str, second: str, client=None) -> pd.DataFrame:
    """One label per sentence: ``second``'s answer where ``first`` was unsure and ``second``
    labelled the sentence, ``first``'s everywhere else. ``source`` says which; the five fields of
    each model are kept as ``<field>_<model>`` for audits."""
    a, _ = model_labels(run, first, client)
    b, _ = model_labels(run, second, client)
    ok = lambda f: f[f["error"].isna()] if "error" in f else f
    a, b = ok(a), ok(b)
    keep = [*FIELDS, "unsure", "note"]
    short = lambda m: m.replace("claude-", "").split("-")[0]
    both = a[["segment_id", *keep, "codebook_version", "prompt"]].merge(
        b[["segment_id", *keep]], on="segment_id", how="left", suffixes=("", "_b")
    )
    use_b = both["unsure"].astype(bool) & both["subject_b"].notna()
    out = pd.DataFrame({"segment_id": both["segment_id"]})
    for f in keep:
        out[f] = both[f].where(~use_b, both[f"{f}_b"])
    out["source"] = [second if x else first for x in use_b]
    for f in FIELDS:
        out[f"{f}_{short(first)}"] = both[f]
        out[f"{f}_{short(second)}"] = both[f"{f}_b"]
    out["codebook_version"], out["prompt"] = both["codebook_version"], both["prompt"]
    return out


def export(run: Path, labels: pd.DataFrame, path: Path) -> pd.DataFrame:
    """The final labels with the sentence, its keys and its weight, as a CSV for the repository."""
    sample = pd.read_parquet(run / "sample.parquet")
    cols = ["segment_id", "doc_sha256", "char_start", "char_end", "bank", "doc_subtype", "doc_role",
            "release_date", "translated", "weight", "text"]  # fmt: skip
    out = sample[[c for c in cols if c in sample]].merge(labels, on="segment_id", how="inner")
    out = out.sort_values(["bank", "doc_role", "segment_id"]).reset_index(drop=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the prompt; send nothing")
    parser.add_argument("--hand-sample", type=int, help="label this many hand-labelled items")
    parser.add_argument("--labels", type=Path, help="JSON list of hand labels to compare with")
    parser.add_argument("--model", default=MODEL, choices=sorted(PRICES))
    parser.add_argument("--effort", default=EFFORT, choices=("low", "medium", "high"))
    parser.add_argument("--draw", type=int, help="draw this many sentences into the run folder")
    parser.add_argument(
        "--risk-terms", action="store_true", help="draw only sentences with risk words"
    )
    parser.add_argument(
        "--submit",
        help="send part of the drawn sample: first:K, random:K, rest, unsure:MODEL[:K]",
    )
    parser.add_argument(
        "--part", default="main", help="name of the part (a folder under the model)"
    )
    parser.add_argument(
        "--collect", action="store_true", help="fetch the finished parts of --model"
    )
    parser.add_argument(
        "--compare", nargs=2, metavar="MODEL", help="agreement of two models in the run"
    )
    parser.add_argument(
        "--export",
        nargs=2,
        metavar="MODEL",
        help="final labels: the first model, the second where it was unsure",
    )
    parser.add_argument(
        "--csv", type=Path, default=ROOT / "data" / "labels" / "llm_labels_run1.csv"
    )
    parser.add_argument(
        "--run", type=Path, default=OUT_DIR / "run1", help="folder of the labelling run"
    )
    args = parser.parse_args(argv)

    system, version, digest = system_prompt()
    if args.draw:
        from cb_nlp.normalize import translate

        segments = pd.read_parquet(translate.SEGMENTS)
        held = set(hand_sample()["segment_id"])
        for other in OUT_DIR.glob("*/sample.parquet"):  # never draw a sentence twice
            if other.parent != args.run:
                held |= set(pd.read_parquet(other)["segment_id"])
        pool = segments
        if args.risk_terms:
            pool = segments[
                segments["text"].str.contains(RISK_TERMS) | (segments["language"] != "en")
            ]
        rows = with_context(training_sample(pool, args.draw, exclude=held), segments)
        if args.risk_terms:  # Spanish was kept above; keep the translations with the words
            rows = rows[rows["text"].str.contains(RISK_TERMS)].reset_index(drop=True)
        args.run.mkdir(parents=True, exist_ok=True)
        rows.to_parquet(args.run / "sample.parquet", index=False)
        n_docs = rows["doc_id"].nunique()
        print(f"{len(rows):,} sentences from {n_docs:,} documents -> {args.run / 'sample.parquet'}")
        print(rows.groupby(["bank", "doc_role"]).size().unstack(fill_value=0).to_string())
        return 0
    if args.submit:
        rows = pd.read_parquet(args.run / "sample.parquet")
        sent = set()
        for folder in (args.run / args.model).glob("*/"):
            if (folder / "sample.parquet").exists():
                sent |= set(pd.read_parquet(folder / "sample.parquet")["segment_id"])
        if args.submit.startswith("unsure:"):  # unsure:MODEL, or unsure:MODEL:K for a random K
            _, first, k = (args.submit + ":").split(":")[:3]
            other, _ = model_labels(args.run, first)
            unsure = set(other.loc[other["unsure"].fillna(False).astype(bool), "segment_id"])
            part = rows[rows["segment_id"].isin(unsure) & ~rows["segment_id"].isin(sent)]
            if k:
                part = part.sample(min(int(k), len(part)), random_state=SAMPLE_SEED)
        else:
            part = take(rows, args.submit, done=sent)
        if (args.run / args.model / args.part / "batch.json").exists():
            raise SystemExit(
                f"part {args.part} of {args.model} exists already; choose another --part"
            )
        batch_id = submit(
            part, args.run / args.model / args.part, model=args.model, effort=args.effort
        )
        print(f"batch {batch_id}: {len(part):,} sentences, {args.model}, part {args.part}")
        return 0
    if args.collect:
        found, running = model_labels(args.run, args.model)
        if found.empty:
            print(f"nothing collected yet; {running} part(s) running")
            return 0
        ok = found["error"].isna() if "error" in found else pd.Series(True, index=found.index)
        cached = found.loc[ok, "cache_read_tokens"].gt(0).mean()
        print(f"{args.model}: {int(ok.sum()):,} labelled, {int((~ok).sum()):,} failed, {running} part(s) running; "
              f"codebook read from cache in {cached:.0%} of requests; cost ${cost(found[ok], args.model, batch=True):.2f}")  # fmt: skip
        print("rule violations:", int(found.loc[ok, "violations"].fillna("").ne("").sum()))
        return 0
    if args.export:
        labels = final_labels(args.run, *args.export)
        out = export(args.run, labels, args.csv)
        print(f"{len(out):,} sentences -> {args.csv}")
        print(out["source"].value_counts().to_string())
        return 0
    if args.compare:
        a, _ = model_labels(args.run, args.compare[0])
        b, _ = model_labels(args.run, args.compare[1])
        print(compare(a, b).round(3).to_string())
        return 0
    rows = hand_sample(args.labels)
    if args.dry_run:
        chars = sum(len(b["text"]) for b in system)
        print(f"codebook {version}, prompt {digest}: system prompt {chars:,} characters "
              f"(about {chars // 4:,} tokens, cached after the first request)")  # fmt: skip
        print("--- first user message ---")
        print(user_message(rows.iloc[0].to_dict()))
        return 0
    if args.hand_sample:
        pool = rows[rows["hand_subject"].fillna("").ne("")] if "hand_subject" in rows else rows
        pool = pool.head(args.hand_sample)
        print(f"{len(pool)} sentences; {args.model}, effort {args.effort}; codebook {version}")
        found = label_rows(pool, model=args.model, effort=args.effort)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUT_DIR / f"hand_sample__{args.model}__{args.effort}__{digest}.parquet"
        found.to_parquet(path, index=False)
        print(f"wrote {path}; cost ${cost(found, args.model):.3f}")
        if "violations" in found:
            print("rule violations:", int(found["violations"].fillna("").ne("").sum()))
        if args.labels:
            print(agreement(found, pool).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
