import asyncio
import logging
import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, cast

import httpx

from ..errors import SourceError
from .async_client import Sleeper, aget_with_retries
from .http_client import DEFAULT_TIMEOUT, RetryPolicy

logger = logging.getLogger(__name__)

MAX_PAGES = 1000
DEFAULT_POLICY = RetryPolicy()


@dataclass(frozen=True, slots=True)
class PageResult:
    """Результат читання однієї сторінки API."""

    items: list[dict[str, Any]]
    total: int | None
    per_page: int


def make_async_client(
    base_url: str,
    token: str = "",
    timeout: httpx.Timeout = DEFAULT_TIMEOUT,
    concurrency: int = 10,
) -> httpx.AsyncClient:
    """Асинхронний клієнт із пулом зʼєднань, узгодженим із семафором."""
    headers = {"Accept": "application/json", "User-Agent": "booktracker/0.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    limits = httpx.Limits(
        max_connections=concurrency,
        max_keepalive_connections=concurrency,
    )
    return httpx.AsyncClient(
        base_url=base_url,
        headers=headers,
        timeout=timeout,
        limits=limits,
    )


class AsyncApiSource:
    """Читає книжки паралельно сторінками за допомогою asyncio та семафора."""

    name = "api"

    def __init__(
        self,
        client: httpx.AsyncClient,
        path: str = "/books",
        per_page: int = 100,
        concurrency: int = 10,
        policy: RetryPolicy = DEFAULT_POLICY,
        sleep: Sleeper = asyncio.sleep,
        max_pages: int = MAX_PAGES,
        owns_client: bool = False,
    ) -> None:
        self._client = client
        self._path = path
        self._per_page = per_page
        self._concurrency = concurrency
        self._policy = policy
        self._sleep = sleep
        self._max_pages = max_pages
        self._owns_client = owns_client

    async def _fetch_page(self, page: int) -> PageResult:
        response = await aget_with_retries(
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
            items = cast("list[dict[str, Any]]", payload)
            return PageResult(items=items, total=None, per_page=self._per_page)

        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            items = cast("list[dict[str, Any]]", payload["items"])
            raw_total = payload.get("total")
            total = (
                int(raw_total)
                if isinstance(raw_total, int) and not isinstance(raw_total, bool)
                else None
            )
            raw_per_page = payload.get("per_page")
            effective_per_page = (
                raw_per_page
                if isinstance(raw_per_page, int)
                and not isinstance(raw_per_page, bool)
                and raw_per_page > 0
                else self._per_page
            )
            return PageResult(items=items, total=total, per_page=effective_per_page)

        raise SourceError(f"{self._path}: неочікувана структура відповіді")

    def _page_count(self, first: PageResult) -> int:
        if first.total is None:
            if len(first.items) < first.per_page:
                return 1
            raise SourceError(
                f"{self._path}: сервер не повідомив total для паралельного читання"
            )
        if first.total <= 0:
            return 1
        pages = math.ceil(first.total / first.per_page)
        if pages > self._max_pages:
            raise SourceError(f"перевищено межу в {self._max_pages} сторінок")
        return pages

    async def fetch_all(self) -> list[dict[str, Any]]:
        """Збирає всі сторінки паралельно; повертає записи в порядку сторінок."""
        first = await self._fetch_page(1)
        if not first.items:
            logger.info("сторінка 1 порожня – читання завершено")
            return []

        pages = self._page_count(first)
        if pages <= 1:
            return list(first.items)

        semaphore = asyncio.Semaphore(self._concurrency)

        async def one(number: int) -> list[dict[str, Any]]:
            async with semaphore:
                return (await self._fetch_page(number)).items

        logger.info("сторінок: %d, одночасних запитів: %d", pages, self._concurrency)
        rest = await asyncio.gather(*(one(n) for n in range(2, pages + 1)))

        items = list(first.items)
        for page_items in rest:
            items.extend(page_items)
        return items

    async def _collect(self) -> list[dict[str, Any]]:
        if self._owns_client:
            async with self._client:
                return await self.fetch_all()
        return await self.fetch_all()

    def read(self) -> Iterator[dict[str, Any]]:
        """Міст у синхронний світ: конвеєр не знає про асинхронність."""
        yield from asyncio.run(self._collect())
