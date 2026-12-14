from collections.abc import Iterable, Iterator
from typing import Any, Protocol

from ..domain.models import Book
from .read_models import BookRecord


class Source(Protocol):
    """Будь-що, що віддає сирі записи для конвеєра."""

    name: str

    def read(self) -> Iterator[dict[str, Any]]: ...


class BookSink(Protocol):
    """Будь-що, куди можна скласти книги. Більшого конвеєру не треба."""

    def add_many(self, books: Iterable[Book]) -> int: ...


class BookRepository(BookSink, Protocol):
    """Повне сховище: запис плюс усі запити, потрібні API."""

    def count(self) -> int: ...
    def get(self, book_id: int) -> BookRecord | None: ...
    def search(
        self,
        genre: str | None = None,
        min_pages: int | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[BookRecord]: ...
    def count_matching(
        self,
        genre: str | None = None,
        min_pages: int | None = None,
    ) -> int: ...
    def add_one(self, book: Book) -> BookRecord | None: ...
    def by_genre(self, genre: str) -> list[Book]: ...
    def top_genres(self, limit: int = 5) -> list[tuple[str, int]]: ...
    def average_pages(self) -> float | None: ...
