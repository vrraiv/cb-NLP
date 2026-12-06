"""Draw the hand-labelling sample: a few sentences from every type of source.

    uv run python -m cb_nlp.normalize.sample

Writes ``data/labels/hand_sample_v<codebook version>.csv``. Each row is one sentence with the
sentences before and after it and empty label columns (see ``docs/labelling_codebook.md``).
It carries no model output, so the labels are blind.

Strata are bank x document subtype x role x language. Every stratum with labelable sentences
gets ``PER_CELL`` sentences, statements and minutes get one more, and each source type that is
too short to classify contributes one sentence so that it is seen at least once. Within a
stratum the sentences come from different documents, spread over the years. Sentences that are
among the WCB hand labels are never drawn, nor Spanish documents that have an English version. The draw is seeded and reproducible.
"""

from __future__ import annotations

import argparse
import itertools

import numpy as np
import pandas as pd

from cb_nlp.paths import DATA, PROCESSED

CODEBOOK_VERSION = "0.2"
SEED = 20261205
PER_CELL = 2
MIN_CHARS, MAX_CHARS = 60, 400
STRATA = ["bank", "doc_subtype", "doc_role", "language"]
LABELS = ["subject", "topic", "direction", "risk", "risk_to", "unsure", "comment"]


def _spread(cell: pd.DataFrame, n: int, rng: np.random.Generator) -> pd.DataFrame:
    """``n`` sentences from different documents, evenly spaced through time."""
    docs = cell.drop_duplicates("doc_id").sort_values("release_date")["doc_id"].to_numpy()
    n = min(n, len(docs))
    edges = np.linspace(0, len(docs), n + 1).astype(int)
    picked = [docs[rng.integers(a, b)] for a, b in itertools.pairwise(edges)]
    rows = [
        cell[cell["doc_id"] == d].sample(1, random_state=int(rng.integers(1 << 31))) for d in picked
    ]
    return pd.concat(rows)


def draw(seg: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    seg = seg.sort_values(["doc_id", "para_idx", "sent_idx"]).reset_index(drop=True)
    same_doc = seg["doc_id"]
    seg["context_before"] = seg["text"].shift(1).where(same_doc.shift(1) == same_doc, "")
    seg["context_after"] = seg["text"].shift(-1).where(same_doc.shift(-1) == same_doc, "")

    usable = ~seg["in_wcb_labeled"] & seg["n_chars"].between(MIN_CHARS, MAX_CHARS)
    # A Spanish document with an English version is a duplicate: only the canonical ones count.
    usable &= (seg["language"] == "en") | seg["canonical"]
    pool = seg[seg["labelable"] & usable]
    parts = []
    for _, cell in pool.groupby(STRATA, sort=True):
        n = PER_CELL + int(cell["in_scope_v1"].iloc[0])
        parts.append(_spread(cell, n, rng).assign(note=""))
    # Source types that are never classified: one sentence each, so that each is seen once.
    covered = set(pool[STRATA].itertuples(index=False, name=None))
    rest = seg[(seg["seg_type"] == "text") & ~seg["in_wcb_labeled"]]
    for key, cell in rest.groupby(STRATA, sort=True):
        if key not in covered:
            parts.append(_spread(cell, 1, rng).assign(note="source type not classified"))

    out = pd.concat(parts).sort_values(["bank", "doc_subtype", "release_date"])
    out = out.sample(frac=1, random_state=seed).reset_index(drop=True)  # shuffle: no order cues
    out.insert(0, "item", range(1, len(out) + 1))
    for col in LABELS:
        out[col] = ""
    out["codebook_version"] = CODEBOOK_VERSION
    return out[
        ["item", "bank", "doc_subtype", "doc_role", "language", "release_date", "heading",
         "context_before", "text", "context_after", *LABELS, "note", "segment_id", "doc_sha256",
         "char_start", "char_end", "segmenter_version", "codebook_version"]
    ]  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    out = draw(pd.read_parquet(PROCESSED / "segments.parquet"))
    path = DATA / "labels" / f"hand_sample_v{CODEBOOK_VERSION}.csv"
    if path.exists():
        raise SystemExit(f"{path} exists; it may hold labels. Move it before redrawing.")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"{len(out)} sentences from {out.groupby(STRATA).ngroups} strata -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
