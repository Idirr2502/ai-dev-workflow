"""Shared fixtures: make the production-template hooks importable and build fake projects."""

import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TEMPLATE = REPO / "templates" / "production"
HOOKS_DIR = TEMPLATE / ".claude" / "hooks"
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(REPO / "scripts"))


def render(text: str, **values: str) -> str:
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def write_wrapper(path: Path, target: str) -> None:
    """Executable shell wrapper: lets a fake `.venv/bin/<tool>` call a real tool."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\nexec "{target}" "$@"\n')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture(autouse=True)
def isolated_tmpdir(tmp_path_factory, monkeypatch):
    """Hook marker/state files go to a per-test temp dir, never the real /tmp."""
    sandbox = tmp_path_factory.mktemp("sandbox")
    monkeypatch.setattr(tempfile, "tempdir", str(sandbox))
    return sandbox


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A rendered production project (no `.venv`) and CLAUDE_PROJECT_DIR pointing at it."""
    root = tmp_path / "proj"
    root.mkdir()
    pyproject = (TEMPLATE / "pyproject.toml").read_text()
    (root / "pyproject.toml").write_text(render(pyproject, name="demo", package="demo"))
    (root / "src" / "demo").mkdir(parents=True)
    (root / "tests").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    return root


@pytest.fixture
def venv(project):
    """Give the project a `.venv` whose ruff and python are the ones running the tests."""
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff is not on PATH (run tests with `uv run --with ruff`)")
    write_wrapper(project / ".venv" / "bin" / "ruff", ruff)
    write_wrapper(project / ".venv" / "bin" / "python", sys.executable)
    return project / ".venv"


def has_git() -> bool:
    return shutil.which("git") is not None and os.name == "posix"


def pytest_addoption(parser):
    parser.addoption(
        "--run-slow",
        action="store_true",
        help="run acceptance tests that need uv, network, git",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: acceptance tests (real uv/pre-commit); need --run-slow"
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-slow"):
        return
    skip = pytest.mark.skip(reason="slow acceptance test: pass --run-slow")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)
