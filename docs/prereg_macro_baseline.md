# Pre-registration: does statement stance add to a macro baseline?

**Status: DRAFT for review, 2026-12-12. Nothing in this document has been fitted.** Once the
choices in section 8 are made, the specification is
copied into `src/cb_nlp/signals/validate.py` with its date, committed **and pushed** before the
first fit (a local commit does not show the order), and run once.

## 1. Question

The primary test of `validate.py` (fixed 2026-12-08) found that the stance of a bank's latest
statement improves the forecast of its next decision over the last decision alone: +0.029 a
meeting in log score, 95% interval +0.008 to +0.050, on 656 meetings of 11 banks from 2019.
That baseline knows nothing about the economy. A statement describes the data the committee
has just seen, so part of that gain may be macro information in another form.

**Primary question:** given what was known about inflation and unemployment before the
announcement, does the statement's stance still improve the forecast of the decision?

## 2. Models

All four models are the ordered logit of `validate.py` for the decision
$y_t \in \{\text{cut}, \text{hold}, \text{hike}\} = \{0, 1, 2\}$ at a bank's meeting $t$:

$$P(y_t \le k) = F\!\left(\theta_k - b_{c}\,\text{cut}_{t-1} - b_{h}\,\text{hike}_{t-1} - \mathbf{x}_t'\boldsymbol{\beta}\right), \qquad k \in \{0, 1\},$$

where $F$ is the logistic function, $\theta_0 < \theta_1$ are the cut points, and
$\text{cut}_{t-1}$, $\text{hike}_{t-1}$ mark the bank's previous decision. The four models differ
only in $\mathbf{x}_t$:

| Model | $\mathbf{x}_t$ | Role |
|---|---|---|
| M0 | none | the last decision alone (the existing baseline) |
| M1 | $z_t$ | statement stance (the existing primary, on this sample) |
| M2 | $\pi^{gap}_t,\ \Delta\pi_t,\ \Delta u_t$ | **macro baseline** |
| M3 | $\pi^{gap}_t,\ \Delta\pi_t,\ \Delta u_t,\ z_t$ | **macro baseline plus stance** |

So M2's latent index is $a_1\pi^{gap}_t + a_2\Delta\pi_t + a_3\Delta u_t$ on top of the last
decision: how far inflation is from target, which way it is moving, and which way the labour
market is moving. M3 adds $g\,z_t$. A positive term pushes probability toward a hike.

**Inputs at four meetings** (values as the model would see them; no outcome is involved):

| Meeting | $\pi_t$ (month) | target | $\pi^{gap}_t$ | $\Delta\pi_t$ | $\Delta u_t$ (latest month) |
|---|---|---:|---:|---:|---:|
| Fed, 2026-12-09 | 3.74 (Sep) | 2.0 | +1.74 | +0.21 | −0.20 (Oct) |
| BoJ, 2026-10-30 | 1.89 (Aug) | 2.0 | −0.11 | +0.39 | −0.30 (Jul) |
| Banxico, 2026-11-05 | 3.45 (Sep) | 3.0 | +0.45 | +0.08 | +0.07 (Aug) |
| RBA, 2026-12-08 | 3.92 (Q3) | 2.5 | +1.42 | −0.02 | +0.43 (Sep) |

For scale: in the existing fits a previous hike adds about 2.0 to the index. If $a_1$ came
out near 1, the Fed's inflation gap would weigh almost as much as a hike at its previous
meeting, and the BoJ's would be negligible. The RBA's rising unemployment (+0.43 pp) pulls the
other way from its gap; how much depends on $a_3$, which the data will set.

## 3. Variables

Every input is taken as known **strictly before** the announcement date, from
`meeting_macro` / `macro_observations` (`docs/data_catalogue.md`, Macro data).

- **$\pi_t$, headline inflation:** the year-on-year change of headline CPI (HICP for the euro
  area) for the latest period known, `<economy>.cpi.headline.bis`. BIS series, latest values,
  each counted as known 30 days after the period ends (Australia: quarterly, 30 days after the
  quarter). The latest month at a meeting starts about 2.5 months before it.
- **$\pi^{gap}_t = \pi_t - \pi^*_{b}(t)$**, with the bank's target $\pi^*_b(t)$ in force on the
  announcement date:

  | Bank | $\pi^*$ | Definition over the sample | Index | Source |
  |---|---:|---|---|---|
  | Fed | 2.0 | 2% (Statement on Longer-Run Goals, effective 2012-01-24); "averages 2 percent over time" from 2020-08-27; plain 2% again from 2025-08-22 | PCE (we use CPI; choice B) | [statement](https://www.federalreserve.gov/monetarypolicy/files/FOMC_LongerRunGoals.pdf), [2020](https://www.federalreserve.gov/newsevents/pressreleases/monetary20200827a.htm), [2025](https://www.federalreserve.gov/newsevents/pressreleases/monetary20250822a.htm) |
  | ECB | 2.0 | "below, but close to, 2%" to 2021-07-07; symmetric 2% from 2021-07-08, confirmed 2025-06-30 | HICP | [2003](https://www.ecb.europa.eu/press/key/date/2003/html/sp030612.en.html), [2021](https://www.ecb.europa.eu/press/pr/date/2021/html/ecb.pr210708~dc78cc4b0d.en.html), [2025](https://www.ecb.europa.eu/press/pr/date/2025/html/ecb.pr250630~aabf988af8.en.html) |
  | BoJ | 2.0 | 2% from 2013-01-22 | CPI | [target](https://www.boj.or.jp/en/mopo/outline/target.htm) |
  | RBA | 2.5 | 2–3% "on average, over time" (2016 Statement); midpoint explicit from 2023-12-08, kept 2025-07-10 | CPI | [2023 Statement](https://ministers.treasury.gov.au/sites/ministers.treasury.gov.au/files/2023-12/statement-monetary-policy.pdf), [2016 speech](https://www.bis.org/review/r160927a.htm); RBA site unreachable (403); the 2013 Statement's wording not verified |
  | BoC | 2.0 | midpoint of 1–3%, renewed 2016 and 2021 (the 2026 renewal applies from 2027) | CPI | [agreement](https://www.bankofcanada.ca/core-functions/monetary-policy/agreement-inflation-control-target/) |
  | BoE | 2.0 | 2%, symmetric, in each remit letter | CPI | [2024 remit](https://www.bankofengland.co.uk/-/media/boe/files/letter/2024/mpc-letter-remit-2024.pdf) |
  | SNB | 1.0 | "a rise in the Swiss CPI of less than 2% per annum"; deflation also breaches it (the SNB does not say "0–2%") | CPI | [strategy](https://www.snb.ch/en/the-snb/mandates-goals/monetary-policy/strategy); see choice E |
  | Norges Bank | 2.5, then 2.0 | 2.5% to 2018-03-01; "close to 2 percent over time" from 2018-03-02 (regulation reissued 2019-12-13 and 2026-09-18, unchanged) | CPI | [2018](https://www.norges-bank.no/en/news-events/news-publications/Press-releases/2018/2018-03-02-press-release/), [2026](https://www.norges-bank.no/en/news-events/news/Press-releases/2026/2026-09-18-regulation/) |
  | Banxico | 3.0 | 3% with a ±1 point interval, permanent since 2003 | INPC | [Programa Monetario 2026](https://www.banxico.org.mx/publicaciones-y-prensa/programas-de-politica-monetaria/%7BD9BD5C0A-5472-EDCB-04BD-BAF7F1357CA9%7D.pdf) |
  | BoK | 3.0 (2015), then 2.0 | 2.5–3.5% for 2013–2015 (midpoint 3.0); 2% from 2016-01-01; 2% "over the medium term" from 2019, reviewed every two years | CPI | [2013–15](https://www.bok.or.kr/eng/bbs/E0000634/view.do?nttId=184074&menuNo=400069&viewType=&pageIndex=232), [current](https://www.bok.or.kr/eng/main/contents.do?menuNo=400015); the 2016 value from BoK pages seen in search results only |

  Checked against these sources on 2026-12-12. The Fed's 2020–2025 averaging and the RBA's
  explicit midpoint change how a gap was read, not the number, so $\pi^*$ stays as shown.
- **$\Delta\pi_t$:** $\pi$ of the latest period known minus $\pi$ three months earlier, both
  from the same as-of slice (Australia: one quarter earlier). A single missing month is the
  mean of its two neighbours, as for unemployment. That applies only to US CPI for October
  2025, which was never published; it enters a Fed meeting as the earlier month, never as the
  latest. Two or more missing months leave $\Delta\pi_t$ missing.
- **$\Delta u_t$:** the change in the unemployment rate over 6 months, in percentage points
  (`chg_6m_pp` of `<economy>.unemp.rate.stes`): OECD revisions database, the latest edition
  known before the meeting, edition $M$ counted as known on the first day of $M+1$. One month
  is interpolated: US unemployment for October 2025, never published. Switzerland is
  quarterly (two quarters).
- **$\gamma_t$, real GDP growth (secondary only):** year-on-year growth of the latest quarter
  in the same edition (`yoy` of `<economy>.gdp.real.stes`).
- **$z_t$:** `z_dec_stance` exactly as in `validate.py`: the stance of the latest decision
  statement released before the announcement, standardised by the mean and standard deviation
  of the bank's earlier statements (at least 8).
- **Scaling of the macro terms:** see choice A. The draft's primary uses them in percentage
  points, with one coefficient for all banks and no bank intercepts, as `z` and the last
  decision have now.

## 4. Sample

- **Banks:** the 10 with macro data (Fed, ECB, BoJ, RBA, BoC, BoE, SNB, Norges Bank, Banxico,
  BoK). The RBI is out: no unemployment, no GDP after 2015.
- **Rows:** meetings with a decision and a previous decision at the same bank, as in
  `validate.targets`, **and every input of M0 to M3 present**. The same rows serve all four
  models, so every comparison is like for like. Secondary tests that add an input use their
  own common rows and report $n$.
- **Out of sample:** as in `validate.out_of_sample`. For each year $Y$, models are fitted on
  rows announced before 1 January $Y$ and score the rows of $Y$. Scoring starts in the first
  year whose training rows hold at least 5 cuts, holds and hikes (`MIN_EACH`). Counting rows
  only: before 2019 there are 4 cuts, before 2020 there are 15, so **scoring starts in 2020,
  with 536 test meetings** (the 11-bank primary started in 2019 with 656).
- **Unscheduled meetings** are included, as in the primary; secondary S6 drops them.

## 5. Tests

The score is the mean log score, $\frac{1}{n}\sum_t \log \hat P_t(y_t)$; a gain is model minus
baseline on the same rows. 95% intervals resample calendar quarters, as now.

**Primary (P): M3 over M2.** Does stance add to the macro baseline?

Secondary, each fixed now:

| | Model over baseline | Question |
|---|---|---|
| S1 | M2 over M0 | Does macro add to the last decision? |
| S2 | M1 over M0 | The existing primary, on these rows and years (like for like with P) |
| S3 | $\text{gain}_P / \text{gain}_{S2}$ | Descriptive: the share of the stance gain that survives the macro data |
| S4 | M3x over M2x | **Ex-post bound** (below) |
| S5a | M2 + $\gamma_t$ over M2 | Does GDP growth add to the macro baseline? |
| S5b | M3 + $\gamma_t$ over M2 + $\gamma_t$ | The primary with GDP growth in both models |
| S6 | M3 over M2, scheduled meetings only | |
| S7 | (choice C) M3 + `others_action` over M2 + `others_action` | The primary with the other banks' last decisions in both |

**Ex-post bound (S4).** The real-time inputs are staler than what the bank saw. Unemployment is
about one month staler (editions), GDP about one quarter, and CPI about a month (the 30-day
rule). A handicapped M2 would flatter stance. M2x and M3x give the macro terms **more** than
the bank knew. For each series take the latest values available today (all revisions) for the
**last complete period ending before the announcement date**, with no publication lag. That
means the month (quarter for Australian CPI, Swiss unemployment and GDP) whose last day is
before $t$, and $\Delta\pi$ and $\Delta u$ computed from today's values. If P's gain survives in
S4, it is not an artefact of stale or unrevised macro data.

**Reading, fixed now:**

- **Stance adds to the macro data:** the 95% interval of P lies above zero.
- **Macro absorbs stance:** P's interval includes zero **and** P's point estimate is below half
  of S2's.
- **Inconclusive:** anything else, reported as such.

Expected precision: the interval's half-width was 0.021 at 656 meetings. At 536 it should be
about $0.021\sqrt{656/536} \approx 0.023$, so a gain the size of the original (+0.029) would be
detectable, and one of a third of it would not.

**Expected signs (for reading, not tests):** $a_1 > 0$ (inflation above target, hike);
$a_2 > 0$; $a_3 < 0$ (rising unemployment, cut); $g > 0$.

## 6. What was known before this was written

- Every result of `validate.py`: the primary (+0.029), the secondaries, the risk, cross-bank and
  press-conference tests, and the post-hoc finding that the other banks' last decisions add
  +0.135 over the bank's own.
- The forecasts and the market pricing logged for the meetings of 17 and 18 December 2026 (not
  yet scored).
- The macro inputs themselves: coverage, staleness and the four example meetings above.
- **No model with a macro term has been fitted**, in sample or out.

## 7. Known limits

- **Headline CPI for every bank.** The Fed targets PCE, and several banks watch core
  measures. One common measure keeps the ten comparable. Choice B adds the existing real-time
  series where they exist.
- **One coefficient set for ten banks.** Reaction functions differ; bank intercepts and
  bank-specific slopes are left out, as in every existing test. With 536 test meetings,
  ten-fold more parameters would be noise.
- **Policy at the lower bound.** The BoJ, ECB and SNB held at or below zero for years while
  inflation was below target; an inflation gap cannot produce cuts that did not happen. This
  biases $a_1$ toward zero for everyone, and it applies equally to M2 and M3.
- **Dates are approximate** for the OECD editions and the CPI lag rule (flagged
  `known_from_approx`); they never run ahead of the true release. S4 bounds the effect.

## 8. Choices for you

- **A. Scaling of the macro terms.** (a) Percentage points, pooled (**draft's primary**): a
  2-point gap means the same at every bank, and persistent gaps keep their information.
  (b) Standardised within bank by its earlier values, like $z_t$: removes level differences
  between banks, but it needs 8 earlier meetings of history and turns a persistent gap into
  zero. Whichever is not primary becomes S8.
- **B. The Fed's, ECB's and BoC's own measures.** Add S9: P with $\pi_t$ taken from each bank's
  target or preferred measure where we have real-time vintages (Fed core PCE, ECB HICP from
  the Real-Time Database, BoC CPI-trim/median), headline CPI for the others. Or leave it out.
- **C. `others_action`.** It was found post hoc and is a strong predictor (+0.135). S7 puts it
  in both models, so P is not judged against a baseline that ignores it. It is labelled as
  building on a post-hoc result. Keep it or drop it?
- **D. GDP growth** is secondary (S5), with $\Delta u_t$ the primary activity term, as you
  agreed. Confirm.
- **E. The SNB's target.** Its definition is "less than 2%", with deflation also excluded; it
  states no point. 1.0 (the middle of what it allows) or 2.0 (the ceiling it states)? With
  pooled coefficients this moves the SNB's gap by a point at all 49 of its meetings.

## 9. After sign-off

1. Copy sections 2 to 5 into `validate.py` as `MACRO_PRIMARY`, `MACRO_SECONDARY` and
   `MACRO_EXPOST`, dated, with tests on synthetic data (no real fit). Run tests and lint.
2. Commit with this document marked **fixed**, push, and only then run
   `uv run python -m cb_nlp.signals.validate` once.
3. Report every test above, including those that come out against the hypothesis. Anything
   decided after seeing the results goes under a post-hoc heading.
