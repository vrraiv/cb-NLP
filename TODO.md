# TODO

Work in order, by track. Tracks run in parallel; items inside a track are in the order they
should be done. Details for each bank are in `data/ingest_findings.md` (local, not in git).

Marks: **[next]** can start now, **[blocked: ...]** waits on the thing named, **[you]** needs
your input or your work, **[later]** not needed for version 1.

## Where things stand (2026-12-06)

- **Waiting on you:** hand labels on the sample (track B, step 2); the choice between a local
  zero-shot model and Claude-labelled data (track B, step 3); approval to download a
  translation model (track A, step 3).
- **In progress:** the items marked [next] at the top of tracks A and C.
- **Blocked:** the API labelling run and everything after it in track B.

## Track A: corpus and sentence table

1. [ ] **[next] Bank of England: two missing documents.** Ingest the 2020-03-11 decision
   release and the June 2020 "MPC decision press briefing" transcript, with a targeted fetch
   (not the full corpus build), and give them a subtype and a role.
2. [ ] **[next] Bank of Canada information note.** Tag everything after the "Information note"
   line as administrative. Today 80 of the 347 sentences after it still count as prose.
3. [ ] **[blocked: model download] Banco de México translation.** Machine-translate the
   Spanish-only statements and minutes (before 2018-05) to English with a local model. Keep the
   Spanish; store the translation in its own table, flagged `translated`.
4. [ ] **[next] Banco de México chart and table titles.** Decision: keep the forecast tables
   and the titles of charts and tables. Check whether the titles survive in the minutes text.
5. [ ] **[blocked: steps 1, 2] Rebuild the sentence table.** One rebuild after steps 1 and 2.
   The hand sample stays valid (labels are stored against offsets), but a fresh draw would no
   longer reproduce the same 99 sentences.
6. [ ] **Section tags.** Staff review vs members' discussion vs decision paragraph in minutes
   (Fed, BoE, BoJ, RBI). Footnotes that read like sentences still count as prose.
7. [ ] **Release dates for 9 RBA minutes.**
8. [ ] **[later] Press-conference answers linked to questions.** Add `turn_idx`,
   `question_turn_idx` and `is_answer` to the sentence table. Needed before press conferences
   go into a model run; not needed for statements and minutes.
9. [ ] **[later] BIS speeches into a sentence table.** Needs: the speaker's bank (decision: map
   it at this point; a rule on `description` exists for the 11 banks), removal of page
   navigation in 61 speeches of 2026 (which also have no `speech_id`), footnotes and chart
   notes, and a filter for speeches or passages about the economy.

## Track B: labels and classifiers

1. [x] **Codebook.** Version 0.2 (`docs/labelling_codebook.md`). No open points.
2. [ ] **[you] Hand labels.** Files in `data/labels/`:
   - `hand_sample_v0.2.csv`: 99 sentences, every source type in the corpus;
   - `hand_sample_v0.2_speeches.csv`: 22 sentences drawn at random from BIS speeches;
   - a further 20 or so from speeches about the outlook and monetary policy (to be drawn).

   6 sentences are Spanish (Banxico before 2018-05). Label them from the translation once
   track A step 3 is done; the model will see the translation.
3. [ ] **[you] How to build the three unlabelled signals.** Decided: the signals include
   direction. That rules out rules alone. Still to choose: a local zero-shot model, or
   Claude-labelled training data followed by fine-tuning (recommended; needs an Anthropic API
   key in `.env`, about $10 to $32 for 5,000 sentences).
4. [ ] **[next] Stance model.** Fine-tune on the WCB labels (stance, forward-looking,
   certainty). Does not depend on the codebook or the hand labels.
5. [ ] **[next] Rules for subject and topic.** Word lists for domestic vs global and the six
   topics, as a baseline and a pre-filter.
6. [ ] **[next] Labelling prompt.** Turn the codebook into a model prompt and check that it
   returns valid labels on a few sentences.
7. [ ] **[blocked: steps 2, 3] Labelling run and agreement check.** Label the training sample;
   compare the model's labels with the hand labels.
8. [ ] **[blocked: step 7] Fine-tune the assessment and risk classifiers.**
9. [ ] **[blocked: steps 4, 8] Validation, then signals.** `docs/nlp_plan.md`, stages 3 and 4.
   Open decision for that stage: whether minutes released after the following meeting count
   toward that later meeting (this is the Bank of Japan minutes question; both the minutes and
   the Summary of Opinions are scored).

## Track C: outcomes and macro data

1. [ ] **[next] Other instruments.** Decision: separate fields for asset purchases, yield-curve
   control and FX measures in `policy_decisions`. Today a QE announcement reads as a hold.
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
