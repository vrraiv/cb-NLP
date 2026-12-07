import json, sys
import glob
from pathlib import Path
import pandas as pd
out_dir = Path(sys.argv[1])
# Models' answers for the review view: only for items listed in the hand-label snapshot given as
# the second argument (labelled before the models ran), so unlabelled items stay blind.
review = {}
if len(sys.argv) > 2:
    before = {x["item"] for x in json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))}
    for name, model in (("opus", "claude-opus-5-5"), ("sonnet", "claude-sonnet-5-5"), ("haiku", "claude-haiku-5-5")):
        files = sorted(glob.glob(f"data/labels/llm/hand_sample__{model}__*.parquet"))
        if not files:
            continue
        for r in pd.read_parquet(files[-1]).to_dict("records"):
            if r["item"] in before and not r.get("error"):
                review.setdefault(int(r["item"]), {})[name] = {k: r[k] or "" for k in ("subject", "topic", "direction", "risk", "risk_to", "note")}
seg = pd.read_parquet("data/processed/segments.parquet", columns=["segment_id", "labelable", "seg_type", "section", "doc_role"]).set_index("segment_id")
tr = pd.read_csv("data/labels/hand_sample_v0.2_translations.csv", dtype=str).set_index("item").text_en.to_dict()
# English for the Spanish neighbours of a Spanish sentence, keyed by (doc_id, Spanish text)
from cb_nlp.normalize import translate
full = pd.read_parquet("data/processed/segments.parquet")
spanish = full[(full.language == "es") & (full.bank == "banxico")]
spanish = spanish[spanish.doc_id.isin(spanish[spanish.segment_id.isin(pd.read_csv("data/labels/hand_sample_v0.2.csv", dtype=str).segment_id)].doc_id)]
en = translate.english_text(spanish)
context_en = {(d, t): e for d, t, e in zip(spanish.doc_id, spanish.text, en.text_en) if isinstance(e, str)}
BANK = {"fed": "Fed", "ecb": "ECB", "boe": "BoE", "boj": "BoJ", "boc": "BoC", "rba": "RBA", "snb": "SNB", "norges": "Norges Bank", "bok": "BoK", "rbi": "RBI", "banxico": "Banxico"}
WHY = {"admin": "a closing or administrative line", "footnote": "an endnote", "caption": "a chart source line"}
items, seeds = [], []
for name, label in (("hand_sample_v0.2.csv", "Corpus (1 to 99)"), ("hand_sample_v0.2_speeches.csv", "Speeches (100 to 121)"), ("hand_sample_v0.2_speeches_outlook.csv", "Speeches on the outlook (122 to 143)")):
    h = pd.read_csv("data/labels/" + name, dtype=str).fillna("")
    for r in h.to_dict("records"):
        skip = ""
        if r["segment_id"] in seg.index and not seg.labelable[r["segment_id"]]:
            s = seg.loc[r["segment_id"]]
            skip = "a reprinted resolution" if s.section == "annex" else WHY.get(s.seg_type, "this document type is not classified")
        date = pd.to_datetime(r["release_date"]).date().isoformat() if r["release_date"] else ""
        items.append({
            "item": int(r["item"]), "set": label, "bank": r["bank"], "bank_name": BANK.get(r["bank"], r["bank"].upper()),
            "kind": r["doc_subtype"].replace("_", " "), "date": date, "heading": r["heading"][:90],
            "before": r["context_before"], "text": r["text"], "after": r["context_after"],
            "text_en": tr.get(r["item"], ""), "skip": skip, "models": review.get(int(r["item"])),
            "before_en": context_en.get((r["segment_id"].rsplit("_", 2)[0], r["context_before"]), "") if r["item"] in tr else "",
            "after_en": context_en.get((r["segment_id"].rsplit("_", 2)[0], r["context_after"]), "") if r["item"] in tr else "",
        })
        lab = {k: r[k] for k in ("subject", "topic", "direction", "risk", "risk_to")}
        if any(lab.values()) or r["unsure"] or (r["comment"] and r["comment"] != "spanish"):
            seeds.append({"item": int(r["item"]), **lab, "unsure": bool(r["unsure"]), "comment": "" if r["comment"] == "spanish" else r["comment"]})
blob = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")
html = (out_dir / "template.html").read_text(encoding="utf-8").replace("__ITEMS__", blob)
(out_dir / "index.html").write_text(html, encoding="utf-8", newline="")
(out_dir / "seeds.json").write_text(json.dumps(seeds, ensure_ascii=False), encoding="utf-8")
print(len(items), "items;", sum(bool(i["skip"]) for i in items), "skipped;", len(seeds), "seed labels;", len(html), "bytes")
print([i["item"] for i in items if i["skip"]], [(i["item"], bool(i["before_en"]), bool(i["after_en"])) for i in items if i["text_en"]])
