from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import text

from finance_tracker.corporate_actions import (
    apply_quantity_corporate_actions,
    get_corporate_actions,
)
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
from finance_tracker.market_data.yahoo import (
    build_yahoo_symbol,
    get_daily_prices,
    get_latest_price,
)
from finance_tracker.scalable_baader_transfer import (
    TransferStatement,
    extract_transfer_statement,
)


SNAPSHOT_SOURCE = "reconstructed"
SNAPSHOT_NOTE = "Scalable/Baader migration full-account opening anchor"

MAX_PRICE_AGE_DAYS = 7
QUANTITY_EPSILON = 1e-9

# The Scalable monthly transaction PDFs observed so far report purchased/sold
# quantities to two decimal places. This is used ONLY to estimate a possible
# reconstruction-rounding range. It never modifies stored quantities.
TRANSACTION_QUANTITY_DECIMAL_PLACES = 2

TRANSACTION_QUANTITY_HALF_STEP = (
    0.5
    * 10 ** -TRANSACTION_QUANTITY_DECIMAL_PLACES
)


ACCOUNT_RECONSTRUCTION_MODES = {
    "scalable_broker": "transactions_from_inception",
    "scalable_primary": "snapshot_anchor",
}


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
        "source": "manual:migration-document:2025-12-05",
    },
    "GB00BLD4ZL17": {
        "fixed_price": 75.29,
        "price_date": date(2025, 12, 5),
        "quote_currency": "EUR",
        "source": "manual:migration-document:2025-12-05",
    },
}


YAHOO_SYMBOL_CANDIDATES = {
    "IE00B4ND3602": [
        {
            "symbol": "EGLN.L",
            "quote_currency": "EUR",
        },
        {
            "symbol": "IGLN.L",
            "quote_currency": "USD",
        },
        {
            "symbol": "SGLN.L",
            "quote_currency": "GBP",
        },
    ],
    "US18915M1071": [
        {
            "symbol": "NET",
            "quote_currency": "USD",
        },
    ],
    "US22788C1053": [
        {
            "symbol": "CRWD",
            "quote_currency": "USD",
            "historical_price_factor": 4.0,
        },
    ],
    "US35834F1049": [
        {
            "symbol": "TE",
            "quote_currency": "USD",
        },
    ],
    "US7731211089": [
        {
            "symbol": "RKLB",
            "quote_currency": "USD",
        },
    ],
}


def _normalize_date(value) -> date:
    """Normalize a database or market-data date."""
    if isinstance(value, date):
        return value

    return date.fromisoformat(
        str(value)[:10]
    )


def _load_account(
    connection,
    account_key: str,
) -> dict:
    """Load a broker account."""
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
    """Load an instrument by ISIN."""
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


