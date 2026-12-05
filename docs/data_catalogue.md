# Data catalogue

What we tried to collect, what we have, and what is still missing. Counts are from the built
tables in `data/processed/` as of **2026-12-05**. Coverage runs 2015-01-01 to that date unless
stated otherwise.

Open decisions about the gaps are in [`TODO.md`](../TODO.md). The plan and schema are in
[`ingestion_plan.md`](ingestion_plan.md).

## Summary

| Source | Status | Meetings | Documents | Main gaps |
|---|---|---:|---:|---|
| Federal Reserve (`fed`) | Complete | 97 | 272 | none |
| ECB (`ecb`) | Complete | 96 | 287 | none |
| Bank of Japan (`boj`) | Complete; no press conferences | 102 | 291 | No English press-conference transcripts exist |
| Reserve Bank of Australia (`rba`) | Complete | 123 | 269 | Media conferences only start in 2024; 9 minutes lack a release date |
| Swiss National Bank (`snb`) | Complete | 48 | 86 | No minutes before Sep 2025, which is the SNB's own practice |
| Norges Bank (`norges`) | Partial | 90 | 173 | 7 assessments; no press-conference text |
| Banco de México (`banxico`) | Complete (Spanish); English from 2018 | 97 | 333 | No press conferences; English starts 2018-05 |
| Bank of Korea (`bok`) | **Partial: robots.txt** | 105 | 211 | Full minutes (all years) and full decisions before 2020-07 are disallowed |
| Reserve Bank of India (`rbi`) | Complete | 75 | 328 | none of substance |
| Bank of Canada (`boc`) | Partial: local import | 97 | 97 | Rate statements only; no deliberations (2023+) or opening statements yet |
| Bank of England (`boe`) | Complete | 104 | 209 | Two documents without a subtype (2020-03-11 release, June 2020 briefing) |
| Reserve Bank of New Zealand (`rbnz`) | **Blocked** | – | – | Firewall 403 to our client; feasibility check only |
| BIS central bankers' speeches | Complete | – | 20,878 speeches | No `bank` column yet |
| WCB (World Central Banks) | Complete | – | 380,200 sentences | Corpus as published; ends 2024 |

**Totals:**
- 11 banks with 1,034 meetings;
- 2,556 documents, about 61 million characters;
- 17,460 press-conference speaker turns (RBI 5,764, Fed 5,307, BoE 2,571, ECB 2,496, RBA 1,289,
  SNB 33).

