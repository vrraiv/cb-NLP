"""Word-list rules for ``subject`` and ``topic`` (codebook 0.2): a baseline and a pre-filter.

    uv run python -m cb_nlp.classify.rules            # writes data/processed/segment_rules.parquet

No direction and no risk: those need the sense of the sentence, which word lists do not have.

Topic. Each topic has a list of terms; a sentence's count for a topic is the number of its
terms found, each counted once. The topic is the one with the highest count; ties go to the
first in the codebook's order (inflation, activity, financial, labour, policy, other). A
sentence with no term of any topic is ``other`` and flagged ``no_term``: that flag is the
pre-filter, the sentences least likely to carry an assessment.

Subject. Each bank has a list of names for its own economy (country, demonym, currency, the
bank itself). The foreign list is every other economy, region, currency and central bank,
plus words such as "global", "world" and "external", and world commodity prices.

    topic policy and no foreign central bank named  -> none     (the bank's own policy)
    foreign and own names both found                -> both
    only foreign names                              -> global
    otherwise, with a topic term                    -> domestic (the economy is implicit)
    no term of any topic                            -> none

Known limits, by construction: the rules count words, so they cannot find the main clause
("despite strong hiring, inflation eased" ties labour with inflation, and inflation wins by
order); "interest rates" without "policy" is read as a market rate (financial); a sentence
about another economy that names no economy ("Growth slowed in the second quarter", in a
paragraph on the United States) is domestic.
"""

from __future__ import annotations

import argparse
import re

import pandas as pd

from cb_nlp.normalize import translate
from cb_nlp.paths import PROCESSED

RULES_VERSION = "4"
OUT = PROCESSED / "segment_rules.parquet"
TOPIC_ORDER = ("inflation", "activity", "financial", "labour", "policy", "other")

