import pandas as pd

from cb_nlp.normalize import glossary, translate


def test_term_is_rewritten_only_when_the_spanish_has_it():
    es = "La inflación subyacente disminuyó."
    assert glossary.apply(es, "Underlying inflation decreased.") == (
        "Core inflation decreased.", 1, 0,
    )  # fmt: skip
    other = "La tendencia de fondo disminuyó."
    assert glossary.apply(other, "The underlying trend decreased.")[0].startswith("The underlying")


def test_non_core_before_core():
    es = "La inflación subyacente y la no subyacente aumentaron."
    en = "Underlying and non-underlying inflation increased."
    assert glossary.apply(es, en)[0] == "Core and non-core inflation increased."


def test_counts_must_match():
    es = "El traspaso del tipo de cambio a precios ha sido bajo."
    en = "The transfer of the exchange rate shift to prices has been low."
    assert glossary.apply(es, en) == (en, 0, 1)
    one = "The transfer of the exchange rate to prices has been low."
    assert (
        glossary.apply(es, one)[0]
        == "The pass-through of the exchange rate to prices has been low."
    )


def test_ambiguous_spanish_blocks_the_rule():
    es = "El relajamiento monetario amplió las condiciones de holgura."
    en = "Monetary loosening widened the loose conditions."
    assert glossary.apply(es, en) == (en, 0, 2)


def test_article_and_stance():
    es = "Un relajamiento de la postura monetaria."
    assert glossary.apply(es, "A relaxation of the monetary position.")[0] == (
        "An easing of the monetary stance."
    )


def test_english_text_applies_the_glossary_and_keeps_the_raw():
    segments = pd.DataFrame(
        {
            "segment_id": ["a", "b"],
            "language": ["es", "en"],
            "text": ["La brecha del producto es negativa.", "The underlying trend is weak."],
        }
    )
    translations = pd.DataFrame(
        {
            "segment_id": ["a"],
            "text_source": ["La brecha del producto es negativa."],
            "text_en": ["The product gap is negative."],
            "model_name": ["m"], "model_revision": ["r"], "translator_version": ["1"],
        }
    )  # fmt: skip
    out = translate.english_text(segments, translations)
    assert out["text_en"].tolist() == [
        "The output gap is negative.",
        "The underlying trend is weak.",
    ]
    assert out["text_en_raw"].tolist()[0] == "The product gap is negative."
    assert pd.isna(out["text_en_raw"].tolist()[1])
    raw = translate.english_text(segments, translations, use_glossary=False)
    assert raw["text_en"].tolist()[0] == "The product gap is negative."
