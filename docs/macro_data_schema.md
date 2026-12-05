# Macro and market data: storage schema

Design for economic and financial-market time series that give each policy meeting its macro
context: "inflation known at the time of the decision", market moves on announcement days.
Design only; nothing here is implemented yet. It follows the conventions of
[`ingestion_plan.md`](ingestion_plan.md): an immutable raw layer with a manifest, processed
Parquet tables rebuildable from raw, deterministic IDs, plain dates, gaps declared and not hidden.

First dataset: CPI inflation (US, Canada, euro area; headline and core). The same tables must
take daily exchange rates, daily sovereign yields and quarterly GDP without redesign.

**Status of the facts in this document.** Source series codes, StatCan vector IDs, release
dates and all numeric values in the example rows are **illustrative** unless marked otherwise.
The ingestion agent must replace them with what the sources actually return. Items marked
*(to confirm)* are my recollection of a source's behaviour and were not checked against the
live API.

## Design in one paragraph

Four stored tables and one derived table. `macro_series` describes each series.
`macro_series_roles` says which role a central bank gave a series and when. `macro_observations`
is long: one row per series × period × **vintage**, and every row carries `known_from`, the first
date on which that value was public. `macro_releases` is the audit trail of release dates where
a source gives no vintages. `meeting_macro` is a rebuildable convenience table with the as-of
snapshot per meeting. One rule answers "what was known on date $t$" for every source: keep rows
with `known_from` before $t$, then take the newest vintage of each period. Sources without
vintages just have one row per period.

```
data/
  raw/macro/<source>/<kind>/<name>/<UTC time>_<sha8>.<ext>        # one file per fetch, never overwritten
  raw/macro/manifest.jsonl
  processed/
    macro_series.parquet         # one row per series
    macro_series_roles.parquet   # series x bank x role x validity interval
    macro_observations.parquet   # series x period x vintage (long)
    macro_releases.parquet       # release dates used to set known_from (latest-only sources)
    meeting_macro.parquet        # DERIVED: meeting x series as-of snapshot, with y/y etc.
```

## Codes

**Economy codes** are lower-case ISO 3166 alpha-2, plus `ea` for the euro area. `meetings.bank`
holds bank codes, not economy codes, so the link needs an explicit map. Keep it as a constant in
code (`ECONOMY_OF_BANK`), not a table: it has 11 rows and never changes.

| Bank code (`meetings.bank`) | Economy | Currency |
|---|---|---|
| `fed` | `us` | USD |
| `ecb` | `ea` | EUR |
| `boj` | `jp` | JPY |
| `rba` | `au` | AUD |
| `boc` | `ca` | CAD |
| `snb` | `ch` | CHF |
| `norges` | `no` | NOK |
| `banxico` | `mx` | MXN |
| `bok` | `kr` | KRW |
| `rbi` | `in` | INR |
| `boe` | `gb` | GBP |

`boe` is not in `meetings.parquet` yet (10 banks as of 2026-12-05); the map includes it anyway.

**Concept taxonomy.** `concept` is `<family>.<measure>`, lower-case, and means the same thing in
every economy. The index's own name (CPI, HICP, PCE) is not the concept.

| Concept | Meaning | Typical frequency |
|---|---|---|
| `cpi.headline` | all-items consumer prices (CPI, HICP) | M (Q for `au` before monthly CPI) |
| `cpi.core` | any exclusion or statistical core of the CPI/HICP | M |
| `pce.headline`, `pce.core` | US PCE price index and its core | M |
| `fx.usd` | bilateral rate against the US dollar | D |
| `fx.eur`, `fx.<ccy>` | bilateral rate against another currency | D |
| `fx.neer`, `fx.reer` | nominal / real effective rate | D / M |
| `yield.<tenor>` | sovereign yield, tenor as `3m`, `2y`, `10y` | D |
| `gdp.real`, `gdp.nominal` | GDP level, chained volume / current prices | Q |

PCE gets its own family because the Fed's target is defined on it, and calling it `cpi.*` would
hide that. New families (`policy_rate`, `unemp`, `ois`) add rows to this table and nothing else.

**Series ID:** `{economy}.{concept}[.{variant}]`, for example `us.cpi.core.sa`,
`ca.cpi.core.trim`, `ea.fx.usd`, `us.yield.10y`, `us.gdp.real`.
- `variant` appears only when one economy has several series for one concept: seasonal
  adjustment (`sa`, `nsa`), the core definition (`trim`, `median`, `cpix`, `xfe`), or the source
  when two sources publish the same thing (`ecbref`).
- Deterministic and human-readable, like `meeting_id` and `doc_id`. No counters, no source
  codes: the ID survives a change of source.
- Dots, not underscores, because the concept is hierarchical and prefix filters
  (`series_id.str.startswith("ca.cpi.")`) are the common query.

## 1. `macro_series.parquet`: series metadata

One row per series.

