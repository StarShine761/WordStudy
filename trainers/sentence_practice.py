# -*- coding: utf-8 -*-
"""Sentence-based practice modes for WordStudy.

Modes:
  fill      Contextual gap-fill: recall the target word.
  listening Listen to a sentence and identify its target word.
  translate Translate the Chinese sentence into English.

All results are stored in the existing study.db. Sentence practice does not
modify FSRS card state; it is tracked separately for later analysis.
"""
import math
import os
import random
import re
import sqlite3
import time
import unicodedata
from contextlib import closing

_POS_PATTERN = re.compile(
    r"(?<![A-Za-z])(phrase|phr|adj|adv|prep|conj|pron|num|art|int|aux|vt|vi|n|v)\.\s*",
    re.IGNORECASE,
)

from ai.base import AIClientError
from ai.translation_grader import TranslationGrader
from sentence_examples import inflection_pattern

_TRANSLATE_WORD_RE = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)*")

_IRREGULAR_STEMS = {
    "went": "go", "gone": "go", "bought": "buy", "brought": "bring",
    "took": "take", "taken": "take", "made": "make", "did": "do",
    "done": "do", "saw": "see", "seen": "see", "came": "come",
    "got": "get", "gotten": "get", "gave": "give", "given": "give",
    "found": "find", "thought": "think", "told": "tell", "said": "say",
    "knew": "know", "known": "know", "wrote": "write", "written": "write",
    "ran": "run", "ate": "eat", "eaten": "eat", "drank": "drink",
    "drunk": "drink", "began": "begin", "begun": "begin", "broke": "break",
    "broken": "break", "chose": "choose", "chosen": "choose",
    "drove": "drive", "driven": "drive", "fell": "fall", "fallen": "fall",
    "felt": "feel", "kept": "keep", "left": "leave", "lost": "lose",
    "met": "meet", "paid": "pay", "rose": "rise", "risen": "rise",
    "sang": "sing", "sung": "sing", "sat": "sit", "slept": "sleep",
    "spoke": "speak", "spoken": "speak", "spent": "spend", "stood": "stand",
    "swam": "swim", "swum": "swim", "taught": "teach",
    "understood": "understand", "wore": "wear", "worn": "wear", "won": "win",
}


