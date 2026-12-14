import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from ..errors import SourceError

DEFAULT_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=10.0, pool=3.0)
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Скільки разів пробувати і скільки чекати між спробами."""

    attempts: int = 4
    backoff_base: float = 0.5
    backoff_max: float = 8.0
    jitter: float = 0.1

    def delay(self, attempt: int) -> float:
        """Експоненційна витримка з невеликим випадковим зсувом."""
        raw: float = min(self.backoff_base * 2.0 ** (attempt - 1), self.backoff_max)
        return raw + random.uniform(0.0, self.jitter * raw)


def retry_after(response: httpx.Response) -> float | None:
    """Повертає затримку із заголовка Retry-After у секундах або None."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))  # форма «кількість секунд»
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(value)  # форма «дата»
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(0.0, (moment - datetime.now(UTC)).total_seconds())


def get_with_retries(
    client: httpx.Client,
    url: str,
    policy: RetryPolicy,
    params: Mapping[str, str | int] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> httpx.Response:
    """Виконує GET-запит із повторними спробами для тимчасових збоїв."""
    last_error: Exception | None = None

    for attempt in range(1, policy.attempts + 1):
        try:
            response = client.get(url, params=params)
        except httpx.TransportError as exc:
            last_error = exc
            if attempt == policy.attempts:
                break
            sleep(policy.delay(attempt))
            continue

        if response.status_code not in RETRYABLE_STATUS:
            if response.is_error:
                raise SourceError(f"{url} -> HTTP {response.status_code}")
            return response

        last_error = None
        if attempt == policy.attempts:
            break
        wait = retry_after(response)
        sleep(wait if wait is not None else policy.delay(attempt))

    raise SourceError(f"{url}: вичерпано {policy.attempts} спроб") from last_error
