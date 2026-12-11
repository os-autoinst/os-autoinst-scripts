# Copyright SUSE LLC
"""Unit tests for build_human_sheet."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.benchmarking.build_human_sheet import (
    format_sheet,
    load_entries,
    load_run,
    log_size,
    main,
    stratified_sample,
    undecided,
)


def entry(job_id: int, label: str) -> dict[str, object]:
    """Return one dataset entry."""
    return {"job_id": job_id, "ground_truth": label, "reference": f"poo#{job_id}"}


def pair_row(job_id: int, arm: str) -> dict[str, object]:
    """Return one run row."""
    return {"job_id": job_id, "arm": arm, "comment": f"{arm} comment for {job_id}"}


class TestStratifiedSample(unittest.TestCase):
    """Eight pairs per labelled class, half with small and half with large logs."""

    @staticmethod
    def test_four_small_and_four_large_per_class() -> None:
        jobs = list(range(100, 120))
        entries = {job: entry(job, "product" if job < 110 else "test") for job in jobs}
        sizes = {job: job * 1000 for job in jobs}
        chosen = stratified_sample(entries, sizes)
        product = [job for job in chosen if entries[job]["ground_truth"] == "product"]
        assert len(product) == 8
        assert min(product) < 105
        assert max(product) >= 106

    @staticmethod
    def test_jobs_without_logs_sort_first_and_are_still_sampled() -> None:
        entries = {job: entry(job, "test") for job in range(1, 11)}
        sizes = {job: (None if job < 3 else 1000 * job) for job in entries}
        chosen = stratified_sample(entries, sizes)
        assert len(chosen) == 8
        assert {1, 2} <= set(chosen)


class TestUndecided(unittest.TestCase):
    """Ambiguous pairs and near ties go to the human."""

    @staticmethod
    def test_selection() -> None:
        judged = [
            {"job_id": 1, "outcome": "candidate", "score_delta": 9},
            {"job_id": 2, "outcome": "ambiguous", "score_delta": 9},
            {"job_id": 3, "outcome": "control", "score_delta": -1},
            {"job_id": 4, "outcome": "candidate", "score_delta": 3},
        ]
        assert undecided(judged) == [2, 3]
        assert undecided(judged, limit=1) == [2]


class TestLoaders(unittest.TestCase):
    """Run rows give both comments per job; the dataset supplies labels."""

    @staticmethod
    def test_only_complete_pairs_are_kept() -> None:
        payload = {"jobs": [pair_row(1, "candidate"), pair_row(1, "control"), pair_row(2, "candidate")]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            comments, _metadata = load_run(str(path))
        assert list(comments) == [1]

    @staticmethod
    def test_entries_are_keyed_by_job() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dataset.json"
            path.write_text(json.dumps({"entries": [entry(1, "test")]}), encoding="utf-8")
            assert load_entries(str(path))[1]["ground_truth"] == "test"

    @staticmethod
    def test_missing_log_has_no_size() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assert log_size(1, Path(tmp)) is None

    @staticmethod
    def test_cached_log_reports_its_size() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "1-autoinst-log.txt").write_text("x" * 42, encoding="utf-8")
            assert log_size(1, Path(tmp)) == 42


class TestFormat(unittest.TestCase):
    """Every chosen pair carries both comments and an empty winner line."""

    @staticmethod
    def test_sheet_has_one_winner_line_per_pair() -> None:
        comments = {1: {"candidate": "c1", "control": "k1"}}
        entries = {1: entry(1, "product")}
        sheet = format_sheet([1], comments, entries, {1: 2048}, {1: {"outcome": "candidate", "score_delta": 4}})
        assert sheet.count("winner: ") == 1
        assert "### candidate" in sheet
        assert "c1" in sheet
        assert "poo#1" in sheet


class TestMain(unittest.TestCase):
    """The command line writes the sheet from a run file, dataset and judge output."""

    @staticmethod
    def test_sheet_is_written() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run.json"
            dataset = Path(tmp) / "dataset.json"
            judged = Path(tmp) / "judged.json"
            output = Path(tmp) / "sheet.md"
            run.write_text(json.dumps({"jobs": [pair_row(1, "candidate"), pair_row(1, "control")]}))
            dataset.write_text(json.dumps({"entries": [entry(1, "product")]}))
            judged.write_text(json.dumps({"pairs": [{"job_id": 1, "outcome": "candidate", "score_delta": 5}]}))
            rc = main([
                str(run),
                "--dataset",
                str(dataset),
                "--judged",
                str(judged),
                "--output",
                str(output),
                "--log-dir",
                tmp,
            ])
            text = output.read_text(encoding="utf-8")
        assert rc == 0
        assert "winner: " in text
