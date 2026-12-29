# Copyright SUSE LLC
"""Unit tests for common.obs."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from common import obs

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.fixture(autouse=True)
def clean_osc_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("OSC", "PREFIX", "BUILD_TAG"):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize(
    ("osc_cmd_str", "env", "expected"),
    [
        ("retry -- osc", {}, ["retry", "--", "osc"]),
        ("retry -- osc", {"OSC": "env osc"}, ["retry", "--", "osc"]),
        (None, {"OSC": "custom osc"}, ["custom", "osc"]),
        (None, {"OSC": "custom osc", "PREFIX": "pre"}, ["custom", "osc"]),
        (None, {"PREFIX": "pre"}, ["pre", "osc"]),
        (None, {}, ["osc"]),
    ],
)
def test_osc_command(
    monkeypatch: pytest.MonkeyPatch,
    osc_cmd_str: str | None,
    env: dict[str, str],
    expected: list[str],
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert obs.osc_command(osc_cmd_str) == expected


def test_list_packages_filters_test_packages_and_blanks(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(
        ["osc"], 0, stdout=" openQA \n\nos-autoinst-test\nos-autoinst\n"
    )
    assert obs.list_packages("devel:openQA") == ["openQA", "os-autoinst"]
    mock_run.assert_called_once_with(["osc", "ls", "devel:openQA"], check=True, capture_output=True, text=True)


def test_list_packages_empty_project(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="")
    assert obs.list_packages("devel:openQA:testing") == []


def test_list_packages_propagates_failure(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"])
    with pytest.raises(subprocess.CalledProcessError):
        obs.list_packages("devel:openQA:testing")


def test_list_packages_uses_runner() -> None:
    runner = Mock(return_value=subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n"))
    assert obs.list_packages("devel:openQA", "osc", runner=runner) == ["openQA"]
    runner.assert_called_once_with(["osc", "ls", "devel:openQA"])


def test_delete_packages_from_obs_project_uses_build_tag(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BUILD_TAG", "jenkins-trigger-openQA_in_openQA-TW-42")
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = [
        subprocess.CompletedProcess(["osc"], 0, stdout="openQA\nos-autoinst\nsomething-test\n"),
        subprocess.CompletedProcess(["osc"], 0),
        subprocess.CompletedProcess(["osc"], 0),
    ]
    assert obs.delete_packages_from_obs_project("devel:openQA:testing") == ["openQA", "os-autoinst"]
    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls == [
        ["osc", "ls", "devel:openQA:testing"],
        [
            "osc",
            "rdelete",
            "-m",
            "Cleaning up openQA to allow triggering new jobs (jenkins-trigger-openQA_in_openQA-TW-42)",
            "devel:openQA:testing",
            "openQA",
        ],
        [
            "osc",
            "rdelete",
            "-m",
            "Cleaning up os-autoinst to allow triggering new jobs (jenkins-trigger-openQA_in_openQA-TW-42)",
            "devel:openQA:testing",
            "os-autoinst",
        ],
    ]


def test_delete_packages_defaults_to_manual_reason(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0)
    obs.delete_packages_from_obs_project("devel:openQA:testing", packages=["openQA"])
    assert mock_run.call_args.args[0] == [
        "osc",
        "rdelete",
        "-m",
        "Cleaning up openQA to allow triggering new jobs (manual)",
        "devel:openQA:testing",
        "openQA",
    ]


def test_delete_packages_explicit_reason_overrides_build_tag(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BUILD_TAG", "jenkins-42")
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0)
    obs.delete_packages_from_obs_project("devel:openQA:testing", packages=["openQA"], reason="cleanup-obs-project")
    assert mock_run.call_args.args[0] == [
        "osc",
        "rdelete",
        "-m",
        "Cleaning up openQA to allow triggering new jobs (cleanup-obs-project)",
        "devel:openQA:testing",
        "openQA",
    ]


def test_delete_packages_explicit_packages_skips_listing(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0)
    obs.delete_packages_from_obs_project("devel:openQA:testing", packages=["openQA"])
    assert mock_run.call_count == 1


def test_delete_packages_empty_packages_makes_no_call(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    assert obs.delete_packages_from_obs_project("devel:openQA:testing", packages=[]) == []
    mock_run.assert_not_called()


def test_delete_packages_dry_run_does_not_call(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    assert obs.delete_packages_from_obs_project("devel:openQA:testing", packages=["openQA"], dry_run=True) == ["openQA"]
    mock_run.assert_not_called()


def test_list_packages_logs_stderr_of_failed_command(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"], stderr="project not found\n")
    with caplog.at_level("ERROR"), pytest.raises(subprocess.CalledProcessError):
        obs.list_packages("devel:openQA:testing")
    assert "Command 'osc ls devel:openQA:testing' failed: project not found" in caplog.text


def test_list_packages_logs_stdout_of_failed_command(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"], output="HTTP Error 502 Bad Gateway\n")
    with caplog.at_level("ERROR"), pytest.raises(subprocess.CalledProcessError):
        obs.list_packages("devel:openQA:testing")
    assert "Command 'osc ls devel:openQA:testing' failed: HTTP Error 502 Bad Gateway" in caplog.text


def test_delete_packages_propagates_delete_failure(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "rdelete"])
    with pytest.raises(subprocess.CalledProcessError):
        obs.delete_packages_from_obs_project("devel:openQA:testing", packages=["openQA"])


def test_delete_packages_propagates_listing_failure(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("common.obs.subprocess.run")
    mock_run.side_effect = subprocess.CalledProcessError(1, ["osc", "ls"])
    with pytest.raises(subprocess.CalledProcessError):
        obs.delete_packages_from_obs_project("devel:openQA:testing")
    assert mock_run.call_count == 1


def test_delete_packages_uses_runner() -> None:
    runner = Mock(return_value=subprocess.CompletedProcess(["osc"], 0))
    assert obs.delete_packages_from_obs_project("devel:openQA:testing", packages=["openQA"], runner=runner) == [
        "openQA"
    ]
    runner.assert_called_once()
