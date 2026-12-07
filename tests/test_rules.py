import pandas as pd
import pytest

from cb_nlp.classify import rules


@pytest.mark.parametrize(
    ("bank", "text", "subject", "topic"),
    [
        (
            "fed",
            "Inflation has eased over the past year but remains elevated.",
            "domestic",
            "inflation",
        ),
        (
            "ecb",
            "Growth in the United States slowed, while euro area activity held up.",
            "both",
            "activity",
        ),
        ("ecb", "Bank lending to German firms picked up.", "domestic", "financial"),
        ("boe", "The Committee voted to maintain Bank Rate at 5.25%.", "none", "policy"),
        (
            "rbi",
            "The US Federal Reserve raised its policy rate by 25 basis points.",
            "global",
            "policy",
        ),
        ("bok", "Exports to China declined, weighing on Korean growth.", "both", "activity"),
        ("rba", "Employment growth in China slowed.", "global", "labour"),
        ("snb", "Wage growth remained moderate.", "domestic", "labour"),
        (
            "boj",
            "It was confirmed that the next meeting would be held on March 18 and 19.",
            "none",
            "other",
        ),
        # A goal phrase is policy, not an assessment of inflation.
        (
            "rbi",
            "Monetary policy will remain focused on alignment of inflation with the target.",
            "none",
            "policy",
        ),
        # Payment systems and bank regulation are financial (codebook, direction table).
        ("rbi", "The RTGS system will be available round the clock.", "domestic", "financial"),
    ],
)
def test_subject_and_topic(bank, text, subject, topic):
    found = rules.classify(text, bank)
    assert (found["subject"], found["topic"]) == (subject, topic)


def test_case_sensitive_abbreviations_and_own_names():
    # "us" the pronoun is not the United States; "US" is.
    assert not rules.classify("Let us look at growth.", "boe")["foreign"]
    assert rules.classify("US growth slowed.", "boe")["subject"] == "global"
    # For the Fed the United States is its own economy, for the ECB a foreign one.
    assert rules.classify("US growth slowed.", "fed")["subject"] == "domestic"
    assert rules.classify("US growth slowed.", "ecb")["subject"] == "global"
    # "North Korea" is foreign to the Bank of Korea.
    assert (
        rules.classify("Tensions with North Korea weighed on growth.", "bok")["subject"] == "global"
    )


def test_ties_go_to_the_codebook_order_and_no_term_is_flagged():
    assert rules.classify("Despite strong hiring, inflation eased.", "boj")["topic"] == "inflation"
    empty = rules.classify("Thank you very much for coming today.", "snb")
    assert empty["no_term"] and (empty["subject"], empty["topic"]) == ("none", "other")


def test_label_scores_only_labelable_segments():
    segments = pd.DataFrame(
        {
            "segment_id": ["a", "b"], "bank": ["fed", "fed"], "language": ["en", "en"],
            "text": ["Inflation rose.", "Heading"], "labelable": [True, False],
        }
    )  # fmt: skip
    out = rules.label(segments)
    assert out["segment_id"].tolist() == ["a"] and out.loc[0, "topic"] == "inflation"


@pytest.mark.parametrize(
    ("bank", "text", "topic"),
    [
        ("norges", "Since the March Report, the krone has been weaker than expected.", "financial"),
        (
            "banxico",
            "Most members highlighted that tertiary activities continued trending upwards.",
            "activity",
        ),
        (
            "rba",
            "Business insolvencies had increased, though they remained below their trend.",
            "financial",
        ),
        (
            "banxico",
            "The trimmed mean indicator of this component has been trending upwards.",
            "inflation",
        ),
        ("boe", "Wage growth had eased to 5%.", "labour"),
        ("boe", "House prices rose 2% over the year.", "financial"),
        (
            "rbi",
            "Moderation in the prices of cereals contributed to the loss of momentum.",
            "inflation",
        ),
    ],
)
def test_terms_added_from_the_corpus_sample(bank, text, topic):
    assert rules.classify(text, bank)["topic"] == topic
