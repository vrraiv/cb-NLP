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
| Bank of England (`boe`) | Complete | 104 | 211 | none |
| Reserve Bank of New Zealand (`rbnz`) | **Blocked** | – | – | Firewall 403 to our client; feasibility check only |
| BIS central bankers' speeches | Complete | – | 20,878 speeches | No `bank` column yet |
| WCB (World Central Banks) | Complete | – | 380,200 sentences | Corpus as published; ends 2024 |

**Totals:**
- 11 banks with 1,034 meetings;
- 2,558 documents, about 61 million characters;
- 17,520 press-conference speaker turns (RBI 5,764, Fed 5,307, BoE 2,631, ECB 2,496, RBA 1,289,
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
  - never retries or works around 403 or challenge pages;
  - retries a 429 only after the wait the server asks for, and reports it as blocked when that
    is over a minute;
  - keeps to published quotas: the OECD API allows 60 downloads an hour, so `sdmx.oecd.org`
    gets one request a minute, and a 429 there is retried once, an hour later.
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
- **Account release dates** come from the accounts listing (21 to 43 days after the meeting,
  median 28). Until parser version 3 (2026-12-08), the 41 accounts of 2017-04 to 2022-04 took
  the meeting date from the page subtitle instead, which would have let an account count
  toward a decision taken before it was published (the account of 12 March 2020 toward the
  decision of 18 March). The label files `llm_labels_run1.csv` and `..._run2.csv` were
  exported before the fix and still carry the meeting date for those accounts' sentences.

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
- **Release dates:** 9 minutes have no release date in `documents` because the page metadata
  is wrong (the creation date is the meeting date or earlier): 2016-02-02, 2016-12-06,
  2017-08-01, 2019-04-02, 2021-04-06, 2021-06-01, 2021-07-06, 2021-09-07, 2024-08-06. No
  other page on the RBA site gives their date. `doc_roles` and `segments` use the meeting
  date plus 14 days for them, flagged `release_date_inferred`: 113 of the other 114 minutes
  came out exactly 14 days after the meeting (the exception is the March 2020 emergency
  meeting, 12 days).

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
| Statement | `joint_decision_release` | 1 | 2020-03 | 2020-03 | 8,284 | HTML |
| Press conference | `press_briefing_transcript` | 1 | 2020-06 | 2020-06 | 45,398 | PDF |

- **Meeting list:** 104 meetings from the site's sitemap; dates are read from each page, never the
  URL. Matches the Bank's own voting history (`mpcvoting.xlsx`, kept in the raw store) meeting for
  meeting.
- **Unscheduled:** 2020-03-10 (announced 03-11) and 2020-03-19.
- **Dates:** from August 2015 the summary and minutes are one release, the day after the meeting
  ends. Before that the decision came the day after the meeting and the minutes two weeks later.
  The May 2015 decision was published on 11 May, after the general election.
- **Expected-empty cells:** the split pre-August-2015 subtypes; press conferences only at
  Inflation Report / Monetary Policy Report meetings (Feb/May/Aug/Nov to 2025, Feb/Apr/Jul/Nov in
  2026) and on 2020-03-11. `joint_decision_release` is expected only for 2020-03-10 and
  `press_briefing_transcript` only for 2020-06-17.
- **Joint decision release:** the decision of the special meeting ending 2020-03-10 was
  announced on 2020-03-11 in a news release of the Bank's three policy committees (MPC, FPC,
  PRC). It is kept whole, so it also contains the countercyclical capital buffer and
  supervisory sections, which are not monetary policy.
- **Press briefing:** after the June 2020 meeting (not a report meeting) the Bank held a press
  briefing on 2020-06-18 and published the transcript. There are no opening remarks and no
  report. It is the only press-conference text for that meeting.
- **Turns:** 2,631 (894 journalist, 1,524 official, 190 moderator, 23 unknown). Officials'
  answers are often unlabelled in the source, so they are `official` with no name. Questions are
  unlabelled in the 2017-11, 2018-05 and 2018-08 transcripts.
