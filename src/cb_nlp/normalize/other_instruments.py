"""Changes to instruments other than the policy rate, per meeting.

Three fields are added to ``policy_decisions``: ``asset_purchase_change``, ``ycc_change`` and
``fx_measure_change``. Each is ``"ease"``, ``"tighten"`` or null (no change announced at that
meeting; a programme that merely continues is null). ``other_instrument_change`` is True when
any of the three is non-null. ``other_instrument_note`` says what the three values cannot, and
``other_instrument_source`` says which text of the meeting the quote was found in.

No data series exists for this, so the values come from two steps:

1. Rule passes that only propose. ``candidates`` reads each meeting's decision statement
   (canonical ``decision_text`` segments): a sentence is a candidate when it names an
   instrument and does not occur verbatim in the same bank's previous statement, so a
   programme restated unchanged proposes nothing. ``wide_candidates`` reads the rest of the
   meeting's text (minutes, press conference, non-canonical statements; not journalists):
   there a sentence must also carry an announcement word, and must not repeat the meeting's
   own statement or the previous meeting's text.
2. ``EVENTS``: the curated table. Every non-null value in the output comes from it, and each
   entry quotes text of that meeting. ``check`` refuses an entry whose quote is not found:
   in the canonical decision statement by default, or in the document named by ``evidence``
   (``doc_subtype/doc_role``, e.g. the ECB President's introductory statement). Words of
   journalists, moderators and unidentified speakers never count. An entry without a quote
   (``source="manual"``) is allowed only for a meeting with no text in the corpus at all.

Conventions used when curating (the value is the direction of the change, not the stance):

- Asset purchases cover outright purchases and sales of securities, reinvestment and run-off.
  Lending facilities, repo operations and swap lines are out of scope, and so are one-off
  open market auctions for liquidity management (RBI).
- Slowing or ending run-off is ``ease``; tapering purchases is ``tighten`` even though
  purchases continue.
- Opposite moves in one field at one meeting (pace cut with a longer horizon, one programme
  ending while another grows): the value follows the pace of purchases or run-off and the note
  starts with ``mixed:``.
- A step is recorded at the meeting that first announces it with a date or an amount, even
  conditionally (note ``conditional:``), and again at the meeting that adopts a conditional
  announcement (note ``confirms:``). Restating a step already decided is null.
- A change to a small part of a programme is recorded with a note starting ``minor:``;
  adjustments to purchase limits or eligibility that the bank calls technical are not recorded.
- Only announcements of that meeting count. Text that recalls an earlier decision, or reports
  another central bank's, is not evidence.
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
SOURCE = "other_instrument_source"
COLUMNS = (*FIELDS, NOTE, SOURCE)
SOURCES = ("statement", "manual")
CANONICAL = "canonical_decision"  # label of a meeting's canonical decision_text


@dataclass(frozen=True)
class Event:
    """One curated change: ``quote`` is verbatim from the meeting's text.

    ``evidence`` is empty when the quote is in the canonical decision statement; otherwise it
    names the document it is in, as ``doc_subtype/doc_role``.
    """

    meeting_id: str
    field: str
    value: str
    quote: str
    note: str = ""
    source: str = "statement"
    evidence: str = ""


EVENTS: tuple[Event, ...] = (
    # -- Fed ---------------------------------------------------------------------------
    Event(
        "fed_20170920",
        ASSET,
        "tighten",
        "In October, the Committee will initiate the balance sheet normalization program",
        "confirms: plan published on 2017-06-14",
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
        "boj_20200522",
        ASSET,
        "ease",
        "until the end of March 2021, it will conduct additional purchases with the upper limit "
        "of the amounts outstanding of 7.5 trillion yen for each asset",
        "additional CP and corporate bond purchases extended by six months",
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
        "first statement of foreign currency sales; describes practice already under way",
    ),
    Event(
        "snb_20260319",
        FX,
        "ease",
        "willingness to intervene in the foreign exchange market has increased",
        "reversed on 2026-09-24",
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
    # -- found outside the canonical decision statement -------------------------------------
    Event(
        "ecb_20150122",
        ASSET,
        "ease",
        "it decided to launch an expanded asset purchase programme, encompassing the existing "
        "purchase programmes for asset-backed securities and covered bonds",
        evidence="statement_qa/pressconf_text",
    ),
    Event(
        "ecb_20151203",
        ASSET,
        "ease",
        "we decided to extend the asset purchase programme (APP)",
        "reinvestment of principal payments also announced",
        evidence="statement_qa/pressconf_text",
    ),
    Event(
        "fed_20170614",
        ASSET,
        "tighten",
        "providing the following additional details regarding the approach the FOMC intends to "
        "use to reduce the Federal Reserve",
        "conditional: run-off plan with caps published; the statement expects it to start "
        "this year, without a date",
        evidence="fomc_minutes/deliberation_text",
    ),
    Event(
        "fed_20190320",
        ASSET,
        "ease",
        "Today we announced that we intend to slow the runoff of our assets starting in May and "
        "to cease runoff entirely in September of this year.",
        "run-off slowed and its end announced; not in the FOMC statement",
        evidence="transcript/pressconf_text",
    ),
    Event(
        "boe_20210505",
        ASSET,
        "tighten",
        "the pace of these continuing purchases could now be slowed somewhat",
        "weekly pace of purchases slowed; target stock unchanged",
        evidence="mp_summary_minutes/deliberation_text",
    ),
    Event(
        "snb_20220616",
        FX,
        "tighten",
        "If the Swiss franc were to weaken, however, we would also consider selling foreign "
        "currency.",
        "foreign currency sales introduced as an option; purchases remain possible if the franc "
        "appreciates excessively",
        evidence="introductory_remarks/pressconf_text",
    ),
    Event(
        "snb_20231214",
        FX,
        "ease",
        "we are no longer focusing on foreign currency sales",
        "ends the focus on foreign currency sales stated on 2023-03-23",
        evidence="introductory_remarks/pressconf_text",
    ),
    Event(
        "rbi_20201009",
        ASSET,
        "ease",
        "it has been decided to conduct open market operations (OMOs) in SDLs as a special case "
        "during the current financial year",
        "state development loans added to open market purchases; auction size also raised",
        evidence="policy_statement/decision_text",
    ),
    Event(
        "rbi_20210407",
        ASSET,
        "ease",
        "we have decided to put in place what is termed as a secondary market G-sec acquisition "
        "programme or G-SAP 1.0",
        evidence="policy_statement/decision_text",
    ),
    Event(
        "rbi_20210604",
        ASSET,
        "ease",
        "It has also been decided to undertake G-SAP 2.0 in Q2:2021-22",
        evidence="policy_statement/decision_text",
    ),
    Event(
        "rbi_20211008",
        ASSET,
        "tighten",
        "the need for undertaking further G-SAP operations at this juncture does not arise",
        "G-SAP purchases stopped; the Reserve Bank says it stays ready to resume them",
        evidence="policy_statement/decision_text",
    ),
    Event(
        "rba_20210706",
        YCC,
        "tighten",
        "the Board decided to retain the April 2024 bond as the target bond, rather than extend "
        "the horizon to the bond with a maturity date of November 2024",
        "target bond not rolled forward, so the horizon of the target shortens; target level "
        "unchanged",
        evidence="minutes/deliberation_text",
    ),
    Event(
        "fed_20200916",
        ASSET,
        "tighten",
        "purchase agency CMBS only as needed to sustain smooth market functioning, rather than "
        "seek to steadily increase agency CMBS holdings",
        "minor: agency CMBS purchases and reinvestment scaled back; Treasury and agency MBS "
        "purchases unchanged",
        evidence="fomc_minutes/deliberation_text",
    ),
    Event(
        "boj_20260616",
        ASSET,
        "ease",
        "From April 2027, the amount of its monthly purchases of JGBs will be about 2 trillion yen",
        "reduction of JGB purchases halted from April 2027; the plan up to March 2027 is kept. "
        "The plan is a separate release, in the corpus only as an attachment to the minutes",
        evidence="minutes/deliberation_text",
    ),
    Event(
        "snb_20260924",
        FX,
        "tighten",
        "An increased willingness to intervene is no longer necessary in the current environment.",
        "reverses the increased willingness to intervene stated on 2026-03-19",
        evidence="summary_of_discussions/deliberation_text",
    ),
)


# -- meeting text -----------------------------------------------------------------------------

_NOT_OFFICIAL = ("journalist", "moderator", "unknown")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def meeting_sentences(segments: pd.DataFrame) -> pd.DataFrame:
    """Every usable sentence of every meeting: ``meeting_id``, ``source``, ``sentence``.

    ``segments`` is ``segments.parquet``. ``source`` is ``CANONICAL`` for canonical
    ``decision_text`` (so Banco de Mexico before May 2018 is Spanish and Bank of Korea before
    July 2020 has none) and ``doc_subtype/doc_role`` for everything else. Press-conference
    turns of journalists, moderators and unidentified speakers are left out.
    """
    seg = segments
    if "speaker_role" in seg.columns:
        seg = seg[~seg.speaker_role.isin(_NOT_OFFICIAL)]
    seg = seg.sort_values(["meeting_id", "doc_id", "para_idx", "sent_idx"])
    canonical = (seg.doc_role == "decision_text") & seg.canonical
    source = (seg.doc_subtype + "/" + seg.doc_role).where(~canonical, CANONICAL)
    return pd.DataFrame(
        {
            "meeting_id": seg.meeting_id.to_numpy(),
            "source": source.to_numpy(),
            "sentence": [_norm(t) for t in seg.text],
        }
    )


def statement_sentences(sentences: pd.DataFrame) -> dict[str, list[str]]:
    """Sentences of each meeting's canonical decision statement, in document order."""
    own = sentences[sentences.source == CANONICAL]
    out: dict[str, list[str]] = {}
    for mid, sent in zip(own.meeting_id, own.sentence, strict=True):
        out.setdefault(mid, []).append(sent)
    return out


