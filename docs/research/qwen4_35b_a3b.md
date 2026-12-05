# Qwen4-35B-A3B as an o3 triage candidate

Dossier for the evaluation of <https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF> as the
`openqa-llm-investigate` backend on the dedicated workers w26/w27. Facts verified 2026-12-04; the
verdict belongs to `docs/benchmarks/qwen4_35b_a3b.md`, not here.

## Facts

### Model

| Item | Value |
|---|---|
| Base | `Qwen/Qwen4-35B-A3B`, Apache-2.0, `pipeline_tag: image-text-to-text` |
| GGUF metadata | `architecture: qwen4exp`, `context_length: 1048576` |
| Parameters | 56,823,261,843 total (BF16 56,823,261,808 + I64 35) |
| Tiers | 21 UD quant tiers (two shards each), `Q8_0`, `BF16` (three shards), 4 swappable `engram/` tables, 3 `mmproj-*`, 1 `MTP/` head |
| Card sampling | `--jinja --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0` |

The name understates the size, and that decides the design. `engram/README.md` documents a per-layer
n-gram table `per_layer_token_embd.weight` of 128 × 160,003,584 = **20.5B values**, stored in the
**second shard of every quant**:

| quant | shard 1 | shard 2 = table | total |
|---|---|---|---|
| `UD-IQ1_S` | 9.75 GB | 11.52 GB (IQ4_NL) | 21.27 GB |
| `UD-IQ2_M` | 15.09 GB | 11.52 GB (IQ4_NL) | 26.61 GB |
| `UD-Q2_K_XL` | 16.16 GB | 11.52 GB (IQ4_NL) | 27.68 GB |
| `UD-IQ3_S` | 18.29 GB | 11.52 GB (IQ4_NL) | 29.81 GB |
| `UD-Q3_K_XL` | 19.36 GB | 11.52 GB (IQ4_NL) | 30.88 GB |
| `UD-IQ4_XS` | 20.52 GB | 11.52 GB (IQ4_NL) | 32.04 GB |
| `UD-Q4_K_S` | 22.66 GB | 11.52 GB (IQ4_NL) | 34.18 GB |
| **`UD-Q4_K_M`** | **23.66 GB** | **11.52 GB (IQ4_NL)** | **35.18 GB** |
| `UD-Q4_K_XL` | 24.72 GB | 11.52 GB (IQ4_NL) | 36.24 GB |
| `UD-Q5_K_M` | 27.02 GB | 15.36 GB (Q5_1) | 42.38 GB |
| `UD-Q6_K` | 29.19 GB | 21.76 GB (Q8_0) | 50.95 GB |
| `UD-Q8_K_XL` | 40.53 GB | 21.76 GB (Q8_0) | 62.29 GB |
| `Q8_0` | 38.23 GB | 21.76 GB (Q8_0) | 59.99 GB |
| `BF16` | 36.11 + 35.74 + 40.96 GB | in shard 3 | 112.81 GB |

So the transformer is ~36.3B total and ~3B active, and the table is a separately quantizable block: its
precision is a free quality knob (`--ple`, relative RMSE 0.0053 for Q8_0 against 0.0758 for IQ4_NL), and
a 11.5-21.8 GB static RAM cost the incumbent does not have.

### Runner

