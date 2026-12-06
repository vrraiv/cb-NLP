"""Changes to instruments other than the policy rate, per meeting.

Three fields are added to ``policy_decisions``: ``asset_purchase_change``, ``ycc_change`` and
``fx_measure_change``. Each is ``"ease"``, ``"tighten"`` or null (no change announced at that
meeting; a programme that merely continues is null). ``other_instrument_change`` is True when
any of the three is non-null. ``other_instrument_note`` says what the three values cannot.

No data series exists for this, so the values come from two steps:

1. ``candidates``: a keyword rule pass over each meeting's decision statement (canonical
   ``decision_text`` segments). A sentence is a candidate when it names an instrument and does
   not occur verbatim in the same bank's previous statement, so a programme restated unchanged
   proposes nothing. The rules only propose.
2. ``EVENTS``: the curated table. Every non-null value in the output comes from it, and each
   entry quotes the statement. ``check`` refuses an entry whose quote is not in that meeting's
   statement text; an entry without a quote (``source="manual"``) is allowed only for a
   meeting whose statement text is missing from the corpus.

Conventions used when curating (the value is the direction of the change, not the stance):

- Asset purchases cover outright purchases and sales of securities, reinvestment and run-off.
  Lending facilities, repo operations and swap lines are out of scope.
- Slowing or ending run-off is ``ease``; tapering purchases is ``tighten`` even though
  purchases continue.
- Opposite moves in one field at one meeting (pace cut with a longer horizon, one programme
  ending while another grows): the value follows the pace of purchases or run-off and the note
  starts with ``mixed:``.
- A step is recorded at the meeting that first announces it with a date or an amount, even
  conditionally (note ``conditional:``), and again at the meeting that adopts a conditional
  announcement (note ``confirms:``). Restating a step already decided is null.
- Widening a yield-curve-control band is ``tighten`` (the cap on yields is loosened), though
  the band is symmetric.
- FX: a stated willingness to intervene is recorded only when it is introduced or the text
  says it changed. Wording that is dropped without comment is not a recorded change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd

ASSET, YCC, FX = "asset_purchase_change", "ycc_change", "fx_measure_change"
FIELDS = (ASSET, YCC, FX)
VALUES = ("ease", "tighten")
FLAG = "other_instrument_change"
NOTE = "other_instrument_note"
COLUMNS = (*FIELDS, NOTE)
SOURCES = ("statement", "manual")


@dataclass(frozen=True)
class Event:
    """One curated change: ``quote`` is verbatim from the meeting's decision statement."""

    meeting_id: str
    field: str
    value: str
    quote: str
    note: str = ""
    source: str = "statement"