def _load_instrument_by_id(
    connection,
    instrument_id: int,
) -> dict:
    """Load an instrument by database ID."""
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
            WHERE id = :instrument_id
            """
        ),
        {
            "instrument_id": instrument_id,
        },
    ).mappings().first()

    if instrument is None:
        raise ValueError(
            f"Unknown instrument ID: {instrument_id}"
        )

    return dict(instrument)


def _get_snapshot_position_fk_column(
    connection,
) -> str:
    """Return the broker snapshot-position foreign-key column."""
    rows = connection.execute(
        text(
            """
            PRAGMA table_info(
                broker_snapshot_positions
            )
            """
        )
    ).mappings().all()

    columns = {
        row["name"]
        for row in rows
    }

    if "snapshot_id" in columns:
        return "snapshot_id"

    if "broker_snapshot_id" in columns:
        return "broker_snapshot_id"

    raise RuntimeError(
        "broker_snapshot_positions has neither "
        "snapshot_id nor broker_snapshot_id."
    )


def _load_latest_statement_snapshot(
    connection,
    account_id: int,
    anchor_date: date,
) -> dict:
    """Load the latest statement snapshot before an anchor."""
    snapshot = connection.execute(
        text(
            """
            SELECT
                id,
                date,
                securities_value,
                cash_value,
                total_value,
                source,
                note
            FROM broker_snapshots
            WHERE account_id = :account_id
              AND source = 'statement'
              AND date < :anchor_date
            ORDER BY date DESC
            LIMIT 1
            """
        ),
        {
            "account_id": account_id,
            "anchor_date": anchor_date.isoformat(),
        },
    ).mappings().first()

    if snapshot is None:
        raise ValueError(
            "No imported statement snapshot exists before "
            f"{anchor_date} for this account."
        )

    return dict(snapshot)


def _load_snapshot_positions(
    connection,
    snapshot_id: int,
) -> dict[int, float]:
    """Load quantities from a broker snapshot."""
    snapshot_fk = _get_snapshot_position_fk_column(
        connection
    )

    rows = connection.execute(
        text(
            f"""
            SELECT
                instrument_id,
                quantity
            FROM broker_snapshot_positions
            WHERE {snapshot_fk} = :snapshot_id
            """
        ),
        {
            "snapshot_id": snapshot_id,
        },
    ).mappings().all()

    return {
        int(row["instrument_id"]): float(row["quantity"])
        for row in rows
    }


def _load_transactions_between(
    connection,
    account_id: int,
    start_date: date,
    end_date: date,
) -> list[dict]:
    """Load broker transactions between two dates."""
    rows = connection.execute(
        text(
            """
            SELECT
                id,
                instrument_id,
                booking_date,
                transaction_type,
                transaction_subtype,
                quantity,
                amount,
                description
            FROM broker_transactions
            WHERE account_id = :account_id
              AND booking_date > :start_date
              AND booking_date <= :end_date
            ORDER BY booking_date, id
            """
        ),
        {
            "account_id": account_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
    ).mappings().all()

    return [
        dict(row)
        for row in rows
    ]


def _load_transactions_through(
    connection,
    account_id: int,
    end_date: date,
) -> list[dict]:
    """Load all broker transactions from inception through a date."""
    rows = connection.execute(
        text(
            """
            SELECT
                id,
                instrument_id,
                booking_date,
                transaction_type,
                transaction_subtype,
                quantity,
                amount,
                description
            FROM broker_transactions
            WHERE account_id = :account_id
              AND booking_date <= :end_date
            ORDER BY booking_date, id
            """
        ),
        {
            "account_id": account_id,
            "end_date": end_date.isoformat(),
        },
    ).mappings().all()

    return [
        dict(row)
        for row in rows
    ]


def _count_quantity_transactions_through(
    connection,
    account_id: int,
    end_date: date,
) -> dict[int, int]:
    """Count quantity-bearing transactions by instrument."""
    rows = connection.execute(
        text(
            """
            SELECT
                instrument_id,
                COUNT(*) AS transaction_count
            FROM broker_transactions
            WHERE account_id = :account_id
              AND booking_date <= :end_date
              AND instrument_id IS NOT NULL
              AND quantity IS NOT NULL
            GROUP BY instrument_id
            """
        ),
        {
            "account_id": account_id,
            "end_date": end_date.isoformat(),
        },
    ).mappings().all()

    return {
        int(row["instrument_id"]): int(row["transaction_count"])
        for row in rows
    }


def _apply_corporate_actions_to_quantities(
    connection,
    quantities: dict[int, float],
    start_date: date,
    end_date: date,
) -> None:
    """Apply quantity-changing corporate actions in place."""
    if end_date <= start_date:
        return

    for instrument_id in list(
        quantities
    ):
        instrument = _load_instrument_by_id(
            connection=connection,
            instrument_id=instrument_id,
        )

        quantities[instrument_id] = (
            apply_quantity_corporate_actions(
                isin=instrument["isin"],
                quantity=quantities[instrument_id],
                start_date=start_date,
                end_date=end_date,
            )
        )


def _remove_zero_quantities(
    quantities: dict[int, float],
) -> dict[int, float]:
    """Remove effectively empty positions."""
    return {
        instrument_id: quantity
        for instrument_id, quantity in quantities.items()
        if abs(quantity) > QUANTITY_EPSILON
    }


def _reconstruct_from_transactions(
    connection,
    account: dict,
    anchor_date: date,
) -> tuple[dict[int, float], float, dict]:
    """
    Reconstruct an account from all transactions since inception.

    The account is assumed to start with zero holdings and zero cash.
    """
    transactions = _load_transactions_through(
        connection=connection,
        account_id=int(account["id"]),
        end_date=anchor_date,
    )

    if not transactions:
        raise ValueError(
            f"No broker transactions exist for {account['key']} "
            f"on or before {anchor_date}."
        )

    quantities: dict[int, float] = {}
    cash_value = 0.0

    first_date = _normalize_date(
        transactions[0]["booking_date"]
    )

    current_date = first_date

    for transaction in transactions:
        transaction_date = _normalize_date(
            transaction["booking_date"]
        )

        if transaction_date > current_date:
            _apply_corporate_actions_to_quantities(
                connection=connection,
                quantities=quantities,
                start_date=current_date,
                end_date=transaction_date,
            )

            current_date = transaction_date

        instrument_id = transaction.get(
            "instrument_id"
        )

        raw_quantity = transaction.get(
            "quantity"
        )

        if (
            instrument_id is not None
            and raw_quantity is not None
        ):
            instrument_id = int(
                instrument_id
            )

            quantities[instrument_id] = (
                quantities.get(
                    instrument_id,
                    0.0,
                )
                + float(raw_quantity)
            )

        amount = transaction.get(
            "amount"
        )

        if amount is not None:
            cash_value += float(
                amount
            )

    if current_date < anchor_date:
        _apply_corporate_actions_to_quantities(
            connection=connection,
            quantities=quantities,
            start_date=current_date,
            end_date=anchor_date,
        )

    quantities = _remove_zero_quantities(
        quantities
    )

    reconstruction_base = {
        "id": None,
        "date": first_date,
        "source": "transactions_from_inception",
        "note": (
            "Reconstructed from all imported broker transactions "
            "since account inception"
        ),
    }

    return (
        quantities,
        cash_value,
        reconstruction_base,
    )


def _reconstruct_from_snapshot(
    connection,
    account: dict,
    anchor_date: date,
) -> tuple[dict[int, float], float, dict]:
    """Reconstruct an account from its latest statement snapshot."""
    base_snapshot = _load_latest_statement_snapshot(
        connection=connection,
        account_id=int(account["id"]),
        anchor_date=anchor_date,
    )

    base_date = _normalize_date(
        base_snapshot["date"]
    )

    quantities = _load_snapshot_positions(
        connection=connection,
        snapshot_id=int(base_snapshot["id"]),
    )

    cash_value = float(
        base_snapshot["cash_value"]
        or 0.0
    )

    transactions = _load_transactions_between(
        connection=connection,
        account_id=int(account["id"]),
        start_date=base_date,
        end_date=anchor_date,
    )

    current_date = base_date

    for transaction in transactions:
        transaction_date = _normalize_date(
            transaction["booking_date"]
        )

        if transaction_date > current_date:
            _apply_corporate_actions_to_quantities(
                connection=connection,
                quantities=quantities,
                start_date=current_date,
                end_date=transaction_date,
            )

            current_date = transaction_date

        instrument_id = transaction.get(
            "instrument_id"
        )

        raw_quantity = transaction.get(
            "quantity"
        )

        if (
            instrument_id is not None
            and raw_quantity is not None
        ):
            instrument_id = int(
                instrument_id
            )

            quantities[instrument_id] = (
                quantities.get(
                    instrument_id,
                    0.0,
                )
                + float(raw_quantity)
            )

        amount = transaction.get(
            "amount"
        )

        if amount is not None:
            cash_value += float(
                amount
            )

    if current_date < anchor_date:
        _apply_corporate_actions_to_quantities(
            connection=connection,
            quantities=quantities,
            start_date=current_date,
            end_date=anchor_date,
        )

    quantities = _remove_zero_quantities(
        quantities
    )

    return (
        quantities,
        cash_value,
        base_snapshot,
    )


def _reconstruct_pre_transfer_account(
    connection,
    account: dict,
    anchor_date: date,
) -> tuple[dict[int, float], float, dict]:
    """Reconstruct the account immediately before the Baader transfer."""
    mode = ACCOUNT_RECONSTRUCTION_MODES.get(
        account["key"]
    )

    if mode is None:
        raise ValueError(
            f"No reconstruction mode is configured for "
            f"{account['key']}."
        )

    if mode == "transactions_from_inception":
        return _reconstruct_from_transactions(
            connection=connection,
            account=account,
            anchor_date=anchor_date,
        )

    if mode == "snapshot_anchor":
        return _reconstruct_from_snapshot(
            connection=connection,
            account=account,
            anchor_date=anchor_date,
        )

    raise ValueError(
        f"Unsupported reconstruction mode '{mode}' "
        f"for account {account['key']}."
    )


def _ensure_transfer_instruments(
    connection,
    statement: TransferStatement,
) -> dict[str, dict]:
    """Create and resolve instruments appearing in the transfer."""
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
        resolved = resolve_isins(
            [
                instrument["isin"]
                for instrument in unresolved
            ]
        )

        for instrument in unresolved:
            candidates = resolved.get(
                instrument["isin"],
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

            if ticker is None or exchange is None:
                continue

            update_instrument_mapping(
                connection=connection,
                instrument_id=int(
                    instrument["id"]
                ),
                figi=candidate.get(
                    "figi"
                ),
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

    return {
        position.isin: _load_instrument(
            connection=connection,
            isin=position.isin,
        )
        for position in statement.positions
    }


def _merge_transfer_positions(
    connection,
    base_quantities: dict[int, float],
    statement: TransferStatement,
) -> tuple[dict[int, float], dict[int, float]]:
    """Add exact Baader transfer quantities to existing holdings."""
    transfer_instruments = _ensure_transfer_instruments(
        connection=connection,
        statement=statement,
    )

    combined = dict(
        base_quantities
    )

    transfer_quantities = defaultdict(
        float
    )

    for position in statement.positions:
        instrument = transfer_instruments[
            position.isin
        ]

        instrument_id = int(
            instrument["id"]
        )

        transfer_quantity = float(
            position.quantity
        )

        transfer_quantities[
            instrument_id
        ] += transfer_quantity

        combined[
            instrument_id
        ] = (
            combined.get(
                instrument_id,
                0.0,
            )
            + transfer_quantity
        )

    return (
        combined,
        dict(transfer_quantities),
    )


def _validate_price_age(
    price_date: date,
    anchor_date: date,
    identifier: str,
) -> None:
    """Ensure a historical price is close enough to the anchor."""
    age = (
        anchor_date
        - price_date
    ).days

    if age < 0 or age > MAX_PRICE_AGE_DAYS:
        raise ValueError(
            f"Price for {identifier} is {age} days away "
            f"from {anchor_date}."
        )


def _load_symbol_history(
    symbol: str,
    anchor_date: date,
) -> dict:
    """Load the latest Yahoo price on or before an anchor."""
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

    except Exception as exc:
        raise ValueError(
            f"No Yahoo history for {symbol}."
        ) from exc

    if prices.empty:
        raise ValueError(
            f"No Yahoo history for {symbol}."
        )

    prices = prices.copy()

    prices["date"] = prices[
        "date"
    ].apply(
        _normalize_date
    )

    prices = prices[
        prices["date"] <= anchor_date
    ].sort_values(
        "date"
    )

    if prices.empty:
        raise ValueError(
            f"No Yahoo price for {symbol} "
            f"on or before {anchor_date}."
        )

    row = prices.iloc[-1]

    price_date = row[
        "date"
    ]

    _validate_price_age(
        price_date=price_date,
        anchor_date=anchor_date,
        identifier=symbol,
    )

    return {
        "price": float(
            row["price"]
        ),
        "price_date": price_date,
    }


def _load_symbol_current_price(
    symbol: str,
) -> float:
    """Load a current Yahoo price."""
    return float(
        get_latest_price(
            ticker=None,
            exchange=None,
            price_lookup_key=symbol,
        )
    )


def _test_explicit_symbol(
    symbol: str,
    anchor_date: date,
) -> dict:
    """Test historical and current Yahoo availability."""
    result = {
        "historical_ok": False,
        "historical_message": "",
        "current_ok": False,
        "current_message": "",
    }

    try:
        historical = _load_symbol_history(
            symbol=symbol,
            anchor_date=anchor_date,
        )

        result["historical_ok"] = True

        result["historical_message"] = (
            f"{historical['price_date']} "
            f"@ {historical['price']:.4f}"
        )

    except Exception as exc:
        result["historical_message"] = str(
            exc
        )

    try:
        current_price = _load_symbol_current_price(
            symbol=symbol,
        )

        result["current_ok"] = True

        result["current_message"] = (
            f"{current_price:.4f}"
        )

    except Exception as exc:
        result["current_message"] = str(
            exc
        )

    return result


def _test_normal_yahoo_mapping(
    instrument: dict,
    anchor_date: date,
) -> dict:
    """Test an instrument's normal Yahoo mapping."""
    result = {
        "symbol": None,
        "mapping_ok": False,
        "historical_ok": False,
        "historical_message": "",
        "current_ok": False,
        "current_message": "",
    }

    try:
        symbol = build_yahoo_symbol(
            ticker=instrument["ticker"],
            exchange=instrument["exchange"],
            price_lookup_key=instrument["price_lookup_key"],
        )

    except Exception as exc:
        message = str(
            exc
        )

        result["historical_message"] = message
        result["current_message"] = message

        return result

    result["symbol"] = symbol
    result["mapping_ok"] = True

    result.update(
        _test_explicit_symbol(
            symbol=symbol,
            anchor_date=anchor_date,
        )
    )

    return result