Macroeconomic data (inflation so far) is described in [Macro data](#macro-data) below.

## How the data was collected

- **Client.** Every bank page goes through `cb_nlp.ingest.http.HttpClient`. It does the
  following:
  - sends a generic User-Agent, `cb-nlp/0.1 (research data ingestion)`;
  - makes at most 1 request per second per host, or slower if the site's robots.txt sets a
    Crawl-delay (ECB and Norges Bank ask for 5 s);
  - applies robots.txt as RFC 9309 defines it: the most specific rule wins, and the file is
    read whatever its Content-Type;
  - never retries or works around 403, 429 or challenge pages.
- **Raw layer.**
  - `data/raw/banks/<bank>/<doc_type>/` holds the bytes exactly as served.
  - `manifest.jsonl` logs every fetch.
  - The processed tables can always be rebuilt offline with
    `uv run python -m cb_nlp.ingest.banks --build-only`.
- **Meeting list.** Each bank's list comes from its own calendar or decision archive, never from
  the documents we found. Cells where no document is expected are declared in code, with a
  reason. Any other empty cell is a real gap.

## Per bank

Notation:
- **Subtype** is the `doc_subtype` value.
- **From** and **To** are the decision dates of the first and last meeting covered.
- **Median chars** is the typical document length.

### Federal Reserve (`fed`)
Source: federalreserve.gov, from the FOMC meeting calendars. All requests succeeded.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `fomc_statement` | 97 | 2015-01 | 2026-10 | 2,470 | HTML |
| Minutes | `fomc_minutes` | 95 | 2015-01 | 2026-10 | 53,813 | HTML |
| Press conference | `transcript` | 80 | 2015-03 | 2026-10 | 48,026 | PDF |

- **Unscheduled meetings:** 2020-03-02, 2020-03-15 and 2020-03-23. The 2020-03-23 statement was
  adopted by notation vote.
- **Expected-empty cells:**
  - 16 press conferences: before 2019 there was one only at every other meeting;
  - minutes for 2020-03-02 (covered by the 2020-03-15 minutes) and for 2020-03-23;
  - a press conference for 2020-03-23.
- **Not ingested:**
  - other notation votes;
  - the 2019-10-04 balance-sheet note;
  - the cancelled 2020-03-18 meeting.

### ECB (`ecb`)
Source: ecb.europa.eu. There is no historical calendar page, so the meeting list comes from the
decision listings. The ECB asks for a 5 s Crawl-delay, which the client applies.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `mp_decisions` | 96 | 2015-01 | 2026-10 | 2,818 | HTML |
| Minutes | `account` | 96 | 2015-01 | 2026-10 | 53,737 | HTML |
| Press conference | `statement_qa` | 95 | 2015-01 | 2026-10 | 36,917 | HTML |

- **Unscheduled:** 2020-03-18, the meeting that launched PEPP. It had no press conference.
- **Short texts:** 9 decision texts from 2015 are flagged `short_text`. They are genuine
  two-sentence "rates unchanged" notices.
- **Not ingested:** the strategy-review meetings of 2021-07-07/08 and 2025-06-25 are not rate
  decisions and are excluded on purpose.
- **Start dates:** `start_date` is null except for 2020-03-18.

### Bank of Japan (`boj`)
Source: boj.or.jp, English site. All requests succeeded.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `mp_statement` | 102 | 2015-01 | 2026-10 | 5,743 | PDF |
| Minutes | `summary_of_opinions` | 88 | 2015-12 | 2026-10 | 11,492 | PDF |
| Minutes | `minutes` | 101 | 2015-01 | 2026-09 | 62,115 | PDF |

- **Meetings per year:** 14 in 2015, then 8 a year; 2020 had 9.
- **Unscheduled:** 2020-03-16 and 2020-05-22.
- **Minutes timing:** minutes come out after the *next* meeting, so the 2026-10-30 minutes are
  not out yet.
- **Missing:**
  - Press conferences. The BoJ publishes the Governor's press conferences only in Japanese. The
    plan expected English versions; none exist.
  - Summary of Opinions before December 2015. It did not exist yet, so those cells are declared
    empty.

### Reserve Bank of Australia (`rba`)
Source: rba.gov.au. All requests succeeded with our client.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `mp_decision` | 123 | 2015-02 | 2026-11 | 4,109 | HTML |
| Minutes | `minutes` | 123 | 2015-02 | 2026-11 | 23,909 | HTML |
| Press conference | `media_conference` | 23 | 2024-02 | 2026-11 | 37,421 | HTML |

- **Meetings per year:** 11 until 2023, then 8.
- **Unscheduled:** 2020-03-19. The Board met on 18 March and announced on the 19th, so these
  minutes carry a `date_mismatch` flag.
- **Media conferences:** they only exist from February 2024, so 100 earlier cells are declared
  empty.
- **Release dates:** 9 minutes have no release date because the page metadata is wrong:
  - 2016-02-02, 2016-12-06, 2017-08-01, 2019-04-02;
  - 2021-04-06, 2021-06-01, 2021-07-06;
  - and two others.

### Swiss National Bank (`snb`)
Source: snb.ch. All requests succeeded.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `assessment` | 48 | 2015-01 | 2026-09 | 4,148 | PDF |
| Press conference | `introductory_remarks` | 33 | 2015-03 | 2026-09 | 9,797 | PDF |
| Minutes | `summary_of_discussions` | 5 | 2025-09 | 2026-09 | 16,311 | PDF |

- **Meetings per year:** assessments are quarterly; 2015 had 5.
- **Unscheduled:** 2015-01-15, when the SNB removed the EUR/CHF floor.
- **Press conferences:** these were half-yearly until mid-2022, so 15 cells are declared empty.
- **Minutes:** the SNB started publishing a "Summary of discussion" in September 2025. The
  plan had assumed it published none.

### Norges Bank (`norges`)
Source: norges-bank.no. The listing is built by JavaScript, so the meeting list uses the site's own
`/api/NewsList` endpoint. The bank asks for a 5 s Crawl-delay, which the client applies.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `rate_decision` | 90 | 2015-03 | 2026-11 | 1,846 | HTML |
| Minutes | `assessment` | 83 of 90 | 2015-03 | 2026-11 | 7,887 | HTML/PDF |

- **Meetings per year:** 6 a year in 2015–17, then 8; 2020 had 9.
- **Unscheduled:** 2020-03-12 and 2020-03-19.
- **Missing:**
  - **7 assessments,** listed in the table below.
  - **Press-conference statements.** These are only published as video and slides; one text
    version was found (2022-09).
  - **Executive Board minutes (2018)** and **"Summary of the Committee's deliberations"
    (from 2026).** Neither is ingested yet.
- **Short texts:** 5 rate decisions are flagged `short_text`. Their pages only carry the
  decision introduction.

| Missing assessment | Reason |
|---|---|
| 2019-03-20, 2020-03-12, 2020-03-19, 2021-03-17, 2022-09-21, 2022-12-14, 2023-12-14 | The meeting page has only the decision introduction. The assessment text is inside the Monetary Policy Report. |

### Banco de México (`banxico`)
Source: banxico.org.mx, Spanish and English listings. All requests succeeded.

| Type | Subtype | Lang | N | From | To | Median chars | Format |
|---|---|---|---:|---|---|---:|---|
| Statement | `mp_statement` | es | 97 | 2015-01 | 2026-11 | 6,358 | PDF |
| Statement | `mp_statement_en` | en | 70 | 2018-05 | 2026-11 | 5,434 | PDF |
| Minutes | `minutes` | es | 96 | 2015-01 | 2026-11 | 79,704 | PDF |
| Minutes | `minutes_en` | en | 70 | 2018-05 | 2026-11 | 78,767 | PDF |

- **Language:** Spanish is the official version and covers every meeting. English starts on
  2018-05-17. This is the only non-English text in the corpus; filter on `language`.
- **Unscheduled:**
  - 2016-02-17, an "extraordinary meeting", which has no minutes;
  - 2020-03-20, brought forward from 26 March;
  - 2020-04-21, which its minutes say was taken outside the announced calendar.
- **Press conferences:** none exist as text. The Governor's quarterly-report conference is video
  only.
- **Minutes text:**
  - Charts and tables are removed, and the two columns are read in order.
  - The 2018-11-15 minutes use a font without a Unicode map. Their text is decoded by a local
    glyph table.
  - Three English minutes carry `parse_warning`: two printed the wrong year in their footer
    date, and one has a doubled chart label.
- **Not ingested:** the Informe Trimestral (quarterly report), because it is not tied to a
  meeting.

### Bank of Korea (`bok`)
Source: bok.or.kr, English site. robots.txt allows only `/eng/` and a few other sections, and
**all attachments under `/fileSrc/` are disallowed**. Only the HTML text of posts under `/eng/` was
collected. No disallowed URL was requested.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `mp_decision` | 52 | 2020-07 | 2026-11 | 4,585 | HTML |
| Statement | `mp_decision_stub` | 53 | 2015-01 | 2020-05 | 131 | HTML |
| Press conference | `opening_remarks` | 36 | 2022-07 | 2026-11 | 7,050 | HTML |
| Minutes | `minutes_vote_summary` | 70 | 2018-04 | 2026-10 | 300 | HTML |

- **Meeting list:** taken from the English "Meeting Dates" page. Meetings were monthly in
  2015–16 and 8 a year from 2017.
- **Unscheduled:** 2020-03-16, a 50 bp emergency cut.
- **Stubs:** `mp_decision_stub` is the one-sentence web summary of a decision whose full text is
  only in a disallowed attachment. Don't analyse it as if it were a statement.
- **Vote summaries:** `minutes_vote_summary` is the short vote paragraph from the minutes page,
  not the minutes.
- **Disallowed by robots.txt** (counted from the links on the pages):
  - **Full minutes for all 105 meetings:** each set has a PDF and a HWP version. There is no
    text at all for the 34 meetings before April 2018.
  - **Full decision statements for 53 meetings, 2015-01 to 2020-05:** PDF and Word.
  - PDF/Word copies of the 52 later decisions, which duplicate the HTML.
- **Press conferences:** no English Q&A exists. Opening remarks start in July 2022.

### Reserve Bank of India (`rbi`)
Source: rbi.org.in.
- **Access:** older years of the archive are fetched by POSTing back the page's own form (an
  ASP.NET postback).
