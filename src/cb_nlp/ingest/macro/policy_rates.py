"""Daily central-bank policy rates for the 11 corpus banks.

``python -m cb_nlp.ingest.macro.policy_rates`` fetches, through ``MacroStore`` (immutable raw
files under ``data/raw/macro/<source>/``, one manifest line per retrieval):

* ``bis`` / ``cbpol`` / ``<area>``: BIS central bank policy rates (dataflow ``WS_CBPOL``, daily),
  one request per reference area. The ``COMPILATION`` column says which rate BIS carries and
  when its definition changed; it is kept in the manifest summary.
* ``ecb_fm`` / ``key_rates`` / ``DFR`` and ``MRR_FR``: the ECB's own daily key-rate series
  (deposit facility, main refinancing fixed rate). BIS ``XM`` is the MRO until 17 Sep 2024 and
  the DFR afterwards, so it is not used for the ECB (it is still fetched, for reference).
* ``fred`` / ``policy_target`` / ``DFEDTARL``, ``DFEDTARU``: Fed target range bounds. Only with
  a FRED API key (``fred.load_fred_key``); the key is registered as a store secret, so it is
  scrubbed from the manifest and from logs. Without a key the bounds are skipped (BIS carries
  the midpoint).
* ``rbi`` / ``current_rates`` / ``homepage``: the "Current Rates" block of rbi.org.in, a
  bank-published level dated by retrieval, used only when BIS ``IN`` lags the last meeting.

This module only fetches and parses. The tables are built by ``cb_nlp.normalize.policy_decisions``.
Nothing here is registered in the ``macro_series`` store.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import sys
from datetime import date

from cb_nlp.ingest.macro import fred
from cb_nlp.ingest.macro.store import Inspection, MacroStore

log = logging.getLogger(__name__)

START = "2014-01-01"

BIS = "bis"
BIS_KIND = "cbpol"
BIS_URL = "https://stats.bis.org/api/v1/data/WS_CBPOL/D.{area}/all?startPeriod={start}&format=csv"
# bank -> BIS reference area
BIS_AREAS: dict[str, str] = {
    "fed": "US",
    "ecb": "XM",
    "boj": "JP",
    "rba": "AU",
    "boc": "CA",
    "boe": "GB",
    "snb": "CH",
    "norges": "NO",
    "banxico": "MX",
    "bok": "KR",
    "rbi": "IN",
}

ECB_FM = "ecb_fm"
ECB_KIND = "key_rates"
ECB_URL = (
    "https://data-api.ecb.europa.eu/service/data/FM/D.U2.EUR.4F.KR.{name}.LEV"
    "?startPeriod={start}&format=csvdata"
)
ECB_NAMES = ("DFR", "MRR_FR")

FRED_KIND = "policy_target"
FRED_CODES = ("DFEDTARL", "DFEDTARU")
FRED_URL = (
    fred.API + "/series/observations?series_id={code}&observation_start={start}"
    "&api_key={key}&file_type=json"
)

RBI = "rbi"
RBI_KIND = "current_rates"
RBI_NAME = "homepage"
RBI_URL = "https://www.rbi.org.in/"

Obs = list[tuple[date, float | None]]


# -- parsers ---------------------------------------------------------------------------------


def _csv_obs(content: bytes, need: set[str]) -> tuple[Obs, list[dict[str, str]]]:
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    if not rows or not need <= set(rows[0]):
        raise ValueError("unexpected columns")
    obs: Obs = []
    for r in rows:
        raw = r["OBS_VALUE"].strip()
        value = None if raw in ("", "NaN") else float(raw)  # BIS serves missing days as NaN
        obs.append((date.fromisoformat(r["TIME_PERIOD"]), value))
    return sorted(obs, key=lambda o: o[0]), rows


def parse_bis(content: bytes, area: str) -> tuple[Obs, str]:
    """(daily observations incl. missing days as None, BIS ``COMPILATION`` note) for one area."""
    obs, rows = _csv_obs(content, {"REF_AREA", "TIME_PERIOD", "OBS_VALUE", "COMPILATION"})
    if {r["REF_AREA"] for r in rows} != {area}:
        raise ValueError(f"response is not for area {area}")
    return obs, rows[0]["COMPILATION"]


def parse_ecb_fm(content: bytes, name: str) -> Obs:
    obs, rows = _csv_obs(content, {"KEY", "TIME_PERIOD", "OBS_VALUE"})
    if {r["KEY"] for r in rows} != {f"FM.D.U2.EUR.4F.KR.{name}.LEV"}:
        raise ValueError(f"response is not for {name}")
    return obs


def parse_fred_observations(content: bytes) -> Obs:
    d = json.loads(content)
    return sorted(
        (date.fromisoformat(o["date"]), None if o["value"] in (".", "") else float(o["value"]))
        for o in d["observations"]
    )


_RBI_REPO = re.compile(r"Policy\s+Repo\s+Rate\s*(?:</th>)?\s*(?:<td>)?\s*:\s*(\d+(?:\.\d+)?)\s*%")


def parse_rbi_current(content: bytes) -> float:
    """Policy repo rate (%) from the "Current Rates" block of the RBI home page."""
    m = _RBI_REPO.search(content.decode("utf-8", errors="replace"))
    if not m:
        raise ValueError("no 'Policy Repo Rate' in the RBI page")
    return float(m.group(1))


def _summary(obs: Obs) -> dict[str, object]:
    real = [(d, v) for d, v in obs if v is not None]
    if not real:
        return {"first": None, "last": None, "n": 0}
    return {
        "first": real[0][0].isoformat(),
        "last": real[-1][0].isoformat(),
        "n": len(real),
        "last_value": real[-1][1],
    }


def _inspector(name: str, parse):
    def _inspect(content: bytes) -> Inspection:
        try:
            parsed = parse(content)
        except (ValueError, KeyError, TypeError, csv.Error) as e:
            return Inspection(error=f"{name}: malformed response ({type(e).__name__}: {e})")
        note = None
        if isinstance(parsed, tuple):
            parsed, note = parsed
        if isinstance(parsed, float):
            return Inspection(summary={name: {"value": parsed}})
        s = _summary(parsed)
        if not s["n"]:
            return Inspection(error=f"{name}: no observations")
        if note:
            s["compilation"] = note
        return Inspection(summary={name: s})

    return _inspect


# -- fetching --------------------------------------------------------------------------------


def fetch_all(store: MacroStore, *, key: str | None = None, start: str = START) -> None:
    store.auth_mode = "none"
    for area in BIS_AREAS.values():
        store.fetch(
            source=BIS,
            kind=BIS_KIND,
            name=area,
            ext="csv",
            url=BIS_URL.format(area=area, start=start),
            series=[f"WS_CBPOL/D.{area}"],
            inspect=_inspector(area, lambda c, a=area: parse_bis(c, a)),
        )
    for name in ECB_NAMES:
        store.fetch(
            source=ECB_FM,
            kind=ECB_KIND,
            name=name,
            ext="csv",
            url=ECB_URL.format(name=name, start=start),
            series=[f"FM.D.U2.EUR.4F.KR.{name}.LEV"],
            inspect=_inspector(name, lambda c, n=name: parse_ecb_fm(c, n)),
        )
    store.fetch(
        source=RBI,
        kind=RBI_KIND,
        name=RBI_NAME,
        ext="html",
        url=RBI_URL,
        series=["policy_repo_rate"],
        inspect=_inspector("policy_repo_rate", parse_rbi_current),
    )
    if not key:
        log.warning("no FRED key: Fed target range bounds not fetched (BIS has the midpoint)")
        return
    store.auth_mode = "api_key"
    for code in FRED_CODES:
        store.fetch(
            source=fred.SOURCE,
            kind=FRED_KIND,
            name=code,
            ext="json",
            url=FRED_URL.format(code=code, start=start, key=key),
            series=[code],
            inspect=_inspector(code, parse_fred_observations),
        )
    store.auth_mode = "none"


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    key = fred.load_fred_key()
    store = MacroStore(secrets=[key] if key else [])
    fetch_all(store, key=key)
    print(f"failures: {len(store.failures)}")
    for f in store.failures:
        print("  ", f["source"], f["kind"], f["name"], f["error"])
    return 1 if store.failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
