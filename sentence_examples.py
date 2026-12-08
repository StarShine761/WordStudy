# -*- coding: utf-8 -*-
"""Generate and cache simple + IELTS examples in the existing study.db."""
import argparse
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from ai import AIClientError, DeepSeekClient, OpenAIClient

BASE_DIR = Path(__file__).resolve().parent
SYSTEM_PROMPT = (
    "You are an experienced IELTS English teacher. Create natural examples for "
    "a Chinese learner. Respect the supplied Chinese definition. Return one JSON object."
)


def load_config(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def create_client(provider=None, config_path=None):
    config = load_config(config_path or str(BASE_DIR / "user_config.json"))
    provider = (provider or os.environ.get("WORDSTUDY_AI_PROVIDER")
                or config.get("sentence_ai_provider") or "deepseek").lower()
    if provider == "deepseek":
        key = os.environ.get("DEEPSEEK_API_KEY") or config.get("deepseek_api_key")
        url = os.environ.get("DEEPSEEK_BASE_URL") or config.get("deepseek_base_url") or "https://api.deepseek.com"
        model = os.environ.get("DEEPSEEK_MODEL") or config.get("deepseek_model") or "deepseek-flash"
        return DeepSeekClient(key, url, model), provider
    if provider == "openai":
        key = os.environ.get("OPENAI_API_KEY") or config.get("openai_api_key")
        url = os.environ.get("OPENAI_BASE_URL") or config.get("openai_base_url") or "https://api.openai.com/v1"
        model = os.environ.get("OPENAI_MODEL") or config.get("openai_model") or "gpt-4.1-mini"
        return OpenAIClient(key, url, model), provider
    raise ValueError("provider 只支持 deepseek 或 openai")


def word_count(text):
    return len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", str(text or "")))


VOWELS = "aeiou"


def inflection_pattern(word):
    """Regex source matching the word and its common regular inflections."""
    base = str(word or "").strip().lower()
    if not base:
        return None
    forms = {base, base + "s", base + "es", base + "d", base + "ed", base + "ing"}
    if base.endswith("y") and len(base) > 2 and base[-2] not in VOWELS:
        forms.update({base[:-1] + "ies", base[:-1] + "ied"})
    if base.endswith("e"):
        forms.add(base[:-1] + "ing")
    if (len(base) >= 3 and base[-1] not in VOWELS and base[-1] not in "wxy"
            and base[-2] in VOWELS and base[-3] not in VOWELS):
        forms.update({base + base[-1] + "ed", base + base[-1] + "ing"})
    alternatives = "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True))
    return r"(?<![A-Za-z])(?:%s)(?![A-Za-z])" % alternatives


def contains_target(word, sentence):
    pattern = inflection_pattern(word)
    if not pattern:
        return False
    return re.search(pattern, str(sentence or ""), re.IGNORECASE) is not None


EXAMPLE_SPECS = (("simple", 5, 12), ("ielts", 10, 26))


def _clean_example(word, level, item, minimum, maximum):
    if not isinstance(item, dict):
        raise ValueError("缺少 %s 例句" % level)
    english = " ".join(str(item.get("english") or "").split()).strip()
    chinese = " ".join(str(item.get("chinese") or "").split()).strip()
    count = word_count(english)
    if not english or not chinese:
        raise ValueError("%s 例句或中文翻译为空" % level)
    if not minimum <= count <= maximum:
        raise ValueError("%s 例句长度不合要求：%s 词" % (level, count))
    if not contains_target(word, english):
        raise ValueError("%s 例句没有正确使用目标词 %s" % (level, word))
    return {"english": english, "chinese": chinese}


def _clean_collocations(value):
    if not isinstance(value, list):
        raise ValueError("collocations 必须是数组")
    items = [" ".join(str(x).split()).strip() for x in value if str(x).strip()][:3]
    if len(items) != 3:
        raise ValueError("必须提供 3 个常见搭配")
    return items


def validate_examples(word, data, levels=("simple", "ielts")):
    if not isinstance(data, dict):
        raise ValueError("AI 结果必须是 JSON 对象")
    cleaned = {}
    for level, minimum, maximum in EXAMPLE_SPECS:
        if level not in levels:
            continue
        cleaned[level] = _clean_example(word, level, data.get(level), minimum, maximum)
    cleaned["collocations"] = _clean_collocations(data.get("collocations"))
    return cleaned


def validate_senses(word, senses):
    """校验按义项组织的例句，返回规范化后的义项列表。"""
    if not isinstance(senses, list) or not senses:
        raise ValueError("senses 必须是非空数组")
    cleaned, seen = [], set()
    for sense in senses:
        if not isinstance(sense, dict):
            raise ValueError("义项必须是对象")
        key = str(sense.get("sense_key") or "").strip()
        if not key or key in seen:
            raise ValueError("sense_key 缺失或重复：%s" % key)
        seen.add(key)
        sense_text = " ".join(str(sense.get("sense_text") or "").split()).strip()
        if not sense_text:
            raise ValueError("义项 %s 缺少中文义项" % key)
        item = {
            "sense_key": key,
            "sense_text": sense_text,
            "ielts_hits": max(0, int(sense.get("ielts_hits") or 0)),
            "collocations": _clean_collocations(sense.get("collocations")),
        }
        for level, minimum, maximum in EXAMPLE_SPECS:
            example = _clean_example(word, level, sense.get(level), minimum, maximum)
            example["source"] = str(sense[level].get("source") or "written").strip() or "written"
            item[level] = example
        cleaned.append(item)
    return cleaned


class SentenceExampleStore:
    def __init__(self, study_db_path="study.db", vocab_db_path="word_learn.db"):
        self.study_db_path = str(study_db_path)
        self.vocab_db_path = str(vocab_db_path)
        self.conn = sqlite3.connect(self.study_db_path)
        self.conn.row_factory = sqlite3.Row
        self.ensure_schema()

    def _create_table(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS word_examples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                voc_id TEXT NOT NULL,
                level TEXT NOT NULL CHECK(level IN ('simple', 'ielts')),
                sense_key TEXT NOT NULL DEFAULT '1',
                sense_text TEXT NOT NULL DEFAULT '',
                ielts_hits INTEGER NOT NULL DEFAULT 0,
                english TEXT NOT NULL,
                chinese TEXT NOT NULL,
                collocations TEXT NOT NULL DEFAULT '[]',
                source TEXT NOT NULL DEFAULT 'ai',
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(voc_id, level, sense_key)
            )
        """)

    def ensure_schema(self):
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(word_examples)")}
        if columns and "sense_key" not in columns:
            # 旧表每个难度只能存一句；把已有例句并入新表的义项 1，不丢数据。
            self.conn.execute("ALTER TABLE word_examples RENAME TO word_examples_legacy")
            self._create_table()
            self.conn.execute("""
                INSERT INTO word_examples
                    (voc_id, level, sense_key, sense_text, ielts_hits, english, chinese,
                     collocations, source, provider, model, created_at)
                SELECT voc_id, level, '1', '', 0, english, chinese,
                       collocations, 'ai', provider, model, created_at
                FROM word_examples_legacy
            """)
            self.conn.execute("DROP TABLE word_examples_legacy")
        else:
            self._create_table()
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_word_examples_voc ON word_examples(voc_id)")
        self.conn.commit()

    def pending_words(self, limit=20, levels=("simple", "ielts")):
        marks = ",".join("?" for _ in levels)
        rows = self.conn.execute("""
            SELECT s.voc_id, s.vocabulary
            FROM study_list s
            WHERE s.voc_id IS NOT NULL AND TRIM(s.vocabulary) <> ''
              AND s.state > 0
              AND (SELECT COUNT(DISTINCT e.level) FROM word_examples e
                   WHERE e.voc_id = s.voc_id AND e.level IN (%s)) < ?
            ORDER BY s.id ASC LIMIT ?
        """ % marks, tuple(levels) + (len(levels), int(limit))).fetchall()
        if not rows:
            return []
        ids = [str(row["voc_id"]) for row in rows]
        meanings = {}
        if os.path.exists(self.vocab_db_path):
            vocab = sqlite3.connect(self.vocab_db_path)
            try:
                marks = ",".join("?" for _ in ids)
                found = vocab.execute(
                    "SELECT vc_id, vc_interpretation FROM VOC_TB WHERE vc_id IN (%s)" % marks, ids
                ).fetchall()
                meanings = {str(row[0]): str(row[1] or "").strip() for row in found}
            except sqlite3.Error:
                meanings = {}
            finally:
                vocab.close()
        return [{"voc_id": str(row["voc_id"]), "word": str(row["vocabulary"]).strip(),
                 "meaning": meanings.get(str(row["voc_id"]), "")} for row in rows]

    def word_for(self, voc_id):
        row = self.conn.execute(
            "SELECT vocabulary FROM study_list WHERE voc_id = ?", (str(voc_id),)
        ).fetchone()
        return str(row[0]).strip() if row else ""

    def _upsert(self, voc_id, level, sense_key, sense_text, ielts_hits, english, chinese,
                collocations, source, provider, model, now):
        self.conn.execute("""
            INSERT INTO word_examples
                (voc_id, level, sense_key, sense_text, ielts_hits, english, chinese,
                 collocations, source, provider, model, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(voc_id, level, sense_key) DO UPDATE SET
                sense_text=excluded.sense_text,
                ielts_hits=excluded.ielts_hits,
                english=excluded.english,
                chinese=excluded.chinese,
                collocations=excluded.collocations,
                source=excluded.source,
                provider=excluded.provider,
                model=excluded.model,
                created_at=excluded.created_at
        """, (str(voc_id), level, sense_key, sense_text, ielts_hits, english, chinese,
              collocations, source, provider, model, now))

    def save_word(self, voc_id, examples, provider, model):
        now = int(time.time())
        collocations = json.dumps(examples["collocations"], ensure_ascii=False)
        with self.conn:
            for level in [lv for lv, _, _ in EXAMPLE_SPECS if lv in examples]:
                item = examples[level]
                self._upsert(voc_id, level, "1", "", 0, item["english"], item["chinese"],
                             collocations, "ai", provider, model, now)

    def save_senses(self, voc_id, senses, provider, model):
        now = int(time.time())
        with self.conn:
            for sense in senses:
                collocations = json.dumps(sense["collocations"], ensure_ascii=False)
                for level, _, _ in EXAMPLE_SPECS:
                    item = sense[level]
                    self._upsert(voc_id, level, sense["sense_key"], sense["sense_text"],
                                 sense["ielts_hits"], item["english"], item["chinese"],
                                 collocations, item["source"], provider, model, now)

    def count_cached(self):
        return self.conn.execute("SELECT COUNT(*) FROM word_examples").fetchone()[0]

    def close(self):
        self.conn.close()


class SentenceExampleGenerator:
    def __init__(self, store, client, provider, model):
        self.store, self.client = store, client
        self.provider, self.model = provider, model

    LEVEL_SPECS = (
        ("simple", "beginner-friendly, 5-12 words, one clear idea"),
        ("ielts", "natural intermediate IELTS-style sentence, 10-26 words"),
    )

    def generate_one(self, word, levels=("simple", "ielts")):
        chosen = [(lv, desc) for lv, desc in self.LEVEL_SPECS if lv in levels]
        requirements = "\n".join("- %s: %s." % (lv, desc) for lv, desc in chosen)
        shape = ",".join('"%s":{"english":"...","chinese":"..."}' % lv for lv, _ in chosen)
        prompt = """Create English example sentences for this vocabulary item.
Word: {word}
Chinese definition: {meaning}

Requirements:
{requirements}
- Each sentence must use the target word or a valid inflection in the intended Chinese sense.
- Give accurate, natural Simplified Chinese translations.
- Give exactly three useful collocations for this sense.
- Avoid awkward sentences and unrelated meanings.

Return JSON exactly:
{{{shape},"collocations":["...","...","..."]}}""".format(
            word=word["word"],
            meaning=word["meaning"] or "Not available; use the most common IELTS sense.",
            requirements=requirements,
            shape=shape,
        )
        return validate_examples(word["word"], self.client.chat_json(SYSTEM_PROMPT, prompt), levels)

    def generate_missing(self, limit=20, levels=("simple", "ielts")):
        words = self.store.pending_words(limit, levels)
        result = {"total": len(words), "generated": 0, "failed": []}
        for word in words:
            try:
                examples = self.generate_one(word, levels)
                self.store.save_word(word["voc_id"], examples, self.provider, self.model)
                result["generated"] += 1
                print("[完成] %s: %s" % (word["word"], " + ".join(levels)))
            except (AIClientError, ValueError, sqlite3.Error) as exc:
                result["failed"].append({"word": word["word"], "error": str(exc)})
                print("[失败] %s: %s" % (word["word"], exc))
        return result


def import_senses(store, path, provider="assistant", model="qoder"):
    """把按义项组织的例句 JSON 写进缓存；不合格的词整词跳过并报告。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    result = {"total": len(data), "imported": 0, "senses": 0, "failed": []}
    for entry in data:
        voc_id = str(entry.get("voc_id") or "").strip()
        word = store.word_for(voc_id)
        if not word:
            result["failed"].append({"word": entry.get("word"), "error": "学习列表里没有 voc_id %s" % voc_id})
            continue
        try:
            senses = validate_senses(word, entry.get("senses"))
            store.save_senses(voc_id, senses, provider, model)
        except (ValueError, sqlite3.Error) as exc:
            result["failed"].append({"word": word, "error": str(exc)})
            continue
        result["imported"] += 1
        result["senses"] += len(senses)
    return result


def main():
    parser = argparse.ArgumentParser(description="为学习列表中的单词生成并缓存 AI 例句")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--level", choices=("simple", "ielts"))
    parser.add_argument("--provider", choices=("deepseek", "openai"))
    parser.add_argument("--study-db", default=str(BASE_DIR / "study.db"))
    parser.add_argument("--vocab-db", default=str(BASE_DIR / "word_learn.db"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--import-senses", help="导入按义项组织的例句 JSON，不调用 AI")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit 必须大于 0")
    levels = (args.level,) if args.level else ("simple", "ielts")
    store = SentenceExampleStore(args.study_db, args.vocab_db)
    try:
        if args.import_senses:
            result = import_senses(store, args.import_senses)
            print("共 %s 个词，导入 %s 个词 / %s 个义项，失败 %s 个。" %
                  (result["total"], result["imported"], result["senses"], len(result["failed"])))
            for failure in result["failed"]:
                print("[失败] %s: %s" % (failure["word"], failure["error"]))
            print("数据库现有例句记录：%s 条" % store.count_cached())
            return
        if args.dry_run:
            words = store.pending_words(args.limit, levels)
            print("待生成 %s 个单词" % len(words))
            for item in words:
                print("- %s: %s" % (item["word"], item["meaning"][:80]))
            return
        try:
            client, provider = create_client(args.provider)
        except (AIClientError, ValueError) as exc:
            print("配置错误：%s" % exc)
            print("请在现有 user_config.json 配置 deepseek_api_key/openai_api_key，或设置环境变量。")
            return
        result = SentenceExampleGenerator(store, client, provider, client.model).generate_missing(args.limit, levels)
        print("本次处理 %s 个，成功 %s 个，失败 %s 个。" %
              (result["total"], result["generated"], len(result["failed"])))
        print("数据库现有例句记录：%s 条" % store.count_cached())
    finally:
        store.close()


if __name__ == "__main__":
    main()
