from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from finance_tracker.db import engine
from finance_tracker.paths import ACCOUNTS_CONFIG


SUPPORTED_EXTRACTORS = {
    "sparkasse",
    "dkb",
    "dkb_credit_card",
    "scalable",
    "scalable_quarterly",
    "deka_quarterly",
    "scalable_tagesgeld",
    "manual",
}

SUPPORTED_QUARTERLY_EXTRACTORS = {
    "scalable_quarterly",
    "deka_quarterly",
}

INSTITUTION_FIELDS = {
    "name",
    "bic",
}

ACCOUNT_FIELDS = {
    "institution",
    "name",
    "account_type",
    "currency",
    "raw_folder",
    "iban",
    "card_number",
    "extractor",
    "quarterly_folder",
    "quarterly_extractor",
    "transfer_match_text",
}

REQUIRED_INSTITUTION_FIELDS = {
    "name",
}

REQUIRED_ACCOUNT_FIELDS = {
    "institution",
    "name",
    "account_type",
    "raw_folder",
    "extractor",
}


class UniqueKeyLoader(yaml.SafeLoader):
    """YAML loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: UniqueKeyLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    """
    Construct a YAML mapping while rejecting duplicate keys.

    Args:
        loader: Active YAML loader.
        node: Mapping node being constructed.
        deep: Whether nested values should be constructed deeply.

    Returns:
        Constructed mapping.

    Raises:
        ValueError: If the mapping contains a duplicate key.
    """
    mapping: dict[Any, Any] = {}

    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)

        if key in mapping:
            raise ValueError(f"Duplicate YAML key: {key!r}")

        mapping[key] = loader.construct_object(value_node, deep=deep)

    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _require_mapping(value: Any, label: str) -> dict[str, Any]:
    """
    Require a configuration value to be a mapping.

    Args:
        value: Configuration value to validate.
        label: Human-readable configuration path.

    Returns:
        Validated mapping.

    Raises:
        ValueError: If the value is not a mapping.
    """
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a YAML mapping.")

    return value


def _require_non_empty_string(value: Any, label: str) -> str:
    """
    Require a configuration value to be a non-empty string.

    Args:
        value: Configuration value to validate.
        label: Human-readable configuration path.

    Returns:
        Stripped string value.

    Raises:
        ValueError: If the value is not a non-empty string.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")

    return value.strip()


def _validate_optional_string(value: Any, label: str) -> str | None:
    """
    Validate an optional string configuration value.

    Args:
        value: Configuration value to validate.
        label: Human-readable configuration path.

    Returns:
        Stripped string or None.

    Raises:
        ValueError: If the value is neither None nor a non-empty string.
    """
    if value is None:
        return None

    return _require_non_empty_string(value, label)


def _reject_unknown_fields(
    data: dict[str, Any],
    allowed_fields: set[str],
    label: str,
) -> None:
    """
    Reject unknown fields in a configuration mapping.

    Args:
        data: Mapping to validate.
        allowed_fields: Allowed field names.
        label: Human-readable configuration path.

    Raises:
        ValueError: If unknown fields are present.
    """
    unknown_fields = sorted(set(data) - allowed_fields)

    if unknown_fields:
        fields = ", ".join(unknown_fields)
        raise ValueError(f"{label} contains unknown field(s): {fields}")


def _require_fields(
    data: dict[str, Any],
    required_fields: set[str],
    label: str,
) -> None:
    """
    Require configuration fields to be present.

    Args:
        data: Mapping to validate.
        required_fields: Required field names.
        label: Human-readable configuration path.

    Raises:
        ValueError: If required fields are missing.
    """
    missing_fields = sorted(required_fields - set(data))

    if missing_fields:
        fields = ", ".join(missing_fields)
        raise ValueError(f"{label} is missing required field(s): {fields}")


