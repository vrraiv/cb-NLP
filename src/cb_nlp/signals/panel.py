"""Banks side by side: each bank's latest stance at every month end, and how far it is from the
other banks' (stage 4 of ``docs/nlp_plan.md``, cross-bank).

    uv run python -m cb_nlp.signals.panel

For bank ``b`` and date ``t``, ``x_b(t)`` is the signal of the bank's latest text released on or
before ``t`` (not older than ``MAX_AGE_DAYS``). Levels are not comparable across banks (each
has its own style), so each series is standardised within its bank:

    z_b(t) = (x_b(t) - mean_b) / sd_b

``z_full`` takes ``mean_b`` and ``sd_b`` over all of the bank's texts: use it to describe.
``z_expanding`` takes them over the bank's texts released earlier (at least ``MIN_PAST``): use
it for anything that predicts, since it uses nothing unknown at ``t``. Then

    others_b(t)     = mean of z_a(t) over the other banks a with a value
    deviation_b(t)  = z_b(t) - others_b(t)
    D(a, b, t)      = z_a(t) - z_b(t)            (the pairs table)

``deviation`` is positive when the bank sounds more hawkish, relative to its own habit, than
the others do relative to theirs. ``z_se`` is the sampling error of ``z_full`` from the number
of sentences in the text (``se_stance`` of :mod:`.meeting` over ``sd_b``); the error of
``D(a, b, t)`` is ``sqrt(z_se_a^2 + z_se_b^2)``. With 11 banks the 55 pairs hold 10 independent contrasts:
``D(a, b) = deviation_a - deviation_b`` up to the two banks' different sets of "others".
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from cb_nlp.paths import PROCESSED
from cb_nlp.signals import meeting

PANEL = PROCESSED / "stance_panel.parquet"
PAIRS = PROCESSED / "stance_divergence.parquet"
MIN_PAST = 8
MAX_AGE_DAYS = 120  # a quarterly bank (SNB) is at most about 100 days stale
MIN_OTHERS = 5
MIN_SENTENCES = 5  # a text with fewer has no value: one "rates unchanged" line is not a stance
SERIES = {  # name -> (doc_role, variant) of :mod:`.meeting`
    "statement": ("decision_text", "canonical"),
    "deliberation": ("deliberation_text", "canonical"),
    "pressconf": ("pressconf_text", "opening"),
}


def text_scores(
    signals: pd.DataFrame,
    doc_role: str,
    variant: str = "canonical",
    column: str = "stance",
    min_past: int = MIN_PAST,
    boj_summary: bool = False,
    min_sentences: int = 1,
) -> pd.DataFrame:
    """One row per text of the role and variant with a value: the value, the sentences behind it
    and its two standardised forms, in the order of release within each bank. With
    ``boj_summary``, the Bank of Japan's texts are its Summaries of Opinions instead. Texts
    with fewer than ``min_sentences`` sentences behind the value are left out."""
    pick = (signals["doc_role"] == doc_role) & (signals["variant"] == variant)
    if boj_summary:
        boj = signals["bank"] == "boj"
        pick = (pick & ~boj) | (boj & (signals["variant"] == "summary_of_opinions"))
    out = signals[pick & signals[column].notna() & (signals[f"n_{column}"] >= min_sentences)]
    keep = ["bank", "meeting_id", "doc_id", "release_date", column, f"n_{column}"]
    has_se = f"se_{column}" in out
    out = out[[*keep, f"se_{column}"] if has_se else keep].rename(
        columns={column: "value", f"n_{column}": "n", f"se_{column}": "se"}
    )
    out["release_date"] = pd.to_datetime(out["release_date"]).astype("datetime64[ns]")
    out = out.sort_values(["bank", "release_date"]).reset_index(drop=True)
    by = out.groupby("bank")["value"]
    out["z_full"] = (out["value"] - by.transform("mean")) / by.transform("std")
    if has_se:  # the sampling error of the text's value, in the units of z_full
        out["z_se"] = out.pop("se") / by.transform("std")
    past = by.shift(1).groupby(out["bank"])
    mean = past.transform(lambda s: s.expanding(min_periods=min_past).mean())
    sd = past.transform(lambda s: s.expanding(min_periods=min_past).std())
    out["z_expanding"] = (out["value"] - mean) / sd
    return out


def latest(
    texts: pd.DataFrame,
    when: pd.DataFrame,
    *,
    strict: bool,
    max_age: int = MAX_AGE_DAYS,
) -> pd.DataFrame:
    """For each row of ``when`` (``bank``, ``date``), the bank's latest text released on or
    before the date (before it, if ``strict``) and not older than ``max_age`` days. Rows keep
    the order of ``when``; columns of ``texts`` are null where there is no such text."""
    left = when[["bank", "date"]].copy()
    left["date"] = pd.to_datetime(left["date"]).astype("datetime64[ns]")  # one resolution
    left["_row"] = np.arange(len(left))
    found = pd.merge_asof(
        left.sort_values("date"),
        texts.sort_values("release_date"),
        left_on="date",
        right_on="release_date",
        by="bank",
        allow_exact_matches=not strict,
    )
    found["age_days"] = (found["date"] - found["release_date"]).dt.days
    stale = found["age_days"] > max_age
    cols = [c for c in found if c not in ("bank", "date", "_row")]
    found.loc[stale, cols] = np.nan
    return found.sort_values("_row").drop(columns="_row").reset_index(drop=True)


def others_mean(
    values: pd.DataFrame, z: str, min_others: int = MIN_OTHERS
) -> tuple[pd.Series, pd.Series]:
    """For each row of ``values`` (``date``, ``bank``, ``z``): the mean of the other banks' ``z``
    on that date, null with fewer than ``min_others`` of them, and how many there are."""
    by = values.groupby("date")[z]
    total, count = by.transform("sum"), by.transform("count")
    own = values[z].notna()
    n = count - own.astype(int)
    mean = (total - values[z].fillna(0.0)) / n.where(n > 0)
    return mean.where(n >= min_others), n


def build(signals: pd.DataFrame, series: str, column: str = "stance", end=None) -> pd.DataFrame:
    """The month-end panel of one series of ``SERIES``. The deliberation series takes the Bank
    of Japan's Summary of Opinions (a week or two after the meeting) and not its minutes (one
    or two meetings later)."""
    texts = text_scores(
        signals,
        *SERIES[series],
        column=column,
        boj_summary=series == "deliberation",
        min_sentences=MIN_SENTENCES,
    )
    # month ends up to ``end`` (default: the series' last release): none for an unfinished month
    end = texts["release_date"].max() if end is None else pd.Timestamp(end)
    ends = pd.date_range(texts["release_date"].min(), end, freq="ME")
    banks = sorted(texts["bank"].unique())
    grid = pd.MultiIndex.from_product([ends, banks], names=["date", "bank"]).to_frame(index=False)
    out = latest(texts, grid, strict=False)
    for kind in ("full", "expanding"):
        mean, n = others_mean(out, f"z_{kind}")
        out[f"others_{kind}"], out[f"n_others_{kind}"] = mean, n
        out[f"deviation_{kind}"] = out[f"z_{kind}"] - out[f"others_{kind}"]
    out.insert(0, "series", series)
    return out


def pairs(panel: pd.DataFrame) -> pd.DataFrame:
    """``D(a, b, t) = z_a(t) - z_b(t)`` for every pair ``a < b`` with both values."""
    cols = ["series", "date", "bank", "z_full", "z_expanding"]
    cols += ["z_se"] if "z_se" in panel else []
    both = panel[cols].merge(panel[cols], on=["series", "date"], suffixes=("_a", "_b"))
    both = both[both["bank_a"] < both["bank_b"]]
    out = both[["series", "date", "bank_a", "bank_b"]].copy()
    for kind in ("full", "expanding"):
        out[f"divergence_{kind}"] = both[f"z_{kind}_a"] - both[f"z_{kind}_b"]
    if "z_se" in panel:
        out["divergence_se"] = np.sqrt(both["z_se_a"] ** 2 + both["z_se_b"] ** 2)
    return out.dropna(subset=["divergence_full"]).reset_index(drop=True)


def others_before(
    signals: pd.DataFrame,
    targets: pd.DataFrame,
    doc_role: str,
    variant: str = "canonical",
    column: str = "stance",
    min_sentences: int = 1,
) -> pd.Series:
    """For each target meeting (``bank``, ``announcement_date``): the mean ``z_expanding`` of the
    other banks' latest texts released before the announcement. Index as ``targets``."""
    return others_value(
        text_scores(signals, doc_role, variant, column, min_sentences=min_sentences),
        targets,
        "z_expanding",
    )


