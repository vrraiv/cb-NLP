"""World Central Banks (WCB) dataset, Georgia Tech FinTech Lab.

Shah, Sukhani, Pardawala et al. (2025), "Words That Unite The World: A Unified Framework
for Deciphering Global Central Bank Communications". https://github.com/gtfintechlab/WorldsCentralBanks
License: CC BY-NC-SA 4.0 (noncommercial, attribution, derivatives under the same license).

Two parts, both public Parquet on Hugging Face (huggingface.co/gtfintechlab):
  * ``WCB_380k_sentences``: every sentence scraped from monetary policy minutes (or the
    equivalent document) of 25 central banks, with meeting/release dates and source links.
  * One dataset per bank: 1,000 hand-annotated sentences with stance (hawkish / dovish /
    neutral / irrelevant), temporal (forward-looking or not) and certainty labels. Each is
    published under three configs named by random seed (5768, 78516, 944601), which are
    different 700/150/150 train/test/val splits of the same sentences.

Run:  uv run python -m cb_nlp.ingest.wcb [--force]
"""

from __future__ import annotations

import argparse
import logging

import pandas as pd

from cb_nlp.ingest.download import download
from cb_nlp.paths import PROCESSED, RAW

log = logging.getLogger(__name__)

HF = "https://huggingface.co/datasets/gtfintechlab"
RAW_DIR = RAW / "wcb"
SENTENCES_OUT = PROCESSED / "wcb_sentences.parquet"
LABELED_OUT = PROCESSED / "wcb_labeled.parquet"

BANKS = [
    "bank_negara_malaysia",
    "bank_of_canada",
    "bank_of_england",
    "bank_of_israel",
    "bank_of_japan",
    "bank_of_korea",
    "bank_of_mexico",
    "bank_of_thailand",
    "bank_of_the_republic_colombia",
    "central_bank_of_brazil",
    "central_bank_of_chile",
    "central_bank_of_china_taiwan",
    "central_bank_of_egypt",
    "central_bank_of_the_philippines",
    "central_bank_of_the_russian_federation",
    "central_bank_republic_of_turkey",
    "central_reserve_bank_of_peru",
    "european_central_bank",
    "federal_reserve_system",
    "monetary_authority_of_singapore",
    "national_bank_of_poland",
    "peoples_bank_of_china",
    "reserve_bank_of_australia",
    "reserve_bank_of_india",
    "swiss_national_bank",
]
SEEDS = ["5768", "78516", "944601"]
SPLITS = ["train", "val", "test"]


def _hf_file(repo: str, path: str, force: bool) -> pd.DataFrame:
    dest = RAW_DIR / repo / path
    download(f"{HF}/{repo}/resolve/main/{path}", dest, force=force)
    return pd.read_parquet(dest)


def ingest_sentences(force: bool = False) -> pd.DataFrame:
    df = _hf_file("WCB_380k_sentences", "data/train-00000-of-00001.parquet", force)
    # Dates are day-first strings ("07-02-2013" = 7 Feb 2013). Parse with the explicit
    # format: pandas' month-first default silently swaps day and month when day <= 12.
    # A handful of malformed values ("208-11-2018", "20 to 2021") become NaT.
    for col in ("release_date", "start_date", "end_date"):
        df[col] = pd.to_datetime(df[col], format="%d-%m-%Y", errors="coerce")
    # Upstream metadata is unreliable for some banks: ~70% of Bank of England documents
    # (and a few Bank of Japan / Bank of Israel ones) have release_date before the meeting
    # start_date. Flag rather than guess which field is wrong.
    df["dates_inconsistent"] = df["release_date"] < df["start_date"]
    df = df.reset_index(drop=True)
    df["sent_idx"] = df.groupby("doc_id").cumcount()  # order within document, as published
    df.to_parquet(SENTENCES_OUT, index=False)
    log.info(
        "wrote %d sentences from %d documents across %d banks -> %s",
        len(df),
        df["doc_id"].nunique(),
        df["bank"].nunique(),
        SENTENCES_OUT,
    )
    return df


def ingest_labeled(force: bool = False) -> pd.DataFrame:
    """One row per (bank, seed, split, sentence); filter on ``seed`` to get a single split."""
    frames = []
    for bank in BANKS:
        for seed in SEEDS:
            for split in SPLITS:
                df = _hf_file(bank, f"{seed}/{split}-00000-of-00001.parquet", force)
                frames.append(df.assign(bank=bank, seed=int(seed), split=split))
    df = pd.concat(frames, ignore_index=True)
    df = df.drop(columns=[c for c in df.columns if c.startswith("__index")])
    df = df.rename(
        columns={
            "sentences": "sentence",
            "stance_label": "stance",
            "time_label": "temporal",
            "certain_label": "certainty",
        }
    )
    cols = ["bank", "seed", "split", "year", "sentence", "stance", "temporal", "certainty"]
    df = df[cols]
    df.to_parquet(LABELED_OUT, index=False)
    per_bank = df[df["seed"] == int(SEEDS[0])].groupby("bank").size()
    log.info(
        "wrote %d labeled rows (%d banks, %d-%d sentences each per seed) -> %s",
        len(df),
        df["bank"].nunique(),
        per_bank.min(),
        per_bank.max(),
        LABELED_OUT,
    )
    return df


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="re-download even if present")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    PROCESSED.mkdir(parents=True, exist_ok=True)
    ingest_sentences(args.force)
    ingest_labeled(args.force)


if __name__ == "__main__":
    main()
