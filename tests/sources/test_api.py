import json
from typing import Any

import httpx
import pytest

from booktracker.errors import SourceError
from booktracker.sources.api import ApiSource, make_client
from booktracker.sources.http_client import RetryPolicy

FAST = RetryPolicy(attempts=2, backoff_base=0.01, backoff_max=0.05, jitter=0.0)


def _book(idx: int) -> dict[str, Any]:
    return {
        "title": f"Book {idx}",
        "author": f"Author {idx}",
        "pages": 100 + idx,
        "category": "Fantasy",
    }


def pages_client(pages: list[Any]) -> tuple[httpx.Client, list[int]]:
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        seen.append(page)
        payload = pages[page - 1] if page - 1 < len(pages) else {"items": []}
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    return httpx.Client(transport=transport, base_url="http://api.test"), seen


def test_make_client_sets_and_omits_auth_header() -> None:
    c_with = make_client("http://api.test", token="secret-123")
    assert c_with.headers["Authorization"] == "Bearer secret-123"
    c_with.close()

    c_without = make_client("http://api.test", token="")
    assert "Authorization" not in c_without.headers
    c_without.close()


def test_api_source_reads_dict_and_list_formats() -> None:
    client, seen = pages_client(
        [
            {"items": [_book(1), _book(2)]},
            [_book(3)],
            [],
        ]
    )
    items = list(ApiSource(client, policy=FAST).read())
    assert len(items) == 3
    assert [i["title"] for i in items] == ["Book 1", "Book 2", "Book 3"]
    assert seen == [1, 2, 3]


def test_reading_is_lazy() -> None:
    """Перша сторінка не має тягнути за собою решту."""
    client, seen = pages_client(
        [
            {"items": [_book(0), _book(1)]},
            {"items": [_book(2), _book(3)]},
            {"items": []},
        ]
    )
    first = next(iter(ApiSource(client, policy=FAST).read()))
    assert first["title"] == "Book 0"
    assert len(seen) == 1


def test_empty_first_page_stops_immediately() -> None:
    client, seen = pages_client([{"items": []}])
    assert list(ApiSource(client, policy=FAST).read()) == []
    assert seen == [1]


def test_broken_json_raises_source_error_with_cause() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{not valid json")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")
    with pytest.raises(SourceError, match="некоректний JSON") as err:
        list(ApiSource(client, policy=FAST).read())
    assert isinstance(err.value.__cause__, json.JSONDecodeError)


@pytest.mark.parametrize("bad_payload", [{"data": []}, {"items": "not-list"}, "text", 123])
def test_unexpected_payload_structure_raises_source_error(bad_payload: Any) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=bad_payload)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")
    with pytest.raises(SourceError, match="неочікувана структура відповіді"):
        list(ApiSource(client, policy=FAST).read())


def test_max_pages_limit_prevents_infinite_loop() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [_book(1)]})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")
    with pytest.raises(SourceError, match="перевищено межу в 3 сторінок"):
        list(ApiSource(client, policy=FAST, max_pages=3).read())
