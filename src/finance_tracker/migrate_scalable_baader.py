from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.instruments import (
    get_or_create_instrument,
    update_instrument_mapping,
)
from finance_tracker.market_data.openfigi import resolve_isins
from finance_tracker.market_data.price_cache import (
    cache_price_history,
    load_cached_price_on_or_before,
)
from finance_tracker.market_data.yahoo import get_daily_prices
from finance_tracker.scalable_baader_transfer import (
    TransferStatement,
    extract_transfer_statement,
)


SNAPSHOT_SOURCE = "reconstructed"
SNAPSHOT_NOTE = "Scalable/Baader migration opening anchor"

MAX_PRICE_AGE_DAYS = 7


# These overrides apply ONLY to the migration.
#
# They do not alter the permanent instrument mapping in the database and
# their prices are not written to security_prices.
#
# The quote currency must describe the actual Yahoo listing.
MIGRATION_PRICE_OVERRIDES = {
    "JE00BN2CJ301": {
        "symbol": "WGLD.L",
        "quote_currency": "USD",
    },
    "CA92539Q6040": {
        "fixed_price": 2.53,
        "price_date": date(2025, 12, 5),
        "quote_currency": "USD",
        "source": "manual:VRSSF:2025-12-05",
    },
    "DE000GQ61812": {
        "fixed_price": 103.24,
        "price_date": date(2025, 12, 5),
        "quote_currency": "EUR",
        "source": "manual:GQ6181:2025-12-05",
    },
    "GB00BLD4ZL17": {
        "symbol": "BITC.DE",
        "quote_currency": "EUR",
    },
}


def _load_account(
    connection,
    account_key: str,
) -> dict:
    """
    Load the destination broker account.

    Args:
        connection: Active database connection.
        account_key: Account key from the database.

    Returns:
        Account database row.

    Raises:
        ValueError: If the account does not exist or is not a broker account.
    """
    account = connection.execute(
        text(
            """
            SELECT
                id,
                key,
                name,
                currency,
                account_type
            FROM accounts
            WHERE key = :account_key
            """
        ),
        {
            "account_key": account_key,
        },
    ).mappings().first()

    if account is None:
        raise ValueError(
            f"Unknown account key: {account_key}"
        )

    if account["account_type"] != "broker":
        raise ValueError(
            f"Account {account_key} is not a broker account."
        )

    return dict(account)


def _load_instrument(
    connection,
    isin: str,
) -> dict:
    """
    Load one instrument by ISIN.

    Args:
        connection: Active database connection.
        isin: Instrument ISIN.

    Returns:
        Instrument database row.

    Raises:
        ValueError: If the instrument does not exist.
    """
    instrument = connection.execute(
        text(
            """
            SELECT
                id,
                isin,
                name,
                ticker,
                exchange,
                currency,
                price_provider,
                price_lookup_key,
                mapping_status
            FROM instruments
            WHERE isin = :isin
            """
        ),
        {
            "isin": isin,
        },
    ).mappings().first()

    if instrument is None:
        raise ValueError(
            f"Instrument {isin} does not exist."
        )

    return dict(instrument)


