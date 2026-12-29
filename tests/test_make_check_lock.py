# Copyright SUSE LLC
"""Tests for the check-lock Makefile target that keeps uv.lock in sync."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

MAKE = shutil.which("make") or "make"
REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL_CONFIG_FILES = ("pyproject.toml", "uv.lock", "Makefile", ".setup.mk")

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")


def run_check_lock(directory: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [MAKE, "-C", str(directory), "check-lock"], capture_output=True, text=True, check=False, env=env
    )


def test_check_lock_accepts_the_committed_lock() -> None:
    result = run_check_lock(REPO_ROOT)
    assert result.returncode == 0, result.stderr


def test_check_lock_rejects_a_lock_that_does_not_match_pyproject(tmp_path: Path) -> None:
    for name in TOOL_CONFIG_FILES:
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    pyproject = tmp_path / "pyproject.toml"
    content = pyproject.read_text()
    drifted = content.replace('"vulture",', '"vulture==2.16",')
    assert drifted != content
    pyproject.write_text(drifted)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_uv = fake_bin / "uv"
    fake_uv.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "lock" ] && [ "$2" = "--check" ] && grep -q "vulture==2.16" pyproject.toml; then\n'
        "    echo 'error: lockfile needs to be updated' >&2\n"
        "    exit 1\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_uv.chmod(0o755)
    env = os.environ | {"PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"}
    result = run_check_lock(tmp_path, env=env)
    assert result.returncode != 0
    assert "needs to be updated" in result.stderr