EVENTS: tuple[Event, ...] = (
    # -- Fed ---------------------------------------------------------------------------
    Event(
        "fed_20170920",
        ASSET,
        "tighten",
        "In October, the Committee will initiate the balance sheet normalization program",
    ),
    Event(
        "fed_20190731",
        ASSET,
        "ease",
        "The Committee will conclude the reduction of its aggregate securities holdings in "
        "the System Open Market Account in August, two months earlier than previously "
        "indicated.",
        "run-off ended early",
    ),
    Event(
        "fed_20200315",
        ASSET,
        "ease",
        "the Committee will increase its holdings of Treasury securities by at least $500 "
        "billion and its holdings of agency mortgage-backed securities by at least $200 "
        "billion",
    ),
    Event(
        "fed_20200323",
        ASSET,
        "ease",
        "The Federal Reserve will continue to purchase Treasury securities and agency "
        "mortgage-backed securities in the amounts needed to support smooth market "
        "functioning",
        "purchases made open-ended; agency commercial MBS added",
    ),
    Event(
        "fed_20211103",
        ASSET,
        "tighten",
        "the Committee decided to begin reducing the monthly pace of its net asset purchases "
        "by $10 billion for Treasury securities and $5 billion for agency mortgage-backed "
        "securities",
    ),
    Event(
        "fed_20211215",
        ASSET,
        "tighten",
        "the Committee decided to reduce the monthly pace of its net asset purchases by $20 "
        "billion for Treasury securities and $10 billion for agency mortgage-backed "
        "securities",
    ),
    Event(
        "fed_20220126",
        ASSET,
        "tighten",
        "The Committee decided to continue to reduce the monthly pace of its net asset "
        "purchases, bringing them to an end in early March.",
    ),
    Event(
        "fed_20220504",
        ASSET,
        "tighten",
        "the Committee decided to begin reducing its holdings of Treasury securities and "
        "agency debt and agency mortgage-backed securities on June 1",
    ),
    Event(
        "fed_20240501",
        ASSET,
        "ease",
        "Beginning in June, the Committee will slow the pace of decline of its securities "
        "holdings by reducing the monthly redemption cap on Treasury securities from $60 "
        "billion to $25 billion.",
        "run-off slowed",
    ),
    Event(
        "fed_20250319",
        ASSET,
        "ease",
        "Beginning in April, the Committee will slow the pace of decline of its securities "
        "holdings by reducing the monthly redemption cap on Treasury securities from $25 "
        "billion to $5 billion.",
        "run-off slowed",
    ),
    Event(
        "fed_20251029",
        ASSET,
        "ease",
        "The Committee decided to conclude the reduction of its aggregate securities "
        "holdings on December 1.",
        "run-off ended",
    ),
    Event(
        "fed_20251210",
        ASSET,
        "ease",
        "will initiate purchases of shorter-term Treasury securities as needed to maintain "
        "an ample supply of reserves on an ongoing basis",
        "reserve-management purchases, not presented as a change in stance",
    ),
    # -- ECB ---------------------------------------------------------------------------
    Event(
        "ecb_20160310",
        ASSET,
        "ease",
        "The monthly purchases under the asset purchase programme will be expanded to €80 "
        "billion starting in April.",
        "corporate bonds also made eligible",
    ),
    Event(
        "ecb_20161208",
        ASSET,
        "tighten",
        "From April 2017, the net asset purchases are intended to continue at a monthly pace "
        "of €60 billion until the end of December 2017",
        "mixed: monthly pace cut from 80 to 60 billion euro, horizon extended by nine "
        "months (more purchases in total than previously announced)",
    ),
    Event(
        "ecb_20171026",
        ASSET,
        "tighten",
        "From January 2018 the net asset purchases are intended to continue at a monthly "
        "pace of €30 billion until the end of September 2018",
        "mixed: monthly pace cut from 60 to 30 billion euro, horizon extended by nine months",
    ),
    Event(
        "ecb_20180614",
        ASSET,
        "tighten",
        "the monthly pace of the net asset purchases will be reduced to €15 billion until "
        "the end of December 2018 and that net purchases will then end",
        "conditional: anticipated, subject to incoming data",
    ),
    Event(
        "ecb_20180913",
        ASSET,
        "tighten",
        "the Governing Council will reduce the monthly pace of the net asset purchases to "
        "€15 billion until the end of December 2018",
        "confirms: pace cut anticipated on 2018-06-14",
    ),
    Event(
        "ecb_20181213",
        ASSET,
        "tighten",
        "the net purchases under the asset purchase programme (APP) will end in December 2018",
        "confirms: end of net purchases anticipated on 2018-06-14",
    ),
    Event(
        "ecb_20190912",
        ASSET,
        "ease",
        "asset purchase programme (APP) at a monthly pace of €20 billion as from 1 November",
    ),
    Event(
        "ecb_20200312",
        ASSET,
        "ease",
        "A temporary envelope of additional net asset purchases of €120 billion will be "
        "added until the end of the year",
    ),
    Event(
        "ecb_20200318",
        ASSET,
        "ease",
        "This new Pandemic Emergency Purchase Programme (PEPP) will have an overall envelope "
        "of €750 billion.",
    ),
    Event(
        "ecb_20200604",
        ASSET,
        "ease",
        "The envelope for the pandemic emergency purchase programme (PEPP) will be increased "
        "by €600 billion to a total of €1,350 billion.",
    ),
    Event(
        "ecb_20201210",
        ASSET,
        "ease",
        "the Governing Council decided to increase the envelope of the pandemic emergency "
        "purchase programme (PEPP) by €500 billion to a total of €1,850 billion",
    ),
    Event(
        "ecb_20210311",
        ASSET,
        "ease",
        "the Governing Council expects purchases under the PEPP over the next quarter to be "
        "conducted at a significantly higher pace than during the first months of this year",
        "pace raised within an unchanged envelope",
    ),
    Event(
        "ecb_20210909",
        ASSET,
        "tighten",
        "favourable financing conditions can be maintained with a moderately lower pace of "
        "net asset purchases under the pandemic emergency purchase programme (PEPP) than in "
        "the previous two quarters",
        "pace lowered within an unchanged envelope",
    ),
    Event(
        "ecb_20211216",
        ASSET,
        "tighten",
        "It will discontinue net asset purchases under the PEPP at the end of March 2022.",
        "mixed: PEPP net purchases to end, while APP purchases are raised temporarily to 40 "
        "and 30 billion euro a month and PEPP reinvestment is extended to end-2024",
    ),
    Event(
        "ecb_20220310",
        ASSET,
        "tighten",
        "the Governing Council today revised the purchase schedule for its APP for the "
        "coming months",
        "APP purchases stepped down faster; end in the third quarter conditional on data",
    ),
    Event(
        "ecb_20220609",
        ASSET,
        "tighten",
        "The Governing Council decided to end net asset purchases under its asset purchase "
        "programme (APP) as of 1 July 2022.",
    ),
    Event(
        "ecb_20220721",
        ASSET,
        "ease",
        "approved the Transmission Protection Instrument (TPI)",
        "contingent purchase instrument established; no purchases announced",
    ),
    Event(
        "ecb_20221215",
        ASSET,
        "tighten",
        "From the beginning of March 2023 onwards, the asset purchase programme (APP) "
        "portfolio will decline at a measured and predictable pace",
    ),
    Event(
        "ecb_20230504",
        ASSET,
        "tighten",
        "the Governing Council expects to discontinue the reinvestments under the APP as of "
        "July 2023",
        "conditional: expected",
    ),
    Event(
        "ecb_20230615",
        ASSET,
        "tighten",
        "The Governing Council confirms that it will discontinue the reinvestments under the "
        "asset purchase programme as of July 2023.",
        "confirms: end of APP reinvestment expected on 2023-05-04",
    ),
    Event(
        "ecb_20231214",
        ASSET,
        "tighten",
        "The Governing Council intends to discontinue reinvestments under the PEPP at the "
        "end of 2024.",
    ),
    # -- BoE ---------------------------------------------------------------------------
    Event(
        "boe_20160803",
        ASSET,
        "ease",
        "an expansion of the asset purchase scheme for UK government bonds of £60 billion, "
        "taking the total stock of these asset purchases to £435 billion",
    ),
    Event(
        "boe_20200319",
        ASSET,
        "ease",
        "holdings of UK government bonds and sterling non-financial investment-grade "
        "corporate bonds by £200 billion to a total of £645 billion",
    ),
    Event(
        "boe_20200617",
        ASSET,
        "ease",
        "to increase the target stock of purchased UK government bonds, financed by the "
        "issuance of central bank reserves, by an additional £100 billion",
    ),
    Event(
        "boe_20201104",
        ASSET,
        "ease",
        "to increase the target stock of purchased UK government bonds by an additional £150 "
        "billion",
    ),
    Event(
        "boe_20220202",
        ASSET,
        "tighten",
        "to begin to reduce the stock of UK government bond purchases, financed by the "
        "issuance of central bank reserves, by ceasing to reinvest maturing assets",
    ),
    Event(
        "boe_20220803",
        ASSET,
        "tighten",
        "the Committee is provisionally minded to commence gilt sales shortly after its "
        "September meeting",
        "conditional: subject to a confirmatory vote",
    ),
    Event(
        "boe_20220921",
        ASSET,
        "tighten",
        "voted to begin the sale of UK government bonds held in the Asset Purchase Facility "
        "shortly after this meeting",
        "confirms: gilt sales signalled on 2022-08-03",
    ),
    Event(
        "boe_20230920",
        ASSET,
        "tighten",
        "by £100 billion over the next twelve months, to a total of £658 billion",
        "run-off raised from 80 to 100 billion pounds a year",
    ),
    Event(
        "boe_20250917",
        ASSET,
        "ease",
        "by £70 billion over the next 12 months, to a total of £488 billion",
        "run-off slowed from 100 to 70 billion pounds a year",
    ),
    Event(
        "boe_20260916",
        ASSET,
        "ease",
        "the remaining stock is unwound at an annual average pace of £46 billion by the end "
        "of 2034",
        "mixed: run-off slowed from 70 to an average 46 billion pounds a year, with a "
        "commitment to reduce the stock to zero",
    ),
    # -- BoJ ---------------------------------------------------------------------------
    Event(
        "boj_20151218",
        ASSET,
        "ease",
        "The Bank will establish a new program for purchasing ETFs at an annual pace of "
        "about 300 billion yen",
        "average maturity of JGB purchases also extended",
    ),
    Event(
        "boj_20160729",
        ASSET,
        "ease",
        "The Bank will purchase ETFs so that their amount outstanding will increase at an "
        "annual pace of about 6 trillion yen",
    ),
    Event(
        "boj_20160921",
        YCC,
        "ease",
        'the Bank decided to introduce "QQE with Yield Curve Control"',
    ),
    Event(
        "boj_20180731",
        YCC,
        "tighten",
        "the yields may move upward and downward to some extent mainly depending on "
        "developments in economic activity and prices",
        "symmetric band widened; presented by the Bank as making easing more sustainable",
    ),
    Event(
        "boj_20200316",
        ASSET,
        "ease",
        "to actively purchase ETFs and J-REITs for the time being so that their amounts "
        "outstanding will increase at annual paces with the upper limit of about 12 trillion "
        "yen and about 180 billion yen, respectively",
        "CP and corporate bond purchases also increased",
    ),
    Event(
        "boj_20200427",
        ASSET,
        "ease",
        "The Bank will purchase a necessary amount of JGBs without setting an upper limit",
        "CP and corporate bond purchases also increased",
    ),
    Event(
        "boj_20201218",
        ASSET,
        "ease",
        "The Bank will extend the duration of additional purchases of CP and corporate bonds "
        "by 6 months until the end of September 2021.",
    ),
    Event(
        "boj_20210319",
        YCC,
        "tighten",
        "the Bank will make clear that the range of 10-year Japanese government bond (JGB) "
        "yield fluctuations would be between around plus and minus 0.25 percent from the "
        "target level",
        "mixed: band stated as plus and minus 0.25 (about 0.2 before; presented as a "
        "clarification), and fixed-rate purchase operations for consecutive days introduced "
        "to cap yields",
    ),
    Event(
        "boj_20210618",
        ASSET,
        "ease",
        "The Bank will purchase CP and corporate bonds with an upper limit on the amount "
        "outstanding of about 20 trillion yen in total until the end of March 2022.",
        "additional purchases extended by six months",
    ),
    Event(
        "boj_20211217",
        ASSET,
        "tighten",
        "The Bank will complete its additional purchases of CP and corporate bonds at the "
        "end of March 2022 as scheduled.",
    ),
    Event(
        "boj_20220428",
        YCC,
        "ease",
        "the Bank will offer to purchase 10-year JGBs at 0.25 percent every business day "
        "through fixed-rate purchase operations",
        "defence of the cap strengthened; band unchanged",
    ),
    Event(
        "boj_20221220",
        YCC,
        "tighten",
        "the Bank will expand the range of 10-year JGB yield fluctuations from the target level",
        "symmetric band widened from 0.25 to 0.5 percentage points",
    ),
    Event(
        "boj_20221220",
        ASSET,
        "ease",
        "the amount of monthly JGB purchases will be increased from 7.3 trillion yen to "
        "about 9 trillion yen",
        "announced together with the wider band",
    ),
    Event(
        "boj_20230728",
        YCC,
        "tighten",
        "the Policy Board of the Bank of Japan decided to conduct yield curve control with "
        "greater flexibility",
        "band bounds become references; fixed-rate purchases offered at 1.0 percent",
    ),
    Event(
        "boj_20231031",
        YCC,
        "tighten",
        "the Policy Board of the Bank of Japan decided to further increase the flexibility "
        "in the conduct of yield curve control",
        "upper bound of 1.0 percent becomes a reference",
    ),
    Event(
        "boj_20240319",
        YCC,
        "tighten",
        "Quantitative and Qualitative Monetary Easing (QQE) with Yield Curve Control and the "
        "negative interest rate policy to date have fulfilled their roles",
        "yield curve control ended",
    ),
    Event(
        "boj_20240319",
        ASSET,
        "tighten",
        "The Bank will discontinue purchases of exchange-traded funds (ETFs) and Japan real "
        "estate investment trusts (J-REITs).",
        "JGB purchases kept at broadly the same amount",
    ),
    Event(
        "boj_20240614",
        ASSET,
        "tighten",
        "it would reduce its purchase amount of JGBs thereafter",
        "amounts left to the next meeting",
    ),
    Event(
        "boj_20240731",
        ASSET,
        "tighten",
        "a plan to reduce the amount of its monthly outright purchases of JGBs so that it "
        "will be about 3 trillion yen in January-March 2026",
    ),
    Event(
        "boj_20250617",
        ASSET,
        "tighten",
        "a plan to reduce the amount of its monthly outright purchases of JGBs so that it "
        "will be about 2 trillion yen in January-March 2027",
        "mixed: purchases reduced further, but the quarterly step is halved to about 200 "
        "billion yen from April 2026",
    ),
    Event(
        "boj_20250919",
        ASSET,
        "tighten",
        "The Bank will sell ETFs to the market at a pace of about 330 billion yen per year",
    ),
    Event(
        "boj_20261030",
        ASSET,
        "tighten",
        "set the pace of sales at about 860 billion yen per year",
        "ETF sales raised from about 330 billion yen a year",
    ),
    # -- SNB ---------------------------------------------------------------------------
    Event(
        "snb_20150115",
        FX,
        "tighten",
        "is discontinuing the minimum exchange rate of CHF 1.20 per euro",
        "floor removed; the same statement says the SNB will remain active in the foreign "
        "exchange market if necessary",
    ),
    Event(
        "snb_20200319",
        FX,
        "ease",
        "The SNB is intervening more strongly in the foreign exchange market",
        'the phrase "more strongly" is dropped on 2021-03-25 without comment (not recorded)',
    ),
    Event(
        "snb_20230323",
        FX,
        "tighten",
        "For some quarters now, the focus has been on selling foreign currency.",
        "first statement of foreign currency sales; describes practice already under way. "
        "The sentence is dropped on 2023-12-14 without comment (not recorded)",
    ),
    Event(
        "snb_20260319",
        FX,
        "ease",
        "willingness to intervene in the foreign exchange market has increased",
        "the wording reverts on 2026-09-24 without comment (not recorded)",
    ),
    # -- RBA ---------------------------------------------------------------------------
    Event(
        "rba_20200319",
        YCC,
        "ease",
        "A target for the yield on 3-year Australian Government bonds of around 0.25 per cent.",
    ),
    Event(
        "rba_20200319",
        ASSET,
        "ease",
        "Purchases of Government bonds and semi-government securities across the yield curve "
        "will be conducted",
    ),
    Event(
        "rba_20201103",
        YCC,
        "ease",
        "a reduction in the target for the yield on the 3-year Australian Government bond to "
        "around 0.1 per cent",
    ),
    Event(
        "rba_20201103",
        ASSET,
        "ease",
        "the purchase of $100 billion of government bonds of maturities of around 5 to 10 "
        "years over the next six months",
    ),
    Event(
        "rba_20210202",
        ASSET,
        "ease",
        "to purchase an additional $100 billion of bonds issued by the Australian Government "
        "and states and territories",
    ),
    Event(
        "rba_20210706",
        ASSET,
        "tighten",
        "These purchases will be at the rate of $4 billion a week until at least mid November",
        "mixed: weekly rate cut from 5 to 4 billion dollars, purchases extended beyond September",
    ),
    Event(
        "rba_20210907",
        ASSET,
        "ease",
        "continue the purchases at this rate until at least mid February 2022",
        "purchases at 4 billion dollars a week extended from mid November",
    ),
    Event(
        "rba_20211102",
        YCC,
        "tighten",
        "The decision to discontinue the yield target",
    ),
    Event(
        "rba_20220201",
        ASSET,
        "tighten",
        "decided to cease further purchases under the bond purchase program",
    ),
    Event(
        "rba_20220503",
        ASSET,
        "tighten",
        "the Board does not plan to reinvest the proceeds of maturing government bonds",
        "run-off by not reinvesting",
    ),
    # -- BoC ---------------------------------------------------------------------------
    Event(
        "boc_20200327",
        ASSET,
        "ease",
        "the Bank will begin acquiring Government of Canada securities in the secondary market",
        "commercial paper purchase programme also launched",
    ),
    Event(
        "boc_20200415",
        ASSET,
        "ease",
        "a new Provincial Bond Purchase Program of up to $50 billion",
        "corporate bond purchase programme also announced",
    ),
    Event(
        "boc_20200603",
        ASSET,
        "tighten",
        "the Bank is reducing the frequency of its term repo operations to once per week, "
        "and its program to purchase bankers",
        "minor: frequency of a market-functioning programme reduced; government bond "
        "purchases unchanged",
    ),
    Event(
        "boc_20201028",
        ASSET,
        "tighten",
        "total purchases will be gradually reduced to at least $4 billion a week",
        "mixed: weekly purchases cut from 5 to 4 billion dollars and shifted to longer "
        "maturities; the Bank judged the stimulus at least as large as before",
    ),
    Event(
        "boc_20210421",
        ASSET,
        "tighten",
        "weekly net purchases of Government of Canada bonds will be adjusted to a target of "
        "$3 billion",
    ),
    Event(
        "boc_20210714",
        ASSET,
        "tighten",
        "which is being adjusted to a target pace of $2 billion per week",
    ),
    Event(
        "boc_20211027",
        ASSET,
        "tighten",
        "The Bank is ending quantitative easing (QE) and moving into the reinvestment phase",
    ),
    Event(
        "boc_20220413",
        ASSET,
        "tighten",
        "The Bank is also ending reinvestment and will begin quantitative tightening (QT), "
        "effective April 25.",
    ),
    Event(
        "boc_20250129",
        ASSET,
        "ease",
        "The Bank is also announcing its plan to complete the normalization of its balance "
        "sheet, ending quantitative tightening.",
        "run-off ended; purchases restart for balance-sheet management",
    ),
)


