from finance_tracker.market_data.deka import parse_price_csv, lookup_price


def main() -> None:
    """Run a minimal parser test against representative Deka CSV data."""
    csv_text = """Name;ISIN;Ausgabepreis;Rücknahmepreis;Whrg.;Datum
Deka-BasisAnlage offensiv;DE000DK2CFT3;320,030;304,790;EUR;23.10.2026
"""

    table = parse_price_csv(csv_text)
    result = lookup_price(
        price_table=table,
        isin="DE000DK2CFT3",
    )

    assert result is not None
    assert result["price"] == 304.79
    assert result["currency"] == "EUR"

    print(result)


if __name__ == "__main__":
    main()
