"""Policy-rate outcome per meeting: ``policy_rates.parquet`` and ``policy_decisions.parquet``.

``python -m cb_nlp.normalize.policy_decisions`` reads the raw files stored by
``cb_nlp.ingest.macro.policy_rates`` (no network) plus ``meetings.parquet`` and, for the text
cross-check and the tail fill, ``documents.parquet`` (both read only).

Attribution. A change in a bank's daily series takes effect on ``effective_date`` (the first day
with the new value). It belongs to the meeting whose ``announcement_date`` is the latest one
``<= effective_date``, provided the gap is at most ``MAX_LAG_DAYS``; otherwise it is *unmatched*
and reported, never forced onto a neighbour. Levels are chained, not sampled on the announcement
day: a meeting's ``rate_before`` is the level after every earlier event, its ``rate_after`` the
new value of its own change, so a Fed change effective the next day and a BoE change effective
the same day are treated alike.

Regimes. ``REGIMES`` lists, per bank, which rate the series carries and when that definition
changed. A change of definition is a *regime event*, tied by hand to the meeting that announced
it; ``change_bp`` and ``action`` for that meeting come from the table (with the reason), never
from differencing two differently defined rates. Meetings with no policy rate in force (BoJ
before 29 Jan 2016) have null rate, change and action.

``action`` is cut / hold / hike on the bank's main rate (``rate_name``). For the ECB that is the
deposit facility rate; the main refinancing rate is carried in ``mro_*``. For the Fed it is the
midpoint of the target range (BIS), with the bounds from FRED in ``target_*_after``.

Other instruments. ``asset_purchase_change``, ``ycc_change`` and ``fx_measure_change`` are
"ease", "tighten" or null, from the curated table in ``cb_nlp.normalize.other_instruments``
(each entry quotes text of that meeting, checked against ``segments.parquet``);
``other_instrument_change`` is True when any of them is set, ``other_instrument_note`` carries
what the three values cannot, and ``other_instrument_source`` says which text the quote is in.
A bad entry stops the build like a failed reconciliation.
"""

from __future__ import annotations

import itertools
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from cb_nlp.ingest.macro import policy_rates as src
from cb_nlp.ingest.macro.store import MACRO_RAW
from cb_nlp.normalize import other_instruments
from cb_nlp.paths import PROCESSED

log = logging.getLogger(__name__)

PERIOD_START = date(2015, 1, 1)
MAX_LAG_DAYS = 10  # longest observed announcement-to-effect gap is 6 days (ECB)
RATES_OUT = PROCESSED / "policy_rates.parquet"
DECISIONS_OUT = PROCESSED / "policy_decisions.parquet"


@dataclass(frozen=True)
class Obs:
    day: date
    value: float
    source: str


@dataclass(frozen=True)
class Change:
    effective: date
    old: float
    new: float
    after: date | None = field(default=None, compare=False)  # day of the previous observation

    @property
    def bp(self) -> float:
        return round((self.new - self.old) * 100, 1)


@dataclass(frozen=True)
class Regime:
    """One definition of a bank's policy rate, in force from ``start`` (an effective date).

    ``announced`` is the announcement date of the meeting that introduced it (None for the
    regime in force at ``PERIOD_START``); ``action`` / ``change_bp`` are what that meeting is
    recorded as, with ``basis`` saying why.
    """

    rate_name: str
    start: date = date.min
    announced: date | None = None
    action: str | None = None
    change_bp: float | None = None
    basis: str = ""


