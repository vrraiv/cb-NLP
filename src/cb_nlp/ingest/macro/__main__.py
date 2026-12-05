"""``python -m cb_nlp.ingest.macro [fred|statcan|eurostat ...]``: fetch raw macro data."""

from __future__ import annotations

import logging
import sys

from cb_nlp.ingest.macro import eurostat, fred, statcan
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
    print(f"failures: {len(store.failures)}")
    for f in store.failures:
        print("  ", f["source"], f["kind"], f["name"], f["error"])
    return 1 if store.failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
