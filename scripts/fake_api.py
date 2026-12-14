"""Підставний API для заняття № 10.

Розробляти інтеграцію, «стукаючи» в чужий сервіс, незручно й нечемно:
ви не керуєте його відповідями й швидко впираєтесь в обмеження частоти.
Цей сервер уміє відтворювати потрібні ситуації на вимогу.

Маршрути:
    /books?page=1&per_page=100       нормальна посторінкова видача, 250 записів
    /vacancies?page=1&per_page=100   сумісний псевдонім для /books
    /flaky                           500, 500, далі 200
    /throttled                       429 з заголовком Retry-After: 1, далі 200
    /missing                         завжди 404
    /slow                            відповідає через 5 секунд
    /broken                          200 з тілом, яке не є JSON
    /stats                           скільки запитів і зʼєднань отримав сервер
    /reset                           обнулити лічильники, не перезапускаючи сервер

Запуск:
    python scripts/fake_api.py --port 8099

Жодних залежностей: усе зі стандартної бібліотеки. Сервер запускають в
окремому вікні термінала й лишають працювати на весь час заняття.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8099
DEFAULT_COUNT = 250
DEFAULT_SLOW = 5.0
DEFAULT_LATENCY = 0.0
DEFAULT_PER_PAGE = 100
MAX_PER_PAGE = 1000

# Маршрути, які обслуговують саму демонстрацію, а не імітують API.
# До лічильників вони не потрапляють, інакше /stats рахував би сам себе.
SERVICE_PATHS = frozenset({"/stats", "/reset"})

# ─────────────────────────────────────────────────────────── дані


def _titles() -> list[str]:
    """Тридцять назв книжок: три серії × десять тем."""
    topics = [
        "clean architecture", "python internals", "distributed systems", "database design",
        "domain modeling", "algorithms", "network protocols", "type systems",
        "testing craft", "functional patterns",
    ]
    editions = ["foundations", "practical", "advanced"]
    return [f"{edition} {topic}" for topic in topics for edition in editions]


AUTHORS = [
    "Martin Kleppmann", "Eric Evans", "Robert Martin", "Luciano Ramalho", "David Beazley",
    "Kent Beck", "Harry Percival", "Bob Gregory", "Michael Nygard", "Sam Newman",
    "Sandy Metz", "Gregor Hohpe",
]

# Розподіл за жанрами задано явно, а не випадково: числа збігаються в кожного.
GENRE_PLAN: list[tuple[str, int]] = [
    ("Fantasy", 57),
    ("Sci-Fi", 53),
    ("Poetry", 47),
    ("Mystery", 38),
    ("Classic", 30),
    ("History", 15),
    ("Biography", 10),
]


def build_books(count: int = DEFAULT_COUNT) -> list[dict[str, Any]]:
    """Готує набір книжок.

    Набір детермінований: той самий `count` завжди дає ті самі записи.
    Пара «назва + автор» унікальна, тому конвеєр не знайде жодного
    дубліката, а всі поля валідні — жодного відхиленого запису.

    Поле жанру зветься `category`, а не `genre`: модель межі `BookIn`
    із заняття № 5 має саме такий псевдонім (`alias="category"`), і це
    нагода показати, для чого він потрібен.
    """
    titles = _titles()
    genres = _plan_genres(count)
    items: list[dict[str, Any]] = []

    for index in range(count):
        base_title = titles[index % len(titles)]
        edition_num = index // (len(titles) * len(AUTHORS))
        title = base_title if edition_num == 0 else f"{base_title} #{edition_num + 1}"
        author = AUTHORS[(index // len(titles)) % len(AUTHORS)]
        items.append({
            "id": index + 1,
            "title": title,
            "author": author,
            # кожен сьомий запис — без зазначеної кількості сторінок
            "pages": None if index % 7 == 6 else 120 + (index * 37) % 880,
            "category": genres[index],
            "url": f"https://example.test/books/{index + 1}",
        })

    _check_unique(items)
    return items


def _plan_genres(count: int) -> list[str]:
    """Розкладає жанри за планом і перемішує їх без модуля random."""
    planned: list[str] = []
    for genre, share in GENRE_PLAN:
        planned.extend([genre] * share)

    if count <= len(planned):
        planned = planned[:count]
    else:
        names = [genre for genre, _ in GENRE_PLAN]
        while len(planned) < count:
            planned.append(names[len(planned) % len(names)])

    step = 7  # взаємно просте з довжиною
    spread: list[str] = [""] * len(planned)
    position = 0
    for genre in planned:
        while spread[position]:
            position = (position + 1) % len(spread)
        spread[position] = genre
        position = (position + step) % len(spread)
    return spread


def _check_unique(items: list[dict[str, Any]]) -> None:
    """Пара «назва + автор» має бути унікальною."""
    keys = {(item["title"], item["author"]) for item in items}
    if len(keys) != len(items):
        raise RuntimeError(
            f"набір містить дублікати: {len(items)} записів, "
            f"{len(keys)} унікальних пар «назва + автор»"
        )


# ─────────────────────────────────────────────────────── лічильники


class Counters:
    """Лічильники запитів і зʼєднань. Один екземпляр на сервер."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests = 0
        self.connections = 0
        self.routes: dict[str, int] = {}

    def count_connection(self) -> None:
        with self._lock:
            self.connections += 1

    def count_request(self, path: str) -> int:
        """Рахує звернення й повертає його порядковий номер для цього шляху."""
        with self._lock:
            self.requests += 1
            number = self.routes.get(path, 0) + 1
            self.routes[path] = number
            return number

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "routes": dict(self.routes),
                "requests": self.requests,
                "connections": self.connections,
            }

    def reset(self) -> None:
        with self._lock:
            self.requests = 0
            self.connections = 0
            self.routes.clear()