TOPIC_TERMS: dict[str, tuple[str, ...]] = {
    "inflation": (
        r"inflation\w*", r"disinflation\w*", r"deflation\w*", r"consumer prices?", r"price (?:level|pressures?|increases?|growth|developments|stability|setting)",
        r"prices? of (?:goods|services|food|energy)", r"(?:food|energy|oil|fuel|petrol|gasoline|gas|electricity|import|producer|commodity|commodities|goods|services|administered) prices?",
        r"(?<!house )(?<!housing )(?<!asset )(?<!share )(?<!stock )(?<!property )(?<!equity )(?<!bond )(?<!land )(?<!home )prices?", r"CPI", r"HICP", r"PCE", r"price(?:s)? (?:of|for) \w+", r"core (?:goods|services|index|component|measures?)", r"trimmed mean", r"headline", r"price (?:index|indices)", r"underlying (?:inflation|price)", r"second[- ]round effects?", r"pass-?through", r"cost pressures?",
    ),
    "activity": (
        r"GDP", r"(?<!wage )(?<!wages )(?<!earnings )(?<!employment )(?<!job )(?<!jobs )(?<!payroll )(?<!credit )(?<!lending )(?<!loan )(?<!money )(?<!deposit )(?<!price )(?<!prices )(?<!productivity )growth", r"output(?! gap)", r"output gap", r"economic activity", r"activit(?:y|ies)", r"demand", r"consumption", r"spending", r"sales", r"saving(?:s)? rate", r"confidence", r"turnover", r"government purchases",
        r"investment", r"exports?", r"imports?", r"trade", r"production", r"manufacturing", r"industr(?:y|ial)", r"services sector", r"construction", r"retail sales",
        r"recover(?:y|ing|ed)", r"recession", r"expansion", r"slowdown", r"capacity", r"business (?:conditions|sentiment|confidence)", r"(?:consumer|business) confidence",
        r"PMIs?", r"(?:the )?economy", r"tourism", r"agricultur\w+", r"harvest", r"monsoon",
    ),
    "financial": (
        r"financial conditions", r"credit", r"lending", r"loans?", r"mortgages?", r"housing", r"house prices", r"property", r"real estate", r"equit(?:y|ies)",
        r"stock (?:market|prices|indices)", r"share prices", r"bonds?", r"yields?", r"spreads?", r"exchange rates?", r"currenc(?:y|ies)", r"apprecia\w+", r"deprecia\w+",
        r"asset prices", r"(?:market|money[- ]market|interbank|lending|deposit|mortgage|long-term|short-term|repo|swap|OIS|Treasury|sovereign|government bond) (?:interest )?rates?", r"interest rates?", r"liquidity",
        r"(?<!labour )(?<!labor )(?<!housing )markets?", r"money (?:supply|growth|aggregates?)", r"broad money", r"M[123]", r"monetary aggregates?", r"risky assets", r"investor sentiment", r"risk appetite",
        r"financial (?:markets?|stability|system|sector|institutions)", r"banks'?", r"banking", r"borrowing", r"debts", r"insolvenc\w+", r"bankruptc\w+", r"issuance", r"financing", r"funding (?:costs|conditions|markets)",
        r"(?:US |U\.S\. |Canadian |Australian |New Zealand )?dollars?", r"(?:the )?euro(?! area)(?!-area)", r"yen", r"(?:the )?pound", r"sterling", r"(?:Swiss )?francs?", r"krone", r"(?<![a-z] )won", r"rupees?", r"pesos?", r"yuan", r"renminbi", r"volatility", r"capital (?:flows|inflows|outflows)", r"debt", r"leverage",
        r"payments? systems?", r"payments", r"RTGS", r"Basel", r"risk weights?", r"capital (?:requirements|ratios?|buffers?)", r"regulat\w+",
        r"supervis\w+", r"term premi\w+", r"risk premi\w+",
    ),
    "labour": (
        r"labou?r (?:market|force|demand|supply|costs?|shortages?)", r"skills? shortages?", r"employment", r"unemployment", r"jobs?", r"wages?", r"earnings", r"payrolls?", r"vacanc(?:y|ies)",
        r"hiring", r"workers?", r"workforce", r"underutili[sz]ation", r"unemployed", r"participation rates?", r"hours worked", r"compensation", r"remuneration",
    ),
    "policy": (
        r"monetary policy", r"policy (?:rate|stance|decision|tightening|easing|normali[sz]ation)", r"policy interest rate", r"(?:Bank|cash|base|repo|key|benchmark|reference|official|overnight|policy) rates?",
        r"federal funds", r"target range", r"rate (?:cut|cuts|hike|hikes|increase|increases|reduction|reductions)", r"hikes?", r"lift-?off", r"TFF", r"(?:Term )?Funding Facility", r"(?:cut|raise|raised|lower|lowered|reduce|reduced|increase|increased|maintain|maintained|keep|kept|leave|left|hold|held) (?:the )?(?:policy |key |Bank |cash |repo |base )?(?:interest )?rates?",
        r"asset purchases?", r"(?:quantitative|qualitative) (?:easing|tightening)", r"(?:forward )?guidance", r"balance sheet", r"APP", r"PEPP",
        r"Asset Purchase Facility", r"purchase programmes?", r"reinvest\w*", r"purchased assets", r"gilts?", r"yield curve control", r"JGB purchases", r"ETF purchases",
        r"accommodat\w+", r"restrictive", r"stance", r"the (?:Committee|MPC|Board|Governing (?:Council|Board)|Executive Board|Policy Board) (?:decided|voted)",
        r"tightening", r"easing", r"price stability", r"inflation target", r"(?:its|the|our) (?:2|two|3|three) per ?cent (?:inflation )?(?:target|objective|goal)", r"mandate",
    ),
    "other": (
        r"fiscal", r"budget", r"government (?:debt|deficit|bonds)", r"tax(?:es|ation)?", r"pandemic", r"COVID(?:-19)?", r"coronavirus", r"elections?", r"geopolitic\w+", r"war",
        r"conflict", r"climate", r"tariffs?", r"sanctions",
    ),
}  # fmt: skip

