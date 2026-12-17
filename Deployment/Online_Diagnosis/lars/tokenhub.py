"""OpenAI-compatible HTTPS chat client."""
from __future__ import annotations

import os
import re
import time

import httpx


class ModelError(RuntimeError):
    """Safe to show in reports. Never include request or provider response bodies."""


def api_key() -> str:
    key = os.getenv("LARS_API_KEY", "").strip()
    if not key:
        raise ModelError("Set LARS_API_KEY to your own API key.")
    if not re.fullmatch(r"""[^\s'"]+""", key) or not key.isascii() or not key.isprintable():
        raise ModelError("Provide a single API key without spaces or quotes.")
    return key


def _base_url(value: str | None) -> str:
    raw = (value or os.getenv("LARS_BASE_URL", "")).strip().rstrip("/")
    raw = raw.removesuffix("/chat/completions").rstrip("/")
    try:
        url = httpx.URL(raw)
    except httpx.InvalidURL:
        raise ModelError("Invalid API base URL.") from None
    if url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment:
        raise ModelError("Set --base-url or LARS_BASE_URL to an HTTPS API base URL without credentials or query parameters.")
    return str(url)


def _discover_model(client: httpx.Client) -> str | None:
    """Use the same service for discovery. Some gateways only support a default route."""
    try:
        response = client.get("models")
        if response.status_code != 200:
            return None
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return None
    candidates = []
    for item in body["data"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        name = item["id"].strip()
        if not name or re.search(r"embed|rerank|moderation|image|audio|speech|transcri|tts|video", name, re.I):
            continue
        if item.get("default") is True or name == body.get("default_model"):
            return name
        if item.get("type") in ("chat", "chat.completions") or "chat" in name.lower():
            return name
        candidates.append(name)
    return candidates[0] if candidates else None


class TokenHub:
    def __init__(self, model: str | None = None, *, base_url: str | None = None, timeout: float = 120,
                 thinking: bool = False):
        self.base_url = _base_url(base_url)
        self.model = (model or os.getenv("LARS_MODEL", "")).strip() or None
        self.thinking = thinking
        self.http = httpx.Client(
            base_url=self.base_url + "/", timeout=httpx.Timeout(timeout, connect=15.0),
            follow_redirects=False, headers={"Authorization": "Bearer " + api_key()},
        )
        if not self.model:
            self.model = _discover_model(self.http)

    def close(self):
        self.http.close()

    def complete(self, stage: str, messages: list[dict]) -> str:
        payload = {
            "messages": messages, "stream": False,
            "max_tokens": 8192,
            "response_format": {"type": "json_object"},
        }
        if self.model:
            payload["model"] = self.model
        if self.thinking:
            payload["thinking"] = {"type": "enabled"}
        else:
            payload["temperature"] = 0
            if (self.model or "").lower().startswith("deepseek-") and self.http.base_url.host == "tokenhub.tencentmaas.com":
                payload["thinking"] = {"type": "disabled"}
        # Do not replay paid calls after an ambiguous read timeout.
        for attempt in range(3):
            try:
                response = self.http.post("chat/completions", json=payload)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt == 2:
                    raise ModelError("Chat API connection failed") from None
                time.sleep(2 ** attempt)
                continue
            except httpx.HTTPError as exc:
                raise ModelError(f"Chat API transport error ({type(exc).__name__})") from None
            if response.status_code == 429 and attempt < 2:
                pause = response.headers.get("retry-after", "")
                time.sleep(min(30, int(pause)) if pause.isdigit() else 2 ** attempt)
                continue
            if response.status_code != 200:
                hint = " Try --model with a supported chat model ID." if response.status_code in (400, 404, 422) else ""
                raise ModelError(f"Chat API HTTP {response.status_code} during {stage}.{hint}")
            try:
                data = response.json()
                choice = data["choices"][0]
                content = choice["message"]["content"]
            except (KeyError, IndexError, TypeError, AttributeError, ValueError):
                raise ModelError("Malformed chat-completions response") from None
            if choice.get("finish_reason") == "length":
                if attempt == 0:
                    payload["messages"] = [*messages, {"role": "user", "content":
                        "The output exceeded the token budget. Return the complete JSON with brief "
                        "findings, no repeated context and no optional examples. Keep all required fields."}]
                    continue
                raise ModelError(f"Truncated model response during {stage}")
            if not isinstance(content, str) or not content.strip():
                raise ModelError("Empty model response")
            return content
