import numpy as np
import pandas as pd
import pytest

from cb_nlp.classify import wcb


def _rows(n=48, seed=0):
    rng = np.random.default_rng(seed)
    words = {
        0: "inflation rose sharply",
        1: "growth slowed further",
        2: "the board met",
        3: "see table",
    }
    stance = rng.integers(0, 4, n)
    frame = pd.DataFrame(
        {
            "bank": np.where(np.arange(n) % 2 == 0, "federal_reserve_system", "bank_of_thailand"),
            "year": np.where(np.arange(n) % 3 == 0, 2012, 2020),
            "sentence": [f"{words[s]} in period {i}" for i, s in enumerate(stance)],
            "split": np.where(np.arange(n) % 4 == 0, "val", "train"),
            "stance": [wcb.TASKS["stance"][s] for s in stance],
            "temporal": [wcb.TASKS["temporal"][i % 2] for i in range(n)],
            "certainty": [wcb.TASKS["certainty"][i % 2] for i in range(n)],
        }
    )
    frame["text"] = frame["sentence"].map(wcb.normalise)
    for task, classes in wcb.TASKS.items():
        frame[f"y_{task}"] = frame[task].map({c: i for i, c in enumerate(classes)})
    return frame


def test_normalise_matches_the_form_of_wcb_text():
    assert wcb.normalise("The  Bank’s view:\nRates ROSE.") == "the bank’s view: rates rose."


def test_scores_and_report_subsets():
    rows = _rows()
    perfect = {t: rows[f"y_{t}"].tolist() for t in wcb.TASKS}
    found = wcb.scores(rows, perfect)
    assert found["stance"] == found["temporal"] == found["certainty"] == 1.0
    assert set(found) >= {f"stance/{c}" for c in wcb.TASKS["stance"]}
    wrong = {**perfect, "temporal": [1 - v for v in perfect["temporal"]]}
    table = wcb.report(rows, wrong)
    assert table.loc["all 25 banks", "n"] == 48 and table.loc["our 10 banks", "n"] == 24
    assert table.loc["2015 onwards", "n"] == 32 and (table["temporal"] == 0).all()
    other = rows[rows["bank"] == "bank_of_thailand"]
    part = {
        t: [v for v, k in zip(perfect[t], rows["bank"] == "bank_of_thailand", strict=True) if k]
        for t in perfect
    }
    assert "our 10 banks" not in wcb.report(other, part).index  # an empty subset is left out


def test_calibration_helpers():
    from cb_nlp.classify import encoder

    truth = np.array([0, 1, 0, 1] * 25)
    sure = np.where(truth[:, None] == np.arange(2), 8.0, -8.0)
    assert encoder.ece(encoder.softmax(sure), truth) < 0.01
    # Confident and right only 3 times in 4: a temperature above 1 flattens the probabilities.
    flipped = truth.copy()
    flipped[::4] = 1 - flipped[::4]
    t = encoder.fit_temperature(sure, flipped)
    assert t > 1.5
    assert encoder.ece(encoder.softmax(sure, t), flipped) < encoder.ece(
        encoder.softmax(sure), flipped
    )


def test_training_loop_learns_and_keeps_the_best_epoch():
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    tokenizers = pytest.importorskip("tokenizers")
    from cb_nlp.classify import encoder

    rows = _rows(96)
    vocab = {
        w: i
        for i, w in enumerate(
            ["[PAD]", "[UNK]", *sorted({w for t in rows["text"] for w in t.split()})]
        )
    }
    raw = tokenizers.Tokenizer(tokenizers.models.WordLevel(vocab, unk_token="[UNK]"))
    raw.pre_tokenizer = tokenizers.pre_tokenizers.Whitespace()
    tokenizer = transformers.PreTrainedTokenizerFast(
        tokenizer_object=raw, pad_token="[PAD]", unk_token="[UNK]"
    )
    torch.manual_seed(0)
    config = transformers.BertConfig(
        vocab_size=len(vocab), hidden_size=32, num_hidden_layers=1, num_attention_heads=2,
        intermediate_size=64, max_position_embeddings=32,
    )  # fmt: skip
    model = encoder.multi_head(transformers.BertModel(config), 32, torch)
    train, val = rows[rows["split"] == "train"], rows[rows["split"] == "val"].reset_index(drop=True)
    assert encoder.token_limit(tokenizer, train["text"].tolist()) <= 8
    fitted = encoder.train(
        model, tokenizer, train.reset_index(drop=True), val, epochs=12, lr=3e-3, batch_size=16,
        max_tokens=8, log=lambda _: None,
    )  # fmt: skip
    assert len(fitted["history"]) == 12 and fitted["best_val_mean"] == max(
        h["mean"] for h in fitted["history"]
    )
    logits = encoder.predict(model, tokenizer, val["text"].tolist(), max_tokens=8, batch_size=5)
    assert logits["stance"].shape == (len(val), 4) and logits["temporal"].shape == (len(val), 2)
    # Stance follows the words of the sentence, so a working loop gets it right on unseen rows.
    assert wcb.scores(val, {"stance": logits["stance"].argmax(axis=1).tolist()})["stance"] > 0.9
    metrics, predictions = encoder.evaluate(
        model, tokenizer, {"train": train, "val": val, "test": val}, 8
    )
    assert metrics["test"]["all 25 banks"]["n"] == len(val)
    assert np.allclose(predictions.filter(like="p_stance_").sum(axis=1), 1.0, atol=1e-5)


def test_scores_are_averaged_and_carry_the_signal():
    from cb_nlp.classify import score

    a = {
        "stance": np.array([[0.8, 0.1, 0.1, 0.0]]),
        "temporal": np.array([[0.6, 0.4]]),
        "certainty": np.array([[0.9, 0.1]]),
    }
    b = {
        "stance": np.array([[0.4, 0.3, 0.3, 0.0]]),
        "temporal": np.array([[0.2, 0.8]]),
        "certainty": np.array([[0.7, 0.3]]),
    }
    mean = score.average([a, b])
    assert np.allclose(mean["stance"], [[0.6, 0.2, 0.2, 0.0]])
    frame = score.to_frame(pd.DataFrame({"segment_id": ["x"], "translated": [False]}), mean)
    assert frame.loc[0, "stance_score"] == pytest.approx(0.4)
    assert frame.loc[0, "stance"] == "hawkish" and frame.loc[0, "temporal"] == "not forward looking"


def test_only_labelable_segments_with_english_text_are_scored():
    from cb_nlp.classify import score

    segments = pd.DataFrame(
        {
            "segment_id": ["a", "b", "c", "d"], "language": ["en", "en", "es", "es"],
            "text": ["Inflation ROSE.", "Heading", "La inflación subió.", "El PIB cayó."],
            "labelable": [True, False, True, True],
        }
    )  # fmt: skip
    translations = pd.DataFrame(
        {
            "segment_id": ["c"], "text_source": ["La inflación subió."], "text_en": ["Inflation  rose."],
            "model_name": ["m"], "model_revision": ["r"], "translator_version": ["1"], "output_truncated": [False],
        }
    )  # fmt: skip
    rows = score.texts_to_score(segments, translations)
    # b is not labelable; d has no translation, and the Spanish is never scored.
    assert rows["segment_id"].tolist() == ["a", "c"]
    assert rows["text"].tolist() == ["inflation rose.", "inflation rose."]
    assert rows["translated"].tolist() == [False, True]
