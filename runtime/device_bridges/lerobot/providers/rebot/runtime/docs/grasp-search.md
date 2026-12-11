# 왼팔 D405 영역 탐색·GraspNet 후보 확인

## 2026-12-02 필요한 모델 자동 로딩

MTC·GUI·API에서 파지 작업을 시작하면 필요한 모델이 없는 경우 `MODEL_LOADING` 상태로 준비한 뒤 기존 촬영·계획·실행 경로로 이어진다. GraspNet은 GraspNet만, YOLO OBB는 YOLO만, YOLO+FoundationPose는 두 모델 중 빠진 것만 로딩한다. 이미 로딩한 모델은 같은 프로세스를 재사용한다. 모터가 움직이거나 카메라를 사용하기 전에 준비하며, 로딩 실패는 실제 모델 오류를 표시하고 중지 요청 뒤에는 동작으로 넘어가지 않는다. HOME·시편을 쥔 상태의 이송·프린터 관측 위치 계획에는 불필요한 모델 로딩을 추가하지 않는다.

시작 시 사전 로딩과 개별 로드·언로드 API는 유지한다. 중단 복구가 필요한 유휴 상태에서도 모델 로딩 자체는 가능하며, 모델을 로딩했다고 모터 복구 상태를 해제하지 않는다.

## 2026-12-02 RViz 점군 표시 변경

현재 RViz에는 D405의 분리된 시편 점군과 D555의 실시간 시편 점군만 표시한다. 배경 점군은 Marker 생성·전송 및 표시 변경 비교용 JSON에서 제외한다. 시편 마스크가 없는 촬영은 점군을 표시하지 않고, 파지한 시편의 TCP 추종 표시는 유지한다. 원본 촬영·추론·충돌 계산용 데이터와 저장 파일은 그대로 유지한다. 아래 배경 점군 표시 설명은 이전 구현 기록이다.

## 범위와 배치

900×900 mm 테이블의 가로 중앙에 300×300 mm 영역을 둔다. **앞쪽 끝에서 영역 가까운 변까지 200 mm**이다. `world`에서 +X는 테이블 안쪽, +Y는 테이블 왼쪽이다. 영역 중심 `(0.35,0,0)m`, X 범위 0.20–0.50m, Y 범위 −0.15–+0.15m. 회전·이동 시 전체 영역이 테이블 위에 있어야 한다.

왼팔 카메라 `262622274935`만 사용한다. 오른팔은 정지한다. 현재 단계는 **관찰 이동 → 정지 RGB-D 촬영 → 빨간 시편 검출 → GraspNet 후보 표시**이며 집기/집게 동작은 구현하지 않는다. 검은 윗면 판별도 아직 자동화하지 않았다. 카메라 외부 파라미터는 Seeed 마운트 CAD 값이며 hand-eye 실측 보정 전이다.

## 화면 구성

기존 `.runtime/planning/planning.rviz`를 복제해 패널·시점·MotionPlanning 설정을 그대로 유지하고, 탐색 영역 InteractiveMarkers와 후보 MarkerArray만 추가했다. 3D 화면의 영역 설명·상태 문구·후보 라벨은 표시하지 않는다. 상태는 우클릭 메뉴와 `rebot-grasp status`로 확인한다. 기존 Planning RViz 파라미터를 재사용하며 원본 창이 닫혀 있으면 실행 중인 MoveGroup의 공통 로봇 파라미터를 사용한다.

## 시작과 사용

기존 물리 MoveIt planning 세션이 실행되고 피드백이 정상인 상태에서:

```bash
# 탐색 노드만 시작. 모터 ON/OFF·리셋·이동 없음
rebot-grasp start
# 영역과 현재 실물 자세를 보여주는 별도 RViz
rebot-grasp rviz
# 현재 상태와 저장된 결과
rebot-grasp status
# 탐색 노드·검색 RViz만 종료. 기존 planning 세션은 유지
rebot-grasp stop
```

