# AX4LAB registration adapter

`rebot_objects/` is a copyable Python-stdlib-only bridge. It matches AX4LAB's inspected `ToolRegistry.register(name, handler, device=...)` contract. The AX4LAB repository/runtime has **not** been deployed or modified by this package.

1. Copy `rebot_objects/` to AX4LAB `runtime/device_bridges/rebot_objects/`.
2. At bridge registration, import and call:

```python
from device_bridges.rebot_objects.tools import register_rebot_object_tools

object_client = register_rebot_object_tools(
    registry,
    {"url": "http://127.0.0.1:8768", "backend": "simulation"},
)
```

Use `backend: hardware` only with the explicitly started hardware object service. The client checks server capabilities/backend before job submission. For another PC use an SSH tunnel to the robot host; the service binds loopback and supplies no remote authentication.

3. Expose these four tools to the manipulation agent:

- `rebot.objects.capabilities {}`
- `rebot.objects.update {"object_id":"scale_01","idempotency_key":"experiment-42-localize-scale-1","views":2,"plan_only":false}`
- `rebot.objects.status {"job_id":"..."}`
- `rebot.objects.cancel {"job_id":"..."}`

Natural language interpretation remains in the agent. Translate “저울 위치 갱신” to `scale_01`; unsupported printers must return unsupported until their model/detector is registered. Do not send model-generated shell commands or arbitrary joint targets. Persist the returned job ID with the experiment. A repeated HTTP request uses the **same key**. A genuinely new refresh uses a new key. Accepted submission is not task success; wait for terminal status and inspect `updated`, `motion_outcome_uncertain`, and `placement_calibrated`.

`outcome_uncertain`, `update_uncertain`, or server `interrupted` is not success or permission to retry motion. Query evidence and reconcile the previous operation first. The client wait timeout does not automatically cancel or resubmit. A scan updates location only; it does not pick/place a sample. Nominal camera extrinsics are not placement calibration.

The copied client must match `src/rebot_vr_mock/rebot_vr_mock/object_client.py`; release checks compare file hashes. Registry contract tests and local HTTP tests cover the adapter. Full AX4LAB application startup is a separate deployment check.

## Aligned workcell in Isaac Lab and Cosmos

`Workcell Alignment → Align with D555` in the RViz home panel uses the
same AX4LAB job as Virtual Lab. Select the scale, one printer, or all
three. The panel shows when MoveIt acknowledges the resulting revision.

The local AX4LAB API is `http://127.0.0.1:7861/api/lerobot/b601/workcell-alignment`.

- `GET` returns independent layout and printer-bed revisions and job status.
- `POST` takes `{"revision":40,"targets":["printer_right"]}`; supply the current revision.
- `GET /scene` returns the current full workcell in the world frame, in meters.
  Optional `revision` and `bed_revision` query parameters reject mismatches with HTTP 409.
- `GET /beds` returns each saved bed height and its live D555 tracking state.
  Stable D555 observations update the bed revision when the planning session is idle.
  A missing observation leaves the last saved bed geometry in place.

RViz follows the D555 display samples with two visual-only TF frames. The
frames update at up to 20 Hz while moving and 1 Hz while held. Bed-only scene
updates reuse the existing mesh markers and apply only confirmed collision poses.

The read-only Isaac Sim viewer loads updated Virtual Lab revisions while
running (`ax4lab-scene isaac`). Isaac Lab pins a revision at run start.
From the MoveIt workspace, launch it with the local Isaac Sim Python that
has Isaac Lab installed:

```sh
~/IsaacSim-6.2.0/python.sh integrations/ax4lab/isaac_lab_workcell.py \
  --output .runtime/workcell-scene/lab
```

Pass `--revision N --bed-revision M` to pin both versions, or `--virtual-lab PATH`
if the installed geometry is outside the sibling `ax4lab-workcell` directory.
The generated USD references installed equipment and the native dual-arm
robot; keep those assets available when opening it. The UTM is a fixed
calibrated reference in the Isaac Lab snapshot.

For Cosmos, add `--headless --cosmos-start-image` to write an RGB
`start_image.png` and `cosmos_scene.json` with the scene and image digest.
Action-conditioned generation additionally requires a synchronized trajectory
in the selected checkpoint's embodiment format.
