import os
from pathlib import Path
from sqlalchemy import create_engine, text

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "finance.db"

DB_URL = os.getenv("FINANCE_DB_URL", f"sqlite:///{DEFAULT_DB_PATH.as_posix()}")
engine = create_engine(DB_URL)


def init_db() -> None:
    """
    Create the database tables required by the finance tracker.

    The function is safe to run multiple times because all tables are created
    with IF NOT EXISTS.
    """
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS institutions (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                bic TEXT
            )
        """))

        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                institution_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                account_type TEXT NOT NULL,
                currency TEXT NOT NULL DEFAULT 'EUR',
                iban TEXT UNIQUE,
                card_number TEXT,
                extractor TEXT NOT NULL,
                raw_folder TEXT NOT NULL UNIQUE,

                FOREIGN KEY(institution_id) REFERENCES institutions(id)
            )
        """))

        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS source_files (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE,
                imported_at DATETIME DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY(account_id) REFERENCES accounts(id)
            )
        """))

        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                source_file_id INTEGER NOT NULL,
                date DATE NOT NULL,
                description TEXT,
                amount REAL NOT NULL,
                counterparty_iban TEXT,
                counterparty_card_number TEXT,
                counterparty_reference TEXT,
            
                FOREIGN KEY(account_id) REFERENCES accounts(id),
                FOREIGN KEY(source_file_id) REFERENCES source_files(id)
            )
        """))

        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS account_snapshots (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                source_file_id INTEGER NOT NULL,
                date DATE NOT NULL,
                value REAL NOT NULL,

                FOREIGN KEY(account_id) REFERENCES accounts(id),
                FOREIGN KEY(source_file_id) REFERENCES source_files(id)
            )
        """))

        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS transfers (
                id INTEGER PRIMARY KEY,
                source_transaction_id INTEGER NOT NULL,
                destination_transaction_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                confidence REAL NOT NULL,
                match_method TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY(source_transaction_id) REFERENCES transactions(id),
                FOREIGN KEY(destination_transaction_id) REFERENCES transactions(id),

                UNIQUE(source_transaction_id, destination_transaction_id),

                CHECK(status IN ('pending', 'confirmed', 'rejected'))
            )
        """))