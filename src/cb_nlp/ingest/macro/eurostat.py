"""Eurostat dissemination API (JSON-stat 2.0): euro-area HICP.

One request per dataset, filtered to the registry's geos / items / units. JSON-stat carries the
dataset's ``updated`` timestamp and per-observation flags (``status``), both kept in the raw
file. ``prc_hicp_minr`` (ECOICOP v2) has the full history 1996- and is live; the legacy
``prc_hicp_midx/manr/mmor`` datasets are frozen at 2025-12 and fetched as a snapshot of the
pre-ECOICOP-2 series.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from cb_nlp.ingest.macro.registry import (
    EA_GEOS,
    EUROSTAT_LEGACY,
    EUROSTAT_LIVE,
    EUROSTAT_LIVE_UNITS,
    HICP_ITEMS_LEGACY,
    HICP_ITEMS_LIVE,
)
from cb_nlp.ingest.macro.store import Inspection, MacroStore

log = logging.getLogger(__name__)

SOURCE = "eurostat"
BASE = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"


def jsonstat_series(d: dict[str, Any]) -> dict[str, list[tuple[str, float | None, str | None]]]:
    """Flatten a JSON-stat dataset to ``{"<unit>/<item>/<geo>": [(period, value, flag), ...]}``.

    Dimensions other than ``freq`` (size 1) are folded away; the item dimension is ``coicop`` or
    ``coicop18``. Periods with no value are kept as ``None``.
    """
    ids, sizes = d["id"], d["size"]
    item_dim = "coicop18" if "coicop18" in ids else "coicop"
    labels = {
        k: list(d["dimension"][k]["category"]["index"]) for k in ids
    }  # index is {code: position}
    values, status = d.get("value", {}), d.get("status", {})
    out: dict[str, list[tuple[str, float | None, str | None]]] = {}
    strides = [0] * len(ids)
    acc = 1
    for i in reversed(range(len(ids))):
        strides[i] = acc
        acc *= sizes[i]
    pos = {k: i for i, k in enumerate(ids)}
    t_ids = labels["time"]
    for unit_i, unit in enumerate(labels["unit"]):
        for item_i, item in enumerate(labels[item_dim]):
            for geo_i, geo in enumerate(labels["geo"]):
                base = (
                    unit_i * strides[pos["unit"]]
                    + item_i * strides[pos[item_dim]]
                    + geo_i * strides[pos["geo"]]
                )
                rows = []
                for t_i, t in enumerate(t_ids):
                    flat = str(base + t_i * strides[pos["time"]])
                    rows.append((t, values.get(flat), status.get(flat)))
                out[f"{unit}/{item}/{geo}"] = rows
    return out


def inspect_dataset(dataset: str):
    def _inspect(content: bytes) -> Inspection:
        try:
            d = json.loads(content)
        except ValueError as e:
            return Inspection(error=f"not JSON: {e}")
        if "error" in d and "value" not in d:
            return Inspection(error=f"Eurostat error: {str(d['error'])[:200]}")
        if not d.get("value"):
            return Inspection(error=f"{dataset}: no values returned")
        summary = {}
        try:
            flat = jsonstat_series(d)
        except (KeyError, TypeError, ValueError, IndexError) as e:
            return Inspection(error=f"{dataset}: malformed JSON-stat ({type(e).__name__}: {e})")
        for key, rows in flat.items():
            real = [t for t, v, _ in rows if v is not None]
            summary[f"{dataset}/{key}"] = {
                "first": real[0] if real else None,
                "last": real[-1] if real else None,
                "n": len(real),
            }
        return Inspection(
            source_updated=d.get("updated"),
            source_updated_basis="JSON-stat dataset 'updated'",
            summary=summary,
        )

    return _inspect


def dataset_url(dataset: str, item_dim: str, items: list[str], units: list[str]) -> str:
    parts = ["format=JSON", "lang=EN", "freq=M"]
    parts += [f"geo={g}" for g in EA_GEOS]
    parts += [f"{item_dim}={i}" for i in items]
    parts += [f"unit={u}" for u in units]
    return f"{BASE}/{dataset}?" + "&".join(parts)


def fetch_all(store: MacroStore) -> None:
    jobs = [
        (
            EUROSTAT_LIVE,
            "coicop18",
            [i for i, _, _ in HICP_ITEMS_LIVE],
            [u for u, _, _ in EUROSTAT_LIVE_UNITS],
        )
    ]
    jobs += [
        (ds, "coicop", [i for i, _, _ in HICP_ITEMS_LEGACY], [u for u, _ in units])
        for ds, units in EUROSTAT_LEGACY
    ]
    for dataset, dim, items, units in jobs:
        store.fetch(
            source=SOURCE,
            kind="observations",
            name=dataset,
            ext="json",
            url=dataset_url(dataset, dim, items, units),
            inspect=inspect_dataset(dataset),
            series=[dataset],
        )