- **Not ingested:** the Inflation/Monetary Policy Reports themselves.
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
| `macro_series` | 59 | one row per series: source, code, frequency, units, seasonal adjustment |
| `macro_series_roles` | 17 | the role a bank gives a series (`target`, `preferred_core`, `watched`), with dates and citations |
| `macro_observations` | 92,983 | values by period and vintage; `known_from` is the first date a value was public |
| `macro_releases` | 133 | Statistics Canada release dates |
| `meeting_macro` | 5,630 | for each meeting of the 10 banks other than the RBI, the latest value of each own-economy series known before the announcement; `chg_6m_pp` is the 6-month change of a rate series in points |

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
- **Unemployment and real GDP, 10 economies** (`<economy>.unemp.rate.stes`,
  `<economy>.gdp.real.stes`): every monthly edition of the OECD revisions database
  (`DSD_STES_REVISIONS`), reference periods from 2005, one file per economy
  (`uv run python -m cb_nlp.ingest.macro oecd`: 10 of the API's 60 downloads an hour).
  Unemployment is monthly (Switzerland quarterly) in % of the labour force; GDP is quarterly,
  volume in national currency. The euro area is EA19 in editions 2015-02 to 2023-03 and EA20
  from 2023-04 (the first edition is 2015-02, so the ECB's January 2015 meeting has no row).
  No India: no unemployment and no GDP editions after 2015.
  - **Staleness.** With the edition rule, the latest unemployment month at a meeting starts
    about 3 to 3.5 months before it (Switzerland 8.6) and the latest GDP quarter about 6.5 to
    7.6 months before, roughly one month and one quarter older than what the bank saw.
  - **Growth across benchmark revisions.** An edition carries the whole history and a row is
    stored only when a value changes, so a meeting's as-of slice is the content of one edition
    and growth is taken inside it whatever the regime labels (checked against the raw editions
    at every meeting: one difference in 5,764 values, a Swiss quarter one edition dropped).
    This fills GDP growth at 4 meetings (Banxico 2017-12-14, ECB 2017-09-07 and 2017-10-26,
    SNB 2016-03-17) that the label check left null.
  - **Interpolation.** A single missing month of a monthly rate series is the mean of its two
    neighbours, flagged `chg_6m_interpolated`: only US unemployment for October 2025 (never
    published), used once (the Fed's 2026-06-17 meeting).
  - **CPI is not taken from these editions**: the OECD stopped updating it for Japan
    (2021-06), Mexico (2024-07), the euro area, Switzerland and Norway (2025-12), in its prices
    dataflow too.
- **Headline CPI inflation, 10 economies** (`<economy>.cpi.headline.bis`): the BIS long CPI
  series, year-on-year change (`WS_LONG_CPI`, unit 771), monthly, one request
  (`uv run python -m cb_nlp.ingest.macro bis_cpi`). Latest values only: `known_from` is the
  period end plus 30 days (flagged approximate), later than every one of these economies
  publishes; headline CPI is rarely revised. The latest month at a meeting starts about 2.5
  months before it. Australia is read as quarterly (the BIS repeats each quarter over its
  months) with the lag from the quarter's end.
- **Same-day releases** are excluded from `meeting_macro` and flagged.
- **Revisions:** at Fed meetings the as-known core PCE inflation differs from today's figure by
  0.14 pp on average (up to 0.66); ECB headline HICP 0.03 (up to 0.29); Canadian CPI is
  essentially unrevised.

## Normalised tables

Built from `documents` and `pressconf_turns`; `documents.text` is never changed. See
`docs/nlp_plan.md` (stage 1) and `docs/labelling_codebook.md`.

```bash
uv run python -m cb_nlp.normalize.segments   # ~1 minute -> segments.parquet, doc_roles.parquet
uv run python -m cb_nlp.normalize.sample     # -> data/labels/hand_sample_v0.2.csv
uv run python -m cb_nlp.ingest.macro.policy_rates     # fetch daily policy rates
uv run python -m cb_nlp.normalize.policy_decisions    # -> policy_rates.parquet, policy_decisions.parquet
```

### `doc_roles` (2,558 rows, one per document)

Maps each `doc_subtype` to a role that is comparable across banks (`src/cb_nlp/normalize/roles.py`).

| Column | Meaning |
|---|---|
| `doc_role` | `decision_text`, `deliberation_text`, `pressconf_text`, `other`, or `split` |
| `role_rank` | 1 = preferred among alternatives for the same meeting and role |
| `classifiable` | False for Bank of Korea one-line decisions (53) and vote summaries (70) |
| `canonical` | The one document used per meeting and role |
| `in_scope_v1` | Statements and minutes; press conferences are outside version 1 |
| `release_date`, `release_date_inferred` | The document's release date; inferred (True) for 9 RBA minutes, as the meeting date plus 14 days |

- **Bank of England** `mp_summary_minutes` is `split`: the summary is decision text and the
  minutes are deliberation text, assigned per sentence.
- **Banco de México**: the English version is canonical when it exists (70 meetings), the
  Spanish one otherwise (27 statements, 26 minutes).
- **RBI**: the MPC resolution is canonical from 2016-10; the Governor's statement before that
  (12 meetings). Regulatory statements are `other`.
- **Bank of Japan**: minutes are canonical; the Summary of Opinions is rank 2. The Summary is
  published about a week after the meeting and the minutes after the next one, so which to
  use for prediction is an open decision.
- **Bank of England** `joint_decision_release` (one document, 2020-03-11) is `decision_text`
  rank 1: it is the canonical decision text of the special meeting of 2020-03-10, whose
  minutes have no summary part. `press_briefing_transcript` (one document, June 2020) is
  `pressconf_text` rank 1. The minutes of the special meetings of March 2020 have no summary
  part (2020-03-10) or start after it (2020-03-25), and are split accordingly.
- 981 of 1,034 meetings have a canonical decision text. The other 53 are Bank of Korea
  meetings before 2020-07 where only the one-line decision exists.

### `segments` (434,431 rows, one per sentence)

| Column | Meaning |
|---|---|
| `segment_id` | `{doc_id}_p{paragraph}_s{sentence}` |
| `char_start`, `char_end` | Offsets into `documents.text`; the slice reproduces `text` exactly |
| `seg_type` | `text`, `heading`, `attendance`, `vote`, `admin`, `footnote`, `table`, `caption`, `annex`, `fragment` |
| `heading` | Nearest heading above the sentence |
| `section`, `member` | Part of the minutes (Fed, BoE, BoJ, RBI; see below) and, in RBI minutes, whose statement it is |
| `doc_role`, `role_rank`, `canonical`, `in_scope_v1` | From `doc_roles`; role is per sentence for BoE |
| `speaker_role` | Press conferences only: `official`, `journalist`, `moderator`, `unknown` |
| `labelable` | Prose of 40 to 1,200 characters, classifiable document, not a journalist or moderator, not in a reprinted document or page footnote |
| `in_wcb`, `in_wcb_labeled` | Also in the WCB sentence corpus / among its 25,000 hand labels |
| `doc_sha256`, `segmenter_version` | For keeping labels valid across rebuilds |

| | Sentences |
|---|---:|
| All | 434,431 |
| Labelable | 329,122 |
| Labelable, statements and minutes | 248,434 (decision 37,170; deliberation 211,264) |
| of which canonical documents | 202,507 |
| of which Spanish | 43,646 (8,711 in canonical documents) |
| Among the WCB hand labels (exclude from evaluation) | 6,969 |

- **Share of prose.** In statements and minutes, 94% of characters are in `text` segments. By
  sentence count: text 85%, headings 6%, attendance 4%, tables 1.4%, annex 1%, the rest
  under 1% each.
- **Agreement with the WCB splitter.** WCB sentences from 2015 on that reappear verbatim (case
  and punctuation ignored) in our segments: BoC 100%, RBA 100%, ECB 99%, BoE 94%, Fed 94%,
  SNB 94%, Banxico 91%, BoJ 89%, RBI 81%. Bank of Korea is 4% because WCB used the full
  minutes, which we do not have.

Sections of the minutes (`src/cb_nlp/normalize/sections/`, 2026-12-06):

`section` says which part of the minutes a sentence sits in, for the four banks whose minutes
have a staff part and a members' part. It is missing for every other document. The rules work
on the document text, because section titles are mostly glued to the paragraph after them and
are not detected as headings. Labelable sentences per section:

| Section | Fed minutes | BoE minutes | BoJ minutes | BoJ opinions | RBI minutes |
|---|---:|---:|---:|---:|---:|
| `front_matter` (title, attendance, organisational items) | 1,124 | 252 | 379 | 153 | 503 |
| `summary` (the Monetary Policy Summary) | | 2,999 | | | |
| `staff_review` (staff reports and forecast) | 11,715 | 10,607 | 7,396 | | |
| `discussion` (members on the economy) | 5,136 | 437 | 8,793 | 2,378 | |
| `policy_discussion` (members on policy) | 1,899 | 6,329 | 4,764 | 2,253 | |
| `government` (government representatives) | | | 1,693 | 708 | |
| `member_statement` (one member's statement) | | | | | 12,298 |
| `decision` (decision, vote, dissents) | 2,013 | 644 | 2,062 | | 6 |
| `other` (special topics) | 1,490 | | 675 | 11 | |
| `annex` (a reprinted document), not labelable | 2,121 | | 63 | | 4,556 |
| `footnote` (page footnotes), not labelable | | | 160 | | |

- **Reprints are left out of the labelable set** (6,900 sentences, all in canonical
  documents). Fed minutes reprint the statement, the directive and a few other texts (2,121
  sentences). Before the four minutes below were parsed again, 1,363 of these were the
  statement, all found word for word in the statement document, and 602 the directive, which
  has no document of its own in the corpus and so is not classified anywhere. RBI minutes
  reprint the resolution: 4,548 of 4,556 sentences are word for word in the `mpc_resolution`
  document. Bank of Japan: the 63 are the statement in three minutes whose "Attachment" line
  starts with a page number.
- **`member`** is the member's name for `member_statement` sentences: 22 members, honorifics
  removed. Every one of the 62 minutes has six named statements.
- **Bank of England: `policy_discussion` is everything under "The immediate policy decision".**
  That heading covers a recap of the outlook as well as the policy debate. Only 34 of 104
  documents mark where one ends ("The Committee turned to its immediate policy decision.");
  in those, 1,589 labelable sentences come before the mark and 691 after, so most of the
  section is recap. Splitting at the mark would make the sections mean different things in
  different years, so it is not done.
- **Bank of England: `staff_review` is not a staff report.** It is the minutes' own review of
  the data ("The international economy", "Demand and output", ...), half of the labelable
  minutes, and it blends in Committee discussion. Do not drop it with the Fed's and the Bank
  of Japan's staff text. From 2025-11 the minutes have a new layout ("The Committee's
  discussions", "MPC members' views"), so the shares of `staff_review`, `discussion` and
  `policy_discussion` are not comparable before and after.
- **Bank of England: the minutes restate the summary** in the past tense: 52% of summary
  sentences have a near copy in the minutes (word-sequence ratio of 0.8 or more), 67 an
  exact one. Both are kept; the summary is decision text and the minutes deliberation text.
- **Fed:** paragraphs under "Committee Policy Action" are `decision`. `policy_discussion`
  starts at "In their consideration of monetary policy at this meeting, participants ..." and
  runs to the end of the participants' part. Organisational items in January and notation
  votes are `front_matter`.
- **Bank of Japan:** discussions of the statement and of the Outlook Report are
  `policy_discussion` up to the point where a proposal is put to a vote, and `decision` after.
- **Checked** by the agents that wrote the rules, on 25 random labelable sentences per
  section and the first and last three sentences of each section in five documents: no
  sentence under the wrong marker for BoJ and RBI; 2 of 175 for the Fed. The Bank of England
  sample (none under the wrong marker) was drawn with the split at the mark switched on,
  which is not the mapping used here. Read by Claude agents, not by a person. Only the Fed
  and RBI rules have a unit test.
- **Fixed along the way.** "Participants' Views on Current Conditions and the Economic Outlook"
  was typed `attendance`, so 8,004 Fed sentences carried "Staff Economic Outlook" as their
  heading, and 53 sentences that begin "Participants ..." were not labelable. The Bank of
  England minutes of 2015-09 were split at a page header: 24 sentences move from decision text
  to deliberation text.
- **Source text parsed again** (2026-12-06; `documents.text` changed for 88 documents, all
  other documents byte for byte the same; parser versions Fed 2, RBI 2, Bank of Japan 3):
  - Fed minutes of 2016-09-21 and 2017-06-14 stopped at the footnote of a reprinted document
    (17,486 and 10,944 characters; now 70,255 and 56,136). Those of 2015-01-28 and 2016-01-27
    lacked the directive and statement, which are quoted without paragraph tags; 2017-02-01
    gained two secretary's notes for the same reason.
  - RBI minutes of 2019-10-04 and 2026-08-05 each lacked one "Statement by ..." heading.
  - 81 Bank of Japan minutes: a paragraph break before a numbered section title that followed
    other text on the same line (107 breaks; no other character changed). The first
    sentences of the staff review are no longer read as part of the attendance list.
  - Sentence ids after the changed point shift in those documents. Three hand-sample rows
    (items 68, 77, 82) were re-keyed to the same sentences.

Trailers and name lines:

- **Bank of Canada trailer.** Statements end with a block headed "Information note" (next
  announcement date, next MPR, operational notices). Every segment from that line to the end
  of the document is `admin`: 80 sentences that were labelable, 33 of them the footnotes and
  two market notices appended to the statement of 2025-01-29.
- **Bank of England "Notes to Editors".** In the seven 2015 decision notices everything after
  that line is `admin` (30 sentences).
- **Person and post.** A line that is one name and a post ("Dr. X Y, Subgobernador.") is
  `attendance`: 1,010 lines in Banco de México minutes, Spanish and English.
- **Other trailers and closing lines** (2026-12-06). 5,447 more sentences leave the labelable
  set (3,902 in canonical documents):

  | Bank | What | New `seg_type` | Were labelable |
  |---|---|---|---:|
  | Bank of Japan | Minutes: the meeting's statement and its annexes, reprinted from "Attachment" to the end. 93% of these sentences are word for word in the statement document | `annex` (new type) | 2,928 |
  | RBI | Endnotes after the "Press Release: 2025-2026/62" line, in statements (1,578), minutes (209) and resolutions (9) | `footnote` | 1,796 |
  | Fed | Minutes: "The meeting adjourned at ...", "By notation vote completed on ..." | `admin` | 190 |
  | Bank of England | Minutes: lists of those present, "... was present as the Treasury representative." | `attendance` | 185 |
  | ECB | Accounts: starred notes to the list of those present | `footnote` | 153 |
  | ECB | Decisions: "The President of the ECB will comment ... at a press conference ..." | `admin` | 93 |
  | Norges Bank | "New forecasts have not been prepared for this meeting.", the title line of the introductory statement | `admin` | 54 |
  | Bank of Japan | Lists of three or more names ("Mr. ADACHI Seiji Mr. NAKAMURA Toyoaki ...") | `attendance` | 29 |
  | SNB | "More detailed information on the monetary policy decision can be found in ..." | `admin` | 19 |

  The RBI endnotes are sentences of fact that back the Governor's statement ("GST revenues
  rose by 4.6 per cent ..."). They are left out because they are notes, not the statement; to
  keep them, remove the `("rbi", None)` entry from `segments._TRAILERS` and rebuild.

- **Banco de México non-prose** (`segments._banxico_kind`, 2026-12-06). The general rules
  read these lines as prose, so Banco de México documents get rules of their own. They change
  `seg_type` on 3,997 segments, take 1,830 sentences out of the labelable set (955 of them in
  canonical documents) and add none. No other bank's rows change.

  | Kind of line | New `seg_type` | Segments | Were labelable |
  |---|---|---:|---:|
  | Caption remnant: unit line ("Variaciones porcentuales trimestrales, a. e."), tail of a wrapped title, "Nota:", "Fuente:", footnote ("3/ Ver Nota Metodológica ...") | `caption` | 1,768 | 690 |
  | The two lines of the document title; a section title after its number ("2.2.1.") | `heading` | 1,470 | 691 |
  | Place and date lines ("Fecha de la sesión de la Junta de Gobierno: ...") | `admin` | 330 | 228 |
  | Letter-spaced text from rotated or overprinted tables ("S e r v ic e s H o u s in g"); a row that ends in three or more numbers | `table` | 199 | 97 |
  | Name and post with a hyphenated surname ("Jonathan Ernest Heath-Constable, Deputy Governor.") | `attendance` | 128 | 124 |
  | Single letters of a rotated table that had counted as headings ("S", "1 u") | `fragment` | 102 | 0 |

  `heading` changes on 31,883 Banco de México sentences: they now carry their section title
  ("Política monetaria y mercados financieros internacionales") where they carried "ANEXO",
  a chart title or a stray letter. The document title is a `heading` but is not carried. In
  the statements that hold a forecast table, no labelable sentence is left between the first
  and last row of the table.

Known limits of this version:

- Banco de México: a few dozen labelable sentences are still cut off or garbled by the PDF
  layout (a sentence that stops at a column break, three rows of an overprinted table).
  The Spanish minutes from 2021 lose the "ti" ligature in their title line ("polí ca").

- `seg_type` is rule-based. Footnotes that read like sentences (Bank of Japan "1 English
  translation prepared by ...") still count as `text`.
- Lines broken mid-sentence in Bank of Japan PDFs produce a few truncated sentences. One
  document wrapped at a fixed width (`boe_mp_summary_minutes_20211102`) is detected and its
  sentences rejoined; they contain line breaks.
- In PDF sources the title is glued to the opening sentence (SNB, Norges Bank, BoE).
- Dropped "ti" ligatures ("polí ca") affect under 0.5% of Spanish Banxico sentences and
  0.02% of English ones.
- Per-bank sections (staff review, members' discussion, decision paragraph) are not tagged
  yet; `heading` carries the raw heading for that step.
- 5,816 press-conference sentences have `speaker_role = unknown` (speaker lines and 32 turns
  that could not be located) and are not labelable.
- 71 segments exceed 1,200 characters (mostly Bank of Japan name lists) and are not labelable.

### `segments_translated` (one row per translated segment and model)

English machine translations of Spanish segments, made locally by two models. `segments` and
`documents` are never changed: the Spanish stays in `segments.text`.

| Model | Rows | Covers | Code |
|---|---:|---|---|
| `facebook/nllb-200-distilled-600M` (CC-BY-NC-4.0, non-commercial), pinned revision | 45,919 | all Spanish prose | `src/cb_nlp/normalize/translate.py` |
| `hf.co/tencent/Hy-MT2-7B-GGUF:Q4_K_M` (Apache-2.0), through Ollama | 8,923 | canonical sentences that were labelable when it ran; 8,711 still are | `src/cb_nlp/normalize/translate_ollama.py` |

```bash
uv sync --extra transformers                             # PyTorch (GPU build) and transformers
uv run --extra transformers python -m cb_nlp.normalize.translate --dry-run          # counts only
uv run --extra transformers python -m cb_nlp.normalize.translate --all-documents    # all Spanish prose
uv run python -m cb_nlp.normalize.translate_ollama --dry-run     # Hy-MT2; Ollama must be running
uv run python -m cb_nlp.normalize.translate_ollama               # canonical, labelable sentences
```

| Column | Meaning |
|---|---|
| `segment_id`, `doc_id`, `doc_sha256`, `char_start`, `char_end` | As in `segments` |
| `source_language` | `es` |
| `text_source` | The Spanish sentence that was translated |
| `text_en` | The translation as the model wrote it (the glossary is applied on reading) |
| `model_name`, `model_revision` | Hugging Face model and commit hash, or Ollama model name and digest |
| `translator_version` | Version of the splitting and generation settings |
| `n_pieces` | More than 1 if the sentence was over 256 tokens and was translated in clauses |
| `output_truncated` | True if the output reached the length cap (should be 0) |

- Translation is per sentence, so offsets and `segment_id` carry over. Long sentences are cut
  at `;`, `:`, `,` and never truncated.
- The run is resumable: a segment is skipped when a row exists for the same model, revision
  and version and its source text is unchanged.
- The model is read from the local cache only; `--allow-download` is needed to fetch it.
- Later stages read English through `translate.english_text(segments)`: the original for
  English segments, a translation with `translated = True` for translated ones, and a
  missing value (never the Spanish) where there is no usable translation. Columns: `text_en`,
  `translated`, `text_en_raw` (the model's output), `model_name`, `suspect`.
- **Which model.** For each segment `english_text` takes the first model in
  `translate.PREFERRED_MODELS` that has a usable translation: Hy-MT2, then NLLB. Result on the
  current tables: 8,923 segments from Hy-MT2 (every canonical, labelable sentence and 212
  lines since retagged as non-prose), 36,980
  from NLLB, 16 with no usable translation.
- **Suspect translations.** `translate.suspect` rejects a translation that was cut at the
  length cap, is more than 1.5 times as long as the Spanish, uses EU legal wording where the
  Spanish has none ("The Commission shall adopt implementing acts"), or repeats four words four
  times. NLLB: 22 of 45,919 (12 too long, 8 EU wording, 2 cut). Hy-MT2: 0 of 8,923. The 16
  rejected segments that no other model covers are all in non-canonical documents.
- **Hy-MT2 run.** One request per sentence, context 2,048 tokens, the model card's sampling
  settings with a fixed seed. The prompt lists Banco de México's English for the terms that
  occur in the sentence (`translate_ollama.TERMS`, 21 entries), so the glossary changes only 4
  of its 8,923 sentences. The seed does not make the run repeatable: 14 of 153 Spanish
  sentences that occur more than once got two different translations. The client unloads the
  model every 64 requests because Ollama's prompt cache otherwise grows to 8 GB of RAM, and
  it talks to `127.0.0.1`, not `localhost`, which costs 2 seconds per request on Windows.
- **Comparison of the two models** on the 8,923 sentences both translated, before 212 of
  them were retagged as non-prose (2026-12-06; read
  by Claude, not by a person). Counts over all sentences:

  | Check | NLLB + glossary | Hy-MT2 |
  |---|---:|---:|
  | "holgura" (278 sentences) not rendered as "slack" | 109 | 0 |
  | "peso" the currency rendered as "weight" (185 sentences) | 32 | 3 |
  | "primera quincena" rendered as "15 months" or "quarter" (86 sentences) | 42 | 0 |
  | Risk-list items ("Al alza, que ...", 126 sentences) with the direction lost or garbled | 12 | 0 |
  | Invented text or EU legal wording | 5 | 0 |
  | Repetition loop | 1 | 0 |
  | Wrong number | 0 | 1 (202 thousand as 220,000) |
  | Invented name ("Uno" as "The IMF") | 0 | 1 |

  A stratified random sample of 140 sentences (strata by how much the two translations
  differ; 40, 40 and 60 sentences) was read against the Spanish. Errors that would change a
  codebook label: NLLB 4, Hy-MT2 1, which is 0.5% of sentences for each after weighting (95%
  interval 0.4% to 4.0% and 0.2% to 4.1%). Any error of meaning, including ones that leave
  the label unchanged: NLLB 11% (6% to 18%), Hy-MT2 8% (4% to 15%). The sample cannot
  separate the models; the counts above can. Two Hy-MT2 faults came from the prompt and were
  fixed by re-translating 290 sentences: "postura fiscal" and "postura ... en materia
  comercial" had come out as "monetary policy stance" (7 sentences), and "Al alza, que ..."
  as "Rising prices could lead to ..." (upside kept in 57 of 101 sentences before, 101 after).
  The counts and rates above describe the table after that fix. Hy-MT2 also writes
  "headline inflation" for a plain "la inflación" in 10 sentences, which is harmless.
- **Glossary.** `english_text` rewrites 16 terms to Banco de México's own English
  (`src/cb_nlp/normalize/glossary.py`): 6,974 of the 45,919 NLLB sentences change, and the model's
  output is returned alongside in `text_en_raw`. A term is rewritten only when the Spanish
  sentence has it and the counts match. Share of sentences with the Spanish term whose English
  has Banco de México's term, before and after: core 0% to 99%, non-core 0% to 98%, output
  gap 0% to 99%, pass-through 0% to 92%, easing 13% to 94%, balance of risks 42% to 98%,
  stance 69% to 98%, headline inflation 0% to 76%, slack 3% to 62%, goods (not
  "commodities") 34% to 79%, overnight rate 0% to 38%. The rest are renderings too varied to
  rewrite safely ("holgura" as "gap", "wide", "relaxation").
- **Memory.** The translator caps PyTorch at the free dedicated GPU memory less 1 GB and
  halves a batch that does not fit. Without the cap the first run spilled into shared GPU
  memory (system RAM): 28 GB committed by one process.
- Against Banco de México's own English on 500 sentences of the bilingual documents (from
  2018-05), character n-gram F-score: NLLB 0.719, NLLB with glossary 0.727, Hy-MT2 0.715;
  numbers equal to the reference in 96.8%, 96.8% and 97.0%. A tie on wording.

### `segment_scores` (329,117 rows, one per labelable sentence)

Stance, forward-looking and certainty for every labelable sentence
(`src/cb_nlp/classify/`). Translated sentences are scored on their English
(`translate.english_text`); 5 labelable Spanish sentences with no usable translation get no
row.

```bash
uv run python -m cb_nlp.classify.baseline --leave-one-bank-out                    # n-gram floor
uv run --extra transformers python -m cb_nlp.classify.encoder --seed 5768          # one model
uv run --extra transformers python -m cb_nlp.classify.encoder --leave-out bank_of_india
uv run --extra transformers python -m cb_nlp.classify.score                        # this table
```

| Column | Meaning |
|---|---|
| `segment_id`, `translated` | As in `segments`; whether the English is a translation |
| `p_stance_hawkish`, `p_stance_dovish`, `p_stance_neutral`, `p_stance_irrelevant` | Calibrated probabilities |
| `stance_score` | `p_stance_hawkish - p_stance_dovish`, from -1 to +1 |
| `p_temporal_*`, `p_certainty_*` | Calibrated probabilities of the other two tasks |
| `stance`, `temporal`, `certainty` | The most probable class |
| `scorer` | Encoder, the three WCB splits and the scorer version |

- **Model.** `FacebookAI/roberta-base` (MIT, commit `e2da8e2f`), one encoder with a linear head
  per task on the mean of its token vectors, fine-tuned for 4 epochs on the WCB hand labels
  (25,000 sentences of 25 banks' minutes, lower-cased). One model per published split (seeds
  5768, 78516, 944601), each kept at its best validation epoch and calibrated by one
  temperature per task fitted on its validation split. The table averages the three models'
  probabilities. Weights are in `models/stance/` (not in git). **The weights inherit WCB's
  licence: non-commercial use only.**
- **Chosen over `answerdotai/ModernBERT-base`** on mean validation macro-F1 over the three
  tasks: 0.787 against 0.776.
- **Test-split macro-F1**, mean of the three splits (n-gram baseline in brackets): stance 0.719
  (0.623), forward-looking 0.864 (0.830), certainty 0.778 (0.741). Standard error from the
  test sample about 0.010; spread across the three splits 0.004. For reference, always
  predicting the most common stance class scores 0.13 and guessing in the class proportions
  0.25.
- **Errors that matter for the signal.** On one test split, 12.7% of sentences with a stance
  were given the opposite one (hawkish 198 times called dovish, dovish 101 times called
  hawkish); the rest of the errors involve `neutral`, which only shrinks the signal toward 0.
- **A bank the model has not seen.** Trained on 24 banks and tested on all 1,000 sentences of
  the 25th: stance 0.663 over all 25 banks (0.539 to 0.782), 0.677 over our ten. The cost of
  not seeing a bank, measured on the same bank (its 450 test sentences in-sample against its
  1,000 held out): 0.012 on average over our ten banks, not distinguishable from zero; RBI
  0.068 (standard error 0.028) is the one clear case. Norges Bank, which WCB does not cover,
  should be read like a held-out bank (about 0.68).
- **Calibration.** Expected calibration error of stance, against the value a perfectly
  calibrated model would show on the same number of sentences (0.033 at 1,000): at that floor
  for seven of our ten banks held out, slightly above for BoJ (0.063) and Banxico (0.067),
  and well above for RBI (0.127; in-sample 0.086). On held-out RBI sentences the model is
  right 67% of the time when it is 80-90% sure, and 80% when it is 90-100% sure.
- **Level and movement on held-out banks.** Mean `stance_score` minus mean true label
  (hawkish +1, dovish -1): -0.08 (BoK, BoC) to +0.08 (Fed, BoJ). A constant level difference
  drops out when each bank's series is standardised on its own, as the cross-bank measure
  does. Correlation of yearly means with the true labels: 0.82 on average, RBI 0.28 (9 years).
- **Face validity on our corpus** (not a test: the decision is announced in the same text).
  Mean `stance_score` of the canonical decision text: cut -0.20, hold -0.07, hike +0.29 (124,
  675 and 168 meetings); of the minutes: -0.18, -0.06, +0.14. Banco de México minutes of 2018
  score 0.113 translated and 0.110 in English.
- **Not checked on our text.** WCB is minutes only and the hand sample has no stance field, so
  stance on decision statements is unvalidated until the outcome test (`docs/nlp_plan.md`,
  stage 3). The 6,969 sentences that are WCB hand labels were in training; keep them out of
  any evaluation.

### `segment_rules` (329,117 rows, one per labelable sentence)

Codebook `subject` and `topic` from word lists (`src/cb_nlp/classify/rules.py`, rules version
4), as a baseline for the classifiers to come. No `direction` and no `risk`: those depend on
the sense of the sentence. Translated sentences are read in English.

```bash
uv run python -m cb_nlp.classify.rules
```

| Column | Meaning |
|---|---|
| `subject`, `topic` | Codebook values |
| `n_inflation`, `n_activity`, `n_financial`, `n_labour`, `n_policy`, `n_other` | Terms of each topic found (each term counted once) |
| `no_term` | No term of any topic: `topic` is `other` and `subject` `none` |
| `own`, `foreign`, `other_central_bank` | Names found: the bank's own economy, any other economy or world market, another central bank |

- **Topic** is the topic with the most terms; ties go to the codebook order (inflation,
  activity, financial, labour, policy, other). Phrases that state a goal or name a publication
  ("inflation target", "price stability", "Inflation Report") count for policy and their words
  for nothing else. "Growth" after "wage", "credit", "employment" and the like does not count
  for activity, and "prices" after "house", "asset", "share" and the like counts for
  financial, not inflation.
- **Subject**: `none` for the bank's own policy (topic policy, no other central bank named);
  otherwise `both`, `global` or `domestic` from the names found, with a sentence that names no
  economy taken as domestic. Each bank has its own list of names (country, demonym, currency,
  the bank itself; the euro area and its member states for the ECB); abbreviations such as
  "US" and "UK" are matched in capitals only.
- **Canonical statements and minutes** (202,507 sentences): subject domestic 61%, none 20%,
  global 14%, both 5%; topic activity 27%, inflation 24%, financial 21%, policy 12%, other
  10%, labour 5%. Share global or both, by bank: Bank of Korea 32%, SNB and Banxico 26%,
  BoC and RBA 24% to 25%, BoJ 22%, BoE 18%, RBI 14%, ECB 13%, Fed 12%, Norges Bank 11%.
- **Against the hand labels.** On the first 56 hand-labelled sentences, the first version
  agreed on topic in 62% and on subject in 75% (standard error 0.06). Those 56 then guided the
  changes, so the final version's 77% and 70% on them overstate it; the hand labels still to
  come are the fair test. The disagreements are mostly the main clause: a word count cannot
  tell that "despite strong hiring, inflation eased" is about inflation, nor that a sentence
  naming no economy is about the foreign one of the paragraph before.
- **As a pre-filter it is not safe.** 8.8% of canonical statement and minutes sentences have no
  term of any topic. Read in a sample of 40 of them, 14 assess a variable that the sentence
  itself names ("Funding for firms generally remained readily available.", "Consumer
  uncertainty had come down") and 9 more assess something named only in the sentence before.
  Dropping them would lose about 5% of the sentences that carry an assessment. Use the flag
  to order work, not to drop sentences.
- **Bilateral exchange rates** that name the bank's own currency and another are `both`; the
  codebook makes them `domestic`.

### `data/labels/llm_labels_run1.csv` (5,000 rows, Claude labels by the codebook)

Training labels for the three signals the WCB labels do not cover (domestic economy, global
economy, risk), made with `src/cb_nlp/classify/llm_label.py` on 2026-12-07 under codebook 0.2
(prompt `c0e7dc9d81cd`). In git; the per-model answers and batch ids are in
`data/labels/llm/run1/` (the `.parquet` files there are not in git).

```bash
uv run --extra llm python -m cb_nlp.classify.llm_label --draw 5000
uv run --extra llm python -m cb_nlp.classify.llm_label --submit first:200 --part pilot --model claude-haiku-5-5
uv run --extra llm python -m cb_nlp.classify.llm_label --submit rest --part main --model claude-haiku-5-5
uv run --extra llm python -m cb_nlp.classify.llm_label --submit random:500 --part check --model claude-opus-5-5
uv run --extra llm python -m cb_nlp.classify.llm_label --submit unsure:claude-haiku-5-5 --part unsure --model claude-opus-5-5
uv run --extra llm python -m cb_nlp.classify.llm_label --collect --model claude-haiku-5-5
uv run --extra llm python -m cb_nlp.classify.llm_label --export claude-haiku-5-5 claude-opus-5-5
```

Credentials come from `ant auth login` (run under WSL here, read from Windows by setting
`ANTHROPIC_CONFIG_DIR` to `\wsl.localhost\Ubuntu\home\<user>\.config\anthropic`).

| Column | Meaning |
|---|---|
| `segment_id`, `doc_sha256`, `char_start`, `char_end` | Keys into `segments` and `documents` |
| `bank`, `doc_subtype`, `doc_role`, `release_date`, `translated`, `text` | The sentence as the model saw it (English; translated where the source is Spanish) |
| `weight` | Sentences in the corpus that this one stands for (its stratum's size over its sample size) |
| `subject`, `topic`, `direction`, `risk`, `risk_to` | The label |
| `unsure`, `note` | The model's own flag and one-line note |
| `source` | The model whose answer is the label |
| `<field>_haiku`, `<field>_opus` | Each model's answer, for audits (Opus only where it labelled the sentence) |
| `codebook_version`, `prompt` | Codebook and hash of the prompt |

- **Sample.** Canonical statements and minutes of the 11 banks, 2015 to 2026; each bank and
  document role gets a share proportional to the square root of its size (Banco de México
  minutes 586 sentences, Bank of Korea decisions 105). The 143 hand-sample sentences are never
  drawn. Seed 20261207.
- **Prompt.** The codebook itself (sections Unit through Choices made, and the clarifications)
  as a cached system prompt; one sentence per request with the sentences before and after, the
  bank and the document; answers held by a JSON schema to the codebook's values.
- **Models.** Claude Haiku 5.5 labelled all 5,000; Claude Opus 5.5 labelled a random 500 and
  every sentence Haiku marked unsure (1,741 in all). The label is Opus's answer where Haiku was
  unsure (1,393 sentences) and Haiku's elsewhere (3,607). Effort `medium`, Message Batches API.
- **Agreement of the two models.** On the random 500: subject 0.94, topic 0.94, direction 0.90,
  risk 0.96, all five fields 0.79 (standard error about 0.013). Where Haiku was sure: topic
  0.96, direction 0.95, all five 0.88; where it was unsure: 0.88, 0.79, 0.57. Hence Opus on the
  unsure ones. Agreement is not accuracy: both read the same codebook.
- **Accuracy** is measured on the hand labels made without seeing a model's answer (`TODO.md`,
  track B, step 2). On the first 56 hand labels, reviewed with the models' answers visible (so
  an upper bound), the three models matched all five fields on 68% of sentences.
- **Contents**, weighted to the corpus: subject domestic 55%, none 23%, global 17%, both 6%;
  topic activity 25%, inflation 22%, policy 20%, financial 18%, other 9%, labour 7%; direction
  none 42%, stronger 23%, weaker 20%, mixed 10%, unchanged 5%; risk none 88%, downside 5%,
  unspecified 4%, upside 3%, balanced 0.5%. 961 labels are still marked unsure; no label breaks
  the codebook's consistency rules.
- **Cost**: $0.60 for Haiku, $5.05 for Opus, $6.08 with the tests on the hand sample. Every
  request read the codebook from cache.

### `data/labels/llm_labels_run2.csv` (2,978 rows, Claude labels of risk sentences)

More risk examples for the classifier: run 1 had 587 sentences with a risk and 29 balanced
ones. Same codebook and prompt as run 1 (0.2, `c0e7dc9d81cd`), same columns; made on
2026-12-07; batch ids in `data/labels/llm/run2/`.

```bash
uv run --extra llm python -m cb_nlp.classify.llm_label --draw 3300 --risk-terms --run data/labels/llm/run2
uv run --extra llm python -m cb_nlp.classify.llm_label --submit rest --part main --model claude-haiku-5-5 --run data/labels/llm/run2
uv run --extra llm python -m cb_nlp.classify.llm_label --submit unsure:claude-haiku-5-5:1200 --part unsure --model claude-opus-5-5 --run data/labels/llm/run2
uv run --extra llm python -m cb_nlp.classify.llm_label --submit unsure:claude-haiku-5-5 --part unsure2 --model claude-opus-5-5 --run data/labels/llm/run2
uv run --extra llm python -m cb_nlp.classify.llm_label --export claude-haiku-5-5 claude-opus-5-5 --run data/labels/llm/run2 --csv data/labels/llm_labels_run2.csv
```

- **Sample.** Drawn like run 1 (square-root shares by bank and document role, seed 20261207)
  but only from sentences with a risk word (`llm_label.RISK_TERMS`: risk, uncertainty, could,
  might, scenario, upside, downside, vulnerable, tail, threat, "were to", "in the event", ...);
  Spanish sentences qualify by their English translation. 3,300 drawn, 2,978 kept (Spanish
  sentences whose translation lacks the words, or with no usable translation, dropped), from
  1,187 documents; none in run 1 or the hand
  sample. Picked on the words, not on the label: a label means what it means in run 1, but the
  file is not a sample of the corpus, so `weight` stands for the risk-word sentences only.
- **Models.** Haiku labelled all 2,978 and was unsure of 1,498 (50%, against 28% in run 1).
  Opus labelled all 1,498, in two parts (a random 1,200, then the other 298); the label is
  Opus's answer there and Haiku's elsewhere. On the 1,498 the two agree on risk 0.75, direction
  0.85, all five 0.49: these are the hard sentences, and Opus too marked 1,109 of them unsure.
- **Contents** (unweighted): risk none 42%, downside 20%, unspecified 19%, upside 14%, balanced
  4% (1,723 with a risk, 129 balanced); `risk_to` activity 713, inflation 679, financial 200,
  other 72, labour 59; direction none 72%.
- **Cost**: $0.45 for Haiku, $4.95 for Opus ($3.30 per 1,000 sentences, against $2.90 in run 1:
  the risk sentences take longer answers); $5.40 in all.

### `segment_assess` (one row per labelable sentence)

The codebook's `subject`, `topic`, `direction`, `risk` and `risk_to` for every labelable
sentence, from a classifier trained on the Claude labels (`src/cb_nlp/classify/assess.py`).

```bash
uv run --extra transformers python -m cb_nlp.classify.assess --baseline   # baselines, no GPU
uv run --extra transformers python -m cb_nlp.classify.assess --seed 1     # one model (a few minutes)
uv run --extra transformers python -m cb_nlp.classify.assess score        # this table
```

| Column | Meaning |
|---|---|
| `segment_id`, `translated` | As in `segments` |
| `subject`, `topic`, `direction`, `risk`, `risk_to` | The most probable class of each field |
| `p_<field>_<class>` | Calibrated probability of each class (`p_risk_to_empty` for no risk) |
| `direction_score` | `p_direction_stronger - p_direction_weaker`, from -1 to +1 |

- **Model.** `FacebookAI/roberta-base` with one head per field on the mean of its token
  vectors, fine-tuned on the 7,978 Claude labels of `data/labels/llm_labels_run1.csv` (a
  sample of the corpus) and `..._run2.csv` (sentences with risk words). The input is what the
  labelling model saw: the bank and whose economy is domestic, then the sentence between its
  neighbours. Each head's loss weights a class by the inverse square root of its frequency.
  Three models, one per split; each keeps its best validation epoch and is calibrated by one
  temperature per field on the run 1 sentences of its validation split (run 2 is not a sample
  of the corpus); this table averages their probabilities. Weights in `models/assess/` (not in
  git); the earlier models, trained on run 1 alone, in `models/assess_run1only/` with their
  scores in `segment_assess_run1only.parquet`, for comparison.
- **Splits**: 70/15/15 by document within each bank, so that no document has sentences on both
  sides; three seeds. Run 1's documents are split exactly as when run 1 was the only file, so
  the run 1 test sentences (746, 755 and 699) are the ones the earlier models were tested on.
- **Test macro-F1 against the Claude labels**, on the run 1 test sentences, mean of the three
  splits; beside it the classifier trained on run 1 alone, the n-gram baseline (also trained
  on run 1 alone) and the word-list rules, all on the same test sentences:

  | Field | Classifier | Run 1 alone | n-grams (run 1) | Rules |
  |---|---:|---:|---:|---:|
  | `subject` | 0.86 | 0.86 | 0.72 | 0.61 |
  | `topic` | 0.92 | 0.90 | 0.77 | 0.66 |
  | `direction` | 0.82 | 0.80 | 0.47 | |
  | `risk` | 0.76 | 0.69 | 0.49 | |
  | `risk_to` | 0.72 | 0.71 | 0.41 | |

  Paired by split, `risk` gains 0.02 to 0.11 on every split, and no field loses more than
  0.01 on any. Spread across the splits 0.01 to 0.05, `risk` 0.12 (0.83, 0.74, 0.72). Per
  class: `subject` both 0.65; `topic` other 0.81, the rest 0.92 to 0.95; `direction` stronger
  0.84, weaker 0.83, mixed 0.77, unchanged 0.71, none 0.93; `risk` upside 0.79 (0.75 before),
  downside 0.75 (0.68), unspecified 0.76 (0.74), balanced 0.53 (0.29; 14 balanced test
  sentences over the three splits, so noisy). On the run 2 test sentences (478 a split, 67
  balanced in all), `risk` 0.82 against 0.69 for the earlier models (gains 0.10 to 0.14 by
  split), balanced 0.86 against 0.38. Expected calibration error on run 1 test 0.02 for every
  field but `direction` (0.033; 0.024 before, within the noise of about 730 sentences).
- **No over-triggering.** The predicted share of sentences with a risk on the run 1 test
  sentences is 12.2% (Claude labels 11.8%). In the corpus, among the 279,664 sentences without
  a risk word, 3.5% get a risk (2.9% before; 2,490 changed from none to a risk). Of eight of
  those read, about half are risks ("Rising: (i) persisting core inflation at high levels; ...",
  "wage formation warranted careful monitoring"); the rest are forecasts or remarks with a hint
  of caution.
- **How the comparison was made.** A one-off: the earlier models (`models/assess_run1only/`,
  not in git) and the new ones scored the same test sentences of each split, and the two
  corpus tables were compared on sentences with and without a risk word. The scripts were not
  kept; the numbers above are the record.
- **What the scores mean.** They measure how well the classifier reproduces the Claude labels.
  How often those labels are right is measured on the hand labels made without seeing a
  model's answer (`TODO.md`, track B, step 7). For scale: Claude Haiku and Opus agree on
  topic 0.94 and direction 0.90 (share of sentences, not macro-F1).

- **The corpus** (329,117 sentences, the same set as `segment_scores`; canonical statements and
  minutes, 202,507): subject domestic 54%, none 23%, global 17%, both 6%; topic activity 25%,
  inflation 23%, policy 21%, financial 18%, other 7%, labour 7%; direction none 41%, stronger
  24%, weaker 20%, mixed 10%, unchanged 5%; risk none 87.3%, downside 5.2%, upside 3.7%,
  unspecified 3.3%, balanced 0.5%. Close to the run 1 Claude labels' shares weighted to the
  corpus, and to the earlier models' (risk none 88.2%).
- **Face validity** (not a test: the decision is in the same documents). Mean
  `direction_score` of domestic sentences in canonical statements and minutes, per meeting:
  inflation -0.15 at cuts, -0.01 at holds, +0.22 at hikes (124, 674 and 165 meetings); labour
  -0.25, +0.13, +0.32; activity -0.13, +0.10, +0.09. Mean downside-risk probability 0.057 at
  cuts and 0.047 at hikes; upside 0.035 and 0.049. (Earlier models: inflation -0.16, -0.02,
  +0.18; labour -0.25, +0.09, +0.28.)

### `meeting_signals` (2,198 rows, one per bank, meeting, document role and variant)

The sentence scores of each text averaged into signals (`src/cb_nlp/signals/meeting.py`).

```bash
uv run python -m cb_nlp.signals.meeting
```

| Column | Meaning |
|---|---|
| `bank`, `meeting_id`, `doc_role` | The meeting the text belongs to; `decision_text`, `deliberation_text` or `pressconf_text` |
| `variant` | `canonical` (1,746 rows: the canonical statement or minutes, version 1), `summary_of_opinions` (88: Bank of Japan) or `opening` (364: the opening statement of a press conference) |
| `doc_id`, `release_date` | The text and its release date |
| `counts_toward` | The bank's first meeting announced after `release_date` (null after the last meeting) |
| `n_sentences` | Its labelable sentences with scores |
| `stance`, `stance_no_wcb`, `stance_forward` | Mean $p_{hawk} - p_{dove}$, over the sentences not `irrelevant`; without the WCB training sentences; forward-looking ones only |
| `se_stance` | Standard deviation of those sentence scores over $\sqrt{n}$: the sampling error of `stance` (sentences treated as independent, so if anything too small) |
| `dir_<subject>_<topic>`, `share_<subject>_<topic>` | Mean `direction_score` of the sentences on the topic about the domestic or global economy (`both` counts for each), and their share of the text |
| `risk_<class>`, `risk_tilt`, `risk_tilt_<topic>` | Mean probability of each risk class; upside minus downside; the same on hard labels for risks to activity or inflation |
| `risk_balance` | `risk_tilt_inflation + risk_tilt_activity`: sentences naming an upside risk to inflation or activity minus those naming a downside risk to either, per sentence of the text. Both upside risks argue for tighter policy; risks to financial conditions and to "other" have no policy sign and are left out |
| `n_<signal>` | Sentences behind each mean; a signal with none is null, not 0 |

$$\text{stance}(b, m, r) = \frac{1}{n}\sum_{i=1}^{n} \bigl(p_{hawk}(i) - p_{dove}(i)\bigr)$$

over the $n$ relevant sentences of the text of bank $b$, meeting $m$, role $r$: $-1$ if all are
surely dovish, $+1$ if all are surely hawkish. A 15-sentence statement with 6 sentences at
$+0.8$, 4 at $-0.6$ and 5 at $0$ scores $(4.8 - 2.4)/15 = 0.16$.

- **Timing** (decided 2026-12-07). A text counts toward the first meeting announced strictly
  after its release. Statements, Bank of England minutes and Norges Bank assessments (released
  with the decision) count toward the next meeting; so do the minutes of the Fed (19 to 24 days
  later), RBA (12 to 14), RBI (14 to 17), Banco de México (13 to 21) and the ECB accounts (21
  to 43), except three released after an unscheduled meeting (Banco de México 2016-02, ECB and
  Fed 2020-03), which count toward the meeting after it. Bank of Japan minutes
  (26 to 74 days) count toward the meeting after next (99 of 100) or the one after that (1).
  Each meeting gets at most one text of each role, except two that get two minutes: the Bank
  of Japan's of 2020-07-15 and the ECB's of 2020-04-30 (the accounts of 12 and 18 March 2020);
  the later-released one is used.
- **Coverage.** Decision texts for every meeting but each bank's first and 53 of the Bank of
  Korea's (statements of 2015-01 to 2020-05 not ingested); deliberation texts for every bank
  but the Bank of Canada and the Bank of Korea, and for the SNB only from 2025-09 (5 meetings).
- **Size.** Median sentences per text: statements 14 (Norges Bank) to 61 (RBI); minutes 61
  (Norges Bank) to 432 (Banco de México). The ECB's decision text is the short press release
  (median 15 sentences, most with no domestic-inflation sentence); its assessment is in the
  press conference, outside version 1.
- **Bank of Japan Summary of Opinions** (`summary_of_opinions`, 88 from 2015-12; median 59
  sentences). Released 7 to 21 days after the meeting, so it counts toward the next meeting,
  one meeting earlier than the minutes. A series of its own: it is a list of members'
  opinions, not comparable in level with the minutes.
- **Press-conference opening statements** (`opening`, beyond version 1): Bank of England 49
  (its separate opening remarks), ECB 95, Fed 80, RBI 48, Bank of Korea 36 (from 2022-07),
  SNB 33 (introductory remarks, two or more a year), RBA 23 (from 2024); median 23 to 75
  sentences. In a transcript the opening is what the officials say before the first question;
  a transcript with no question found, or with fewer than 5 such sentences, has none (19 RBI
  transcripts). Answers are left out: they need the question they answer (`TODO.md`, track A,
  step 10). Use `stance` only: the codebook's fields come from a classifier trained on
  statements and minutes.

### `stance_panel` (3,861 rows) and `stance_divergence` (12,403 rows): banks side by side

Each bank's latest stance at every month end from 2015-01 to 2026-11, and how far it is from the
other banks' (`src/cb_nlp/signals/panel.py`).

```bash
uv run python -m cb_nlp.signals.panel
uv run python -m cb_nlp.signals.plot [statement|deliberation|pressconf]   # -> docs/figures/
```

For bank $b$ and month end $t$, $x_b(t)$ is the `stance` of the bank's latest text released on
or before $t$, no older than 120 days and with at least 5 scored sentences. Levels are not comparable across banks, so each
series is standardised within its bank, and compared with the others:

$$z_b(t) = \frac{x_b(t) - \bar{x}_b}{s_b}, \qquad \text{deviation}_b(t) = z_b(t) - \frac{1}{|A|}\sum_{a \in A} z_a(t), \qquad D(a, b, t) = z_a(t) - z_b(t)$$

with $A$ the other banks that have a value at $t$ (at least 5). $\text{deviation}_b > 0$: the
bank sounds more hawkish, relative to its own habit, than the others do relative to theirs.
A bank at $z = +1.0$ when the others average $+1.4$ has a deviation of $-0.4$: hawkish by its
own standards, and still the dovish one of the group.

| Column | Meaning |
|---|---|
| `series` | `statement` (canonical decision texts, 11 banks), `deliberation` (canonical minutes, 9 banks; for the Bank of Japan the Summary of Opinions) or `pressconf` (opening statements, 7 banks) |
| `bank`, `date` | Bank and month end |
| `meeting_id`, `doc_id`, `release_date`, `age_days` | The text behind the value and its age at `date` |
| `value`, `n` | Its `stance` and the sentences behind it |
| `z_full`, `z_expanding` | $z_b(t)$ with $\bar{x}_b$, $s_b$ over all of the bank's texts (to describe), or over its earlier texts only, at least 8 (to predict: nothing unknown at $t$) |
| `z_se` | Sampling error of `z_full` (`se_stance` over $s_b$) |
| `others_<kind>`, `n_others_<kind>`, `deviation_<kind>` | The other banks' mean, how many they are, and the bank's deviation, for each $z$ |

`stance_divergence` has one row per series, month end and pair $a < b$ with both values:
`divergence_full`, `divergence_expanding` and `divergence_se` $= \sqrt{z\_se_a^2 + z\_se_b^2}$.

- **How much is noise.** A statement is short, so its stance carries sampling error: the
  median `z_se` is 0.43 for statements, 0.36 for opening statements and 0.26 for minutes;
  the share of the variance of $z$ that is not sampling error is 0.78, 0.85 and 0.92. For a
  pair the errors add: median `divergence_se` 0.63 for statements against a standard deviation
  of $D$ of 1.00, and $|D| > 2\,\text{se}$ in 19% of pair-months (minutes: 0.37, 0.86 and 37%).
  One month's divergence between two banks' statements is mostly noise; use the deliberation
  series, an average over months, or `deviation` (the others' mean is an average of up to ten).
- **Banks move together.** The mean correlation between two banks' statement $z$ is 0.52, and
  45% of the variance of $z$ is common to the banks. The mean $z$ by year: -0.83 in 2015, -1.20
  in 2020, +1.15 in 2022, +0.75 in 2023, -0.11 in 2025, +0.93 in 2026.
- **Texts too short to score** (found on the first chart, where the ECB sat flat at +0.65 for
  two years). 35 statements have fewer than 5 scored sentences: 16 of the ECB's (the one-line
  "rates unchanged" notices of 2015 and 2016, each scoring -0.016), 7 of the Bank of England's,
  6 of the Bank of Japan's, 5 of Norges Bank's and 1 of the Fed's. They have no value here, so
  the ECB's statement series starts in 2016-03. They are still in `meeting_signals` (see
  `n_stance`) and in the tests fixed before this was found; a check without them is in
  `validation_outcome.json`.
- **Bank of Japan statements come in two formats.** In the months of the Outlook Report
  (January, April, July, October) the assessment is in that report and the statement is often
  short: from 2021-04 to 2023-01, 11 to 14 sentences scoring about -0.42, against -0.12 to
  -0.28 for the 30 to 40 sentences of the other months. So the series zigzags and has the
  largest spread of deviations (1.20). For the Bank
  of Japan prefer the deliberation series (its Summary of Opinions).
- **55 pairs, 10 contrasts.** With 11 banks the pairs are not independent:
  $D(a, b) \approx \text{deviation}_a - \text{deviation}_b$.
- **Gaps.** The Bank of Korea enters the statement series in 2020-07; the SNB decides
  quarterly, so its value is up to 100 days old; SNB opening statements and Bank of England
  ones come two to four times a year and lapse after 120 days. `n_others` says how many banks
  are behind each mean (5 to 10 for statements).
- **Not validated against an outcome.** The table describes; nothing here shows that a
  deviation predicts anything. The one test run is of the common tone, not of divergence, and
  it does not survive a control for the other banks' decisions (`validation_outcome.json`
  below). A test of what divergence is for needs exchange rates or yield differentials.

### `validation_outcome.json` (does the stance predict the next decision?)

Stage 3, route 3 of `docs/nlp_plan.md` (`src/cb_nlp/signals/validate.py`).

```bash
uv run python -m cb_nlp.signals.validate
```

**Model.** For the decision $y_t \in \{\text{cut}, \text{hold}, \text{hike}\} = \{0, 1, 2\}$ of a
bank's meeting $t$, an ordered logit:

$$P(y_t \le k) = F\bigl(\theta_k - \beta_{cut}\,\text{cut}_{t-1} - \beta_{hike}\,\text{hike}_{t-1} - \gamma\, z_t\bigr), \qquad F(a) = \frac{1}{1 + e^{-a}}$$

$\text{cut}_{t-1}$ and $\text{hike}_{t-1}$ mark the bank's previous decision; $z_t$ is the stance
of the text that counts toward $t$, standardised by the mean and standard deviation of the
bank's earlier values (at least 8), so no later information enters; $\theta_0 < \theta_1$ are
the cut points; $\gamma > 0$ means a more hawkish text makes a higher rate more likely. The
baseline drops $\gamma z_t$.

**Primary test**, fixed before any result was seen: $z_t$ from the stance of the decision text,
against the baseline. **Score**: the log score, the mean over test meetings of
$\log P(\text{actual decision})$. Saying 1/3 to each scores $\log(1/3) = -1.099$; giving the
actual decision 0.50 every time scores $-0.693$. **Out of sample**: for each year from 2019,
both models are fitted on the meetings before that year and predict that year's (training
before 2019: 176 holds, 32 hikes, 7 cuts). The 95% interval resamples calendar quarters, since
banks moved together in 2020 and 2022.

| | Test meetings | Log score | Baseline | Gain [95%] |
|---|---:|---:|---:|---|
| **Primary: statement stance** | 653 (2019-2026) | -0.706 | -0.735 | **+0.029 [+0.008, +0.050]** |
| Scheduled meetings only | 635 | -0.702 | -0.725 | +0.023 [+0.002, +0.045] |
| Statement stance without WCB training sentences | 653 | -0.706 | -0.735 | +0.029 [+0.009, +0.049] |
| Statement forward-looking stance | 648 | -0.713 | -0.733 | +0.020 [+0.003, +0.038] |
| Minutes stance | 438 (from 2020) | -0.685 | -0.711 | +0.026 [-0.006, +0.055] |
| Statement and minutes stance | 438 (from 2020) | -0.686 | -0.711 | +0.026 [-0.008, +0.057] |
| Statement domestic inflation, activity, labour direction | 318 (from 2020) | -0.854 | -0.887 | +0.033 [-0.011, +0.073] |
| Statement risk tilt | 653 | -0.767 | -0.735 | -0.032 [-0.116, +0.014] |

- **What the gain means.** $e^{-0.706} = 0.494$ against $e^{-0.735} = 0.480$: the probability
  given to the actual decision is about 3% higher (geometric mean), out of sample, in every
  year but 2024 (gain by year 2019 to 2026: +0.022, +0.036, +0.033, +0.086, +0.016, -0.063,
  +0.015, +0.089). By bank: positive for ten of eleven, largest for the Bank of Korea (+0.075),
  RBA (+0.061) and Bank of Japan (+0.050), but about zero for the Fed (+0.002) and ECB
  (+0.004); slightly negative for the Bank of England (-0.007).
- **The baseline** knows the direction of the previous decision, not its size. A statement
  announcing a large move may read as more hawkish or dovish for that reason alone, so part of
  the gain may be the size of the last move.
- **Size of the effect** (all 868 meetings with a $z$): $\gamma = 0.55$ (95% 0.37 to 0.80, by
  quarters), so one standard deviation more hawkish multiplies the odds of the higher outcome
  by $e^{0.55} = 1.73$. After a hike, the probability of another hike is 0.27, 0.40 and 0.53 at
  $z = -1, 0, +1$; after a cut, of another cut 0.60, 0.46 and 0.33; after a hold, of a hike
  0.05, 0.08 and 0.13.
- **Accuracy** barely moves (0.655 against 0.660): holds are 64% of test decisions, and the
  most probable outcome rarely changes. Repeating the last decision gets 0.752 right but gives
  no probabilities, so it has no log score.
- **Secondary results** (6 specifications besides the primary and its scheduled-only check;
  21 in the file with the three groups and five checks added on 2026-12-09, below):
  minutes and topic directions point the same way with intervals that include zero, on fewer
  meetings and a shorter test. Scoring starts once the training years hold 5 of each decision,
  which for these subsets is 2020. That rule was added after the first run, which scored every
  subset from 2019: there the topic-direction subset had no cut in its training years, gave
  cuts a probability near 0 and scored -1.63 against -1.53, and the minutes stance gained
  +0.045 [+0.013, +0.077] on 502 meetings. The threshold of 5 was chosen knowing that the
  primary's training years hold 7 cuts, so the primary is unchanged by it. All fits converged.
  The statement risk tilt is not informative: statements
  rarely name a risk, so a bank's past standard deviation is often near zero and $z$ reaches
  824; this says nothing about risk language, and a test of it needs the minutes or a measure
  that is not standardised.

**Three more questions** (2026-12-09), each with its test fixed in the module before it was
run. The model is the same ordered logit with a different baseline; the gain is always over
the baseline named.

| | Over | Test meetings | Log score | Baseline score | Gain [95%] |
|---|---|---:|---:|---:|---|
| **Risk primary: minutes risk balance** | last decision + minutes stance | 438 (from 2020) | -0.694 | -0.685 | **-0.009 [-0.030, +0.010]** |
| Minutes risk balance | last decision | 438 | -0.714 | -0.711 | -0.003 [-0.038, +0.032] |
| Minutes inflation and activity risk tilts | last decision + minutes stance | 438 | -0.698 | -0.685 | -0.013 [-0.036, +0.008] |
| Statement risk balance | last decision + statement stance | 653 (from 2019) | -0.707 | -0.706 | -0.001 [-0.026, +0.022] |
| **Cross-bank primary: other banks' statement stance** | last decision + own statement stance | 653 (from 2019) | -0.669 | -0.705 | **+0.037 [+0.001, +0.075]** |
| Other banks' statement stance | last decision | 675 | -0.676 | -0.742 | +0.066 [+0.016, +0.123] |
| Press conference opening stance | last decision + statement stance | 146 (from 2023) | -0.786 | -0.741 | -0.045 [-0.100, +0.000] |
| Press conference opening stance | last decision | 146 | -0.770 | -0.751 | -0.019 [-0.077, +0.037] |

- **Risk: no gain.** The measure is $d_t = 100\,(r_t - \bar{r}_{b,<t})$: the `risk_balance`
  $r_t$ of the minutes that count toward $t$, less the mean of the bank's earlier values, in
  net upside-risk sentences per 100 sentences. It is not divided by the bank's own spread (the
  cause of the 824 above); the coefficient absorbs the scale. Minutes naming 4 upside and 9
  downside risks in 250 sentences have $r = -0.02$; if the bank's habit is $-0.01$, $d = -1$.
  In sample the coefficient has the expected sign, 0.053 per unit (95% -0.004 to +0.119; one
  standard deviation of $d$ is 3.4, so $e^{0.053 \times 3.4} = 1.20$ on the odds), but out of
  sample it adds nothing to the stance of the same minutes, with which it correlates 0.47:
  a text that lists upside risks already reads as hawkish. This is a small test (438 meetings,
  where minutes stance itself has an interval including zero), so it shows that the risk
  balance carries no large extra signal, not that it carries none.
- **Other banks: a gain from two episodes, and not from their words** (see the checks below). `o_dec_stance` is the mean $z$ of the other
  banks' latest statements released before the announcement (at least 5 banks, none older than
  120 days). Added to the bank's own stance it raises the log score by +0.037; on its own it
  does better than the bank's own stance (+0.066 against +0.029). Coefficients (862 meetings):
  own 0.35 (95% 0.15 to 0.61), others 0.76 (0.44 to 1.12); the two correlate 0.57 and the
  others' mean has a standard deviation of 0.84. After a hike, with own $z = 0$, the
  probability of another hike is 0.22, 0.29 and 0.37 with the others at $-0.5$, 0 and $+0.5$.
  Read $0.35\,z_{own} + 0.76\,o = 0.35\,(z_{own} - o) + 1.11\,o$: what matters most is the
  common tone, and the bank's deviation from it counts for about a third as much. This is a
  test of the common tone, not of divergence: with its own stance fixed, a bank is more likely
  to hike when the others sound hawkish, that is, it is pulled toward the group. The gain by
  year is +0.073 in 2019, +0.221 in 2022 and between -0.041 and +0.024 in the other six: it
  comes from the two turns that most banks made together, and the lower end of the interval
  (+0.001) says how little that is as evidence. By bank: positive for nine of eleven, largest
  for RBI (+0.108), Bank of Korea (+0.076), Bank of England (+0.063) and the Fed (+0.059);
  negative for the SNB (-0.045) and Bank of Japan (-0.006).
- **Press-conference opening statements: no gain, on a short test.** Only seven banks have
  them, and their training years hold 5 hikes only from 2023, which leaves 146 test meetings.
  In sample the opening statement takes the statement's place (coefficients 0.62 and -0.04,
  301 meetings), but out of sample it scores below the baseline, also for the ECB (-0.078 on
  its own, 31 meetings), whose decision release is short. Not evidence either way yet.

