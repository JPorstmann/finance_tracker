import json
from datetime import datetime, timedelta

import yfinance as yf
from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.market_data.yahoo import build_yahoo_symbol


METADATA_MAX_AGE = timedelta(days=30)


def _normalize_percentage_mapping(
    values: dict | None,
) -> dict[str, float]:
    """
    Normalize a Yahoo percentage mapping.

    Args:
        values: Raw Yahoo percentage mapping.

    Returns:
        Mapping containing numeric values only.
    """
    if not values:
        return {}

    result = {}

    for key, value in values.items():
        if value is None:
            continue

        try:
            result[str(key)] = float(value)
        except (TypeError, ValueError):
            continue

    return result


def _normalize_sector_weightings(
    values: object,
) -> dict[str, float]:
    """
    Normalize Yahoo sector weightings.

    Args:
        values: Raw Yahoo sector weighting data.

    Returns:
        Normalized sector weightings.
    """
    if values is None:
        return {}

    if isinstance(values, dict):
        return _normalize_percentage_mapping(values)

    if isinstance(values, list):
        result = {}

        for item in values:
            if not isinstance(item, dict):
                continue

            for key, value in item.items():
                try:
                    result[str(key)] = float(value)
                except (TypeError, ValueError):
                    continue

        return result

    return {}


def _classify_primary_asset_class(
    category: str | None,
    quote_type: str | None,
    asset_classes: dict[str, float],
    name: str | None,
) -> str:
    """
    Determine a normalized primary asset class.

    Args:
        category: Yahoo fund category.
        quote_type: Yahoo quote type.
        asset_classes: Yahoo underlying asset allocation.
        name: Instrument display name.

    Returns:
        Normalized primary asset class.
    """
    category_text = (category or "").lower()
    name_text = (name or "").lower()
    quote_text = (quote_type or "").lower()

    if any(
        token in name_text
        for token in (
            "gold",
            "commodity",
        )
    ):
        return "commodity"

    if any(
        token in category_text
        for token in (
            "commodity",
            "precious metal",
        )
    ):
        return "commodity"

    equity_weight = (
        asset_classes.get("stockPosition", 0.0)
        + asset_classes.get("preferredPosition", 0.0)
        + asset_classes.get("convertiblePosition", 0.0)
    )

    bond_weight = asset_classes.get("bondPosition", 0.0)
    cash_weight = asset_classes.get("cashPosition", 0.0)

    if equity_weight > 0.5:
        return "equity"

    if bond_weight > 0.5:
        return "bond"

    if cash_weight > 0.5:
        return "cash"

    if any(
        token in category_text
        for token in (
            "bond",
            "fixed income",
            "government",
            "corporate",
            "treasury",
        )
    ):
        return "bond"

    if any(
        token in category_text
        for token in (
            "equity",
            "stock",
            "large blend",
            "large cap",
            "mid cap",
            "small cap",
        )
    ):
        return "equity"

    if any(
        token in category_text
        for token in (
            "real estate",
            "property",
        )
    ):
        return "real_estate"

    if any(
        token in category_text
        for token in (
            "money market",
            "cash",
        )
    ):
        return "money_market"

    if quote_text == "equity":
        return "equity"

    if quote_text == "cryptocurrency":
        return "crypto"

    return "other"


