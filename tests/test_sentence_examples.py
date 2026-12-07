# -*- coding: utf-8 -*-
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sentence_examples import SentenceExampleGenerator, SentenceExampleStore, validate_examples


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


if __name__ == "__main__":
    unittest.main()