# -- rule passes ------------------------------------------------------------------------------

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
        r"|foreign currency (?:sales|purchases)"
        r"|foreign exchange (?:purchases|sales|swap)|Comisi[oó]n de Cambios"
        r"|Foreign Exchange Commission|cobertura cambiaria|subastas? de d[oó]lares"
        r"|dollar auctions?",
        re.IGNORECASE,
    ),
}
# Outside the decision statement an instrument is named all the time; an announcement word is
# required as well.
ANNOUNCE = re.compile(
    r"\b(?:decided|decides|decision|today|announc\w*|agreed|voted|introduc\w*|launch\w*"
    r"|no longer|rather than"
    r"|will (?:purchase|conduct|begin|start|increase|reduce|end|discontinue|extend|expand|buy"
    r"|sell|cease|commence|slow|continue)|would (?:now|also) (?:be|consider))\b",
    re.IGNORECASE,
)


def candidates(statements: dict[str, list[str]], meetings: pd.DataFrame) -> pd.DataFrame:
    """Rule-pass proposals from the decision statements: (meeting, field, sentence) rows.

    A sentence is proposed for a field when it matches the field's keywords and does not occur
    verbatim in the previous statement of the same bank (the first statement of a bank has no
    predecessor, so all its matches are proposed). ``meetings`` needs ``meeting_id``, ``bank``
    and ``announcement_date``.
    """
    rows: list[tuple[str, str, str]] = []
    for _, group in meetings.sort_values("announcement_date").groupby("bank", sort=False):
        previous: set[str] = set()
        for mid in group.meeting_id:
            current = statements.get(mid)
            if current is None:
                continue
            for sent in dict.fromkeys(current):
                if sent in previous or _SKIP.search(sent):
                    continue
                rows += [(mid, f, sent) for f, pat in RULES.items() if pat.search(sent)]
            previous = set(current)
    return pd.DataFrame(rows, columns=["meeting_id", "field", "sentence"])


