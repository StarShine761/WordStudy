# -*- coding: utf-8 -*-
"""从本地雅思阅读真题里抽取已学词的真实句子，用于判断雅思常考义项。"""
import argparse
import json
import re
import sqlite3
from pathlib import Path

from sentence_examples import inflection_pattern

BASE_DIR = Path(__file__).resolve().parent
CORPUS_DIR = BASE_DIR / "data" / "ielts_reading_src" / "exams"


def _collect_text(node, out):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "text" and isinstance(value, str):
                out.append(value)
            else:
                _collect_text(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect_text(value, out)


def load_sentences(corpus_dir=CORPUS_DIR):
    """返回 [(句子, exam_id)]，只保留长度适合做例句的整句。"""
    sentences = []
    for path in sorted(Path(corpus_dir).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        parts = []
        _collect_text(data.get("passageBlocks", []), parts)
        text = re.sub(r"\s+", " ", " ".join(parts))
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            sentence = sentence.strip()
            if 30 <= len(sentence) <= 260:
                sentences.append((sentence, str(data.get("examId") or path.stem)))
    return sentences


def count_hits(word, sentences):
    pattern = inflection_pattern(word)
    if not pattern:
        return 0
    return sum(1 for sentence, _ in sentences if re.search(pattern, sentence, re.IGNORECASE))


def hits_for(word, sentences, limit=8):
    pattern = inflection_pattern(word)
    if not pattern:
        return []
    found, seen = [], set()
    for sentence, exam in sentences:
        if sentence in seen or not re.search(pattern, sentence, re.IGNORECASE):
            continue
        seen.add(sentence)
        found.append({"sentence": sentence, "exam": exam})
        if len(found) >= limit:
            break
    return found


def learned_words(study_db, vocab_db):
    study = sqlite3.connect(study_db)
    try:
        rows = study.execute("""
            SELECT voc_id, vocabulary FROM study_list
            WHERE state > 0 AND voc_id IS NOT NULL AND TRIM(vocabulary) <> ''
        """).fetchall()
    finally:
        study.close()
    meanings = {}
    if Path(vocab_db).exists():
        vocab = sqlite3.connect(vocab_db)
        try:
            ids = [str(row[0]) for row in rows]
            marks = ",".join("?" for _ in ids)
            found = vocab.execute(
                "SELECT vc_id, vc_interpretation FROM VOC_TB WHERE vc_id IN (%s)" % marks, ids
            ).fetchall()
            meanings = {str(row[0]): str(row[1] or "").strip() for row in found}
        except sqlite3.Error:
            meanings = {}
        finally:
            vocab.close()
    return [{"voc_id": str(row[0]), "word": str(row[1]).strip(),
             "meaning": meanings.get(str(row[0]), "")} for row in rows]


def main():
    parser = argparse.ArgumentParser(description="抽取已学词在雅思阅读真题中的原句")
    parser.add_argument("--top", type=int, default=100)
    parser.add_argument("--limit", type=int, default=8, help="每个词最多保留几句")
    parser.add_argument("--study-db", default=str(BASE_DIR / "study.db"))
    parser.add_argument("--vocab-db", default=str(BASE_DIR / "word_learn.db"))
    parser.add_argument("--out", default=str(BASE_DIR / "data" / "sense_work" / "hits.json"))
    args = parser.parse_args()

    sentences = load_sentences()
    words = learned_words(args.study_db, args.vocab_db)
    ranked = []
    for item in words:
        total = count_hits(item["word"], sentences)
        if total:
            ranked.append((total, item))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["word"]))

    result = []
    for total, item in ranked[:args.top]:
        result.append({
            "voc_id": item["voc_id"],
            "word": item["word"],
            "meaning": item["meaning"],
            "total_hits": total,
            "hits": hits_for(item["word"], sentences, args.limit),
        })
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print("真题句子 %s 条；命中已学词 %s 个；已写出前 %s 个到 %s" %
          (len(sentences), len(ranked), len(result), out))


if __name__ == "__main__":
    main()
