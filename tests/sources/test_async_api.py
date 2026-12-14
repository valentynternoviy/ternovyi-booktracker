import asyncio
import json
from typing import Any

import httpx
import pytest

from booktracker.errors import SourceError
from booktracker.sources.async_api import AsyncApiSource, make_async_client
from booktracker.sources.http_client import RetryPolicy

FAST = RetryPolicy(attempts=2, backoff_base=0.01, backoff_max=0.05, jitter=0.0)


def _books(count: int, start: int = 0) -> list[dict[str, Any]]:
    return [
        {
            "title": f"Book {start + i}",
            "author": f"Author {start + i}",
            "pages": 100 + i,
            "category": "Fantasy",
        }
        for i in range(count)
    ]


class PagesRecorder:
    """Емулятор пагінованого API без мережі з виміром паралельності."""

    def __init__(
        self,
        total: int,
        page_size: int = 100,
        per_page_delays: dict[int, float] | None = None,
        fail_page: int | None = None,
        omit_total: bool = False,
    ) -> None:
        self.total = total
        self.page_size = page_size
        self.per_page_delays = per_page_delays or {}
        self.fail_page = fail_page
        self.omit_total = omit_total
        self.seen: list[int] = []
        self.in_flight = 0
        self.peak = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        self.seen.append(page)
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            delay = self.per_page_delays.get(page, 0.0)
            if delay > 0:
                await asyncio.sleep(delay)
            if self.fail_page == page:
                return httpx.Response(404)
            start = (page - 1) * self.page_size
            end = min(start + self.page_size, self.total)
            items = _books(max(0, end - start), start=start)
            payload: dict[str, Any] = {"items": items, "per_page": self.page_size}
            if not self.omit_total:
                payload["total"] = self.total
            return httpx.Response(200, json=payload)
        finally:
            self.in_flight -= 1

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handler),
            base_url="http://api.test",
        )


def test_make_async_client_sets_headers_and_limits() -> None:
    async def run() -> None:
        c_with = make_async_client("http://api.test", token="secret-9999", concurrency=7)
        assert c_with.headers["Authorization"] == "Bearer secret-9999"
        await c_with.aclose()

        c_without = make_async_client("http://api.test", token="", concurrency=5)
        assert "Authorization" not in c_without.headers
        await c_without.aclose()

    asyncio.run(run())


def test_all_pages_are_collected_and_each_once() -> None:
    recorder = PagesRecorder(total=250, page_size=100)

    async def run() -> list[dict[str, Any]]:
        async with recorder.client() as client:
            return await AsyncApiSource(client, per_page=100, policy=FAST).fetch_all()

    items = asyncio.run(run())
    assert len(items) == 250
    assert items[0]["title"] == "Book 0"
    assert items[-1]["title"] == "Book 249"
    assert sorted(recorder.seen) == [1, 2, 3]


def test_semaphore_limits_simultaneous_requests() -> None:
    """Понад задану межу одночасних запитів бути не має."""
    recorder = PagesRecorder(
        total=100,
        page_size=10,
        per_page_delays={p: 0.015 for p in range(2, 11)},
    )

    async def run() -> list[dict[str, Any]]:
        async with recorder.client() as client:
            return await AsyncApiSource(
                client, per_page=10, concurrency=3, policy=FAST
            ).fetch_all()

    items = asyncio.run(run())
    assert len(items) == 100
    assert 1 < recorder.peak <= 3


def test_order_preserved_when_later_page_finishes_first() -> None:
    recorder = PagesRecorder(
        total=30,
        page_size=10,
        per_page_delays={2: 0.04, 3: 0.005},
    )

    async def run() -> list[dict[str, Any]]:
        async with recorder.client() as client:
            return await AsyncApiSource(client, per_page=10, concurrency=4, policy=FAST).fetch_all()

    items = asyncio.run(run())
    assert [item["title"] for item in items] == [f"Book {i}" for i in range(30)]


def test_empty_first_page_and_single_page() -> None:
    rec_empty = PagesRecorder(total=0, page_size=10)
    rec_one = PagesRecorder(total=5, page_size=10)

    async def run() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        async with rec_empty.client() as c1, rec_one.client() as c2:
            empty = await AsyncApiSource(c1, per_page=10, policy=FAST).fetch_all()
            one = await AsyncApiSource(c2, per_page=10, policy=FAST).fetch_all()
            return empty, one

    empty, one = asyncio.run(run())
    assert empty == []
    assert len(one) == 5
    assert rec_one.seen == [1]


def test_missing_total_allows_short_first_page_but_fails_full_page() -> None:
    rec_short = PagesRecorder(total=5, page_size=10, omit_total=True)
    rec_full = PagesRecorder(total=20, page_size=10, omit_total=True)

    async def run() -> None:
        async with rec_short.client() as c1:
            items = await AsyncApiSource(c1, per_page=10, policy=FAST).fetch_all()
            assert len(items) == 5

        async with rec_full.client() as c2:
            with pytest.raises(SourceError, match="не повідомив total"):
                await AsyncApiSource(c2, per_page=10, policy=FAST).fetch_all()

    asyncio.run(run())


def test_list_payload_and_error_handling() -> None:
    async def run() -> None:
        # List payload shorter than per_page works
        async def short_list(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_books(2))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(short_list), base_url="http://api.test"
        ) as c:
            items = await AsyncApiSource(c, per_page=10, policy=FAST).fetch_all()
            assert len(items) == 2

        # Non-positive total with items falls back to 1 page
        async def zero_total(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"items": _books(2), "total": 0})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(zero_total), base_url="http://api.test"
        ) as c:
            items = await AsyncApiSource(c, per_page=10, policy=FAST).fetch_all()
            assert len(items) == 2

        # Broken JSON
        async def broken_json(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"{bad")

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(broken_json), base_url="http://api.test"
        ) as c:
            with pytest.raises(SourceError, match="некоректний JSON") as err:
                await AsyncApiSource(c, policy=FAST).fetch_all()
            assert isinstance(err.value.__cause__, json.JSONDecodeError)

        # Unexpected structure
        async def unexpected(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"wrong": True})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(unexpected), base_url="http://api.test"
        ) as c:
            with pytest.raises(SourceError, match="неочікувана структура"):
                await AsyncApiSource(c, policy=FAST).fetch_all()

    asyncio.run(run())


def test_error_on_parallel_page_aborts_gather_and_max_pages_checked() -> None:
    recorder = PagesRecorder(total=40, page_size=10, fail_page=3)

    async def run() -> None:
        async with recorder.client() as client:
            with pytest.raises(SourceError, match="HTTP 404"):
                await AsyncApiSource(client, per_page=10, policy=FAST).fetch_all()

        # Max pages check
        rec_many = PagesRecorder(total=50, page_size=10)
        async with rec_many.client() as client2:
            with pytest.raises(SourceError, match="перевищено межу в 3 сторінок"):
                await AsyncApiSource(
                    client2, per_page=10, policy=FAST, max_pages=3
                ).fetch_all()

    asyncio.run(run())


def test_sync_bridge_read_and_owns_client() -> None:
    recorder = PagesRecorder(total=25, page_size=10)
    source = AsyncApiSource(recorder.client(), per_page=10, concurrency=2, policy=FAST, owns_client=True)
    items = list(source.read())
    assert len(items) == 25

    source_unowned = AsyncApiSource(PagesRecorder(total=5, page_size=10).client(), per_page=10, policy=FAST)
    assert len(list(source_unowned.read())) == 5