REGIMES: dict[str, tuple[Regime, ...]] = {
    "fed": (Regime("fed_funds_target_range_midpoint"),),
    "ecb": (Regime("ecb_deposit_facility_rate"),),
    "boj": (
        Regime("none_monetary_base_target"),
        Regime(
            "boj_rate_on_policy_rate_balances",
            date(2016, 2, 16),
            date(2016, 1, 29),
            "cut",
            None,
            "BoJ statement 29 Jan 2016: minus 0.1 percent on policy-rate balances, effective "
            "16 Feb 2016; no policy rate before it, so no change in bp. Action is a judgement.",
        ),
        Regime(
            "boj_short_term_policy_rate_ycc",
            date(2016, 9, 21),
            date(2016, 9, 21),
            "hold",
            0.0,
            "Yield-curve control introduced; short-term policy rate kept at minus 0.1 percent.",
        ),
        Regime(
            "boj_uncollateralised_overnight_call_rate",
            date(2024, 3, 21),
            date(2024, 3, 19),
            "hike",
            None,
            "Negative rate and YCC ended; call rate guided to 0 to 0.1 percent (BIS: midpoint "
            "0.05). Different instruments, so no change in bp.",
        ),
    ),
    "rba": (Regime("rba_cash_rate_target"),),
    "boc": (Regime("boc_overnight_rate_target"),),
    "boe": (Regime("boe_bank_rate"),),
    "snb": (
        Regime("snb_3m_libor_target_range_midpoint"),
        Regime(
            "snb_policy_rate",
            date(2019, 6, 13),
            date(2019, 6, 13),
            "hold",
            0.0,
            "SNB policy rate replaced the 3-month Libor target range at the same level.",
        ),
    ),
    "norges": (Regime("norges_policy_rate_sight_deposit"),),
    "banxico": (Regime("banxico_overnight_interbank_target"),),
    "bok": (Regime("bok_base_rate"),),
    "rbi": (Regime("rbi_policy_repo_rate"),),
}

# Values set by hand from a bank statement where no series has them.
MANUAL_OBS: dict[str, tuple[Obs, ...]] = {
    "boj": (Obs(date(2016, 2, 16), -0.1, "manual:boj_statement_20160129"),),
}


# -- attribution (pure) ----------------------------------------------------------------------


def find_changes(obs: list[Obs]) -> list[Change]:
    """Steps between consecutive observations (0.1bp resolution), dated at the new value."""
    out: list[Change] = []
    for a, b in itertools.pairwise(obs):
        if round((b.value - a.value) * 1000) != 0:
            out.append(Change(b.day, a.value, b.value, a.day))
    return out


def attribute(
    changes: list[Change], meetings: list[tuple[str, date]], max_lag: int = MAX_LAG_DAYS
) -> tuple[dict[str, Change], list[Change]]:
    """Map each change to the latest meeting announced on or before its effective date.

    Returns (meeting_id -> change, unmatched changes). A change with no such meeting within
    ``max_lag`` days is unmatched. Two changes on one meeting raise ``ValueError``.
    """
    ordered = sorted(meetings, key=lambda m: m[1])
    matched: dict[str, Change] = {}
    unmatched: list[Change] = []
    for c in changes:
        prior = [m for m in ordered if m[1] <= c.effective]
        if not prior or (c.effective - prior[-1][1]).days > max_lag:
            unmatched.append(c)
            continue
        mid = prior[-1][0]
        if mid in matched:
            raise ValueError(f"{mid}: two rate changes map to it ({matched[mid]} and {c})")
        matched[mid] = c
    return matched, unmatched


@dataclass
class BankResult:
    rows: list[dict]
    unmatched: list[Change]
    problems: list[str]


def _action(bp: float | None) -> str | None:
    if bp is None:
        return None
    return "hike" if bp > 0 else "cut" if bp < 0 else "hold"


