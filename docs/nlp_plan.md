# NLP plan: normalisation and first signal extraction

Draft of 2026-12-05. Scope of version 1: decision statements and minutes (or their equivalents)
for all 11 banks, 2015-2026. Press conferences and BIS speeches come later.

Order of work: **normalise → classifiers → validation → signals**. Stage 1 can start now.
Stage 2 has two open decisions (section 6).

## Choices already made

| Choice | Decision |
|---|---|
| End use | Predict policy moves; study cross-bank linkages |
| Classifier | Fine-tune a small model on the existing WCB hand labels |
| Hand-labelling | Under 100 items |
| V1 documents | Statements + minutes, all 11 banks |
| Agreement with other banks | Divergence between stance series (later assessment series), not text references |

## What the WCB labels cover

`wcb_labeled.parquet`: 25,000 sentences (1,000 per bank, 25 banks), three published
train/val/test splits (70/15/15). Text is lower-cased.

| Label | Values (share) |
|---|---|
| `stance` | hawkish 29%, dovish 33%, neutral 34%, irrelevant 3% |
| `temporal` | forward looking 44%, not forward looking 56% |
| `certainty` | certain 77%, uncertain 23% |

- Ten of our 11 banks are among the 25. **Norges Bank is not**, so it is a pure transfer case.
- Coverage of the five signals: **policy stance only.** `certainty` is about how sure the
  sentence sounds, not about which risks the bank sees. Nothing labels domestic economy, global economy or risk.

## Stage 1: normalisation

Status, 2026-12-05: `policy_decisions` (item 1, without the other-instruments flag),
`doc_roles` and `segments` are built (items 2 and 4, and a first version of
3, 6 and 7: artefacts were checked by sentence counts and lengths per bank, year and source format); see "Normalised tables" in `docs/data_catalogue.md`. The labelling codebook is
in `docs/labelling_codebook.md` (choices confirmed 2026-12-06) with a hand-labelling sample of
99 sentences from the corpus and 22 from BIS speeches. Still to do:
nothing in this stage; section tags, the Banxico translation and the RBA release dates were
done on 2026-12-06 (see `TODO.md`, track A).

New tables in `data/processed/`; `documents.text` is never modified.

1. **`policy_decisions`** (one row per meeting): policy rate before and after, change in basis
   points, action (cut / hold / hike), and a flag for other instruments (asset purchases,
   yield-curve control, FX). This is the outcome for "predict policy moves" and does not exist
   yet; only the BoC archive carries it. Sources: FRED/BIS policy-rate series, cross-checked
   against statement text.
2. **`segments`** (one row per sentence): `segment_id` = `{doc_id}_p{paragraph}_s{sentence}`,
   character offsets into `documents.text`, paragraph index, language, and `section`.
3. **Section and boilerplate tags**, so they can be excluded or weighted:
   - vote and attendance lists, release notes, the BoC "Information note", footnotes;
   - staff review vs members' discussion vs decision paragraph in minutes (Fed, BoE, BoJ, RBI);
   - the summary vs minutes parts of BoE `mp_summary_minutes`.
4. **`doc_role`**: a cross-bank mapping from `doc_subtype` to `decision_text` or
   `deliberation_text`, with one canonical document per meeting and role:
   - BoE `mp_summary_minutes` splits into both roles;
   - RBI's three statement subtypes are ranked, not pooled;
   - BoK stubs and vote summaries (131 and 300 characters) are marked too short to classify;
   - Banxico uses the English version when it exists, never both.
5. **Language.** Banxico statements and minutes are Spanish-only before 2018-05. Default:
   machine-translate to English with a local model, keep the Spanish, flag `translated`.
   Alternative: a multilingual encoder.
6. **Timing.** Every segment carries the document's `release_date`. A signal is usable for
   predicting meeting *m+1* only if released before its announcement. Minutes often appear after
   the next meeting is close; 9 RBA minutes have an inferred release date (meeting + 14 days).
7. **Artefact checks.** Sentence counts and lengths per bank and year; the BoE PDF-to-HTML switch
   in 2021 and Banxico's CID-font PDFs are checked for breaks in the series.

Done when: every in-scope document has segments, at least 95% of characters are assigned to a
section, and `policy_decisions` matches each bank's own rate history.

## Stage 2: classifiers

**Stance, forward-looking, certainty**: one encoder with three heads, fine-tuned on WCB.
Candidates: a general encoder (DeBERTa-v3-base, ModernBERT) vs a domain model; pick on WCB
validation. Train on all 25 banks, lower-cased input to match the labels.

**The signals with no labels**: proposed decomposition, pending decision 6.1:

| Signal | Proposed construction |
|---|---|
| Domestic economy | topic tag (growth, labour, inflation, financial conditions; domestic) × direction |
| Global economy | topic tag (foreign growth, trade, commodities, other economies named) × direction |
| Views on risk | risk-language tag (upside / downside / balanced; to growth or inflation) + WCB `certainty` |
| Other central banks | no classifier: divergence between banks' stance series, later their assessment series |