# -- statement text ---------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def statement_sentences(segments: pd.DataFrame) -> dict[str, list[str]]:
    """Sentences of each meeting's decision statement, in document order.

    ``segments`` is ``segments.parquet``; only canonical ``decision_text`` documents are used
    (so Banco de Mexico before May 2018 is Spanish and Bank of Korea before July 2020 is
    absent).
    """
    seg = segments[(segments.doc_role == "decision_text") & segments.canonical]
    seg = seg.sort_values(["meeting_id", "doc_id", "para_idx", "sent_idx"])
    out: dict[str, list[str]] = {}
    for mid, text in zip(seg.meeting_id, seg.text, strict=True):
        out.setdefault(mid, []).append(_norm(text))
    return out


# -- rule pass --------------------------------------------------------------------------------

_SKIP = re.compile(r"purchasing power|purchasing managers|poder adquisitivo", re.IGNORECASE)
RULES: dict[str, re.Pattern[str]] = {
    ASSET: re.compile(
        r"asset purchase|purchase program|net purchases|purchases? (?:of|under)|will purchase"
        r"|bond purchase|securities holdings|holdings of (?:Treasury|securities|government|UK)"
        r"|reinvest|balance sheet (?:normali[sz]ation|reduction)|size of (?:its|the) balance sheet"
        r"|quantitative (?:easing|tightening)|\bQE\b|\bQT\b|roll-?off|run-?off|redemption cap"
        r"|\bAPP\b|\bPEPP\b|Asset Purchase Facility|stock of (?:purchased|UK government|sterling)"
        r"|gilt sales|\bJGBs?\b|\bETFs?\b|J-REIT|G-?SAP|open market (?:purchase|sale|operation)"
        r"|\bOMOs?\b|operation twist|acquir(?:e|ing)|Transmission Protection"
        r"|compras? de (?:valores|activos|bonos|t[ií]tulos)",
        re.IGNORECASE,
    ),
    YCC: re.compile(
        r"yield curve control|yield target|target for the yield|10-year JGB yield"
        r"|target level of (?:a|the) long-term interest rate|3-year (?:Australian|AGS|yield)"
        r"|April 2024 bond|fixed-rate purchase|yield cap",
        re.IGNORECASE,
    ),
    FX: re.compile(
        r"interven|active in the foreign exchange market|minimum exchange rate"
        r"|exchange rate floor|(?:selling|buying|sales of|purchases of) foreign currency"
        r"|foreign exchange (?:purchases|sales|swap)|Comisi[oó]n de Cambios"
        r"|Foreign Exchange Commission|cobertura cambiaria|subastas? de d[oó]lares"
        r"|dollar auctions?",
        re.IGNORECASE,
    ),
}


