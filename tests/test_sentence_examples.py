# -*- coding: utf-8 -*-
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sentence_examples import (SentenceExampleGenerator, SentenceExampleStore,
                               import_senses, validate_examples, validate_senses)


class FakeClient:
    model = "fake"
    def chat_json(self, system_prompt, user_prompt):
        return {
            "simple": {"english": "We should protect the environment.", "chinese": "我们应该保护环境。"},
            "ielts": {"english": "A clean environment is essential for the health of every community.", "chinese": "清洁的环境对每个社区的健康都至关重要。"},
            "collocations": ["protect the environment", "natural environment", "clean environment"],
        }


class SentenceExampleTests(unittest.TestCase):
    def test_validation_accepts_target_inflection(self):
        result = validate_examples("environment", FakeClient().chat_json("", ""))
        self.assertEqual(len(result["collocations"]), 3)

    def test_validation_rejects_missing_target(self):
        data = FakeClient().chat_json("", "")
        data["simple"]["english"] = "We should protect nature every day."
        with self.assertRaises(ValueError):
            validate_examples("environment", data)

    def test_validation_accepts_doubled_and_ied_inflections(self):
        data = FakeClient().chat_json("", "")
        data["simple"]["english"] = "She accompanied me to the station."
        self.assertEqual(validate_examples("accompany", data, ("simple",))["simple"]["english"],
                         "She accompanied me to the station.")
        data["simple"]["english"] = "He was compelled to leave early."
        self.assertEqual(validate_examples("compel", data, ("simple",))["simple"]["english"],
                         "He was compelled to leave early.")

    def test_generation_and_cache_in_existing_study_db(self):
        with tempfile.TemporaryDirectory() as directory:
            study = Path(directory) / "study.db"
            vocab = Path(directory) / "word_learn.db"
            conn = sqlite3.connect(study)
            conn.execute("CREATE TABLE study_list (id INTEGER PRIMARY KEY, voc_id TEXT, vocabulary TEXT, state INTEGER DEFAULT 0)")
            conn.executemany("INSERT INTO study_list (voc_id, vocabulary, state) VALUES (?, ?, ?)", [
                ("v1", "environment", 2), ("v2", "climate", 0),
            ])
            conn.commit()
            conn.close()
            conn = sqlite3.connect(vocab)
            conn.execute("CREATE TABLE VOC_TB (vc_id TEXT, vc_interpretation TEXT)")
            conn.executemany("INSERT INTO VOC_TB VALUES (?, ?)", [("v1", "环境"), ("v2", "气候")])
            conn.commit()
            conn.close()
            store = SentenceExampleStore(study, vocab)
            try:
                pending = store.pending_words(5)
                self.assertEqual([item["word"] for item in pending], ["environment"])
                self.assertEqual(pending[0]["meaning"], "环境")
                result = SentenceExampleGenerator(store, FakeClient(), "test", "fake").generate_missing(5)
                self.assertEqual(result["generated"], 1)
                self.assertEqual(store.count_cached(), 2)
                self.assertEqual(store.pending_words(5), [])
            finally:
                store.close()

    def _study_db_with_word(self, directory):
        study = Path(directory) / "study.db"
        conn = sqlite3.connect(study)
        conn.execute("CREATE TABLE study_list (id INTEGER PRIMARY KEY, voc_id TEXT, vocabulary TEXT, state INTEGER DEFAULT 0)")
        conn.execute("INSERT INTO study_list (voc_id, vocabulary, state) VALUES ('v1', 'environment', 2)")
        conn.commit()
        conn.close()
        return study

    def test_senses_are_validated_and_stored_per_sense(self):
        entry = {
            "voc_id": "v1",
            "word": "environment",
            "senses": [
                {
                    "sense_key": "1", "sense_text": "n. 环境", "ielts_hits": 6,
                    "simple": {"english": "We should protect the environment.",
                               "chinese": "我们应该保护环境。"},
                    "ielts": {"english": "A clean environment is essential for the health of every community.",
                              "chinese": "清洁的环境对每个社区的健康都至关重要。", "source": "corpus"},
                    "collocations": ["protect the environment", "clean environment", "natural environment"],
                },
                {
                    "sense_key": "2", "sense_text": "n. 周围状况", "ielts_hits": 1,
                    "simple": {"english": "A quiet environment helps me study.",
                               "chinese": "安静的环境有助于我学习。"},
                    "ielts": {"english": "Workers in a noisy environment need proper ear protection at all times.",
                              "chinese": "在嘈杂环境中工作的人始终需要适当的听力保护。", "source": "adapted"},
                    "collocations": ["quiet environment", "working environment", "safe environment"],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            study = self._study_db_with_word(directory)
            payload = Path(directory) / "senses.json"
            payload.write_text(json.dumps([entry], ensure_ascii=False), encoding="utf-8")
            store = SentenceExampleStore(study, str(Path(directory) / "word_learn.db"))
            try:
                result = import_senses(store, payload)
                self.assertEqual((result["imported"], result["senses"], result["failed"]), (1, 2, []))
                rows = store.conn.execute("""
                    SELECT level, sense_key, sense_text, ielts_hits, source
                    FROM word_examples ORDER BY sense_key, level
                """).fetchall()
                self.assertEqual([tuple(row) for row in rows], [
                    ("ielts", "1", "n. 环境", 6, "corpus"),
                    ("simple", "1", "n. 环境", 6, "written"),
                    ("ielts", "2", "n. 周围状况", 1, "adapted"),
                    ("simple", "2", "n. 周围状况", 1, "written"),
                ])
            finally:
                store.close()

    def test_sense_validation_rejects_wrong_sense_sentence(self):
        with self.assertRaises(ValueError):
            validate_senses("environment", [{
                "sense_key": "1", "sense_text": "n. 环境",
                "simple": {"english": "We should protect nature.", "chinese": "我们应该保护自然。"},
                "ielts": {"english": "A clean environment is essential for public health.",
                          "chinese": "清洁的环境对公共健康至关重要。"},
                "collocations": ["a", "b", "c"],
            }])

    def test_legacy_examples_are_migrated_into_sense_one(self):
        with tempfile.TemporaryDirectory() as directory:
            study = self._study_db_with_word(directory)
            conn = sqlite3.connect(study)
            conn.execute("""
                CREATE TABLE word_examples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, voc_id TEXT NOT NULL,
                    level TEXT NOT NULL CHECK(level IN ('simple', 'ielts')),
                    english TEXT NOT NULL, chinese TEXT NOT NULL,
                    collocations TEXT NOT NULL DEFAULT '[]', provider TEXT NOT NULL,
                    model TEXT NOT NULL, created_at INTEGER NOT NULL,
                    UNIQUE(voc_id, level)
                )
            """)
            conn.execute("""
                INSERT INTO word_examples (voc_id, level, english, chinese, provider, model, created_at)
                VALUES ('v1', 'simple', 'We should protect the environment.', '我们应该保护环境。', 'deepseek', 'm', 1)
            """)
            conn.commit()
            conn.close()
            store = SentenceExampleStore(study, str(Path(directory) / "word_learn.db"))
            try:
                row = store.conn.execute(
                    "SELECT sense_key, sense_text, source FROM word_examples"
                ).fetchone()
                self.assertEqual(tuple(row), ("1", "", "ai"))
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