class SentencePractice:
    MODES = {
        "fill": "Fill in the blank",
        "listening": "Listening",
        "translate": "Chinese -> English",
    }

    def __init__(self, app):
        self.app = app
        self.db_path = app.study_db_path
        self.vocab_db_path = app.db_path
        self._grader = None
        self._ensure_schema()

    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _get_grader(self):
        if self._grader is None:
            self._grader = TranslationGrader(
                self.db_path,
                getattr(self.app, "config_path", "user_config.json"),
            )
        return self._grader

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
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_sentence_log_voc
                ON sentence_practice_log(voc_id, practiced_at)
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
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sentence_word_skip (
                    voc_id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL
                )
            """)
            conn.commit()

    @staticmethod
    def _word_weight(stability, lapses, ielts_hits, last_practiced_at=None):
        """越不熟、遗忘越多、真题越高频权重越大；最近练过的词降权。"""
        familiarity = 1.0 / (1.0 + max(0.0, float(stability or 0)))
        lapse_factor = 1.0 + min(3.0, 0.5 * max(0, int(lapses or 0)))
        frequency_factor = 1.0 + min(1.0, 0.15 * math.log1p(max(0, int(ielts_hits or 0))))
        base = 0.03 + familiarity * lapse_factor * frequency_factor
        if last_practiced_at:
            days = max(0.0, (time.time() - float(last_practiced_at)) / 86400.0)
            recency = 0.3 + 0.7 * min(1.0, days / 7.0)
        else:
            recency = 1.15
        return base * recency

    def _candidate_words(self, level):
        """已学、有该难度例句且未标记免练的词，附带熟悉度特征。"""
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT s.voc_id, s.vocabulary,
                       COALESCE(s.stability, 0) AS stability,
                       COALESCE(s.lapses, 0) AS lapses,
                       MAX(COALESCE(e.ielts_hits, 0)) AS ielts_hits,
                       MAX(lp.last_practiced_at) AS last_practiced_at
                FROM study_list s
                INNER JOIN word_examples e ON e.voc_id = s.voc_id
                LEFT JOIN sentence_word_skip k ON k.voc_id = s.voc_id
                LEFT JOIN (
                    SELECT voc_id, MAX(practiced_at) AS last_practiced_at
                    FROM sentence_practice_log
                    GROUP BY voc_id
                ) lp ON lp.voc_id = s.voc_id
                WHERE e.level = ?
                  AND s.state > 0
                  AND k.voc_id IS NULL
                  AND TRIM(COALESCE(e.english, '')) <> ''
                  AND TRIM(COALESCE(e.chinese, '')) <> ''
                GROUP BY s.voc_id
            """, (level,)).fetchall()
        return [dict(row) for row in rows]

    def _weighted_pick(self, words, limit):
        """按权重不放回抽样，保证薄弱词优先但熟词仍有机会。"""
        pool = list(words)
        chosen = []
        while pool and len(chosen) < limit:
            weights = [
                self._word_weight(
                    item["stability"], item["lapses"], item["ielts_hits"],
                    item.get("last_practiced_at"),
                )
                for item in pool
            ]
            point = random.random() * sum(weights)
            upto = 0.0
            for index, weight in enumerate(weights):
                upto += weight
                if point <= upto:
                    chosen.append(pool.pop(index))
                    break
            else:
                chosen.append(pool.pop())
        return chosen

    @staticmethod
    def _interleave_examples(rows, order):
        """每轮从每个抽中的词各取一个义项，避免同一词连续出现。"""
        grouped = {}
        for row in rows:
            grouped.setdefault(str(row["voc_id"]), []).append(row)

        def sense_order(row):
            value = str(row.get("sense_key") or "0")
            return int(value) if value.isdigit() else 0

        for group in grouped.values():
            group.sort(key=sense_order)
        result = []
        max_senses = max((len(group) for group in grouped.values()), default=0)
        for sense_index in range(max_senses):
            for voc_id in order:
                group = grouped.get(str(voc_id)) or []
                if sense_index < len(group):
                    result.append(group[sense_index])
        return result

    def _load_examples(self, level, limit):
        """按熟悉度加权抽 limit 个已学词，返回它们在该难度下的全部义项例句。"""
        chosen = self._weighted_pick(self._candidate_words(level), int(limit))
        if not chosen:
            return []
        ids = [str(item["voc_id"]) for item in chosen]
        marks = ",".join("?" for _ in ids)
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT e.id AS example_id, e.voc_id, e.level, e.sense_key, e.sense_text,
                       e.ielts_hits, e.english, e.chinese, e.collocations, s.vocabulary
                FROM word_examples e
                INNER JOIN study_list s ON s.voc_id = e.voc_id
                WHERE e.level = ?
                  AND e.voc_id IN (%s)
                  AND TRIM(COALESCE(e.english, '')) <> ''
                  AND TRIM(COALESCE(e.chinese, '')) <> ''
                ORDER BY e.voc_id, e.sense_key
            """ % marks, [level] + ids).fetchall()
        return self._interleave_examples([dict(row) for row in rows], ids)

    @staticmethod
    def _sense_header(item, show_sense=True):
        parts = ["Sense %s" % (item.get("sense_key") or "1")]
        if show_sense:
            text = str(item.get("sense_text") or "").strip()
            if text:
                parts.append(text)
        hits = int(item.get("ielts_hits") or 0)
        if hits:
            parts.append("IELTS hits %s" % hits)
        return " · ".join(parts)

    @classmethod
    def _parse_interpretation(cls, text):
        parts = _POS_PATTERN.split(str(text or ""))
        groups = {}
        for index in range(1, len(parts) - 1, 2):
            pos = parts[index].lower() + "."
            content = re.sub(r"/[^/]{0,40}/", " ", parts[index + 1])
            content = re.split(r"【", content, maxsplit=1)[0]
            content = re.sub(r"\s+", " ", content)
            groups.setdefault(pos, [])
            for gloss in re.split(r"[；;]", content):
                gloss = gloss.strip(" ，,、\n\t")
                if gloss and gloss not in groups[pos]:
                    groups[pos].append(gloss)
        return {pos: meanings for pos, meanings in groups.items() if meanings}

    def _dictionary_senses(self, item):
        path = str(getattr(self, "vocab_db_path", "") or "")
        if not path or not os.path.exists(path):
            return {}
        voc_id = str(item.get("voc_id") or "")
        vocabulary = str(item.get("vocabulary") or "").strip()
        try:
            with closing(sqlite3.connect(path)) as conn:
                row = None
                if voc_id:
                    row = conn.execute(
                        "SELECT vc_interpretation FROM VOC_TB "
                        "WHERE vc_id = ? LIMIT 1", (voc_id,)
                    ).fetchone()
                if (not row or not row[0]) and vocabulary:
                    row = conn.execute(
                        "SELECT vc_interpretation FROM VOC_TB "
                        "WHERE vc_vocabulary = ? COLLATE NOCASE LIMIT 1",
                        (vocabulary,)
                    ).fetchone()
        except sqlite3.Error:
            return {}
        if not row or not row[0]:
            return {}
        return self._parse_interpretation(row[0])

    def _all_senses(self, item):
        groups = self._dictionary_senses(item)
        example_groups = {}
        voc_id = str(item.get("voc_id") or "")
        rows = []
        if voc_id:
            with closing(self._connect()) as conn:
                rows = [
                    row[0] for row in conn.execute("""
                        SELECT sense_text FROM word_examples
                        WHERE voc_id = ? AND sense_text IS NOT NULL
                          AND TRIM(sense_text) <> ''
                        GROUP BY sense_text
                        ORDER BY MIN(CAST(sense_key AS INTEGER))
                    """, (voc_id,)).fetchall()
                ]
        if not rows:
            text = str(item.get("sense_text") or "").strip()
            if text:
                rows = [text]
        for text in rows:
            text = str(text).strip()
            match = re.match(r"^([A-Za-z]+\.)\s*(.+)$", text)
            if match:
                pos, meaning = match.group(1), match.group(2)
            else:
                pos, meaning = "other", text
            example_groups.setdefault(pos, [])
            if meaning not in example_groups[pos]:
                example_groups[pos].append(meaning)
        for pos, meanings in example_groups.items():
            if pos not in groups:
                groups[pos] = meanings
        return groups

    @staticmethod
    def _same_sense(left, right):
        def tokens(text):
            return {
                part for part in re.split(r"[\s；;，,、。.…·]+", str(text or ""))
                if part
            }
        left_tokens, right_tokens = tokens(left), tokens(right)
        if (left_tokens and right_tokens
                and (left_tokens <= right_tokens or right_tokens <= left_tokens)):
            return True

        def normalise(text):
            return re.sub(r"[\s；;，,、。.…·]+", "", str(text or ""))
        left, right = normalise(left), normalise(right)
        return bool(left and right and (
            left == right or left in right or right in left
        ))

    def _print_senses(self, item, highlight_current=False):
        groups = self._all_senses(item)
        if not groups:
            return
        current_text = str(item.get("sense_text") or "").strip()
        match = re.match(r"^([A-Za-z]+\.)\s*(.+)$", current_text)
        current_pos, current_meaning = (
            (match.group(1), match.group(2)) if match else ("other", current_text)
        )
        lines = []
        marked = False
        for pos, meanings in groups.items():
            labels = []
            for meaning in meanings:
                label = meaning
                if (highlight_current and not marked and pos == current_pos
                        and self._same_sense(meaning, current_meaning)):
                    label = "\033[1;33m%s\033[0m" % meaning
                    marked = True
                labels.append(label)
            if pos == "other":
                lines.append(" / ".join(labels))
            else:
                lines.append("%s %s" % (pos, " / ".join(labels)))
        for index, line in enumerate(lines):
            if index == 0:
                print("Meaning: %s" % line)
            else:
                print("      %s" % line)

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
    def _highlight_target(text, word):
        pattern = inflection_pattern(word)
        if not pattern:
            return str(text)
        return re.sub(
            pattern,
            lambda match: "\033[1;33m%s\033[0m" % match.group(0),
            str(text),
            flags=re.IGNORECASE,
        )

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
        print("\nFill in the blank: recall the target word. q = back.")
        for index, item in enumerate(items, 1):
            sentence = item["english"]
            target_form = self._target_form(item["vocabulary"], sentence)
            if not target_form:
                print("[Skip] %s: target word not found in the sentence." % item["vocabulary"])
                continue
            blanked = re.sub(
                r"(?<![A-Za-z])" + re.escape(target_form) + r"(?![A-Za-z])",
                "________", sentence, count=1, flags=re.IGNORECASE
            )
            print("\n[%s/%s] %s" % (
                index, len(items), self._sense_header(item, show_sense=False)))
            self._print_senses(item, highlight_current=True)
            print(blanked)
            started = time.monotonic()
            answer = self._answer_prompt("Target word: ")
            if answer is None:
                break
            accepted = {self._normalise(target_form), self._normalise(item["vocabulary"])}
            correct = self._normalise(answer) in accepted
            self._log(item, "fill", correct, started)
            if correct:
                print("✓ Correct")
            else:
                print("✗ Answer: %s" % target_form)
            print("Full sentence: %s" % self._highlight_target(sentence, item["vocabulary"]))
            print("Translation: %s" % item["chinese"])
            try:
                self.app.speak_sync(sentence)
            except Exception as exc:
                print("Playback failed: %s" % exc)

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
        print("\nListening: listen and choose the target word used. q = back.")
        for index, item in enumerate(items, 1):
            options = [item["vocabulary"]] + self._distractors(item)
            options = list(dict.fromkeys(options))
            random.shuffle(options)
            if len(options) < 2:
                print("Too few words in the study list to build listening options.")
                return
            print("\n[%s/%s]" % (index, len(items)))
            print("Listen and choose the target word:")
            for number, option in enumerate(options, 1):
                print("  %s. %s" % (number, option))
            try:
                self.app.speak_sync(item["english"])
            except Exception as exc:
                print("Playback failed: %s" % exc)
            started = time.monotonic()
            answer = None
            while True:
                answer = self._answer_prompt(
                    "Choice (number or word, 9=replay): "
                )
                if answer is None or answer != "9":
                    break
                try:
                    self.app.speak_sync(item["english"])
                except Exception as exc:
                    print("Playback failed: %s" % exc)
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
                print("✓ Correct")
            else:
                print("✗ Target word: %s" % item["vocabulary"])
            print("Sentence: %s" % self._highlight_target(
                item["english"], item["vocabulary"]))
            print("Translation: %s" % item["chinese"])
            print()
            print(self._sense_header(item, show_sense=False))
            self._print_senses(item, highlight_current=True)

    def _run_translate(self, items):
        print("\nChinese -> English: write the full English sentence. q = back.")
        for index, item in enumerate(items, 1):
            print("\n[%s/%s]" % (index, len(items)))
            self._print_senses(item, highlight_current=True)
            print(item["chinese"])
            started = time.monotonic()
            answer = self._answer_prompt("English sentence: ")
            if answer is None:
                break
            reference = item["english"]
            exact = self._normalise(answer) == self._normalise(reference)
            if exact:
                correct = True
                print("✓ Exact match")
            else:
                target_words = _TRANSLATE_WORD_RE.findall(
                    str(item.get("vocabulary") or "").lower()
                )
                target_ok = bool(target_words) and all(
                    self._keyword_hit(word, answer) for word in target_words
                )
                correct = target_ok
                if target_ok:
                    print("✓ Target word correct: %s" % item["vocabulary"])
                else:
                    print("✗ Target word missing: %s" % item["vocabulary"])
            print("Reference: %s" % self._highlight_target(
                reference, item["vocabulary"]))
            print("Target word: %s" % item["vocabulary"])
            self._print_senses(item, highlight_current=True)
            self._log(item, "translate", correct, started)
            if not correct:
                print("✗ Recorded as wrong")
            if not exact:
                hint = input(
                    "Enter=continue / a=grammar hint (no effect on score): "
                ).strip().lower()
                if hint == "a":
                    self._show_ai_hint(item, reference, answer)

    @staticmethod
    def _stems(token):
        """Return loose word forms so tense/inflection changes still match."""
        low = str(token or "").lower().strip("'-")
        if low.endswith("'s"):
            low = low[:-2]
        forms = {low}
        mapped = _IRREGULAR_STEMS.get(low)
        if mapped:
            forms.add(mapped)
        for suffix in ("ational", "ations", "ation", "ments", "ment",
                       "nesses", "ness", "ities", "ity", "ances", "ance",
                       "ences", "ence", "ally", "ly"):
            if low.endswith(suffix) and len(low) - len(suffix) >= 4:
                forms.add(low[:-len(suffix)])
        if low.endswith("ies") and len(low) > 4:
            forms.add(low[:-3] + "y")
        if low.endswith("ied") and len(low) > 4:
            forms.add(low[:-3] + "y")
        if low.endswith("es") and len(low) > 4:
            forms.add(low[:-2])
        if low.endswith("s") and not low.endswith("ss") and len(low) > 4:
            forms.add(low[:-1])
        if low.endswith("ed") and len(low) > 4:
            forms.update({low[:-2], low[:-1]})
            if low[:-2].endswith("i"):
                forms.add(low[:-3] + "y")
        if low.endswith("ing") and len(low) > 5:
            stem = low[:-3]
            forms.update({stem, stem + "e"})
            if len(stem) >= 2 and stem[-1] == stem[-2]:
                forms.add(stem[:-1])
        if low.endswith("er") and len(low) > 5:
            forms.add(low[:-2])
        if low.endswith("est") and len(low) > 6:
            forms.add(low[:-3])
        return forms

    def _keyword_hit(self, keyword, answer):
        forms = self._stems(keyword)
        for token in _TRANSLATE_WORD_RE.findall(str(answer or "")):
            if forms & self._stems(token):
                return True
        return False

    def _show_ai_hint(self, item, reference, answer):
        """Show grammar/tense feedback only; correctness is already decided."""
        print("Getting AI grammar hint...")
        try:
            grade = self._get_grader().grade(
                item["chinese"], reference, answer, item["vocabulary"]
            )
        except AIClientError as exc:
            print("AI hint unavailable: %s" % exc)
            return
        print("Grammar hint (no effect on score) %s" % (
            "(cached)" if grade.get("cached") else ""
        ))
        print("Tense: %s | Grammar: %s" % (
            "OK" if grade["tense_ok"] else "Fail",
            "OK" if grade["grammar_ok"] else "Fail",
        ))
        if grade.get("issues"):
            print("Issues:")
            for issue in grade.get("issues", []):
                print(" - %s" % issue)
        if grade["tense_ok"] and grade["grammar_ok"]:
            print("No obvious tense or grammar issues.")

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
                  AND NOT EXISTS (
                      SELECT 1 FROM sentence_word_skip k WHERE k.voc_id = c.voc_id
                  )
                ORDER BY c.due_at ASC, c.streak ASC
                LIMIT ?
            """, (now, int(limit))).fetchall()
        return [dict(row) for row in rows]

    def run_due_review(self):
        """Practice due contexts without creating or modifying FSRS cards."""
        items = self._load_due_context(limit=15)
        if not items:
            print("\nNo due context reviews. After sentence practice, the next review is scheduled automatically.")
            return
        runners = {
            "fill": self._run_fill,
            "listening": self._run_listening,
            "translate": self._run_translate,
        }
        print("\nSmart context review: %s items (sorted by due time and weakness)." % len(items))
        for item in items:
            mode = item["mode"]
            print("\n--- %s | streak %s ---" %
                  (self.MODES.get(mode, mode), item["streak"]))
            runner = runners.get(mode)
            if runner:
                runner([item])

    def show_dashboard(self):
        from trainers.progress_dashboard import ProgressDashboard
        ProgressDashboard(self.db_path).show()

    def show_stats(self):
        print("\n" + "=" * 56)
        print("Sentence practice stats")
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
            print("No sentence practice records yet.")
            return
        print("Total: %s | Correct: %s | Accuracy: %.1f%%" %
              (total[0], total[1], total[1] * 100 / total[0]))
        for row in rows:
            label = self.MODES.get(row["mode"], row["mode"])
            accuracy = row["correct"] * 100 / row["total"] if row["total"] else 0
            print("%s: %s attempts, %.1f%% accuracy, %.1f s avg" %
                  (label, row["total"], accuracy, (row["avg_ms"] or 0) / 1000))
        print("=" * 56)

    def skipped_words(self):
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT s.vocabulary
                FROM sentence_word_skip k
                INNER JOIN study_list s ON s.voc_id = k.voc_id
                ORDER BY s.vocabulary
            """).fetchall()
        return [str(row[0]) for row in rows]

    def toggle_skip(self, word):
        """切换单词的免练状态：跳过为 True，恢复为 False，找不到返回 None。"""
        value = str(word or "").strip()
        if not value:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT voc_id FROM study_list WHERE LOWER(vocabulary) = LOWER(?)",
                (value,),
            ).fetchone()
            if not row:
                return None
            exists = conn.execute(
                "SELECT 1 FROM sentence_word_skip WHERE voc_id = ?", (row["voc_id"],)
            ).fetchone()
            if exists:
                conn.execute("DELETE FROM sentence_word_skip WHERE voc_id = ?", (row["voc_id"],))
                conn.commit()
                return False
            conn.execute(
                "INSERT INTO sentence_word_skip (voc_id, created_at) VALUES (?, ?)",
                (row["voc_id"], int(time.time())),
            )
            conn.commit()
            return True

    def manage_skips(self):
        print("\nSkipped words: these words are not picked in sentence practice.")
        while True:
            words = self.skipped_words()
            print("Skipped: %s" % (", ".join(words) if words else "none"))
            value = input("Word to toggle skip (0=back): ").strip()
            if not value or value == "0":
                return
            result = self.toggle_skip(value)
            if result is None:
                print("Word not in the study list.")
            elif result:
                print("Skipped: %s" % value)
            else:
                print("Unskipped: %s" % value)

    def run(self):
        while True:
            print("\n" + "=" * 56)
            print("Sentence practice")
            print("=" * 56)
            print("5.1 Fill in the blank")
            print("5.2 Listening (choose the target word)")
            print("5.3 Chinese -> English (write the full sentence)")
            print("5.4 Stats")
            print("5.5 Smart context review (due + weak)")
            print("5.6 Progress dashboard")
            print("5.7 Skipped words")
            print("0. Back")
            choice = input("Select (0/5.1-5.7): ").strip()
            if choice == "0":
                return
            if choice in {"5.4", "4"}:
                self.show_stats()
                continue
            if choice in {"5.5", "5"}:
                self.run_due_review()
                continue
            if choice in {"5.6", "6"}:
                self.show_dashboard()
                continue
            if choice in {"5.7", "7"}:
                self.manage_skips()
                continue
            modes = {"5.1": ("fill", self._run_fill),
                     "5.2": ("listening", self._run_listening),
                     "5.3": ("translate", self._run_translate),
                     "1": ("fill", self._run_fill),
                     "2": ("listening", self._run_listening),
                     "3": ("translate", self._run_translate)}
            selected = modes.get(choice)
            if not selected:
                print("Invalid choice")
                continue
            mode, runner = selected
            print("\nChoose sentence level:")
            print("1. Simple")
            print("2. IELTS")
            level_choice = input("Select (1-2, other=back): ").strip()
            level = {"1": "simple", "2": "ielts"}.get(level_choice)
            if not level:
                continue
            count = min(15, max(5, int(getattr(self.app, "study_count", 10))))
            try:
                items = self._load_examples(level, count)
            except sqlite3.Error as exc:
                print("Failed to load examples: %s" % exc)
                print("Run python sentence_examples.py --limit 20 to generate examples.")
                continue
            if not items:
                print("No examples available for this level.")
                print("Run: python sentence_examples.py --limit 20")
                continue
            print("Picked %s words, %s sentences (multi-sense words list each common sense)." %
                  (len({item["voc_id"] for item in items}), len(items)))
            print("Words are weighted by familiarity: less familiar, more forgotten, "
                  "higher IELTS frequency come first.")
            print("Practice is logged separately and does not change the FSRS schedule.")
            runner(items)
