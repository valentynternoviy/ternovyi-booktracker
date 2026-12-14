from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BookRecord:
    """Книга разом з її ідентифікатором у сховищі."""

    id: int
    title: str
    author: str
    pages: int | None
    genre: str
