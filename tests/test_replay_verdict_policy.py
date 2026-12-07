# Copyright SUSE LLC
"""Unit tests for replay_verdict_policy."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from openqa_llm_investigate.http import AnalyzerError
from scripts.benchmarking import replay_verdict_policy

if TYPE_CHECKING:
    import pathlib

HEADER = """OpenQA Failed Job Analysis:

Test: textmode-extra
Result: failed (state done)

Previous/next runs: previous 5 run(s): failed in bootloader_s390 (`no candidate needle with tag(s) 'x3270'`)
"""

MODULE = """Found 1 failed module(s)

================================================================================
Failed Module: console/java
================================================================================

Previous modules: console/git (passed)
"""
NEEDLE = 'The module has been failed by: "x" needle check.'


def _analysis(body: str = "", header: str = HEADER, modules: str = MODULE) -> str:
    """Build an analysis whose header quotes a neighbouring job and whose module report ends with `body`."""
    return f"{header}\n{modules}\n{body}"


def _row(job_id: int, truth: str, verdict: str | None, signatures: list[str] | None = None) -> dict[str, Any]:
    """Build one scored row with the given label, verdict and signatures."""
    signatures = signatures or []
    return {
        "job_id": job_id,
        "reference": f"poo#{job_id}",
        "ground_truth": truth,
        "verdict": verdict,
        "signatures": signatures,
        "ambiguous": len(set(signatures) & {"needle-mismatch", "crash"}) > 1,
        "error": None,
    }


def _empty_matrix() -> dict[str, dict[str, int]]:
    """Return a matrix without a single hit, the shape every confusion matrix has."""
    return {
        name: dict.fromkeys((*replay_verdict_policy.CLASSES, "unanswered"), 0) for name in replay_verdict_policy.CLASSES
    }


def test_module_region_starts_after_the_modules_line() -> None:
    assert replay_verdict_policy.module_region(_analysis("x")).lstrip("\n").startswith("=====")


def test_module_region_keeps_the_whole_text_without_a_modules_line() -> None:
    assert replay_verdict_policy.module_region("no modules here") == "no modules here"


def test_module_region_takes_the_softfailed_modules_line() -> None:
    analysis = "header\nFound 2 failed/softfailed module(s)\nbody"
    assert replay_verdict_policy.module_region(analysis) == "\nbody"


def test_classify_reads_a_needle_mismatch_as_a_test_signature() -> None:
    policy = replay_verdict_policy.classify(_analysis(NEEDLE))
    assert (policy.verdict, policy.signatures, policy.ambiguous) == ("test", ("needle-mismatch",), False)


def test_classify_reads_a_missing_needle_tag_as_a_test_signature() -> None:
    policy = replay_verdict_policy.classify(_analysis("no candidate needle with tag(s) 'agama-root'"))
    assert policy.verdict == "test"


def test_classify_reads_a_panic_as_a_product_signature() -> None:
    policy = replay_verdict_policy.classify(_analysis("Kernel panic - not syncing: VFS: Unable to mount root fs"))
    assert (policy.verdict, policy.signatures) == ("product", ("crash",))


def test_classify_reads_a_crash_key_error_as_a_product_signature() -> None:
    analysis = _analysis().replace("Failed Module:", "Key error: crash kernel oops in vmcore-dmesg.txt\nFailed:")
    assert replay_verdict_policy.classify(analysis).verdict == "product"


def test_classify_reads_a_stopped_worker_as_an_infra_signature() -> None:
    policy = replay_verdict_policy.classify(_analysis("Reason: quit: worker has been stopped or restarted"))
    assert (policy.verdict, policy.signatures) == ("infra", ("worker-or-host",))


def test_classify_abstains_when_signatures_contradict() -> None:
    policy = replay_verdict_policy.classify(_analysis("Kernel panic\nno candidate needle with tag(s) 'a'"))
    assert (policy.verdict, policy.ambiguous) == (None, True)
    assert set(policy.signatures) == {"crash", "needle-mismatch"}


def test_classify_abstains_without_a_signature() -> None:
    policy = replay_verdict_policy.classify(_analysis("./test_java.sh failed"))
    assert (policy.verdict, policy.signatures, policy.ambiguous) == (None, (), False)


def test_classify_ignores_a_needle_of_the_run_history() -> None:
    analysis = _analysis("./test_java.sh failed", modules="Found 1 failed module(s)\nbody\n")
    assert "no candidate needle" in analysis
    assert replay_verdict_policy.classify(analysis).verdict is None


def test_build_rows_keeps_a_labelled_job_with_its_signatures() -> None:
    labels = {7: {"reference": "poo#1", "label": "test", "scored": True}}
    rows = replay_verdict_policy.build_rows([7], {"7": {"analysis": _analysis(NEEDLE)}}, labels)
    assert (rows[0]["verdict"], rows[0]["reference"], rows[0]["signatures"]) == (
        "test",
        "poo#1",
        ["needle-mismatch"],
    )


def test_build_rows_skips_an_unlabelled_job() -> None:
    assert replay_verdict_policy.build_rows([7], {"7": {"analysis": ""}}, {}) == []


def test_build_rows_skips_an_unscored_label() -> None:
    labels = {7: {"reference": "poo#1", "label": "test", "scored": False}}
    assert replay_verdict_policy.build_rows([7], {}, labels) == []


def test_build_rows_carries_the_fetch_error() -> None:
    labels = {7: {"reference": "poo#1", "label": "product"}}
    rows = replay_verdict_policy.build_rows([7], {"7": {"analysis": "", "error": "404"}}, labels)
    assert (rows[0]["verdict"], rows[0]["error"]) == (None, "404")


def test_census_counts_signatures_and_states() -> None:
    rows = [
        _row(1, "test", "test", ["needle-mismatch"]),
        _row(2, "product", None, ["crash", "needle-mismatch"]),
        {**_row(3, "product", None), "error": "timeout"},
    ]
    summary = replay_verdict_policy.census(rows)
    states = (summary.total, summary.unambiguous, summary.ambiguous, summary.no_signature, summary.errors)
    assert states == (3, 1, 1, 1, 1)
    assert summary.by_signature == {"needle-mismatch": 2, "crash": 1, "worker-or-host": 0}


def test_confusion_sends_an_abstention_to_unanswered() -> None:
    matrix = replay_verdict_policy.confusion([_row(1, "product", None), _row(2, "test", "test")])
    assert (matrix["product"]["unanswered"], matrix["test"]["test"]) == (1, 1)


def test_confusion_ignores_a_row_whose_label_is_not_a_class() -> None:
    assert replay_verdict_policy.confusion([_row(1, "unknown", "test")]) == _empty_matrix()


def test_format_matrix_lists_every_class_column() -> None:
    table = replay_verdict_policy.format_matrix(replay_verdict_policy.confusion([_row(1, "test", "test")]))
    assert "| **Test** | 0 | 1 | 0 | 0 |" in table


def test_format_census_lists_every_signature() -> None:
    lines = replay_verdict_policy.format_census(replay_verdict_policy.census([_row(1, "test", "test")]))
    assert "| `worker-or-host` | infra | 0 |" in lines
    assert "**Rows without a signature**: 1" in lines


def test_format_replay_report_has_the_section_and_both_matrices() -> None:
    report = replay_verdict_policy.format_replay_report([_row(1, "test", "test", ["needle-mismatch"])])
    assert report.startswith("## Rule replay\n")
    assert "**Accuracy (rows)**: **100.0%**" in report
    assert report.count("#### Confusion matrix") == 2


def test_format_replay_report_needs_no_control() -> None:
    assert "Paired comparison" not in replay_verdict_policy.format_replay_report([_row(1, "test", "test")])


def test_override_rows_keeps_the_model_verdict_where_the_rule_abstains() -> None:
    rows = [_row(1, "test", "test"), _row(2, "product", None)]
    merged = replay_verdict_policy.override_rows(rows, {1: "product", 2: "infra"})
    assert [row["verdict"] for row in merged] == ["test", "infra"]


def test_format_replay_report_adds_the_override_arm() -> None:
    rows = [_row(1, "test", "test", ["needle-mismatch"]), _row(2, "product", None)]
    control = [
        {"job_id": 1, "reference": "poo#1", "ground_truth": "test", "verdict": "product"},
        {"job_id": 2, "reference": "poo#2", "ground_truth": "product", "verdict": "product"},
    ]
    report = replay_verdict_policy.format_replay_report(rows, control)
    assert "#### The rule on top of the control arm" in report
    assert "Rule overrides the model where it votes" in report


def test_format_replay_report_drops_a_row_without_a_class_label() -> None:
    rows = [_row(1, "unknown", "test"), _row(2, "test", "test")]
    assert "**Rows / tickets**: 1 / 1" in replay_verdict_policy.format_replay_report(rows)


def test_load_cache_returns_nothing_without_a_file(tmp_path: pathlib.Path) -> None:
    assert replay_verdict_policy.load_cache(tmp_path / "cache.json") == {}


def test_load_cache_reads_a_job_id_keyed_object(tmp_path: pathlib.Path) -> None:
    (tmp_path / "cache.json").write_text(json.dumps({"7": {"analysis": "body"}}))
    assert replay_verdict_policy.load_cache(tmp_path / "cache.json") == {"7": {"analysis": "body"}}


def test_load_cache_rejects_a_list(tmp_path: pathlib.Path) -> None:
    (tmp_path / "cache.json").write_text("[]")
    with pytest.raises(TypeError, match="job-id keyed"):
        replay_verdict_policy.load_cache(tmp_path / "cache.json")


def test_fetch_missing_fetches_and_caches_every_missing_job(tmp_path: pathlib.Path) -> None:
    cache = tmp_path / "sub" / "cache.json"
    with patch.object(replay_verdict_policy, "analyze_job", return_value="analysis"):
        analyses = replay_verdict_policy.fetch_missing([7], {}, cache, "http://host")
    assert analyses == {"7": {"analysis": "analysis"}}
    assert json.loads(cache.read_text()) == {"7": {"analysis": "analysis"}}


def test_fetch_missing_records_a_fetch_failure(tmp_path: pathlib.Path) -> None:
    with patch.object(replay_verdict_policy, "analyze_job", side_effect=AnalyzerError("404")):
        analyses = replay_verdict_policy.fetch_missing([7], {}, tmp_path / "cache.json", "http://host")
    assert analyses["7"]["error"] == "404"


def test_fetch_missing_keeps_a_complete_cache_untouched(tmp_path: pathlib.Path) -> None:
    cached = {"7": {"analysis": "kept"}}
    with patch.object(replay_verdict_policy, "analyze_job") as fetch:
        assert replay_verdict_policy.fetch_missing([7], cached, tmp_path / "cache.json", "http://host") == cached
    fetch.assert_not_called()


def test_disputed_rows_takes_the_lowest_job_ids_of_the_disputed_class() -> None:
    rows = [_row(9, "test", None, ["needle-mismatch"]), _row(3, "test", None), _row(4, "product", None)]
    control: dict[int, str | None] = {3: "product", 9: "product", 4: "test"}
    assert [row["job_id"] for row in replay_verdict_policy.disputed_rows(rows, control, 2)] == [3, 9]


def _question(
    number: int = 1,
    job_id: int = 3,
    recommendation: str = "test",
    shape: str = "needle-mismatch",
    signature: str = "needle-mismatch",
) -> replay_verdict_policy.Question:
    """Build one spot check question with the evidence a real row carries."""
    return replay_verdict_policy.Question(
        number=number,
        job_id=job_id,
        test_name="gnome",
        ticket="poo#3",
        ticket_summary="test fails in agama",
        module="installation/agama",
        failed_by="no candidate needle with tag(s) 'agama-root'",
        signature=signature,
        recommendation=recommendation,
        shape=shape,
    )


def test_recommendation_reads_a_needle_as_a_test_shape() -> None:
    assert replay_verdict_policy.recommendation(_analysis(NEEDLE)) == ("test", "needle-mismatch")


def test_recommendation_reads_a_crash_as_a_product_shape() -> None:
    assert replay_verdict_policy.recommendation(_analysis("Kernel panic\n")) == ("product", "crash")


def test_recommendation_reads_a_missing_failing_step_as_the_opaque_shape() -> None:
    analysis = _analysis("", modules="Found 1 failed module(s)\n\nFailed Module: x11/x\n\n")
    assert replay_verdict_policy.recommendation(analysis) == ("test", "no-failing-step")


def test_recommendation_reads_a_harness_assertion_as_a_test_shape() -> None:
    analysis = _analysis('The module has been failed by: "test_certificates_are_present[bci/python3.11]" step.')
    assert replay_verdict_policy.recommendation(analysis) == ("test", "harness-assertion")


def test_recommendation_reads_a_test_scripts_own_script_as_a_product_shape() -> None:
    analysis = _analysis('The module has been failed by: "./test_java.sh" command.')
    assert replay_verdict_policy.recommendation(analysis) == ("product", "product-under-test")


def test_recommendation_reads_a_test_script_as_a_product_shape() -> None:
    analysis = _analysis('The module has been failed by: "./test.sh http://10.0.2.2:20000" command.')
    assert replay_verdict_policy.recommendation(analysis) == ("product", "product-under-test")


def test_ticket_summaries_reads_the_audit_cache(tmp_path: pathlib.Path) -> None:
    (tmp_path / "poo_3.json").write_text(json.dumps({"summary": "test fails in agama"}))
    summaries = replay_verdict_policy.ticket_summaries({"poo#3", "poo#4"}, tmp_path)
    assert summaries == {"poo#3": "test fails in agama", "poo#4": ""}


def test_questions_for_numbers_the_rows_and_uses_the_evidence() -> None:
    rows = [_row(3, "test", None, ["needle-mismatch"]), _row(4, "test", None)]
    test_script = 'The module has been failed by: "./test.sh http://10.0.2.2:20000" command.'
    analyses = {"3": {"analysis": _analysis(NEEDLE)}, "4": {"analysis": _analysis(test_script)}}
    questions = replay_verdict_policy.questions_for(rows, analyses, {3: "gnome"}, {})
    assert [(q.number, q.recommendation, q.shape) for q in questions] == [
        (1, "test", "needle-mismatch"),
        (2, "product", "product-under-test"),
    ]
    assert questions[0].module == "console/java"
    assert questions[1].failed_by == "./test.sh http://10.0.2.2:20000"


def test_questions_for_names_a_missing_module_and_step() -> None:
    questions = replay_verdict_policy.questions_for([_row(3, "test", None)], {"3": {"analysis": ""}}, {}, {})
    assert (questions[0].module, questions[0].failed_by) == ("no failed module reported", "no failing step shown")
    assert questions[0].recommendation == "test"


def test_parse_answers_accepts_every_recommendation() -> None:
    questions = [_question(1), _question(2, job_id=4, recommendation="product", shape="product-under-test")]
    answers = replay_verdict_policy.parse_answers("yes", questions)
    assert [a["verdict"] for a in answers] == ["test", "product"]
    assert [a["unclear"] for a in answers] == [False, False]


def test_parse_answers_overrides_only_the_named_rows() -> None:
    questions = [_question(1), _question(2, job_id=4)]
    answers = replay_verdict_policy.parse_answers("1a", questions)
    assert [a["verdict"] for a in answers] == ["product", "test"]


def test_parse_answers_flags_an_opaque_row_left_at_test() -> None:
    questions = [_question(1, shape="no-failing-step", signature="none")]
    assert replay_verdict_policy.parse_answers("yes", questions)[0]["unclear"] is True


def test_parse_answers_rejects_a_row_outside_the_set() -> None:
    with pytest.raises(ValueError, match="is not"):
        replay_verdict_policy.parse_answers("5a", [_question(1)])


def test_parse_answers_rejects_a_letter_outside_the_classes() -> None:
    with pytest.raises(ValueError, match="is not"):
        replay_verdict_policy.parse_answers("1d", [_question(1)])


def test_load_answers_returns_nothing_without_a_file(tmp_path: pathlib.Path) -> None:
    assert replay_verdict_policy.load_answers(tmp_path / "answers.json") == {}


def test_load_answers_indexes_them_by_job_id(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "answers.json"
    path.write_text(json.dumps([{"job_id": 3, "verdict": "test"}]))
    assert replay_verdict_policy.load_answers(path) == {3: {"job_id": 3, "verdict": "test"}}


def test_format_spot_check_leaves_the_verdict_column_empty_without_answers() -> None:
    text = replay_verdict_policy.format_spot_check([_question()], {})
    assert "| Job | Test | Ticket | Failed by | Ticket summary | Signature | Verdict |" in text
    assert "agama-root" in text
    assert text.rstrip().endswith("| needle-mismatch |  |")


def test_format_spot_check_fills_the_recorded_verdict() -> None:
    text = replay_verdict_policy.format_spot_check([_question()], {3: {"job_id": 3, "verdict": "product"}})
    assert text.rstrip().endswith("| needle-mismatch | product |")


def test_format_spot_check_escapes_a_pipe_in_a_cell() -> None:
    question = _question()
    escaped = dataclasses.replace(question, ticket_summary="a | b")
    assert "a \\| b" in replay_verdict_policy.format_spot_check([escaped], {})


@pytest.fixture
def files(tmp_path: pathlib.Path) -> dict[str, pathlib.Path]:
    """Write a cache, a dataset, a sample and a control run that share two job ids."""
    paths = {
        "cache": tmp_path / "cache.json",
        "dataset": tmp_path / "dataset.json",
        "sample": tmp_path / "sample.json",
        "control": tmp_path / "control.json",
        "dir": tmp_path,
    }
    paths["cache"].write_text(json.dumps({"3": {"analysis": _analysis(NEEDLE)}, "4": {"analysis": ""}}))
    paths["dataset"].write_text(
        json.dumps({
            "entries": [
                {"job_id": 3, "reference": "poo#3", "label": "test"},
                {"job_id": 4, "reference": "boo#4", "label": "product"},
            ]
        })
    )
    paths["sample"].write_text(json.dumps({"entries": [{"job_id": 3, "test_name": "gnome"}, {"job_id": 4}]}))
    paths["control"].write_text(json.dumps({"jobs": [{"job_id": 3, "verdict": "product"}]}))
    return paths


def _run(files: dict[str, pathlib.Path], *extra: str) -> int:
    return replay_verdict_policy.main([
        "--offline",
        "--dataset",
        str(files["dataset"]),
        "--sample",
        str(files["sample"]),
        "--cache",
        str(files["cache"]),
        *extra,
    ])


def test_main_scores_the_cache_offline(files: dict[str, pathlib.Path]) -> None:
    with contextlib.redirect_stdout(io.StringIO()) as stdout:
        assert _run(files, "--control", str(files["control"])) == 0
    assert "## Rule replay" in stdout.getvalue()
    assert "Paired comparison" in stdout.getvalue()


def test_main_writes_the_report_and_the_spot_check(files: dict[str, pathlib.Path]) -> None:
    markdown, spot_check = files["dir"] / "report.md", files["dir"] / "spot.md"
    _run(files, "--control", str(files["control"]), "--markdown", str(markdown), "--spot-check", str(spot_check))
    assert markdown.read_text().startswith("## Rule replay")
    assert "| [3](https://openqa.opensuse.org/tests/3) | gnome | poo#3 | x |  | needle-mismatch |  |" in (
        spot_check.read_text()
    )


def test_main_fails_offline_on_a_missing_analysis(files: dict[str, pathlib.Path]) -> None:
    files["cache"].write_text("{}")
    assert _run(files) == 1


def test_main_scores_without_a_control(files: dict[str, pathlib.Path]) -> None:
    with contextlib.redirect_stdout(io.StringIO()) as stdout:
        _run(files)
    assert "Paired comparison" not in stdout.getvalue()


def test_main_fetches_the_missing_analyses_when_online(files: dict[str, pathlib.Path]) -> None:
    files["cache"].write_text("{}")
    args = ["--dataset", str(files["dataset"]), "--sample", str(files["sample"]), "--cache", str(files["cache"])]
    filled = {"3": {"analysis": _analysis(NEEDLE)}}
    with (
        patch.object(replay_verdict_policy, "fetch_missing", return_value=filled),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        assert replay_verdict_policy.main(args) == 0


def test_main_interview_prints_the_questions(files: dict[str, pathlib.Path]) -> None:
    files["sample"].write_text(json.dumps({"entries": [{"job_id": 3, "test_name": "gnome"}]}))
    files["cache"].write_text(json.dumps({"3": {"analysis": _analysis(NEEDLE)}}))
    files["control"].write_text(json.dumps({"jobs": [{"job_id": 3, "verdict": "product"}]}))
    with contextlib.redirect_stdout(io.StringIO()) as stdout:
        assert _run(files, "--control", str(files["control"]), "--interview") == 0
    out = stdout.getvalue()
    assert "- [1] [job 3]" in out
    assert "poo#3" in out
    assert "answer `b*`" in out
    assert "## Rule replay" not in out


def test_main_answer_records_the_verdicts_and_fills_the_spot_check(files: dict[str, pathlib.Path]) -> None:
    files["sample"].write_text(json.dumps({"entries": [{"job_id": 3, "test_name": "gnome"}]}))
    files["cache"].write_text(json.dumps({"3": {"analysis": _analysis(NEEDLE)}}))
    files["control"].write_text(json.dumps({"jobs": [{"job_id": 3, "verdict": "product"}]}))
    answers, spot_check = files["dir"] / "answers.json", files["dir"] / "spot.md"
    _run(
        files,
        "--control",
        str(files["control"]),
        "--answer",
        "1a",
        "--answers",
        str(answers),
        "--spot-check",
        str(spot_check),
    )
    assert json.loads(answers.read_text())[0]["verdict"] == "product"
    assert spot_check.read_text().rstrip().endswith("| needle-mismatch | product |")


def test_main_rejects_an_answer_outside_the_numbered_rows(files: dict[str, pathlib.Path]) -> None:
    files["sample"].write_text(json.dumps({"entries": [{"job_id": 3, "test_name": "gnome"}]}))
    files["cache"].write_text(json.dumps({"3": {"analysis": _analysis(NEEDLE)}}))
    files["control"].write_text(json.dumps({"jobs": [{"job_id": 3, "verdict": "product"}]}))
    answers = files["dir"] / "answers.json"
    assert _run(files, "--control", str(files["control"]), "--answer", "9a", "--answers", str(answers)) == 1
    assert not answers.exists()
