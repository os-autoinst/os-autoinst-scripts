#!/usr/bin/env python3
# Copyright SUSE LLC
"""Compare two investigation comments per job, blinded, with both presentation orders.

The verdict class is not what a reviewer reads, so this compares the whole comment: a judge
that is neither arm scores both texts on five axes and names a winner, once with each arm in
position A. A pair only counts when both orders agree, which removes the position bias that
makes a single-order preference unreliable; disagreeing pairs are reported as ambiguous.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import statistics
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("compare_analyses")

DEFAULT_SEED = 20261210
ARMS = ("candidate", "control")
AXES = ("evidence", "diagnosis", "actionability", "no_invention", "completeness")
RUBRIC = """You compare two openQA failure-investigation comments about the same test job.
Comment A and comment B were produced by two different language models from the same job data.

Judge only the content, not the style: length, headings, bullet characters, bold text and
confidence of phrasing are not quality. Score each comment 1-5 on:
- evidence: are the quoted log lines, module names and job facts present in the job?
- diagnosis: does the named failure mode follow from the evidence?
- actionability: does the recommended next step follow from the diagnosis?
- no_invention: does the comment avoid claims, tickets or log lines nothing supports?
- completeness: does it say what failed, why, and what to do?

Answer with JSON only, no prose and no code fence:
{"scores": {"A": {"evidence": 1, "diagnosis": 1, "actionability": 1, "no_invention": 1, "completeness": 1},
 "B": {"evidence": 1, "diagnosis": 1, "actionability": 1, "no_invention": 1, "completeness": 1}},
 "winner": "A" | "B" | "tie", "reason": "one sentence"}

COMMENT A:
{a}

