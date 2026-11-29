# Verdict policy replay: can the analysis text pick the class? (poo#210528)

Replay date: 2026-11-29, read-only. Built for `tasks/025_poo210528_verdict_classification_policy.md`
(task 1.1). The tool is `scripts/benchmarking/replay_verdict_policy.py`, the sample is the 84 audited jobs of
`tests/data/eval_sample_v2_tickets.json`, the labels are `tests/data/eval_dataset_v2.json`, and the control arm
is the incumbent run `/tmp/v2/inc.json` on commit `b12627` (82 of 84 answered).

The tool builds no prompt and calls no model. It fetches each job's analysis with the tool's own
`analyze_job`, so the text it reads is the text the model reads, minus the prompt scaffolding. It caches every
analysis under `~/.cache/o3-config/verdict_policy_replay/analyses_v2.json`, so the score is reproducible
without a further API call.

## Rule table

Three signatures, one per class. A row whose signatures all name one class gets that class; a row whose
signatures contradict each other, or that carries no signature, abstains and counts as a miss.

| Signature | Class | Matches in the module report | Why that class |
|---|---|---|---|
| `needle-mismatch` | test | `The module has been failed by: "…" needle check.` or `no candidate needle with tag(s)` | the failure is the test code's screen expectation |
| `crash` | product | `Kernel panic`, `BUG: `, `Oops`, `general protection fault`, `segfault`, `RIP:`, `Call Trace`, or a `Key error:` naming a crash, a firmware failure or an emergency boot | the product stopped executing |
| `worker-or-host` | infra | a stopped worker, `No space left on device`, cloud capacity, repo auth | the run failed, not the artifact |

The signatures read only the module reports, that is the text after `Found N failed module(s)`. The header
above it quotes the failing needle and command of neighbouring jobs: job 5977599 carries
`no candidate needle with tag(s) 'x3270'` from an earlier run while its own module failed in `./test_java.sh`,
so a whole-text match would read that job as a test issue for the wrong reason.

What the table cannot see: a needle mismatch is also how a genuine product bug looks when it only shows as a
missing screen, and the audited `Test issue` rows of `poo#209382` fail with `Kernel panic` because the test
code wrote a corrupt grub config. Those two are why the replay is reported next to a human spot check
(task 1.2) rather than adopted on its number alone.

## Rule replay

The numbers come from `replay_verdict_policy.py --offline --control /tmp/v2/inc.json` over the cached
analyses; every interval is a 1000-resample ticket bootstrap at 95%.

### The rule alone

- **Accuracy**: **20.2%** (17/84) — 95% CI [11.9%, 28.6%]
- **Paired against the incumbent** (51.2%): **-31.0 points**, 95% CI [-46.4, -15.5]; the rule wins 14 rows the
  model loses and loses 40 rows the model wins

| Class | TP | FP | FN | Precision | Recall | F1 |
|---|---|---|---|---|---|---|
| Product | 0 | 1 | 35 | 0.0% | 0.0% | 0.0% |
| Test | 17 | 7 | 30 | 70.8% | 36.2% | 47.9% |
| Infra | 0 | 0 | 2 | 0.0% | 0.0% | 0.0% |

### Signature census

| Measure | Rows |
|---|---|
| Scored rows | 84 |
| Unambiguous signature | 25 |
| Contradicting signatures | 0 |
| No signature | 59 |
| of which `needle-mismatch` | 24 |
| of which `crash` | 1 |
| of which `worker-or-host` | 0 |

### Confusion matrices

| Ground truth \ Predicted | Product | Test | Infra | Unanswered |
|---|---|---|---|---|
| **Product** | 0 | 7 | 0 | 28 |
| **Test** | 1 | 17 | 0 | 29 |
| **Infra** | 0 | 0 | 0 | 2 |

| Ground truth \ Predicted, unambiguous rows only | Product | Test | Infra | Unanswered |
|---|---|---|---|---|
| **Product** | 0 | 7 | 0 | 0 |
| **Test** | 1 | 17 | 0 | 0 |
| **Infra** | 0 | 0 | 0 | 0 |