def fetch_yahoo_metadata(
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None = None,
    instrument_name: str | None = None,
) -> dict:
    """
    Retrieve metadata for one instrument from Yahoo Finance.

    Args:
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo symbol override.
        instrument_name: Instrument display name.

    Returns:
        Normalized metadata dictionary.
    """
    yahoo_symbol = build_yahoo_symbol(
        ticker=ticker,
        exchange=exchange,
        price_lookup_key=price_lookup_key,
    )

    yahoo_ticker = yf.Ticker(yahoo_symbol)

    info = {}

    try:
        info = yahoo_ticker.info or {}
    except Exception:
        info = {}

    quote_type = info.get("quoteType")
    category = info.get("category")
    fund_family = info.get("fundFamily")
    long_name = info.get("longName") or info.get("shortName")
    currency = info.get("currency")

    asset_classes = {}
    sector_weightings = {}

    try:
        funds_data = yahoo_ticker.funds_data

        asset_classes = _normalize_percentage_mapping(
            funds_data.asset_classes
        )

        sector_weightings = _normalize_sector_weightings(
            funds_data.sector_weightings
        )

    except Exception:
        pass

    primary_asset_class = _classify_primary_asset_class(
        category=category,
        quote_type=quote_type,
        asset_classes=asset_classes,
        name=instrument_name or long_name,
    )

    available_fields = sum(
        value not in (
            None,
            "",
            {},
        )
        for value in (
            quote_type,
            category,
            fund_family,
            long_name,
            currency,
            asset_classes,
            sector_weightings,
        )
    )

    if available_fields == 0:
        metadata_status = "failed"
    elif asset_classes:
        metadata_status = "complete"
    else:
        metadata_status = "partial"

    return {
        "source": "yahoo",
        "yahoo_symbol": yahoo_symbol,
        "quote_type": quote_type,
        "category": category,
        "fund_family": fund_family,
        "long_name": long_name,
        "currency": currency,
        "primary_asset_class": primary_asset_class,
        "asset_classes_json": json.dumps(asset_classes),
        "sector_weightings_json": json.dumps(sector_weightings),
        "metadata_status": metadata_status,
        "retrieved_at": datetime.now(),
    }


def _load_metadata_timestamp(
    connection: Connection,
    instrument_id: int,
) -> datetime | None:
    """
    Load the current metadata retrieval timestamp.

    Args:
        connection: Active database connection.
        instrument_id: Instrument database ID.

    Returns:
        Retrieval timestamp or None.
    """
    value = connection.execute(
        text(
            """
            SELECT retrieved_at
            FROM instrument_metadata
            WHERE instrument_id = :instrument_id
            """
        ),
        {
            "instrument_id": instrument_id,
        },
    ).scalar_one_or_none()

    if value is None:
        return None

    if isinstance(value, datetime):
        return value

    return datetime.fromisoformat(str(value))


def metadata_refresh_required(
    connection: Connection,
    instrument_id: int,
) -> bool:
    """
    Check whether cached Yahoo metadata should be refreshed.

    Args:
        connection: Active database connection.
        instrument_id: Instrument database ID.

    Returns:
        True if metadata is missing or older than the configured maximum age.
    """
    retrieved_at = _load_metadata_timestamp(
        connection=connection,
        instrument_id=instrument_id,
    )

    if retrieved_at is None:
        return True

    return datetime.now() - retrieved_at >= METADATA_MAX_AGE


def upsert_instrument_metadata(
    connection: Connection,
    instrument_id: int,
    metadata: dict,
) -> None:
    """
    Insert or update cached instrument metadata.

    Args:
        connection: Active database connection.
        instrument_id: Instrument database ID.
        metadata: Normalized Yahoo metadata.
    """
    connection.execute(
        text(
            """
            INSERT INTO instrument_metadata (
                instrument_id,
                source,
                yahoo_symbol,
                quote_type,
                category,
                fund_family,
                long_name,
                currency,
                primary_asset_class,
                asset_classes_json,
                sector_weightings_json,
                metadata_status,
                retrieved_at
            )
            VALUES (
                :instrument_id,
                :source,
                :yahoo_symbol,
                :quote_type,
                :category,
                :fund_family,
                :long_name,
                :currency,
                :primary_asset_class,
                :asset_classes_json,
                :sector_weightings_json,
                :metadata_status,
                :retrieved_at
            )
            ON CONFLICT (instrument_id)
            DO UPDATE SET
                source = excluded.source,
                yahoo_symbol = excluded.yahoo_symbol,
                quote_type = excluded.quote_type,
                category = excluded.category,
                fund_family = excluded.fund_family,
                long_name = excluded.long_name,
                currency = excluded.currency,
                primary_asset_class = excluded.primary_asset_class,
                asset_classes_json = excluded.asset_classes_json,
                sector_weightings_json = excluded.sector_weightings_json,
                metadata_status = excluded.metadata_status,
                retrieved_at = excluded.retrieved_at
            """
        ),
        {
            "instrument_id": instrument_id,
            **metadata,
        },
    )