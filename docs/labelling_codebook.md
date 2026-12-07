# Labelling codebook

Version **0.2** (2026-12-06; replaces the 0.1 draft of 2026-12-05). The version is stamped on every label.

This defines the labels for the three signals the WCB hand labels do not cover: assessment of
the domestic economy, assessment of the global economy, and views on risk. It is written to be
used the same way by a person, by rules, or as a model prompt; it does not assume any of them.
Policy stance is not labelled here: it comes from the WCB `stance` labels.

## Unit

One sentence from `segments.parquet`, read with the sentence before and after it. Label what
the sentence means in that context. When its words take their meaning from a neighbour, read
them that way: a pronoun or "these risks" takes its referent from the neighbour;
"stabilisation" after a fall is `stronger`; settlements "in line with" a norm that the next
sentence says is slowing are `weaker`. A neighbour never supplies a direction or a risk that
the sentence itself does not imply: a sentence that only attributes "the change in food
prices" to its causes has `direction = none`, whatever the neighbours say. In a press
conference the sentence before an answer may be a journalist's question; it is context, never
a unit to label.

## Fields

Each sentence gets five labels.

### 1. `subject`: whose economy

| Value      | Meaning                                                                                                                                             |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `domestic` | The bank's own economy. For the ECB this is the euro area and its member states.                                                                    |
| `global`   | Anything outside it: other economies, the world economy, trading partners, commodity prices, global financial markets, other central banks' policy. |
| `both`     | The sentence covers both, or says a foreign development affects the domestic economy.                                                               |
| `none`     | No economy is assessed: the decision itself, procedure, instruments, communication.                                                                 |

### 2. `topic`: what is assessed

| Value       | Covers                                                                             |
| ----------- | ---------------------------------------------------------------------------------- |
| `activity`  | Growth, output, demand, consumption, investment, trade volumes, capacity.          |
| `labour`    | Employment, unemployment, vacancies, wages.                                        |
| `inflation` | Consumer prices, underlying inflation, inflation expectations, price pressures.    |
| `financial` | Financial conditions, credit, housing, asset prices, exchange rates, market rates. |
| `policy`    | Monetary policy settings or intentions, the bank's own or another central bank's.  |
| `other`     | Fiscal policy, politics, health, anything else.                                    |

One topic per sentence: the subject of the main clause. If two topics carry equal weight, take
the first in this order: inflation, activity, financial, labour, policy; `other` is last.
`policy` loses ties because a policy sentence carries no direction, and stance is scored
separately.
Commodity prices on their own (oil, gas, food on world markets) are `inflation`.

Once the topic is chosen, `subject` and `direction` describe that topic only. Do not combine
directions across topics: "core inflation eased, while the labour market remained tight" is
`inflation` / `weaker`, not `mixed`.

### 3. `direction`: which way the assessed variable points

| Value       | Meaning                                                                               |
| ----------- | ------------------------------------------------------------------------------------- |
| `stronger`  | Higher, faster, tighter labour market, easier financial conditions, higher inflation. |
| `weaker`    | Lower, slower, more slack, tighter financial conditions, lower inflation.             |
| `unchanged` | Explicitly stable or as expected.                                                     |
| `mixed`     | The sentence gives both, e.g. "has declined but remains elevated".                    |
| `none`      | No direction is stated, or `topic` is `policy` or `other`.                            |

Direction is about the variable, not about whether the news is good. Falling inflation is
`weaker` whether it is falling from 8% or falling below target. Rising unemployment is `weaker`
(topic `labour`). This keeps one sign convention across topics: `stronger` is usually the side
that argues for tighter policy. The exception is output that changes because supply changes
(a supply shock, lost capacity): if demand and supply both fall, activity is `weaker` all the
same. The direction is always the variable's; the policy reading is left to the signal stage,
where weaker activity together with stronger inflation marks a supply shock.