def _find_working_candidate(
    isin: str,
    anchor_date: date,
) -> tuple[dict | None, list[dict]]:
    """Find the first usable alternate Yahoo listing."""
    tested_candidates = []

    for candidate in YAHOO_SYMBOL_CANDIDATES.get(
        isin,
        [],
    ):
        tested = _test_explicit_symbol(
            symbol=candidate["symbol"],
            anchor_date=anchor_date,
        )

        row = {
            **candidate,
            **tested,
        }

        tested_candidates.append(
            row
        )

        if (
            tested["historical_ok"]
            and tested["current_ok"]
        ):
            return (
                row,
                tested_candidates,
            )

    return (
        None,
        tested_candidates,
    )


def _run_preflight(
    connection,
    instrument_ids: set[int],
    anchor_date: date,
) -> list[dict]:
    """Check pricing for every final account position."""
    results = []

    for instrument_id in sorted(
        instrument_ids
    ):
        instrument = _load_instrument_by_id(
            connection=connection,
            instrument_id=instrument_id,
        )

        row = {
            "instrument_id": instrument_id,
            "isin": instrument["isin"],
            "name": instrument["name"],
            "ticker": instrument["ticker"],
            "exchange": instrument["exchange"],
            "provider": str(
                instrument["price_provider"]
                or "yahoo"
            ).lower(),
            "mapping_status": str(
                instrument["mapping_status"]
                or "unresolved"
            ),
            "normal_symbol": None,
            "normal_historical_ok": False,
            "normal_historical_message": "",
            "normal_current_ok": False,
            "normal_current_message": "",
            "candidate": None,
            "candidate_tests": [],
            "manual_override": (
                instrument["isin"]
                in MIGRATION_PRICE_OVERRIDES
            ),
            "resolution": None,
            "blocking_issues": [],
        }

        if row["mapping_status"] not in {
            "auto_resolved",
            "confirmed",
        }:
            row["blocking_issues"].append(
                "UNRESOLVED_MAPPING"
            )

            results.append(
                row
            )

            continue

        if row["provider"] != "yahoo":
            row["blocking_issues"].append(
                f"NON_YAHOO_PROVIDER:{row['provider']}"
            )

            results.append(
                row
            )

            continue

        normal = _test_normal_yahoo_mapping(
            instrument=instrument,
            anchor_date=anchor_date,
        )

        row["normal_symbol"] = normal[
            "symbol"
        ]

        row["normal_historical_ok"] = normal[
            "historical_ok"
        ]

        row["normal_historical_message"] = normal[
            "historical_message"
        ]

        row["normal_current_ok"] = normal[
            "current_ok"
        ]

        row["normal_current_message"] = normal[
            "current_message"
        ]

        if (
            normal["mapping_ok"]
            and normal["historical_ok"]
            and normal["current_ok"]
        ):
            row["resolution"] = "normal"

            results.append(
                row
            )

            continue

        candidate, tests = _find_working_candidate(
            isin=instrument["isin"],
            anchor_date=anchor_date,
        )

        row["candidate_tests"] = tests

        if candidate is not None:
            row["candidate"] = candidate
            row["resolution"] = "candidate"

            results.append(
                row
            )

            continue

        if row["manual_override"]:
            row["resolution"] = "manual_override"

            results.append(
                row
            )

            continue

        if not normal["mapping_ok"]:
            row["blocking_issues"].append(
                "INVALID_YAHOO_MAPPING"
            )

        if not normal["historical_ok"]:
            row["blocking_issues"].append(
                "NO_HISTORICAL_YAHOO"
            )

        if not normal["current_ok"]:
            row["blocking_issues"].append(
                "NO_CURRENT_YAHOO"
            )

        results.append(
            row
        )

    return results


