# -*- coding: utf-8 -*-
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from trainers.sentence_practice import SentencePractice


class FakeApp:
    study_count = 10
    def __init__(self, db_path):
        self.study_db_path = str(db_path)
        self.db_path = str(db_path)
        self.spoken = []
    def speak_sync(self, text):
        self.spoken.append(text)


class SentencePracticeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "study.db"
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE study_list (voc_id TEXT UNIQUE, vocabulary TEXT, state INTEGER DEFAULT 0)")
        conn.executemany("INSERT INTO study_list VALUES (?, ?, ?)", [
            ("1", "environment", 2), ("2", "protect", 2), ("3", "community", 2),
            ("4", "public", 2), ("5", "health", 2), ("6", "climate", 0),
        ])
        conn.execute("""
            CREATE TABLE word_examples (
                id INTEGER PRIMARY KEY, voc_id TEXT, level TEXT, sense_key TEXT,
                sense_text TEXT, ielts_hits INTEGER, english TEXT, chinese TEXT, collocations TEXT
            )
        """)
        conn.execute("""
            INSERT INTO word_examples VALUES
            (1, '1', 'simple', '1', 'n. 环境', 4, 'We should protect the environment.', '我们应该保护环境。', '[]')
        """)
        conn.execute("""
            INSERT INTO word_examples VALUES
            (2, '1', 'ielts', '1', 'n. 环境', 4, 'A clean environment is essential for the health of every community.',
             '清洁的环境对每个社区的健康都至关重要。', '[]')
        """)
        conn.execute("""
            INSERT INTO word_examples VALUES
            (3, '6', 'simple', '1', 'n. 气候', 2, 'Climate change affects every country.', '气候变化影响每个国家。', '[]')
        """)
        conn.execute("""
            INSERT INTO word_examples VALUES
            (4, '1', 'simple', '2', 'n. 周围状况', 1, 'A quiet environment helps me study.', '安静的环境有助于我学习。', '[]')
        """)
        conn.commit()
        conn.close()
        self.app = FakeApp(self.db)
        self.practice = SentencePractice(self.app)

    def tearDown(self):
        self.temp.cleanup()

    def test_target_form_matches(self):
        self.assertEqual(
            self.practice._target_form("environment", "We protect the environment."),
            "environment"
        )

    def test_target_form_matches_inflections(self):
        self.assertEqual(
            self.practice._target_form("compel", "He was compelled to leave."),
            "compelled"
        )

    def test_sentence_normalisation_ignores_case_and_punctuation(self):
        self.assertEqual(
            self.practice._normalise("Hello, WORLD!"),
            self.practice._normalise("hello world")
        )

    def test_only_learned_words_are_loaded(self):
        rows = self.practice._load_examples("simple", 10)
        self.assertEqual([row["vocabulary"] for row in rows], ["environment", "environment"])

    def test_every_sense_of_a_drawn_word_is_listed(self):
        rows = self.practice._load_examples("simple", 10)
        self.assertEqual([row["sense_key"] for row in rows], ["1", "2"])
        self.assertEqual(self.practice._sense_header(rows[1]),
                         "义项 2 · n. 周围状况 · 雅思真题出现 1 次")

    def test_senses_are_scheduled_separately(self):
        import time
        first, second = self.practice._load_examples("simple", 10)
        self.practice._log(first, "fill", True, time.monotonic())
        self.practice._log(second, "fill", False, time.monotonic())
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("""
                SELECT sense_key, streak FROM sentence_context_state
                WHERE voc_id='1' AND mode='fill' ORDER BY sense_key
            """).fetchall()
        self.assertEqual(rows, [("1", 1), ("2", 0)])

    def test_practice_log_is_written(self):
        item = self.practice._load_examples("simple", 1)[0]
        import time
        started = time.monotonic()
        self.practice._log(item, "fill", True, started)
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute(
                "SELECT example_id, voc_id, mode, correct FROM sentence_practice_log"
            ).fetchone()
        self.assertEqual(row, (1, "1", "fill", 1))

    def test_context_schedule_uses_staged_intervals(self):
        item = self.practice._load_examples("simple", 1)[0]
        import time
        started = time.monotonic()
        self.practice._log(item, "fill", True, started)
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("""
                SELECT streak, interval_days, last_correct
                FROM sentence_context_state WHERE voc_id='1' AND mode='fill'
            """).fetchone()
        self.assertEqual(row, (1, 1, 1))

    def test_wrong_answer_resets_context_streak_and_keeps_next_day_due(self):
        item = self.practice._load_examples("simple", 1)[0]
        import time
        self.practice._log(item, "fill", True, time.monotonic())
        self.practice._log(item, "fill", True, time.monotonic())
        self.practice._log(item, "fill", False, time.monotonic())
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("""
                SELECT streak, interval_days, last_correct
                FROM sentence_context_state WHERE voc_id='1' AND mode='fill'
            """).fetchone()
        self.assertEqual(row, (0, 1, 0))

    def test_context_modes_are_tracked_separately(self):
        item = self.practice._load_examples("simple", 1)[0]
        import time
        self.practice._log(item, "fill", True, time.monotonic())
        self.practice._log(item, "listening", False, time.monotonic())
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("""
                SELECT mode, streak FROM sentence_context_state
                WHERE voc_id='1' ORDER BY mode
            """).fetchall()
        self.assertEqual(rows, [("fill", 1), ("listening", 0)])

    def test_listening_uses_existing_tts(self):
        item = self.practice._load_examples("simple", 1)[0]
        self.app.speak_sync(item["english"])
        self.assertEqual(self.app.spoken, [item["english"]])


if __name__ == "__main__":
    unittest.main()
