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
- [ ] **Bank of Canada.** Blocked by Akamai (HTTP 403) for our client; the pages load in a
  browser. A local-import route is in progress (`boc.py`, uncommitted). Decide the long-term route.
- [ ] **BIS speeches `bank` column.** Map the institution named in `description` to bank
  codes. Postponed until an analysis needs it.

### New banks
- [ ] **Banco de México language.** Statements and minutes are being ingested in Spanish (all
  meetings) and English (from 2018-05-17), as separate `_en` subtypes. Decide which one
  analyses use, or whether to keep both.
- [ ] **Banco de México unscheduled meetings.**
  - 2016-02-17: the statement says "extraordinary meeting".
  - 2020-03-20: brought forward from 26 March.
  - 2020-04-21: an extra decision with no label.
- [ ] **Bank of Korea minutes (not started).** robots.txt allows only `/eng/` and a few other
  paths. The full minutes and the 2015–21 decision PDFs are under `/fileSrc/`, which is
  disallowed. Choose one:
  - (a) ingest only the HTML that is allowed: full decisions from 2022, opening remarks from
    2022-07, and the vote summary of each set of minutes;
  - (b) ask BoK for permission or a data route;
  - (c) drop BoK.
- [ ] **RBI robots.txt.** It returns HTTP 418 instead of a robots file. We treat it as "no rules"
  (RFC 9309: a 4xx means unavailable). Confirm that you are comfortable with this.
- [ ] **RBI scope.**
  - Should the 2015 Governor-only decisions (Jan 15, Mar 4) count as meetings?
  - Should the 2015–16 researcher/analyst conference calls be kept alongside the media calls?
- [ ] **RBNZ.** Its firewall returns HTTP 403 to our client; the pages load in a browser.
  robots.txt also says `ai-train=no, use=reference`. Choose one:
  - postpone it;
  - handle it like the Bank of Canada (import pages you save yourself);
  - ask RBNZ;
  - drop it.

## General
- [ ] **Client identity.** BoC and RBNZ block our client (`cb-nlp/0.1` User-Agent plus the
  `requests` TLS fingerprint), not your IP; Tailscale isn't involved. Any change to how the client identifies
  itself is your decision.
- [ ] **Licensing.** BIS and WCB are noncommercial only. RBNZ opts out of AI training. Check
  the terms before any commercial use or model training.
