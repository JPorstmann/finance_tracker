"""Create fictional Finance Tracker data inside an isolated demo workspace.

The launcher constructs this workspace; this generator refuses to overwrite
existing databases or private account configuration.
"""
from __future__ import annotations

import argparse
import calendar
import math
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'data' / 'demo.db'
CONFIG = ROOT / 'config' / 'accounts.yaml'

DEMO_CONFIG_PATH = ROOT / 'demo' / 'demo_accounts.yaml'

ACCOUNTS = [
    (1, 'demo_checking', 1, 'Everyday Checking', 'checking', 'sparkasse', 'data/demo_raw/checking'),
    (2, 'demo_savings', 1, 'Emergency Savings', 'savings', 'sparkasse', 'data/demo_raw/savings'),
    (3, 'demo_credit', 1, 'Everyday Credit Card', 'credit_card', 'dkb_credit_card', 'data/demo_raw/card'),
    (4, 'demo_investments', 2, 'Long-Term Investments', 'broker', 'scalable', 'data/demo_raw/investments'),
    (5, 'demo_retirement', 2, 'Retirement Portfolio', 'broker', 'scalable', 'data/demo_raw/retirement'),
]
INSTRUMENTS = [
    (1, 'DEMO00000001', 'Northstar Global Equity Fund', 'ETF', 61.0, 0.0065, 'equity', 0.80),
    (2, 'DEMO00000002', 'Riverbend Bond Index Fund', 'ETF', 79.0, 0.0021, 'bond', 0.17),
    (3, 'DEMO00000003', 'Cedar Clean Energy Fund', 'ETF', 48.0, 0.0072, 'equity', 0.03),
]


def month_ends():
    for year in (2025, 2026):
        last = 12 if year == 2025 else 11
        for month in range(1, last + 1):
            yield year, month, (f'{year:04d}-{month:02d}-20' if (year, month) == (2026, 11) else f'{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}')


