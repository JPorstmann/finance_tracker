"""Smoke-test first-time Alembic setup without accessing personal data."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_TABLES = {
    "institutions",
    "accounts",
    "source_files",
    "instruments",
    "broker_transactions",
    "broker_snapshots",
    "security_prices",
    "ticker_reviews",
    "alembic_version",
}


def test_fresh_database_migrates_and_is_idempotent(tmp_path: Path) -> None:
    """A blank database can reach the v1.0 baseline twice without errors."""
    db_path = tmp_path / "fresh_ci.db"
    env = os.environ.copy()
    env["FINANCE_DB_URL"] = f"sqlite:///{db_path.as_posix()}"

    for _ in range(2):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

    with sqlite3.connect(db_path) as connection:
        tables = {
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert not (missing := REQUIRED_TABLES - tables), (
            f"Missing tables after migration: {sorted(missing)}"
        )
        revision = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        assert revision == ("v1_0_0_baseline",)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
