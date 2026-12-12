# SDD ledger — plan: docs/vr-moveit-plan.md

Scope 2026-10-09: User authorized implementation through pre-hardware validation only.

Ruling: Use a new isolated repository in outputs/rebot-vr-moveit on feat/mock-vr-moveit; there is no existing ROS implementation repository to branch from. Existing LeRobot and setup archive are untouched. Cost: integration into the archive is a later explicit operation.

Ruling: Build ROS dependencies in an unprivileged, device-free Docker container because host sudo requires authentication. No host network, device mappings, privileged mode or Docker socket in the container. Cost: native-host installation and headset network pairing remain distinct validation steps.

Ruling: Limit this release to mock ros2_control, shared dual model, Servo, input/clutch/supervisor, synthetic input and automated ROS integration. Physical SDK/gripper force implementation, real measurements, RGB-D acquisition and training export are deferred by the user's hardware boundary. Cost: this is not a hardware-ready driver.

Ruling: Package the closely coupled mock components in one ROS package with separate modules, rather than the six future packages in the roadmap. Cost: split packaging when adding a real driver; ROS topic contracts remain stable.

Pre-flight: model produces prefixed names for controllers and state; input mapper produces base-frame Twist targets for installed Jazzy Servo; supervisor owns the sole controller output topic, including hold on source expiry. Source timestamps are not replaced by receipt timestamps for freshness decisions.

Initial checkpoint before implementation: environment in progress; other tasks pending. See completed mock release below for final status.

## Completed mock release — 2026-10-09

The earlier task-status sentence is superseded by this record. Environment, model, control core, ROS wiring, synthetic integration and final code review are complete for the mock scope. Actual Quest pairing, real driver and dataset export remain unimplemented/unvalidated as described below.

### Scope rulings and implementation differences

- Existing root plan describes the eventual physical robot plus recording project. This release fulfills the executable pre-hardware path; it does not mark the full original roadmap complete.
- GenericSystem replaces the future joint_state_topic_hardware_interface + SDK adapter here. No mocked SDK calls are represented as real hardware support.
- Seeed's model is pinned; Docker apt versions are recorded but not a reproducible dated package mirror. Full dependency freezing is future packaging work.
- WebXR supplies the browser-side controller API. We wrote the small Jazzy bridge instead of installing the Humble Quest2ROS2 receiver candidate. Cost: actual Quest controller mapping, tracking/recenter and browser UX must still be tested on the headset. The page currently supplies inputs, not immersive robot video/rendering.
- One package combines the mock interfaces. Future package split remains possible without reusing this GenericSystem description as a hardware launch.
- Default controller/Servo target is 100 Hz. Cameras and VLA data are not synthesized into misleading fake episodes; their timestamp alignment and exporter remain roadmap work.
- ROS and LeRobot use different public units. No real sign/gearbox/TCP conversion has been validated by the mock run.

### Failures found and fixes

1. Jazzy MoveIt metapackage did not include Servo executable: added explicit `ros-jazzy-moveit-servo` dependency to Docker image.
2. Initial FCL self distance was 9.00068 mm between wrist and gripper; 10 mm warning threshold caused permanent deceleration. Measured actual mesh distances, kept collision enabled, chose 5 mm for this mock. This is not a physical clearance validation.
3. Both hands share `/vr/input`; depth 1 could discard left-hand input when the right-hand packet followed immediately. Changed ROS queues to depth 10 while preserving source timestamp expiry. Independent left/right live tests now pass.
4. Reviewer found stale TCP TF could be hidden by fresh joint messages. Added transform source-age check. A real stopped robot_state_publisher initially left TELEOP allowed (red); after fix it produces FAULT with still-fresh joint feedback (green).
5. Reviewer found Servo command receipt time extended the command lease and could admit an output generated before clutch engagement. Preserve source time and reject commands older than engagement. Four freshness regression cases pass.
6. Packaging accidentally included launch `__pycache__` data, breaking a subsequent symlink build. Excluded cache directories from package data; repeated build/start passed.
7. Optional WebXR node launched with ROS arguments while argparse expected application-only flags. Use rclpy argument removal; actual TLS endpoint through published Docker port serves the exact page.
8. WebSocket acceptance initially left its ros2-run child alive. Run the bridge directly in an isolated subprocess group, wait for ROS shutdown in its async loop, and terminate/reap it after verification.

