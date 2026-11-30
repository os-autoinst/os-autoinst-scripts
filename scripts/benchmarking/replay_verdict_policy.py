#!/usr/bin/env python3
# Copyright SUSE LLC
"""Replay a rule-based verdict policy over the analysis text of an audited job sample.

The tool builds no prompt and calls no model: it fetches each sample job's analysis with the
tool's own `analyze_job`, classifies it against a small rule table of text signatures, and
scores the result against the audited labels and, with `--control`, against a model run file.
Every analysis is cached, so a second run costs no API traffic and no model time.
"""

from __future__ import annotations

import argparse
import json
import logging
import pathlib
import re
import sys
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

repo_root = pathlib.Path(__file__).resolve().parent.parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

import httpx  # ruff: ignore[module-import-not-at-top-of-file]

from openqa_llm_investigate.analysis import analyze_job  # ruff: ignore[module-import-not-at-top-of-file]
from openqa_llm_investigate.http import AnalyzerError, OpenQA  # ruff: ignore[module-import-not-at-top-of-file]
from scripts.benchmarking.run_investigate_eval import (  # ruff: ignore[module-import-not-at-top-of-file]
    OPENQA_TEST_URL,
    write_report,
)
from scripts.benchmarking.score_verdicts import (  # ruff: ignore[module-import-not-at-top-of-file]
    Bootstrap,
    ClusterKeys,
    apply_labels,
    compare_paired,
    format_clustered_report,
    load_labels,
    read_jobs,
    score_clustered,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("replay_verdict_policy")

DEFAULT_HOST = "https://openqa.opensuse.org"
DEFAULT_DATASET = repo_root / "tests" / "data" / "eval_dataset_v2.json"
DEFAULT_SAMPLE = repo_root / "tests" / "data" / "eval_sample_v2_tickets.json"
DEFAULT_CACHE = pathlib.Path("~/.cache/o3-config/verdict_policy_replay/analyses_v2.json").expanduser()
USER_AGENT = "o3-llm-replay/1.0"
REQUEST_TIMEOUT_SEC = 300
SPOT_CHECK_COLUMNS = ("Job", "Test", "Ticket", "Failed by", "Ticket summary", "Signature", "Verdict")
ANSWER_LETTERS = dict(zip("abc", ("product", "test", "infra"), strict=True))
DEFAULT_ANSWERS = repo_root / "tests" / "data" / "spot_check_v2_answers.json"
DEFAULT_TICKET_CACHE = pathlib.Path("~/.cache/o3-config/audit_ticket_labels").expanduser()
_ACCEPT_ALL = "yes"
_FAILED_BY_RE = re.compile(r'The module has been failed by: "?([^"\n]+?)"? (?:command|needle check|step)\.')
_MODULE_RE = re.compile(r"^Failed Module: (.+)$", re.MULTILINE)
_HARNESS_RE = re.compile(r"\btest_[a-z0-9_]+(?![\w.])|\bzypper --terse vcmp\b")
KEYS = ClusterKeys(prediction="verdict")
BOOTSTRAP = Bootstrap()
_MODULES_LINE_RE = re.compile(r"^Found \d+ (?:failed/softfailed|failed) module\(s\)$", re.MULTILINE)


@dataclass(frozen=True)
class Signature:
    """One text signature: the class it argues for, a name for the census, and what it matches."""

    name: str
    cls: str
    pattern: re.Pattern[str]


SIGNATURES: tuple[Signature, ...] = (
    Signature(
        "needle-mismatch",
        "test",
        re.compile(r'has been failed by: "[^"]*" needle check\.|no candidate needle with tag\(s\)'),
    ),
    Signature(
        "crash",
        "product",
        re.compile(
            r"Kernel panic|general protection fault|\bBUG: |\bOops\b|\bsegfault\b|^RIP: |^Call Trace"
            r"|Key error: (?:crash kernel oops|firmware crash|boot reached emergency mode)",
            re.MULTILINE,
        ),
    ),
    Signature(
        "worker-or-host",
        "infra",
        re.compile(
            r"quit: worker has been stopped or restarted|No space left on device"
            r"|Key error: (?:cloud capacity or machine type unavailable|repo auth failed)"
        ),
    ),
)
CLASSES = ("product", "test", "infra")


@dataclass(frozen=True)
class PolicyVerdict:
    """The class the signatures agree on (None when they disagree or none fires), and the raw hits."""

    verdict: str | None
    signatures: tuple[str, ...]
    ambiguous: bool


@dataclass
class Census:
    """How often each signature fires, and how many rows are unambiguous, ambiguous or without a signature."""

    total: int
    by_signature: dict[str, int]
    unambiguous: int
    ambiguous: int
    no_signature: int
    errors: int


def module_region(analysis: str) -> str:
    """Return the part of an analysis that reports the job's own failed modules, not its run history.

    The header quotes needles and commands of neighbouring jobs, so a signature matches only in a module report.
    """
    match = _MODULES_LINE_RE.search(analysis)
    return analysis[match.end() :] if match else analysis


def classify(analysis: str) -> PolicyVerdict:
    """Return the class that the signature table gives one analysis, abstaining when it is ambiguous or silent."""
    region = module_region(analysis)
    hits = tuple(signature for signature in SIGNATURES if signature.pattern.search(region))
    classes = {signature.cls for signature in hits}
    return PolicyVerdict(
        verdict=hits[0].cls if len(classes) == 1 else None,
        signatures=tuple(signature.name for signature in hits),
        ambiguous=len(classes) > 1,
    )


def build_rows(
    jobs: Sequence[int], analyses: dict[str, Any], labels: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Score one row per labelled sample job, with its signatures and the policy's verdict."""
    rows: list[dict[str, Any]] = []
    for job_id in jobs:
        label = labels.get(job_id)
        if label is None or not label.get("scored", True):
            continue
        entry = analyses.get(str(job_id)) or {}
        policy = classify(entry.get("analysis") or "")
        rows.append({
            "job_id": job_id,
            "reference": label["reference"],
            "ground_truth": label["label"],
            "verdict": policy.verdict,
            "signatures": list(policy.signatures),
            "ambiguous": policy.ambiguous,
            "error": entry.get("error"),
        })
    return rows


def census(rows: Iterable[dict[str, Any]]) -> Census:
    """Count the signatures and the ambiguity states over the scored rows."""
    rows = list(rows)
    counts: Counter[str] = Counter(name for row in rows for name in row["signatures"])
    return Census(
        total=len(rows),
        by_signature={signature.name: counts.get(signature.name, 0) for signature in SIGNATURES},
        unambiguous=sum(1 for row in rows if row["verdict"] is not None),
        ambiguous=sum(1 for row in rows if row["ambiguous"]),
        no_signature=sum(1 for row in rows if not row["signatures"]),
        errors=sum(1 for row in rows if row["error"]),
    )


def confusion(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Return the ground truth by predicted class matrix; an abstention lands in `unanswered`."""
    matrix = {truth: dict.fromkeys((*CLASSES, "unanswered"), 0) for truth in CLASSES}
    for row in rows:
        if row["ground_truth"] in matrix:
            matrix[row["ground_truth"]][row["verdict"] if row["verdict"] in CLASSES else "unanswered"] += 1
    return matrix


def format_matrix(matrix: dict[str, dict[str, int]]) -> str:
    """Format a truth-by-prediction matrix as a Markdown table."""
    columns = (*CLASSES, "unanswered")
    lines = [
        "| Ground truth \\ Predicted | " + " | ".join(name.capitalize() for name in columns) + " |",
        "|" + "---|" * (len(columns) + 1),
    ]
    lines.extend(
        f"| **{truth.capitalize()}** | " + " | ".join(str(matrix[truth][name]) for name in columns) + " |"
        for truth in CLASSES
    )
    return "\n".join(lines)


def format_census(summary: Census) -> str:
    """Format the per-signature census the decision rests on."""
    lines = [
        "#### Signature census",
        "",
        f"- **Scored rows**: {summary.total} ({summary.errors} without an analysis)",
        f"- **Rows with an unambiguous signature**: {summary.unambiguous}",
        f"- **Rows with contradicting signatures**: {summary.ambiguous}",
        f"- **Rows without a signature**: {summary.no_signature}",
        "",
        "| Signature | Class | Rows |",
        "|---|---|---|",
    ]
    lines.extend(
        f"| `{signature.name}` | {signature.cls} | {summary.by_signature[signature.name]} |" for signature in SIGNATURES
    )
    return "\n".join(lines)


def override_rows(rows: list[dict[str, Any]], control: dict[int, str | None]) -> list[dict[str, Any]]:
    """Return the control arm's verdicts with the rule's class substituted wherever the rule votes."""
    return [{**row, "verdict": row["verdict"] or control.get(int(row["job_id"]))} for row in rows]


def format_replay_report(rows: list[dict[str, Any]], control_rows: list[dict[str, Any]] | None = None) -> str:
    """Format the rule replay: its accuracy with interval, the census and the confusion matrices.

    `control_rows` adds the paired comparison against the model arm and the arm that keeps the model's answer
    wherever the rule abstains, which is the layer a rule commit would install.
    """
    scored = [row for row in rows if row.get("ground_truth") in CLASSES]
    unambiguous = [row for row in scored if row["verdict"] is not None]
    lines = [
        "## Rule replay",
        "",
        format_clustered_report(
            score_clustered(scored, KEYS, BOOTSTRAP),
            title="Rule alone",
            paired=compare_paired(scored, control_rows, KEYS, BOOTSTRAP) if control_rows else None,
        ),
        "",
        format_census(census(scored)),
        "",
        "#### Confusion matrix (all rows)",
        "",
        format_matrix(confusion(scored)),
        "",
        "#### Confusion matrix (unambiguous rows only)",
        "",
        format_matrix(confusion(unambiguous)),
        "",
    ]
    if control_rows:
        overridden = override_rows(scored, {int(row["job_id"]): row.get("verdict") for row in control_rows})
        lines.extend([
            "#### The rule on top of the control arm",
            "",
            format_clustered_report(
                score_clustered(overridden, KEYS, BOOTSTRAP),
                title="Rule overrides the model where it votes",
                paired=compare_paired(overridden, control_rows, KEYS, BOOTSTRAP),
            ),
            "",
        ])
    return "\n".join(lines)


def load_cache(path: pathlib.Path) -> dict[str, Any]:
    """Return the cached analyses, or nothing when the cache does not exist yet."""
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        message = f"{path} does not hold a job-id keyed object"
        raise TypeError(message)
    return payload


def fetch_missing(jobs: Sequence[int], analyses: dict[str, Any], cache: pathlib.Path, host: str) -> dict[str, Any]:
    """Fetch and cache the analysis of every job that has none, one job at a time."""
    missing = [job_id for job_id in jobs if str(job_id) not in analyses]
    if not missing:
        return analyses
    logger.info("Fetching %d of %d sample analysis(es) from %s", len(missing), len(jobs), host)
    cache.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=REQUEST_TIMEOUT_SEC, headers={"User-Agent": USER_AGENT}) as client:
        oqa = OpenQA(client, host)
        for index, job_id in enumerate(missing, start=1):
            logger.info("[%d/%d] Analyzing job %d", index, len(missing), job_id)
            try:
                analyses[str(job_id)] = {"analysis": analyze_job(oqa, str(job_id))}
            except AnalyzerError as err:
                logger.warning("Job %d: no analysis: %s", job_id, err)
                analyses[str(job_id)] = {"analysis": "", "error": str(err)}
            write_report(cache, analyses)
    return analyses


def disputed_rows(rows: Sequence[dict[str, Any]], control: dict[int, str | None], limit: int) -> list[dict[str, Any]]:
    """Return the rows a model called a product bug but the audit labelled a test issue, lowest job id first."""
    disputed = [row for row in rows if row["ground_truth"] == "test" and control.get(int(row["job_id"])) == "product"]
    return sorted(disputed, key=lambda row: int(row["job_id"]))[:limit]


@dataclass(frozen=True)
class Question:
    """One row of the spot check as the human sees it: the evidence, the shape and the pre-filled class."""

    number: int
    job_id: int
    test_name: str
    ticket: str
    ticket_summary: str
    module: str
    failed_by: str
    signature: str
    recommendation: str
    shape: str


def recommendation(analysis: str) -> tuple[str, str]:
    """Return the class and the shape name of one failure, read from the failure alone.

    A needle mismatch is a screen expectation, a crash is the product stopping, an analysis without a failing
    step is too opaque to classify and a test-harness assertion names test code; every other failure is a step
    or command that exercised the product. `unclear` rows are reported under `test` because a failure nobody
    can classify is a test issue before it is anything else.
    """
    policy = classify(analysis)
    if policy.signatures:
        first = next(signature for signature in SIGNATURES if signature.name == policy.signatures[0])
        return first.cls, first.name
    region = module_region(analysis)
    if not _FAILED_BY_RE.search(region):
        return "test", "no-failing-step"
    if _HARNESS_RE.search(region):
        return "test", "harness-assertion"
    return "product", "product-under-test"


def ticket_summaries(references: Iterable[str], cache: pathlib.Path) -> dict[str, str]:
    """Return the ticket summary of each reference from the audit tool's cache, "" where it has none."""
    summaries: dict[str, str] = {}
    for reference in references:
        path = cache / f"{reference.replace('#', '_')}.json"
        try:
            summaries[reference] = json.loads(path.read_text(encoding="utf-8")).get("summary", "")
        except (OSError, ValueError):
            summaries[reference] = ""
    return summaries


def questions_for(
    rows: Sequence[dict[str, Any]],
    analyses: dict[str, Any],
    test_names: dict[int, str],
    summaries: dict[str, str],
) -> list[Question]:
    """Return the disputed rows as numbered questions, lowest job id first, each with its pre-filled class."""
    questions: list[Question] = []
    for number, row in enumerate(rows, start=1):
        region = module_region(analyses.get(str(row["job_id"]), {}).get("analysis") or "")
        module = _MODULE_RE.search(region)
        failed_by = _FAILED_BY_RE.search(region)
        verdict, shape = recommendation(analyses.get(str(row["job_id"]), {}).get("analysis") or "")
        questions.append(
            Question(
                number=number,
                job_id=int(row["job_id"]),
                test_name=test_names.get(int(row["job_id"]), ""),
                ticket=row["reference"],
                ticket_summary=summaries.get(row["reference"], ""),
                module=module.group(1) if module else "no failed module reported",
                failed_by=failed_by.group(1) if failed_by else "no failing step shown",
                signature=", ".join(row["signatures"]) or "none",
                recommendation=verdict,
                shape=shape,
            )
        )
    return questions


def _letter(verdict: str) -> str:
    return next(letter for letter, name in ANSWER_LETTERS.items() if name == verdict)


def format_questions(questions: Sequence[Question]) -> str:
    """Format the questions one per block: module, failing step and ticket summary, with the class pre-filled."""
    lines = [
        "Answer `yes` to accept every recommendation marked `*`, or name only the rows that differ, e.g.",
        "`1b 3c`; `a` is product, `b` test, `c` infra. `unclear` is recorded for a row whose analysis shows no",
        "failing step and that you leave at `test`.",
        "",
    ]
    lines.extend(
        f"- [{question.number}] [job {question.job_id}]({OPENQA_TEST_URL.format(job_id=question.job_id)}) "
        f"`{question.test_name}` — `{question.module}` failed on `{question.failed_by}`; "
        f'{question.ticket} "{question.ticket_summary}" — answer `{_letter(question.recommendation)}*` '
        f"({question.recommendation}, shape `{question.shape}`)"
        for question in questions
    )
    return "\n".join(lines) + "\n"


def parse_answers(token: str, questions: Sequence[Question]) -> list[dict[str, Any]]:
    """Read `yes` or `<number><letter>` pairs into one answer per question, rejecting anything else."""
    answers = {
        question.number: {
            "job_id": question.job_id,
            "recommended": question.recommendation,
            "shape": question.shape,
            "verdict": question.recommendation,
        }
        for question in questions
    }
    if token.strip().lower() != _ACCEPT_ALL:
        for item in token.split():
            match = re.fullmatch(r"(\d{1,2})([abc])", item.lower())
            if not match or int(match.group(1)) not in answers:
                message = f"{item!r} is not <number><a|b|c> within 1..{len(questions)}"
                raise ValueError(message)
            answers[int(match.group(1))]["verdict"] = ANSWER_LETTERS[match.group(2)]
    return [
        {**answer, "unclear": answer["verdict"] == "test" and answer["shape"] == "no-failing-step"}
        for answer in answers.values()
    ]


def load_answers(path: pathlib.Path) -> dict[int, dict[str, Any]]:
    """Return the recorded answers by job id, or nothing when the file does not exist."""
    if not path.exists():
        return {}
    return {int(answer["job_id"]): answer for answer in json.loads(path.read_text(encoding="utf-8"))}


def format_spot_check(questions: Sequence[Question], answers: dict[int, dict[str, Any]]) -> str:
    """Format the disputed rows with the evidence each answer rests on and the recorded verdict."""
    header = "| " + " | ".join(SPOT_CHECK_COLUMNS) + " |"
    lines = [
        "# Spot check of the disputed class (v2)",
        "",
        "Rows where the model answered `Product bug` and the audited label says `Test issue`, lowest job id",
        "first, with the evidence the verdict rests on. `Verdict` is filled by okurz (see",
        "`--interview`), not derived from the label or from the model.",
        "",
        header,
        "|" + "---|" * len(SPOT_CHECK_COLUMNS),
    ]
    lines.extend(
        f"| [{question.job_id}]({OPENQA_TEST_URL.format(job_id=question.job_id)}) "
        f"| {_cell(question.test_name)} | {question.ticket} | {_cell(question.failed_by)} "
        f"| {_cell(question.ticket_summary)} | {question.signature} "
        f"| {answers[question.job_id]['verdict'] if question.job_id in answers else ''} |"
        for question in questions
    )
    return "\n".join(lines) + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


@dataclass
class Inputs:
    """What the sample, the labels and the analysis cache give the run."""

    rows: list[dict[str, Any]]
    labels: dict[int, dict[str, Any]]
    test_names: dict[int, str]
    analyses: dict[str, Any]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Replay a rule-based verdict policy over an audited job sample.")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="Audited dataset holding the labels")
    parser.add_argument("--sample", default=str(DEFAULT_SAMPLE), help="Sample file listing the job ids")
    parser.add_argument("--control", help="Run file of the model arm for the paired comparison")
    parser.add_argument("--host", default=DEFAULT_HOST, help="openQA host to fetch the analyses from")
    parser.add_argument("--cache", default=str(DEFAULT_CACHE), help="Path of the analysis cache")
    parser.add_argument("--offline", action="store_true", help="Score the cache only and fail on a missing analysis")
    parser.add_argument("--markdown", help="Write the report to this file instead of only printing it")
    parser.add_argument("--spot-check", help="Write the disputed-class spot check to this file")
    parser.add_argument("--spot-check-size", type=int, default=20, help="Rows in the spot check")
    parser.add_argument("--interview", action="store_true", help="Print the spot check questions and stop")
    parser.add_argument("--answer", help='Record the answers: "yes", or the rows that differ, e.g. "1b 3c"')
    parser.add_argument("--answers", default=str(DEFAULT_ANSWERS), help="Path of the recorded answers")
    parser.add_argument("--ticket-cache", default=str(DEFAULT_TICKET_CACHE), help="Cache of the audited tickets")
    return parser


def _inputs(args: argparse.Namespace) -> Inputs | None:
    """Return the scored rows, the test names and the cached analyses; None when an offline run lacks one."""
    labels = load_labels(pathlib.Path(args.dataset))
    sample = read_jobs(pathlib.Path(args.sample))
    job_ids = [int(entry["job_id"]) for entry in sample]
    analyses = load_cache(pathlib.Path(args.cache).expanduser())
    missing = [job_id for job_id in job_ids if str(job_id) not in analyses]
    if args.offline and missing:
        logger.error(
            "%d job(s) have no cached analysis, e.g. %d: run without --offline first", len(missing), missing[0]
        )
        return None
    if not args.offline:
        fetch_missing(job_ids, analyses, pathlib.Path(args.cache).expanduser(), args.host)
    return Inputs(
        rows=build_rows(job_ids, analyses, labels),
        labels=labels,
        test_names={int(entry["job_id"]): entry.get("test_name", "") for entry in sample},
        analyses=analyses,
    )


def _spot_check(args: argparse.Namespace, questions: Sequence[Question], answers_path: pathlib.Path) -> None:
    """Record the answers and rewrite the spot check from them."""
    if args.answer:
        write_report(answers_path, parse_answers(args.answer, questions))
        logger.info("Wrote %s", answers_path)
    if args.spot_check:
        path = pathlib.Path(args.spot_check)
        path.write_text(format_spot_check(questions, load_answers(answers_path)), encoding="utf-8")
        logger.info("Wrote %s", path)


def _spot_check_flow(args: argparse.Namespace, inputs: Inputs, control_rows: list[dict[str, Any]] | None) -> int | None:
    """Answer the interview questions and write their files; None when the run continues to the report."""
    if not (args.answer or args.spot_check or args.interview):
        return None
    control = {int(row["job_id"]): row.get("verdict") for row in control_rows or []}
    disputed = disputed_rows(inputs.rows, control, args.spot_check_size)
    summaries = ticket_summaries({row["reference"] for row in disputed}, pathlib.Path(args.ticket_cache))
    questions = questions_for(disputed, inputs.analyses, inputs.test_names, summaries)
    answers_path = pathlib.Path(args.answers).expanduser()
    try:
        _spot_check(args, questions, answers_path)
    except ValueError:
        logger.exception("Invalid answer %r", args.answer)
        return 1
    if args.interview:
        print(format_questions(questions))  # ruff: ignore[print]
        return 0
    return None


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    inputs = _inputs(args)
    if inputs is None:
        return 1

    control_rows = apply_labels(read_jobs(pathlib.Path(args.control)), inputs.labels) if args.control else None
    stop = _spot_check_flow(args, inputs, control_rows)
    if stop is not None:
        return stop

    report = format_replay_report(inputs.rows, control_rows)
    if args.markdown:
        pathlib.Path(args.markdown).write_text(report + "\n", encoding="utf-8")
    print(report)  # ruff: ignore[print]
    return 0


if __name__ == "__main__":
    sys.exit(main())