def _print_preflight_report(
    results: list[dict],
    anchor_date: date,
) -> None:
    """Print concise pricing preflight results."""
    print()
    print(
        "=" * 120
    )
    print(
        "SCALABLE MIGRATION PREFLIGHT"
    )
    print(
        f"Historical anchor: {anchor_date:%d.%m.%Y}"
    )
    print(
        "=" * 120
    )

    total = len(
        results
    )

    normal_count = sum(
        row["resolution"] == "normal"
        for row in results
    )

    candidate_count = sum(
        row["resolution"] == "candidate"
        for row in results
    )

    override_count = sum(
        row["resolution"] == "manual_override"
        for row in results
    )

    blocked = [
        row
        for row in results
        if row["blocking_issues"]
    ]

    print(
        f"Positions:                    {total}"
    )
    print(
        f"Normal Yahoo mapping:         {normal_count}"
    )
    print(
        f"Alternate Yahoo candidate:    {candidate_count}"
    )
    print(
        f"Migration-only override:      {override_count}"
    )
    print(
        f"Still unresolved/problematic: {len(blocked)}"
    )

    if blocked:
        print()
        print(
            "REMAINING PRICING PROBLEMS"
        )

        for row in blocked:
            print(
                f"{row['isin']} | "
                f"{', '.join(row['blocking_issues'])}"
            )


