"""FRED: US CPI and PCE price indices.

Two access modes, chosen at run time:

* ``api_key``: ``api.stlouisfed.org/fred`` (series metadata incl. ``last_updated``, observations,
  vintage dates). The key travels in the query string, so every stored URL is redacted by
  ``MacroStore`` (and the key is scrubbed from logs and errors).
* ``keyless``: no key found. Uses FRED's public CSV download (``fredgraph.csv``) plus the public
  series page for the last-updated / next-release stamp, all through ``HttpClient`` and only if
  robots.txt allows it. Only a ``fred_api_key`` entry, or an entry whose value is a 32-character
  lowercase alphanumeric string, is ever treated as a FRED key; other keys in ``.env`` are never
  touched.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from pathlib import Path
from typing import Any

from cb_nlp.ingest.macro.registry import FRED_SERIES, Series
from cb_nlp.ingest.macro.store import Inspection, MacroStore
from cb_nlp.paths import ROOT

log = logging.getLogger(__name__)

SOURCE = "fred"
API = "https://api.stlouisfed.org/fred"
CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}"
PAGE_URL = "https://fred.stlouisfed.org/series/{id}"
# ALFRED "download data" page: lists every vintage date of a series in its <option> values.
# Keyless, public. (alfredgraph.csv returns ONE vintage per request; see ``vintage_csv_url``.)
ALFRED_DOWNLOAD_URL = "https://alfred.stlouisfed.org/series/downloaddata?seid={id}"
ALFRED_VINTAGE_CSV = (
    "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id={id}&vintage_date={date}"
)
_KEY_RE = re.compile(r"[a-z0-9]{32}")


def load_fred_key(env_path: Path = ROOT / ".env") -> str | None:
    """FRED key from ``.env``: ``fred_api_key``, else any entry with a 32-char [a-z0-9] value."""
    if not env_path.exists():
        return None
    entries: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.removeprefix("export ").split("=", 1)
        entries[k.strip().lower()] = v.strip().strip("\"'")
    named = entries.get("fred_api_key")
    if named:
        return named
    for v in entries.values():
        if _KEY_RE.fullmatch(v):
            return v
    return None


# -- inspectors ------------------------------------------------------------------------------


def parse_fredgraph_csv(content: bytes, code: str) -> list[tuple[str, float | None]]:
    text = content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or rows[0] != ["observation_date", code]:
        raise ValueError(f"unexpected CSV header {rows[0] if rows else None!r} for {code}")
    out: list[tuple[str, float | None]] = []
    for r in rows[1:]:
        if len(r) != 2:
            raise ValueError(f"malformed CSV row {r!r}")
        out.append((r[0], None if r[1] in (".", "") else float(r[1])))
    return out


def summarise(obs: list[tuple[str, float | None]]) -> dict[str, Any]:
    real = [d for d, v in obs if v is not None]
    return {"first": real[0] if real else None, "last": real[-1] if real else None, "n": len(real)}


def inspect_csv(code: str):
    def _inspect(content: bytes) -> Inspection:
        try:
            obs = parse_fredgraph_csv(content, code)
        except ValueError as e:
            return Inspection(error=str(e))
        if not any(v is not None for _, v in obs):
            return Inspection(error=f"{code}: CSV has no observations")
        return Inspection(summary={code: summarise(obs)})

    return _inspect


_UPDATED = re.compile(r'Updated:\s*<span title="([^"]+)"')
_NEXT = re.compile(r"Next Release Date:\s*<span[^>]*>([^<]+)<")


def inspect_series_page(content: bytes) -> Inspection:
    text = content.decode("utf-8", errors="replace")
    m = _UPDATED.search(text)
    n = _NEXT.search(text)
    return Inspection(
        source_updated=m.group(1).strip() if m else None,
        source_updated_basis="scraped from the public FRED series page ('Updated:')" if m else None,
        summary={"next_release_date": n.group(1).strip()} if n else {},
    )


_OPTION_DATE = re.compile(r'<option[^>]*value="(\d{4}-\d{2}-\d{2})"')


def parse_vintage_dates(html: bytes | str) -> list[str]:
    """Vintage dates (ISO, ascending) from an ALFRED download-data page."""
    text = html.decode("utf-8", errors="replace") if isinstance(html, bytes) else html
    return sorted(set(_OPTION_DATE.findall(text)))


def inspect_vintage_page(code: str):
    def _inspect(content: bytes) -> Inspection:
        v = parse_vintage_dates(content)
        if not v:
            return Inspection(error=f"{code}: no vintage dates found on ALFRED page")
        return Inspection(summary={code: {"first": v[0], "last": v[-1], "n": len(v)}})

    return _inspect


def fetch_vintage_dates(store: MacroStore, series: tuple[Series, ...] = FRED_SERIES) -> None:
    """Save each series' ALFRED vintage-date list (keyless). Vintage values are NOT downloaded."""
    for s in series:
        store.fetch(
            source=SOURCE,
            kind="vintage_dates",
            name=s.code,
            ext="html",
            series=[s.code],
            url=ALFRED_DOWNLOAD_URL.format(id=s.code),
            inspect=inspect_vintage_page(s.code),
        )


def _json_inspect(check):
    def _inspect(content: bytes) -> Inspection:
        try:
            d = json.loads(content)
        except ValueError as e:
            return Inspection(error=f"not JSON: {e}")
        if "error_code" in d:
            return Inspection(error=f"FRED error {d.get('error_code')}: {d.get('error_message')}")
        return check(d)

    return _inspect


