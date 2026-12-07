"""Translation step: selection, splitting, resumability, the English-text helper."""

import hashlib

import pandas as pd
import pytest

from cb_nlp.normalize import translate as tr


class FakeTranslator:
    """Upper-cases the text. A token is a word; ``cut`` marks inputs whose output is cut."""

    def __init__(self, name="fake/es-en", revision="r1", max_tokens=8, cut=()):
        self.name, self.revision, self.max_tokens = name, revision, max_tokens
        self.cut = set(cut)
        self.calls: list[list[str]] = []

    def count_tokens(self, text):
        return len(text.split())

    def translate(self, texts):
        self.calls.append(list(texts))
        assert all(self.count_tokens(t) <= self.max_tokens for t in texts)
        return [(t.upper(), t not in self.cut) for t in texts]

    @property
    def n_texts(self):
        return sum(len(c) for c in self.calls)


LONG = "uno dos tres cuatro; cinco seis: siete ocho, nueve diez once doce trece"


def _segments():
    rows = [
        # segment_id, language, canonical, seg_type, labelable, text
        ("mx_a_p0000_s000", "es", True, "text", True, "La inflación subió."),
        ("mx_a_p0000_s001", "es", True, "text", False, "Sí, claro que sí."),
        ("mx_a_p0001_s000", "es", True, "heading", False, "Decisión"),
        ("mx_a_p0002_s000", "es", True, "text", True, LONG),
        ("mx_b_p0000_s000", "es", False, "text", True, "La Junta decidió."),
        ("mx_c_p0000_s000", "en", True, "text", True, "The Board decided."),
    ]
    df = pd.DataFrame(
        rows, columns=["segment_id", "language", "canonical", "seg_type", "labelable", "text"]
    )
    df["doc_id"] = df["segment_id"].str[:4]
    df["doc_sha256"] = "sha_" + df["doc_id"]
    df["char_start"] = range(0, 600, 100)
    df["char_end"] = df["char_start"] + df["text"].str.len()
    return df


def test_select():
    seg = _segments()
    before = seg.copy()
    ids = lambda **kw: [s[3:4] + s[-1] for s in tr.select(seg, **kw)["segment_id"]]
    assert ids() == ["a0", "a1", "a0"]  # Spanish prose in canonical documents
    assert list(tr.select(seg)["segment_id"]) == [
        "mx_a_p0000_s000", "mx_a_p0000_s001", "mx_a_p0002_s000",
    ]  # fmt: skip
    assert len(tr.select(seg, labelable_only=True)) == 2
    assert len(tr.select(seg, canonical_only=False)) == 4
    assert len(tr.select(seg, labelable_only=True, canonical_only=False)) == 3
    pd.testing.assert_frame_equal(seg, before)

    counts = tr.summary(seg)
    assert counts["n_segments"].tolist() == [3, 2, 4, 3]
    assert counts["n_chars"].iloc[0] == sum(len(t) for t in tr.select(seg)["text"])


def test_split_long_prefers_clause_boundaries():
    count = lambda t: len(t.split())
    assert tr.split_long("uno dos tres", count, 8) == ["uno dos tres"]
    # The semicolon first, then the colon; a comma only where a piece is still too long.
    assert tr.split_long(LONG, count, 8) == [
        "uno dos tres cuatro;",
        "cinco seis:",
        "siete ocho, nueve diez once doce trece",
    ]
    assert tr.split_long(LONG, count, 4) == [
        "uno dos tres cuatro;",
        "cinco seis:",
        "siete ocho,",
        "nueve diez once doce",
        "trece",
    ]
    for limit in (1, 2, 3, 5, 8, 13):
        pieces = tr.split_long(LONG, count, limit)
        assert all(count(p) <= limit for p in pieces)
        assert " ".join(pieces) == LONG  # no word is lost or reordered
    # A decimal comma is not a clause boundary.
    assert tr.split_long("subió 3,5 por ciento, dijo", count, 4) == [
        "subió 3,5 por ciento,",
        "dijo",
    ]
    with pytest.raises(ValueError):
        tr.split_long("palabra", lambda t: 2, 1)


def test_long_segment_is_split_not_truncated():
    fake = FakeTranslator(max_tokens=8)
    (english, n_pieces, cut), (short, n_short, _) = tr.translate_texts([LONG, "hola"], fake)
    assert english == LONG.upper()
    assert n_pieces == 3 and not cut
    assert (short, n_short) == ("HOLA", 1)
    # Batched by length: the shortest piece goes first.
    assert fake.calls[0][0] == "hola"


def test_cut_output_is_retried_in_smaller_pieces_then_flagged():
    fake = FakeTranslator(max_tokens=20, cut={LONG})
    ((english, n_pieces, cut),) = tr.translate_texts([LONG], fake)
    assert english == LONG.upper() and n_pieces > 1 and not cut

    fake = FakeTranslator(max_tokens=20, cut={"palabra"})
    assert tr.translate_texts(["palabra"], fake) == [("PALABRA", 1, True)]


