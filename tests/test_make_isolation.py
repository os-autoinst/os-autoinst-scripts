# Copyright SUSE LLC
"""Tests for network isolation of unit test targets."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

MAKE = shutil.which("make") or "make"
REPO_ROOT = Path(__file__).resolve().parent.parent


def dry_run(target: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key not in {"ISOLATE", "MAKEFLAGS", "MFLAGS"}}
    return subprocess.run(
        [MAKE, "-C", str(REPO_ROOT), "-n", target, *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )


@pytest.mark.parametrize("target", ["test-bash", "test-python", "test-with-coverage"])
def test_test_targets_default_to_network_isolation(target: str) -> None:
    result = dry_run(target)
    assert "unshare -r -n" in result.stdout


def test_isolation_can_be_disabled() -> None:
    for target in ("test-bash", "test-python", "test-with-coverage"):
        result = dry_run(target, "ISOLATE=0")
        assert "unshare -r -n" not in result.stdout