**Checks made after seeing the results** (2026-12-09; not tests, since they were chosen
knowing the numbers above). `others_action` is the mean of the other banks' latest decisions
before the announcement (cut $-1$, hold 0, hike $+1$; at least 5 banks, none older than 120
days).

| | Over | Test meetings | Log score | Baseline score | Gain [95%] |
|---|---|---:|---:|---:|---|
| The other banks' last decisions | own last decision | 675 | -0.601 | -0.736 | +0.135 [+0.063, +0.218] |
| Statement stance | own and the other banks' last decisions | 653 | -0.598 | -0.612 | +0.015 [+0.001, +0.029] |
| Other banks' statement stance | own stance, own and the other banks' last decisions | 653 | -0.614 | -0.597 | -0.017 [-0.037, +0.001] |
| Statement stance, texts of 5+ sentences | own last decision | 639 | -0.701 | -0.735 | +0.035 [+0.014, +0.056] |
| Other banks' statement stance, texts of 5+ sentences | own last decision + own stance | 639 | -0.671 | -0.700 | +0.030 [-0.007, +0.068] |

- **What the other banks just did says far more than any text.** Their last decisions alone
  add +0.135, nearly five times the primary's +0.029: when most banks have just hiked, a bank
  is likely to hike. With `others_action` at 0 and at $+0.5$ (half of the others hiked), and
  its coefficient of 2.84, the odds of the higher outcome differ by $e^{1.42} = 4.1$.
