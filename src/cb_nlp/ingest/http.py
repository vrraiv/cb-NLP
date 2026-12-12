"""Shared polite HTTP client for the central-bank ingesters.

One session with a generic User-Agent, a minimum interval between requests to the same host,
retries with backoff on transient failures, and a robots.txt check. Unlike ``download.py`` it
returns the body in memory (the documents are small) and never raises on an HTTP status:
the caller decides what a 404 means and records it in the manifest.

Bot protection is *not* worked around. A 403, a 429 that persists, or a challenge page is
reported as ``blocked`` and is never retried; after a few in a row the host is not contacted
again in this run.

Rate limits. A 429 is retried only after the wait the server asks for (``Retry-After``) or a
short backoff; a ``Retry-After`` longer than ``MAX_INLINE_WAIT`` is not waited out but reported
as blocked. Hosts with a published quota are in ``HOST_POLICIES``: the OECD's API allows 60
downloads an hour and asks for an hour's wait after a 429, so ``sdmx.oecd.org`` gets one
request a minute and a single retry an hour after a 429.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

from cb_nlp.ingest.download import USER_AGENT
from cb_nlp.ingest.robots import RobotsRules, has_rules

log = logging.getLogger(__name__)

MIN_INTERVAL = 1.0  # seconds between requests to one host
RETRIES = 5
TIMEOUT = (10, 60)  # (connect, read); the read timeout catches mid-transfer stalls
BLOCKED_STREAK_LIMIT = 3
MAX_INLINE_WAIT = 60.0  # longest Retry-After waited out inside a run, unless a host policy says
_RETRY_STATUS = {500, 502, 503, 504}


@dataclass(frozen=True)
class HostPolicy:
    """A host's published limits: ``min_interval`` seconds between requests, and after a 429
    one retry, ``wait_after_429`` seconds later (or the server's ``Retry-After``, if longer)."""

    min_interval: float
    wait_after_429: float


# OECD Data Explorer API ("API best practices and recommendations", oecd.org, 2024-11; text
# supplied by the user, the page refuses automated fetches): "a limit of 60 data downloads per
# hour", which also counts CSV downloads from the Data Explorer web interface; requests over it
# are temporarily blocked (retry in one hour, per the user). VPN and anonymised sources are
# refused, and some query parameters are restricted. The page recommends checking a dataset's
# `contentconstraint` (ValidFrom = last update) before downloading it again.
HOST_POLICIES: dict[str, HostPolicy] = {
    "sdmx.oecd.org": HostPolicy(min_interval=3600 / 60, wait_after_429=3600.0),
}


@dataclass
class Result:
    """Outcome of one fetch. ``status`` is 0 when no HTTP response was obtained."""

    url: str
    status: int
    content: bytes = b""
    content_type: str = ""
    error: str | None = None
    blocked: bool = False

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.error is None and not self.blocked


def _looks_like_challenge(resp: requests.Response, body: bytes) -> bool:
    if resp.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    head = body[:4000].lower()
    return b"<title>just a moment" in head or b"attention required! | cloudflare" in head


class HttpClient:
    def __init__(
        self,
        *,
        min_interval: float = MIN_INTERVAL,
        retries: int = RETRIES,
        timeout: tuple[float, float] = TIMEOUT,
        session: requests.Session | None = None,
        host_policies: dict[str, HostPolicy] | None = None,
    ) -> None:
        self.min_interval = min_interval
        self.host_policies = HOST_POLICIES if host_policies is None else host_policies
        self.retries = retries
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._last: dict[str, float] = {}
        self._delay: dict[str, float] = {}  # robots.txt Crawl-delay per host
        self._lock = threading.Lock()
        self._robots: dict[str, RobotsRules] = {}
        self._blocked_streak: dict[str, int] = {}

    # -- politeness -------------------------------------------------------------------------
    def _throttle(self, host: str) -> None:
        with self._lock:
            policy = self.host_policies.get(host)
            gap = max(
                self.min_interval,
                self._delay.get(host, 0.0),
                policy.min_interval if policy else 0.0,
            )
            wait = self._last.get(host, 0.0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def robots_allows(self, url: str) -> bool:
        """Apply the host's robots.txt to ``url`` under RFC 9309 (see ``cb_nlp.ingest.robots``).

        A 200 with rule lines is parsed whatever its Content-Type; a 200 HTML page without rules
        and any 4xx mean no restrictions; a 5xx or an unreachable robots.txt means disallow all,
        so a transient outage never turns into crawling against the site's wishes.
        """
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._robots:
            rules = RobotsRules.disallow_all()
            try:
                self._throttle(parts.netloc)
                r = self.session.get(f"{host}/robots.txt", timeout=self.timeout)
                body = r.text
                if r.status_code == 200 and has_rules(body):
                    rules = RobotsRules(body)
                    delay = rules.crawl_delay(USER_AGENT)
                    if delay:
                        self._delay[parts.netloc] = delay
                elif r.status_code == 200 or 400 <= r.status_code < 500:
                    rules = RobotsRules.allow_all()
                    log.info(
                        "%s: no robots.txt rules (HTTP %s); no restrictions", host, r.status_code
                    )
                else:
                    log.warning(
                        "%s: robots.txt HTTP %s; treating the host as disallowed",
                        host,
                        r.status_code,
                    )
            except requests.RequestException as e:
                log.warning("%s: robots.txt unreachable (%s); treating as disallowed", host, e)
            self._robots[host] = rules
        return self._robots[host].can_fetch(USER_AGENT, url)

    # -- fetching ---------------------------------------------------------------------------
    def get(self, url: str) -> Result:
        return self._request("GET", url)

    def post(self, url: str, data: dict[str, str]) -> Result:
        """Form POST, e.g. an ASP.NET postback that a listing page itself performs.

        Same throttling, robots.txt check, retries and block handling as ``get``.
        """
        return self._request("POST", url, data)

    def post_json(self, url: str, payload: object) -> Result:
        """JSON POST (e.g. Statistics Canada WDS). Same politeness and block handling as ``get``."""
        return self._request("POST", url, json=payload)

    def _request(
        self,
        method: str,
        url: str,
        data: dict[str, str] | None = None,
        json: object | None = None,
    ) -> Result:
        host = urlsplit(url).netloc
        if self._blocked_streak.get(host, 0) >= BLOCKED_STREAK_LIMIT:
            return Result(
                url, 0, error="host blocked earlier in this run; not contacted", blocked=True
            )
        if not self.robots_allows(url):
            return Result(url, 0, error="disallowed by robots.txt")

        last_error = "no attempt made"
        policy = self.host_policies.get(host)
        waited_429 = False
        for attempt in range(1, self.retries + 1):
            self._throttle(host)
            try:
                kwargs = {"json": json} if json is not None else {}
                with self.session.request(
                    method, url, data=data, stream=True, timeout=self.timeout, **kwargs
                ) as resp:
                    body = b"".join(resp.iter_content(1 << 16))
                    ctype = resp.headers.get("content-type", "")
                    declared = resp.headers.get("content-length")
                    encoded = resp.headers.get("content-encoding")
                    status = resp.status_code
                    blocked = status in (403, 429) or _looks_like_challenge(resp, body)
                    retry_after = resp.headers.get("retry-after", "")
                if blocked and status != 429:
                    self._blocked_streak[host] = self._blocked_streak.get(host, 0) + 1
                    return Result(url, status, body, ctype, f"blocked (HTTP {status})", True)
                if status == 429:
                    last_error = "HTTP 429"
                    asked = float(retry_after) if retry_after.isdigit() else 0.0
                    if policy is not None:
                        if waited_429:
                            break  # one retry after the host's wait; a second 429 is a block
                        delay, waited_429 = max(asked, policy.wait_after_429), True
                    else:
                        delay = asked or min(2**attempt, 30)
                        if delay > MAX_INLINE_WAIT:
                            break  # the server asks for longer than a run should wait
                    log.warning(
                        "%s: HTTP 429, attempt %d/%d; waiting %.0f s", url, attempt,
                        self.retries, delay,
                    )  # fmt: skip
                    time.sleep(delay)
                    continue
                if status in _RETRY_STATUS:
                    last_error = f"HTTP {status}"
                    delay = float(retry_after) if retry_after.isdigit() else min(2**attempt, 30)
                    log.warning("%s: %s, attempt %d/%d", url, last_error, attempt, self.retries)
                    time.sleep(min(delay, 60))
                    continue
                if declared and not encoded and declared.isdigit() and len(body) != int(declared):
                    last_error = f"short read ({len(body)} of {declared} bytes)"
                    log.warning("%s: %s, attempt %d/%d", url, last_error, attempt, self.retries)
                    time.sleep(min(2**attempt, 30))
                    continue
                self._blocked_streak[host] = 0
                return Result(url, status, body, ctype)
            except (
                requests.ConnectionError,
                requests.Timeout,
                requests.exceptions.ChunkedEncodingError,
            ) as e:
                last_error = f"{type(e).__name__}: {e}"
                log.warning("%s: %s, attempt %d/%d", url, last_error, attempt, self.retries)
                time.sleep(min(2**attempt, 30))
        # Persistent 429 is treated as blocked (rate limited); anything else as a plain failure.
        persistent_429 = last_error == "HTTP 429"
        if persistent_429:
            self._blocked_streak[host] = self._blocked_streak.get(host, 0) + 1
        return Result(url, 429 if persistent_429 else 0, error=last_error, blocked=persistent_429)