Topic tags would start as rules and gazetteers, with a local zero-shot model as the comparison.
Direction (improving / worsening) has no training data: it needs either a zero-shot model or
a labelled sample.

## Stage 3: validation

Under 100 hand labels cannot measure accuracy per signal. For accuracy `p` on `n` items,
`SE = sqrt(p(1-p)/n)`:

| n | p = 0.80 | 95% interval |
|---:|---:|---|
| 20 (100 split over 5 signals) | SE 0.089 | 0.62 to 0.98 |
| 100 | SE 0.040 | 0.72 to 0.88 |
| 400 | SE 0.020 | 0.76 to 0.84 |

So validation leans on three other routes, and the hand labels go to the three signals WCB does not cover:

1. **WCB held-out test sets**, three seeds: macro-F1 per label.
2. **Leave-one-bank-out transfer**: train on 24 banks, test on the 25th. This estimates accuracy
   on Norges Bank and on text unlike the training set.
3. **Outcome validity**: does meeting-level stance predict the next decision better than the
   last decision alone? Ordered logit of `action(b, m+1)` in {cut, hold, hike} on `S(b, m)`
   and `action(b, m)`; report out-of-sample accuracy and log score against the baseline.

WCB sentences drawn from documents that are also in our corpus are excluded from any evaluation.

**Route 3, first result (2026-12-08).** Primary test, fixed in advance: the stance of the
decision text that counts toward meeting $t$ (standardised within the bank on earlier meetings
only) added to the previous decision, out of sample by year from 2019 (653 meetings). Log score
$-0.706$ against $-0.735$ for the direction of the previous decision alone: a gain of $+0.029$ per meeting, 95%
interval $[+0.008, +0.050]$ resampling calendar quarters; the same without the WCB training
sentences. One standard deviation more hawkish multiplies the odds of the higher outcome by
$e^{0.55} = 1.73$. Minutes and topic directions point the same way but their intervals include
zero; the statements' risk tilt cannot be tested this way. Details and the secondary
specifications: `validation_outcome.json` in `docs/data_catalogue.md`.

**Three more tests (2026-12-09)**, each fixed before it was run. (1) Risk: the minutes' balance
of upside against downside risks to inflation and activity adds nothing to the stance of the
same minutes ($-0.009$, $[-0.030, +0.010]$, 438 meetings). (2) Other banks: the mean stance of
the other banks' latest statements adds $+0.037$ $[+0.001, +0.075]$ to the bank's own, nearly
all of it in 2019 and 2022, when most banks turned together; a check made afterwards shows
it is their recent decisions, not their words (those decisions alone add $+0.135$, and with
them known the bank's own stance adds $+0.015$ $[+0.001, +0.029]$, half the primary's gain). (3) Press-conference opening
statements: no gain on the 146 meetings that can be scored.

## Stage 4: signals

Sentence scores aggregate to one value per bank, meeting and document role.

**Stance.** With `p_hawk(i)` and `p_dove(i)` the model's probabilities for sentence `i`, over the
`n` sentences not tagged irrelevant or boilerplate:

`S(b, m) = sum_i w_i * (p_hawk(i) - p_dove(i)) / sum_i w_i`

- `w_i = 1` by default; a variant weights forward-looking sentences more.
- Range -1 (all dovish) to +1 (all hawkish).
- Example: 40 sentences, 10 hawkish, 4 dovish, 26 neutral, hard labels: `S = (10 - 4)/40 = 0.15`.
- Noise: with per-sentence variance about 0.35, `SE ≈ sqrt(0.35/n)`: 0.094 for a 40-sentence
  statement, 0.030 for 400-sentence minutes. Statements are noisy; minutes are not.

**Topic assessments.** The same form restricted to sentences with the topic tag, using direction
in place of stance; plus the share of sentences on the topic.

**Cross-bank.**
- Divergence: `D(a, b, t) = z_a(S(a, t)) - z_b(S(b, t))`, each series standardised within its
  own bank, compared at the latest meeting of each bank on date `t`.
- The same measure applies later to the domestic, global and risk assessment series.
- Explicit references to other central banks in the text are out of scope.

Outputs: `segment_scores` (per sentence), `meeting_signals` (per bank, meeting, role), joined to
`policy_decisions` and `meeting_macro`; `stance_panel` (per bank and month end, with the
deviation from the other banks) and `stance_divergence` (per pair), built 2026-12-09.

## 6. Open decisions

1. **How to build the three unlabelled signals** (domestic economy, global economy, risk).
   - (a) rules and gazetteers plus the WCB heads: no new labels, transparent, lowest accuracy;
   - (b) a local zero-shot model for topic and direction: no labels, harder to validate;
   - (c) LLM-labelled training sample (a few thousand sentences) for those three signals only,
     then fine-tune: best accuracy, uses the API once.
2. Banxico Spanish: translate (default) or multilingual model.
3. ~~Whether minutes released after the following meeting count toward that later meeting.~~
   Decided 2026-12-07: a text counts toward the first meeting decided after its release.