# Names of each bank's own economy. "US" and "UK" are matched case-sensitively.
OWN: dict[str, tuple[str, ...]] = {
    "fed": (r"United States", r"U\.S\.", r"US(?! dollar)", r"America(?:n|ns)?", r"the Nation(?:'s)?", r"(?:the|U\.S\.|US) dollar", r"Federal Reserve", r"FOMC", r"Treasury"),
    "ecb": (r"euro area", r"euro-area", r"eurozone", r"Eurosystem", r"European Central Bank", r"ECB", r"(?:the )?euro\b(?! area)",
            r"German(?:y)?", r"France", r"French", r"Ital(?:y|ian)", r"Spain", r"Spanish", r"Netherlands", r"Dutch", r"Belgi(?:um|an)", r"Austria(?:n)?", r"Portug(?:al|uese)",
            r"Gree(?:ce|k)", r"Ireland", r"Irish", r"Finland", r"Finnish", r"Slovak(?:ia)?", r"Sloven(?:ia|ian)", r"Lithuania(?:n)?", r"Latvia(?:n)?", r"Estonia(?:n)?",
            r"Luxembourg", r"Malt(?:a|ese)", r"Cyprus", r"Croatia(?:n)?", r"member states", r"euro area countries"),
    "boe": (r"United Kingdom", r"UK", r"U\.K\.", r"Britain", r"British", r"sterling", r"the pound", r"Bank of England", r"MPC", r"England", r"Scotland", r"Wales"),
    "boj": (r"Japan(?:ese)?", r"(?:the )?yen", r"Bank of Japan", r"JGBs?"),
    "boc": (r"Canad(?:a|ian|ians)", r"Canadian dollar", r"the loonie", r"Bank of Canada", r"Governing Council"),
    "rba": (r"Australia(?:n|ns)?", r"Australian dollar", r"Reserve Bank of Australia", r"RBA"),
    "snb": (r"Switzerland", r"Swiss", r"(?:Swiss )?franc", r"SNB"),
    "norges": (r"Norw(?:ay|egian)", r"krone", r"NOK", r"Norges Bank", r"mainland economy"),
    "bok": (r"(?<!North )Korea(?:n|ns)?", r"(?:the )?won\b", r"Bank of Korea", r"Monetary Policy Board"),
    "rbi": (r"India(?:n|ns)?", r"rupee", r"INR", r"Reserve Bank", r"RBI", r"MPC"),
    "banxico": (r"Mexic(?:o|an|ans)", r"(?:Mexican )?peso", r"Banco de M[eé]xico", r"Bank of Mexico", r"national currency", r"Governing Board"),
}  # fmt: skip
GENERIC_OWN = (r"domestic(?:ally)?", r"(?<!inter)national(?! currencies)", r"home")
GENERIC_FOREIGN = (
    r"global(?:ly)?", r"world(?:wide)?", r"international(?:ly)?", r"external", r"abroad", r"overseas", r"foreign", r"trading partners?", r"advanced economies",
    r"emerging (?:market|economies|market economies)", r"developing economies", r"other (?:central banks|economies|countries)", r"major economies",
    r"commodity prices", r"(?:crude )?oil prices", r"Brent",
)  # fmt: skip
# Other economies and central banks; each bank's own names are removed from this list.
ECONOMIES: dict[str, tuple[str, ...]] = {
    "fed": OWN["fed"][:6] + (r"Federal Reserve", r"(?<!the )Fed\b", r"FOMC"),
    "ecb": (r"euro area", r"euro-area", r"eurozone", r"Europe(?:an)?", r"ECB", r"European Central Bank", r"Eurosystem", r"German(?:y)?", r"France", r"Ital(?:y|ian)", r"Spain"),
    "boe": (r"United Kingdom", r"UK", r"U\.K\.", r"Britain", r"British", r"sterling", r"Bank of England"),
    "boj": (r"Japan(?:ese)?", r"yen", r"Bank of Japan"),
    "boc": (r"Canad(?:a|ian)", r"Bank of Canada"),
    "rba": (r"Australia(?:n)?", r"Reserve Bank of Australia"),
    "snb": (r"Switzerland", r"Swiss", r"franc", r"Swiss National Bank"),
    "norges": (r"Norw(?:ay|egian)", r"krone", r"Norges Bank"),
    "bok": (r"(?<!North )Korea(?:n)?", r"Bank of Korea"),
    "rbi": (r"India(?:n)?", r"rupee", r"Reserve Bank of India"),
    "banxico": (r"Mexic(?:o|an)", r"peso", r"Banco de M[eé]xico", r"Bank of Mexico"),
    "rest": (
        r"China", r"Chinese", r"renminbi", r"yuan", r"People's Bank of China", r"Brazil(?:ian)?", r"Russia(?:n)?", r"Turk(?:ey|ish|iye)", r"Argentin(?:a|e|ian)", r"Chile(?:an)?",
        r"Colombia(?:n)?", r"Peru(?:vian)?", r"Indonesia(?:n)?", r"Thai(?:land)?", r"Malaysia(?:n)?", r"Philippine(?:s)?", r"Vietnam(?:ese)?", r"Singapore(?:an)?",
        r"Hong Kong", r"Taiwan(?:ese)?", r"New Zealand", r"Sweden", r"Swedish", r"Riksbank", r"Denmark", r"Danish", r"Poland", r"Polish", r"Hungar(?:y|ian)",
        r"Czech", r"Israel(?:i)?", r"Saudi", r"Middle East", r"Gulf", r"Ukrain(?:e|ian)", r"South Africa(?:n)?", r"Nigeria(?:n)?", r"Egypt(?:ian)?", r"Asia(?:n)?",
        r"Latin America(?:n)?", r"Africa(?:n)?", r"North Korea", r"OPEC", r"IMF", r"International Monetary Fund", r"World Bank", r"OECD", r"G20", r"G7",
        r"Bangladesh", r"Pakistan", r"Sri Lanka", r"Nepal", r"Iran(?:ian)?", r"Iraq", r"Israel", r"Venezuela(?:n)?", r"Ecuador", r"Uruguay", r"Paraguay",
    ),
}  # fmt: skip
CENTRAL_BANKS = (
    r"Federal Reserve", r"(?<!the )Fed\b", r"FOMC", r"ECB", r"European Central Bank", r"Bank of England", r"Bank of Japan", r"Bank of Canada", r"Reserve Bank of Australia",
    r"Swiss National Bank", r"SNB", r"Norges Bank", r"Bank of Korea", r"Reserve Bank of India", r"Banco de M[eé]xico", r"Bank of Mexico", r"People's Bank of China",
    r"Riksbank", r"Reserve Bank of New Zealand", r"RBNZ", r"central banks",
)  # fmt: skip
_CASE_SENSITIVE = {r"TFF", r"M[123]", r"OIS", r"APP", r"PEPP", r"RTGS", r"US(?! dollar)", r"UK", r"US", r"ECB", r"SNB", r"MPC", r"RBA", r"RBI", r"INR", r"NOK", r"CPI", r"HICP", r"PCE", r"GDP", r"PMIs?", r"FOMC",
                   r"JGBs?", r"JGB purchases", r"ETF purchases", r"IMF", r"OECD", r"OPEC", r"G20", r"G7", r"RBNZ", r"COVID(?:-19)?", r"Bank rate", r"Bank Rate"}  # fmt: skip


