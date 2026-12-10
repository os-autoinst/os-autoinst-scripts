# Copyright SUSE LLC
"""Unit tests for check_analysis_grounding."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.benchmarking.check_analysis_grounding import (
    ArmReport,
    ReferenceResolver,
    check_comment,
    extract_claims,
    format_markdown,
    load_log,
    main,
    merge,
    normalise,
    report_rows,
)

LOG = "+++ test started\n# wait_serial expected: failed to start\nModule boot finished\n"
COMMENT = """**LLM Investigation summary:**

Found `Module boot finished` in the log and the snippet

```
# wait_serial expected: failed to start
```

The module `console::boot` failed. See poo#210528 and bsc#999999.
Job https://openqa.opensuse.org/tests/6287643
"""


class TestNormalise(unittest.TestCase):
    """Comparing text needs one canonical form."""

    @staticmethod
    def test_escapes_are_dropped_and_whitespace_collapses() -> None:
        assert normalise("\x1b[31mfailed\n\n  to\tstart\x1b[0m") == "failed to start"


class TestExtractClaims(unittest.TestCase):
    """A comment's checkable claims come from quotes, modules, refs and job ids."""

    @staticmethod
    def test_fenced_and_inline_quotes_are_collected() -> None:
        claims = extract_claims(COMMENT)
        assert "Module boot finished" in claims.quotes
        assert "# wait_serial expected: failed to start" in claims.quotes

    @staticmethod
    def test_modules_refs_and_job_ids_are_collected() -> None:
        claims = extract_claims(COMMENT)
        assert claims.modules == ("console::boot",)
        assert claims.refs == (("bsc", "999999"), ("poo", "210528"))
        assert claims.job_ids == ("6287643",)

    @staticmethod
    def test_short_inline_spans_are_not_claims() -> None:
        assert extract_claims("`abc` is too short").quotes == ()


class TestCheckComment(unittest.TestCase):
    """Each claim resolves against the log or the ticket tracker."""

    @staticmethod
    def test_grounded_quotes_and_module_count_towards_the_rate() -> None:
        resolver = ReferenceResolver("http://progress", "http://bugzilla")
        with patch.object(resolver, "resolves", return_value=True):
            report = check_comment(COMMENT, LOG, resolver, "candidate", fetched=True)
        assert report.grounded == 5
        assert report.ungrounded == 2
        assert report.fabricated_refs == 0
        assert report.ungrounded_samples == ["console::boot"]

    @staticmethod
    def test_missing_reference_is_fabricated_and_a_private_one_unverifiable() -> None:
        answers = {("poo", "210528"): None, ("bsc", "999999"): False}
        resolver = ReferenceResolver("http://progress", "http://bugzilla")
        with patch.object(resolver, "resolves", side_effect=lambda kind, number: answers[kind, number]):
            report = check_comment("See poo#210528 and bsc#999999.", LOG, resolver, "control", fetched=True)
        assert report.fabricated_refs == 1
        assert report.unverifiable == 1

    @staticmethod
    def test_missing_log_makes_every_quote_unverifiable() -> None:
        resolver = ReferenceResolver("http://progress", "http://bugzilla")
        with patch.object(resolver, "resolves", return_value=True):
            report = check_comment(COMMENT, "", resolver, "candidate", fetched=False)
        assert report.grounded == 2
        assert report.ungrounded == 0
        assert report.unverifiable == 5

    @staticmethod
    def test_rate_ignores_unverifiable_claims() -> None:
        report = ArmReport(arm="x", grounded=3, ungrounded=1, unverifiable=9)
        assert report.grounded_claim_rate == pytest.approx(0.75)


