"""Fine-tune the assessment classifier on the Claude labels (track B, step 8).

    uv run --extra transformers python -m cb_nlp.classify.assess --baseline      # no GPU
    uv run --extra transformers python -m cb_nlp.classify.assess --seed 1
    uv run --extra transformers python -m cb_nlp.classify.assess score       # the corpus

One encoder with five heads: the codebook's ``subject``, ``topic``, ``direction``, ``risk`` and
``risk_to``, trained on ``data/labels/llm_labels_run1.csv``. The input is what the labelling
model saw: the bank (and so whose economy is domestic), the sentence before, the sentence, and
the sentence after.

Splits. 70/15/15 by document, within each bank, so that a document's sentences (and the
neighbours they are read with) never sit on both sides of a split. Three seeds.

What the scores mean. The test labels are Claude's, so the scores measure how well the
classifier reproduces the Claude labels, not how often it is right; that is measured on the
hand labels made without seeing a model's answer.

Rare classes. The cross-entropy of each head weights a class by the inverse square root of its
frequency in the training split, so that ``risk`` (88% ``none``) does not collapse to ``none``.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

from cb_nlp.classify import encoder, llm_label, wcb
from cb_nlp.paths import ROOT

LABELS = ROOT / "data" / "labels" / "llm_labels_run1.csv"
RUNS = ROOT / "models" / "assess"
TASKS: dict[str, tuple[str, ...]] = dict(llm_label.FIELDS)
SEEDS = (1, 2, 3)
CONTEXT_CHARS = 400  # of each neighbour; the sentence itself is never cut
_SPACE = re.compile(r"\s+")


def clean(text: str) -> str:
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", str(text or ""))).strip()


def model_text(bank: str, before: str, sentence: str, after: str) -> str:
    """The classifier's input: the bank, then the sentence between its neighbours."""
    name, economy = llm_label.BANKS[bank]
    before, after = clean(before), clean(after)
    if len(before) > CONTEXT_CHARS:
        before = "..." + before[-CONTEXT_CHARS:]
    if len(after) > CONTEXT_CHARS:
        after = after[:CONTEXT_CHARS] + "..."
    return f"{name} (domestic: {economy}). Before: {before} || Sentence: {clean(sentence)} || After: {after}"


def load(labels: Path = LABELS, segments: pd.DataFrame | None = None) -> pd.DataFrame:
    """The labelled sentences with their context, ``text`` (model input) and ``y_<task>``."""
    rows = pd.read_csv(labels, dtype=str, keep_default_na=False)
    rows["doc_id"] = rows["segment_id"].str.rsplit("_", n=2).str[0]
    if segments is None:
        from cb_nlp.normalize import translate

        segments = pd.read_parquet(translate.SEGMENTS)
    context = llm_label.with_context(rows[["segment_id", "doc_id"]], segments)
    rows = rows.drop(columns=["text"]).merge(
        context[["segment_id", "text", "context_before", "context_after"]], on="segment_id"
    )
    rows["sentence"] = rows["text"]
    rows["text"] = [
        model_text(b, x, s, y)
        for b, x, s, y in zip(
            rows["bank"],
            rows["context_before"],
            rows["sentence"],
            rows["context_after"],
            strict=True,
        )
    ]
    for task, classes in TASKS.items():
        index = {c: i for i, c in enumerate(classes)}
        rows[f"y_{task}"] = rows[task].map(index).astype("int64")
    return rows


def split(rows: pd.DataFrame, seed: int) -> dict[str, pd.DataFrame]:
    """70/15/15 by document within each bank."""
    rng = np.random.default_rng(seed)
    part = {}
    for _bank, docs in rows.groupby("bank")["doc_id"]:
        ids = np.array(
            docs.unique(), dtype=object
        )  # a numpy copy: shuffling an Arrow array is not safe
        rng.shuffle(ids)
        n = len(ids)
        cut1, cut2 = round(0.70 * n), round(0.85 * n)
        part.update(
            {d: "train" for d in ids[:cut1]}
            | {d: "val" for d in ids[cut1:cut2]}
            | {d: "test" for d in ids[cut2:]}
        )
    names = rows["doc_id"].map(part)
    return {name: rows[names == name].reset_index(drop=True) for name in ("train", "val", "test")}


