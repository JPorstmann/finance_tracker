from finance_tracker.import_errors import (
    count_open_import_errors,
    load_open_import_errors,
    load_recent_resolved_import_errors,
)


def main() -> None:
    """Print statement import-error status."""
    open_count = count_open_import_errors()
    open_errors = load_open_import_errors()
    resolved = load_recent_resolved_import_errors()

    print("Import Error Queue")
    print("==================")
    print(f"Open errors:       {open_count}")
    print(f"Recently resolved: {len(resolved)}")

    for row in open_errors.itertuples(index=False):
        print()
        print(f"{row.account_name} | {row.filename}")
        print(f"  Extractor: {row.extractor}")
        print(f"  Error:     {row.error_type}: {row.error_message}")
        print(f"  Attempts:  {row.occurrence_count}")


if __name__ == "__main__":
    main()