class TestLoadLog(unittest.TestCase):
    """The log is fetched once and then read from the cache."""

    @staticmethod
    def test_dry_reads_nothing() -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.benchmarking.check_analysis_grounding._http_get") as http,
        ):
            body, fetched = load_log(1, "http://o", Path(tmp), dry=True)
        assert (body, fetched) == ("", False)
        http.assert_not_called()

    @staticmethod
    def test_cache_hit_skips_the_network() -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.benchmarking.check_analysis_grounding._http_get") as http,
        ):
            (Path(tmp) / "1-autoinst-log.txt").write_text(LOG, encoding="utf-8")
            body, fetched = load_log(1, "http://o", Path(tmp), dry=False)
        assert fetched
        assert body == LOG
        http.assert_not_called()

    @staticmethod
    def test_unreachable_log_is_reported_as_unfetched() -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "scripts.benchmarking.check_analysis_grounding._http_get",
                side_effect=urllib.error.URLError("boom"),
            ),
        ):
            body, fetched = load_log(1, "http://o", Path(tmp), dry=False)
        assert (body, fetched) == ("", False)


class TestBotInterstitial(unittest.TestCase):
    """An HTML answer is not an artifact and must not be cached as one."""

    @staticmethod
    def test_html_page_is_treated_as_unfetched() -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "scripts.benchmarking.check_analysis_grounding._http_get",
                side_effect=OSError("got an HTML page"),
            ),
        ):
            body, fetched = load_log(1, "http://o", Path(tmp), dry=False)
        assert (body, fetched) == ("", False)
        assert not (Path(tmp) / "1-autoinst-log.txt").exists()


class TestReport(unittest.TestCase):
    """The arm report aggregates per comment and renders the comparison table."""

    @staticmethod
    def test_merge_adds_counts_and_caps_samples() -> None:
        first = ArmReport(arm="a", comments=1, grounded=2, ungrounded_samples=["q1", "q2", "q3"])
        second = ArmReport(arm="a", comments=1, grounded=1, ungrounded_samples=["q4"])
        merged = merge(first, second)
        assert merged.comments == 2
        assert merged.grounded == 3
        assert merged.ungrounded_samples == ["q1", "q2", "q3"]

    @staticmethod
    def test_rows_are_grouped_by_arm() -> None:
        jobs = [
            {"job_id": 1, "arm": "candidate", "comment": COMMENT},
            {"job_id": 1, "arm": "control", "comment": COMMENT},
            {"job_id": 2, "arm": "candidate", "comment": "no claims here at all"},
        ]
        resolver = ReferenceResolver("http://progress", "http://bugzilla")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "scripts.benchmarking.check_analysis_grounding.load_log",
                return_value=(LOG, True),
            ),
            patch.object(resolver, "resolves", return_value=True),
        ):
            reports = report_rows(jobs, "http://o", Path(tmp), resolver, dry=False)
        by_arm = {report.arm: report for report in reports}
        assert by_arm["candidate"].comments == 2
        assert by_arm["control"].comments == 1

    @staticmethod
    def test_table_names_every_arm() -> None:
        table = format_markdown([ArmReport(arm="candidate", comments=2, grounded=1, ungrounded=1)])
        assert "candidate" in table
        assert "50.0%" in table


class TestMain(unittest.TestCase):
    """The command-line entry point works on a run file without touching the network in dry mode."""

    @staticmethod
    def test_dry_run_writes_a_report_and_fetches_nothing() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run.json"
            out = Path(tmp) / "grounding.json"
            run.write_text(
                json.dumps({"jobs": [{"job_id": 1, "arm": "candidate", "comment": COMMENT}]}),
                encoding="utf-8",
            )
            with (
                patch("scripts.benchmarking.check_analysis_grounding._http_get") as http,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = main([str(run), "--dry", "--cache", str(Path(tmp) / "cache"), "--output", str(out), "--table"])
            payload = json.loads(out.read_text(encoding="utf-8"))
        assert rc == 0
        http.assert_not_called()
        assert payload["arms"][0]["arm"] == "candidate"
        assert payload["arms"][0]["unverifiable"] > 0

    @staticmethod
    def test_missing_comments_exit_nonzero() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run.json"
            run.write_text(json.dumps({"jobs": [{"job_id": 1, "error": "timeout"}]}), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = main([str(run), "--dry"])
        assert rc == 1
