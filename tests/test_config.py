from pathlib import Path

import pytest
import yaml

from finance_tracker.config import load_accounts_config, validate_accounts_config


def _minimal_config() -> dict:
    return {
        "institutions": {
            "bank": {
                "name": "Example Bank",
                "bic": None,
            },
        },
        "accounts": {
            "checking": {
                "institution": "bank",
                "name": "Checking",
                "account_type": "checking",
                "currency": "EUR",
                "raw_folder": "data/raw/checking",
                "iban": None,
                "card_number": None,
                "extractor": "sparkasse",
                "quarterly_folder": None,
                "quarterly_extractor": None,
            },
        },
    }


def test_valid_config_is_normalized() -> None:
    config = validate_accounts_config(_minimal_config())

    account = config["accounts"]["checking"]

    assert account["currency"] == "EUR"
    assert account["extractor"] == "sparkasse"


def test_unknown_institution_is_rejected() -> None:
    config = _minimal_config()
    config["accounts"]["checking"]["institution"] = "missing"

    with pytest.raises(ValueError, match="unknown institution"):
        validate_accounts_config(config)


def test_unknown_extractor_is_rejected() -> None:
    config = _minimal_config()
    config["accounts"]["checking"]["extractor"] = "does_not_exist"

    with pytest.raises(ValueError, match="unsupported extractor"):
        validate_accounts_config(config)


def test_quarterly_configuration_requires_both_fields() -> None:
    config = _minimal_config()
    config["accounts"]["checking"]["quarterly_folder"] = "data/raw/quarterly"

    with pytest.raises(ValueError, match="must either both be configured"):
        validate_accounts_config(config)


def test_duplicate_raw_folder_is_rejected() -> None:
    config = _minimal_config()
    duplicate = dict(config["accounts"]["checking"])
    duplicate["name"] = "Second"
    duplicate["iban"] = None
    config["accounts"]["second"] = duplicate

    with pytest.raises(ValueError, match="raw_folder duplicates"):
        validate_accounts_config(config)


def test_duplicate_yaml_key_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "accounts.yaml"
    path.write_text(
        """
institutions:
  bank:
    name: Example Bank
  bank:
    name: Duplicate Bank
accounts: {}
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate YAML key"):
        load_accounts_config(path)


def test_example_yaml_is_valid() -> None:
    example_path = Path("config/accounts.example.yaml")

    if not example_path.is_file():
        pytest.skip("Example configuration has not been copied into the project.")

    config = load_accounts_config(example_path)

    assert config["institutions"]
    assert config["accounts"]

def test_manual_broker_transfer_match_text_is_preserved():
    from finance_tracker.config import validate_accounts_config

    config = {
        "institutions": {
            "example": {"name": "Example Bank"}
        },
        "accounts": {
            "retirement_account": {
                "institution": "example",
                "name": "Retirement Account",
                "account_type": "broker",
                "currency": "EUR",
                "raw_folder": "data/raw/retirement",
                "extractor": "scalable",
                "transfer_match_text": "Retirement contribution",
            }
        },
    }

    result = validate_accounts_config(config)

    assert (
        result["accounts"]["retirement_account"]["transfer_match_text"]
        == "Retirement contribution"
    )