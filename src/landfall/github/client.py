from __future__ import annotations

import logging
import threading
import time
from collections import deque
from enum import Enum
from typing import Any
from urllib.parse import urlencode

import httpx

from landfall import __version__
from landfall.store.cache import Cache

logger = logging.getLogger("landfall.github")

API_ROOT = "https://api.github.com"
TOKEN_URL = "https://github.com/settings/tokens?type=beta"


class Pool(str, Enum):
    CORE = "core"
    SEARCH = "search"
    GRAPHQL = "graphql"


class GitHubError(Exception):
    pass


class AuthError(GitHubError):
    pass


class RepoNotFound(GitHubError):
    pass


class ServerError(GitHubError):
    pass


class RateLimitExhausted(GitHubError):
    def __init__(self, pool: Pool, reset_at: float | None = None) -> None:
        self.pool = pool
        self.reset_at = reset_at
        detail = f"; resets at {int(reset_at)}" if reset_at else ""
        super().__init__(f"{pool.value} rate limit exhausted{detail}")


class _PoolState:
    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self.timestamps: deque[float] = deque()
        self.remaining: int | None = None
        self.reset_at: float | None = None


class GitHubClient:
    def __init__(
        self,
        token: str | None = None,
        *,
        anonymous: bool = False,
        transport: httpx.BaseTransport | None = None,
        cache: Cache | None = None,
        sleep=None,
        now=None,
        timeout: float = 30.0,
        verbose: bool = False,
    ) -> None:
        if not token and not anonymous:
            raise AuthError(
                "GITHUB_TOKEN is not set. Create a token at "
                f"{TOKEN_URL} (no scopes are needed for public repositories), "
                "or pass --anonymous."
            )

        self.token = token
        self.anonymous = bool(anonymous and not token)
        self.cache = cache
        self.verbose = verbose
        self._sleep = sleep or time.sleep
        self._now = now or time.time

        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"landfall/{__version__}",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        self._http = httpx.Client(
            base_url=API_ROOT,
            headers=headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=True,
        )
        self._semaphore = threading.Semaphore(4)
        self.calls: dict[Pool, int] = {
            Pool.CORE: 0,
            Pool.SEARCH: 0,
            Pool.GRAPHQL: 0,
        }
        self._pools: dict[Pool, _PoolState] = {
            Pool.CORE: _PoolState(limit=5000, window=3600.0),
            Pool.SEARCH: _PoolState(limit=25, window=60.0),
            Pool.GRAPHQL: _PoolState(limit=5000, window=3600.0),
        }

        if self.anonymous:
            logger.warning(
                "running anonymously at 60 core requests/hour; "
                "author-history checks fall back to REST search"
            )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def get(
        self,
        path: str,
        *,
        pool: Pool = Pool.CORE,
        params: dict[str, Any] | None = None,
        etag_ttl: float | None = None,
    ) -> Any:
        key = self._etag_key(path, params)
        entry = self.cache.get_etag(key) if self.cache else None

        if entry and etag_ttl is not None:
            age = self._now() - float(entry.get("fetched_at", 0))
            if age < etag_ttl:
                if self.cache:
                    self.cache.hits += 1
                logger.info("cache hit %s %s", pool.value, path)
                return entry["body"]

        headers: dict[str, str] = {}
        if entry and entry.get("etag"):
            headers["If-None-Match"] = str(entry["etag"])

        response = self._request("GET", path, pool=pool, params=params, headers=headers)

        if response.status_code == 304:
            if not entry:
                raise GitHubError(f"304 for {path} without a cached body")
            if self.cache:
                self.cache.set_etag(key, entry.get("etag"), entry["body"], self._now())
                self.cache.hits += 1
            logger.info("etag hit %s %s", pool.value, path)
            return entry["body"]

        body = self._json(response)
        etag = response.headers.get("etag")
        if etag and self.cache:
            self.cache.set_etag(key, etag, body, self._now())
        return body

    def get_search(self, query: str, *, page: int = 1, per_page: int = 100) -> Any:
        params = {
            "q": query,
            "per_page": per_page,
            "page": page,
            "sort": "created",
            "order": "desc",
        }
        return self.get("/search/issues", pool=Pool.SEARCH, params=params)

    def post_graphql(self, query: str) -> Any:
        response = self._request("POST", "/graphql", pool=Pool.GRAPHQL, json={"query": query})
        return self._json(response)

    def _request(
        self,
        method: str,
        path: str,
        *,
        pool: Pool,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        attempts = 0
        rate_retries = 0
        retry_after_retries = 0

        while True:
            self._wait_for_slot(pool)
            if self.verbose:
                logger.info(
                    "%s %s pool=%s remaining=%s",
                    method,
                    path,
                    pool.value,
                    self._pools[pool].remaining,
                )

            try:
                with self._semaphore:
                    response = self._http.request(
                        method, path, params=params, headers=headers, json=json
                    )
            except httpx.HTTPError as exc:
                if attempts < 2:
                    wait = 2 ** attempts
                    attempts += 1
                    logger.info("transport error (%s); retrying in %ss", exc, wait)
                    self._sleep(wait)
                    continue
                raise GitHubError(f"request failed: {exc}") from exc

            self._update_budget(pool, response.headers)
            status = response.status_code

            if status == 304:
                return response

            self.calls[pool] += 1

            if status < 400:
                return response

            if status == 401:
                raise AuthError("GitHub rejected the token (401)")
            if status == 404:
                raise RepoNotFound(f"not found: {path}")
            if status == 451:
                raise GitHubError(f"unavailable for legal reasons: {path}")

            if status in (403, 429):
                remaining = response.headers.get("x-ratelimit-remaining")
                reset = response.headers.get("x-ratelimit-reset")
                if remaining == "0" and reset:
                    reset_at = float(reset)
                    wait = max(0.0, reset_at - self._now()) + 0.5
                    rate_retries += 1
                    if rate_retries > 3:
                        raise RateLimitExhausted(pool, reset_at)
                    logger.info(
                        "%s pool exhausted; sleeping %.1fs until reset",
                        pool.value,
                        wait,
                    )
                    self._sleep(wait)
                    continue

                retry_after = response.headers.get("retry-after")
                if retry_after:
                    wait = float(retry_after)
                    retry_after_retries += 1
                    if retry_after_retries > 1:
                        raise RateLimitExhausted(pool)
                    logger.info("secondary limit; sleeping %.1fs", wait)
                    self._sleep(wait)
                    continue

                raise GitHubError(
                    f"forbidden ({status}): {self._error_message(response)}"
                )

            if 500 <= status < 600:
                if attempts < 2:
                    wait = 2 ** attempts
                    attempts += 1
                    logger.info("server error %s; retrying in %ss", status, wait)
                    self._sleep(wait)
                    continue
                raise ServerError(
                    f"server error {status}: {self._error_message(response)}"
                )

            raise GitHubError(f"HTTP {status}: {self._error_message(response)}")

    def _wait_for_slot(self, pool: Pool) -> None:
        state = self._pools[pool]
        now = self._now()
        self._prune(state, now)

        if state.remaining is not None and state.remaining < 5 and state.reset_at:
            if state.reset_at > now:
                wait = state.reset_at - now + 0.5
                logger.info(
                    "%s budget low (%s); sleeping %.1fs until reset",
                    pool.value,
                    state.remaining,
                    wait,
                )
                self._sleep(wait)
                now = self._now()
                self._prune(state, now)
            state.remaining = None

        if len(state.timestamps) >= state.limit:
            wait = state.timestamps[0] + state.window - now + 0.01
            if wait > 0:
                logger.info("%s local limit reached; sleeping %.1fs", pool.value, wait)
                self._sleep(wait)
                now = self._now()
                self._prune(state, now)

        state.timestamps.append(now)

    @staticmethod
    def _prune(state: _PoolState, now: float) -> None:
        while state.timestamps and state.timestamps[0] <= now - state.window:
            state.timestamps.popleft()

    def _update_budget(self, pool: Pool, headers: httpx.Headers) -> None:
        state = self._pools[pool]
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        if remaining is not None:
            try:
                state.remaining = int(remaining)
            except ValueError:
                pass
        if reset is not None:
            try:
                state.reset_at = float(reset)
            except ValueError:
                pass

    @staticmethod
    def _etag_key(path: str, params: dict[str, Any] | None) -> str:
        if not params:
            return f"GET {path}"
        encoded = urlencode(sorted((str(k), str(v)) for k, v in params.items()))
        return f"GET {path}?{encoded}"

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            raise GitHubError(f"invalid JSON from {response.request.url}") from exc

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return response.text[:200]
        if isinstance(payload, dict) and payload.get("message"):
            return str(payload["message"])
        return response.text[:200]
