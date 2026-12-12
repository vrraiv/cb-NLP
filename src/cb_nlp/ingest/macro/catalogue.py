"""Schema-named catalogue: ``macro_series`` rows and ``macro_series_roles`` rows as code.

Naming follows docs/macro_data_schema.md: ``{economy}.{concept}[.{variant}]``, lower-case.
``variant`` may hold several dot-joined tokens (definition, then adjustment, then published-rate
marker or geography), e.g. ``cpix.sa``, ``trim.index``, ``xfe.ea20``: the schema's examples show
only single-token variants, but Canada's CPIX exists as both NSA and SA index and CPI-trim as both
a published y/y rate and an index.

``registry.py`` stays the fetch inventory (what is downloaded from which source); this module
says what each downloaded series *is* in the processed tables and which central-bank role it has.
Everything switchable by the user is a constant or a table at the top of the file.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import partial

ECONOMY_OF_BANK = {
    "fed": "us",
    "ecb": "ea",
    "boj": "jp",
    "rba": "au",
    "boc": "ca",
    "snb": "ch",
    "norges": "no",
    "banxico": "mx",
    "bok": "kr",
    "rbi": "in",
    "boe": "gb",
}
# Banks whose economy has series (meeting_macro covers these only, own economy only). The RBI is
# out: the OECD revisions database has no Indian unemployment and no GDP editions after 2015.
MEETING_MACRO_BANKS = ("fed", "ecb", "boc", "boj", "rba", "boe", "snb", "norges", "banxico", "bok")

# --- switches ------------------------------------------------------------------------------
YOY_FROM_NSA_WHEN_AVAILABLE = True  # y/y of an SA index is left null if an NSA twin exists
MOM_ONLY_FROM_SA = True  # m/m of an NSA/unspecified index is left null (schema rule)
STRICT_SAME_DAY = True  # known_from < announcement_date; ties are flagged either way

FIRST_PUB_CORE_CA = date(2016, 12, 22)  # StatCan first published CPI-trim/median/common

URL_FRED = "https://fred.stlouisfed.org/series/{code}"
URL_STATCAN = "https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid={pid}01"
URL_OECD = (
    "https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES_REVISIONS@DF_STES_REVISIONS,4.0"
)
URL_EUROSTAT = "https://ec.europa.eu/eurostat/databrowser/view/{ds}"
TZ_US, TZ_CA, TZ_EA = "America/New_York", "America/Toronto", "Europe/Luxembourg"


@dataclass(frozen=True)
class SeriesSpec:
    series_id: str
    concept: str
    variant: str | None
    title: str
    definition: str
    measure: str  # index | rate_yoy_pct
    unit: str
    base_period: str | None
    seas_adj: str  # nsa | sa | unspec
    source: str
    source_dataset: str | None
    source_code: str  # FRED id | StatCan vector | Eurostat SDMX key
    raw_name: str  # manifest `name` of the observations file
    raw_key: str | None = None  # Eurostat: "<unit>/<item>/<geo>" inside the JSON-stat file
    release_group: str | None = None
    release_lag_days: int | None = None
    first_published: date | None = None
    never_revised: bool = False  # revision policy guarantees first release == latest value
    vintage_support: str = "snapshots"  # alfred | rtd | oecd_editions | snapshots
    twin: str | None = None  # series_id of the same measure with the other adjustment
    notes: str | None = None
    frequency: str = "M"  # M | Q (a quarter's period_start is its first month)

    @property
    def economy(self) -> str:
        return self.series_id.split(".", 1)[0]

    @property
    def obs_time_tz(self) -> tuple[str, str]:
        if self.source in ("oecd", "bis") and self.raw_key:
            return (None, None)  # multi-economy files with no release time
        return {"us": ("08:30", TZ_US), "ca": ("08:30", TZ_CA), "ea": ("11:00", TZ_EA)}[
            self.economy
        ]

    @property
    def source_url(self) -> str:
        if self.source == "fred":
            return URL_FRED.format(code=self.source_code)
        if self.source == "statcan":
            return URL_STATCAN.format(pid=self.source_dataset.replace("-", "")[:-2])
        if self.source == "ecb_rtd":
            return "https://data.ecb.europa.eu/data/datasets/RTD"
        if self.source == "oecd":
            return f"{URL_OECD}/{self.source_code}"
        if self.source == "bis":
            return f"https://stats.bis.org/api/v1/data/{self.source_dataset}/{self.source_code}"
        return URL_EUROSTAT.format(ds=self.source_dataset)


def _us() -> list[SeriesSpec]:
    cpi = "1982-84"
    out = []
    for sid, code, concept, var, title, defin, adj, never in (
        (
            "us.cpi.headline.sa",
            "CPIAUCSL",
            "cpi.headline",
            "sa",
            "CPI-U all items",
            None,
            "sa",
            False,
        ),
        (
            "us.cpi.headline.nsa",
            "CPIAUCNS",
            "cpi.headline",
            "nsa",
            "CPI-U all items",
            None,
            "nsa",
            True,
        ),
        (
            "us.cpi.core.sa",
            "CPILFESL",
            "cpi.core",
            "sa",
            "CPI-U all items less food and energy",
            None,
            "sa",
            False,
        ),
        (
            "us.cpi.core.nsa",
            "CPILFENS",
            "cpi.core",
            "nsa",
            "CPI-U all items less food and energy",
            None,
            "nsa",
            True,
        ),
    ):
        core = "core" in concept
        out.append(
            SeriesSpec(
                sid,
                concept,
                var,
                f"{title} (BLS via FRED)",
                "All items less food and energy, all urban consumers"
                if core
                else "All items, all urban consumers",
                "index",
                f"index {cpi}=100",
                cpi,
                adj,
                "fred",
                None,
                code,
                code,
                release_group=None,
                vintage_support="alfred",
                release_lag_days=15,
                never_revised=never,
                twin=sid.rsplit(".", 1)[0] + (".nsa" if adj == "sa" else ".sa"),
            )
        )
    out.append(
        SeriesSpec(
            "us.pce.headline",
            "pce.headline",
            None,
            "PCE price index, chain-type (BEA via FRED)",
            "Personal consumption expenditures chain-type price index, all items",
            "index",
            "index 2017=100",
            "2017",
            "sa",
            "fred",
            None,
            "PCEPI",
            "PCEPI",
            release_group=None,
            vintage_support="alfred",
            release_lag_days=31,
            notes="No NSA version is published.",
        )
    )
    out.append(
        SeriesSpec(
            "us.pce.core",
            "pce.core",
            None,
            "PCE price index excl. food and energy (BEA via FRED)",
            "PCE chain-type price index excluding food and energy",
            "index",
            "index 2017=100",
            "2017",
            "sa",
            "fred",
            None,
            "PCEPILFE",
            "PCEPILFE",
            release_group=None,
            vintage_support="alfred",
            release_lag_days=31,
            notes="No NSA version is published.",
        )
    )
    return out


def _ca() -> list[SeriesSpec]:
    grp, lag = "ca.cpi", 23
    S = partial(SeriesSpec, source="statcan", release_group=grp, release_lag_days=lag)
    t_cpi = "18-10-0004-01"
    t_sa = "18-10-0006-01"
    t_core = "18-10-0256-01"
    fp = FIRST_PUB_CORE_CA
    bf = "Back-cast before first publication (2016-12-22), see first_published."
    x8 = "all-items excluding eight of the most volatile components (fruit, vegetables, mortgage interest cost, natural gas, fuel oil, gasoline, inter-city transportation, tobacco) "
    return [
        S(
            "ca.cpi.headline.nsa",
            "cpi.headline",
            "nsa",
            "CPI all-items, Canada",
            "All items, Canada",
            "index",
            "index 2002=100",
            "2002",
            "nsa",
            source_dataset=t_cpi,
            source_code="v41690973",
            raw_name="v41690973",
            never_revised=True,
            twin="ca.cpi.headline.sa",
        ),
        S(
            "ca.cpi.headline.sa",
            "cpi.headline",
            "sa",
            "CPI all-items, Canada, seasonally adjusted",
            "All items, Canada",
            "index",
            "index 2002=100",
            "2002",
            "sa",
            source_dataset=t_sa,
            source_code="v41690914",
            raw_name="v41690914",
            twin="ca.cpi.headline.nsa",
        ),
        S(
            "ca.cpi.core.trim",
            "cpi.core",
            "trim",
            "CPI-trim (12-month rate)",
            "Trimmed mean: excludes CPI components whose monthly price changes lie in the tails of the weighted distribution; published as a 12-month rate",
            "rate_yoy_pct",
            "percent",
            None,
            "unspec",
            source_dataset=t_core,
            source_code="v108785715",
            raw_name="v108785715",
            first_published=fp,
            notes=bf + " Revisable (footnote 2).",
        ),
        S(
            "ca.cpi.core.trim.index",
            "cpi.core",
            "trim.index",
            "CPI-trim (index)",
            "Trimmed mean, index form",
            "index",
            "index 1989-01=100",
            "1989-01",
            "unspec",
            source_dataset=t_core,
            source_code="v1481215116",
            raw_name="v1481215116",
            first_published=fp,
            notes=bf + " Revisable.",
        ),
        S(
            "ca.cpi.core.median",
            "cpi.core",
            "median",
            "CPI-median (12-month rate)",
            "Weighted median: the price change at the 50th percentile of the weighted distribution of monthly changes; published as a 12-month rate",
            "rate_yoy_pct",
            "percent",
            None,
            "unspec",
            source_dataset=t_core,
            source_code="v108785714",
            raw_name="v108785714",
            first_published=fp,
            notes=bf + " Revisable (footnote 2).",
        ),
        S(
            "ca.cpi.core.median.index",
            "cpi.core",
            "median.index",
            "CPI-median (index)",
            "Weighted median, index form",
            "index",
            "index 1989-01=100",
            "1989-01",
            "unspec",
            source_dataset=t_core,
            source_code="v1481215115",
            raw_name="v1481215115",
            first_published=fp,
            notes=bf + " Revisable.",
        ),
        S(
            "ca.cpi.core.cpix.nsa",
            "cpi.core",
            "cpix.nsa",
            "CPIX",
            "CPI "
            + x8
            + "and the effect of indirect-tax changes (StatCan note 2, doc 2301_D63_T9_V1)",
            "index",
            "index (base not stated by the source)",
            None,
            "nsa",
            source_dataset=t_core,
            source_code="v112593702",
            raw_name="v112593702",
            twin="ca.cpi.core.cpix.sa",
            notes="Bank of Canada's focal core measure 2001-2016.",
        ),
        S(
            "ca.cpi.core.cpix.sa",
            "cpi.core",
            "cpix.sa",
            "CPIX, seasonally adjusted",
            "As CPIX, seasonally adjusted",
            "index",
            "index (base not stated by the source)",
            None,
            "sa",
            source_dataset=t_core,
            source_code="v112593705",
            raw_name="v112593705",
            twin="ca.cpi.core.cpix.nsa",
        ),
        S(
            "ca.cpi.core.xfe.sa",
            "cpi.core",
            "xfe.sa",
            "CPI all-items excl. food and energy, seasonally adjusted",
            "All items excluding food and energy (Statistics Canada aggregate; not a Bank of Canada measure)",
            "index",
            "index 2002=100",
            "2002",
            "sa",
            source_dataset=t_sa,
            source_code="v41690924",
            raw_name="v41690924",
        ),
        S(
            "ca.cpi.core.xfet.nsa",
            "cpi.core",
            "xfet.nsa",
            "CPI-XFET",
            "All items excluding food, energy and the effect of indirect taxes",
            "index",
            "index (base not stated by the source)",
            None,
            "nsa",
            source_dataset=t_core,
            source_code="v1675033092",
            raw_name="v1675033092",
            twin="ca.cpi.core.xfet.sa",
        ),
        S(
            "ca.cpi.core.xfet.sa",
            "cpi.core",
            "xfet.sa",
            "CPI-XFET, seasonally adjusted",
            "As CPI-XFET, seasonally adjusted",
            "index",
            "index (base not stated by the source)",
            None,
            "sa",
            source_dataset=t_core,
            source_code="v1675033093",
            raw_name="v1675033093",
            twin="ca.cpi.core.xfet.nsa",
        ),
        S(
            "ca.cpi.headline.xtax.nsa",
            "cpi.headline",
            "xtax.nsa",
            "CPI all-items excl. indirect-tax effect",
            "All items excluding the effect of indirect-tax changes",
            "index",
            "index (base not stated by the source)",
            None,
            "nsa",
            source_dataset=t_core,
            source_code="v112593704",
            raw_name="v112593704",
            twin="ca.cpi.headline.xtax.sa",
        ),
        S(
            "ca.cpi.headline.xtax.sa",
            "cpi.headline",
            "xtax.sa",
            "CPI all-items excl. indirect-tax effect, seasonally adjusted",
            "As above, seasonally adjusted",
            "index",
            "index (base not stated by the source)",
            None,
            "sa",
            source_dataset=t_core,
            source_code="v112593707",
            raw_name="v112593707",
            twin="ca.cpi.headline.xtax.nsa",
        ),
    ]


def _ea() -> list[SeriesSpec]:
    ds = "prc_hicp_minr"
    out: list[SeriesSpec] = []
    items = (
        ("cpi.headline", None, "TOTAL", "HICP all items", "All items HICP (ECOICOP v2 code TOTAL)"),
        (
            "cpi.core",
            "xfe",
            "TOT_X_NRG_FOOD",
            "HICP excl. energy, food, alcohol and tobacco",
            "All items excluding energy, food, alcohol and tobacco (the ECB's usual core)",
        ),
        (
            "cpi.core",
            "xfenp",
            "TOT_X_NRG_FOOD_NP",
            "HICP excl. energy and unprocessed food",
            "All items excluding energy and unprocessed food",
        ),
    )
    common = {
        "source": "eurostat",
        "source_dataset": ds,
        "raw_name": ds,
        "release_group": "ea.hicp",
        "release_lag_days": 4,
        "seas_adj": "nsa",
    }
    for concept, var, item, title, defin in items:
        stem = "ea." + concept + (f".{var}" if var else "")
        for geo, gv in (("EA", None), ("EA20", "ea20")):
            if geo == "EA20" and item == "TOT_X_NRG_FOOD_NP":
                continue
            variant = ".".join(x for x in (var, gv) if x) or None
            sid = stem + (".ea20" if gv else "")
            lab = "euro area, changing composition" if geo == "EA" else "euro area, fixed EA20"
            out.append(
                SeriesSpec(
                    sid,
                    concept,
                    variant,
                    f"{title}, {lab}",
                    defin,
                    "index",
                    "index 2015=100",
                    "2015",
                    source_code=f"M.I15.{item}.{geo}",
                    raw_key=f"I15/{item}/{geo}",
                    **common,
                    notes="Eurostat publishes HICP NSA only. I15 has no 2026-11 value (I25 does).",
                )
            )
            if geo == "EA":
                out.append(
                    SeriesSpec(
                        sid + ".yoy_pub",
                        concept,
                        ".".join(x for x in (var, "yoy_pub") if x),
                        f"{title}, annual rate of change, {lab}",
                        defin + "; Eurostat's published annual rate",
                        "rate_yoy_pct",
                        "percent",
                        None,
                        source_code=f"M.RCH_A.{item}.{geo}",
                        raw_key=f"RCH_A/{item}/{geo}",
                        **common,
                    )
                )
    return out


def _vintage_variants() -> list[SeriesSpec]:
    """Headline series with real vintages from other sources (distinct series, schema variant)."""
    return [
        SeriesSpec(
            "ea.cpi.headline.rtd",
            "cpi.headline",
            "rtd",
            "HICP all items, euro area (moving concept), ECB Real Time Database vintages",
            "All-items HICP, euro area as composed at each vintage (EA11 to EA21)",
            "index",
            "index (base varies by vintage: 2015=100, 2025=100)",
            None,
            "nsa",
            "ecb_rtd",
            "RTD",
            "M.S0.N.P_C_OV.X",
            "M.S0.N.P_C_OV.X",
            vintage_support="rtd",
            notes="Vintages are ECB snapshots at 15:30 CET on the working day before each "
            "Governing Council meeting (8 a year since 2015); known_from is the snapshot date, an "
            "upper bound on the true release date. Index base is per vintage.",
        ),
        SeriesSpec(
            "ca.cpi.headline.nsa.oecd",
            "cpi.headline",
            "nsa.oecd",
            "CPI all items, Canada, OECD revisions database editions",
            "All-items CPI, Canada, as stored in monthly OECD editions",
            "index",
            "index (level regime varies by edition; BASE_PER not reliable)",
            None,
            "nsa",
            "oecd",
            "DSD_STES_REVISIONS@DF_STES_REVISIONS",
            "CAN.M.CP.IX._Z.",
            "CAN.M.CP.IX._Z",
            vintage_support="oecd_editions",
            notes="known_from = first day of the month after the edition month (approximate); "
            "base_period holds a level-regime label (first edition of the regime), not a year.",
        ),
    ]


# OECD revisions database (one file per economy, ``oecd.fetch_stes``): unemployment and real GDP
# as known at each monthly edition, for the macro baseline of the decision models. Frequency as
# served (Switzerland's unemployment is quarterly). CPI is not taken from these files (fetched,
# unused): the OECD stopped updating it for Japan (2021-06), Mexico (2024-07), the euro area,
# Switzerland and Norway (2025-12), in its prices dataflow too; CPI comes from the BIS below.
STES_UNEMP_FREQ = {"ch": "Q"}
_EDITION_NOTE = (
    "known_from = first day of the month after the edition month (approximate); base_period "
    "holds a level-regime label (first edition of the regime), not a year."
)


def _oecd_stes() -> list[SeriesSpec]:
    from cb_nlp.ingest.macro import oecd  # the fetch inventory lives with the fetcher

    out = []
    for econ, area in oecd.STES_AREAS.items():
        common = {
            "source": "oecd",
            "source_dataset": "DSD_STES_REVISIONS@DF_STES_REVISIONS",
            "source_code": oecd.stes_key(area),
            "raw_name": oecd.stes_name(econ),
            "vintage_support": "oecd_editions",
            "notes": _EDITION_NOTE,
        }
        where = f"{area} (EA19 in editions to 2023-03, EA20 from 2023-04)" if econ == "ea" else area
        freq = STES_UNEMP_FREQ.get(econ, "M")
        out.append(
            SeriesSpec(
                series_id=f"{econ}.unemp.rate.stes",
                concept="unemp.rate",
                variant="stes",
                title=f"Unemployment rate, {where}, OECD revisions database editions",
                definition="Unemployed persons as a percentage of the labour force, as stored "
                "in monthly OECD editions",
                measure="rate_pct",
                unit="% of labour force",
                base_period=None,
                seas_adj="unspec",
                raw_key=f"{freq}.UNEMP.PT_LF",
                frequency=freq,
                **common,
            )
        )
        out.append(
            SeriesSpec(
                series_id=f"{econ}.gdp.real.stes",
                concept="gdp.real",
                variant="stes",
                title=f"Gross domestic product, volume, {where}, OECD revisions database editions",
                definition="Real GDP in national currency (volume), as stored in monthly OECD "
                "editions",
                measure="volume",
                unit="national currency, volume (level regime varies by edition)",
                base_period=None,
                seas_adj="unspec",
                raw_key="Q.B1GQ_Q.XDC",
                frequency="Q",
                **common,
            )
        )
    return out


def _bis_cpi() -> list[SeriesSpec]:
    """Headline CPI y/y for the same ten economies (``bis_cpi``): latest values, lag rule."""
    from cb_nlp.ingest.macro import bis_cpi

    return [
        SeriesSpec(
            series_id=f"{econ}.cpi.headline.bis",
            concept="cpi.headline",
            variant="bis",
            title=f"Consumer prices, year-on-year change, {area} (BIS long CPI series)",
            definition="Headline CPI (HICP for the euro area), % change over 12 months, as "
            "compiled by the BIS from national sources",
            measure="rate_yoy_pct",
            unit="% y/y",
            base_period=None,
            seas_adj="nsa",
            source="bis",
            source_dataset=bis_cpi.DATASET,
            source_code=bis_cpi.key(),
            raw_name=bis_cpi.NAME,
            raw_key=area,
            release_lag_days=bis_cpi.RELEASE_LAG_DAYS,
            frequency="Q" if econ in bis_cpi.QUARTERLY else "M",
            notes=f"No vintages: known_from = period end + {bis_cpi.RELEASE_LAG_DAYS} days "
            "(approximate, on the late side)."
            + (" Quarterly: the BIS repeats each quarter over its months." if econ == "au" else ""),
        )
        for econ, area in bis_cpi.AREAS.items()
    ]


SERIES: tuple[SeriesSpec, ...] = tuple(
    _us() + _ca() + _ea() + _vintage_variants() + _oecd_stes() + _bis_cpi()
)
BY_ID = {s.series_id: s for s in SERIES}


@dataclass(frozen=True)
class Role:
    series_id: str
    bank: str
    role: str  # target | preferred_core | watched
    valid_from: date
    valid_to: date | None
    citation: str
    notes: str | None = None


_FOMC = (
    "FOMC, Statement on Longer-Run Goals and Monetary Policy Strategy, 2012-01-25 "
    "(date from docs/macro_data_schema.md; document not fetched)"
)
_BOC_TARGET = (
    "Joint Statement of the Government of Canada and the Bank of Canada on the Renewal "
    "of the Inflation-Control Target, 24 October 2016: target on the 12-month change in "
    "total CPI, 2% midpoint, renewed to 2021-12-31 "
    "https://www.canada.ca/en/department-finance/news/2016/10/"
    "joint-statement-government-canada-bank-canada-renewal-inflation-control-target.html "
    "(fetched 2026-12-05)"
)
_BOC_CPIX = (
    "Statistics Canada, Definitions of the Bank of Canada's preferred measures of core "
    "inflation, note 2: CPIX was the Bank's focal measure of core inflation from 2001 to "
    "2016; excludes eight volatile components and indirect-tax effects "
    "https://www.statcan.gc.ca/en/statistical-programs/document/2301_D63_T9_V1 "
    "(fetched 2026-12-05)"
)
_BOC_NEW = (
    "Joint Statement of 24 October 2016 (above) and Bank of Canada 'Renewal of the "
    "inflation-control target: background information' (bankofcanada.ca, which blocks "
    "this client; wording seen via a search snippet only): from January 2017 the Bank "
    "stops using CPIX as its preferred core and focuses on CPI-trim, CPI-median and "
    "CPI-common (CPI-common is not carried in this catalogue); Statistics Canada began publishing them 2016-12-22. Statistics Canada "
    "doc 2301_D63_T9_V1 names the three as the Bank's preferred measures."
)
_DEFAULT = "Default assigned in stage 2 (no source document checked); the user may change it"


def _roles() -> list[Role]:
    r: list[Role] = []
    d = date
    r.append(Role("us.pce.headline", "fed", "target", d(2012, 1, 25), None, _FOMC))
    r.append(
        Role(
            "us.pce.core",
            "fed",
            "preferred_core",
            d(2012, 1, 25),
            None,
            _DEFAULT,
            "The FOMC does not formally designate a core measure; 'preferred_core' for "
            "core PCE is the coordinator's default. The schema doc proposed 'watched'.",
        )
    )
    for s in ("us.cpi.headline.sa", "us.cpi.headline.nsa", "us.cpi.core.sa", "us.cpi.core.nsa"):
        r.append(
            Role(
                s,
                "fed",
                "watched",
                d(2015, 1, 1),
                None,
                _DEFAULT,
                "valid_from = start of the 2015-2026 sample, not a documented date",
            )
        )
    r.append(
        Role(
            "ca.cpi.headline.nsa",
            "boc",
            "target",
            d(1991, 2, 26),
            None,
            _BOC_TARGET,
            "1991-02-26 is the schema doc's date (not re-verified); the 2016 statement "
            "verified the current definition",
        )
    )
    for s in ("ca.cpi.core.cpix.nsa", "ca.cpi.core.cpix.sa"):
        r.append(
            Role(
                s,
                "boc",
                "preferred_core",
                d(2001, 1, 1),
                d(2016, 12, 31),
                _BOC_CPIX,
                "valid_from month unverified (source says 'from 2001'); valid_to = day "
                "before the January 2017 switch",
            )
        )
    for s in ("trim", "trim.index", "median", "median.index"):
        r.append(
            Role(
                f"ca.cpi.core.{s}",
                "boc",
                "preferred_core",
                d(2017, 1, 1),
                None,
                _BOC_NEW,
                "from January 2017 (first day used as valid_from)",
            )
        )
    r.append(
        Role(
            "ca.cpi.headline.nsa.oecd",
            "boc",
            "target",
            d(1991, 2, 26),
            None,
            _BOC_TARGET,
            "vintage variant of ca.cpi.headline.nsa",
        )
    )
    r.append(
        Role(
            "ea.cpi.headline.rtd",
            "ecb",
            "target",
            d(1999, 1, 1),
            None,
            "ECB monetary policy strategy: price stability defined on the HICP (date from "
            "docs/macro_data_schema.md; document not fetched)",
            "vintage variant of ea.cpi.headline",
        )
    )
    r.append(
        Role(
            "ea.cpi.headline",
            "ecb",
            "target",
            d(1999, 1, 1),
            None,
            "ECB monetary policy strategy: price stability defined on the HICP (date from "
            "docs/macro_data_schema.md; document not fetched)",
        )
    )
    r.append(
        Role(
            "ea.cpi.core.xfe",
            "ecb",
            "watched",
            d(2015, 1, 1),
            None,
            _DEFAULT,
            "valid_from = start of the 2015-2026 sample",
        )
    )
    return r


ROLES: tuple[Role, ...] = tuple(_roles())