RViz 상단 **Interact**를 선택한다. 반투명 영역의 화살표로 XY 이동, 원으로 회전한다. 영역 우클릭 메뉴:

1. `Save region`: `config/search-region.json` 저장. 다음 시작 시 복원.
2. `Preview observation paths (NO MOTION)`: 중앙과 4개 분할 중심, 높이 250mm에서 영역 중앙의 높이 35mm 지점을 바라보는 중앙·사선 카메라 자세 5개를 계산. 도달 가능한 지점은 녹색, 불가능한 지점은 적색, TCP 경로는 하늘색. 각 경로는 현재 자세에서의 독립 미리보기다.
3. `Start search (LEFT ARM MOVES)`: **이 메뉴에서만 실제 왼팔 이동**. 5분 이내 미리보기와 동일한 영역·관절 상태가 필요하다. 매 이동 직전 실제 현재 상태에서 OMPL로 재계획하며 MoveGroup `left_arm`만 실행한다. 속도·가속도 배율 0.15. 도달 불가 지점은 제외한다.
4. `Stop search / retain HOLD`: 진행 중 action을 취소하고 이동 중이면 기존 `/hardware/hold` 요청. 토크 OFF·오류 리셋은 보내지 않는다. 이동 중 중단/오류는 복구 필요 상태로 남으며 자동 재시작하지 않는다.
5. `Capture current pose (NO MOTION)`: 정상 정지 상태에서 현재 왼팔 카메라만 촬영한다.

시편을 처음 찾아도 남은 도달 가능 관찰 위치를 계속 촬영한다. 각 촬영 시 실측 관절 FK와 카메라 CAD 변환으로 world 좌표에 점군을 합친 뒤, 합친 데이터로 GraspNet 추론을 한 번 수행한다. 시편은 0.8mm voxel, 배경은 8mm voxel로 표시하고 최대 10개 집기 후보를 겹쳐 보여준다. 이 간격은 표시용이며 추론·충돌검사에는 촬영된 전체 유효 깊이 점을 보존한다. 여러 시점 촬영 중 시편은 움직이지 않아야 한다. 후보 우클릭 `Plan pregrasp ONLY (NO EXECUTE)`는 80mm 후퇴한 접근 자세의 계획만 계산한다. 후보를 실행하는 메뉴는 없다. 카메라를 사용하는 다른 LeRobot/VR 세션과 동시에 실행하지 않는다. 탐색 중 다른 조작 소스의 실행도 하지 않는다. 전역 제어권 중재는 아직 없으며, 오른팔 위치 변화와 제어기 fault는 탐색을 중단시킨다.

## 구현과 재현 자료

- `tools/grasp_search.py`: ROS UI·서비스·MoveGroup 관찰 작업·촬영/추론 orchestration.
- `src/rebot_vr_mock/rebot_vr_mock/grasp_search.py`: 영역 검증·카메라 자세·RGB/깊이 타깃 필터·미리보기 유효성 검사.
- `tools/graspnet_infer.py --target-mask`: 선택된 시편 주변 50mm 문맥으로 추론하고, 충돌 필터는 원본 전체 점군으로 수행한다. 타깃 표면에서 20mm 이내 중심, 집게 폭 ≤80mm 후보만 남긴다. 인자 생략 시 기존 전체 점군 동작 유지.
- `tools/grasp_search_cli.py`: 호스트 ROS 노드와 기존 `rebot-planning` 컨테이너 안의 별도 RViz 관리. 물리 planning의 `/robot_description`, `/tf`는 `/hardware/joint_states` 기반이다.
- `.runtime/grasp-search/<날짜-ID>/`: `manifest.json`(설정·소스 해시), `events.jsonl`, `worker.log`, `view-N/color.png`, `rgbd.npz`, `metadata.json`, `target-mask.npy`, `detection.json`, `grasps.npy`, `result.json`.
- 서비스 `/grasp_search/save`, `/preview`, `/start`, `/stop`, `/capture`: `std_srvs/srv/Trigger`. 수락 응답은 작업 완료가 아니다. `/grasp_search/status` 또는 `status.json`의 최종 상태를 확인한다.
- 현재는 빨간 시편용 색상+유효 깊이+world ROI 필터다. 다른 색상/재질의 일반 물체 식별, 검은면 방향판별, 자동집기는 별도 구현이다.

