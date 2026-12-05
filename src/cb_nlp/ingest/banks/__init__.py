"""Central-bank policy communications: one module per bank, shared base and build."""

from __future__ import annotations

import importlib

# Banks with an ingester. The plan's other six are added as their modules land.
AVAILABLE = ("fed", "ecb", "boj", "rba", "snb", "norges")


def load(code: str):
    """Import and return the bank module for ``code`` (``fed``, ...)."""
    if code not in AVAILABLE:
        raise SystemExit(f"bank {code!r} not implemented yet; available: {', '.join(AVAILABLE)}")
    return importlib.import_module(f"cb_nlp.ingest.banks.{code}")
