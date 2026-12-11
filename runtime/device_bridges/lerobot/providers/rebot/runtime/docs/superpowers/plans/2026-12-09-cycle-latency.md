# Cycle latency implementation plan

> Implement the approved latency findings with focused parallel domains and a final integrated check.

**Goal:** Reduce computation and synchronization delays without reducing candidate coverage or altering successful motion, speed, contact, or recovery behavior.

**Spec:** `.runtime/last-run-latency-20261209-1907/report.md`, user approval “기능 문제 없개 싹 개선해”.

**Architecture:** Keep the existing execution adapters. Reuse immutable scene geometry with authoritative invalidation and fresh state. Batch independent inference/IK work without dropping alternatives. Replace fixed model-only delays with acknowledged synchronization. Retain physical motion and collision validation.

## Constraints and review focus

- Preserve saved task definitions, RViz scaling, joint limits, approach/placement offsets, candidate coverage, D555/D405 roles, one exposure, and error/HOME handling.
- No automatic robot execution or torque changes during implementation. Worker deployment only at idle; motor controller stays running.
- Scene updates, geometry replacement under the same ID, attachment transitions, MoveGroup reconnects, and cache races must not leave stale collisions.
- GPU numerical variation/OOM must retain deterministic ordering and a working sequential fallback.
- Cancellation, exceptions and model unloading must release worker resources; caches are bounded.

## Tasks

- [x] Scene access: investigate request costs, add narrow state/ACM reads and reusable authoritative scene data where equivalence is provable. Test invalidation and immutable geometry before switching callers.
- [x] Gripper model: test that physical contact/readback remains required; replace the virtual sampler's one-second delay with fast acknowledged update, bounded by its controller period. Test both sides and errors.
- [x] IK and placement (measured, not adopted): native/batched IK with identical collision-aware semantics and complete fallback coverage; reuse compatible UTM endpoint work instead of repeating a failed transfer prefix. Test order, cancellation and both arms; benchmark a saved observation.
- [x] GPU: preserve 60 views/sampling/output transforms while benchmarking microbatches and memory use. Retain sequential mode if batching changes usable output or is slower.
- [x] Completion (instrumented; production 7.48 s cause still unconfirmed): time native preview disposal and specimen cleanup, remove redundant work without early false success or retained scene objects. Test repeated completion and held-object retention.
- [x] Integration: focused regression tests, recorded observation/plan checks, copy changed files to deployment repository, deploy owned idle workers and confirm readiness. Record actual measurements and limitations; no claimed physical speedup without a physical run.

## Measured decisions

- Exact scene transport: 1.111 → 0.048 s warm median; first snapshot 0.665 s.
- Virtual gripper acknowledgement: left 1.061 → 0.053 s, right 1.002 → 0.121 s. Physical targets unchanged.
- GPU overlap: 5.138 → 4.884 s, all 19 candidate comparisons byte-identical.
- Native IK and extra endpoint ranking were removed after measurements showed no reliable net gain. Existing event-based IK service remains.
- Empty-scene cleanup after deployment measured 0.123 s. This does not establish why a full completed run previously took 7.48 s.