def _preflight_has_blocking_problems(
    results: list[dict],
) -> bool:
    """Return whether preflight found unresolved instruments."""
    return any(
        row["blocking_issues"]
        for row in results
    )


def _load_fx_rate(
    quote_currency: str,
    account_currency: str,
    anchor_date: date,
) -> dict:
    """Load an historical FX rate into account currency."""
    quote_currency = quote_currency.upper()
    account_currency = account_currency.upper()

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
        direct = _load_symbol_history(
            symbol=direct_symbol,
            anchor_date=anchor_date,
        )

        return {
            "rate": float(
                direct["price"]
            ),
            "price_date": direct["price_date"],
            "symbol": direct_symbol,
            "inverted": False,
        }

    except ValueError:
        pass

    reverse_symbol = (
        f"{account_currency}"
        f"{quote_currency}=X"
    )

    reverse = _load_symbol_history(
        symbol=reverse_symbol,
        anchor_date=anchor_date,
    )

    reverse_rate = float(
        reverse["price"]
    )

    if reverse_rate <= 0:
        raise ValueError(
            f"Invalid FX rate for {reverse_symbol}: "
            f"{reverse_rate}."
        )

    return {
        "rate": 1.0 / reverse_rate,
        "price_date": reverse["price_date"],
        "symbol": reverse_symbol,
        "inverted": True,
    }


def _convert_price(
    price: float,
    quote_currency: str,
    account_currency: str,
    price_date: date,
) -> dict:
    """Convert a price into account currency."""
    fx = _load_fx_rate(
        quote_currency=quote_currency,
        account_currency=account_currency,
        anchor_date=price_date,
    )

    return {
        "price": (
            float(price)
            * float(fx["rate"])
        ),
        "currency": account_currency,
        "fx_rate": float(
            fx["rate"]
        ),
        "fx_date": fx["price_date"],
        "fx_symbol": fx["symbol"],
        "fx_inverted": fx["inverted"],
    }


def _load_candidate_price(
    candidate: dict,
    anchor_date: date,
    account_currency: str,
) -> dict:
    """Load and convert an alternate Yahoo historical price."""
    historical = _load_symbol_history(
        symbol=candidate["symbol"],
        anchor_date=anchor_date,
    )

    yahoo_price = float(
        historical["price"]
    )

    historical_factor = float(
        candidate.get(
            "historical_price_factor",
            1.0,
        )
    )

    raw_price = (
        yahoo_price
        * historical_factor
    )

    converted = _convert_price(
        price=raw_price,
        quote_currency=candidate["quote_currency"],
        account_currency=account_currency,
        price_date=historical["price_date"],
    )

    source = (
        f"migration-candidate:"
        f"{candidate['symbol']}"
    )

    if historical_factor != 1.0:
        source += (
            f";historical-factor:"
            f"{historical_factor:g}"
        )

    if converted["fx_symbol"] is not None:
        source += (
            f";fx:{converted['fx_symbol']}"
        )

        if converted["fx_inverted"]:
            source += (
                ":inverted"
            )

    return {
        "price": converted["price"],
        "price_date": historical["price_date"],
        "currency": converted["currency"],
        "source": source,
        "quote_price": raw_price,
        "quote_currency": candidate["quote_currency"],
        "fx_rate": converted["fx_rate"],
        "fx_date": converted["fx_date"],
    }


def _load_override_price(
    instrument: dict,
    anchor_date: date,
    account_currency: str,
) -> dict:
    """Load a migration-only pricing override."""
    override = MIGRATION_PRICE_OVERRIDES[
        instrument["isin"]
    ]

    quote_currency = str(
        override["quote_currency"]
    ).upper()

    if "fixed_price" in override:
        raw_price = float(
            override["fixed_price"]
        )

        price_date = override[
            "price_date"
        ]

        source = str(
            override["source"]
        )

    else:
        symbol = str(
            override["symbol"]
        )

        historical = _load_symbol_history(
            symbol=symbol,
            anchor_date=anchor_date,
        )

        raw_price = historical[
            "price"
        ]

        price_date = historical[
            "price_date"
        ]

        source = (
            f"migration:{symbol}"
        )

    converted = _convert_price(
        price=raw_price,
        quote_currency=quote_currency,
        account_currency=account_currency,
        price_date=price_date,
    )

    if converted["fx_symbol"] is not None:
        source += (
            f";fx:{converted['fx_symbol']}"
        )

        if converted["fx_inverted"]:
            source += (
                ":inverted"
            )

    return {
        "price": converted["price"],
        "price_date": price_date,
        "currency": converted["currency"],
        "source": source,
        "quote_price": raw_price,
        "quote_currency": quote_currency,
        "fx_rate": converted["fx_rate"],
        "fx_date": converted["fx_date"],
    }


