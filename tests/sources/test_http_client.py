from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from booktracker.errors import SourceError
from booktracker.sources.http_client import RetryPolicy, get_with_retries, retry_after


class Recorder:
    """Замість справжнього очікування запамʼятовує, скільки б ми спали."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def client_returning(*responses: httpx.Response | Exception) -> tuple[httpx.Client, list[str]]:
    """Клієнт, який віддає задані відповіді по черзі без мережі."""
    queue = list(responses)
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    transport = httpx.MockTransport(handler)
    return httpx.Client(transport=transport, base_url="http://api.test"), seen


def status(code: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(code, headers=headers or {})


def ok(payload: object = None) -> httpx.Response:
    return httpx.Response(200, json=payload if payload is not None else {"items": []})


FAST = RetryPolicy(attempts=4, backoff_base=0.5, backoff_max=8.0, jitter=0.0)


def test_ok_executes_exactly_once() -> None:
    client, seen = client_returning(ok())
    sleep = Recorder()
    response = get_with_retries(client, "/books", FAST, sleep=sleep)
    assert response.status_code == 200
    assert len(seen) == 1
    assert sleep.waits == []


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_retryable_status_retries_and_succeeds(code: int) -> None:
    client, seen = client_returning(status(code), ok())
    sleep = Recorder()
    response = get_with_retries(client, "/books", FAST, sleep=sleep)
    assert response.status_code == 200
    assert len(seen) == 2
    assert len(sleep.waits) == 1


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_non_retryable_status_fails_immediately(code: int) -> None:
    client, seen = client_returning(status(code), ok())
    sleep = Recorder()
    with pytest.raises(SourceError, match=f"HTTP {code}"):
        get_with_retries(client, "/books", FAST, sleep=sleep)
    assert len(seen) == 1
    assert sleep.waits == []


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_transport_errors_retry_and_preserve_cause(exc: httpx.TransportError) -> None:
    client, seen = client_returning(exc)
    sleep = Recorder()
    with pytest.raises(SourceError, match="вичерпано 4 спроб") as err:
        get_with_retries(client, "/books", FAST, sleep=sleep)
    assert len(seen) == 4
    assert len(sleep.waits) == 3
    assert err.value.__cause__ is exc


def test_exhausted_http_500_raises_source_error() -> None:
    client, seen = client_returning(status(500))
    sleep = Recorder()
    with pytest.raises(SourceError, match="вичерпано 4 спроб") as err:
        get_with_retries(client, "/flaky", FAST, sleep=sleep)
    assert len(seen) == 4
    assert len(sleep.waits) == 3
    assert err.value.__cause__ is None


def test_backoff_grows_exponentially() -> None:
    client, _ = client_returning(status(500), status(500), ok())
    sleep = Recorder()
    get_with_retries(client, "/books", FAST, sleep=sleep)
    assert sleep.waits == [0.5, 1.0]


def test_backoff_is_capped_at_max() -> None:
    policy = RetryPolicy(attempts=6, backoff_base=1.0, backoff_max=3.0, jitter=0.0)
    client, _ = client_returning(status(503), status(503), status(503), status(503), ok())
    sleep = Recorder()
    get_with_retries(client, "/books", policy, sleep=sleep)
    assert sleep.waits == [1.0, 2.0, 3.0, 3.0]


def test_jitter_adds_random_offset() -> None:
    policy = RetryPolicy(attempts=3, backoff_base=1.0, backoff_max=8.0, jitter=0.5)
    for _ in range(10):
        wait = policy.delay(1)
        assert 1.0 <= wait <= 1.5


def test_retry_after_seconds_beats_backoff() -> None:
    client, _ = client_returning(status(429, {"Retry-After": "3"}), ok())
    sleep = Recorder()
    get_with_retries(client, "/throttled", FAST, sleep=sleep)
    assert sleep.waits == [3.0]


def test_retry_after_zero_seconds_is_honored() -> None:
    client, _ = client_returning(status(429, {"Retry-After": "0"}), ok())
    sleep = Recorder()
    get_with_retries(client, "/throttled", FAST, sleep=sleep)
    assert sleep.waits == [0.0]


def test_retry_after_http_date() -> None:
    future = datetime.now(UTC) + timedelta(seconds=10)
    header = format_datetime(future)
    resp = status(503, {"Retry-After": header})
    wait = retry_after(resp)
    assert wait is not None
    assert 5.0 <= wait <= 12.0


def test_retry_after_naive_date_and_invalid_values() -> None:
    assert retry_after(status(429)) is None
    assert retry_after(status(429, {"Retry-After": "not-a-date"})) is None

    # Naive HTTP-date (RFC without timezone parsed with tzinfo=None)
    resp = status(429, {"Retry-After": "Mon, 01 Jan 2001 00:00:00"})
    assert retry_after(resp) == 0.0