def build_bank(
    bank: str,
    obs: list[Obs],
    meetings: list[tuple[str, date]],
    regimes: tuple[Regime, ...],
    *,
    filled: frozenset[str] = frozenset(),
    max_lag: int = MAX_LAG_DAYS,
) -> BankResult:
    """Decision rows for one bank from its series, plus unmatched changes and reconciliation.

    ``filled`` are meetings whose level was appended from their own statement (covered even
    though the series ends on their announcement day).
    """
    obs = sorted(obs, key=lambda o: o.day)
    meetings = sorted(meetings, key=lambda m: m[1])
    problems: list[str] = []
    before_period = [o for o in obs if o.day < PERIOD_START]
    initial = before_period[-1].value if before_period else None
    last_day = obs[-1].day if obs else date.min

    boundaries = {r.start: r for r in regimes[1:]}
    all_changes = [c for c in find_changes(obs) if c.effective >= PERIOD_START]
    ordinary = [c for c in all_changes if c.effective not in boundaries]
    jumps = {c.effective: c for c in all_changes if c.effective in boundaries}
    matched, unmatched = attribute(ordinary, meetings, max_lag)

    by_announced = {r.announced: r for r in regimes[1:]}
    ids = {ann: mid for mid, ann in meetings}
    for r in regimes[1:]:
        if r.announced not in ids:
            problems.append(f"{bank}: no meeting announced {r.announced} for regime {r.rate_name}")

    def value_at(day: date) -> float | None:
        vals = [o.value for o in obs if o.day <= day]
        return vals[-1] if vals else None

    # (key date, new level) of everything that moves the level before a later meeting
    events: list[tuple[date, float | None]] = [(c.effective, c.new) for c in unmatched]
    events += [(ann, matched[mid].new) for mid, ann in meetings if mid in matched]
    events += [(r.announced, value_at(r.start)) for r in regimes[1:] if r.announced in ids]
    events.sort(key=lambda e: e[0])

    rows: list[dict] = []
    regime = regimes[0]
    for mid, ann in meetings:
        prior = [lvl for key, lvl in events if key < ann]
        before = prior[-1] if prior else initial
        prev_regime = regime
        row = {
            "meeting_id": mid,
            "bank": bank,
            "announcement_date": ann,
            "rate_before": before,
            "effective_date": None,
            "regime_change": False,
            "rate_name_before": None,
            "decision_basis": "series",
        }
        change = matched.get(mid)
        if ann in by_announced:
            if change is not None:
                problems.append(f"{mid}: both a regime event and a rate change")
            regime = by_announced[ann]
            row |= {
                "rate_after": value_at(regime.start),
                "change_bp": regime.change_bp,
                "action": regime.action,
                "effective_date": regime.start,
                "regime_change": True,
                "rate_name_before": prev_regime.rate_name,
                "decision_basis": f"regime_table: {regime.basis}",
            }
        elif (ann >= last_day and mid not in filled) or (
            change is None and any(c.after <= ann < c.effective for c in unmatched if c.after)
        ):
            # the series stops on or before the announcement, or has a gap after it that ends
            # in a change too late to attribute: the outcome is not observed
            row |= {"rate_after": None, "change_bp": None, "action": None}
            row["decision_basis"] = "not covered by the series"
        elif change is not None:
            if before is None or round((change.old - before) * 1000) != 0:
                problems.append(f"{mid}: change starts at {change.old}, chained level {before}")
            row |= {"rate_after": change.new, "change_bp": change.bp}
            row |= {"action": _action(change.bp), "effective_date": change.effective}
        else:
            bp = None if before is None else 0.0
            row |= {"rate_after": before, "change_bp": bp, "action": _action(bp)}
        row["rate_name"] = regime.rate_name
        rows.append(row)

    problems += reconcile(bank, obs, initial, ordinary, jumps, matched, unmatched, rows, events)
    return BankResult(rows, unmatched, problems)


