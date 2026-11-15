from collections.abc import Iterable, Iterator
from typing import Any, Protocol

from ..domain.models import Book


class Source(Protocol):
    """Будь-що, що віддає сирі записи для конвеєра."""

    name: str

    def read(self) -> Iterator[dict[str, Any]]: ...


class BookRepository(Protocol):
    """Сховище доменних книг."""

    def add_many(self, books: Iterable[Book]) -> int: ...
    def count(self) -> int: ...
    def by_genre(self, genre: str) -> list[Book]: ...
    def top_genres(self, limit: int = 5) -> list[tuple[str, int]]: ...
    def average_pages(self) -> float | None: ...