### Final review

One fresh read-only review by `/root/review_vr_mock` covered the implementation through bf799d4. Findings: 0 critical, 2 important (TCP timestamp and Servo source timestamp). Both received targeted regression fixes and runtime re-verification. No second review loop.

Deferred review areas: actual motor SDK/CAN/force control, measured mounts/TCP, physical E-stop, camera alignment/export and real headset behavior. These require later implementation or hardware evidence, and are not covered by mock success.

### Verification evidence

- `python3 -m pytest -q`: 17 tests covering model contract, clutch/mapping/guard/state, and freshness regressions.
- Colcon symlink package build plus real ROS launch on ARM64 Jazzy.
- `tools/check_ros.py`: 16 named states, independent left/right motion, idle opposite arm, stale-input hold without automatic resumption, actual planning-scene box → Servo collision status → both-arm FAULT, obstacle removal/reset.
- `tools/check_tf_stall.py`: stop only the mock container's TF publisher while input and joint feedback remain active; both arms FAULT; publisher restored and reset.
- `tools/check_websocket.py`: authentication rejection/acceptance, clock exchange, actual ROS delivery, malformed input rejection; test server cleaned up.
- `evidence/https.txt`: certificate-verified HTTPS request through the optional published port. This uses an ephemeral localhost test certificate, not a Quest deployment certificate.
- RViz launches on the host X11 display using software OpenGL 4.5. A physical headset and visual axis assessment were not substituted by that launch check.
- Exact live metrics and versions: `evidence/ros-acceptance.json`, `tf-stall.json`, `websocket.json`, `runtime-versions.txt`.

Known runtime limits: no real-time scheduling privileges/kernel guarantee; no Octomap camera plugins; no configured MoveIt trajectory execution; an occasional move_group shutdown segfault was observed in the apt runtime. The normal mock checks do not validate contact dynamics or long-duration hardware operation.

No host sudo password was used, stored in project files or embedded in commands. No changes were made to the existing LeRobot source, Conda environment, CAN network, RealSense devices or router. The repo remains local on feat/mock-vr-moveit; no remote publication was performed.

Test harness correction: wait up to 10 seconds for DDS discovery before the TF fault injection, rather than assuming the first status arrives within 0.5 seconds. Runtime freshness limits were not relaxed.

## Table layout update — 2026-10-11

User confirmed a 900 × 900 × 50 mm tabletop, both base outer edges flush with near corners, arms facing each other. Implemented fixed visual/collision table and mounts at (0.10,±0.38,0) m with yaw ∓90°. Only fixed base/table contacts are excluded. Old ready posture produced cross-gripper contacts; changed mock joint2 initial position 1.2→0.9 rad and verified collision-free readiness. See docs/table-layout.md for paths, before/after and remaining measurement boundaries.

Fresh verification: 20 pure tests passed, actual MoveIt rejected table-penetrating candidate states on both sides, full existing live ROS/TF/WebSocket acceptance passed, runner exited 0. Updated RViz is running in HOLD with no physical devices.

## Servo integration corrections — 2026-10-11

Following the user's request to reference working GitHub implementations, compared the installed MoveIt 2.12.4 ServoNode/common trajectory code, Franka Quest teleoperation, and XRoboToolkit coordinate conventions. Fixed the local supervisor's code-4 deceleration → FAULT misclassification, oldest-point-only trajectory reconstruction, and missing world → facing-arm-base input transform. Kept installed MoveIt and XRoboToolkit; no physical backend or network settings changed. Exact references, paths, before/after and limitations are in `docs/moveit-servo-integration.md`.

Fresh checks: 55 unit tests; 30-second simultaneous dual-arm local-base and WebXR/world tracking trials; full timed trajectories and velocities preserved; independent arm movement, expired input hold, and actual obstacle → code 5 stop. The synthetic tracking evidence does not certify continuous real-headset streaming; that remains a separate user trial.

