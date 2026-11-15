from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from ..domain.models import Book
from .models import BookRow


def _to_row(book: Book) -> dict[str, Any]:
    return {
        "title": book.title,
        "author": book.author,
        "pages": book.pages,
        "genre": book.genre,
    }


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
