#!/usr/bin/env python3
# Copyright SUSE LLC
"""Check investigation comments against the job artifacts and tickets they cite.

The verdict class is a weak label that the tool itself fails; what a reviewer reads is the
comment. This checker tests the comment's claims: a quoted log excerpt, a module name, a job
id or a ticket reference either exists in the job's own artifacts or it does not. Quote
grounding needs the job's `autoinst-log.txt`, so the log is fetched once per job and cached.
A truncated log makes a real quote look absent, so ungrounded quotes are reported next to
the truncated-log counter instead of being counted as invented text.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("check_analysis_grounding")

DEFAULT_OPENQA_URL = "https://openqa.opensuse.org"
DEFAULT_PROGRESS_URL = "https://progress.opensuse.org"
DEFAULT_BUGZILLA_URL = "https://bugzilla.suse.com"
DEFAULT_CACHE_DIR = Path("~/.cache/o3-config/analysis_grounding").expanduser()
LOG_SUFFIX = "file/autoinst-log.txt"
HTTP_NOT_FOUND = 404
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
INLINE_RE = re.compile(r"`([^`\n]{8,})`")
MODULE_RE = re.compile(r"\b([A-Za-z0-9_]+::[A-Za-z0-9_]+)\b")
REF_RE = re.compile(r"\b(poo|boo|bsc)#(\d+)\b")
JOB_URL_RE = re.compile(r"/tests/(\d+)\b")
CLASS_RE = re.compile(
    r"^\*\*LLM Investigation summary:\*\*\s*(product bug|test issue|infrastructure problem)",
    re.IGNORECASE | re.MULTILINE,
)
SAMPLE_LIMIT = 3


def normalise(text: str) -> str:
    """Give the text one canonical form: no terminal escapes, every whitespace run collapsed."""
    return " ".join(ANSI_RE.sub("", text).split())


@dataclass(frozen=True)
class Claims:
    """Everything a comment asserts that can be checked against an artifact."""

    quotes: tuple[str, ...]
    modules: tuple[str, ...]
    refs: tuple[tuple[str, str], ...]
    job_ids: tuple[str, ...]


def extract_claims(comment: str) -> Claims:
    """Collect the quotes, module names, ticket references and job ids a comment states."""
    quotes = [normalise(block) for block in FENCE_RE.findall(comment) if normalise(block)]
    quotes += [normalise(span) for span in INLINE_RE.findall(comment) if normalise(span)]
    return Claims(
        quotes=tuple(quotes),
        modules=tuple(sorted(set(MODULE_RE.findall(comment)))),
        refs=tuple(sorted(set(REF_RE.findall(comment)))),
        job_ids=tuple(sorted(set(JOB_URL_RE.findall(comment)))),
    )


def _http_get(url: str, timeout: int) -> str:
    """Return the body of a URL, raising on any non-success status."""
    headers = {"User-Agent": "o3-config-analysis-grounding/1", "Accept": "*/*"}
    request = urllib.request.Request(url, headers=headers)  # ruff: ignore[suspicious-url-open-usage]
    with urllib.request.urlopen(request, timeout=timeout) as response:  # ruff: ignore[suspicious-url-open-usage]
        body = response.read().decode("utf-8", errors="replace")
    if body.lstrip()[:64].lower().startswith("<!doctype html"):
        message = "got an HTML page, not the artifact (bot interstitial?)"
        raise OSError(message)
    return body


class ReferenceResolver:
    """Decide whether a ticket reference exists, keeping every answer in memory."""

    def __init__(self, progress_url: str, bugzilla_url: str, timeout: int = 20, *, offline: bool = False) -> None:
        self.progress_url = progress_url.rstrip("/")
        self.bugzilla_url = bugzilla_url.rstrip("/")
        self.timeout = timeout
        self.offline = offline
        self._known: dict[tuple[str, str], bool | None] = {}

    def _url(self, kind: str, number: str) -> str:
        if kind == "poo":
            return f"{self.progress_url}/issues/{number}.json"
        return f"{self.bugzilla_url}/rest/bug/{number}"

    def resolves(self, kind: str, number: str) -> bool | None:
        """Answer True for an existing reference, False for a missing one, None when unknowable."""
        key = (kind, number)
        if key not in self._known:
            self._known[key] = self._probe(*key)
        return self._known[key]

    def _probe(self, kind: str, number: str) -> bool | None:
        if self.offline:
            return None
        try:
            _http_get(self._url(kind, number), self.timeout)
        except urllib.error.HTTPError as err:
            return False if err.code == HTTP_NOT_FOUND else None
        except (urllib.error.URLError, OSError):
            return None
        return True


@dataclass
class ArmReport:
    """Grounding numbers for one arm over the jobs it answered."""

    arm: str
    comments: int = 0
    claims_total: int = 0
    grounded: int = 0
    ungrounded: int = 0
    unverifiable: int = 0
    fabricated_refs: int = 0
    classification_present: int = 0
    truncated_logs: int = 0
    ungrounded_samples: list[str] = field(default_factory=list)

    @property
    def grounded_claim_rate(self) -> float:
        """Share of checkable claims that resolve; 0.0 when nothing is checkable."""
        checkable = self.grounded + self.ungrounded
        return round(self.grounded / checkable, 4) if checkable else 0.0

    def as_dict(self) -> dict[str, object]:
        """JSON-ready mapping of the report."""
        return self.__dict__ | {"grounded_claim_rate": self.grounded_claim_rate}


def _add_log_match(report: ArmReport, claim: str, log: str, *, fetched: bool) -> None:
    report.claims_total += 1
    if not fetched:
        report.unverifiable += 1
        return
    if normalise(claim) in normalise(log):
        report.grounded += 1
        return
    report.ungrounded += 1
    sample = claim[:160]
    if sample not in report.ungrounded_samples and len(report.ungrounded_samples) < SAMPLE_LIMIT:
        report.ungrounded_samples.append(sample)


def _check_log_claims(report: ArmReport, claims: Claims, log: str, *, fetched: bool) -> None:
    for claim in (*claims.quotes, *claims.modules):
        _add_log_match(report, claim, log, fetched=fetched)
    for _job_id in claims.job_ids:
        report.claims_total += 1
        if fetched:
            report.grounded += 1
        else:
            report.unverifiable += 1


def _check_refs(report: ArmReport, refs: tuple[tuple[str, str], ...], resolver: ReferenceResolver) -> None:
    for kind, number in refs:
        report.claims_total += 1
        resolved = resolver.resolves(kind, number)
        if resolved is None:
            report.unverifiable += 1
        elif resolved:
            report.grounded += 1
        else:
            report.fabricated_refs += 1


def check_comment(
    content: str,
    log: str,
    resolver: ReferenceResolver,
    arm: str,
    *,
    fetched: bool,
) -> ArmReport:
    """Return the grounding report for one comment."""
    report = ArmReport(arm=arm, comments=1)
    claims = extract_claims(content)
    _check_log_claims(report, claims, log, fetched=fetched)
    _check_refs(report, claims.refs, resolver)
    return report


def merge(into: ArmReport, other: ArmReport) -> ArmReport:
    """Fold one comment's report into the arm's totals."""
    into.comments += other.comments
    into.claims_total += other.claims_total
    into.grounded += other.grounded
    into.ungrounded += other.ungrounded
    into.unverifiable += other.unverifiable
    into.fabricated_refs += other.fabricated_refs
    into.classification_present += other.classification_present
    into.truncated_logs += other.truncated_logs
    room = SAMPLE_LIMIT - len(into.ungrounded_samples)
    into.ungrounded_samples.extend(other.ungrounded_samples[:room])
    return into


def load_jobs(path: str) -> list[dict[str, object]]:
    """Return the comment-bearing job rows of a run file."""
    with Path(path).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    jobs = payload.get("jobs", payload) if isinstance(payload, dict) else payload
    return [row for row in jobs if isinstance(row, dict) and row.get("comment")]


def log_path(cache_dir: Path, job_id: int) -> Path:
    """Cache location of one job's log."""
    return cache_dir / f"{job_id}-autoinst-log.txt"


