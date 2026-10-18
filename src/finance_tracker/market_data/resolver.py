from sqlalchemy.engine import Connection

from finance_tracker.instruments import (
    load_unresolved_instruments,
    update_instrument_mapping,
)
from finance_tracker.market_data.openfigi import resolve_isins


YAHOO_SYMBOL_OVERRIDES = {
    "JE00BN2CJ301": "WGLD.PA",
}


def resolve_unmapped_instruments(
    connection: Connection,
) -> int:
    """
    Resolve unresolved instruments using OpenFIGI.

    Args:
        connection: Active database connection.

    Returns:
        Number of instruments successfully resolved.
    """
    instruments = load_unresolved_instruments(connection)

    if not instruments:
        return 0

    isins = [
        instrument["isin"]
        for instrument in instruments
    ]

    resolved = resolve_isins(isins)

    resolved_count = 0

    for instrument in instruments:
        isin = instrument["isin"]
        candidates = resolved.get(isin, [])

        if len(candidates) != 1:
            continue

        candidate = candidates[0]

        ticker = candidate.get("ticker")
        exchange = candidate.get("exchCode")
        figi = candidate.get("figi")

        if ticker is None or exchange is None:
            continue

        update_instrument_mapping(
            connection=connection,
            instrument_id=instrument["id"],
            figi=figi,
            ticker=ticker,
            exchange=exchange,
            mic_code=None,
            currency="EUR",
            price_provider="yahoo",
            price_lookup_key=YAHOO_SYMBOL_OVERRIDES.get(isin),
            mapping_status="auto_resolved",
        )

        resolved_count += 1

    return resolved_count