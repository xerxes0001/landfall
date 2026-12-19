from __future__ import annotations

import logging
import time
from typing import Any, Protocol

import httpx

from landfall import __version__

logger = logging.getLogger("landfall.ollama")

DEFAULT_TIMEOUT = 120.0
HEALTH_TIMEOUT = 2.0
OPTIONS = {
    "temperature": 0,
    "seed": 42,
    "num_ctx": 8192,
    "num_predict": 700,
}


class ModelUnavailable(Exception):
    def __init__(self, message: str = "model_unavailable", detail: str = "") -> None:
        self.reason = message
        self.detail = detail
        super().__init__(f"{message}: {detail}" if detail else message)


class ModelOutputError(Exception):
    def __init__(self, raw: str = "", detail: str = "") -> None:
        self.raw = raw
        self.detail = detail
        super().__init__(detail or "model output could not be read")


class ChatModel(Protocol):
    model: str

    def chat(
        self,
        *,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
    ) -> str: ...


class OllamaClient:
    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "llama3.2:3b",
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        health_timeout: float = HEALTH_TIMEOUT,
        sleep=None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.calls = 0
        self.retries = 0
        self.health_calls = 0
        self._timeout = timeout
        self._health_timeout = health_timeout
        self._health: bool | None = None
        self._sleep = sleep or time.sleep
        self._http = httpx.Client(
            base_url=self.base_url,
            headers={"User-Agent": f"landfall/{__version__}"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def ensure_available(self) -> None:
        if self._health is True:
            return
        if self._health is False:
            raise ModelUnavailable("model_unavailable", "health check already failed")
        self.health_calls += 1
        try:
            response = self._http.get("/api/tags", timeout=self._health_timeout)
        except httpx.HTTPError as exc:
            self._health = False
            raise ModelUnavailable(
                "model_unavailable", f"health check failed: {exc}"
            ) from exc
        if response.status_code != 200:
            self._health = False
            raise ModelUnavailable(
                "model_unavailable",
                f"health check returned HTTP {response.status_code}",
            )
        self._health = True
        logger.info("ollama healthy at %s", self.base_url)

    def chat(
        self,
        *,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
    ) -> str:
        self.ensure_available()
        payload = {
            "model": self.model,
            "stream": False,
            "format": schema,
            "options": dict(OPTIONS),
            "messages": messages,
        }
        network_retry_used = False
        while True:
            self.calls += 1
            logger.info("ollama chat model=%s call=%s", self.model, self.calls)
            try:
                response = self._http.post("/api/chat", json=payload)
            except httpx.ConnectError as exc:
                raise ModelUnavailable(
                    "model_unavailable", f"connection failed: {exc}"
                ) from exc
            except httpx.TimeoutException as exc:
                if not network_retry_used:
                    network_retry_used = True
                    self.retries += 1
                    logger.info("ollama timeout; retrying once")
                    continue
                raise ModelUnavailable(
                    "model_unavailable", f"request timed out: {exc}"
                ) from exc
            except httpx.HTTPError as exc:
                if not network_retry_used:
                    network_retry_used = True
                    self.retries += 1
                    logger.info("ollama network error; retrying once")
                    continue
                raise ModelUnavailable(
                    "model_unavailable", f"network error: {exc}"
                ) from exc

            if response.status_code != 200:
                raise ModelUnavailable(
                    "model_unavailable",
                    f"ollama returned HTTP {response.status_code}",
                )

            try:
                body = response.json()
                content = body["message"]["content"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ModelOutputError(raw=response.text, detail=str(exc)) from exc
            if not isinstance(content, str):
                raise ModelOutputError(
                    raw=response.text, detail="message.content is not a string"
                )
            return content
