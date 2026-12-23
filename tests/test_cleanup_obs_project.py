# Copyright SUSE LLC
"""Unit tests for cleanup-obs-project."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

runner = CliRunner()
rootpath = pathlib.Path(__file__).parent.parent.resolve()
path = rootpath / "cleanup-obs-project"
spec = importlib.util.spec_from_file_location(
    "cleanup_obs",
    path,
    loader=importlib.machinery.SourceFileLoader("cleanup_obs", str(path)),
)
assert spec is not None
assert spec.loader is not None
cleanup_obs = importlib.util.module_from_spec(spec)
sys.modules["cleanup_obs"] = cleanup_obs
spec.loader.exec_module(cleanup_obs)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("OSC", "PREFIX"):
        monkeypatch.delenv(key, raising=False)


def test_no_project_is_rejected(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    result = runner.invoke(cleanup_obs.app, [])
    assert result.exit_code == 2
    mock_run.assert_not_called()


@pytest.mark.parametrize("args", [["devel:openQA:testing"], ["devel:openQA:testing", "maybe"]])
def test_missing_or_wrong_confirmation_is_rejected(mocker: MockerFixture, args: list[str]) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    result = runner.invoke(cleanup_obs.app, args)
    assert result.exit_code == 2
    assert "Skipping, pass 'I am sure' as 2nd argument to confirm" in result.output
    mock_run.assert_not_called()


def test_confirmed_cleanup_deletes_non_test_packages(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\nos-autoinst\nopenQA-test\n"),
        subprocess.CompletedProcess(["osc"], 0),
        subprocess.CompletedProcess(["osc"], 0),
    ]
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing", "I am sure"])
    assert result.exit_code == 0
    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls[0] == ["osc", "ls", "devel:openQA:testing"]
    assert calls[1] == [
        "osc",
        "rdelete",
        "-m",
        "Cleaning up openQA to allow triggering new jobs",
        "devel:openQA:testing",
        "openQA",
    ]
    assert calls[2] == [
        "osc",
        "rdelete",
        "-m",
        "Cleaning up os-autoinst to allow triggering new jobs",
        "devel:openQA:testing",
        "os-autoinst",
    ]


def test_empty_project_is_a_noop(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="")
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing", "I am sure"])
    assert result.exit_code == 0
    assert mock_run.call_count == 1


def test_listing_failure_is_fatal(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"])
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing", "I am sure"])
    assert result.exit_code == 1
    assert "ERROR: failed to clean up packages of 'devel:openQA:testing'" in result.output
    assert mock_run.call_count == 1


def test_delete_failure_is_fatal(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n"),
        subprocess.CalledProcessError(1, ["osc", "rdelete"]),
    ]
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing", "I am sure"])
    assert result.exit_code == 1
    assert "ERROR: failed to clean up packages of 'devel:openQA:testing'" in result.output
    assert mock_run.call_count == 2