def candidates(sentences: dict[str, list[str]], meetings: pd.DataFrame) -> pd.DataFrame:
    """Rule-pass proposals: one row per (meeting, field, sentence).

    A sentence is proposed for a field when it matches the field's keywords and does not occur
    verbatim in the previous statement of the same bank (the first statement of a bank has no
    predecessor, so all its matches are proposed). ``meetings`` needs ``meeting_id``, ``bank``
    and ``announcement_date``.
    """
    rows: list[tuple[str, str, str]] = []
    for _, group in meetings.sort_values("announcement_date").groupby("bank", sort=False):
        previous: set[str] = set()
        for mid in group.meeting_id:
            current = sentences.get(mid)
            if current is None:
                continue
            for sent in dict.fromkeys(current):
                if sent in previous or _SKIP.search(sent):
                    continue
                rows += [(mid, f, sent) for f, pat in RULES.items() if pat.search(sent)]
            previous = set(current)
    return pd.DataFrame(rows, columns=["meeting_id", "field", "sentence"])


def review_counts(cand: pd.DataFrame, events: tuple[Event, ...] = EVENTS) -> dict[str, int]:
    """How the curated table relates to the rule pass, at (meeting, field) level."""
    proposed = set(zip(cand.meeting_id, cand.field, strict=True))
    curated = {(e.meeting_id, e.field) for e in events}
    by_key = cand.groupby(["meeting_id", "field"]).sentence.agg(" ".join).to_dict()
    quoted = sum(
        1 for e in events if e.quote and e.quote in by_key.get((e.meeting_id, e.field), "")
    )
    return {
        "candidate_sentences": len(cand),
        "candidate_meeting_fields": len(proposed),
        "accepted": len(proposed & curated),
        "rejected": len(proposed - curated),
        "curated_not_proposed": len(curated - proposed),
        "curated_quote_in_a_candidate_sentence": quoted,
    }


