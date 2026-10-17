import os
import time
from collections import deque
from datetime import date

import httpx


TWELVE_DATA_URL = "https://api.twelvedata.com"

MAX_CALLS_PER_MINUTE = 7
RATE_WINDOW_SECONDS = 60.0

_request_times: deque[float] = deque()


def _get_api_key() -> str:
    """
    Return the configured Twelve Data API key.

    Returns:
        Twelve Data API key.

    Raises:
        RuntimeError: If no API key is configured.
    """
    api_key = os.getenv("TWELVE_DATA_API_KEY")

    if not api_key:
        raise RuntimeError(
            "TWELVE_DATA_API_KEY environment variable is not set."
        )

    return api_key


def _wait_for_rate_limit() -> None:
    """
    Wait until another Twelve Data API request is allowed.
    """
    now = time.monotonic()

    while _request_times and now - _request_times[0] >= RATE_WINDOW_SECONDS:
        _request_times.popleft()

    if len(_request_times) >= MAX_CALLS_PER_MINUTE:
        wait_time = RATE_WINDOW_SECONDS - (now - _request_times[0])

        if wait_time > 0:
            print(
                f"Rate limit reached, waiting for {wait_time:.1f} s"
            )
            time.sleep(wait_time)

        now = time.monotonic()

        while _request_times and now - _request_times[0] >= RATE_WINDOW_SECONDS:
            _request_times.popleft()

    _request_times.append(time.monotonic())


def _get(
    endpoint: str,
    params: dict,
) -> httpx.Response:
    """
    Perform a rate-limited Twelve Data GET request.

    Args:
        endpoint: Twelve Data API endpoint.
        params: Request query parameters.

    Returns:
        HTTP response.

    Raises:
        httpx.HTTPStatusError: If the request fails.
    """
    for attempt in range(2):
        _wait_for_rate_limit()

        response = httpx.get(
            f"{TWELVE_DATA_URL}/{endpoint}",
            params=params,
            timeout=15.0,
        )

        if response.status_code != 429:
            response.raise_for_status()
            return response

        if attempt == 0:
            print(
                "Twelve Data returned HTTP 429. "
                "Waiting for 60.0 s before retrying."
            )
            time.sleep(60.0)

    response.raise_for_status()
    return response


def get_latest_price(
    symbol: str,
    exchange: str | None = None,
) -> float:
    """
    Retrieve the latest available price for an instrument.

    The exchange argument is currently retained for API compatibility,
    but is intentionally not sent to Twelve Data.

    Args:
        symbol: Trading symbol.
        exchange: Optional exchange identifier.

    Returns:
        Latest available instrument price.

    Raises:
        RuntimeError: If Twelve Data returns an error.
    """
    params = {
        "symbol": symbol,
        "apikey": _get_api_key(),
    }

    response = _get(
        endpoint="price",
        params=params,
    )

    result = response.json()

    if result.get("status") == "error":
        raise RuntimeError(
            f"Twelve Data error for {symbol}: "
            f"{result.get('message', result)}"
        )

    price = result.get("price")

    if price is None:
        raise RuntimeError(
            f"No price returned for {symbol}."
        )

    return float(price)


def get_daily_prices(
    symbol: str,
    start_date: date,
    end_date: date,
    exchange: str | None = None,
) -> list[dict]:
    """
    Retrieve daily historical prices for an instrument.

    The exchange argument is currently retained for API compatibility,
    but is intentionally not sent to Twelve Data.

    Args:
        symbol: Trading symbol.
        start_date: Inclusive start date.
        end_date: Inclusive end date.
        exchange: Optional exchange identifier.

    Returns:
        Daily price rows sorted chronologically.

    Raises:
        RuntimeError: If Twelve Data returns an error.
    """
    params = {
        "symbol": symbol,
        "interval": "1day",
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "apikey": _get_api_key(),
    }

    response = _get(
        endpoint="time_series",
        params=params,
    )

    result = response.json()

    if result.get("status") == "error":
        raise RuntimeError(
            f"Twelve Data error for {symbol}: "
            f"{result.get('message', result)}"
        )

    values = result.get("values", [])

    prices = [
        {
            "date": date.fromisoformat(row["datetime"][:10]),
            "price": float(row["close"]),
        }
        for row in values
    ]

    return sorted(
        prices,
        key=lambda row: row["date"],
    )