- **robots.txt:** it returns HTTP 418. Under RFC 9309 that counts as "unavailable", so no rules
  apply; confirm this in TODO.md.
- **Requests:** all succeeded.

| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `policy_statement` | 61 | 2015-01 | 2026-12 | 22,340 | HTML |
| Statement | `mpc_resolution` | 63 | 2016-10 | 2026-12 | 8,914 | HTML |
| Statement | `dev_reg_statement` | 58 | 2016-10 | 2026-12 | 6,982 | HTML |
| Minutes | `mpc_minutes` | 62 | 2016-10 | 2026-10 | 44,448 | HTML |
| Press conference | `pressconf_transcript` | 67 | 2015-02 | 2026-10 | 33,665 | HTML |
| Press conference | `analyst_call_transcript` | 17 | 2015-02 | 2019-12 | 29,704 | HTML |

- **Meeting list:** 75 meetings. The Monetary Policy Committee took over from the Governor in
  October 2016.
- **Unscheduled:**
  - 2015-01-15 and 2015-03-04, rate moves the Governor made between meetings;
  - 2020-03-27, 2020-05-22 and 2022-05-04, off-cycle MPC meetings.
- **Expected-empty cells:**
  - resolutions and minutes before October 2016;
  - no separate Governor's statement October 2016 – December 2018;
  - 5 meetings without a developmental and regulatory statement;
  - no transcript for unscheduled meetings or for 2020-08-06 and 2020-10-09 (webcast only);
  - minutes and transcript for 2026-12-04, not yet released.
