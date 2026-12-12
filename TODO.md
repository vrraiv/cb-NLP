# TODO

Work in order, by track. Tracks run in parallel; items inside a track are in the order they
should be done. Details for each bank are in `data/ingest_findings.md` (local, not in git).

Marks: **[next]** can start now, **[blocked: ...]** waits on the thing named, **[you]** needs
your input or your work, **[later]** not needed for version 1.

## Where things stand (2026-12-09)

- **Waiting on you:** hand labels on the sample (track B, step 2).
- **In progress:** nothing. Version 1 signals, their validation and the cross-bank panel are
  done (track B, step 9).
- **Blocked:** the accuracy of the Claude labels waits on the blind hand labels (track B, steps 2 and 7).

## Track A: corpus and sentence table

1. [x] **Bank of England: two missing documents.** The 2020-03-11 joint decision release and
   the June 2020 press briefing transcript are ingested.
2. [x] **Bank of Canada information note**, Bank of England "Notes to Editors", and name lines
   in Banco de México minutes are no longer counted as prose. Sentence table rebuilt.
3. [x] **Banco de México translation.** All 45,919 Spanish sentences are translated with
   NLLB-200 (600M); the canonical, labelable sentences (8,711 after step 6) are also
   translated with Hy-MT2 (7B, through Ollama), which keeps Banco de México's terms and is
   the one read for those
   sentences. `english_text` falls back to NLLB elsewhere and skips 22 NLLB translations with
   invented or cut text. Comparison and error counts: "Comparison of the two models" in
   `docs/data_catalogue.md`. Known Hy-MT2 faults left: 3 sentences with "peso" as "weight",
   1 wrong number, 1 invented name.
4. [x] **Bank of England special meeting of 2020-03-10.** The joint release is the canonical
   decision text; the special minutes are deliberation only.
5. [x] **Banco de México chart and table titles.** Left out: a sample of 286 titles from 12
   minutes shows plain variable labels and units, no assessments. No re-parse.
6. [x] **Banco de México caption remnants and rotated tables.** Caption remnants, notes,
   source lines and footnotes are `caption`; letter-spaced table text is `table`; title lines
   and numbered section titles are `heading`; place and date lines are `admin`; names with
   hyphenated surnames are `attendance`. 1,830 sentences left the labelable set (955 in
   canonical documents). Hand-sample item 94 is one of them (a "Source:" line): skip it.
   Left: a few dozen sentences cut off at a column break.
7. [x] **Other trailers.** Tagged as non-prose: RBI endnotes (`footnote`), the statement
   reprinted at the end of Bank of Japan minutes (`annex`), name lists (BoJ, BoE), closing
   lines (ECB, SNB, Fed, Norges Bank) and the notices after the Bank of Canada note of
   2025-01-29. 5,480 sentences left the labelable set. Hand-sample items 9 (ECB closing
   line) and 48 (RBI endnote) are among them: skip them.
8. [x] **Section tags.** `segments.section` says which part of the minutes a sentence is in
   (staff review, discussion, policy discussion, decision, ...) for Fed, BoE, BoJ and RBI, and
   `member` whose statement it is in RBI minutes. Reprinted statements, directives and
   resolutions are `annex` and not labelable (6,900 sentences). Hand-sample item 66 is one
   of them: skip it. Limits: "Sections of the minutes" in `docs/data_catalogue.md`.
9. [x] **Release dates for 9 RBA minutes.** The pages carry a wrong date and no other RBA page
   gives the real one. `doc_roles` and `segments` use the meeting date plus 14 days, flagged
   `release_date_inferred` (113 of the other 114 minutes follow that rule exactly).
   - [x] **Source text parsed again** for 88 documents: five Fed minutes with missing text,
     two RBI minutes with a lost statement heading, 81 Bank of Japan minutes whose section
     titles sat in the middle of a paragraph. Nothing else in `documents` changed.
10. [ ] **[later] Press-conference answers linked to questions.** Add `turn_idx`,
    `question_turn_idx` and `is_answer` to the sentence table. Needed before press conferences
    go into a model run; not needed for statements and minutes.
11. [ ] **[later] BIS speeches into a sentence table.** Needs: the speaker's bank (decision: map
    it at this point; a rule on `description` exists for the 11 banks), removal of page
    navigation in 61 speeches of 2026 (which also have no `speech_id`), footnotes and chart
    notes, and a filter for speeches or passages about the economy.

## Track B: labels and classifiers

