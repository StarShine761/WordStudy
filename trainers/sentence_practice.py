# -*- coding: utf-8 -*-
"""Sentence-based practice modes for WordStudy.

Modes:
  fill      Contextual gap-fill: recall the target word.
  listening Listen to a sentence and identify its target word.
  translate Translate the Chinese sentence into English.

All results are stored in the existing study.db. Sentence practice does not
modify FSRS card state; it is tracked separately for later analysis.
"""
import random
import re
import sqlite3
import time
import unicodedata
from contextlib import closing

from sentence_examples import inflection_pattern


class SentencePractice:
    MODES = {
        "fill": "句子填空",
        "listening": "句子听力",
        "translate": "中译英",
    }

    def __init__(self, app):
        self.app = app
        self.db_path = app.study_db_path
        self.vocab_db_path = app.db_path
        self._ensure_schema()

    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _create_state_table(self, conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sentence_context_state (
                voc_id TEXT NOT NULL,
                mode TEXT NOT NULL,
                sense_key TEXT NOT NULL DEFAULT '1',
                level TEXT NOT NULL DEFAULT 'simple',
                streak INTEGER NOT NULL DEFAULT 0,
                interval_days INTEGER NOT NULL DEFAULT 0,
                due_at INTEGER NOT NULL,
                last_correct INTEGER NOT NULL DEFAULT 0,
                last_practiced_at INTEGER NOT NULL,
                PRIMARY KEY (voc_id, mode, sense_key)
            )
        """)

    def _ensure_schema(self):
        with closing(self._connect()) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sentence_practice_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    example_id INTEGER NOT NULL,
                    voc_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    correct INTEGER NOT NULL,
                    duration_ms INTEGER,
                    practiced_at INTEGER NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_sentence_log_date
                ON sentence_practice_log(practiced_at)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_sentence_log_example
                ON sentence_practice_log(example_id, mode)
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(sentence_context_state)")}
            if columns and "sense_key" not in columns:
                conn.execute("ALTER TABLE sentence_context_state RENAME TO sentence_context_state_legacy")
                self._create_state_table(conn)
                conn.execute("""
                    INSERT INTO sentence_context_state
                        (voc_id, mode, sense_key, level, streak, interval_days,
                         due_at, last_correct, last_practiced_at)
                    SELECT voc_id, mode, '1', level, streak, interval_days,
                           due_at, last_correct, last_practiced_at
                    FROM sentence_context_state_legacy
                """)
                conn.execute("DROP TABLE sentence_context_state_legacy")
            else:
                self._create_state_table(conn)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_context_due
                ON sentence_context_state(due_at)
            """)
            conn.commit()

    def _load_examples(self, level, limit):
        """随机抽 limit 个已学词，返回它们在该难度下的全部义项例句。"""
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT e.id AS example_id, e.voc_id, e.level, e.sense_key, e.sense_text,
                       e.ielts_hits, e.english, e.chinese, e.collocations, s.vocabulary
                FROM word_examples e
                INNER JOIN study_list s ON s.voc_id = e.voc_id
                WHERE e.level = ?
                  AND s.state > 0
                  AND TRIM(COALESCE(e.english, '')) <> ''
                  AND TRIM(COALESCE(e.chinese, '')) <> ''
                  AND e.voc_id IN (
                      SELECT e2.voc_id FROM word_examples e2
                      INNER JOIN study_list s2 ON s2.voc_id = e2.voc_id
                      WHERE e2.level = ?
                        AND s2.state > 0
                        AND TRIM(COALESCE(e2.english, '')) <> ''
                        AND TRIM(COALESCE(e2.chinese, '')) <> ''
                      ORDER BY RANDOM() LIMIT ?
                  )
                ORDER BY e.voc_id, e.sense_key
            """, (level, level, int(limit))).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _sense_header(item):
        parts = ["义项 %s" % (item.get("sense_key") or "1")]
        text = str(item.get("sense_text") or "").strip()
        if text:
            parts.append(text)
        hits = int(item.get("ielts_hits") or 0)
        if hits:
            parts.append("雅思真题出现 %s 次" % hits)
        return " · ".join(parts)

    def _log(self, item, mode, correct, started):
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        with closing(self._connect()) as conn:
            now = int(time.time())
            is_correct = int(bool(correct))
            voc_id = str(item["voc_id"])
            sense_key = str(item.get("sense_key") or "1")
            conn.execute("""
                INSERT INTO sentence_practice_log
                    (example_id, voc_id, mode, correct, duration_ms, practiced_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (item["example_id"], voc_id, mode,
                  is_correct, elapsed, now))

            previous = conn.execute("""
                SELECT streak FROM sentence_context_state
                WHERE voc_id = ? AND mode = ? AND sense_key = ?
            """, (voc_id, mode, sense_key)).fetchone()
            previous_streak = int(previous["streak"]) if previous else 0
            if is_correct:
                streak = previous_streak + 1
                intervals = (1, 3, 7, 14, 30)
                interval_days = intervals[min(streak - 1, len(intervals) - 1)]
            else:
                streak = 0
                interval_days = 1
            level = item.get("level") or "simple"
            conn.execute("""
                INSERT INTO sentence_context_state
                    (voc_id, mode, sense_key, level, streak, interval_days, due_at,
                     last_correct, last_practiced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(voc_id, mode, sense_key) DO UPDATE SET
                    level=excluded.level,
                    streak=excluded.streak,
                    interval_days=excluded.interval_days,
                    due_at=excluded.due_at,
                    last_correct=excluded.last_correct,
                    last_practiced_at=excluded.last_practiced_at
            """, (voc_id, mode, sense_key, level, streak, interval_days,
                  now + interval_days * 86400, is_correct, now))
            conn.commit()
        return elapsed

    @staticmethod
    def _target_form(word, sentence):
        pattern = inflection_pattern(word)
        if not pattern:
            return None
        match = re.search(pattern, sentence, re.IGNORECASE)
        return match.group(0) if match else None

    @staticmethod
    def _normalise(text):
        text = unicodedata.normalize("NFKC", str(text or "")).lower()
        text = re.sub(r"[^a-z0-9' ]+", " ", text)
        return " ".join(text.split())

    def _answer_prompt(self, prompt):
        answer = input(prompt).strip()
        if answer.lower() in {"q", "quit", "0"}:
            return None
        return answer

    def _run_fill(self, items):
        print("\n句子填空：根据句意回忆目标单词，输入 q 返回。")
        for index, item in enumerate(items, 1):
            sentence = item["english"]
            target_form = self._target_form(item["vocabulary"], sentence)
            if not target_form:
                print("[跳过] %s：句子中没有匹配到目标词。" % item["vocabulary"])
                continue
            blanked = re.sub(
                r"(?<![A-Za-z])" + re.escape(target_form) + r"(?![A-Za-z])",
                "________", sentence, count=1, flags=re.IGNORECASE
            )
            print("\n[%s/%s] %s" % (index, len(items), self._sense_header(item)))
            print(blanked)
            print("中文：%s" % item["chinese"])
            started = time.monotonic()
            answer = self._answer_prompt("填写目标单词: ")
            if answer is None:
                break
            accepted = {self._normalise(target_form), self._normalise(item["vocabulary"])}
            correct = self._normalise(answer) in accepted
            self._log(item, "fill", correct, started)
            if correct:
                print("✓ 正确")
            else:
                print("✗ 正确答案：%s" % target_form)
                print("完整句子：%s" % sentence)

    def _distractors(self, target, count=3):
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute("""
                SELECT vocabulary FROM study_list
                WHERE vocabulary IS NOT NULL AND TRIM(vocabulary) <> ''
                  AND voc_id <> ?
                ORDER BY RANDOM() LIMIT ?
            """, (str(target["voc_id"]), count)).fetchall()
        return [row[0] for row in rows]

    def _run_listening(self, items):
        print("\n句子听力：听完句子，选择其中使用的目标词。输入 q 返回。")
        for index, item in enumerate(items, 1):
            options = [item["vocabulary"]] + self._distractors(item)
            options = list(dict.fromkeys(options))
            random.shuffle(options)
            if len(options) < 2:
                print("学习列表单词太少，无法生成听力选项。")
                return
            print("\n[%s/%s] %s" % (index, len(items), self._sense_header(item)))
            print("请听句子，选择听到的目标词：")
            for number, option in enumerate(options, 1):
                print("  %s. %s" % (number, option))
            try:
                self.app.speak_sync(item["english"])
            except Exception as exc:
                print("播放失败：%s" % exc)
            started = time.monotonic()
            answer = self._answer_prompt("你的选择 (输入编号或单词): ")
            if answer is None:
                break
            selected = None
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                selected = options[int(answer) - 1]
            else:
                selected = next((x for x in options if x.lower() == answer.lower()), None)
            correct = bool(selected and selected.lower() == item["vocabulary"].lower())
            self._log(item, "listening", correct, started)
            if correct:
                print("✓ 正确")
            else:
                print("✗ 目标词：%s" % item["vocabulary"])
            print("原句：%s" % item["english"])
            print("翻译：%s" % item["chinese"])

    def _run_translate(self, items):
        print("\n中译英：根据中文翻译写出完整英文句子。输入 q 返回。")
        for index, item in enumerate(items, 1):
            print("\n[%s/%s] %s" % (index, len(items), self._sense_header(item)))
            print("中文：%s" % item["chinese"])
            started = time.monotonic()
            answer = self._answer_prompt("英文句子: ")
            if answer is None:
                break
            correct = self._normalise(answer) == self._normalise(item["english"])
            self._log(item, "translate", correct, started)
            if correct:
                print("✓ 完全匹配")
            else:
                print("参考答案：%s" % item["english"])
                print("目标词：%s" % item["vocabulary"])

    def _load_due_context(self, limit=15):
        """Return due word/mode contexts; one state per word and practice mode."""
        now = int(time.time())
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT e.id AS example_id, e.voc_id, e.level, e.sense_key, e.sense_text,
                       e.ielts_hits, e.english, e.chinese, e.collocations, s.vocabulary,
                       c.mode, c.streak, c.interval_days, c.due_at
                FROM sentence_context_state c
                INNER JOIN word_examples e
                    ON e.voc_id = c.voc_id AND e.level = c.level AND e.sense_key = c.sense_key
                INNER JOIN study_list s ON s.voc_id = c.voc_id
                WHERE c.due_at <= ?
                ORDER BY c.due_at ASC, c.streak ASC
                LIMIT ?
            """, (now, int(limit))).fetchall()
        return [dict(row) for row in rows]

    def run_due_review(self):
        """Practice due contexts without creating or modifying FSRS cards."""
        items = self._load_due_context(limit=15)
        if not items:
            print("\n目前没有到期的语境复习。完成句子训练后，系统会自动安排下一次复习。")
            return
        runners = {
            "fill": self._run_fill,
            "listening": self._run_listening,
            "translate": self._run_translate,
        }
        print("\n智能语境复习：共 %s 项（按到期时间和薄弱程度排序）。" % len(items))
        for item in items:
            mode = item["mode"]
            print("\n--- %s | 连续答对 %s 次 ---" %
                  (self.MODES.get(mode, mode), item["streak"]))
            runner = runners.get(mode)
            if runner:
                runner([item])

    def show_dashboard(self):
        from trainers.progress_dashboard import ProgressDashboard
        ProgressDashboard(self.db_path).show()

    def show_stats(self):
        print("\n" + "=" * 56)
        print("句子训练统计")
        print("=" * 56)
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT mode, COUNT(*) AS total, SUM(correct) AS correct,
                       AVG(duration_ms) AS avg_ms
                FROM sentence_practice_log
                GROUP BY mode ORDER BY mode
            """).fetchall()
            total = conn.execute("""
                SELECT COUNT(*), COALESCE(SUM(correct), 0),
                       AVG(duration_ms)
                FROM sentence_practice_log
            """).fetchone()
        if not total[0]:
            print("还没有句子训练记录。")
            return
        print("总练习：%s 次 | 正确：%s | 正确率：%.1f%%" %
              (total[0], total[1], total[1] * 100 / total[0]))
        for row in rows:
            label = self.MODES.get(row["mode"], row["mode"])
            accuracy = row["correct"] * 100 / row["total"] if row["total"] else 0
            print("%s：%s 次，正确率 %.1f%%，平均 %.1f 秒" %
                  (label, row["total"], accuracy, (row["avg_ms"] or 0) / 1000))
        print("=" * 56)

    def run(self):
        while True:
            print("\n" + "=" * 56)
            print("句子训练")
            print("=" * 56)
            print("1. 句子填空（根据语境回忆单词）")
            print("2. 句子听力（听句子选目标词）")
            print("3. 中译英（主动写出完整句子）")
            print("4. 训练统计")
            print("5. 智能语境复习（到期 + 薄弱项）")
            print("6. 四维能力仪表盘")
            print("0. 返回")
            choice = input("请选择 (0-6): ").strip()
            if choice == "0":
                return
            if choice == "4":
                self.show_stats()
                continue
            if choice == "5":
                self.run_due_review()
                continue
            if choice == "6":
                self.show_dashboard()
                continue
            modes = {"1": ("fill", self._run_fill),
                     "2": ("listening", self._run_listening),
                     "3": ("translate", self._run_translate)}
            selected = modes.get(choice)
            if not selected:
                print("无效选择")
                continue
            mode, runner = selected
            print("\n选择例句难度：")
            print("1. 初级简单句")
            print("2. IELTS 难度句")
            level_choice = input("请选择 (1-2，其他返回): ").strip()
            level = {"1": "simple", "2": "ielts"}.get(level_choice)
            if not level:
                continue
            count = min(15, max(5, int(getattr(self.app, "study_count", 10))))
            try:
                items = self._load_examples(level, count)
            except sqlite3.Error as exc:
                print("读取例句失败：%s" % exc)
                print("请先运行 python sentence_examples.py --limit 20 生成例句。")
                continue
            if not items:
                print("当前难度还没有可练习的例句。")
                print("先运行：python sentence_examples.py --limit 20")
                continue
            print("本轮抽取 %s 个单词，共 %s 句（多义词会列出每个常考义项的句子）。" %
                  (len({item["voc_id"] for item in items}), len(items)))
            print("练习结果单独统计，不改变 FSRS 复习计划。")
            runner(items)
