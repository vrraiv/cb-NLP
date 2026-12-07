import json
from types import SimpleNamespace

import pandas as pd

from cb_nlp.classify import llm_label as ll


def _message(label, stop="end_turn"):
    usage = SimpleNamespace(
        input_tokens=200,
        output_tokens=150,
        cache_read_input_tokens=4700,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(
        stop_reason=stop,
        usage=usage,
        content=[SimpleNamespace(type="text", text=json.dumps(label))],
    )


GOOD = {"subject": "domestic", "topic": "inflation", "direction": "weaker", "risk": "none", "risk_to": "",
        "unsure": False, "note": ""}  # fmt: skip


def test_prompt_is_the_codebook_and_is_cached():
    blocks, version, digest = ll.system_prompt()
    assert version == "0.2" and len(digest) == 12
    book = blocks[1]["text"]
    assert blocks[1]["cache_control"] == {"type": "ephemeral"}
    assert "## Rules of precedence" in book and "## Worked examples" in book
    assert "## Label records" not in book and "## Changes from 0.1" not in book


def test_user_message_carries_bank_context_and_translation_note():
    row = {"bank": "banxico", "doc_subtype": "minutes", "doc_role": "deliberation_text", "release_date": "2016-08-25",
           "text": "Inflation fell.", "context_before": "", "context_after": "Growth slowed.", "translated": True}  # fmt: skip
    text = ll.user_message(row)
    assert "domestic means Mexico" in text and "machine translation" in text
    assert "SENTENCE: Inflation fell." in text and "Sentence before: (none)" in text


def test_schema_allows_only_codebook_values():
    props = ll.SCHEMA["properties"]
    assert props["direction"]["enum"] == ["stronger", "weaker", "unchanged", "mixed", "none"]
    assert set(ll.SCHEMA["required"]) == {*ll.FIELDS, "unsure", "note"}
    params = ll.request_params({"bank": "fed", "text": "x"}, [], effort="low")
    assert (
        params["output_config"]["format"]["schema"] is ll.SCHEMA
        and params["output_config"]["effort"] == "low"
    )


def test_parse_violations_and_cost():
    found = ll.parse(_message(GOOD))
    assert found["topic"] == "inflation" and found["violations"] == ""
    bad = ll.parse(_message({**GOOD, "topic": "policy", "risk": "upside"}))
    assert bad["violations"] == "risk without risk_to; direction on a policy or other sentence"
    assert ll.parse(_message(GOOD, stop="refusal"))["error"] == "stopped: refusal"
    rows = pd.DataFrame([found])
    # 200 x $4 + 150 x $20 + 4,700 x $0.20, per million tokens.
    assert abs(ll.cost(rows, "claude-opus-5-5") - (200 * 4 + 150 * 20 + 4700 * 0.2) / 1e6) < 1e-12


def test_label_rows_with_a_fake_client_and_agreement(tmp_path):
    class Client:
        def __init__(self):
            self.messages = self
            self.calls = []

        def create(self, **params):
            self.calls.append(params)
            return _message(GOOD)

    client = Client()
    rows = pd.DataFrame([{"item": 1, "bank": "fed", "doc_subtype": "fomc_minutes", "text": "Inflation eased.",
                          "hand_subject": "domestic", "hand_topic": "labour"}])  # fmt: skip
    found = ll.label_rows(rows, client=client, log=lambda _: None)
    assert (
        len(client.calls) == 1
        and found.loc[0, "topic"] == "inflation"
        and found.loc[0, "codebook_version"] == "0.2"
    )
    table = ll.agreement(found, rows)
    assert table.loc["subject", "agree"] == 1.0 and table.loc["topic", "agree"] == 0.0


def _segments():
    rows = []
    for bank, role, n in (
        ("fed", "deliberation_text", 40),
        ("fed", "decision_text", 10),
        ("bok", "decision_text", 4),
    ):
        for i in range(n):
            rows.append({"segment_id": f"{bank}_{role[:3]}_p{i:04d}_s000", "doc_id": f"{bank}_{role[:3]}", "bank": bank,
                         "doc_role": role, "para_idx": i, "sent_idx": 0, "language": "en", "labelable": True,
                         "canonical": True, "in_scope_v1": True, "text": f"Sentence {i} of {bank} {role}."})  # fmt: skip
    return pd.DataFrame(rows)


def test_training_sample_takes_square_root_shares_and_skips_the_hand_sample():
    seg = _segments()
    held = {"fed_del_p0000_s000"}
    sample = ll.training_sample(seg, n=14, exclude=held)
    sizes = sample.groupby(["bank", "doc_role"]).size().to_dict()
    # sqrt(39), sqrt(10), sqrt(4) shares of 14: 7.7, 3.9, 2.5, rounded to 8, 4, 2.
    assert sizes == {
        ("bok", "decision_text"): 2,
        ("fed", "decision_text"): 4,
        ("fed", "deliberation_text"): 8,
    }
    assert not sample["segment_id"].isin(held).any()
    assert sample.loc[sample["bank"] == "bok", "weight"].iloc[0] == 4 / 2
    assert ll.training_sample(seg, n=14, exclude=held).equals(sample)  # reproducible


def test_context_and_batch_requests():
    seg = _segments()
    rows = ll.with_context(seg[seg["segment_id"] == "fed_del_p0005_s000"].copy(), seg)
    assert rows.loc[0, "context_before"] == "Sentence 4 of fed deliberation_text."
    assert rows.loc[0, "context_after"] == "Sentence 6 of fed deliberation_text."
    first = ll.with_context(seg[seg["segment_id"] == "fed_del_p0000_s000"].copy(), seg)
    assert first.loc[0, "context_before"] == ""
    requests = ll.batch_requests(rows.assign(doc_subtype="fomc_minutes", release_date="2024-01-31"))
    assert requests[0]["custom_id"] == "fed_del_p0005_s000"
    assert requests[0]["params"]["system"][1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}


def test_submit_collect_parts_and_compare_with_a_fake_client(tmp_path):
    class Batches:
        def __init__(self):
            self.status, self.created = "in_progress", []

        def create(self, requests):
            self.created.append([r["custom_id"] for r in requests])
            return SimpleNamespace(id=f"msgbatch_{len(self.created)}")

        def retrieve(self, batch_id):
            return SimpleNamespace(processing_status=self.status)

        def results(self, batch_id):
            ids = self.created[int(batch_id.split("_")[1]) - 1]
            out = [
                SimpleNamespace(
                    custom_id=i, result=SimpleNamespace(type="succeeded", message=_message(GOOD))
                )
                for i in ids
            ]
            out[-1] = SimpleNamespace(custom_id=ids[-1], result=SimpleNamespace(type="expired"))
            return out

    batches = Batches()
    client = SimpleNamespace(messages=SimpleNamespace(batches=batches))
    rows = pd.DataFrame(
        [
            {"segment_id": f"s{i}", "bank": "fed", "doc_subtype": "fomc_minutes", "text": "x"}
            for i in range(10)
        ]
    )
    run = tmp_path / "run"
    pilot = ll.take(rows, "first:3")
    assert ll.submit(pilot, run / "m" / "pilot", client=client) == "msgbatch_1"
    rest = ll.take(rows, "rest", done=set(pilot["segment_id"]))
    assert len(rest) == 7 and not rest["segment_id"].isin(pilot["segment_id"]).any()
    ll.submit(rest, run / "m" / "rest", client=client)
    assert len(ll.take(rows, "random:4")) == 4 and ll.take(rows, "random:4").equals(
        ll.take(rows, "random:4")
    )
    found, running = ll.model_labels(run, "m", client=client)
    assert found.empty and running == 2
    batches.status = "ended"
    found, running = ll.model_labels(run, "m", client=client)
    assert running == 0 and len(found) == 10 and found["error"].notna().sum() == 2
    assert (
        set(found["part"]) == {"pilot", "rest"}
        and (run / "m" / "pilot" / "labels.parquet").exists()
    )
    other = found.assign(topic=["activity"] + ["inflation"] * 9)
    table = ll.compare(found, other)
    assert table.loc["topic", "n"] == 8 and table.loc["topic", "agree"] == 7 / 8
    assert table.loc["subject", "agree"] == 1.0


def test_final_labels_take_the_second_model_where_the_first_was_unsure(tmp_path):
    run = tmp_path / "run"
    first = pd.DataFrame(
        [
            {"segment_id": "a", **GOOD, "unsure": False, "codebook_version": "0.2", "prompt": "p"},
            {"segment_id": "b", **GOOD, "unsure": True, "codebook_version": "0.2", "prompt": "p"},
            {"segment_id": "c", **GOOD, "unsure": True, "codebook_version": "0.2", "prompt": "p"},
        ]
    )
    second = pd.DataFrame(
        [{"segment_id": s, **GOOD, "topic": "activity", "unsure": False} for s in ("a", "b")]
    )
    for model, frame in (("claude-haiku-5-5", first), ("claude-opus-5-5", second)):
        folder = run / model / "main"
        folder.mkdir(parents=True)
        (folder / "batch.json").write_text("{}")
        frame.to_parquet(folder / "labels.parquet")
    out = ll.final_labels(run, "claude-haiku-5-5", "claude-opus-5-5").set_index("segment_id")
    # a: first was sure; b: first unsure and second labelled it; c: first unsure, no second label.
    assert out["source"].to_dict() == {
        "a": "claude-haiku-5-5",
        "b": "claude-opus-5-5",
        "c": "claude-haiku-5-5",
    }
    assert out.loc["b", "topic"] == "activity" and out.loc["a", "topic"] == "inflation"
    assert out.loc["a", "topic_opus"] == "activity" and pd.isna(out.loc["c", "topic_opus"])
    sample = pd.DataFrame(
        {
            "segment_id": list("abc"),
            "bank": "fed",
            "doc_role": "decision_text",
            "weight": 2.0,
            "text": "x",
        }
    )
    sample.to_parquet(run / "sample.parquet")
    csv = ll.export(run, out.reset_index(), tmp_path / "labels.csv")
    assert len(csv) == 3 and (tmp_path / "labels.csv").exists() and csv["weight"].eq(2.0).all()
