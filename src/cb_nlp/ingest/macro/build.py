"""Build the processed macro tables from the raw store (offline; no network).

    macro_series, macro_series_roles, macro_observations, macro_releases   (this module)
    meeting_macro                                                          (``meeting_macro.py``)

Only files named ``macro_*.parquet`` / ``meeting_macro.parquet`` are written. Dates are plain
``datetime.date`` objects (object dtype in pandas, date32 in Parquet), like ``meetings.parquet``.

known_from (first public date) per row, in order of preference:
  ``source_release_time``  StatCan headline CPI: the WDS data point ``releaseTime``, accepted only
                           when it is 1-60 days after the period end (older points carry the date
                           of a bulk reload, not a release)
  ``release_calendar``     a row of ``macro_releases``: US = first ALFRED vintage date after the
                           period end (ALFRED page saved in raw); Canada = the headline's release
                           date for that month (all CPI measures come out together)
  ``lag_rule``             period end + ``release_lag_days``; flagged ``known_from_approx``
  ``first_published_clamp`` for back-cast series (CPI-trim/median/common)
  ``own_snapshot``         a later raw snapshot changed the value of an existing period
"""

from __future__ import annotations

import calendar
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from cb_nlp.ingest.macro import bis_cpi, eurostat, fred, oecd, rtd
from cb_nlp.ingest.macro.catalogue import ROLES, SERIES, Role, SeriesSpec
from cb_nlp.ingest.macro.store import MACRO_RAW
from cb_nlp.paths import PROCESSED, ROOT

log = logging.getLogger(__name__)

