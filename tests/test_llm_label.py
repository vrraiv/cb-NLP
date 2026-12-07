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


def test_submit_and_collect_with_a_fake_client(tmp_path):
    class Batches:
        def __init__(self):
            self.status = "in_progress"

        def create(self, requests):
            self.requests = requests
            return SimpleNamespace(id="msgbatch_1")

        def retrieve(self, batch_id):
            return SimpleNamespace(processing_status=self.status)

        def results(self, batch_id):
            ok = SimpleNamespace(
                custom_id="a", result=SimpleNamespace(type="succeeded", message=_message(GOOD))
            )
            bad = SimpleNamespace(custom_id="b", result=SimpleNamespace(type="expired"))
            return [ok, bad]

    batches = Batches()
    client = SimpleNamespace(messages=SimpleNamespace(batches=batches))
    rows = pd.DataFrame(
        [{"segment_id": s, "bank": "fed", "doc_subtype": "fomc_minutes", "text": "x"} for s in "ab"]
    )
    assert ll.submit(rows, tmp_path, client=client) == "msgbatch_1" and len(batches.requests) == 2
    assert json.loads((tmp_path / "batch.json").read_text())["n"] == 2
    assert ll.collect(tmp_path, client=client) is None  # still running
    batches.status = "ended"
    found = ll.collect(tmp_path, client=client)
    assert found.set_index("segment_id").loc["a", "topic"] == "inflation"
    assert found.set_index("segment_id").loc["b", "error"] == "expired"
    assert (tmp_path / "labels.parquet").exists()
