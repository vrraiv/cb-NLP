"""Series registry: which CPI series are fetched, per economy, and why.

``concept`` is one of ``headline``, ``headline_alt`` (another all-items-type measure, e.g. PCE
or all-items excluding indirect taxes), ``core`` (the measure the central bank cites now),
``core_prior`` (candidate for a measure it cited earlier in 2015-2026) or ``core_alt`` (another
published core-type measure). Only the ``core*`` concepts are in ``CORE_CONCEPTS``.
``measure`` is ``index``, ``yoy`` (official y/y rate as published, percent) or ``mom``.
``sa`` is ``SA``, ``NSA`` (the source says so, or its title pair says so), or ``UNSPEC`` (the
source gives no designation).

Choices that need the user's decision are flagged in ``DECISIONS``.
"""

from __future__ import annotations

from dataclasses import dataclass

CORE_CONCEPTS = ("core", "core_prior", "core_alt")


@dataclass(frozen=True)
class Series:
    economy: str  # US | CA | EA
    source: str  # fred | statcan | eurostat
    code: str  # FRED id | StatCan vector "v<id>" | Eurostat "<dataset>/<unit>/<item>/<geo>"
    name: str
    concept: str
    measure: str
    sa: str
    freq: str = "M"
    note: str = ""


# ------------------------------------------------------------------------------------------
# United States (FRED)
# ------------------------------------------------------------------------------------------
FRED_SERIES: tuple[Series, ...] = (
    Series(
        "US",
        "fred",
        "CPIAUCSL",
        "CPI-U all items",
        "headline",
        "index",
        "SA",
        note="BLS, 1982-84=100",
    ),
    Series(
        "US",
        "fred",
        "CPIAUCNS",
        "CPI-U all items",
        "headline",
        "index",
        "NSA",
        note="BLS, 1982-84=100",
    ),
    Series(
        "US",
        "fred",
        "CPILFESL",
        "CPI-U all items less food and energy",
        "core",
        "index",
        "SA",
        note="BLS core CPI; headline-CPI companion of the Fed's PCE measures",
    ),
    Series(
        "US", "fred", "CPILFENS", "CPI-U all items less food and energy", "core", "index", "NSA"
    ),
    Series(
        "US",
        "fred",
        "PCEPI",
        "PCE price index (chain-type)",
        "headline_alt",
        "index",
        "SA",
        note="BEA; Fed's 2% target variable. Headline concept; no NSA version published",
    ),
    Series(
        "US",
        "fred",
        "PCEPILFE",
        "PCE price index excl. food and energy",
        "core_alt",
        "index",
        "SA",
        note="BEA; the Fed's preferred core measure. No NSA version published",
    ),
)
# FRED publishes no official y/y series for these; y/y is a transformation (units=pc1), not data.

# ------------------------------------------------------------------------------------------
# Canada (Statistics Canada WDS)
# ------------------------------------------------------------------------------------------
STATCAN_CPI_NSA = 18100004  # CPI monthly, NSA, 1914-
STATCAN_CPI_SA = 18100006  # CPI monthly, SA, 1992-
STATCAN_CORE = 18100256  # BoC core measures and related statistics, 1949-
STATCAN_REALTIME = 18100259  # real-time releases of the core measures (metadata only here)

