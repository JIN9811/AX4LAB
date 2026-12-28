# Adaptive workcell scheduling

## Objective and rollout

For a two-hour print and a thirty-minute compression, two printers supply one part
per hour. The sustained upper bound on test utilization is 50% before transfers
and preparation. Track makespan, time from print completion to pickup, and the
gap between placement and the next print. Do not give the solver a penalty for
an empty press while both printers are producing parts.

1. Establish the coordinated baseline with the existing Live and Test queue tests.
   Keep the same LHS points, BO budget, shared test cell and device receipts.
2. Bind slicer estimates and progress to the reserved task. Learn station-specific
   durations from completed jobs. Keep Live measurements separate from Test.
3. Replan the next few pickups with CP-SAT when the queue, printer progress or
   availability changes. Keep accepted and dispatched work fixed. Minimize the
   last completion time, then pickup delay. Feed the selected order into the
   existing queue owner and give ORC a forecast at release time.
4. On unavailable printers use other reviewed capacity for unassigned work.
   Keep monitoring published jobs by ID. Record fallback reasons and keep the
   original reconciliation path for uncertain publications and occupied fixtures.
5. Schedule background computation against host and inference capacity.
   Keep device monitoring and foreground control independent of those budgets.
6. In Live Timeline, separate recorded and forecast intervals. Show changed
   estimates, current time, the critical resource and the next handoff.
7. Compare timing and BO outcomes on the same replay inputs. Exercise the Live
   queue with isolated device transports. Report simulated time, inference time
   and any physical observations separately.

## Operator controls

Open **Live → Orchestrator → Timeline → Workcell schedule**. In a running
queue, solid bars are recorded intervals. Dashed bars show the projection,
orange identifies a late estimate and the vertical line marks the current
time. **Actual only** hides predictions. The forecast also lists the next
pickup, remaining pickup wait, last availability change and estimated finish.
The bottleneck label compares average remaining print work per lane with
remaining compression work. It can change during the final tests.

Use **Compare schedules → Adaptive** to inspect a saved study, or select
**Adaptive** directly when idle. Switch scenarios in the drop-down, then
compare **Previous ORC** and **Adaptive** within the selected scenario. Each
bar belongs to one representative pair. The header uses medians across all
pairs. The older **ORC integrated** tile comes from a different timing study
and is unsuitable as the denominator for this comparison.

In `runtime/configs/system.yaml` under `system.workcell_scheduling` the
installed settings are as follows. The controller reads them on startup.

| Setting | Installed value | Meaning |
|---|---:|---|
| `policy` | `coordinated` | Share printer and agent scheduling through ORC. `rolling` selects the earlier release path. |
| `adaptive` | `true` | Enable lookahead and advance design. Set to `false` to keep coordinated release without these additions. |
| `dynamic_assignment` | `true` | Rank eligible printer stations by predicted placement time. |
| `predictive_preparation` | `true` | Prepare geometry, slicer data and static transfer information on a detached worker. |
| `optimization.mode` | `cost_aware` | Use supported cost terms when ranking BO candidates. Use `performance_only` for the base acquisition. |
| `optimization.print_weight`, `material_weight`, `failure_weight` | 1.0 each | Set an individual term to zero to omit it. |
| `record_window`, `active_handoffs` | 128, 24 | Bound recent scheduler evidence and keep the most recent consumed handoffs expanded. |
| `horizon` | 6 | Optimize the first six pickups. Use earliest-ready projection for the remainder. Range 1–10. |
| `bo_pending_limit` | 2 | Pending points allowed in early BO. Set to 1 to wait for an additional observation. Independent LHS slots remain available. |
| `bo_pending_trend` | `true` | Add a centered linear trend to the local GP for a two-pending, two-axis cell-size and wall-thickness acquisition. Set to `false` for the original Matérn kernel. |
| `pickup_window_s` | 120 | Maximum skew between printer completions to consider before dispatch. Set to zero to always take the first ready job. |
| `min_saving_s` | 300 | Minimum net saving for changing the order. The required saving also scales with the wait. |
| `load_s`, `unload_s` | 135, 78 | Initial transfer estimates in seconds. Unload is part of the post-test interval. |
| `forecast.print_s`, `forecast.test_s` | 7200, 1800 | Initial printing and compression estimates. |
| `forecast.prepare_s`, `forecast.design_s`, `forecast.bo_s` | 48, 50, 53 | Initial preparation, design and candidate calculation estimates. |
| `forecast.after_test_s` | 335 | Time between test completion and acceptance, including clearance. |

Multi-specimen Live queues share the coordinator with the parallel Test
virtual bridge. Single-printer Live queues can use cost evidence and monitoring.
An early release requires another independent reservation. The installed
parallel workflow uses two printers. A legacy Test override in
`system.virtual_scheduling` takes precedence in Test. See the
[common execution contract](workcell_execution.md) for provider bindings,
fallbacks and how to interpret the capacity estimate.

## Decision and recovery sequence

1. **Estimate readiness.** Use the reserved print task ID to associate telemetry
   with its job. Prefer remaining minutes, then percentage and elapsed time,
   then the slicer's estimate, then historical or configured print time.
   Coalesce progress updates to one per job every 15 seconds. Active Live queues
   also refresh the projection every 30 seconds. The operator can see drift
   relative to the original estimate. A countdown expiring never marks a job
   ready.
