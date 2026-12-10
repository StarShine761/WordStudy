# -*- coding: utf-8 -*-
"""Small OpenAI-compatible chat-completions client (stdlib only)."""
import json
import urllib.error
import urllib.request

class AIClientError(RuntimeError):
    """Readable provider, network, or response error."""

class OpenAICompatibleClient:
    def __init__(self, api_key, base_url, model, timeout=45):
        if not api_key:
            raise AIClientError("API Key 未配置")
        self.api_key = str(api_key).strip()
        self.base_url = str(base_url).rstrip("/")
        self.model = str(model).strip()
        self.timeout = timeout

    def chat_json(self, system_prompt, user_prompt, temperature=0.3,
                  max_tokens=None, extra_payload=None):
        url = self.base_url
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        payload = {"model": self.model, "temperature": temperature,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt}]}
        if max_tokens:
            payload["max_tokens"] = int(max_tokens)
        if extra_payload:
            payload.update(extra_payload)
        request = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.api_key,
                     "Content-Type": "application/json",
                     "User-Agent": "WordStudy/IELTS-sentence-practice"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1000]
            raise AIClientError("AI 服务返回 HTTP %s: %s" % (exc.code, detail)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AIClientError("连接 AI 服务失败: %s" % exc) from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AIClientError("AI 服务返回了无效响应: %s" % exc) from exc
        try:
            content = str(body["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise AIClientError("AI 响应中没有 choices[0].message.content") from exc
        content = content.strip()
        if content.startswith(chr(96) * 3):
            content = content.split("\n", 1)[-1]
            if content.endswith(chr(96) * 3):
                content = content[:-3]
        try:
            result = json.loads(content)
        except json.JSONDecodeError as exc:
            raise AIClientError("AI 没有返回合法 JSON: %s" % exc) from exc
        if not isinstance(result, dict):
            raise AIClientError("AI 返回的数据结构不是 JSON 对象")
        return result
