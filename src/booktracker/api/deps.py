from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import StorageError
from ..services.ports import BookRepository
from ..storage import Base, SqlBookRepository, make_engine, make_session_factory


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Налаштування читаються з середовища один раз на процес."""
    return Settings()


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Двигун бази – один на процес: він тримає пул зʼєднань."""
    db_path = get_settings().db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = make_engine(db_path)
    try:
        Base.metadata.create_all(engine)
    except SQLAlchemyError as exc:
        engine.dispose()
        raise StorageError("database initialization failed") from exc
    return engine


def get_session() -> Iterator[Session]:
    """Сесія живе рівно один запит і закривається після відповіді."""
    session = make_session_factory(get_engine())()
    try:
        yield session
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise StorageError("database query failed") from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_repository(
    session: Annotated[Session, Depends(get_session)],
) -> BookRepository:
    """Репозиторій створюється на один запит навколо поточної сесії."""
    return SqlBookRepository(session)


Repo = Annotated[BookRepository, Depends(get_repository)]