- **The other banks' words add nothing to their deeds.** With the other banks' decisions in
  the baseline, their stance has a coefficient of -0.03 and a gain of -0.017: the cross-bank
  gain above was their recent decisions seen through their statements.
- **The bank's own stance keeps about half its gain** when the other banks' decisions are
  known: +0.015 against +0.029, coefficient 0.49, with an interval that only just excludes
  zero; by bank it is positive for six of eleven and comes mostly from the Bank of Japan
  (+0.105) and the Bank of Korea (+0.059). So the primary result holds, but part of what the
  statement stance captured was the cycle that all banks were in.
- **Short texts.** Leaving out the 35 statements of fewer than 5 sentences raises the primary
  gain a little (+0.035) and leaves the cross-bank gain with an interval that includes zero.

### `data/forecasts/forecasts.csv` (prospective forecasts, in git)

Probabilities of cut, hold and hike at meetings not yet decided, logged before the decision and
scored after it (`src/cb_nlp/signals/forecast.py`). This is the out-of-sample test that cannot
be fitted by accident: the record is committed before the announcement.

```bash
uv run python -m cb_nlp.signals.forecast predict ecb:2026-12-17 boe:2026-12-17 boj:2026-12-18
uv run python -m cb_nlp.signals.forecast score
```

**Models.** The ordered logit of `validation_outcome.json` below, fitted on every decided
meeting with all inputs known (the same rows for the three models):