# (productId, coordinate) -> vector verified against getSeriesInfoFromCubePidCoord (2026-12-05).
STATCAN_SERIES: tuple[tuple[int, str, Series], ...] = (
    (
        STATCAN_CPI_NSA,
        "2.2.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v41690973",
            "CPI all-items, Canada",
            "headline",
            "index",
            "NSA",
            note="2002=100",
        ),
    ),
    (
        STATCAN_CPI_SA,
        "1.1.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v41690914",
            "CPI all-items, Canada",
            "headline",
            "index",
            "SA",
            note="2002=100; from 1992",
        ),
    ),
    (
        STATCAN_CPI_SA,
        "1.11.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v41690924",
            "CPI all-items excl. food and energy, Canada",
            "core_alt",
            "index",
            "SA",
            note="StatCan aggregate, NOT a BoC core measure",
        ),
    ),
    (
        STATCAN_CORE,
        "1.3.0.0.0.0.0.0.0.0",
        Series("CA", "statcan", "v108785715", "CPI-trim", "core", "yoy", "UNSPEC", note="y/y %"),
    ),
    (
        STATCAN_CORE,
        "1.11.0.0.0.0.0.0.0.0",
        Series(
            "CA", "statcan", "v1481215116", "CPI-trim", "core", "index", "UNSPEC", note="198901=100"
        ),
    ),
    (
        STATCAN_CORE,
        "1.2.0.0.0.0.0.0.0.0",
        Series("CA", "statcan", "v108785714", "CPI-median", "core", "yoy", "UNSPEC", note="y/y %"),
    ),
    (
        STATCAN_CORE,
        "1.10.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v1481215115",
            "CPI-median",
            "core",
            "index",
            "UNSPEC",
            note="198901=100",
        ),
    ),
    (
        STATCAN_CORE,
        "1.1.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v108785713",
            "CPI-common",
            "core",
            "yoy",
            "UNSPEC",
            note="y/y %; BoC publishes only the y/y rate (factor model), no index",
        ),
    ),
    (
        STATCAN_CORE,
        "1.4.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v112593702",
            "CPI all-items excl. 8 volatile components and indirect-tax effect",
            "core_prior",
            "index",
            "NSA",
            note="candidate for the BoC's pre-2016 CPIX (see DECISIONS)",
        ),
    ),
    (
        STATCAN_CORE,
        "1.7.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v112593705",
            "CPI all-items excl. 8 volatile components and indirect-tax effect",
            "core_prior",
            "index",
            "SA",
            note="candidate for the BoC's pre-2016 CPIX (see DECISIONS)",
        ),
    ),
    (
        STATCAN_CORE,
        "1.5.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v112593703",
            "CPI all-items excl. 8 volatile components",
            "core_prior",
            "index",
            "NSA",
            note="other candidate for CPIX: no indirect-tax adjustment (see DECISIONS)",
        ),
    ),
    (
        STATCAN_CORE,
        "1.8.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v112593706",
            "CPI all-items excl. 8 volatile components",
            "core_prior",
            "index",
            "SA",
            note="other candidate for CPIX (see DECISIONS)",
        ),
    ),
    (
        STATCAN_CORE,
        "1.6.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v112593704",
            "CPI all-items excl. indirect-tax effect",
            "headline_alt",
            "index",
            "NSA",
            note="headline excluding indirect-tax effect; not a core measure",
        ),
    ),
    (
        STATCAN_CORE,
        "1.9.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v112593707",
            "CPI all-items excl. indirect-tax effect",
            "headline_alt",
            "index",
            "SA",
        ),
    ),
    (
        STATCAN_CORE,
        "1.12.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v1675033092",
            "CPI all-items excl. food, energy, indirect taxes",
            "core_alt",
            "index",
            "NSA",
        ),
    ),
    (
        STATCAN_CORE,
        "1.13.0.0.0.0.0.0.0.0",
        Series(
            "CA",
            "statcan",
            "v1675033093",
            "CPI all-items excl. food, energy, indirect taxes",
            "core_alt",
            "index",
            "SA",
        ),
    ),
)
STATCAN_SERIES_LIST = tuple(s for _, _, s in STATCAN_SERIES)

