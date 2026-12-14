import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from booktracker.api.deps import get_repository
from booktracker.domain.models import Book
from booktracker.domain.text import normalize_title
from booktracker.errors import StorageError
from booktracker.services.read_models import BookRecord


def test_health_empty(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "books": 0}


def test_health_filled(filled: TestClient) -> None:
    response = filled.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "books": 6}


def test_list_empty(client: TestClient) -> None:
    response = client.get("/books")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


def test_list_filled_and_item_shape(filled: TestClient) -> None:
    response = filled.get("/books")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 6
    assert len(data["items"]) == 6
    first = data["items"][0]
    assert set(first.keys()) == {"id", "title", "author", "pages", "genre"}
    assert first["title"] == "dune"


def test_filter_by_genre(filled: TestClient) -> None:
    response = filled.get("/books", params={"genre": "Fantasy"})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert {item["title"] for item in data["items"]} == {"the hobbit", "name of the wind"}


def test_filter_by_min_pages(filled: TestClient) -> None:
    response = filled.get("/books", params={"min_pages": 400})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert {item["title"] for item in data["items"]} == {"dune", "name of the wind"}


def test_filter_combined_genre_and_min_pages(filled: TestClient) -> None:
    response = filled.get("/books", params={"genre": "Fantasy", "min_pages": 400})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["title"] == "name of the wind"


def test_filter_unknown_genre_returns_empty_page(filled: TestClient) -> None:
    response = filled.get("/books", params={"genre": "NonExistent"})
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


def test_limit_slices_items_but_preserves_total(filled: TestClient) -> None:
    response = filled.get("/books", params={"limit": 2})
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 2
    assert data["total"] == 6
    assert data["limit"] == 2
    assert data["offset"] == 0


def test_offset_shifts_window_without_overlap(filled: TestClient) -> None:
    page1 = filled.get("/books", params={"limit": 2, "offset": 0}).json()
    page2 = filled.get("/books", params={"limit": 2, "offset": 2}).json()
    ids1 = {item["id"] for item in page1["items"]}
    ids2 = {item["id"] for item in page2["items"]}
    assert len(ids1) == 2 and len(ids2) == 2
    assert ids1.isdisjoint(ids2)


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 1000}, "limit"),
        ({"offset": -1}, "offset"),
        ({"min_pages": 0}, "min_pages"),
    ],
)
def test_invalid_query_params_return_422_with_loc(
    client: TestClient, query: dict[str, int], field: str
) -> None:
    response = client.get("/books", params=query)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail[0]["loc"] == ["query", field]


@pytest.mark.parametrize("limit", [0, 51])
def test_invalid_stats_limit_returns_422(client: TestClient, limit: int) -> None:
    response = client.get("/books/stats/genres", params={"limit": limit})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "limit"]


def test_get_book_200(filled: TestClient) -> None:
    first_id = filled.get("/books", params={"limit": 1}).json()["items"][0]["id"]
    response = filled.get(f"/books/{first_id}")
    assert response.status_code == 200
    assert response.json()["id"] == first_id


def test_get_missing_book_returns_404_without_traceback(filled: TestClient) -> None:
    response = filled.get("/books/999999")
    assert response.status_code == 404
    body = response.json()
    assert "999999" in body["detail"]
    assert "Traceback" not in response.text


def test_get_non_numeric_id_returns_422(filled: TestClient) -> None:
    response = filled.get("/books/abc")
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "book_id"]


def test_create_book_201_and_normalizes_title(client: TestClient) -> None:
    payload = {
        "title": "  Clean   CODE ",
        "author": "  Robert   Martin ",
        "pages": 464,
        "genre": "Programming",
    }
    response = client.post("/books", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["title"] == normalize_title("  Clean   CODE ")
    assert data["author"] == "Robert Martin"
    assert data["pages"] == 464
    assert data["genre"] == "Programming"
    assert isinstance(data["id"], int)


def test_create_duplicate_book_returns_409(filled: TestClient) -> None:
    response = filled.post(
        "/books",
        json={"title": "  DUNE ", "author": "Frank Herbert", "pages": 412, "genre": "Sci-Fi"},
    )
    assert response.status_code == 409
    assert "вже існує" in response.json()["detail"]


def test_create_same_title_different_author_succeeds(filled: TestClient) -> None:
    response = filled.post(
        "/books",
        json={"title": "dune", "author": "Another Author", "pages": 120, "genre": "Sci-Fi"},
    )
    assert response.status_code == 201


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"title": "   ", "author": "Author"}, "title"),
        ({"title": "Valid", "author": "   "}, "author"),
        ({"title": "", "author": "Author"}, "title"),
        ({"title": "Valid", "author": "Author", "pages": 0}, "pages"),
        ({"title": "Valid", "author": "Author", "pages": -5}, "pages"),
    ],
)
def test_create_invalid_book_returns_422(
    client: TestClient, payload: dict[str, object], field: str
) -> None:
    response = client.post("/books", json=payload)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


def test_genre_stats_and_limit(filled: TestClient) -> None:
    response = filled.get("/books/stats/genres", params={"limit": 2})
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2
    assert {item["genre"] for item in data} == {"Sci-Fi", "Fantasy"}
    assert all(item["count"] == 2 for item in data)


def test_openapi_schema_and_docs(client: TestClient) -> None:
    schema_resp = client.get("/openapi.json")
    assert schema_resp.status_code == 200
    schema = schema_resp.json()
    assert schema["openapi"].startswith("3.")
    assert schema["info"]["title"] == "BookTracker API"
    assert "/health" in schema["paths"]
    assert "/books" in schema["paths"]
    assert "/books/{book_id}" in schema["paths"]
    assert "/books/stats/genres" in schema["paths"]

    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200


def test_storage_error_returns_503_without_traceback(app: FastAPI) -> None:
    class FailingRepo:
        def count(self) -> int:
            raise StorageError("disk offline")

        def add_many(self, books: object) -> int:
            raise StorageError("disk offline")

        def get(self, book_id: int) -> BookRecord | None:
            raise StorageError("disk offline")

        def search(
            self,
            genre: str | None = None,
            min_pages: int | None = None,
            limit: int = 20,
            offset: int = 0,
        ) -> list[BookRecord]:
            raise StorageError("disk offline")

        def count_matching(
            self,
            genre: str | None = None,
            min_pages: int | None = None,
        ) -> int:
            raise StorageError("disk offline")

        def add_one(self, book: Book) -> BookRecord | None:
            raise StorageError("disk offline")

        def by_genre(self, genre: str) -> list[Book]:
            raise StorageError("disk offline")

        def top_genres(self, limit: int = 5) -> list[tuple[str, int]]:
            raise StorageError("disk offline")

        def average_pages(self) -> float | None:
            raise StorageError("disk offline")

    app.dependency_overrides[get_repository] = lambda: FailingRepo()
    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "сховище тимчасово недоступне"}
    assert "Traceback" not in resp.text
