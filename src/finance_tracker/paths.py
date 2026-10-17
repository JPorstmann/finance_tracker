from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
ASSETS_DIR = PROJECT_ROOT / "assets"

ACCOUNTS_CONFIG = CONFIG_DIR / "accounts.yaml"

FINANCE_DB = DATA_DIR / "finance.db"
TEST_FINANCE_DB = DATA_DIR / "test_finance.db"

def resolve_project_path(path: str | Path) -> Path:
    """
    Resolve a project-relative path against the project root.

    Args:
        path: Absolute or project-relative path.

    Returns:
        Absolute resolved path.
    """
    path = Path(path)

    if path.is_absolute():
        return path

    return PROJECT_ROOT / path