1. [x] **Codebook.** Version 0.2 (`docs/labelling_codebook.md`). No open points.
2. [ ] **[you] Hand labels.** Decided 2026-12-07: Claude makes the training labels; the hand
   labels measure how good they are. Three parts:
   - review the 56 items labelled so far against the three models' answers (review mode in the
     "Hand labels v0.2" page), which corrects the hand labels and finds codebook gaps;
   - label the remaining items blind (the page shows no model answers for them), then compare:
     this is the accuracy estimate (80 items with no real error bound the error rate at 3.75%);
   - after the labelling run, check about 100 Claude labels drawn at random, with the answer
     visible, for problems confined to one bank or source.
   Files: `data/labels/hand_sample_v0.2*.csv` (behind the page until copied back). Nine corpus
   items need no label: 2, 9, 44, 48, 55, 66, 75, 84, 94. Source of the page: `tools/label_app/`.
3. [x] **How to build the three unlabelled signals.** Claude-labelled training data followed
   by fine-tuning (decided 2026-12-07); signals include direction.
4. [x] **Stance model.** RoBERTa-base fine-tuned on the WCB labels, three models (one per
   published split) averaged and calibrated; every labelable sentence scored in
   `data/processed/segment_scores.parquet`. Stance macro-F1 0.719 on test, 0.677 on a bank
   left out of training (our ten banks). RBI is the weak case (calibration, movement over
   time). Details under `segment_scores` in `docs/data_catalogue.md`.
5. [x] **Rules for subject and topic.** Word lists per bank and per topic in
   `src/cb_nlp/classify/rules.py`; every labelable sentence in
   `data/processed/segment_rules.parquet`. About three in four agree with the hand labels on
   topic (to be confirmed on the labels still to come). Not safe as a filter that drops
   sentences. Details under `segment_rules` in `docs/data_catalogue.md`.
6. [x] **Labelling prompt and run.** 5,000 sentences labelled by the codebook
   (`data/labels/llm_labels_run1.csv`): Haiku 5.5 on all, Opus 5.5 where Haiku was unsure and
   on a random 500. Haiku and Opus agree on topic 0.94 and direction 0.90. Cost $6.08.
   Details under `llm_labels_run1.csv` in `docs/data_catalogue.md`. Run 2 (risk sentences)
   under `llm_labels_run2.csv`.
7. [ ] **[blocked: step 2] Agreement check.** Compare the Claude labels with the hand labels
   made blind; this is the accuracy of the training labels. Then audit about 100 Claude labels
   drawn at random from the run.
8. [x] **Assessment and risk classifier.** RoBERTa-base with five heads (subject, topic,
   direction, risk, risk_to) on the Claude labels; every labelable sentence scored in
   `data/processed/segment_assess.parquet`. A second labelling run of 2,978 sentences with
   risk words (`llm_labels_run2.csv`, $5.40) took the risk examples from 587 to 2,310 and the
   balanced ones from 29 to 158. Test macro-F1 against the Claude labels, on the same
   test sentences as before: topic 0.92, subject 0.86, direction 0.82, risk 0.76 (0.69 before;
   balanced risk 0.53, from 0.29). Accuracy against people comes with step 7. Details under
   `segment_assess` in `docs/data_catalogue.md`.
