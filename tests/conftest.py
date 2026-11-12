from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

import finance_tracker.broker_analytics as broker_analytics
import finance_tracker.holdings as holdings


@pytest.fixture()
def accounting_engine(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """Create an isolated SQLite database for accounting regression tests."""
    db_path = tmp_path / "accounting_test.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE institutions (
                    id INTEGER PRIMARY KEY,
                    key TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    bic TEXT
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE accounts (
                    id INTEGER PRIMARY KEY,
                    key TEXT NOT NULL UNIQUE,
                    institution_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    account_type TEXT NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'EUR',
                    iban TEXT UNIQUE,
                    card_number TEXT,
                    raw_folder TEXT NOT NULL UNIQUE,
                    extractor TEXT NOT NULL,
                    quarterly_folder TEXT,
                    quarterly_extractor TEXT,
                    FOREIGN KEY(institution_id) REFERENCES institutions(id)
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE source_files (
                    id INTEGER PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    filename TEXT NOT NULL,
                    sha256 TEXT NOT NULL UNIQUE,
                    imported_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(account_id) REFERENCES accounts(id)
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE instruments (
                    id INTEGER PRIMARY KEY,
                    isin TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    instrument_type TEXT,
                    currency TEXT,
                    ticker TEXT,
                    exchange TEXT,
                    price_lookup_key TEXT,
                    figi TEXT,
                    mic_code TEXT,
                    price_provider TEXT,
                    mapping_status TEXT NOT NULL DEFAULT 'unresolved'
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE broker_transactions (
                    id INTEGER PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    source_file_id INTEGER NOT NULL,
                    instrument_id INTEGER,
                    booking_date DATE NOT NULL,
                    value_date DATE,
                    transaction_type TEXT NOT NULL,
                    description TEXT,
                    quantity REAL,
                    amount REAL NOT NULL,
                    fees REAL,
                    transaction_subtype TEXT,
                    raw_detail TEXT,
                    parse_status TEXT NOT NULL DEFAULT 'parsed',
                    parse_message TEXT,
                    FOREIGN KEY(account_id) REFERENCES accounts(id),
                    FOREIGN KEY(source_file_id) REFERENCES source_files(id),
                    FOREIGN KEY(instrument_id) REFERENCES instruments(id)
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE broker_snapshots (
                    id INTEGER PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    source_file_id INTEGER,
                    date DATE NOT NULL,
                    securities_value REAL,
                    cash_value REAL,
                    total_value REAL NOT NULL,
                    source TEXT NOT NULL,
                    note TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(account_id) REFERENCES accounts(id),
                    FOREIGN KEY(source_file_id) REFERENCES source_files(id)
                )
                """
            )
        )

        connection.execute(
            text(
                """
                INSERT INTO institutions (id, key, name)
                VALUES (1, 'test_broker', 'Test Broker')
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO accounts (
                    id,
                    key,
                    institution_id,
                    name,
                    account_type,
                    currency,
                    raw_folder,
                    extractor
                )
                VALUES (
                    1,
                    'test_account',
                    1,
                    'Synthetic Broker Account',
                    'broker',
                    'EUR',
                    'data/raw/test_account',
                    'scalable'
                )
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO source_files (
                    id,
                    account_id,
                    filename,
                    sha256
                )
                VALUES (
                    1,
                    1,
                    'synthetic.pdf',
                    'synthetic-hash'
                )
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO instruments (
                    id,
                    isin,
                    name,
                    instrument_type,
                    currency
                )
                VALUES (
                    1,
                    'TEST00000001',
                    'Synthetic Equity',
                    'stock',
                    'EUR'
                )
                """
            )
        )

    monkeypatch.setattr(holdings, "engine", engine)
    monkeypatch.setattr(broker_analytics, "engine", engine)

    yield engine

    engine.dispose()


def insert_broker_transaction(
    engine: Engine,
    *,
    booking_date: str,
    transaction_type: str,
    amount: float,
    quantity: float | None = None,
    instrument_id: int | None = None,
    subtype: str | None = None,
    fees: float | None = None,
) -> None:
    """Insert one synthetic broker transaction."""
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO broker_transactions (
                    account_id,
                    source_file_id,
                    instrument_id,
                    booking_date,
                    transaction_type,
                    transaction_subtype,
                    description,
                    quantity,
                    amount,
                    fees,
                    parse_status
                )
                VALUES (
                    1,
                    1,
                    :instrument_id,
                    :booking_date,
                    :transaction_type,
                    :transaction_subtype,
                    'Synthetic transaction',
                    :quantity,
                    :amount,
                    :fees,
                    'parsed'
                )
                """
            ),
            {
                "instrument_id": instrument_id,
                "booking_date": booking_date,
                "transaction_type": transaction_type,
                "transaction_subtype": subtype,
                "quantity": quantity,
                "amount": amount,
                "fees": fees,
            },
        )
