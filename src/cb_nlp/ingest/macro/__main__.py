"""``python -m cb_nlp.ingest.macro [fred|statcan|eurostat|oecd|bis_cpi ...]``: fetch raw macro data.

With no argument, fred, statcan and eurostat; ``oecd`` (10 downloads of the OECD API's 60 an
hour, about 10 minutes at its pace) and ``bis_cpi`` (one request) only when named."""

from __future__ import annotations

import logging
import sys

from cb_nlp.ingest.macro import bis_cpi, eurostat, fred, oecd, statcan
from cb_nlp.ingest.macro.store import MacroStore


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    which = set(argv) or {"fred", "statcan", "eurostat"}
    key = fred.load_fred_key()
    store = MacroStore(secrets=[key] if key else [])
    if "fred" in which:
        mode = fred.fetch_all(store, key=key)
        print(f"FRED mode: {mode}")
    store.auth_mode = "none"
    if "statcan" in which:
        statcan.fetch_all(store)
    if "eurostat" in which:
        eurostat.fetch_all(store)
    if "oecd" in which:  # only when named: 10 of the API's 60 downloads an hour
        oecd.fetch_stes(store)
    if "bis_cpi" in which:
        bis_cpi.fetch(store)
    print(f"failures: {len(store.failures)}")
    for f in store.failures:
        print("  ", f["source"], f["kind"], f["name"], f["error"])
    return 1 if store.failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
