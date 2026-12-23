# AX4LAB Requirements

Reviewed against `d6df050` on 22 December 2026. Start with the Linux core, then choose integrations according to the experiment. The workstation examples below retain their own hardware and version assumptions. They are separate from the [December verification results](../gui/gui.md#physical-and-virtual-evidence).

## Status at a Glance

| At a glance | Details |
|---|---|
| Purpose | Install external runtimes, services and device-side dependencies |
| Audience | Workstation maintainers and deployment operators |
| Preparation | Choose the operating system, model backend and required device integrations |
| Reading path | [Python packages](../../runtime/requirements.txt) · [Setup and operation](../../README.md) · [Device bridges](../../system/device_bridges/README.md) |

This file lists non-Python installation requirements, external checkouts, local
services, model downloads, and device-side programs required by this repository.

The main Python contract is `runtime/pyproject.toml` plus `runtime/uv.lock`.
`runtime/requirements.txt` is a generated, hash-bearing export, not a separately
maintained dependency list. Use the [source installer](../../runtime/install/README.md).

## Choose the required components

| Intended use | Required on this installation |
|---|---|
| Inspect a run, edit a graph or open the GUI | Linux core and access to the correct private state. Start in the outer checkout, with `runtime/` as the source directory. |
| Plan an experiment in ORC | At least one reachable registered inference endpoint with the required role and tool capabilities. Image review needs vision support. |
| Rehearse a complete series | A resolved all-virtual **Virtual Bridge** profile, a compatible package, configured owners and a source of synthetic measurements. A preflight without acquisition ends before Analysis and BO. |
| Generate geometry and optimize | The core includes numerical geometry, LangGraph, BoTorch and GPyTorch dependencies. Geometry generation needs its CPU worker. A local printability check also needs a registered slicer profile. |
| Follow or compare results | [Virtual Lab Progress](../gui/gui.md#virtual-lab) reads stored events and curves. Scene, Models and X2D use the separate local scene service. Isaac Sim is optional. |
| Prepare a Bambu job | Bambu Studio CLI, printer registration, LAN credentials and the reviewed transfer route. Add `ffmpeg` for browser video. |
| Use RS with CAS and QM100T | Saved route-specific robot tasks, a CAS serial connection, matching pickup and UTM cameras, instrument profile, paired Worker, test workflow, export path, PLC configuration and removal evidence. See [workcell review](../concepts/workcell.md). |

## Fresh Install Entry Points

Linux main-PC install (install Python 3.11+ and `uv` first):

```bash
git clone https://github.com/JIN9811/AX4LAB.git
cd AX4LAB
bash runtime/install/bootstrap_linux.sh --dry-run
bash runtime/install/bootstrap_linux.sh
.venv/bin/python runtime/scripts/doctor.py --core-only
bash runtime/install/run_local.sh
```

Windows UTM bridge setup only (not the Linux stack):

```powershell
git clone https://github.com/JIN9811/AX4LAB.git
cd AX4LAB
powershell -ExecutionPolicy Bypass -File .\runtime\install\bootstrap_windows.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\runtime\install\bootstrap_windows.ps1
```

Windows limitations:

- This workflow targets Linux main PC + native Windows UTM bridge. Bridge setup
  installs dependencies only; it does not start automation or configure tasks,
  firewall rules, shortcuts or operator settings. Native Windows execution has
  not been validated in the portable-installation audit; its wheelhouse is not frozen.
- Linux-only runtime pieces such as NemoClaw/vLLM Kubernetes control,
  RealSense RSUSB builds, Dockerized slicer paths, and Linux device
  permissions require Linux/WSL or equivalent manual setup.
- Real robot LeRobot workflows require a separate conda environment and
  LeRobot checkout on that PC.

Run the non-actuating installer check at any time:

```bash
.venv/bin/python runtime/scripts/doctor.py --core-only
.venv/bin/python runtime/scripts/doctor.py --json
.venv/bin/python runtime/scripts/doctor.py --integration utm --integration lerobot --json
```

`doctor` does not start printers, robots, model servers, or camera streams. It
checks source/package origins and dependency metadata without importing hardware
SDKs or starting subprocesses. Only explicitly selected integration resources are
inspected; unused integrations are not failures. File presence is not hardware,
ROS ABI, external environment or model readiness. Do not use `--hardware` for
offline acceptance; that separate opt-in enumerates RealSense devices.

## Core Workstation

Required for the main GUI/API:

- Linux main PC; native Windows 10/11 is the separate UTM bridge target.
- Python 3.11 or newer for the main AX4LAB environment.
- `git`.
- `curl` for CLI/API checks.
- Python virtual environment support and an installed `uv` executable; the
  bootstrap creates the checkout-local environment using frozen dependencies.
- The Mitsubishi PLC client, `pymcprotocol`, is included in those core dependencies.
  It runs inside the AX4LAB server environment; no separate PLC Conda environment
  is required. `doctor --core-only` detects a missing package without contacting
  the PLC. Connection and safety checks remain separate; see the
  [PLC safety bridge](../../system/device_bridges/plc_safety_bridge.md).
- API key based inference, normally through `OPENAI_API_KEY`, when local AI is
  unavailable or intentionally skipped.

Optional but commonly used:

- `conda` or Miniconda for LeRobot-specific environments.
- `nvidia-smi` and NVIDIA driver stack for local GPU runtime checks.
- Docker for the optional managed local vLLM deployment or a separately installed containerized slicer. Retired CalculiX/Neo4j
  experiments are not dependencies of the active application.
- Local Ubuntu PyAutoGUI bridge development requires an X11 desktop session,
  `PyAutoGUI` and `python3-xlib` from the `desktop` extra, plus `python3-tk`,
  `scrot`, `wmctrl`, and `xdotool`. Install the complete local-control option:
  ```bash
  bash runtime/install/bootstrap_linux.sh --with-local-pyautogui
  ```
  The managed bridge binds only to `127.0.0.1:8767`; port `8766` remains
  reserved for the Isaac Sim OMX mirror receiver. Wayland sessions are reported
  as unsupported instead of silently running degraded control.
- Recording Equipment Skills requires `pynput>=1.7.7,<2` on the bridge host.
  Saved Worker updates also transfer `requirements-windows.txt`; script-based
  Workers install it with the same Python interpreter before restart, while
  frozen EXE Workers use their bundled modules.
  Browser-level validation of the Capability Lab and Program Manager examples
  uses Selenium, Firefox, and geckodriver. The Python packages are declared in
  the `dev` extra; install Firefox/geckodriver through the host package or
  Snap channel used by the workstation. These browser tools are validation-only
  and are not required to execute an already registered Skill.
- `ffmpeg` for the Bambu Lab live camera browser proxy. Without it, the Bambu
  video status API can still report that the printer's LAN video port is
  reachable, but `/api/printer/video-stream.mjpeg` stays unavailable.
- Intel RealSense Python SDK (`pyrealsense2==2.58.2.10647`) plus the local
  librealsense RSUSB build for live D405/D455F depth/RGB capture. The Spark
  workstation uses Ubuntu 24.04 on `aarch64`; the default wheel can import but
  may hit Linux V4L/UVC `UVCIOC_CTRL_QUERY` protocol errors on D405. The tested
  runtime therefore prefers a local `FORCE_RSUSB_BACKEND=ON` librealsense build
  in Python 3.12 for the main `.venv` and Python 3.10 for the `lerobot` conda
  environment. This is an SDK-path fix, not an OpenCV/V4L fallback.
- UTM ROS Vision Runtime for live UTM equipment evidence. On Ubuntu 24.04
  (`noble`), use ROS 2 Jazzy as the system ROS target. This is not a Python-only
  dependency: it requires ROS apt packages, a built UTM ROS workspace, a built
  `yolo_ros` workspace, `uv`, and the runtime launcher configured in
  `configs/devices.yaml`. The runtime flow follows the cloned UTM program under
  `"$HOME/external_repos/UTM"`; the browser RQT-like view is `usb_cam ->
  rectify_node -> green_dot_monitor -> yolov8`, with live `ros2 node/topic`
  introspection overlaid. Detailed setup and verification are documented in
  the [UTM runtime reference](../../system/hardware/utm_ros_vision_runtime_bridge.md). See the [camera workspace](../tutorials/device_workspace_vision_camera_bridge_usage.en.md) for device mapping, frame probes and calibration. The stable
  BRIO-class UVC profile on this workstation is `640x480 @ 60fps`,
  `pixel_format=mjpeg2rgb`, `io_method=mmap`; AX4LAB pins
  `exposure_dynamic_framerate=0` with `v4l2-ctl` before runtime start and
  records the result in `startup_camera_controls`. AX4LAB image snapshot/MJPEG,
  UTM green-dot image input/output, and YOLO image subscribers use RELIABLE,
  Keep Last, depth 1. This matches the system `usb_cam` and `image_proc`
  publishers and avoids the severe large-image loss measured with mixed
  Best Effort subscribers. OpenCV CUDA color conversion was tested and removed because the ROS
  Python OpenCV runtime on this workstation reports zero CUDA devices; keep the
  MJPEG worker on the CPU path unless a real CUDA-enabled OpenCV runtime is
  installed and re-benchmarked.
  Expected install baseline:
  ```bash
  sudo apt update
  sudo apt install -y software-properties-common curl ca-certificates git
  sudo add-apt-repository -y universe
  curl -L -o /tmp/ros2-apt-source_noble.deb \
    https://repo.ros2.org/ubuntu/main/pool/main/r/ros-apt-source/ros2-apt-source_1.2.0~noble_all.deb
  sudo dpkg -i /tmp/ros2-apt-source_noble.deb
  sudo apt update
  sudo apt install -y \
    v4l-utils \
    ros-jazzy-ros-base \
    ros-dev-tools \
    python3-colcon-common-extensions \
    python3-rosdep \
    ros-jazzy-cv-bridge \
    ros-jazzy-image-transport \
    ros-jazzy-image-proc \
    ros-jazzy-vision-msgs \
    ros-jazzy-usb-cam \
    ros-jazzy-camera-calibration \
    ros-jazzy-camera-calibration-parsers \
    ros-jazzy-rqt-gui \
    ros-jazzy-rqt-image-view \
    ros-jazzy-rqt-graph
  sudo rosdep init  # only once
  rosdep update
  cd "$HOME/external_repos/UTM"
  source /opt/ros/jazzy/setup.bash
  rosdep check --from-paths src --ignore-src
  colcon build --symlink-install
  source "$HOME/external_repos/UTM/install/setup.bash"
  cd "$HOME/external_repos"
  git clone https://github.com/mgonzs13/yolo_ros.git yolo_ros
  cd "$HOME/external_repos/yolo_ros"
  source /opt/ros/jazzy/setup.bash
  rosdep check --from-paths . --ignore-src
  colcon build --symlink-install
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  uv sync --project "$HOME/external_repos/yolo_ros/install/yolo_ros/share/yolo_ros"
  mkdir -p "$HOME/external_repos/yolo_ros/models"
  curl -L -o "$HOME/external_repos/yolo_ros/models/yolov8m.pt" \
    https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8m.pt
  ```
  The runtime should expose `ros2`, `colcon`, and the UTM stack topics such as
  `/compression_tester/summary`. Test mode should use the real ROS observer when
  camera/topic evidence is available and otherwise continue through the virtual
  UTM bridge. Live mode should auto-load and diagnose the ROS stack, but must not
  mark physical UTM completion from virtual evidence. The AX4LAB GUI should render
  browser-native RQT-like panels from live ROS state: image topics (`/image_utm`,
  `/camera/image_rect`, `/yolo/dbg_image`) and a node/topic graph derived from
  `ros2 node/topic` introspection. The graph panel should use a stable graph hash
  so unchanged node/topic topology refreshes status timestamps without
  re-rendering the canvas/SVG. `rqt_image_view` and `rqt_graph` remain operator
  debugging helpers, not the primary GUI rendering path.
  Live camera FPS troubleshooting should start at `/camera/image_raw`. If
  `/camera/image_raw` is already below target, the problem is camera/V4L2/USB
  input, not browser rendering. The accepted local profile is `mjpeg2rgb` at
  `60fps` via `mmap`, plus
  `v4l2-ctl --device=<camera> --set-ctrl=exposure_dynamic_framerate=0`.
  Local disk note: `"$HOME/external_repos/yolo_ros"` is about 5 GB after
  `uv sync` because it contains PyTorch/CUDA wheels.
- NVIDIA Isaac Sim for ROBOTIS OMX real-to-sim mirror mode. The Spark
  workstation path is `"$HOME/IsaacSim/"`. The AX4LAB mirror receiver production
  path launches:
  ```bash
  "$HOME/IsaacSim/isaac-sim.sh" \
    --ext-folder "/path/to/AX4LAB/runtime/sim/robotis_omx/extensions" \
    --enable atr.omx.mirror
  ```
  The receiver extension opens
  `sim/robotis_omx/scene/omx_table_layout.usda`, serves
  `http://127.0.0.1:8766/joints`, and starts the Isaac timeline from a delayed
  Kit update callback instead of immediately during extension startup. This
  avoids startup-time Kit crashes while still making the visible stage enter
  Play mode automatically. Scene generation must use Isaac Sim Python because
  system Python does not provide `pxr`:
  ```bash
  "$HOME/IsaacSim/python.sh" sim/robotis_omx/tools/build_table_layout_scene.py
  ```
  The generated table scene includes a physics-lite contract: `PhysicsScene`,
  static colliders for table/A4/disk objects, and a dynamic red specimen block
  rigid body. Receiver `/state.last_apply_result.stage_summary.physics_ready`
  should be `true` before using mirror evidence as synchronized real/sim
  recording proof. In live LeRobot teleoperation/recording with Isaac mirror
  enabled, AX4LAB runs `scripts/lerobot_isaac_mirror_runtime_wrapper.py` inside
  the LeRobot conda environment so Isaac samples are published from the same
  `send_action()` process that owns the follower bus. Standalone mirror checks
  still use `lerobot.mirror.loop_start` with one persistent follower reader.
- Bambu Studio CLI for Bambu Lab X2D slicing/pre-start validation. The 3DP
  GUI/backend resolves the executable in this order: `BAMBU_STUDIO_EXECUTABLE`,
  configured wrapper path (`runtime/install/bambustudio/bambu-studio-wrapper`), then a
  `PATH` executable such as `bambu-studio`. Without a resolved CLI, the bridge
  can still run MQTT/FTPS/status checks, but it cannot honestly claim a new
  Bambu-native sliced artifact was generated.
  The repository ships `runtime/install/bambustudio/bambu-studio-wrapper` as a stable
  resolver/forwarder. It does not install Bambu Studio. On a new PC, install
  Bambu Studio separately or set:
  ```bash
  export BAMBU_STUDIO_EXECUTABLE=/absolute/path/to/bambu-studio
  runtime/install/bambustudio/bambu-studio-wrapper --help
  .venv/bin/python runtime/scripts/doctor.py --integration bambu
  ```
  Recorded Spark workstation smoke check (historical, not rerun in this audit):
  `timeout 15s "$HOME/.local/bin/bambu-studio" --help` reports
  `BambuStudio-02.07.01.57` and documents `--slice`, `--arrange`,
  `--ensure-on-bed`, `--outputdir`, `--load-settings`, and `--load-filaments`.
  The 3DP GUI `Slice Bambu Artifact` action uses those CLI options, passes
  `--export-3mf` as a basename inside `--outputdir` rather than as an absolute
  path, and records the generated artifact hash before any HTTP route or MQTT
  start gate is considered. The runner also creates a local no-skirt process
  profile copy under the slicing output folder so Bambu autoejection validation
  does not inherit skirt/brim/raft residue from default slicer settings.
- Microsoft C++ Build Tools on Windows only when a package has to compile from
  source instead of installing a wheel.

Ubuntu/Spark workstation example:

```bash
sudo apt-get install -y ffmpeg
```

## Main Python Environment

From the outer checkout root, install the frozen core dependencies:

```bash
bash runtime/install/bootstrap_linux.sh
```

The core includes FastAPI, HTTP clients, YAML parsing, the TPMS/STL geometry
stack (`numpy`, `scikit-image`, `trimesh`), BoTorch/GPyTorch and the PLC client
(`pymcprotocol`). RealSense, desktop automation and TTS are explicit extras;
see the installer's flags. The legacy `--with-plc` flag is accepted but no longer
required.
Testing/browser dependencies belong to the `dev` extra, not core. Windows bridge
dependencies are installed separately by its native installer above.

Selenium is available in the dev extra for GUI browser inspection. Use it
when a GUI route, layout, report panel, Runtime IDE canvas, or Live GUI chat
surface changes and visual verification is required. The current local audit
path uses Firefox plus geckodriver:

```bash
# Example: start a temporary server in one terminal
AX4LAB_PORT=7862 bash runtime/install/run_local.sh

# Example: run a Selenium/Firefox inspection script from the main venv
.venv/bin/python runtime/tests/ui/live_runtime_ide_browser_audit.py
```

If a one-off inspection script is used, keep screenshots under `runs/` or
`artifacts/` and stop the temporary server/browser processes after the audit.

### Serial communication

The [serial module](../../runtime/device_bridges/serial_communication/README.md) needs `pyserial`, access to the chosen device and Linux `fuser`. It is an optional `serial` extra. After the Linux bootstrap, install its dependencies in the same checkout environment if you need CAS or QM serial access.

```bash
uv pip install --python .venv/bin/python -r runtime/device_bridges/serial_communication/requirements.txt
```

Check [Serial Communication](../gui/serial_communication.md) after starting the server. A detected port is only an OS inventory item. Verify the profile and device identity separately. The QM display stream is independent of the Windows test program's CSV export.

## BoTorch BO Backend

BoTorch/GPyTorch are part of the default Python dependency set because the BO
Workspace exposes `Numeric Backend = botorch_optional` as a first-class backend.
Install the main environment with:

```bash
bash runtime/install/bootstrap_linux.sh
```

Tracked compatibility file:

```text
runtime/requirements-bo.txt
```

`runtime/requirements-bo.txt` remains a legacy compatibility file. The canonical
dependency contract is now `runtime/pyproject.toml` and `runtime/uv.lock`, with
`runtime/requirements.txt` generated from that lock. BoTorch pulls in PyTorch and
CUDA-related wheels on this aarch64/Linux host, so expect a large download.

The production `botorch` path fails with a typed error if dependencies or GP
fitting are unavailable; it does not silently switch to `lightweight_pool`.
The explicit legacy `botorch_optional` benchmark can retain pool-scoring fallback
and warning records; that is not the production proposal contract.

Implementation boundary:

- `learning/botorch_backend.py` fits `SingleTaskGP` and proposes a point using
  `optimize_acqf` or `optimize_acqf_mixed` in the schema-defined parameter space.
- It does not bypass Design/Specimen/Guardian validation.
- It does not perform unconstrained continuous optimization over categorical or
  boolean manufacturing parameters.

## Terminal Launcher

The default launcher is checkout-local and works from unrelated directories:

```bash
bash /absolute/path/to/AX4LAB/runtime/install/run_local.sh
```

The optional global `ax4lab` command is installed only on explicit request:

```bash
bash runtime/install/install_cli.sh
```

The installer creates a user-level launcher under `~/.local/bin/ax4lab`. Reinstall
after moving or recloning the repository because the generated command stores the
checkout path. Existing bindings are refused unless replacement is explicitly
confirmed with `AX4LAB_FORCE_INSTALL=1`. Rebuild `.venv` with
`bootstrap_linux.sh --rebuild-venv` after moving source; rebuild ROS install trees
separately. Do not restart an operating installation to apply these instructions.
The original project's `atr` command is left untouched. See the installer for
retained internal compatibility names and the AX4LAB source repository.

## API-Key Inference and Backend Fallback

The launcher accepts **`vllm`** for the registered local model route and **`openai`** for the API route. Inspect `ax4lab backend` and `ax4lab models` before changing either. A remote OpenAI-compatible local-model service can be registered by its reachable base URL and exact served model ID. Local weights on the AX4LAB server are optional when a separate host serves the model.

1. Open **Main → Connection Settings ↗**. Register endpoints and assign the Orchestrator and Worker / vision roles by endpoint ID. Configure fallback endpoints only if desired.
2. Use **Save Endpoint** and **Save & Apply**. A local model needs its serving process running. Only managed targets support local server loading controls.
3. For API use, check the destination and **API Key → Loading**. Per-endpoint tokens stay associated with their endpoint. Unloading disables API routing. Keep secrets in private stores and retain `.env.example` as a template.
4. Use **Test Connection** per role. Verify a short Live reply and check the actual route. A text reply cannot establish vision, native tool support or agent readiness. Pinned module and harness settings can constrain fallback.

See [endpoint setup](../gui/gui.md#connect-a-model-server-on-another-machine), [key handling](../../system/runtime/api_keys.md) and the [route resolver](../../runtime/backends/endpoint_routes.py). The launcher variable `AX4LAB_BACKEND=openai` selects an API startup preference. It does not register credentials.

## NemoClaw / vLLM Backend

The following requirements apply to the bundled managed deployment. A registered external vLLM endpoint can run on another host.

- Docker-capable NemoClaw/k3s environment.
- A running cluster container named `openshell-cluster-nemoclaw`.
- `kubectl` available inside the cluster container.
- NVIDIA runtime class available to k3s as `runtimeClassName: nvidia`.
- vLLM image:
  - `vllm/vllm-openai:v0.21.0-cu129-ubuntu2404`

Inspect the [managed deployment manifest](../../runtime/deploy/nemoclaw-vllm.yaml) before using this example. Confirm the image, served ID, cache mounts, memory and GPU compatibility on the target host.

The manifest specifies `nvidia/Gemma-4-31B-IT-NVFP4` served as `gemma4:31b`, a 32,768-token model window and a bounded KV cache. It configures the assistant checkpoint `google/gemma-4-31B-it-assistant` for speculative decoding. Match the served ID in **Connection Settings**. These names describe this example and impose no requirement on unrelated endpoints.

Important runtime setting:

- `VLLM_NVFP4_GEMM_BACKEND=marlin`

This is required on the current GB10/NVFP4 host to avoid incompatible automatic
FlashInfer/CUTLASS FP4 paths.

## Ollama / NemoClaw Compatibility Branch

Older deployment notes mention Ollama and NemoClaw as launcher backends. The current CLI exposes `vllm` and `openai`. Register a compatible service through [Connection Settings](../gui/gui.md#llm-connections-window) and review both role assignments instead of copying an older backend name. A managed NemoClaw deployment can host vLLM independently of the runtime backend label.

## Bambu Lab X2D / Prusa MK4S 3DP Runtime

The current [printer registration](../gui/gui.md#3d-printer) uses **Bambu LAN · MQTT / FTPS**. Each printer needs a distinct registration and LAN identity. For experiment pickup, save the station and ActiveCam key, verify the route, then choose **Fixed** or **Auto · approved printers**. Keep LAN codes and connection data local. Set AMS material priorities on the selected device when applicable.

Check Bambu Studio CLI availability, slice identity, credentials and transfer reachability separately. **Pre-start Check** can generate and expose a file. **Publish Start** can dispatch a real job. The scheduler follows the selected task's state. An explicit duration budget applies to the selected plan. See [printer monitoring](../gui/printer_wait_recovery.md).

A support-free pickup retains the part for the approved robot route. A supplied-specimen flow can position an empty bed and wait for placement. Standalone native autoejection uses a different artifact and clearance procedure. Match the procedure to the planned route.

### PrusaSlicer

The [optional Prusa provider reference](../../system/device_bridges/prusa_mk4s_bridge.md) applies only to distributions that include that provider and its tooling. The Bambu workcell does not require PrusaLink or a PrusaSlicer container. The current registration screen offers Bambu LAN.

## LeRobot Runtime

Start with the [Manipulation Bridge](../../system/hardware/manipulation_bridge_migration.md) and [experiment device selection](../gui/gui.md#register-devices). A saved B601 RS task and a LeRobot policy rollout are different paths. Check the profile, task service, revision and camera bindings for the chosen path. No deployment-specific robot path is assumed in this guide.

For LeRobot teleoperation, recording, training and rollout, configure a separate checkout and the intended Python environment in `installation.local.json`. The tracked configuration leaves environment and external source fields blank. Enter the installed paths for this workstation. An environment name alone cannot establish which editable checkout its Python imports.

The launcher can compare the intended interpreter and source. Set `ROBOT_PYTHON` to that environment's absolute Python executable and `ROBOT_SOURCE` to its LeRobot source checkout. Check the reported origin, API compatibility and selected plugins before starting any process.

```bash
ax4lab doctor --integration lerobot --lerobot-python "$ROBOT_PYTHON" \
  --lerobot-source "$ROBOT_SOURCE" --json
ax4lab doctor --integration rebot_can
```

The second check applies only to RS CAN integration. See [Linux installation](../../runtime/install/README.md) for the optional host setup. Keep recorded datasets, profile-specific camera mappings, policy checkpoints and calibration in their configured private stores.

### Historical OMX and RealSense workstation notes

The recipes below document a specific Spark workstation and its OMX capture inputs. Verify the chosen hardware, SDK, paths and Python ABI before using any host-specific command. These examples do not configure a B601 RS workcell.

The optional D405/RSUSB patch targets a separate LeRobot tree. To check applicability against the intended checkout without applying it, use the packaged script's **check** mode.

```bash
bash runtime/install/apply_lerobot_d405_patch.sh --check "$ROBOT_SOURCE"
```

Patch source is `runtime/patches/lerobot/spark_realsense_d405_rsusb.patch`.

The patch is intentionally outside the AX4LAB runtime code. It makes the external
LeRobot checkout reproducible without vendoring LeRobot into this repository.
It also adds the AX4LAB RGB-D observation contract for OMX RealSense recording:
`observation.images.top_depth` and `observation.images.wrist_depth` are emitted
as 8-bit 3-channel depth videos alongside the RGB camera streams. AX4LAB keeps
that compatibility path, and live recording additionally writes metric raw
depth sidecars when RealSense depth is enabled:

```text
<dataset>/sidecar/depth_raw/top/frame_000000.png
<dataset>/sidecar/depth_raw/wrist/frame_000000.png
```

Those sidecar PNG files are 16-bit `uint16` RealSense Z16 depth maps. The
bridge passes `ATR_LEROBOT_RAW_DEPTH_DIR`, `ATR_LEROBOT_RAW_DEPTH_CAMERA_KEYS`,
and `ATR_LEROBOT_RAW_DEPTH_FORMAT=png16` to the LeRobot subprocess. It also
passes the RGB-D transform contract:

```text
ATR_LEROBOT_DEPTH_ALIGNED_TO=color
ATR_LEROBOT_DEPTH_SCALE_M_PER_UNIT=0.001
ATR_LEROBOT_DEPTH_CLIP_MIN_MM=0.0
ATR_LEROBOT_DEPTH_CLIP_MAX_MM=2000.0
```

The patched LeRobot runtime writes
`<dataset>/sidecar/depth_raw/transform_manifest.json` beside the raw PNG files.
That manifest is the source of truth for aligned depth, metric scale, and the
visual-depth clipping range. When the GUI/bridge selects `raw_depth_adapter`,
the patched LeRobot dataset loader consumes this manifest and the 16-bit PNG
sidecar during training. It replaces the existing LeRobot depth observations
such as `observation.images.top_depth` and `observation.images.wrist_depth`
with tensors reconstructed from raw `uint16` metric depth, resized to the
policy feature shape and normalized with the recorded clip/scale contract.
`rgbd_sidecar` keeps the compatibility path only: policies still see the normal
LeRobot RGB-D video features while raw depth is stored as evidence.

AX4LAB stores the selected observation contract beside each locally recorded
dataset:

```text
<dataset>/meta/atr_pipeline.json
```

The `/lerobot` Profile panel exposes the same contract as an `Observation
Pipeline` selector:

- `legacy_lerobot`: standard LeRobot RGB/depth visual features only; AX4LAB raw
  16-bit sidecar is disabled.
- `rgbd_sidecar`: compatibility mode for ROBOTIS OMX-AI RealSense runs; standard
  LeRobot RGB-D features plus AX4LAB 16-bit raw-depth sidecar and transform
  metadata.
- `raw_depth_adapter`: current configured default; training-time adapter mode that requires the raw sidecar
  manifest and sets `ATR_LEROBOT_RAW_DEPTH_ADAPTER=1` plus
  `ATR_LEROBOT_RAW_DEPTH_SOURCE_DIR=<dataset>/sidecar/depth_raw`. The patched
  LeRobot loader then replaces the standard `*_depth` feature tensors with
  tensors loaded from the raw 16-bit sidecar. This is not only a metadata
  contract.

The bridge passes `ATR_LEROBOT_OBSERVATION_PIPELINE_ID=<pipeline>` to LeRobot
record/train/rollout subprocesses. Training refuses to start when a selected
pipeline conflicts with `<dataset>/meta/atr_pipeline.json`, returning
`LEROBOT_OBSERVATION_PIPELINE_MISMATCH` instead of silently falling back.
Browsing or inspecting a dataset from the GUI reads this metadata and restores
the matching robot profile and observation pipeline when possible.

The same patch also retries Dynamixel calibration writes and torque-disable
commands during OMX follower startup. This is required on the Spark workstation
because live recording/rollout can otherwise abort on a transient
`There is no status packet` response even though the same motor still
successfully pings and reads position.

Config keys to keep in `configs/lerobot.yaml` for reproducible RGB-D runs:

```yaml
realsense_depth_align_to_color: true
realsense_depth_scale_m_per_unit: 0.001
realsense_depth_clip_min_mm: 0.0
realsense_depth_clip_max_mm: 2000.0
default_observation_pipeline_id: raw_depth_adapter
```

Install the RealSense Python SDK into the LeRobot environment as well when robot
teleoperation, recording, or rollout will use RealSense cameras:

```bash
"$HOME/miniconda3/envs/lerobot/bin/python" -m pip install pyrealsense2==2.58.2.10647
```

Spark workstation D405 fix:

```bash
sudo apt install -y git cmake ninja-build build-essential pkg-config \
  libssl-dev libusb-1.0-0-dev libudev-dev \
  libgtk-3-dev libglfw3-dev libgl1-mesa-dev libglu1-mesa-dev \
  libxinerama-dev libxcursor-dev libxi-dev libxrandr-dev \
  python3-dev python3-pip python3-setuptools python3-numpy \
  v4l-utils udev libcurl4-openssl-dev curl
git clone https://github.com/realsenseai/librealsense "$HOME/librealsense-rsusb"
cd "$HOME/librealsense-rsusb"
git checkout v2.58.2

# Host udev rule, then reload.
sudo cp config/99-realsense-libusb.rules /etc/udev/rules.d/99-realsense-libusb.rules
sudo udevadm control --reload-rules
sudo udevadm trigger

# Main AX4LAB Python 3.12 build.
cmake -S . -B build-rsusb -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DFORCE_RSUSB_BACKEND=ON \
  -DBUILD_PYTHON_BINDINGS=ON \
  -DPYTHON_EXECUTABLE="/path/to/AX4LAB/.venv/bin/python" \
  -DPython_EXECUTABLE="/path/to/AX4LAB/.venv/bin/python" \
  -DBUILD_EXAMPLES=OFF \
  -DBUILD_GRAPHICAL_EXAMPLES=OFF \
  -DBUILD_TOOLS=ON \
  -DBUILD_UNIT_TESTS=OFF \
  -DBUILD_WITH_CUDA=OFF
cmake --build build-rsusb -j 8

# LeRobot Python 3.10 build.
cmake -S . -B build-rsusb-py310 -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DFORCE_RSUSB_BACKEND=ON \
  -DBUILD_PYTHON_BINDINGS=ON \
  -DPYTHON_EXECUTABLE="$HOME/miniconda3/envs/lerobot/bin/python" \
  -DPython_EXECUTABLE="$HOME/miniconda3/envs/lerobot/bin/python" \
  -DBUILD_EXAMPLES=OFF \
  -DBUILD_GRAPHICAL_EXAMPLES=OFF \
  -DBUILD_TOOLS=ON \
  -DBUILD_UNIT_TESTS=OFF \
  -DBUILD_WITH_CUDA=OFF
cmake --build build-rsusb-py310 -j 8
```

Host-wide RealSense tools for system diagnosis:

```bash
cd "$HOME/librealsense-rsusb"
cmake -S . -B build-rsusb-system -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX=/usr/local \
  -DFORCE_RSUSB_BACKEND=ON \
  -DBUILD_EXAMPLES=ON \
  -DBUILD_GRAPHICAL_EXAMPLES=ON \
  -DBUILD_PYTHON_BINDINGS=ON \
  -DCHECK_FOR_UPDATES=OFF \
  -DPYTHON_EXECUTABLE=/usr/bin/python3
cmake --build build-rsusb-system --parallel "$(nproc)"
sudo cmake --install build-rsusb-system
sudo ldconfig
sudo ./scripts/setup_udev_rules.sh
sudo udevadm control --reload-rules
sudo udevadm trigger
```

`CHECK_FOR_UPDATES=OFF` is intentional for the Spark workstation build. It keeps
`realsense-viewer` available while avoiding the bundled update-check curl target
that can fail during source builds. AX4LAB does not need RealSense viewer
self-update checks.

The system install provides:

```bash
rs-enumerate-devices
rs-fw-update
realsense-viewer
rs-depth-quality
rs-multicam
python3 -c 'import pyrealsense2 as rs; print(rs.__file__)'
```

Verified on this Spark workstation after reboot on 2026-06-20:

- system commands resolve from `/usr/local/bin`
- system Python imports `pyrealsense2` from
  `/usr/local/lib/python3.12/dist-packages/pyrealsense2`
- `rs-enumerate-devices` sees D455F serial `341522300873` and D405 serial
  `352122273019`
- `rs-fw-update -l` sees both devices
- a short system-Python stream probe opened `640x480 RGB+depth @15 FPS` for
  each device and wrote:
  `runs/camera_tests/realsense_global_stream_probe_latest.json`

Current USB negotiation can still vary by hub/cable/port. In the 2026-06-20
post-reboot recheck, both D455F and D405 reported SDK USB `3.2` / sysfs
`5000M`. If either device reports SDK USB `2.1` or sysfs `480M`, treat it as a
hub/cable/port negotiation problem before debugging AX4LAB camera code.

If D455F or D405 is visible in `rs-enumerate-devices` but a non-root stream
probe raises `RS2_USB_STATUS_BUSY`, `failed to set power state`, or
`Frame didn't arrive within ...`, first confirm no camera process owns the
device:

```bash
fuser -v /dev/video* 2>/dev/null || true
```

Then run one controlled root smoke test or replug/power-cycle the camera hub.
On 2026-06-20, D455F initially showed a transient libusb power-state busy
condition; a root stream open succeeded, and the next normal user stream open
succeeded without changing ATR mapping files.

Pin the built RSUSB bindings ahead of the pip wheel:

```bash
cat > "/path/to/AX4LAB/.venv/lib/python3.12/site-packages/atr_realsense_rsusb.pth" <<'PTH'
import os, sys; p=os.path.expanduser('~/librealsense-rsusb/build-rsusb/Release'); os.path.isdir(p) and p not in sys.path and sys.path.insert(0, p)
PTH

cat > "$HOME/miniconda3/envs/lerobot/lib/python3.10/site-packages/atr_realsense_rsusb.pth" <<'PTH'
import os, sys; p=os.path.expanduser('~/librealsense-rsusb/build-rsusb-py310/Release'); os.path.isdir(p) and p not in sys.path and sys.path.insert(0, p)
PTH
```

Spark workstation camera smoke check, without writing AX4LAB mapping files:

```bash
# Main AX4LAB environment
.venv/bin/python - <<'PY'
import pyrealsense2 as rs
print("pyrealsense2", rs.__file__)
ctx = rs.context()
print("device_count", len(list(ctx.query_devices())))
for dev in ctx.query_devices():
    print(dev.get_info(rs.camera_info.name), dev.get_info(rs.camera_info.serial_number))
PY

# LeRobot execution environment. This is the environment used by live
# teleoperate/record/rollout subprocesses.
"$HOME/miniconda3/condabin/conda" run --no-capture-output -n lerobot python - <<'PY'
import pyrealsense2 as rs
print("pyrealsense2", rs.__file__)
ctx = rs.context()
print("device_count", len(list(ctx.query_devices())))
for dev in ctx.query_devices():
    print(dev.get_info(rs.camera_info.name), dev.get_info(rs.camera_info.serial_number))
PY

# Cross-check through LeRobot's own camera discovery command.
"$HOME/miniconda3/condabin/conda" run --no-capture-output -n lerobot lerobot-find-cameras realsense

# Host-wide system tools. These do not write AX4LAB camera mappings.
rs-enumerate-devices
rs-fw-update -l
python3 - <<'PY'
import pyrealsense2 as rs
print("pyrealsense2", rs.__file__)
ctx = rs.context()
print("device_count", len(list(ctx.query_devices())))
for dev in ctx.query_devices():
    print(
        dev.get_info(rs.camera_info.name),
        dev.get_info(rs.camera_info.serial_number),
        dev.get_info(rs.camera_info.usb_type_descriptor),
    )
PY

# USB bus-level check. RealSense devices must appear here before AX4LAB can use them.
# Use timeout because `lsusb -t` can hang on a sick USB bus/controller.
timeout 5 lsusb -t || true
for d in /sys/bus/usb/devices/*; do
  product=$(timeout 1 cat "$d/product" 2>/dev/null || true)
  if printf '%s' "$product" | grep -qi 'RealSense'; then
    printf '%s product=%s speed=%s bcdUSB=%s serial=%s\n' \
      "${d##*/}" "$product" \
      "$(timeout 1 cat "$d/speed" 2>/dev/null || echo '?')" \
      "$(timeout 1 cat "$d/bcdUSB" 2>/dev/null || echo '?')" \
      "$(timeout 1 cat "$d/serial" 2>/dev/null || echo '?')"
  fi
done
```

If RealSense and webcam devices disappear from both `lsusb` and
`rs.context().query_devices()`, treat it as a USB bus/device reset rather than a
software mapping problem. Replug or power-cycle the camera hub before debugging
AX4LAB camera code.

Expected Spark workstation RealSense serials:

- `top`: Intel RealSense D455F, serial `341522300873`
- `wrist`: Intel RealSense D405, serial `352122273019`

The LeRobot bridge uses the saved SDK serials when building
`--robot.cameras`. In live `teleoperate`, `record`, and `rollout`, AX4LAB now runs
a pre-start camera visibility check before launching the LeRobot subprocess. If
`camera_enabled=true` and a saved RealSense serial is not visible in the
LeRobot conda environment, the request is blocked before robot motion with:

```text
LEROBOT_REALSENSE_CAMERA_UNAVAILABLE
```

Example operator meaning:

```text
Saved LeRobot cameras are not available: wrist=352122273019;
visible RealSense devices: 341522300873.
```

This means the D405 is missing at SDK/USB level or not visible to the `lerobot`
conda environment. Do not remap it to `/dev/video*`; restore SDK visibility by
replugging/power-cycling the camera hub, then rerun Device Port Setup
`Detect & Save` if the serial changed.

LeRobot D405 issue-cleaning rules:

- D405 must be passed to LeRobot as `type=intelrealsense`,
  `serial_number_or_name=352122273019`, `color_format=bgr8`,
  `use_depth=true`, `warmup_s>=20`.
- D455F/top remains `color_format=rgb8`.
- After recording with RealSense depth enabled, inspect `meta/info.json`.
  A valid AX4LAB RGB-D LeRobotDataset contains `observation.images.top_depth` and
  `observation.images.wrist_depth`. If these are missing, the AX4LAB bridge returns
  `LEROBOT_REALSENSE_DEPTH_FEATURE_MISSING`; do not train an RGB-D policy on
  that dataset.
- For metric depth evidence, also inspect
  `sidecar/depth_raw/<camera_key>/frame_*.png`. These files must load as
  `uint16` and preserve the RealSense Z16 millimeter-scale depth values. They
  are not a replacement for the 8-bit LeRobot video features used by existing
  ACT/Pi0.5/SmolVLA/X-VLA training paths.
- Do not use short or disabled RealSense warmup. LeRobot issue reports show
  `warmup=False` / disabled warmup can produce `read failed (status=False)`
  even when RealSense metadata discovery works.
- Do not let `Detect & Save` assign visible D455F serial `341522300873` to the
  `wrist` role when D405 is absent. A missing D405 must remain a blocked
  hardware state, not a camera fallback.
- If `wrist=352122273019` disappears after a failed session, first run:

```bash
cd /path/to/AX4LAB
.venv/bin/python runtime/scripts/realsense_usb_stabilize.py --include-brio
```

If visible RealSense/BRIO devices report `power_control=auto`, apply the
runtime power fix:

```bash
sudo .venv/bin/python runtime/scripts/realsense_usb_stabilize.py --apply --include-brio
```

This changes currently enumerated USB device `power/control` to `on`. It does
not remap cameras and does not open streams. Re-run it after reconnecting D405
because sysfs entries are recreated on USB re-enumeration.

Spark workstation RealSense safety note:

- `pyrealsense2` installation only adds the Python SDK wheel; it does not install
  kernel drivers or rewrite camera mappings. On this Spark workstation, D405
  live use must import the RSUSB build from `"$HOME/librealsense-rsusb/..."`
  instead of the pip wheel package path.
- Do not open arbitrary depth/RGB streams as a smoke test. First enumerate the
  device and advertised stream profiles through `RealSenseBridge.enumerate`.
- Do not silently substitute `/dev/v4l/by-id` or OpenCV when RealSense SDK
  enumeration fails. D405/D455F LeRobot recording and rollout require the
  official `intelrealsense` camera backend.
- D405-class devices may expose only the Stereo Module even when a `color`
  profile is advertised. AX4LAB must validate the advertised profile first and must
  reject any non-advertised stream before `rs.pipeline.start()`.
- If kernel logs contain `xHCI host controller not responding, assume dead` or
  `HC died; cleaning up`, the USB host controller dropped devices at bus level.
  Restarting AX4LAB is not enough; replug/power-cycle the USB camera hub or reboot.

### Optional Pi0.5 Training Branch

Pi0.5 training uses an isolated LeRobot worktree and conda environment:

```bash
git -C ~/lerobot worktree add ~/lerobot_pi05 upstream/feat/add-pi05
conda create -y -n lerobot-pi05-torch211 --clone lerobot
conda run -n lerobot-pi05-torch211 pip install -e "$HOME/lerobot_pi05[pi]"
conda run -n lerobot-pi05-torch211 python -m pip install --upgrade --force-reinstall torch==2.11.0 torchvision==0.26.0 torchcodec==0.13.0
conda run -n lerobot-pi05-torch211 python -m pip install --force-reinstall fsspec==2025.9.0 setuptools==80.10.2
conda run -n lerobot-pi05-torch211 python -m pip install "wandb>=0.20.0"
```

Optional model download:

```bash
mkdir -p ~/.cache/huggingface_pi05
HF_HOME=~/.cache/huggingface_pi05 \
HF_HUB_CACHE=~/.cache/huggingface_pi05/hub \
HF_HUB_DISABLE_XET=1 \
conda run -n lerobot-pi05-torch211 hf download lerobot/pi05_base --max-workers 1
```

### Optional X-VLA Training Branch

X-VLA is integrated as an additive LeRobot policy backend for lower-data
experiments. The tracked `xvla_conda_env_name` selects `lerobot-pi05-torch211`;
prepare the isolated environment/source checkout described above rather than
assuming that installation into the base `lerobot` environment is sufficient.

Optional model download:

```bash
conda run -n lerobot-pi05-torch211 hf download lerobot/xvla-base --max-workers 1
```

When `policy_type=xvla` is selected, the GUI/bridge passes
`--policy.type=xvla --policy.path=lerobot/xvla-base` and seeds the X-VLA
soft-prompt fine-tuning flags. Keep Pi0.5 as the default transfer policy until
X-VLA is benchmarked on the same ROBOTIS OMX-AI datasets and real rollout tasks.

### Optional SmolVLA Training Branch

SmolVLA is integrated as an additive LeRobot VLA backend. Training runs through
the TorchCodec-ready `lerobot-pi05-torch211` conda environment so video decoding
uses the same TorchCodec stack as Pi0.5. The editable source checkout for that
environment is `"$HOME/lerobot_pi05"`.

Install the LeRobot extra and prefetch the required model resources:

```bash
cd "$HOME/lerobot_pi05"
conda run --no-capture-output -n lerobot-pi05-torch211 python -m pip install -e ".[smolvla]"
conda run --no-capture-output -n lerobot-pi05-torch211 hf download lerobot/smolvla_base --max-workers 1
conda run --no-capture-output -n lerobot-pi05-torch211 hf download HuggingFaceTB/SmolVLM2-500M-Video-Instruct --exclude "onnx/*" --max-workers 1
```

When `policy_type=smolvla` is selected, the GUI/bridge passes
`--policy.type=smolvla --policy.path=lerobot/smolvla_base`. Default train shape:
`batch_size=8`, `steps=20000`, `num_workers=4`, `policy.n_obs_steps=1`,
`policy.chunk_size=50`, and `policy.n_action_steps=50`. The bridge/GUI seed
the SmolVLA fine-tuning flags `--policy.freeze_vision_encoder=true`,
`--policy.train_expert_only=true`, and `--policy.train_state_proj=true`.
SmolVLA rollout uses the generic LeRobot rollout path and intentionally omits
ACT temporal-ensemble flags.

Pi0.5 training uses local W&B offline logging by default. The GUI/bridge passes
`--wandb.enable=true --wandb.mode=offline` and `WANDB_MODE=offline`, so training
does not require a W&B cloud API key. Select `disabled` only when no W&B run
metadata should be created.

The LeRobot GUI can also start a local W&B Server dashboard from the Training
panel. Use the `WandB Local Server` controls to run
`conda run --no-capture-output -n lerobot-pi05-torch211 wandb server start
--port 8081 --no-daemon`, then keep `wandb.enable=true` and
select `wandb.mode=local server` in the GUI. The bridge maps that operator-facing
local mode to the W&B CLI's `--wandb.mode=online` and passes
`WANDB_BASE_URL=http://127.0.0.1:8081` to the LeRobot training subprocess.
Port `8081` is the project default because
port `8080` is commonly occupied by Docker services on the Spark workstation.
On the DGX Spark `aarch64` host, W&B Local currently uses an amd64 Docker image;
enable Docker binfmt/QEMU before first use:
`docker run --privileged --rm tonistiigi/binfmt --install amd64`.

Pi0.5 training uses `batch_size=16`, `num_workers=12`, `eval_freq=500`,
`log_freq=50`, and `save_freq=500` as the current GUI/bridge defaults. The
backend allows up to `num_workers=20` for faster local dataloader/video-decode
throughput. This matches the current `/lerobot` frontend defaults and bridge
normalization path; do not document `4` as the Pi0.5 GUI default unless the code
is changed again.
Pi0.5 training now runs in `lerobot-pi05-torch211` with `torch==2.11.0`, `torchvision==0.26.0`, and `torchcodec==0.13.0`; the bridge prefers `torchcodec` and falls back to `pyav` when the selected conda environment cannot import TorchCodec.

The bridge resolves `lerobot/pi05_base` to a compatible local snapshot under
`~/.cache/huggingface_pi05/hub/models--lerobot--pi05_base/snapshots` when one is
available. This avoids stale HF cache refs whose `policy_preprocessor.json` still
references the removed `relative_actions_processor` registry step.

For Pi0.5, live training datasets are converted to local LeRobot v3.0 copies under
`~/.cache/huggingface/lerobot/local-pi05-v30/`. The bridge also runs local
quantile-stat augmentation when `meta/stats.json` lacks `q01/q99`, because Pi0.5
uses QUANTILES normalization. This augmentation is local-only; Hub push/tag calls
are suppressed by the bridge.

The Pi0.5 worktree, conda env, datasets, model cache, and offline W&B run files
are not part of this Git repository.

## Retired CAE / CalculiX Context

FEM/CAE and Self-Evolution were retired from the active application on
2026-09-14. No solver or CAE bridge installation is required for the current
measurement-only Analysis path. Retained code and prior instructions are
historical material under `oldversion/2026-09-14-retired-computation/README.md` (non-distributed local-only historical material),
not optional features that can be enabled in the current runtime.

Use [Analysis Agent](../../system/agents/analysis_agent.md) for current operation.
Physical UTM data remains measured evidence; archived simulation output must not
be inserted into BO as a measured observation.

## Windows PyAutoGUI Bridge

Required when controlling Windows GUI/macros from the Equipment Agent:

- Use `Pyautogui_server_for_window/requirements-windows.txt` in the bridge's
  dedicated `.venv`. It installs PyAutoGUI, Pillow, OpenCV, pynput, pywinauto,
  pytesseract, and the release builder. `pynput` is required for demonstration
  recording; missing listeners fail closed instead of creating an empty
  successful recording.
- Image-first demonstration recording uses Pillow through PyAutoGUI to capture
  bounded target crops. Install `opencv-python` to use confidence-based image
  matching during replay.
- Full-session demonstration evidence targets 15 FPS as periodic JPEG
  frames plus event/boundary PNG files. Acquisition and encoding/storage run
  separately with bounded queues; overload and write errors mark evidence
  incomplete. Stop drains pending writes before finalizing. This uses Pillow
  dependency and does not require a video codec. Keep sufficient free space in
  `WINDOWS_PYAUTOGUI_RECORDING_DIR`; critical disk pressure finalizes an
  incomplete package instead of discarding frames already written.
- Linux Skill authoring uses Pillow to build 4x4 temporal storyboards. The
  selected shared LLM backend must advertise vision support for recordings that
  contain timeline frames. VLM analysis selects up to 128 source-linked frames,
  prioritizing actions and transitions; the full recording remains on disk.
  Omitted events or incomplete evidence require review. Overview images are
  retained for GUI/audit and are not resent during final synthesis.
  Windows does not need an LLM runtime or API key.
- Configure `WINDOWS_PYAUTOGUI_RECORDING_DIR` for persisted recordings and
  `WINDOWS_PYAUTOGUI_ATR_API_URL` for Linux-authoritative Skill lifecycle
  operations. Do not store AX4LAB API/model credentials on Windows.

- Windows PC on a reachable local network.
- Python launcher on Windows (`py`).
- Standalone installation on Windows (native verification and frozen wheelhouse
  remain outstanding):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\runtime\install\bootstrap_windows.ps1
```

Optional but recommended for UTM software that exposes Windows UI Automation selectors:

```powershell
py -m pip install pywinauto
```

When `pywinauto` is installed, UTM locators may use `locator_backend: uia` with `auto_id`, `title`/`name`, `control_type`, `class_name`, or `best_match`. The bridge tries UIA first, then falls back to PyAutoGUI image matching or explicit coordinates when configured.

New recordings use `atr.equipment_recording.v2` with image tracking enabled and
coordinate fallback disabled. Clicks record tight and contextual PNG targets;
drags record source and destination targets. Replay searches the images first
and returns `UI_LOCATOR_NOT_FOUND` with screen evidence instead of silently
clicking the old coordinate. Legacy v1 coordinate recordings remain readable.

Optional for OCR/text state checks used by `assert_text` and `wait_until_text`:

```powershell
py -m pip install pytesseract Pillow
```

`pytesseract` requires the Tesseract OCR executable on Windows. Without it, required text checks fail closed and the Equipment Agent will not promote the run to Analysis.

Run the installed bridge on Windows:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Programs\ATR\PyAutoGUIBridge\scripts\run_bridge.ps1"
```

Source package:

```text
Pyautogui_server_for_window/
```

Pair a new Windows bridge from the AX4LAB Lab Equipment Workspace with the
temporary four-digit code shown in the local Windows Console. The code is not
the runtime credential. After pairing, Windows and Linux persist a generated
internal key in protected local connection memory. Do not commit pairing state
or saved connection details:

```text
<windows-data-root>/artifacts/pairing.json
memory/windows_pyautogui_connection.json
```

## Retired Knowledge Graph Backend (Legacy Tooling)

Use the [Knowledge workspace](../../system/knowledge/wiki_memory.md), [Markdown operations](../../system/knowledge/markdown_memory_operations.ko.md) and [source library guide](../../system/knowledge/manual_rag_knowledge.ko.md) for current operation. The application retains JSON/JSONL records and curated Markdown. It does not need a Neo4j service, Graphify import or old relation synchronization. The optional `graph` dependencies and older maintenance tools do not establish an active runtime integration.

Never import credentials, private device or Worker settings, model caches, raw hardware logs or user-private content into a shared knowledge store. Review the [publication policy](../../system/knowledge/publication.md) before making records public.

## Local User Files and Generated Outputs

The local memory, runs, artifacts, outputs and user-file roots follow the installation's path bindings. A source folder with a similar name can contain tracked code. Keep generated data and installation-specific state outside published source, including named setup records, run recovery checkpoints, evidence manifests with private paths and device connection details.

Do not commit:

- `.env`
- LAN access codes, printer credentials and connection profiles
- Windows bridge tokens
- local device IPs
- generated STL/G-code/3MF files
- LeRobot checkpoints and datasets
- vLLM/Ollama/Hugging Face model caches
- virtual environments

## GitHub Clone Bootstrap Checklist

1. Install Git, Python 3.11+ and `uv`. Choose the [components](#choose-the-required-components) needed for this host.
2. From the outer root run `bash runtime/install/bootstrap_linux.sh --dry-run`. Review the plan and run without that switch. Include `--install-cli` only if the optional launcher is wanted.
3. Review `.env` and `installation.local.json`. Check the private store bindings and run `.venv/bin/python runtime/scripts/doctor.py --core-only`. Repeat diagnostics for each selected integration.
4. Start the server with `bash runtime/install/run_local.sh`. Register model endpoints and test each assigned role. See [CLI and GUI shortcuts](../cheatsheet.md).
5. Register only the selected printer, cameras, serial devices and Windows Worker. Review each role and the current experimental package. For a first rehearsal, verify all four Virtual Bridge device boundaries.
6. Check [Live](../gui/gui.md) and [Replay](../gui/run_replay.md) separately. Retain the setup version and original results with their run IDs.

## Version-Control Workflow Requirement

Use branches when the operator requests branch work or when a change is risky.
Keep `main` as the latest known-good version. Avoid unnecessary branch
proliferation for small, safe edits. See [GitHub version control](../../system/repository/github_version_control.md)
for the exact workflow.

## Long Training Stability Tools

For long LeRobot training, plan disk and memory capacity and inspect existing workload first. The passive monitor can capture one sample from the outer checkout.

```bash
.venv/bin/python runtime/scripts/training_stability_monitor.py --once
```

For ongoing collection, inspect `--interval-seconds`, `--train-log` and `--checkpoint-dir` using the monitor's `--help`. The monitor writes diagnostics. It does not control training or restart unrelated services. See [training stability](../../system/runtime/training_stability.md) for the earlier Pi0.5 incident and resume policy.

## ROS Specimen Pose Tracking

Optional dependencies for the D455F ROS one-shot pose-tracking integration.
This is not the current ActiveCam2D Vision default; see
[Vision Agent](../../system/agents/vision_agent.md) for the active observation path:

```bash
sudo apt install -y ros-jazzy-realsense2-camera ros-jazzy-cv-bridge ros-jazzy-image-transport python3-opencv python3-numpy
```

The Spark RealSense runtime should prefer the local RSUSB build when Python imports
`pyrealsense2` directly:

```bash
export PYTHONPATH="$HOME/librealsense-rsusb/build-rsusb-system/Release:$PYTHONPATH"
export LD_LIBRARY_PATH="$HOME/librealsense-rsusb/build-rsusb-system/Release:$LD_LIBRARY_PATH"
```

Build the local ROS package:

```bash
cd /path/to/AX4LAB/runtime/ros
colcon build --packages-select atr_specimen_pose_tracker
```

Live validation requires the D455F to enumerate as a USB3 RealSense device. If it is not visible to `rs-enumerate-devices` or appears only on a USB2/high-speed path, fix the physical cable/hub/port before using `vision.specimen_pose_snapshot` in live mode.

When that optional D455F ROS integration is selected, its topics use:

```text
/camera/d455f/color/image_raw
/camera/d455f/color/camera_info
/camera/d455f/aligned_depth_to_color/image_raw
```

If kernel logs show `xHCI host controller not responding, assume dead` for
`NVDA8000:00`, the D455F bus has died below ROS/librealsense. Stop the ROS node,
power-cycle/replug the camera or reboot before retrying; the software bridge can
only validate up to the live-camera boundary while the device is absent.