| Column | Type | Notes |
|---|---|---|
| `series_id` | str | primary key, convention above |
| `economy` | str | code from the table above |
| `concept` | str | from the taxonomy |
| `variant` | str, null | see above |
| `title` | str | source's own title |
| `definition` | str | what is included or excluded, in words. Required for `cpi.core`: "core" is not the same object across economies |
| `frequency` | str | `D`, `M`, `Q` (`A`, `W` allowed later) |
| `measure` | str | what the stored number is: `index`, `level`, `rate_yoy_pct`, `rate_pct`, `fx_rate` |
| `unit` | str | e.g. `index 1982-84=100`, `percent`, `USD per EUR`, `bn chained 2017 USD` |
| `base_period` | str, null | current base of an index or chained level (`1982-84`, `2002`, `2015`); vintages can differ, see `macro_observations.base_period` |
| `seas_adj` | str | `nsa`, `sa`, `swda` (seasonally and working-day adjusted) |
| `annualized` | bool | true for SAAR levels such as US GDP |
| `source` | str | `fred`, `bea`, `statcan`, `eurostat`, `ecb`, `boc_valet`, … |
| `source_dataset` | str, null | table or dataflow: `18-10-0004-01`, `prc_hicp_midx` |
| `source_code` | str | series code at the source: FRED ID, StatCan vector, SDMX key |
| `source_url` | str | documentation or query URL, **without any key** |
| `vintage_support` | str | `alfred` (full history), `snapshots` (only what we capture from now on), `none` (market data) |
| `first_published` | date, null | first date the source published this series at all. Set when the series was back-cast (Canada's CPI-trim has values for 2015 that nobody saw until late 2016) |
| `release_group` | str, null | key into `macro_releases`: series released together share one (`ca.cpi`, `ea.hicp`) |
| `release_lag_days` | int, null | fallback lag from period end to release, used only when neither vintages nor a calendar give a date |
| `obs_time_local`, `tz` | str, str | time of day the value becomes public (statistical release, e.g. `08:30`, `America/New_York`) or is struck (market fixing, e.g. `14:15`, `Europe/Berlin`). IANA zone names |
| `counterpart` | str, null | FX only: the other economy (`us`) or the basket (`broad`) |
| `tenor` | str, null | yields only: `10y` |
| `up_means` | str, null | FX only: `domestic_appreciates` or `domestic_depreciates`, so pooled regressions do not need to parse `unit` |
| `notes` | str, null | breaks, methodology changes |

Rationale:
- **`measure` is separate from `unit`** because it decides what transformations are legal. A
  series published as a y/y rate (CPI-trim, CPI-median) must never be differenced again; a
  series published as an index must be.
- **Seasonal adjustment is part of the series, not a flag.** `us.cpi.core.sa` and
  `us.cpi.core.nsa` have different source codes, different revision behaviour (SA is revised
  every February, NSA never) and different uses (m/m needs SA; y/y is safest on NSA).
- **The role is not here.** It changes over time and several series can share it, so it has its
  own table.
- **FX and yield columns are nullable columns, not a second table.** Three sparse columns are
  cheaper to reason about than a join.

## 2. `macro_series_roles.parquet`: what the central bank calls it

One row per series × bank × role × validity interval.

| Column | Type | Notes |
|---|---|---|
| `series_id` | str | FK to `macro_series` |
| `bank` | str | bank code, as in `meetings.bank` |
| `role` | str | `target`: the measure the inflation target is defined on. `preferred_core`: a core measure the bank officially designates as its operational guide. `watched`: cited regularly in statements but not designated. `other` rows are not stored: no row means no role |
| `valid_from` | date | first day the role applies (inclusive) |
| `valid_to` | date, null | last day (inclusive); null = still valid |
| `citation` | str | URL or document that establishes the role and the date |
| `notes` | str, null | |

A role is looked up **as of the meeting's announcement date**:
`valid_from <= announcement_date <= valid_to` (null `valid_to` counts as infinity).

Rationale:
- Canada has **several** preferred cores at once (trim, median, common), and the set changed;
  the ECB designates **none**. A `role` column on the series table cannot express either.
- US CPI gets no role row at all: the Fed's target is PCE. It is still ingested because markets
  and the statement text react to it.
- `citation` is required so a role date is never a guess.

## 3. `macro_observations.parquet`: values, long format, with vintages

One row per `(series_id, period_start, known_from)`. That triple is the primary key.

| Column | Type | Notes |
|---|---|---|
| `series_id` | str | FK |
| `period_start` | date | first day of the reference period: the day itself (D), first of the month (M), first day of the quarter (Q) |
| `value` | float64 | as published, in the series' `unit`. Never null: a missing observation has no row |
| `known_from` | date | first date this value was public, in the source's local calendar. Never null |
| `known_from_basis` | str | how `known_from` was established; see the list below |
| `is_first_release` | bool, null | true if this is the first value ever published for the period; null if we cannot tell |
| `is_latest` | bool | true for the newest vintage of the period in our store (derived at build time, for convenience) |
| `status` | str | normalised: `final`, `provisional`, `flash`, `estimated` |
| `source_flag` | str, null | the source's own status code, untouched (Eurostat `p`, `e`; StatCan symbol codes) |
| `base_period` | str, null | base of this vintage, when it is an index or chained level |
| `raw_path` | str | raw file the row was parsed from |
| `flags` | str, null | comma-separated validation flags, as in `documents.flags` |

`known_from_basis`, from most to least reliable:

| Value | Meaning |
|---|---|
| `alfred` | `realtime_start` of an ALFRED vintage |
| `source_release_time` | the source stamps the data point with its release time (StatCan WDS `releaseTime`) |
| `release_calendar` | date taken from `macro_releases` (the agency's published calendar or release archive) |
| `own_snapshot` | first of our fetches in which this value appeared; an **upper bound** on the true date |
| `first_published_clamp` | the series did not exist yet when the period ended; `known_from` = `macro_series.first_published` |
| `lag_rule` | period end + `release_lag_days`; last resort, always flagged `known_from_approx` |
| `market_same_day` | daily market data: `known_from` = `period_start` |

Rationale:
- **Long format.** One schema for a monthly index, a daily yield and a quarterly level; adding a
  series adds rows, never columns.
- **`period_start` as a plain date, frequency on the series.** It follows the repo rule (dates,
  never timestamps; no format guessing), sorts and joins natively, and
  `pd.PeriodIndex(period_start, freq=...)` recovers a period when needed. Period strings
  (`2026M09`, `2026-Q3`) differ by source and would need parsing on every read.
- **Vintages are extra rows of the same table,** not a second table. A latest-only source has
  exactly one row per period, so the simple case stays simple, and the as-of query is the same.
- **Only changes are stored.** A new row is written when the value for a period differs from
  the previous vintage (this is what ALFRED's `realtime_start`/`realtime_end` ranges give
  directly). "Known until" is the next vintage's `known_from` and is not stored.
- **A status change alone writes no row.** When a flash or provisional value is confirmed
  unchanged, the existing row's `status` and `source_flag` are updated to those of the newest
  snapshot in which the value still holds. `status` therefore describes the value today; the
  as-of logic never reads it.
- **Missing days have no row.** Weekends and holidays in market data are absent, not NaN. Each
  market source declares its calendar, so the validation report can tell a holiday from a gap,
  like `expected_empty` does for documents.
- **`base_period` on the row** because ALFRED vintages of one series change base (real GDP moved
  from chained 2012 to chained 2017 dollars inside one series ID).

## 4. Vintages and real-time data

### The rule

For a decision announced on date $t$, the information set for series $s$ is

$$
\mathcal{I}_s(t) = \Big\{\, \big(p,\; x_{s,p}^{(v^{\star})}\big) \;:\; v^{\star}(p) = \max\{\, v : v < t \,\} \Big\}
$$

where $p$ is a period, $v$ is a `known_from` date, and $x_{s,p}^{(v)}$ is the value of period
$p$ published on $v$. In words: drop everything published on or after $t$, then for each period
keep the newest value that is left. The newest period that survives is "the latest print known
at the meeting".

Plugged in for `us.gdp.real`, 2026 Q2 (illustrative dates: advance 2026-07-30, second estimate
2026-08-27):
- $t$ = 2026-07-29: no vintage has $v < t$, so 2026 Q2 is not in the set; the latest known
  quarter is Q1.
- $t$ = 2026-08-20: only the advance estimate qualifies; the meeting sees the advance value.
- $t$ = 2026-09-17: both qualify, $v^{\star}$ = 2026-08-27; the meeting sees the second estimate.

### What each source can give

| Source | Vintages | What `known_from` is | Residual error |
|---|---|---|---|
| **FRED / ALFRED** (US CPI, PCE, GDP) | Full history. One request to `series/observations` with `realtime_start=1776-07-04`, `realtime_end=9999-12-31` returns every value with its real-time range | `realtime_start`, basis `alfred` | Date only, no time of day. For a series added to FRED late, the first vintage carries all earlier periods with one `realtime_start`; `first_published` handles it |
| **BEA** (PCE) | Latest only | n/a | Use ALFRED for PCE (`PCEPI`, `PCEPILFE`) so the BEA API is not needed for real-time work. BEA is useful only for detail tables |
| **StatCan WDS** | Latest only. Each data point carries a `releaseTime` *(to confirm: whether it is the first release or the last change)* | `releaseTime` if it proves to be the first release, else The Daily's release dates via `macro_releases` | Headline CPI (NSA) is not revised, so the latest value **is** the first release and nothing is lost. CPI-trim, CPI-median and CPI-common are revised (seasonal factors) *(to confirm)*: our row then pairs the true release date with a later-revised value |
| **Eurostat SDMX** | Latest only. No per-observation release time; the dataflow has one "last updated" stamp | Eurostat's release calendar via `macro_releases`: flash-estimate date for the euro-area headline and core, final-release date otherwise | The stored value is the final one, not the flash. Flash-to-final revisions of euro-area HICP are small (typically 0.0 or ±0.1 pp on the y/y rate) |
| **Daily market data** (FX, yields) | None, and none needed: fixings are not revised | `period_start`, basis `market_same_day` | Time of day matters, see section 7 |

Three rules keep the latest-only sources honest without building a vintage system for them:

1. **One row per period, dated by the release calendar.** `known_from` is the true (calendar)
   release date; `value` is whatever the source shows today; `is_first_release` is true only
   where the source's revision policy guarantees it (StatCan NSA CPI), else null.
   The approximation is declared, not hidden: `known_from_basis` and `is_first_release` say
   exactly what kind of row it is.
2. **Our own fetches become vintages from now on.** Every fetch is kept as a dated raw file
   (section 6). At build time consecutive snapshots are compared; where a value for an existing
   period changed, a new row is appended with `known_from` = the snapshot date and basis
   `own_snapshot`. Real-time history therefore accumulates for free from the first fetch,
   limited by how often we fetch.
3. **Back-cast clamp.** If `macro_series.first_published` is set, then
   `known_from = max(known_from, first_published)`, basis `first_published_clamp`. Without it,
   a release-calendar or lag rule would say the 2015 values of CPI-trim were known in 2015.

A rebasing (StatCan 2002=100, Eurostat 2015=100 to a later year) changes every value of an
index at once. Under rule 2 it shows up as one new vintage covering all periods, with a new
`base_period`. Rates computed inside one as-of slice are unaffected (section 5).

If better history is wanted later, two archives fit the same table with no schema change:
the ECB's euro-area Real-Time Database and the OECD's revisions database for GDP and CPI of
other economies *(both to confirm: availability and coverage)*. Their vintages would load as
ordinary rows with their own `known_from_basis` value.

### `macro_releases.parquet`

| Column | Type | Notes |
|---|---|---|
| `release_group` | str | as in `macro_series.release_group` |
| `period_start` | date | reference period |
| `release_kind` | str | `first`, `flash`, `final`, `revision` |
| `release_date` | date | local date of the release |
| `calendar_source` | str | URL of the calendar or release-archive page (saved in raw) |

Needed only for latest-only sources; ALFRED series do not use it. It keeps the build
deterministic and auditable: every `release_calendar` date in `macro_observations` traces to a
row here and to a raw file.

## 5. Transformations

**Stored:** levels, indices and rates exactly as published, at the source's full precision.
**Not stored in `macro_observations`:** anything we compute. Derived rates are functions
(a future `cb_nlp.macro.transform`), and their per-meeting results are materialised in the
derived table `meeting_macro.parquet`.

Let $P_{m\mid t}$ be the value of period $m$ in the as-of set $\mathcal{I}_s(t)$ of section 4.

$$
\pi^{yoy}_{m\mid t} = 100\left(\frac{P_{m\mid t}}{P_{m-12\mid t}} - 1\right),\qquad
\pi^{mom}_{m\mid t} = 100\left(\frac{P_{m\mid t}}{P_{m-1\mid t}} - 1\right),\qquad
g^{saar}_{q\mid t} = 100\left[\left(\frac{Y_{q\mid t}}{Y_{q-1\mid t}}\right)^{4} - 1\right]
$$

$\pi^{yoy}$ is the 12-month rate, $\pi^{mom}$ the one-month rate (meaningful on SA series only),
$g^{saar}$ quarterly growth at an annual rate. Numerator and denominator both carry "$\mid t$":
**both come from the same as-of slice.**

Illustrative values:
- $P_m = 320.0$, $P_{m-12} = 310.0$: $\pi^{yoy} = 100(320/310 - 1) = 3.23$.
- $P_m = 320.0$, $P_{m-1} = 319.2$: $\pi^{mom} = 0.25$, about $3.0$ at an annual rate.
- $Y_q = 23{,}500$, $Y_{q-1} = 23{,}380$: quarterly growth $0.51\%$, $g^{saar} = 2.07$.

**Why rates are computed, and inside the slice.** A stored rate freezes one choice of vintage
for the denominator. If the numerator is the first release and the denominator has since been
revised by a factor $(1+\delta)$, the mixed rate is

$$
\tilde{\pi} = 100\left(\frac{P_m}{P_{m-12}(1+\delta)} - 1\right) \approx \pi^{yoy} - 100\,\delta\left(1 + \frac{\pi^{yoy}}{100}\right)
$$

so the error is about $100\,\delta$ percentage points, one for one with the revision:
- $\delta = 0.001$ (a typical seasonal revision): error $\approx 0.10$ pp, the size of a
  CPI surprise.
- $\delta = 0.01$ (a benchmark GDP revision): error $\approx 1.0$ pp.
- A rebasing that turns an index level of 160 into 100 has $\delta = 100/160 - 1 = -0.375$:
  the mixed rate is meaningless. The builder therefore requires equal `base_period` in numerator
  and denominator and returns null with a flag otherwise.

**Rules by `measure`:**

| `measure` | y/y | m/m or q/q |
|---|---|---|
| `index`, `level` | computed as above | computed; set to null unless `seas_adj` is `sa`/`swda` |
| `rate_yoy_pct` (CPI-trim, CPI-median) | the stored value itself | null: no index exists |
| `rate_pct` (yields) | n/a | change in percentage points over a window |
| `fx_rate` | n/a | log change over a window, $100\,\ln(S_{d_1}/S_{d_0})$ |

**Rounding caveat.** A rate computed from a published index can differ from the agency's
headline rate, which is computed from unrounded data. With an index rounded to $h$ decimals the
worst-case error is roughly $2 \times 100 \times 0.5 \cdot 10^{-h} / P$ pp:
- StatCan, 1 decimal, $P \approx 160$: up to $0.06$ pp, enough to move a rate printed to one
  decimal.
- Eurostat, 2 decimals, $P \approx 130$: up to $0.008$ pp.
- FRED CPI, 3 decimals, $P \approx 320$: negligible.

If an analysis needs "the number in the press release", ingest the agency's published rate as
its own series with `measure = rate_yoy_pct` (variant `yoy_pub`). The schema needs no change.

### `meeting_macro.parquet` (derived, rebuildable)

One row per meeting × series: the as-of snapshot the analyses will actually use.

| Column | Type | Notes |
|---|---|---|
| `meeting_id`, `series_id` | str | key |
| `asof_date` | date | the meeting's `announcement_date` |
| `period_start` | date | latest period known at `asof_date` |
| `value` | float64 | its value in the as-of slice |
| `known_from`, `known_from_basis` | date, str | of that row |
| `is_first_release` | bool, null | of that row. Null or false with a non-`alfred` basis means the value may include revisions made after the meeting (latest-only sources, section 4) |
| `yoy`, `chg_1` | float64, null | y/y and one-period change, computed inside the slice per the table above |
| `age_days` | int | `asof_date - known_from`: how stale the print was |
| `yoy_expost` | float64, null | the same period's y/y in today's data; for measuring revisions, **never** as a regressor |
| `role` | str, null | role of the series for this bank on `asof_date` (from `macro_series_roles`) |
| `same_day_release` | bool | a newer value was published **on** `asof_date` and was excluded (section 7) |
| `flags` | str, null | |

It is a cache of one specific join. Anything else (other horizons, other as-of dates such as the
minutes' release date) is computed from `macro_observations` with the same functions.

## 6. Raw layer

Same principles as `data/raw/banks/`: bytes as served, one manifest line per fetch attempt,
processed tables rebuildable offline. A raw store for this already exists, uncommitted, in
`src/cb_nlp/ingest/macro/store.py` (written by the CPI fetching agent on 2026-12-05). This
section adopts its conventions and states what the schema needs from it.

**Paths.** `data/raw/macro/<source>/<kind>/<name>/<YYYYMMDDTHHMMSSZ>_<sha256[:8]>.<ext>`:
- `<kind>` is the request type: `observations`, `metadata`, `page`, later `vintages` and
  `release_calendar`;
- `<name>` is the source's series code or dataset;
- the UTC retrieval time to the second plus a hash prefix means two fetches can never collide.

```
data/raw/macro/fred/observations/CPILFESL/20261205T150637Z_b9f25047.csv
data/raw/macro/statcan/metadata/18100256/20261205T150648Z_1e8e2231.json
data/raw/macro/eurostat/observations/prc_hicp_midx/20261205T150833Z_88699609.json
data/raw/macro/fred/vintages/CPILFESL/<time>_<sha8>.json            # future: ALFRED, needs the key
data/raw/macro/eurostat/release_calendar/hicp/<time>_<sha8>.html    # future
```

Two deliberate differences from the bank store:
- **A fetch never overwrites.** `Store.get(refresh=True)` replaces the file for a URL, which is
  right for a calendar page and wrong here: yesterday's file is the only record of what the
  source said yesterday. Every retrieval is kept as a new write-once file. If the bytes equal
  the latest stored file's, no file is written and the manifest line points at the existing
  one with `unchanged: true`.
- **Its own manifest,** `data/raw/macro/manifest.jsonl`, because the fields differ and the
  cache key is not the bare URL.

**Manifest fields** (as the existing store writes them):

| Field | Notes |
|---|---|
| `source`, `kind`, `name` | as in the path |
| `series` | list of source codes the response covers |
| `method`, `url`, `body` | `GET`/`POST`; URL and POST body **with secrets redacted** (below) |
| `auth_mode` | `api_key`, `keyless` or `none`: which access route produced the file |
| `retrieved_at` | UTC timestamp, same format as `fetched_at` in the bank manifest |
| `status`, `content_type`, `bytes`, `sha256`, `raw_path`, `error` | as in the bank manifest |
| `unchanged` | true if the bytes equal the previous snapshot; `raw_path` then names that file |
| `source_updated`, `source_updated_basis` | the source's own "last updated" stamp and where it came from (FRED `last_updated`, StatCan `releaseTime`, Eurostat `updated`) |
| `summary` | `{series_code: {first, last, n}}`: a quick coverage check without opening the file |

What the schema takes from the manifest:
- `retrieved_at` (its UTC date) is the `known_from` of any `own_snapshot` row a file produces.
- `source_updated` is a tighter bound than `retrieved_at` when it lies between two of our
  snapshots, and may be used for `known_from` with basis `own_snapshot`.
- `auth_mode` decides vintage support for FRED. The first fetch ran `keyless` (the public
  `fredgraph.csv` download), which is **latest-only**. ALFRED vintages need the API route, so
  until a key is in `.env`, the US series behave like StatCan's: `vintage_support = snapshots`.

Cache policy: online, a request is repeated when its last successful retrieval is older than a
per-source `refresh_after` (one day is enough for the three CPI sources); offline, the builder
reads every snapshot in time order.

**Keeping API keys out of what is stored.** Keys are read from `.env`, never from code or the
command line. The existing entries are lower-case (`bea_api_key`); the FRED key is expected as
`fred_api_key`. No such entry exists in `.env` as of 2026-12-05, which is why the first FRED
fetch was keyless.

A request is built from three parts: base URL, public parameters and secret parameters. The
secret is merged in only at send time; the real URL exists only in memory. Four places could
leak it, and each needs its own guard (the existing store's scrubber covers all four; the
schema's requirement is that it stays that way):

1. **Manifest `url` and `body`.** Secret parameters (`api_key`, `UserID`, `token`, …) are
   replaced by a literal placeholder before the line is written.

   ```
   sent:    https://api.stlouisfed.org/fred/series/observations?series_id=CPILFESL&api_key=<32 chars>&file_type=json&realtime_start=1776-07-04&realtime_end=9999-12-31
   stored:  https://api.stlouisfed.org/fred/series/observations?series_id=CPILFESL&api_key=REDACTED&file_type=json&realtime_start=1776-07-04&realtime_end=9999-12-31
   ```
2. **Manifest `error`.** `requests` exceptions embed the full URL, so every string written to
   the manifest also passes through a scrubber that replaces the secret's **value**.
3. **Logs.** `http.py` logs the URL on retries and failures. The same value-scrubber must sit
   on the log path.
4. **Response bodies.** Some APIs echo the request, key included (the BEA API returns its
   request parameters, `UserID` among them *(to confirm)*). Before a body is written, it is
   searched for the secret's value; if found, the value is replaced by `REDACTED` and `sha256`
   is the hash of the stored bytes. This is the one declared exception to "bytes exactly as
   served", and the manifest line should say so (a `body_redacted` field, not yet in the store).

A unit test should assert that no configured secret value occurs anywhere under
`data/raw/macro/`, manifest included. StatCan WDS and Eurostat need no key.

## 7. Linking to `meetings.parquet`

**Keys.** `meetings.bank` → `economy` through `ECONOMY_OF_BANK`; as-of date = `announcement_date`
(not `decision_date`: the two differ for 88 Norges Bank meetings and one Fed meeting).
`meetings.parquet` stores dates as Python `date` objects (`object` dtype in pandas); convert
both sides with `pd.to_datetime` before comparing.

**Recipe.** A plain `pd.merge_asof` on `known_from` is wrong for revised series: the most
recent publication before a meeting can be a revision of an old period. Do it in two steps:

```python
def asof_slice(obs: pd.DataFrame, t: pd.Timestamp) -> pd.DataFrame:
    """Newest vintage of every period, using only what was public before t."""
    known = obs[obs["known_from"] < t]                       # strict: see same-day rule
    known = known.sort_values(["series_id", "period_start", "known_from"])
    return known.groupby(["series_id", "period_start"]).tail(1)

snap = asof_slice(obs, t)
latest = snap.sort_values("period_start").groupby("series_id").tail(1)   # latest print
# y/y: look up period_start - 12 months in the SAME `snap`, never in `obs`
```

`meeting_macro.parquet` is this recipe run for every meeting and every series of the meeting's
economy (cross-economy series, such as US CPI for a BoC meeting, are an option of the builder).
With about 1,000 meetings and observation tables of a few hundred thousand rows, a loop over
distinct announcement dates is fast enough in pandas.

**Same-day releases.** `announcement_date` and `known_from` are dates without times, and a
statistical release can land on the morning of a decision (the US CPI for May 2024 came out at
08:30 ET on 2024-06-12; the FOMC statement followed at 14:00 ET). The default is the strict
inequality `known_from < announcement_date`: it can never look ahead, at the price of dropping a
print the committee had seen. Every such tie is flagged in `meeting_macro.same_day_release`, so
an analysis can switch to `<=` for those rows knowingly. `obs_time_local` and `tz` on the series
are stored so the tie can be resolved properly once meetings carry an announcement time.

**Time zones in cross-economy joins.** Dates are local to the source and to the bank. The strict
rule stays free of look-ahead as long as no release happens late in the evening far to the west
of the announcing bank. A release at local hour $r$ on day $d$ leaks into an announcement at
local hour $a$ on day $d+1$, in a zone $\Delta$ hours ahead, only if

$$ r > a + 24 - \Delta . $$

The threshold falls with an early announcement and a large $\Delta$. Among the 11 economies
(usual announcement hours *to confirm*):
- Bank of Korea ($a \approx 10$, UTC+9) against a Mexican release (UTC-6, $\Delta = 15$):
  threshold $19$. This is the binding pair.
- Bank of Korea against a US release in winter ($\Delta = 14$): threshold $20$.
- RBA ($a = 14.5$, UTC+11 in summer) against a US release ($\Delta = 16$): threshold $22.5$.

Statistical releases come out in the morning ($r \approx 6$ to $9$), far below 19, so there is
no leak. A daily market close in the Americas (17:00) is also below it. In the other direction
the rule only errs on the safe side (a Japanese release at 08:30 JST is excluded from a Fed
decision later that same calendar date, although it was known 18 hours earlier).

**Market reactions.** These are event windows, not as-of joins. For a daily series $S$ and an
announcement at instant $\tau$:

$$ \Delta S = S_{\text{post}} - S_{\text{pre}} $$

where $S_{\text{pre}}$ is the last observation struck before $\tau$ and $S_{\text{post}}$ the
first struck after it (log difference for FX, percentage points for yields). Which calendar days
those are depends on `obs_time_local`/`tz` of the series against the announcement time:
- Fed at 14:00 ET, US Treasury yield at the New York close: pre = close of $d-1$, post = close
  of $d$.
- Fed at 14:00 ET, ECB reference rate struck at about 14:15 CET (08:15 ET): the day-$d$ fixing
  is **before** the announcement, so pre = $d$, post = $d+1$.
- ECB at 14:15 CET (13:45 before 2022 *(to confirm)*), ECB reference rate at about 14:15 CET:
  too close to call from daily data; use another source or a two-day window.

Until meetings carry an announcement time, the event-window helper needs a per-bank table of
usual announcement times (an open question below). Daily data cannot separate the statement
from the press conference; that would need intraday data, which is out of scope.

## Example rows

Shapes are definitive; codes, dates and values are illustrative.

### `macro_series`

Selected columns; null columns omitted.

| `series_id` | `economy` | `concept` | `variant` | `frequency` | `measure` | `unit` | `seas_adj` | `source` | `source_dataset` | `source_code` | `vintage_support` | `first_published` | `obs_time_local`, `tz` |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `us.cpi.core.sa` | `us` | `cpi.core` | `sa` | M | `index` | index 1982-84=100 | `sa` | `fred` | | `CPILFESL` | `alfred` | | 08:30 America/New_York |
| `ca.cpi.headline` | `ca` | `cpi.headline` | | M | `index` | index 2002=100 | `nsa` | `statcan` | `18-10-0004-01` | `v41690973` | `snapshots` | | 08:30 America/Toronto |
| `ca.cpi.core.cpix` | `ca` | `cpi.core` | `cpix` | M | `index` | index 2002=100 | `nsa` | `statcan` | `18-10-0256-01` | *(to confirm)* | `snapshots` | | 08:30 America/Toronto |
| `ca.cpi.core.trim` | `ca` | `cpi.core` | `trim` | M | `rate_yoy_pct` | percent | `sa` | `statcan` | `18-10-0256-01` | `v108785715` | `snapshots` | 2016-12-22 | 08:30 America/Toronto |
| `ea.cpi.headline` | `ea` | `cpi.headline` | | M | `index` | index 2015=100 *(to confirm)* | `nsa` | `eurostat` | `prc_hicp_midx` | `M.I15.CP00.EA` *(to confirm)* | `snapshots` | | 11:00 Europe/Luxembourg |
| `ea.fx.usd` | `ea` | `fx.usd` | | D | `fx_rate` | USD per EUR | `nsa` | `ecb` | `EXR` | `D.USD.EUR.SP00.A` | `none` | | 14:15 Europe/Berlin |
| `us.gdp.real` | `us` | `gdp.real` | | Q | `level` | bn chained 2017 USD | `sa` | `fred` | | `GDPC1` | `alfred` | | 08:30 America/New_York |

Further columns for these rows:
- `us.cpi.core.sa`: `definition` = "All items less food and energy, all urban consumers".
- `ca.cpi.core.trim`: `definition` = "Trimmed mean: excludes the 20% of the weighted monthly
  price changes at each tail of the distribution; published as a 12-month rate only";
  `release_group` = `ca.cpi`.
- `ea.cpi.headline`: `title` = "HICP - all items, euro area (changing composition)";
  `release_group` = `ea.hicp`.
- The Eurostat key and base year are *to confirm* against what the fetch returned: Eurostat
  changes the HICP reference year and classification from time to time.
- `ea.fx.usd`: `counterpart` = `us`; `up_means` = `domestic_appreciates`.
- `us.gdp.real`: `annualized` = true.

### `macro_series_roles`

| `series_id` | `bank` | `role` | `valid_from` | `valid_to` | `citation` |
|---|---|---|---|---|---|
| `us.pce.headline` | `fed` | `target` | 2012-01-25 | | Statement on Longer-Run Goals and Monetary Policy Strategy |
| `us.pce.core` | `fed` | `watched` | 2012-01-25 | | FOMC statements and SEP |
| `ca.cpi.headline` | `boc` | `target` | 1991-02-26 | | Inflation-control target agreements |
| `ca.cpi.core.cpix` | `boc` | `preferred_core` | 2001-05-01 | 2016-12-31 | Renewal of the Inflation-Control Target, Oct 2016 |
| `ca.cpi.core.trim` | `boc` | `preferred_core` | 2017-01-01 | | same |
| `ca.cpi.core.median` | `boc` | `preferred_core` | 2017-01-01 | | same |
| `ca.cpi.core.common` | `boc` | `preferred_core` | 2017-01-01 | *(to confirm: the Bank later stopped emphasising CPI-common)* | same |
| `ea.cpi.headline` | `ecb` | `target` | 1999-01-01 | | ECB monetary policy strategy |
| `ea.cpi.core.xfe` | `ecb` | `watched` | 2015-01-01 | | Monetary policy statements |

There is no row for `us.cpi.core.sa`: the Fed gives CPI no role. A BoC meeting announced on
2016-12-07 finds `cpix` as the preferred core; one on 2017-01-18 finds trim, median and common.
The dates of the Canadian switch are *to confirm* against the renewal document.

### `macro_observations`

US core CPI: first release, then the annual seasonal revision as a second vintage.

| `series_id` | `period_start` | `value` | `known_from` | `known_from_basis` | `is_first_release` | `is_latest` | `status` | `base_period` |
|---|---|---|---|---|---|---|---|---|
| `us.cpi.core.sa` | 2024-12-01 | 323.383 | 2025-01-15 | `alfred` | true | false | `final` | 1982-84 |
| `us.cpi.core.sa` | 2024-12-01 | 323.296 | 2025-02-12 | `alfred` | false | true | `final` | 1982-84 |

Canada CPI-trim: a back-cast period clamped to the series' first publication, and an ordinary
month followed by a revision caught by our own snapshots. `is_first_release` is null on the
2.8 row: the series is revisable and no snapshot proves 2.8 was the very first print.

| `series_id` | `period_start` | `value` | `known_from` | `known_from_basis` | `is_first_release` | `is_latest` | `status` |
|---|---|---|---|---|---|---|---|
| `ca.cpi.core.trim` | 2015-06-01 | 1.9 | 2016-12-22 | `first_published_clamp` | | true | `final` |
| `ca.cpi.core.trim` | 2026-10-01 | 2.8 | 2026-11-17 | `release_calendar` | | false | `final` |
| `ca.cpi.core.trim` | 2026-10-01 | 2.9 | 2026-12-15 | `own_snapshot` | false | true | `final` |

With these rows, a BoC meeting in July 2015 gets **no** CPI-trim value (correct: it did not
exist), and its preferred core, by the roles table, is CPIX anyway.

Euro-area HICP: latest-only source, one row per period, dated by the flash release.

| `series_id` | `period_start` | `value` | `known_from` | `known_from_basis` | `is_first_release` | `is_latest` | `status` | `source_flag` | `base_period` |
|---|---|---|---|---|---|---|---|---|---|
| `ea.cpi.headline` | 2026-09-01 | 131.42 | 2026-10-01 | `release_calendar` | | true | `final` | | 2015 |
| `ea.cpi.headline` | 2026-10-01 | 131.71 | 2026-10-30 | `release_calendar` | | true | `final` | | 2015 |
| `ea.cpi.headline` | 2026-11-01 | 131.50 | 2026-12-01 | `release_calendar` | true | true | `flash` | `p` | 2015 |

The October flash came out on the last business day of October itself: `known_from` can precede
the period's end, so the validation rule is `known_from > period_start`, not `>= period_end`.

Daily FX (future):

| `series_id` | `period_start` | `value` | `known_from` | `known_from_basis` | `is_first_release` | `is_latest` | `status` |
|---|---|---|---|---|---|---|---|
| `ea.fx.usd` | 2026-12-03 | 1.0612 | 2026-12-03 | `market_same_day` | true | true | `final` |
| `ea.fx.usd` | 2026-12-04 | 1.0587 | 2026-12-04 | `market_same_day` | true | true | `final` |

Quarterly GDP with two vintages (future):

| `series_id` | `period_start` | `value` | `known_from` | `known_from_basis` | `is_first_release` | `is_latest` | `status` | `base_period` |
|---|---|---|---|---|---|---|---|---|
| `us.gdp.real` | 2026-01-01 | 23,380.0 | 2026-06-25 | `alfred` | false | true | `final` | 2017 |
| `us.gdp.real` | 2026-04-01 | 23,500.0 | 2026-07-30 | `alfred` | true | false | `final` | 2017 |
| `us.gdp.real` | 2026-04-01 | 23,541.2 | 2026-08-27 | `alfred` | false | true | `final` | 2017 |

For a meeting announced 2026-08-20 the slice holds Q2 = 23,500.0 and
$g^{saar} = 100[(23500/23380)^4 - 1] = 2.07$. For one announced 2026-09-17 it holds
Q2 = 23,541.2 and $g^{saar} = 2.79$. The 0.7 pp gap is the look-ahead bias that using today's
data for the August meeting would introduce.

## Validation (part of "done" when this is built)

- `(series_id, period_start, known_from)` is unique; `known_from > period_start` for
  non-market series; `known_from` is non-decreasing across vintages of a period.
- Every series has an expected coverage window and frequency; missing periods inside it are
  reported unless declared (market holidays, the months a statistical agency did not publish).
- Every `release_calendar` row traces to `macro_releases`; every row traces to a `raw_path`
  present in the manifest.
- Role intervals for one `(bank, role)` may overlap (Canada) but a series may not hold two
  roles for one bank on one date.
- Spot-check computed y/y against the agency's published rate for several months per series;
  differences above the rounding bound of section 5 are bugs.
- No secret value anywhere under `data/raw/macro/`.

## Open questions

1. **Same-day releases.** Default is strict (`known_from < announcement_date`), with ties
   flagged. Is that the right default, or should `meetings` gain an `announcement_time` (with
   time zone) so ties resolve exactly? The market-reaction windows need that time anyway; the
   stopgap is a per-bank table of usual announcement times.
2. **Which US measure is "inflation known at the decision"?** The Fed's target is PCE, the
   market-moving print is CPI. Proposed: ingest both from FRED/ALFRED, give roles only to PCE.
   Is BEA needed at all, given ALFRED has PCE vintages and BEA has not?
3. **FRED key.** `.env` has no `fred_api_key` entry, so the first fetch used the keyless CSV
   route, which has no vintages. Will you add a key? Without it the US series are latest-only
   and the ALFRED design in section 4 stays unused. Also confirm that a body scrub is an
   acceptable exception to "bytes exactly as served" for APIs that echo the key.
4. **Latest-only sources: how much real-time accuracy is needed?** Proposed: release-calendar
   dates plus revised values for history, own snapshots from now on. If first-release values
   matter for Canada's core measures or the euro-area flash, the alternatives are the ECB
   Real-Time Database, the OECD revisions database, or scraping the original releases
   (The Daily, Eurostat euro indicators). Worth it?
5. **Snapshot frequency.** Own-snapshot vintages are only as fine as our fetch schedule.
   Monthly after each release, or a scheduled daily fetch?
6. **Canada role dates and CPI-common.** The CPIX → trim/median/common switch dates
   (announced October 2016, effective 2017) and the later de-emphasis of CPI-common need a
   citation each. Should CPI-common's role end, or stay with a note?
7. **Euro-area choices.** Aggregate with changing composition (`EA`) or a fixed one? Which
   "core" is the watched one: excluding energy and food, or excluding energy and unprocessed
   food? For yields, which sovereign stands for `ea` (Bund, an ECB AAA curve, or several
   countries as separate series)?
8. **Published rates as series.** Should the agencies' own y/y rates be ingested next to the
   indices from the start (the "press release number"), or only computed rates until a
   rounding difference actually matters?
9. **Cross-economy context.** Should `meeting_macro` hold only the bank's own economy, or also
   a fixed set of foreign series (US CPI, US yields, the bilateral USD rate) for every bank?
10. **Seasonal adjustment by default.** Proposed: y/y from NSA where it exists, m/m from SA,
    both stored as separate series. Acceptable, or one series per concept only?
11. **Non-US GDP vintages.** GDP is where revisions are largest and only the US has ALFRED.
    Decide before GDP ingestion whether an OECD-type vintage source is required or own
    snapshots are enough.
12. **Data licences.** FRED redistributes third-party series under varying terms; ECB, Eurostat
    and StatCan have open licences with attribution. Raw and processed data stay out of git
    either way; anything to check before sharing derived tables?