- **Not ingested:**
  - the 2022-11-03 MPC meeting, which drafted the RBI's report to the government and
    published no resolution or minutes;
  - separate "Governor's opening remarks" pages at a few press conferences, because their text
    is in the transcripts.

### Bank of Canada (`boc`): local import
| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `fad_press_release` | 97 | 2015-01 | 2026-10 | 3,435 | text |

- **Route.** bankofcanada.ca returns **HTTP 403** from Akamai to our client (the pages load in a
  browser on the same machine). The statements come from an archive assembled by hand from the
  Bank's press-release pages, imported with
  `uv run python -m cb_nlp.ingest.banks.boc --import-dir <dir>` and built offline.
- **Meeting list:** 97 meetings, 8 a year plus the unscheduled cuts of 2020-03-13 and 2020-03-27.
  Announcement date equals decision date.
- **Gaps (reported by the build):** 31 Summaries of Governing Council deliberations (2023-01 on)
  and 61 press-conference opening statements (report meetings and March 2020 to 2023, every
  meeting from 2024). `boc.py` can parse both once the pages are added to the import.
- **Caveat:** every statement ends with an "Information note" (next announcement date), not
  stripped.

### Bank of England (`boe`)
| Type | Subtype | N | From | To | Median chars | Format |
|---|---|---:|---|---|---:|---|
| Statement | `mp_summary_minutes` | 97 | 2015-08 | 2026-11 | 32,957 | PDF to 2021-06, then HTML |
| Statement | `mp_decision` | 7 | 2015-01 | 2015-07 | 1,046 | HTML |
| Minutes | `minutes` | 7 | 2015-01 | 2015-07 | 30,098 | PDF |
| Press conference | `opening_remarks` | 49 | 2015-02 | 2026-11 | 9,636 | PDF |
| Press conference | `pressconf_transcript` | 49 | 2015-02 | 2026-11 | 43,490 | PDF |

- **Meeting list:** 104 meetings from the site's sitemap; dates are read from each page, never the
  URL. Matches the Bank's own voting history (`mpcvoting.xlsx`, kept in the raw store) meeting for
  meeting.
- **Unscheduled:** 2020-03-10 (announced 03-11) and 2020-03-19.
- **Dates:** from August 2015 the summary and minutes are one release, the day after the meeting
  ends. Before that the decision came the day after the meeting and the minutes two weeks later.
  The May 2015 decision was published on 11 May, after the general election.
- **Expected-empty cells:** the split pre-August-2015 subtypes; press conferences only at
  Inflation Report / Monetary Policy Report meetings (Feb/May/Aug/Nov to 2025, Feb/Apr/Jul/Nov in
  2026) and on 2020-03-11.
- **Turns:** 2,571 (871 journalist, 1,487 official, 190 moderator, 23 unknown). Officials'
  answers are often unlabelled in the source, so they are `official` with no name. Questions are
  unlabelled in the 2017-11, 2018-05 and 2018-08 transcripts.
- **Not ingested:** the 2020-03-11 decision release (`/news/`), the June 2020 "press briefing"
  transcript, and the Inflation/Monetary Policy Reports themselves.
- **Terms:** the Bank keeps copyright; non-commercial academic reuse is typically permitted.

### Reserve Bank of New Zealand (`rbnz`): blocked
- **What was tried:** a feasibility check only. robots.txt returned 200 and allows our client.
  The first content page returned **HTTP 403 "Website unavailable"**, and the check stopped
  there.