def others_value(texts: pd.DataFrame, targets: pd.DataFrame, value: str) -> pd.Series:
    """For each target (``bank``, ``announcement_date``): the mean of ``value`` over the other
    banks' latest rows of ``texts`` (``bank``, ``release_date``, ``value``) dated before the
    announcement and no older than ``MAX_AGE_DAYS``; null with fewer than ``MIN_OTHERS``."""
    banks = sorted(texts["bank"].unique())
    when = targets[["announcement_date"]].rename(columns={"announcement_date": "date"})
    wide = {}
    for bank in banks:
        found = latest(texts, when.assign(bank=bank), strict=True)
        wide[bank] = found[value].to_numpy()
    wide = pd.DataFrame(wide, index=targets.index)
    own = pd.Series(
        [wide.at[i, b] if b in wide else np.nan for i, b in zip(targets.index, targets["bank"])],
        index=targets.index,
    )
    n = wide.notna().sum(axis=1) - own.notna().astype(int)
    mean = (wide.sum(axis=1) - own.fillna(0.0)) / n.where(n > 0)
    return mean.where(n >= MIN_OTHERS)


def main() -> int:
    signals = pd.read_parquet(meeting.SIGNALS)
    end = pd.to_datetime(signals["release_date"]).max()  # the corpus's last release
    panel = pd.concat([build(signals, name, end=end) for name in SERIES], ignore_index=True)
    panel.to_parquet(PANEL, index=False)
    table = pairs(panel)
    table.to_parquet(PAIRS, index=False)
    print(f"wrote {len(panel):,} rows to {PANEL} and {len(table):,} pairs to {PAIRS}")
    have = panel[panel["z_full"].notna()]
    print(have.groupby(["series", "bank"]).agg(
        months=("date", "size"), first=("date", lambda d: d.min().strftime("%Y-%m")),
        age=("age_days", "median"),
        n=("n", "median"), deviation_sd=("deviation_full", "std"),
    ).round(2).to_string())  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
