"""Statistics Canada Web Data Service (WDS): Canadian CPI and the Bank of Canada core measures.

Per cube: ``getCubeMetadata`` (release time, extent), ``getSeriesInfoFromCubePidCoord`` (the
registry's coordinate -> vector mapping is checked against it), and per vector
``getDataFromVectorByReferencePeriodRange`` for the full history in one call. Data points carry
a ``releaseTime`` (when that value was released), which is kept in the raw JSON.

Table 18-10-0259 holds *historical (real-time) releases* of the core measures; only its
metadata is fetched here.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from cb_nlp.ingest.macro.registry import (
    STATCAN_CORE,
    STATCAN_CPI_NSA,
    STATCAN_CPI_SA,
    STATCAN_REALTIME,
    STATCAN_SERIES,
)
from cb_nlp.ingest.macro.store import Inspection, MacroStore

log = logging.getLogger(__name__)

SOURCE = "statcan"
WDS = "https://www150.statcan.gc.ca/t1/wds/rest"
START_REF = "1900-01-01"


def _items(content: bytes) -> list[dict[str, Any]] | str:
    try:
        d = json.loads(content)
    except ValueError as e:
        return f"not JSON: {e}"
    if not isinstance(d, list) or not d:
        return f"unexpected WDS response: {str(d)[:200]}"
    bad = [x for x in d if x.get("status") != "SUCCESS"]
    if bad:  # WDS answers HTTP 200 with a per-item status
        return f"WDS item status {bad[0].get('status')}: {str(bad[0].get('object'))[:200]}"
    return d


def inspect_metadata(pid: int):
    def _inspect(content: bytes) -> Inspection:
        items = _items(content)
        if isinstance(items, str):
            return Inspection(error=items)
        o = items[0].get("object") or {}
        if o.get("productId") != pid:
            return Inspection(error=f"metadata for productId {o.get('productId')}, wanted {pid}")
        return Inspection(
            source_updated=o.get("releaseTime"),
            source_updated_basis="getCubeMetadata releaseTime (Eastern time, as served)",
            summary={
                f"table_{pid}": {
                    "first": o.get("cubeStartDate"),
                    "last": o.get("cubeEndDate"),
                    "n": None,
                }
            },
        )

    return _inspect


def inspect_series_info(expected: dict[str, str]):
    """``expected``: coordinate -> vector code ("v41690973")."""

    def _inspect(content: bytes) -> Inspection:
        items = _items(content)
        if isinstance(items, str):
            return Inspection(error=items)
        try:
            got = {x["object"]["coordinate"]: f"v{x['object']['vectorId']}" for x in items}
        except (KeyError, TypeError) as e:
            return Inspection(error=f"malformed series info ({type(e).__name__}: {e})")
        wrong = {c: (v, got.get(c)) for c, v in expected.items() if got.get(c) != v}
        if wrong:
            return Inspection(error=f"vector mismatch (coordinate: (expected, got)): {wrong}")
        return Inspection(
            summary={v: {"first": None, "last": None, "n": None} for v in got.values()}
        )

    return _inspect


def inspect_vector(code: str):
    def _inspect(content: bytes) -> Inspection:
        items = _items(content)
        if isinstance(items, str):
            return Inspection(error=items)
        o = items[0].get("object") or {}
        if f"v{o.get('vectorId')}" != code:
            return Inspection(error=f"response is for vector {o.get('vectorId')}, wanted {code}")
        pts = [p for p in o.get("vectorDataPoint", []) if p.get("value") is not None]
        if not pts or any("refPer" not in p for p in pts):
            return Inspection(error=f"{code}: no usable data points")
        released = max((p["releaseTime"] for p in pts if p.get("releaseTime")), default=None)
        return Inspection(
            source_updated=released,
            source_updated_basis="max releaseTime over the data points (Eastern time, as served)",
            summary={code: {"first": pts[0]["refPer"], "last": pts[-1]["refPer"], "n": len(pts)}},
        )

    return _inspect


def fetch_all(store: MacroStore, today: datetime | None = None) -> None:
    today = today or datetime.now(UTC)
    end_ref = f"{today:%Y-%m}-01"
    for pid in (STATCAN_CPI_NSA, STATCAN_CPI_SA, STATCAN_CORE, STATCAN_REALTIME):
        store.fetch(
            source=SOURCE,
            kind="metadata",
            name=str(pid),
            ext="json",
            url=f"{WDS}/getCubeMetadata",
            body=[{"productId": pid}],
            inspect=inspect_metadata(pid),
            series=[f"table_{pid}"],
        )
    for pid in (STATCAN_CPI_NSA, STATCAN_CPI_SA, STATCAN_CORE):
        wanted = {coord: s.code for p, coord, s in STATCAN_SERIES if p == pid}
        store.fetch(
            source=SOURCE,
            kind="series_info",
            name=str(pid),
            ext="json",
            url=f"{WDS}/getSeriesInfoFromCubePidCoord",
            body=[{"productId": pid, "coordinate": c} for c in wanted],
            inspect=inspect_series_info(wanted),
            series=list(wanted.values()),
        )
    for pid, _, s in STATCAN_SERIES:
        vid = s.code.removeprefix("v")
        store.fetch(
            source=SOURCE,
            kind="observations",
            name=s.code,
            ext="json",
            url=(
                f'{WDS}/getDataFromVectorByReferencePeriodRange?vectorIds="{vid}"'
                f"&startRefPeriod={START_REF}&endReferencePeriod={end_ref}"
            ),
            inspect=inspect_vector(s.code),
            series=[s.code],
            extra={"product_id": pid},
        )