def _validate_institutions(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """
    Validate and normalize institution configuration.

    Args:
        config: Parsed top-level configuration.

    Returns:
        Normalized institution mapping.
    """
    institutions = _require_mapping(config["institutions"], "institutions")
    normalized: dict[str, dict[str, Any]] = {}

    for raw_key, raw_institution in institutions.items():
        key = _require_non_empty_string(raw_key, "Institution key")
        label = f"institutions.{key}"
        institution = _require_mapping(raw_institution, label)

        _reject_unknown_fields(institution, INSTITUTION_FIELDS, label)
        _require_fields(institution, REQUIRED_INSTITUTION_FIELDS, label)

        normalized[key] = {
            "name": _require_non_empty_string(
                institution["name"],
                f"{label}.name",
            ),
            "bic": _validate_optional_string(
                institution.get("bic"),
                f"{label}.bic",
            ),
        }

    return normalized


def _validate_accounts(
    config: dict[str, Any],
    institutions: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """
    Validate and normalize account configuration.

    Args:
        config: Parsed top-level configuration.
        institutions: Validated institution mapping.

    Returns:
        Normalized account mapping.

    Raises:
        ValueError: If account settings are invalid or inconsistent.
    """
    accounts = _require_mapping(config["accounts"], "accounts")
    normalized: dict[str, dict[str, Any]] = {}

    used_raw_folders: dict[str, str] = {}
    used_ibans: dict[str, str] = {}

    for raw_key, raw_account in accounts.items():
        key = _require_non_empty_string(raw_key, "Account key")
        label = f"accounts.{key}"
        account = _require_mapping(raw_account, label)

        _reject_unknown_fields(account, ACCOUNT_FIELDS, label)
        _require_fields(account, REQUIRED_ACCOUNT_FIELDS, label)

        institution_key = _require_non_empty_string(
            account["institution"],
            f"{label}.institution",
        )

        if institution_key not in institutions:
            raise ValueError(
                f"{label}.institution references unknown institution "
                f"{institution_key!r}."
            )

        extractor = _require_non_empty_string(
            account["extractor"],
            f"{label}.extractor",
        )

        if extractor not in SUPPORTED_EXTRACTORS:
            supported = ", ".join(sorted(SUPPORTED_EXTRACTORS))
            raise ValueError(
                f"{label}.extractor contains unsupported extractor "
                f"{extractor!r}. Supported values: {supported}"
            )

        raw_folder = _require_non_empty_string(
            account["raw_folder"],
            f"{label}.raw_folder",
        )

        if raw_folder in used_raw_folders:
            other_key = used_raw_folders[raw_folder]
            raise ValueError(
                f"{label}.raw_folder duplicates accounts.{other_key}.raw_folder."
            )

        used_raw_folders[raw_folder] = key

        iban = _validate_optional_string(
            account.get("iban"),
            f"{label}.iban",
        )

        if iban is not None:
            normalized_iban = iban.replace(" ", "").upper()

            if normalized_iban in used_ibans:
                other_key = used_ibans[normalized_iban]
                raise ValueError(
                    f"{label}.iban duplicates accounts.{other_key}.iban."
                )

            used_ibans[normalized_iban] = key
            iban = normalized_iban

        quarterly_folder = _validate_optional_string(
            account.get("quarterly_folder"),
            f"{label}.quarterly_folder",
        )
        quarterly_extractor = _validate_optional_string(
            account.get("quarterly_extractor"),
            f"{label}.quarterly_extractor",
        )

        if (quarterly_folder is None) != (quarterly_extractor is None):
            raise ValueError(
                f"{label}.quarterly_folder and {label}.quarterly_extractor "
                "must either both be configured or both be omitted."
            )

        if (
            quarterly_extractor is not None
            and quarterly_extractor not in SUPPORTED_QUARTERLY_EXTRACTORS
        ):
            supported = ", ".join(sorted(SUPPORTED_QUARTERLY_EXTRACTORS))
            raise ValueError(
                f"{label}.quarterly_extractor contains unsupported extractor "
                f"{quarterly_extractor!r}. Supported values: {supported}"
            )

        normalized[key] = {
            "institution": institution_key,
            "name": _require_non_empty_string(
                account["name"],
                f"{label}.name",
            ),
            "account_type": _require_non_empty_string(
                account["account_type"],
                f"{label}.account_type",
            ),
            "currency": _require_non_empty_string(
                account.get("currency", "EUR"),
                f"{label}.currency",
            ).upper(),
            "raw_folder": raw_folder,
            "iban": iban,
            "card_number": _validate_optional_string(
                account.get("card_number"),
                f"{label}.card_number",
            ),
            "extractor": extractor,
            "quarterly_folder": quarterly_folder,
            "quarterly_extractor": quarterly_extractor,
            "transfer_match_text": _validate_optional_string(
                account.get("transfer_match_text"),
                f"{label}.transfer_match_text",
            ),
        }

    return normalized


def validate_accounts_config(config: dict[str, Any]) -> dict[str, Any]:
    """
    Validate and normalize the complete accounts' configuration.

    Args:
        config: Parsed YAML configuration.

    Returns:
        Normalized configuration dictionary.

    Raises:
        ValueError: If the configuration is invalid.
    """
    if not isinstance(config, dict):
        raise ValueError("Configuration must contain a YAML mapping.")

    expected_sections = {"institutions", "accounts"}
    actual_sections = set(config)

    missing_sections = sorted(expected_sections - actual_sections)

    if missing_sections:
        sections = ", ".join(missing_sections)
        raise ValueError(f"Configuration is missing section(s): {sections}")

    unknown_sections = sorted(actual_sections - expected_sections)

    if unknown_sections:
        sections = ", ".join(unknown_sections)
        raise ValueError(f"Configuration contains unknown section(s): {sections}")

    institutions = _validate_institutions(config)
    accounts = _validate_accounts(config, institutions)

    return {
        "institutions": institutions,
        "accounts": accounts,
    }


def load_accounts_config(
    path: str | Path = ACCOUNTS_CONFIG,
) -> dict[str, Any]:
    """
    Load, validate, and normalize the account configuration.

    Args:
        path: Path to the YAML configuration file.

    Returns:
        Validated and normalized configuration dictionary.

    Raises:
        FileNotFoundError: If the configuration file does not exist.
        ValueError: If the YAML or configuration values are invalid.
    """
    path = Path(path)

    if not path.is_file():
        raise FileNotFoundError(
            f"Account configuration not found: {path}. "
            "Create it from config/accounts.example.yaml."
        )

    try:
        with path.open("r", encoding="utf-8") as file:
            config = yaml.load(file, Loader=UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {path}: {exc}") from exc

    return validate_accounts_config(config)


def sync_accounts(path: str | Path = ACCOUNTS_CONFIG) -> None:
    """
    Synchronize configured institutions and accounts with the database.

    Existing rows are updated by their stable configuration key and missing
    rows are inserted. Database rows that are absent from the YAML file are
    intentionally retained to avoid deleting historical financial data.

    Args:
        path: Path to the YAML configuration file.

    Raises:
        ValueError: If synchronization violates a database uniqueness rule.
    """
    config = load_accounts_config(path)

    try:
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
                        "bic": institution["bic"],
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
                            raw_folder,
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
                            :iban,
                            :card_number,
                            :raw_folder,
                            :extractor,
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
                            raw_folder = excluded.raw_folder,
                            extractor = excluded.extractor,
                            quarterly_folder = excluded.quarterly_folder,
                            quarterly_extractor = excluded.quarterly_extractor
                        """
                    ),
                    {
                        "key": account_key,
                        "institution_key": account["institution"],
                        "name": account["name"],
                        "account_type": account["account_type"],
                        "currency": account["currency"],
                        "iban": account["iban"],
                        "card_number": account["card_number"],
                        "raw_folder": account["raw_folder"],
                        "extractor": account["extractor"],
                        "quarterly_folder": account["quarterly_folder"],
                        "quarterly_extractor": account["quarterly_extractor"],
                    },
                )
    except IntegrityError as exc:
        raise ValueError(
            "Unable to synchronize accounts because a configured value "
            "violates a database uniqueness constraint. Check account keys, "
            "IBANs, and raw folders."
        ) from exc
