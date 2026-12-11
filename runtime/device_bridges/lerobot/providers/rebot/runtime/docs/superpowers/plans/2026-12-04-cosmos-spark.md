# Cosmos Spark serving implementation plan

**Goal:** Replace the approved observation backend with local Spark-compatible vLLM and measure the same images through the existing 8787 API.
**Architecture:** 8787 → target gateway → 8791 observation API → owned loopback vLLM 8792. Preserve explicit targets, frame metadata, model revisions, serial jobs, and advisory-only results. Keep Transformers as an explicit rollback backend.
**Tech Stack:** GB10 ARM64, CUDA 13, pinned official vLLM 0.20 image, BF16 existing weights, Python HTTP adapter.
**Spec:** User-approved Spark recipe migration; existing `integrations/cosmos_reason2/README.md` API contract.

## Constraints and review focus
- No robot motion, controller restarts, MTC task edits, Isaac restarts, or precision change.
- One inference/model at a time; 2 GiB KV cache, 4096 context, one image, 1024 output tokens.
- Cold startup must be visible. Wrong model, malformed/truncated output, backend death, or conflicting container ownership must not be reported as valid observations.
- No silent backend/model fallback. Stop/unload must release only this service's inference container. Keep tokens out of source/log output.

## Tasks
- [x] Inspect cached official ARM64 image and official Spark/Cosmos docs.
- [x] Add tests for response compatibility, truncation/model identity, bounded local launch, warmup exclusion; confirm RED then implement and confirm GREEN.
- [x] Add persistent backend selection, startup warmup and explicit unload/stop; preserve API.
- [x] Run actual same-image benchmarks and current Isaac snapshot via 8787; preserve original baselines and image hashes.
- [x] Check process/memory ownership and relevant tests, document measured limits, mirror runtime changes into deployment tree.

## Decisions
Use BF16 first, avoiding quantization-related answer changes. Use preinstalled official image by digest rather than adding the whole VSS stack or NIM licensing. Persistent residency is explicit (idle_unload_s=0); optional positive timeout and unload remain available. No commits are requested.

## Review and additional user steering
User requested varied photos, raw external model responses, then the official structured prompting cookbook. Twelve stored physical frames were reviewed and multiple prompts compared; selected v4, with observed failures explicitly documented. A read-only independent review identified orphan-container cleanup, shutdown races, job save/lock failures, conflicting startup, actual fallback sampling, strict JSON completion, and resource/auth details. Corrected relevant lifecycle/parsing/recording paths, RED→GREEN lock/parser/orphan regressions, 42 targeted tests pass. No robot tasks, controllers, motor parameters, or simulator process changed.
