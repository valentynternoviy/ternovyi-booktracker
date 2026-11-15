from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from booktracker.storage import Base, make_engine, make_session_factory


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    """Порожня база на один тест – у тимчасовому каталозі, не в проєкті."""
    engine = make_engine(tmp_path / "test.db")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    db = factory()
    yield db
    db.close()
    engine.dispose()
