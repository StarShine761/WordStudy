# -*- coding: utf-8 -*-
"""LLM grading for Chinese-to-English sentence practice.

The grader checks meaning, tense and grammar separately, then derives the
final verdict from those three dimensions. Results are cached in study.db so
practising the same answer again does not call the API twice.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing

from .base import AIClientError
from .deepseek_client import DeepSeekClient

SYSTEM_PROMPT = """你是英语翻译判分员。根据中文、参考英文、学生翻译判断：
m=语义是否传达中文原意，同义改写也算对；
t=时态、体、语态是否与中文时间关系一致，中文无明确时间时合理即可；
g=拼写、主谓一致、单复数、冠词、介词、词性、结构是否正确；
i=逐条指出具体错误，格式“错误片段 → 正确写法（原因）”，用“；”分隔，最多3条，每条不超过40字；禁止只写“语法错误/用词不当”等笼统说法；全对时为空字符串。
只输出JSON：{"m":1,"t":1,"g":1,"i":""}
示例：{"m":1,"t":0,"g":0,"i":"go → went（yesterday 要求过去时）；go school → went to school（缺介词 to）"}"""


class TranslationGrader:
    def __init__(self, db_path, config_path="user_config.json", client=None):
        self.db_path = db_path
        self.config_path = config_path
        section = self._load_config().get("translation_grader") or {}
        self.model = str(
            os.environ.get("DEEPSEEK_GRADER_MODEL")
            or section.get("model")
            or "deepseek-v4.1-flash-1017"
        ).strip()
        self.base_url = str(
            os.environ.get("DEEPSEEK_GRADER_BASE_URL")
            or section.get("base_url")
            or "https://seekapi.cc/v1"
        ).strip().rstrip("/")
        self.api_key = str(
            os.environ.get("DEEPSEEK_GRADER_API_KEY")
            or section.get("api_key")
            or ""
        ).strip()
        try:
            self.timeout = int(section.get("timeout") or 45)
        except (TypeError, ValueError):
            self.timeout = 45
        try:
            self.max_tokens = int(section.get("max_tokens") or 160)
        except (TypeError, ValueError):
            self.max_tokens = 160
        self.disable_thinking = bool(section.get("disable_thinking", True))
        self.client = client
        if self.client is None and self.api_key:
            self.client = DeepSeekClient(
                self.api_key, self.base_url, self.model, self.timeout
            )
        self._ensure_cache()

    @property
    def available(self):
        return self.client is not None

    def _load_config(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _connect(self):
        return sqlite3.connect(self.db_path)

    def _ensure_cache(self):
        with closing(self._connect()) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS translation_grade_cache (
                    fingerprint TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    meaning_ok INTEGER NOT NULL,
                    tense_ok INTEGER NOT NULL,
                    grammar_ok INTEGER NOT NULL,
                    verdict INTEGER NOT NULL,
                    issues TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
            """)
            conn.commit()

    @staticmethod
    def _normalise(text):
        return re.sub(r"\s+", " ", str(text or "").strip().lower())

    def _fingerprint(self, chinese, reference, answer):
        raw = "\n".join([
            "grader-v2",
            self.model,
            self._normalise(chinese),
            self._normalise(reference),
            self._normalise(answer),
        ])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _cache_get(self, fingerprint):
        with closing(self._connect()) as conn:
            row = conn.execute("""
                SELECT meaning_ok, tense_ok, grammar_ok, verdict, issues
                FROM translation_grade_cache WHERE fingerprint = ?
            """, (fingerprint,)).fetchone()
        if not row:
            return None
        try:
            issues = json.loads(row[4] or "[]")
        except ValueError:
            issues = []
        return {
            "meaning_ok": bool(row[0]),
            "tense_ok": bool(row[1]),
            "grammar_ok": bool(row[2]),
            "verdict": bool(row[3]),
            "issues": issues if isinstance(issues, list) else [],
            "cached": True,
            "model": self.model,
        }

    def _cache_put(self, fingerprint, result):
        with closing(self._connect()) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO translation_grade_cache
                    (fingerprint, model, meaning_ok, tense_ok, grammar_ok,
                     verdict, issues, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                fingerprint, self.model,
                int(result["meaning_ok"]), int(result["tense_ok"]),
                int(result["grammar_ok"]), int(result["verdict"]),
                json.dumps(result["issues"], ensure_ascii=False),
                int(time.time()),
            ))
            conn.commit()

    @staticmethod
    def _as_bool(value):
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return value.strip().lower() in {"true", "1", "yes", "y", "是"}
        return False

    def grade(self, chinese, reference, answer, vocabulary=""):
        """Return a grade dict; raises AIClientError when the API is unavailable."""
        if not self.client:
            raise AIClientError("未配置 AI 判分 API Key")
        fingerprint = self._fingerprint(chinese, reference, answer)
        cached = self._cache_get(fingerprint)
        if cached:
            return cached

        user_prompt = (
            "中文原意：%s\n参考英文：%s\n学生翻译：%s\n目标词：%s"
            % (chinese, reference, answer, vocabulary)
        )
        raw = self.client.chat_json(
            SYSTEM_PROMPT, user_prompt, temperature=0,
            max_tokens=self.max_tokens,
            extra_payload=({"thinking": {"type": "disabled"}}
                           if self.disable_thinking else None),
        )

        meaning_ok = self._as_bool(raw.get("m", raw.get("meaning_ok")))
        tense_ok = self._as_bool(raw.get("t", raw.get("tense_ok")))
        grammar_ok = self._as_bool(raw.get("g", raw.get("grammar_ok")))
        verdict = meaning_ok and tense_ok and grammar_ok

        issues = raw.get("i", raw.get("issues")) or []
        if isinstance(issues, str):
            issues = [issues]
        elif not isinstance(issues, list):
            issues = []
        cleaned = []
        for item in issues:
            for part in re.split(r"[；;]", str(item)):
                part = part.strip()
                if part:
                    cleaned.append(part)
        issues = cleaned
        if not verdict and not issues:
            failed = []
            if not meaning_ok:
                failed.append("语义")
            if not tense_ok:
                failed.append("时态")
            if not grammar_ok:
                failed.append("语法")
            issues = ["%s未通过" % "、".join(failed)]

        result = {
            "meaning_ok": meaning_ok,
            "tense_ok": tense_ok,
            "grammar_ok": grammar_ok,
            "verdict": verdict,
            "issues": issues,
            "cached": False,
            "model": self.model,
        }
        self._cache_put(fingerprint, result)
        return result
