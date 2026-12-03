"""Resumable HTTP download with retries."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)

USER_AGENT = "cb-nlp/0.1 (research data ingestion)"
CHUNK = 1 << 20


def download(
    url: str,
    dest: Path,
    *,
    retries: int = 8,
    timeout: float = 60,
    force: bool = False,
) -> Path:
    """Download ``url`` to ``dest``, resuming a partial file where the server allows it.

    A completed download is detected by comparing the local size with the server's
    Content-Length; pass ``force=True`` to fetch again regardless.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    head = session.head(url, timeout=timeout, allow_redirects=True)
    head.raise_for_status()
    total = int(head.headers.get("content-length", 0)) or None

    if dest.exists() and not force and (total is None or dest.stat().st_size == total):
        log.info("already downloaded: %s", dest)
        return dest
    if force:
        part.unlink(missing_ok=True)

    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with session.get(url, stream=True, timeout=timeout, headers=headers) as r:
                r.raise_for_status()
                if have and r.status_code != 206:  # server ignored Range: start over
                    log.info("server does not support resume; restarting %s", dest.name)
                    have = 0
                mode = "ab" if have else "wb"
                with open(part, mode) as f:
                    f.writelines(r.iter_content(CHUNK))
            size = part.stat().st_size
            if total is None or size == total:
                part.replace(dest)
                log.info("downloaded %s (%.1f MB)", dest, size / 1e6)
                return dest
            log.warning("incomplete (%d of %d bytes); retrying", size, total)
        except (requests.ConnectionError, requests.Timeout) as e:
            got = part.stat().st_size if part.exists() else 0
            log.warning("attempt %d/%d failed at %d bytes: %s", attempt, retries, got, e)
        time.sleep(min(2**attempt, 30))

    raise RuntimeError(f"failed to download {url} after {retries} attempts")