## Host receive clock for XR freshness — 2026-10-11

User required reuse of established implementations instead of repeated USB clock calibration. Adopted the source-update + host monotonic watchdog pattern in `jiaxuan0lin0/UR_ros2` commit `c788c92b0adaca7eadf5b3129500b3a9ff9945c7`, `src/teleop/teleop.py:_xr_is_fresh`, and its 0.2-second `XrConfig` default. Removed the adapter's fixed clock-offset file/CLI requirement and Quest-versus-PC absolute age gate. Preserved strictly increasing source nanoseconds as metadata, callback queue age, focus/disconnect/button barriers and collision/feedback guards. All input layers share the 200 ms constant; ROS stamps represent host reception, not Quest capture time.

Verification: 63 unit tests passed; live independent arm motion, idle opposite arm, input expiry/no auto-resume and real collision stop passed. A synthetic Quest clock one hour ahead traversed decoder → authenticated WebSocket → ROS while preserving original source metadata and host receipt age. No USB clock calibration, SDK replacement or router changes were made. Absolute pre-reception network latency and sensor capture-time synchronization remain distinct, unmeasured properties.

## Physical integration continuation — 2026-10-11

User authorized hardware integration after physical observation, then individual base30° tests. Both tests completed; corrected model mount assignment; user confirmed correspondence after can1 trial. Hardware observation resumes between trials.

Task3 continuation: implement current-measured-pose hold before connecting Quest targets. Ruling: preserve current direct Pinocchio relative-pose architecture; the original plan's Servo/JTC assumptions are superseded by the user's later request and docs/direct-pose-ik.md. Do not connect mock output to CAN by bypassing its mock-only guards. First physical enable check is can0's six arm motors only, with the gripper untouched. Full VR-to-CAN adapter, input expiry behavior, other-axis validation, and gripper integration remain outstanding.

Hold uses pinned Seeed MIT gains and raw ROS radians. Sub0.1° measured boundary offsets are preserved for holding the current pose; new target limits are not widened. Tests for measured startup pose, no gripper writes, drift rejection, partial-enable cleanup pass. Physical hold result remains pending until evidence is recorded.

## 2026-10-11 — 양팔/집게 연결 및 홈 접촉 탈출

오른팔 측정값 교차 적용으로 좌우 모델의 동일 동작을 확인했다. 재영점/가짜offset 없이 기존 link2/link5 접촉을 심화하지 않는 탈출 경로를 허용했다. 양팔과 집게 목표를 함께 검사하고 송신 직전 입력/IK 만료를 재검사한다. `tools/physical.py`와 `rebot-vr` 명령으로 전체 시작/정지/재시작을 묶었다. 세부 패치와 검증 범위는 `hardware-vr-dual.md`에 기록했다.

## 2026-10-11 — 기존 VR 출력 연결과 모터 오류 복구

사용자 지시에 따라 `387c6e2`의 VR 입력·상대좌표·Pinocchio IK·JTC 경로를 유지하고, `/joint_states`의 최종 관절값을 `tools/hardware_sink.py`에서 기존 `HoldSession`/`GripperSession`/MotorBridge 전송 경로에 연결했다. 입력 좌우 교환은 SDK WebSocket 어댑터에서 한 번만 수행한다. 실제 측정값은 `/hardware/joint_states`로 분리한다. RViz의 기존 `/joint_states`는 목표를 따라가는 가상 관절 상태이며, 실제 측정 상태라는 뜻이 아니다.

최초 활성화는 can1의 저장된 모터 고장 응답 때문에 실패했다. 실제 Type-2 CAN 응답 및 Type-21 상세 응답에서 모터 1–3은 `0x06`(저전압·드라이버 오류), 4–7은 `0x02`(드라이버 오류)를 확인했다. 당시 VBUS는 양팔 모두 약 48 V였다. `0x3022` 조회가 0이어도 실제 상태/고장 프레임은 오류를 보고했으므로 이 레지스터만으로 정상 판정하면 안 된다.

