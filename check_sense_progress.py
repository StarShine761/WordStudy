# -*- coding: utf-8 -*-
"""统计 sense_work 批次与例句缓存进度（临时脚本，用完删除）。"""
import json
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent
work = BASE / "data" / "sense_work"

conn = sqlite3.connect(str(BASE / "study.db"))
conn.row_factory = sqlite3.Row

batches = {}
all_ids = {}
for path in sorted(work.glob("batch_*.json"), key=lambda p: int(p.stem.split("_")[1])):
    data = json.loads(path.read_text(encoding="utf-8"))
    ids = [str(x["voc_id"]) for x in data]
    batches[path.stem] = ids
    for x in data:
        all_ids.setdefault(str(x["voc_id"]), x["word"])

print("批次数量:", len(batches))
for name, ids in batches.items():
    print("%s: %s 词" % (name, len(ids)))
print("总词数（去重）:", len(all_ids))

# 全量学习列表状态
rows = conn.execute("""
    SELECT s.voc_id, s.vocabulary,
           (SELECT COUNT(*) FROM word_examples e WHERE e.voc_id = s.voc_id) AS cnt
    FROM study_list s
    WHERE s.voc_id IS NOT NULL AND TRIM(s.vocabulary) <> '' AND s.state > 0
""").fetchall()
print("study_list 已学词:", len(rows))
no_examples = {str(r["voc_id"]): r["vocabulary"] for r in rows if r["cnt"] == 0}
print("完全无例句:", len(no_examples))
in_batches_no_examples = {k: v for k, v in no_examples.items() if k in all_ids}
print("无例句且在批次里:", len(in_batches_no_examples))
print("无例句且不在任何批次:", len(no_examples) - len(in_batches_no_examples))

coverage = conn.execute("SELECT COUNT(DISTINCT voc_id) FROM word_examples").fetchone()[0]
print("word_examples 覆盖词数:", coverage)

# 检查每个 senses_N 是否覆盖其批次
for path in sorted(work.glob("senses_*.json"), key=lambda p: int(p.stem.split("_")[1])):
    data = json.loads(path.read_text(encoding="utf-8"))
    n = int(path.stem.split("_")[1])
    batch = batches.get("batch_%d" % n, [])
    got = {str(x.get("voc_id")) for x in data}
    missing = [all_ids.get(i, i) for i in batch if i not in got]
    extra = [str(x.get("word")) for x in data if str(x.get("voc_id")) not in batch]
    print("%s: %s/%s" % (path.stem, len(got), len(batch)),
          ("缺少:" + ",".join(missing)) if missing else "",
          ("多余:" + ",".join(extra)) if extra else "")

print("\n未覆盖的批次:")
for name, ids in batches.items():
    if not (work / (name.replace("batch", "senses") + ".json")).exists():
        print(" ", name, "->", ", ".join(all_ids[i] for i in ids))

conn.close()
