from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import __version__


class ModelError(Exception):
    pass


class OpenAIClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60,
        reasoning_effort: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort

    def chat(self, messages: list[dict]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": f"repl-operador/{__version__}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise ModelError(f"HTTP {exc.code}: {body}") from exc
        except Exception as exc:  # red, timeout, JSON
            raise ModelError(str(exc)) from exc
        try:
            message = data["choices"][0]["message"]
            return message.get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ModelError("Respuesta inválida del modelo.") from exc
