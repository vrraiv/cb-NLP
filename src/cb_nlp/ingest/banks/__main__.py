"""CLI: discover, fetch and build central-bank policy documents.

Run:  uv run python -m cb_nlp.ingest.banks --bank fed --start 2015-01-01 [--end YYYY-MM-DD]
      [--force] [--build-only] [--no-build]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date

from cb_nlp.ingest.banks import AVAILABLE, load
from cb_nlp.ingest.banks.base import BANKS_RAW, Store, fetch_refs
from cb_nlp.ingest.banks.build import build_bank, report, write_tables
from cb_nlp.ingest.http import HttpClient

log = logging.getLogger(__name__)


def _iso(s: str) -> date:
    return date.fromisoformat(s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--bank", nargs="*", default=None, help=f"default: all of {', '.join(AVAILABLE)}"
    )
    ap.add_argument("--start", type=_iso, default=date(2015, 1, 1))
    ap.add_argument("--end", type=_iso, default=None, help="default: today")
    ap.add_argument("--force", action="store_true", help="re-fetch even if already in the manifest")
    ap.add_argument("--build-only", action="store_true", help="no network: rebuild from raw files")
    ap.add_argument("--no-build", action="store_true", help="fetch only; skip the parquet build")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    today = date.today()
    end = args.end or today
    codes = args.bank or list(AVAILABLE)
    mods = [load(c) for c in codes]

    if not args.build_only:
        store = Store(HttpClient(), force=args.force)
        for mod in mods:
            disc = mod.discover(store, args.start, end)
            log.info(
                "%s: %d meetings, %d documents discovered",
                mod.CODE,
                len(disc.meetings),
                len(disc.refs),
            )
            fetch_refs(store, disc.refs)
        log.info("fetch summary: %s", store.stats)

    if not args.no_build:
        # Rebuild every bank that has raw data, so one bank's run never drops another's rows.
        offline = Store(offline=True)
        all_codes = [c for c in AVAILABLE if (BANKS_RAW / c).exists()]
        all_mods = [load(c) for c in all_codes]
        builds = [build_bank(m, offline, args.start, end) for m in all_mods]
        write_tables(builds)
        print(report(all_mods, builds, today))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
