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

    Existing institutions and accounts are updated from the YAML configuration.
    Missing entries are created.

    Args:
        path: Path to the YAML configuration file.
    """
    config = load_accounts_config(path)

    with engine.begin() as connection:
        for institution_key, institution in config["institutions"].items():
            connection.execute(
                text(
                    """
                    INSERT INTO institutions (
                        key,
                        name,
                        bic
                    )
                    VALUES (
                        :key,
                        :name,
                        :bic
                    )
                    ON CONFLICT(key)
                    DO UPDATE SET
                        name = excluded.name,
                        bic = excluded.bic
                    """
                ),
                {
                    "key": institution_key,
                    "name": institution["name"],
                    "bic": institution.get("bic"),
                },
            )

        for account_key, account in config["accounts"].items():
            connection.execute(
                text(
                    """
                    INSERT INTO accounts (
                        key,
                        institution_id,
                        name,
                        account_type,
                        currency,
                        iban,
                        card_number,
                        extractor,
                        raw_folder,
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
                        :iban,
                        :card_number,
                        :extractor,
                        :raw_folder,
                        :quarterly_folder,
                        :quarterly_extractor
                    )
                    ON CONFLICT(key)
                    DO UPDATE SET
                        institution_id = excluded.institution_id,
                        name = excluded.name,
                        account_type = excluded.account_type,
                        currency = excluded.currency,
                        iban = excluded.iban,
                        card_number = excluded.card_number,
                        extractor = excluded.extractor,
                        raw_folder = excluded.raw_folder,
                        quarterly_folder = excluded.quarterly_folder,
                        quarterly_extractor = excluded.quarterly_extractor
                    """
                ),
                {
                    "key": account_key,
                    "institution_key": account["institution"],
                    "name": account["name"],
                    "account_type": account["account_type"],
                    "currency": account.get("currency", "EUR"),
                    "iban": account.get("iban"),
                    "card_number": account.get("card_number"),
                    "extractor": account["extractor"],
                    "raw_folder": account["raw_folder"],
                    "quarterly_folder": account.get("quarterly_folder"),
                    "quarterly_extractor": account.get("quarterly_extractor"),
                },
            )