GraspNet 런타임은 `work/graspnet-spike/venv`를 사용한다. baseline `280c215129f759ed8649cb4e89fc5dfee55f4f80`, API `eb57dd2092d8dbe05312a29c3d0c22f3226efbfc`, checkpoint SHA256 `60680087c61cba2b6791614fef1519071e294f6dcaf99b3f581bb95f7c51a868`. 체크포인트는 기존 미러 다운로드로 원저자 체크섬 대조 전이다. 신규 설치 시 기존 GraspNet 설치 문서의 GPU 확장 빌드가 선행돼야 한다.

호스트에 MoveIt 메시지가 없어서 이번 환경에서는 시스템 설치 대신 아래 Debian 패키지를 `work/grasp-search-ros/root`로 추출했다. CLI가 해당 Python/라이브러리 경로를 추가한다. `/opt/ros/jazzy`의 기존 기본 ROS 패키지는 필요하다.

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
mkdir -p work/grasp-search-ros
cd work/grasp-search-ros
apt download ros-jazzy-moveit-msgs=2.6.0-1noble.20260911.131705 \
  ros-jazzy-object-recognition-msgs=2.0.0-5noble.20260911.131310 \
  ros-jazzy-octomap-msgs=2.0.1-1noble.20260911.091118
for pkg in *.deb; do dpkg-deb -x "$pkg" root; done
```

## 검증 (2026-10-31)

영역·검출·후보 필터 7건, 왼팔 요청·시작 조건·중지·늦은 action 수락 처리 5건 테스트 통과. 실제 ROS 노드 시작, 영역 저장, MoveIt 계획 서비스, RViz 표시를 확인했다. 최초 미리보기에서 5개 중 3개 관찰 자세가 도달 가능했다. 실물 관찰 이동과 새 장면의 촬영→추론 전체 흐름은 아직 실행하지 않았다. 기존 모터 제어기에 `left: Stale hold loop/feedback` 및 HOLD가 관측돼 실제 Start는 정상 복구 후 진행해야 한다.

### 실물 확인 추가 (2026-10-31)

토크 OFF 없이 14개 모터의 fresh RUNNING/fault-free 상태와 기존 HOLD 목표·지지 토크를 확인해 timing latch를 복구했다. 사용자가 옮긴 영역 중심 `(0.51932472,0,0)m`으로 왼팔 첫 관찰 위치 실행 성공(MoveGroup status 4, code 1). 도착 직후 tracking 상태 갱신 전에 settle 검사가 실패하는 문제를 발견해, tracking 종료를 기다린 뒤 정지 안정성을 검사하도록 수정했다. 해당 회귀 테스트를 포함한 제어 테스트 6건 통과. 이후 현재 위치에서 별도 Capture를 실행해 시편 검출 3115 pixel, GraspNet 필터 후 16개 후보, RViz 상위 10개 표시를 확인했다. 이동→촬영을 수정 후 한 번에 재실행한 것은 아니며 다중 관찰 위치 순회는 아직 실물 검증 전이다.

결과: `.runtime/grasp-search/20261031-025219-ece9cb/view-0/`. 최종 모터 fault/side_errors 없음, 양팔 tracking=false, 토크 ON 유지. 실제 집기·검은면 판별은 수행하지 않았다.

### 다중 시점 점군과 S2 Kd (2026-10-31 후속)

`grasp_fusion.py`는 촬영별 실제 관절 FK로 좌표 변환하고 색상 voxel 평균으로 중복점을 합친다. ICP나 표면 메쉬 생성은 하지 않는다. 사선 촬영으로 보이는 표면은 늘어나지만, 밑면·깊이 미수신 부분을 생성하지 않는다. hand-eye 미보정 상태라 정렬 오차는 남을 수 있다. `fused/world-cloud.npz`는 표시용, `fused/rgbd.npz`는 마지막 카메라 좌표로 표현한 전체 유효 깊이 통합 데이터, `fused/metadata.json`에 원본 촬영 폴더와 voxel 설정을 저장한다.

`--replay-capture <저장된 view 폴더> [...]`는 카메라·모터 접근 없이 저장 데이터 표시와 추론만 재실행한다. 같은 사진을 여러 시점 촬영 증거로 취급하지 않는다. 단위/제어 테스트 17건 통과. 실제 한 장 재생에서 시편 표시점 1754개, 배경 2045개와 후보 표시를 확인했다. 다중 시점 실물 순회·정렬 정밀도 검증은 아직 수행하지 않았다.

사용자 지지 확인 후 양팔 OFF→리셋→제어기 재시작→HOLD ON 복구. 물리 planning 모드의 양팔 S2 Kd를 20에서 15로 변경했고 Kp 150은 유지했다. S1 및 VR 기본 게인은 변경하지 않았다.

### 탐색 실패 후 수동 Planning 복귀 (2026-10-31)

MoveGroup이 이미 종료된 결과를 반환했는데도 검색 노드가 `moving=True`를 유지해 전역 HOLD를 요청하던 문제를 수정했다. 종료 결과 수신 뒤 최대 1초 동안 fresh 피드백, fault 없음, enabled/gravity-ready, 양팔 tracking=false 및 오른팔 정지 상태를 확인하면 이동 종료로 처리한다. 목표 도착 오차 초과는 탐색 FAILED로 남기되 수동 Planning 실행을 잠그지 않는다. 종료 확인 실패, 실제 fault, 명시적 Stop에는 기존 HOLD 경로를 유지한다. 도착 허용오차 0.01rad는 변경하지 않았다.

회귀 테스트 8건 통과. 기존 잠금은 정상 정지 상태 확인 후 rearm으로 해제했고, 토크 OFF·이동 명령은 보내지 않았다. 실제 복귀 이동은 사용자가 RViz에서 새 Plan/Execute로 수행한다.


### 도달 가능한 관측 자세 선택 (2026-10-31)

기존에는 높이 0.25m와 카메라 회전을 고정한 5개 자세를 만들었으므로 일부 방향에서 유효한 목표 관절 자세를 얻지 못했다. 이제 Preview는 각 관측 방향마다 시편을 바라보는 광축을 유지하고 광축 회전 0/±90/180/±45도, 높이 0.25/0.30/0.20m, 마지막으로 수평 반경 65% 후보를 순서대로 검사한다(방향당 최대 24개). 기존 MoveIt 관절 제한·충돌 검사와 계획이 성공한 첫 자세를 저장한다.

화살표는 성공한 자세만 표시하고, Start는 저장된 TCP 목표를 사용하여 현재 자세에서 다시 계획한다. 영역 수정 시 승인은 무효화된다. 후보가 모두 실패한 방향은 생략하며 5개 성공을 보장하지 않는다. 실제 이동 성공과 Preview 계획 성공은 별개다. 현재 영역 중심 (0.345924, -0.021108)m에서 무동작 Preview 5/5 성공을 확인했다.

### 단일 스캔 실제 집기 (2026-10-31, 구현/검증 중)

`/grasp_search/pick_plan`은 지정 ROI 중심의 도달 가능한 관측 자세로 **실제 왼팔을 이동**하고 RGB-D를 한 번 촬영한다. GraspNet 후보 생성 뒤 실측 타깃의 3mm 여유 bounding box를 PlanningScene에 넣고, 사전 접근(8cm), 충돌 검사 Cartesian 접근, 5cm 수직 상승의 계획 가능성을 검사한다. 집게는 이 모드에서 작동하지 않는다.

`/grasp_search/pick`은 같은 순서 뒤 기존 모터 소유자의 `/hardware/planning_gripper/left` SetBool 서비스로 열림(true)/닫힘(false)을 요청한다. CAN 연결을 추가하지 않는다. 기존 GripperSession 임피던스·토크 한도를 그대로 쓰며, 관절 목표와 좌우 매핑은 바꾸지 않는다. 실제 접근 뒤 새 접촉 추정 이벤트가 있어야 물체를 left_tcp에 attach하고 충돌 검사한 5cm 상승을 실행한다. 접촉 추정은 힘 센서 측정이나 파지 성공 보장이 아니므로 결과를 직접 확인해야 한다. 빈 닫힘·서비스 오류·미완성 경로이면 상승하지 않는다. 완료 후 집게 지지를 유지하고 자동으로 열지 않는다.

현재 명목 CAD 카메라 외부 파라미터를 사용하며 hand-eye 보정은 아직 없다. 실측하지 못한 물체 뒷면은 복원하지 않는다. 이 기능은 실제 검증 결과와 함께 사용해야 하며, 검증 완료 전 무인 자동 반복용이 아니다. ROI 조작과 이전 다중 시점 Start search는 별도로 유지한다.

집게 실측 동기화: 실제 집게가 열린/접촉한 뒤 `/left_gripper_controller/follow_joint_trajectory`로 **가상 손가락 형상만** 실측 벌어짐에 맞춘다. 이 동안 팔 실행 승인은 없으며 실제 집게는 기존 motor owner의 독립된 planning gripper 목표를 유지한다. Cartesian 요청에도 실측 손가락 값을 넣어 이전 닫힘 형상으로 충돌 검사하지 않는다.

추가 호스트 메시지 의존성: `ros-jazzy-control-msgs=5.10.0-1noble.20260911.125441` arm64. 기존 `work/grasp-search-ros/root`에 `dpkg-deb -x`로 추출하며 시스템 설치는 바꾸지 않았다. 기존 CLI의 PYTHONPATH/LD_LIBRARY_PATH를 그대로 쓴다.

검증: 관련 순수 로직 테스트 및 ROS 메시지/정지 계약 테스트 실행. 전체 pytest는 ROS launch 플러그인 `lark` 누락으로 시작하지 못했으며, 플러그인 자동 로드를 끈 재시도도 `test_gravity_model.py`의 `/opt/ros/jazzy/.../pinocchio` 네이티브 모듈 import 시 segfault로 수집이 중단됐다. 전체 테스트 통과로 보고하지 않는다.

Cartesian 시작 상태는 `/hardware/accepted_targets`의 250ms 이내 최신 팔 유지 명령값으로 구성한다. MoveIt 장면의 실측 팔 자세를 그대로 시작값으로 쓰면 MIT 정적 오차 때문에 기존 실행기의 정확한 시작 일치 검사에서 거부되므로, 기존 일반 Planning과 같은 명령 기준을 사용한다. 집게 충돌 형상만 실제 벌어짐을 사용한다.

실물 시험에서 접근/닫힘까지 실행됐으나 빈 닫힘으로 상승이 중지됐다. 원인은 기존 `grasp_geometry.grasp_targets`가 GraspNet translation을 RS TCP로 직접 취급하고 depth를 누락한 것. GraspNet API `plot_gripper_pro_max`는 손가락 끝을 local X=depth에 놓지만 공식 RS 손가락 STL의 TCP 좌표 최대 X는 약 0이다. 따라서 TCP 목표는 `world_camera @ [R, translation + R[:,0]*depth]`로 변경했다. 기존 40mm-depth 후보는 변환 후 테이블 아래로 들어갈 수 있으므로 새 목표로 충돌 검사를 다시 통과해야 한다. 임의 위치 오프셋이나 허용오차 확대로 보정하지 않는다.

### Pick closing contact estimate

Pick accepts the existing fresh contact event, or fresh healthy closing feedback with a nonempty raw opening (>0.15 rad) stable within 0.03 rad for 0.5 s. Duplicate timestamps, feedback gaps >0.5 s, full closure and motor faults cannot satisfy this fallback. This is an obstruction estimate, not measured contact force or proof of a secure grasp; real pick/lift validation remains pending. No torque/gain changes.

### Attached specimen / resume lift
Attachment already removes the specimen from the MoveIt world: do not send a duplicate REMOVE in the same diff. The prior combined request could attach successfully but return failure on the subsequent REMOVE. After this specific failure, `Resume held pick: lift 5cm (LEFT ARM)` checks healthy idle feedback, a nonempty gripper opening, and exactly one specimen attached to left_tcp, then collision-plans a 5cm vertical lift from current feedback. It sends no open/close command. Use only after visually confirming the specimen is still held. No automatic retry.

### Specimen right-click reset
Right-click the translucent specimen overlay and choose `Reset specimen`. The action detaches only `grasp_search_specimen`, then removes that world object in a separate scene update, and clears its cloud/candidates. Other objects and the ROI remain. It sends no motor, gripper or torque commands. Reset is rejected while search or physical arm tracking is active. The overlay is reconstructed from the current MoveIt scene after a search-worker restart.

### Attached specimen point-cloud display
The purple box is a collision bounding box, not a reconstructed specimen mesh. Previously the captured specimen cloud and grasp candidates stayed at the scan location after attachment. The display now subtracts the original target AABB center and transforms target points with the attached collision object pose into its link frame; frame-locked markers follow `left_tcp`. Background points remain in world coordinates, and stale grasp candidates are hidden after attachment. Collision and Reset overlays use alpha 0.06 without changing collision geometry. The last cloud is cached in `.runtime/grasp-search/visualization-cloud.npz` for search-worker restarts and deleted by Reset specimen. This is a rigid display of observed surfaces, not a new scan or reconstruction of hidden surfaces. Motor control and torque behavior are unchanged.

Verification: two pure coordinate-transform tests passed; live markers reported 2,060 specimen points in `left_tcp` with frame locking, 2,148 background points in `world`, and no stale grasp markers. No physical motion was commanded for this verification.

### Denser specimen display (2026-10-31)
Display fusion now uses 0.4mm target voxels (previously 0.8mm) and 0.6mm RViz point size (previously 1.2mm). Background voxels remain 8mm with 4mm display points. Capture remains 640×480 and GraspNet still receives raw captured points, independently of display decimation. New scans use the denser display; Reset specimens are not restored. No motor/control changes.

### Idle visualization updates (2026-11-11)

`tools/grasp_search.py::Search._publish()` previously rebuilt and sent a
`DELETEALL` plus the complete point cloud every status tick, even with no new
scan. A live sample contained 543,917 bytes per unchanged marker update. Stopping
the worker also removed its search and Go Home services, so that is not the
normal operating solution.

The worker now sends its status heartbeat as before, then compares the visual
content with the last successfully published content. If nothing changed, it
skips marker construction, deletion and publication. New scans, coordinate or
color edits, target masks, attachment frames, preview paths and selected grasp
candidates still update the display. Content comparison includes in-place edits;
it does not rely on Python object identity. A failed publish is not cached and
can be retried. The comparison itself still runs on the status timer.

The existing transient-local publisher retains the last complete scene for a
new or reconnected RViz subscriber. Attached specimen markers remain frame-locked
and follow TF without resending their points. This changes only visualization;
it does not alter collision geometry, motion planning, motor commands or torque.

Verification: 12 new idle/change/retry tests pass; 54 related tests pass.
`test_late_accepted_goal_canceled` in `test_grasp_search_control.py` also fails on
the saved pre-change code because its test node lacks `stop_event`; that existing
fixture failure is recorded separately. In the live 5-second check, unchanged
cloud updates were **0**, a late subscriber received **1** retained scene, status
messages continued (**9**), and both-arm Go Home plus left/right scan services
were present. Only the search worker was started; RViz, MoveIt and the motor owner
were not restarted. No motion was commanded for this check. Evidence is in
`work/cloud-idle-20261111/`.

### 작업면 선택과 GraspNet MTC 계획

RViz에서 탐색영역을 우클릭해 **Search surface**를 열거나 `rebot-grasp surface 이름`으로 손목 촬영과 파지 계획의 기준면을 선택한다. `rebot-grasp surfaces`는 선택 상태와 현재 사용할 수 있는 표면을 보여준다.

| 이름 | 탐색 범위 |
| --- | --- |
| `table` | UTM 쪽 끝선부터 뒤쪽 칸막이까지 노출된 나무 상판 |
| `utm_platen` | 하부 플래튼 Ø148 mm 위, 상부 플래튼까지의 간격 반영 |
| `scale_pan` | 저울 짐판 Ø130 mm 위 |
| `printer_left`, `printer_right` | 왼쪽·오른쪽 프린터의 256 × 256 mm 출력면 |
| `manual` | 테이블에서 직접 끌어 배치하는 기존 탐색영역 |

각 프린터는 저장된 배치 높이를 사용하고, D555가 베드 평면을 세 번 연속 확인하면 해당 프린터의 탐색 높이를 갱신한다. 베드를 옮긴 뒤 충돌 모델과 높이가 다르면 탐색기가 유휴 상태일 때 `rebot-grasp refresh-beds`로 관측된 높이를 배치에 저장하고 MoveIt의 반영을 확인할 수 있다. 표면이 바뀌면 새 위치에서 다시 촬영하고 계획한다.

- `rebot-grasp mtc-observe-plan --arm right`는 지정한 영역을 향하는 손목 카메라 자세를 계획한다. 목표 시편을 먼저 검출할 필요는 없다.
- `rebot-grasp mtc-pick-plan --arm right`는 현재 손목 RGB-D 영상에서 영역 안의 빨간 시편 하나를 검출한 뒤, GraspNet 후보마다 두 손가락 방향을 바꾼 자세까지 검사한다. 그리퍼를 연 시뮬레이션에서 사전 접근, 직선 접근, 시편을 부착한 50 mm 상승을 MTC로 계산한다. 관측과 파지 미리보기에는 최신 관절 상태가 필요하다.
- `rebot-grasp mtc-pick --arm right`는 실제 동작 명령이다. 계획된 관측 자세로 이동해 새 영상을 찍고, 선택한 목표 도달과 그리퍼 접촉이 확인된 뒤에 상승 경로를 다시 계획한다.

`rebot-grasp track`로 RViz에서 D555 시편 추적을 시작하고 `rebot-grasp track-stop`으로 종료한다. 시편을 움직이면 청록색 점들이 현재 위치를 표시한다. 추적기는 다섯 작업면을 동시에 검사한다. 각 표면에서 빨간 시편 하나를 구분할 수 있을 때 점군을 표시한다. UTM 간격을 확인할 수 없을 때는 고정된 하부 플래튼 윤곽만 표시한다. 목표 갱신율은 5 Hz이며 카메라의 테이블 좌표 변환은 상판 모서리와 깊이 평면으로 15초마다 다시 측정한다. 추적에는 작업환경의 `ax4lab-workcell/table_alignment.py`가 필요하며, 별도 설치 위치는 `AX4LAB_WORKCELL`로 지정할 수 있다. 추적 좌표는 표시 전용이다.

`rebot-grasp show-plan --capture <폴더>`는 한 촬영본의 RGB-D, 시편 마스크, 등록된 좌표 변환, 검증된 궤적을 함께 읽는다. 촬영 시각이 다르면 표시를 거부한다. 실시간 추적을 끄면 마지막 촬영본의 시편 점군을 볼 수 있다.
