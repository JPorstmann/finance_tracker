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
        # institution table
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS institutions (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                bic TEXT
            )
        """))

        #accounts table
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
                quarterly_folder TEXT,
                quarterly_extractor TEXT,
                FOREIGN KEY(institution_id) REFERENCES institutions(id)
            )
        """))

        # source files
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

        # transactions tables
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

        # account_snapshots table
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

        # inter-account transfers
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

        # financial instruments table (stocks, bonds, etfs, etc.)
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS instruments (
                    id INTEGER PRIMARY KEY,
                    isin TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    instrument_type TEXT,
                    currency TEXT,
                    figi TEXT,
                    ticker TEXT,
                    exchange TEXT,
                    mic_code TEXT,
                    price_provider TEXT,
                    price_lookup_key TEXT,
                    mapping_status TEXT NOT NULL DEFAULT 'unresolved',
                    CHECK(
                        mapping_status IN (
                            'unresolved',
                            'auto_resolved',
                            'confirmed',
                            'ambiguous'
                        )
                    )
                )
                """
            )
        )

        # broker transactions table
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_transactions (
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
                    CHECK(parse_status IN ('parsed', 'partial', 'unclassified'))
                    FOREIGN KEY(account_id) REFERENCES accounts(id),
                    FOREIGN KEY(source_file_id) REFERENCES source_files(id),
                    FOREIGN KEY(instrument_id) REFERENCES instruments(id)
                )
                """
            )
        )

        # securities prices table
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS security_prices (
                    id INTEGER PRIMARY KEY,
                    instrument_id INTEGER NOT NULL,
                    price_date DATE NOT NULL,
                    price REAL NOT NULL,
                    currency TEXT NOT NULL,
                    source TEXT NOT NULL,
                    retrieved_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(instrument_id) REFERENCES instruments(id),
                    UNIQUE(instrument_id, price_date, source)
                )
                """
            )
        )

        # broker snapshots table
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshots (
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
                    FOREIGN KEY(source_file_id) REFERENCES source_files(id),
                    UNIQUE(account_id, date, source),
                    CHECK(source IN ('statement', 'manual', 'reconstructed'))
                )
                """
            )
        )

        # broker snapshot positions
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshot_positions (
                    id INTEGER PRIMARY KEY,
                    broker_snapshot_id INTEGER NOT NULL,
                    instrument_id INTEGER NOT NULL,
                    quantity REAL NOT NULL,
                    statement_price REAL NOT NULL,
                    market_value REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'EUR',

                    FOREIGN KEY (broker_snapshot_id)
                        REFERENCES broker_snapshots (id)
                        ON DELETE CASCADE,

                    FOREIGN KEY (instrument_id)
                        REFERENCES instruments (id),

                    UNIQUE (
                        broker_snapshot_id,
                        instrument_id
                    )
                )
                """
            )
        )

        # broker snapshot fees
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshot_fees (
                    id INTEGER PRIMARY KEY,
                    broker_snapshot_id INTEGER NOT NULL,
                    fee_type TEXT NOT NULL,
                    description TEXT NOT NULL,
                    amount REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'EUR',

                    FOREIGN KEY (broker_snapshot_id)
                        REFERENCES broker_snapshots (id)
                        ON DELETE CASCADE
                )
                """
            )
        )

        # broker snapshot income
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshot_income (
                    id INTEGER PRIMARY KEY,
                    broker_snapshot_id INTEGER NOT NULL,
                    income_type TEXT NOT NULL,
                    description TEXT NOT NULL,
                    amount REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'EUR',

                    FOREIGN KEY (broker_snapshot_id)
                        REFERENCES broker_snapshots (id)
                        ON DELETE CASCADE
                )
                """
            )
        )

        # broker snapshot cashflows
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshot_cashflows (
                    id INTEGER PRIMARY KEY,
                    broker_snapshot_id INTEGER NOT NULL,
                    flow_type TEXT NOT NULL,
                    description TEXT NOT NULL,
                    amount REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'EUR',

                    FOREIGN KEY (broker_snapshot_id)
                        REFERENCES broker_snapshots (id)
                        ON DELETE CASCADE
                )
                """
            )
        )

        # broker snapshot trades
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshot_trades (
                    id INTEGER PRIMARY KEY,
                    broker_snapshot_id INTEGER NOT NULL,
                    trade_at TEXT NOT NULL,
                    transaction_type TEXT NOT NULL,
                    execution_venue TEXT,
                    instrument_id INTEGER NOT NULL,
                    quantity REAL NOT NULL,
                    unit_price REAL,
                    fx_rate REAL,
                    total_amount REAL,
                    fee REAL,
                    currency TEXT NOT NULL DEFAULT 'EUR',

                    FOREIGN KEY (broker_snapshot_id)
                        REFERENCES broker_snapshots (id)
                        ON DELETE CASCADE,

                    FOREIGN KEY (instrument_id)
                        REFERENCES instruments (id)
                )
                """
            )
        )

        # broker snapshot performance
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_snapshot_performance (
                    id INTEGER PRIMARY KEY,
                    broker_snapshot_id INTEGER NOT NULL,
                    period_label TEXT NOT NULL,
                    valuation_date TEXT,
                    market_value REAL,
                    net_flow REAL,
                    portfolio_return_period REAL,
                    portfolio_return_since_start REAL,
                    benchmark_return_period REAL,
                    benchmark_return_since_start REAL,

                    FOREIGN KEY (broker_snapshot_id)
                        REFERENCES broker_snapshots (id)
                        ON DELETE CASCADE
                )
                """
            )
        )

        # indices
        # broker transactions for account on date (booking date)
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_broker_transactions_account_date
                ON broker_transactions(account_id, booking_date)
                """
            )
        )

        # broker transaction for instrument on date
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_broker_transactions_instrument_date
                ON broker_transactions(instrument_id, booking_date)
                """
            )
        )

        # security price of instruments on date (value date)
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_security_prices_instrument_date
                ON security_prices(instrument_id, price_date)
                """
            )
        )

        # broker snapshot date
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS ix_broker_snapshots_account_date
                ON broker_snapshots(account_id, date)
                """
            )
        )

        # broker snapshot positions snapshot
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS
                    ix_broker_snapshot_positions_snapshot
                ON broker_snapshot_positions (
                    broker_snapshot_id
                )
                """
            )
        )

        # broker snapshot trades snapshot
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS
                    ix_broker_snapshot_trades_snapshot
                ON broker_snapshot_trades (
                    broker_snapshot_id
                )
                """
            )
        )

        # broker snapshot performance snapshot
        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS
                    ix_broker_snapshot_performance_snapshot
                ON broker_snapshot_performance (
                    broker_snapshot_id
                )
                """
            )
        )