"""Shared retrying HTTP transport for free public market-data APIs."""

from __future__ import annotations

import random
import time
from typing import Any, Callable

import requests


class PublicMarketClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 10.0,
        min_interval: float = 0.15,
        max_retries: int = 3,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        if timeout <= 0 or min_interval < 0 or max_retries < 1:
            raise ValueError("Timeout und Retry-Parameter müssen gültig sein.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.sleep = sleep
        self.jitter = jitter
        self._last_request = 0.0

    def _get_json(
        self, path: str, params: dict[str, Any] | None = None
    ) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        last_error: requests.RequestException | None = None
        for attempt in range(self.max_retries):
            elapsed = time.monotonic() - self._last_request
            if elapsed < self.min_interval:
                self.sleep(self.min_interval - elapsed)
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
                self._last_request = time.monotonic()
            except requests.RequestException as exc:
                last_error = exc
                if attempt + 1 < self.max_retries:
                    self.sleep((2**attempt) * 0.25 + self.jitter() * 0.25)
                    continue
                break
            if response.status_code == 429 or response.status_code >= 500:
                last_error = requests.HTTPError(
                    f"Retryable HTTP status {response.status_code}", response=response
                )
                if attempt + 1 < self.max_retries:
                    self.sleep((2**attempt) * 0.25 + self.jitter() * 0.25)
                    continue
                break
            response.raise_for_status()
            return response.json()
        raise ConnectionError(f"Öffentliche Marktdaten nicht abrufbar: {url}") from last_error
