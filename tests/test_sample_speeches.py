"""Outlook draw of the speech sample: topic filter and exclusion of speeches already used."""

import pandas as pd

from cb_nlp.normalize import sample_speeches as ss

BODY = (
    "Inflation in the euro area has fallen steadily over the past year and a half."
    " Growth remains weak and the labour market has begun to soften a little."
)


def _speeches() -> pd.DataFrame:
    rows = []
    for year in range(2015, 2027):
        for k, title in enumerate(["Economic outlook and monetary policy", "Payments in Europe"]):
            desc = f"Speech by Mr X, Governor of the Bank of Canada, at Y, 1 March {year}."
            rows.append(
                {
                    "speech_id": f"r{year}{k}",
                    "date": pd.Timestamp(year, 3, 1 + k),
                    "title": f"X: {title}",
                    "description": desc,
                    "text": f"## X: {title}\n\n{desc}\n\n* * *\n\n{BODY}",
                    "duplicate_text": False,
                    "date_suspect": False,
                }
            )
    return pd.DataFrame(rows)


def test_outlook_draw_keeps_only_outlook_speeches_and_skips_used_ones():
    sp = _speeches()
    out = ss.draw(sp, first_item=122, outlook=True)
    assert out["item"].tolist() == [122, 123]
    assert out["heading"].str.contains("outlook").all()
    assert (out["note"] == "BIS speech, outlook or policy").all()
    used = frozenset(out["segment_id"].str.extract(r"^bis_(.+)_p\d+_s\d+$")[0])
    again = ss.draw(sp, first_item=124, outlook=True, exclude=used)
    assert not set(again["segment_id"]) & set(out["segment_id"])
    assert again["heading"].str.contains("outlook").all()
