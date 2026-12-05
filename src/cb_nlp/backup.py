"""Back up ``data/raw`` to the folder named by ``backup_dir`` in ``.env`` (e.g. OneDrive).

    uv run python -m cb_nlp.backup            # copy new or changed files, write the manifest
    uv run python -m cb_nlp.backup --dry-run  # list what would be copied

Layout, matching the other repos' plain-copy backups::

    <backup_dir>/cb-NLP/data/raw/...
    <backup_dir>/cb-NLP/backup_manifest.json   (date, git commit, size and sha256 per file)

Raw files are write-once, so only new or changed files are copied (size or mtime differs).
Nothing is ever deleted from the backup. Every file is checksummed against the source before
the manifest is written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from cb_nlp.paths import RAW, ROOT

NAME = "cb-NLP"


def backup_dir(env_path: Path = ROOT / ".env") -> Path:
    """The ``backup_dir`` entry of ``.env``."""
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "backup_dir":
                value = value.strip().strip("\"'")
                if value:
                    return Path(value)
    raise SystemExit("backup_dir is not set in .env")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    return out.stdout.strip() or None


def _needs_copy(src: Path, dst: Path) -> bool:
    if not dst.exists():
        return True
    a, b = src.stat(), dst.stat()
    return a.st_size != b.st_size or a.st_mtime > b.st_mtime + 2  # FAT/OneDrive mtime slack


def run(dry_run: bool = False, source: Path = RAW, dest_root: Path | None = None) -> int:
    dest_root = (dest_root or backup_dir()) / NAME
    dest = dest_root / "data" / "raw"
    if not source.exists():
        raise SystemExit(f"nothing to back up: {source} does not exist")
    copied = skipped = 0
    for src in sorted(p for p in source.rglob("*") if p.is_file()):
        dst = dest / src.relative_to(source)
        if _needs_copy(src, dst):
            copied += 1
            if not dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        else:
            skipped += 1
    print(f"{'would copy' if dry_run else 'copied'} {copied}, unchanged {skipped} -> {dest}")
    if dry_run:
        return 0

    files: dict[str, dict[str, object]] = {}
    for src in sorted(p for p in source.rglob("*") if p.is_file()):
        dst = dest / src.relative_to(source)
        digest = _sha256(src)
        if _sha256(dst) != digest:
            print(f"MISMATCH {src}", file=sys.stderr)
            return 1
        rel = "data/raw/" + src.relative_to(source).as_posix()
        files[rel] = {"bytes": src.stat().st_size, "sha256": digest}
    manifest = {
        "backed_up": datetime.now().isoformat(timespec="seconds"),
        "commit": _commit(),
        "files": files,
    }
    (dest_root / "backup_manifest.json").write_text(
        json.dumps(manifest, indent=1) + "\n", encoding="utf-8"
    )
    print(f"verified {len(files)} files; manifest written")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="list what would be copied")
    return run(dry_run=ap.parse_args(argv).dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
