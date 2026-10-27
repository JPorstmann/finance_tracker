from __future__ import annotations

from sqlalchemy import text

from finance_tracker.db import engine


YAHOO_OVERRIDES = {
    "IE00B4ND3602": {
        "price_lookup_key": "EGLN.L",
        "currency": "EUR",
    },
}


def main() -> None:
    """Persist confirmed Yahoo symbol overrides."""
    with engine.begin() as connection:
        for isin, override in YAHOO_OVERRIDES.items():
            instrument = connection.execute(
                text(
                    """
                    SELECT
                        id,
                        name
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
                    f"Instrument not found: {isin}"
                )

            instrument_id = int(
                instrument["id"]
            )

            connection.execute(
                text(
                    """
                    UPDATE instruments
                    SET
                        price_lookup_key =
                            :price_lookup_key,
                        currency =
                            :currency,
                        price_provider =
                            'yahoo',
                        mapping_status =
                            'confirmed'
                    WHERE id =
                        :instrument_id
                    """
                ),
                {
                    "instrument_id": (
                        instrument_id
                    ),
                    "price_lookup_key": (
                        override[
                            "price_lookup_key"
                        ]
                    ),
                    "currency": override[
                        "currency"
                    ],
                },
            )

            connection.execute(
                text(
                    """
                    DELETE FROM security_prices
                    WHERE instrument_id =
                        :instrument_id
                      AND source =
                        'yahoo'
                    """
                ),
                {
                    "instrument_id": (
                        instrument_id
                    ),
                },
            )

            connection.execute(
                text(
                    """
                    DELETE FROM instrument_metadata
                    WHERE instrument_id =
                        :instrument_id
                    """
                ),
                {
                    "instrument_id": (
                        instrument_id
                    ),
                },
            )

            print(
                f"{isin} | "
                f"{instrument['name']} | "
                f"Yahoo -> "
                f"{override['price_lookup_key']}"
            )


if __name__ == "__main__":
    main()