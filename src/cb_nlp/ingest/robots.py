"""robots.txt rules per RFC 9309 (the Robots Exclusion Protocol).

Why not ``urllib.robotparser``: it applies the *first* rule that matches, while RFC 9309 (and
Google, Bing) apply the *most specific* (longest) match, with ``Allow`` winning a tie. Sites
that write ``Disallow: /`` followed by ``Allow: /eng/`` (the Bank of Korea) mean "only /eng/";
the stdlib parser reads it as "nothing". It also ignores ``*`` and ``$`` wildcards in paths.

Which response counts as a robots.txt (see ``HttpClient.robots_allows``):
  * 200 whose body contains at least one rule line -> parse it, whatever the Content-Type
    (the Bank of Korea serves its robots.txt as ``text/html``).
  * 200 that is an HTML page with no rule lines (a site's "not found" page) -> no rules.
  * 4xx -> "unavailable": no rules (RFC 9309 s2.3.1.3). 403 included.
  * 5xx or unreachable -> "unreachable": assume complete disallow (RFC 9309 s2.3.1.4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

_LINE = re.compile(r"^\s*([A-Za-z-]+)\s*:\s*(.*?)\s*$")
_RULE_KEYS = {"user-agent", "allow", "disallow"}


@dataclass
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, path pattern)
    crawl_delay: float | None = None


def _norm(path: str) -> str:
    # Compare percent-decoded paths so /a%2Db and /a-b match the same rule.
    return unquote(path)


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    rx = ".*".join(re.escape(part) for part in _norm(body).split("*"))
    return re.compile(rx + ("$" if anchored else ""))


def has_rules(text: str) -> bool:
    """True if ``text`` contains at least one robots.txt rule line."""
    for line in text.splitlines():
        m = _LINE.match(line.split("#", 1)[0])
        if m and m.group(1).lower() in _RULE_KEYS:
            return True
    return False


class RobotsRules:
    """Parsed robots.txt. ``allow_all()`` / ``disallow_all()`` build the two fallbacks."""

    def __init__(self, text: str = "", *, default_allow: bool = True) -> None:
        self.default_allow = default_allow
        self.groups: list[_Group] = []
        current: _Group | None = None
        last_was_agent = False
        for raw in text.splitlines():
            m = _LINE.match(raw.split("#", 1)[0])
            if not m:
                continue
            key, value = m.group(1).lower(), m.group(2)
            if key == "user-agent":
                if current is None or not last_was_agent:
                    current = _Group()
                    self.groups.append(current)
                current.agents.append(value.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if current is None:
                continue  # rules before any User-agent line are ignored
            if key in ("allow", "disallow"):
                if value:  # an empty Disallow means "allow everything": no rule to add
                    current.rules.append((key == "allow", value))
            elif key == "crawl-delay":
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    pass

    @classmethod
    def allow_all(cls) -> RobotsRules:
        return cls("", default_allow=True)

    @classmethod
    def disallow_all(cls) -> RobotsRules:
        return cls("", default_allow=False)

    def _group_for(self, agent: str) -> _Group | None:
        """The group naming our product token, else the merged ``*`` groups (RFC 9309 s2.2.1)."""
        token = agent.split("/", 1)[0].strip().lower()
        named = [g for g in self.groups if token in g.agents]
        chosen = named or [g for g in self.groups if "*" in g.agents]
        if not chosen:
            return None
        merged = _Group(agents=chosen[0].agents)
        for g in chosen:
            merged.rules.extend(g.rules)
            if g.crawl_delay is not None:
                merged.crawl_delay = g.crawl_delay
        return merged

    def can_fetch(self, agent: str, url: str) -> bool:
        if not self.groups:
            return self.default_allow
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if path == "/robots.txt":
            return True
        group = self._group_for(agent)
        if group is None:
            return True
        target = _norm(path)
        best_len, best_allow = -1, True
        for allow, pattern in group.rules:
            if _pattern_regex(pattern).match(target):
                n = len(pattern)
                if n > best_len or (n == best_len and allow):
                    best_len, best_allow = n, allow
        return best_allow

    def crawl_delay(self, agent: str) -> float | None:
        group = self._group_for(agent)
        return group.crawl_delay if group else None