def _check_series(d: dict) -> Inspection:
    s = (d.get("seriess") or [None])[0]
    if not isinstance(s, dict) or "id" not in s:
        return Inspection(error="no 'seriess' entry in response")
    return Inspection(
        source_updated=s.get("last_updated"),
        source_updated_basis="FRED API series.last_updated",
        summary={
            s["id"]: {
                "first": s.get("observation_start"),
                "last": s.get("observation_end"),
                "n": None,
            }
        },
    )


def _check_obs(code: str):
    def _check(d: dict) -> Inspection:
        try:
            obs = [
                (o["date"], None if o["value"] == "." else float(o["value"]))
                for o in d["observations"]
            ]
        except (KeyError, TypeError, ValueError) as e:
            return Inspection(error=f"{code}: malformed observations ({type(e).__name__}: {e})")
        if not any(v is not None for _, v in obs):
            return Inspection(error=f"{code}: no observations")
        return Inspection(summary={code: summarise(obs)})

    return _check


ALFRED_REALTIME = "realtime_start=1776-07-04&realtime_end=9999-12-31"
VINTAGE_LIMIT = 100000


def _check_vintage_obs(code: str):
    """Full real-time history (output_type 1: one row per period x realtime range)."""

    def _check(d: dict) -> Inspection:
        try:
            rows = d["observations"]
            starts = {o["realtime_start"] for o in rows}
            real = [o["date"] for o in rows if o["value"] != "."]
        except (KeyError, TypeError, ValueError) as e:
            return Inspection(error=f"{code}: malformed vintage rows ({type(e).__name__}: {e})")
        if not real:
            return Inspection(error=f"{code}: no vintage observations")
        return Inspection(
            summary={
                code: {
                    "first": min(real),
                    "last": max(real),
                    "n": len(rows),
                    "vintages": len(starts),
                    "count": d.get("count"),
                    "limit": d.get("limit"),
                    "offset": d.get("offset"),
                }
            }
        )

    return _check


def fetch_vintages(store: MacroStore, code: str, key: str) -> int:
    """All ALFRED vintages of ``code`` via the keyed API (paged if ``count`` exceeds ``limit``).

    Raw files: kind ``vintages``, name ``<code>`` (page 0) and ``<code>_p<k>`` for later pages.
    Returns the number of pages stored.
    """
    offset, page = 0, 0
    while True:
        name = code if page == 0 else f"{code}_p{page + 1}"
        f = store.fetch(
            source=SOURCE,
            kind="vintages",
            name=name,
            ext="json",
            series=[code],
            url=(
                f"{API}/series/observations?series_id={code}&api_key={key}&file_type=json"
                f"&{ALFRED_REALTIME}&limit={VINTAGE_LIMIT}&offset={offset}"
            ),
            inspect=_json_inspect(_check_vintage_obs(code)),
        )
        if f is None:
            return page
        d = json.loads(f.content)
        page += 1
        offset += d.get("limit", VINTAGE_LIMIT)
        if offset >= d.get("count", 0):
            return page


def _check_vintages(d: dict) -> Inspection:
    v = d.get("vintage_dates")
    if not isinstance(v, list):
        return Inspection(error="no 'vintage_dates' list in response")
    return Inspection(
        summary={
            "vintage_dates": {
                "first": v[0] if v else None,
                "last": v[-1] if v else None,
                "n": len(v),
            }
        }
    )


# -- fetch -----------------------------------------------------------------------------------


def fetch_series(store: MacroStore, s: Series, key: str | None) -> None:
    code = s.code
    if key:
        q = f"series_id={code}&api_key={key}&file_type=json"
        store.fetch(
            source=SOURCE,
            kind="metadata",
            name=code,
            ext="json",
            series=[code],
            url=f"{API}/series?{q}",
            inspect=_json_inspect(_check_series),
        )
        store.fetch(
            source=SOURCE,
            kind="observations",
            name=code,
            ext="json",
            series=[code],
            url=f"{API}/series/observations?{q}",
            inspect=_json_inspect(_check_obs(code)),
        )
        fetch_vintages(store, code, key)
        store.fetch(
            source=SOURCE,
            kind="vintagedates",
            name=code,
            ext="json",
            series=[code],
            url=f"{API}/series/vintagedates?{q}",
            inspect=_json_inspect(_check_vintages),
        )
        return
    page = store.fetch(
        source=SOURCE,
        kind="page",
        name=code,
        ext="html",
        series=[code],
        url=PAGE_URL.format(id=code),
        inspect=inspect_series_page,
    )
    extra = None
    if page is not None:
        extra = {
            "source_updated": page.record["source_updated"],
            "source_updated_basis": page.record["source_updated_basis"],
            "next_release_date": page.record["summary"].get("next_release_date"),
        }
    store.fetch(
        source=SOURCE,
        kind="observations",
        name=code,
        ext="csv",
        series=[code],
        url=CSV_URL.format(id=code),
        inspect=inspect_csv(code),
        extra=extra,
    )


def fetch_all(
    store: MacroStore, series: tuple[Series, ...] = FRED_SERIES, key: str | None = None
) -> str:
    """Fetch every FRED series. Returns the mode used: ``api_key``, ``keyless`` or ``blocked``."""
    if key is None:
        if not store.http.robots_allows(CSV_URL.format(id=series[0].code)):
            log.error("FRED robots.txt disallows the CSV download and no FRED key is available")
            return "blocked"
        mode = "keyless"
    else:
        mode = "api_key"
        store.add_secret(
            key
        )  # so URLs, errors and HTTP logs are scrubbed even if the caller forgot
    store.auth_mode = mode
    for s in series:
        fetch_series(store, s, key)
    if mode == "keyless":
        fetch_vintage_dates(store, series)
    return mode