COMMENT B:
{b}
"""


def _http_post(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int) -> str:
    """POST JSON and return the response body."""
    body = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=body, headers=headers)  # ruff: ignore[suspicious-url-open-usage]
    with urllib.request.urlopen(request, timeout=timeout) as response:  # ruff: ignore[suspicious-url-open-usage]
        return response.read().decode("utf-8", errors="replace")


@dataclass
class Judge:
    """The OpenAI-compatible endpoint that scores the pairs."""

    url: str
    model: str
    api_key: str
    timeout: int = 120

    def ask(self, prompt: str) -> dict[str, Any]:
        """Return the parsed judge answer, retrying once on an unparseable reply."""
        for _attempt in range(2):
            body = _http_post(
                self.url,
                {"model": self.model, "messages": [{"role": "user", "content": prompt}], "temperature": 0},
                {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
                self.timeout,
            )
            parsed = parse_judge_reply(body)
            if parsed is not None:
                return parsed
        message = "judge answered no usable JSON twice"
        raise ValueError(message)


def parse_judge_reply(body: str) -> dict[str, Any] | None:
    """Return the judge's JSON answer from an OpenAI chat reply, or None when unusable."""
    try:
        content = json.loads(body)["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    try:
        answer = json.loads(content)
    except ValueError:
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            answer = json.loads(content[start : end + 1])
        except ValueError:
            return None
    return answer if isinstance(answer, dict) and answer.get("winner") in {"A", "B", "tie", "a", "b"} else None


def pair_order(seed: int, job_id: int) -> list[str]:
    """Return which arm sits in position A first, deterministic per job and seed."""
    digest = hashlib.sha256(f"compare:{seed}:{job_id}".encode()).digest()
    return ["control", "candidate"] if digest[0] % 2 else ["candidate", "control"]


def judge_pair(judge: Judge, candidate: str, control: str, job_id: int, seed: int) -> dict[str, Any]:
    """Judge one pair in both orders; return the decided winner and each arm's rubric total."""
    texts = {"candidate": candidate, "control": control}
    order = pair_order(seed, job_id)
    verdicts: dict[str, str] = {}
    totals = dict.fromkeys(ARMS, 0)
    for name, arms in (("forward", order), ("swapped", list(reversed(order)))):
        answer = judge.ask(RUBRIC.replace("{a}", texts[arms[0]]).replace("{b}", texts[arms[1]]))
        position = str(answer["winner"]).upper()
        verdicts[name] = {"A": arms[0], "B": arms[1]}.get(position, "tie")
        for slot, arm in (("A", arms[0]), ("B", arms[1])):
            scores = (answer.get("scores") or {}).get(slot) or {}
            totals[arm] += sum(int(scores.get(axis, 0)) for axis in AXES)
    agreed = verdicts["forward"] == verdicts["swapped"]
    return {
        "job_id": job_id,
        "outcome": verdicts["forward"] if agreed else "ambiguous",
        "forward": verdicts["forward"],
        "swapped": verdicts["swapped"],
        "position": order[0],
        "scores": totals,
        "score_delta": totals["candidate"] - totals["control"],
    }


def load_pairs(path: str) -> list[dict[str, Any]]:
    """Return one record per job that has a non-empty comment from both arms."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    by_job: dict[int, dict[str, Any]] = {}
    for row in payload["jobs"]:
        if not row.get("comment"):
            continue
        by_job.setdefault(int(row["job_id"]), {})[str(row["arm"])] = row
    return [
        {"job_id": job_id, "candidate": pair["candidate"]["comment"], "control": pair["control"]["comment"]}
        for job_id, pair in sorted(by_job.items())
        if set(pair) == set(ARMS)
    ]


def load_references(dataset: str) -> dict[int, str]:
    """Return the ticket key of every job id, so the bootstrap resamples tickets."""
    payload = json.loads(Path(dataset).read_text(encoding="utf-8"))
    entries = payload.get("entries", payload) if isinstance(payload, dict) else payload
    return {int(entry["job_id"]): str(entry.get("reference", entry["job_id"])) for entry in entries}


def win_rate(outcomes: list[str]) -> float | None:
    """Return candidate wins over decided pairs, or None when nothing was decided."""
    decided = [outcome for outcome in outcomes if outcome in ARMS]
    return round(decided.count("candidate") / len(decided), 4) if decided else None


def bootstrap_ci(
    outcomes: Iterable[tuple[str, str]],
    seed: int = DEFAULT_SEED,
    resamples: int = 2000,
) -> tuple[float, float] | None:
    """Return the percentile interval of the win rate, resampling whole tickets."""
    pairs = list(outcomes)
    if not pairs:
        return None
    by_reference: dict[str, list[str]] = {}
    for reference, outcome in pairs:
        by_reference.setdefault(reference, []).append(outcome)
    references = sorted(by_reference)
    generator = random.Random(seed)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    rates: list[float] = []
    for _ in range(resamples):
        drawn = [generator.choice(references) for _ in references]
        sampled = [outcome for reference in drawn for outcome in by_reference[reference]]
        rate = win_rate(sampled)
        if rate is not None:
            rates.append(rate)
    if not rates:
        return None
    rates.sort()
    return round(rates[int(len(rates) * 0.025)], 4), round(rates[int(len(rates) * 0.975)], 4)


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Return the agreement of judge and human over the labels both assigned."""
    usable = [(judge, human) for judge, human in pairs if judge in ARMS and human in ARMS]
    if not usable:
        return None
    observed = sum(judge == human for judge, human in usable) / len(usable)
    judge_rate = sum(judge == "candidate" for judge, _human in usable) / len(usable)
    human_rate = sum(human == "candidate" for _judge, human in usable) / len(usable)
    expected = judge_rate * human_rate + (1 - judge_rate) * (1 - human_rate)
    return round((observed - expected) / (1 - expected), 4) if expected < 1 else None


def summarise(pairs: list[dict[str, Any]], references: dict[int, str], human: dict[int, str] | None) -> dict[str, Any]:
    """Return the outcome counts, the win rate with its interval and the human agreement."""
    outcomes = [str(pair["outcome"]) for pair in pairs]
    keyed = [(references.get(int(pair["job_id"]), str(pair["job_id"])), str(pair["outcome"])) for pair in pairs]
    agreement = (
        cohen_kappa([
            (str(pair["outcome"]), human[int(pair["job_id"])]) for pair in pairs if int(pair["job_id"]) in human
        ])
        if human
        else None
    )
    interval = bootstrap_ci(keyed)
    deltas = [int(pair.get("score_delta") or 0) for pair in pairs]
    return {
        "pairs": len(pairs),
        "decided": sum(outcome in ARMS for outcome in outcomes),
        "ambiguous": outcomes.count("ambiguous"),
        "ties": outcomes.count("tie"),
        "candidate_wins": outcomes.count("candidate"),
        "control_wins": outcomes.count("control"),
        "win_rate": win_rate(outcomes),
        "win_rate_ci": interval,
        "kappa": agreement,
        "score_delta_median": statistics.median(deltas) if deltas else None,
        "score_delta_positive": sum(delta > 0 for delta in deltas),
        "score_delta_negative": sum(delta < 0 for delta in deltas),
        "by_reference": {
            reference: win_rate([outcome for key, outcome in keyed if key == reference])
            for reference in sorted({key for key, _outcome in keyed})
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="Paired run file with one comment per job and arm")
    parser.add_argument("--dataset", required=True, help="Dataset that names each job's ticket key")
    parser.add_argument("--judge-url", help="OpenAI-compatible chat completions endpoint of the judge")
    parser.add_argument("--judge-model", help="Judge model name")
    parser.add_argument("--judge-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--human", help="JSON mapping job_id to the human winner")
    parser.add_argument("--output", help="Write the JSON report here")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry", action="store_true", help="List the pairs and stop before judging")
    args = parser.parse_args(argv)

    pairs = load_pairs(args.run)
    if args.limit:
        pairs = pairs[: args.limit]
    if not pairs:
        logger.error("no job has comments from both arms in %s", args.run)
        return 1
    if args.dry:
        logger.info("dry: %d pair(s) ready; first job %d", len(pairs), pairs[0]["job_id"])
        return 0
    if not (args.judge_url and args.judge_model):
        logger.error("judging needs --judge-url and --judge-model")
        return 1
    judge = Judge(args.judge_url, args.judge_model, os.environ.get(args.judge_key_env, ""))
    results = []
    for pair in pairs:
        job_id = int(pair["job_id"])
        try:
            results.append(judge_pair(judge, pair["candidate"], pair["control"], job_id, args.seed))
        except (ValueError, urllib.error.URLError, OSError):
            logger.exception("job %d", job_id)
            results.append({"job_id": job_id, "outcome": "error", "forward": None, "swapped": None, "position": None})
    human = json.loads(Path(args.human).read_text(encoding="utf-8")) if args.human else None
    human_labels = {int(job_id): str(winner) for job_id, winner in human.items()} if human else None
    summary = summarise(results, load_references(args.dataset), human_labels)
    payload = {
        "metadata": {"run": args.run, "judge_model": args.judge_model, "seed": args.seed},
        "summary": summary,
        "pairs": results,
    }
    if args.output:
        Path(args.output).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    logger.info(
        "win rate %s over %d decided pair(s), ambiguous %d, kappa %s",
        summary["win_rate"],
        summary["decided"],
        summary["ambiguous"],
        summary["kappa"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
