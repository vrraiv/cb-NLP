"""BIS central bankers' speeches (https://www.bis.org/cbspeeches/download.htm).

Full-text extract of speeches republished by the BIS since 1996, distributed as a zip
holding one CSV with columns ``url, title, description, date, text, author``.
Use is restricted to noncommercial purposes under the BIS terms and conditions.

Run:  uv run python -m cb_nlp.ingest.bis [--year 2025 ...] [--force]
"""

from __future__ import annotations

import argparse
import logging
import zipfile
from pathlib import Path

import pandas as pd

from cb_nlp.ingest.download import download
from cb_nlp.paths import PROCESSED, RAW

log = logging.getLogger(__name__)

BASE = "https://www.bis.org/pages/download-central-bankers-speeches"
RAW_DIR = RAW / "bis"
OUT = PROCESSED / "bis_speeches.parquet"


def fetch(years: list[int] | None = None, force: bool = False) -> list[Path]:
    """Download the all-years zip, or one zip per requested year."""
    names = [f"speeches-{y}.zip" for y in years] if years else ["speeches.zip"]
    return [download(f"{BASE}/{n}", RAW_DIR / n, force=force) for n in names]


def read_zip(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        (member,) = [m for m in z.namelist() if m.endswith(".csv")]
        with z.open(member) as f:
            return pd.read_csv(f, dtype=str, keep_default_na=False)


def _url_date(url: pd.Series) -> pd.Series:
    """Publication date encoded in BIS review URLs, e.g. ``/review/r250710i.htm`` -> 2025-07-10."""
    code = url.str.extract(r"/r(\d{6})[a-z]*\.(?:htm|pdf)$", expand=False)
    return pd.to_datetime(code, format="%y%m%d", errors="coerce")


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["speech_id"] = df["url"].str.extract(r"/([^/]+)\.(?:htm|pdf)$", expand=False)
    ts = pd.to_datetime(df["date"])
    # ~180 rows carry 22:00/23:00 timestamps: midnight CET/CEST stored as UTC. For these,
    # the next calendar day matches the URL publication date in nearly every case.
    df["date"] = ts.dt.normalize() + pd.to_timedelta((ts.dt.hour >= 22).astype(int), unit="D")
    df["published"] = _url_date(df["url"])

    # A speech dated after the BIS republished it is suspect. Two patterns:
    #  * year typos (e.g. 2027-07-09 for a speech published 2025-07-10, or a 2003 batch
    #    entered as 2004): the gap is roughly a whole number of years, and moving the date
    #    into the publication year lands on or just before the publication date -> fix.
    #  * gaps of days to weeks (texts posted ahead of delivery?) or anything that the
    #    year swap does not resolve -> leave the date alone, flag it as suspect.
    tol = pd.Timedelta(days=1)
    late = df["published"].notna() & (df["date"] > df["published"] + tol)
    swapped = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
    swapped[late] = [
        d.replace(year=p.year) for d, p in zip(df.loc[late, "date"], df.loc[late, "published"])
    ]
    fix = (
        late
        & (df["date"] - df["published"] > pd.Timedelta(days=180))
        & (swapped <= df["published"] + tol)
    )
    df["date_corrected"] = fix
    df["date_suspect"] = late & ~fix
    df.loc[fix, "date"] = swapped[fix]
    log.info(
        "dates: %d year typos corrected, %d flagged as later than BIS publication",
        fix.sum(),
        df["date_suspect"].sum(),
    )

    for col in ("title", "description", "author"):
        df[col] = df[col].str.strip().replace("", pd.NA)
    df["n_chars"] = df["text"].str.len()
    df["duplicate_text"] = df["text"].duplicated(keep="first")

    cols = [
        "speech_id",
        "date",
        "published",
        "author",
        "title",
        "description",
        "url",
        "text",
        "n_chars",
        "date_corrected",
        "date_suspect",
        "duplicate_text",
    ]
    return df[cols].sort_values(["date", "speech_id"]).reset_index(drop=True)


def ingest(years: list[int] | None = None, force: bool = False) -> pd.DataFrame:
    frames = [read_zip(p) for p in fetch(years, force)]
    df = normalize(pd.concat(frames, ignore_index=True).drop_duplicates("url"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out = OUT if not years else OUT.with_stem(f"{OUT.stem}_{min(years)}_{max(years)}")
    df.to_parquet(out, index=False)
    log.info(
        "wrote %d speeches (%s to %s) -> %s",
        len(df),
        df["date"].min().date(),
        df["date"].max().date(),
        out,
    )
    return df


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--year", type=int, nargs="*", help="fetch only these years")
    ap.add_argument("--force", action="store_true", help="re-download even if present")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ingest(args.year, args.force)


if __name__ == "__main__":
    main()