def _load_cached_suitable_price(
    connection,
    instrument_id: int,
    anchor_date: date,
) -> dict | None:
    """Load a cached price sufficiently close to the anchor."""
    price = load_cached_price_on_or_before(
        connection=connection,
        instrument_id=instrument_id,
        target_date=anchor_date,
    )

    if price is None:
        return None

    price_date = _normalize_date(
        price["price_date"]
    )

    age = (
        anchor_date
        - price_date
    ).days

    if age < 0 or age > MAX_PRICE_AGE_DAYS:
        return None

    return {
        **dict(price),
        "price_date": price_date,
    }


def _fetch_normal_price(
    connection,
    instrument: dict,
    anchor_date: date,
) -> dict:
    """Fetch and cache normal Yahoo history."""
    start_date = (
        anchor_date
        - timedelta(
            days=MAX_PRICE_AGE_DAYS
        )
    )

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

    price = _load_cached_suitable_price(
        connection=connection,
        instrument_id=int(
            instrument["id"]
        ),
        anchor_date=anchor_date,
    )

    if price is None:
        raise ValueError(
            f"No historical price for "
            f"{instrument['isin']}."
        )

    return price


def _price_instrument(
    connection,
    instrument: dict,
    preflight: dict,
    anchor_date: date,
    account_currency: str,
) -> dict:
    """Load a migration price for one instrument."""
    resolution = preflight[
        "resolution"
    ]

    if resolution == "candidate":
        return _load_candidate_price(
            candidate=preflight["candidate"],
            anchor_date=anchor_date,
            account_currency=account_currency,
        )

    if resolution == "manual_override":
        return _load_override_price(
            instrument=instrument,
            anchor_date=anchor_date,
            account_currency=account_currency,
        )

    if resolution != "normal":
        raise ValueError(
            f"No pricing resolution for "
            f"{instrument['isin']}."
        )

    cached = _load_cached_suitable_price(
        connection=connection,
        instrument_id=int(
            instrument["id"]
        ),
        anchor_date=anchor_date,
    )

    if cached is not None:
        return cached

    return _fetch_normal_price(
        connection=connection,
        instrument=instrument,
        anchor_date=anchor_date,
    )


def _quantity_provenance(
    existing_quantity: float,
    transfer_quantity: float,
) -> str:
    """Classify where a migration quantity came from."""
    has_existing = (
        abs(existing_quantity)
        > QUANTITY_EPSILON
    )

    has_transfer = (
        abs(transfer_quantity)
        > QUANTITY_EPSILON
    )

    if has_existing and has_transfer:
        return "mixed"

    if has_existing:
        return "transaction_derived"

    if has_transfer:
        return "transfer_exact"

    return "unknown"


def _future_split_diagnostic(
    isin: str,
    anchor_date: date,
) -> tuple[float, list[str]]:
    """
    Return known post-anchor split multiplier and descriptions.

    This is diagnostic only and does not modify the migration quantity.
    """
    actions = get_corporate_actions(
        isin=isin,
        start_date=anchor_date,
        end_date=None,
    )

    multiplier = 1.0
    descriptions = []

    for action in actions:
        if action["type"] != "split":
            continue

        ratio = float(
            action["ratio"]
        )

        multiplier *= ratio

        descriptions.append(
            f"{action['date']}: {ratio:g}:1"
        )

    return (
        multiplier,
        descriptions,
    )


def _prepare_full_snapshot_positions(
    connection,
    account: dict,
    quantities: dict[int, float],
    transfer_quantities: dict[int, float],
    preflight_results: list[dict],
    anchor_date: date,
    account_currency: str,
) -> list[dict]:
    """Value and annotate every reconstructed account position."""
    preflight_by_id = {
        row["instrument_id"]: row
        for row in preflight_results
    }

    quantity_transaction_counts = (
        _count_quantity_transactions_through(
            connection=connection,
            account_id=int(
                account["id"]
            ),
            end_date=anchor_date,
        )
    )

    positions = []

    for instrument_id, quantity in sorted(
        quantities.items()
    ):
        instrument = _load_instrument_by_id(
            connection=connection,
            instrument_id=instrument_id,
        )

        price = _price_instrument(
            connection=connection,
            instrument=instrument,
            preflight=preflight_by_id[
                instrument_id
            ],
            anchor_date=anchor_date,
            account_currency=account_currency,
        )

        unit_price = float(
            price["price"]
        )

        transfer_quantity = float(
            transfer_quantities.get(
                instrument_id,
                0.0,
            )
        )

        existing_quantity = (
            quantity
            - transfer_quantity
        )

        quantity_transaction_count = (
            quantity_transaction_counts.get(
                instrument_id,
                0,
            )
        )

        estimated_rounding_bound = (
            quantity_transaction_count
            * TRANSACTION_QUANTITY_HALF_STEP
        )

        provenance = _quantity_provenance(
            existing_quantity=existing_quantity,
            transfer_quantity=transfer_quantity,
        )

        (
            future_split_multiplier,
            future_splits,
        ) = _future_split_diagnostic(
            isin=instrument["isin"],
            anchor_date=anchor_date,
        )

        positions.append(
            {
                "instrument_id": instrument_id,
                "isin": instrument["isin"],
                "name": instrument["name"],
                "quantity": quantity,
                "existing_quantity": existing_quantity,
                "transfer_quantity": transfer_quantity,
                "quantity_provenance": provenance,
                "quantity_transaction_count": quantity_transaction_count,
                "estimated_rounding_bound": estimated_rounding_bound,
                "future_split_multiplier": future_split_multiplier,
                "future_splits": future_splits,
                "statement_price": unit_price,
                "market_value": (
                    quantity
                    * unit_price
                ),
                "currency": price.get(
                    "currency",
                    account_currency,
                ),
                "price_date": price["price_date"],
                "price_source": price.get(
                    "source",
                    "yahoo",
                ),
                "quote_price": price.get(
                    "quote_price"
                ),
                "quote_currency": price.get(
                    "quote_currency"
                ),
                "fx_rate": price.get(
                    "fx_rate"
                ),
                "fx_date": price.get(
                    "fx_date"
                ),
            }
        )

    return positions