def wide_candidates(sentences: pd.DataFrame, meetings: pd.DataFrame) -> pd.DataFrame:
    """Rule-pass proposals from the rest of each meeting's text: (meeting, field, source,
    sentence) rows.

    A sentence outside the canonical decision statement is proposed when it matches a field's
    keywords and ``ANNOUNCE``, is not in the meeting's own statement (already covered by
    ``candidates``) and is not in any text of the same bank's previous meeting.
    """
    by_meeting: dict[str, list[tuple[str, str]]] = {}
    for mid, source, sent in zip(
        sentences.meeting_id, sentences.source, sentences.sentence, strict=True
    ):
        by_meeting.setdefault(mid, []).append((source, sent))
    rows: list[tuple[str, str, str, str]] = []
    for _, group in meetings.sort_values("announcement_date").groupby("bank", sort=False):
        previous: set[str] = set()
        for mid in group.meeting_id:
            current = by_meeting.get(mid)
            if current is None:
                continue
            own = {sent for source, sent in current if source == CANONICAL}
            seen: set[str] = set()
            for source, sent in current:
                if source == CANONICAL or sent in own or sent in previous or sent in seen:
                    continue
                seen.add(sent)
                if _SKIP.search(sent) or not ANNOUNCE.search(sent):
                    continue
                rows += [(mid, f, source, sent) for f, pat in RULES.items() if pat.search(sent)]
            previous = {sent for _, sent in current}
    return pd.DataFrame(rows, columns=["meeting_id", "field", "source", "sentence"])


