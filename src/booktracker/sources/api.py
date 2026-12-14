import logging
import time
from collections.abc import Callable, Iterator
from typing import Any, cast

import httpx

from ..errors import SourceError
from .http_client import DEFAULT_TIMEOUT, RetryPolicy, get_with_retries

logger = logging.getLogger(__name__)

MAX_PAGES = 1000
DEFAULT_POLICY = RetryPolicy()


def make_client(
    base_url: str,
    token: str = "",
    timeout: httpx.Timeout = DEFAULT_TIMEOUT,
) -> httpx.Client:
    """Один клієнт на весь прогін: зʼєднання перевикористовуються."""
    headers = {"Accept": "application/json", "User-Agent": "booktracker/0.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=base_url, headers=headers, timeout=timeout)


class ApiSource:
    """Читає книжки сторінками, доки сервер їх віддає."""

    name = "api"

    def __init__(
        self,
        client: httpx.Client,
        path: str = "/books",
        per_page: int = 100,
        policy: RetryPolicy = DEFAULT_POLICY,
        sleep: Callable[[float], None] = time.sleep,
        max_pages: int = MAX_PAGES,
    ) -> None:
        self._client = client
        self._path = path
        self._per_page = per_page
        self._policy = policy
        self._sleep = sleep
        self._max_pages = max_pages

    def _fetch_page(self, page: int) -> list[dict[str, Any]]:
        response = get_with_retries(
            self._client,
            self._path,
            self._policy,
            params={"page": page, "per_page": self._per_page},
            sleep=self._sleep,
        )
        try:
            payload: Any = response.json()
        except ValueError as exc:
            raise SourceError(f"{self._path}: некоректний JSON") from exc

        if isinstance(payload, list):
            return cast("list[dict[str, Any]]", payload)
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            return cast("list[dict[str, Any]]", payload["items"])
        raise SourceError(f"{self._path}: неочікувана структура відповіді")

    def read(self) -> Iterator[dict[str, Any]]:
        for page in range(1, self._max_pages + 1):
            items = self._fetch_page(page)
            if not items:
                logger.info("сторінка %d порожня – читання завершено", page)
                return
            logger.debug("сторінка %d: %d записів", page, len(items))
            yield from items
        raise SourceError(f"перевищено межу в {self._max_pages} сторінок")