# ─────────────────────────────────────────────────────── обробник


class FakeApiHandler(BaseHTTPRequestHandler):
    """Обробник запитів. Один екземпляр на зʼєднання, не на запит."""

    protocol_version = "HTTP/1.1"
    server_version = "FakeBookTrackerAPI/1.0"
    sys_version = ""
    disable_nagle_algorithm = True

    books: ClassVar[list[dict[str, Any]]] = []
    counters: ClassVar[Counters] = Counters()
    slow_seconds: ClassVar[float] = DEFAULT_SLOW
    latency_seconds: ClassVar[float] = DEFAULT_LATENCY
    quiet: ClassVar[bool] = False

    counted: bool = False

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Один рядок на запит: час, код відповіді, маршрут."""
        if self.quiet:
            return
        sys.stderr.write(f"{time.strftime('%H:%M:%S')}  {code}  {self.requestline}\n")
        sys.stderr.flush()

    def log_error(self, format: str, *args: Any) -> None:
        """Помилки розбору запиту виводяться тим самим рядком."""
        if not self.quiet:
            sys.stderr.write(f"{time.strftime('%H:%M:%S')}  {format % args}\n")
            sys.stderr.flush()

    def setup(self) -> None:
        super().setup()
        self.counted = False

    def handle_one_request(self) -> None:
        """Обгортка, яка не дає обриву клієнта засипати екран трасуванням."""
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError, TimeoutError):
            self.close_connection = True

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path in SERVICE_PATHS:
            self._service(path)
            return

        if not self.counted:
            self.counted = True
            self.counters.count_connection()
        number = self.counters.count_request(path)
        query = parse_qs(parsed.query)

        if path in ("/books", "/vacancies"):
            self._books(query)
        elif path == "/flaky":
            self._flaky(number)
        elif path == "/throttled":
            self._throttled(number)
        elif path == "/missing":
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        elif path == "/slow":
            self._slow()
        elif path == "/broken":
            self._broken()
        elif path == "/":
            self._json(HTTPStatus.OK, {"routes": sorted(self._known())})
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": f"unknown route: {path}"})

    def _known(self) -> list[str]:
        return [
            "/books",
            "/vacancies",
            "/flaky",
            "/throttled",
            "/missing",
            "/slow",
            "/broken",
            "/stats",
            "/reset",
        ]

    def _service(self, path: str) -> None:
        if path == "/stats":
            self._json(HTTPStatus.OK, self.counters.snapshot())
        else:
            self.counters.reset()
            self._json(HTTPStatus.OK, {"reset": True})

    def _books(self, query: dict[str, list[str]]) -> None:
        if self.latency_seconds > 0:
            time.sleep(self.latency_seconds)
        page = _positive(query, "page", default=1)
        per_page = _positive(query, "per_page", default=DEFAULT_PER_PAGE)
        if page is None or per_page is None:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {"error": "page і per_page мають бути цілими > 0"},
            )
            return
        per_page = min(per_page, MAX_PER_PAGE)

        start = (page - 1) * per_page
        items = self.books[start : start + per_page]
        self._json(
            HTTPStatus.OK,
            {
                "items": items,
                "page": page,
                "per_page": per_page,
                "total": len(self.books),
            },
        )

    def _flaky(self, number: int) -> None:
        """500, 500, далі 200 — і так по колу."""
        if number % 3 in (1, 2):
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "тимчасовий збій", "attempt": number},
            )
        else:
            self._json(
                HTTPStatus.OK,
                {"items": self.books[:3], "attempt": number},
            )

    def _throttled(self, number: int) -> None:
        """429 з Retry-After: 1, далі 200 — теж по колу."""
        if number % 2 == 1:
            self._json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "забагато запитів", "attempt": number},
                extra={"Retry-After": "1"},
            )
        else:
            self._json(
                HTTPStatus.OK,
                {"items": self.books[:3], "attempt": number},
            )

    def _slow(self) -> None:
        """Відповідає із затримкою — щоб спрацював таймаут клієнта."""
        time.sleep(self.slow_seconds)
        self._json(HTTPStatus.OK, {"items": [], "slept": self.slow_seconds})

    def _broken(self) -> None:
        """200, але тіло не є JSON."""
        body = b"{'items': [ this is not JSON at all "
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(
        self,
        status: HTTPStatus,
        payload: dict[str, Any],
        extra: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def _positive(query: dict[str, list[str]], name: str, default: int) -> int | None:
    """Ціле число з рядка запиту; None означає некоректне значення."""
    values = query.get(name)
    if not values:
        return default
    try:
        number = int(values[0])
    except ValueError:
        return None
    return number if number > 0 else None


class LargeQueueHTTPServer(ThreadingHTTPServer):
    """Сервер зі збільшеною чергою очікування зʼєднань для дослідів із паралельністю."""

    request_queue_size = 128


def make_server(
    host: str,
    port: int,
    count: int,
    slow: float,
    quiet: bool,
    latency: float = DEFAULT_LATENCY,
) -> ThreadingHTTPServer:
    """Збирає сервер. Винесено окремо, щоб його можна було запустити з тесту."""
    books = build_books(count)
    counters = Counters()

    class Handler(FakeApiHandler):
        pass

    Handler.books = books
    Handler.counters = counters
    Handler.slow_seconds = slow
    Handler.latency_seconds = latency
    Handler.quiet = quiet

    server = LargeQueueHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Підставний API для занять № 10 та № 12")
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"адреса (усталено {DEFAULT_HOST})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"порт (усталено {DEFAULT_PORT}); 0 — обере система",
    )
    parser.add_argument(
        "--total",
        "--count",
        dest="count",
        type=int,
        default=DEFAULT_COUNT,
        help=f"скільки книжок у наборі (усталено {DEFAULT_COUNT})",
    )
    parser.add_argument(
        "--slow",
        type=float,
        default=DEFAULT_SLOW,
        help=f"затримка маршруту /slow у секундах (усталено {DEFAULT_SLOW:g})",
    )
    parser.add_argument(
        "--latency",
        type=float,
        default=DEFAULT_LATENCY,
        help=f"затримка відповіді /books у секундах (усталено {DEFAULT_LATENCY:g})",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="не друкувати кожен запит",
    )
    args = parser.parse_args(argv)

    if args.count < 1:
        parser.error("--total має бути додатним")

    try:
        server = make_server(
            args.host, args.port, args.count, args.slow, args.quiet, args.latency
        )
    except OSError as exc:
        print(f"не вдалося зайняти {args.host}:{args.port} — {exc}", file=sys.stderr)
        print(
            "порт уже зайнятий попереднім запуском; зупиніть його "
            "або візьміть інший номер ключем --port",
            file=sys.stderr,
        )
        return 1

    bound = server.socket.getsockname()
    host, port = str(bound[0]), int(bound[1])
    print(f"Підставний API слухає http://{host}:{port}")
    print(f"Книжок у наборі: {args.count}")
    if args.latency > 0:
        print(f"Затримка відповіді: {round(args.latency * 1000)} мс")
    sys.stdout.flush()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nсервер зупинено")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