def _print_quantity_reconciliation_report(
    positions: list[dict],
) -> None:
    """Print quantity provenance and rounding diagnostics."""
    print()
    print(
        "=" * 120
    )
    print(
        "QUANTITY RECONCILIATION NOTES"
    )
    print(
        "=" * 120
    )

    print(
        "Baader transfer quantities are treated as exact."
    )

    print(
        "Pre-existing scalable_broker quantities are reconstructed "
        "from monthly transaction movements."
    )

    print(
        "The monthly documents observed so far report transaction "
        f"quantities to {TRANSACTION_QUANTITY_DECIMAL_PLACES} decimal places."
    )

    print(
        "The rounding ranges below are diagnostics only. "
        "They do not alter the stored migration quantities."
    )

    print()

    uncertain_positions = [
        position
        for position in positions
        if (
            position[
                "quantity_transaction_count"
            ] > 0
        )
    ]

    if not uncertain_positions:
        print(
            "No transaction-derived quantities in this migration."
        )

        return

    for position in uncertain_positions:
        print(
            f"{position['isin']} | "
            f"{position['quantity_provenance']} | "
            f"existing={position['existing_quantity']:.6f} | "
            f"transfer={position['transfer_quantity']:.6f} | "
            f"total={position['quantity']:.6f}"
        )

        print(
            f"  quantity transactions: "
            f"{position['quantity_transaction_count']}"
        )

        print(
            f"  estimated pre-split rounding bound: "
            f"±{position['estimated_rounding_bound']:.6f} shares"
        )

        if (
            position[
                "future_split_multiplier"
            ] != 1.0
        ):
            amplified_bound = (
                position[
                    "estimated_rounding_bound"
                ]
                * position[
                    "future_split_multiplier"
                ]
            )

            print(
                f"  known later split(s): "
                f"{', '.join(position['future_splits'])}"
            )

            print(
                f"  equivalent post-split rounding bound: "
                f"±{amplified_bound:.6f} shares"
            )

        print()


def _print_reconstruction_report(
    account: dict,
    reconstruction_base: dict,
    cash_value: float,
    positions: list[dict],
    anchor_date: date,
) -> None:
    """Print the complete reconstructed account state."""
    securities_value = sum(
        position["market_value"]
        for position in positions
    )

    total_value = (
        securities_value
        + cash_value
    )

    account_currency = str(
        account["currency"]
        or "EUR"
    )

    print()
    print(
        "=" * 120
    )
    print(
        "FULL ACCOUNT MIGRATION VALUATION"
    )
    print(
        "=" * 120
    )

    print(
        f"Account:               "
        f"{account['key']}"
    )

    print(
        f"Reconstruction base:   "
        f"{reconstruction_base['source']}"
    )

    print(
        f"Reconstruction start:  "
        f"{reconstruction_base['date']}"
    )

    print(
        f"Migration anchor:      "
        f"{anchor_date}"
    )

    print(
        f"Positions:             "
        f"{len(positions)}"
    )

    print(
        f"Securities value:      "
        f"{securities_value:,.2f} "
        f"{account_currency}"
    )

    print(
        f"Cash value:            "
        f"{cash_value:,.2f} "
        f"{account_currency}"
    )

    print(
        f"Total account value:   "
        f"{total_value:,.2f} "
        f"{account_currency}"
    )

    print()
    print(
        "POSITIONS"
    )
    print()

    for position in positions:
        print(
            f"{position['isin']} | "
            f"existing={position['existing_quantity']:>10.4f} | "
            f"transfer={position['transfer_quantity']:>10.4f} | "
            f"total={position['quantity']:>10.4f} | "
            f"price={position['statement_price']:>11.4f} | "
            f"value={position['market_value']:>11.2f} | "
            f"{position['quantity_provenance']} | "
            f"{position['price_source']} | "
            f"{position['name']}"
        )

        if position["quote_currency"] is not None:
            print(
                f"  source quote: "
                f"{position['quote_price']:.4f} "
                f"{position['quote_currency']} | "
                f"FX: {position['fx_rate']:.8f} | "
                f"FX date: {position['fx_date']}"
            )

    _print_quantity_reconciliation_report(
        positions=positions,
    )


