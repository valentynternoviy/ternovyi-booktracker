from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from .deps import Repo
from .schemas import BookCreate, BookOut, GenreCount, HealthOut, Page

router = APIRouter()


@router.get("/health", response_model=HealthOut, tags=["system"])
def health(repo: Repo) -> HealthOut:
    """Стан сервісу та кількість збережених книг."""
    return HealthOut(status="ok", books=repo.count())


@router.get("/books/stats/genres", response_model=list[GenreCount], tags=["books"])
def genre_stats(
    repo: Repo,
    limit: Annotated[int, Query(ge=1, le=50, description="максимум жанрів у відповіді")] = 5,
) -> list[GenreCount]:
    """Топ жанрів за кількістю книг."""
    return [GenreCount(genre=genre, count=count) for genre, count in repo.top_genres(limit)]


@router.get("/books", response_model=Page, tags=["books"])
def list_books(
    repo: Repo,
    genre: Annotated[str | None, Query(description="точна назва жанру")] = None,
    min_pages: Annotated[int | None, Query(ge=1, description="мінімальна кількість сторінок")] = None,
    limit: Annotated[int, Query(ge=1, le=100, description="розмір сторінки")] = 20,
    offset: Annotated[int, Query(ge=0, description="зсув від початку вибірки")] = 0,
) -> Page:
    """Посторінковий перелік книг із фільтрацією."""
    items = repo.search(genre=genre, min_pages=min_pages, limit=limit, offset=offset)
    total = repo.count_matching(genre=genre, min_pages=min_pages)
    return Page(
        items=[BookOut.of(record) for record in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/books/{book_id}", response_model=BookOut, tags=["books"])
def get_book(book_id: int, repo: Repo) -> BookOut:
    """Одна книга за ідентифікатором."""
    record = repo.get(book_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"книги {book_id} не існує",
        )
    return BookOut.of(record)


@router.post(
    "/books",
    response_model=BookOut,
    status_code=status.HTTP_201_CREATED,
    tags=["books"],
)
def create_book(payload: BookCreate, repo: Repo) -> BookOut:
    """Додавання нової книги до сховища."""
    book = payload.to_domain()
    record = repo.add_one(book)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"книга «{book.title}» автора {book.author} вже існує",
        )
    return BookOut.of(record)