def _ensure_transfer_instruments(
    connection,
    statement: TransferStatement,
) -> dict[str, dict]:
    """
    Create and resolve only instruments contained in the transfer statement.

    Existing resolved mappings remain untouched. Only missing or unresolved
    securities from the current transfer statement are sent to OpenFIGI.

    Args:
        connection: Active database connection.
        statement: Parsed transfer statement.

    Returns:
        Dictionary of instruments keyed by ISIN.

    Raises:
        ValueError: If one or more instruments remain unresolved.
    """
    instruments = {}

    for position in statement.positions:
        get_or_create_instrument(
            connection=connection,
            isin=position.isin,
            name=position.name,
        )

        instruments[position.isin] = _load_instrument(
            connection=connection,
            isin=position.isin,
        )

    unresolved = [
        instrument
        for instrument in instruments.values()
        if instrument["mapping_status"] not in {
            "auto_resolved",
            "confirmed",
        }
    ]

    if unresolved:
        results = resolve_isins(
            [
                instrument["isin"]
                for instrument in unresolved
            ]
        )

        for instrument in unresolved:
            isin = instrument["isin"]

            candidates = results.get(
                isin,
                [],
            )

            if len(candidates) != 1:
                continue

            candidate = candidates[0]

            ticker = candidate.get(
                "ticker"
            )
            exchange = candidate.get(
                "exchCode"
            )
            figi = candidate.get(
                "figi"
            )

            if (
                ticker is None
                or exchange is None
            ):
                continue

            update_instrument_mapping(
                connection=connection,
                instrument_id=int(
                    instrument["id"]
                ),
                figi=figi,
                ticker=ticker,
                exchange=exchange,
                mic_code=None,
                currency=(
                    instrument["currency"]
                    or "EUR"
                ),
                price_provider="yahoo",
                price_lookup_key=None,
                mapping_status="auto_resolved",
            )

    instruments = {
        position.isin: _load_instrument(
            connection=connection,
            isin=position.isin,
        )
        for position in statement.positions
    }

    unresolved_isins = [
        isin
        for isin, instrument in instruments.items()
        if instrument["mapping_status"] not in {
            "auto_resolved",
            "confirmed",
        }
    ]

    if unresolved_isins:
        raise ValueError(
            "The following transfer instruments could not be "
            "resolved automatically: "
            + ", ".join(
                sorted(
                    unresolved_isins
                )
            )
            + ". Review their mappings before rerunning "
            "the migration."
        )

    return instruments


def _validate_price_age(
    price_date: date,
    anchor_date: date,
    isin: str,
    source: str,
) -> None:
    """
    Validate that a historical price is sufficiently close to the anchor.

    Args:
        price_date: Actual historical price date.
        anchor_date: Migration anchor date.
        isin: ISIN or symbol being validated.
        source: Human-readable price source.

    Raises:
        ValueError: If the price is too far from the anchor date.
    """
    price_age = abs(
        (
            anchor_date
            - price_date
        ).days
    )

    if price_age > MAX_PRICE_AGE_DAYS:
        raise ValueError(
            f"Historical price for {isin} from {source} is "
            f"{price_age} days away from {anchor_date}; "
            f"maximum allowed age is "
            f"{MAX_PRICE_AGE_DAYS} days."
        )


def _normalize_price_date(
    value,
) -> date:
    """
    Normalize a market-data date value.

    Args:
        value: Date-like value returned by the market-data layer.

    Returns:
        Python date.
    """
    if isinstance(
        value,
        date,
    ):
        return value

    value_text = str(
        value
    )

    if " " in value_text:
        value_text = value_text.split(
            " ",
            maxsplit=1,
        )[0]

    return date.fromisoformat(
        value_text[:10]
    )


def _load_latest_yahoo_price_on_or_before(
    symbol: str,
    anchor_date: date,
) -> dict:
    """
    Load the latest Yahoo price on or before an anchor date.

    Only prices inside the configured lookback window are considered.

    Args:
        symbol: Explicit Yahoo Finance symbol.
        anchor_date: Requested historical date.

    Returns:
        Historical price information.

    Raises:
        ValueError: If no usable historical price exists.
    """
    start_date = (
        anchor_date
        - timedelta(
            days=MAX_PRICE_AGE_DAYS
        )
    )

    try:
        prices = get_daily_prices(
            ticker=None,
            exchange=None,
            price_lookup_key=symbol,
            start_date=start_date,
            end_date=anchor_date,
        )

    except RuntimeError as exc:
        raise ValueError(
            f"No Yahoo historical prices found for "
            f"{symbol} between {start_date} "
            f"and {anchor_date}."
        ) from exc

    if prices.empty:
        raise ValueError(
            f"No Yahoo historical prices found for "
            f"{symbol} between {start_date} "
            f"and {anchor_date}."
        )

    prices = prices.copy()

    prices["date"] = prices["date"].apply(
        _normalize_price_date
    )

    prices = prices[
        prices["date"] <= anchor_date
    ].sort_values(
        "date"
    )

    if prices.empty:
        raise ValueError(
            f"No Yahoo price for {symbol} exists "
            f"on or before {anchor_date}."
        )

    row = prices.iloc[-1]

    price_date = row[
        "date"
    ]

    _validate_price_age(
        price_date=price_date,
        anchor_date=anchor_date,
        isin=symbol,
        source=symbol,
    )

    return {
        "price_date": price_date,
        "price": float(
            row["price"]
        ),
    }


