# Qwen4-35B-A3B UD-Q4_K_M on w26: load and throughput

Measurement record for the candidate in `docs/research/qwen4_35b_a3b.md`. Run 2026-12-04/05 on
`openqaworker26` (w26). The verdict is not in this file yet; this is the load and throughput half.

## Deployment configuration

| Item | Value |
|---|---|
| Runner image | `60d87f234f86` = `ghcr.io/ggml-org/llama.cpp:server`, build `b12977-1579b0254`, `1.1.1-dev` — **the same image production 8080 runs** |
| Weights | `unsloth/Qwen4-35B-A3B-GGUF` `UD-Q4_K_M`, pre-pulled with `curl` into `/opt/llm/models/qwen4/` |
| Shards | `…-00001-of-00002.gguf` 23,664,328,800 B + `…-00002-of-00002.gguf` 11,520,258,240 B = 35,184,587,040 B (35.18 GB) |
| In-container path | `/root/.cache/huggingface/qwen4/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf` (the helper binds `/opt/llm/models` there) |
| Invocation | `deploy_candidate.sh start --worker w26 --image 60d87f234f86 --model-path <path> --server-args "--jinja --top-k 20 --min-p 0" "" 8082 64 65536` |
| Effective `/props` | `n_ctx 65536`, 4 slots, `temp 1.0`, `top_p 0.95`, `top_k 20`, `min_p 0.0`, `build_info b12977-1579b0254` |
| Port | 8082 (production 8080 untouched, `--no-mmproj`, `q8_0` KV as in production) |

Pre-pull rationale: the helper's health window is 300 s and the download is 35.18 GB, so the weights are
fetched before the container starts. `hf`/`huggingface-cli`/`huggingface_hub` are absent on w26, so the
HF cache layout cannot be reproduced by hand — hence `--model-path` (added in `da8141fd`) rather than
`-hf`.

## Load smoke

| Check | Result |
|---|---|
| Architecture | accepted; no `unknown model architecture`, model loads and serves in the `b12977` build that shipped `qwen4exp` |
| Engram table | **0** unused `per_layer_token_embd` tensors — the 20.5B-value table from shard 2 is loaded and used |
| Unused tensors | 30, all `blk.40.*` (`hc_attn_*`, `indexer.*`, `attn_*`) — the MTP layer that "is built into every quant"; harmless without `--spec-type draft-mtp` |
| Where the answer lands | `message.content` 350 chars, `reasoning_content` 411 chars, `finish_reason: stop`, 164 completion tokens for a tool-shaped prompt |
| Verdict parse | `VERDICT: Infra issue` present in `content` — the tool's `message.content` read works (H4 satisfied) |

The chat template exposes `enable_thinking`, and thinking is on (upstream #33743 blocks switching it
off); the answer still closes into `content`.

## Throughput

Same host, same image, same 64 threads, `--token-target` per size, 2 warm repeats, 32 generated tokens.
`Estimated: no` for every row — prompt generation overshot each target, so read the measured token
counts, not the requested ones.

Qwen4-35B-A3B `UD-Q4_K_M` (candidate, 8082):

| Prompt tokens | Wall (s) | Prefill tok/s | Decode tok/s |
|---|---|---|---|
| 1,661 | 18.6 | 99.3 | 18.3 |
| 8,136 | 97.8 | 84.4 | 22.5 |
| 17,860 | 136.9 | 132.5 | 15.0 |

gemma-4-26B-A4B-it `UD-Q4_K_M` (incumbent, 8080, same build):

| Prompt tokens | Wall (s) | Prefill tok/s | Decode tok/s |
|---|---|---|---|
| 1,764 | 9.3 | 252.8 | 14.4 |
| 8,643 | 49.0 | 183.8 | 16.1 |
| 18,975 | 133.8 | 144.6 | 12.1 |

Reading: **decode is 1.2-1.4x faster** (18.3 vs 14.4; 22.5 vs 16.1; 15.0 vs 12.1), consistent with ~3B
active parameters carrying ~1.7 GB/token against ~2.3 GB. **Prefill is 1.5-2.5x slower** (99 vs 253;
84 vs 184), so the candidate loses more than it gains on short prompts and per-prompt wall time at the
workload's ~1.6k-token prompts is worse (18.6 s vs 9.3 s). At ~18k tokens the two are level (136.9 s vs
133.8 s).

That half-falsifies the dossier's H2: the decode prediction held, the "prefill is not the binding
constraint" assumption did not, because at ~1.6k tokens prefill dominates the per-prompt cost. The
decision therefore rests on the accuracy replay, not on this table.

## Timeout budget

The gateway allows 600 s (`proxy_read_timeout`). A three-prompt investigation at the workload's prompt
size costs about 3 × 18.6 s ≈ 56 s of prefill plus decode; a decode-bound answer of 1,000 tokens costs
~55 s at 18 tok/s. Both fit, so no arm is disqualified by the budget before the replay — but the
candidate's margin is thinner than the incumbent's (235 s median recorded on the retired build; the
re-measurement on `b12977` is the number that counts).