| `model` | $x_t$ beyond the last decision | Status |
|---|---|---|
| `last_decision` | none | the validation's baseline |
| `primary` | `z_dec_stance` | primary test, fixed in advance: +0.029 a meeting out of sample |
| `post_hoc` | `others_action`, `z_dec_stance` | best fit (-0.598), chosen after seeing the results |

An upcoming meeting's inputs are built as a past one's: the statement counted is the bank's
latest released before the announcement, standardised on its earlier statements, and
`others_action` takes only decisions already announced (a bank deciding the day before is in
by its previous decision, not its upcoming one). `predict` prints how current the corpus and
the decisions are and warns when the bank's last known decision is more than 100 days old or
the statement used predates it: refresh ingestion, `policy_decisions`, the scores and
`meeting_signals` first.

**Columns.** `made_at` (UTC), `bank`, `meeting_id`, `announcement_date`, `model`, `p_cut`,
`p_hold`, `p_hike`, the inputs (`prev_action`, `z_dec_stance`, `dec_stance`,
`dec_release_date`, `others_action`), `n_train`, `converged`, `corpus_through`,
`decisions_through`. A model whose input is missing has empty probabilities.

**Market pricing.** Add rows by hand with `made_at`, `bank`, `announcement_date`,
`model = market` and the three probabilities (summing to 1; `p_cut` is any cut). `score`
scores them like the models.