def reconcile(
    bank: str,
    obs: list[Obs],
    initial: float | None,
    ordinary: list[Change],
    jumps: dict[date, Change],
    matched: dict[str, Change],
    unmatched: list[Change],
    rows: list[dict],
    events: list[tuple[date, float | None]],
) -> list[str]:
    """Every change is matched once or listed; the pieces add up to the series' total move.

    ``total = last - first``, where ``first`` is the level at ``PERIOD_START`` (or the first
    value of a series that starts later), must equal the sum over meetings of ``change_bp``
    (non-regime rows) + unmatched changes + jumps at regime boundaries.
    """
    problems: list[str] = []
    if not obs:
        return [f"{bank}: empty series"]
    if len(matched) + len(unmatched) != len(ordinary):
        problems.append(f"{bank}: {len(ordinary)} changes, {len(matched)}+{len(unmatched)} placed")
    in_period = [o for o in obs if o.day >= PERIOD_START]
    first = initial if initial is not None else in_period[0].value
    total = round((obs[-1].value - first) * 100, 1)
    from_rows = sum(r["change_bp"] or 0.0 for r in rows if not r["regime_change"])
    parts = from_rows + sum(c.bp for c in unmatched) + sum(c.bp for c in jumps.values())
    if round(parts - total, 1) != 0:
        problems.append(f"{bank}: series moved {total}bp, attributed pieces sum to {parts}bp")
    if round(from_rows - sum(c.bp for c in matched.values()), 1) != 0:
        problems.append(f"{bank}: meeting rows do not carry every matched change")
    final = events[-1][1] if events else initial
    if final is not None and round((final - obs[-1].value) * 1000) != 0:
        problems.append(f"{bank}: chained level ends at {final}, series at {obs[-1].value}")
    return problems


# -- statement text --------------------------------------------------------------------------

_FRAC = {"¼": 0.25, "½": 0.5, "¾": 0.75}
_NUM = (
    r"(?:minus\s+|(?<![\d/])[-−–]\s?)?"
    r"(?:\d+[- ]\d/\d|\d/\d|\d+(?:\.\d+)? ?[¼½¾]?|[¼½¾]|zero)"
)
_PCT = r"(?:\s?%|\s+per\s?cent|\s+percent|\s+por\s+ciento)"
_LEVEL = re.compile(rf"({_NUM}){_PCT}")
_RANGE = re.compile(rf"({_NUM})(?:{_PCT})?\s+(?:to|and)\s+({_NUM}){_PCT}")
_KEYWORDS = {
    "fed": r"target range for the federal funds rate",
    "ecb": r"deposit facility",
    "boj": r"call rate|negative interest rate|short-term policy interest rate",
    "rba": r"cash rate",
    "boc": r"overnight rate",
    "boe": r"Bank Rate",
    "snb": r"policy rate|three-month Libor",
    "norges": r"policy rate",
    "banxico": r"[Ii]nterbank [Ii]nterest [Rr]ate|Tasa de Inter[ée]s Interbancaria",
    "bok": r"Base Rate",
    "rbi": r"repo rate",
}
_BP_LEVEL = re.compile(r"\b(?:of|at|to) (\d+) basis points")  # RBA 2020-22 states bp levels
_BEFORE, _WINDOW = 60, 200
_VERBS = (
    ("hold", r"unchanged|maintain|keep|kept|leave|left|hold|held|mantener|remain"),
    ("cut", r"lower|reduc|cut|decreas|disminu"),
    ("hike", r"rais|increas|hik|incrementar|aumentar"),
)


def _number(tok: str) -> float:
    tok = tok.replace("minus", "-").replace("−", "-").replace("–", "-").replace("zero", "0")
    tok = re.sub(r"(?<=\d) (?=\d/)", "-", tok.strip())  # "1 1/4" -> "1-1/4"
    tok = re.sub(r"\s", "", tok)
    sign = -1.0 if tok.startswith("-") else 1.0
    tok = tok.lstrip("-")
    extra = 0.0
    if tok and tok[-1] in _FRAC:
        extra, tok = _FRAC[tok[-1]], tok[:-1] or "0"
    if "/" in tok:
        whole, _, frac = tok.rpartition("-")
        n, d = frac.split("/")
        return sign * (float(whole or 0) + int(n) / int(d))
    return sign * (float(tok) + extra)