| Item | Value |
|---|---|
| Architecture support | `ggml-org/llama.cpp` PR #33626 "model: qwen4", **merged 2026-12-03T18:18:57Z**: `src/models/qwen4exp.cpp`, `conversion/qwen4exp.py`, `models/templates/Qwen4-35B-A3B.jinja`, `common/parsers/qwen3-coder.cpp` |
| Image tags | registry tags lag the GitHub releases; newest published `server-b*` is **`server-b12973`**; `server-b12997` does not exist (`manifest unknown`). The floating `server` tag was **build 12977**, commit `1579b0254`, digest `60d87f234f86…` on 2026-12-04 |
| Arch proof for 12973 | `qwen4exp` 6 hits in `libllama.so.1.1.0`, `per_layer_token_embd` 2, `--ple` 2 and `--jinja` 5 in `libllama-common.so.1.1.0` |
| Thinking | `ggml-org/llama.cpp#33743` (open): the Qwen4 template cannot disable thinking; `reasoning_effort="off"` returns HTTP 500. Thinking is effectively always on |
| MTP | "MTP (optional) is built into every quant"; `MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf` 2.01 GB is the standalone head. `draft-mtp` depth ≥ 2 crashes on CUDA (#33673) — CPU unaffected |
| DFlash2 | PR #33695 open, 1.35x decode at depth 5 claimed; needs the `RadixArk` checkpoint. Out of scope until merged |

### Host and harness

- w26 and w27: EPYC 7773X, 128 threads, 503 GiB RAM, ~400 G free on `/opt`; production 8080 is a
  rootless quadlet (`llama-server.service`) on the floating `server` tag, now build `12977` on both hosts.
- Eval driver `scripts/benchmarking/run_investigate_eval.py`, scorer `score_verdicts.py`, throughput
  probe `bench_throughput.py`, deploy helper `deploy_candidate.sh`.
- Sample: `tests/data/eval_sample_v2_tickets.json` (84 audited tickets), labels
  `tests/data/eval_dataset_v2.json`.
- Reference: incumbent `gemma-4-26B-A4B-it:UD-Q4_K_M` measured **51.2% CI [40.5, 60.7]** on 84 tickets at
  235 s median on build `b8740`; always-`test` baseline 56.0%.
- `openqa-llm-investigate` reads the verdict from `message.content` only (no `reasoning_content`
  fallback). An unconstrained prompt makes the incumbent spend its whole budget in the thought channel;
  the tool-shaped prompt answers in `content` within ~350 tokens. Both arms must use the tool prompt.

## Hypotheses

- **H1 (support)**: build `12977` loads `qwen4exp` on CPU and reads the engram table from shard 2 without
  `--ple`. Verified for w26/w27 production on 2026-12-04 (incumbent GGUF); candidate load is the open part.
- **H2 (throughput)**: ~3B active at ~4.5 bpw is ~1.7 GB read per generated token against the incumbent's
  ~2.3 GB (4B active), so decode should exceed it at equal thread count. This workload is decode-bound
  (~1.6k-token prompts, three per job), so prefill is not the binding constraint.
- **H3 (quality)**: the architecture gain on long logs beats the quant damage at `UD-Q4_K_M`; the table
  precision is a second, separable axis.
- **H4 (parse)**: with `--jinja` thinking lands in `reasoning_content`; if `content` stays empty the
  verdict does not parse. Upstream #33743 blocks "thinking off", not the run.

## Measurement matrix

| Arm | Host:port | Image | Weights | Sampling |
|---|---|---|---|---|
| incumbent control | w26:8080 | `server` = build `12977` | gemma-4-26B-A4B-it `UD-Q4_K_M` | production (`top_k 64`, `min_p 0.05`), no `--jinja` |
| candidate | w26:8082 | same image ID | Qwen4 `UD-Q4_K_M` | `--jinja`, `top_k 20`, `min_p 0` |
| table swap (conditional) | w26:8082 | same | shard 1 + `engram-Q8_0` via `--ple` | as candidate |
| MTP (conditional) | w26:8082 | same | + `MTP/…Q8_0.gguf` draft | as candidate |

## Decision rule

Adopt only if all hold: accuracy ≥ 56.0% on the 84-ticket sample; paired difference to the same-day
incumbent control with a cluster-bootstrap CI excluding zero; ≥ 82/84 answered with ≤ 2 timeouts; median
job ≤ 300 s; zero verdict parse failures in the pre-screen. The control is re-measured on build `12977`,
never quoted from the `b8740` run.

## Kill criteria

- Loader reports an unknown architecture, unused `per_layer_token_embd` tensors, or serves a file other
  than the requested `UD-Q4_K_M-00001-of-00002.gguf`.
- `message.content` empty on the load smoke — a harness or template defect, not a model result.
- Decode < 8 t/s at the 1k target, or one ~1.6k-prompt turn > 100 s.
- Pre-screen: parse rate < 9/10 or accuracy < 40% (4/10).
- Median job > 600 s, or more than 2/84 jobs unanswered.
