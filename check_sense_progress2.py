# -*- coding: utf-8 -*-
"""补充统计：未在批次中的已学词是否有雅思语料命中。"""
import json
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent
work = BASE / "data" / "sense_work"

all_ids = {}
for path in work.glob("batch_*.json"):
    for x in json.loads(path.read_text(encoding="utf-8")):
        all_ids[str(x["voc_id"])] = x["word"]

hits_ids = set()
for name in ("hits.json", "hits_all.json", "hits_rest.json"):
    p = work / name
    if p.exists():
        for x in json.loads(p.read_text(encoding="utf-8")):
            hits_ids.add(str(x["voc_id"]))

conn = sqlite3.connect(str(BASE / "study.db"))
conn.row_factory = sqlite3.Row
rows = conn.execute("""
    SELECT s.voc_id, s.vocabulary,
           (SELECT COUNT(*) FROM word_examples e WHERE e.voc_id = s.voc_id) AS cnt
    FROM study_list s
    WHERE s.voc_id IS NOT NULL AND TRIM(s.vocabulary) <> '' AND s.state > 0
""").fetchall()

no_ex = [r for r in rows if r["cnt"] == 0]
not_in_batches = [r for r in no_ex if str(r["voc_id"]) not in all_ids]
with_hits = [r for r in not_in_batches if str(r["voc_id"]) in hits_ids]
without_hits = [r for r in not_in_batches if str(r["voc_id"]) not in hits_ids]

print("未入批次的已学无例句词:", len(not_in_batches))
print("  其中语料库有命中:", len(with_hits))
print("  语料库无命中:", len(without_hits))
print("无命中词:", ", ".join(r["vocabulary"] for r in without_hits))
print("有命中词:", ", ".join(r["vocabulary"] for r in with_hits))
conn.close()