def stated_levels(bank: str, text: str) -> list[float]:
    """Rate levels (%) stated from ``_BEFORE`` characters before to ``_WINDOW`` after the bank's
    rate keyword.

    Ranges ("1-1/2 to 1-3/4 percent", "0 to 0.1 percent", "between -1.25% and -0.25%") also
    yield their midpoint, since the series carries midpoints for target ranges.
    """
    text = re.sub(r"\s+", " ", text)
    out: list[float] = []
    for m in re.finditer(_KEYWORDS[bank], text):
        win = text[max(m.start() - _BEFORE, 0) : m.end() + _WINDOW]
        for r in _RANGE.finditer(win):
            lo, hi = _number(r.group(1)), _number(r.group(2))
            if "to" in r.group(0) and hi < lo and not r.group(2).lstrip().startswith(("-", "m")):
                continue  # "from 4.40 ... to 4.0": not a range
            out.append(round((lo + hi) / 2, 4))
        out += [_number(x.group(1)) for x in _LEVEL.finditer(win)]
        if bank == "rba":
            out += [int(x.group(1)) / 100 for x in _BP_LEVEL.finditer(win)]
    return list(dict.fromkeys(out))


def _rate_sentence(bank: str, text: str) -> str | None:
    """The first sentence that names the bank's rate."""
    text = re.sub(r"\s+", " ", text)
    m = re.search(_KEYWORDS[bank], text)
    if not m:
        return None
    start = max(text.rfind(". ", 0, m.start()) + 1, 0)
    end = text.find(". ", m.end())
    return text[start : end if end != -1 else len(text)]


_DECIDED = re.compile(rf"\b(?:to|at)\s+({_NUM}){_PCT}")


def decided_level(bank: str, text: str) -> float | None:
    """The level the rate was set to: the last "to X%" / "at X%" in the rate sentence, or the
    midpoint of the range it ends ("to 4 to 4-1/4 percent"), since the series carries
    midpoints for target ranges."""
    sent = _rate_sentence(bank, text) or ""
    found = list(_DECIDED.finditer(sent))
    if not found:
        return None
    last = found[-1]
    for r in _RANGE.finditer(sent):
        lo, hi = _number(r.group(1)), _number(r.group(2))
        between = sent[r.end(1) : r.start(2)]  # " to " for a range, "% to " for "from x% to y%"
        after_from = sent[: r.start()].rstrip().lower().endswith("from")
        if (r.start() <= last.start(1) < r.end() and between.strip() == "to"
                and not after_from and hi > lo):  # fmt: skip
            return round((lo + hi) / 2, 4)
    return _number(last.group(1))


def stated_action(bank: str, text: str) -> str | None:
    """Direction word in the first sentence that names the rate, if exactly one class occurs.

    A rough heuristic (forward guidance in the same sentence misleads it); the level check is
    the stronger one.
    """
    sent = _rate_sentence(bank, text)
    if sent is None:
        return None
    found = [name for name, pat in _VERBS if re.search(pat, sent, re.IGNORECASE)]
    return found[0] if len(found) == 1 else None


def cross_check(decisions: pd.DataFrame, documents: pd.DataFrame) -> pd.DataFrame:
    """Compare each meeting's ``rate_after`` / ``action`` with its statement text.

    ``level``: agree if ``rate_after`` is among the stated levels, disagree if levels are stated
    but not that one, none if no level was found. ``direction``: same idea for the verb.
    Meetings filled from their own statement are marked ``circular``.
    """
    st = documents[documents.doc_type == "statement"]
    texts = st.groupby("meeting_id").agg(
        text=("text", " ".join), stub=("doc_subtype", lambda s: "mp_decision_stub" in set(s))
    )
    rows = []
    for d in decisions.itertuples():
        if d.meeting_id not in texts.index or pd.isna(d.rate_after):
            continue
        text = texts.at[d.meeting_id, "text"]
        levels = stated_levels(d.bank, text)
        verb = stated_action(d.bank, text)
        hit = any(abs(x - d.rate_after) < 1e-6 for x in levels)
        rows.append(
            {
                "meeting_id": d.meeting_id,
                "bank": d.bank,
                "action": d.action,
                "rate_after": d.rate_after,
                "stated_levels": levels,
                "stated_action": verb,
                "level": "agree" if hit else "disagree" if levels else "none",
                "direction": "none" if verb is None else "agree" if verb == d.action else "differ",
                "circular": str(d.decision_basis).startswith("series+statement"),
                "bok_stub": bool(texts.at[d.meeting_id, "stub"]),
            }
        )
    return pd.DataFrame(rows)