def test_run_writes_table_and_resumes(tmp_path):
    seg = _segments()
    out = tmp_path / "segments_translated.parquet"
    fake = FakeTranslator()
    log: list[str] = []
    table = tr.translate_segments(tr.select(seg), fake, out, checkpoint=2, log=log.append)

    assert list(table.columns) == tr.COLUMNS
    assert not list(tmp_path.glob("*.tmp"))
    pd.testing.assert_frame_equal(pd.read_parquet(out), table)
    row = table.set_index("segment_id").loc["mx_a_p0002_s000"]
    assert row["text_source"] == LONG and row["text_en"] == LONG.upper()
    assert row["n_pieces"] == 3 and not row["output_truncated"]
    assert (row["doc_id"], row["doc_sha256"], row["source_language"]) == ("mx_a", "sha_mx_a", "es")
    assert (row["char_start"], row["char_end"]) == (300, 300 + len(LONG))
    assert (row["model_name"], row["model_revision"]) == ("fake/es-en", "r1")
    assert row["translator_version"] == tr.TRANSLATOR_VERSION
    assert set(table["segment_id"]) == set(tr.select(seg)["segment_id"])

    # Same model and version: nothing is translated again.
    again = FakeTranslator()
    tr.translate_segments(tr.select(seg), again, out, log=log.append)
    assert again.calls == []

    # A wider selection translates only what is new.
    wider = FakeTranslator()
    table = tr.translate_segments(tr.select(seg, canonical_only=False), wider, out, log=log.append)
    assert wider.calls == [["La Junta decidió."]]
    assert len(table) == 4

    # Another revision is a new set of rows; the old ones stay.
    other = FakeTranslator(revision="r2")
    table = tr.translate_segments(tr.select(seg), other, out, log=log.append)
    assert other.n_texts == 5  # two short segments and the three pieces of the long one
    assert table.groupby("model_revision").size().to_dict() == {"r1": 4, "r2": 3}
    assert not table.duplicated(["segment_id", *tr.KEY]).any()

    # A segment whose text changed is translated again and its row replaced.
    seg.loc[0, "text"] = "La inflación bajó."
    changed = FakeTranslator()
    table = tr.translate_segments(tr.select(seg), changed, out, log=log.append)
    assert changed.calls == [["La inflación bajó."]]
    r1 = table[table["model_revision"] == "r1"].set_index("segment_id")
    assert len(r1) == 4 and r1.loc["mx_a_p0000_s000", "text_en"] == "LA INFLACIÓN BAJÓ."


def test_resumes_after_interruption(tmp_path):
    class Failing(FakeTranslator):
        def translate(self, texts):
            if len(self.calls) == 3:  # after the three pieces of the long segment
                raise RuntimeError("interrupted")
            return super().translate(texts)

    seg = _segments()
    out = tmp_path / "t.parquet"
    with pytest.raises(RuntimeError):
        tr.translate_segments(
            tr.select(seg), Failing(), out, batch_size=1, checkpoint=1, log=lambda _: None
        )
    assert len(pd.read_parquet(out)) == 1  # the first checkpoint survived
    fake = FakeTranslator()
    table = tr.translate_segments(tr.select(seg), fake, out, log=lambda _: None)
    assert len(table) == 3 and fake.n_texts == 2  # only the two short segments were left


def test_english_text(tmp_path):
    seg = _segments()
    out = tmp_path / "t.parquet"
    table = tr.translate_segments(tr.select(seg), FakeTranslator(), out, log=lambda _: None)
    en = tr.english_text(seg, table)[["segment_id", "text_en", "translated"]]

    assert en["segment_id"].tolist() == seg["segment_id"].tolist()
    by_id = en.set_index("segment_id")
    assert by_id.loc["mx_c_p0000_s000"].tolist() == ["The Board decided.", False]
    assert by_id.loc["mx_a_p0000_s000"].tolist() == ["LA INFLACIÓN SUBIÓ.", True]
    # Not translated (a heading, a non-canonical document): missing, never the Spanish.
    for sid in ("mx_a_p0001_s000", "mx_b_p0000_s000"):
        assert pd.isna(by_id.loc[sid, "text_en"]) and not by_id.loc[sid, "translated"]
    assert en["translated"].sum() == 3

    # No translations at all.
    none = tr.english_text(seg, tr.read_translations(tmp_path / "missing.parquet"))
    assert none["translated"].sum() == 0 and none["text_en"].notna().sum() == 1

    # A translation of text that has since changed is not used.
    stale = seg.copy()
    stale.loc[0, "text"] = "Otra frase."
    assert pd.isna(tr.english_text(stale, table)["text_en"].iloc[0])

    # Two models that `prefer` does not rank: the caller has to choose.
    first = table["model_name"].iloc[0]
    table = tr.translate_segments(
        tr.select(seg), FakeTranslator(name="other/model"), out, log=lambda _: None
    )
    with pytest.raises(ValueError):
        tr.english_text(seg, table)
    assert tr.english_text(seg, table, model_name="other/model")["translated"].sum() == 3
    ranked = tr.english_text(seg, table, prefer=["other/model", first])
    assert set(ranked["model_name"].dropna()) == {"other/model"}


