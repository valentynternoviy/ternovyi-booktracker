import argparse
import logging
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from .config import Settings, mask
from .errors import BookTrackerError, SourceError
from .logging_setup import setup
from .services.pipeline import Pipeline, PipelineStats
from .services.ports import Source
from .sources.api import ApiSource, make_client
from .sources.async_api import AsyncApiSource, make_async_client
from .sources.csv_file import CsvSource
from .sources.jsonl import JsonlSource, JsonSource
from .storage import (
    Base,
    SqlBookRepository,
    make_engine,
    make_session_factory,
    session_scope,
)

logger = logging.getLogger(__name__)

FACTORIES: dict[str, Callable[[Path], Source]] = {
    ".jsonl": JsonlSource,
    ".json": JsonSource,
    ".csv": CsvSource,
}


def build_source(path: Path) -> Source:
    try:
        factory = FACTORIES[path.suffix]
    except KeyError:
        raise SourceError(f"unsupported file type: {path.suffix}") from None
    return factory(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="booktracker")
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--api-url", default="", help="адреса зовнішнього API")
    parser.add_argument(
        "--async-api",
        action="store_true",
        help="читати API паралельно через asyncio",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=10,
        help="максимум одночасних запитів для --async-api (усталено 10)",
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="перекриває значення з .env і змінних середовища",
    )
    parser.add_argument("--db", type=Path, help="шлях до файлу бази даних SQLite")
    parser.add_argument("--stats", action="store_true", help="показати повну статистику")
    return parser


def run_with_storage(sources: list[Source], db_path: Path) -> PipelineStats:
    """Створює схему, якщо її немає, і пише потік книг у базу."""
    engine = make_engine(db_path)
    try:
        Base.metadata.create_all(engine)
        factory = make_session_factory(engine)
        with session_scope(factory) as session:
            return Pipeline(sources).run_into(SqlBookRepository(session))
    finally:
        engine.dispose()


def _build_api_source(
    args: argparse.Namespace,
    base_url: str,
    token: str,
    stack: ExitStack,
) -> Source:
    """Композиційний корінь обирає синхронний або асинхронний клієнт."""
    if args.concurrency < 1:
        raise SourceError("--concurrency має бути >= 1")
    if args.async_api:
        client = make_async_client(base_url, token, concurrency=args.concurrency)
        return AsyncApiSource(client, concurrency=args.concurrency, owns_client=True)
    sync_client = stack.enter_context(make_client(base_url, token))
    return ApiSource(sync_client)


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = Settings()
    setup(args.log_level or settings.log_level)

    try:
        with ExitStack() as stack:
            sources: list[Source] = [build_source(path) for path in args.paths]
            base_url = args.api_url or settings.api_base_url
            if base_url:
                logger.info("джерело API: %s (токен %s)", base_url, mask(settings.api_token))
                sources.append(_build_api_source(args, base_url, settings.api_token, stack))
            if not sources:
                raise SourceError("не вказано жодного джерела: файл або --api-url")

            if args.db is not None:
                stats = run_with_storage(sources, args.db)
            else:
                stats = Pipeline(sources).run()
    except BookTrackerError as exc:
        logger.error("%s", exc)
        raise SystemExit(1) from exc

    print(f"Прочитано записів: {stats.read}")
    print(f"Відхилено: {stats.invalid}")
    print(f"Дублікатів: {stats.duplicates}")
    print(f"Залишилось: {stats.kept}")
    if args.db is not None:
        print(f"Записано в базу: {stats.stored}")
    if stats.pages_min is not None:
        print(f"Сторінки: min={stats.pages_min} max={stats.pages_max} avg={stats.pages_avg:.0f}")
    for genre, count in stats.by_genre.most_common():
        print(f"  {genre}: {count}")
    for name, count in stats.by_source.items():
        print(f"  з {name}: {count}")


if __name__ == "__main__":
    main()
