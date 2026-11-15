from itertools import islice
from typing import Any

from booktracker.services.pipeline import Pipeline, PipelineStats, parse_all
from tests.conftest import FakeSource

ROW = {"title": "Dev Book", "author": "Acme", "pages": "1500", "genre": "Sci-Fi"}


def test_invalid_row_is_skipped_not_raised() -> None:
    stats = Pipeline([FakeSource([ROW, {"title": "", "author": "B"}])]).run()
    assert stats.invalid == 1 and stats.kept == 1


def test_duplicates_across_sources() -> None:
    stats = Pipeline([FakeSource([ROW], "a"), FakeSource([ROW], "b")]).run()
    assert stats.duplicates == 1
    assert stats.by_source == {"a": 1}


def test_unknown_pages_is_not_an_error() -> None:
    row = dict(ROW, pages="за домовленістю")
    stats = Pipeline([FakeSource([row])]).run()
    assert stats.kept == 1 and stats.invalid == 0


def test_empty_source() -> None:
    stats = Pipeline([FakeSource([])]).run()
    assert stats.read == 0 and stats.kept == 0 and stats.invalid == 0


def test_multiple_genres_counted() -> None:
    rows = [
        {"title": "Book 1", "author": "A", "pages": "100", "genre": "Fantasy"},
        {"title": "Book 2", "author": "B", "pages": "200", "genre": "Fantasy"},
        {"title": "Book 3", "author": "C", "pages": "300", "genre": "Sci-Fi"},
    ]
    stats = Pipeline([FakeSource(rows)]).run()
    assert stats.kept == 3
    assert stats.by_genre == {"Fantasy": 2, "Sci-Fi": 1}
    assert stats.pages_min == 100
    assert stats.pages_max == 300
    assert stats.pages_avg == 200.0


def test_negative_pages_is_invalid() -> None:
    row = dict(ROW, pages="-50")
    stats = Pipeline([FakeSource([row])]).run()
    assert stats.invalid == 1 and stats.kept == 0


def test_pipeline_stats_empty_pages_avg() -> None:
    stats = PipelineStats()
    assert stats.pages_avg is None


def test_parse_all_is_lazy(row: dict[str, Any]) -> None:
    consumed = 0

    def endless() -> Any:
        nonlocal consumed
        while True:
            consumed += 1
            yield row

    stats = PipelineStats()
    taken = list(islice(parse_all(endless(), stats), 3))
    assert len(taken) == 3
    assert consumed == 3


class FakeRepository:
    def __init__(self) -> None:
        self.books: list[Any] = []

    def add_many(self, books: Any) -> int:
        count = 0
        for b in books:
            self.books.append(b)
            count += 1
        return count

    def count(self) -> int:
        return len(self.books)

    def by_genre(self, genre: str) -> list[Any]:
        return [b for b in self.books if b.genre == genre]

    def top_genres(self, limit: int = 5) -> list[tuple[str, int]]:
        return []

    def average_pages(self) -> float | None:
        return None


def test_pipeline_run_into() -> None:
    repo = FakeRepository()
    rows = [
        {"title": "B1", "author": "A1", "pages": "100", "genre": "Fantasy"},
        {"title": "B1", "author": "A1", "pages": "100", "genre": "Fantasy"},
        {"title": "", "author": "A2"},
    ]
    stats = Pipeline([FakeSource(rows)]).run_into(repo)
    assert stats.read == 3
    assert stats.invalid == 1
    assert stats.duplicates == 1
    assert stats.kept == 1
    assert stats.stored == 1
    assert repo.count() == 1

