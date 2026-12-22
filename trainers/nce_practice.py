# -*- coding: utf-8 -*-
"""新概念英语练习（功能 11）。

题库来自 data/nce/<book>/unitNN.json，导入后存在 nce_* 系列表。
练习结果只写入 nce_attempt / nce_wrong，不改动 study_list 的 FSRS 状态。
"""
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import time
from datetime import datetime

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from ai.base import AIClientError
from ai.deepseek_client import DeepSeekClient
from ai.translation_grader import TranslationGrader
from import_nce import ensure_schema

C_HEAD = "\033[1;33m"
C_OK = "\033[1;32m"
C_ERR = "\033[1;31m"
C_NOTE = "\033[1;35m"
C_DIM = "\033[2m"
C_RESET = "\033[0m"

QTYPE_NAMES = {
    "spell": "Spelling",
    "choice": "Multiple choice",
    "wordform": "Word form",
    "dialogue": "Dialogue",
    "transform": "Transformation",
    "translate": "Translation",
    "cloze": "Cloze",
    "reading": "Reading",
}

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"
BLANK_RE = re.compile(r"_{2,}")

TRANSFORM_SYSTEM_PROMPT = """你是英语句型转换判分员。判断学生答案是否完成指定转换，并且句意与原句一致、语法拼写正确。
i=逐条指出具体错误，格式“错误片段 → 正确写法（原因）”，用“；”分隔，最多2条，每条不超过40字；全对时为空字符串。
只输出JSON：{"ok":1,"i":""}"""


class _StopSession(Exception):
    """用户按 q 退出当前练习。"""


def norm_text(value):
    s = str(value or "").strip().lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"\s+", " ", s)
    s = s.strip()
    s = re.sub(r"[.!?。！？,，;；:：\"']+$", "", s).strip()
    return s


def loose_text(value):
    s = norm_text(value)
    return re.sub(r"[\W_]+", "", s, flags=re.UNICODE)


