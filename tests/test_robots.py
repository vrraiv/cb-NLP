"""RFC 9309 robots.txt matching."""

from cb_nlp.ingest.robots import RobotsRules, has_rules

UA = "cb-nlp/0.1 (research data ingestion)"


def test_longest_match_wins_regardless_of_order():
    r = RobotsRules("User-agent: *\nDisallow: /\nAllow: /eng/\n")
    assert r.can_fetch(UA, "https://x/eng/page")
    assert not r.can_fetch(UA, "https://x/fileSrc/a.pdf")
    r2 = RobotsRules("User-agent: *\nAllow: /eng/\nDisallow: /eng/private\n")
    assert not r2.can_fetch(UA, "https://x/eng/private/1")
    assert r2.can_fetch(UA, "https://x/eng/public")


def test_tie_goes_to_allow_and_wildcards():
    r = RobotsRules("User-agent: *\nDisallow: /a\nAllow: /a\nDisallow: /*.pdf$\n")
    assert r.can_fetch(UA, "https://x/a")
    assert not r.can_fetch(UA, "https://x/docs/f.pdf")
    assert r.can_fetch(UA, "https://x/docs/f.pdf?x=1")


def test_named_group_beats_star_and_other_bots_ignored():
    text = (
        "User-agent: ClaudeBot\nUser-agent: GPTBot\nDisallow: /\n\n"
        "User-agent: *\nDisallow: /temp\nCrawl-delay: 5\n"
    )
    r = RobotsRules(text)
    assert r.can_fetch(UA, "https://x/monetary-policy")
    assert not r.can_fetch(UA, "https://x/temp/1")
    assert r.crawl_delay(UA) == 5.0
    named = RobotsRules("User-agent: cb-nlp\nDisallow: /x\n\nUser-agent: *\nDisallow: /\n")
    assert named.can_fetch(UA, "https://x/y") and not named.can_fetch(UA, "https://x/x")


def test_empty_disallow_comments_and_fallbacks():
    r = RobotsRules("# comment\nUser-agent: *\nDisallow:\n")
    assert r.can_fetch(UA, "https://x/anything")
    assert RobotsRules.allow_all().can_fetch(UA, "https://x/a")
    assert not RobotsRules.disallow_all().can_fetch(UA, "https://x/a")
    assert has_rules("User-agent: *\nDisallow: /\n")
    assert not has_rules("<html><body>Not found</body></html>")
