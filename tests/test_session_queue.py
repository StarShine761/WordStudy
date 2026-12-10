# -*- coding: utf-8 -*-
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from srs import queue
from study import WordStudyApp

SCHEMA = """
CREATE TABLE study_list (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voc_id TEXT UNIQUE, vocabulary TEXT, add_date TEXT,
    state INTEGER DEFAULT 0, step INTEGER DEFAULT 0,
    stability REAL, difficulty REAL, due_at INTEGER,
    last_review_at INTEGER, reps INTEGER DEFAULT 0, lapses INTEGER DEFAULT 0,
    is_leech INTEGER DEFAULT 0, created_at INTEGER,
    interval INTEGER, easiness REAL, repetition INTEGER,
    first_study_date TEXT, next_study_date TEXT
);
CREATE TABLE review_log (
    voc_id TEXT, rating INTEGER, reviewed_at INTEGER, local_date TEXT,
    state_before INTEGER, stability REAL, difficulty REAL,
    scheduled_days INTEGER, elapsed_days INTEGER, duration_ms INTEGER,
    is_practice INTEGER
);
CREATE TABLE wrong_words (
    voc_id TEXT, wrong_count INTEGER,
    last_wrong_ts INTEGER, last_correct_ts INTEGER, last_action TEXT
);
"""


class SessionQueueTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.conn = sqlite3.connect(self.path)
        self.conn.executescript(SCHEMA)
        self.now = 1_800_000_000
        self.today = "20261208"

    def tearDown(self):
        self.conn.close()
        os.unlink(self.path)

    def add_card(self, voc_id, state, add_date, due_at, created_at=1):
        self.conn.execute(
            """INSERT INTO study_list
               (voc_id, vocabulary, add_date, state, due_at, created_at, stability)
               VALUES (?, ?, ?, ?, ?, ?, 5)""",
            (voc_id, voc_id, add_date, state, due_at, created_at),
        )

    def test_session_only_contains_due_and_unstudied_new_cards(self):
        self.add_card("due", 2, "20261201", self.now - 60)
        self.add_card("not_due", 2, "20261201", self.now + 3600)
        self.add_card("due_but_done", 2, "20261201", self.now - 60)
        self.add_card("new_today", 0, self.today, None)
        self.add_card("new_today_done", 0, self.today, None)
        self.add_card("new_backlog", 0, "20261201", None)
        self.conn.execute(
            "INSERT INTO review_log (voc_id, local_date, is_practice) VALUES (?, ?, 0)",
            ("due_but_done", self.today),
        )
        self.conn.execute(
            "INSERT INTO review_log (voc_id, local_date, is_practice) VALUES (?, ?, 0)",
            ("new_today_done", self.today),
        )
        self.conn.commit()

        plan = queue.build_session(self.conn, self.now, self.today)
        ids = {item.card.voc_id for item in plan.items}
        self.assertEqual(ids, {"due", "new_today", "new_backlog"})
        self.assertEqual(plan.due_total, 1)
        self.assertEqual(plan.new_total, 2)
        self.assertFalse(hasattr(plan, "extra_total"))

    def test_session_stats_has_no_extra_padding(self):
        self.add_card("due", 2, "20261201", self.now - 60)
        self.add_card("not_due", 2, "20261201", self.now + 3600)
        self.conn.commit()
        stats = queue.session_stats(self.conn, self.now, self.today)
        self.assertEqual(stats["session_review"], 1)
        self.assertNotIn("extra_available", stats)

    def test_record_review_does_not_reschedule_word_reviewed_today(self):
        self.conn.execute(
            """INSERT INTO study_list
               (voc_id, vocabulary, state, due_at, stability, difficulty, reps)
               VALUES ('w1', 'alpha', 2, ?, 10, 5, 3)""",
            (self.now - 60,),
        )
        self.conn.execute(
            "INSERT INTO review_log (voc_id, local_date, is_practice) VALUES ('w1', ?, 0)",
            (self.today,),
        )
        self.conn.commit()
        self.conn.close()

        app = WordStudyApp.__new__(WordStudyApp)
        app.study_db_path = self.path
        app.fsrs = None
        app.leech_threshold = 3
        app.slow_answer_seconds = 10
        with patch.object(app, "add_to_wrong_words"):
            result = app.record_review(
                {"vc_id": "w1", "vocabulary": "alpha"}, True, 500
            )
        self.assertIsNone(result)

        conn = sqlite3.connect(self.path)
        rows = conn.execute(
            "SELECT is_practice FROM review_log WHERE voc_id='w1' ORDER BY rowid"
        ).fetchall()
        stability = conn.execute(
            "SELECT stability FROM study_list WHERE voc_id='w1'"
        ).fetchone()[0]
        conn.close()
        self.assertEqual([row[0] for row in rows], [0, 1])
        self.assertEqual(stability, 10)


if __name__ == "__main__":
    unittest.main()
