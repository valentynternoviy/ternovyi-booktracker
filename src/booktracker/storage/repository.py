from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from ..domain.models import Book
from ..services.read_models import BookRecord
from .models import BookRow


def _to_row(book: Book) -> dict[str, Any]:
    return {
        "title": book.title,
        "author": book.author,
        "pages": book.pages,
        "genre": book.genre,
    }


def _to_record(row: BookRow) -> BookRecord:
    return BookRecord(
        id=row.id,
        title=row.title,
        author=row.author,
        pages=row.pages,
        genre=row.genre,
    )


def _filters(genre: str | None, min_pages: int | None) -> list[ColumnElement[bool]]:
    """Умови відбору, спільні для вибірки й підрахунку."""
    conditions: list[ColumnElement[bool]] = []
    if genre is not None:
        conditions.append(BookRow.genre == genre)
    if min_pages is not None:
        conditions.append(BookRow.pages >= min_pages)
    return conditions


class SqlBookRepository:
    def __init__(self, session: Session, batch_size: int = 1_000) -> None:
        self._session = session
        self._batch_size = batch_size

    def _flush(self, batch: list[dict[str, Any]]) -> int:
        if not batch:
            return 0
        statement = sqlite_insert(BookRow).values(batch)
        statement = statement.on_conflict_do_nothing(
            index_elements=["title", "author"]
        )
        result = self._session.execute(statement)
        rowcount = result.rowcount if isinstance(result, CursorResult) else 0
        return int(rowcount)

    def add_many(self, books: Iterable[Book]) -> int:
        """Записує пачками; повторний запуск не створює дублікатів."""
        written = 0
        batch: list[dict[str, Any]] = []
        for book in books:
            batch.append(_to_row(book))
            if len(batch) >= self._batch_size:
                written += self._flush(batch)
                batch = []
        if batch:
            written += self._flush(batch)
        return written

    def add_one(self, book: Book) -> BookRecord | None:
        """Додає одну книгу; повертає None, якщо дублікат (title, author) уже є."""
        statement = (
            sqlite_insert(BookRow)
            .values(_to_row(book))
            .on_conflict_do_nothing(index_elements=["title", "author"])
            .returning(BookRow)
        )
        row = self._session.scalars(statement).first()
        self._session.flush()
        return _to_record(row) if row is not None else None

    def get(self, book_id: int) -> BookRecord | None:
        row = self._session.get(BookRow, book_id)
        return _to_record(row) if row is not None else None

    def search(
        self,
        genre: str | None = None,
        min_pages: int | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[BookRecord]:
        statement = select(BookRow)
        for condition in _filters(genre, min_pages):
            statement = statement.where(condition)
        rows = self._session.scalars(
            statement.order_by(BookRow.id).limit(limit).offset(offset)
        ).all()
        return [_to_record(row) for row in rows]

    def count_matching(
        self,
        genre: str | None = None,
        min_pages: int | None = None,
    ) -> int:
        statement = select(func.count()).select_from(BookRow)
        for condition in _filters(genre, min_pages):
            statement = statement.where(condition)
        result = self._session.scalar(statement)
        return int(result or 0)

    def count(self) -> int:
        result = self._session.scalar(select(func.count()).select_from(BookRow))
        return int(result or 0)

    def top_genres(self, limit: int = 5) -> list[tuple[str, int]]:
        rows = self._session.execute(
            select(BookRow.genre, func.count().label("n"))
            .group_by(BookRow.genre)
            .order_by(func.count().desc())
            .limit(limit)
        ).all()
        return [(genre, int(n)) for genre, n in rows]

    def by_genre(self, genre: str) -> list[Book]:
        rows = self._session.scalars(
            select(BookRow).where(BookRow.genre == genre)
        ).all()
        return [
            Book(
                title=row.title,
                author=row.author,
                pages=row.pages,
                genre=row.genre,
            )
            for row in rows
        ]

    def average_pages(self) -> float | None:
        result = self._session.scalar(select(func.avg(BookRow.pages)))
        return float(result) if result is not None else None