def _existing_snapshot_id(
    connection,
    account_id: int,
    anchor_date: date,
) -> int | None:
    """Return an existing reconstructed snapshot ID."""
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
            "date": anchor_date.isoformat(),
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
    """Delete an existing reconstructed snapshot."""
    snapshot_fk = _get_snapshot_position_fk_column(
        connection
    )

    connection.execute(
        text(
            f"""
            DELETE FROM broker_snapshot_positions
            WHERE {snapshot_fk} = :snapshot_id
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
    account: dict,
    anchor_date: date,
    cash_value: float,
    positions: list[dict],
    reconstruction_base: dict,
) -> int:
    """Insert the reconstructed full-account migration snapshot."""
    securities_value = sum(
        position["market_value"]
        for position in positions
    )

    total_value = (
        securities_value
        + cash_value
    )

    note = (
        f"{SNAPSHOT_NOTE}; "
        f"reconstruction={reconstruction_base['source']}; "
        f"start={reconstruction_base['date']}; "
        f"transaction_quantity_precision="
        f"{TRANSACTION_QUANTITY_DECIMAL_PLACES}dp"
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
                :cash_value,
                :total_value,
                :source,
                :note
            )
            """
        ),
        {
            "account_id": int(
                account["id"]
            ),
            "date": anchor_date.isoformat(),
            "securities_value": securities_value,
            "cash_value": cash_value,
            "total_value": total_value,
            "source": SNAPSHOT_SOURCE,
            "note": note,
        },
    )

    if result.lastrowid is None:
        raise RuntimeError(
            "Unable to create reconstructed snapshot."
        )

    snapshot_id = int(
        result.lastrowid
    )

    snapshot_fk = _get_snapshot_position_fk_column(
        connection
    )

    for position in positions:
        connection.execute(
            text(
                f"""
                INSERT INTO broker_snapshot_positions (
                    {snapshot_fk},
                    instrument_id,
                    quantity,
                    statement_price,
                    market_value,
                    currency
                )
                VALUES (
                    :snapshot_id,
                    :instrument_id,
                    :quantity,
                    :statement_price,
                    :market_value,
                    :currency
                )
                """
            ),
            {
                "snapshot_id": snapshot_id,
                "instrument_id": position[
                    "instrument_id"
                ],
                "quantity": position[
                    "quantity"
                ],
                "statement_price": position[
                    "statement_price"
                ],
                "market_value": position[
                    "market_value"
                ],
                "currency": position[
                    "currency"
                ],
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
    """Build a complete Scalable/Baader migration snapshot."""
    statement = extract_transfer_statement(
        pdf_path
    )

    effective_anchor_date = (
        anchor_date
        or statement.transfer_date
    )

    connection = engine.connect()
    transaction = connection.begin()

    try:
        account = _load_account(
            connection=connection,
            account_key=account_key,
        )

        (
            base_quantities,
            cash_value,
            reconstruction_base,
        ) = _reconstruct_pre_transfer_account(
            connection=connection,
            account=account,
            anchor_date=effective_anchor_date,
        )

        (
            combined_quantities,
            transfer_quantities,
        ) = _merge_transfer_positions(
            connection=connection,
            base_quantities=base_quantities,
            statement=statement,
        )

        preflight = _run_preflight(
            connection=connection,
            instrument_ids=set(
                combined_quantities
            ),
            anchor_date=effective_anchor_date,
        )

        _print_preflight_report(
            results=preflight,
            anchor_date=effective_anchor_date,
        )

        if _preflight_has_blocking_problems(
            preflight
        ):
            transaction.rollback()

            print()
            print(
                "Migration stopped. "
                "No database changes were persisted."
            )

            return

        account_currency = str(
            account["currency"]
            or "EUR"
        )

        positions = _prepare_full_snapshot_positions(
            connection=connection,
            account=account,
            quantities=combined_quantities,
            transfer_quantities=transfer_quantities,
            preflight_results=preflight,
            anchor_date=effective_anchor_date,
            account_currency=account_currency,
        )

        _print_reconstruction_report(
            account=account,
            reconstruction_base=reconstruction_base,
            cash_value=cash_value,
            positions=positions,
            anchor_date=effective_anchor_date,
        )

        existing_snapshot_id = _existing_snapshot_id(
            connection=connection,
            account_id=int(
                account["id"]
            ),
            anchor_date=effective_anchor_date,
        )

        if not apply:
            transaction.rollback()

            print()
            print(
                "Dry run only. "
                "All database changes were rolled back."
            )

            return

        if existing_snapshot_id is not None:
            if not replace:
                raise ValueError(
                    "A reconstructed snapshot already exists "
                    "for this account/date. Use --replace."
                )

            _delete_snapshot(
                connection=connection,
                snapshot_id=existing_snapshot_id,
            )

        snapshot_id = _insert_snapshot(
            connection=connection,
            account=account,
            anchor_date=effective_anchor_date,
            cash_value=cash_value,
            positions=positions,
            reconstruction_base=reconstruction_base,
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
    """Parse a YYYY-MM-DD command-line date."""
    return date.fromisoformat(
        value
    )


def main() -> None:
    """Run the migration CLI."""
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "pdf",
        type=Path,
        help="Path to the Baader transfer PDF.",
    )

    parser.add_argument(
        "--account",
        required=True,
        help="Destination account key.",
    )

    parser.add_argument(
        "--anchor-date",
        type=_parse_iso_date,
        default=None,
        help="Optional YYYY-MM-DD migration anchor.",
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist the reconstructed snapshot.",
    )

    parser.add_argument(
        "--replace",
        action="store_true",
        help=(
            "Replace an existing reconstructed snapshot "
            "for the same account/date."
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