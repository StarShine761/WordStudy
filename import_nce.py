# -*- coding: utf-8 -*-
"""Import 新概念英语 exercise data (data/nce/<book>/*.json) into study.db."""
import argparse
import glob
import json
import os
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data", "nce")

SCHEMA = """
CREATE TABLE IF NOT EXISTS nce_book (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    series TEXT,
    source TEXT,
    total_units INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nce_unit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES nce_book(id),
    unit_no INTEGER NOT NULL,
    lesson_from INTEGER,
    lesson_to INTEGER,
    title_en TEXT,
    page_from INTEGER,
    page_to INTEGER,
    UNIQUE(book_id, unit_no)
);
CREATE TABLE IF NOT EXISTS nce_section (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id INTEGER NOT NULL REFERENCES nce_unit(id),
    section_no TEXT,
    title TEXT,
    qtype TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    bank TEXT,
    context TEXT
);
CREATE TABLE IF NOT EXISTS nce_question (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    section_id INTEGER NOT NULL REFERENCES nce_section(id),
    unit_id INTEGER NOT NULL REFERENCES nce_unit(id),
    seq INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    instruction TEXT,
    options TEXT,
    answers TEXT NOT NULL,
    blank_count INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS nce_attempt (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL,
    user_answer TEXT,
    is_correct INTEGER NOT NULL,
    hint_used INTEGER NOT NULL DEFAULT 0,
    mode TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    answered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nce_wrong (
    question_id INTEGER PRIMARY KEY,
    wrong_count INTEGER NOT NULL DEFAULT 0,
    last_action TEXT,
    last_user_answer TEXT,
    last_wrong_at TEXT,
    last_correct_at TEXT
);
CREATE TABLE IF NOT EXISTS nce_grade_cache (
    fingerprint TEXT PRIMARY KEY,
    kind TEXT,
    ok INTEGER NOT NULL,
    issues TEXT,
    model TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS nce_progress (
    unit_id INTEGER PRIMARY KEY REFERENCES nce_unit(id),
    last_index INTEGER NOT NULL,
    total INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nce_question_unit ON nce_question(unit_id);
CREATE INDEX IF NOT EXISTS idx_nce_question_section ON nce_question(section_id);
CREATE INDEX IF NOT EXISTS idx_nce_attempt_question ON nce_attempt(question_id);
"""


def ensure_schema(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def _load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _validate_unit(unit, path):
    problems = []
    for section in unit.get("sections", []):
        qtype = section.get("qtype")
        if qtype not in {"spell", "choice", "wordform", "transform", "translate",
                         "dialogue", "cloze", "reading"}:
            problems.append("未知题型 %s" % qtype)
        for item in section.get("items", []):
            if not item.get("prompt"):
                problems.append("%s 第%s题缺题干" % (section.get("no"), item.get("seq")))
            if qtype in {"choice", "cloze", "reading"}:
                if not item.get("options") or not item.get("answers"):
                    problems.append("%s 第%s题缺选项或答案" % (section.get("no"), item.get("seq")))
            elif qtype in {"spell", "wordform"}:
                blanks = item.get("blanks") or []
                if not blanks:
                    problems.append("%s 第%s题缺空格答案" % (section.get("no"), item.get("seq")))
                for blank in blanks:
                    if not blank.get("answers"):
                        problems.append("%s 第%s题有空缺答案" % (section.get("no"), item.get("seq")))
            else:
                if not item.get("answers"):
                    problems.append("%s 第%s题缺参考答案" % (section.get("no"), item.get("seq")))
    if problems:
        raise ValueError("%s 数据校验失败：\n  " % path + "\n  ".join(problems))


def import_book(conn, book_dir):
    meta = _load_json(os.path.join(book_dir, "book.json"))
    book_id = meta["book_id"]
    conn.execute(
        "INSERT INTO nce_book (id, title, series, source, total_units) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET title=excluded.title, series=excluded.series, "
        "source=excluded.source, total_units=excluded.total_units",
        (book_id, meta.get("title", book_id), meta.get("series", ""),
         meta.get("source", ""), int(meta.get("total_units") or 0)),
    )

    unit_files = sorted(glob.glob(os.path.join(book_dir, "unit*.json")))
    units = 0
    questions = 0
    for path in unit_files:
        unit = _load_json(path)
        _validate_unit(unit, path)
        cur = conn.execute(
            "INSERT INTO nce_unit (book_id, unit_no, lesson_from, lesson_to, title_en, page_from, page_to) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(book_id, unit_no) DO UPDATE SET lesson_from=excluded.lesson_from, "
            "lesson_to=excluded.lesson_to, title_en=excluded.title_en, "
            "page_from=excluded.page_from, page_to=excluded.page_to",
            (book_id, int(unit["unit_no"]), unit.get("lesson_from"), unit.get("lesson_to"),
             unit.get("title_en", ""), unit.get("page_from"), unit.get("page_to")),
        )
        unit_id = conn.execute(
            "SELECT id FROM nce_unit WHERE book_id=? AND unit_no=?",
            (book_id, int(unit["unit_no"])),
        ).fetchone()[0]

        old_sections = [r[0] for r in conn.execute(
            "SELECT id FROM nce_section WHERE unit_id=?", (unit_id,))]
        if old_sections:
            marks = ",".join("?" * len(old_sections))
            conn.execute("DELETE FROM nce_question WHERE section_id IN (%s)" % marks, old_sections)
            conn.execute("DELETE FROM nce_section WHERE unit_id=?", (unit_id,))

        for section_index, section in enumerate(unit.get("sections", []), start=1):
            section_cur = conn.execute(
                "INSERT INTO nce_section (unit_id, section_no, title, qtype, seq, bank, context) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (unit_id, section.get("no", ""), section.get("title", ""),
                 section["qtype"], section_index,
                 json.dumps(section.get("bank"), ensure_ascii=False) if section.get("bank") else None,
                 json.dumps(section.get("context"), ensure_ascii=False) if section.get("context") else None),
            )
            section_id = section_cur.lastrowid
            qtype = section["qtype"]
            for item in section.get("items", []):
                if qtype in {"choice", "cloze", "reading"}:
                    answers = [[str(a).strip().upper()] for a in item["answers"]]
                    blank_count = 1
                elif qtype in {"spell", "wordform"}:
                    blanks = item.get("blanks") or []
                    answers = [list(b.get("answers") or []) for b in blanks]
                    blank_count = max(1, len(answers))
                elif qtype == "dialogue":
                    answers = [[str(a)] for a in item.get("answers") or []]
                    blank_count = 1
                else:
                    answers = [list(item.get("answers") or [])]
                    blank_count = 1
                conn.execute(
                    "INSERT INTO nce_question (section_id, unit_id, seq, prompt, instruction, "
                    "options, answers, blank_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (section_id, unit_id, int(item.get("seq") or 0), item["prompt"],
                     item.get("instruction"),
                     json.dumps(item.get("options"), ensure_ascii=False) if item.get("options") else None,
                     json.dumps(answers, ensure_ascii=False), blank_count),
                )
                questions += 1
        units += 1

    conn.commit()
    return units, questions