# -- loading ---------------------------------------------------------------------------------


def latest_raw(source: str, kind: str, name: str, ext: str, root: Path = MACRO_RAW) -> Path:
    files = sorted((root / source / kind / name).glob(f"*.{ext}"))
    if not files:
        raise FileNotFoundError(f"no raw file for {source}/{kind}/{name}; run the fetcher first")
    return files[-1]


def _obs(pairs: list[tuple[date, float | None]], source: str) -> list[Obs]:
    return [Obs(d, v, source) for d, v in pairs if v is not None]


def load_series(root: Path = MACRO_RAW) -> tuple[dict[str, list[Obs]], dict[str, list[Obs]]]:
    """(main series per bank, secondary series by rate name) from the latest raw files."""
    main: dict[str, list[Obs]] = {}
    for bank, area in src.BIS_AREAS.items():
        if bank == "ecb":
            continue
        raw = latest_raw(src.BIS, src.BIS_KIND, area, "csv", root).read_bytes()
        pairs, _ = src.parse_bis(raw, area)
        main[bank] = _obs(pairs, f"bis:WS_CBPOL/D.{area}") + list(MANUAL_OBS.get(bank, ()))
        main[bank].sort(key=lambda o: o.day)

    def ecb(name: str) -> list[Obs]:
        raw = latest_raw(src.ECB_FM, src.ECB_KIND, name, "csv", root).read_bytes()
        return _obs(src.parse_ecb_fm(raw, name), f"ecb:FM.D.U2.EUR.4F.KR.{name}.LEV")

    main["ecb"] = ecb("DFR")
    extra = {"ecb_main_refinancing_rate": ecb("MRR_FR")}
    for code, name in zip(src.FRED_CODES, ("lower", "upper"), strict=True):
        try:
            raw = latest_raw("fred", src.FRED_KIND, code, "json", root).read_bytes()
        except FileNotFoundError:
            log.warning("no %s: Fed target bounds left null", code)
            continue
        extra[f"fed_funds_target_{name}"] = _obs(src.parse_fred_observations(raw), f"fred:{code}")

    # RBI: bank-published levels, each dated by its retrieval, where BIS stops before them.
    # Every stored snapshot counts (the store is write-once), so a level seen the day after a
    # meeting stays attributable however late the builder is re-run.
    bis_end = main["rbi"][-1].day
    for page in sorted((root / src.RBI / src.RBI_KIND / src.RBI_NAME).glob("*.html")):
        day = datetime.strptime(page.name[:8], "%Y%m%d").date()
        if day > bis_end and day > main["rbi"][-1].day:
            value = src.parse_rbi_current(page.read_bytes())
            main["rbi"].append(Obs(day, value, "rbi:homepage_current_rates"))
    return main, extra


def tail_fill(
    bank: str, obs: list[Obs], meetings: list[tuple[str, date]], documents: pd.DataFrame
) -> tuple[list[Obs], frozenset[str]]:
    """For meetings announced on or after the series' last day, take the level from the
    meeting's own statement, when it states both a direction and a level after the keyword.

    Used only where the series lags (it makes the text cross-check circular for those rows).
    """
    filled: set[str] = set()
    st = documents[(documents.doc_type == "statement") & (documents.bank == bank)]
    for mid, ann in sorted(meetings, key=lambda m: m[1]):
        if not obs or ann < obs[-1].day:
            continue
        text = " ".join(st[st.meeting_id == mid].text)
        level = decided_level(bank, text)
        if level is None or stated_action(bank, text) is None:
            continue
        obs = [*obs, Obs(ann, level, f"statement_text:{mid}")]
        filled.add(mid)
    return obs, frozenset(filled)