def _load_fx_rate(
    quote_currency: str,
    account_currency: str,
    anchor_date: date,
) -> dict:
    """
    Load an FX rate converting quote currency to account currency.

    Yahoo's direct pair is tried first. If unavailable, the reverse pair is
    loaded and inverted.

    Example:
        CAD security in EUR account:

        CADEUR=X -> use directly

        or, if unavailable:

        EURCAD=X -> use 1 / EURCAD

    Args:
        quote_currency: Currency of the security price.
        account_currency: Destination account currency.
        anchor_date: Migration anchor date.

    Returns:
        FX conversion details.

    Raises:
        ValueError: If no usable FX rate can be retrieved.
    """
    quote_currency = (
        quote_currency.upper()
    )

    account_currency = (
        account_currency.upper()
    )

    if quote_currency == account_currency:
        return {
            "rate": 1.0,
            "price_date": anchor_date,
            "symbol": None,
            "inverted": False,
        }

    direct_symbol = (
        f"{quote_currency}"
        f"{account_currency}=X"
    )

    try:
        direct = (
            _load_latest_yahoo_price_on_or_before(
                symbol=direct_symbol,
                anchor_date=anchor_date,
            )
        )

        return {
            "rate": float(
                direct["price"]
            ),
            "price_date": direct[
                "price_date"
            ],
            "symbol": direct_symbol,
            "inverted": False,
        }

    except ValueError:
        pass

    reverse_symbol = (
        f"{account_currency}"
        f"{quote_currency}=X"
    )

    try:
        reverse = (
            _load_latest_yahoo_price_on_or_before(
                symbol=reverse_symbol,
                anchor_date=anchor_date,
            )
        )

    except ValueError as exc:
        raise ValueError(
            f"No historical FX rate could be retrieved "
            f"for {quote_currency}->{account_currency} "
            f"on or before {anchor_date}."
        ) from exc

    reverse_rate = float(
        reverse["price"]
    )

    if reverse_rate <= 0:
        raise ValueError(
            f"Invalid reverse FX rate for "
            f"{reverse_symbol}: {reverse_rate}."
        )

    return {
        "rate": (
            1.0
            / reverse_rate
        ),
        "price_date": reverse[
            "price_date"
        ],
        "symbol": reverse_symbol,
        "inverted": True,
    }


def _load_migration_override_price(
    instrument: dict,
    anchor_date: date,
    account_currency: str,
) -> dict | None:
    """
    Load and convert a migration-only historical price override.

    An override can either use a Yahoo symbol or an explicitly supplied
    historical price. Overrides are never written to security_prices.

    Args:
        instrument: Instrument database row.
        anchor_date: Migration anchor date.
        account_currency: Destination account currency.

    Returns:
        Converted historical price or None when no override exists.
    """
    override = MIGRATION_PRICE_OVERRIDES.get(
        instrument["isin"]
    )

    if override is None:
        return None

    quote_currency = str(
        override["quote_currency"]
    ).upper()

    account_currency = (
        account_currency.upper()
    )

    if "fixed_price" in override:
        security_price = {
            "price": float(
                override["fixed_price"]
            ),
            "price_date": override[
                "price_date"
            ],
        }

        price_source = str(
            override.get(
                "source",
                "manual",
            )
        )

    else:
        symbol = str(
            override["symbol"]
        )

        security_price = (
            _load_latest_yahoo_price_on_or_before(
                symbol=symbol,
                anchor_date=anchor_date,
            )
        )

        price_source = (
            f"migration:{symbol}"
        )

    _validate_price_age(
        price_date=security_price[
            "price_date"
        ],
        anchor_date=anchor_date,
        isin=instrument["isin"],
        source=price_source,
    )

    fx = _load_fx_rate(
        quote_currency=quote_currency,
        account_currency=account_currency,
        anchor_date=anchor_date,
    )

    converted_price = (
        float(
            security_price["price"]
        )
        * float(
            fx["rate"]
        )
    )

    if fx["symbol"] is None:
        source = price_source
    else:
        inversion = (
            ":inverted"
            if fx["inverted"]
            else ""
        )

        source = (
            f"{price_source};"
            f"fx:{fx['symbol']}"
            f"{inversion}"
        )

    return {
        "price_date": security_price[
            "price_date"
        ],
        "price": converted_price,
        "currency": account_currency,
        "source": source,
        "quote_price": float(
            security_price["price"]
        ),
        "quote_currency": quote_currency,
        "fx_rate": float(
            fx["rate"]
        ),
        "fx_date": fx[
            "price_date"
        ],
    }


