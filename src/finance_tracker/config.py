from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.paths import ACCOUNTS_CONFIG

def load_accounts_config(path: str | Path = ACCOUNTS_CONFIG) -> dict[str, Any]:
    """
    Load and validate the finance tracker account configuration.

    Args:
        path: Path to the YAML configuration file.

    Returns:
        Parsed configuration dictionary.

    Raises:
        ValueError: If required configuration sections are missing.
    """
    path = Path(path)

    with path.open("r", encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError("Configuration must contain a YAML mapping.")

    if "institutions" not in config or "accounts" not in config:
        raise ValueError("Configuration requires 'institutions' and 'accounts' sections.")

    return config


def sync_accounts(path: str | Path = ACCOUNTS_CONFIG) -> None:
    """
    Synchronize configured institutions and accounts with the database.

    Existing entries are kept, while missing institutions and accounts
    are added from the YAML configuration.

    Args:
        path: Path to the YAML configuration file.
    """
    config = load_accounts_config(path)

    with engine.begin() as connection:

        # Add missing institutions.
        for institution_key, institution in config["institutions"].items():
            connection.execute(
                text("""
                    INSERT OR IGNORE INTO institutions (
                        key,
                        name,
                        bic
                    )
                    VALUES (
                        :key,
                        :name,
                        :bic
                    )
                """),
                {
                    "key": institution_key,
                    "name": institution["name"],
                    "bic": institution.get("bic")
                }
            )

        # Add missing accounts.
        # Add missing accounts.
        for account_key, account in config["accounts"].items():
            connection.execute(
                text("""
                    INSERT OR IGNORE INTO accounts (
                        key,
                        institution_id,
                        name,
                        account_type,
                        currency,
                        raw_folder,
                        iban,
                        extractor,
                        quarterly_folder,
                        quarterly_extractor
                    )
                    VALUES (
                        :key,
                        (
                            SELECT id
                            FROM institutions
                            WHERE key = :institution_key
                        ),
                        :name,
                        :account_type,
                        :currency,
                        :raw_folder,
                        :iban,
                        :extractor,
                        :quarterly_folder,
                        :quarterly_extractor
                    )
                """),
                {
                    "key": account_key,
                    "institution_key": account["institution"],
                    "name": account["name"],
                    "account_type": account["account_type"],
                    "currency": account.get("currency", "EUR"),
                    "raw_folder": account["raw_folder"],
                    "iban": account.get("iban"),
                    "extractor": account["extractor"],
                    "quarterly_folder": account.get("quarterly_folder"),
                    "quarterly_extractor": account.get("quarterly_extractor"),
                },
            )

            # Synchronize optional quarterly statement configuration for existing accounts.
            connection.execute(
                text("""
                    UPDATE accounts
                    SET
                        quarterly_folder = :quarterly_folder,
                        quarterly_extractor = :quarterly_extractor
                    WHERE key = :key
                """),
                {
                    "key": account_key,
                    "quarterly_folder": account.get("quarterly_folder"),
                    "quarterly_extractor": account.get("quarterly_extractor"),
                },
            )