PLAUSIBLE_RELEASE_DAYS = (1, 60)  # days after period end for a believable release date
US_RELEASE_ANCHOR = {"us.cpi": "CPIAUCSL", "us.pce": "PCEPI"}
CA_ANCHOR = "v41690973"
ALFRED_URL = fred.ALFRED_DOWNLOAD_URL
WDS_CALENDAR_SRC = (
    "https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorByReferencePeriodRange "
    "(data point releaseTime of vector v41690973)"
)


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def period_end(spec: SeriesSpec, start: date) -> date:
    """Last day of the period starting on ``start``: its month, or its quarter."""
    if spec.frequency == "Q":
        k = start.year * 12 + start.month - 1 + 2
        return month_end(date(k // 12, k % 12 + 1, 1))
    return month_end(start)


# --------------------------------------------------------------------------------------------
# timestamps
# --------------------------------------------------------------------------------------------
_FRED_TZ = {
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "EST": "America/New_York",
    "EDT": "America/New_York",
}


def normalise_source_updated(source: str, text: str | None) -> str | None:
    """The three source stamp formats -> ``YYYY-MM-DDTHH:MM:SSZ`` (UTC); None if unparseable.

    fred: ``"Nov 10, 2026 8:12 AM CST"`` (Central); statcan: ``"2026-11-16T08:30"`` (Eastern,
    no zone given); eurostat: ``"2026-12-01T11:00:00+0100"``.
    """
    if not text:
        return None
    try:
        if source == "fred" and re.match(
            r"\d{4}-\d{2}-\d{2} ", text
        ):  # API: 2026-11-10 07:44:02-06
            dt = datetime.strptime(re.sub(r"([+-]\d{2})$", r"\1:00", text), "%Y-%m-%d %H:%M:%S%z")
        elif source == "fred":
            m = re.fullmatch(r"(.+?)\s+([A-Z]{3})", text.strip())
            dt = datetime.strptime(m.group(1), "%b %d, %Y %I:%M %p").replace(
                tzinfo=ZoneInfo(_FRED_TZ[m.group(2)])
            )
        elif source == "statcan":
            dt = datetime.strptime(text, "%Y-%m-%dT%H:%M").replace(
                tzinfo=ZoneInfo("America/Toronto")
            )
        elif source == "eurostat":
            dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z")
        else:
            return None
    except (ValueError, AttributeError, KeyError):
        return None
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------------------------
# raw access
# --------------------------------------------------------------------------------------------
@dataclass
class Snapshot:
    raw_path: str
    retrieved: date
    retrieved_utc: str
    source_updated: str | None
    path: Path


def read_manifest(raw_root: Path = MACRO_RAW) -> list[dict[str, Any]]:
    mf = raw_root / "manifest.jsonl"
    return [json.loads(x) for x in mf.read_text(encoding="utf-8").splitlines() if x.strip()]


def snapshots(
    manifest: list[dict], source: str, kind: str, name: str, repo_root: Path = ROOT
) -> list[Snapshot]:
    """Distinct successful raw files of one request, oldest first (first retrieval of each)."""
    seen: dict[str, Snapshot] = {}
    for r in sorted(manifest, key=lambda r: r["retrieved_at"]):
        if (r["source"], r["kind"], r["name"]) != (source, kind, name) or r.get("error"):
            continue
        rp = r["raw_path"]
        if rp and rp not in seen:
            seen[rp] = Snapshot(
                rp,
                date.fromisoformat(r["retrieved_at"][:10]),
                r["retrieved_at"],
                normalise_source_updated(source, r.get("source_updated")),
                repo_root / rp,
            )
    return list(seen.values())


@dataclass
class Obs:
    period: date
    value: float
    flag: str | None = None
    status: str = "final"
    release_time: str | None = None  # StatCan data point releaseTime, as served


def read_obs(spec: SeriesSpec, snap: Snapshot) -> list[Obs]:
    raw = snap.path.read_bytes()
    out: list[Obs] = []
    if spec.source == "fred":
        for d, v in fred.parse_fredgraph_csv(raw, spec.source_code):
            if v is not None:
                out.append(Obs(date.fromisoformat(d), v))
    elif spec.source == "statcan":
        o = json.loads(raw)[0]["object"]
        for p in o["vectorDataPoint"]:
            if p.get("value") is None:
                continue
            sym = p.get("symbolCode") or 0
            out.append(
                Obs(
                    date.fromisoformat(p["refPer"]),
                    float(p["value"]),
                    str(sym) if sym else None,
                    "final",
                    p.get("releaseTime"),
                )
            )
    elif spec.source == "bis":
        quarterly = spec.frequency == "Q"
        out += [Obs(p, v) for p, v in bis_cpi.parse(raw, spec.raw_key, quarterly)]
    else:
        rows = eurostat.jsonstat_series(json.loads(raw))[spec.raw_key]
        last = max((t for t, v, _ in rows if v is not None), default=None)
        for t, v, f in rows:
            if v is None:
                continue
            status = "final"
            if f == "e":
                status = "flash" if t == last else "estimated"
            elif f == "p":
                status = "provisional"
            out.append(Obs(date.fromisoformat(t + "-01"), float(v), f, status))
    return out


# --------------------------------------------------------------------------------------------
# macro_releases
# --------------------------------------------------------------------------------------------
def us_releases(manifest: list[dict], group: str, repo_root: Path = ROOT) -> list[dict]:
    code = US_RELEASE_ANCHOR[group]
    snaps = snapshots(manifest, "fred", "vintage_dates", code, repo_root)
    if not snaps:
        return []
    snap = snaps[-1]
    vint = [date.fromisoformat(x) for x in fred.parse_vintage_dates(snap.path.read_bytes())]
    obs_snaps = snapshots(manifest, "fred", "observations", code, repo_root)
    periods = (
        sorted({o.period for o in read_obs(_us_spec(code), obs_snaps[-1])}) if obs_snaps else []
    )
    rows, lo, hi = [], *PLAUSIBLE_RELEASE_DAYS
    for p in periods:
        end = month_end(p)
        nxt = next((v for v in vint if v > end), None)
        if nxt is not None and lo <= (nxt - end).days <= hi:
            rows.append(
                {
                    "release_group": group,
                    "period_start": p,
                    "release_kind": "first",
                    "release_date": nxt,
                    "calendar_source": ALFRED_URL.format(id=code),
                    "raw_path": snap.raw_path,
                }
            )
    return rows


def _us_spec(code: str) -> SeriesSpec:
    return next(s for s in SERIES if s.source == "fred" and s.source_code == code)


def ca_releases(manifest: list[dict], repo_root: Path = ROOT) -> list[dict]:
    spec = next(s for s in SERIES if s.source_code == CA_ANCHOR)
    snaps = snapshots(manifest, "statcan", "observations", spec.raw_name, repo_root)
    if not snaps:
        return []
    rows, (lo, hi) = [], PLAUSIBLE_RELEASE_DAYS
    for o in read_obs(spec, snaps[-1]):
        if not o.release_time:
            continue
        rd = date.fromisoformat(o.release_time[:10])
        if lo <= (rd - month_end(o.period)).days <= hi:
            rows.append(
                {
                    "release_group": "ca.cpi",
                    "period_start": o.period,
                    "release_kind": "first",
                    "release_date": rd,
                    "calendar_source": WDS_CALENDAR_SRC,
                    "raw_path": snaps[-1].raw_path,
                }
            )
    return rows


RELEASE_COLS = [
    "release_group",
    "period_start",
    "release_kind",
    "release_date",
    "calendar_source",
    "raw_path",
]


def build_releases(manifest: list[dict], repo_root: Path = ROOT) -> pd.DataFrame:
    # US series carry ALFRED vintages (known_from = realtime_start), so they need no calendar rows.
    rows = ca_releases(manifest, repo_root)
    return pd.DataFrame(rows, columns=RELEASE_COLS)


# --------------------------------------------------------------------------------------------
# macro_observations
# --------------------------------------------------------------------------------------------
OBS_COLS = [
    "series_id",
    "period_start",
    "value",
    "known_from",
    "known_from_basis",
    "is_first_release",
    "is_latest",
    "status",
    "source_flag",
    "base_period",
    "raw_path",
    "flags",
]


def _known_from_first(
    spec: SeriesSpec, o: Obs, rel: dict[tuple[str, date], date]
) -> tuple[date, str, str | None]:
    """(known_from, basis, flag) for a period seen for the first time."""
    end = period_end(spec, o.period)
    lo, hi = PLAUSIBLE_RELEASE_DAYS
    if spec.source_code == CA_ANCHOR and o.release_time:
        rd = date.fromisoformat(o.release_time[:10])
        if lo <= (rd - end).days <= hi:
            kf, basis, flag = rd, "source_release_time", None
            return _clamp(spec, kf, basis, flag)
    rd = rel.get((spec.release_group or "", o.period))
    if rd is not None:
        return _clamp(spec, rd, "release_calendar", None)
    lag = spec.release_lag_days or 30
    return _clamp(spec, end + timedelta(days=lag), "lag_rule", "known_from_approx")


def _clamp(
    spec: SeriesSpec, kf: date, basis: str, flag: str | None
) -> tuple[date, str, str | None]:
    if spec.first_published and kf < spec.first_published:
        return spec.first_published, "first_published_clamp", "known_from_clamped"
    return kf, basis, flag


def build_series_observations(spec: SeriesSpec, snaps: list[Snapshot], rel: dict) -> list[dict]:
    """All vintages of one series from its raw snapshots, oldest first (see module docstring)."""
    vint: dict[date, list[dict]] = {}
    for k, snap in enumerate(snaps):
        for o in read_obs(spec, snap):
            vs = vint.get(o.period)
            if vs is None:
                kf, basis, flag = _known_from_first(spec, o, rel)
                if (
                    k > 0
                ):  # a period new in a later snapshot: calendar date if any, never later than us
                    kf = min(kf, snap.retrieved) if basis == "lag_rule" else kf
                vint[o.period] = [
                    {
                        "series_id": spec.series_id,
                        "period_start": o.period,
                        "value": o.value,
                        "known_from": kf,
                        "known_from_basis": basis,
                        "is_first_release": True if spec.never_revised else None,
                        "is_latest": True,
                        "status": o.status,
                        "source_flag": o.flag,
                        "base_period": spec.base_period,
                        "raw_path": snap.raw_path,
                        "flags": flag,
                    }
                ]
            elif vs[-1]["value"] != o.value:
                vs.append(
                    {
                        "series_id": spec.series_id,
                        "period_start": o.period,
                        "value": o.value,
                        "known_from": snap.retrieved,
                        "known_from_basis": "own_snapshot",
                        "is_first_release": False,
                        "is_latest": True,
                        "status": o.status,
                        "source_flag": o.flag,
                        "base_period": spec.base_period,
                        "raw_path": snap.raw_path,
                        "flags": None,
                    }
                )
                vs[-2]["is_latest"] = False
            else:  # same value: status/flag follow the newest snapshot
                vs[-1]["status"], vs[-1]["source_flag"] = o.status, o.flag
    return [r for vs in vint.values() for r in vs]


def _row(spec, period, value, kf, basis, raw_path, base, first, flags=None) -> dict:
    return {
        "series_id": spec.series_id,
        "period_start": period,
        "value": value,
        "known_from": kf,
        "known_from_basis": basis,
        "is_first_release": first,
        "is_latest": False,
        "status": "final",
        "source_flag": None,
        "base_period": base,
        "raw_path": raw_path,
        "flags": flags,
    }


def _finish(rows: list[dict]) -> list[dict]:
    """Keep only changes per period, order by known_from, mark the newest vintage as latest."""
    out: list[dict] = []
    by_p: dict[date, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (r["period_start"], r["known_from"])):
        vs = by_p.setdefault(r["period_start"], [])
        if vs and vs[-1]["known_from"] == r["known_from"]:
            vs[-1] = r  # same-day duplicate: the later row wins
        elif vs and vs[-1]["value"] == r["value"] and vs[-1]["base_period"] == r["base_period"]:
            continue
        else:
            vs.append(r)
    for vs in by_p.values():
        vs[-1]["is_latest"] = True
        out += vs
    return out


def build_vintage_observations(spec, manifest, repo_root=ROOT):
    """Rows from a real vintage source (ALFRED, ECB RTD, OECD editions); None if no raw exists."""
    if spec.source == "fred":
        names = sorted(
            {
                r["name"]
                for r in manifest
                if (r["source"], r["kind"]) == ("fred", "vintages")
                and r["name"].split("_p")[0] == spec.raw_name
                and not r.get("error")
            }
        )
        snaps = [snapshots(manifest, "fred", "vintages", n, repo_root)[-1] for n in names]
        if not snaps:
            return None
        rows = []
        first_seen: dict[date, date] = {}
        for sn in snaps:
            for o in json.loads(sn.path.read_bytes())["observations"]:
                if o["value"] == ".":
                    continue
                p, kf = date.fromisoformat(o["date"]), date.fromisoformat(o["realtime_start"])
                first_seen[p] = min(first_seen.get(p, kf), kf)
                rows.append(_row(spec, p, float(o["value"]), kf, "alfred", sn.raw_path, None, None))
        hi = PLAUSIBLE_RELEASE_DAYS[1] + 15
        for r in rows:  # first release only where the first vintage really is a release
            p = r["period_start"]
            if r["known_from"] == first_seen[p]:
                gap = (r["known_from"] - month_end(p)).days
                r["is_first_release"] = True if 0 < gap <= hi else None
            else:
                r["is_first_release"] = False
        return _finish(rows)
    if spec.source == "ecb_rtd":
        snaps = snapshots(manifest, "ecb_rtd", "vintages", spec.raw_name, repo_root)
        if not snaps:
            return None
        sn = snaps[-1]
        rows = [
            _row(spec, x.period, x.value, x.vintage, "rtd_vintage", sn.raw_path, x.base, None)
            for x in rtd.parse_rtd(sn.path.read_bytes())[0]
        ]
        return _finish(rows)
    if spec.source == "oecd":
        snaps = snapshots(manifest, "oecd", "vintages", spec.raw_name, repo_root)
        if not snaps:
            return None
        sn = snaps[-1]
        rows = [
            _row(
                spec,
                x.period,
                x.value,
                x.known_from,
                "edition_rule",
                sn.raw_path,
                f"oecd_regime_{x.regime}",
                None,
                "known_from_approx",
            )
            for x in oecd.parse_oecd(sn.path.read_bytes(), spec.raw_key)
        ]
        return _finish(rows)
    return None


def release_lookup(releases: pd.DataFrame) -> dict[tuple[str, date], date]:
    return {
        (g, p): d
        for g, p, d in zip(releases.release_group, releases.period_start, releases.release_date)
    }


def build_observations(
    manifest: list[dict], releases: pd.DataFrame, repo_root: Path = ROOT
) -> pd.DataFrame:
    rel = release_lookup(releases)
    rows: list[dict] = []
    for spec in SERIES:
        vint = build_vintage_observations(spec, manifest, repo_root)
        if vint is not None:
            rows += vint
            continue
        snaps = snapshots(manifest, spec.source, "observations", spec.raw_name, repo_root)
        if not snaps:
            log.warning("no raw snapshot for %s", spec.series_id)
            continue
        rows += build_series_observations(spec, snaps, rel)
    df = pd.DataFrame(rows, columns=OBS_COLS)
    return df.sort_values(["series_id", "period_start", "known_from"], kind="stable").reset_index(
        drop=True
    )


# --------------------------------------------------------------------------------------------
# macro_series / macro_series_roles
# --------------------------------------------------------------------------------------------
SERIES_COLS = [
    "series_id",
    "economy",
    "concept",
    "variant",
    "title",
    "definition",
    "frequency",
    "measure",
    "unit",
    "base_period",
    "seas_adj",
    "annualized",
    "source",
    "source_dataset",
    "source_code",
    "source_url",
    "vintage_support",
    "first_published",
    "release_group",
    "release_lag_days",
    "obs_time_local",
    "tz",
    "counterpart",
    "tenor",
    "up_means",
    "notes",
    "source_updated_utc",
    "last_retrieved_utc",
]


def build_series(manifest: list[dict], repo_root: Path = ROOT) -> pd.DataFrame:
    rows = []
    for s in SERIES:
        kinds = (
            ("vintages", "observations") if s.source in ("ecb_rtd", "oecd") else ("observations",)
        )
        snaps = next(
            (x for k in kinds if (x := snapshots(manifest, s.source, k, s.raw_name, repo_root))), []
        )
        meta = (
            snapshots(manifest, s.source, "metadata", s.raw_name, repo_root)
            if s.source == "fred"
            else []
        )
        stamp = (meta or snaps)[-1].source_updated if (meta or snaps) else None
        t, tz = s.obs_time_tz
        rows.append(
            {
                "series_id": s.series_id,
                "economy": s.economy,
                "concept": s.concept,
                "variant": s.variant,
                "title": s.title,
                "definition": s.definition,
                "frequency": s.frequency,
                "measure": s.measure,
                "unit": s.unit,
                "base_period": s.base_period,
                "seas_adj": s.seas_adj,
                "annualized": False,
                "source": s.source,
                "source_dataset": s.source_dataset,
                "source_code": s.source_code,
                "source_url": s.source_url,
                "vintage_support": s.vintage_support,
                "first_published": s.first_published,
                "release_group": s.release_group,
                "release_lag_days": s.release_lag_days,
                "obs_time_local": t,
                "tz": tz,
                "counterpart": None,
                "tenor": None,
                "up_means": None,
                "notes": s.notes,
                "source_updated_utc": stamp,
                "last_retrieved_utc": snaps[-1].retrieved_utc if snaps else None,
            }
        )
    return pd.DataFrame(rows, columns=SERIES_COLS)


ROLE_COLS = ["series_id", "bank", "role", "valid_from", "valid_to", "citation", "notes"]


def build_roles(roles: tuple[Role, ...] = ROLES) -> pd.DataFrame:
    df = pd.DataFrame([r.__dict__ for r in roles], columns=ROLE_COLS)
    check_role_conflicts(df)
    return df


def check_role_conflicts(df: pd.DataFrame) -> None:
    """A series may not hold two roles for one bank on one date."""
    for (sid, bank), g in df.groupby(["series_id", "bank"]):
        iv = sorted(
            (r.valid_from, date.max if pd.isna(r.valid_to) else r.valid_to, r.role)
            for r in g.itertuples()
        )
        for a, b in pairwise(iv):
            if b[0] <= a[1]:
                raise ValueError(f"{sid}/{bank}: overlapping roles {a[2]} and {b[2]}")


# --------------------------------------------------------------------------------------------
# validation + I/O
# --------------------------------------------------------------------------------------------
def validate(obs: pd.DataFrame, releases: pd.DataFrame, manifest: list[dict]) -> list[str]:
    problems: list[str] = []
    if obs.duplicated(["series_id", "period_start", "known_from"]).any():
        problems.append("duplicate (series_id, period_start, known_from)")
    if (obs.known_from <= obs.period_start).any():
        problems.append("known_from <= period_start")
    for (sid, p), g in obs.groupby(["series_id", "period_start"]):
        if len(g) > 1 and not g.known_from.is_monotonic_increasing:
            problems.append(f"known_from decreasing for {sid} {p}")
            break
    paths = {r["raw_path"] for r in manifest if r.get("raw_path")}
    if not set(obs.raw_path) <= paths:
        problems.append("observation raw_path missing from manifest")
    cal = obs[obs.known_from_basis == "release_calendar"]
    have = set(zip(releases.release_group, releases.period_start))
    sg = {s.series_id: s.release_group for s in SERIES}
    miss = [1 for sid, p in zip(cal.series_id, cal.period_start) if (sg.get(sid), p) not in have]
    if miss:
        problems.append(f"{len(miss)} release_calendar rows without a macro_releases row")
    return problems


def _write(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def build_all(
    *,
    raw_root: Path = MACRO_RAW,
    out_dir: Path = PROCESSED,
    repo_root: Path = ROOT,
    meetings_path: Path | None = None,
) -> dict[str, pd.DataFrame]:
    from cb_nlp.ingest.macro.meeting_macro import build_meeting_macro

    manifest = read_manifest(raw_root)
    releases = build_releases(manifest, repo_root)
    obs = build_observations(manifest, releases, repo_root)
    series, roles = build_series(manifest, repo_root), build_roles()
    problems = validate(obs, releases, manifest)
    if problems:
        raise ValueError("validation failed: " + "; ".join(problems))
    meetings = pd.read_parquet(meetings_path or out_dir / "meetings.parquet")  # read-only
    mm = build_meeting_macro(obs, series, roles, meetings)
    out = {
        "macro_series": series,
        "macro_series_roles": roles,
        "macro_observations": obs,
        "macro_releases": releases,
        "meeting_macro": mm,
    }
    for name, df in out.items():
        _write(df, out_dir / f"{name}.parquet")
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for k, v in build_all().items():
        print(k, len(v))
