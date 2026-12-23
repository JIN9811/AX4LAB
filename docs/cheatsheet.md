<!-- atr-doc
doc_type: reference
subtype: api
status: active
authority: descriptive
audience: [user, operator, developer]
scope: [ax4lab_cli, installation, gui_navigation]
summary: Quick reference for AX4LAB installation, daily commands, configuration and run control.
source_of_truth:
  - runtime/install/bootstrap_linux.sh
  - runtime/install/install_cli.sh
  - runtime/install/run_local.sh
  - runtime/utils/launcher_settings.py
  - runtime/app/main.py
  - runtime/app/routes/dashboard.py
  - runtime/app/routes/pages.py
  - runtime/app/setup_inputs.py
  - runtime/app/saved_runs.py
  - runtime/web/static/research_setups.js
  - runtime/web/static/live_cards.js
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - runtime/install/README.md
  - docs/tutorials/first_autonomous_run.en.md
  - docs/tutorials/user_manual.en.md
  - system/runtime/runtime_ide.md
supersedes: []
-->

# AX4LAB Cheat Sheet

Common commands for an installed Linux checkout. Run setup commands from the
repository root, where `README.md` and `runtime/` are located. API commands need
a running server; use a second terminal while `ax4lab up` runs in the first.

## Install and start

Requires Python 3.11+ and `uv`. See [installation](../runtime/install/README.md)
for prerequisites and optional device dependencies.

```bash
# Preview setup without installing anything.
bash runtime/install/bootstrap_linux.sh --dry-run --install-cli

# Install the checkout environment and optional ax4lab command.
bash runtime/install/bootstrap_linux.sh --install-cli
```

Open a new terminal if the installer added `~/.local/bin` to `PATH`.
The default install includes the PLC client in the AX4LAB server environment;
no `--with-plc` flag or separate PLC Conda environment is needed.
For an already installed environment, add only the command with
`bash runtime/install/install_cli.sh`.

| Task | Command |
|---|---|
| Show all commands | `ax4lab --help` |
| Start the server in the foreground | `ax4lab up` |
| Start without installing the global command | `bash runtime/install/run_local.sh` |
| Stop this checkout's server | `ax4lab down` |
| Stop, then start this checkout's server | `ax4lab restart` |

Starting the server is not starting an experiment. Finish or safely stop active
work before `down` or `restart`; server shutdown also releases its live LeRobot
subprocesses. The original `atr` command belongs to the original installation.

## Daily checks and screens

Default address: **http://127.0.0.1:7861**. Replace the host and port below if configured.

| Task | Command or route |
|---|---|
| Main GUI | `ax4lab gui` → `/` |
| Live GUI with orchestrator auto-bootstrap | `ax4lab live` → `/live?auto=1` |
| Read-only session replay | `/replay` → **Cycle results** |
| Test profiles / read-only progress | `/test-mode-settings` / `/static/virtual-lab.html#progress` |
| Model endpoints / Live card layout | `/llm-connections` / `/ide/live-canvas` |
| Design / serial / PLC | `/design` / `/serial` / `/plc` |
| Equipment Agent Manager / Expert Teaching | `/equipment/agent-manager` / `/equipment/teaching` |
| Runtime IDE / module management | `/ide` / `/module-management` |
| Printer / robot / UTM workspace | `/printer` / `/lerobot` / `/equipment/windows` |
| Vision / knowledge / BO workspace | `/device-bridge/vision-utm` / `/knowledge` / `/bo` |
| Interactive API reference | `ax4lab docs` → `/docs` |
| Current run state | `ax4lab status` |
| Recent events | `ax4lab events` |
| Installed core dependencies and paths | `ax4lab doctor --core-only` |
| Check source and configured paths | `ax4lab doctor` |
| Inspect selected integrations only | `ax4lab doctor --integration bambu --integration utm` |
| Machine-readable diagnostics | `ax4lab doctor --json` |

### Plan or recover

