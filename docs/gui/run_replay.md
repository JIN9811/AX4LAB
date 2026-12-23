# Read-only run replay

![Replay with shared Live layout and point selector](assets/screenshots/2026-12-22/replay.png)

*Replay on 22 December 2026. The [capture record](assets/screenshots/2026-12-22/capture_manifest.json) describes a ten-point illustration rebuilt from BO and Guardian checkpoints in simulated cycles 1, 2, 8, 12 and 20. The selector shows only those points. [Screen guide](../../system/runtime/gui/visual_structure.md)*

Run Control → **replay · read-only review** reveals an **Experiment session**
dropdown beside Mode. Select a recorded session, then **Open recording** opens `/replay` in a
separate window. This action does **not** call `/api/run/start`, resume an
experiment, or replay a robot trajectory. Existing LeRobot replay APIs are unchanged.

The coral **REPLAY** title distinguishes the viewer from LIVE; both share the template,
agent panels, tabs, cards and renderers. Select an archived
run, then select a cycle/event in the **Contract · Replay point** dropdown.
The dropdown moves between recorded events. Changing the point preserves
the selected agent. The page does not poll live state or connect to SSE, cameras,
telemetry WebSockets, printers, or robots.

Keyboard navigation works when focus is outside an input or dropdown:

- **Left / Right:** previous / next recorded event in the selected session.
- **Up / Down:** previous / next recorded cycle, starting at its first event.
- Missing cycles are skipped; navigation stops at either end without wrapping.

Run Control opens a screen-sized popup, not a dashboard tab or fullscreen view.

## Cycle results

Open **Cycle results** to inspect the retained results for the selected run. Use the cycle selector when available. Check the test number, specimen ID and mode. The outcome can have been saved **after** the last replay point. Moving the point selector changes what the earlier screen knew, while the results dialog reads the saved result.

- Compare **Peak through … mm** with **Full curve peak** and the displacement at each peak. A target travel warning means the requested interval was incomplete.
- Check **Specimen mass** and its source. Baseline-corrected absorbed energy at 50% strain, raw work over full travel, specific energy (J/g) and energy density (MJ/m³) represent different quantities.
- Review clearance, Guardian decision and the optimization phase. A **Design preview · print not scheduled** entry has no completed test to count.
- If **Measurement unavailable** appears, inspect the original Equipment, CSV and Analysis identities. A recorded plot alone cannot supply a missing measurement.

Use [Virtual Lab](gui.md#virtual-lab) to compare curves. To continue an interrupted experiment, return to Live and inspect [Saved runs](run_resume.md#saved-runs). Replay never dispatches the selected point.

## Read-only artifacts

The original **Artifacts** tab lists existing files from the selected session:
images, plots, CSV/JSON/JSONL, logs, STL meshes and 3MF/G-code files. Its existing
agent, loop and folder filters remain available; **All files** shows every scope.
Open original and Download use only `/api/review/<run>/files/...` GET routes.
No preview generates files, resumes an experiment, or calls a device API.

These are **session files**, not reconstructed point-in-time files: a session may
contain artifacts produced after the selected event. This distinction is shown
inside the explorer. Recorded immutable images take precedence in point views.
Archived source-path references use only matching-run, matching-cycle copies
captured no later than the replay point; missing references never fetch a current
camera frame or a file outside the run. Existing archives are not rewritten.

The file service rejects path traversal, symlinks, hidden files and internal
recovery/checkpoint directories. HTML/scripts are served as plain text; file
responses carry a sandbox CSP and `nosniff`. Write methods remain unavailable.

## Activation and experimental isolation

The recorder is installed at the next normal server startup. Do not restart an
active experiment just to enable this feature. The run ID present when the
recorder starts is excluded; subsequent new run IDs are eligible. Existing runs
and existing archives are never backfilled or overwritten. Merely refreshing a
browser cannot install the backend recorder.

The controller passes an already-created presentation event to an optional,
nonblocking sink. There is no extra state serialization on the experimental
callback, no awaited archive operation, and no new device/model calls. A daemon
writer owns archive processing. Its queue holds at most eight events. Overflow
drops **review records only**. Exceptions cannot change experiment state,
verification outcomes, approvals, stage transitions, or completion criteria.

The existing vision preview publisher also submits a display-only capture event
before model review. ActiveCam, Verification 1 and Verification 2 snapshots can
therefore be reviewed while their verdict is still pending. Recording a photo
never changes `confirmed` or supplies success evidence to the experiment.

## Stored evidence

Each point stores the cycle, event, agent, timestamp, bounded event details,
available scoped reports, recent conversation messages in that cycle, and image
references. Reports retained in runtime metadata are accepted only with a matching
specimen or explicit run/cycle identity. Cards and chat reset at cycle boundaries.

Images referenced by the recorded data are copied into a content-addressed
archive. Only local PNG/JPEG/WebP files **inside the same run directory** are
accepted. The replay viewer never follows a live camera URL or reads another
run's image as a fallback. Missing files and data show **Not recorded**. An image
being modified during copying is skipped. File reads are asynchronous best-effort
observations, not a synchronous camera transaction.

The existing LIVE cards receive archived presentation state and saved image/graph
artifacts through a read-only transport adapter. There is no separate report layout.
This is **not** a frame-by-frame reconstruction of the live 3D robot pose or
continuous printer video. Controls are disabled and images without a stored copy
are unavailable. The telemetry/camera connection bundle is not loaded in REPLAY.
Conversation history is bounded to 60 messages per cycle and exported values are
size-limited. Data not emitted in presentation events is not reconstructed from
later live state. A capture-time point can show a pending verdict; later events
may contain the result.

## Storage and limits

```text
runs/<run_id>/review/
  index.json             # Ordered cycle/event index and recording diagnostics
  000001.json            # Immutable read-only point
  000002.json
  assets/<sha256>.png     # Copied image, reused when content is identical
```

Per-run storage limits are:

- 5,000 points and approximately 128 MB of point JSON.
- 512 MB of copied images, with at most 8 MB per image.
- 12 images per event/report.

Reaching a limit stops additional archival data, not the experiment. Queue loss and write failures are
reported in subsequent successful archive writes. Abrupt process termination can
lose pending records; this archive is a viewer, not an experiment recovery log.
Original run logs and artifacts remain the experiment's source of truth.

All `/api/review/*` endpoints are GET-only and use confined archive paths. Shared
renderers use an archive-only fetch adapter; non-GET requests and unrecorded API
reads are rejected locally. A separate server-supplied Content Security Policy
blocks live API, camera, websocket, media and form connections even if a renderer
accidentally tries one. UI caches are in-memory within the replay window, never
the LIVE session's browser storage. Structured
credential fields are excluded. This is still local experiment data, not a public
export format: free-form user/model text should be treated as potentially private.

## Validation

```bash
cd runtime
../.venv/bin/python -m pytest -q tests/unit/test_run_review.py \
  tests/unit/test_run_review_artifacts.py tests/unit/test_vision_capture_preview.py
```

Tests cover current-run exclusion, bounded nonblocking queue behavior, disk errors,
capture-before-verdict semantics, immutable copied images, cross-cycle isolation,
cross-run image rejection, path confinement, GET-only routes, and preservation of
the existing event broadcast when the optional recorder fails.
