from pathlib import Path

import pytest

from booktracker.domain.models import Book
from booktracker.errors import StorageError
from booktracker.storage import (
    Base,
    SqlBookRepository,
    make_engine,
    make_session_factory,
    session_scope,
)


def test_failed_transaction_rolls_everything_back(tmp_path: Path) -> None:
    """Помилка в середині транзакції не має лишити половину записів."""
    engine = make_engine(tmp_path / "test.db")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)

    books = [
        Book(title="Book 1", author="Author 1", pages=100, genre="Classic"),
        Book(title="Book 2", author="Author 2", pages=200, genre="Classic"),
    ]

    with (
        pytest.raises(StorageError, match="transaction failed"),
        session_scope(factory) as session,
    ):
        SqlBookRepository(session).add_many(books)
        raise RuntimeError("щось пішло не так уже після запису")

    with session_scope(factory) as session:
        assert SqlBookRepository(session).count() == 0
    engine.dispose()


def test_successful_transaction_commits(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "test.db")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)

    books = [Book(title="Clean Code", author="Robert Martin", pages=464, genre="Tech")]

    with session_scope(factory) as session:
        SqlBookRepository(session).add_many(books)

    with session_scope(factory) as session:
        assert SqlBookRepository(session).count() == 1
    engine.dispose()