def _load_cached_suitable_price(
    connection,
    instrument_id: int,
    anchor_date: date,
) -> dict | None:
    """
    Load a cached historical price when sufficiently close to the anchor.

    Args:
        connection: Active database connection.
        instrument_id: Instrument database ID.
        anchor_date: Migration anchor date.

    Returns:
        Cached price or None.
    """
    price = (
        load_cached_price_on_or_before(
            connection=connection,
            instrument_id=instrument_id,
            target_date=anchor_date,
        )
    )

    if price is None:
        return None

    price_date = (
        _normalize_price_date(
            price["price_date"]
        )
    )

    price_age = (
        anchor_date
        - price_date
    ).days

    if (
        price_age < 0
        or price_age
        > MAX_PRICE_AGE_DAYS
    ):
        return None

    return {
        **dict(price),
        "price_date": price_date,
    }


def _fetch_and_cache_regular_price(
    connection,
    instrument: dict,
    anchor_date: date,
) -> dict:
    """
    Fetch a historical price using the normal configured mapping.

    Normal provider prices are cached because they belong to the instrument's
    permanent market-data mapping.

    Args:
        connection: Active database connection.
        instrument: Instrument database row.
        anchor_date: Migration anchor date.

    Returns:
        Historical price information.

    Raises:
        ValueError: If the provider or mapping cannot supply a price.
    """
    provider = str(
        instrument[
            "price_provider"
        ]
        or "yahoo"
    ).lower()

    if provider != "yahoo":
        raise ValueError(
            f"No suitable cached historical price exists "
            f"for {instrument['isin']} "
            f"({instrument['name']}). "
            f"Provider '{provider}' does not support "
            f"historical migration-price retrieval."
        )

    if instrument[
        "mapping_status"
    ] not in {
        "auto_resolved",
        "confirmed",
    }:
        raise ValueError(
            f"Instrument {instrument['isin']} "
            f"is not resolved for market-data retrieval."
        )

    if (
        instrument[
            "price_lookup_key"
        ] is None
        and (
            instrument[
                "ticker"
            ] is None
            or instrument[
                "exchange"
            ] is None
        )
    ):
        raise ValueError(
            f"Instrument {instrument['isin']} "
            f"has no usable Yahoo market-data mapping."
        )

    start_date = (
        anchor_date
        - timedelta(
            days=MAX_PRICE_AGE_DAYS
        )
    )

    try:
        cache_price_history(
            connection=connection,
            instrument_id=int(
                instrument["id"]
            ),
            ticker=instrument["ticker"],
            exchange=instrument["exchange"],
            price_lookup_key=instrument["price_lookup_key"],
            start_date=start_date,
            end_date=anchor_date,
            currency=(
                    instrument["currency"]
                    or "EUR"
            ),
        )

    except ValueError as exc:
        raise ValueError(
            f"Unable to build Yahoo symbol for "
            f"{instrument['isin']} "
            f"({instrument['name']}). "
            f"Ticker={instrument['ticker']}, "
            f"exchange={instrument['exchange']}, "
            f"price_lookup_key={instrument['price_lookup_key']}. "
            f"Add a migration-only price override for this "
            f"instrument. Original error: {exc}"
        ) from exc

    price = (
        _load_cached_suitable_price(
            connection=connection,
            instrument_id=int(
                instrument["id"]
            ),
            anchor_date=anchor_date,
        )
    )

    if price is None:
        raise ValueError(
            f"No historical price could be retrieved "
            f"for {instrument['isin']} "
            f"({instrument['name']}) "
            f"on or before {anchor_date}."
        )

    return price


