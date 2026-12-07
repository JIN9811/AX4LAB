# Existing model Loading repair

**Goal / spec:** Restore AX4LAB's Loading control using the existing
`autonomous_researcher` model-management route, as requested by the operator.
Reuse the configured cluster, deployment, model files and dynamic NodePort.
Do not create another model server or change inference/experiment policy.

**Approach:** Explicit Load may start the existing stopped cluster and wait
for its API before using the existing scale/readiness path. Status, URL lookup,
automatic inference preparation and Unload must not bootstrap a stopped cluster.
Missing or unusable containers must report an error without creating/replacing them.
The dashboard must show rejected lifecycle requests instead of silently discarding them.

## Steps

- [x] Add and run failing lifecycle and dashboard-error regression tests.
- [x] Implement existing-cluster readiness only at explicit Load; preserve routing.
- [x] Show load/unload failure and restore controls; clarify idle action labels.
- [x] Run focused isolated tests and independent review.
- [x] Apply only this repair to the serving checkout after checking idle state.
- [x] Exercise the existing GUI load API and verify deployment and model response.

## Constraints and review focus

- No new containers, weights, replacement images or unrelated deployment updates.
- No physical equipment action or experiment start.
- Read-only status polling must remain side-effect-free.
- Concurrent Load must not duplicate cluster startup; running clusters are reused.
- Missing container, delayed readiness and failed model load must not be reported as success.
- Persisted cluster audit before live startup: 31B desired=1; E4B/E2B desired=0.
- Preserve user settings and the already completed harness work on this branch.

## Verification record

- Baseline: 51 focused startup/frontend tests passed.
- Initial regression run: 4 expected failures, 3 passes; fixes turned these green.
- Independent review found stale deployment availability after cold boot and
  false success after failed final status. Added failing tests and fixed both:
  successful Load now also requires the actual serving route's `/v1/models` ID.
- Final isolated branch verification: 110 tests passed, including connection API
  integration. Serving-checkout unit verification: 100 passed.
- Full suite: stopped after 28 passes at existing airless geometry integration
  failure `No module named 'mapbox_earcut'`; unrelated generator code was not changed.
- Serving-checkout integration collection requires an isolated installation
  profile: its local profile uses `~`, but the test sandbox deliberately clears
  HOME. This collection issue is not a production runtime failure.
- Actual dashboard browser click sent one real Load for `local-main`, recovering
  the existing cluster and loading only 31B. E4B/E2B replicas remain zero.
- Browser failure regression intercepted the request (no model mutation): error
  alert appeared, button restored, and no page JavaScript errors were reported.
- Model settings, weights, inference priority and experiment logic are unchanged.
- Cold boot required about six minutes. Serving readiness now uses the configured
  1200-second startup budget, not the 300-second inference timeout (RED/GREEN test).
- Confirmed actual dynamic route `172.18.0.2:31001/v1/models` serves `gemma4:31b`.
  Final Load API returned `ok:true`, `loaded:true`; already running EngineCore PID
  was retained. Text smoke test returned `OK` with HTTP 200 in 0.8 seconds.
- Original model settings reserve 29.51 GiB for KV cache; observed EngineCore
  GPU-context allocation was 66658 MiB on GB10 unified memory. This is not a
  JSON/native differential measurement.
- The initial native check returned HTTP 400 for missing tool-parser flags.
  After separate operator approval, the existing one-replica Deployment was
  restarted with only `--enable-auto-tool-choice --tool-call-parser gemma4` added.
  Actual AX4LAB native adapter and enabled-harness calls then succeeded.
  Paired JSON/native results and memory limits are recorded in
  [the native verification evidence](../../runtime/evidence/native_design_tools_validation.md).