Label the change if one is stated; otherwise the level relative to target, normal or what was
expected. If change and level disagree, use `mixed`. `mixed` also covers parts of one topic
moving in opposite ways, or one moving while another is unchanged.

A forecast revision is a statement relative to what was expected: "revised up" is `stronger`.
If the projected path and the revision disagree, use `mixed`.

**Financial conditions.** Easier is `stronger`, tighter is `weaker`:

| `stronger` (easier)                         | `weaker` (tighter)                          |
| ------------------------------------------- | ------------------------------------------- |
| Lower market rates and yields               | Higher market rates and yields              |
| Narrower spreads, higher asset prices       | Wider spreads, lower asset prices           |
| Easier credit, faster credit growth         | Tighter credit, slower credit growth        |
| The bank's own currency depreciates         | The bank's own currency appreciates         |

- A bilateral rate that names the bank's own currency is the own exchange rate: "the US dollar
  appreciated against the krone" in Norges Bank text is a krone depreciation, `stronger`.
- Any other foreign currency move ("the US dollar had appreciated") is `global` / `financial`
  with `direction = none`, unless the sentence itself says conditions eased or tightened.
- Market stress: when a depreciation comes together with higher yields, wider spreads, lower
  equity prices, higher volatility or capital outflows, the sentence is `weaker`, not `mixed`.
- A safe-haven appreciation together with lower yields stays `mixed`.
- Financial stability, bank capital, household debt and payment systems are `financial` with
  `direction = none`, unless credit or funding conditions are assessed. So are bank
  regulation and supervision (capital rules, risk weights, compliance) and the bank's own
  measures for payment and settlement systems: `subject` is the economy whose financial
  system it is (usually `domestic`), not `none`, and rule 7 does not apply to them.

### 4. `risk`: does the sentence describe a risk

| Value         | Meaning                                                            |
| ------------- | ------------------------------------------------------------------ |
| `none`        | A description or a central forecast, however hedged.               |
| `upside`      | Something could turn out higher or stronger than the central view. |
| `downside`    | Something could turn out lower or weaker.                          |
| `balanced`    | Risks are described as balanced or two-sided.                      |
| `unspecified` | Risk or uncertainty is raised without a direction.                 |

A risk is a statement about outcomes other than the central view: "risks", "could", "if ...
were to", a scenario, "uncertainty". Hedged language about the central view itself ("is likely
to", "is expected to") is not a risk; that is what the WCB `certainty` label measures.

Two cases are always risks:

