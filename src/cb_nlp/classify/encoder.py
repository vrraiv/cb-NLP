"""Fine-tune one encoder with three heads (stance, forward-looking, certainty) on WCB.

    uv run --extra transformers python -m cb_nlp.classify.encoder --seed 5768
    uv run --extra transformers python -m cb_nlp.classify.encoder --leave-out bank_of_england
    uv run --extra transformers python -m cb_nlp.classify.encoder --all-data     # production fit

Model. The encoder's token vectors are averaged over the sentence (padding left out), and each
task has one linear layer on that average. The loss is the sum of the three cross-entropies, so
one pass through the encoder scores a sentence on all three tasks.

Selection. After every epoch the model is scored on the validation split; the epoch with the
best mean macro-F1 over the three tasks is kept. The test split is scored once, with that epoch.

Probabilities. The stance signal is ``p(hawkish) - p(dovish)``, so the probabilities have to
mean what they say. One temperature per task is fitted on the validation split (it divides the
logits and changes no prediction), and the expected calibration error is reported before and
after.

Outputs go to ``models/stance/<run>/`` (not in git): ``model.pt`` (weights of the kept epoch),
``metrics.json``, and ``predictions.parquet`` with the calibrated probabilities for the
validation and test rows. The encoder is read from the local Hugging Face cache only, unless
``--allow-download`` is given.

Memory. PyTorch is capped at the dedicated GPU memory that is free at the start, less
``GPU_HEADROOM_GB``, for the reason given in :mod:`cb_nlp.normalize.translate`.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from cb_nlp.classify import wcb
from cb_nlp.paths import ROOT

DEFAULT_MODEL = "answerdotai/ModernBERT-base"
# Commits on Hugging Face that were downloaded (2026-12-07); a model not listed loads at main.
REVISIONS = {
    "answerdotai/ModernBERT-base": "8949b909ec900327062f0ebf497f51aef5e6f0c8",  # Apache-2.0
    "FacebookAI/roberta-base": "e2da8e2f811d1448a5b465c236feacd80ffbac7b",  # MIT
}
# Only these files are fetched: weights as safetensors, never a pickle file.
FILES = ["*.json", "*.txt", "model.safetensors"]
RUNS = ROOT / "models" / "stance"
GPU_HEADROOM_GB = 1.0
MAX_TOKENS = 256  # upper bound; the length used is the 99.5th percentile of the training split


def ece(probs: np.ndarray, truth: np.ndarray, bins: int = 15) -> float:
    """Expected calibration error: mean gap between confidence and accuracy, over equal bins.

    ``ECE = sum_b (n_b / n) * |accuracy_b - confidence_b|``, where a sentence falls in bin ``b``
    by the probability of its predicted class.
    """
    confidence, predicted = probs.max(axis=1), probs.argmax(axis=1)
    correct = (predicted == truth).astype(float)
    edges = np.linspace(0.0, 1.0, bins + 1)
    total = 0.0
    for low, high in itertools.pairwise(edges):
        inside = (confidence > low) & (confidence <= high)
        if inside.any():
            total += inside.mean() * abs(correct[inside].mean() - confidence[inside].mean())
    return float(total)


def softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    z = logits / temperature
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def fit_temperature(logits: np.ndarray, truth: np.ndarray) -> float:
    """The ``T`` that minimises the mean negative log-likelihood of ``softmax(logits / T)``."""
    grid = np.exp(np.linspace(math.log(0.5), math.log(5.0), 91))
    rows = np.arange(len(truth))
    losses = [-np.log(softmax(logits, t)[rows, truth] + 1e-12).mean() for t in grid]
    return float(grid[int(np.argmin(losses))])


def build(name: str, allow_download: bool = False):
    """``(tokenizer, model)`` for an encoder in the local cache, with the three heads added."""
    # transformers otherwise looks up compiled kernels on the Hub while loading a model, and
    # would download and run them. Only the model files above are fetched.
    os.environ["USE_HUB_KERNELS"] = "NO"
    if not allow_download:
        os.environ["HF_HUB_OFFLINE"] = "1"
    import torch
    from transformers import AutoModel, AutoTokenizer

    source = {"local_files_only": True, "revision": REVISIONS.get(name)}
    if allow_download:
        from huggingface_hub import snapshot_download

        snapshot_download(name, revision=source["revision"], allow_patterns=FILES)
    try:
        tokenizer = AutoTokenizer.from_pretrained(name, **source)
        encoder = AutoModel.from_pretrained(name, **source)
    except OSError as exc:
        raise SystemExit(
            f"{exc}\n{name} is not in the local cache. Downloading it needs approval; "
            "then run once with --allow-download."
        ) from exc
    return tokenizer, multi_head(encoder, encoder.config.hidden_size, torch)


def multi_head(encoder, hidden: int, torch, tasks: dict | None = None):
    """The encoder with one linear layer per task (a factory, because torch is imported late)."""

    class _MultiHead(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.encoder = encoder
            self.dropout = torch.nn.Dropout(0.1)
            self.heads = torch.nn.ModuleDict(
                {task: torch.nn.Linear(hidden, len(c)) for task, c in (tasks or wcb.TASKS).items()}
            )

        def forward(self, input_ids, attention_mask):
            states = self.encoder(input_ids=input_ids, attention_mask=attention_mask)[0]
            mask = attention_mask.unsqueeze(-1).to(states.dtype)
            mean = (states * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1.0)
            mean = self.dropout(mean)
            return {task: head(mean.float()) for task, head in self.heads.items()}

    return _MultiHead()


def _batches(n: int, size: int, order: Sequence[int] | None = None):
    index = list(range(n)) if order is None else list(order)
    for start in range(0, n, size):
        yield index[start : start + size]


def predict(model, tokenizer, texts: Sequence[str], *, max_tokens: int, batch_size: int = 128):
    """Logits per task, as arrays of shape (len(texts), classes), in the order of ``texts``."""
    import torch

    device = next(model.parameters()).device
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))  # similar lengths together
    out = {
        task: np.zeros((len(texts), head.out_features), dtype=np.float32)
        for task, head in model.heads.items()
    }
    model.eval()
    with torch.no_grad():
        for rows in _batches(len(texts), batch_size, order):
            enc = tokenizer(
                [texts[i] for i in rows], truncation=True, max_length=max_tokens,
                padding=True, return_tensors="pt",
            ).to(device)  # fmt: skip
            with torch.autocast(device.type, enabled=device.type == "cuda"):
                logits = model(enc["input_ids"], enc["attention_mask"])
            for task, values in out.items():
                values[rows] = logits[task].float().cpu().numpy()
    return out


def train(
    model,
    tokenizer,
    train_rows: pd.DataFrame,
    val_rows: pd.DataFrame | None,
    *,
    epochs: int = 4,
    lr: float = 3e-5,
    batch_size: int = 32,
    max_tokens: int = MAX_TOKENS,
    seed: int = 0,
    log: Callable[[str], None] = print,
    tasks: dict | None = None,
    class_weights: dict | None = None,
) -> dict:
    """Fine-tune in place and leave the weights of the best validation epoch in ``model``.

    With ``val_rows`` None (the production fit on all data) the last epoch is kept. Returns the
    validation history. ``tasks`` defaults to the WCB tasks; ``class_weights`` maps a task to a
    weight per class for its cross-entropy (for rare classes).
    """
    import torch

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    device = next(model.parameters()).device
    texts = train_rows["text"].tolist()
    tasks = tasks or wcb.TASKS
    targets = {t: torch.tensor(train_rows[f"y_{t}"].to_numpy()) for t in tasks}
    decay = [p for n, p in model.named_parameters() if p.ndim > 1]
    plain = [p for n, p in model.named_parameters() if p.ndim <= 1]
    optimiser = torch.optim.AdamW(
        [{"params": decay, "weight_decay": 0.01}, {"params": plain, "weight_decay": 0.0}], lr=lr
    )
    steps = epochs * math.ceil(len(texts) / batch_size)
    warmup = max(1, int(0.06 * steps))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimiser,
        lambda s: (s + 1) / warmup if s < warmup else max(0.0, (steps - s) / (steps - warmup)),
    )
    scaler = torch.amp.GradScaler(enabled=device.type == "cuda")
    loss_fns = {
        t: torch.nn.CrossEntropyLoss(
            weight=torch.tensor(class_weights[t], dtype=torch.float32, device=device)
            if class_weights and t in class_weights
            else None
        )
        for t in tasks
    }
    history, best, best_state = [], -1.0, None
    for epoch in range(1, epochs + 1):
        model.train()
        started, running = time.time(), 0.0
        for n, rows in enumerate(_batches(len(texts), batch_size, rng.permutation(len(texts))), 1):
            enc = tokenizer(
                [texts[i] for i in rows], truncation=True, max_length=max_tokens,
                padding=True, return_tensors="pt",
            ).to(device)  # fmt: skip
            with torch.autocast(device.type, enabled=device.type == "cuda"):
                logits = model(enc["input_ids"], enc["attention_mask"])
            loss = sum(loss_fns[t](logits[t].float(), targets[t][rows].to(device)) for t in tasks)
            optimiser.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(optimiser)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimiser)
            scaler.update()
            schedule.step()
            running += float(loss.detach())
        entry = {"epoch": epoch, "train_loss": running / n, "seconds": round(time.time() - started)}
        if val_rows is not None:
            logits = predict(model, tokenizer, val_rows["text"].tolist(), max_tokens=max_tokens)
            found = wcb.scores(
                val_rows, {t: v.argmax(axis=1).tolist() for t, v in logits.items()}, tasks
            )
            entry.update({t: found[t] for t in tasks})
            entry["mean"] = float(np.mean([found[t] for t in tasks]))
            if entry["mean"] > best:
                best = entry["mean"]
                best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        history.append(entry)
        log(
            "  "
            + json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in entry.items()})
        )
    if best_state is not None:
        model.load_state_dict(best_state)
    return {"history": history, "best_val_mean": best if val_rows is not None else None}


def token_limit(tokenizer, texts: Sequence[str], cap: int = MAX_TOKENS) -> int:
    """The 99.5th percentile of token counts, at most ``cap``: longer sentences are cut."""
    lengths = [len(ids) for ids in tokenizer(list(texts), truncation=False)["input_ids"]]
    return int(min(cap, np.percentile(lengths, 99.5)))


def evaluate(
    model, tokenizer, parts: dict[str, pd.DataFrame], max_tokens: int
) -> tuple[dict, pd.DataFrame]:
    """Scores on the test rows, calibration on the validation rows, and the probabilities."""
    logits = {name: predict(model, tokenizer, rows["text"].tolist(), max_tokens=max_tokens)
              for name, rows in parts.items() if name != "train"}  # fmt: skip
    test = parts["test"]
    metrics: dict = {
        "test": wcb.report(test, {t: v.argmax(axis=1).tolist() for t, v in logits["test"].items()})
        .round(4).to_dict(orient="index"),
        "temperature": {}, "ece_test_raw": {}, "ece_test_calibrated": {},
    }  # fmt: skip
    frames = []
    for name, rows in parts.items():
        if name == "train":
            continue
        frame = rows[["bank", "year", "sentence", "split", *wcb.TASKS]].copy()
        for task, classes in wcb.TASKS.items():
            calibrate_on = logits.get("val", logits[name])[task]
            truth_on = parts.get("val", rows)[f"y_{task}"].to_numpy()
            t = fit_temperature(calibrate_on, truth_on)
            probs = softmax(logits[name][task], t)
            for i, c in enumerate(classes):
                frame[f"p_{task}_{c.replace(' ', '_')}"] = probs[:, i]
            if name == "test":
                y = rows[f"y_{task}"].to_numpy()
                metrics["temperature"][task] = round(t, 3)
                metrics["ece_test_raw"][task] = round(ece(softmax(logits[name][task]), y), 4)
                metrics["ece_test_calibrated"][task] = round(ece(probs, y), 4)
        frames.append(frame)
    return metrics, pd.concat(frames, ignore_index=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--seed", type=int, default=5768, help="which published split")
    parser.add_argument("--leave-out", help="WCB bank name: train on the others, test on it")
    parser.add_argument("--all-data", action="store_true", help="fit on all 25,000 sentences")
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--lr", type=float, default=3e-5)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--limit", type=int, help="use this many training rows (smoke test)")
    parser.add_argument("--no-save", action="store_true", help="do not write the weights")
    parser.add_argument("--allow-download", action="store_true")
    parser.add_argument("--out", type=Path, default=RUNS)
    args = parser.parse_args(argv)

    import torch

    frame = wcb.load()
    parts = wcb.split(frame, args.seed)
    tag = f"seed{args.seed}"
    if args.leave_out:
        whole = pd.concat(parts.values(), ignore_index=True)
        held = whole["bank"] == args.leave_out
        if not held.any():
            raise SystemExit(f"no WCB bank named {args.leave_out}")
        # The validation rows stay those of the published split, without the held-out bank.
        parts = {
            "train": whole[~held & (whole["split"] != "val")].reset_index(drop=True),
            "val": whole[~held & (whole["split"] == "val")].reset_index(drop=True),
            "test": whole[held].reset_index(drop=True),
        }
        tag = f"without_{args.leave_out}"
    if args.all_data:
        parts = {"train": pd.concat(parts.values(), ignore_index=True)}
        tag = "all_data"
    if args.limit:
        parts["train"] = parts["train"].head(args.limit)

    tokenizer, model = build(args.model, args.allow_download)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        fraction = (free - GPU_HEADROOM_GB * 2**30) / total
        if fraction <= 0:
            raise SystemExit("less than GPU_HEADROOM_GB of GPU memory is free")
        torch.cuda.set_per_process_memory_fraction(fraction)
    model.to(device)
    max_tokens = token_limit(tokenizer, parts["train"]["text"].tolist())
    run = args.out / f"{args.model.split('/')[-1]}__{tag}"
    print(f"{args.model} on {device}; {len(parts['train']):,} training rows; "
          f"token limit {max_tokens}; run {run.name}")  # fmt: skip
    fitted = train(
        model, tokenizer, parts["train"], parts.get("val"), epochs=args.epochs, lr=args.lr,
        batch_size=args.batch_size, max_tokens=max_tokens, seed=args.seed,
    )  # fmt: skip
    metrics = {
        "model": args.model, "run": tag, "epochs": args.epochs, "lr": args.lr,
        "batch_size": args.batch_size, "max_tokens": max_tokens,
        "n_train": len(parts["train"]), **fitted,
    }  # fmt: skip
    run.mkdir(parents=True, exist_ok=True)
    if "test" in parts:
        scored, predictions = evaluate(model, tokenizer, parts, max_tokens)
        metrics.update(scored)
        predictions.to_parquet(run / "predictions.parquet", index=False)
        print(pd.DataFrame(scored["test"]).T.to_string())
        print(
            "calibration:",
            {k: scored[k] for k in ("temperature", "ece_test_raw", "ece_test_calibrated")},
        )
    if device == "cuda":
        metrics["gpu_peak_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    (run / "metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    if not args.no_save:
        torch.save({"state": model.state_dict(), "model": args.model, "max_tokens": max_tokens,
                    "tasks": wcb.TASKS}, run / "model.pt")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
