# Ingestion and storage plan

Scope: monetary policy communications of seven central banks, **2015-01-01 to today**, plus the
BIS central bankers' speeches corpus (all years, already ingested by `cb_nlp.ingest.bis`).

| Code | Bank | Decision statement | Minutes or equivalent | Press conference |
|---|---|---|---|---|
| `fed` | Federal Reserve (FOMC) | FOMC statement | FOMC minutes (~3 weeks after) | Chair's transcript, PDF (quarterly to 2018, every meeting from 2019) |
| `ecb` | European Central Bank | Monetary policy decisions press release | Account of the meeting (~4 weeks after, from 2015) | Monetary policy statement + Q&A (one HTML page) |
| `boj` | Bank of Japan | Statement on Monetary Policy (PDF) | Summary of Opinions (from 2016) **and** Minutes (released after the next meeting) | Governor's press conference, English translation (PDF, days later) |
| `rba` | Reserve Bank of Australia | Monetary policy decision (media release) | Minutes (2 weeks after) | Governor's press conference (from Feb 2024) |
| `boc` | Bank of Canada | Interest rate announcement | Summary of Governing Council deliberations (from 2023) | Opening statement (MPR dates); full transcript if published |
| `snb` | Swiss National Bank | Monetary policy assessment (quarterly) | none published | Introductory remarks at the news conference |
| `norges` | Norges Bank | Monetary policy decision press release | The Committee's assessment / basis for the decision | Press conference introductory statement (MPR dates) |

The table is the expected coverage. Each row's availability, start dates and URL patterns must be
**verified against the live sites**, and gaps recorded as findings, not papered over.

## Storage layout

Two layers. Raw is immutable and is the source of truth; processed is rebuildable from raw at any
time by re-running the parsers.

```
data/
  raw/
    banks/<bank>/<doc_type>/<meeting_date>_<slug>.<html|pdf>   # bytes exactly as served
    banks/manifest.jsonl                                        # one line per fetch attempt
    bis/speeches.zip
  processed/
    meetings.parquet       # calendar spine: one row per policy meeting
    documents.parquet      # one row per document, full text
    pressconf_turns.parquet# one row per speaker turn in a press conference
    bis_speeches.parquet   # existing
```

**Why this format.** Parquet (zstd) is typed, columnar and already used for BIS/WCB: filtering by
bank, type or date reads only the columns needed, and the whole corpus (≈2,500 documents) fits in
one file per table. Keeping raw HTML/PDF means a parser fix never needs a re-download. Text is
stored as UTF-8 with paragraphs separated by a blank line (`\n\n`), the unit most downstream
segmentation needs; sentence splitting and tokenization are derived later, not stored here.

### `meetings.parquet`

| Column | Type | Notes |
|---|---|---|
| `meeting_id` | str | `{bank}_{YYYYMMDD}` of the decision date |
| `bank` | str | code from the table above |
| `start_date`, `decision_date` | date | multi-day meetings have start < decision |
| `unscheduled` | bool | emergency/inter-meeting decisions (e.g. March 2020) |
| `calendar_source` | str | URL of the calendar/archive page the meeting was taken from |

The spine is built **from each bank's own meeting calendar or decision archive, independently of
document discovery**. A spine assembled from the documents found would make every completeness
check pass trivially. Which documents exist for a meeting is derived by joining `documents` to it.

### `documents.parquet`

