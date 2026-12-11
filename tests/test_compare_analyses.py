# Copyright SUSE LLC
"""Unit tests for compare_analyses."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.benchmarking.compare_analyses import (
    Judge,
    bootstrap_ci,
    cohen_kappa,
    judge_pair,
    load_pairs,
    main,
    pair_order,
    parse_judge_reply,
    summarise,
    win_rate,
)


def reply(content: str) -> str:
    """Return a chat-completions body that carries the given content."""
    return json.dumps({"choices": [{"message": {"content": content}}]})


GOOD = json.dumps({"scores": {}, "winner": "A", "reason": "clearer evidence"})


class TestPairOrder(unittest.TestCase):
    """The hidden position of each arm is deterministic per job."""

    @staticmethod
    def test_order_is_reproducible() -> None:
        assert pair_order(7, 42) == pair_order(7, 42)

    @staticmethod
    def test_both_orders_occur() -> None:
        seen = {tuple(pair_order(7, job_id)) for job_id in range(1, 40)}
        assert seen == {("candidate", "control"), ("control", "candidate")}


class TestParseReply(unittest.TestCase):
    """The judge answer survives a fence or surrounding prose, and unusable text is rejected."""

    @staticmethod
    def test_plain_json_is_parsed() -> None:
        assert parse_judge_reply(reply(GOOD))["winner"] == "A"

    @staticmethod
    def test_fenced_json_is_parsed() -> None:
        assert parse_judge_reply(reply("```json\n" + GOOD + "\n```"))["winner"] == "A"

    @staticmethod
    def test_unknown_winner_is_rejected() -> None:
        assert parse_judge_reply(reply(json.dumps({"winner": "maybe"}))) is None

    @staticmethod
    def test_prose_without_json_is_rejected() -> None:
        assert parse_judge_reply(reply("A is better.")) is None

    @staticmethod
    def test_missing_choice_is_rejected() -> None:
        assert parse_judge_reply(json.dumps({"error": "nope"})) is None


class TestJudgePair(unittest.TestCase):
    """The winner is stated in arm terms, and both orders must agree."""

    @staticmethod
    def test_agreeing_orders_decide_the_pair() -> None:
        judge = Judge("http://j", "m", "k")
        answers = iter([{"winner": "A"}, {"winner": "B"}])
        with patch.object(judge, "ask", side_effect=lambda _prompt: next(answers)):
            result = judge_pair(judge, "cand text", "ctrl text", 1, 7)
        assert result["outcome"] == pair_order(7, 1)[0]
        assert result["forward"] == result["swapped"]

    @staticmethod
    def test_flipped_answers_are_ambiguous() -> None:
        judge = Judge("http://j", "m", "k")
        answers = iter([{"winner": "A"}, {"winner": "A"}])
        with patch.object(judge, "ask", side_effect=lambda _prompt: next(answers)):
            result = judge_pair(judge, "cand text", "ctrl text", 1, 7)
        assert result["outcome"] == "ambiguous"

    @staticmethod
    def test_swapped_order_maps_positions_back_to_arms() -> None:
        judge = Judge("http://j", "m", "k")
        with patch.object(judge, "ask", side_effect=[{"winner": "B"}, {"winner": "A"}]):
            result = judge_pair(judge, "cand text", "ctrl text", 3, 7)
        assert result["outcome"] == result["forward"]

    @staticmethod
    def test_ties_are_reported_as_ties() -> None:
        judge = Judge("http://j", "m", "k")
        with patch.object(judge, "ask", return_value={"winner": "tie"}):
            result = judge_pair(judge, "cand text", "ctrl text", 1, 7)
        assert result["outcome"] == "tie"


class TestPromptOrder(unittest.TestCase):
    """The arm in position A follows the seeded order; the prompt content must move with it."""

    @staticmethod
    def test_first_prompt_starts_with_the_arm_in_position_a() -> None:
        judge = Judge("http://j", "m", "k")
        order = pair_order(7, 1)
        seen: list[str] = []

        def ask(prompt: str) -> dict[str, str]:
            seen.append(prompt)
            return {"winner": "A", "scores": {}}

        with patch.object(judge, "ask", side_effect=ask):
            result = judge_pair(judge, "CANDIDATE TEXT", "CONTROL TEXT", 1, 7)
        first = "CANDIDATE TEXT" if order[0] == "candidate" else "CONTROL TEXT"
        second = "CONTROL TEXT" if order[0] == "candidate" else "CANDIDATE TEXT"
        assert seen[0].index(first) < seen[0].index(second)
        assert seen[1].index(second) < seen[1].index(first)
        assert result["position"] == order[0]

    @staticmethod
    def test_score_delta_follows_the_rubric_totals() -> None:
        judge = Judge("http://j", "m", "k")
        high = {"evidence": 5, "diagnosis": 5, "actionability": 5, "no_invention": 5, "completeness": 5}
        low = {"evidence": 1, "diagnosis": 1, "actionability": 1, "no_invention": 1, "completeness": 1}
        calls = iter([{"winner": "A", "scores": {"A": high, "B": low}}, {"winner": "B", "scores": {"A": low, "B": high}}])
        with patch.object(judge, "ask", side_effect=lambda _prompt: next(calls)):
            result = judge_pair(judge, "c", "k", 1, 7)
        assert result["score_delta"] == (25 + 25) - (5 + 5)
        assert result["scores"]["candidate"] == 50


class TestJudgeRetry(unittest.TestCase):
    """An unparseable answer is retried once and then reported."""

    @staticmethod
    def test_second_answer_is_used() -> None:
        judge = Judge("http://j", "m", "k")
        bodies = iter([reply("no json"), reply(GOOD)])
        with patch(
            "scripts.benchmarking.compare_analyses._http_post",
            side_effect=lambda *_args, **_kwargs: next(bodies),
        ):
            assert judge.ask("p")["winner"] == "A"

    @staticmethod
    def test_two_unusable_answers_raise() -> None:
        judge = Judge("http://j", "m", "k")
        with (
            patch("scripts.benchmarking.compare_analyses._http_post", return_value=reply("no json")),
            pytest.raises(ValueError, match="no usable JSON"),
        ):
            judge.ask("p")


class TestStatistics(unittest.TestCase):
    """Win rate, interval and agreement are computed over decided pairs."""

    @staticmethod
    def test_win_rate_ignores_ambiguous_and_ties() -> None:
        assert win_rate(["candidate", "candidate", "control", "ambiguous", "tie"]) == pytest.approx(0.6667)

    @staticmethod
    def test_empty_win_rate_is_none() -> None:
        assert win_rate(["ambiguous"]) is None

    @staticmethod
    def test_interval_brackets_the_point_estimate() -> None:
        pairs = [("poo#1", "candidate")] * 8 + [("poo#2", "control")] * 4
        low, high = bootstrap_ci(pairs, resamples=200)
        assert low <= 8 / 12 <= high

    @staticmethod
    def test_kappa_is_one_for_perfect_agreement() -> None:
        assert cohen_kappa([("candidate", "candidate"), ("control", "control")]) == pytest.approx(1.0)

    @staticmethod
    def test_kappa_is_none_without_overlap() -> None:
        assert cohen_kappa([]) is None

    @staticmethod
    def test_summary_reports_counts_and_kappa() -> None:
        pairs = [
            {"job_id": 1, "outcome": "candidate"},
            {"job_id": 2, "outcome": "control"},
            {"job_id": 3, "outcome": "ambiguous"},
        ]
        summary = summarise(pairs, {1: "poo#1", 2: "poo#2", 3: "poo#3"}, {1: "candidate", 2: "control"})
        assert summary["pairs"] == 3
        assert summary["decided"] == 2
        assert summary["ambiguous"] == 1
        assert summary["kappa"] == pytest.approx(1.0)


class TestLoadPairs(unittest.TestCase):
    """Only jobs with comments from both arms enter the comparison."""

    @staticmethod
    def test_incomplete_pairs_are_dropped() -> None:
        payload = {
            "jobs": [
                {"job_id": 1, "arm": "candidate", "comment": "c"},
                {"job_id": 1, "arm": "control", "comment": "k"},
                {"job_id": 2, "arm": "candidate", "comment": "c"},
                {"job_id": 2, "arm": "control", "comment": ""},
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            pairs = load_pairs(str(path))
        assert [pair["job_id"] for pair in pairs] == [1]


class TestMain(unittest.TestCase):
    """The entry point guards its inputs and supports a dry pass."""

    @staticmethod
    def test_dry_lists_pairs_without_judging() -> None:
        payload = {
            "jobs": [
                {"job_id": 1, "arm": "candidate", "comment": "c"},
                {"job_id": 1, "arm": "control", "comment": "k"},
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run.json"
            dataset = Path(tmp) / "dataset.json"
            run.write_text(json.dumps(payload), encoding="utf-8")
            dataset.write_text(json.dumps({"entries": [{"job_id": 1, "ground_truth": "test", "reference": "poo#1"}]}))
            with (
                patch("scripts.benchmarking.compare_analyses._http_post") as http,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = main([str(run), "--dataset", str(dataset), "--dry"])
        assert rc == 0
        http.assert_not_called()

    @staticmethod
    def test_judging_without_endpoint_exits_nonzero() -> None:
        payload = {
            "jobs": [{"job_id": 1, "arm": "candidate", "comment": "c"}, {"job_id": 1, "arm": "control", "comment": "k"}]
        }
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run.json"
            dataset = Path(tmp) / "dataset.json"
            run.write_text(json.dumps(payload), encoding="utf-8")
            dataset.write_text(json.dumps({"entries": [{"job_id": 1, "ground_truth": "test", "reference": "poo#1"}]}))
            with contextlib.redirect_stdout(io.StringIO()):
                rc = main([str(run), "--dataset", str(dataset)])
        assert rc == 1
