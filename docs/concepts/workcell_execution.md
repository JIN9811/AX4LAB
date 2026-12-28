# Common workcell execution

Both physical and virtual fabrication use the same workcell coordinator. A design
owner supplies coordinates and a versioned process description. The two transport
owners retain their device or simulation receipts. Equipment and inference have
separate queues coordinated by the orchestrator. New families do not select a
different scheduler.

## Implementation and acceptance plan

| Change | Execution point and input | Result and check |
| --- | --- | --- |
| Calibrate the digital twin | Read completed Live intervals and per-job slicer estimates before the first reservation. Update at acceptance. | Compare the normal campaign, each single-printer outage and the observed timing spread. Test reads Live history without training on accelerated wall time. |
| Prepare ahead | When ORC offers a release, prepare the reviewed design, geometry, slicing and static task description on the isolated lane. | Bind reusable output to its exact inputs. Recompute a miss in the ordinary stage. Dispatch and scene binding stay with their existing owners. |
| Assign equipment | Compare free reviewed routes for the next part using calibrated print time, queue delay and preparation. | Keep explicit first-station choices, occupied slots and published tickets. Preserve order on ties. An unavailable printer cannot take a new job. |
| Optimize with cost | Supply the acquisition function with matching coordinate, time, material and failure evidence. | Keep the requested objective, raw measurements and initial design intact. Compare with performance-only selection. Skip missing cost terms. |
| Recover | Match a fault to a supported recovery action and observe the original operation again. | Continue only from a resolved operation. Never publish a second copy of an uncertain job. Preserve the existing escalation path. |
| Reuse inference | Share context work within a valid binding and keep workers warm across independent calls. | Check for parallel reuse, invalidation and separate tool receipts. |
| Bound working state | Compact completed scheduling records and retire per-job monitor state. Keep the durable queue and acceptance order. | Compare resumed and uninterrupted runs, including out-of-order receipts. Preserve pending reservations, measurements and full experiment audit. |

## Domain interface

The parameter space supplies the variable names. A catalog search supplies the
reviewed parameter and family revision. Values can live in the flat experiment
specification or in the geometry request's parameters. A fixed design can run
without a numeric search space. For example a unit cell can vary wall thickness
and pitch while a tire can vary a spoke dimension. The scheduler never selects
an objective or interprets these dimensions. Use the existing Design registration
and BO provider to introduce another family. Provide the corresponding geometry
provider, equipment routes and test flow where the process differs.

The coordinator ranks only reviewed equipment. A model forecast does not
grant a release. A virtual simulation estimates utilization for a given bill of
work. A physical observation must come from its bound job. Compare wall runtime,
modeled physical time and measured physical time separately.

## Implementation map

1. **Time and capacity.** At campaign start, `WorkcellCoordinator.start` reads
   the printer stage history and process observations concurrently with other
   controller work. A fresh slice is scaled by the printer's median observed
   duration ratio for matching jobs. Otherwise use exact matches, up to five
   nearby designs, then a station median or configured duration. Commissioning
   repeats the first design to compare normal capacity with each station out
   of service. It uses one test lane. It cannot predict a later BO design,
   downtime or a future change of tooling.
2. **Preparation.** The release owner runs `app.workcell_preparation` using an
   isolated copy of the next design. A cached inspection requires a matching
   tool request and unchanged STL. Catalog and campaign identities are still
   verified. The slicing key includes the printer, source, CLI and settings.
   The transfer cache contains the reusable task description. The current pose,
   pickup and execution context are resolved at handoff. A Test slice with valid
   toolpaths but unassessed support removal can supply an estimate only.
3. **Station selection.** Resolve printer and station availability before a new
   reservation. Rank by time until available, preparation, print and transfer.
   A reviewed first station keeps priority. Break ties in route order.
   Reuse the available replies when the final design changes the ranking.
   The release owner retains the placement ticket for the specific station.
4. **Acquisition.** `learning.bo_cost` projects cost evidence into the active
   parameter space. The base GP uses the original objective observations.
   A separate local estimator adjusts acquisition ranking for normalized
   duration, material and expected repeat attempts. The weights are independent.
   A missing, constant or disabled cost has no ranking effect. The acquisition
   record exposes its active terms. Preserve the performance score, feasibility
   and source of each observation. A failed transport read cannot label a
   design as a failed print.
5. **Recovery.** Guardian can repeat a missing status observation for a bound
   job. It can redeliver an existing model response through a replacement
   worker after a transport interruption. A mixed error still goes to the
   owner. A printer command with unknown disposition stays in reconciliation.
   Review the task journal for the recovery action and its result.
6. **Inference.** The native harness retains warm workers and shares repeated
   context reads within an invocation. Reuse requires matching service,
   principal, consumer and destination. Each delivery keeps its evidence.
   Job scheduling and model scheduling retain separate counters. For scope and
   invalidation see the [harness reference](../../system/runtime/agent_harness.md).