# ------------------------------------------------------------------------------------------
# Euro area (Eurostat)
# ------------------------------------------------------------------------------------------
# prc_hicp_minr (ECOICOP ver. 2, monthly): full history 1996- AND live (frozen legacy datasets
# prc_hicp_midx/manr/mmor end 2025-12). Legacy tables are kept as a pre-ECOICOP-2 snapshot.
EUROSTAT_LIVE = "prc_hicp_minr"
EUROSTAT_LEGACY_INDEX = "prc_hicp_midx"
EUROSTAT_LEGACY_ANNUAL_RATE = "prc_hicp_manr"
EUROSTAT_LEGACY_MONTHLY_RATE = "prc_hicp_mmor"
EA_GEOS = ("EA", "EA20")  # EA = changing composition (primary); EA20 = fixed, sensitivity
HICP_ITEMS_LIVE = (  # (ECOICOP v2 code, name, concept)
    ("TOTAL", "HICP all-items", "headline"),
    ("TOT_X_NRG_FOOD", "HICP excl. energy, food, alcohol and tobacco", "core"),
    ("TOT_X_NRG_FOOD_NP", "HICP excl. energy and unprocessed food", "core_alt"),
)
HICP_ITEMS_LEGACY = (  # same items under the pre-2026 COICOP code for the all-items index
    ("CP00", "HICP all-items", "headline"),
    ("TOT_X_NRG_FOOD", "HICP excl. energy, food, alcohol and tobacco", "core"),
    ("TOT_X_NRG_FOOD_NP", "HICP excl. energy and unprocessed food", "core_alt"),
)
EUROSTAT_LIVE_UNITS = (
    ("I15", "index", "Index, 2015=100"),
    ("I25", "index", "Index, 2025=100"),
    ("RCH_A", "yoy", "Annual rate of change, %"),
    ("RCH_M", "mom", "Monthly rate of change, %"),
)
EUROSTAT_LEGACY = (
    (EUROSTAT_LEGACY_INDEX, (("I15", "index"),)),
    (EUROSTAT_LEGACY_ANNUAL_RATE, (("RCH_A", "yoy"),)),
    (EUROSTAT_LEGACY_MONTHLY_RATE, (("RCH_M", "mom"),)),
)


def eurostat_series() -> tuple[Series, ...]:
    out: list[Series] = []
    for geo in EA_GEOS:
        for item, name, concept in HICP_ITEMS_LIVE:
            for unit, measure, label in EUROSTAT_LIVE_UNITS:
                out.append(
                    Series(
                        "EA",
                        "eurostat",
                        f"{EUROSTAT_LIVE}/{unit}/{item}/{geo}",
                        f"{name} ({geo})",
                        concept,
                        measure,
                        "NSA",
                        note=label,
                    )
                )
    for dataset, units in EUROSTAT_LEGACY:
        for geo in EA_GEOS:
            for item, name, concept in HICP_ITEMS_LEGACY:
                for unit, measure in units:
                    out.append(
                        Series(
                            "EA",
                            "eurostat",
                            f"{dataset}/{unit}/{item}/{geo}",
                            f"{name} ({geo})",
                            concept,
                            measure,
                            "NSA",
                            note="legacy snapshot, ends 2025-12",
                        )
                    )
    return tuple(out)


EUROSTAT_SERIES = eurostat_series()
ALL_SERIES: tuple[Series, ...] = FRED_SERIES + STATCAN_SERIES_LIST + EUROSTAT_SERIES

DECISIONS = {
    "us_core": (
        "CPIAUCSL/CPILFESL (CPI) are the requested pair; PCEPI/PCEPILFE are fetched because "
        "the FOMC target is PCE inflation and its preferred core is core PCE. Which pair is "
        "'the' US measure for the analysis is left to the user."
    ),
    "ea_geo": (
        "Primary geo is EA (changing composition, as the ECB publishes and cites it, i.e. what "
        "the Governing Council saw at each meeting). EA20 (fixed) is fetched as a sensitivity "
        "check. Measured on the stored data, 2015-01..2026-11 (143 months): max |EA - EA20| in "
        "the annual rate is 0.1 pp (one rounding unit; headline 2018-05, core 2023-05), mean "
        "0.007 pp for both; monthly rates the same max and mean 0.003 pp."
    ),
    "ca_cpix": (
        "Which StatCan 18-10-0256 member is the BoC's pre-2016 CPIX is NOT settled by the table "
        "metadata (footnote 8 only lists the eight volatile components; the Bank's CPIX is "
        "believed to also remove indirect-tax effects, i.e. member 4/7, but this was not "
        "confirmed against a Bank of Canada source). Members 4/7 (with indirect-tax adjustment) "
        "and 5/8 (without) are both fetched as candidates; the user should confirm."
    ),
    "ea_sa": "Eurostat publishes HICP NSA only (no SA unit in its HICP datasets); no SA source is fetched.",
}