def _load_position_price(
    connection,
    instrument: dict,
    anchor_date: date,
    account_currency: str,
) -> dict:
    """
    Load the historical migration price for one position.

    Migration overrides take precedence because their canonical Yahoo mapping
    is known not to provide suitable historical data.

    Args:
        connection: Active database connection.
        instrument: Instrument database row.
        anchor_date: Migration anchor date.
        account_currency: Destination account currency.

    Returns:
        Historical migration price.
    """
    override_price = (
        _load_migration_override_price(
            instrument=instrument,
            anchor_date=anchor_date,
            account_currency=(
                account_currency
            ),
        )
    )

    if override_price is not None:
        return override_price

    cached_price = (
        _load_cached_suitable_price(
            connection=connection,
            instrument_id=int(
                instrument["id"]
            ),
            anchor_date=anchor_date,
        )
    )

    if cached_price is not None:
        return cached_price

    return (
        _fetch_and_cache_regular_price(
            connection=connection,
            instrument=instrument,
            anchor_date=anchor_date,
        )
    )


def _prepare_positions(
    connection,
    statement: TransferStatement,
    anchor_date: date,
    account_currency: str,
) -> list[dict]:
    """
    Resolve and value all positions from the transfer statement.

    Args:
        connection: Active database connection.
        statement: Parsed Baader transfer statement.
        anchor_date: Migration anchor date.
        account_currency: Destination account currency.

    Returns:
        Prepared snapshot-position rows.
    """
    instruments = (
        _ensure_transfer_instruments(
            connection=connection,
            statement=statement,
        )
    )

    prepared = []

    for position in statement.positions:
        instrument = instruments[
            position.isin
        ]

        price = (
            _load_position_price(
                connection=connection,
                instrument=instrument,
                anchor_date=anchor_date,
                account_currency=(
                    account_currency
                ),
            )
        )

        statement_price = float(
            price["price"]
        )

        market_value = (
            position.quantity
            * statement_price
        )

        prepared.append(
            {
                "instrument_id": int(
                    instrument["id"]
                ),
                "isin": position.isin,
                "name": position.name,
                "quantity": (
                    position.quantity
                ),
                "statement_price": (
                    statement_price
                ),
                "market_value": (
                    market_value
                ),
                "currency": (
                    price["currency"]
                    or account_currency
                ),
                "price_date": (
                    price["price_date"]
                ),
                "price_source": (
                    price["source"]
                ),
                "quote_price": (
                    price.get(
                        "quote_price"
                    )
                ),
                "quote_currency": (
                    price.get(
                        "quote_currency"
                    )
                ),
                "fx_rate": (
                    price.get(
                        "fx_rate"
                    )
                ),
                "fx_date": (
                    price.get(
                        "fx_date"
                    )
                ),
            }
        )

    return prepared


def _print_report(
    account: dict,
    anchor_date: date,
    positions: list[dict],
) -> None:
    """
    Print the migration preview.

    Args:
        account: Destination account.
        anchor_date: Migration anchor date.
        positions: Prepared positions.
    """
    total_value = sum(
        position["market_value"]
        for position in positions
    )

    account_currency = (
        account["currency"]
        or "EUR"
    )

    print()
    print(
        f"Destination account: "
        f"{account['key']} "
        f"({account['name']})"
    )

    print(
        f"Opening anchor:      "
        f"{anchor_date:%d.%m.%Y}"
    )

    print(
        f"Positions:           "
        f"{len(positions)}"
    )

    print(
        f"Securities value:    "
        f"{total_value:,.2f} "
        f"{account_currency}"
    )

    print()

    for position in positions:
        print(
            f"{position['isin']} | "
            f"{position['quantity']:>10.3f} | "
            f"{position['statement_price']:>10.4f} | "
            f"{position['market_value']:>10.2f} | "
            f"{position['price_date']} | "
            f"{position['price_source']} | "
            f"{position['name']}"
        )

        if (
            position[
                "quote_currency"
            ]
            is not None
        ):
            print(
                f"  override quote: "
                f"{position['quote_price']:.4f} "
                f"{position['quote_currency']} | "
                f"FX: "
                f"{position['fx_rate']:.8f} | "
                f"FX date: "
                f"{position['fx_date']}"
            )