def _compile(terms) -> re.Pattern[str]:
    """One pattern; case-insensitive except for the abbreviations, which keep their case."""
    parts = [(f"(?-i:{t})" if t in _CASE_SENSITIVE else t) for t in terms]
    return re.compile(r"(?i)(?<![\w-])(?:" + "|".join(parts) + r")(?![\w])")


_TOPICS = {topic: [_compile([t]) for t in terms] for topic, terms in TOPIC_TERMS.items()}
_OWN = {bank: _compile(names + GENERIC_OWN) for bank, names in OWN.items()}
_OWN_NAMES = {bank: set(names) for bank, names in OWN.items()}
_FOREIGN = {
    bank: _compile(
        [
            t
            for key, names in ECONOMIES.items()
            if key != bank
            for t in names
            if t not in _OWN_NAMES[bank]
        ]
        + list(GENERIC_FOREIGN)
    )
    for bank in OWN
}
_OTHER_CB = {
    bank: _compile(
        [t for t in CENTRAL_BANKS if t not in _OWN_NAMES[bank] and t != r"central banks"]
    )
    for bank in OWN
}


# Phrases that state the bank's goal or name a publication: their words ("inflation" in
# "inflation target") must not count for another topic; one such phrase counts for policy.
_GOAL = re.compile(
    r"(?i)\b(?:inflation targets?|price stability|(?:low and )?stable inflation|(?:return|bring|bringing|returning)"
    r" (?:inflation )?to (?:the |its |our )?(?:\d(?:\.\d)?|two|three) ?(?:per ?cent|%)(?: (?:inflation )?(?:target|objective|goal))?"
    r"|(?:alignment|convergence) of inflation (?:with|to|towards) the target|inflation (?:objective|goal|mandate)"
    r"|(?:Inflation|Monetary Policy|Outlook|Financial Stability) Report|Statement on Monetary Policy|Inflation Outlook)\b"
)


