"""Score every labelable sentence of the corpus on stance, forward-looking and certainty.

    uv run --extra transformers python -m cb_nlp.classify.score

Writes ``data/processed/segment_scores.parquet``: one row per labelable segment, with the
calibrated probability of every class and ``stance_score = p(hawkish) - p(dovish)``, from -1
(surely dovish) to +1 (surely hawkish).

Model. The three models trained on the three published WCB splits (``models/stance/<encoder>
__seed<seed>/``) each score every sentence; each model's logits are divided by the temperature
fitted on its own validation split, and the three sets of probabilities are averaged. No model
is refitted on all 25,000 sentences: a refit would have no validation split for its
temperature or its epoch count, while each of the three has been checked on held-out data.

Text. English segments are scored as they stand; translated segments (Banco de México before
2018-05) through :func:`cb_nlp.normalize.translate.english_text`. Both go through
:func:`cb_nlp.classify.wcb.normalise`, as in training. A labelable segment with no usable
translation gets no row.

Sentences that are among the WCB hand labels (``in_wcb_labeled``) were seen in training by at
least two of the three models; keep them out of any evaluation.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from cb_nlp.classify import encoder, wcb
from cb_nlp.normalize import translate
from cb_nlp.paths import PROCESSED

ENCODER = "FacebookAI/roberta-base"
SEEDS = (5768, 78516, 944601)
OUT = PROCESSED / "segment_scores.parquet"
SCORER_VERSION = "1"


def run_dirs(name: str = ENCODER, seeds=SEEDS, root: Path = encoder.RUNS) -> list[Path]:
    dirs = [root / f"{name.split('/')[-1]}__seed{s}" for s in seeds]
    missing = [d for d in dirs if not (d / "model.pt").exists()]
    if missing:
        raise SystemExit(f"no trained model in {', '.join(map(str, missing))}")
    return dirs


def texts_to_score(
    segments: pd.DataFrame, translations: pd.DataFrame | None = None
) -> pd.DataFrame:
    """``segment_id``, ``text`` (normalised English) and ``translated`` for labelable segments."""
    rows = segments[segments["labelable"]].reset_index(drop=True)
    english = translate.english_text(rows, translations)
    out = pd.DataFrame(
        {
            "segment_id": rows["segment_id"],
            "text": english["text_en"],
            "translated": english["translated"],
        }
    )
    out = out[out["text"].notna()].reset_index(drop=True)
    out["text"] = out["text"].map(wcb.normalise)
    return out


def average(prob_sets: list[dict[str, np.ndarray]]) -> dict[str, np.ndarray]:
    """Mean of each task's probabilities over the models."""
    return {task: np.mean([p[task] for p in prob_sets], axis=0) for task in wcb.TASKS}


def to_frame(rows: pd.DataFrame, probs: dict[str, np.ndarray]) -> pd.DataFrame:
    out = rows[["segment_id", "translated"]].copy()
    for task, classes in wcb.TASKS.items():
        for i, c in enumerate(classes):
            out[f"p_{task}_{c.replace(' ', '_')}"] = probs[task][:, i].astype("float32")
    out["stance_score"] = (out["p_stance_hawkish"] - out["p_stance_dovish"]).astype("float32")
    for task, classes in wcb.TASKS.items():
        out[task] = pd.Categorical.from_codes(probs[task].argmax(axis=1), categories=list(classes))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--encoder", default=ENCODER)
    parser.add_argument("--limit", type=int, help="score this many sentences (smoke test)")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    import torch

    dirs = run_dirs(args.encoder)
    rows = texts_to_score(pd.read_parquet(translate.SEGMENTS))
    if args.limit:
        rows = rows.head(args.limit)
    print(
        f"{len(rows):,} sentences ({int(rows['translated'].sum()):,} translated); {len(dirs)} models"
    )
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        torch.cuda.set_per_process_memory_fraction((free - encoder.GPU_HEADROOM_GB * 2**30) / total)
    prob_sets, temperatures = [], {}
    for d in dirs:
        started = time.time()
        saved = torch.load(d / "model.pt", map_location="cpu", weights_only=False)
        tokenizer, model = encoder.build(saved["model"])
        model.load_state_dict(saved["state"])
        model.to(device)
        t = json.loads((d / "metrics.json").read_text(encoding="utf-8"))["temperature"]
        temperatures[d.name] = t
        logits = encoder.predict(
            model, tokenizer, rows["text"].tolist(), max_tokens=saved["max_tokens"], batch_size=256
        )
        prob_sets.append({task: encoder.softmax(logits[task], t[task]) for task in wcb.TASKS})
        print(f"  {d.name}: {time.time() - started:.0f} s")
        del model
        if device == "cuda":
            torch.cuda.empty_cache()
    out = to_frame(rows, average(prob_sets))
    out["scorer"] = f"{args.encoder}@{','.join(map(str, SEEDS))}#v{SCORER_VERSION}"
    out.to_parquet(args.out, index=False)
    print(f"wrote {len(out):,} rows to {args.out}")
    print(
        out[list(wcb.TASKS)]
        .apply(lambda c: c.value_counts(normalize=True).round(3).to_dict())
        .to_string()
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
