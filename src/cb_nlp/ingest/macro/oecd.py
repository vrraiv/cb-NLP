"""OECD revisions dataflow (monthly editions): Canadian CPI vintages.

``OECD.SDD.STES,DSD_STES_REVISIONS@DF_STES_REVISIONS,4.0``, key ``CAN.M.CP.IX._Z.`` returns every
edition (``EDITION`` = publication month, ``YYYYMM``). Query shape from the user's
foundation-forecast repo (read only); the request goes through ``HttpClient``.

Facts about the data (verified there on 2024-2026 samples, not by us): an edition M holds CPI
reference months up to M-2; index bases change between editions while ``BASE_PER`` is stale, so
levels are comparable only inside one edition. ``regime_labels`` therefore assigns a *level
regime* label to each edition: a new regime starts when most overlapping periods changed value
(a rebasing); rows are stored only when a period's value changed.

known_from rule (``edition_rule``, always flagged approximate): edition M is treated as public on
the **first day of month M+1**. The edition has no publication day, and its content stops at
M-2, i.e. it predates Statistics Canada's own release of M-1 (mid/late M), so it was assembled
early in M; M+1-01 is the earliest date by which publication inside M is certain. This never
looks ahead, and overstates the delay by up to about a month.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date

from cb_nlp.ingest.macro.store import Inspection, MacroStore

SOURCE = "oecd"
DATAFLOW = "OECD.SDD.STES,DSD_STES_REVISIONS@DF_STES_REVISIONS,4.0"
BASE = "https://sdmx.oecd.org/public/rest/data"
KEY_CA_CPI = "CAN.M.CP.IX._Z."
_NEED = {"REF_AREA", "MEASURE", "EDITION", "TIME_PERIOD", "OBS_VALUE"}
REGIME_SHARE = 0.5  # share of overlapping periods that must change to call it a rebasing


@dataclass(frozen=True)
class OecdRow:
    period: date
    value: float
    edition: str
    known_from: date
    regime: str


def url(key: str) -> str:
    return f"{BASE}/{DATAFLOW}/{key}?format=csvfile"


def edition_known_from(edition: str) -> date:
    y, m = int(edition[:4]), int(edition[4:6])
    return date(y + (m == 12), 1 if m == 12 else m + 1, 1)


def _editions(content: bytes) -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = {}
    for r in csv.DictReader(io.StringIO(content.decode("utf-8-sig"))):
        if r["OBS_VALUE"] == "":
            continue
        out.setdefault(r["EDITION"], {})[date.fromisoformat(r["TIME_PERIOD"] + "-01")] = float(
            r["OBS_VALUE"]
        )
    return out


def parse_oecd(content: bytes) -> list[OecdRow]:
    """Change rows over editions, with a level-regime label per edition."""
    eds = _editions(content)
    rows: list[OecdRow] = []
    prev: dict[date, float] = {}
    regime = ""
    for ed in sorted(eds):
        cur = eds[ed]
        common = [p for p in cur if p in prev]
        changed = [p for p in common if abs(cur[p] - prev[p]) > 1e-9]
        if not prev or (common and len(changed) / len(common) > REGIME_SHARE):
            regime = ed
        kf = edition_known_from(ed)
        for p, v in cur.items():
            if p not in prev or abs(v - prev[p]) > 1e-9:
                rows.append(OecdRow(p, v, ed, kf, regime))
        prev = {**prev, **cur}
    return rows


def inspect_oecd(key: str):
    def _inspect(content: bytes) -> Inspection:
        try:
            head = next(
                csv.DictReader(io.StringIO(content[:20000].decode("utf-8-sig", "ignore"))), None
            )
            if head is None or not _NEED <= set(head):
                return Inspection(error=f"{key}: unexpected OECD columns")
            rows = parse_oecd(content)
        except (ValueError, KeyError, csv.Error) as e:
            return Inspection(error=f"{key}: malformed OECD csv ({type(e).__name__}: {e})")
        if not rows:
            return Inspection(error=f"{key}: no observations")
        eds = sorted({r.edition for r in rows})
        return Inspection(
            summary={
                key: {
                    "first": min(r.period for r in rows).isoformat()[:7],
                    "last": max(r.period for r in rows).isoformat()[:7],
                    "n": len(rows),
                    "editions": len(eds),
                    "first_edition": eds[0],
                    "last_edition": eds[-1],
                    "regimes": len({r.regime for r in rows}),
                }
            }
        )

    return _inspect


def fetch_all(store: MacroStore, keys: tuple[str, ...] = (KEY_CA_CPI,)) -> None:
    for k in keys:
        store.fetch(
            source=SOURCE,
            kind="vintages",
            name=k.rstrip("."),
            ext="csv",
            url=url(k),
            series=[k],
            inspect=inspect_oecd(k),
        )
