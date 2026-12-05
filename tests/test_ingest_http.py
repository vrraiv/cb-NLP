"""HTTP client: throttling, retries, robots.txt, and refusal to retry blocks."""

import pytest
import requests

from cb_nlp.ingest import http as h


class FakeResp:
    def __init__(self, status=200, body=b"ok", headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def iter_content(self, n):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text(self):
        return self._body.decode()


class FakeSession:
    def __init__(self, script):
        self.headers = {}
        self.script = dict(script)
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(url)
        item = self.script.get(url) or self.script.get("*")
        if isinstance(item, list):
            item = item.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(h.time, "sleep", lambda s: None)


def client(script, **kw):
    kw.setdefault("min_interval", 0)
    c = h.HttpClient(session=FakeSession(script), **kw)
    return c


def test_user_agent_is_generic():
    c = client({})
    assert c.session.headers["User-Agent"] == "cb-nlp/0.1 (research data ingestion)"


def test_missing_or_html_robots_means_allowed_and_disallow_is_honoured():
    c = client(
        {
            "http://a/robots.txt": FakeResp(404, b"<!doctype html><html>Page not Found</html>"),
            "http://a/x": FakeResp(200, b"body"),
        }
    )
    assert c.get("http://a/x").ok
    c2 = client(
        {
            "http://b/robots.txt": FakeResp(
                200, b"User-agent: *\nDisallow: /private/\n", {"content-type": "text/plain"}
            ),
            "*": FakeResp(200, b"body"),
        }
    )
    assert c2.get("http://b/public").ok
    r = c2.get("http://b/private/doc")
    assert not r.ok and "robots" in r.error


def test_retries_transient_errors_then_succeeds():
    c = client(
        {
            "http://a/robots.txt": FakeResp(404, b"<html>"),
            "http://a/x": [
                requests.ConnectionError("reset"),
                FakeResp(503),
                FakeResp(200, b"done"),
            ],
        }
    )
    r = c.get("http://a/x")
    assert r.ok and r.content == b"done"


def test_403_is_blocked_and_never_retried_and_host_is_dropped_after_streak():
    c = client({"http://a/robots.txt": FakeResp(404, b"<html>"), "*": FakeResp(403, b"denied")})
    for _ in range(h.BLOCKED_STREAK_LIMIT):
        r = c.get("http://a/x")
        assert r.blocked and not r.ok and r.status == 403
    n = len(c.session.calls)
    r = c.get("http://a/y")
    assert r.blocked and len(c.session.calls) == n  # host no longer contacted


def test_challenge_page_with_200_is_blocked():
    page = b"<html><head><title>Just a moment...</title></head></html>"
    c = client({"http://a/robots.txt": FakeResp(404, b"<html>"), "*": FakeResp(200, page)})
    assert c.get("http://a/x").blocked


def test_short_read_is_retried():
    c = client(
        {
            "http://a/robots.txt": FakeResp(404, b"<html>"),
            "http://a/x": [
                FakeResp(200, b"abc", {"content-length": "10"}),
                FakeResp(200, b"0123456789", {"content-length": "10"}),
            ],
        }
    )
    assert c.get("http://a/x").content == b"0123456789"
