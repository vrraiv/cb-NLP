import numpy as np
import pandas as pd

from cb_nlp.classify import assess


def _rows(n_docs=20, per_doc=5):
    rng = np.random.default_rng(0)
    rows = []
    for d in range(n_docs):
        bank = "fed" if d % 2 else "boj"
        for s in range(per_doc):
            rows.append({"segment_id": f"{bank}_doc{d}_p{s:04d}_s000", "doc_id": f"{bank}_doc{d}", "bank": bank,
                         "text": f"Sentence {s}.", **{t: c[rng.integers(len(c))] for t, c in assess.TASKS.items()}})  # fmt: skip
    frame = pd.DataFrame(rows)
    for task, classes in assess.TASKS.items():
        frame[f"y_{task}"] = frame[task].map({c: i for i, c in enumerate(classes)})
    return frame


def test_model_text_names_the_bank_and_marks_the_sentence():
    text = assess.model_text("boj", "Before it.", "  Exports  rose. ", "x" * 1000)
    assert text.startswith(
        "Bank of Japan (domestic: Japan). Before: Before it. || Sentence: Exports rose. || After: "
    )
    assert text.endswith("...") and len(text) < 600  # a long neighbour is cut, the sentence never


def test_split_keeps_documents_whole_and_is_reproducible():
    rows = _rows()
    parts = assess.split(rows, seed=1)
    assert sum(len(p) for p in parts.values()) == len(rows)
    docs = [set(p["doc_id"]) for p in parts.values()]
    assert not (docs[0] & docs[1] or docs[0] & docs[2] or docs[1] & docs[2])
    assert {b for p in parts.values() for b in p["bank"]} == {"fed", "boj"}
    assert all(assess.split(rows, 1)[k].equals(parts[k]) for k in parts)
    assert not assess.split(rows, 2)["test"].equals(parts["test"])


def test_a_later_label_file_never_moves_a_document_of_an_earlier_one():
    first = _rows().assign(run=1)
    later = _rows(n_docs=40).assign(run=2)
    later["segment_id"] = later["segment_id"] + "_r2"  # new sentences, some in run 1 documents
    both = pd.concat([first, later], ignore_index=True)
    alone, together = assess.split(first, 3), assess.split(both, 3)
    for name in alone:
        old = set(alone[name]["segment_id"])
        assert old == set(together[name].loc[together[name]["run"] == 1, "segment_id"])
        # a run 2 sentence of a run 1 document sits in that document's split
        shared = together[name][together[name]["doc_id"].isin(alone[name]["doc_id"])]
        assert set(shared["doc_id"]) <= set(alone[name]["doc_id"])
    docs = [set(p["doc_id"]) for p in together.values()]
    assert not (docs[0] & docs[1] or docs[0] & docs[2] or docs[1] & docs[2])
    assert len(set(together["test"]["doc_id"]) - set(alone["test"]["doc_id"])) > 0


def test_class_weights_favour_rare_classes():
    rows = pd.DataFrame({f"y_{t}": [0] * 9 + [1] for t in assess.TASKS})
    w = assess.class_weights(rows)["risk"]
    # 10 rows, 2 classes present: none 9 times, upside once; absent classes weigh 1.
    assert (
        np.isclose(w[0], (10 / (2 * 9)) ** 0.5)
        and np.isclose(w[1], (10 / 2) ** 0.5)
        and w[2] == 1.0
    )
