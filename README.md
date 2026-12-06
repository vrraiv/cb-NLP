# cb-NLP

Natural language processing of central bank communications.

## Purpose

Central banks move markets through words as much as through rates. This repo collects and analyzes
their communications — policy statements, meeting minutes, press conference transcripts, and
speeches — to quantify things like:

- **Policy stance:** hawkish vs. dovish tone and how it shifts between meetings
- **Topics:** what the committee is focused on (inflation, labor markets, financial stability, ...)
- **Uncertainty and forward guidance:** hedging language and changes in guidance wording
- **Statement diffs:** what changed from one statement to the next

## Setup

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is pinned in `.python-version`.

```bash
uv sync                          # core NLP stack + dev tools
uv sync --extra transformers     # optional: torch / Hugging Face models (large)
uv run python -m spacy download en_core_web_sm
```

## Data

```bash
uv run python -m cb_nlp.ingest.bis   # ~130 MB download -> data/processed/bis_speeches.parquet
uv run python -m cb_nlp.ingest.wcb   # ~35 MB download  -> data/processed/wcb_*.parquet
uv run python -m cb_nlp.backup       # copy data/raw to backup_dir in .env (incremental, checksummed)
uv run python -m cb_nlp.normalize.segments   # sentence table and document roles (~1 minute)
uv run python -m cb_nlp.normalize.policy_decisions   # rate decision per meeting (after ingest.macro.policy_rates)
```

| Output | Source | Contents |
|---|---|---|
| `bis_speeches.parquet` | [BIS central bankers' speeches](https://www.bis.org/cbspeeches/download.htm) | ~21k speeches since 1996, full text. No institution field yet (only in `description`). |
| `wcb_sentences.parquet` | [WCB](https://github.com/gtfintechlab/WorldsCentralBanks) `WCB_380k_sentences` | 380k sentences from policy-meeting minutes of 25 central banks, 1996–2024 |
| `wcb_labeled.parquet` | WCB per-bank datasets | 25k hand-labeled sentences (stance, forward-looking, certainty) × 3 published train/val/test splits (`seed`) |

Both sources are licensed for **noncommercial use only**; WCB is CC BY-NC-SA 4.0 (attribution,
share-alike). Raw and processed data stay out of git.

Known data-quality handling (see module docstrings): BIS speech dates with year typos are
corrected from the URL publication date (`date_corrected`) or flagged (`date_suspect`); WCB dates
are day-first, and documents whose release date precedes the meeting are flagged
(`dates_inconsistent`, mostly Bank of England).

## Layout

```
data/       # raw and processed corpora (git-ignored)
notebooks/  # exploratory analysis
src/        # reusable code
```
