#!/usr/bin/env python3
# Copyright SUSE LLC
"""Drive two investigation endpoints over the same jobs, alternating the arm order.

A run of `run_investigate_eval` measures one endpoint. Comparing two comments per job needs
both endpoints answered in the same window on the same host, so this driver alternates the
arm order per job from a recorded seed: drift on a shared host then hits both arms inside a
job instead of between days. Rows carry the arm name and their own start/finish times; the
serving host's load is sampled separately.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

repo_root = Path(__file__).resolve().parent.parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from scripts.benchmarking.run_investigate_eval import (  # ruff: ignore[module-import-not-at-top-of-file]
    DEFAULT_RETRIES,
    DEFAULT_SCRIPT_PATH,
    InvestigateSettings,
    JobResult,
    investigate_job,
    load_dataset,
    write_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("run_paired_eval")

DEFAULT_JOB_TIMEOUT_SEC = 900
DEFAULT_LLM_TIMEOUT_SEC = 600
DEFAULT_SEED = 20261210
FINDINGS_HEADER = "**LLM Investigation summary:**"


def script_digest(script_path: str) -> str:
    """Return a short content digest of the tool, so a non-git copy is still identifiable."""
    try:
        return hashlib.sha256(Path(script_path).read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def row_key(row: dict[str, Any]) -> tuple[int, str]:
    """Return the identity of a recorded row: one arm's answer for one job."""
    return int(row["job_id"]), str(row["arm"])


def load_rows(path: str | Path) -> dict[tuple[int, str], dict[str, Any]]:
    """Return the rows of an earlier run, keyed by job and arm, so a restart resumes."""
    target = Path(path)
    if not target.exists():
        return {}
    payload = json.loads(target.read_text(encoding="utf-8"))
    return {row_key(row): row for row in payload.get("jobs", [])}


def arm_order(seed: int, job_id: int) -> list[str]:
    """Return the arm order for one job: deterministic per job, balanced by the seed."""
    digest = hashlib.sha256(f"{seed}:{job_id}".encode()).digest()
    return ["control", "candidate"] if digest[0] % 2 else ["candidate", "control"]


@dataclass(frozen=True)
class PairRun:
    """Everything one paired run needs besides the jobs: endpoints, order seed, output and metadata."""

    settings: dict[str, InvestigateSettings]
    seed: int
    output: str
    metadata: dict[str, Any]


def run_pairs(
    entries: list[dict[str, Any]],
    config: PairRun,
    recorded: dict[tuple[int, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Investigate every job on both arms, persisting after each answer."""
    rows = dict(recorded)
    for index, entry in enumerate(entries, start=1):
        job_id = int(entry["job_id"])
        order = arm_order(config.seed, job_id)
        for arm in order:
            if (job_id, arm) in rows:
                continue
            logger.info("[%d/%d] job %d arm %s", index, len(entries), job_id, arm)
            started = time.time()
            verdict, summary, comment, duration, error = investigate_job(job_id, config.settings[arm])
            row = asdict(
                JobResult(
                    job_id=job_id,
                    test_name=entry.get("test_name", ""),
                    ground_truth=entry["ground_truth"],
                    baseline_verdict=entry.get("baseline_verdict", entry.get("llm_verdict")),
                    verdict=verdict,
                    is_match=verdict == entry["ground_truth"],
                    baseline_match=entry.get("baseline_verdict", entry.get("llm_verdict")) == entry["ground_truth"],
                    duration_sec=duration,
                    summary=summary,
                    error=error,
                    comment=comment,
                )
            )
            row |= {
                "arm": arm,
                "arm_order": order,
                "started_at": round(started, 3),
                "finished_at": round(time.time(), 3),
            }
            rows[job_id, arm] = row
            write_report(config.output, build_payload(rows, config.metadata))
    return sorted(rows.values(), key=row_key)


def summarise(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Return per-arm answered, error, median and p90 latency."""
    summary: dict[str, Any] = {}
    for arm in ("candidate", "control"):
        arm_rows = [row for row in rows if row["arm"] == arm]
        answered = [row for row in arm_rows if row.get("error") is None]
        durations = sorted(float(row["duration_sec"]) for row in answered)
        summary[arm] = {
            "jobs": len(arm_rows),
            "answered": len(answered),
            "errors": len(arm_rows) - len(answered),
            "median_latency_sec": statistics.median(durations) if durations else None,
            "p90_latency_sec": durations[int(len(durations) * 0.9)] if durations else None,
        }
    return summary


def build_payload(rows: dict[tuple[int, str], dict[str, Any]], metadata: dict[str, Any]) -> dict[str, Any]:
    """Return the run report for every recorded row, ordered by job then arm."""
    ordered = sorted(rows.values(), key=row_key)
    return {"metadata": metadata, "summary": summarise(ordered), "jobs": ordered}


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        message = "must be a positive integer"
        raise argparse.ArgumentTypeError(message)
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--candidate-url", required=True, help="Chat completions endpoint of the candidate")
    parser.add_argument("--candidate-model", required=True)
    parser.add_argument("--control-url", required=True, help="Chat completions endpoint of the control")
    parser.add_argument("--control-model", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--script-path", default=DEFAULT_SCRIPT_PATH)
    parser.add_argument("--job-timeout", type=positive_int, default=DEFAULT_JOB_TIMEOUT_SEC)
    parser.add_argument("--llm-timeout", type=positive_int, default=DEFAULT_LLM_TIMEOUT_SEC)
    parser.add_argument("--retries", type=positive_int, default=DEFAULT_RETRIES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Fixes the per-job arm order")
    parser.add_argument("--start-index", type=int, default=0)
    parser.add_argument("--limit", type=positive_int, default=None)
    args = parser.parse_args(argv)

    try:
        entries = load_dataset(args.dataset)[args.start_index :][: args.limit]
    except (OSError, TypeError, ValueError):
        logger.exception("Invalid dataset %s", args.dataset)
        return 1
    settings = {
        "candidate": InvestigateSettings(
            args.script_path,
            args.candidate_url,
            args.candidate_model,
            job_timeout_sec=args.job_timeout,
            llm_timeout_sec=args.llm_timeout,
            retries=args.retries,
        ),
        "control": InvestigateSettings(
            args.script_path,
            args.control_url,
            args.control_model,
            job_timeout_sec=args.job_timeout,
            llm_timeout_sec=args.llm_timeout,
            retries=args.retries,
        ),
    }
    metadata = {
        "dataset": args.dataset,
        "seed": args.seed,
        "arms": {
            "candidate": {"url": args.candidate_url, "model": args.candidate_model},
            "control": {"url": args.control_url, "model": args.control_model},
        },
        "script_path": args.script_path,
        "script_digest": script_digest(args.script_path),
        "llm_timeout": args.llm_timeout,
        "retries": args.retries,
        "job_timeout": args.job_timeout,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    config = PairRun(settings=settings, seed=args.seed, output=args.output, metadata=metadata)
    rows = run_pairs(entries, config, load_rows(args.output))
    logger.info("saved %d row(s) to %s", len(rows), args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
