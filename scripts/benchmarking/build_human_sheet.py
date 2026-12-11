#!/usr/bin/env python3
# Copyright SUSE LLC
"""Build the human adjudication sheet for a judged comment comparison.

The blind judge is a model, so its verdicts need a second instrument. This writes a sheet of
pairs a human reads: a stratified sample over the labelled classes and the job's log size, plus
every pair the judge could not separate (ambiguous) or scored as a near tie. Each entry carries
both comments verbatim and an empty winner column; nothing here decides anything.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SHEET_LIMITS = {"low": 4, "high": 4}
LABELS = ("product", "test")
ARMS = ("candidate", "control")
NEAR_TIE = 2
LOG_DIR = Path("~/.cache/o3-config/analysis_grounding").expanduser()


def load_run(path: str) -> tuple[dict[int, dict[str, str]], dict[str, Any]]:
    """Return each job's two comments and the run metadata."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    comments: dict[int, dict[str, str]] = {}
    for row in payload["jobs"]:
        if row.get("comment"):
            comments.setdefault(int(row["job_id"]), {})[str(row["arm"])] = str(row["comment"])
    return {job: pair for job, pair in comments.items() if set(pair) == set(ARMS)}, payload.get("metadata", {})


def load_entries(path: str) -> dict[int, dict[str, Any]]:
    """Return the dataset entries by job id."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = payload.get("entries", payload) if isinstance(payload, dict) else payload
    return {int(entry["job_id"]): entry for entry in entries}


def log_size(job_id: int, log_dir: Path) -> int | None:
    """Return the cached log size of one job, or None when its log was never fetched."""
    target = log_dir / f"{job_id}-autoinst-log.txt"
    return target.stat().st_size if target.exists() else None


def stratified_sample(entries: dict[int, dict[str, Any]], sizes: dict[int, int | None]) -> list[int]:
    """Return four small-log and four large-log jobs per labelled class."""
    chosen: list[int] = []
    for label in LABELS:
        labelled = sorted(job for job, entry in entries.items() if entry.get("ground_truth") == label)
        ordered = sorted(labelled, key=lambda job: (sizes.get(job) is not None, sizes.get(job) or 0, job))
        low = ordered[: SHEET_LIMITS["low"]]
        high = [job for job in ordered if job not in low][-SHEET_LIMITS["high"] :]
        chosen.extend(low)
        chosen.extend(high)
    return chosen


def undecided(judged: list[dict[str, Any]], limit: int = 0) -> list[int]:
    """Return the jobs the judge left ambiguous or scored as a near tie, lowest job id first."""
    jobs = [
        int(pair["job_id"])
        for pair in sorted(judged, key=lambda pair: int(pair["job_id"]))
        if pair.get("outcome") == "ambiguous" or abs(int(pair.get("score_delta") or 0)) <= NEAR_TIE
    ]
    return jobs[:limit] if limit else jobs


def format_sheet(
    chosen: list[int],
    comments: dict[int, dict[str, str]],
    entries: dict[int, dict[str, Any]],
    sizes: dict[int, int | None],
    judged: dict[int, dict[str, Any]],
) -> str:
    """Return the sheet: a summary table followed by one block per pair."""
    lines = [
        "# Human adjudication sheet",
        "",
        (
            "Fill `winner:` with `candidate`, `control` or `tie` in each block. The arm names are "
            "shown; the judge output is not, so the reading is independent of it."
        ),
        "",
        "| # | Job | Ticket | Label | Log KiB | Judge | Judge delta |",
        "|---|---|---|---|---|---|---|",
    ]
    for index, job_id in enumerate(chosen, start=1):
        entry = entries.get(job_id, {})
        judge_row = judged.get(job_id, {})
        size = sizes.get(job_id)
        lines.append(
            f"| {index} | {job_id} | {entry.get('reference', '-')} | {entry.get('ground_truth', '-')} "
            f"| {round(size / 1024) if size else 'n/a'} | {judge_row.get('outcome', '-')} "
            f"| {judge_row.get('score_delta', '-')} |"
        )
    for index, job_id in enumerate(chosen, start=1):
        lines.extend([
            "",
            f"## {index}. Job {job_id} ({entries.get(job_id, {}).get('reference', 'no ticket')})",
            "",
            "winner: ",
            "",
            "### candidate",
            "",
            "````",
            comments[job_id]["candidate"],
            "````",
            "",
            "### control",
            "",
            "````",
            comments[job_id]["control"],
            "````",
        ])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="Paired run file with both comments per job")
    parser.add_argument("--dataset", required=True, help="Dataset with labels and ticket references")
    parser.add_argument("--judged", required=True, help="Judge output from compare_analyses.py")
    parser.add_argument("--output", required=True)
    parser.add_argument("--log-dir", default=str(LOG_DIR), help="Where check_analysis_grounding cached logs")
    parser.add_argument(
        "--max-undecided",
        type=int,
        default=12,
        help="Cap the ambiguous/near-tie pairs so the sheet stays readable (0 = all)",
    )
    args = parser.parse_args(argv)

    comments, _metadata = load_run(args.run)
    entries = load_entries(args.dataset)
    judge_payload = json.loads(Path(args.judged).read_text(encoding="utf-8"))
    judged = {int(pair["job_id"]): pair for pair in judge_payload.get("pairs", [])}
    sizes = {job: log_size(job, Path(args.log_dir)) for job in comments}
    chosen = stratified_sample({job: entries[job] for job in comments if job in entries}, sizes)
    extra = undecided(list(judged.values()), args.max_undecided)
    chosen += [job for job in extra if job in comments and job not in chosen]
    Path(args.output).write_text(format_sheet(chosen, comments, entries, sizes, judged), encoding="utf-8")
    print(f"wrote {args.output} with {len(chosen)} pair(s)")  # ruff: ignore[print]
    return 0


if __name__ == "__main__":
    sys.exit(main())
