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

## Layout

```
data/       # raw and processed corpora (git-ignored)
notebooks/  # exploratory analysis
src/        # reusable code
```