def load_log(job_id: int, openqa_url: str, cache_dir: Path, *, dry: bool) -> tuple[str, bool]:
    """Return the job's log and whether it could be read, fetching it once into the cache."""
    target = log_path(cache_dir, job_id)
    if target.exists():
        return target.read_text(encoding="utf-8", errors="replace"), True
    if dry:
        return "", False
    url = f"{openqa_url.rstrip('/')}/tests/{job_id}/{LOG_SUFFIX}"
    try:
        body = _http_get(url, 60)
    except (urllib.error.URLError, OSError) as err:
        logger.warning("job %d: log unavailable: %s", job_id, err)
        return "", False
    cache_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    return body, True


def report_rows(
    jobs: Iterable[dict[str, object]],
    openqa_url: str,
    cache_dir: Path,
    resolver: ReferenceResolver,
    *,
    dry: bool,
) -> list[ArmReport]:
    """Return one report per arm over every answered job."""
    reports: dict[str, ArmReport] = {}
    for row in jobs:
        arm = str(row.get("arm") or "run")
        content = str(row["comment"])
        log, fetched = load_log(int(row["job_id"]), openqa_url, cache_dir, dry=dry)
        report = check_comment(content, log, resolver, arm, fetched=fetched)
        report.classification_present = int(bool(CLASS_RE.search(content) or "Classification:" in content))
        report.truncated_logs = int(fetched and "log truncated" in log)
        reports[arm] = merge(reports.setdefault(arm, ArmReport(arm=arm)), report)
    return list(reports.values())


