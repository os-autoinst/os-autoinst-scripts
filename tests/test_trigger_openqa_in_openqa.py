# Copyright SUSE LLC
# ruff: file-ignore[boolean-annotated-positional-parameter]
"""Unit tests for trigger-openqa_in_openqa."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import logging
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import pytest
import typer
from typer.testing import CliRunner

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

rootpath = pathlib.Path(__file__).parent.parent.resolve()
path = rootpath / "trigger-openqa_in_openqa"
spec = importlib.util.spec_from_file_location(
    "trigger_openqa",
    path,
    loader=importlib.machinery.SourceFileLoader("trigger_openqa", str(path)),
)
assert spec is not None
assert spec.loader is not None
trigger_openqa = importlib.util.module_from_spec(spec)
sys.modules["trigger_openqa"] = trigger_openqa
spec.loader.exec_module(trigger_openqa)

runner = CliRunner()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "src_project",
        "target_host",
        "target_host_proto",
        "dry_run",
        "tw_openqa_host",
        "tw_group_id",
        "openqa_cli",
        "arch",
        "machine",
        "BUILD_TAG",
        "client_prefix",
        "flavor",
        "version",
        "FULL",
        "full_run_args",
        "group_id",
        "osc",
        "staging_project",
        "dst_project",
        "scenario_definitions",
    ):
        monkeypatch.delenv(key, raising=False)


def make_trigger(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, **config: Any) -> Any:
    monkeypatch.chdir(tmp_path)
    defaults = {"src_project": "devel:openQA", "osc": "osc"}
    defaults.update(config)
    return trigger_openqa.Trigger(trigger_openqa.Config(**defaults))


def completed(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["cmd"], 0, stdout=stdout, stderr="")


def test_help() -> None:
    result = runner.invoke(trigger_openqa.app, ["--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "trigger-openqa_in_openqa" in result.output


def test_missing_src_project_via_cli() -> None:
    result = runner.invoke(trigger_openqa.app, [])
    assert result.exit_code == 1


def test_cli_reads_environment_and_cli_option_overrides_it(mocker: MockerFixture) -> None:
    configs: list[Any] = []

    def fake_run(self: Any) -> int:
        configs.append(self.config)
        return 0

    mocker.patch.object(trigger_openqa.Trigger, "run", autospec=True, side_effect=fake_run)
    result = runner.invoke(
        trigger_openqa.app,
        ["--src-project", "cli-project"],
        env={
            "src_project": "env-project",
            "dry_run": "1",
            "FULL": "1",
            "BUILD_TAG": "jenkins-tag",
            "osc": "myosc",
            "openqa_cli": "mycli",
            "tw_openqa_host": "https://tw.example.com",
        },
    )
    assert result.exit_code == 0
    config = configs[0]
    assert config.src_project == "cli-project"
    assert config.staging_project == "cli-project:testing"
    assert config.dst_project == "cli-project:tested"
    assert config.dry_run is True
    assert config.full_run is True
    assert config.build_tag == "jenkins-tag"
    assert config.osc == "myosc"
    assert config.openqa_cli == "mycli"
    assert config.tw_openqa_host == "https://tw.example.com"


def test_missing_src_project_logs_error(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        assert trigger_openqa.Trigger(trigger_openqa.Config()).run() == 1
    assert "src_project must be set explicitly" in caplog.text


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (
            {"src_project": "devel:openQA"},
            ("devel:openQA:testing", "devel:openQA:tested", "retry -e -- osc", "retry -e -- openqa-cli"),
        ),
        ({"src_project": ""}, ("", "", "retry -e -- osc", "retry -e -- openqa-cli")),
        (
            {"src_project": "p", "staging_project": "s", "dst_project": "d", "osc": "myosc", "openqa_cli": "mycli"},
            ("s", "d", "myosc", "mycli"),
        ),
    ],
)
def test_config_defaults(config: dict[str, str], expected: tuple[str, str, str, str]) -> None:
    cfg = trigger_openqa.Config(**config)
    assert cfg.staging_project == expected[0]
    assert cfg.dst_project == expected[1]
    assert cfg.osc == expected[2]
    assert cfg.openqa_cli == expected[3]


@pytest.mark.parametrize(
    ("build_tag", "expected"),
    [
        ("", ""),
        ("jenkins-trigger-openQA_in_openQA-1234-a-b", ":1234.a.b"),
        ("other-tag-1", "other.tag.1"),
    ],
)
def test_build_from_build_tag(build_tag: str, expected: str) -> None:
    assert trigger_openqa.build_from_build_tag(build_tag) == expected


def test_run_command(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed("out"))
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    result = t.run_command(["osc", "ls", "proj"], capture=True)
    assert result.stdout == "out"
    mock_run.assert_called_once_with(["osc", "ls", "proj"], check=True, capture_output=True, text=True)


def test_run_command_logs_captured_failure(
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mocker.patch(
        "trigger_openqa.subprocess.run",
        side_effect=subprocess.CalledProcessError(1, ["osc"], output="stdout detail", stderr="stderr detail"),
    )
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    with caplog.at_level(logging.ERROR), pytest.raises(subprocess.CalledProcessError):
        t.run_command(["osc", "ls", "proj"], capture=True)
    assert "stdout detail" in caplog.text
    assert "stderr detail" in caplog.text


def test_run_command_dry_run_skips_mutating(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p", dry_run=True))
    with caplog.at_level(logging.INFO):
        result = t.run_command(["osc", "release"], mutating=True)
    assert result.returncode == 0
    mock_run.assert_not_called()
    assert "[dry-run] Would execute: osc release" in caplog.text
    t.run_command(["osc", "ls"], mutating=False)
    mock_run.assert_called_once()


def test_osc_and_debug_osc(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed("res"))
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p", osc="retry -e -- osc"))
    with caplog.at_level(logging.DEBUG):
        t.debug_osc("cat", "proj/pkg/pkg.changes", capture=True)
    mock_run.assert_called_once_with(
        ["retry", "-e", "--", "osc", "cat", "proj/pkg/pkg.changes"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "osc cat proj/pkg/pkg.changes" in caplog.text


def test_list_packages_uses_common_obs(mocker: MockerFixture) -> None:
    mock_run = mocker.patch(
        "trigger_openqa.subprocess.run",
        return_value=completed("openQA\nos-autoinst\nopenQA-test\n"),
    )
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p", osc="osc"))
    assert t.list_packages("devel:openQA:tested") == ["openQA", "os-autoinst"]
    mock_run.assert_called_once_with(["osc", "ls", "devel:openQA:tested"], check=True, capture_output=True, text=True)


def test_cleanup_released_packages_none(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    with caplog.at_level(logging.WARNING):
        t.cleanup_released_packages("proj")
    assert "Not cleaning up 'proj' as this run did not release any packages" in caplog.text


def test_cleanup_released_packages_dry_run(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = make_trigger(tmp_path, monkeypatch, dry_run=True, build_tag="build-1")
    t.released_packages = ["openQA"]
    with caplog.at_level(logging.INFO):
        t.cleanup_released_packages("proj")
    mock_run.assert_not_called()
    assert "rdelete" in caplog.text
    assert "openQA" in caplog.text


@pytest.mark.parametrize(
    ("build_tag", "expected_reason"),
    [
        ("jenkins-trigger-openQA_in_openQA-42", "jenkins-trigger-openQA_in_openQA-42"),
        ("", "cleanup-obs-project"),
    ],
)
def test_cleanup_released_packages_deletes_only_released(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
    build_tag: str,
    expected_reason: str,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed())
    t = make_trigger(tmp_path, monkeypatch, build_tag=build_tag)
    t.released_packages = ["openQA"]
    with caplog.at_level(logging.INFO):
        t.cleanup_released_packages("proj")
    mock_run.assert_called_once_with(
        [
            "osc",
            "rdelete",
            "-m",
            f"Cleaning up openQA to allow triggering new jobs ({expected_reason})",
            "proj",
            "openQA",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "Cleaning up packages released by this run from 'proj': openQA" in caplog.text


def test_latest_published_tw_builds(mocker: MockerFixture) -> None:
    response = mocker.MagicMock()
    response.json.return_value = {
        "build_results": [
            {"build": "2026", "version": "Tumbleweed", "tag": {"description": "published"}},
            {"build": "2027", "version": "Tumbleweed", "tag": {"description": "published"}},
            {"build": "2028", "version": "Leap", "tag": {"description": "published"}},
            {"build": "2029", "version": "Tumbleweed", "tag": {"description": "testing"}},
            {"build": "2030", "version": "Tumbleweed"},
        ],
    }
    mock_get = mocker.patch("trigger_openqa.httpx.get", return_value=response)
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    assert t._latest_published_tw_builds("1") == ["2027", "2026"]
    mock_get.assert_called_once_with(
        "https://openqa.opensuse.org/group_overview/1.json",
        follow_redirects=True,
        timeout=60,
    )
    response.raise_for_status.assert_called_once()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"build_results": None},
        {"build_results": 5},
        {"build_results": ["bad", {"build": "2031", "version": "Tumbleweed", "tag": None}]},
        {"build_results": [{"build": 2032, "version": "Tumbleweed", "tag": {"description": "published"}}]},
    ],
)
def test_latest_published_tw_builds_ignores_malformed_fields(
    mocker: MockerFixture,
    payload: Any,
) -> None:
    response = mocker.MagicMock()
    response.json.return_value = payload
    mocker.patch("trigger_openqa.httpx.get", return_value=response)
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    assert not t._latest_published_tw_builds("1")


def test_latest_published_tw_builds_retries_http_errors(mocker: MockerFixture) -> None:
    response = mocker.MagicMock()
    response.json.return_value = {
        "build_results": [{"build": "2026", "version": "Tumbleweed", "tag": {"description": "published"}}],
    }
    mock_get = mocker.patch(
        "trigger_openqa.httpx.get",
        side_effect=[trigger_openqa.httpx.ConnectError("transient"), response],
    )
    mocker.patch("tenacity.nap.time.sleep")
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    assert t._latest_published_tw_builds("1") == ["2026"]
    assert mock_get.call_count == 2


def test_get_image_filters_assets(mocker: MockerFixture) -> None:
    mocker.patch(
        "trigger_openqa.subprocess.run",
        side_effect=[
            completed(
                '{"assets": ['
                "null, "
                '{"name": null, "size": 1}, '
                '{"name": "Tumbleweed-x86_64-2026-minimalx@uefi.qcow", "size": null}, '
                '{"name": "other.qcow", "size": 1}, '
                '{"name": "Tumbleweed-x86_64-2026-minimalx@uefi.qcow", "size": 2}]}',
            ),
            completed('{"assets": null}'),
            completed("[]"),
            completed('{"assets": 5}'),
        ],
    )
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p", openqa_cli="openqa-cli"))
    assert t._get_image("Tumbleweed-x86_64-2026-minimalx@uefi.qcow") == "Tumbleweed-x86_64-2026-minimalx@uefi.qcow"
    assert not t._get_image("does-not-exist")
    assert not t._get_image("does-not-exist")
    assert not t._get_image("does-not-exist")


@pytest.mark.parametrize(
    ("image_type", "build", "expected_pattern"),
    [
        ("qcow", "2026", r"Tumbleweed-x86_64-2026-minimalx@uefi\.qcow"),
        ("iso", "2026", r"Tumbleweed-NET-x86_64-Snapshot2026-Media\.iso$"),
    ],
)
def test_find_latest_published_tumbleweed_image(
    mocker: MockerFixture,
    image_type: str,
    build: str,
    expected_pattern: str,
) -> None:
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    mocker.patch.object(t, "_latest_published_tw_builds", return_value=[build])
    mock_get = mocker.patch.object(t, "_get_image", return_value="image")
    assert t.find_latest_published_tumbleweed_image(image_type) == "image"
    mock_get.assert_called_once_with(expected_pattern)


def test_find_latest_published_tumbleweed_image_no_builds(
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    mocker.patch.object(t, "_latest_published_tw_builds", return_value=[])
    with caplog.at_level(logging.WARNING), pytest.raises(typer.Exit) as exc:
        t.find_latest_published_tumbleweed_image()
    assert exc.value.exit_code == 1
    assert "Unable to find latest published Tumbleweed builds." in caplog.text


def test_find_latest_published_tumbleweed_image_no_image(
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p"))
    mocker.patch.object(t, "_latest_published_tw_builds", return_value=["2026", "2025"])
    mocker.patch.object(t, "_get_image", return_value="")
    with caplog.at_level(logging.WARNING), pytest.raises(typer.Exit) as exc:
        t.find_latest_published_tumbleweed_image()
    assert exc.value.exit_code == 2
    assert "Unable to determine qcow image for Tumbleweed build '2026'" in caplog.text
    assert "Unable to determine qcow image for Tumbleweed build '2025'" in caplog.text


def test_download_latest_published_tumbleweed_image_same_host(
    mocker: MockerFixture,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = trigger_openqa.Trigger(
        trigger_openqa.Config(
            src_project="p",
            tw_openqa_host="https://openqa.opensuse.org",
            build_tag="jenkins-trigger-openQA_in_openQA-42",
        ),
    )
    mocker.patch.object(t, "find_latest_published_tumbleweed_image", return_value="image.qcow")
    t.download_latest_published_tumbleweed_image()
    assert t.qcow == "image.qcow"
    assert t.build == ":42"
    mock_run.assert_not_called()


def test_download_latest_published_tumbleweed_image_different_host(
    mocker: MockerFixture,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed())
    t = trigger_openqa.Trigger(
        trigger_openqa.Config(
            src_project="p",
            target_host="example.com",
            tw_openqa_host="https://tw.example.com",
            client_prefix="nice",
        ),
    )
    mocker.patch.object(t, "find_latest_published_tumbleweed_image", return_value="image.qcow")
    t.download_latest_published_tumbleweed_image()
    mock_run.assert_called_once_with(
        [
            "nice",
            "wget",
            "-c",
            "https://tw.example.com/assets/hdd/image.qcow",
            "-O",
            "/var/lib/openqa/factory/hdd/image.qcow",
        ],
        check=True,
        capture_output=False,
        text=True,
    )


def test_last_revision_same_project(mocker: MockerFixture) -> None:
    mock_run = mocker.patch(
        "trigger_openqa.subprocess.run",
        return_value=completed("header\nMon Jan 1 - Update to version 20240101.abcdef:\n"),
    )
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p", osc="osc"))
    assert t.last_revision("devel:openQA:tested", "openQA", "devel:openQA:tested") == "abcdef"
    mock_run.assert_called_once_with(
        ["osc", "cat", "devel:openQA:tested/openQA/openQA.changes"],
        check=True,
        capture_output=True,
        text=True,
    )


def test_update_changesrevision_warns_when_parameter_missing(
    tmp_path: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    servicedata = tmp_path / "_servicedata"
    servicedata.write_text("<servicedata></servicedata>", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        trigger_openqa._update_changesrevision(servicedata, "newrev")
    assert "No changesrevision parameter found" in caplog.text
    assert servicedata.read_text(encoding="utf-8") == "<servicedata></servicedata>"


def test_last_revision_other_project_no_revision(mocker: MockerFixture) -> None:
    mock_run = mocker.patch(
        "trigger_openqa.subprocess.run",
        return_value=completed("Update to version without revision format\n"),
    )
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="p", osc="osc"))
    assert not t.last_revision("src", "openQA", "dst")
    mock_run.assert_called_once_with(
        ["osc", "cat", "src/openQA/_service:obs_scm:openQA.changes"],
        check=True,
        capture_output=True,
        text=True,
    )


def _setup_checkout(tmp_path: pathlib.Path, service_count: int = 1, old_rev: str = "oldrev") -> pathlib.Path:
    checkout = tmp_path / "devel:openQA" / "openQA"
    sources = checkout / ".osc" / "sources"
    sources.mkdir(parents=True)
    (checkout / "_servicedata").write_text(
        f'<servicedata><service name="obs_scm"><param name="changesrevision">{old_rev}</param></service></servicedata>',
        encoding="utf-8",
    )
    (sources / "_servicedata").write_text(
        f'<servicedata><service name="obs_scm"><param name="changesrevision">{old_rev}</param></service></servicedata>',
        encoding="utf-8",
    )
    services = "".join('<service name="obs_scm"></service>' for _ in range(service_count))
    (checkout / "_service:obs_scm:_servicedata").write_text(f"<servicedata>{services}</servicedata>", encoding="utf-8")
    return checkout


def test_sync_changesrevision_commits_changed_revision(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    checkout = _setup_checkout(tmp_path)
    commands: list[list[str]] = []

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        if "cat" in cmd:
            return completed("new changes\n")
        return completed()

    mocker.patch("trigger_openqa.subprocess.run", side_effect=fake_run)
    t = make_trigger(tmp_path, monkeypatch)
    t.sync_changesrevision("devel:openQA", "openQA", "newrev")
    assert "newrev" in (checkout / "_servicedata").read_text(encoding="utf-8")
    assert (checkout / "openQA.changes").read_text(encoding="utf-8") == "new changes\n"
    checkout_path = "devel:openQA/openQA"
    assert commands == [
        ["osc", "up", checkout_path],
        ["osc", "cat", "devel:openQA:tested", "openQA", "openQA.changes"],
        ["osc", "ci", "-m", "sync changesrevision with devel:openQA:tested", checkout_path],
        ["osc", "up", "--server-side-source-service-files", checkout_path],
    ]


def test_sync_changesrevision_no_change_without_service_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    checkout = _setup_checkout(tmp_path, old_rev="same")
    (checkout / "_service:obs_scm:_servicedata").unlink()
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = make_trigger(tmp_path, monkeypatch)
    t.sync_changesrevision("devel:openQA", "openQA", "same")
    mock_run.assert_not_called()
    assert "same" in (checkout / "_servicedata").read_text(encoding="utf-8")


def test_sync_changesrevision_invalid_service_count(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _setup_checkout(tmp_path, service_count=2)
    t = make_trigger(tmp_path, monkeypatch)
    with caplog.at_level(logging.WARNING), pytest.raises(typer.Exit) as exc:
        t.sync_changesrevision("devel:openQA", "openQA", "newrev")
    assert exc.value.exit_code == 1
    assert "looks broken, please fix" in caplog.text
    assert "<service" in capsys.readouterr().err


def test_sync_changesrevision_dry_run(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = make_trigger(tmp_path, monkeypatch, dry_run=True)
    with caplog.at_level(logging.INFO):
        t.sync_changesrevision("devel:openQA", "openQA", "newrev")
    mock_run.assert_not_called()
    assert "[dry-run] Would sync changesrevision for 'devel:openQA/openQA' to 'newrev'" in caplog.text


def test_create_snapshots(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed())
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="devel:openQA", osc="osc"))
    t.create_snapshots("openQA")
    mock_run.assert_called_once_with(
        [
            "osc",
            "release",
            "--no-delay",
            "--target-project",
            "devel:openQA:testing",
            "--target-repository=openSUSE_Tumbleweed",
            "-r",
            "openSUSE_Tumbleweed",
            "-a",
            "x86_64",
            "devel:openQA",
            "openQA",
        ],
        check=True,
        capture_output=False,
        text=True,
    )


def test_create_snapshots_dry_run(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = trigger_openqa.Trigger(trigger_openqa.Config(src_project="devel:openQA", dry_run=True))
    with caplog.at_level(logging.INFO):
        t.create_snapshots("openQA")
    mock_run.assert_not_called()
    assert "[dry-run] Would execute:" in caplog.text
    assert "release --no-delay" in caplog.text


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ("2026\tx86_64\tsucceeded\n", (True, "2026\tx86_64\tsucceeded")),
        ("2026\tx86_64\tdisabled\n", (True, "2026\tx86_64\tdisabled")),
        ("2026\tx86_64\tbuilding\n", (False, "2026\tx86_64\tbuilding")),
        ("", (False, "")),
        ("a\tsucceeded\nb\tfailed\n", (False, "a\tsucceeded\nb\tfailed")),
    ],
)
def test_package_state(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    stdout: str,
    expected: tuple[bool, str],
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mock_osc = mocker.patch.object(t, "osc", return_value=completed(stdout))
    assert t._package_state("openQA") == expected
    mock_osc.assert_called_once_with(
        "results",
        "-r",
        "openSUSE_Tumbleweed",
        "-a",
        "x86_64",
        "--no-multibuild",
        "devel:openQA",
        "openQA",
        capture=True,
    )


@pytest.mark.parametrize("exists", [True, False])
def test_prepare_checkout(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    exists: bool,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    if exists:
        (tmp_path / "devel:openQA" / "openQA").mkdir(parents=True)
    mock_debug = mocker.patch.object(t, "debug_osc")
    t._prepare_checkout("openQA")
    mock_debug.assert_called_once_with(
        "up" if exists else "co",
        "--server-side-source-service-files",
        "devel:openQA/openQA",
        mutating=True,
    )


def _patch_snapshot_deps(
    t: Any,
    mocker: MockerFixture,
    packages: dict[str, Any],
    states: dict[str, str],
    failing_release: str | None = None,
) -> tuple[Any, list[tuple[str, str]]]:
    def list_packages(project: str) -> list[str]:
        packages_value = packages[project]
        if isinstance(packages_value, Exception):
            raise packages_value
        return packages_value

    mocker.patch.object(t, "list_packages", side_effect=list_packages)
    mocker.patch.object(t, "last_revision", return_value="abc")
    mocker.patch.object(t, "_prepare_checkout")
    mocker.patch.object(t, "sync_changesrevision")
    calls: list[tuple[str, str]] = []

    def osc(*args: str, **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append((args[0], args[-1]))
        if args[0] == "results":
            return completed(states[args[-1]])
        if args[0] == "release" and args[-1] == failing_release:
            raise subprocess.CalledProcessError(1, list(args))
        return completed()

    mock_osc = mocker.patch.object(t, "osc", side_effect=osc)
    return mock_osc, calls


def test_snapshot_skips_when_staging_unlistable(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    _patch_snapshot_deps(
        t,
        mocker,
        {
            "devel:openQA:tested": ["openQA"],
            "devel:openQA:testing": subprocess.CalledProcessError(1, ["osc", "ls"]),
        },
        {},
    )
    assert t.create_devel_openqa_snapshot() == 0
    assert "cannot be listed to check whether it is still in use" in (tmp_path / "job_post_skip_submission").read_text(
        encoding="utf-8",
    )
    assert t.staging_project == "devel:openQA"
    assert t.released_packages == []


def test_snapshot_skips_when_staging_contains_packages(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mock_osc, _ = _patch_snapshot_deps(
        t,
        mocker,
        {"devel:openQA:tested": ["openQA"], "devel:openQA:testing": ["openQA", "os-autoinst"]},
        {},
    )
    assert t.create_devel_openqa_snapshot() == 0
    skip = (tmp_path / "job_post_skip_submission").read_text(encoding="utf-8")
    assert "still contains packages" in skip
    assert "Packages: openQA os-autoinst" in skip
    assert t.staging_project == "devel:openQA"
    mock_osc.assert_not_called()


def test_snapshot_releases_packages_and_removes_stale_skip_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    (tmp_path / "job_post_skip_submission").write_text("stale\n", encoding="utf-8")
    t = make_trigger(tmp_path, monkeypatch)
    mock_osc, calls = _patch_snapshot_deps(
        t,
        mocker,
        {"devel:openQA:tested": ["openQA"], "devel:openQA:testing": []},
        {"openQA": "2026\tx86_64\tsucceeded\n"},
    )
    assert t.create_devel_openqa_snapshot() == 0
    assert not (tmp_path / "job_post_skip_submission").exists()
    assert t.released_packages == ["openQA"]
    assert calls == [("results", "openQA"), ("release", "openQA"), ("prjresults", "devel:openQA:testing")]
    mock_osc.assert_any_call(
        "prjresults",
        "--watch",
        "--xml",
        "-r",
        "openSUSE_Tumbleweed",
        "-a",
        "x86_64",
        "devel:openQA:testing",
        mutating=True,
    )


def test_snapshot_not_ready_package_cleans_released_and_skips(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    _, calls = _patch_snapshot_deps(
        t,
        mocker,
        {"devel:openQA:tested": ["openQA", "os-autoinst"], "devel:openQA:testing": []},
        {
            "openQA": "2026\tx86_64\tsucceeded\n",
            "os-autoinst": "2026\tx86_64\tbuilding\n",
        },
    )
    cleanup = mocker.patch.object(t, "cleanup_released_packages")
    assert t.create_devel_openqa_snapshot() == 0
    assert calls == [("results", "openQA"), ("release", "openQA"), ("results", "os-autoinst")]
    assert t.released_packages == ["openQA"]
    cleanup.assert_called_once_with("devel:openQA:testing")
    skip = (tmp_path / "job_post_skip_submission").read_text(encoding="utf-8")
    assert "Package os-autoinst is not yet ready for release" in skip
    assert t.staging_project == "devel:openQA"


def test_snapshot_not_ready_cleanup_failure_logged(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    _patch_snapshot_deps(
        t,
        mocker,
        {"devel:openQA:tested": ["openQA"], "devel:openQA:testing": []},
        {"openQA": "2026\tx86_64\tbuilding\n"},
    )
    mocker.patch.object(t, "cleanup_released_packages", side_effect=subprocess.CalledProcessError(1, ["osc"]))
    with caplog.at_level(logging.WARNING):
        assert t.create_devel_openqa_snapshot() == 0
    assert "Failed to clean up packages released by this run" in caplog.text


def test_snapshot_release_failure_aborts(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    _, calls = _patch_snapshot_deps(
        t,
        mocker,
        {"devel:openQA:tested": ["openQA", "os-autoinst"], "devel:openQA:testing": []},
        {
            "openQA": "2026\tx86_64\tsucceeded\n",
            "os-autoinst": "2026\tx86_64\tsucceeded\n",
        },
        failing_release="openQA",
    )
    with caplog.at_level(logging.ERROR):
        assert t.create_devel_openqa_snapshot() == 1
    assert calls == [("results", "openQA"), ("release", "openQA")]
    assert t.released_packages == []
    assert "Failed to release package 'openQA'. Aborting" in caplog.text


def test_write_and_skip_submission(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mocker.patch.object(t, "cleanup_released_packages")
    t._skip_submission("skipped", cleanup=True)
    assert (tmp_path / "job_post_skip_submission").read_text(encoding="utf-8") == "skipped\n"
    assert t.staging_project == "devel:openQA"


@pytest.mark.parametrize(
    ("scenario", "file_exists", "expected"),
    [
        ("https://example.com/s.yaml", False, ["SCENARIO_DEFINITIONS_YAML_FILE=https://example.com/s.yaml", "async=1"]),
        ("scenario-definitions.yaml", True, ["--param-file", "SCENARIO_DEFINITIONS_YAML=scenario-definitions.yaml"]),
        (
            "scenario-definitions.yaml",
            False,
            [
                (
                    "SCENARIO_DEFINITIONS_YAML_FILE=https://raw.githubusercontent.com/os-autoinst/"
                    "os-autoinst-distri-openQA/master/scenario-definitions.yaml"
                ),
                "async=1",
            ],
        ),
    ],
)
def test_schedule_args(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    file_exists: bool,
    expected: list[str],
) -> None:
    t = make_trigger(tmp_path, monkeypatch, scenario_definitions=scenario)
    if file_exists:
        (tmp_path / scenario).write_text("scenarios: []\n", encoding="utf-8")
    assert t._schedule_args() == expected


def test_trigger_schedules_and_writes_job_response(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed("line1\nline2\n"))
    t = make_trigger(
        tmp_path,
        monkeypatch,
        scenario_definitions="https://example.com/s.yaml",
        full_run_args="FOO=bar BAZ='a b'",
        openqa_cli="openqa-cli",
    )
    t.qcow = "image.qcow"
    t.build = ":42"
    t.trigger()
    mock_run.assert_called_once_with(
        [
            "openqa-cli",
            "schedule",
            "--host",
            "https://openqa.opensuse.org",
            "SCENARIO_DEFINITIONS_YAML_FILE=https://example.com/s.yaml",
            "async=1",
            "VERSION=Tumbleweed",
            "DISTRI=openqa",
            "FLAVOR=dev",
            "ARCH=x86_64",
            "HDD_1=image.qcow",
            "BUILD=:42",
            "_GROUP=openQA",
            "OPENQA_OBS_PROJECT=devel:openQA:testing",
            "OPENQA_HOST=http://openqa.opensuse.org",
            "FOO=bar",
            "BAZ=a b",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert (tmp_path / "job_post_response").read_text(encoding="utf-8") == "line1\n"
    assert not (tmp_path / "full_job_post_response").exists()
    assert "line1\nline2\n" in capsys.readouterr().out


def test_trigger_empty_output_and_custom_host_prefix(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run", return_value=completed(""))
    t = make_trigger(
        tmp_path,
        monkeypatch,
        target_host="example.com",
        target_host_proto="http",
        client_prefix="nice",
        openqa_cli="openqa-cli",
        scenario_definitions="https://example.com/s.yaml",
    )
    t.trigger()
    cmd = mock_run.call_args.args[0]
    assert cmd[:4] == ["nice", "openqa-cli", "schedule", "--host"]
    assert "http://example.com" in cmd
    assert "OPENQA_HOST=http://openqa.opensuse.org" not in cmd
    assert not (tmp_path / "job_post_response").read_text(encoding="utf-8")


def test_trigger_dry_run(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_run = mocker.patch("trigger_openqa.subprocess.run")
    t = make_trigger(tmp_path, monkeypatch, dry_run=True)
    with caplog.at_level(logging.INFO):
        t.trigger()
    mock_run.assert_not_called()
    assert "[dry-run] Would execute:" in caplog.text
    assert not (tmp_path / "job_post_response").exists()


def test_run_full_run_uses_source_project_and_dev_full(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch, full_run=True)
    mocker.patch.object(t, "download_latest_published_tumbleweed_image")
    mock_trigger = mocker.patch.object(t, "trigger")
    assert t.run() == 0
    assert t.staging_project == "devel:openQA"
    assert t.flavor == "dev-full"
    mock_trigger.assert_called_once()


def test_run_non_full_snapshot_success(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mocker.patch.object(t, "download_latest_published_tumbleweed_image")
    mocker.patch.object(t, "create_devel_openqa_snapshot", return_value=0)
    mock_cleanup = mocker.patch.object(t, "cleanup_released_packages")
    mock_trigger = mocker.patch.object(t, "trigger")
    assert t.run() == 0
    mock_cleanup.assert_not_called()
    mock_trigger.assert_called_once()


def test_run_snapshot_failure_cleans_up_and_returns_rc(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mocker.patch.object(t, "download_latest_published_tumbleweed_image")
    mocker.patch.object(t, "create_devel_openqa_snapshot", return_value=1)
    mock_cleanup = mocker.patch.object(t, "cleanup_released_packages")
    mock_trigger = mocker.patch.object(t, "trigger")
    assert t.run() == 1
    mock_cleanup.assert_called_once_with("devel:openQA:testing")
    mock_trigger.assert_not_called()


def test_run_exception_during_snapshot_cleans_up_released_packages(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mocker.patch.object(t, "download_latest_published_tumbleweed_image")
    mocker.patch.object(
        t,
        "list_packages",
        side_effect=lambda project: ["openQA", "os-autoinst"] if project.endswith("tested") else [],
    )
    mocker.patch.object(t, "last_revision", return_value="abc")
    mocker.patch.object(t, "_prepare_checkout")
    mocker.patch.object(t, "sync_changesrevision")
    mock_cleanup = mocker.patch.object(t, "cleanup_released_packages")

    def osc(*args: str, **_: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "results" and args[-1] == "os-autoinst":
            raise subprocess.CalledProcessError(1, list(args))
        return completed("succeeded\n" if args[0] == "results" else "")

    mocker.patch.object(t, "osc", side_effect=osc)
    with pytest.raises(subprocess.CalledProcessError):
        t.run()
    assert t.released_packages == ["openQA"]
    mock_cleanup.assert_called_once_with("devel:openQA:testing")


def test_run_snapshot_failure_cleanup_error_logged(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    t = make_trigger(tmp_path, monkeypatch)
    mocker.patch.object(t, "download_latest_published_tumbleweed_image")
    mocker.patch.object(t, "create_devel_openqa_snapshot", return_value=1)
    mocker.patch.object(t, "cleanup_released_packages", side_effect=subprocess.CalledProcessError(1, ["osc"]))
    mock_trigger = mocker.patch.object(t, "trigger")
    with caplog.at_level(logging.WARNING):
        assert t.run() == 1
    assert "Failed to clean up packages released by this run" in caplog.text
    mock_trigger.assert_not_called()