**Scoring.** Per meeting and model, the latest row made before the day of the announcement
(one made on the day does not count), against `policy_decisions`; the mean log score is
reported on the meetings every model scored. Expect the models to differ by a few hundredths
a meeting (that is the size of the validated gain), so a verdict needs many meetings; one week
shows only whether the pipeline runs and how far the models are from the market.

### `policy_decisions` (1,034 rows, one per meeting) and `policy_rates` (54,162 daily rows)

The outcome of each meeting: `rate_before`, `rate_after`, `change_bp`, `action` (cut / hold /
hike), `effective_date`, `rate_name`, and `decision_basis` (where the value comes from).

A change in the daily series belongs to the meeting announced most recently on or before the
day the new rate first appears, if that is within 10 days. This matters because rates usually
take effect after the announcement: 1 day for the Fed and RBA, 6 days for every ECB change.
The builder refuses to write the table unless, for each bank, the changes assigned to meetings
add up to the move in the series.

| Bank | Rate | Source |
|---|---|---|
| Fed | Midpoint of the target range; bounds in `target_lower_after`, `target_upper_after` | BIS; bounds from FRED |
| ECB | Deposit facility rate; main refinancing rate in `mro_before`, `mro_after`, `mro_change_bp` | ECB data portal |
| BoJ | None before 2016-01-29; rate on policy-rate balances; short-term rate under yield-curve control from 2016-09-21; overnight call rate from 2024-03-21 | BIS from 2016-09-21; one value from the January 2016 statement before that |
| SNB | Midpoint of the 3-month Libor target range to 2019-06-12, then the SNB policy rate | BIS |
| RBA, BoC, BoE, Norges Bank, Banxico | Each bank's policy rate | BIS |
| Bank of Korea | Base Rate | BIS to 2026-11-02; the 2026-11-26 decision from the statement text |
| RBI | Policy repo rate | BIS to 2026-10-19; the 2026-12-04 decision from the RBI's current-rates page |

