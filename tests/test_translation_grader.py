# -*- coding: utf-8 -*-
import json
import os
import tempfile
import unittest

from ai.translation_grader import TranslationGrader


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = 0
        self.last_max_tokens = None
        self.last_extra_payload = None

    def chat_json(self, system_prompt, user_prompt, temperature=0.3,
                  max_tokens=None, extra_payload=None):
        self.calls += 1
        self.last_max_tokens = max_tokens
        self.last_extra_payload = extra_payload
        return dict(self.response)


class TranslationGraderTests(unittest.TestCase):
    def setUp(self):
        handle, self.db = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        handle, self.config = tempfile.mkstemp(suffix=".json")
        os.close(handle)
        with open(self.config, "w", encoding="utf-8") as stream:
            json.dump({"translation_grader": {
                "model": "test-model",
                "base_url": "http://example.invalid",
                "api_key": "test-key",
            }}, stream)

    def tearDown(self):
        os.unlink(self.db)
        os.unlink(self.config)

    def make_grader(self, response):
        client = FakeClient(response)
        return TranslationGrader(self.db, self.config, client=client), client

    def test_verdict_requires_all_three_dimensions(self):
        grader, _ = self.make_grader({
            "meaning_ok": True, "tense_ok": False, "grammar_ok": True,
            "verdict": True, "issues": ["yesterday 要求过去时"],
        })
        result = grader.grade(
            "他昨天去了学校。", "He went to school yesterday.",
            "He goes to school yesterday.", "go",
        )
        self.assertFalse(result["verdict"])
        self.assertEqual(result["issues"], ["yesterday 要求过去时"])

    def test_result_is_cached_by_answer(self):
        grader, client = self.make_grader({
            "meaning_ok": True, "tense_ok": True, "grammar_ok": True,
            "verdict": True, "issues": [],
        })
        first = grader.grade("公园提供空间。", "Parks provide space.",
                             "Parks give people space.", "park")
        second = grader.grade("公园提供空间。", "Parks provide space.",
                              "Parks give people space.", "park")
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(client.calls, 1)

    def test_missing_issues_gets_generic_reason(self):
        grader, _ = self.make_grader({
            "meaning_ok": False, "tense_ok": True, "grammar_ok": True,
            "issues": [],
        })
        result = grader.grade("他买了一本书。", "He bought a book.",
                              "He bought a car.", "buy")
        self.assertFalse(result["verdict"])
        self.assertEqual(result["issues"], ["语义未通过"])

    def test_issue_string_is_normalised_to_list(self):
        grader, _ = self.make_grader({
            "meaning_ok": True, "tense_ok": True, "grammar_ok": False,
            "issues": "主谓不一致",
        })
        result = grader.grade("他每天跑步。", "He runs every day.",
                              "He run every day.", "run")
        self.assertEqual(result["issues"], ["主谓不一致"])

    def test_long_issue_string_is_split_and_kept_complete(self):
        issue = ("Teacher → The teacher（缺冠词）；"
                 "assignment a wrote task → gave us a writing assignment"
                 "（词性/结构错误，wrote 应为 written）")
        grader, _ = self.make_grader({
            "m": 1, "t": 0, "g": 0, "i": issue,
        })
        result = grader.grade("老师给我们布置了写作作业。",
                              "The teacher gave us a writing assignment.",
                              "Teacher assignment a wrote task.", "teacher")
        self.assertEqual(result["issues"], [
            "Teacher → The teacher（缺冠词）",
            "assignment a wrote task → gave us a writing assignment"
            "（词性/结构错误，wrote 应为 written）",
        ])

    def test_compact_keys_and_token_controls_are_used(self):
        grader, client = self.make_grader({
            "m": 1, "t": 0, "g": 1, "i": "时态错误",
        })
        result = grader.grade("他昨天去了学校。", "He went to school yesterday.",
                              "He goes to school yesterday.", "go")
        self.assertTrue(result["meaning_ok"])
        self.assertFalse(result["tense_ok"])
        self.assertTrue(result["grammar_ok"])
        self.assertFalse(result["verdict"])
        self.assertEqual(result["issues"], ["时态错误"])
        self.assertEqual(client.last_max_tokens, 160)
        self.assertEqual(client.last_extra_payload,
                         {"thinking": {"type": "disabled"}})


if __name__ == "__main__":
    unittest.main()
