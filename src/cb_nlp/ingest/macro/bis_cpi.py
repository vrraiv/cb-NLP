"""Headline CPI inflation for the ten economies of the macro baseline: BIS long CPI series.

``WS_LONG_CPI``, unit ``771`` (year-on-year change, %), monthly, one request for all ten
economies (``uv run python -m cb_nlp.ingest.macro bis_cpi``). The OECD's CPI (both its revisions
database and its prices dataflow) stops in 2021-06 for Japan, 2024-07 for Mexico and 2025-12
for the euro area, Switzerland and Norway; the BIS series run to 2026.

The BIS keeps only the latest values (no vintages). ``known_from`` is therefore the release-lag
rule of ``build``: period end + ``RELEASE_LAG_DAYS``, flagged approximate. Every economy here
publishes headline CPI within about four weeks of the period, and headline CPI is rarely revised,
so the latest value at that date is close to what was known.

Australia: the BIS spreads each quarterly rate over the quarter's three months. A monthly lag
would date a quarter's rate a month after its first month, before the quarter has ended, so
Australia is read as quarterly (one value per quarter, the three months must agree) and its lag
runs from the quarter's end.
"""

from __future__ import annotations

import csv
import io
from datetime import date

from cb_nlp.ingest.macro.store import Inspection, MacroStore

SOURCE = "bis"
KIND = "observations"  # latest values only, like the other snapshot sources
NAME = "WS_LONG_CPI_771"
DATASET = "WS_LONG_CPI"
UNIT = "771"
START = "2005-01"
RELEASE_LAG_DAYS = 30
AREAS = {
    "us": "US", "ea": "XM", "jp": "JP", "au": "AU", "ca": "CA", "gb": "GB", "ch": "CH",
    "no": "NO", "mx": "MX", "kr": "KR",
}  # fmt: skip
QUARTERLY = {"au"}
_NEED = {"FREQ", "REF_AREA", "UNIT_MEASURE", "TIME_PERIOD", "OBS_VALUE"}


def key() -> str:
    return f"M.{'+'.join(AREAS.values())}.{UNIT}"


def url() -> str:
    return f"https://stats.bis.org/api/v1/data/{DATASET}/{key()}/all?startPeriod={START}&format=csv"


def _rows(content: bytes) -> list[dict[str, str]]:
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    if not rows or not _NEED <= set(rows[0]):
        raise ValueError("no observations or unexpected BIS columns")
    return rows


def parse(content: bytes, area: str, quarterly: bool = False) -> list[tuple[date, float]]:
    """(period start, y/y %) for one area, oldest first; missing values (``NaN``) left out.
    ``quarterly``: one value per quarter, dated at its first month; the quarter's months must
    agree."""
    out: dict[date, float] = {}
    for r in _rows(content):
        if r["REF_AREA"] != area or r["FREQ"] != "M" or r["UNIT_MEASURE"] != UNIT:
            continue
        if r["OBS_VALUE"] in ("", "NaN"):
            continue
        out[date.fromisoformat(r["TIME_PERIOD"] + "-01")] = float(r["OBS_VALUE"])
    if not quarterly:
        return sorted(out.items())
    quarters: dict[date, set[float]] = {}
    for p, v in out.items():
        quarters.setdefault(date(p.year, p.month - (p.month - 1) % 3, 1), set()).add(v)
    bad = {q: v for q, v in quarters.items() if len(v) > 1}
    if bad:
        raise ValueError(f"{area}: months of a quarter differ: {sorted(bad)[:3]}")
    return sorted((q, v.pop()) for q, v in quarters.items())


def inspect(content: bytes) -> Inspection:
    try:
        rows = _rows(content)
    except (UnicodeDecodeError, csv.Error, ValueError) as e:
        return Inspection(error=f"{NAME}: {e}")
    seen: dict[str, list[str]] = {}
    for r in rows:
        if r["OBS_VALUE"] not in ("", "NaN"):
            seen.setdefault(r["REF_AREA"], []).append(r["TIME_PERIOD"])
    summary = {a: {"first": min(v), "last": max(v), "n": len(v)} for a, v in sorted(seen.items())}
    missing = set(AREAS.values()) - set(seen)
    return Inspection(
        summary={key(): summary}, error=f"{NAME}: no {sorted(missing)}" if missing else None
    )


def fetch(store: MacroStore) -> None:
    store.fetch(
        source=SOURCE,
        kind=KIND,
        name=NAME,
        ext="csv",
        url=url(),
        series=[key()],
        inspect=inspect,
    )