| Bank | Cut | Hold | Hike | No rate |
|---|---:|---:|---:|---:|
| Banxico | 28 | 39 | 30 | 0 |
| BoC | 14 | 67 | 16 | 0 |
| BoE | 9 | 78 | 17 | 0 |
| BoJ | 1 | 81 | 6 | 14 |
| BoK | 11 | 79 | 15 | 0 |
| ECB | 11 | 73 | 12 | 0 |
| Fed | 11 | 65 | 21 | 0 |
| Norges Bank | 8 | 62 | 20 | 0 |
| RBA | 13 | 92 | 18 | 0 |
| RBI | 18 | 47 | 10 | 0 |
| SNB | 7 | 36 | 5 | 0 |

- **ECB.** The action is defined on the deposit rate, so December 2015 and September 2019
  (deposit rate only, −10bp) count as cuts. The BIS euro-area series switches from the main
  refinancing rate to the deposit rate in September 2024 and is not used.
- **Regime changes** (`regime_change = True`, four meetings) have no `change_bp`:
  `boj_20160129` (negative rate introduced, action "cut" by judgement), `boj_20160921`
  (hold), `boj_20240319` (action "hike"), `snb_20190613` (hold).
- **Bank of Japan 2015.** 14 meetings have no rate and no action: the target then was the
  monetary base, not a rate.
