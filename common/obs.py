# Copyright SUSE LLC
"""Helpers for listing and cleaning up OBS projects."""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
from collections.abc import Callable, Sequence

log = logging.getLogger(__name__)

OscRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def osc_command(osc_cmd_str: str | None = None) -> list[str]:
    """Return the osc command tokens from an explicit string or environment."""
    if osc_cmd_str:
        return shlex.split(osc_cmd_str)
    osc_cmd = os.environ.get("OSC", "")
    if not osc_cmd:
        prefix = os.environ.get("PREFIX", "")
        osc_cmd = f"{prefix} osc" if prefix else "osc"
    return shlex.split(osc_cmd)


def _run_checked(cmd: list[str], runner: OscRunner | None) -> subprocess.CompletedProcess[str]:
    if runner is not None:
        return runner(cmd)
    try:
        return subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        detail = "\n".join(text.strip() for text in (e.stdout, e.stderr) if text and text.strip())
        if detail:
            log.exception("Command '%s' failed: %s", " ".join(cmd), detail)
        raise


def list_packages(
    obs_project: str,
    osc_cmd_str: str | None = None,
    *,
    runner: OscRunner | None = None,
) -> list[str]:
    """Return packages of an OBS project except test packages; raise on `osc ls` failure."""
    cmd = [*osc_command(osc_cmd_str), "ls", obs_project]
    res = _run_checked(cmd, runner)
    return [
        package
        for line in (res.stdout or "").splitlines()
        if (package := line.strip()) and not package.endswith("-test")
    ]


def delete_packages(  # ruff: ignore[too-many-parameters]
    obs_project: str,
    packages: Sequence[str],
    osc_cmd_str: str | None = None,
    *,
    reason: str | None = None,
    dry_run: bool = False,
    runner: OscRunner | None = None,
) -> list[str]:
    """Delete the given packages from an OBS project; raise on `osc rdelete` failure."""
    delete_reason = reason or os.environ.get("BUILD_TAG") or "manual"
    deleted: list[str] = []
    for package in packages:
        cmd = [
            *osc_command(osc_cmd_str),
            "rdelete",
            "-m",
            f"Cleaning up {package} to allow triggering new jobs ({delete_reason})",
            obs_project,
            package,
        ]
        if dry_run:
            log.info("[dry-run] Would execute: %s", " ".join(cmd))
        else:
            log.info("Deleting %s from %s", package, obs_project)
            _run_checked(cmd, runner)
        deleted.append(package)
    return deleted


def delete_packages_from_obs_project(  # ruff: ignore[too-many-parameters]
    obs_project: str,
    osc_cmd_str: str | None = None,
    *,
    packages: Sequence[str] | None = None,
    reason: str | None = None,
    dry_run: bool = False,
    runner: OscRunner | None = None,
) -> list[str]:
    """List and delete packages of an OBS project, or delete only the given packages."""
    selected = list_packages(obs_project, osc_cmd_str, runner=runner) if packages is None else list(packages)
    return delete_packages(
        obs_project,
        selected,
        osc_cmd_str,
        reason=reason,
        dry_run=dry_run,
        runner=runner,
    )
