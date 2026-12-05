# TODO

Open decisions and follow-ups for the data ingestion. Details for each bank are in
`data/ingest_findings.md` (local, not in git).

## Decisions

### Existing banks
- [ ] **Unscheduled meetings.** Confirm these are flagged as unscheduled: RBA 2020-03-19,
  SNB 2015-01-15 (end of the EUR/CHF floor), Fed 2020-03-23 (the QE statement adopted by notation vote).
- [ ] **Norges Bank assessments.** 7 meetings have no separate assessment: 2019-03-20,
  2020-03-12, 2020-03-19, 2021-03-17, 2022-09-21, 2022-12-14 and 2023-12-14. For those meetings the
  text is only in the Monetary Policy Report. Choose one:
  - leave them as gaps;
  - extract the text from the report;
  - declare them expected-empty.
- [ ] **Norges Bank, other documents not ingested:**
  - press-conference statements (video and slides only; one text version found, from 2022-09);
  - Executive Board minutes (2018);
  - "Summary of the Committee's deliberations" (from 2026).
- [ ] **Bank of Canada gaps.** Rate statements are imported from your archive (97 of 97). Still
  missing: 31 Summaries of Governing Council deliberations (2023+) and 61 press-conference
  opening statements. Add those pages to the import, or accept the gap. Optionally strip the
  "Information note" trailer from the statements.
- [ ] **BIS speeches `bank` column.** Map the institution named in `description` to bank
  codes. Postponed until an analysis needs it.

### New banks
- [ ] **Banco de México language.** Statements and minutes are being ingested in Spanish (all
  meetings) and English (from 2018-05-17), as separate `_en` subtypes. Decide which one
  analyses use, or whether to keep both.
- [ ] **Banco de México minutes tables.** Charts and tables are removed from the minutes text,
  and the forecast tables in statements are kept. Decide whether the tables are needed.
- [ ] **Banco de México unscheduled meetings.**
  - 2016-02-17: the statement says "extraordinary meeting".
  - 2020-03-20: brought forward from 26 March.
  - 2020-04-21: an extra decision; its minutes say it was taken "fuera del calendario anunciado".
- [ ] **Bank of Korea: documents that exist but robots.txt disallows.** We ingested everything
  under `/eng/`:
  - full decision statements from 2020-07-16;
  - one-line decision stubs for 2015-01 to 2020-05 (`mp_decision_stub`);
  - opening remarks from 2022-07-13;
  - vote summaries for minutes from April 2018 (`minutes_vote_summary`).

  These are attachments under `/fileSrc/`, which robots.txt disallows:
  - **full minutes for all 105 meetings, 2015–2026** (PDF and HWP). This is the biggest gap.
    The 34 minutes before April 2018 have no text at all.
  - **full decision statements for the 53 meetings from 2015-01 to 2020-05**, including the
    2020-03-16 emergency cut (PDF and Word).
  - PDF/Word versions of the 52 later decisions, which duplicate the HTML; low priority.

  Choose one:
  - ask BoK for permission or a bulk export;
  - accept the gap.

  Separately, `/static/` viewer links and `file-cdn.bok.or.kr` copies exist but were not
  requested. They should be treated as covered by the same restriction unless BoK says otherwise.
- [ ] **Bank of England source split.** `mp_summary_minutes` text comes from the PDFs for
  2015-08 to 2021-06 (many HTML pages are summary-only) and from HTML from 2021-08. Keep, or use
  PDFs throughout?
- [ ] **Bank of England documents without a subtype.** The 2020-03-11 decision release and the
  June 2020 "MPC decision press briefing" transcript are not ingested.
- [ ] **Bank of England raw size.** 151 MB, mostly report pages fetched only to find the
  press-conference PDF links. Keep or prune.
- [ ] **RBI robots.txt.** It returns HTTP 418 instead of a robots file. We treat it as "no rules"
  (RFC 9309: a 4xx means unavailable). Confirm that you are comfortable with this.
- [ ] **RBI scope.**
  - Should the 2015 Governor-only decisions (Jan 15, Mar 4) count as meetings?
  - Should the researcher/analyst conference calls be kept alongside the media calls? There
    are 17: 2015–Aug 2016 and all of 2019. They are stored as `analyst_call_transcript`.
  - The 2022-11-03 MPC meeting (report to Government under s.45ZN) is not in the meeting list.
    It published no resolution or minutes.
- [ ] **RBNZ.** Its firewall returns HTTP 403 to our client; the pages load in a browser.
  robots.txt also says `ai-train=no, use=reference`. Choose one:
  - postpone it;
  - handle it like the Bank of Canada (import pages you save yourself);
  - ask RBNZ;
  - drop it.

### Macro data
- [ ] **Placeholder role dates.** `watched` for US CPI and euro-area core HICP, and
  `preferred_core` for core PCE, start on 2015-01-01 without a citing document.
- [ ] **Real-time dates for core inflation.** No vintage source exists for Canadian or euro-area
  core measures; they use release lags (23 and 4 days). Euro-area release dates are also
  lag-based. Add a release-calendar source if precision matters.
- [ ] **Euro-area OECD CPI cross-check.** Not built (needs the EA18/EA19/EA20 splice).
- [ ] **Next series.** Exchange rates, sovereign yields, GDP growth; other economies.

## General
- [ ] **Client identity.** BoC and RBNZ block our client (`cb-nlp/0.1` User-Agent plus the
  `requests` TLS fingerprint), not your IP; Tailscale isn't involved. Any change to how the client identifies
  itself is your decision.
- [ ] **Licensing.** BIS and WCB are noncommercial only; the Bank of England allows
  non-commercial academic reuse. RBNZ opts out of AI training. Check
  the terms before any commercial use or model training.
