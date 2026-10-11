from finance_tracker.queries import load_transfer_flows


if __name__ == "__main__":
    print("All confirmed transfers:")
    print(load_transfer_flows())

    print("\nOctober 2026:")
    print(
        load_transfer_flows(
            start_date="2026-10-01",
            end_date="2026-10-31",
        )
    )