| Column | Type | Notes |
|---|---|---|
| `doc_id` | str | `{bank}_{doc_subtype}_{YYYYMMDD}` of the meeting's decision date. Keyed on subtype so BoJ's Summary of Opinions and Minutes, or an opening statement and a transcript, never collide. Must be deterministic across re-runs: no counters. |
| `meeting_id` | str | FK to `meetings`: the meeting the document **is about**, never one inferred from its release date (BoJ minutes appear after the *next* meeting) |
| `bank` | str | |
| `doc_type` | str | `statement`, `minutes`, `pressconf` |
| `doc_subtype` | str | bank's own name: `fomc_minutes`, `account`, `summary_of_opinions`, `deliberations`, `assessment`, `opening_statement`, `transcript`, … |
| `release_date` | date | when the bank published it (minutes lag the meeting) |
| `title`, `url` | str | |
| `language` | str | `en` (BoJ, SNB, Norges: official English versions) |
| `text` | str | cleaned body text, `\n\n` between paragraphs; boilerplate/navigation removed |
| `n_chars` | int | |
| `source_format` | str | `html` or `pdf` |
| `raw_path`, `sha256` | str | link back to the raw file |
| `parser_version` | str | bump when a parser changes |

### `pressconf_turns.parquet`

| Column | Type | Notes |
|---|---|---|
| `doc_id`, `turn_idx` | str, int | |
| `speaker` | str | as printed (e.g. `CHAIR POWELL`) |
| `role` | str | `official`, `journalist`, `moderator`, `unknown` |
| `text` | str | |

Best effort: produced only where the transcript marks speakers reliably. Opening statements are
a single `official` turn.

### `manifest.jsonl`

`{url, bank, doc_type, fetched_at, status, content_type, bytes, sha256, raw_path, error}`: an audit
trail and the cache key. A URL already fetched successfully is not fetched again unless `--force`.

## Code layout

```
src/cb_nlp/ingest/
  download.py          # existing resumable downloader
  http.py              # shared session: User-Agent, ≥1 s between requests per host, retries, robots.txt check
  banks/
    base.py            # DocRef dataclass; discover() -> fetch() -> parse() pipeline; manifest writing
    fed.py ecb.py boj.py rba.py boc.py snb.py norges.py
    build.py           # CLI: assemble meetings/documents/turns parquet from raw
  bis.py, wcb.py       # existing
```

Each bank module implements `discover(start, end) -> list[DocRef]` (from the bank's calendar or
archive pages, an API or RSS feed if one exists) and `parse(raw_bytes, ref) -> Document`.
CLI: `uv run python -m cb_nlp.ingest.banks --bank fed --start 2015-01-01` (default: all banks).

## Fetching rules

- Prefer official structured endpoints (APIs, JSON feeds, sitemaps) over HTML scraping when they exist.
- Identify the client with a generic User-Agent; respect robots.txt; at most ~1 request/second per host.
- Never abort a whole run on one failure: record it in the manifest and continue.
- Do not fetch Japanese originals, slides, charts, data annexes or webcasts.

## Dates

Both failure modes below have already occurred in this repo's BIS and WCB data.
- Parse every date with an **explicit format** (never pandas `format="mixed"` or dateutil
  guessing: it silently swaps day and month in `07-02-2013`). Store plain dates, not timestamps,
  so no time-zone shift can move a date across midnight.
- Take meeting dates from the calendar, release dates from the document page or its listing; if a
  document's own text states the meeting date, check it agrees and flag disagreements.

## Validation (part of "done")

- A completeness report: `meetings` left-joined to `documents`, one cell per meeting × doc_subtype.
  Cells that are **expected** to be empty are declared in code (Fed press conferences at
  non-press-conference meetings before 2019, SNB minutes, BoC deliberations before 2023, RBA
  press conferences before 2024, minutes not yet released for the latest meetings, …), so any
  other empty cell is a real gap. Summarize by bank × year × subtype.
- Every document has non-trivial text (flag < 500 chars), a release date ≥ its meeting date, and no
  leftover navigation/cookie/footer text (spot-check several per bank and type).
- Unit tests for the date/ID helpers and for each parser on small inline samples.

## BIS speeches

Already ingested. Add a `bank` column by mapping the institution named in `description` to the
codes above (plus `other`), so speeches can be joined to the policy documents. Keep every speech;
the mapping only adds a column.

## Licensing

All of this is published for public use with attribution; the BIS and WCB corpora are restricted
to noncommercial use. Raw and processed data stay out of git.
