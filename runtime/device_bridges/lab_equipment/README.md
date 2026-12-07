# Lab Equipment Bridge v1

`ax4lab.lab_equipment_bridge.v1` is the shared Device Bridge interface for laboratory
equipment. HTTP clients, the Windows equipment GUI, and the Python resource
`equipment.lab_bridge` use the same service. Each code-installed equipment module
owns its parameter schema, validation, capability declaration and translation to
the existing Lab Equipment Agent. The host owns transport and canonical execution.
Importing modules or reading their catalog performs no device I/O.

Current modules:

| Module | Bound profile | Parameters | Results |
| --- | --- | --- | --- |
| `qm100t` | `utm_6db4e847e56c439a` | X/Y/Z mm, end displacement mm, speed mm/min, range 2000/5000/10000 kgf | Exact test/sample automatic CSV; no-contact trials return to preset 2 without analysis |
| `shimadzu_trapezium` | `utm_windows_v1` | Existing TRAPEZIUM instrument method; API accepts only `{}` | Existing eight-step Flow, export, validation and handoff |

Shimadzu does not currently have the QM native measurement reader or an API for
editing its method. Unsupported parameters are rejected; measurement returns 501.
Configured Flow readiness is distinct from live hardware readiness.

## HTTP contract

Discover modules with `GET /api/equipment/bridge/modules`. All device operations use
`/api/equipment/profiles/{profile_id}/bridge` as their base:

| Method / suffix | Meaning |
| --- | --- |
| GET base or `/parameters` | Capabilities and JSON parameter schema; no hardware access |
| POST `/parameters/validate` | Validate `{"parameters": {...}}`; does not apply or move |
| GET `/flow` | Existing editable Flow, digest and configured readiness |
| GET `/status` | Current execution projection and Flow digest |
| POST `/preflight` | Existing non-actuating profile readiness checks |
| GET `/measurement` | Optional profile-bound live read-only measurement |
| POST `/run` | Apply parameters and execute the registered Flow |
| POST `/stop` | Cancel further dispatch and use the existing phase-appropriate STOP |
| GET `/result` | Last complete common-API response plus latest canonical execution receipt |
| GET `/position-presets` | Position roles and current support/change policy |

Run body:

```json
{
  "confirm_execute": true,
  "flow_digest": "digest from GET /flow",
  "parameters": {
    "x_mm": 31.5, "y_mm": 42.5, "z_mm": 55.5,
    "end_displacement_mm": 12.5, "speed_mm_min": 12.5,
    "load_range_kgf": 10000
  }
}
```

For Shimadzu, use `"parameters": {}`. Stop requires `{"confirm_execute": true}`.
Unknown fields, unbound profiles, invalid parameters and stale Flow digests are
rejected before dispatch. No route changes the globally selected device. An HTTP
success is not proof of a successful experiment: preserve `ok`, `data.trial_outcome`,
handoff and execution receipts. `aborted_no_contact` is intentionally not an
analysis-ready result. Existing `/agentic-run` routes remain compatible.

Parameters apply atomically within the existing prepare/readback/start sequence;
there is no independent write that can alter an active test. GUI and API runs use
the same canonical active-run guard, new trial ID, optional serial fallback,
one-hour monitor and result collection. The common bridge does not bypass them.

## Preset positions: deferred write API

QM preset 3 is `test_approach`; preset 2 is `robot_clearance`. Existing instrument
values remain unchanged. `/position-presets` explicitly reports
`write_supported: false`; it does not claim to read stored coordinates. A later
position-write implementation must be profile-bound, idle-only, distinguish
absolute stored position from relative displacement, read back the instrument
value, and never interrupt a running test. This extension allows specimen geometry
changes without hard-coding those coordinates into the common runner.

## Branch modules

Branch definitions live in `modules/qm100t_branches.py` and are published through
the shared catalog in `branches.py`. The Skill Flow API exposes `branch_modules`,
`branch_conditions` (compatibility alias), and allowed `branch_targets`. The runtime
emits verified facts; an editable module chooses a route for a fact. Display names
do not change condition identifiers or their evaluation.

Agentic Progress and Agent Manager share `equipment_branch_modules.js`. Operators
can add/remove modules, enable them, enter an English/custom name, and connect
allowed destination steps or terminals. Normal-flow behavior is unchanged when a
condition is false. Existing branches without a custom `label` remain compatible.
Saving a Flow during an active trial is rejected. Both editors send an
`expected_flow_digest` so a stale draft cannot overwrite a newer saved Flow.

## Adding equipment modules

Implement `EquipmentModule` in `modules/`, then install it in the service's
code-owned module list with explicit profile bindings. No device name is guessed
from a UI label, and unknown profiles never fall back to a selected machine.
Use the host's existing run/stop/evidence mechanisms. Add shared-contract tests
and hardware-specific readback evidence before advertising a new capability.

Device Bridge tools provide capabilities, parameter validation, status,
measurement and result reads. Async callers can use the registered
`equipment.lab_bridge` resource's `run`/`stop` methods; external agents use HTTP.
