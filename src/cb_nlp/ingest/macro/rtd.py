"""ECB Real Time Database (dataflow RTD): euro-area HICP vintages.

``includeHistory=true`` returns a change log, one row per (period, change): ``ACTION`` Replace or
Delete, ``VALID_FROM`` (the vintage timestamp: ECB snapshots are frozen at 15:30 CET on the
working day before each Governing Council monetary-policy meeting) and ``VALID_TO``. Query shape
taken from the user's foundation-forecast repo (``src/ffcast/data/sources/ecb_rtd.py``, read
only); the request itself goes through our ``HttpClient``.

Index levels are rebased between vintages (2005=100, 2015=100, 2025=100 in the Feb 2026 vintage),
so rates must be computed within one vintage. ``UNIT_INDEX_BASE`` in the change log is the
*current* base repeated on every row (it says "2025 = 100" on 2001-era rows whose levels are
~118), so it is ignored; ``assign_regimes`` detects rebasings from the values instead.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date

from cb_nlp.ingest.macro.store import Inspection, MacroStore

SOURCE = "ecb_rtd"
BASE = "https://data-api.ecb.europa.eu/service/data/RTD"
KEY_HICP = "M.S0.N.P_C_OV.X"
_NEED = {"KEY", "TIME_PERIOD", "OBS_VALUE", "ACTION", "VALID_FROM", "VALID_TO", "UNIT_INDEX_BASE"}


@dataclass(frozen=True)
class RtdRow:
    period: date
    value: float
    vintage: date  # VALID_FROM date
    base: str | None  # "2025" from "2025 = 100"


REBASE_SHARE = 0.5  # share of known periods replaced in one vintage ...
REBASE_SIZE = 0.005  # ... with a median relative change above this: a rebasing


def assign_regimes(rows: list[RtdRow]) -> list[RtdRow]:
    """Replace ``base`` by a level-regime label ``rtd_regime_<first vintage of the regime>``.

    A vintage starts a new regime when more than half of the periods known so far change value
    and the median relative change exceeds 0.5% (a rebasing rescales every level). Ordinary
    revisions touch few periods by tiny amounts.
    """
    by_v: dict[date, list[RtdRow]] = {}
    for r in rows:
        by_v.setdefault(r.vintage, []).append(r)
    last: dict[date, float] = {}
    regime = ""
    out: list[RtdRow] = []
    for v in sorted(by_v):
        batch = by_v[v]
        rel = sorted(abs(r.value / last[r.period] - 1) for r in batch if r.period in last)
        if not last or (
            rel and len(rel) / len(last) > REBASE_SHARE and rel[len(rel) // 2] > REBASE_SIZE
        ):
            regime = f"rtd_regime_{v.isoformat()}"
        for r in batch:
            out.append(RtdRow(r.period, r.value, r.vintage, regime))
            last[r.period] = r.value
    return out


def url(key: str) -> str:
    return f"{BASE}/{key}?format=csvdata&includeHistory=true"


def _rows(content: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))


def parse_rtd(content: bytes) -> tuple[list[RtdRow], int]:
    """(vintage rows, number of Delete / empty-value rows ignored). Replace rows without a
    VALID_FROM are an error."""
    rows: list[RtdRow] = []
    ignored = 0
    for r in _rows(content):
        if r["ACTION"] != "Replace" or r["OBS_VALUE"] == "":
            ignored += 1  # a deletion or removal: the period simply has no value from then on
            continue
        if not r["VALID_FROM"]:
            raise ValueError(f"Replace without VALID_FROM for {r['TIME_PERIOD']}")
        m = re.match(r"\s*(\d{4})", r["UNIT_INDEX_BASE"] or "")
        rows.append(
            RtdRow(
                date.fromisoformat(r["TIME_PERIOD"] + "-01"),
                float(r["OBS_VALUE"]),
                date.fromisoformat(r["VALID_FROM"][:10]),
                m.group(1) if m else None,
            )
        )
    return assign_regimes(rows), ignored


def inspect_rtd(key: str):
    def _inspect(content: bytes) -> Inspection:
        try:
            raw = _rows(content)
            if not raw or not _NEED <= set(raw[0]):
                return Inspection(error=f"{key}: unexpected RTD columns")
            if {r["KEY"] for r in raw} != {f"RTD.{key}"}:
                return Inspection(error=f"{key}: response is for another series key")
            rows, _ = parse_rtd(content)
        except (ValueError, KeyError, csv.Error) as e:
            return Inspection(error=f"{key}: malformed RTD csv ({type(e).__name__}: {e})")
        if not rows:
            return Inspection(error=f"{key}: no Replace rows")
        vint = {r.vintage for r in rows}
        return Inspection(
            summary={
                key: {
                    "first": min(r.period for r in rows).isoformat()[:7],
                    "last": max(r.period for r in rows).isoformat()[:7],
                    "n": len(rows),
                    "vintages": len(vint),
                    "first_vintage": min(vint).isoformat(),
                    "last_vintage": max(vint).isoformat(),
                }
            }
        )

    return _inspect


def fetch_all(store: MacroStore, keys: tuple[str, ...] = (KEY_HICP,)) -> None:
    for k in keys:
        store.fetch(
            source=SOURCE,
            kind="vintages",
            name=k,
            ext="csv",
            url=url(k),
            series=[k],
            inspect=inspect_rtd(k),
        )