def topic_counts(text: str) -> dict[str, int]:
    rest = _GOAL.sub(" ", text)
    counts = {t: sum(bool(p.search(rest)) for p in patterns) for t, patterns in _TOPICS.items()}
    counts["policy"] += bool(_GOAL.search(text))
    return counts


def classify(text: str, bank: str) -> dict[str, object]:
    """``subject``, ``topic`` and the flags behind them, for one English sentence of ``bank``."""
    counts = topic_counts(text)
    best = max(counts.values())
    topic = next(t for t in TOPIC_ORDER if counts[t] == best) if best else "other"
    own_names = _OWN[bank].sub(" ", text)  # an own name ("Canadian dollar") hides a foreign one
    own = bool(_OWN[bank].search(text))
    foreign = bool(_FOREIGN[bank].search(own_names))
    other_cb = bool(_OTHER_CB[bank].search(text))
    if not best or topic == "policy" and not other_cb:
        subject = "none"
    elif foreign and own:
        subject = "both"
    elif foreign:
        subject = "global"
    else:
        subject = "domestic"
    return {"subject": subject, "topic": topic, "no_term": not best, "own": own, "foreign": foreign,
            "other_central_bank": other_cb, **{f"n_{t}": c for t, c in counts.items()}}  # fmt: skip


def label(segments: pd.DataFrame) -> pd.DataFrame:
    """Rules for every labelable segment (translated ones on their English)."""
    rows = segments[segments["labelable"]].reset_index(drop=True)
    english = translate.english_text(rows)
    keep = english["text_en"].notna().to_numpy()
    rows, texts = rows[keep].reset_index(drop=True), english["text_en"][keep].tolist()
    found = pd.DataFrame([classify(t, b) for t, b in zip(texts, rows["bank"], strict=True)])
    found.insert(0, "segment_id", rows["segment_id"].to_numpy())
    found["rules_version"] = RULES_VERSION
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=OUT)
    args = parser.parse_args(argv)
    out = label(pd.read_parquet(translate.SEGMENTS))
    out.to_parquet(args.out, index=False)
    print(f"wrote {len(out):,} rows to {args.out}")
    print(out["subject"].value_counts(normalize=True).round(3).to_string())
    print(out["topic"].value_counts(normalize=True).round(3).to_string())
    print(f"no topic term: {out['no_term'].mean():.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
