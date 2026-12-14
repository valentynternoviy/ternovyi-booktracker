from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from booktracker.api import create_app
from booktracker.api.deps import get_session
from booktracker.domain.models import Book
from booktracker.storage import Base, SqlBookRepository, make_engine, make_session_factory


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    """Порожня база на один тест у тимчасовому каталозі."""
    engine = make_engine(tmp_path / "api_test.db")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    db = factory()
    yield db
    db.close()
    engine.dispose()


@pytest.fixture
def app(session: Session) -> Iterator[FastAPI]:
    """Застосунок, у якому справжню сесію підмінено тестовою."""
    application = create_app()
    application.dependency_overrides[get_session] = lambda: session
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def filled(client: TestClient, session: Session) -> TestClient:
    """Клієнт із попередньо заповненою базою книжок."""
    books = [
        Book(title="dune", author="Frank Herbert", pages=412, genre="Sci-Fi"),
        Book(title="foundation", author="Isaac Asimov", pages=255, genre="Sci-Fi"),
        Book(title="the hobbit", author="J.R.R. Tolkien", pages=310, genre="Fantasy"),
        Book(title="name of the wind", author="Patrick Rothfuss", pages=662, genre="Fantasy"),
        Book(title="unknown pages book", author="Mystery Author", pages=None, genre="Mystery"),
        Book(title="hamlet", author="William Shakespeare", pages=180, genre="Classic"),
    ]
    SqlBookRepository(session).add_many(books)
    session.commit()
    return client