# -- tables ----------------------------------------------------------------------------------


def rates_table(main: dict[str, list[Obs]], extra: dict[str, list[Obs]]) -> pd.DataFrame:
    rows = []
    for bank, obs in main.items():
        regimes = REGIMES[bank]
        for o in obs:
            name = [r.rate_name for r in regimes if r.start <= o.day][-1]
            rows.append((bank, name, o.day, o.value, o.source))
    for name, obs in extra.items():
        rows += [(name.split("_")[0], name, o.day, o.value, o.source) for o in obs]
    df = pd.DataFrame(rows, columns=["bank", "rate_name", "date", "value", "source"])
    return df.sort_values(["bank", "rate_name", "date"], ignore_index=True)


COLUMNS = [
    "meeting_id",
    "bank",
    "announcement_date",
    "rate_name",
    "rate_before",
    "rate_after",
    "change_bp",
    "action",
    "effective_date",
    "regime_change",
    "rate_name_before",
    "decision_basis",
    "mro_before",
    "mro_after",
    "mro_change_bp",
    "target_lower_after",
    "target_upper_after",
    "other_instrument_change",
    *other_instruments.COLUMNS,
]


def _note_basis(rows: list[dict], obs: list[Obs], filled: frozenset[str]) -> None:
    """Say on the row when its level did not come from the BIS / ECB series."""
    other = {o.day: o.source for o in obs if not o.source.startswith(("bis", "ecb"))}
    for r in rows:
        in_force = [o.source for o in obs if o.day <= r["announcement_date"]]
        if r["meeting_id"] in filled:
            r["decision_basis"] = "series+statement text (series ends before the meeting)"
        elif r["regime_change"] or r["rate_after"] is None:
            continue
        elif r["effective_date"] in other:
            source = other[r["effective_date"]]
            r["decision_basis"] += f"; effective date inferred (level from {source})"
        elif in_force and not in_force[-1].startswith(("bis", "ecb")):
            r["decision_basis"] = f"level from {in_force[-1]}, not a series"


