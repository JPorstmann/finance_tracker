from typing import Sequence

from sqlalchemy import text, RowMapping
from sqlalchemy.engine import Connection


def get_or_create_instrument(
    connection: Connection,
    isin: str,
    name: str,
) -> int:
    """
    Return the database ID of an instrument, creating it if necessary.

    Args:
        connection: Active database connection.
        isin: Instrument ISIN.
        name: Instrument name from the broker statement.

    Returns:
        Database ID of the instrument.
    """
    instrument_id = connection.execute(
        text(
            """
            SELECT id
            FROM instruments
            WHERE isin = :isin
            """
        ),
        {"isin": isin},
    ).scalar_one_or_none()

    if instrument_id is not None:
        return instrument_id

    result = connection.execute(
        text(
            """
            INSERT INTO instruments (
                isin,
                name
            )
            VALUES (
                :isin,
                :name
            )
            """
        ),
        {
            "isin": isin,
            "name": name,
        },
    )

    if result.lastrowid is None:
        raise RuntimeError(f"Unable to create instrument for ISIN {isin}")

    return int(result.lastrowid)


def load_unresolved_instruments(connection: Connection) -> Sequence[RowMapping]:
    """
    Load instruments requiring market-data resolution.

    Args:
        connection: Active database connection.

    Returns:
        Instruments without a resolved market-data mapping.
    """
    return connection.execute(
        text(
            """
            SELECT
                id,
                isin,
                name,
                instrument_type,
                currency
            FROM instruments
            WHERE mapping_status IN ('unresolved', 'ambiguous')
            ORDER BY name
            """
        )
    ).mappings().all()

def update_instrument_mapping(
    connection: Connection,
    instrument_id: int,
    figi: str | None,
    ticker: str | None,
    exchange: str | None,
    mic_code: str | None,
    currency: str | None,
    price_provider: str,
    price_lookup_key: str | None,
    mapping_status: str,
) -> None:
    """
    Store a resolved market-data mapping for an instrument.

    Args:
        connection: Active database connection.
        instrument_id: Database instrument ID.
        figi: Resolved FIGI if available.
        ticker: Market ticker.
        exchange: Exchange identifier or name.
        mic_code: Market Identifier Code if available.
        currency: Trading currency.
        price_provider: Market-data provider name.
        price_lookup_key: Provider-specific price identifier.
        mapping_status: Resolution status.
    """
    valid_statuses = {
        "auto_resolved",
        "confirmed",
        "ambiguous",
    }

    if mapping_status not in valid_statuses:
        raise ValueError(
            f"Invalid mapping status: {mapping_status}"
        )

    connection.execute(
        text(
            """
            UPDATE instruments
            SET
                figi = :figi,
                ticker = :ticker,
                exchange = :exchange,
                mic_code = :mic_code,
                currency = COALESCE(:currency, currency),
                price_provider = :price_provider,
                price_lookup_key = :price_lookup_key,
                mapping_status = :mapping_status
            WHERE id = :instrument_id
            """
        ),
        {
            "instrument_id": instrument_id,
            "figi": figi,
            "ticker": ticker,
            "exchange": exchange,
            "mic_code": mic_code,
            "currency": currency,
            "price_provider": price_provider,
            "price_lookup_key": price_lookup_key,
            "mapping_status": mapping_status,
        },
    )