# Copyright SUSE LLC
# ruff: file-ignore[boolean-annotated-positional-parameter, compare-to-empty-string, unused-variable]
"""Unit tests for os-autoinst-obs-auto-submit."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.machinery
import importlib.util
import logging
import pathlib
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import pytest
import typer

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

# Load the script dynamically as a module
rootpath = pathlib.Path(__file__).parent.parent.resolve()
path = rootpath / "os-autoinst-obs-auto-submit"
spec = importlib.util.spec_from_file_location(
    "auto_submit",
    path,
    loader=importlib.machinery.SourceFileLoader("auto_submit", str(path)),
)
assert spec is not None
assert spec.loader is not None
auto_submit = importlib.util.module_from_spec(spec)
sys.modules["auto_submit"] = auto_submit
spec.loader.exec_module(auto_submit)


def test_is_transient_osc_error() -> None:
    exc = subprocess.CalledProcessError(1, "osc", stderr="HTTP Error 503: Service Unavailable")
    assert auto_submit.is_transient_osc_error(exc) is True

    exc_404 = subprocess.CalledProcessError(1, "osc", stderr="HTTP Error 404: Not Found")
    assert auto_submit.is_transient_osc_error(exc_404) is False

    exc_stdout = subprocess.CalledProcessError(1, "osc", output="HTTP Error 502: Bad Gateway")
    assert auto_submit.is_transient_osc_error(exc_stdout) is True


def test_get_obs_sr_id(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    mock_run.return_value = subprocess.CompletedProcess(
        ["osc"],
        0,
        stdout='<collection><request id="42"/></collection>',
    )
    res = auto_submit.get_obs_sr_id("openSUSE:Factory", "proj", "pkg", "osc", dry_run=False)
    assert res == "42"


def test_get_obs_sr_id_empty(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="<collection></collection>")
    res = auto_submit.get_obs_sr_id("openSUSE:Factory", "proj", "pkg", "osc", dry_run=False)
    assert res == ""


@pytest.mark.parametrize(
    ("target", "throttle_days", "throttle_days_leap_16", "pr_json", "sr_stdout", "expected"),
    [
        ("openSUSE:Factory", 0, 0, None, "", False),
        ("openSUSE:Factory", 1, 1, None, "openSUSE:Factory", True),
        ("openSUSE:Factory", 1, 1, None, "different_target", False),
        ("openSUSE:Leap:16.0", 1, 1, [], "", False),
        (
            "openSUSE:Leap:16.0",
            1,
            3,
            [
                {
                    "updated_at": (dt.datetime.now(dt.UTC) - dt.timedelta(days=2)).strftime(
                        "%Y-%m-%dT%H:%M:%SZ",
                    ),
                    "html_url": "https://foo/bar",
                    "user": {"login": "os-autoinst-obs-workflow"},
                    "base": {"ref": "leap-16.0"},
                },
            ],
            "",
            True,
        ),
        (
            "openSUSE:Leap:16.0",
            1,
            1,
            [
                {
                    "updated_at": (dt.datetime.now(dt.UTC) - dt.timedelta(days=2)).strftime(
                        "%Y-%m-%dT%H:%M:%SZ",
                    ),
                    "html_url": "https://foo/bar",
                    "user": {"login": "os-autoinst-obs-workflow"},
                    "base": {"ref": "leap-16.0"},
                },
            ],
            "",
            False,
        ),
        (
            "openSUSE:Leap:16.1",
            2,
            5,
            [
                {
                    "updated_at": (dt.datetime.now(dt.UTC) - dt.timedelta(days=3)).strftime(
                        "%Y-%m-%dT%H:%M:%SZ",
                    ),
                    "html_url": "https://foo/bar",
                    "user": {"login": "os-autoinst-obs-workflow"},
                    "base": {"ref": "leap-16.1"},
                },
            ],
            "",
            True,
        ),
    ],
)
def test_has_pending_submission(
    mocker: MockerFixture,
    target: str,
    throttle_days: int,
    throttle_days_leap_16: int,
    pr_json: list[dict[str, Any]] | None,
    sr_stdout: str,
    expected: bool,
) -> None:
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    if pr_json is not None:
        mock_run.return_value = subprocess.CompletedProcess(["git-obs"], 0, stdout=auto_submit.json.dumps(pr_json))
    else:
        mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout=sr_stdout)

    submitter = auto_submit.AutoSubmitter(
        dst_project="proj",
        throttle_days=throttle_days,
        throttle_days_leap_16=throttle_days_leap_16,
        git_user="os-autoinst-obs-workflow",
        osc_cmd_str="osc",
        git_obs_cmd_str="git-obs",
        dry_run=False,
    )
    res = submitter.has_pending_submission(
        package="openQA",
        target=target,
    )
    assert res is expected


def test_prepare_local_clone_fetches_before_switch(mocker: MockerFixture) -> None:
    """Fetch parent before creating the branch so a fork lacking it still works."""
    mock_run = mocker.patch("auto_submit.subprocess.run")
    mocker.patch("auto_submit.pathlib.Path.iterdir", return_value=[])
    mocker.patch("auto_submit.diff_has_single_added_block", return_value=(True, ""))
    submitter = auto_submit.AutoSubmitter(dst_project="dst", git_cmd_str="git", dir=pathlib.Path(), dry_run=False)
    submitter._prepare_local_clone("openQA", "leap-16.0")
    git_calls = [call.args[0] for call in mock_run.call_args_list]
    assert git_calls[0] == ["git", "fetch", "parent"]
    assert git_calls[1] == ["git", "switch", "-C", "leap-16.0", "parent/leap-16.0"]


def test_prepare_local_clone_dry_run_logs_fetch_first(caplog: pytest.LogCaptureFixture) -> None:
    submitter = auto_submit.AutoSubmitter(dst_project="dst", git_cmd_str="git", dry_run=True)
    with caplog.at_level("INFO"):
        submitter._prepare_local_clone("openQA", "leap-16.0")
    messages = [r.getMessage() for r in caplog.records]
    assert messages[0] == "[dry-run] Would execute: git fetch parent"
    assert messages[1] == "[dry-run] Would execute: git switch -C leap-16.0 parent/leap-16.0"
    assert messages[2] == "[dry-run] Would execute: git merge-base origin/leap-16.0 leap-16.0"
    assert messages[3] == "[dry-run] Would execute: git rev-list <merge-base>..HEAD"
    assert messages[4] == "[dry-run] Would execute: git lfs fetch parent <commits>"
    assert messages[5] == "[dry-run] Would replace files in clone with files from ../../openQA/*"


def test_prepare_local_clone_calls_fetch_lfs(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit.subprocess.run")
    mock_fetch_lfs = mocker.patch("auto_submit.AutoSubmitter._fetch_lfs_objects")
    mock_copy = mocker.patch("auto_submit.AutoSubmitter._copy_files_to_clone")
    mocker.patch("auto_submit.diff_has_single_added_block", return_value=(True, ""))
    submitter = auto_submit.AutoSubmitter(dst_project="dst", git_cmd_str="git", dir=pathlib.Path(), dry_run=False)
    submitter._prepare_local_clone("openQA", "leap-16.0")

    git_calls = [call.args[0] for call in mock_run.call_args_list]
    assert git_calls[0] == ["git", "fetch", "parent"]
    assert git_calls[1] == ["git", "switch", "-C", "leap-16.0", "parent/leap-16.0"]
    mock_fetch_lfs.assert_called_once_with("leap-16.0")
    mock_copy.assert_called_once_with("openQA")


def test_fetch_lfs_objects_with_merge_base(mocker: MockerFixture) -> None:
    def mocked_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "merge-base":
            return subprocess.CompletedProcess(cmd, 0, stdout="0c9eddb\n", stderr="")
        if cmd[1] == "rev-list":
            return subprocess.CompletedProcess(cmd, 0, stdout="554e99\n9d1bd5\n", stderr="")
        if cmd[1:3] == ["lfs", "fetch"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    mock_run = mocker.patch("auto_submit.subprocess.run", side_effect=mocked_run)
    submitter = auto_submit.AutoSubmitter(git_cmd_str="git", dry_run=False)
    submitter._fetch_lfs_objects("leap-16.0")

    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls[0] == ["git", "merge-base", "origin/leap-16.0", "leap-16.0"]
    assert calls[1] == ["git", "rev-list", "0c9eddb..HEAD"]
    assert calls[2] == ["git", "lfs", "fetch", "parent", "554e99", "9d1bd5"]


def test_fetch_lfs_objects_no_new_commits(mocker: MockerFixture) -> None:
    def mocked_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "merge-base":
            return subprocess.CompletedProcess(cmd, 0, stdout="0c9eddb\n", stderr="")
        if cmd[1] == "rev-list":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    mock_run = mocker.patch("auto_submit.subprocess.run", side_effect=mocked_run)
    submitter = auto_submit.AutoSubmitter(git_cmd_str="git", dry_run=False)
    submitter._fetch_lfs_objects("leap-16.0")

    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls[0] == ["git", "merge-base", "origin/leap-16.0", "leap-16.0"]
    assert calls[1] == ["git", "rev-list", "0c9eddb..HEAD"]
    assert len(calls) == 2


def test_fetch_lfs_objects_fallback_no_origin_branch(mocker: MockerFixture) -> None:
    def mocked_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "merge-base":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="fatal: Not a valid object name")
        if cmd[1] == "rev-list":
            return subprocess.CompletedProcess(cmd, 0, stdout="c1\nc2\n", stderr="")
        if cmd[1:3] == ["lfs", "fetch"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    mock_run = mocker.patch("auto_submit.subprocess.run", side_effect=mocked_run)
    submitter = auto_submit.AutoSubmitter(git_cmd_str="git", dry_run=False)
    submitter._fetch_lfs_objects("leap-16.0")

    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls[0] == ["git", "merge-base", "origin/leap-16.0", "leap-16.0"]
    assert calls[1] == ["git", "rev-list", "--not", "--remotes=origin", "HEAD"]
    assert calls[2] == ["git", "lfs", "fetch", "parent", "c1", "c2"]


def test_fetch_lfs_objects_batching(mocker: MockerFixture) -> None:
    fake_commits = [f"commit{i:03d}" for i in range(105)]

    def mocked_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "merge-base":
            return subprocess.CompletedProcess(cmd, 0, stdout="base_sha\n", stderr="")
        if cmd[1] == "rev-list":
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(fake_commits) + "\n", stderr="")
        if cmd[1:3] == ["lfs", "fetch"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    mock_run = mocker.patch("auto_submit.subprocess.run", side_effect=mocked_run)
    submitter = auto_submit.AutoSubmitter(git_cmd_str="git", dry_run=False)
    submitter._fetch_lfs_objects("leap-16.0")

    calls = [call.args[0] for call in mock_run.call_args_list]
    assert calls[0] == ["git", "merge-base", "origin/leap-16.0", "leap-16.0"]
    assert calls[1] == ["git", "rev-list", "base_sha..HEAD"]
    assert calls[2] == ["git", "lfs", "fetch", "parent", *fake_commits[0:50]]
    assert calls[3] == ["git", "lfs", "fetch", "parent", *fake_commits[50:100]]
    assert calls[4] == ["git", "lfs", "fetch", "parent", *fake_commits[100:105]]
    assert len(calls) == 5


def test_fetch_lfs_objects_real_git_repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that _fetch_lfs_objects downloads missing LFS objects in a real git repository."""
    # Setup a "parent" Git repository with LFS and an initial commit
    git_bin = shutil.which("git") or "/usr/bin/git"
    parent_dir = tmp_path / "parent"
    parent_dir.mkdir()
    subprocess.run([git_bin, "init", "-b", "leap-16.0", str(parent_dir)], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "config", "user.name", "Test User"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "config", "user.email", "test@example.com"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "config", "commit.gpgsign", "false"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "lfs", "install", "--local"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "lfs", "track", "*.obscpio"], check=True)
    (parent_dir / "base.txt").write_text("base content\n", encoding="utf-8")
    subprocess.run([git_bin, "-C", str(parent_dir), "add", ".gitattributes", "base.txt"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "commit", "-m", "commit 1: initial"], check=True)

    # Clone the "parent" Git repo into an "origin" repo and configure this as "origin" remote in the "parent" repo
    origin_dir = tmp_path / "origin"
    subprocess.run([git_bin, "clone", "--bare", str(parent_dir), str(origin_dir)], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "remote", "add", "origin", str(origin_dir)], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "push", "origin", "leap-16.0"], check=True)

    # Commit 2 on parent: add intermediate LFS object
    (parent_dir / "intermediate.obscpio").write_text("intermediate lfs content\n", encoding="utf-8")
    subprocess.run([git_bin, "-C", str(parent_dir), "add", "intermediate.obscpio"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "commit", "-m", "commit 2: add intermediate"], check=True)

    # Commit 3 on parent: remove intermediate LFS object
    subprocess.run([git_bin, "-C", str(parent_dir), "rm", "intermediate.obscpio"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "commit", "-m", "commit 3: remove intermediate"], check=True)

    # Clone "origin" repo to another repo "local" and setup LFS as well
    local_dir = tmp_path / "local"
    subprocess.run([git_bin, "clone", str(origin_dir), str(local_dir)], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "config", "user.name", "Test User"], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "config", "user.email", "test@example.com"], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "lfs", "install", "--local"], check=True)

    # Fetch "parent" commits into "local" and switch to "parent/leap-16.0"
    subprocess.run([git_bin, "-C", str(local_dir), "remote", "add", "parent", str(parent_dir)], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "fetch", "parent"], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "switch", "-C", "leap-16.0", "parent/leap-16.0"], check=True)

    # Verify that pushing now fails because intermediate.obscpio from commit 2 is missing locally
    push_res = subprocess.run(
        [git_bin, "-C", str(local_dir), "push", "origin", "leap-16.0"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert push_res.returncode != 0
    assert "intermediate.obscpio" in push_res.stdout + push_res.stderr

    # Use _fetch_lfs_objects to fetch missing LFS objects from parent
    monkeypatch.chdir(local_dir)
    submitter = auto_submit.AutoSubmitter(git_cmd_str=git_bin, dry_run=False)
    submitter._fetch_lfs_objects("leap-16.0")

    # Verify that pushing succeeds after fetching missing LFS objects via _fetch_lfs_objects
    subprocess.run([git_bin, "-C", str(local_dir), "push", "origin", "leap-16.0"], check=True)


def test_copy_files_to_clone(
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_extract = mocker.patch("auto_submit.extract_obscpio", return_value=True)
    sourcedir = tmp_path / "dst" / "pkg"
    clonedir = tmp_path / "git" / "pkg"
    sourcedir.mkdir(parents=True)
    clonedir.mkdir(parents=True)
    (sourcedir / "node_modules.spec.inc").touch()
    (sourcedir / "node_modules.obscpio").touch()
    (sourcedir / "newfile1").touch()
    (sourcedir / "newdir1").mkdir()
    (sourcedir / ".osc").mkdir()
    (clonedir / "oldfile1").touch()
    (clonedir / ".gitignore").touch()
    (clonedir / ".gitattributes").touch()
    (clonedir / "olddir1").mkdir()
    (clonedir / ".git").mkdir()

    monkeypatch.chdir(clonedir)
    submitter = auto_submit.AutoSubmitter(
        dir=tmp_path,
        dst_project="dst",
    )
    submitter._copy_files_to_clone("pkg")

    mock_extract.assert_called_once_with(sourcedir / "node_modules.obscpio", target_dir=pathlib.Path("node_modules"))
    assert (clonedir / "newfile1").exists()
    assert (clonedir / "newdir1").exists()
    assert (clonedir / ".git").exists()
    assert (clonedir / ".gitignore").exists()
    assert (clonedir / ".gitattributes").exists()
    assert not (clonedir / "node_modules.spec.inc").exists()
    assert not (clonedir / ".osc").exists()


def test_copy_files_to_clone_with_package_obscpio(
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_extract_pkg = mocker.patch("auto_submit.extract_package_obscpio", return_value=None)
    sourcedir = tmp_path / "dst" / "os-autoinst"
    clonedir = tmp_path / "git" / "os-autoinst"
    sourcedir.mkdir(parents=True)
    clonedir.mkdir(parents=True)
    (sourcedir / "os-autoinst-5.1.obscpio").touch()
    (sourcedir / "os-autoinst.obsinfo").touch()
    (sourcedir / "os-autoinst.changes").touch()
    (sourcedir / "os-autoinst.spec").write_text("Source0:        %{name}-%{version}.tar.xz\n")
    (sourcedir / "os-autoinst-test.spec").write_text("BuildRequires:  os-autoinst == %{version}\n")

    monkeypatch.chdir(clonedir)
    submitter = auto_submit.AutoSubmitter(
        dir=tmp_path,
        dst_project="dst",
    )
    submitter._copy_files_to_clone("os-autoinst")

    mock_extract_pkg.assert_called_once_with(
        sourcedir / "os-autoinst-5.1.obscpio",
        target_dir=pathlib.Path("os-autoinst"),
    )
    assert not (clonedir / "os-autoinst-5.1.obscpio").exists()
    assert (clonedir / "os-autoinst.obsinfo").exists()
    assert (clonedir / "os-autoinst.changes").exists()

    spec_content = (clonedir / "os-autoinst.spec").read_text()
    assert spec_content == "#!CreateArchive: os-autoinst\nSource0:        %{name}-%{version}.tar.xz\n"

    test_spec_content = (clonedir / "os-autoinst-test.spec").read_text()
    assert test_spec_content == "BuildRequires:  os-autoinst == %{version}\n"


def test_make_obs_submit_request_success(mocker: MockerFixture) -> None:
    mocker.patch("auto_submit.get_obs_sr_id", return_value="23")
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
    )
    submitter.make_obs_submit_request("pkg", "Factory", "3.14")
    mock_run.assert_called_once_with(
        ["osc", "sr", "-s", "23", "-m", "Update to 3.14", "dst", "pkg", "Factory"],
        dry_run=False,
        mutating=True,
    )


def test_make_obs_submit_request_new(mocker: MockerFixture) -> None:
    mocker.patch("auto_submit.get_obs_sr_id", return_value="")
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
    )
    submitter.make_obs_submit_request("pkg", "Factory", "3.14")
    mock_run.assert_called_once_with(
        ["osc", "sr", "-m", "Update to 3.14", "dst", "pkg", "Factory"],
        dry_run=False,
        mutating=True,
    )


def test_make_obs_submit_request_failure(mocker: MockerFixture) -> None:
    mocker.patch("auto_submit.get_obs_sr_id", return_value="")
    mocker.patch("auto_submit.run_osc_cmd", side_effect=subprocess.CalledProcessError(1, "sr"))
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
    )
    with pytest.raises(auto_submit.SubmitError, match="Unable to call osc:"):
        submitter.make_obs_submit_request("pkg", "Factory", "3.14")


def test_make_obs_submit_request_no_push(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        no_push=True,
    )
    submitter.make_obs_submit_request("pkg", "Factory", "3.14")
    mock_run.assert_not_called()


def test_commit_and_push_no_push(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit._run_cmd")
    submitter = auto_submit.AutoSubmitter(
        git_cmd_str="git",
        no_push=True,
    )
    submitter._commit_and_push("Update to 3.14", "leap-16.0")
    assert mock_run.call_count == 2
    mock_run.assert_any_call(["git", "add", "--all"], check=True)
    mock_run.assert_any_call(["git", "commit", "--message", "Update to 3.14"], check=True)


def test_create_pull_request_no_push(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit._run_cmd")
    submitter = auto_submit.AutoSubmitter(
        git_obs_no_retry_cmd_str="git-obs",
        no_push=True,
    )
    submitter._create_pull_request("title", "description", "leap-16.0")
    mock_run.assert_not_called()


def test_commit_local_changes_no_push(mocker: MockerFixture) -> None:
    mocker.patch(
        "auto_submit.run_osc_cmd",
        return_value=subprocess.CompletedProcess(["osc", "status"], 0, stdout="M pkg.spec\n"),
    )
    mock_wait = mocker.patch("auto_submit.AutoSubmitter.wait_for_package_build")
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        no_push=True,
    )
    res = submitter._commit_local_changes("pkg", "3.14")
    assert res == auto_submit.CommitResult.SUCCESS
    mock_wait.assert_not_called()


def test_last_revision(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    sha = "c0f8ee6a233ed250dbc54c19dee50118"
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    mock_run.return_value = subprocess.CompletedProcess(
        ["osc"],
        0,
        stdout=f"* Update to version 162312.{sha}:\n  * fix: foo\n  * feat: bar\n  * perf: boo\n",
    )
    res = auto_submit.last_revision("proj", "pkg", "Factory", "osc")
    assert res == sha
    assert (
        re.search(r"First 4 lines of 'proj/pkg/_service:obs_scm:pkg.changes'", caplog.records[0].getMessage())
        is not None
    )

    assert caplog.records[1].getMessage() == f"Last revision for 'proj/pkg': {sha}"


def test_last_revision_none(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="")
    res = auto_submit.last_revision("proj", "pkg", "Factory", "osc")
    assert res == ""


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("", "unknown"),
        ("   \n  ", "unknown"),
        ("Package pkg is not yet ready for release\nscheduled", "Package pkg is not yet ready for release\nscheduled"),
        ('{"failed_jobs": [123, 456]}', "failed openQA jobs: 123, 456"),
        ('{"failed_jobs": []}', '{"failed_jobs": []}'),
        ('{"other": 1}', '{"other": 1}'),
        ("not json { at all", "not json { at all"),
    ],
)
def test_format_skip_reason(content: str, expected: str) -> None:
    assert auto_submit._format_skip_reason(content) == expected


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("single line", "Skipping submission, reason: single line"),
        ("note\npkg1\npkg2", "Skipping submission, reason:\n  note\n  pkg1\n  pkg2"),
    ],
)
def test_log_skip_reason(reason: str, expected: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO"):
        auto_submit._log_skip_reason(reason)
    assert caplog.records[0].getMessage() == expected


def test_get_packages_to_submit_env(mocker: MockerFixture) -> None:
    mocker.patch.dict("os.environ", {"PACKAGES": "pkg1 pkg2"})
    res = auto_submit._get_packages_to_submit("dst", "osc", dry_run=False)
    assert res == ["pkg1", "pkg2"]


def test_get_packages_to_submit_osc(mocker: MockerFixture) -> None:
    mocker.patch.dict("os.environ", {}, clear=True)
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    mock_run.return_value = subprocess.CompletedProcess(["osc"], 0, stdout="pkg1\npkg2-test\npkg3\n")
    res = auto_submit._get_packages_to_submit("dst", "osc", dry_run=True)
    assert res == ["pkg1", "pkg3"]
    mock_run.assert_called_once_with(["osc", "ls", "dst"], dry_run=True, mutating=False)


def test_get_packages_to_submit_osc_failure(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mocker.patch.dict("os.environ", {}, clear=True)
    mocker.patch("auto_submit.run_osc_cmd", side_effect=subprocess.CalledProcessError(1, ["osc", "ls"]))
    with caplog.at_level("WARNING"):
        res = auto_submit._get_packages_to_submit("dst", "osc", dry_run=False)
    assert res == []
    assert "Failed to list packages from dst" in caplog.text


@pytest.mark.parametrize(
    ("verbose", "quiet", "expected_level"),
    [
        (0, 0, logging.INFO),
        (1, 0, logging.DEBUG),
        (0, 1, logging.WARNING),
        (0, 2, logging.ERROR),
        (0, 3, logging.CRITICAL),
    ],
)
def test_main_logging(mocker: MockerFixture, verbose: int, quiet: int, expected_level: int) -> None:
    mock_run_submissions = mocker.patch("auto_submit._run_submissions")
    mock_basic_config = mocker.patch("logging.basicConfig")
    auto_submit.main(src_project="devel:openQA", verbose=verbose, quiet=quiet)
    mock_basic_config.assert_called_with(level=expected_level, format="%(levelname)s: %(message)s", force=True)
    mock_run_submissions.assert_called_once()


def test_main_requires_src_project(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mocker.patch("auto_submit._run_submissions")
    mocker.patch("logging.basicConfig")
    with caplog.at_level("ERROR"), pytest.raises(typer.Exit) as exc:
        auto_submit.main(src_project="")
    assert exc.value.exit_code == 2
    assert "src_project must be set explicitly" in caplog.text


def test_run_submissions_force(mocker: MockerFixture) -> None:
    mock_cleanup = mocker.patch("auto_submit.delete_packages_from_obs_project")
    mocker.patch("auto_submit.list_packages", return_value=["pkg1"])
    mock_osc = mocker.patch("auto_submit.run_osc_cmd")
    mocker.patch("auto_submit.pathlib.Path.exists", return_value=True)
    mock_unlink = mocker.patch("auto_submit.pathlib.Path.unlink")
    mocker.patch("auto_submit._get_packages_to_submit", return_value=["pkg1"])
    mocker.patch("auto_submit.AutoSubmitter")

    auto_submit._run_submissions(
        src_project="devel:openQA",
        dst_project="devel:openQA:tested",
        staging_project="devel:openQA:testing",
        submit_target="openSUSE:Factory",
        dry_run=False,
        force=True,
        osc_poll_interval=2,
        osc_build_start_poll_tries=90,
        throttle_days=2,
        throttle_days_leap_16=7,
        git_user="user",
        submit_target_extra="none",
        packages=None,
        skip_wait_for_build=False,
        cleanup_dir=True,
    )

    mock_unlink.assert_called_once()
    mock_osc.assert_called_once()
    assert mock_cleanup.call_count == 1
    for call in mock_cleanup.call_args_list:
        assert call.args[0] == "devel:openQA:testing"
        assert call.kwargs["dry_run"] is False
        assert callable(call.kwargs["runner"])


def test_cleanup_obs_project_ignores_unset_project(mocker: MockerFixture) -> None:
    mock_cleanup = mocker.patch("auto_submit.delete_packages_from_obs_project")
    for project in ("", "none"):
        auto_submit._cleanup_obs_project(project, "osc", dry_run=False)
    mock_cleanup.assert_not_called()


def test_cleanup_obs_project_logs_failure(mocker: MockerFixture, caplog: pytest.LogCaptureFixture) -> None:
    mocker.patch("auto_submit.list_packages", return_value=["openQA"])
    mocker.patch(
        "auto_submit.delete_packages_from_obs_project",
        side_effect=subprocess.CalledProcessError(1, ["osc", "rdelete"]),
    )
    with caplog.at_level("WARNING"):
        auto_submit._cleanup_obs_project("devel:openQA:testing", "osc", dry_run=False)
    assert "cleanup of OBS project 'devel:openQA:testing' failed" in caplog.text


def test_cleanup_obs_project_dry_run_lists_read_only_and_previews_deletes(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    mock_osc = mocker.patch(
        "auto_submit.run_osc_cmd",
        return_value=subprocess.CompletedProcess(["osc"], 0, stdout="openQA\nos-autoinst\n"),
    )
    with caplog.at_level("INFO"):
        auto_submit._cleanup_obs_project("devel:openQA:testing", "osc", dry_run=True)
    mock_osc.assert_called_once_with(["osc", "ls", "devel:openQA:testing"], dry_run=True, mutating=False)
    assert "[dry-run] Would execute: osc rdelete -m Cleaning up openQA" in caplog.text
    assert "[dry-run] Would execute: osc rdelete -m Cleaning up os-autoinst" in caplog.text


def test_cleanup_obs_project_deletes_with_mutating_runner(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BUILD_TAG", raising=False)
    mock_osc = mocker.patch(
        "auto_submit.run_osc_cmd",
        return_value=subprocess.CompletedProcess(["osc"], 0, stdout="openQA\n"),
    )
    auto_submit._cleanup_obs_project("devel:openQA:testing", "osc", dry_run=False)
    assert mock_osc.call_args_list[0].args == (["osc", "ls", "devel:openQA:testing"],)
    assert mock_osc.call_args_list[0].kwargs == {"dry_run": False, "mutating": False}
    assert mock_osc.call_args_list[1].args == (
        [
            "osc",
            "rdelete",
            "-m",
            "Cleaning up openQA to allow triggering new jobs (manual)",
            "devel:openQA:testing",
            "openQA",
        ],
    )
    assert mock_osc.call_args_list[1].kwargs == {"dry_run": False, "mutating": True}


def test_run_submissions_cleans_up_explicit_staging_project(
    mocker: MockerFixture, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    mock_cleanup = mocker.patch("auto_submit.delete_packages_from_obs_project")
    mock_osc = mocker.patch("auto_submit.run_osc_cmd")
    mock_submitter = mocker.patch("auto_submit.AutoSubmitter")
    instance = mock_submitter.return_value
    instance.handle_auto_submit.return_value = True
    instance.failed_packages = []

    auto_submit._run_submissions(
        src_project="devel:openQA",
        dst_project="devel:openQA:tested",
        staging_project="custom:staging",
        submit_target="none",
        dry_run=False,
        force=False,
        work_dir=tmp_path,
        osc_poll_interval=2,
        osc_build_start_poll_tries=90,
        throttle_days=2,
        throttle_days_leap_16=7,
        git_user="test",
        submit_target_extra="none",
        packages="pkg1",
        skip_wait_for_build=False,
        cleanup_dir=True,
    )

    mock_cleanup.assert_not_called()
    mock_osc.assert_called_once_with(
        [
            "osc",
            "rdelete",
            "-m",
            "Cleaning up pkg1 from custom:staging for next submission",
            "custom:staging",
            "pkg1",
        ],
        dry_run=False,
        mutating=True,
    )


def test_run_submissions_work_dir_and_no_push(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    work_dir = tmp_path / "custom_work_dir"
    mock_submitter = mocker.patch("auto_submit.AutoSubmitter")
    instance = mock_submitter.return_value
    instance.handle_auto_submit.return_value = True
    instance.failed_packages = []

    auto_submit._run_submissions(
        src_project="devel:openQA",
        dst_project="devel:openQA:tested",
        staging_project="devel:openQA:testing",
        submit_target="none",
        dry_run=False,
        force=False,
        no_push=True,
        work_dir=work_dir,
        osc_poll_interval=2,
        osc_build_start_poll_tries=90,
        throttle_days=2,
        throttle_days_leap_16=7,
        git_user="user",
        submit_target_extra="none",
        packages="pkg1",
        skip_wait_for_build=True,
        cleanup_dir=True,
    )

    assert work_dir.exists()
    mock_submitter.assert_called_once()
    assert mock_submitter.call_args.kwargs["no_push"] is True
    assert mock_submitter.call_args.kwargs["dir"] == work_dir.resolve()


def test_run_osc_cmd_error_logging(caplog: pytest.LogCaptureFixture, mocker: MockerFixture) -> None:
    mock_run = mocker.patch(
        "auto_submit.subprocess.run",
        side_effect=subprocess.CalledProcessError(1, ["osc", "sr"], output="some stdout", stderr="some stderr"),
    )

    with caplog.at_level("ERROR"), pytest.raises(subprocess.CalledProcessError):
        auto_submit.run_osc_cmd(["osc", "sr"], dry_run=False, mutating=True)

    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 1
    assert "Command 'osc sr' failed with exit code 1" in messages[0]
    assert "Command stdout:\nsome stdout" in messages[0]
    assert "Command stderr:\nsome stderr" in messages[0]


def test_update_package_no_changes(
    caplog: pytest.LogCaptureFixture,
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mocker.patch("auto_submit.AutoSubmitter._disable_service_buildtime", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._cleanup_and_rename_files", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._find_version", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._osc_addremove_and_filter_specs", return_value="23")
    mocker.patch("auto_submit.diff_has_single_added_block", return_value=(True, ""))
    mocker.patch("auto_submit.AutoSubmitter._commit_local_changes", return_value=auto_submit.CommitResult.NO_CHANGES)
    mocker.patch("auto_submit._run_cmd", return_value=True)

    content = "Line 1\nLine 2"
    changes_file = "pkg.changes"

    (tmp_path / "dst" / "pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dst" / "pkg" / changes_file).write_text(content, encoding="utf-8")

    monkeypatch.chdir(tmp_path / "dst" / "pkg")
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
        targets=["openSUSE:Leap:16.0"],
    )
    caplog.set_level(logging.INFO)
    res = submitter.update_package("pkg")
    assert caplog.records[0].getMessage() == "update_package pkg"
    assert len(caplog.records) == 1
    assert res is True
    assert not (tmp_path / "git-repos" / "pkg" / changes_file).exists()


def test_update_package_failure(
    caplog: pytest.LogCaptureFixture,
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mocker.patch("auto_submit.AutoSubmitter._disable_service_buildtime", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._cleanup_and_rename_files", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._find_version", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._osc_addremove_and_filter_specs", return_value="23")
    mocker.patch("auto_submit.diff_has_single_added_block", return_value=(True, ""))
    mocker.patch("auto_submit.AutoSubmitter._commit_local_changes", return_value=auto_submit.CommitResult.FAILURE)
    mocker.patch("auto_submit._run_cmd", return_value=True)

    content = "Line 1\nLine 2"
    changes_file = "pkg.changes"

    (tmp_path / "dst" / "pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dst" / "pkg" / changes_file).write_text(content, encoding="utf-8")

    monkeypatch.chdir(tmp_path / "dst" / "pkg")
    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
        targets=["openSUSE:Leap:16.0"],
    )
    caplog.set_level(logging.INFO)
    res = submitter.update_package("pkg")
    assert caplog.records[0].getMessage() == "update_package pkg"
    assert len(caplog.records) == 1
    assert res is False
    assert not (tmp_path / "git-repos" / "pkg" / changes_file).exists()


def test_update_package(
    caplog: pytest.LogCaptureFixture,
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mocker.patch("auto_submit.AutoSubmitter._disable_service_buildtime", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._cleanup_and_rename_files", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._find_version", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._osc_addremove_and_filter_specs", return_value="23")
    mocker.patch("auto_submit.diff_has_single_added_block", return_value=(True, ""))
    mocker.patch("auto_submit.AutoSubmitter._commit_local_changes", return_value=auto_submit.CommitResult.SUCCESS)
    mocker.patch("auto_submit.AutoSubmitter._commit_and_push", return_value=True)
    mocker.patch("auto_submit.AutoSubmitter._create_pull_request", return_value=True)
    mocker.patch("auto_submit.AutoSubmitter.has_pending_submission", return_value=False)
    mocker.patch("auto_submit._run_cmd", return_value=True)

    def mocked_clone(package: str) -> str:
        (pathlib.Path() / package).mkdir(parents=True, exist_ok=True)
        return "owner/" + package

    mocker.patch("auto_submit.AutoSubmitter._fork_and_clone_repo", return_value=True, side_effect=mocked_clone)

    content = "Line 1\nLine 2"
    changes_file = "pkg.changes"

    (tmp_path / "dst" / "pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dst" / "pkg" / changes_file).write_text(content, encoding="utf-8")

    monkeypatch.chdir(tmp_path / "dst" / "pkg")
    submitter = auto_submit.AutoSubmitter(
        dir=tmp_path,
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
        targets=["openSUSE:Leap:16.0"],
    )
    caplog.set_level(logging.INFO)
    res = submitter.update_package("pkg")
    assert caplog.records[0].getMessage() == "update_package pkg"
    assert caplog.records[1].getMessage() == f"First 2 lines of '{changes_file}':\n{content}"
    assert res is True
    assert (tmp_path / "git-repos" / "pkg" / changes_file).exists()


def test_cpio(tmp_path: pathlib.Path) -> None:
    cpio = pathlib.Path() / "tests" / "data" / "test.cpio"

    auto_submit.extract_obscpio(cpio, target_dir=tmp_path)
    target = tmp_path / "cpio-dir"
    assert (target / "file1").exists()
    assert (target / "subdir" / "file2").exists()


def test_replace_node_modules_handling(
    caplog: pytest.LogCaptureFixture,
    tmp_path: pathlib.Path,
) -> None:
    caplog.set_level(logging.INFO)

    specfile = tmp_path / "openQA.spec"
    content = """
Source0:        %{name}-%{version}.tar.xz
Source1:        openQA-rpmlintrc
Source2:        node_modules.spec.inc
%include        %{_sourcedir}/node_modules.spec.inc
BuildRequires:  fdupes
"""
    specfile.write_text(content)
    expected = """
Source0:        %{name}-%{version}.tar.xz
Source1:        openQA-rpmlintrc
#!CreateArchive
Source10:       node_modules.tar.gz
BuildRequires:  fdupes
"""

    auto_submit.replace_node_modules_handling(specfile)

    assert specfile.read_text() == expected
    assert caplog.records[0].getMessage() == "Successfully updated openQA.spec"

    caplog.clear()

    content = """
Source0:        %{name}-%{version}.tar.xz
Source1:        openQA-rpmlintrc
BuildRequires:  fdupes
"""
    specfile.write_text(content)
    expected = content

    auto_submit.replace_node_modules_handling(specfile)

    assert specfile.read_text() == expected
    assert (
        caplog.records[0].getMessage() == "openQA.spec does not contain node_modules specific sources; no changes made."
    )


def test_extract_package_obscpio(tmp_path: pathlib.Path) -> None:
    cpio = pathlib.Path() / "tests" / "data" / "test.cpio"
    target = tmp_path / "os-autoinst"

    auto_submit.extract_package_obscpio(cpio, target_dir=target)
    assert target.exists()
    assert (target / "file1").exists()
    assert (target / "subdir" / "file2").exists()


def test_extract_package_obscpio_flat(mocker: MockerFixture, tmp_path: pathlib.Path) -> None:
    def fake_extract(_archive: pathlib.Path, target_dir: pathlib.Path) -> None:
        (target_dir / "fileA").touch()
        (target_dir / "fileB").touch()

    mocker.patch("auto_submit.extract_obscpio", side_effect=fake_extract)
    target = tmp_path / "flat-pkg"

    auto_submit.extract_package_obscpio(pathlib.Path("dummy.obscpio"), target_dir=target)
    assert target.exists()
    assert (target / "fileA").exists()
    assert (target / "fileB").exists()


def test_add_create_archive_directive(
    caplog: pytest.LogCaptureFixture,
    tmp_path: pathlib.Path,
) -> None:
    caplog.set_level(logging.INFO)

    specfile = tmp_path / "os-autoinst.spec"
    content = """
Source0:        %{name}-%{version}.tar.xz
BuildRequires:  ninja
"""
    specfile.write_text(content)
    expected = """
#!CreateArchive: os-autoinst
Source0:        %{name}-%{version}.tar.xz
BuildRequires:  ninja
"""
    auto_submit.add_create_archive_directive(specfile, "os-autoinst")
    assert specfile.read_text() == expected
    assert caplog.records[0].getMessage() == "Successfully updated os-autoinst.spec with #!CreateArchive: os-autoinst"

    caplog.clear()

    # Already has matching #!CreateArchive: os-autoinst
    auto_submit.add_create_archive_directive(specfile, "os-autoinst")
    assert specfile.read_text() == expected
    assert (
        caplog.records[0].getMessage()
        == "os-autoinst.spec already contains #!CreateArchive: os-autoinst; no changes made."
    )

    caplog.clear()

    # Replaces bare #!CreateArchive before Source0
    specfile.write_text("""
#!CreateArchive
Source0:        %{name}-%{version}.tar.xz
""")
    auto_submit.add_create_archive_directive(specfile, "os-autoinst")
    assert (
        specfile.read_text()
        == """
#!CreateArchive: os-autoinst
Source0:        %{name}-%{version}.tar.xz
"""
    )

    caplog.clear()

    # Spec without Source / Source0
    specfile.write_text("""
Name:           test-spec
BuildRequires:  fdupes
""")
    auto_submit.add_create_archive_directive(specfile, "test-pkg")
    assert "test-pkg" not in specfile.read_text()
    assert caplog.records[0].getMessage() == "os-autoinst.spec does not contain Source/Source0; no changes made."


def test_diff_text_has_single_added_block() -> None:
    """Verify that diff_text_has_single_added_block correctly accepts only clean additions at the start."""
    # Standard valid unified diff: adds a changelog block at line 1, followed by context lines
    valid_diff = """--- pkg.changes\t2026-10-21 10:00:00.000000000 +0000
+++ pkg.changes\t2026-10-21 11:00:00.000000000 +0000
@@ -1,3 +1,11 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
+
+- Update to version 2.0:
+  * New feature added
+
 -------------------------------------------------------------------
 Wed Oct 14 10:00:00 UTC 2026 - developer@example.com
"""
    assert auto_submit.diff_text_has_single_added_block(valid_diff) is True

    # Valid diff for a newly created file (old file empty)
    valid_new_file_diff = """--- /dev/null\t2026-10-21 10:00:00.000000000 +0000
+++ pkg.changes\t2026-10-21 11:00:00.000000000 +0000
@@ -0,0 +1,5 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
+
+- Initial release
+"""
    assert auto_submit.diff_text_has_single_added_block(valid_new_file_diff) is True

    # Valid diff with downward alignment from real osc invocation
    valid_osc_diff_with_separator_on_top = """Index: openQA.changes
===================================================================
--- openQA.changes	(revision f138f910c1c9925a98f7c916f124ccc8)
+++ openQA.changes	(working copy)
@@ -1,4 +1,12 @@
 -------------------------------------------------------------------
+Wed Aug 20 09:55:39 UTC 2026 - foo@bar
+
+- Update to version 3.14
+  * Change 1
+  * Change 2
+  * Change 3
+
+ -------------------------------------------------------------------
 Wed Aug 19 09:55:39 UTC 2026 - okurz@suse.com

 - Update to version 5.1787133330.4deef227:"""
    assert auto_submit.diff_text_has_single_added_block(valid_osc_diff_with_separator_on_top) is True

    # Valid diff with only a single added line at line 1
    valid_single_line_diff = """--- pkg.changes\t2026-10-21 10:00:00.000000000 +0000
+++ pkg.changes\t2026-10-21 11:00:00.000000000 +0000
@@ -1,3 +1,4 @@
+Single added line
 -------------------------------------------------------------------
 Wed Oct 14 10:00:00 UTC 2026 - developer@example.com
"""
    assert auto_submit.diff_text_has_single_added_block(valid_single_line_diff) is True

    # Invalid: line 1 is addition (+), line 2 is immediate deletion (-)
    diff_deletion_after_first_line = """--- pkg.changes
+++ pkg.changes
@@ -1,3 +1,3 @@
+New entry line
-Historical line removed
 -------------------------------------------------------------------
"""
    assert auto_submit.diff_text_has_single_added_block(diff_deletion_after_first_line) is False

    # Invalid: line 1 is addition (+), line 2 is context ( ), line 3 is addition (+)
    diff_context_at_line_2 = """--- pkg.changes
+++ pkg.changes
@@ -1,3 +1,4 @@
+New entry line 1
 -------------------------------------------------------------------
+New entry line 2
"""
    assert auto_submit.diff_text_has_single_added_block(diff_context_at_line_2) is False

    # Invalid: line 1 is separator context, followed immediately by deletion (-)
    diff_separator_followed_by_deletion = """--- pkg.changes
+++ pkg.changes
@@ -1,3 +1,3 @@
 -------------------------------------------------------------------
-Historical line removed
+New entry line
"""
    assert auto_submit.diff_text_has_single_added_block(diff_separator_followed_by_deletion) is False

    # Invalid: line 1 is separator context, line 2 is addition (+), line 3 is deletion (-)
    diff_separator_addition_then_deletion = """--- pkg.changes
+++ pkg.changes
@@ -1,3 +1,3 @@
 -------------------------------------------------------------------
+New entry line
-Historical line removed
"""
    assert auto_submit.diff_text_has_single_added_block(diff_separator_addition_then_deletion) is False

    # Invalid: addition is not at line 1 (e.g. added in the middle of the file)
    diff_added_in_middle = """--- pkg.changes
+++ pkg.changes
@@ -10,3 +10,6 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
"""
    assert auto_submit.diff_text_has_single_added_block(diff_added_in_middle) is False

    # Invalid: hunk starts at line 1, but has context lines before the additions
    # (meaning existing lines were kept above the new block)
    diff_context_before_addition = """--- pkg.changes
+++ pkg.changes
@@ -1,5 +1,7 @@
 -------------------------------------------------------------------
  Wed Oct 14 10:00:00 UTC 2026 - developer@example.com
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
"""
    assert auto_submit.diff_text_has_single_added_block(diff_context_before_addition) is False

    # Invalid: deleted lines (-), modifying historical entries
    diff_with_deleted_line = """--- pkg.changes
+++ pkg.changes
@@ -1,5 +1,8 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
- Old line removed
 -------------------------------------------------------------------
"""
    assert auto_submit.diff_text_has_single_added_block(diff_with_deleted_line) is False

    # Invalid: deleted separator line that starts with '---' (must not be treated as a diff header)
    diff_with_deleted_separator = """--- pkg.changes
+++ pkg.changes
@@ -1,5 +1,8 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
--------------------------------------------------------------------
"""
    assert auto_submit.diff_text_has_single_added_block(diff_with_deleted_separator) is False

    # Invalid: multiple additions within the same hunk separated by context
    diff_multiple_added_blocks = """--- pkg.changes
+++ pkg.changes
@@ -1,5 +1,10 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
 -------------------------------------------------------------------
  Wed Oct 14 10:00:00 UTC 2026 - developer@example.com
+ Extra added line
"""
    assert auto_submit.diff_text_has_single_added_block(diff_multiple_added_blocks) is False

    # Invalid: multiple hunks (changes scattered across the file)
    diff_multiple_hunks = """--- pkg.changes
+++ pkg.changes
@@ -1,3 +1,6 @@
+-------------------------------------------------------------------
+Wed Oct 21 11:00:00 UTC 2026 - developer@example.com
 -------------------------------------------------------------------
@@ -20,3 +23,5 @@
+ Extra entry
"""
    assert auto_submit.diff_text_has_single_added_block(diff_multiple_hunks) is False

    # Invalid: empty diff or no changes
    assert auto_submit.diff_text_has_single_added_block("") is False

    # Invalid: diff headers without actual hunks
    diff_headers_only = """diff --git a/pkg.changes b/pkg.changes
index 1234567..89abcde 100644
--- a/pkg.changes
+++ b/pkg.changes
"""
    assert auto_submit.diff_text_has_single_added_block(diff_headers_only) is False


def test_diff_has_single_added_block_real_git(tmp_path: pathlib.Path) -> None:
    """Test diff_has_single_added_block against a real Git repository with various diff scenarios.

    Running actual Git commands verifies that git diff flags, headers, exit codes, and output
    formats are handled cleanly without relying on mocks.
    """
    git_bin = shutil.which("git") or "/usr/bin/git"
    repo = tmp_path / "test-repo"
    repo.mkdir()
    subprocess.run([git_bin, "init", "-b", "main", str(repo)], check=True)
    subprocess.run([git_bin, "-C", str(repo), "config", "user.name", "Test User"], check=True)
    subprocess.run([git_bin, "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run([git_bin, "-C", str(repo), "config", "commit.gpgsign", "false"], check=True)

    baseline_changes = (
        "-------------------------------------------------------------------\n"
        "Wed Oct 14 10:00:00 UTC 2026 - author@example.com\n\n"
        "- Initial release entry\n"
    )
    changes_file = repo / "pkg.changes"
    changes_file.write_text(baseline_changes, encoding="utf-8")
    subprocess.run([git_bin, "-C", str(repo), "add", "pkg.changes"], check=True)
    subprocess.run([git_bin, "-C", str(repo), "commit", "-m", "Initial commit"], check=True)

    diff_cmd = [git_bin, "-C", str(repo), "diff", "pkg.changes"]

    # Clean addition at the top (valid)
    new_entry = (
        "-------------------------------------------------------------------\n"
        "Wed Oct 21 10:00:00 UTC 2026 - author@example.com\n\n"
        "- Update to version 2.0\n\n"
    )
    changes_file.write_text(new_entry + baseline_changes, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is True
    assert "+- Update to version 2.0" in output

    # Modification of an existing historical line (invalid)
    corrupted_changes = new_entry + baseline_changes.replace("Initial release entry", "Modified historical entry")
    changes_file.write_text(corrupted_changes, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is False
    assert "- Initial release entry" in output

    # Addition at the end instead of the top (invalid)
    appended_changes = baseline_changes + "\n- Unexpected trailing entry\n"
    changes_file.write_text(appended_changes, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is False

    # No changes made (invalid, as a package update requires a changelog entry)
    changes_file.write_text(baseline_changes, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is False

    # Command failure (e.g. non-existent file or bad git argument)
    invalid_cmd = [git_bin, "-C", str(repo), "diff", "--invalid-flag"]
    diff_ok, output = auto_submit.diff_has_single_added_block(invalid_cmd)
    assert diff_ok is False


def test_diff_has_single_added_block_real_osc(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test diff_has_single_added_block against a real local osc checkout directory.

    Initializes a local offline osc working copy with .osc metadata and tests
    that actual 'osc diff' executions correctly validate clean changes (including downward
    alignment where line 1 separator is context) and reject invalid diffs.
    """
    osc_bin = shutil.which("osc")
    if not osc_bin:
        pytest.skip("osc binary is not installed")

    # Configure a dummy oscrc to prevent interactive prompts or credential errors in unconfigured
    # environments such as OBS build workers where ~/.oscrc does not exist.
    dummy_oscrc = tmp_path / "oscrc"
    dummy_oscrc.write_text(
        "[general]\napiurl = https://api.opensuse.org\n\n[https://api.opensuse.org]\nuser = dummy\npass = dummy\n",
        encoding="utf-8",
    )
    dummy_oscrc.chmod(0o600)
    monkeypatch.setenv("OSC_CONFIG", str(dummy_oscrc))

    # Initialize a local osc package working copy in tmp_path
    osc_dir = tmp_path / "osc-pkg"
    osc_dir.mkdir()
    (osc_dir / ".osc").mkdir()
    (osc_dir / ".osc" / "sources").mkdir()
    (osc_dir / ".osc" / "_osclib_version").write_text("1.0", encoding="utf-8")
    (osc_dir / ".osc" / "_apiurl").write_text("https://api.opensuse.org", encoding="utf-8")
    (osc_dir / ".osc" / "_project").write_text("test_proj", encoding="utf-8")
    (osc_dir / ".osc" / "_package").write_text("pkg", encoding="utf-8")

    baseline = (
        "-------------------------------------------------------------------\n"
        "Wed Aug 19 09:55:39 UTC 2026 - author@example.com\n\n"
        "- Update to version 5.1787133330.4deef227:\n"
    )
    (osc_dir / ".osc" / "sources" / "pkg.changes").write_text(baseline, encoding="utf-8")
    (osc_dir / "pkg.changes").write_text(baseline, encoding="utf-8")

    md5 = hashlib.md5(baseline.encode(), usedforsecurity=False).hexdigest()
    size = len(baseline.encode())
    (osc_dir / ".osc" / "_files").write_text(
        f'<directory rev="1"><entry name="pkg.changes" md5="{md5}" size="{size}" mtime="12345" /></directory>',
        encoding="utf-8",
    )

    monkeypatch.chdir(osc_dir)
    diff_cmd = [osc_bin, "diff", "pkg.changes"]

    # Clean addition (real osc downward alignment where line 1 separator is context)
    new_entry = (
        "-------------------------------------------------------------------\n"
        "Wed Aug 20 09:55:39 UTC 2026 - foo@bar\n\n"
        "- Update to version 3.14\n"
        "  * Change 1\n\n"
    )
    (osc_dir / "pkg.changes").write_text(new_entry + baseline, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is True, output
    assert "+Wed Aug 20" in output

    # Historical line modification
    corrupted = new_entry + baseline.replace("5.1787133330.4deef227", "corrupted")
    (osc_dir / "pkg.changes").write_text(corrupted, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is False, output
    assert "- Update to version 5.1787133330.4deef227:" in output

    # Trailing additions
    trailing = baseline + "\n- Unexpected trailing entry\n"
    (osc_dir / "pkg.changes").write_text(trailing, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is False, output

    # No changes
    (osc_dir / "pkg.changes").write_text(baseline, encoding="utf-8")
    diff_ok, output = auto_submit.diff_has_single_added_block(diff_cmd)
    assert diff_ok is False, output


def test_prepare_local_clone_real_git(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test _prepare_local_clone in a real Git repository environment.

    Verifies that _prepare_local_clone approves valid changelog diffs and aborts
    when the changelog contains invalid diffs (e.g. modifications or insertions elsewhere).
    """
    git_bin = shutil.which("git") or "/usr/bin/git"
    parent_dir = tmp_path / "parent"
    parent_dir.mkdir()
    subprocess.run([git_bin, "init", "-b", "leap-16.0", str(parent_dir)], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "config", "user.name", "Test User"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "config", "user.email", "test@example.com"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "config", "commit.gpgsign", "false"], check=True)

    baseline_changes = (
        "-------------------------------------------------------------------\n"
        "Wed Oct 14 10:00:00 UTC 2026 - author@example.com\n\n"
        "- Baseline commit\n"
    )
    (parent_dir / "pkg.changes").write_text(baseline_changes, encoding="utf-8")
    (parent_dir / "pkg.spec").write_text("Name: pkg\nVersion: 1.0\n", encoding="utf-8")
    subprocess.run([git_bin, "-C", str(parent_dir), "add", "pkg.changes", "pkg.spec"], check=True)
    subprocess.run([git_bin, "-C", str(parent_dir), "commit", "-m", "Initial commit on parent"], check=True)

    # Local clone repo where AutoSubmitter will work
    local_dir = tmp_path / "local"
    subprocess.run([git_bin, "clone", str(parent_dir), str(local_dir)], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "config", "user.name", "Test User"], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "config", "user.email", "test@example.com"], check=True)
    subprocess.run([git_bin, "-C", str(local_dir), "remote", "add", "parent", str(parent_dir)], check=True)

    # Staged source files directory (simulating self.dir / self.dst_project / package)
    staging_dir = tmp_path / "staging" / "dst" / "pkg"
    staging_dir.mkdir(parents=True)
    (staging_dir / "pkg.spec").write_text("Name: pkg\nVersion: 2.0\n", encoding="utf-8")

    submitter = auto_submit.AutoSubmitter(
        dir=tmp_path / "staging",
        dst_project="dst",
        git_cmd_str=git_bin,
        dry_run=False,
    )

    # Valid changelog prepended at top -> _prepare_local_clone succeeds
    valid_new_entry = (
        "-------------------------------------------------------------------\n"
        "Wed Oct 21 10:00:00 UTC 2026 - author@example.com\n\n"
        "- Update to version 2.0\n\n"
    )
    (staging_dir / "pkg.changes").write_text(valid_new_entry + baseline_changes, encoding="utf-8")

    monkeypatch.chdir(local_dir)
    submitter._prepare_local_clone("pkg", "leap-16.0")

    # Bad changelog with rewritten history -> _prepare_local_clone fails and raises SubmitError
    bad_changes = valid_new_entry + "- Completely overwritten history without baseline\n"
    (staging_dir / "pkg.changes").write_text(bad_changes, encoding="utf-8")
    with pytest.raises(auto_submit.SubmitError, match=r"git diff for pkg\.changes does not look ok"):
        submitter._prepare_local_clone("pkg", "leap-16.0")


def test_update_package_diff_not_ok(
    caplog: pytest.LogCaptureFixture,
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify update_package aborts before _commit_local_changes when osc diff validation fails."""
    mocker.patch("auto_submit.AutoSubmitter._disable_service_buildtime", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._cleanup_and_rename_files", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._find_version", return_value="23")
    mocker.patch("auto_submit.AutoSubmitter._osc_addremove_and_filter_specs", return_value="23")
    mock_commit = mocker.patch("auto_submit.AutoSubmitter._commit_local_changes")
    mocker.patch(
        "auto_submit.diff_has_single_added_block",
        return_value=(False, "--- pkg.changes\n- Old line removed"),
    )

    (tmp_path / "dst" / "pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dst" / "pkg" / "pkg.changes").write_text("test", encoding="utf-8")
    monkeypatch.chdir(tmp_path / "dst" / "pkg")

    submitter = auto_submit.AutoSubmitter(
        dst_project="dst",
        osc_cmd_str="osc",
        dry_run=False,
    )
    caplog.set_level(logging.INFO)
    res = submitter.update_package("pkg")

    # update_package must return False, log the warning with diff output, and never commit
    assert res is False
    assert mock_commit.call_count == 0
    assert "osc diff for pkg.changes does not look ok:" in caplog.records[1].getMessage()
    assert "- Old line removed" in caplog.records[1].getMessage()


def test_make_git_submit_request_diff_not_ok(mocker: MockerFixture) -> None:
    """Verify make_git_submit_request aborts if _prepare_local_clone fails due to bad diff."""
    mocker.patch("auto_submit.AutoSubmitter._fork_and_clone_repo", return_value="pool/pkg")
    mock_prepare = mocker.patch(
        "auto_submit.AutoSubmitter._prepare_local_clone",
        side_effect=auto_submit.SubmitError("git diff for pkg.changes does not look ok"),
    )
    mock_commit_and_push = mocker.patch("auto_submit.AutoSubmitter._commit_and_push")
    mock_create_pr = mocker.patch("auto_submit.AutoSubmitter._create_pull_request")

    submitter = auto_submit.AutoSubmitter(dry_run=True)
    with pytest.raises(auto_submit.SubmitError, match=r"git diff for pkg\.changes does not look ok"):
        submitter.make_git_submit_request("pkg", "1.0", "leap-16.0")

    mock_prepare.assert_called_once_with("pkg", "leap-16.0")
    assert mock_commit_and_push.call_count == 0
    assert mock_create_pr.call_count == 0


def test_is_package_up_to_date_submit_target_none() -> None:
    submitter = auto_submit.AutoSubmitter(submit_target="none")
    assert submitter._is_package_up_to_date("openQA") is False


def test_commit_local_changes_same_src_dst_project(mocker: MockerFixture) -> None:
    mock_run = mocker.patch("auto_submit.run_osc_cmd")
    submitter = auto_submit.AutoSubmitter(
        src_project="devel:openQA:tested",
        dst_project="devel:openQA:tested",
    )
    res = submitter._commit_local_changes("openQA", "1.0")
    assert res == auto_submit.CommitResult.SUCCESS
    assert mock_run.call_count == 0


def test_handle_auto_submit_same_src_dst_project(
    mocker: MockerFixture,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_osc_co = mocker.patch("auto_submit.AutoSubmitter._osc_co")
    mock_update = mocker.patch("auto_submit.AutoSubmitter.update_package", return_value=True)

    pkg_dir = tmp_path / "devel:openQA:tested" / "openQA"
    pkg_dir.mkdir(parents=True)
    spec_file = pkg_dir / "openQA.spec"
    spec_file.write_text("Name: openQA\nVersion: 1.0\n")

    monkeypatch.chdir(tmp_path)
    submitter = auto_submit.AutoSubmitter(
        dir=tmp_path,
        src_project="devel:openQA:tested",
        dst_project="devel:openQA:tested",
        force=True,
    )
    res = submitter.handle_auto_submit("openQA")

    assert res is True
    # _osc_co should be called only once for src_project, not redundantly for dst_project
    mock_osc_co.assert_called_once_with("devel:openQA:tested", "openQA", server_side=True)
    # File should NOT be deleted
    assert spec_file.exists()
    mock_update.assert_called_once_with(package="openQA")


def test_run_submissions_defaults_for_tested_src_project(
    mocker: MockerFixture, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    mock_cleanup = mocker.patch("auto_submit.delete_packages_from_obs_project")
    mock_submitter = mocker.patch("auto_submit.AutoSubmitter")
    instance = mock_submitter.return_value
    instance.handle_auto_submit.return_value = True
    instance.failed_packages = []

    auto_submit._run_submissions(
        src_project="devel:openQA:tested",
        dst_project="",
        staging_project="",
        submit_target="none",
        dry_run=False,
        force=False,
        work_dir=tmp_path,
        osc_poll_interval=2,
        osc_build_start_poll_tries=90,
        throttle_days=2,
        throttle_days_leap_16=7,
        git_user="test",
        submit_target_extra="openSUSE:Leap:16.1",
        packages="openQA",
        skip_wait_for_build=False,
        cleanup_dir=True,
    )

    mock_submitter.assert_called_once()
    _, kwargs = mock_submitter.call_args
    assert kwargs["src_project"] == "devel:openQA:tested"
    assert kwargs["dst_project"] == "devel:openQA:tested"
    assert kwargs["staging_project"] == "none"
    mock_cleanup.assert_not_called()


def test_run_submissions_skips_cleanup_when_staging_equals_src(
    mocker: MockerFixture, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    mock_cleanup = mocker.patch("auto_submit.delete_packages_from_obs_project")
    mock_osc = mocker.patch("auto_submit.run_osc_cmd")
    mock_submitter = mocker.patch("auto_submit.AutoSubmitter")
    instance = mock_submitter.return_value
    instance.handle_auto_submit.return_value = True
    instance.failed_packages = []

    auto_submit._run_submissions(
        src_project="devel:openQA",
        dst_project="devel:openQA:tested",
        staging_project="devel:openQA",
        submit_target="none",
        dry_run=False,
        force=True,
        work_dir=tmp_path,
        osc_poll_interval=2,
        osc_build_start_poll_tries=90,
        throttle_days=2,
        throttle_days_leap_16=7,
        git_user="test",
        submit_target_extra="none",
        packages="pkg1",
        skip_wait_for_build=False,
        cleanup_dir=True,
    )

    mock_cleanup.assert_not_called()
    mock_osc.assert_not_called()
