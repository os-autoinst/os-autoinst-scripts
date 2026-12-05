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
