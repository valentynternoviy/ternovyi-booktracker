from sqlalchemy.orm import Session

from booktracker.domain.models import Book
from booktracker.storage.repository import SqlBookRepository


def test_empty_repository(session: Session) -> None:
    repo = SqlBookRepository(session)
    assert repo.count() == 0
    assert repo.top_genres() == []
    assert repo.by_genre("Fantasy") == []
    assert repo.average_pages() is None


def test_add_many_writes_books(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="Dune", author="Frank Herbert", pages=412, genre="Sci-Fi"),
        Book(title="1984", author="George Orwell", pages=328, genre="Classic"),
    ]
    written = repo.add_many(books)
    session.commit()

    assert written == 2
    assert repo.count() == 2


def test_idempotent_write_returns_zero(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="Dune", author="Frank Herbert", pages=412, genre="Sci-Fi"),
        Book(title="1984", author="George Orwell", pages=328, genre="Classic"),
    ]
    first_run = repo.add_many(books)
    session.commit()
    assert first_run == 2

    # Повторний запис тих самих даних нічого не змінює
    second_run = repo.add_many(books)
    session.commit()
    assert second_run == 0
    assert repo.count() == 2


def test_duplicates_within_single_batch(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="Dune", author="Frank Herbert", pages=412, genre="Sci-Fi"),
        Book(title="Dune", author="Frank Herbert", pages=412, genre="Sci-Fi"),
    ]
    written = repo.add_many(books)
    session.commit()

    assert written == 1
    assert repo.count() == 1


def test_same_title_different_author(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="Nemesis", author="Isaac Asimov", pages=380, genre="Sci-Fi"),
        Book(title="Nemesis", author="Agatha Christie", pages=240, genre="Mystery"),
    ]
    written = repo.add_many(books)
    session.commit()

    assert written == 2
    assert repo.count() == 2


def test_by_genre(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="Dune", author="Frank Herbert", pages=412, genre="Sci-Fi"),
        Book(title="Foundation", author="Isaac Asimov", pages=255, genre="Sci-Fi"),
        Book(title="The Hobbit", author="J.R.R. Tolkien", pages=310, genre="Fantasy"),
    ]
    repo.add_many(books)
    session.commit()

    sci_fi = repo.by_genre("Sci-Fi")
    assert len(sci_fi) == 2
    titles = {b.title for b in sci_fi}
    assert titles == {"Dune", "Foundation"}


def test_top_genres(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="Book 1", author="A1", pages=100, genre="Fantasy"),
        Book(title="Book 2", author="A2", pages=100, genre="Fantasy"),
        Book(title="Book 3", author="A3", pages=100, genre="Fantasy"),
        Book(title="Book 4", author="A4", pages=100, genre="Sci-Fi"),
        Book(title="Book 5", author="A5", pages=100, genre="Sci-Fi"),
        Book(title="Book 6", author="A6", pages=100, genre="Poetry"),
    ]
    repo.add_many(books)
    session.commit()

    top = repo.top_genres(limit=2)
    assert top == [("Fantasy", 3), ("Sci-Fi", 2)]


def test_average_pages_with_nulls(session: Session) -> None:
    repo = SqlBookRepository(session)
    books = [
        Book(title="B1", author="A1", pages=200, genre="Fantasy"),
        Book(title="B2", author="A2", pages=400, genre="Fantasy"),
        Book(title="B3", author="A3", pages=None, genre="Fantasy"),
    ]
    repo.add_many(books)
    session.commit()

    avg = repo.average_pages()
    assert avg == 300.0


def test_flush_empty_batch(session: Session) -> None:
    repo = SqlBookRepository(session)
    assert repo._flush([]) == 0


def test_batch_size_chunking(session: Session) -> None:
    repo = SqlBookRepository(session, batch_size=2)
    books = [
        Book(title="B1", author="A1", pages=100, genre="Fantasy"),
        Book(title="B2", author="A2", pages=200, genre="Fantasy"),
        Book(title="B3", author="A3", pages=300, genre="Fantasy"),
    ]
    written = repo.add_many(books)
    session.commit()
    assert written == 3
    assert repo.count() == 3