2. **Select a pickup.** Preserve reservations and the current transfer or test.
   CP-SAT searches the next few loads with a single worker and a 75 ms search
   budget. A load frees one printer after placement. The shared cell stays busy
   through testing and clearance. Prefer the shortest finish time, then reduce
   pickup wait. Preserve the first station on equivalent arrivals and refill
   times. When the remaining jobs fit in the horizon, compare two finishes.
   The first takes the ready job. The second frees the other printer first,
   including the time spent waiting for its receipt. To choose the second,
   the net saving must reach both five minutes and five times the extra wait.
   This requires a progress or remaining-time reading for the reserved job
   received within 45 seconds. A default or historical estimate cannot defer
   a pickup. The total allowance is two minutes including prior pickup wait.
   The idle queue can wait once for the other receipt. The robot has no
   active transfer at this point. Re-read the actual ready set on receipt or
   timeout. When optimization fails, continue with the earliest ready job.
3. **Use the transfer window.** ORC receives the outstanding designs, measured
   count and pickup forecast. It chooses release or await-result. A release can
   start independent design work during transfer on an isolated worker.
   The Live queue owner still requires the placement, weighing and measurement
   ticket and rechecks the printer before publication. An unavailable proposal
   leaves the normal handoff in place. BoTorch fits accepted observations and
   handles pending coordinates separately.
4. **Limit speculative work.** Defer advance design when all compute workers
   are occupied, RAM reaches 92%, GPU use reaches 95% or VRAM reaches 94%.
   GPU metrics come from the resource sampler when fresh. Without recent GPU
   samples, only worker and RAM signals apply. Foreground work continues.
5. **Handle a disruption.** A failed availability probe removes the station
   from consideration for unassigned work. Existing jobs retain their owners.
   For a lost observation, Guardian allows one repeat status read on the same
   run, loop, specimen and published task when no review or blocker is open.
   A second interruption follows the existing recovery path. Uncertain sends
   stay in reconciliation. No forecast or status retry issues another print.
6. **Learn across runs.** Accepted Live spans populate
   `<memory_root>/workcell_durations.sqlite3`. The key is run, ordinal and
   stage. Keep 160 stage samples per printer and take the last 15 values per
   stage for the median. Test reads this history without writing to it. If the store is
   unavailable, retain the current estimates.

## Native BO and pending designs

A configured native BO lookahead attaches the observation diagnostics to
the first model request when both inspection and optimization are allowed.
The model still decides whether to request the optimizer and whether to
accept the exact returned ID with its evidence. It can request additional
information or return control. Recheck the original inputs before each
decision and numerical invocation. The original multi-step protocol remains
available for adaptive strategy selection and non-lookahead decisions.

For an expected-improvement study with exactly two pending points and only
`cell_size_mm` and `wall_thickness_mm` varying continuously, the installed
workcell adds a linear term to the Matérn 5/2 covariance. Centering each
normalized input at 0.5 and multiplying the linear covariance by four makes
the slope operate over the interval from −1 to 1. Both slope and local
variation are estimated from measured data. The two outstanding coordinates
are still supplied through `X_pending` to qLogExpectedImprovement. The initial
LHS, design bounds and number of trials are unchanged. For numerical
factorization or model-fit failures, retry the original Matérn once and
record `trend_fallback`. Other spaces and acquisitions retain the original
model. The displayed score comparison uses a single historical response
surface and needs independent physical measurements for generalization.

## Evaluation

The [replay instructions](../../runtime/scripts/workcell_clock/README.md)
describe how to regenerate the timing study. Each pair uses the same sampled
stage times, printer durations, 4 LHS points, 6 BO slots, two printers and one
30-minute test station. The simulation assumes an available advance-design
worker and a release decision. It estimates process time under those conditions.
Model inference, controller overhead and device throughput need separate
measurements.

| Scenario | Median previous finish | Median adaptive finish | Median paired saving | Faster / 1,000 |
|---|---:|---:|---:|---:|
| Two-hour prints | 11:43:10 | 11:39:55 | 3m 16s | 1,000 |
| One print delayed by an hour | 12:22:57 | 12:19:40 | 3m 15s | 1,000 |
| Each printer takes 80–160 minutes | 12:02:48 | 11:56:33 | 3m 12s | 1,000 |

Paired savings are computed before taking the median. For two-hour prints,
the median sum of refill gaps falls from 817 to 430 seconds. Those gaps can
overlap other work. Pickup wait falls from 2,434 to 2,431 seconds. In the
mixed case median wait rises by 12.5 seconds relative to the preceding ORC
baseline. Changing the near-tie order improved 41 of the 1,000 mixed pairs
against the first adaptive implementation. The remaining 959 tied. On a
further 2,000 mixed pairs it improved 61 and tied on the rest. The event clock
knows the actual remaining times. Missing or imprecise telemetry in the field
can reduce this benefit.

The 12-seed BoTorch comparison used interpolated responses on recorded data
and identical initial LHS points per seed. Median final best scores were
0.06025 with one pending point, 0.05905 with two and 0.06025 with the new
two-pending model. On 24 additional seeds, all three medians were 0.06025.
The corresponding means were 0.05758, 0.05794 and 0.06025. The same underlying
ten measured samples supplied the interpolation for all seeds.

An isolated Live-mode integration used Gemma 4 31B, BoTorch and device fixtures.
The completed control ran for 143.5 seconds before a process-shutdown failure.
Two runs with the revised acquisition completed in 70.6 and 76.3 seconds.
Both exited normally. The usual path used 22 model calls including eight ORC
decisions, down from 29. These are model and fixture times. They do not
measure printer or UTM throughput.

See [Common workcell execution](workcell_execution.md) for the shared domain interface and implementation plan.
