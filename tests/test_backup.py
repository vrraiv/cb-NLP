"""Backup of data/raw: incremental copy, never deletes, manifest with checksums."""

import json

from cb_nlp import backup


def test_backup_dir_reads_env(tmp_path):
    env = tmp_path / ".env"
    env.write_text('other=1\nbackup_dir="C:\\x\\backups\\"\n', encoding="utf-8")
    assert str(backup.backup_dir(env)).startswith("C:")


def test_incremental_copy_manifest_and_no_deletes(tmp_path):
    src, out = tmp_path / "raw", tmp_path / "out"
    (src / "a").mkdir(parents=True)
    (src / "a" / "one.txt").write_text("1")
    (src / "two.txt").write_text("22")

    assert backup.run(source=src, dest_root=out) == 0
    dest = out / backup.NAME
    assert (dest / "data/raw/a/one.txt").read_text() == "1"
    manifest = json.loads((dest / "backup_manifest.json").read_text())
    assert set(manifest["files"]) == {"data/raw/a/one.txt", "data/raw/two.txt"}
    assert manifest["files"]["data/raw/two.txt"]["bytes"] == 2

    (src / "three.txt").write_text("333")
    (src / "two.txt").unlink()
    assert backup.run(source=src, dest_root=out) == 0
    assert (dest / "data/raw/two.txt").exists()  # a removed source file stays in the backup
    assert (dest / "data/raw/three.txt").exists()
    assert "data/raw/three.txt" in json.loads((dest / "backup_manifest.json").read_text())["files"]


def test_dry_run_copies_nothing(tmp_path):
    src, out = tmp_path / "raw", tmp_path / "out"
    src.mkdir()
    (src / "x.txt").write_text("x")
    assert backup.run(dry_run=True, source=src, dest_root=out) == 0
    assert not (out / backup.NAME).exists()
