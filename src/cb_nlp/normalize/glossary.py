"""Banco de México's own English terms, applied to the machine translations.

The translation model renders several terms of art in ordinary English ("inflación subyacente"
as "underlying inflation", "brecha del producto" as "product gap"), while Banco de México's
English documents, which make up the rest of the corpus, say "core inflation" and "output gap".
:func:`apply` rewrites those renderings so that a classifier sees one vocabulary.

A rule fires only when all of these hold:

- the Spanish sentence contains the term (the English words are ordinary ones, "transfer",
  "position", "loose", and must not be touched anywhere else);
- no Spanish word that the model renders the same way is present (``unless``);
- the English has exactly as many candidate renderings as the Spanish has occurrences. If the
  counts differ the sentence is left alone and counted in ``unresolved``.

Nothing is stored: the raw model output stays in ``segments_translated.text_en`` and
:func:`cb_nlp.normalize.translate.english_text` applies the glossary when it reads. Bump
``GLOSSARY_VERSION`` when a rule changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

GLOSSARY_VERSION = "1"


@dataclass(frozen=True)
class Rule:
    name: str
    spanish: str  # occurrences are counted
    english: str  # candidate renderings, counted
    replace: dict[str, str]  # lower-cased candidate -> replacement
    unless: str | None = None  # Spanish that makes the candidates ambiguous

    def target(self, found: str) -> str:
        new = self.replace[found.lower()]
        return new.capitalize() if found[0].isupper() and new[0].islower() else new


def _words(*words: str) -> str:
    return r"\b(?:" + "|".join(words) + r")\b"


# Order matters: "no subyacente" before "subyacente".
RULES: tuple[Rule, ...] = (
    Rule("non-core", r"\bno subyacente", _words("non-underlying", "non-basic"),
         {"non-underlying": "non-core", "non-basic": "non-core"}),
    Rule("core", r"(?<!\bno )\bsubyacente", r"(?<!non-)\bunderlying\b", {"underlying": "core"}),
    Rule("headline inflation", r"\binflaci[oó]n general",
         r"\b(?:overall|general) inflation\b|\bgeneral(?= and (?:core|underlying) inflation\b)",
         {"overall inflation": "headline inflation", "general inflation": "headline inflation",
          "general": "headline"}),
    Rule("output gap", r"\bbrecha del? producto", r"\bproduct gap\b", {"product gap": "output gap"}),
    Rule("pass-through", r"\btraspaso\b", _words("transfer", "shift", "transition"),
         {"transfer": "pass-through", "shift": "pass-through", "transition": "pass-through"},
         unless=r"\btransferencia|\btransici[oó]n|(?<!tipo de )\bcambios?\b|\bdesplazamiento"),
    Rule("easing", r"\brelajamiento", _words("relaxation", "relaxing", "loosening"),
         {"relaxation": "easing", "relaxing": "easing", "loosening": "easing"},
         unless=r"\bholgura"),
    Rule("slack", r"\bholgura",
         _words("sluggishness", "looseness", "loosening", "loose", "laxity"),
         {"sluggishness": "slack", "looseness": "slack", "loosening": "slack", "loose": "slack",
          "laxity": "slack"},
         unless=r"\brelajamiento|\baton[ií]a|\blaxa|\bdebilidad"),
    Rule("balance of risks", r"\bbalance de riesgos", r"\brisk balance\b",
         {"risk balance": "balance of risks"}),
    Rule("stance", r"\bpostura (?:de pol[ií]tica )?monetaria|\bpostura de pol[ií]tica",
         r"(?<=\bmonetary )position\b|(?<=\bpolicy )position\b", {"position": "stance"},
         unless=r"\bposici[oó]n"),
    Rule("overnight rate", r"\binterbancaria a un d[ií]a",
         r"\bone-day interbank interest rate\b|\binterbank interest rate (?:at|for) one day\b",
         {"one-day interbank interest rate": "overnight interbank interest rate",
          "interbank interest rate at one day": "overnight interbank interest rate",
          "interbank interest rate for one day": "overnight interbank interest rate"}),
    Rule("tight", r"\bastringen", _words("astringent", "astringency"),
         {"astringent": "tight", "astringency": "tightness"}),
    Rule("Governing Board", r"\bJunta de Gobierno",
         r"\b(?:Board of Governors|Board of Government|Government Board)\b",
         {"board of governors": "Governing Board", "board of government": "Governing Board",
          "government board": "Governing Board"}),
    Rule("goods", r"\bmercanc[ií]as", _words("commodity", "commodities"),
         {"commodity": "goods", "commodities": "goods"},
         unless=r"\bmaterias primas|\bcommodit|\bproductos primarios|\binsumos"),
    Rule("shock", r"\bchoques?\b", _words("clash", "clashes", "collision", "collisions"),
         {"clash": "shock", "clashes": "shocks", "collision": "shock", "collisions": "shocks"}),
    Rule("sluggishness", r"\baton[ií]a", r"\batony\b", {"atony": "sluggishness"}),
    Rule("anchoring", r"\banclaje", r"\banchorage\b", {"anchorage": "anchoring"}),
)  # fmt: skip


# The article in front of a replaced word ("a easing", "an core").
_A_BEFORE_VOWEL = re.compile(r"(?<![\w-])[Aa](?= easing\b)")
_AN_BEFORE_CONSONANT = re.compile(
    r"(?<![\w-])[Aa]n(?= (?:core|headline|pass-through|slack|shock)\b)"
)


def apply(spanish: str, english: str) -> tuple[str, int, int]:
    """``(english with Banco de México's terms, rules applied, rules unresolved)``.

    A rule is unresolved when the Spanish has the term, the English has neither the target
    term in the same number nor a countable set of candidates, and so nothing was changed.
    """
    applied = unresolved = 0
    for rule in RULES:
        n = len(re.findall(rule.spanish, spanish, flags=re.IGNORECASE))
        if n == 0:
            continue
        found = re.findall(rule.english, english, flags=re.IGNORECASE)
        if not found:
            continue  # already right, or rendered some other way: see `coverage`
        if len(found) != n or (
            rule.unless and re.search(rule.unless, spanish, flags=re.IGNORECASE)
        ):
            unresolved += 1
            continue
        english = re.sub(
            rule.english, lambda m, rule=rule: rule.target(m.group(0)), english, flags=re.IGNORECASE
        )
        applied += 1
    if applied:
        english = _AN_BEFORE_CONSONANT.sub(lambda m: m.group(0)[0], english)
        english = _A_BEFORE_VOWEL.sub(lambda m: m.group(0) + "n", english)
    return english, applied, unresolved
