# Check B601 workcell kinematics

Use a reviewed static workcell USDZ, its independently recorded SHA-256, the `data` object of a synthetic `b601.transfer` recording, the matching MoveIt package and its explicit removable gripper selection. Run inside the disconnected Python environment with OpenUSD, NumPy, SciPy and the selected `rebot_vr_mock` package available.

```bash
python -m experiments.disconnected_lab.workcell_replay "$SCENE" "$REVIEWED_SHA256" \
  "$RECORDED_TRANSFER" "$MOVEIT_PACKAGE" "$GRIPPER_CONFIG"
```

Success prints JSON with `scope=sampled_kinematics`, the scene and model hashes, jaw selection, and per-arm pose comparisons at the start, midpoint and end of each recorded trajectory. The command uses MoveIt’s existing trajectory sampler and forward kinematics. It poses the USD links on an anonymous session layer. A scene, source, tool or supported command mismatch exits with a nonzero status. Earlier recordings made with unmanaged grippers cannot certify this asset and should be kept with their original model revision.

Positions are metres and orientation errors are radians. The reference fixture is QM100T with nominal placement. Collision response, insertion, physical calibration and measured tracking require separate evidence. No device service or simulator is needed for this check.

## Check the synthetic coupon against the platens

Append `--specimen-offset-mm 0 0 0` to the replay command to check the coupon at its authored pose. Supply three finite world offsets in millimetres to assess a hypothetical translation. The offset is applied to the calculation in memory. The scene and run record are read-only.

The optional result is under `fixture.static_fit`. At the reviewed pose its status is `nominal_seat`, with approximately 0 mm lower clearance and 20 mm upper clearance. Positive edge margins put the entire footprint inside both contact outlines. A negative margin indicates overhang. Negative vertical clearance indicates extension past the corresponding plane when the footprint is inside both outlines. The status distinguishes intersection, lift, upper contact and positions wholly outside the gap.

This check compares the USD contact markers and enabled Fixed/Crosshead collision meshes to the selected MoveIt QM100T source. It requires a horizontal synthetic cube footprint and complete, convex, triangulated contact faces. The 0.001 mm tolerance accounts for numerical representation. It does not express a fabrication tolerance. The result describes the two opposed planes at one pose. Robot-path collisions, friction, settling, retention and actual QM 100TE placement still require independent evidence.

## Inspect a wrist-camera observation clip

In the disconnected manipulation workspace (`/lerobot`), open the completed **B601 transfer** in the run trace and choose **Inspect synchronized workcell observations**. The link carries the original stage, route digest and stage receipt hash to `GET /api/runs/{run_id}/disconnected-lab/workcell-observations`. Inspection is read-only and available on the current approved Test-mode run once the transfer outcome is known.

The reader requires the reviewed USDZ in `AX4LAB_B601_SCENE`, its independently recorded SHA-256 in `AX4LAB_B601_SCENE_SHA256`, and the selected jaws in `AX4LAB_B601_GRIPPER_CONFIG`. It uses the same MoveIt package and OpenUSD environment as the replay, plus local FFprobe. An evidence producer supplies three regular files in the run's `disconnected_lab/b601_capture/` directory.

| File | Required evidence |
|---|---|
| `capture.json` | The v1 clip schema binds the original run, specimen, cycle, stage, route, receipt, scene and URDF. Record the producer, seed, wrist optical frame, intrinsics in pixels and an ordered pose for each presentation timestamp. See the [clip schema](observation_media.py) and [minimal fixture](../../tests/unit/test_b601_offline_artifacts.py). |
| `rgb.mp4` | H.264 color video. |
| `depth.mp4` | Registered depth visualization from the same optical frame and clock. Metric depth requires a separate source artifact. |

Each track may contain 1–120 frames, up to 1920 × 1080 and 8 MiB. Both tracks start at trajectory time zero. Timestamps are in nanoseconds. Matrices are row-major, act on column vectors and map ROS optical coordinates (right, down, forward) to the metre-based world frame. The response includes the joint state and optical pose at each decoded presentation time, original receipt and media links, and the exact USDZ and both articulation roots for Sim and Lab. The Cosmos input section contains the two video references. It does not certify their pixel content or the declared intrinsics.

A missing clip returns 404, a stale transfer or mismatched observation returns 409, and missing scene configuration or a reader dependency returns 503. Reopen the original stage and inspect the referenced evidence. A successful fixture response identifies `synthetic_fixture` and records renderer execution as unverified.

The shared asset and separate conditional-video handoff follow NVIDIA's [URDF importer](https://docs.isaacsim.omniverse.nvidia.com/latest/importer_exporter/ext_isaacsim_asset_importer_urdf.html), [Isaac Lab articulation configuration](https://isaac-sim.github.io/IsaacLab/main/source/api/lab/isaaclab.assets.html) and [CosmosWriter RGB and depth example](https://docs.isaacsim.omniverse.nvidia.com/latest/replicator_tutorials/tutorial_replicator_cosmos.html).