## Pre-screen

10 jobs on the audited sample: 7/10 correct, all 10 answered, zero parse failures, median 206.2 s. The
kill gate (parse rate < 9/10 or accuracy < 40%) passed, so the full replay ran. The prefix is 9
product / 1 test and the arm answers `product` on 8 of 10, so this figure does not forecast the balanced
sample — it only clears the gate.

Replay: 84 jobs per arm, `run_investigate_eval.py --llm-timeout 600 --retries 1`, concurrency 1, both
arms on build `b12977`; control on w27:8080 and candidate on w26:8082 concurrently, so no arm competed
for CPU with the other.

## Accuracy

| Arm | Accuracy | 95% CI (tickets) | Answered | Median | p90 |
|---|---|---|---|---|---|
| Qwen4-35B-A3B `UD-Q4_K_M` (8082) | **60.7%** (51/84) | [50.0, 71.4] | 84/84 | 195.6 s | 498.6 s |
| gemma-4-26B-A4B `UD-Q4_K_M` (8080, control) | **42.9%** (36/84) | — | 80/84, 4 misses | 230.1 s | 502.5 s |

Paired comparison, 1000-resample cluster bootstrap over 84 tickets: **+17.9 points, 95% CI
[+6.0, +31.0]**. Rows only the candidate got right: 23. Rows only the control got right: 8.

Class behaviour separates the two arms more than the accuracy gap does:

| Arm | predicted Product | predicted Test | predicted Infra |
|---|---|---|---|
| Qwen4-35B-A3B | 42 | 39 | 3 |
| gemma-4-26B-A4B | 64 | 18 | 2 |

The incumbent's single-class collapse (`docs/benchmarks/README.md`, 66 of 84 on build 8740) persists on
`b12977` at 64 of 84; the candidate spreads its answers across the three classes.

Two limits of this measurement, stated so the numbers are not read as stronger than they are:

- The candidate's own interval [50.0, 71.4] contains the 56.0% always-`test` baseline. "Above the
  constant baseline" is true of the point estimate and is the pre-registered criterion, but it is not
  established at 95%.
- The control's 42.9% against the 51.2% recorded on build `b8740` lies inside that run's own interval
  [40.5, 60.7]. One run per build cannot separate a build effect from sampling noise at temperature 1.0,
  so this is not evidence that the new build regressed the incumbent.

## Latency

Candidate median 195.6 s, p90 498.6 s, all 84 answered. Control median 230.1 s, p90 502.5 s, 4 jobs lost
to the 900 s per-job ceiling. Both arms sit inside the 600 s gateway budget at the median and neither at
p90; the candidate wins the median despite the slower prefill in the throughput section, because its
answers close faster — the tool-shaped probes spent ~400 characters in the thought channel against four
to eight times that on the incumbent.

## Per-job results

Raw runs (o3): `/tmp/v2-027-cand.json` (candidate), `/tmp/v2-027-inc.json` (control), pre-screen
`/tmp/v2-027-pre-b.json`. Score with:

```sh
python3 scripts/benchmarking/score_verdicts.py /tmp/v2-027-cand.json \
  --prediction-key verdict --labels tests/data/eval_dataset_v2.json --control /tmp/v2-027-inc.json
```

The 8 rows only the control got right are the place to look before adopting: they are the candidate's
regressions, not aggregate noise.

## Verdict

**Adopt** `unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M` as the o3 triage backend, replacing
`gemma-4-26B-A4B-it:UD-Q4_K_M`. All five pre-registered criteria hold:

| Criterion | Bar | Measured |
|---|---|---|
| Accuracy on the audited sample | ≥ 56.0% | **60.7%** (51/84) |
| Paired difference to the same-day control | CI excludes zero | **+17.9**, CI [+6.0, +31.0] |
| Answered / timeouts | ≥ 82/84, ≤ 2 lost | 84/84, 0 lost |
| Median job | ≤ 300 s | **195.6 s** |
| Parse failures in the pre-screen | 0 | 0 |

The deciding criterion is the paired difference: the candidate beats the control on 23 rows and loses on
8, so the gain is not one arm's aggregate luck. The secondary finding is the class distribution — 42/39/3
against the incumbent's 64/18/2 — which is the collapse `docs/benchmarks/README.md` names as what governs
the next step, not a property of either sample.

What deployment would have to carry, for the rollout unit that follows: the 35.18 GB weight set (or a
fresh 35.18 GB download, which the 300 s container health window cannot cover — pre-pull first), the
runner image at `b12977` or newer for `qwen4exp`, `--jinja --top-k 20 --min-p 0` from the card,
`--ctx-size 65536`, `--no-mmproj`, and ~40 GiB of RAM against the incumbent's ~24 GiB.

Two risks the rollout inherits: prefill is 1.5-2.5x slower, so p90 498.6 s sits close to the 600 s
gateway budget; and the candidate's accuracy interval still contains the always-`test` baseline, so the
quality claim is a point estimate with a positive paired difference, not a proven margin over a
constant answer.