def class_weights(train: pd.DataFrame) -> dict[str, list[float]]:
    """Per task, weight ``(n / (k * count_c)) ** 0.5`` for each class ``c`` (1 for an absent one)."""
    out = {}
    for task, classes in TASKS.items():
        counts = np.bincount(train[f"y_{task}"], minlength=len(classes)).astype(float)
        k, n = (counts > 0).sum(), counts.sum()
        out[task] = [float((n / (k * c)) ** 0.5) if c else 1.0 for c in counts]
    return out


def baselines(parts: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Macro-F1 on the test split of: the most common class; word and character n-grams with
    logistic regression (one model per task); the word-list rules (subject and topic only)."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline, make_union

    train, test = parts["train"], parts["test"]
    out = {}
    out["most common class"] = wcb.scores(
        test, {t: [int(train[f"y_{t}"].mode()[0])] * len(test) for t in TASKS}, TASKS
    )
    grams = {}
    for task in TASKS:
        features = make_union(
            TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
            TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True),
        )
        fit = make_pipeline(
            features, LogisticRegression(C=10.0, max_iter=3000, class_weight="balanced")
        )
        if train[f"y_{task}"].nunique() > 1:
            grams[task] = fit.fit(train["text"], train[f"y_{task}"]).predict(test["text"]).tolist()
    out["n-grams"] = wcb.scores(test, grams, TASKS)
    rules_path = ROOT / "data" / "processed" / "segment_rules.parquet"
    if rules_path.exists():
        found = test[["segment_id"]].merge(pd.read_parquet(rules_path), on="segment_id", how="left")
        pred = {
            t: found[t].map({c: i for i, c in enumerate(TASKS[t])}).fillna(-1).astype(int).tolist()
            for t in ("subject", "topic")
        }
        out["word-list rules"] = wcb.scores(test, pred, {t: TASKS[t] for t in pred})
    return pd.DataFrame(out).T


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default="FacebookAI/roberta-base")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--lr", type=float, default=3e-5)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--baseline", action="store_true", help="only the baselines (no GPU)")
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--out", type=Path, default=RUNS)
    args = parser.parse_args(argv)

    rows = load()
    parts = split(rows, args.seed)
    print(
        {k: len(v) for k, v in parts.items()},
        "sentences;",
        {k: v["doc_id"].nunique() for k, v in parts.items()},
        "documents",
    )
    if args.baseline:
        table = baselines(parts)
        print(table[list(TASKS)].round(3).to_string())
        print(table.drop(columns=list(TASKS)).round(3).T.to_string())
        return 0

    import torch

    tokenizer, base = encoder.build(args.model)
    from cb_nlp.classify.encoder import multi_head

    model = multi_head(base.encoder, base.encoder.config.hidden_size, torch, TASKS)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        torch.cuda.set_per_process_memory_fraction((free - encoder.GPU_HEADROOM_GB * 2**30) / total)
    model.to(device)
    max_tokens = encoder.token_limit(tokenizer, parts["train"]["text"].tolist(), cap=320)
    print(f"{args.model} on {device}; token limit {max_tokens}")
    fitted = encoder.train(
        model, tokenizer, parts["train"], parts["val"], epochs=args.epochs, lr=args.lr,
        batch_size=args.batch_size, max_tokens=max_tokens, seed=args.seed, tasks=TASKS,
        class_weights=class_weights(parts["train"]),
    )  # fmt: skip
    logits = {
        n: encoder.predict(model, tokenizer, parts[n]["text"].tolist(), max_tokens=max_tokens)
        for n in ("val", "test")
    }
    test = parts["test"]
    found = wcb.scores(
        test, {t: v.argmax(axis=1).tolist() for t, v in logits["test"].items()}, TASKS
    )
    temperature, ece_raw, ece_cal = {}, {}, {}
    for task in TASKS:
        t = encoder.fit_temperature(logits["val"][task], parts["val"][f"y_{task}"].to_numpy())
        y = test[f"y_{task}"].to_numpy()
        temperature[task] = round(t, 3)
        ece_raw[task] = round(encoder.ece(encoder.softmax(logits["test"][task]), y), 4)
        ece_cal[task] = round(encoder.ece(encoder.softmax(logits["test"][task], t), y), 4)
    pred = test[["segment_id", "bank", "doc_role", *TASKS]].copy()
    for task, classes in TASKS.items():
        probs = encoder.softmax(logits["test"][task], temperature[task])
        pred[f"pred_{task}"] = [classes[i] for i in probs.argmax(axis=1)]
        pred[f"p_{task}"] = probs.max(axis=1)
    metrics = {"model": args.model, "seed": args.seed, "epochs": args.epochs, "lr": args.lr, "max_tokens": max_tokens,
               "n": {k: len(v) for k, v in parts.items()}, **fitted, "test": found,
               "temperature": temperature, "ece_test_raw": ece_raw, "ece_test_calibrated": ece_cal}  # fmt: skip
    run = args.out / f"{args.model.split('/')[-1]}__seed{args.seed}"
    run.mkdir(parents=True, exist_ok=True)
    (run / "metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    pred.to_parquet(run / "predictions.parquet", index=False)
    if not args.no_save:
        torch.save({"state": model.state_dict(), "model": args.model, "max_tokens": max_tokens, "tasks": TASKS,
                    "temperature": temperature}, run / "model.pt")  # fmt: skip
    print("test macro-F1:", {t: round(found[t], 3) for t in TASKS})
    print("per class:", {k: round(v, 3) for k, v in found.items() if "/" in k})
    print(
        "calibration:", {"temperature": temperature, "ece_raw": ece_raw, "ece_calibrated": ece_cal}
    )
    return 0


SCORES = ROOT / "data" / "processed" / "segment_assess.parquet"


def corpus_rows(segments: pd.DataFrame) -> pd.DataFrame:
    """Every labelable segment with English text, its neighbours and the model input."""
    rows = segments[segments["labelable"]][
        ["segment_id", "doc_id", "bank", "language"]
    ].reset_index(drop=True)
    context = llm_label.with_context(rows[["segment_id", "doc_id"]], segments)
    rows = rows.merge(
        context[["segment_id", "text", "translated", "context_before", "context_after"]],
        on="segment_id",
    )
    # A Spanish sentence with no usable translation is not scored (the model reads English only).
    rows = rows[
        rows["text"].notna() & (rows["translated"] | (rows["language"] == "en"))
    ].reset_index(drop=True)
    rows["model_input"] = [
        model_text(b, x, s, y)
        for b, x, s, y in zip(
            rows["bank"], rows["context_before"], rows["text"], rows["context_after"], strict=True
        )
    ]
    return rows


def score_corpus(dirs: list[Path], rows: pd.DataFrame, log=print) -> pd.DataFrame:
    """Calibrated probabilities averaged over the models in ``dirs``; one row per segment with
    the most probable class of each field and its probability."""
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        torch.cuda.set_per_process_memory_fraction((free - encoder.GPU_HEADROOM_GB * 2**30) / total)
    texts = rows["model_input"].tolist()
    summed = None
    for d in dirs:
        saved = torch.load(d / "model.pt", map_location="cpu", weights_only=False)
        tokenizer, base = encoder.build(saved["model"])
        model = encoder.multi_head(
            base.encoder, base.encoder.config.hidden_size, torch, saved["tasks"]
        )
        model.load_state_dict(saved["state"])
        model.to(device)
        logits = encoder.predict(
            model, tokenizer, texts, max_tokens=saved["max_tokens"], batch_size=128
        )
        probs = {t: encoder.softmax(v, saved["temperature"][t]) for t, v in logits.items()}
        summed = probs if summed is None else {t: summed[t] + probs[t] for t in probs}
        log(f"  {d.name} done")
        del model
        if device == "cuda":
            torch.cuda.empty_cache()
    out = rows[["segment_id", "translated"]].copy()
    for task, classes in TASKS.items():
        p = summed[task] / len(dirs)
        for i, c in enumerate(classes):
            out[f"p_{task}_{c or 'empty'}"] = p[:, i].astype("float32")
        out[task] = [classes[i] for i in p.argmax(axis=1)]
    out["direction_score"] = (out["p_direction_stronger"] - out["p_direction_weaker"]).astype(
        "float32"
    )
    return out


def score_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score every labelable sentence with the assessment classifier."
    )
    parser.add_argument("--model", default="FacebookAI/roberta-base")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args(argv)
    from cb_nlp.normalize import translate

    dirs = [RUNS / f"{args.model.split('/')[-1]}__seed{s}" for s in SEEDS]
    rows = corpus_rows(pd.read_parquet(translate.SEGMENTS))
    if args.limit:
        rows = rows.head(args.limit)
    print(f"{len(rows):,} sentences; {len(dirs)} models")
    out = score_corpus(dirs, rows)
    out.to_parquet(SCORES, index=False)
    print(f"wrote {len(out):,} rows to {SCORES}")
    for task in TASKS:
        print(task, out[task].value_counts(normalize=True).round(3).to_dict())
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(score_main(sys.argv[2:]) if sys.argv[1:2] == ["score"] else main())
