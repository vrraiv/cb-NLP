"""Assemble meetings / documents / pressconf_turns parquet from raw files, then report.

Rebuildable from raw alone: each bank's ``discover`` is re-run offline against the saved
calendar pages, every DocRef's raw file is parsed, and the three tables are rewritten. All banks
that have a raw directory are rebuilt together, so a run for one bank never drops another's rows.

Run:  uv run python -m cb_nlp.ingest.banks --bank fed --build-only
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from cb_nlp.ingest.banks.base import BANKS_RAW, BankModule, DocRef, Meeting, Store, sha256_hex
from cb_nlp.paths import PROCESSED

log = logging.getLogger(__name__)

SHORT_TEXT = 500
_BOILERPLATE_RE = re.compile(
    r"Return to text|For media inquiries|Page \d+ of \d+|Last Update:|Skip to (?:main )?content"
    r"|[Cc]ookie|\ufffd|\[email protected\]|Press ?Conference(?: Call)? FINAL|\bFINAL\b"
)

MEETINGS_SCHEMA = pa.schema(
    [
        ("meeting_id", pa.string()),
        ("bank", pa.string()),
        ("start_date", pa.date32()),
        ("decision_date", pa.date32()),
        ("announcement_date", pa.date32()),
        ("unscheduled", pa.bool_()),
        ("calendar_source", pa.string()),
    ]
)
DOCUMENTS_SCHEMA = pa.schema(
    [
        ("doc_id", pa.string()),
        ("meeting_id", pa.string()),
        ("bank", pa.string()),
        ("doc_type", pa.string()),
        ("doc_subtype", pa.string()),
        ("release_date", pa.date32()),
        ("title", pa.string()),
        ("url", pa.string()),
        ("language", pa.string()),
        ("text", pa.string()),
        ("n_chars", pa.int64()),
        ("source_format", pa.string()),
        ("raw_path", pa.string()),
        ("sha256", pa.string()),
        ("parser_version", pa.string()),
        ("flags", pa.string()),  # extension to the plan: comma-separated validation flags
    ]
)
TURNS_SCHEMA = pa.schema(
    [
        ("doc_id", pa.string()),
        ("turn_idx", pa.int64()),
        ("speaker", pa.string()),
        ("role", pa.string()),
        ("text", pa.string()),
    ]
)


@dataclass
class BankBuild:
    code: str
    meetings: list[dict] = field(default_factory=list)
    documents: list[dict] = field(default_factory=list)
    turns: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unfetched: list[DocRef] = field(default_factory=list)  # discovered but no raw file
    parse_errors: list[tuple[DocRef, str]] = field(default_factory=list)
    meeting_objs: list[Meeting] = field(default_factory=list)


def document_flags(
    ref: DocRef, text: str, release: date | None, stated, warnings, announced: date | None = None
) -> list[str]:
    flags = []
    if len(text) < SHORT_TEXT:
        flags.append("short_text")
    if release is None:
        flags.append("no_release_date")
    elif release < ref.meeting_date:
        flags.append("release_before_meeting")
    if stated is not None and stated[1] not in (ref.meeting_date, announced):
        flags.append("date_mismatch")
    if _BOILERPLATE_RE.search(text):
        flags.append("boilerplate")
    if warnings:
        flags.append("parse_warning")
    return flags


def build_bank(mod: BankModule, store: Store, start: date, end: date) -> BankBuild:
    disc = mod.discover(store, start, end)
    out = BankBuild(mod.CODE, notes=list(disc.notes), meeting_objs=disc.meetings)
    for m in disc.meetings:
        out.meetings.append(
            {
                "meeting_id": m.meeting_id,
                "bank": m.bank,
                "start_date": m.start_date,
                "decision_date": m.decision_date,
                "unscheduled": m.unscheduled,
                "announcement_date": m.announcement_date or m.decision_date,
                "calendar_source": m.calendar_source,
            }
        )
    seen: set[str] = set()
    ann = {m.meeting_id: m.announcement_date for m in disc.meetings}
    for ref in disc.refs:
        if ref.doc_id in seen:
            raise ValueError(f"duplicate doc_id {ref.doc_id}")
        seen.add(ref.doc_id)
        raw = store.read(ref.raw_relpath)
        if raw is None:
            out.unfetched.append(ref)
            continue
        try:
            parsed = mod.parse(raw, ref)
        except Exception as e:  # noqa: BLE001  # one bad document must not stop the build
            out.parse_errors.append((ref, f"{type(e).__name__}: {e}"))
            continue
        release = parsed.release_date or ref.release_date
        flags = document_flags(
            ref, parsed.text, release, parsed.stated_dates, parsed.warnings, ann.get(ref.meeting_id)
        )
        out.documents.append(
            {
                "doc_id": ref.doc_id,
                "meeting_id": ref.meeting_id,
                "bank": ref.bank,
                "doc_type": ref.doc_type,
                "doc_subtype": ref.doc_subtype,
                "release_date": release,
                "title": ref.title or parsed.title,
                "url": ref.url,
                "language": ref.language,
                "text": parsed.text,
                "n_chars": len(parsed.text),
                "source_format": ref.source_format,
                "raw_path": f"data/raw/banks/{ref.raw_relpath}",
                "sha256": sha256_hex(raw),
                "parser_version": mod.PARSER_VERSION,
                "flags": ",".join(flags),
            }
        )
        for i, t in enumerate(parsed.turns):
            out.turns.append(
                {
                    "doc_id": ref.doc_id,
                    "turn_idx": i,
                    "speaker": t.speaker,
                    "role": t.role,
                    "text": t.text,
                }
            )
        for w in parsed.warnings:
            out.notes.append(f"{ref.doc_id}: parse warning: {w}")
    return out


def write_tables(builds: list[BankBuild]) -> dict[str, pd.DataFrame]:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    frames = {}
    for name, schema, attr, sort in (
        ("meetings", MEETINGS_SCHEMA, "meetings", ["bank", "decision_date"]),
        ("documents", DOCUMENTS_SCHEMA, "documents", ["bank", "decision_key"]),
        ("pressconf_turns", TURNS_SCHEMA, "turns", ["doc_id", "turn_idx"]),
    ):
        rows = [r for b in builds for r in getattr(b, attr)]
        df = pd.DataFrame(rows, columns=schema.names)
        if name == "documents":
            df["decision_key"] = df["meeting_id"].str[-8:]
            df = df.sort_values(["bank", "decision_key", "doc_subtype"]).drop(
                columns="decision_key"
            )
        else:
            df = df.sort_values(sort)
        df = df.reset_index(drop=True)
        table = pa.Table.from_pandas(df, schema=schema, preserve_index=False)
        pq.write_table(table, PROCESSED / f"{name}.parquet", compression="zstd")
        frames[name] = df
        log.info("wrote %d rows -> %s", len(df), PROCESSED / f"{name}.parquet")
    return frames


# --------------------------------------------------------------------------------------------
# Completeness report
# --------------------------------------------------------------------------------------------


def manifest_failures() -> list[dict]:
    """URLs whose latest manifest record is not a success."""
    path = BANKS_RAW / "manifest.jsonl"
    if not path.exists():
        return []
    last: dict[str, dict] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            last[rec["url"]] = rec
    return [r for r in last.values() if r["status"] != 200 or r.get("error")]


def completeness(mod: BankModule, build: BankBuild, today: date) -> tuple[list[str], list[str]]:
    """(table lines, problem lines) for one bank. Cells: present / needed [expected-empty]."""
    present = {d["doc_id"] for d in build.documents}
    cells: dict[tuple[int, str], dict[str, int]] = defaultdict(lambda: {"ok": 0, "gap": 0, "na": 0})
    problems: list[str] = []
    reasons: dict[str, list[str]] = defaultdict(list)
    from cb_nlp.ingest.banks.base import doc_id

    n_meet: dict[int, int] = defaultdict(int)
    for m in build.meeting_objs:
        y = m.decision_date.year
        n_meet[y] += 1
        for _dt, st in mod.DOC_SUBTYPES:
            did = doc_id(m.bank, st, m.decision_date)
            why = mod.expected_empty(m, st, today)
            c = cells[(y, st)]
            if did in present and why:
                c["ok"] += 1
                problems.append(f"UNEXPECTED PRESENT {did} (declared empty: {why})")
            elif did in present:
                c["ok"] += 1
            elif why:
                c["na"] += 1
                reasons[why].append(did)
            else:
                c["gap"] += 1
                problems.append(f"GAP {did}")
    subtypes = [st for _dt, st in mod.DOC_SUBTYPES]
    lines = [f"[{mod.CODE}] year  mtgs  " + "  ".join(f"{st:>18}" for st in subtypes)]
    tot = {st: {"ok": 0, "gap": 0, "na": 0} for st in subtypes}
    for y in sorted(n_meet):
        parts = []
        for st in subtypes:
            c = cells[(y, st)]
            for k in c:
                tot[st][k] += c[k]
            need = c["ok"] + c["gap"]
            cell = f"{c['ok']}/{need}" + (f" ({c['na']} n/a)" if c["na"] else "")
            parts.append(f"{cell:>18}")
        lines.append(f"[{mod.CODE}] {y}  {n_meet[y]:>4}  " + "  ".join(parts))
    parts = []
    for st in subtypes:
        c = tot[st]
        cell = f"{c['ok']}/{c['ok'] + c['gap']}" + (f" ({c['na']} n/a)" if c["na"] else "")
        parts.append(f"{cell:>18}")
    lines.append(f"[{mod.CODE}] ALL   {sum(n_meet.values()):>4}  " + "  ".join(parts))
    lines.append("  n/a reasons (declared by rule; ids listed when 6 or fewer):")
    for why, ids in sorted(reasons.items(), key=lambda kv: -len(kv[1])):
        lines.append(
            f"    {len(ids):>3} x {why}" + (f": {', '.join(ids)}" if len(ids) <= 6 else "")
        )
    lines.append(
        "  cell = documents found / documents expected; (k n/a) = k meetings declared empty by rule"
    )
    return lines, problems


def report(mods: list[BankModule], builds: list[BankBuild], today: date) -> str:
    out: list[str] = []
    for mod, b in zip(mods, builds, strict=True):
        lines, problems = completeness(mod, b, today)
        out += lines
        out.append("")
        out.append(
            f"[{b.code}] problems: {len(problems)} completeness, "
            f"{len(b.unfetched)} discovered-but-not-fetched, {len(b.parse_errors)} parse errors"
        )
        out += [f"  {p}" for p in problems]
        out += [f"  NOT FETCHED {r.doc_id} {r.url}" for r in b.unfetched]
        out += [f"  PARSE ERROR {r.doc_id}: {e}" for r, e in b.parse_errors]
        flag_counts: dict[str, list[str]] = defaultdict(list)
        for d in b.documents:
            for fl in filter(None, d["flags"].split(",")):
                flag_counts[fl].append(d["doc_id"])
        out.append(f"[{b.code}] document flags:")
        for fl, ids in sorted(flag_counts.items()):
            out.append(f"  {fl}: {len(ids)}  e.g. {', '.join(ids[:6])}")
        if not flag_counts:
            out.append("  none")
        out.append(f"[{b.code}] discovery notes:")
        out += [f"  {n}" for n in b.notes] or ["  none"]
        out.append("")
    fails = manifest_failures()
    out.append(f"manifest: {len(fails)} URL(s) whose latest attempt failed")
    out += [f"  {r['status']} {r['url']} -> {r['error']}" for r in fails]
    return "\n".join(out)