def import_all(conn, data_dir=DATA_DIR):
    book_dirs = [d for d in glob.glob(os.path.join(data_dir, "*")) if os.path.isdir(d)]
    if not book_dirs:
        print("没有找到题库目录：%s" % data_dir)
        return 0, 0
    total_units = total_questions = 0
    for book_dir in sorted(book_dirs):
        if not os.path.exists(os.path.join(book_dir, "book.json")):
            continue
        units, questions = import_book(conn, book_dir)
        print("导入 %s：%d 个单元，%d 道题" % (os.path.basename(book_dir), units, questions))
        total_units += units
        total_questions += questions
    return total_units, total_questions


def verify(conn):
    row = conn.execute("SELECT COUNT(*) FROM nce_question").fetchone()
    print("题库总量：%d 题" % (row[0] or 0))
    print("-" * 60)
    rows = conn.execute("""
        SELECT b.title, u.unit_no, u.lesson_from, u.lesson_to, u.title_en,
               COUNT(q.id) AS total
        FROM nce_unit u
        JOIN nce_book b ON b.id = u.book_id
        LEFT JOIN nce_question q ON q.unit_id = u.id
        GROUP BY u.id ORDER BY b.id, u.unit_no
    """).fetchall()
    for title, unit_no, lf, lt, title_en, total in rows:
        print("%s 单元%02d (Lesson %s-%s) %s  %d 题" %
              (title, unit_no, lf, lt, (title_en or "")[:34], total))
    print("-" * 60)
    rows = conn.execute("""
        SELECT qtype, COUNT(*) FROM nce_question q
        JOIN nce_section s ON s.id = q.section_id
        GROUP BY qtype ORDER BY COUNT(*) DESC
    """).fetchall()
    for qtype, total in rows:
        print("  %-10s %d" % (qtype, total))
    empty = conn.execute("""
        SELECT COUNT(*) FROM nce_question
        WHERE answers IS NULL OR answers = '' OR answers = '[]' OR answers = '[[]]'
    """).fetchone()[0]
    print("无答案题目：%d" % empty)
    return empty


def main():
    parser = argparse.ArgumentParser(description="导入新概念英语题库")
    parser.add_argument("--db", default=os.path.join(BASE_DIR, "study.db"))
    parser.add_argument("--book", help="只导入某一册，如 b1")
    parser.add_argument("--verify", action="store_true", help="只打印题库统计")
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    ensure_schema(conn)
    if args.verify:
        verify(conn)
    elif args.book:
        book_dir = os.path.join(DATA_DIR, args.book)
        units, questions = import_book(conn, book_dir)
        print("导入 %s：%d 个单元，%d 道题" % (args.book, units, questions))
        verify(conn)
    else:
        import_all(conn)
        verify(conn)
    conn.close()


if __name__ == "__main__":
    sys.exit(main() or 0)
