import os
from sqlalchemy import create_engine, text

DB_URL = os.getenv("FINANCE_DB_URL", "sqlite:///data/finance.db")

# Shared database engine for the application.
engine = create_engine(DB_URL)


def init_db():
    """
    Create the database tables required by the finance tracker.

    The function is safe to run multiple times because all tables are created
    with IF NOT EXISTS.
    """
    with engine.begin() as con:

        # Financial institutions such as banks or brokers.
        con.execute(text("""
            CREATE TABLE IF NOT EXISTS institutions (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                bic TEXT
            )
        """))

        # Individual accounts belonging to an institution.
        con.execute(text("""
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                institution_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                account_type TEXT NOT NULL,
                currency TEXT NOT NULL DEFAULT 'EUR',
                iban TEXT UNIQUE,
                extractor TEXT NOT NULL,
                raw_folder TEXT NOT NULL UNIQUE,
                FOREIGN KEY(institution_id) REFERENCES institutions(id)
            )
        """))

        # Tracks imported source files and prevents duplicate imports.
        con.execute(text("""
            CREATE TABLE IF NOT EXISTS source_files (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE,
                imported_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(account_id) REFERENCES accounts(id)
            )
        """))

        # Individual account transactions.
        con.execute(text("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                source_file_id INTEGER NOT NULL,
                date DATE NOT NULL,
                description TEXT,
                amount REAL NOT NULL,
                FOREIGN KEY(account_id) REFERENCES accounts(id),
                FOREIGN KEY(source_file_id) REFERENCES source_files(id)
            )
        """))

        # Known account values at specific dates.
        con.execute(text("""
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