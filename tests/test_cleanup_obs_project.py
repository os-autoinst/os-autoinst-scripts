# Copyright SUSE LLC
"""Unit tests for cleanup-obs-project."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import logging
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
    for key in ("OSC", "PREFIX", "BUILD_TAG"):
        monkeypatch.delenv(key, raising=False)


def test_help() -> None:
    result = runner.invoke(cleanup_obs.app, ["--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "project" in result.output


def test_no_project_is_rejected(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    result = runner.invoke(cleanup_obs.app, [])
    assert result.exit_code == 2
    mock_run.assert_not_called()


def test_refuses_without_force(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="openQA\nos-autoinst\nopenQA-test\n")
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing"])
    assert result.exit_code == 2
    assert "Refusing to delete packages of 'devel:openQA:testing' without --force" in result.output
    assert "openQA" in result.output
    assert "os-autoinst" in result.output
    assert "openQA-test" not in result.output
    assert mock_run.call_count == 1
    assert mock_run.call_args.args[0] == ["osc", "ls", "devel:openQA:testing"]


def test_old_confirmation_does_not_delete(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n")
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing", "I am sure"])
    assert result.exit_code == 2
    assert "Refusing" in result.output
    assert mock_run.call_count == 1


def test_force_empty_project(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="")
    result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing"])
    assert result.exit_code == 0
    assert "'devel:openQA:testing' contains no packages, nothing to do" in result.output
    assert mock_run.call_count == 1


def test_force_deletes_packages_with_attribution(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\nos-autoinst\nsomething-test\n"),
        subprocess.CompletedProcess(["osc"], 0),
        subprocess.CompletedProcess(["osc"], 0),
    ]
    result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing"])
    assert result.exit_code == 0
    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls[0] == ["osc", "ls", "devel:openQA:testing"]
    assert calls[1] == [
        "osc",
        "rdelete",
        "-m",
        "Cleaning up openQA to allow triggering new jobs (cleanup-obs-project)",
        "devel:openQA:testing",
        "openQA",
    ]
    assert calls[2] == [
        "osc",
        "rdelete",
        "-m",
        "Cleaning up os-autoinst to allow triggering new jobs (cleanup-obs-project)",
        "devel:openQA:testing",
        "os-autoinst",
    ]


def test_force_reports_deleted_packages(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mock_basic_config = mocker.patch("logging.basicConfig")
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n"),
        subprocess.CompletedProcess(["osc"], 0),
    ]
    with caplog.at_level(logging.INFO):
        result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing"])
    assert result.exit_code == 0
    mock_basic_config.assert_called_once_with(level=logging.INFO, format="%(levelname)s: %(message)s")
    assert "Deleting openQA from devel:openQA:testing" in caplog.text


def test_force_uses_build_tag_for_attribution(mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUILD_TAG", "jenkins-42")
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n"),
        subprocess.CompletedProcess(["osc"], 0),
    ]
    result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing"])
    assert result.exit_code == 0
    assert mock_run.call_args_list[1].args[0][3] == "Cleaning up openQA to allow triggering new jobs (jenkins-42)"


def test_force_with_explicit_packages_skips_listing(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [subprocess.CompletedProcess(["osc"], 0), subprocess.CompletedProcess(["osc"], 0)]
    result = runner.invoke(
        cleanup_obs.app, ["--force", "--package", "openQA", "--package=os-autoinst", "devel:openQA:testing"]
    )
    assert result.exit_code == 0
    calls = [call.args[0] for call in mock_run.call_args_list]
    assert [cmd[-2:] for cmd in calls] == [["devel:openQA:testing", "openQA"], ["devel:openQA:testing", "os-autoinst"]]
    assert all("rdelete" in cmd for cmd in calls)


def test_force_listing_failure_is_fatal(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"])
    result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing"])
    assert result.exit_code == 1
    assert "ERROR: failed to list packages of 'devel:openQA:testing'" in result.output
    assert mock_run.call_count == 1


def test_force_delete_failure_is_fatal(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n"),
        subprocess.CalledProcessError(1, ["osc", "rdelete"]),
    ]
    result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing"])
    assert result.exit_code == 1
    assert "ERROR: failed to clean up packages of 'devel:openQA:testing'" in result.output
    assert mock_run.call_count == 2


def test_refusal_listing_failure_is_fatal(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"])
    result = runner.invoke(cleanup_obs.app, ["devel:openQA:testing"])
    assert result.exit_code == 1
    assert "ERROR: failed to list packages of 'devel:openQA:testing'" in result.output
    assert mock_run.call_count == 1


def test_missing_package_argument_is_rejected(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    result = runner.invoke(cleanup_obs.app, ["--force", "--package"])
    assert result.exit_code == 2
    mock_run.assert_not_called()


def test_force_with_confirmation_argument_is_rejected(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    result = runner.invoke(cleanup_obs.app, ["--force", "devel:openQA:testing", "I am sure"])
    assert result.exit_code == 2
    assert "unexpected confirmation argument with --force" in result.output
    mock_run.assert_not_called()
