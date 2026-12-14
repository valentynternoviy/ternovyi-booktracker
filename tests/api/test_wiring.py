from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from booktracker.api import create_app
from booktracker.api.deps import get_engine, get_settings


def _clear_caches() -> None:
    if get_engine.cache_info().currsize > 0:
        get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


@pytest.fixture
def real_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Справжній застосунок без підмін залежностей, на тимчасовому файлі БД."""
    _clear_caches()
    monkeypatch.setenv("DB_PATH", str(tmp_path / "real_api.db"))
    app = create_app()
    with TestClient(app) as client:
        yield client
    _clear_caches()


def test_data_survives_between_requests(real_client: TestClient) -> None:
    """Різні запити — різні сесії, але та сама база."""
    created = real_client.post(
        "/books",
        json={"title": "Design Patterns", "author": "GoF", "pages": 395, "genre": "Tech"},
    )
    assert created.status_code == 201
    book_id = created.json()["id"]

    fetched = real_client.get(f"/books/{book_id}")
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "design patterns"
    assert real_client.get("/health").json()["books"] == 1


def test_real_app_duplicate_returns_409(real_client: TestClient) -> None:
    payload = {"title": "Dune", "author": "Frank Herbert", "pages": 412, "genre": "Sci-Fi"}
    assert real_client.post("/books", json=payload).status_code == 201
    dup = real_client.post("/books", json=payload)
    assert dup.status_code == 409


def test_real_app_corrupt_table_returns_503(real_client: TestClient) -> None:
    assert real_client.get("/health").status_code == 200
    # Руйнуємо таблицю books у тестовій базі, щоб викликати SQLAlchemyError усередині запиту
    with get_engine().begin() as conn:
        conn.execute(text("DROP TABLE books"))

    resp = real_client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "сховище тимчасово недоступне"}


def test_real_app_engine_init_failure_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_caches()
    bad_dir = tmp_path / "not_a_file"
    bad_dir.mkdir()
    monkeypatch.setenv("DB_PATH", str(bad_dir))
    app = create_app()
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "сховище тимчасово недоступне"}
    _clear_caches()
