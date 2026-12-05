"""Shared pieces for the central-bank ingesters: IDs, dates, DocRef, raw store, pipeline.

Pipeline per bank (see docs/ingestion_plan.md):

    discover(store, start, end) -> Discovery(meetings, refs)   # from the bank's own calendar
    fetch_refs(store, refs)                                    # bytes exactly as served -> raw/
    parse(raw_bytes, ref) -> ParsedDoc                         # pure function, used by build.py

``discover`` reads calendars through the ``Store``; every page it uses is saved to raw, so
``build.py`` can re-run ``discover`` offline (``Store(offline=True)``) and rebuild the processed
tables from raw alone.

Cache policy. A document URL already fetched successfully (manifest + file on disk) is not
fetched again unless ``force``. Calendar pages that change over time (the current-year page)
are fetched with ``refresh=True`` on every online run, otherwise new meetings and newly
released minutes would never appear.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Protocol

from cb_nlp.ingest.http import HttpClient
from cb_nlp.paths import RAW, ROOT

log = logging.getLogger(__name__)

BANKS_RAW = RAW / "banks"
MANIFEST = BANKS_RAW / "manifest.jsonl"
PARSER_VERSION_KEY = "PARSER_VERSION"

# --------------------------------------------------------------------------------------------
# IDs and dates
# --------------------------------------------------------------------------------------------

_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}


def meeting_id(bank: str, decision_date: date) -> str:
    """``{bank}_{YYYYMMDD}`` of the decision date."""
    return f"{bank}_{decision_date:%Y%m%d}"


def doc_id(bank: str, doc_subtype: str, decision_date: date) -> str:
    """``{bank}_{doc_subtype}_{YYYYMMDD}``: deterministic, keyed on the meeting's decision date."""
    return f"{bank}_{doc_subtype}_{decision_date:%Y%m%d}"


def parse_date(text: str, fmt: str) -> date:
    """Parse with an explicit format. Never guesses day/month order; raises ValueError."""
    return datetime.strptime(text.strip(), fmt).date()


def month_number(name: str) -> int:
    """English month name or 3+ letter abbreviation -> 1..12 (explicit table, no dateutil)."""
    try:
        return _MONTHS[name.strip().lower()[:3]]
    except KeyError:
        raise ValueError(f"not a month: {name!r}") from None


def normalize_text(s: str) -> str:
    """Normalise characters that carry no meaning: replacement chars, NBSP, non-breaking hyphen."""
    return (
        s.replace("\ufffd", " ").replace("\xa0", " ").replace("\u2011", "-").replace("\u200b", "")
    )


# --------------------------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Meeting:
    bank: str
    start_date: date | None  # None where the bank publishes no historical calendar giving it
    decision_date: date
    unscheduled: bool
    calendar_source: str
    announcement_date: date | None = None  # when the decision was publicly released

    @property
    def meeting_id(self) -> str:
        return meeting_id(self.bank, self.decision_date)


@dataclass(frozen=True)
class DocRef:
    """A document to fetch. ``meeting_date`` is the decision date of the meeting the document
    is *about*, taken from the calendar row it was listed in, never from its URL or release date."""

    bank: str
    doc_type: str  # statement | minutes | pressconf
    doc_subtype: str
    meeting_date: date
    url: str
    source_format: str  # html | pdf
    release_date: date | None = None
    title: str | None = None
    language: str = "en"

    @property
    def meeting_id(self) -> str:
        return meeting_id(self.bank, self.meeting_date)

    @property
    def doc_id(self) -> str:
        return doc_id(self.bank, self.doc_subtype, self.meeting_date)

    @property
    def raw_relpath(self) -> str:
        """Path under data/raw/banks/: ``<bank>/<doc_type>/<YYYYMMDD>_<subtype>.<ext>``."""
        name = f"{self.meeting_date:%Y%m%d}_{self.doc_subtype}.{self.source_format}"
        return f"{self.bank}/{self.doc_type}/{name}"


@dataclass(frozen=True)
class Turn:
    speaker: str
    role: str  # official | journalist | moderator | unknown
    text: str


@dataclass
class ParsedDoc:
    title: str | None
    text: str
    release_date: date | None = None  # as printed in the document, if it prints one
    stated_dates: tuple[date, date] | None = None  # meeting (start, end) the text itself states
    turns: list[Turn] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Discovery:
    meetings: list[Meeting]
    refs: list[DocRef]
    notes: list[str] = field(default_factory=list)  # excluded rows etc., for the findings log