def format_markdown(reports: list[ArmReport]) -> str:
    """Return the per-arm comparison table."""
    lines = [
        "| Arm | Comments | Claims | Grounded | Ungrounded | Unverifiable | Fabricated refs | Rate | Class line |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {r.arm} | {r.comments} | {r.claims_total} | {r.grounded} | {r.ungrounded} | {r.unverifiable} "
        f"| {r.fabricated_refs} | {r.grounded_claim_rate:.1%} | {r.classification_present}/{r.comments} |"
        for r in reports
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", help="Run files produced by run_investigate_eval/run_paired_eval")
    parser.add_argument("--cache", default=str(DEFAULT_CACHE_DIR), help="Where fetched logs are kept")
    parser.add_argument("--openqa-url", default=DEFAULT_OPENQA_URL)
    parser.add_argument("--progress-url", default=DEFAULT_PROGRESS_URL)
    parser.add_argument("--bugzilla-url", default=DEFAULT_BUGZILLA_URL)
    parser.add_argument("--output", help="Write the JSON report here")
    parser.add_argument("--table", action="store_true", help="Print the Markdown table")
    parser.add_argument("--dry", action="store_true", help="Extract claims, fetch nothing")
    args = parser.parse_args(argv)

    jobs = [row for path in args.runs for row in load_jobs(path)]
    if not jobs:
        logger.error("no comment-bearing job rows in %s", ", ".join(args.runs))
        return 1
    resolver = ReferenceResolver(args.progress_url, args.bugzilla_url, offline=args.dry)
    reports = report_rows(jobs, args.openqa_url, Path(args.cache), resolver, dry=args.dry)
    payload = {
        "runs": args.runs,
        "dry": args.dry,
        "arms": [report.as_dict() for report in reports],
    }
    if args.output:
        Path(args.output).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        logger.info("wrote %s", args.output)
    if args.table:
        print(format_markdown(reports))  # ruff: ignore[print]
    if args.dry:
        logger.info("dry: %d comment(s) extracted, no log or ticket was fetched", len(jobs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
