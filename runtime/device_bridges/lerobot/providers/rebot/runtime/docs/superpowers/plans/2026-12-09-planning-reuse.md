# Exact planning reuse implementation plan

**Goal:** Remove repeated work without dropping candidates, reducing planning budgets, changing tolerances, paths or collision geometry.
**Spec:** User requests a fundamental improvement that preserves solvability; task-system-contract.md applies.
**Architecture:** Extend request-local successful trajectory reuse beyond scale-prefixed stages to all identical weighing motions, including HOME transit. Reuse up to two identical complete planning snapshots in the resident scene factory; changed snapshots still use the original full reconstruction.
**Execution:** Inline with test-driven-development; no hardware actions.

- [x] RED: native both-arm weighing fixture requires HOME/base transit reuse and retains the later successful candidate.
- [x] Extend the existing cache using exact start state/attachment/ACM and full stage/goal/seed keys. Report hit counts by target.
- [x] RED: scene factory tests require identical shapes to be shared, isolated mutation, and bounded cache eviction.
- [x] Implement two-entry exact snapshot reuse with a mutex; preserve full fresh-message semantics on every miss.
- [x] Run native regressions and the same saved real four-candidate route before/after. Keep candidate count, winner, complete stage list and continuous boundaries observable.
- [x] Synchronize runtime/deployment sources and build the installed runtime image; retain stopped device processes.

## Baseline

Saved 16.26 MB workcell: reconstruction ~0.98 s on every identical request.
Saved four-candidate weighing route: 17.723 s, HOME transit called four times
for 8.124 s total; existing scale prefix cache has 21 hits. Instrumentation is
isolated under `.runtime/planning-performance-20261209`, not in production.

## Review focus

Changed joints, attachments, ACM, world geometry/poses/removal must invalidate
snapshot reuse. Only successful paths are cached. Scene mutations must never
leak across requests. Candidate order/count, solver budgets and collision sample
resolution stay unchanged. Cache size is bounded.

## Execution evidence

The native weighing test first failed on missing target-specific reuse; snapshot
tests failed on shape identity reuse. Both now pass. A new exact-key regression
also passes after mesh interning, checking topology/vertex/pose/ACM changes.
Same saved four-candidate request: 17.723 → 11.147 s, same winner (3), same 11
stages and continuous boundaries. See `docs/planning-reuse-20261209.md`.

Ruling: mesh interning was added to support the broader path cache without
duplicating 8.5 MB of unchanged tool geometry per entry. It retains exact value
comparisons and the existing collision geometry; only metadata representation
changes. Risk is a cache identity error, covered by native invalidation tests.