def review_counts(cand: pd.DataFrame, events: tuple[Event, ...]) -> dict[str, int]:
    """How a set of curated events relates to a rule pass, at (meeting, field) level.

    Pass the events that belong to the pass: those quoting the decision statement for
    ``candidates``, the others for ``wide_candidates``. ``other_event`` counts proposals for a
    meeting and field that already has an event from the other pass.
    """
    proposed = set(zip(cand.meeting_id, cand.field, strict=True))
    curated = {(e.meeting_id, e.field) for e in events}
    elsewhere = {(e.meeting_id, e.field) for e in EVENTS} - curated
    by_key = cand.groupby(["meeting_id", "field"]).sentence.agg(" ".join).to_dict()
    quoted = sum(
        1 for e in events if e.quote and e.quote in by_key.get((e.meeting_id, e.field), "")
    )
    return {
        "candidate_sentences": len(cand),
        "candidate_meeting_fields": len(proposed),
        "accepted": len(proposed & curated),
        "other_event": len((proposed - curated) & elsewhere),
        "rejected": len(proposed - curated - elsewhere),
        "curated_not_proposed": len(curated - proposed),
        "curated_quote_in_a_candidate_sentence": quoted,
    }


# -- checks and output ------------------------------------------------------------------------


def _texts(sentences: pd.DataFrame) -> dict[str, dict[str, str]]:
    """meeting -> source -> its sentences joined by a space."""
    out: dict[str, dict[str, str]] = {}
    grouped = sentences.groupby(["meeting_id", "source"], sort=False).sentence.agg(" ".join)
    for (mid, source), text in grouped.items():
        out.setdefault(mid, {})[source] = text
    return out


def locate(event: Event, texts: dict[str, dict[str, str]]) -> str | None:
    """Where the event's quote is: ``CANONICAL``, the event's ``evidence``, or None.

    The decision statement is tried first, so an entry keeps passing if the document it names
    is later made canonical.
    """
    found = texts.get(event.meeting_id, {})
    quote = _norm(event.quote)
    if not quote:
        return None
    if quote in found.get(CANONICAL, ""):
        return CANONICAL
    if event.evidence and quote in found.get(event.evidence, ""):
        return event.evidence
    return None


def check(events: tuple[Event, ...], sentences: pd.DataFrame, meeting_ids: set[str]) -> list[str]:
    """Problems with the curated table; the builder writes nothing if there are any."""
    texts = _texts(sentences)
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
        has_text = e.meeting_id in texts
        if e.source == "manual":
            if has_text:
                problems.append(f"{where}: manual entry, but the meeting has text in the corpus")
            if not e.note:
                problems.append(f"{where}: manual entry needs a note saying where it comes from")
        elif not has_text:
            problems.append(f"{where}: no text in the corpus to check the quote")
        elif locate(e, texts) is None:
            place = e.evidence or "the decision statement"
            problems.append(f"{where}: quote not found in {place}: {e.quote!r}")
    return problems


def apply(
    decisions: pd.DataFrame, sentences: pd.DataFrame, events: tuple[Event, ...] = EVENTS
) -> tuple[pd.DataFrame, list[str]]:
    """Add the three fields, the flag, the note and the source to ``decisions``.

    Other columns are untouched. The flag is False for every meeting without an event,
    including those with no text in the corpus (nothing was checked for them). The source of
    a meeting lists where its quotes were found (``CANONICAL`` or ``doc_subtype/doc_role``).
    """
    problems = check(events, sentences, set(decisions.meeting_id))
    texts = _texts(sentences)
    out = decisions.copy()
    for f in FIELDS:
        values = {e.meeting_id: e.value for e in events if e.field == f}
        out[f] = pd.array([values.get(m) for m in out.meeting_id], dtype="str")
    notes: dict[str, list[str]] = {}
    sources: dict[str, list[str]] = {}
    for e in events:
        manual = e.source == "manual"
        text = f"{e.note} [manual, no text in the corpus]" if manual else e.note
        if text:
            notes.setdefault(e.meeting_id, []).append(f"{e.field.removesuffix('_change')}: {text}")
        found = "manual" if manual else locate(e, texts) or "not found"
        if found not in sources.setdefault(e.meeting_id, []):
            sources[e.meeting_id].append(found)
    out[NOTE] = pd.array([" | ".join(notes.get(m, [])) or None for m in out.meeting_id], "str")
    out[SOURCE] = pd.array([" | ".join(sources.get(m, [])) or None for m in out.meeting_id], "str")
    out[FLAG] = pd.array(out[list(FIELDS)].notna().any(axis=1).tolist(), dtype="boolean")
    return out, problems


def coverage(decisions: pd.DataFrame) -> pd.DataFrame:
    """Meetings per bank with a non-null value in each field (and with any)."""
    counts = decisions.groupby("bank")[list(FIELDS)].agg(lambda s: int(s.notna().sum()))
    counts["any"] = decisions.groupby("bank")[FLAG].agg(lambda s: int(s.fillna(False).sum()))
    counts["meetings"] = decisions.groupby("bank").size()
    return counts
