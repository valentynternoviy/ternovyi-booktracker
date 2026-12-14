import asyncio
from collections.abc import Awaitable, Callable, Mapping

import httpx

from ..errors import SourceError
from .http_client import RETRYABLE_STATUS, RetryPolicy, retry_after

Sleeper = Callable[[float], Awaitable[None]]


async def aget_with_retries(
    client: httpx.AsyncClient,
    url: str,
    policy: RetryPolicy,
    params: Mapping[str, str | int] | None = None,
    sleep: Sleeper = asyncio.sleep,
) -> httpx.Response:
    """Асинхронно виконує GET-запит із повторними спробами для тимчасових збоїв."""
    last_error: Exception | None = None

    for attempt in range(1, policy.attempts + 1):
        try:
            response = await client.get(url, params=params)
        except httpx.TransportError as exc:
            last_error = exc
            if attempt == policy.attempts:
                break
            await sleep(policy.delay(attempt))
            continue

        if response.status_code not in RETRYABLE_STATUS:
            if response.is_error:
                raise SourceError(f"{url} -> HTTP {response.status_code}")
            return response

        last_error = None
        if attempt == policy.attempts:
            break
        wait = retry_after(response)
        await sleep(wait if wait is not None else policy.delay(attempt))

    raise SourceError(f"{url}: вичерпано {policy.attempts} спроб") from last_error
