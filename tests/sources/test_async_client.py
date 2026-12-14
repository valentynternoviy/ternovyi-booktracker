import asyncio

import httpx
import pytest

from booktracker.errors import SourceError
from booktracker.sources.async_client import aget_with_retries
from booktracker.sources.http_client import RetryPolicy


class AsyncRecorder:
    """Асинхронний аналог Recorder: запамʼятовує тривалості пауз без сну."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def async_client_returning(
    *responses: httpx.Response | Exception,
) -> tuple[httpx.AsyncClient, list[str]]:
    queue = list(responses)
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport, base_url="http://api.test"), seen


def status(code: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(code, headers=headers or {})


def ok(payload: object = None) -> httpx.Response:
    return httpx.Response(200, json=payload if payload is not None else {"items": []})


FAST = RetryPolicy(attempts=4, backoff_base=0.5, backoff_max=8.0, jitter=0.0)


def test_async_ok_executes_once() -> None:
    async def run() -> tuple[int, list[str], list[float]]:
        sleep = AsyncRecorder()
        client, seen = async_client_returning(ok())
        async with client:
            resp = await aget_with_retries(client, "/books", FAST, sleep=sleep)
        return resp.status_code, seen, sleep.waits

    code, seen, waits = asyncio.run(run())
    assert code == 200
    assert len(seen) == 1
    assert waits == []


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_async_retryable_status_retries(code: int) -> None:
    async def run() -> tuple[int, list[str], list[float]]:
        sleep = AsyncRecorder()
        client, seen = async_client_returning(status(code), ok())
        async with client:
            resp = await aget_with_retries(client, "/books", FAST, sleep=sleep)
        return resp.status_code, seen, sleep.waits

    code_out, seen, waits = asyncio.run(run())
    assert code_out == 200
    assert len(seen) == 2
    assert len(waits) == 1


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_async_non_retryable_status_fails_immediately(code: int) -> None:
    async def run() -> None:
        sleep = AsyncRecorder()
        client, seen = async_client_returning(status(code), ok())
        async with client:
            with pytest.raises(SourceError, match=f"HTTP {code}"):
                await aget_with_retries(client, "/books", FAST, sleep=sleep)
        assert len(seen) == 1
        assert sleep.waits == []

    asyncio.run(run())


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_async_transport_errors_retry_and_preserve_cause(exc: httpx.TransportError) -> None:
    async def run() -> None:
        sleep = AsyncRecorder()
        client, seen = async_client_returning(exc)
        async with client:
            with pytest.raises(SourceError, match="вичерпано 4 спроб") as err:
                await aget_with_retries(client, "/books", FAST, sleep=sleep)
        assert len(seen) == 4
        assert len(sleep.waits) == 3
        assert err.value.__cause__ is exc

    asyncio.run(run())


def test_async_exhausted_http_500_raises_source_error() -> None:
    async def run() -> None:
        sleep = AsyncRecorder()
        client, seen = async_client_returning(status(500))
        async with client:
            with pytest.raises(SourceError, match="вичерпано 4 спроб") as err:
                await aget_with_retries(client, "/flaky", FAST, sleep=sleep)
        assert len(seen) == 4
        assert len(sleep.waits) == 3
        assert err.value.__cause__ is None

    asyncio.run(run())


def test_async_retry_after_honored() -> None:
    async def run() -> list[float]:
        sleep = AsyncRecorder()
        client, _ = async_client_returning(status(429, {"Retry-After": "2"}), ok())
        async with client:
            await aget_with_retries(client, "/throttled", FAST, sleep=sleep)
        return sleep.waits

    assert asyncio.run(run()) == [2.0]


def test_waiting_does_not_block_the_event_loop() -> None:
    """Пауза між спробами має звільняти цикл подій для інших задач."""
    events: list[str] = []

    async def sibling() -> None:
        await asyncio.sleep(0.01)
        events.append("сусідня задача")

    async def slow_retry_sleep(_seconds: float) -> None:
        await asyncio.sleep(0.05)

    async def run() -> list[str]:
        client, _ = async_client_returning(status(500), ok())

        async def fetch() -> None:
            async with client:
                await aget_with_retries(client, "/flaky", FAST, sleep=slow_retry_sleep)
            events.append("запит")

        await asyncio.gather(fetch(), sibling())
        return events

    assert asyncio.run(run()) == ["сусідня задача", "запит"]