7. **Long runs.** `record_window` limits the timeline's recent decision,
   assignment, cost and agent records. Active jobs survive eviction. Completed
   jobs release telemetry. Older consumed handoffs above the size threshold
   are packed off the controller thread and checked on expansion. The original
   stage archives and experiment observations stay available. Total storage
   can grow with the audit history. The Live journal owns physical reservations.
   A held Test queue saves pending receipts and restores them on the virtual
   path. Resuming a paused session does not imply recovery from abrupt host loss.

## Adding another geometry provider

Use the registered module, geometry ID, provider version, source fingerprint
and normalized request in the existing catalog contract. Keep material,
specimen dimensions and nozzle configuration with the fabrication request.
Use the catalog's search parameter or the setup's active parameter space.
For example, the same coordinator accepts a unit cell varying
`strut_diameter_mm`, an airless tire varying `spoke_thickness_mm`, and a
custom provider exposing `fin_count`. The last example describes the interface.
It does not install a provider. Each domain still needs a valid geometry
implementation, objective and compatible test and transfer tooling.

The scheduler stores the process profile with each cost sample. A reused axis
name does not pool samples across provider versions, family revisions, material
or part size. Training on accelerated Test wall time is disabled. Live history
retains at most 128 cost samples per printer. The public timeline receives a
sample count in place of the optimizer rows.

## Operator checks

Open **Live → Orchestrator → Timeline**. Expand the ORC summary for the
capacity estimate, the selected printer and why it was chosen, prepared outputs
actually reused, and the agent's release decisions. **Compare schedules** shows
the published simulation study. For a matched comparison use identical
initial coordinates, the same endpoint, the same device profile, two printer
lanes and the same objective. Keep the actual task wall clock, local toolpath
estimates and measured machine times separate.

Run the focused regressions from `runtime` with the project Python environment.

```bash
python -m pytest -q tests/integration/test_common_workcell.py \
  tests/unit/test_workcell_operations.py tests/unit/test_workcell_preparation.py \
  tests/unit/test_guardian_read_recovery.py tests/unit/test_cost_aware_bo.py
```

## Matched Virtual Bridge run, 28 December 2026

Both runs completed on the local Gemma 4 31B endpoint with mock fallback off.
Each used the same four initial 30 mm gyroid designs and six BO proposals.
Each lane made five specimens. Both had eight early releases. The reference
used the previous scheduling and optimization modules with the same transport
recovery fix. Two earlier interrupted trials were excluded. During the
comparison both runs encountered one interrupted proposal delivery and
successfully redelivered the existing response.

| Evidence | Previous | Common |
| --- | ---: | ---: |
| Accepted simulated results | 10 | 10 |
| Virtual Bridge elapsed time | 43 min 18 s | 44 min 59 s |
| Inference requests | 290 | 290 |
| Total wait for model leases | 6.606 s | 4.272 s |
| Foreground fabrication time, summed | 562.838 s | 454.731 s |
| Peak synthetic SEA, J/g | 0.060252 | 0.060252 |
| Mean synthetic SEA, J/g | 0.042896 | 0.046176 |
| Simulated specimen mass | 111.874 g | 102.567 g |
| Filament estimated by slicer | 213.58 g | 210.81 g |
| Two-hour print replay | 11 h 32 min 50 s | 11 h 32 min 50 s |
| Slicer duration replay | 15 h 12 min 35 s | 14 h 24 min 45 s |

The two processes shared one inference endpoint. Foreground fabrication
overlapped other work. The common run did more work in advance but finished
101 s later. One pair does not establish an inference speedup. The first
different geometry was part 7. In the two-hour replay the recorded release
and station orders were identical. The 47 min 50 s gap came from the chosen
geometries in the toolpath replay. Both replays retained station assignment,
acceptance order and placement decisions and allowed 50 s for design, 48 s
for preparation, 135 s for loading, 1,800 s for testing and 335 s after testing.
The simpler capacity estimate excludes the 50 s design allowance.

The common run reused eight sets of geometry preparations and eight transfer
descriptions. Five proposals used variable mass evidence. Unknown physical
removal status prevented reusing slices in this process. The final virtual
adapter was checked separately on the same part 3 STL. Local slicing took
68.42 s, lookup took 0.086 s and the estimate was 8,583 s and 19.46 g. A
separate BoTorch fit with the four initial observations and two pending
coordinates activated both time and material costs. No fabricated failure
history was added to the numerical comparison.

Replaying compaction against the final 112 handoffs reduced serialized size
from 28.78 MB to 9.99 MB. All 87 packed values were restored exactly. A
separate Live queue run with isolated equipment and actual model decisions
completed all ten reservations in 153.4 s. Catalog queue regressions covered
both transports for unit cells and airless tires with fixture measurements.
Physical cycle times, tool compatibility and hardware behavior remain
unmeasured.

Local experiment IDs for the previous scheduler, common scheduler and
isolated Live queue respectively were `20261228_041351_KST_planning_7c2e8697`,
`20261228_040842_KST_planning_82775eb4` and
`20261228_042302_KST_planning_ed2276ec`.
