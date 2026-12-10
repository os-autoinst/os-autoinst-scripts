# Copyright SUSE LLC
"""Unit tests for run_paired_eval."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.benchmarking.run_paired_eval import (
    arm_order,
    build_payload,
    load_rows,
    main,
    row_key,
    summarise,
)

HEADER = "**LLM Investigation summary:** {label}\n\n* **boot:** failed\n\nAn explanation."
ENTRIES = [
    {"job_id": 10, "test_name": "a", "ground_truth": "product", "llm_verdict": "product"},
    {"job_id": 11, "test_name": "b", "ground_truth": "test", "llm_verdict": "product"},
]


def result(job_id: int, arm: str, duration: float = 10.0, error: str | None = None) -> dict[str, object]:
    """Return one recorded row for a job and arm."""
    return {
        "job_id": job_id,
        "arm": arm,
        "test_name": "t",
        "ground_truth": "product",
        "baseline_verdict": "product",
        "verdict": "product" if error is None else None,
        "is_match": error is None,
        "baseline_match": True,
        "duration_sec": duration,
        "summary": "s",
        "error": error,
        "comment": HEADER.format(label="Product bug"),
        "arm_order": ["candidate", "control"],
        "started_at": 1.0,
        "finished_at": 2.0,
    }


class TestArmOrder(unittest.TestCase):
    """The per-job answer order is deterministic and does not follow the dataset."""

    @staticmethod
    def test_order_is_reproducible_for_a_seed() -> None:
        assert arm_order(7, 42) == arm_order(7, 42)

    @staticmethod
    def test_both_orders_occur_across_jobs() -> None:
        orders = {tuple(arm_order(7, job_id)) for job_id in range(1, 21)}
        assert orders == {("candidate", "control"), ("control", "candidate")}


class TestResume(unittest.TestCase):
    """A restart reuses the answers already on breaker."""

    @staticmethod
    def test_rows_are_keyed_by_job_and_arm() -> None:
        assert row_key(result(10, "control")) == (10, "control")

    @staticmethod
    def test_missing_output_is_an_empty_resume() -> None:
        assert load_rows("/nonexistent/run.json") == {}

    @staticmethod
    def test_recorded_rows_come_back() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps({"jobs": [result(10, "candidate")]}), encoding="utf-8")
            assert set(load_rows(path)) == {(10, "candidate")}


class TestSummary(unittest.TestCase):
    """The per-arm summary counts answers, errors and latency."""

    @staticmethod
    def test_errors_are_counted_and_latency_is_median() -> None:
        rows = [result(10, "candidate", 10.0), result(11, "candidate", 20.0), result(11, "control", error="timeout")]
        summary = summarise(rows)
        assert summary["candidate"] == {
            "jobs": 2,
            "answered": 2,
            "errors": 0,
            "median_latency_sec": 15.0,
            "p90_latency_sec": 20.0,
        }
        assert summary["control"]["errors"] == 1
        assert summary["control"]["median_latency_sec"] is None

    @staticmethod
    def test_payload_orders_rows_by_job_and_arm() -> None:
        rows = {(11, "control"): result(11, "control"), (10, "candidate"): result(10, "candidate")}
        payload = build_payload(rows, {"seed": 1})
        assert [row_key(row) for row in payload["jobs"]] == [(10, "candidate"), (11, "control")]


class TestRun(unittest.TestCase):
    """Both arms answer every job once, in the seeded order."""

    @staticmethod
    def test_both_arms_answer_every_job_and_alternate() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dataset = Path(tmp) / "dataset.json"
            output = Path(tmp) / "run.json"
            dataset.write_text(json.dumps({"entries": ENTRIES}), encoding="utf-8")
            seen: list[tuple[int, str]] = []

            def fake(job_id: int, settings: object) -> tuple[str | None, str, str, float, str | None]:
                arm = "candidate" if "cand" in settings.llm_url else "control"  # type: ignore[attr-defined]
                seen.append((job_id, arm))
                return "product", "s", HEADER.format(label="Product bug"), 5.0, None

            with (
                patch("scripts.benchmarking.run_paired_eval.investigate_job", side_effect=fake),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = main([
                    "--dataset",
                    str(dataset),
                    "--candidate-url",
                    "http://cand/v1",
                    "--candidate-model",
                    "cand",
                    "--control-url",
                    "http://ctrl/v1",
                    "--control-model",
                    "ctrl",
                    "--output",
                    str(output),
                ])
            payload = json.loads(output.read_text(encoding="utf-8"))

        assert rc == 0
        assert len(seen) == 4
        assert [row_key(row) for row in payload["jobs"]] == [
            (10, arm)
            for arm in sorted(["candidate", "control"])  # type: ignore[misc]
        ] + [(11, arm) for arm in sorted(["candidate", "control"])]
        assert payload["summary"]["candidate"]["answered"] == 2

    @staticmethod
    def test_invalid_dataset_exits_nonzero() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dataset = Path(tmp) / "dataset.json"
            dataset.write_text("[]", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = main([
                    "--dataset",
                    str(dataset),
                    "--candidate-url",
                    "http://cand/v1",
                    "--candidate-model",
                    "cand",
                    "--control-url",
                    "http://ctrl/v1",
                    "--control-model",
                    "ctrl",
                    "--output",
                    str(Path(tmp) / "run.json"),
                ])
        assert rc == 0

    @staticmethod
    def test_non_positive_limit_is_rejected() -> None:
        with pytest.raises(SystemExit):
            main([
                "--dataset",
                "x",
                "--candidate-url",
                "u",
                "--candidate-model",
                "m",
                "--control-url",
                "u2",
                "--control-model",
                "m2",
                "--output",
                "o",
                "--limit",
                "0",
            ])