9. [x] **Signals, then validation.** `docs/nlp_plan.md`, stages 3 and 4.
   Decided 2026-12-07: a text counts toward the first meeting decided after its release, so
   minutes released after the following meeting (Bank of Japan) count toward the meeting after
   their release. A signal uses only text that existed before the decision it predicts.
   - [x] **Meeting signals** in `data/processed/meeting_signals.parquet`: stance, topic
     direction and risk per bank, meeting and role, with the meeting each text counts toward.
     Found on the way: 41 ECB accounts (2017-04 to 2022-04) had the meeting date as release
     date; the ECB parser now takes the listing date (documents rebuilt; only those dates
     changed).
   - [x] **Does stance predict the next decision?** Yes, modestly: out of sample 2019-2026,
     statement stance adds +0.029 to the log score per meeting (95% +0.008 to +0.050) over the
     direction of the previous decision alone; positive for ten of eleven banks, but about
     zero for the Fed and ECB. Details under `validation_outcome.json` in `docs/data_catalogue.md`.
   - [x] **A risk measure that can be tested.** `risk_balance` (upside minus downside risks
     to inflation and activity, per sentence), less the bank's earlier mean, not standardised.
     It adds nothing to the stance of the same minutes (-0.009, 95% -0.030 to +0.010).
   - [x] **Cross-bank divergence.** `stance_panel.parquet` (each bank's latest stance at each
     month end, standardised within the bank, and its deviation from the other banks) and
     `stance_divergence.parquet` (pairs); charts in `docs/figures/`. The other banks' stance
     adds +0.037 (95% +0.001 to +0.075) to the bank's own in predicting its next decision, but
     a later check shows that is their recent decisions, not their words: those alone add
     +0.135, and with them known the bank's own stance adds +0.015 (95% +0.001 to +0.029).
     Divergence itself is described, not validated. One month's divergence between two
     statements is mostly noise; 35 statements are too short to score (see the catalogue).
   - [x] **Bank of Japan Summary of Opinions** as its own series in `meeting_signals` and as
     the Bank of Japan's entry in the deliberation panel.
   - [x] **Press-conference opening statements** (7 banks) in `meeting_signals` and the panel;
     no gain on the 146 meetings that can be scored. Answers still need track A, step 10.
   - [x] **Prospective forecasts.** `cb_nlp.signals.forecast` gives cut, hold and hike
     probabilities for upcoming meetings (last decision; plus statement stance; plus the other
     banks' decisions) and logs them to `data/forecasts/forecasts.csv`; `score` scores them once
     decided. Details under `data/forecasts/forecasts.csv` in `docs/data_catalogue.md`.
   - [ ] **[you] Market pricing** for the same meetings, as `model = market` rows in the log
     (no OIS curves from Bloomberg here). Run `predict` after a refresh and commit the log before
     each announcement.
   - [ ] **[later] What divergence is for.** Test `deviation` against later moves in exchange
     rates and yield differentials (needs track C, step 6), not only the bank's own decision.

## Track C: outcomes and macro data

1. [x] **Other instruments.** `asset_purchase_change`, `ycc_change` and `fx_measure_change`
   are filled for 99 meetings (104 events), each backed by a quote from a text of that
   meeting; `other_instrument_source` says which text.
2. [ ] **Latest BoK and RBI decisions.** BIS lags; `bok_20261126` and `rbi_20261204` come from
   the statement and the RBI rates page. Refetch BIS later to replace them.
3. [ ] **Placeholder role dates.** `watched` for US CPI and euro-area core HICP, and
   `preferred_core` for core PCE, start on 2015-01-01 without a citing document.
4. [ ] **Real-time dates for core inflation.** No vintage source exists for Canadian or
   euro-area core measures; they use release lags (23 and 4 days). Euro-area release dates are
   also lag-based. Add a release-calendar source if precision matters.
5. [ ] **[later] Euro-area OECD CPI cross-check.** Not built (needs the EA18/EA19/EA20 splice).
6. [ ] **[later] Next series.** Exchange rates, sovereign yields, GDP growth; other economies.

## Parked

- **Bank of England raw size.** 151 MB, mostly report pages fetched only to find the
  press-conference PDF links. Deferred until it has to be decided.
- **Licensing.** BIS and WCB are noncommercial only; the Bank of England allows non-commercial
  academic reuse. Check the terms before any commercial use or model training.
- **Client identity.** The Bank of Canada blocks our client (`cb-nlp/0.1` User-Agent plus the
  `requests` TLS fingerprint), not your IP. Any change to how the client identifies itself is
  your decision.

## Decisions made

Version 1 gaps that are accepted:

- **Norges Bank.** The 7 meetings with no separate assessment stay as gaps. Press-conference
  statements, Executive Board minutes (2018) and the "Summary of the Committee's
  deliberations" (from 2026) are not ingested.
- **Bank of Canada.** The 31 Summaries of Governing Council deliberations (2023+) and 61
  press-conference opening statements are not ingested; the opening statement is very close
  to the rate decision. The summaries may be added in a later version.
- **Bank of Korea.** Documents under `/fileSrc/`, which robots.txt disallows, are not
  ingested: full minutes for all 105 meetings and full decision statements for the 53
  meetings from 2015-01 to 2020-05. `/static/` viewer links and `file-cdn.bok.or.kr` copies
  are treated as covered by the same restriction.
- **RBNZ.** Dropped.

Scope and handling:

- **Unscheduled meetings.** Confirmed as flagged: RBA 2020-03-19, SNB 2015-01-15, Fed
  2020-03-23. Also flagged in the data: Banxico 2016-02-17, 2020-03-20 and 2020-04-21.
- **RBI.** The 2015 Governor-only decisions (Jan 15, Mar 4) count as meetings. The 17
  researcher and analyst calls are kept alongside the media calls. The 2022-11-03 meeting
  published nothing, so there is nothing to ingest. robots.txt returning HTTP 418 is treated
  as "no rules".
- **Bank of England source split.** Kept: PDFs for 2015-08 to 2021-06, HTML from 2021-08.
  Sentence counts and lengths show no break at the switch.
- **Banco de México.** Spanish-only documents are machine-translated locally. Forecast tables
  and the titles of charts and tables are kept.
- **Bank of Japan.** Minutes and the Summary of Opinions are both scored. `boj_20160129` stays
  a cut and `boj_20240319` a hike, by judgement, with no basis-point change; the 14 meetings of
  2015 have no action (the target was the monetary base).
- **Labels.** `data/labels/` is in git.
- **Codebook.** Direction is the variable's direction; one label for level and change; wages
  are `labour`; easier financial conditions are `stronger`; other central banks' actions get
  no direction; `policy` loses topic ties.
