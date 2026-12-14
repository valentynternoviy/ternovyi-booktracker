from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..domain.models import Book
from ..domain.text import normalize_title
from ..services.read_models import BookRecord


class BookOut(BaseModel):
    """Книга у відповіді API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    author: str
    pages: int | None = None
    genre: str

    @classmethod
    def of(cls, record: BookRecord) -> "BookOut":
        return cls.model_validate(record)


class BookCreate(BaseModel):
    """Дані для створення нової книги через POST /books."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    author: str = Field(min_length=1, max_length=200)
    pages: int | None = Field(default=None, gt=0)
    genre: str = Field(default="", max_length=100)

    @field_validator("title")
    @classmethod
    def normalize(cls, value: str) -> str:
        # те саме правило нормалізації, що й у домені та конвеєрі
        return normalize_title(value)

    @field_validator("author")
    @classmethod
    def strip_author(cls, value: str) -> str:
        return " ".join(value.split())

    def to_domain(self) -> Book:
        return Book(
            title=self.title,
            author=self.author,
            pages=self.pages,
            genre=self.genre,
        )


class Page(BaseModel):
    """Сторінка результатів разом із загальною кількістю."""

    items: list[BookOut]
    total: int
    limit: int
    offset: int


class HealthOut(BaseModel):
    """Стан здоровʼя сервісу."""

    status: str
    books: int


class GenreCount(BaseModel):
    """Статистика кількості книг за жанром."""

    genre: str
    count: int
