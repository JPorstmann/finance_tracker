"""Safely launch Finance Tracker with a wholly fictional, isolated database.

Usage (from project root): uv run python scripts/run_demo.py [--rebuild]
The demo workspace is inside the already Git-ignored data/ directory.
No real account configuration or financial records are copied into it.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "data" / "demo_runtime"
MARKER = WORKSPACE / ".finance_tracker_fictional_demo"
COPY_DIRS = ("src", "migrations", "assets")
COPY_FILES = ("app.py", "alembic.ini")
SKIP_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def build_workspace(rebuild: bool) -> None:
    if WORKSPACE.exists():
        if not MARKER.is_file():
            raise RuntimeError(
                f"Refusing to use {WORKSPACE}: it was not created by this demo launcher."
            )
        if not rebuild:
            return
        shutil.rmtree(WORKSPACE)

    WORKSPACE.mkdir(parents=True, exist_ok=False)
    try:
        for name in COPY_DIRS:
            source = ROOT / name
            if not source.is_dir():
                raise FileNotFoundError(f"Required directory missing: {source}")
            shutil.copytree(
                source,
                WORKSPACE / name,
                ignore=shutil.ignore_patterns(*SKIP_NAMES, "*.pyc", "*.pyo"),
            )
        for name in COPY_FILES:
            source = ROOT / name
            if not source.is_file():
                raise FileNotFoundError(f"Required file missing: {source}")
            shutil.copy2(source, WORKSPACE / name)
        (WORKSPACE / "scripts").mkdir()
        (WORKSPACE / "demo").mkdir()
        shutil.copy2(ROOT / "scripts" / "create_demo_database.py", WORKSPACE / "scripts" / "create_demo_database.py")
        shutil.copy2(ROOT / "demo" / "demo_accounts.yaml", WORKSPACE / "demo" / "demo_accounts.yaml")
        (WORKSPACE / "config").mkdir()
        (WORKSPACE / "data").mkdir()

        env = demo_environment()
        subprocess.run(
            [sys.executable, "scripts/create_demo_database.py"],
            cwd=WORKSPACE,
            env=env,
            check=True,
        )
        MARKER.write_text("Fictional Finance Tracker demo workspace.\n", encoding="utf-8")
    except Exception:
        # Only delete the workspace this run created, never any user's files.
        shutil.rmtree(WORKSPACE)
        raise


def demo_environment() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("FINANCE_DB_URL", None)
    # Ensure Python imports finance_tracker from the isolated workspace, not
    # from the main checkout's editable package installation.
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(WORKSPACE / "src"), env.get("PYTHONPATH", "")))
    )
    env["FINANCE_DB_URL"] = f"sqlite:///{(WORKSPACE / 'data' / 'demo.db').as_posix()}"
    return env


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="Regenerate fictional data in the guarded demo workspace")
    parser.add_argument("--port", type=int, default=8502, help="Streamlit localhost port (default: 8502)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if not (ROOT / "demo" / "demo_accounts.yaml").is_file():
        parser.error("Demo template is missing: demo/demo_accounts.yaml")
    build_workspace(args.rebuild)
    print("Fictional demo only. Private configuration and databases were not copied.", flush=True)
    print(f"Open http://localhost:{args.port}", flush=True)
    try:
        subprocess.run(
            [
                sys.executable, "-m", "streamlit", "run", "app.py",
                "--server.port", str(args.port),
                "--server.address", "127.0.0.1",
            ],
            cwd=WORKSPACE,
            env=demo_environment(),
            check=True,
        )
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
