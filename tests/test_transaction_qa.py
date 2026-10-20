from finance_tracker.broker_transaction_qa import (
    load_broker_transaction_qa_queue,
    load_recent_manual_reviews,
)


def main() -> None:
    """Print broker transaction QA status."""
    queue = load_broker_transaction_qa_queue()
    reviewed = load_recent_manual_reviews()

    print("Broker transaction QA")
    print("=====================")
    print(f"Open reviews: {len(queue)}")
    print(f"Recent manual reviews: {len(reviewed)}")

    if queue.empty:
        print("No broker transactions require review.")
        return

    print()

    for row in queue.itertuples(index=False):
        print(
            f"{row.id} | {row.booking_date.date()} | "
            f"{row.account_name} | {row.parse_status} | "
            f"{row.transaction_type} | {row.description}"
        )

        if row.parse_message:
            print(f"  {row.parse_message}")


if __name__ == "__main__":
    main()
