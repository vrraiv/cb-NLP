"""Immutable raw store and manifest for macro series downloads.

Differences from the central-bank ``Store`` (which caches by URL and overwrites on refresh):
macro URLs return *new content at every release*, so every retrieval is kept. Raw files are
write-once, named ``<UTC retrieval time>_<sha256[:8]>.<ext>`` under
``data/raw/macro/<source>/<kind>/<name>/``. If a fetch returns bytes identical to the latest
stored file, no new file is written; the manifest line still records the retrieval and points at
the existing file (``unchanged``).

Secrets. Any secret value given to the store is scrubbed (by value and from ``api_key``-style
query parameters) from every URL, error, body and log record before it is persisted or logged.
The manifest therefore never contains a key; the real URL only ever exists in memory.

Manifest (``data/raw/macro/manifest.jsonl``, one JSON object per retrieval attempt):
``source, kind, name, series, method, url (redacted), body (redacted), auth_mode, retrieved_at,
status, content_type, error, bytes, sha256, raw_path, unchanged, source_updated,
source_updated_basis, summary`` where ``summary`` is ``{series_code: {first, last, n}}``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cb_nlp.ingest.http import HttpClient, Result
from cb_nlp.paths import RAW, ROOT

log = logging.getLogger(__name__)

MACRO_RAW = RAW / "macro"
REDACTED = "REDACTED"
_SECRET_PARAMS = {"api_key", "apikey", "key", "token", "registrationkey"}
_MIN_SECRET_LEN = 8  # shorter "secrets" would scrub ordinary text


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def repo_relative(path: Path) -> str:
    path = path.resolve()
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def scrub(text: str, secrets: Iterable[str]) -> str:
    """Remove secret values and api_key-style query parameter values from ``text``."""
    for s in secrets:
        if len(s) >= _MIN_SECRET_LEN:
            text = text.replace(s, REDACTED)
    return re.sub(r"(?i)((?:api_?key|registrationkey|token)=)[^&\s\"')]+", r"\1" + REDACTED, text)


def redact_url(url: str, secrets: Iterable[str] = ()) -> str:
    """URL safe to store: secret-bearing query parameters and any secret value are replaced."""
    parts = urlsplit(url)
    if parts.query:
        q = [
            (k, REDACTED if k.lower() in _SECRET_PARAMS else v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
        ]
        parts = parts._replace(query=urlencode(q, safe=","))
    return scrub(urlunsplit(parts), secrets)


class SecretFilter(logging.Filter):
    """Scrub secrets from a logger's records (``HttpClient`` logs full URLs on retries).

    ``secrets`` is a live list: values added later are scrubbed too.
    """

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self.secrets = secrets

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except (TypeError, ValueError):  # malformed record: never let logging hide the problem
            return True
        record.msg = scrub(msg, self.secrets)
        record.args = ()
        return True


@dataclass
class Inspection:
    """What a source-specific parser says about a fetched body (see ``Store.fetch``)."""

    error: str | None = None  # a 200 whose content is not valid data is a failure
    source_updated: str | None = None
    source_updated_basis: str | None = None  # where source_updated came from
    summary: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Fetched:
    content: bytes
    raw_path: Path
    record: dict[str, Any]


class MacroStore:
    def __init__(
        self,
        http: HttpClient | None = None,
        *,
        root: Path = MACRO_RAW,
        secrets: Iterable[str] = (),
        auth_mode: str = "none",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.http = http or HttpClient()
        self.root = root
        self.manifest = root / "manifest.jsonl"
        self.secrets: list[str] = []
        self._filter: SecretFilter | None = None
        self.auth_mode = auth_mode
        self._now = now or (lambda: datetime.now(UTC))
        self.failures: list[dict[str, Any]] = []
        for sec in secrets:
            self.add_secret(sec)

    def add_secret(self, value: str) -> None:
        """Register a secret: scrubbed from stored URLs/errors/bodies and from ``HttpClient`` logs."""
        if not value:
            return
        self.secrets.append(value)
        if self._filter is None:
            self._filter = SecretFilter(self.secrets)
            logging.getLogger("cb_nlp.ingest.http").addFilter(self._filter)

    def fetch(
        self,
        *,
        source: str,
        kind: str,
        name: str,
        url: str,
        ext: str,
        series: list[str] | None = None,
        body: Any = None,
        inspect: Callable[[bytes], Inspection] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> Fetched | None:
        """GET (or JSON POST when ``body`` is given) ``url`` and store the bytes as served.

        Returns None on any failure (recorded in the manifest, nothing stored).
        """
        retrieved = self._now()
        res: Result = self.http.post_json(url, body) if body is not None else self.http.get(url)
        error = scrub(res.error, self.secrets) if res.error else None
        if error is None and res.status != 200:
            error = f"HTTP {res.status}"
        insp = Inspection()
        if error is None and inspect is not None:
            insp = inspect(res.content)
            error = scrub(insp.error, self.secrets) if insp.error else None
        ok = error is None
        rec: dict[str, Any] = {
            "source": source,
            "kind": kind,
            "name": name,
            "series": series or [],
            "method": "POST" if body is not None else "GET",
            "url": redact_url(url, self.secrets),
            "body": json.loads(scrub(json.dumps(body), self.secrets)) if body is not None else None,
            "auth_mode": self.auth_mode,
            "retrieved_at": retrieved.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": res.status,
            "content_type": res.content_type,
            "error": error,
            "bytes": len(res.content) if ok else None,
            "sha256": sha256_hex(res.content) if ok else None,
            "raw_path": None,
            "unchanged": None,
            "source_updated": insp.source_updated,
            "source_updated_basis": insp.source_updated_basis,
            "summary": insp.summary,
        }
        if extra:
            rec.update(extra)
        if not ok:
            snippet = scrub(res.content[:300].decode("utf-8", errors="replace"), self.secrets)
            rec["body_snippet"] = snippet
            self._append(rec)
            self.failures.append(rec)
            log.warning("FAILED %s: %s", rec["url"], error)
            return None

        folder = self.root / source / kind / name
        sha = rec["sha256"]
        latest = self._latest(folder, ext)
        if latest is not None and sha256_hex(latest.read_bytes()) == sha:
            path, rec["unchanged"] = latest, True
        else:
            stamp = retrieved.strftime("%Y%m%dT%H%M%SZ")
            path = folder / f"{stamp}_{sha[:8]}.{ext}"
            folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".part")
            tmp.write_bytes(res.content)
            if path.exists():  # write-once: never replace a stored raw file
                tmp.unlink()
                raise FileExistsError(path)
            os.replace(tmp, path)
            rec["unchanged"] = False
        rec["raw_path"] = repo_relative(path)
        self._append(rec)
        log.info(
            "stored %s (%d bytes)%s",
            rec["raw_path"],
            len(res.content),
            "" if not rec["unchanged"] else " [unchanged]",
        )
        return Fetched(res.content, path, rec)

    @staticmethod
    def _latest(folder: Path, ext: str) -> Path | None:
        files = sorted(folder.glob(f"*.{ext}")) if folder.exists() else []
        return files[-1] if files else None

    def _append(self, rec: dict[str, Any]) -> None:
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        with open(self.manifest, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
