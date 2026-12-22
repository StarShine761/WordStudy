# -*- coding: utf-8 -*-
"""Four-dimensional learning progress dashboard for WordStudy."""
import sqlite3
import time
from contextlib import closing


class ProgressDashboard:
    MODE_LABELS = {
        "fill": "语境填空",
        "listening": "句子听力",
        "translate": "主动输出",
    }

    def __init__(self, db_path):
        self.db_path = str(db_path)

    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _table_exists(conn, table):
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone() is not None

    def snapshot(self, now=None):
        now = int(now or time.time())
        since = now - 7 * 86400
        result = {
            "vocabulary": {"total": 0, "studied": 0, "reviewing": 0,
                           "unlearned": 0, "due": 0, "reviews_7d": 0,
                           "accuracy_7d": None},
            "context": {}, "weekly": [], "due_context": 0,
        }
        with closing(self._connect()) as conn:
            if self._table_exists(conn, "study_list"):
                row = conn.execute("""
                    SELECT COUNT(*) AS total,
                           SUM(CASE WHEN COALESCE(state, 0) > 0 THEN 1 ELSE 0 END) AS studied,
                           SUM(CASE WHEN COALESCE(state, 0) >= 2 THEN 1 ELSE 0 END) AS reviewing,
                           SUM(CASE WHEN COALESCE(state, 0) = 0 THEN 1 ELSE 0 END) AS unlearned,
                           SUM(CASE WHEN COALESCE(state, 0) > 0 AND due_at IS NOT NULL
                                         AND due_at <= ? THEN 1 ELSE 0 END) AS due
                    FROM study_list
                """, (now,)).fetchone()
                for key in ("total", "studied", "reviewing", "unlearned", "due"):
                    result["vocabulary"][key] = int(row[key] or 0)

            if self._table_exists(conn, "review_log"):
                row = conn.execute("""
                    SELECT COUNT(*) AS total,
                           SUM(CASE WHEN rating >= 3 THEN 1 ELSE 0 END) AS correct
                    FROM review_log
                    WHERE reviewed_at >= ? AND is_practice = 0
                """, (since,)).fetchone()
                result["vocabulary"]["reviews_7d"] = int(row["total"] or 0)
                if row["total"]:
                    result["vocabulary"]["accuracy_7d"] = round(
                        100.0 * int(row["correct"] or 0) / row["total"], 1
                    )

            if self._table_exists(conn, "sentence_practice_log"):
                rows = conn.execute("""
                    SELECT mode, COUNT(*) AS attempts, SUM(correct) AS correct,
                           COUNT(DISTINCT voc_id) AS words, AVG(duration_ms) AS avg_ms,
                           SUM(CASE WHEN practiced_at >= ? THEN 1 ELSE 0 END) AS attempts_7d,
                           SUM(CASE WHEN practiced_at >= ? AND correct = 1 THEN 1 ELSE 0 END) AS correct_7d
                    FROM sentence_practice_log GROUP BY mode
                """, (since, since)).fetchall()
                for row in rows:
                    attempts = int(row["attempts"] or 0)
                    correct = int(row["correct"] or 0)
                    attempts_7d = int(row["attempts_7d"] or 0)
                    correct_7d = int(row["correct_7d"] or 0)
                    result["context"][row["mode"]] = {
                        "label": self.MODE_LABELS.get(row["mode"], row["mode"]),
                        "attempts": attempts, "correct": correct,
                        "accuracy": round(100.0 * correct / attempts, 1) if attempts else None,
                        "words": int(row["words"] or 0),
                        "avg_seconds": round((row["avg_ms"] or 0) / 1000.0, 1),
                        "attempts_7d": attempts_7d,
                        "accuracy_7d": round(100.0 * correct_7d / attempts_7d, 1)
                            if attempts_7d else None,
                    }
                result["weekly"] = [
                    dict(row) for row in conn.execute("""
                        SELECT date(practiced_at, 'unixepoch', 'localtime') AS day,
                               COUNT(*) AS attempts, SUM(correct) AS correct
                        FROM sentence_practice_log WHERE practiced_at >= ?
                        GROUP BY date(practiced_at, 'unixepoch', 'localtime') ORDER BY day
                    """, (since,)).fetchall()
                ]

            if self._table_exists(conn, "sentence_context_state"):
                result["due_context"] = int(conn.execute(
                    "SELECT COUNT(*) FROM sentence_context_state WHERE due_at <= ?",
                    (now,),
                ).fetchone()[0] or 0)
        return result

    @staticmethod
    def _percent(value):
        return "--" if value is None else "%.1f%%" % value

    def show(self):
        data = self.snapshot()
        vocab = data["vocabulary"]
        print("\n" + "=" * 58)
        print("English ability dashboard")
        print("=" * 58)
        print("\n1. Word memory / recognition")
        print("   Study list: {total} | In FSRS: {studied} | Reviewing: {reviewing}".format(**vocab))
        print("   Not learned: {unlearned} | Due now: {due}".format(**vocab))
        print("   Reviews in 7 days: %s | Accuracy: %s" % (
            vocab["reviews_7d"], self._percent(vocab["accuracy_7d"])
        ))
        for mode, title in (("fill", "2. Context (fill in the blank)"),
                            ("listening", "3. Listening"),
                            ("translate", "4. Output (Chinese -> English)")):
            print("\n" + title)
            self._print_mode(data, mode)
        print("\nDue context items: %s" % data["due_context"])
        print("\nSentence practice in 7 days")
        if not data["weekly"]:
            print("   No records")
        else:
            for row in data["weekly"]:
                rate = 100.0 * row["correct"] / row["attempts"] if row["attempts"] else 0
                print("   {day}: {attempts} attempts, {rate:.1f}% correct".format(rate=rate, **row))
        print("\nNote: the word dimension comes from FSRS; the other three from sentence practice logs.")
        print("Accuracy counts real answers only; -- means no records, not 0%.")
        print("=" * 58)

    def _print_mode(self, data, mode):
        item = data["context"].get(mode)
        if not item:
            print("   No records")
            return
        print("   Total: {attempts} | Words: {words} | Accuracy: {accuracy}".format(
            attempts=item["attempts"], words=item["words"],
            accuracy=self._percent(item["accuracy"])
        ))
        print("   Last 7 days: {attempts_7d} | Accuracy: {accuracy_7d} | Avg: {avg_seconds}s".format(
            attempts_7d=item["attempts_7d"],
            accuracy_7d=self._percent(item["accuracy_7d"]),
            avg_seconds=item["avg_seconds"]
        ))