def _existing_snapshot_id(
    connection,
    account_id: int,
    anchor_date: date,
) -> int | None:
    """
    Return an existing reconstructed snapshot ID.

    Args:
        connection: Active database connection.
        account_id: Account database ID.
        anchor_date: Snapshot date.

    Returns:
        Snapshot ID or None.
    """
    value = connection.execute(
        text(
            """
            SELECT id
            FROM broker_snapshots
            WHERE account_id = :account_id
              AND date = :date
              AND source = :source
            """
        ),
        {
            "account_id": account_id,
            "date": (
                anchor_date.isoformat()
            ),
            "source": SNAPSHOT_SOURCE,
        },
    ).scalar_one_or_none()

    if value is None:
        return None

    return int(
        value
    )


def _delete_snapshot(
    connection,
    snapshot_id: int,
) -> None:
    """
    Delete a reconstructed snapshot and its positions.

    Args:
        connection: Active database connection.
        snapshot_id: Snapshot database ID.
    """
    connection.execute(
        text(
            """
            DELETE FROM broker_snapshot_positions
            WHERE broker_snapshot_id = :snapshot_id
            """
        ),
        {
            "snapshot_id": snapshot_id,
        },
    )

    connection.execute(
        text(
            """
            DELETE FROM broker_snapshots
            WHERE id = :snapshot_id
            """
        ),
        {
            "snapshot_id": snapshot_id,
        },
    )


