from datetime import date, timedelta

import pandas as pd
import yfinance as yf


OPENFIGI_TO_YAHOO_SUFFIX = {
    "GY": ".DE",  # Xetra
    "GT": ".DE",  # Xetra ETF
    "GF": ".F",   # Frankfurt
    "GD": ".DU",  # Düsseldorf
    "GZ": ".MU",  # gettex / Munich fallback
    "GR": ".DE",  # German composite fallback
}


def build_yahoo_symbol(
    ticker: str,
    exchange: str | None,
) -> str:
    """
    Build a Yahoo Finance symbol from an OpenFIGI ticker and exchange.

    Args:
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.

    Returns:
        Yahoo Finance symbol.
    """
    if exchange is None:
        return ticker

    suffix = OPENFIGI_TO_YAHOO_SUFFIX.get(exchange, "")

    return f"{ticker}{suffix}"


def get_latest_price(
    ticker: str,
    exchange: str | None = None,
) -> float:
    """
    Retrieve the latest available closing price.

    Args:
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.

    Returns:
        Latest available closing price.

    Raises:
        RuntimeError: If no price can be retrieved.
    """
    yahoo_symbol = build_yahoo_symbol(
        ticker=ticker,
        exchange=exchange,
    )

    history = yf.Ticker(yahoo_symbol).history(
        period="5d",
        interval="1d",
        auto_adjust=False,
    )

    if history.empty:
        raise RuntimeError(
            f"No Yahoo Finance price data found for {yahoo_symbol}."
        )

    close = history["Close"].dropna()

    if close.empty:
        raise RuntimeError(
            f"No closing price found for {yahoo_symbol}."
        )

    return float(close.iloc[-1])


def get_daily_prices(
    ticker: str,
    start_date: date,
    end_date: date,
    exchange: str | None = None,
) -> pd.DataFrame:
    """
    Retrieve historical daily closing prices.

    Args:
        ticker: OpenFIGI ticker.
        start_date: Inclusive start date.
        end_date: Inclusive end date.
        exchange: OpenFIGI exchange code.

    Returns:
        DataFrame containing date and closing price.

    Raises:
        RuntimeError: If no historical data can be retrieved.
    """
    yahoo_symbol = build_yahoo_symbol(
        ticker=ticker,
        exchange=exchange,
    )

    history = yf.download(
        yahoo_symbol,
        start=start_date.isoformat(),
        end=(end_date + timedelta(days=1)).isoformat(),
        interval="1d",
        auto_adjust=False,
        progress=False,
    )

    if history.empty:
        raise RuntimeError(
            f"No Yahoo Finance history found for {yahoo_symbol}."
        )

    result = history.reset_index()[["Date", "Close"]].copy()

    result.columns = [
        "date",
        "price",
    ]

    result["date"] = pd.to_datetime(
        result["date"]
    ).dt.date

    result["price"] = pd.to_numeric(
        result["price"],
        errors="coerce",
    )

    result = result.dropna(
        subset=["price"]
    ).reset_index(drop=True)

    if result.empty:
        raise RuntimeError(
            f"No valid closing prices found for {yahoo_symbol}."
        )

    return result


def get_price_on_or_after(
    ticker: str,
    target_date: date,
    exchange: str | None = None,
) -> dict:
    """
    Return the first available closing price on or after a target date.

    If the target date predates Yahoo Finance history for the instrument,
    the earliest available closing price is returned.

    If the target date is later than the available history, the latest
    available closing price is returned.

    Args:
        ticker: OpenFIGI ticker.
        target_date: Requested valuation date.
        exchange: OpenFIGI exchange code.

    Returns:
        Dictionary containing the actual price date and closing price.

    Raises:
        RuntimeError: If no historical price data can be retrieved.
    """
    yahoo_symbol = build_yahoo_symbol(
        ticker=ticker,
        exchange=exchange,
    )

    history = yf.Ticker(yahoo_symbol).history(
        period="max",
        interval="1d",
        auto_adjust=False,
    )

    if history.empty:
        raise RuntimeError(
            f"No Yahoo Finance history found for {yahoo_symbol}."
        )

    history = history[["Close"]].dropna()

    if history.empty:
        raise RuntimeError(
            f"No closing prices found for {yahoo_symbol}."
        )

    history_dates = pd.Series(
        history.index.date,
        index=history.index,
    )

    matching = history[
        history_dates >= target_date
    ]

    if matching.empty:
        selected = history.iloc[-1]
        actual_date = history.index[-1].date()
    else:
        selected = matching.iloc[0]
        actual_date = matching.index[0].date()

    return {
        "date": actual_date,
        "price": float(selected["Close"]),
    }