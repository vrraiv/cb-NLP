"""Derived table ``meeting_macro``: the as-of snapshot of each meeting's own-economy series.

For meeting announced on date t and series s (docs/macro_data_schema.md sections 4, 5, 7):

    slice(t) = newest vintage of every period among rows with known_from < t       (strict)
    P_{m|t}  = value of period m in slice(t);  m* = newest period in slice(t)
    yoy      = 100 (P_{m*|t} / P_{m*-12|t} - 1)    index series, equal base_period required
             = stored value                        published y/y rate series
    chg_1    = 100 (P_{m*|t} / P_{m*-1|t} - 1)     only for sa/swda index series

Both numerator and denominator come from the same slice. ``same_day_release`` is true when a row
of the series has known_from == t (excluded by the strict rule).
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from cb_nlp.ingest.macro.catalogue import (
    BY_ID,
    ECONOMY_OF_BANK,
    MEETING_MACRO_BANKS,
    MOM_ONLY_FROM_SA,
    STRICT_SAME_DAY,
    YOY_FROM_NSA_WHEN_AVAILABLE,
)

MM_COLS = [
    "meeting_id",
    "series_id",
    "asof_date",
    "period_start",
    "value",
    "known_from",
    "known_from_basis",
    "is_first_release",
    "yoy",
    "chg_1",
    "age_days",
    "yoy_expost",
    "role",
    "same_day_release",
    "flags",
]


def _shift_month(d: date, n: int) -> date:
    k = d.year * 12 + d.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def asof_slice(obs: pd.DataFrame, t: date, strict: bool = STRICT_SAME_DAY) -> pd.DataFrame:
    """Newest vintage of every period using only rows public before (or, if not strict, on) t."""
    known = obs[obs.known_from < t] if strict else obs[obs.known_from <= t]
    return known.sort_values(["period_start", "known_from"]).groupby("period_start").tail(1)


def _same_base(a: object, b: object) -> bool:
    return (pd.isna(a) and pd.isna(b)) or a == b


def compute_rates(
    measure: str,
    seas_adj: str,
    has_twin: bool,
    slice_: pd.DataFrame,
    latest_period: date,
    value: float,
    base: str | None,
) -> tuple[float | None, float | None, str | None]:
    """(yoy, chg_1, flag) for the newest period of an as-of slice."""
    if measure == "rate_yoy_pct":
        return value, None, None
    by_p = slice_.set_index("period_start")
    yoy = chg = None
    flag = None
    if not (YOY_FROM_NSA_WHEN_AVAILABLE and seas_adj == "sa" and has_twin):
        prev = _shift_month(latest_period, -12)
        if prev in by_p.index:
            if _same_base(by_p.at[prev, "base_period"], base):
                yoy = 100 * (value / by_p.at[prev, "value"] - 1)
            else:
                flag = "yoy_base_mismatch"
    if seas_adj in ("sa", "swda") or not MOM_ONLY_FROM_SA:
        prev1 = _shift_month(latest_period, -1)
        if prev1 in by_p.index and _same_base(by_p.at[prev1, "base_period"], base):
            chg = 100 * (value / by_p.at[prev1, "value"] - 1)
    return yoy, chg, flag


def role_on(roles: pd.DataFrame, series_id: str, bank: str, t: date) -> str | None:
    r = roles[(roles.series_id == series_id) & (roles.bank == bank)]
    for x in r.itertuples():
        if x.valid_from <= t and (x.valid_to is None or pd.isna(x.valid_to) or t <= x.valid_to):
            return x.role
    return None


def build_meeting_macro(
    obs: pd.DataFrame,
    series: pd.DataFrame,
    roles: pd.DataFrame,
    meetings: pd.DataFrame,
    banks: tuple[str, ...] = MEETING_MACRO_BANKS,
) -> pd.DataFrame:
    by_series = {sid: g.reset_index(drop=True) for sid, g in obs.groupby("series_id")}
    latest_all = {sid: g[g.is_latest] for sid, g in by_series.items()}
    meta = series.set_index("series_id")
    rows: list[dict] = []
    m = meetings[meetings.bank.isin(banks)]
    for mt in m.itertuples():
        t = mt.announcement_date
        t = t.date() if hasattr(t, "date") and not isinstance(t, date) else t
        if isinstance(t, pd.Timestamp):
            t = t.date()
        econ = ECONOMY_OF_BANK[mt.bank]
        for sid in meta.index[meta.economy == econ]:
            g = by_series.get(sid)
            if g is None:
                continue
            snap = asof_slice(g, t)
            if snap.empty:
                continue
            last = snap.sort_values("period_start").iloc[-1]
            spec = BY_ID[sid]
            md = meta.loc[sid]
            yoy, chg, flag = compute_rates(
                md.measure,
                md.seas_adj,
                spec.twin is not None,
                snap,
                last["period_start"],
                last["value"],
                last["base_period"],
            )
            exp = latest_all[sid]
            ex = exp[exp.period_start == last["period_start"]]
            yoy_exp = None
            if not ex.empty:
                yoy_exp = compute_rates(
                    md.measure,
                    md.seas_adj,
                    spec.twin is not None,
                    exp,
                    last["period_start"],
                    ex.iloc[-1]["value"],
                    ex.iloc[-1]["base_period"],
                )[0]
            row_flags = last["flags"] if isinstance(last["flags"], str) else None
            tied = g[g.known_from == t]
            same_day = not tied.empty
            tie_flag = "same_day_approx" if (tied.known_from_basis == "lag_rule").any() else None
            flags = ",".join(f for f in (row_flags, flag, tie_flag) if f) or None
            rows.append(
                {
                    "meeting_id": mt.meeting_id,
                    "series_id": sid,
                    "asof_date": t,
                    "period_start": last["period_start"],
                    "value": float(last["value"]),
                    "known_from": last["known_from"],
                    "known_from_basis": last["known_from_basis"],
                    "is_first_release": None
                    if pd.isna(last["is_first_release"])
                    else bool(last["is_first_release"]),
                    "yoy": yoy,
                    "chg_1": chg,
                    "age_days": (t - last["known_from"]).days,
                    "yoy_expost": yoy_exp,
                    "role": role_on(roles, sid, mt.bank, t),
                    "same_day_release": same_day,
                    "flags": flags,
                }
            )
    return pd.DataFrame(rows, columns=MM_COLS)