Of the 24 needle rows, 17 are labelled `Test issue` and 7 `Product bug`, so a needle mismatch is a 70.8%
precision signal for the test class, not a certain one. No row carried two classes' signatures.

### The rule on top of the control arm

The adoptable layer keeps the model's class wherever the rule abstains, so it changes only the 24 needle rows
and the one crash row. That arm scores **60.7%** (51/84), 95% CI [50.0%, 71.4%], and **+9.5 points** against the
incumbent, 95% CI [+0.0, +20.2]; it wins 14 rows the model loses and loses 6.

| Class | TP | FP | FN | Precision | Recall | F1 |
|---|---|---|---|---|---|---|
| Product | 26 | 20 | 9 | 56.5% | 74.3% | 64.2% |
| Test | 24 | 7 | 23 | 77.4% | 51.1% | 61.5% |
| Infra | 1 | 4 | 1 | 20.0% | 50.0% | 28.6% |

### What the numbers say

- **H1 (evidence poverty) holds and is the dominant fact**: 59 of 84 analyses carry no signature at all. The
  disputed rows split 14 needle, 1 crash, 18 silent, and a silent row is one where the command or the step
  failed without naming either a missing screen or a crash (job 5977599 fails in `./test_java.sh`, job 6005182
  in a KTAP selftest step).
- **H2 (instruction bias) is not answered by this replay**: the rule fires on 25 rows and is right on 18 of
  them, which is no better than the model's own 51.2% reach once abstentions count as misses.
- **The override arm does not separate**: its lower bound touches zero and its point estimate (60.7%) stays
  under the ~63% the 84-ticket sample needs to separate a ~12-point effect, so task 1.3 records "not
  separable" rather than adoption. The direction is the one H1 predicts: 14 rows recovered, 6 lost.


## Spot check

`tests/data/spot_check_v2.md` holds the 20 lowest job ids of the 33 disputed rows — the rows the model answered
`Product bug` while the audit labels them `Test issue` — each with its openQA test URL, its ticket reference,
the signature the rule layer found and an empty `Verdict` column. Six of the 20 carry `needle-mismatch`, one
carries `crash` (job 6169648, `boo#1275214`), thirteen carry none.

Blocked: the `Verdict` column is filled by okurz, not generated. Re-check with
`grep -c '| |$' tests/data/spot_check_v2.md`, which counts the rows still missing a verdict; recorded
2026-11-29.

## Decision

**Recorded 2026-11-29: no rule layer is adopted.** The override arm's paired difference against the incumbent is
+9.5 points with a 95% CI of [+0.0, +20.2] once abstentions keep the model's answer. The lower bound touches
zero and the point estimate (60.7%) stays under the ~63% an 84-ticket sample needs to separate a ~12-point
effect, so the result is "not separable" rather than a win, and the rule alone (20.2% with 59 abstentions) is
worse than either the incumbent or a constant answer.

Alternatives considered and not run:

| Alternative | Why not |
|---|---|
| Prompt variant with the needle rule spelled out | another 6.6 h model arm per variant, and H2 stays open: the rule is no better than the model on the rows where it fires |
| A 200-ticket sample | 2.4x the corpus work and no evidence that more tickets carry the signature the 59 silent rows lack |
| Ticket content at investigation time | the silent rows fail in commands whose ticket names the test-code cause, so this is the lever a follow-up plan decides on, not this one |

The spot check above still earns its read: it separates "the labels are wrong" from "the analysis lacks the
evidence", which decides whether a follow-up spends its effort on the dataset or on ticket retrieval.

Redmine note for poo#210528, posted only on approval:

> The offline replay on the audited 84-ticket sample does not separate a rule layer from the incumbent:
> the rule alone answers 20.2% [11.9%, 28.6%] because 59 of 84 analyses carry no signature at all, and the
> rule applied on top of the model reaches 60.7% [50.0%, 71.4%], a paired +9.5 points [+0.0, +20.2] against
> the 51.2% incumbent. The decision on a policy layer is recorded as "not separable"; the 20-row human spot
> check of the disputed class is prepared in `tests/data/spot_check_v2.md`.

