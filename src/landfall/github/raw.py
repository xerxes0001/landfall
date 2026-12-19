from __future__ import annotations

import logging
from urllib.parse import quote

import httpx

from landfall import __version__

logger = logging.getLogger("landfall.raw")

RAW_ROOT = "https://raw.githubusercontent.com"


class RawFileNotFound(Exception):
    pass


class RawFetchError(Exception):
    pass


class RawClient:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._http = httpx.Client(
            base_url=RAW_ROOT,
            headers={"User-Agent": f"landfall/{__version__}"},
            timeout=timeout,
            transport=transport,
            follow_redirects=True,
        )

    def close(self) -> None:
        self._http.close()

    def get_file(self, repo: str, ref: str, path: str) -> str:
        url = f"/{repo}/{ref}/{quote(path, safe='/')}"
        logger.info("GET raw %s", url)
        try:
            response = self._http.get(url)
        except httpx.HTTPError as exc:
            raise RawFetchError(f"raw fetch failed for {path}: {exc}") from exc
        if response.status_code == 404:
            raise RawFileNotFound(path)
        if response.status_code >= 400:
            raise RawFetchError(
                f"raw fetch returned HTTP {response.status_code} for {path}"
            )
        return response.text