def seed(connection: sqlite3.Connection) -> None:
    connection.executemany('INSERT INTO institutions(id,key,name,bic) VALUES (?,?,?,NULL)', [
        (1, 'sample_bank', 'Sample Community Bank'),
        (2, 'sample_broker', 'Sample Investment Broker'),
    ])
    connection.executemany('''INSERT INTO accounts
        (id,key,institution_id,name,account_type,currency,raw_folder,iban,card_number,extractor,quarterly_folder,quarterly_extractor)
        VALUES (?,?,?,?,?,'EUR',?,NULL,NULL,?,NULL,NULL)''', [(a[0], a[1], a[2], a[3], a[4], a[6], a[5]) for a in ACCOUNTS])
    connection.executemany('INSERT INTO source_files(id,account_id,filename,sha256) VALUES (?,?,?,?)', [
        (a[0], a[0], 'synthetic-demo-' + a[1], 'demo-only-synthetic-hash-' + a[1]) for a in ACCOUNTS
    ])
    for ident, isin, name, kind, base, growth, asset_class, weight in INSTRUMENTS:
        connection.execute('''INSERT INTO instruments (id,isin,name,instrument_type,currency,ticker,price_provider,mapping_status)
            VALUES (?,?,?,?,'EUR',NULL,'demo','confirmed')''', (ident, isin, name, kind))
        connection.execute('''INSERT INTO instrument_metadata
            (instrument_id,source,long_name,currency,primary_asset_class,asset_classes_json,metadata_status,retrieved_at)
            VALUES (?,'demo',?,'EUR',?,?,'complete','2026-11-22')''',
            (ident, name, asset_class, '{"' + ('bondPosition' if asset_class == 'bond' else 'stockPosition') + '": 1.0}'))

    cash_balances = {1: 4300.0, 2: 9600.0, 3: -350.0}
    for idx, (year, month, day) in enumerate(month_ends()):
        # Monthly non-broker account snapshots and realistic-looking transactions.
        checking_movements = [
            ('Monthly salary', 3150.0), ('Rent and utilities', -1250.0),
            ('Groceries', -360.0 - (idx % 4) * 12), ('Transport', -92.0),
            ('Savings transfer', -410.0), ('Investment contribution', -420.0),
            ('Credit card payment', -260.0), ('Leisure and subscriptions', -135.0),
        ]
        savings_movements = [('Monthly savings', 410.0), ('Interest credit', round(cash_balances[2] * 0.0013, 2))]
        credit_movements = [('Card spending', -260.0), ('Credit card payment', 260.0)]
        for account_id, changes in [(1, checking_movements), (2, savings_movements), (3, credit_movements)]:
            for description, amount in changes:
                connection.execute('''INSERT INTO transactions
                    (account_id,source_file_id,date,description,amount)
                    VALUES (?,?,?,?,?)''', (account_id, account_id, day, description, amount))
                cash_balances[account_id] += amount
            connection.execute('''INSERT INTO account_snapshots(account_id,source_file_id,date,value)
                VALUES (?,?,?,?)''', (account_id, account_id, day, round(cash_balances[account_id], 2)))

        for ident, isin, name, kind, base, growth, asset_class, weight in INSTRUMENTS:
            # Mild deterministic variation; no real instruments or downloaded prices.
            price = round(base * (1.0 + growth * idx) * (1 + 0.018 * math.sin(idx * 0.7 + ident)), 2)
            connection.execute('''INSERT INTO security_prices(instrument_id,price_date,price,currency,source)
                VALUES (?, ?, ?, 'EUR','demo')''', (ident, day, price))

    # Broker cash and holdings, with real ledger-based reconstruction (no invented final totals).
    def add_broker(account: int, day: str, kind: str, amount: float, instrument=None, quantity=None):
        connection.execute('''INSERT INTO broker_transactions
            (account_id,source_file_id,booking_date,value_date,transaction_type,description,
             instrument_id,quantity,amount,fees,parse_status)
            VALUES (?,?,?,?,?,?,?,?,?,0,'parsed')''',
            (account, account, day, day, kind, f'Synthetic {kind}', instrument, quantity, round(amount, 2)))

    add_broker(4, '2025-01-31', 'deposit', 14000.0)
    add_broker(5, '2025-01-31', 'deposit', 6500.0)
    for idx, (_, _, day) in enumerate(month_ends()):
        if idx:
            add_broker(4, day, 'deposit', 420.0)
            add_broker(5, day, 'deposit', 180.0)
        for account, ident, amount in [(4, 1, 180.0), (4, 3, 90.0), (5, 1, 80.0), (5, 2, 65.0)]:
            price = connection.execute('SELECT price FROM security_prices WHERE instrument_id=? AND price_date=?', (ident, day)).fetchone()[0]
            qty = round(amount / price, 5)
            add_broker(account, day, 'buy', -round(qty * price, 2), ident, qty)
        if idx in (5, 11, 17, 22):
            add_broker(4, day, 'dividend', 18.0 + idx * 0.7)
            add_broker(5, day, 'dividend', 7.0 + idx * 0.3)
        if idx == 15:
            price = connection.execute('SELECT price FROM security_prices WHERE instrument_id=1 AND price_date=?', (day,)).fetchone()[0]
            add_broker(4, day, 'sell', round(5 * price, 2), 1, -5.0)
        if idx in (11, 22):
            add_broker(4, day, 'fee', -3.50)
            add_broker(5, day, 'tax', -2.00)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DB, help='New, nonexisting database file inside the checkout')
    args = parser.parse_args()
    destination = args.output.resolve()
    if not (ROOT / 'alembic.ini').exists() or not (ROOT / 'migrations' / 'env.py').exists():
        parser.error('Run only inside a Finance Tracker checkout containing alembic.ini and migrations/')
    if not DEMO_CONFIG_PATH.is_file():
        parser.error(f'Missing demo template: {DEMO_CONFIG_PATH}')
    if CONFIG.exists():
        parser.error(f'Refusing to modify an existing account configuration: {CONFIG}. Use a SEPARATE clean clone.')
    if destination.exists():
        parser.error(f'Refusing to overwrite existing database: {destination}')
    if not destination.is_relative_to(ROOT / 'data'):
        parser.error('Demo database must be under this checkout\'s data/ directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    from alembic import command
    from alembic.config import Config
    os.environ['FINANCE_DB_URL'] = f'sqlite:///{destination.as_posix()}'
    migration = Config(str(ROOT / 'alembic.ini'))
    migration.set_main_option('script_location', str(ROOT / 'migrations'))
    try:
        command.upgrade(migration, 'head')
        with sqlite3.connect(destination) as conn:
            conn.execute('PRAGMA foreign_keys=ON')
            seed(conn)
            conn.commit()
        # Write only after successful database initialization.
        CONFIG.write_text(DEMO_CONFIG_PATH.read_text(encoding='utf-8'), encoding='utf-8')
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    print(f'Demo database: {destination}')
    print(f'Demo config:   {CONFIG}')
    print('Every account, name, price and transaction is fictional.')
    print('Launch with FINANCE_DB_URL set to this demo database.')

if __name__ == '__main__':
    main()