- **A scenario.** Central banks describe scenarios to discuss risks, so a sentence that sets
  out a scenario or an alternative path ("in a scenario in which ...", "if the recovery
  were to stall ...") has a risk: its side follows the scenario, `unspecified` if none is
  given.
- **Uncertainty about outcomes.** "Amid heightened uncertainty", "uncertainty remains high":
  `unspecified` unless the sentence or its context gives a side (uncertainty around muted
  growth is `downside`). Uncertainty about measuring the present is not a risk: an output gap
  that is "difficult to gauge" is not one.

### 5. `risk_to`: what the risk is to

`activity`, `labour`, `inflation`, `financial`, `other`; empty when `risk` is `none`. Upside and
downside are relative to this variable: an upside risk to inflation means inflation could be
higher. For `financial` the sign follows the direction table: a risk that conditions tighten
is `downside`. A risk about policy (the bank's own or another's) has `risk_to = other`.

A change in the risk itself never sets `direction`. "Downside risks to growth have receded" is
still `risk = downside`, `direction = none`; use `balanced` only if the sentence says so.

### Also on the sheet

`unsure` (mark `x` when you would not defend the label) and `comment`. Sentences that are not
prose at all (a stray heading, a list of names, a chart note), or that turn out to be a
journalist's question, get `none` / `other` / `none` / `none` and a comment; they show where
the segment filters need work.

## Rules of precedence

1. **Another central bank's action is `global`, topic `policy`.** It is part of the global
   backdrop, not a view on that bank.
2. **A foreign cause with a domestic effect is `both`**, and the topic is the domestic effect.
3. **The bank's own exchange rate is `domestic`, topic `financial`.** Commodity prices are
   `global` unless the sentence is about their effect on domestic prices (`both`, `inflation`).
4. **The bank's own policy is `none` / `policy` / `none` / `none`** (`risk_to` empty): a
   decision, the stance, instruments, forward guidance, and what the bank would do if
   something happened ("stands ready to..."). This holds even when the sentence mentions an
   economic reason in passing ("in order to support the recovery"). A sentence whose main
   clause assesses the effect of policy on the economy is labelled on that variable instead.
   Procedure (who presented, what was reviewed, when the next meeting is) is
   `none` / `other` / `none` / `none`.
   **Test for the effect of policy** (clarification of 2026-12-07): delete the words about
   policy and see whether the sentence still says how the variable stands or moves.
   - If it does, label the variable. "Inflation has declined due to several factors,
     including previous rate increases" is `domestic` / `inflation` / `weaker`: policy is one
     cause among others, and causes never set the topic.
   - If it does not, it is the bank's own policy. "Without today's rate cut, the forecast
     would have been lower in the medium term" (SNB) and "The stance of monetary policy
     remains accommodative, thereby supporting further strengthening in labor market
     conditions" (Fed) are `none` / `policy` / `none` / `none`. Labelled on the variable,
     the SNB sentence would be `inflation` / `stronger`, a hawkish-side mark on a sentence
     that explains a cut.
5. **A risk sentence still gets `subject` and `topic`** for the variable at risk; its
   `direction` is `none` unless the sentence also describes a current state or recent change of
   that same variable ("continue to weigh on the outlook", "the moderation recently recorded").
6. **Fiscal policy on its own is `domestic` / `other`.** A sentence whose main clause assesses
   its effect on demand, growth or inflation takes that topic and direction.
7. **Only the present situation, recent developments and the outlook are assessments.**
   History, theory, institutional and structural commentary (common in speeches) is
   `none` / `other` / `none` / `none`. Views attributed to members or staff are labelled
   normally. Commentary on the financial system (stability, regulation, supervision,
   payment systems) is the exception: it is `financial`, as set out under `direction`.

## Worked examples

All from the corpus.

| Sentence                                                                                                                                                                                                  | subject  | topic     | direction | risk        | risk_to   |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | --------- | --------- | ----------- | --------- |
| "Employment growth has been surprisingly strong, the unemployment rate remains near historic lows, and job vacancies are elevated." (BoC, 2023-03)                                                        | domestic | labour    | stronger  | none        |           |
| "In Canada, CPI inflation eased in July to 7.6% from 8.1% because of a drop in gasoline prices." (BoC, 2022-09)                                                                                           | domestic | inflation | weaker    | none        |           |
| "With respect to indicators of inflation persistence, services consumer price inflation has declined but remains elevated, at 6.0% in March." (BoE, 2024-05)                                              | domestic | inflation | mixed     | none        |           |
| "Core inflation rates were below central banks' targets in many economies." (RBA minutes, 2015-05)                                                                                                        | global   | inflation | weaker    | none        |           |
| "Recent developments in global GDP growth had been a little stronger than had been anticipated." (BoE, 2021-03)                                                                                           | global   | activity  | stronger  | none        |           |
| "Given the robust economic situation, the US Federal Reserve plans to continue its gradual normalisation of monetary policy." (SNB, 2018-03)                                                              | global   | policy    | none      | none        |           |
| "On the other hand, external demand is likely to be dented by a slowdown in global activity, with adverse implications for exports." (RBI, 2023-02)                                                       | both     | activity  | weaker    | none        |           |
| "Financial conditions had eased since the March monetary policy meeting." (ECB account, 2019-04) | domestic | financial | stronger | none |  |
| "Crude oil prices had risen, with continued tension over the situation in the Middle East." (BoJ minutes, 2026-11) | global | inflation | stronger | none |  |
| "The exchange rate has appreciated and is in the upper end of the range of recent years." (RBA, 2021-02) | domestic | financial | weaker | none |  |
| "The krone has depreciated considerably and is weaker than projected in September." (Norges Bank, 2019-12) | domestic | financial | stronger | none |  |
| "Credit conditions for households and firms had tightened in the third quarter, according to the latest bank lending survey, as lending standards had tightened and loan demand had decreased." (ECB account, 2026-10) | domestic | financial | weaker | none |  |
| "But financial conditions had tightened further, with falls in equity prices and rising sovereign bond spreads, while some capital outflows had intensified." (BoE, 2015-10, on emerging economies) | global | financial | weaker | none |  |
| "There was also a risk that financial conditions could tighten owing to a sharp correction in financial markets." (ECB account, 2025-12) | domestic | financial | none | downside | financial |
| "On the other hand, elevated risks emanating from protracted geopolitical tensions, the upsurge in global financial market volatility and tightening global financial conditions continue to weigh heavily on the outlook." (RBI minutes, 2022-08, on the growth outlook) | both | activity | weaker | downside | activity |
| "Risks to the trajectory of inflation in the form of currency depreciation, seasonal pressures and the monsoon’s uneven progress could upend the moderation in momentum recently recorded." (RBI minutes, 2022-08) | domestic | inflation | weaker | upside | inflation |
| "However, with the Middle East conflict still ongoing and little progress reopening the Strait of Hormuz, upside risks to the Bank's inflation forecast have increased." (BoC, 2026-09) | both | inflation | none | upside | inflation |
| "The risks to the growth outlook were assessed to have remained broadly balanced." (ECB account, 2017-07) | domestic | activity | none | balanced | activity |
| "By contrast, inflation could turn out to be higher if a fragmentation of global supply chains pushed up import prices and added to capacity constraints in the domestic economy." (ECB account, 2025-09) | both     | inflation | none      | upside      | inflation |
| "The scales of the falls in both demand and supply have made the difference between them – the output gap – difficult to gauge." (BoE, 2021-05) | domestic | activity | weaker | none |  |
| "Uncertainty surrounding the future path of inflation remains very high, due to movements in global oil prices and the exchange rate, ..." (BoK, 2026-04) | both | inflation | none | unspecified | inflation |
| "Upside risks to energy prices had receded, although they remained." (BoE, 2026-06) | global | inflation | none | upside | inflation |
| "In comparison with the September 2015 ECB staff projections, the outlook for HICP inflation had been revised down slightly." (ECB account, 2016-01) | domestic | inflation | weaker | none |  |
| "Monetary policy is having a tightening effect, and the economy is cooling down." (Norges Bank, 2024-01) | domestic | activity | weaker | none |  |
| "The stance of monetary policy remains accommodative, thereby supporting further improvement in labor market conditions and a return to 2 percent inflation." (Fed, 2016-09) | none | policy | none | none |  |
| "If the outlook for inflation weakens, the Committee stands ready to take whatever additional action is necessary to achieve its remit." (BoE, 2021-02) | none | policy | none | none |  |
| "The Governing Council decided to raise the three key ECB interest rates by 50 basis points." (ECB, 2023-03)                                                                                              | none     | policy    | none      | none        |           |
| "The Committee reviewed in detail staff's macroeconomic projections, and alternative scenarios around various risks to the outlook." (RBI minutes, 2016-12)                                               | none     | other     | none      | none        |           |

## Choices made

Confirmed on 2026-12-06. Each is a judgement call where a different choice was defensible.

1. **Direction is the variable's direction, not good or bad.** The alternative, "improving /
   worsening", makes falling inflation good in 2022 and bad in 2015 and needs the target as
   context for every sentence.
2. **One direction label for level and change.** Separate labels for level ("elevated") and
   change ("declining") carry more information and double the work on that field.
3. **Wages are `labour`**, not `inflation`.
4. **Easier financial conditions are `stronger`, tighter are `weaker`**; for the bank's own
   currency a depreciation is `stronger` and an appreciation is `weaker`. The full table is
   under `direction`.
5. **Other central banks' actions are `global` / `policy` with `direction = none`.** Agreement
   and divergence between banks are computed from the banks' own series, so foreign policy
   needs no direction here.

## Changes from 0.1

- Five example rows corrected or replaced: three labels (`both` for a foreign cause of a
  domestic risk, twice; `weaker` for risks that "continue to weigh"), and two ambiguous rows
  replaced.
- Sign rules for financial conditions moved into `direction`, with rules for market stress,
  foreign currencies and financial stability.
- New rules: commodity prices, one topic governs direction, forecast revisions, receding
  risks, the bank's own stance and guidance, fiscal policy, historical statements, context
  from a journalist's question.
- Topic tie-break: `policy` moved to the end, `labour` after `financial`.
- Reviewed by a second model (Gemini) on 2026-12-06.

## Clarifications within 0.2

- 2026-12-07: the test for the effect of policy under rule 4. It changes no label of the
  worked examples.
- 2026-12-07, after the review of the first 56 hand labels against three models: a sentence is
  labelled on its meaning in context (under Unit); output that falls because supply falls is
  still `weaker` (under `direction`); a scenario and uncertainty about outcomes are always
  risks (under `risk`).
- 2026-12-07: financial stability, bank regulation and supervision, and payment systems are
  `financial` (subject: whose financial system, usually `domestic`; direction `none`), not
  `none` / `other` under rule 7. The three models read rule 7 for these; the hand labels
  used `financial`.

## Label records

A label is stored with `segment_id`, `doc_sha256`, `char_start`, `char_end`, the sentence text,
`segmenter_version`, `codebook_version` and who or what assigned it. The offsets and the hash
keep a label valid if the sentence table is rebuilt with different boundaries.

## The hand-labelling sample

`uv run python -m cb_nlp.normalize.sample` writes `data/labels/hand_sample_v0.2.csv`: 99
sentences in shuffled order, with context and empty label columns, and no model output.

- Strata are bank × document type × role × language: 38 in all.
- Statements and minutes get 3 sentences per stratum, press conferences 2, drawn from different
  documents spread over 2015 to 2026.
- Three source types are never classified (Bank of Korea one-line decisions and vote summaries,
  RBI regulatory statements). Each contributes 1 sentence, marked in `note`.
- 6 sentences are Spanish, all from Banco de México documents before 2018-05, which have no
  English version.
- Sentences that are among the WCB hand labels are excluded.

`uv run python -m cb_nlp.normalize.sample_speeches` adds
`data/labels/hand_sample_v0.2_speeches.csv`: 22 sentences from BIS speeches, numbered 100 to
121, with the same columns. The first file is not redrawn.

- 2 speeches per bank for the 11 banks, one from the earlier and one from the later half of
  that bank's speeches since 2015, and one sentence from each.
- The bank is the speaker's own institution. Interviews and press-conference statements are
  left out.
- Sentences are drawn at random from the whole speech, so many are not about the economy
  (`subject = none`). That is what a model would be given.

`uv run python -m cb_nlp.normalize.sample_speeches --outlook` adds
`data/labels/hand_sample_v0.2_speeches_outlook.csv`: 22 more, numbered 122 to 143, from
speeches whose title is about the economic outlook, inflation or monetary policy, and that the
first speech file did not use. These give enough speech sentences that assess an economy to
test the definitions on them.

Two or three sentences per stratum show whether the definitions work on each kind of text.
They do not measure accuracy per source: for that, `SE = sqrt(p(1-p)/n)` gives about ±0.45 (95% interval) at
`n = 3` and `p = 0.8`.
