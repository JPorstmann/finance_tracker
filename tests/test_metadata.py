import json

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.sync import sync_instrument_metadata


def main() -> None:
    """Fetch and display cached Yahoo instrument metadata."""
    refreshed = sync_instrument_metadata()

    print(f"Metadata refreshed: {refreshed}")
    print()

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    instruments.name,
                    instrument_metadata.yahoo_symbol,
                    instrument_metadata.quote_type,
                    instrument_metadata.category,
                    instrument_metadata.primary_asset_class,
                    instrument_metadata.asset_classes_json,
                    instrument_metadata.metadata_status
                FROM instruments
                LEFT JOIN instrument_metadata
                    ON instrument_metadata.instrument_id = instruments.id
                ORDER BY instruments.name
                """
            )
        ).mappings().all()

    for row in rows:
        asset_classes = json.loads(
            row["asset_classes_json"] or "{}"
        )

        print(row["name"])
        print(f"  Yahoo:    {row['yahoo_symbol']}")
        print(f"  Type:     {row['quote_type']}")
        print(f"  Category: {row['category']}")
        print(f"  Primary:  {row['primary_asset_class']}")
        print(f"  Assets:   {asset_classes}")
        print(f"  Status:   {row['metadata_status']}")
        print()


if __name__ == "__main__":
    main()