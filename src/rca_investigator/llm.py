"""Client for a local language model served by Ollama (https://ollama.com).

Uses only the Python standard library, so there are no extra dependencies, and
everything runs on the local machine for free.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

DEFAULT_HOST = os.environ.get("RCA_OLLAMA_HOST", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("RCA_MODEL", "qwen2.5:3b")
NUM_CTX = 8192  # most text the local model may hold at once


def context_for(*texts: str | None, reply_tokens: int = 1500) -> int:
    """A reading window just big enough for this request: small windows keep the model
    fast and on the graphics chip, which matters on 8 GB Macs."""
    need = sum(len(t or "") for t in texts) / 3.2 + reply_tokens
    return int(min(NUM_CTX, max(4096, -(-need // 1024) * 1024)))


class LLMError(RuntimeError):
    """Raised when the model cannot be reached or returns an unusable answer."""


class OllamaClient:
    def __init__(self, model: str = DEFAULT_MODEL, host: str = DEFAULT_HOST, timeout: float = 600):
        self.model = model
        self.host = host.rstrip("/")
        self.timeout = timeout

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.host}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"cannot reach Ollama at {self.host}: {exc}") from exc

    def installed_models(self) -> list[str]:
        """Names of the models available locally."""
        return [m["name"] for m in self._request("/api/tags").get("models", [])]

    def has_model(self) -> bool:
        names = self.installed_models()
        return self.model in names or f"{self.model}:latest" in names

    def chat(
        self,
        prompt: str,
        system: str | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.1,
    ) -> str:
        """Send one prompt and return the model's reply.

        If json_schema is given, the model is constrained to reply with JSON
        matching that schema.
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature,
                        "num_ctx": context_for(prompt, system, str(json_schema or ""))},
        }
        if json_schema is not None:
            payload["format"] = json_schema
        reply = self._request("/api/chat", payload)
        try:
            return reply["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise LLMError(f"unexpected reply from Ollama: {reply}") from exc

    def chat_stream(self, prompt: str, system: str | None = None,
                    temperature: float = 0.1) -> Iterator[str]:
        """Like chat(), but yields the reply piece by piece as the model writes it."""
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        payload = {"model": self.model, "messages": messages, "stream": True,
                   "options": {"temperature": temperature, "num_ctx": context_for(prompt, system)}}
        req = urllib.request.Request(f"{self.host}/api/chat", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                for line in resp:
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if part.get("error"):
                        raise LLMError(part["error"])
                    text = part.get("message", {}).get("content", "")
                    if text:
                        yield text
                    if part.get("done"):
                        break
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"cannot reach Ollama at {self.host}: {exc}") from exc

    def chat_json(self, prompt: str, json_schema: dict[str, Any], system: str | None = None) -> Any:
        """Like chat(), but parses and returns the JSON reply."""
        text = self.chat(prompt, system=system, json_schema=json_schema)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"model did not return valid JSON: {text[:200]}") from exc


class CloudClient:
    """Any OpenAI-compatible chat service: your own server (vLLM, LM Studio, Ollama on a
    rented GPU) or a hosted provider. Used only when configured and chosen by the user,
    because the text of the conversation and documents is sent to that service.

    Configure with RCA_CLOUD_LLM_URL (e.g. https://api.example.com/v1),
    RCA_CLOUD_LLM_MODEL and RCA_CLOUD_LLM_KEY.
    """

    def __init__(self, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 120):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    @property
    def host(self) -> str:
        from urllib.parse import urlparse

        return urlparse(self.base_url).hostname or self.base_url

    def _post(self, body: dict) -> Any:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(f"{self.base_url}/chat/completions",
                                     data=json.dumps(body).encode(), headers=headers)
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            raise LLMError(f"cloud model error {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"cannot reach the cloud model at {self.host}: {exc}") from exc

    def _messages(self, prompt: str, system: str | None) -> list[dict]:
        return ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}]

    def chat(self, prompt: str, system: str | None = None,
             json_schema: dict[str, Any] | None = None, temperature: float = 0.1) -> str:
        body: dict[str, Any] = {"model": self.model, "temperature": temperature,
                                "messages": self._messages(prompt, system)}
        if json_schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "reply", "schema": json_schema}}
        with self._post(body) as resp:
            reply = json.load(resp)
        try:
            return reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected reply from the cloud model: {str(reply)[:200]}") from exc

    def chat_json(self, prompt: str, json_schema: dict[str, Any], system: str | None = None) -> Any:
        hint = "\nReply with JSON only, matching this schema:\n" + json.dumps(json_schema)
        text = self.chat(prompt, system=(system or "") + hint, json_schema=json_schema)
        text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"cloud model did not return valid JSON: {text[:200]}") from exc

    def chat_stream(self, prompt: str, system: str | None = None,
                    temperature: float = 0.1) -> Iterator[str]:
        body = {"model": self.model, "temperature": temperature, "stream": True,
                "messages": self._messages(prompt, system)}
        with self._post(body) as resp:
            for raw in resp:
                line = raw.decode(errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    piece = json.loads(data)["choices"][0].get("delta", {}).get("content")
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                if piece:
                    yield piece


def cloud_llm() -> CloudClient | None:
    """The cloud brain, only if the person running CuteBot configured one."""
    url, model = os.environ.get("RCA_CLOUD_LLM_URL"), os.environ.get("RCA_CLOUD_LLM_MODEL")
    return CloudClient(url, model, os.environ.get("RCA_CLOUD_LLM_KEY")) if url and model else None


def local_text_models(host: str = DEFAULT_HOST) -> list[str]:
    """Text models installed in Ollama (vision and embedding models left out)."""
    skip = ("embed", "vl", "vision", "llava", "moondream", "minicpm-v", "bakllava")
    try:
        names = OllamaClient(host=host, timeout=3).installed_models()
    except Exception:  # noqa: BLE001 (Ollama not running)
        return []
    return [n for n in names if not any(s in n.lower() for s in skip)]


def brain_label(model: str) -> str:
    import re

    size = re.search(r"(\d+(?:\.\d+)?)b\b", model.lower())
    b = float(size.group(1)) if size else 0
    kind = "Small" if b and b < 5 else "Bigger" if b and b < 10 else "Large" if b else "Local"
    return f"{kind} · {model} · on this computer"