def build(
    meetings: pd.DataFrame,
    documents: pd.DataFrame,
    root: Path = MACRO_RAW,
    segments: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, list[Change]], list[str]]:
    """(policy_rates, policy_decisions, unmatched changes by series, problems).

    ``segments`` (``segments.parquet``) supplies the meeting text that the other-instrument
    events are checked against; without it those columns are left null (not assessed).
    """
    main, extra = load_series(root)
    unmatched: dict[str, list[Change]] = {}
    problems: list[str] = []
    rows: list[dict] = []
    for bank, regimes in REGIMES.items():
        m = meetings[meetings.bank == bank]
        pairs = list(zip(m.meeting_id, m.announcement_date, strict=True))
        main[bank], filled = tail_fill(bank, main[bank], pairs, documents)
        res = build_bank(bank, main[bank], pairs, regimes, filled=filled)
        _note_basis(res.rows, main[bank], filled)
        by_id = {r["meeting_id"]: r for r in res.rows}
        for name, obs in extra.items():
            if not name.startswith(bank + "_"):
                continue
            sec = build_bank(bank, obs, pairs, (Regime(name),))
            problems += sec.problems
            if sec.unmatched:
                unmatched[name] = sec.unmatched
            for s in sec.rows:
                r = by_id[s["meeting_id"]]
                if name == "ecb_main_refinancing_rate":
                    r["mro_before"], r["mro_after"] = s["rate_before"], s["rate_after"]
                    r["mro_change_bp"] = s["change_bp"]
                else:
                    r[f"target_{name.rsplit('_', 1)[1]}_after"] = s["rate_after"]
        if bank == "fed":
            for r in res.rows:
                lo, hi = r.get("target_lower_after"), r.get("target_upper_after")
                if None in (lo, hi, r["rate_after"]):
                    continue
                if round(((lo + hi) / 2 - r["rate_after"]) * 1000) != 0:
                    problems.append(f"{r['meeting_id']}: BIS midpoint != FRED range {lo}-{hi}")
        rows += res.rows
        problems += res.problems
        if res.unmatched:
            unmatched[regimes[-1].rate_name] = res.unmatched
    dec = pd.DataFrame(rows).reindex(columns=COLUMNS)
    dec["other_instrument_change"] = pd.array([pd.NA] * len(dec), dtype="boolean")
    for col in other_instruments.COLUMNS:
        dec[col] = pd.array([None] * len(dec), dtype="str")
    if segments is not None:
        dec, bad = other_instruments.apply(dec, other_instruments.meeting_sentences(segments))
        dec = dec.reindex(columns=COLUMNS)
        problems += bad
    order = {mid: i for i, mid in enumerate(meetings.meeting_id)}
    dec = dec.sort_values("meeting_id", key=lambda s: s.map(order), ignore_index=True)
    if list(dec.meeting_id) != list(meetings.meeting_id):
        problems.append("policy_decisions is not one row per meeting")
    return rates_table(main, extra), dec, unmatched, problems


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    meetings = pd.read_parquet(PROCESSED / "meetings.parquet")
    documents = pd.read_parquet(
        PROCESSED / "documents.parquet",
        columns=["meeting_id", "bank", "doc_type", "doc_subtype", "text"],
    )
    segments = pd.read_parquet(
        PROCESSED / "segments.parquet",
        columns=[
            "meeting_id",
            "doc_id",
            "doc_subtype",
            "doc_role",
            "canonical",
            "speaker_role",
            "para_idx",
            "sent_idx",
            "text",
        ],
    )
    rates, dec, unmatched, problems = build(meetings, documents, segments=segments)
    for name, changes in unmatched.items():
        for c in changes:
            print(f"UNMATCHED {name}: {c.effective} {c.old} -> {c.new} ({c.bp:+}bp)")
    for p in problems:
        print("PROBLEM", p)
    if problems:
        print("reconciliation or other-instrument check failed; tables not written")
        return 1
    rates.to_parquet(RATES_OUT, index=False)
    dec.to_parquet(DECISIONS_OUT, index=False)
    print(dec.groupby("bank").action.value_counts(dropna=False).unstack(fill_value=0))
    chk = cross_check(dec, documents)
    print(chk.groupby("bank")[["level", "direction"]].agg(lambda s: s.value_counts().to_dict()))
    oi = other_instruments
    sentences = oi.meeting_sentences(segments)
    print(oi.coverage(dec))
    print(dec[oi.SOURCE].str.split(" | ", regex=False).explode().value_counts())
    own = tuple(e for e in oi.EVENTS if not e.evidence)
    wide = tuple(e for e in oi.EVENTS if e.evidence)
    print(
        "statements:",
        oi.review_counts(oi.candidates(oi.statement_sentences(sentences), meetings), own),
    )
    print("other text:", oi.review_counts(oi.wide_candidates(sentences, meetings), wide))
    no_text = set(dec.meeting_id) - set(sentences.meeting_id)
    no_statement = set(dec.meeting_id) - set(oi.statement_sentences(sentences)) - no_text
    print(
        f"{len(no_text)} meetings without any text, {len(no_statement)} without a canonical "
        "decision statement (rule pass on other text only)"
    )
    print(f"wrote {RATES_OUT.name} ({len(rates)} rows), {DECISIONS_OUT.name} ({len(dec)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