| Task | Action | What changes |
|---|---|---|
| Plan a series | **Main → Plan in Chat / ORC** | Give total count, initial LHS, material, dimensions, bounds, printers and test settings. Check **Review setup and route** before execution. |
| Save or load a plan | **Live → Chat → Setups** | The named plan stores inputs and its exact graph version. **Load as draft** requires fresh review. |
| Keep an active run in view | **Live → experiment title** | Check ID, cycle, active stage and stream. **Alt+Shift+U** refreshes state. Ask ORC for status or a note at the next review. |
| Investigate a pause | **Show Dock → Events → Warning / Error** | Check the last physical effect and current Guardian reason. Match task, station, specimen and test number. |
| Restore a checkpoint | **Saved runs → Restore paused** | Restores a held run. Check optional support programs and the step-specific response. Resume may operate equipment. |
| Inspect a curve | **Virtual Lab → Progress** | Compare planned interval and full travel, source labels and recorded mass. Use Replay for archived results. |

In a Live browser composer, use `/setup save Gyroid 8` and `/setup load Gyroid 8`, or `/셋업 저장 자이로이드` and `/셋업 불러오기 자이로이드`. Type the exact name. See [Setup versions](gui/gui.md#save-and-load-an-experiment-setup) and [Saved runs](gui/run_resume.md#saved-runs).

### Inspect a saved manipulation task

Open **Manipulation → Tasks · Vision · Workcell** at `/lerobot`. Use
**Refresh status**, inspect the target and revision, then choose **Open selected task**. **Tasks / MTC** opens the general editor.
**Vision / Grasp / STL** and **Virtual Lab / Workcell** open the related tools.
Use **Export recent runs · JSONL** to review recent receipts. See the
[Manipulation Bridge guide](../system/hardware/manipulation_bridge_migration.md)
for task bindings and the difference between planning and executing.

## Backend and model selection

| Task | Command |
|---|---|
| Inspect current backend state | `ax4lab backend` |
| Edit/test API and local endpoints | Main GUI → **Connection Settings ↗** |
| Switch to external API | `ax4lab backend openai` |
| Switch to local vLLM | `ax4lab backend vllm` |
| Inspect registered endpoints and server status | `ax4lab models` |
| Load an endpoint's configured managed server | `ax4lab model load <endpoint-id>` |
| Unload an endpoint's configured managed server | `ax4lab model unload <endpoint-id>` |

Configure credentials before using an API. Backend switches affect runtime state;
model loading consumes memory. Avoid switching or unloading during an active run.
Runtime connections use `vllm` or `openai`; legacy backend overrides must be
replaced explicitly rather than silently selecting another server.

**Connection Settings** opens a separate window. **Current Mode** shows the
existing model and API-key controls; **Load Current Mode** refreshes their state.
In **API Connection** or **Local LLM Connection**, use **Add Endpoint** to enter a
unique endpoint ID, label, API base URL and served model ID manually. Add an optional
token and set vision capability where supported. **Save Endpoint** stores the
registration; **Edit** keeps its ID stable. Identical served model IDs can belong
to different endpoints without sharing their address or token.

Assign **Orchestrator** and **Worker / vision** to endpoint IDs, choose optional
fallback endpoint IDs, then **Save & Apply**. **Test Connection** checks the selected
role's endpoint only. These settings survive restart; saving and testing require an
idle runtime and do not start an experiment or load a model. **Remove** unregisters
only, after assigned roles/fallbacks are replaced; it does not stop a server or delete files.

Choose a **Server management target** only for the configured server AX4LAB should
control. Its Current Mode card retains **Loading / Unloading**. An external endpoint
without a management target is marked **Registered**; start/stop its server on its host.

For another PC's model service, use its reachable `http(s)://host:port/v1`
address, not this PC's `localhost`. AX4LAB does not need that host's model files.
See [remote endpoint setup](gui/gui.md#connect-a-model-server-on-another-machine)
for role assignment, routing and connection checks.

**First-use check:** a registered API key must also be enabled with **API Key →
Loading**. For local inference, the model service must be running and the models
loaded. `doctor --core-only` is offline, not an inference test. Verify a short
Live GUI reply before approving an experiment; unload the API key when checking
the local path. See the [inference checks](../runtime/install/README.md#verify-inference-before-the-first-experiment).

## Run control

Prefer the [first-run walkthrough](tutorials/first_autonomous_run.en.md) for initial
setup and approval. These commands change the current workflow, not just the display.

| Task | Command |
|---|---|
| Start a new workflow | `ax4lab run start <mode> "Research goal"` |
| Pause the workflow | `ax4lab run pause` |
| Resume an eligible paused or recoverable workflow | `ax4lab run resume` |
| Stop the workflow | `ax4lab run stop` |
| Request the runtime safe-stop path | `ax4lab run safe-stop` |

Modes include `test`, `live`, `replay`, `fault-injection`. **Test mode can use real
equipment**, depending on the selected profile. Check the admitted contract and
device state before starting or resuming. Software pause/stop is not a physical
emergency stop. Opening `/replay` for read-only review is distinct from starting
a workflow with mode `replay`.

For a complete simulated exercise, check **Test Mode Settings → Virtual Bridge** and verify that all device rows show **Preflight only**. A legacy physical preflight without a virtual measurement source ends at `preflight_complete` when no UTM CSV exists. See [test boundaries](gui/gui.md#test-mode-settings-run-length).

## Inspect modules and graphs

Replace angle-bracket placeholders with IDs returned by the listing commands.
These checks do not start a device workflow; graph dry-run records a validation gate.

| Task | Command |
|---|---|
| List modules / inspect one | `ax4lab modules` / `ax4lab module show <module-id>` |
| Validate a module | `ax4lab module validate <module-id>` |
| Inspect its configured step order | `ax4lab module dry-run <module-id>` |
| List graphs / inspect one | `ax4lab graphs` / `ax4lab graph show <graph-id>` |
| Validate a graph | `ax4lab graph validate <graph-id>` |
| Simulate graph transitions | `ax4lab graph dry-run <graph-id>` |
| Inspect the recorded gate | `ax4lab graph gate <graph-id>` |

Loading modules, saving/activating graphs and running workflows are separate
actions. See [Runtime IDE](../system/runtime/runtime_ide.md) for editing and activation.

## Settings and common fixes

Edit the repository-root `.env` for persistent launcher defaults. Shell environment
values override `.env`; explicit `AX4LAB_URL` changes the CLI target, not the server bind address.

| Setting | Purpose |
|---|---|
| `AX4LAB_PORT=7861` | Server port and default CLI target port |
| `AX4LAB_HOST=127.0.0.1` | Default. Keep the control server on loopback unless remote access is required. |
| `AX4LAB_REMOTE_TOKEN` | Server secret required for non-local and forwarded HTTP/WebSocket requests. Use a trusted HTTPS proxy that authenticates users and sets the bearer header. |
| `AX4LAB_BACKEND=openai` | Startup/default request backend; alternatives above |
| `AX4LAB_URL=http://127.0.0.1:7861` | Optional explicit CLI target, including a remote server |

| Symptom | Check or action |
|---|---|
| `ax4lab` not found | Open a new terminal; check `command -v ax4lab` and the installation step above. |
| Connection refused or wrong server | Check `ax4lab up`, `.env`, shell overrides and `AX4LAB_URL`. |
| Environment moved with the checkout | Stop its server, then run `bash runtime/install/bootstrap_linux.sh --rebuild-venv --install-cli`; reinclude any optional dependency flags. The old environment is backed up. |
| Missing device/model dependency | Run `ax4lab doctor`; follow [installation profiles](../runtime/install/README.md) for that integration. |

Keep credentials in local configuration. Separate `atr`/`ax4lab` commands and web
ports do not isolate shared devices: do not run two sessions controlling the same hardware.

## Verification and further reading

Reviewed on 22 December 2026 against `d6df050`. Command names come from the [launcher](../runtime/install/install_cli.sh), route labels from the web templates. Hardware readiness depends on the selected installation and current evidence.

[Installation](../runtime/install/README.md) ·
[Operator walkthroughs](tutorials/user_manual.en.md) ·
[Documentation index](README.md)