def _insert_snapshot(
    connection,
    account_id: int,
    anchor_date: date,
    positions: list[dict],
) -> int:
    """
    Insert the reconstructed opening snapshot.

    Args:
        connection: Active database connection.
        account_id: Destination account ID.
        anchor_date: Snapshot date.
        positions: Prepared snapshot positions.

    Returns:
        Created broker snapshot ID.

    Raises:
        RuntimeError: If the snapshot row cannot be created.
    """
    securities_value = sum(
        position["market_value"]
        for position in positions
    )

    result = connection.execute(
        text(
            """
            INSERT INTO broker_snapshots (
                account_id,
                source_file_id,
                date,
                securities_value,
                cash_value,
                total_value,
                source,
                note
            )
            VALUES (
                :account_id,
                NULL,
                :date,
                :securities_value,
                0.0,
                :total_value,
                :source,
                :note
            )
            """
        ),
        {
            "account_id": account_id,
            "date": (
                anchor_date.isoformat()
            ),
            "securities_value": (
                securities_value
            ),
            "total_value": (
                securities_value
            ),
            "source": SNAPSHOT_SOURCE,
            "note": SNAPSHOT_NOTE,
        },
    )

    if result.lastrowid is None:
        raise RuntimeError(
            "Unable to create reconstructed "
            "broker snapshot."
        )

    snapshot_id = int(
        result.lastrowid
    )

    for position in positions:
        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_positions (
                    broker_snapshot_id,
                    instrument_id,
                    quantity,
                    statement_price,
                    market_value,
                    currency
                )
                VALUES (
                    :broker_snapshot_id,
                    :instrument_id,
                    :quantity,
                    :statement_price,
                    :market_value,
                    :currency
                )
                """
            ),
            {
                "broker_snapshot_id": (
                    snapshot_id
                ),
                "instrument_id": (
                    position[
                        "instrument_id"
                    ]
                ),
                "quantity": (
                    position[
                        "quantity"
                    ]
                ),
                "statement_price": (
                    position[
                        "statement_price"
                    ]
                ),
                "market_value": (
                    position[
                        "market_value"
                    ]
                ),
                "currency": (
                    position[
                        "currency"
                    ]
                ),
            },
        )

    return snapshot_id


def migrate(
    pdf_path: Path,
    account_key: str,
    apply: bool,
    replace: bool,
    anchor_date: date | None,
) -> None:
    """
    Preview or apply a Scalable/Baader migration anchor.

    Dry-run mode rolls back every database change, including temporary
    instrument creation, OpenFIGI mappings and downloaded market prices.

    Args:
        pdf_path: Transfer statement PDF.
        account_key: Destination account key.
        apply: Whether to persist the migration.
        replace: Whether an existing reconstructed snapshot may be replaced.
        anchor_date: Optional explicit anchor date.
    """
    statement = (
        extract_transfer_statement(
            pdf_path
        )
    )

    effective_anchor_date = (
        anchor_date
        or statement.transfer_date
    )

    connection = (
        engine.connect()
    )

    transaction = (
        connection.begin()
    )

    try:
        account = _load_account(
            connection=connection,
            account_key=account_key,
        )

        account_currency = str(
            account["currency"]
            or "EUR"
        )

        positions = (
            _prepare_positions(
                connection=connection,
                statement=statement,
                anchor_date=(
                    effective_anchor_date
                ),
                account_currency=(
                    account_currency
                ),
            )
        )

        _print_report(
            account=account,
            anchor_date=(
                effective_anchor_date
            ),
            positions=positions,
        )

        existing_snapshot_id = (
            _existing_snapshot_id(
                connection=connection,
                account_id=int(
                    account["id"]
                ),
                anchor_date=(
                    effective_anchor_date
                ),
            )
        )

        if not apply:
            transaction.rollback()

            print()
            print(
                "Dry run only. "
                "All database changes were rolled back."
            )

            return

        if (
            existing_snapshot_id
            is not None
        ):
            if not replace:
                raise ValueError(
                    "A reconstructed snapshot already "
                    "exists for this account/date. "
                    "Use --replace to recreate it."
                )

            _delete_snapshot(
                connection=connection,
                snapshot_id=(
                    existing_snapshot_id
                ),
            )

        snapshot_id = (
            _insert_snapshot(
                connection=connection,
                account_id=int(
                    account["id"]
                ),
                anchor_date=(
                    effective_anchor_date
                ),
                positions=positions,
            )
        )

        transaction.commit()

    except Exception:
        if transaction.is_active:
            transaction.rollback()

        raise

    finally:
        connection.close()

    print()
    print(
        "Migration applied successfully. "
        f"Snapshot ID: {snapshot_id}"
    )


def _parse_iso_date(
    value: str,
) -> date:
    """
    Parse a YYYY-MM-DD command-line date.

    Args:
        value: ISO date text.

    Returns:
        Parsed date.
    """
    return date.fromisoformat(
        value
    )


def main() -> None:
    """Parse command-line arguments and run the migration."""
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "pdf",
        type=Path,
        help=(
            "Path to the Baader "
            "transfer PDF."
        ),
    )

    parser.add_argument(
        "--account",
        required=True,
        help=(
            "Destination account key "
            "from accounts.yaml / "
            "accounts table."
        ),
    )

    parser.add_argument(
        "--anchor-date",
        type=_parse_iso_date,
        default=None,
        help=(
            "Optional opening anchor "
            "date in YYYY-MM-DD format."
        ),
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Write the reconstructed "
            "snapshot. Without this flag "
            "the script is a dry run."
        ),
    )

    parser.add_argument(
        "--replace",
        action="store_true",
        help=(
            "Replace an existing "
            "reconstructed snapshot for "
            "the same account/date."
        ),
    )

    args = parser.parse_args()

    migrate(
        pdf_path=args.pdf,
        account_key=args.account,
        apply=args.apply,
        replace=args.replace,
        anchor_date=args.anchor_date,
    )


if __name__ == "__main__":
    main()