# -- checks and output ------------------------------------------------------------------------


def check(
    events: tuple[Event, ...], sentences: dict[str, list[str]], meeting_ids: set[str]
) -> list[str]:
    """Problems with the curated table; the builder writes nothing if there are any."""
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for e in events:
        key = (e.meeting_id, e.field)
        where = f"{e.meeting_id} {e.field}"
        if e.field not in FIELDS or e.value not in VALUES or e.source not in SOURCES:
            problems.append(f"{where}: bad field, value or source ({e.value!r}, {e.source!r})")
        if key in seen:
            problems.append(f"{where}: more than one event")
        seen.add(key)
        if e.meeting_id not in meeting_ids:
            problems.append(f"{where}: no such meeting")
            continue
        text = sentences.get(e.meeting_id)
        if e.source == "manual":
            if text is not None:
                problems.append(f"{where}: manual entry, but the statement text is in the corpus")
            if not e.note:
                problems.append(f"{where}: manual entry needs a note saying where it comes from")
        elif text is None:
            problems.append(f"{where}: no statement text in the corpus to check the quote")
        elif not e.quote or _norm(e.quote) not in " ".join(text):
            problems.append(f"{where}: quote not found in the statement: {e.quote!r}")
    return problems


def apply(
    decisions: pd.DataFrame,
    sentences: dict[str, list[str]],
    events: tuple[Event, ...] = EVENTS,
) -> tuple[pd.DataFrame, list[str]]:
    """Add the three fields, the flag and the note to ``decisions`` (other columns untouched).

    The flag is False for every meeting without an event, including those whose statement text
    is missing from the corpus (nothing was checked for them).
    """
    problems = check(events, sentences, set(decisions.meeting_id))
    out = decisions.copy()
    for f in FIELDS:
        values = {e.meeting_id: e.value for e in events if e.field == f}
        out[f] = pd.array([values.get(m) for m in out.meeting_id], dtype="str")
    notes: dict[str, list[str]] = {}
    for e in events:
        text = e.note if e.source == "statement" else f"{e.note} [manual, no statement text]"
        if text:
            notes.setdefault(e.meeting_id, []).append(f"{e.field.removesuffix('_change')}: {text}")
    out[NOTE] = pd.array([" | ".join(notes.get(m, [])) or None for m in out.meeting_id], "str")
    out[FLAG] = pd.array(out[list(FIELDS)].notna().any(axis=1).tolist(), dtype="boolean")
    return out, problems


def coverage(decisions: pd.DataFrame) -> pd.DataFrame:
    """Meetings per bank with a non-null value in each field (and with any)."""
    counts = decisions.groupby("bank")[list(FIELDS)].agg(lambda s: int(s.notna().sum()))
    counts["any"] = decisions.groupby("bank")[FLAG].agg(lambda s: int(s.fillna(False).sum()))
    counts["meetings"] = decisions.groupby("bank").size()
    return counts
