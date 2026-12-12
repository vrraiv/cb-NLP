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


def url(key: str, start: str | None = None) -> str:
    return f"{BASE}/{DATAFLOW}/{key}?format=csvfile" + (f"&startPeriod={start}" if start else "")


# One request per economy for the macro baseline: consumer prices (index), unemployment (% of
# the labour force) and real GDP (national currency, volume), every edition, reference periods
# from STES_START (history enough for 12-month changes over the 2015-2026 sample). Frequency and
# activity are left open; ``stes_series`` picks one series per measure. The euro area is EA19 in
# editions 2015-02 to 2023-03 and EA20 from 2023-04 (never both in one edition): one file.
STES_START = "2005"
STES_MEASURES = {"CP": "IX", "UNEMP": "PT_LF", "B1GQ_Q": "XDC"}
STES_AREAS = {
    "us": "USA", "ea": "EA19+EA20", "jp": "JPN", "au": "AUS", "ca": "CAN", "gb": "GBR",
    "ch": "CHE", "no": "NOR", "mx": "MEX", "kr": "KOR",
}  # fmt: skip


def stes_key(area: str) -> str:
    return f"{area}..{'+'.join(STES_MEASURES)}.{'+'.join(dict.fromkeys(STES_MEASURES.values()))}.."


def stes_name(economy: str) -> str:
    return f"STES_{economy}"


def inspect_stes(key: str):
    """Summary per (area, freq, measure, unit, activity) found; an error if a measure is missing."""

    def _inspect(content: bytes) -> Inspection:
        try:
            rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
        except (UnicodeDecodeError, csv.Error) as e:
            return Inspection(error=f"{key}: malformed OECD csv ({type(e).__name__}: {e})")
        if not rows or not _NEED <= set(rows[0]):
            return Inspection(error=f"{key}: no observations or unexpected OECD columns")
        groups: dict[str, dict] = {}
        for r in rows:
            if r["OBS_VALUE"] == "":
                continue
            g = groups.setdefault(
                ".".join(
                    r.get(c, "")
                    for c in ("REF_AREA", "FREQ", "MEASURE", "UNIT_MEASURE", "ACTIVITY")
                ),
                {"editions": set(), "first": r["TIME_PERIOD"], "last": r["TIME_PERIOD"]},
            )
            g["editions"].add(r["EDITION"])
            g["first"], g["last"] = (
                min(g["first"], r["TIME_PERIOD"]),
                max(g["last"], r["TIME_PERIOD"]),
            )
        missing = set(STES_MEASURES) - {k.split(".")[2] for k in groups}
        summary = {
            k: {"first": g["first"], "last": g["last"], "editions": len(g["editions"]),
                "first_edition": min(g["editions"]), "last_edition": max(g["editions"])}
            for k, g in sorted(groups.items())
        }  # fmt: skip
        if missing:
            return Inspection(summary={key: summary}, error=f"{key}: no {sorted(missing)}")
        return Inspection(summary={key: summary})

    return _inspect


def fetch_stes(store: MacroStore, economies: tuple[str, ...] | None = None) -> None:
    for econ in economies or tuple(STES_AREAS):
        key = stes_key(STES_AREAS[econ])
        store.fetch(
            source=SOURCE,
            kind="vintages",
            name=stes_name(econ),
            ext="csv",
            url=url(key, STES_START),
            series=[key],
            inspect=inspect_stes(key),
        )


def edition_known_from(edition: str) -> date:
    y, m = int(edition[:4]), int(edition[4:6])
    return date(y + (m == 12), 1 if m == 12 else m + 1, 1)


def period_start(text: str) -> date:
    """First day of a ``YYYY-MM`` month or a ``YYYY-Qn`` quarter."""
    if "-Q" in text:
        year, q = text.split("-Q")
        return date(int(year), 3 * int(q) - 2, 1)
    return date.fromisoformat(text + "-01")


def _editions(content: bytes, select: str | None = None) -> dict[str, dict[date, float]]:
    """Values by edition and period. ``select`` (``FREQ.MEASURE.UNIT_MEASURE``) keeps one series
    of a file holding several; an edition holding two reference areas (a bad splice) raises."""
    want = select.split(".") if select else None
    out: dict[str, dict[date, float]] = {}
    areas: dict[str, str] = {}
    for r in csv.DictReader(io.StringIO(content.decode("utf-8-sig"))):
        if r["OBS_VALUE"] == "":
            continue
        if want and [r.get("FREQ"), r.get("MEASURE"), r.get("UNIT_MEASURE")] != want:
            continue
        ed = r["EDITION"]
        if areas.setdefault(ed, r["REF_AREA"]) != r["REF_AREA"]:
            raise ValueError(f"edition {ed} holds {areas[ed]} and {r['REF_AREA']}")
        p = period_start(r["TIME_PERIOD"])
        if p in out.get(ed, {}):
            raise ValueError(f"edition {ed}, {r['TIME_PERIOD']}: two values for {select}")
        out.setdefault(ed, {})[p] = float(r["OBS_VALUE"])
    return out


def parse_oecd(content: bytes, select: str | None = None) -> list[OecdRow]:
    """Change rows over editions, with a level-regime label per edition."""
    eds = _editions(content, select)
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
