# -*- coding: utf-8 -*-
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from trainers.progress_dashboard import ProgressDashboard


class ProgressDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "study.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("""
                CREATE TABLE study_list (
                    voc_id TEXT, vocabulary TEXT, state INTEGER, due_at INTEGER
                )
            """)
            conn.executemany("INSERT INTO study_list VALUES (?, ?, ?, ?)", [
                ("1", "environment", 0, None),
                ("2", "protect", 2, 500),
                ("3", "community", 3, 20000),
            ])
            conn.execute("""
                CREATE TABLE review_log (
                    voc_id TEXT, rating INTEGER, reviewed_at INTEGER,
                    is_practice INTEGER
                )
            """)
            conn.execute("""
                CREATE TABLE sentence_practice_log (
                    id INTEGER PRIMARY KEY, example_id INTEGER, voc_id TEXT,
                    mode TEXT, correct INTEGER, duration_ms INTEGER,
                    practiced_at INTEGER
                )
            """)
            conn.execute("""
                CREATE TABLE sentence_context_state (
                    voc_id TEXT, mode TEXT, due_at INTEGER
                )
            """)
            conn.executemany("INSERT INTO sentence_practice_log VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (1, 1, "1", "fill", 1, 3000, 9000),
                (2, 2, "1", "fill", 0, 5000, 9500),
                (3, 3, "2", "listening", 1, 4000, 9600),
                (4, 4, "3", "translate", 1, 6000, 9700),
            ])
            conn.execute("INSERT INTO sentence_context_state VALUES ('1', 'fill', 9000)")
            conn.execute("INSERT INTO review_log VALUES ('2', 3, 9500, 0)")
            conn.commit()

    def tearDown(self):
        self.temp.cleanup()

    def test_snapshot_aggregates_four_dimensions(self):
        data = ProgressDashboard(self.db).snapshot(now=10000)
        self.assertEqual(data["vocabulary"]["total"], 3)
        self.assertEqual(data["vocabulary"]["studied"], 2)
        self.assertEqual(data["vocabulary"]["due"], 1)
        self.assertEqual(data["context"]["fill"]["attempts"], 2)
        self.assertEqual(data["context"]["fill"]["accuracy"], 50.0)
        self.assertEqual(data["context"]["listening"]["words"], 1)
        self.assertEqual(data["context"]["translate"]["correct"], 1)
        self.assertEqual(data["due_context"], 1)

    def test_missing_optional_tables_are_safe(self):
        empty_db = Path(self.temp.name) / "empty.db"
        with closing(sqlite3.connect(empty_db)):
            pass
        data = ProgressDashboard(empty_db).snapshot(now=10000)
        self.assertEqual(data["vocabulary"]["total"], 0)
        self.assertEqual(data["context"], {})
        self.assertEqual(data["due_context"], 0)


if __name__ == "__main__":
    unittest.main()