- **No unmatched changes.** Every change in every series maps to a meeting, including the March
  2020 emergency cuts.
- **Check against statement text.** The rate level in the table appears in the meeting's
  statement for 1,017 of 1,020 meetings; the other three statements state no level.

**Other instruments.** `asset_purchase_change`, `ycc_change` and `fx_measure_change` are
`ease`, `tighten` or null (no change announced at that meeting; a programme that continues
unchanged is null). `other_instrument_change` is True when any of the three is set (99
meetings), False otherwise. `other_instrument_note` (63 meetings) says what the three values
cannot. The values come from a curated table of 104 events in
`src/cb_nlp/normalize/other_instruments.py`. Each entry carries a verbatim quote, and the
builder reads `segments.parquet` and refuses to write the table if the quote is not in the text
of that meeting. The quote may be in the canonical decision statement (89 events) or in
another document of the same meeting (15 events: minutes, the Governor's statement,
press-conference text spoken by an official; never a journalist's question).
`other_instrument_source` says where: `canonical_decision` or `doc_subtype/doc_role`. Two
keyword rule passes (decision statements; other text) proposed about 940 meeting-field
candidates; the rest were rejected by hand.

| Bank | Asset purchases | Yield-curve control | FX measures | Any |
|---|---:|---:|---:|---:|
| Banxico | 0 | 0 | 0 | 0 |
| BoC | 9 | 0 | 0 | 9 |
| BoE | 11 | 0 | 0 | 11 |
| BoJ | 16 | 8 | 0 | 22 |
| BoK | 0 | 0 | 0 | 0 |
| ECB | 23 | 0 | 0 | 23 |
| Fed | 15 | 0 | 0 | 15 |
| Norges Bank | 0 | 0 | 0 | 0 |
| RBA | 7 | 4 | 0 | 8 |
| RBI | 4 | 0 | 0 | 4 |
| SNB | 0 | 0 | 7 | 7 |

- **False is not verified absence** for the 53 Bank of Korea meetings before 2020-07 (no
  decision statement in the corpus) or for Banco de México and Norges Bank, where nothing was
  found.
- **Out of scope.** One-off open market auctions for liquidity management and technical
  adjustments to purchase limits (ECB 2015-09 issue-share limit); a small change to part of a
  programme is recorded with the note `minor:`.
- **Direction, not stance.** Tapering is `tighten` although purchases continue; slowing or
  ending run-off is `ease`. Asset purchases cover outright purchases and sales, reinvestment
  and run-off; lending facilities, repo operations and swap lines are not covered.
- **Mixed moves.** When one meeting moves a field both ways (a lower pace with a longer
  horizon), the value follows the pace and the note starts with `mixed:` (8 meetings, e.g.
  ECB December 2016, coded `tighten`).
- **Conditional steps.** A step is recorded when first announced with a date or amount (note
  `conditional:`) and again when adopted (note `confirms:`), so the ECB's 2018 taper has three
  `tighten` rows.
- **Yield-curve control.** Widening the band is `tighten` although the band is symmetric.
- **FX.** A willingness to intervene is recorded only when the text says it was introduced or
  changed.
- **False does not always mean "no change".** The canonical decision text does not carry the
  measure in these cases: the nine ECB releases from January 2015 to January 2016 state rates
  only (so the APP launch of 22 January 2015 and its extension of 3 December 2015 are
  missing); the RBI's G-SAP was announced in the Governor's statement, not the MPC resolution;
  and the Bank of Korea meetings before July 2020 have no statement text and were not
  assessed. Announcements made outside a meeting (the Fed's bill purchases of October 2019)
  are not in the table.
