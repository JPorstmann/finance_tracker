from dotenv import load_dotenv

from finance_tracker.paths import PROJECT_ROOT


ENV_FILE = PROJECT_ROOT / ".env"


def load_environment() -> None:
    """
    Load environment variables from the project's .env file.

    Raises:
        FileNotFoundError: If the .env file does not exist.
    """
    if not ENV_FILE.exists():
        raise FileNotFoundError(
            f"Environment file not found: {ENV_FILE}"
        )

    loaded = load_dotenv(
        dotenv_path=ENV_FILE,
        override=False,
    )

    if not loaded:
        raise RuntimeError(
            f"Environment file could not be loaded: {ENV_FILE}"
        )