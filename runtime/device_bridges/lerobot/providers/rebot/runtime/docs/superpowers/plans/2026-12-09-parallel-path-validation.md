# Parallel path validation implementation plan

> Execute inline with systematic-debugging, test-driven-development and executing-plans.

**Goal:** Further reduce route planning latency without reducing candidates, budgets, collision geometry or sample resolution.
**Spec:** User requests further speed with the preceding solvability constraint; task-system-contract.md applies.
**Architecture:** Retain sequential bounds/recovery correction and exact 0.002-radian samples. Evaluate independent immutable collision queries with up to the 20 available CPU cores, private scene diffs and per-worker RobotState. Fold results in original order so held-contact escape/re-entry policy is unchanged. Small paths remain serial. Bound queued sample/result storage to the existing 100000-sample ceiling and release after the call.
**Alternatives:** Narrow group-only collisions saves less and complicates inactive contact accounting; rejected. Sampling reduction is disallowed. GPU/new planner would change dependencies and algorithms; out of scope.
**Ruling:** Proceed within the user's requested runtime optimization; retain device processes stopped. Use current runtime sources and mirror touched files only, preserving pre-existing dirty work. No git commit requested.

- [x] Add native real-geometry regression for parallel/serial ordered results, changed ACM/attachments, invalid collision, worker exception and short-path equivalence. Watch missing implementation fail.
- [x] Add bounded parallel sample evaluator; integrate only the HomeContactValidation collision loop, retaining correction/sampling/acceptance order.
- [x] Compare actual saved-route output and timing; run relevant native home-recovery and route regression tests.
- [x] Review changes independently; synchronize source and installed plugin used by MoveIt/tasks; do not start hardware.

## Evidence

Same real saved scene, 2000 full-robot contact queries: 1 worker 1.870 s, 2 workers 0.991 s, 4 workers 0.560 s, 8 workers 0.351 s. Initial 4-worker trial superseded by the user request to use the available 20 CPUs. Further probe: 8=0.358s, 12=0.365s, 16=0.316s, 20=0.309s. This is a probe, not full-route timing.

## Review focus

Exact sample coordinates/order; collision on inactive arm/attached body must remain checked; exceptions must not accept an unchecked path; scene/ACM isolation across worker threads; original contact envelope update and final escape check.

Ruling: Clearance predicates stay sequential because they may hold request-local state; only FCL depth queries are parallel. Exact sample positions are retained; definite invalid contacts short-circuit after the earliest failed sample. GPU planning integration and an offline same-fixture comparison follow CPU application, as explicitly requested.

## Completed CPU application

Same saved 4-candidate, 11-arm-stage route: previous optimized serial 11.0415 s; parallel 7.44187 s. Candidate index 3, all 11 stages and 24 request-local cache hits retained. This is saved planning replay, not physical cycle duration. OMPL paths are stochastic, so coordinates are not claimed identical. Original baseline before the preceding reuse work was 17.723 s.

Native ordered-collision regression: 11 checks pass. Independent review found async allocation exceptions could escape the adapter with SUCCESS; a real RLIMIT_NPROC allocation failure regression failed before the catch/reject fix and passed afterwards as a non-root user. Root skips only this limit-specific test with code 77; it must be run non-root for coverage. No samples, geometry, candidates or search budgets reduced.

Nine related MTC/path CTests and home recovery pass. Historic Nov13 scoped fixture is 15/16 both before and after because mirrored right HOLD joint2 lies below archived left joint2 bound. Evidence-only symmetric bound correction gives 16/16 on both; ordered verdicts/rejection reasons/contact depths match. Production limits were not changed.

Touched source mirrored to distribution checkout; installed runtime build plugin replaced atomically with prior library backed up under `.runtime/planning-performance-followup-20261209/`. No service restart or hardware command. Application hashes and full evidence are in that directory.
