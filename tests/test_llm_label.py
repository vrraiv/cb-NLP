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