class BankModule(Protocol):
    CODE: str
    PARSER_VERSION: str
    DOC_SUBTYPES: tuple[tuple[str, str], ...]  # (doc_type, doc_subtype) columns of the report

    def discover(self, store: Store, start: date, end: date) -> Discovery: ...

    def parse(self, raw: bytes, ref: DocRef) -> ParsedDoc: ...

    def expected_empty(self, meeting: Meeting, doc_subtype: str, today: date) -> str | None:
        """Reason this meeting x subtype is *expected* to have no document, else None.

        Must be a rule on dates/types only. It must not look at what was actually found.
        """
        ...


# --------------------------------------------------------------------------------------------
# Raw store + manifest
# --------------------------------------------------------------------------------------------


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def repo_relative(path: Path) -> str:
    """Path relative to the repo root with forward slashes (absolute if outside the repo)."""
    path = path.resolve()
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


class Store:
    """Fetch-or-read-from-cache with manifest logging. Only an HTTP 200 writes a raw file."""

    def __init__(
        self,
        http: HttpClient | None = None,
        *,
        root: Path = BANKS_RAW,
        manifest: Path | None = None,
        offline: bool = False,
        force: bool = False,
    ) -> None:
        self.http = http
        self.root = root
        self.manifest = manifest or root / "manifest.jsonl"
        self.offline = offline
        self.force = force
        self.failures: list[dict] = []
        self.stats = {"fetched": 0, "cached": 0, "failed": 0}
        self._ok: dict[str, dict] = {}
        if self.manifest.exists():
            with open(self.manifest, encoding="utf-8") as f:
                for line in f:
                    rec = json.loads(line)
                    if rec.get("status") == 200 and not rec.get("error"):
                        self._ok[rec["url"]] = rec
        if not offline and http is None:
            self.http = HttpClient()

    def path(self, relpath: str) -> Path:
        return self.root / relpath

    def read(self, relpath: str) -> bytes | None:
        p = self.path(relpath)
        return p.read_bytes() if p.exists() else None

    def get(
        self,
        url: str,
        *,
        bank: str,
        doc_type: str,
        relpath: str,
        refresh: bool = False,
        magic: bytes | None = None,
    ) -> bytes | None:
        """Return the raw bytes for ``url``, fetching if needed; None if unavailable.

        ``refresh`` forces a re-fetch on an online run (volatile calendar pages) but never
        offline. ``magic`` is a required prefix (``%PDF-``): a 200 that is not a PDF is a failure.
        """
        dest = self.path(relpath)
        if self.offline:
            return dest.read_bytes() if dest.exists() else None
        if not (self.force or refresh) and url in self._ok and dest.exists():
            self.stats["cached"] += 1
            return dest.read_bytes()
        if not (self.force or refresh) and url in self._ok and not dest.exists():
            # same URL already stored under another raw path (one page feeding two documents)
            src = self._ok[url].get("raw_path")
            src_path = ROOT / src if src else None
            if src_path is not None and src_path.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src_path.read_bytes())
                self.stats["cached"] += 1
                return dest.read_bytes()

        assert self.http is not None
        res = self.http.get(url)
        error = res.error
        if res.ok and magic and not res.content.startswith(magic):
            error = f"expected {magic!r} at start of body, got {res.content[:12]!r}"
        elif res.status != 200 and error is None:
            error = f"HTTP {res.status}"
        ok = error is None and res.ok
        rec = {
            "url": url,
            "bank": bank,
            "doc_type": doc_type,
            "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": res.status,
            "content_type": res.content_type,
            # Bytes/hash/path describe a raw file, so only a stored (200) body has them.
            "bytes": len(res.content) if ok else None,
            "sha256": sha256_hex(res.content) if ok else None,
            "raw_path": repo_relative(dest) if ok else None,
            "error": error,
        }
        self._append(rec)
        if not ok:
            self.stats["failed"] += 1
            self.failures.append(rec)
            log.warning("FAILED %s: %s", url, error)
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(res.content)
        os.replace(tmp, dest)
        self._ok[url] = rec
        self.stats["fetched"] += 1
        log.info("fetched %s (%d bytes)", url, len(res.content))
        return res.content

    def _append(self, rec: dict) -> None:
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        with open(self.manifest, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def fetch_refs(store: Store, refs: list[DocRef]) -> dict[str, int]:
    """Fetch every DocRef's raw file. One failure never stops the run (it is in the manifest)."""
    for ref in refs:
        store.get(
            ref.url,
            bank=ref.bank,
            doc_type=ref.doc_type,
            relpath=ref.raw_relpath,
            magic=b"%PDF-" if ref.source_format == "pdf" else None,
        )
    return dict(store.stats)
