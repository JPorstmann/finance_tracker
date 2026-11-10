"""v1.0.0 baseline schema

Revision ID: v1_0_0_baseline
Revises:
Create Date: 2026-11-10

This baseline represents the complete Finance Tracker schema at the v1.0
release boundary. It intentionally replaces the pre-release development
migration chain for new installations.

Alembic's own ``alembic_version`` table is intentionally excluded because
Alembic manages it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "v1_0_0_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the complete v1.0 Finance Tracker schema."""
    op.execute(
        sa.text("""\nCREATE TABLE account_snapshots (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                source_file_id INTEGER NOT NULL,
                date DATE NOT NULL,
                value REAL NOT NULL,
                FOREIGN KEY(account_id) REFERENCES accounts(id),
                FOREIGN KEY(source_file_id) REFERENCES source_files(id)
            )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE "accounts" (
	id INTEGER, 
	"key" TEXT NOT NULL, 
	institution_id INTEGER NOT NULL, 
	name TEXT NOT NULL, 
	account_type TEXT NOT NULL, 
	currency TEXT DEFAULT 'EUR' NOT NULL, 
	iban TEXT, 
	raw_folder TEXT NOT NULL, 
	extractor VARCHAR NOT NULL, card_number VARCHAR, quarterly_folder VARCHAR, quarterly_extractor VARCHAR, 
	PRIMARY KEY (id), 
	FOREIGN KEY(institution_id) REFERENCES institutions (id), 
	UNIQUE (raw_folder), 
	UNIQUE ("key"), 
	UNIQUE (iban)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_forecast_snapshot_accounts (
                    id INTEGER PRIMARY KEY,
                    snapshot_id INTEGER NOT NULL,
                    account_id INTEGER NOT NULL,
                    account_key TEXT NOT NULL,
                    account_name TEXT NOT NULL,
                    valuation_date DATE NOT NULL,
                    current_value REAL NOT NULL,
                    average_monthly_savings REAL NOT NULL,
                    savings_months INTEGER NOT NULL,

                    FOREIGN KEY(snapshot_id)
                        REFERENCES broker_forecast_snapshots(id)
                        ON DELETE CASCADE,

                    FOREIGN KEY(account_id)
                        REFERENCES accounts(id)
                )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_forecast_snapshot_points (
                    id INTEGER PRIMARY KEY,
                    snapshot_account_id INTEGER NOT NULL,
                    scenario_rate REAL NOT NULL,
                    month_index INTEGER NOT NULL,
                    forecast_date DATE NOT NULL,
                    projected_value REAL NOT NULL,

                    FOREIGN KEY(snapshot_account_id)
                        REFERENCES broker_forecast_snapshot_accounts(id)
                        ON DELETE CASCADE,

                    UNIQUE(
                        snapshot_account_id,
                        scenario_rate,
                        month_index
                    )
                )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_forecast_snapshots (
                    id INTEGER PRIMARY KEY,
                    forecast_date DATE NOT NULL,
                    horizon_years INTEGER NOT NULL,
                    inflation_rate REAL NOT NULL,
                    savings_lookback_months INTEGER NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshot_cashflows (
	id INTEGER NOT NULL, 
	broker_snapshot_id INTEGER NOT NULL, 
	flow_type VARCHAR NOT NULL, 
	description VARCHAR NOT NULL, 
	amount FLOAT NOT NULL, 
	currency VARCHAR DEFAULT 'EUR' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(broker_snapshot_id) REFERENCES broker_snapshots (id) ON DELETE CASCADE
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshot_fees (
	id INTEGER NOT NULL, 
	broker_snapshot_id INTEGER NOT NULL, 
	fee_type VARCHAR NOT NULL, 
	description VARCHAR NOT NULL, 
	amount FLOAT NOT NULL, 
	currency VARCHAR DEFAULT 'EUR' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(broker_snapshot_id) REFERENCES broker_snapshots (id) ON DELETE CASCADE
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshot_income (
	id INTEGER NOT NULL, 
	broker_snapshot_id INTEGER NOT NULL, 
	income_type VARCHAR NOT NULL, 
	description VARCHAR NOT NULL, 
	amount FLOAT NOT NULL, 
	currency VARCHAR DEFAULT 'EUR' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(broker_snapshot_id) REFERENCES broker_snapshots (id) ON DELETE CASCADE
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshot_performance (
	id INTEGER NOT NULL, 
	broker_snapshot_id INTEGER NOT NULL, 
	period_label VARCHAR NOT NULL, 
	valuation_date VARCHAR, 
	market_value FLOAT, 
	net_flow FLOAT, 
	portfolio_return_period FLOAT, 
	portfolio_return_since_start FLOAT, 
	benchmark_return_period FLOAT, 
	benchmark_return_since_start FLOAT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(broker_snapshot_id) REFERENCES broker_snapshots (id) ON DELETE CASCADE
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshot_positions (
	id INTEGER NOT NULL, 
	broker_snapshot_id INTEGER NOT NULL, 
	instrument_id INTEGER NOT NULL, 
	quantity FLOAT NOT NULL, 
	statement_price FLOAT NOT NULL, 
	market_value FLOAT NOT NULL, 
	currency VARCHAR DEFAULT 'EUR' NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_broker_snapshot_position UNIQUE (broker_snapshot_id, instrument_id), 
	FOREIGN KEY(broker_snapshot_id) REFERENCES broker_snapshots (id) ON DELETE CASCADE, 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshot_trades (
	id INTEGER NOT NULL, 
	broker_snapshot_id INTEGER NOT NULL, 
	trade_at VARCHAR NOT NULL, 
	transaction_type VARCHAR NOT NULL, 
	execution_venue VARCHAR, 
	instrument_id INTEGER NOT NULL, 
	quantity FLOAT NOT NULL, 
	unit_price FLOAT, 
	fx_rate FLOAT, 
	total_amount FLOAT, 
	fee FLOAT, 
	currency VARCHAR DEFAULT 'EUR' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(broker_snapshot_id) REFERENCES broker_snapshots (id) ON DELETE CASCADE, 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE broker_snapshots (
	id INTEGER NOT NULL, 
	account_id INTEGER NOT NULL, 
	source_file_id INTEGER, 
	date DATE NOT NULL, 
	securities_value FLOAT, 
	cash_value FLOAT, 
	total_value FLOAT NOT NULL, 
	source VARCHAR NOT NULL, 
	note VARCHAR, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP, 
	PRIMARY KEY (id), 
	FOREIGN KEY(account_id) REFERENCES accounts (id), 
	FOREIGN KEY(source_file_id) REFERENCES source_files (id), 
	CONSTRAINT uq_broker_snapshot UNIQUE (account_id, date, source), 
	CONSTRAINT ck_broker_snapshot_source CHECK (source IN ('statement', 'manual', 'reconstructed'))
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE "broker_transactions" (
	id INTEGER NOT NULL, 
	account_id INTEGER NOT NULL, 
	source_file_id INTEGER NOT NULL, 
	instrument_id INTEGER, 
	booking_date DATE NOT NULL, 
	value_date DATE, 
	transaction_type VARCHAR NOT NULL, 
	description VARCHAR, 
	quantity FLOAT, 
	amount FLOAT NOT NULL, 
	fees FLOAT, 
	transaction_subtype VARCHAR, 
	raw_detail VARCHAR, 
	parse_status VARCHAR DEFAULT 'parsed' NOT NULL, 
	parse_message VARCHAR, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_broker_transaction_parse_status CHECK (parse_status IN ('parsed', 'partial', 'unclassified')), 
	FOREIGN KEY(source_file_id) REFERENCES source_files (id), 
	FOREIGN KEY(account_id) REFERENCES accounts (id), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE import_errors (
	id INTEGER NOT NULL, 
	account_id INTEGER NOT NULL, 
	filename VARCHAR NOT NULL, 
	file_path VARCHAR NOT NULL, 
	source_hash VARCHAR, 
	extractor VARCHAR NOT NULL, 
	error_type VARCHAR NOT NULL, 
	error_message TEXT NOT NULL, 
	traceback TEXT, 
	status VARCHAR DEFAULT 'pending' NOT NULL, 
	first_seen DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	last_seen DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	resolved_at DATETIME, 
	occurrence_count INTEGER DEFAULT '1' NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_import_errors_status CHECK (status IN ('pending', 'resolved')), 
	CONSTRAINT uq_import_errors_account_path UNIQUE (account_id, file_path), 
	FOREIGN KEY(account_id) REFERENCES accounts (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE institutions (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                bic TEXT
            )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE instrument_metadata (
	id INTEGER NOT NULL, 
	instrument_id INTEGER NOT NULL, 
	source VARCHAR DEFAULT 'yahoo' NOT NULL, 
	yahoo_symbol VARCHAR, 
	quote_type VARCHAR, 
	category VARCHAR, 
	fund_family VARCHAR, 
	long_name VARCHAR, 
	currency VARCHAR, 
	primary_asset_class VARCHAR, 
	asset_classes_json TEXT, 
	sector_weightings_json TEXT, 
	metadata_status VARCHAR DEFAULT 'pending' NOT NULL, 
	retrieved_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_instrument_metadata_status CHECK (
            metadata_status IN (
                'pending',
                'complete',
                'partial',
                'failed'
            )
            ), 
	UNIQUE (instrument_id), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE "instruments" (
	id INTEGER NOT NULL, 
	isin VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	instrument_type VARCHAR, 
	currency VARCHAR, 
	ticker VARCHAR, 
	exchange VARCHAR, 
	price_lookup_key VARCHAR, 
	figi VARCHAR, 
	mic_code VARCHAR, 
	price_provider VARCHAR, 
	mapping_status VARCHAR DEFAULT 'unresolved' NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_instruments_isin UNIQUE (isin), 
	CONSTRAINT ck_instrument_mapping_status CHECK (
            mapping_status IN (
                'unresolved',
                'auto_resolved',
                'confirmed',
                'ambiguous'
            )
            )
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE security_prices (
	id INTEGER NOT NULL, 
	instrument_id INTEGER NOT NULL, 
	price_date DATE NOT NULL, 
	price FLOAT NOT NULL, 
	currency VARCHAR NOT NULL, 
	source VARCHAR NOT NULL, 
	retrieved_at DATETIME DEFAULT CURRENT_TIMESTAMP, 
	PRIMARY KEY (id), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id), 
	CONSTRAINT uq_security_price UNIQUE (instrument_id, price_date, source)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE source_files (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE,
                imported_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(account_id) REFERENCES accounts(id)
            )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE ticker_reviews (
	id INTEGER NOT NULL, 
	instrument_id INTEGER NOT NULL, 
	issue_type VARCHAR NOT NULL, 
	status VARCHAR DEFAULT 'pending' NOT NULL, 
	attempted_symbol VARCHAR, 
	error_message VARCHAR, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	resolved_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_ticker_review_issue_type CHECK (issue_type IN ('mapping', 'price', 'metadata')), 
	CONSTRAINT ck_ticker_review_status CHECK (status IN ('pending', 'resolved', 'dismissed')), 
	CONSTRAINT uq_ticker_review_instrument_issue UNIQUE (instrument_id, issue_type), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE transactions (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL,
                source_file_id INTEGER NOT NULL,
                date DATE NOT NULL,
                description TEXT,
                amount REAL NOT NULL, counterparty_iban VARCHAR, counterparty_card_number VARCHAR, counterparty_reference VARCHAR,
                FOREIGN KEY(account_id) REFERENCES accounts(id),
                FOREIGN KEY(source_file_id) REFERENCES source_files(id)
            )\n""")
    )
    op.execute(
        sa.text("""\nCREATE TABLE "transfers" (
	id INTEGER NOT NULL, 
	source_transaction_id INTEGER, 
	destination_transaction_id INTEGER, 
	amount FLOAT NOT NULL, 
	confidence FLOAT NOT NULL, 
	match_method VARCHAR, 
	status VARCHAR DEFAULT 'pending' NOT NULL, 
	created_at DATETIME DEFAULT (CURRENT_TIMESTAMP), 
	source_broker_transaction_id INTEGER, 
	destination_broker_transaction_id INTEGER, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_transfer_status CHECK (status IN ('pending', 'confirmed', 'rejected')), 
	CONSTRAINT uq_transfer_pair UNIQUE (source_transaction_id, destination_transaction_id), 
	CONSTRAINT fk_transfers_source_broker_transaction FOREIGN KEY(source_broker_transaction_id) REFERENCES broker_transactions (id), 
	CONSTRAINT fk_transfers_destination_broker_transaction FOREIGN KEY(destination_broker_transaction_id) REFERENCES broker_transactions (id), 
	CONSTRAINT ck_transfers_source_endpoint CHECK (
            (
                source_transaction_id IS NOT NULL
                AND source_broker_transaction_id IS NULL
            )
            OR
            (
                source_transaction_id IS NULL
                AND source_broker_transaction_id IS NOT NULL
            )
            ), 
	CONSTRAINT ck_transfers_destination_endpoint CHECK (
            (
                destination_transaction_id IS NOT NULL
                AND destination_broker_transaction_id IS NULL
            )
            OR
            (
                destination_transaction_id IS NULL
                AND destination_broker_transaction_id IS NOT NULL
            )
            ), 
	FOREIGN KEY(destination_transaction_id) REFERENCES transactions (id), 
	FOREIGN KEY(source_transaction_id) REFERENCES transactions (id)
)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_forecast_points_account_date
                ON broker_forecast_snapshot_points(
                    snapshot_account_id,
                    forecast_date
                )\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_forecast_snapshot_accounts_snapshot
                ON broker_forecast_snapshot_accounts(snapshot_id)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_snapshot_performance_snapshot ON broker_snapshot_performance (broker_snapshot_id)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_snapshot_positions_snapshot ON broker_snapshot_positions (broker_snapshot_id)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_snapshot_trades_snapshot ON broker_snapshot_trades (broker_snapshot_id)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_snapshots_account_date ON broker_snapshots (account_id, date)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_transactions_account_date ON broker_transactions (account_id, booking_date)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_broker_transactions_instrument_date ON broker_transactions (instrument_id, booking_date)\n""")
    )
    op.execute(
        sa.text("""\nCREATE INDEX ix_security_prices_instrument_date ON security_prices (instrument_id, price_date)\n""")
    )


def downgrade() -> None:
    """Remove the complete v1.0 Finance Tracker schema."""
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_security_prices_instrument_date"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_transactions_instrument_date"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_transactions_account_date"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_snapshots_account_date"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_snapshot_trades_snapshot"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_snapshot_positions_snapshot"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_snapshot_performance_snapshot"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_forecast_snapshot_accounts_snapshot"'))
    op.execute(sa.text('DROP INDEX IF EXISTS "ix_broker_forecast_points_account_date"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "transfers"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "transactions"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "ticker_reviews"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "source_files"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "security_prices"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "instruments"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "instrument_metadata"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "institutions"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "import_errors"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_transactions"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshots"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshot_trades"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshot_positions"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshot_performance"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshot_income"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshot_fees"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_snapshot_cashflows"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_forecast_snapshots"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_forecast_snapshot_points"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "broker_forecast_snapshot_accounts"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "accounts"'))
    op.execute(sa.text('DROP TABLE IF EXISTS "account_snapshots"'))
