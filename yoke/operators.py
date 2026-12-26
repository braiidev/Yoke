from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request

from . import __version__

# Códigos HTTP que el servicio puede devolver de forma transitoria.
TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


class ModelError(Exception):
    pass


class TransientModelError(ModelError):
    """Fallo transitorio de red o del servicio; admite reintento."""


def fetch_models(
    base_url: str, api_key: str, timeout: float = 60
) -> list[str]:
    """Lista los ids de modelo del endpoint compatible OpenAI del provider."""
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/models",
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": f"yoke/{__version__}",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        return [
            str(entry["id"])
            for entry in data["data"]
            if isinstance(entry, dict) and entry.get("id")
        ]
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")[:500]
        finally:
            exc.close()
        raise ModelError(f"HTTP {exc.code}: {body}") from exc
    except Exception as exc:  # red, timeout, JSON, shape inválido
        raise ModelError(str(exc)) from exc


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
                "User-Agent": f"yoke/{__version__}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", "replace")[:500]
            finally:
                exc.close()
            error = TransientModelError if exc.code in TRANSIENT_HTTP_CODES else ModelError
            raise error(f"HTTP {exc.code}: {body}") from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            http.client.HTTPException,
        ) as exc:  # red, timeout, conexión cortada
            raise TransientModelError(str(exc) or exc.__class__.__name__) from exc
        except Exception as exc:  # JSON inválido u otro fallo no transitorio
            raise ModelError(str(exc)) from exc
        try:
            message = data["choices"][0]["message"]
            return message.get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ModelError("Respuesta inválida del modelo.") from exc

    def models(self) -> list[str]:
        return fetch_models(self.base_url, self.api_key, self.timeout)