- **Cause:** the client. The same page loads in a browser on the same connection.
- **Licensing:** robots.txt also declares `Content-Signal: ai-train=no, use=reference`. Check
  their terms before training models on this text.
- **Unverified expectations:**
  - OCR decision releases, 7–8 a year, plus quarterly Monetary Policy Statements;
  - Summary Records of the MPC from 2019;
  - one unscheduled decision, 2020-03-16.

## Speech and sentence corpora

| File | Source | Contents | Notes |
|---|---|---|---|
| `bis_speeches.parquet` | BIS central bankers' speeches, bulk download | 20,878 speeches, 1996-09 to 2026-09, full text | Noncommercial use. 43 year typos corrected (`date_corrected`), 29 flagged (`date_suspect`), 35 duplicate texts flagged. No `bank` column yet: the institution is only named in `description`. |
| `wcb_sentences.parquet` | World Central Banks (Hugging Face `gtfintechlab`) | 380,200 sentences from 3,453 minutes documents of 25 banks, to 2024 | CC BY-NC-SA 4.0. 239 documents flagged `dates_inconsistent`, mostly Bank of England. |
| `wcb_labeled.parquet` | WCB per-bank labelled sets | 25,000 hand-labelled sentences × 3 published splits | Labels: stance, temporal, certainty. |

## Known caveats across banks

- **Two dates per meeting.** `decision_date` is the meeting's last day.
  `announcement_date` can be a day later: for example Norges Bank, and the Fed's 2020-03-02
  meeting, announced on 03-03.
- **Different documents per bank.** Document types are not equivalent across banks. A
  "minutes" row can be:
  - full minutes (Fed, BoJ, RBI, Banxico);
  - an account (ECB);
  - a summary (BoJ Summary of Opinions, SNB);
  - an assessment (Norges Bank);
  - a vote paragraph (BoK).

  Filter on `doc_subtype` when comparing banks.
- **Short texts.** Flagged documents (`short_text`, `parse_warning`, `date_mismatch`,
  `no_release_date`) are kept, not dropped.
- **Licences.** Bank documents are public with attribution. The Bank of England keeps copyright
  and typically permits non-commercial academic reuse. BIS and WCB are noncommercial only. RBNZ
  opts out of AI training.

## Macro data

Design: [`macro_data_schema.md`](macro_data_schema.md). Code: `src/cb_nlp/ingest/macro/`.
Fetch with `uv run python -m cb_nlp.ingest.macro`, build with
`uv run python -m cb_nlp.ingest.macro.build`. Raw files are in `data/raw/macro/` with their own
manifest; API keys come from `.env` and are redacted from everything stored.

| Table | Rows | Contents |
|---|---:|---|
| `macro_series` | 29 | one row per series: source, code, frequency, units, seasonal adjustment |
| `macro_series_roles` | 17 | the role a bank gives a series (`target`, `preferred_core`, `watched`), with dates and citations |
| `macro_observations` | 41,092 | values by period and vintage; `known_from` is the first date a value was public |
| `macro_releases` | 133 | Statistics Canada release dates |
| `meeting_macro` | 2,740 | for each Fed, ECB and BoC meeting, the latest value of each series known before the announcement |

| Economy | Headline | Core | Vintages |
|---|---|---|---|
| US | CPI, PCE (FRED) | core CPI, core PCE | ALFRED, all six series |
| Canada | CPI (Statistics Canada) | CPIX (preferred to 2016), CPI-trim and CPI-median (from 2017) | headline from OECD revision editions; core none |
| Euro area | HICP, geo EA (Eurostat) | HICP excluding energy, food, alcohol and tobacco | headline from the ECB Real-Time Database; core none |

- **Roles:** PCE is the Fed's target; CPI is `watched`. HICP is the ECB's target; core HICP is
  `watched`. CPI-common is not included.
- **Approximate dates (flagged `known_from_approx`):** core series without vintages use release
  lags (Canada 23 days, euro area 4 days); OECD editions count from the first day of the next
  month; Canadian release dates before 2007 use the lag rule.
- **Same-day releases** are excluded from `meeting_macro` and flagged.
- **Revisions:** at Fed meetings the as-known core PCE inflation differs from today's figure by
  0.14 pp on average (up to 0.66); ECB headline HICP 0.03 (up to 0.29); Canadian CPI is
  essentially unrevised.
