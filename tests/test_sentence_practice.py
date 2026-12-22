# -*- coding: utf-8 -*-
import sqlite3
from contextlib import closing
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trainers.sentence_practice import SentencePractice
from ai.base import AIClientError


class FakeGrader:
    def __init__(self, verdict=True, error=None):
        self.verdict = verdict
        self.error = error
        self.calls = 0

    def grade(self, chinese, reference, answer, vocabulary=""):
        self.calls += 1
        if self.error:
            raise self.error
        return {
            "meaning_ok": True, "tense_ok": self.verdict,
            "grammar_ok": True, "verdict": self.verdict,
            "issues": [] if self.verdict else ["时态不通过"],
            "cached": False,
        }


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
        conn.execute("""CREATE TABLE study_list (
            voc_id TEXT UNIQUE, vocabulary TEXT, state INTEGER DEFAULT 0,
            stability REAL DEFAULT 0, lapses INTEGER DEFAULT 0
        )""")
        conn.executemany("INSERT INTO study_list (voc_id, vocabulary, state) VALUES (?, ?, ?)", [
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
                         "Sense 2 · n. 周围状况 · IELTS hits 1")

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

    def test_fill_header_hides_sense_and_word(self):
        item = self.practice._load_examples("simple", 1)[0]
        header = self.practice._sense_header(item, show_sense=False)
        self.assertIn("Sense 1", header)
        self.assertNotIn("环境", header)
        self.assertNotIn("environment", header)

    def test_print_senses_highlights_current_sense(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch("builtins.print") as printed:
            self.practice._print_senses(item, highlight_current=True)
        calls = [str(call.args[0]).strip()
                 for call in printed.call_args_list if call.args]
        self.assertTrue(any(line.startswith("Meaning: ") for line in calls))
        self.assertIn("Meaning: n. \033[1;33m环境\033[0m / 周围状况", calls)
        self.assertFalse(any("（本题）" in line for line in calls))

    def test_all_senses_are_grouped_by_part_of_speech(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("""
                INSERT INTO word_examples
                VALUES (99, '1', 'simple', '3', 'v. 保护', 0, '', '', '[]')
            """)
            conn.commit()
        item = self.practice._load_examples("simple", 1)[0]
        groups = self.practice._all_senses(item)
        self.assertEqual(groups["n."], ["环境", "周围状况"])
        self.assertEqual(groups["v."], ["保护"])

    def test_parse_interpretation_without_spaces(self):
        groups = self.practice._parse_interpretation(
            "adj. 相同的；平等的；能胜任的v. 与…相等；比得上；结果为"
        )
        self.assertEqual(groups["adj."], ["相同的", "平等的", "能胜任的"])
        self.assertEqual(groups["v."], ["与…相等", "比得上", "结果为"])

    def test_parse_interpretation_removes_phonetic_and_notes(self):
        groups = self.practice._parse_interpretation(
            "化合物\nn. 化合物，混合物；有围墙的场地，大院；"
            "adj. 复合的；/kəmˈpaʊnd/\n v. 使恶化，加重；使合成"
            "【记忆】词根记忆：com+pound（放置）→放到一起使合成→化合物"
        )
        self.assertEqual(groups["n."], ["化合物，混合物", "有围墙的场地，大院"])
        self.assertEqual(groups["adj."], ["复合的"])
        self.assertEqual(groups["v."], ["使恶化，加重", "使合成"])

    def test_all_senses_adds_missing_part_of_speech_from_dictionary(self):
        vocab = Path(self.temp.name) / "word_learn.db"
        with closing(sqlite3.connect(vocab)) as conn:
            conn.execute("""
                CREATE TABLE VOC_TB (
                    vc_id TEXT, vc_vocabulary TEXT, vc_interpretation TEXT
                )
            """)
            conn.execute(
                "INSERT INTO VOC_TB VALUES ('1', 'environment', "
                "'n. 环境；周围状况\nv. 保护')"
            )
            conn.commit()
        self.practice.vocab_db_path = str(vocab)
        item = self.practice._load_examples("simple", 1)[0]
        groups = self.practice._all_senses(item)
        self.assertEqual(groups["n."], ["环境", "周围状况"])
        self.assertEqual(groups["v."], ["保护"])

    def test_translate_shows_word_and_senses_after_answer(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value=item["english"]), \
                patch("builtins.print") as printed:
            self.practice._run_translate([item])
        calls = [str(call.args[0]) for call in printed.call_args_list if call.args]
        self.assertFalse(any(line.startswith("Chinese:") for line in calls))
        self.assertTrue(any(line == item["chinese"] for line in calls))
        sense_index = next(
            index for index, line in enumerate(calls) if line.startswith("Meaning: ")
        )
        self.assertTrue(any("Target word: environment" in line for line in calls))
        self.assertTrue(any(line.startswith("Reference: ") and "\033[1;33m" in line
                            for line in calls))
        self.assertTrue(any(line.strip() == "Meaning: n. \033[1;33m环境\033[0m / 周围状况"
                            for line in calls[sense_index:]))

    def test_dictionary_glosses_take_precedence_over_examples(self):
        vocab = Path(self.temp.name) / "word_learn.db"
        with closing(sqlite3.connect(vocab)) as conn:
            conn.execute("""
                CREATE TABLE VOC_TB (
                    vc_id TEXT, vc_vocabulary TEXT, vc_interpretation TEXT
                )
            """)
            conn.execute(
                "INSERT INTO VOC_TB VALUES ('1', 'environment', "
                "'n. 环境；周围状况；生态系统')"
            )
            conn.commit()
        self.practice.vocab_db_path = str(vocab)
        item = self.practice._load_examples("simple", 1)[0]
        groups = self.practice._all_senses(item)
        self.assertEqual(groups["n."], ["环境", "周围状况", "生态系统"])

    def test_same_sense_handles_reordered_glosses(self):
        self.assertTrue(
            self.practice._same_sense("爆炸物，炸药", "炸药；爆炸物")
        )
        self.assertTrue(
            self.practice._same_sense("相同的", "相同的；相等的")
        )

    def test_listening_shows_all_senses(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value=item["vocabulary"]), \
                patch("builtins.print") as printed:
            self.practice._run_listening([item])
        calls = [str(call.args[0]) for call in printed.call_args_list if call.args]
        self.assertIn("Meaning: n. \033[1;33m环境\033[0m / 周围状况", calls)
        self.assertFalse(any("（本题）" in line for line in calls))
        self.assertTrue(any(line.startswith("Sentence: ") and "\033[1;33m" in line
                            for line in calls))
        sentence_index = next(
            index for index, line in enumerate(calls) if line.startswith("Sentence: ")
        )
        sense_index = next(
            index for index, line in enumerate(calls) if line.startswith("Meaning: ")
        )
        self.assertGreater(sense_index, sentence_index)

    def test_translate_uses_same_senses_and_alignment_as_fill(self):
        vocab = Path(self.temp.name) / "word_learn.db"
        with closing(sqlite3.connect(vocab)) as conn:
            conn.execute("""
                CREATE TABLE VOC_TB (
                    vc_id TEXT, vc_vocabulary TEXT, vc_interpretation TEXT
                )
            """)
            conn.execute(
                "INSERT INTO VOC_TB VALUES ('1', 'environment', "
                "'n. 环境；周围状况\nv. 保护')"
            )
            conn.commit()
        self.practice.vocab_db_path = str(vocab)
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value=item["english"]), \
                patch("builtins.print") as printed:
            self.practice._run_translate([item])
        calls = [str(call.args[0]) for call in printed.call_args_list if call.args]
        self.assertIn("Meaning: n. \033[1;33m环境\033[0m / 周围状况", calls)
        self.assertIn("      v. 保护", calls)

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

    def test_fill_hides_chinese_and_plays_full_sentence(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value=item["vocabulary"]), \
                patch("builtins.print") as printed:
            self.practice._run_fill([item])
        self.assertEqual(self.app.spoken, [item["english"]])
        output = " ".join(
            str(call.args[0]) for call in printed.call_args_list if call.args
        )
        self.assertNotIn("Chinese:", output)
        self.assertIn("Full sentence: %s" % item["english"],
                      re.sub(r"\x1b\[[0-9;]*m", "", output))
        self.assertIn("Translation: %s" % item["chinese"], output)
        self.assertTrue(any(
            str(call.args[0]).startswith("Full sentence: ")
            and "\033[1;33m" in str(call.args[0])
            for call in printed.call_args_list if call.args
        ))

    def test_fill_highlights_current_sense_without_marker(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value=item["vocabulary"]), \
                patch("builtins.print") as printed:
            self.practice._run_fill([item])
        calls = [str(call.args[0]) for call in printed.call_args_list if call.args]
        self.assertTrue(any(
            line == "Meaning: n. \033[1;33m环境\033[0m / 周围状况"
            for line in calls
        ))
        self.assertFalse(any("（本题）" in line for line in calls))

    def test_listening_9_replays_sentence(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          side_effect=["9", item["vocabulary"]]), \
                patch("builtins.print"):
            self.practice._run_listening([item])
        self.assertEqual(self.app.spoken, [item["english"], item["english"]])

    def test_translate_keyword_match_ignores_tense(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value="We protected the environment."), \
                patch("builtins.input", return_value=""), \
                patch.object(self.practice, "_log") as logged, \
                patch("builtins.print"):
            self.practice._run_translate([item])
        self.assertTrue(logged.call_args.args[2])

    def test_translate_only_checks_target_word(self):
        item = {
            "example_id": 1, "voc_id": "x", "level": "simple",
            "sense_key": "1", "sense_text": "n. 公司", "ielts_hits": 0,
            "english": "The company introduced a ban.",
            "chinese": "公司出台了一项禁令。", "collocations": "[]",
            "vocabulary": "company",
        }
        with patch.object(self.practice, "_answer_prompt",
                          return_value="The company did something."), \
                patch("builtins.input", return_value=""), \
                patch.object(self.practice, "_log") as logged, \
                patch("builtins.print"):
            self.practice._run_translate([item])
        self.assertTrue(logged.call_args.args[2])

    def test_translate_missing_target_is_wrong(self):
        item = {
            "example_id": 1, "voc_id": "x", "level": "simple",
            "sense_key": "1", "sense_text": "n. 公司", "ielts_hits": 0,
            "english": "The company introduced a ban.",
            "chinese": "公司出台了一项禁令。", "collocations": "[]",
            "vocabulary": "company",
        }
        with patch.object(self.practice, "_answer_prompt",
                          return_value="The firm introduced a ban."), \
                patch("builtins.input", return_value=""), \
                patch.object(self.practice, "_log") as logged, \
                patch("builtins.print"):
            self.practice._run_translate([item])
        self.assertFalse(logged.call_args.args[2])

    def test_translate_target_inflection_matches(self):
        self.assertTrue(self.practice._keyword_hit(
            "company", "Several companies joined the programme."
        ))

    def test_translate_missing_keyword_is_wrong(self):
        item = self.practice._load_examples("simple", 1)[0]
        with patch.object(self.practice, "_answer_prompt",
                          return_value="We should protect nature."), \
                patch("builtins.input", return_value=""), \
                patch.object(self.practice, "_log") as logged, \
                patch("builtins.print"):
            self.practice._run_translate([item])
        self.assertFalse(logged.call_args.args[2])

    def test_translate_ai_hint_does_not_change_verdict(self):
        item = self.practice._load_examples("simple", 1)[0]
        grader = FakeGrader(verdict=False)
        with patch.object(self.practice, "_answer_prompt",
                          return_value="We protected the environment."), \
                patch.object(self.practice, "_get_grader", return_value=grader), \
                patch("builtins.input", return_value="a"), \
                patch.object(self.practice, "_log") as logged, \
                patch("builtins.print"):
            self.practice._run_translate([item])
        self.assertTrue(logged.call_args.args[2])
        self.assertEqual(grader.calls, 1)

    def test_translate_ai_failure_does_not_change_verdict(self):
        item = self.practice._load_examples("simple", 1)[0]
        grader = FakeGrader(error=AIClientError("network down"))
        with patch.object(self.practice, "_answer_prompt",
                          return_value="We protected the environment."), \
                patch.object(self.practice, "_get_grader", return_value=grader), \
                patch("builtins.input", return_value="a"), \
                patch.object(self.practice, "_log") as logged, \
                patch("builtins.print"):
            self.practice._run_translate([item])
        self.assertTrue(logged.call_args.args[2])

    def test_unfamiliar_words_get_higher_weight(self):
        self.assertGreater(self.practice._word_weight(1, 0, 4),
                           self.practice._word_weight(100, 0, 4))
        self.assertGreater(self.practice._word_weight(10, 3, 4),
                           self.practice._word_weight(10, 0, 4))
        self.assertGreater(self.practice._word_weight(10, 0, 20),
                           self.practice._word_weight(10, 0, 0))

    def test_recent_practice_gets_lower_weight(self):
        import time
        now = int(time.time())
        recent = self.practice._word_weight(10, 0, 4, now)
        week_old = self.practice._word_weight(10, 0, 4, now - 7 * 86400)
        unseen = self.practice._word_weight(10, 0, 4, None)
        self.assertLess(recent, week_old)
        self.assertLess(week_old, unseen)

    def test_interleave_avoids_consecutive_same_word(self):
        rows = [
            {"voc_id": "1", "sense_key": "1", "vocabulary": "a"},
            {"voc_id": "1", "sense_key": "2", "vocabulary": "a"},
            {"voc_id": "2", "sense_key": "1", "vocabulary": "b"},
            {"voc_id": "3", "sense_key": "1", "vocabulary": "c"},
        ]
        result = self.practice._interleave_examples(rows, ["1", "2", "3"])
        self.assertEqual([row["vocabulary"] for row in result],
                         ["a", "b", "c", "a"])

    def test_skip_word_excludes_it_from_practice(self):
        self.assertTrue(self.practice.toggle_skip("environment"))
        self.assertEqual(self.practice.skipped_words(), ["environment"])
        self.assertEqual(self.practice._load_examples("simple", 10), [])
        self.assertFalse(self.practice.toggle_skip("environment"))
        self.assertEqual(len(self.practice._load_examples("simple", 10)), 2)

    def test_skip_unknown_word_returns_none(self):
        self.assertIsNone(self.practice.toggle_skip("nosuchword"))


if __name__ == "__main__":
    unittest.main()
