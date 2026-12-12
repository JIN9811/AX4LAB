# Lightweight live workcell viewer

The Three.js workcell viewer displays the same URDF joints, official SRDF home,
meshes and table as MoveIt. It is an observation surface, with no device commands.

```bash
python3 tools/export_workcell_preview.py --output /path/to/preview-assets
python3 tools/workcell_preview.py --assets /path/to/preview-assets \
  --status-file /path/to/rs-observer/hardware-sink-status.json \
  --serial-base http://127.0.0.1:7861 --port 8878
```

The default generated asset folder is `.runtime/workcell-preview`. The existing
`work/rs-observer` status path is a workstation default; use `--status-file` on
other checkouts. Robot vendor meshes must already be installed as required by
the MoveIt setup. QM geometry, textures, Three.js and its MIT license are bundled;
no CDN or original photo folder is required. `--utm-source` optionally updates
an export from a canonical model folder. Source is under
`src/rebot_vr_mock/web/workcell/`. Starting the viewer with the default asset
directory refreshes the robot description from the current MoveIt model. It also
creates the bundled assets on first start. An explicitly selected non-default
directory stays a snapshot. To refresh the description on a running default
viewer, run the exporter and reload the page.

## Robot feedback

`GET /api/robot` reads the existing hardware owner's atomic status file. It
requires `controller_running=true`, the existing `operator_left_right_v2` side
schema, a timestamp no older than1.5s and no future timestamp. Each arm requires
all seven finite raw positions and no reported feedback error. The adapter calls
the existing `positions_to_joints` function: arm radians are preserved and the
canonical gripper value becomes the official finger travel in metres. It never
uses commanded targets or changes signs/zeros.

The browser polls independently at up to10Hz (the owner currently saves at4Hz).
Each missing/stale/invalid arm displays official home; the other arm can remain
live. Browser fetch failure and a local freshness watchdog also restore home.
Turning off **실시간 데이터 반영** changes only the rendered model. Opening this
page never enables motors, reads CAN directly, starts an observer or changes ROS.

## Serial feedback and calibration

The adapter forwards only GET requests for existing QM module profiles and their
`latest` snapshots at the explicitly configured loopback AX4LAB origin. It does
not use the separate QA service. Redirects, remote origins and hardware mutation
routes are excluded. The browser polls the selected profile at up to2Hz and
rechecks the profile list every5s; tabs pause reads while hidden.

Use the existing AX4LAB serial communication workspace to connect the QM100T.
The viewer selects the sole QM profile automatically, or lets the user choose
when there are multiple. A `profile_id` query from the AX4LAB module view takes
precedence over the previous browser selection; an invalid deep link never
silently selects another device. Load, DISP1 and DISP2 show existing decoded values.
Disconnected, stale, bad-checksum and invalid records cannot move the platen.
On disconnect the last/manual gap remains available; only the robot falls home.

**시리얼 위치 보정** accepts the selected displacement channel, the absolute
instrument reading and measured compression gap taken at the same reference
pose. Applying stores this mapping in browser-local storage for that profile:

`gap_mm = referenceGapMm - (abs(displacement_mm) - referenceAbsMm)`

Only finite values in mm with resulting gap0..740 are accepted. This is a model
range, not a machine motion limit. Out-of-range values are rejected, not clamped.
The 2026-11-30 workcell contact calibration sets |DISP2|=314.46 mm at a
367 mm compression gap. The lower and upper contacts are at table-relative
Z=85 mm and Z=452 mm at this reference pose.
`QM100T_REFERENCE` in `live-state.mjs` holds this display mapping. Existing
per-profile overrides, including explicit disabled calibration, take priority.
**실측 기준 복원** restores the installed mapping; **보정 해제** returns to manual
positioning. Opening/reconnecting never auto-zeros the reference. Calibration
affects only this display and sends no indicator zero/calibration commands.

## Verification and current connection status

Scoped Python tests cover freshness, invalid/partial data, gripper conversion,
profile ownership and read-only HTTP. A numeric URDF FK reference is compared to
the browser's actual Three.js articulation for home and nonzero joint poses.
Node tests cover home fallback and calibrated serial direction/validity.

Browser QA uses isolated synthetic endpoints at8888/8889, separate status files
and a QA profile. Verified: measured pose rendering, uncalibrated raw values,
calibration30mm, 10mm increase reducing gap to20mm, disconnect fallback and
reconnect. QA fixture data is never served on the user viewer at8878.

The real AX4LAB session was subsequently observed receiving valid DISP2=677.8 mm
frames. The default position mapping now consumes that channel instead of leaving
the reference unset. Robot feedback was still stopped/stale at verification, so
the arms remained at home. No physical process was restarted.

AX4LAB exposes the full viewer from **Device Bridge → Serial Communication Bridge
→ QM100T → 전체 모델 · 로봇 + UTM**. Its module-owned wrapper embeds port 8878 and
preserves the selected profile. The local viewer process must be running; the
entry page includes the startup command when it is unavailable.