def _one(model, english, truncated=False):
    return {
        "segment_id": "a", "text_source": "La inflación subió.", "text_en": english,
        "model_name": model, "model_revision": "r", "translator_version": "1",
        "output_truncated": truncated,
    }  # fmt: skip


def test_english_text_falls_back_to_the_next_model():
    seg = pd.DataFrame(
        {
            "segment_id": ["a", "b"],
            "language": ["es", "es"],
            "text": ["La inflación subió.", "El crecimiento fue débil."],
        }
    )
    second = {**_one("m2", "Growth was weak."), "segment_id": "b",
              "text_source": "El crecimiento fue débil."}  # fmt: skip
    table = pd.DataFrame([_one("m1", "Inflation rose."), _one("m2", "Inflation went up."), second])
    out = tr.english_text(seg, table, prefer=["m1", "m2"])
    assert out["model_name"].tolist() == ["m1", "m2"]  # m1 has no translation of b
    assert out["text_en"].tolist() == ["Inflation rose.", "Growth was weak."]
    assert tr.english_text(seg, table, prefer=["m2", "m1"])["model_name"].tolist() == ["m2", "m2"]


def test_suspect_translations_are_skipped():
    es = "La inflación subió."
    assert tr.suspect(es, "Inflation rose.") == ""
    assert tr.suspect(es, "Inflation rose.", truncated=True)
    assert tr.suspect(es, "The Commission shall adopt implementing acts.")
    assert tr.suspect(es, "Inflation rose and rose and rose again this year, they said.")
    loop = "the weighted average of " * 5
    assert tr.suspect("x" * 200, loop) == "repetition loop"
    assert tr.suspect("La Comisión Europea publicó su informe.", "The Commission notes it.") == ""

    seg = pd.DataFrame({"segment_id": ["a"], "language": ["es"], "text": [es]})
    bad = _one("m1", "The Commission shall adopt implementing acts.")
    out = tr.english_text(
        seg, pd.DataFrame([bad, _one("m2", "Inflation rose.")]), prefer=["m1", "m2"]
    )
    assert out.loc[0, ["text_en", "model_name", "suspect"]].tolist() == [
        "Inflation rose.",
        "m2",
        "",
    ]
    only = tr.english_text(seg, pd.DataFrame([bad]), prefer=["m1"])
    assert pd.isna(only.loc[0, "text_en"]) and not only.loc[0, "translated"]
    assert only.loc[0, "suspect"].startswith("much longer")
    kept = tr.english_text(seg, pd.DataFrame([bad]), prefer=["m1"], skip_suspect=False)
    assert kept.loc[0, "translated"]


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_main_leaves_source_tables_untouched(tmp_path, capsys):
    seg_path, doc_path = tmp_path / "segments.parquet", tmp_path / "documents.parquet"
    out = tmp_path / "segments_translated.parquet"
    _segments().to_parquet(seg_path, index=False)
    pd.DataFrame({"doc_id": ["mx_a"], "text": ["La inflación subió."]}).to_parquet(doc_path)
    before = {p: (_sha(p), p.stat().st_mtime_ns) for p in (seg_path, doc_path)}
    args = ["--segments", str(seg_path), "--out", str(out)]

    # A dry run loads no model and writes nothing.
    assert tr.main([*args, "--dry-run"]) == 0
    assert "3 segments" in capsys.readouterr().out
    assert sorted(p.name for p in tmp_path.iterdir()) == ["documents.parquet", "segments.parquet"]

    fake = FakeTranslator()
    assert tr.main([*args, "--limit", "1"], translator=fake) == 0
    assert len(pd.read_parquet(out)) == 1
    assert tr.main(args, translator=fake) == 0
    assert len(pd.read_parquet(out)) == 3
    assert tr.main([*args, "--dry-run"]) == 0
    assert "already in segments_translated.parquet: 3" in capsys.readouterr().out

    assert {p: (_sha(p), p.stat().st_mtime_ns) for p in (seg_path, doc_path)} == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "documents.parquet", "segments.parquet", "segments_translated.parquet",
    ]  # fmt: skip


def test_importing_the_module_loads_no_model_library():
    import subprocess
    import sys

    code = "import sys, cb_nlp.normalize.translate; print('torch' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