class NcePractice:
    def __init__(self, app=None, db_path="study.db", config_path="user_config.json"):
        self.app = app
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.db_path = db_path if os.path.isabs(db_path) else os.path.join(base, db_path)
        self.config_path = config_path
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._grader = None
        self._client = None
        self._ensure_schema()

    # ------------------------------------------------------------ 基础设施

    def _ensure_schema(self):
        ensure_schema(self.conn)

    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _load_config(self):
        path = self.config_path
        if not os.path.isabs(path):
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", path)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _grader_instance(self):
        if self._grader is None:
            self._grader = TranslationGrader(self.db_path, self.config_path)
        return self._grader

    def _ai_client(self):
        if self._client is None:
            section = self._load_config().get("translation_grader") or {}
            api_key = str(os.environ.get("DEEPSEEK_GRADER_API_KEY")
                          or section.get("api_key") or "").strip()
            if not api_key:
                return None
            self._client = DeepSeekClient(
                api_key,
                str(section.get("base_url") or "https://seekapi.cc/v1").rstrip("/"),
                str(section.get("model") or "deepseek-v4.1-flash-1017"),
                int(section.get("timeout") or 45),
            )
        return self._client

    # ------------------------------------------------------------ 数据读取

    def _books(self):
        return self.conn.execute("""
            SELECT b.*, COUNT(u.id) AS unit_count,
                   COALESCE(SUM((SELECT COUNT(*) FROM nce_question q WHERE q.unit_id=u.id)), 0) AS question_count
            FROM nce_book b JOIN nce_unit u ON u.book_id=b.id
            GROUP BY b.id ORDER BY b.id
        """).fetchall()

    def _book(self, book_id):
        return self.conn.execute("SELECT * FROM nce_book WHERE id=?", (book_id,)).fetchone()

    def _units(self, book_id):
        return self.conn.execute("""
            SELECT u.*, COUNT(q.id) AS total,
                   COALESCE(SUM(CASE WHEN EXISTS(
                       SELECT 1 FROM nce_attempt a WHERE a.question_id=q.id AND a.is_correct=1
                   ) THEN 1 ELSE 0 END), 0) AS done
            FROM nce_unit u LEFT JOIN nce_question q ON q.unit_id=u.id
            WHERE u.book_id=? GROUP BY u.id ORDER BY u.unit_no
        """, (book_id,)).fetchall()

    def _questions(self, unit_id=None, book_id=None, qtype=None):
        sql = ["""
            SELECT q.*, s.qtype, s.section_no, s.title AS section_title,
                   s.bank, s.context, s.seq AS section_seq, u.unit_no,
                   u.lesson_from, u.lesson_to, u.title_en, u.book_id
            FROM nce_question q
            JOIN nce_section s ON s.id=q.section_id
            JOIN nce_unit u ON u.id=q.unit_id
            WHERE 1=1
        """]
        params = []
        if unit_id is not None:
            sql.append("AND q.unit_id=?")
            params.append(unit_id)
        if book_id is not None:
            sql.append("AND u.book_id=?")
            params.append(book_id)
        if qtype is not None:
            sql.append("AND s.qtype=?")
            params.append(qtype)
        sql.append("ORDER BY u.unit_no, s.seq, q.seq")
        return self.conn.execute(" ".join(sql), params).fetchall()

    def _qtypes(self, book_id):
        rows = self.conn.execute("""
            SELECT s.qtype, COUNT(*) AS n FROM nce_question q
            JOIN nce_section s ON s.id=q.section_id
            JOIN nce_unit u ON u.id=q.unit_id
            WHERE u.book_id=? GROUP BY s.qtype
        """, (book_id,)).fetchall()
        order = list(QTYPE_NAMES)
        return sorted(rows, key=lambda r: (order.index(r["qtype"])
                                           if r["qtype"] in order else 99))

    def _wrong_questions(self, limit=None):
        sql = """
            SELECT q.*, s.qtype, s.section_no, s.title AS section_title,
                   s.bank, s.context, u.unit_no, u.lesson_from, u.lesson_to,
                   u.title_en, u.book_id,
                   w.wrong_count, w.last_action, w.last_wrong_at
            FROM nce_wrong w
            JOIN nce_question q ON q.id=w.question_id
            JOIN nce_section s ON s.id=q.section_id
            JOIN nce_unit u ON u.id=q.unit_id
            ORDER BY CASE WHEN w.last_action='wrong' THEN 0 ELSE 1 END,
                     CASE WHEN w.last_action='wrong' THEN w.last_wrong_at END DESC,
                     w.last_correct_at DESC
        """
        rows = list(self.conn.execute(sql).fetchall())
        return rows[:limit] if limit else rows

    # ------------------------------------------------------------ 进度

    def _progress(self, unit_id):
        return self.conn.execute(
            "SELECT * FROM nce_progress WHERE unit_id=?", (unit_id,)
        ).fetchone()

    def _save_progress(self, unit_id, index, total):
        """记录单元内做到第几题（0 基）；做到最后一题视为本单元完结，清空进度。"""
        if index >= total - 1:
            self.conn.execute("DELETE FROM nce_progress WHERE unit_id=?", (unit_id,))
        else:
            self.conn.execute(
                "INSERT INTO nce_progress (unit_id, last_index, total, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(unit_id) DO UPDATE SET "
                "last_index=excluded.last_index, total=excluded.total, "
                "updated_at=excluded.updated_at",
                (unit_id, index, total, datetime.now().isoformat(timespec="seconds")),
            )
        self.conn.commit()

    # ------------------------------------------------------------ 记录

    def _record(self, question, user_answer, ok, mode, hint_used=False, duration_ms=0):
        now = datetime.now().isoformat(timespec="seconds")
        self.conn.execute(
            "INSERT INTO nce_attempt (question_id, user_answer, is_correct, hint_used, "
            "mode, duration_ms, answered_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (question["id"], user_answer, 1 if ok else 0, 1 if hint_used else 0,
             mode, duration_ms, now),
        )
        if ok:
            self.conn.execute("""
                INSERT INTO nce_wrong (question_id, wrong_count, last_action, last_user_answer, last_correct_at)
                VALUES (?, 0, 'correct', ?, ?)
                ON CONFLICT(question_id) DO UPDATE SET
                    last_action='correct', last_user_answer=excluded.last_user_answer,
                    last_correct_at=excluded.last_correct_at
            """, (question["id"], user_answer, now))
        else:
            self.conn.execute("""
                INSERT INTO nce_wrong (question_id, wrong_count, last_action, last_user_answer, last_wrong_at)
                VALUES (?, 1, 'wrong', ?, ?)
                ON CONFLICT(question_id) DO UPDATE SET
                    wrong_count=wrong_count+1, last_action='wrong',
                    last_user_answer=excluded.last_user_answer,
                    last_wrong_at=excluded.last_wrong_at
            """, (question["id"], user_answer, now))
        self.conn.commit()

    # ------------------------------------------------------------ 判分

    def _answers_of(self, question):
        try:
            data = json.loads(question["answers"] or "[]")
        except ValueError:
            return []
        return [list(x) if isinstance(x, (list, tuple)) else [str(x)] for x in data]

    def _match(self, candidates, user):
        if not user:
            return False
        user_norm, user_loose = norm_text(user), loose_text(user)
        for item in candidates:
            if user_norm == norm_text(item) or user_loose == loose_text(item):
                return True
        return False

    def _grade_transform(self, question, user, reference):
        client = self._ai_client()
        if client is None:
            return None
        fingerprint = hashlib.sha256(("\n".join([
            "nce-transform-v1", question["prompt"], question["instruction"] or "",
            reference, norm_text(user),
        ])).encode("utf-8")).hexdigest()
        row = self.conn.execute(
            "SELECT ok, issues FROM nce_grade_cache WHERE fingerprint=?", (fingerprint,)
        ).fetchone()
        if row:
            try:
                issues = json.loads(row["issues"] or "[]")
            except ValueError:
                issues = []
            return bool(row["ok"]), issues

        prompt = "原句：%s\n要求：%s\n参考答案：%s\n学生答案：%s" % (
            question["prompt"], question["instruction"] or "", reference, user)
        try:
            raw = client.chat_json(TRANSFORM_SYSTEM_PROMPT, prompt, temperature=0,
                                   max_tokens=400,
                                   extra_payload={"thinking": {"type": "disabled"}})
        except (AIClientError, Exception):
            return None
        ok = bool(raw.get("ok", raw.get("verdict", 0)))
        issues = raw.get("i") or []
        if isinstance(issues, str):
            issues = [issues]
        issues = [str(x).strip() for x in issues if str(x).strip()] if isinstance(issues, list) else []
        self.conn.execute(
            "INSERT OR REPLACE INTO nce_grade_cache (fingerprint, kind, ok, issues, model, created_at) "
            "VALUES (?, 'transform', ?, ?, ?, ?)",
            (fingerprint, 1 if ok else 0, json.dumps(issues, ensure_ascii=False),
             getattr(client, "model", ""), int(time.time())),
        )
        self.conn.commit()
        return ok, issues

    def _grade_sentence(self, question, user, answers):
        reference = answers[0][0] if answers and answers[0] else ""
        if self._match([a for group in answers for a in group], user):
            return True, []
        qtype = question["qtype"]
        if qtype == "translate":
            try:
                result = self._grader_instance().grade(question["prompt"], reference, user, "")
            except Exception:
                return False, []
            if result.get("verdict"):
                return True, []
            return False, result.get("issues") or []
        if qtype == "transform":
            graded = self._grade_transform(question, user, reference)
            if graded:
                return graded
        return False, []

    # ------------------------------------------------------------ 出题

    def _print_section_head(self, question):
        section = "[%s %s]" % (question["section_no"] or "", question["section_title"] or "")
        print("\n%s%s%s" % (C_HEAD, section, C_RESET))
        try:
            bank = json.loads(question["bank"]) if question["bank"] else None
        except ValueError:
            bank = None
        if bank:
            print("%sWords: %s%s" % (C_DIM, " / ".join(bank), C_RESET))

    def _print_dialogue(self, question):
        try:
            context = json.loads(question["context"]) if question["context"] else []
        except ValueError:
            context = []
        if not context:
            return
        counter = 0
        print("")
        for line in context:
            pieces = []
            cursor = 0
            for match in BLANK_RE.finditer(line):
                pieces.append(line[cursor:match.start()])
                pieces.append("%s____" % CIRCLED[counter] if counter < len(CIRCLED) else "[%d]____" % (counter + 1))
                counter += 1
                cursor = match.end()
            pieces.append(line[cursor:])
            print("  " + "".join(pieces))

    def _print_question(self, question):
        qtype = question["qtype"]
        if qtype != "dialogue":
            print("\n%sQuestion %s%s" % (C_NOTE, question["seq"], C_RESET))
            prompt = question["prompt"]
            if question["instruction"]:
                prompt = "%s  (%s)" % (prompt, question["instruction"])
            for line in prompt.split("\n"):
                print("  " + line)
        if qtype in {"choice", "cloze", "reading"}:
            try:
                options = json.loads(question["options"] or "[]")
            except ValueError:
                options = []
            for index, option in enumerate(options):
                print("    %s. %s" % (chr(65 + index), option))

    def _ask(self, prompt):
        try:
            raw = input(prompt)
        except EOFError:
            raise _StopSession()
        return raw.strip()

    def _ask_until_valid(self, prompt, validator):
        while True:
            value = self._ask(prompt)
            if value.lower() == "q":
                raise _StopSession()
            if value == "9":
                return "9"
            if value == "":
                return ""
            if validator is None or validator(value):
                return value
            print("%sInvalid input, try again (9=show answer, q=quit)%s" % (C_ERR, C_RESET))

    def _eval_question(self, question, mode):
        """交互式做完一道题，返回 (answered, correct, wrong_item)。"""
        answers = self._answers_of(question)
        qtype = question["qtype"]
        self._print_question(question)
        started = time.time()
        user_parts = []
        all_ok = True
        issues = []

        if qtype in {"choice", "cloze", "reading"}:
            option_count = 1
            try:
                option_count = max(1, len(json.loads(question["options"] or "[]")))
            except ValueError:
                pass
            valid = {chr(65 + i) for i in range(option_count)}
            value = self._ask_until_valid("  Your choice (A-%s): " % chr(64 + option_count),
                                          lambda v: v.upper() in valid)
            if value == "":
                print("%s  Skipped (not scored)%s" % (C_DIM, C_RESET))
                return False, False, None
            if value == "9":
                print("%s  Answer: %s%s" % (C_HEAD, " / ".join(answers[0] if answers else []), C_RESET))
                self._record(question, "9", False, mode, True,
                             int((time.time() - started) * 1000))
                return True, False, (question, "9", answers)
            user = value.upper()
            ok = self._match([a for group in answers for a in group], user)
            user_parts.append(user)
        elif qtype == "dialogue":
            blank_index = int(question["seq"]) - 1
            print("  %s%s%s" % (C_DIM, question["prompt"], C_RESET))
            print("  %sBlank %d%s" % (C_DIM, blank_index + 1, C_RESET))
            value = self._ask_until_valid("  Blank %d: " % (blank_index + 1), None)
            if value == "":
                print("%s  Skipped (not scored)%s" % (C_DIM, C_RESET))
                return False, False, None
            if value == "9":
                print("%s  Answer: %s%s" % (C_HEAD, " / ".join(answers[0] if answers else []), C_RESET))
                self._record(question, "9", False, mode, True,
                             int((time.time() - started) * 1000))
                return True, False, (question, "9", answers)
            ok = self._match(answers[0] if answers else [], value)
            user_parts.append(value)
        else:
            for index, group in enumerate(answers, start=1):
                label = "Blank %d" % index if len(answers) > 1 else "Answer"
                value = self._ask_until_valid("  %s: " % label, None)
                if value == "":
                    print("%s  Skipped (not scored)%s" % (C_DIM, C_RESET))
                    return False, False, None
                if value == "9":
                    flat = " / ".join("/".join(g) for g in answers)
                    print("%s  Answer: %s%s" % (C_HEAD, flat, C_RESET))
                    self._record(question, "9", False, mode, True,
                                 int((time.time() - started) * 1000))
                    return True, False, (question, "9", answers)
                if not self._match(group, value):
                    all_ok = False
                user_parts.append(value)
            ok = all_ok
            if not ok and qtype in {"transform", "translate"}:
                ai_ok, issues = self._grade_sentence(question, user_parts[0] if user_parts else "", answers)
                ok = ai_ok

        user = " | ".join(user_parts)
        duration = int((time.time() - started) * 1000)
        self._record(question, user, ok, mode, False, duration)

        flat_answer = " / ".join("/".join(g) for g in answers)
        if ok:
            print("%s  Correct%s" % (C_OK, C_RESET))
        else:
            print("%s  Wrong. Answer: %s%s" % (C_ERR, flat_answer, C_RESET))
            if issues:
                for item in issues[:3]:
                    print("%s    · %s%s" % (C_ERR, item, C_RESET))
        return True, ok, None if ok else (question, user, answers)

    def _run_questions(self, questions, mode, title, shuffle=False,
                       unit_id=None, start_index=0):
        if not questions:
            print("\nNo questions to practice.")
            return
        questions = list(questions)
        if shuffle:
            random.shuffle(questions)
        total = len(questions)
        start_index = max(0, min(start_index, total - 1))
        if start_index:
            title = "%s (continue from Q%d)" % (title, start_index + 1)
        print("\n" + "=" * 60)
        print("%s (%d questions, 9=show answer, q=quit)" % (title, total))
        print("=" * 60)
        answered = correct = 0
        wrong_items = []
        last_section = None
        try:
            for offset in range(start_index, total):
                question = questions[offset]
                key = (question["unit_id"], question["section_id"])
                if key != last_section:
                    self._print_section_head(question)
                    if question["qtype"] == "dialogue":
                        self._print_dialogue(question)
                    last_section = key
                done, ok, wrong = self._eval_question(question, mode)
                if done:
                    answered += 1
                    if ok:
                        correct += 1
                    elif wrong:
                        wrong_items.append(wrong)
                    if unit_id is not None:
                        self._save_progress(unit_id, offset, total)
        except _StopSession:
            print("\n%sPractice session exited%s" % (C_DIM, C_RESET))
        if answered:
            rate = correct * 100.0 / answered
            print("\n" + "-" * 60)
            print("Done %d, correct %d, accuracy %.1f%%" % (answered, correct, rate))
            if wrong_items:
                print("Wrong:")
                for question, user, answers in wrong_items[:12]:
                    flat = " / ".join("/".join(g) for g in answers)
                    print("  Lesson %s-%s %s %s → %s" % (
                        question["lesson_from"], question["lesson_to"],
                        question["section_no"], question["prompt"].split("\n")[0][:34], flat))
            print("-" * 60)

    # ------------------------------------------------------------ 菜单

    def run(self):
        books = self._books()
        if not books:
            print("\nNo NCE question bank yet. Run: python import_nce.py")
            return
        while True:
            wrong_count = self.conn.execute(
                "SELECT COUNT(*) FROM nce_wrong WHERE last_action='wrong'").fetchone()[0]
            book = books[0] if len(books) == 1 else None
            print("\n" + "=" * 60)
            print("New Concept English practice")
            print("=" * 60)
            for item in books:
                print("  %s: %d units / %d questions" % (item["title"], item["unit_count"], item["question_count"]))
            print("Wrong to review: %d" % wrong_count)
            print("=" * 60)
            print("1. Practice by unit (in section order)")
            print("2. Practice by question type")
            print("3. Unit quiz (shuffled, 15 random questions)")
            print("4. Wrong-question retry")
            print("5. Progress stats")
            print("0. Back")
            print("=" * 60)
            choice = input("Select (0-5): ").strip()
            if choice == "0":
                return
            if choice in {"1", "2", "3"}:
                book = self._choose_book(books)
                if not book:
                    continue
                if choice == "1":
                    self._practice_unit(book)
                elif choice == "2":
                    self._practice_section(book)
                else:
                    self._practice_quiz(book)
            elif choice == "4":
                self._practice_wrong()
            elif choice == "5":
                self._show_stats(books)
            else:
                print("Invalid choice")

    def _choose_book(self, books):
        if len(books) == 1:
            return books[0]
        print("\nSelect a book:")
        for index, book in enumerate(books, start=1):
            print("%d. %s" % (index, book["title"]))
        print("0. Back")
        value = input("Select: ").strip()
        if value == "0" or not value.isdigit():
            return None
        index = int(value) - 1
        return books[index] if 0 <= index < len(books) else None

    def _practice_unit(self, book):
        units = self._units(book["id"])
        if not units:
            print("\nNo units imported for this book.")
            return
        while True:
            progress = {row["unit_id"]: row["last_index"] for row in self.conn.execute(
                "SELECT unit_id, last_index FROM nce_progress")}
            print("\n" + "=" * 60)
            print("%s - select a unit" % book["title"])
            print("=" * 60)
            for unit in units:
                mark = ""
                if unit["id"] in progress and 0 < progress[unit["id"]] < unit["total"]:
                    mark = "  -> Q%d" % (progress[unit["id"]] + 1)
                print("%2d. Lesson %s-%s  %-38s %2d/%2d%s" % (
                    unit["unit_no"], unit["lesson_from"], unit["lesson_to"],
                    (unit["title_en"] or "")[:38], unit["done"], unit["total"], mark))
            print(" 0. Back")
            value = input("Select unit: ").strip()
            if value == "0":
                return
            if not value.isdigit():
                print("Invalid choice")
                continue
            unit_no = int(value)
            unit = next((u for u in units if u["unit_no"] == unit_no), None)
            if not unit:
                print("Invalid choice")
                continue
            questions = self._questions(unit_id=unit["id"])
            start_index = 0
            row = self._progress(unit["id"])
            if row and 0 < row["last_index"] < len(questions):
                start_index = row["last_index"]
            self._run_questions(questions, "unit",
                                "Lesson %s-%s  %s" % (unit["lesson_from"], unit["lesson_to"],
                                                      unit["title_en"] or ""),
                                unit_id=unit["id"], start_index=start_index)

    def _practice_section(self, book):
        rows = self._qtypes(book["id"])
        if not rows:
            print("\nQuestion bank is empty.")
            return
        print("\n" + "=" * 60)
        print("Question type drill - %s" % book["title"])
        print("=" * 60)
        for index, row in enumerate(rows, start=1):
            print("%d. %s (%d questions)" % (index, QTYPE_NAMES.get(row["qtype"], row["qtype"]), row["n"]))
        print("0. Back")
        value = input("Select question type: ").strip()
        if value == "0" or not value.isdigit():
            return
        index = int(value) - 1
        if not 0 <= index < len(rows):
            print("Invalid choice")
            return
        qtype = rows[index]["qtype"]
        count_input = input("Number of questions (Enter=20): ").strip()
        count = int(count_input) if count_input.isdigit() and int(count_input) > 0 else 20
        pool = self._questions(book_id=book["id"], qtype=qtype)
        sample = random.sample(pool, min(count, len(pool)))
        self._run_questions(sample, "drill", "Question type drill - %s" % QTYPE_NAMES.get(qtype, qtype))

    def _practice_quiz(self, book):
        units = self._units(book["id"])
        print("\n" + "=" * 60)
        print("Unit quiz - %s" % book["title"])
        print("=" * 60)
        for unit in units:
            print("%2d. Lesson %s-%s  %s" % (unit["unit_no"], unit["lesson_from"],
                                             unit["lesson_to"], (unit["title_en"] or "")[:38]))
        print(" 0. Back")
        value = input("Select unit: ").strip()
        if value == "0" or not value.isdigit():
            return
        unit = next((u for u in units if u["unit_no"] == int(value)), None)
        if not unit:
            print("Invalid choice")
            return
        pool = self._questions(unit_id=unit["id"])
        sample = random.sample(pool, min(15, len(pool)))
        self._run_questions(sample, "quiz",
                            "Unit quiz Lesson %s-%s" % (unit["lesson_from"], unit["lesson_to"]),
                            shuffle=True)

    def _practice_wrong(self):
        while True:
            rows = self._wrong_questions()
            if not rows:
                print("\nWrong-question list is empty.")
                return
            print("\n" + "=" * 60)
            print("Wrong-question retry (%d)" % len(rows))
            print("=" * 60)
            preview = rows[:20]
            for index, row in enumerate(preview, start=1):
                mark = "to review" if row["last_action"] == "wrong" else "corrected"
                print("%2d. [%s] Lesson %s %s %s" % (
                    index, mark, row["lesson_from"], row["section_no"],
                    row["prompt"].split("\n")[0][:32]))
            print("== Enter to start retry, 0 = back ==")
            value = input("> ").strip()
            if value == "0":
                return
            self._run_questions(rows, "wrong", "Wrong-question retry")

    def _show_stats(self, books):
        print("\n" + "=" * 60)
        print("NCE practice progress")
        print("=" * 60)
        for book in books:
            print("\n%s" % book["title"])
            rows = self.conn.execute("""
                SELECT u.unit_no, u.lesson_from, u.lesson_to, u.title_en,
                       COUNT(q.id) AS total,
                       COALESCE(SUM(CASE WHEN EXISTS(
                           SELECT 1 FROM nce_attempt a WHERE a.question_id=q.id AND a.is_correct=1
                       ) THEN 1 ELSE 0 END), 0) AS done
                FROM nce_unit u LEFT JOIN nce_question q ON q.unit_id=u.id
                WHERE u.book_id=? GROUP BY u.id ORDER BY u.unit_no
            """, (book["id"],)).fetchall()
            for row in rows:
                rate = (row["done"] * 100.0 / row["total"]) if row["total"] else 0
                print("  Unit %02d Lesson %s-%s  %d/%d  %.0f%%" % (
                    row["unit_no"], row["lesson_from"], row["lesson_to"],
                    row["done"], row["total"], rate))
            type_rows = self.conn.execute("""
                SELECT s.qtype, COUNT(a.id) AS attempts,
                       COALESCE(SUM(a.is_correct), 0) AS correct
                FROM nce_attempt a
                JOIN nce_question q ON q.id=a.question_id
                JOIN nce_section s ON s.id=q.section_id
                JOIN nce_unit u ON u.id=q.unit_id
                WHERE u.book_id=? GROUP BY s.qtype ORDER BY attempts DESC
            """, (book["id"],)).fetchall()
            if type_rows:
                print("  By question type:")
                for row in type_rows:
                    rate = (row["correct"] * 100.0 / row["attempts"]) if row["attempts"] else 0
                    print("    %-10s %d attempts, %.0f%% correct" % (
                        QTYPE_NAMES.get(row["qtype"], row["qtype"]), row["attempts"], rate))
        total_attempts = self.conn.execute("SELECT COUNT(*) FROM nce_attempt").fetchone()[0]
        print("\nTotal attempts: %d" % total_attempts)
        print("=" * 60)
        input("Press Enter to return")


def main():
    practice = NcePractice()
    try:
        practice.run()
    finally:
        practice.conn.close()


if __name__ == "__main__":
    main()