모터를 비활성화한 상태에서 제조사 Type-4 `Byte0=1` 명령(`MotorBridge.clear_error`)을 오류가 있던 모터에 한 번씩 보내고, 후속 정지 응답으로 14개 모터의 오류 0을 확인했다. 재활성화 후 양팔의 Run 상태와 측정 자세 유지 명령이 정상 확인됐다. 오류를 자동으로 무시하거나 반복 해제하는 로직은 추가하지 않았다. 최초 오류가 발생한 전기적 원인은 아직 입증하지 않았다. 원본 응답은 `evidence/motor-output-fault-recovery.json`, 복구 후 상태는 `evidence/motor-output-after-clear.json`에 보관한다.

제조사 오류 해제 API: https://github.com/RobStride/SampleProgram/blob/main/README.md

## 2026-10-11 — 사용자 요청: 운전 중 5° 추종 오차 정지 제거

`src/rebot_vr_mock/rebot_vr_mock/hardware_hold.py`의 `HoldSession.tick()`에서 목표·측정 각도 차이가 5°를 넘을 때 `Hold position tracking error`로 양팔을 비활성화하던 조건을 제거했다. 유한한 목표값은 각도 차이만으로 거부하거나 축소하지 않고 기존 MIT 전송에 전달한다. NaN/Inf 거부, 피드백/루프 만료, 모터 고장 확인, 입력 만료 처리 및 상위 목표 관절 범위 검사는 유지한다. 활성화 도중 예상치 못한 움직임을 확인하는 `start()`의 별도 5° 검사는 이번 운전 중 추종 오차 변경 대상이 아니다.

관련 테스트 19개 통과: 5° 이상 목표 차이의 전달, NaN/Inf 차단, 활성화/정지 처리, 출력 연결 및 그리퍼 동작 계약을 확인했다. 기존 VR/IK와 MIT 게인은 수정하지 않았다. 이는 오차 때문에 정지하는 정책의 변경이며, 실제 추종 성능 개선이나 하드웨어 추종 검증을 의미하지 않는다. 적용 프로세스는 실물 측정 자세에 가상 시작 상태를 맞춘 후 HOLD로 재시작한다.

## 2026-10-11 — 사고 후 일괄 토크 해제 제거

현재·이전 VR 경로, 실행기, 실물 일회성 시험 도구, 로컬 LeRobot B601 코드의 오류/정리/종료 경로를 수정했다. 전체 해제 및 자동 오류 삭제를 제거하고, 정상 피드백이 있는 모터의 HOLD 루프를 유지한다. 자세한 경로·변경 전후·검증 한계는 `torque-release-audit.md`에 기록했다. VR 124개 / LeRobot B601 50개 모의 테스트 통과. 원래 VR/IK 핵심 8개 파일은 `387c6e2`와 동일하다. 실물 재가동/시험 없이 이전 비활성 fault 프로세스를 종료한 상태다.

## 2026-10-11 — 수동 ON/OFF와 비공개 셋업 저장소 통합

`tools/hardware_sink.py`의 단일 출력 소유자에 팔별 ON/OFF 서비스를 추가했다. `rebot-vr torque on|off --arm left|right|both`로 호출하며 현재 측정 자세 HOLD, 명시적 OFF 후 자동 재활성화 차단, 고장 자동 삭제 없음이 계약이다. 전체 139개 모의 테스트 통과. 사고 후 실물 명령은 실행하지 않았다. 소스와 증거를 기존 비공개 setup 저장소의 `vr-moveit/`에 보관한다. 상세 문서는 `torque-commands.md`, `current-integration.md`를 따른다.

## 2026-10-11 — 회전-only TCP drift 수정

근사 IK가 혼합 오차 감소만으로 위치를 희생하던 문제를 재현하고, 위치 우선/nullspace 회전과 작업별 오차 검사로 수정했다. 양팔 원점 반복·회복, 48개 회전, VR→mock JTC step-response, Python 139개 검사를 통과했다. 상세 변경·공식과의 차이·남은 한계는 `rotation-ik.md`를 따른다. mock만 재시작했으며 실물 제어기/Quest bridge는 켜지 않았다.
