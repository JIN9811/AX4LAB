# AX4LAB · Workcell arrangement

기존 로봇 작업대·양팔·QM100T에 새 책상과 X2D 2대, **기존 CAS MWII PLUS-300 모델**, 두께5mm 폼보드를 배치한 가상 장면이다. 모니터는 포함하지 않는다.

통합 진입점·연결 명령·메모리·검증 범위: [환경 연결](docs/environment-connections.md).

## 실행 및 재정렬

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/server.py --port 8795
# 전체 배치: http://127.0.0.1:8795/
# 모델 목록: http://127.0.0.1:8795/library.html
# AX4LAB: http://127.0.0.1:7861/static/virtual-lab.html
```

1. 모델 클릭 또는 **요소** 목록에서 장비를 선택한다.
2. **재정렬**의 X/Y/Z(mm), RX/RY/RZ(°)를 입력한다. 선택 요소 끌어서 이동으로 XY 조정도 가능하다.
3. **받침면에 맞춤**은 현재 물체 최저점을 부모의 받침 높이에 맞춘다. **책상 겹침350mm**는 앞선을 X550mm에 맞추며 책상 방향을 −90°로 복원한다.
4. **배치 저장**으로 `layout.json`과 USD/URDF 위치를 함께 갱신한다. **저장값 복원**은 미저장 변경을 버리고 마지막 저장을 읽는다. **초기 위치**는 선택 요소 하나를 관측 초기값으로 되돌린다.

책상 자식인 프린터·저울·폼보드는 책상과 함께 이동한다. 화면의 입력은 월드 좌표이며 파일에는 부모 기준 좌표를 저장한다. 다른 창에서 저장한 배치를 오래된 화면이 덮어쓰지 못하게 revision/ETag를 검사한다. 이전 값은 `history/`에 보관한다.

이 서버는 로봇·프린터·UTM에 명령을 보내지 않는다. 실행 중인 MoveIt에는 저장된 장비 배치를 자동 반영한다. 실물 이동 명령은 생성하지 않는다. `exports/workcell.urdf`는 새 환경을 생성할 때 사용하는 통합 모델이며 현재 제어기·IK·토크 파라미터는 변경하지 않는다.

### Desk collision margin

The tabletop and front foamboard have 10 mm of additional collision clearance toward the robot bench (desk local −Y and foamboard local −X). The margin leaves the visible front edges and rear faces in place. MoveIt and the GPU planner share the straight edge and apron boxes.

### Printer desk height

The left fingertip contacted the top at world Z 207.65 mm on 2026-12-29. The assembled model extends the four legs by 11.4 mm and keeps the feet at Z −551.77 mm. The 18 mm top ends at Z 207.63 mm. The apron reaches its underside at Z 189.63 mm.

The D555 saw the white plane near Z 196.5 mm. The shared `equipment_offset_mm` of −11.4 mm relative to the raised top keeps the printer and scale origins at the original 748 mm local mounting height. This offset is already included in the layout transforms. The camera, wrist planner and placement routines consume these transforms directly. Registration uses the optical datum for the equipment, preserving individual trims and bed travel. This intentionally places the equipment bases within the raised desktop envelope. The bench and UTM remain independent.

## 배치 기준과 관측

월드 원점: 목재 작업대 UTM 쪽 끝선의 중앙·상면. +X는 UTM 반대편, +Y는 테이블 왼쪽, +Z는 위.

| 항목 | 적용 | 근거 |
|---|---|---|
| 작업대 | 기존900×900mm, 상면Z0, 바닥Z−565mm | 기존 workcell 설정, 높이는 사진 추정 |
| Printer desk | 1600 × 600 × 759.4 mm | 748 mm original height plus 11.4 mm at the legs |
| 책상 앞선 | X550mm | 900−사용자 겹침350 |
| Desk surface | Z 207.63 mm | 759.4 − 551.77 |
| 책상 중심Y | −300mm | D555 근방 모서리Y≈+500mm에서 폭1600 적용, 추정 |
| 프린터 | 양쪽 각1대, 전면 도어 제거, 개별 베드 높이 | 아래 D555 베드 보정 결과 |
| 저울 | 기존 모델 그대로, 최신 본체 좌표는 layout.json | 초기 관측 후 아래 D555 위치 갱신으로 보정 |
| Front apron | 5 × 900 × 189.4 mm | Fixed bottom edge and flush joint under the top |

D555 serial262522301213을 SDK로 직접 읽었다. 컬러896×504와 같은 프레임셋의 깊이·SDK XYZ를 저장했다. 목재 상면과 흰 상면의 평면 차이 약187.9mm, 목재 끝선 폭 약901.6mm. 모델 높이는 확인된 치수와 기존 작업대 기준을 유지하며 SDK 단일 시점의 수치를 정밀 실측으로 간주하지 않는다. `evidence/d555-measurement.json` 참조. 카메라 외부파라미터는 테이블 평면·수동 대응 끝선으로 추정했으며 완전한 hand-eye 보정이 아니다.

유리·반사면·가려진 면의 깊이는 불완전하다. 프린터와 책상의 XY 위치, 폼보드 외곽 높이/폭은 재정렬 가능한 초기값이다. 아래의 D555 위치 갱신은 버튼을 눌렀을 때 수행하는 지정 장비 재정렬이다. 실시간 추적이나 임의 물체 검색은 하지 않는다.

## 파일 / MoveIt / Isaac

- `layout.json`: 배치의 단일 원본. 변환은 오른손계, mm/degrees, 고정축 XYZ 회전(`Rz·Ry·Rx`).
- `exports/workcell.usda` + `exports/assets/`: Z-up/metres 전체 배치. 현재 양팔 홈과 장비 상태의 **정적 USD 스냅샷**이다. USD 파일 하나만 다른 디렉터리로 이동하면 안 된다.
- `exports/workcell.urdf` + `.srdf` + `exports/assets/`: 원래 양팔 관절·축·한계·그리퍼 모델과 SRDF를 유지한 통합 URDF. MoveIt 및 Isaac URDF importer에 사용할 수 있다. 하드웨어 제어 설정은 넣지 않았다.
- `exports/workcell_snapshot.urdf`: 단순 조회용 고정 스냅샷. 로봇 플래닝에는 위의 `workcell.urdf`를 사용한다.
- `exports/workcell.blend`: 요소별 편집 가능한 초기 배치. 배치 변경 후 아래 명령으로 재생성한다.
- 원본 X2D의 가동 헤드/베드/마개 모델은 `../bambu-x2d-combo-model`에 유지한다. 이 배치 편집기는 장비 내부 축을 제어하지 않는다.

Isaac에서 실제 물리 실행이나 실물 접근·충돌 여유를 검증한 상태는 아니다. 그 검증은 좌표 정합 후 별도로 수행해야 한다. URDF 리소스 경로와 관절 보존, USD 로딩/위치, 책상 치수, 기존 CAS 메시 동일성은 `verify.py`로 확인한다.

## 생성과 API

```bash
# 공통 메시/초기 배치 생성; 기존 layout.json은 덮어쓰지 않음
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/build.py
# 초기 리소스 생성 / 이후 위치만 내보내기
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/export.py --assets
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/export.py
# Blender 재생성
blender --background --factory-startup --threads 6 --python-exit-code 1 \
  --python outputs/ax4lab-workcell/build_blender.py
# 가상 점검
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/verify.py
```

서버·배치 내보내기는 `pip install -r requirements.txt`로 설치한 numpy/scipy/usd-core를 사용한다. 배포된 `exports/assets/robot_description/source.urdf`와 `.srdf`를 재사용하므로 좌표 저장에는 원본 로봇 작업공간이 필요 없다. 최초 전체 메시 재생성에는 원래 작업공간의 trimesh와 자산들이 필요하다. `build.py`는 설치된 원본 로봇/UTM/프린터/책상 자산에서 읽는다. ROS나 CAN은 열지 않는다. 내보내기 파일 자체는 소스 작업공간 없이 읽을 수 있다.

- `GET /api/layout` → `{layout, etag}`
- `GET /api/initial` → 관측 초기 배치
- `POST /api/layout` → `{layout, etag}`; 좌표만 변경 가능, 다른 asset/parent/id 치환은 거절. 성공 시 새 etag와 갱신 배치 반환.

API는 loopback 동일 출처 요청만 받는다. 새 실측 좌표를 가진 상위 시스템도 같은 API를 사용하여 가상 배치를 갱신할 수 있다. 서버는 모터 동작을 요청하지 않는다.

## D555 베드 Z 보정 (2026-11-29)

같은 RGB-D 촬영에서 책상 기준 평면과 프린터별 베드 평면을 추정하고, 책상 법선 방향 높이 차이를 사용한다. 카메라 optical Z를 월드 Z로 대입하지 않는다. RGB 영역 선택은 촬영 이미지를 보고 지정하며, native depth 점은 SDK depth→color extrinsic으로 변환한다. 각 프레임의 RANSAC/SVD 평면과 높이를 구한 뒤 중앙값을 사용한다.

| 프린터 | 책상/프린터 바닥 위 베드 표면 | 가상 `bed_down_mm` | 20회 높이 표준편차 |
|---|---:|---:|---:|
| 왼쪽 | 222.976 mm | 119.224 mm | 0.542 mm |
| 오른쪽 | 122.382 mm | 219.818 mm | 0.682 mm |

측정 상세: `evidence/bed-calibration.json`, 선택한 영역: `evidence/bed-regions.png`. 표준편차는 반복성이며 절대 정확도나 노즐–베드 간격 정확도를 보증하지 않는다. 기존 모델의 노즐 기준 높이 342.2mm는 간접 추정값이므로 이 작업은 **관측된 베드 표면의 가상 높이 보정**이다. 실제 프린터 펌웨어 Z-offset, 베드 레벨링, 모터에는 명령을 보내지 않는다. 모델 범위를 벗어나면 클램프하지 않고 적용을 거부한다.

보정 결과는 `layout.json`의 프린터별 `state.bed_down_mm`에 저장된다. 초기 자산은 `bed_down_mm=260`에서 구워졌으므로 `bed_z` 링크에 `(260-q)/1000`m 이동을 적용한다. 양쪽 프린터는 형상을 공유하지만 변환은 별개이며, 베드에 붙은 히터·캐리어·캘리브레이션 탭·충돌 형상도 함께 이동한다. 웹에서 프린터 선택 → **베드 높이**로 조정하고 **배치 저장**하면 USD 및 MoveIt용 URDF도 갱신된다. 이번 Blender 파일도 같은 높이로 갱신했다. 이후 웹 저장은 기존과 같이 USD/URDF를 갱신하며 `.blend`는 `build_blender.py`로 다시 생성한다.

재측정 명령 (작업공간 최상위에서 실행):

```bash
# 카메라만 읽는다. out은 새 폴더여야 하며 기존 촬영을 덮어쓰지 않는다.
OPENBLAS_NUM_THREADS=1 /home/jin/miniforge3/envs/lerobot/bin/python \
  outputs/ax4lab-workcell/capture_d555.py \
  --out work/bed-z-new --samples 20

# color.png를 보고 desk / printer_left / printer_right 영역을 지정한다.
# regions JSON은 각 키마다 [[ [x,y], [x,y], ... ], ...] 형태의 다각형 목록.
# 카메라·프린터가 움직였으면 기존 픽셀 영역을 그대로 재사용하지 않는다.
# --apply 없이 먼저 결과만 계산할 수 있다.
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/calibrate_beds.py \
  --capture work/bed-z-new \
  --regions work/bed-z-new/regions.json \
  --report outputs/ax4lab-workcell/evidence/bed-calibration.json \
  --apply --server http://127.0.0.1:8795
```

분석 Python에는 numpy, OpenCV가 필요하다. SDK 캡처는 pyrealsense2가 설치된 `lerobot` 환경을 사용한다. 카메라가 다른 프로그램에 점유됐으면 종료시키지 않고 캡처 오류를 반환한다. 적용은 기존 배치 API의 revision/etag 검사로 수행한다. 평면 내점 65% 이상, 유효 프레임 80% 이상(최소10), 표면과 기준면 각도 5° 이하, 프레임별 높이 표준편차 2mm 이하를 확인한다. 좁거나 가려진 면은 적용하지 않는다. 이 조건은 데이터 품질 검사이며 실제 치수 보증 기준은 아니다.

동작 검증: `python3 -m unittest discover -s outputs/ax4lab-workcell -p 'test_*.py'`. 실제 관측 적용 후 웹 독립 이동/재로드, USD·URDF의 베드 visual/collider 변환을 별도로 확인했다. 보고서는 `evidence/bed-*-verification.json`에 있다.

독립 10회 재촬영에서도 왼쪽222.411mm / 오른쪽122.478mm로, 적용된20회 측정 중앙값과 각각0.565mm /0.095mm 차이였다. 두 번째 캡처는 새 capture_d555.py 실행 점검이며 추가 적용하지 않았다.

## D555 저울·프린터 위치 갱신

재정렬에서 **D555 위치 갱신**은 선택한 저울/프린터 하나, **장비 3대**는 프린터 두 대와 저울을 새로 촬영한다. 미저장 수동 변경은 먼저 저장하거나 복원한다. 촬영 → 테이블 정합 → 장비 정합 → 배치 저장 → 웹 다시 읽기를 한 번에 수행한다. 관측된 책상 높이와 프린터 베드 높이도 함께 갱신한다. 본체 정합과 베드 측정은 별도로 판정하고, 실패한 항목만 이전 값을 유지한다.

카메라 변환은 매 촬영에서 다시 계산한다. 목재 상판 평면, 좌우 평행 외곽선(폭900mm), UTM 쪽 끝선을 사용한다. **평행한 좌우선만으로는 선을 따라 이동한 거리까지 결정되지 않으므로 끝선 또는 코너가 필요하다.** 높은 흰색 책상을 보고 +X 방향을 구분한다. 상판 양쪽과 끝선이 가려지거나 현재 두 책상 구조가 보이지 않으면 기존 좌표를 유지하고 실패 사유를 표시한다. 사진의 고정 픽셀 영역이나 지난 카메라 변환을 그대로 쓰지 않는다.

저울은 원형 짐판(지름130mm) 중심, 표시부의 긴 방향, 기존 본체 메시를 함께 사용한다. 원 하나로 yaw를 결정하지 않는다. 검은 액정으로 끊긴 파란 표시부는 같은 면의 영역끼리 합친다. 모델 외형과 실물 차이로 표면 정합이 회전을 틀지 않도록 관측한 짐판 중심과 표시부 방향을 제약으로 사용한다.

프린터는 보이는 하단 코너 하나와 연결된 두 변, 알려진 본체 크기로 위치를 구한다. 전체 외곽이 모두 보일 필요는 없다.

현재 지원은 책상 위 XY 위치·yaw, 관측 책상면 Z, 프린터별 베드 높이 갱신이다. 책상 부모 Z를 한 번 변경하므로 그 위 장비·폼보드도 함께 이동한다. roll/pitch는 수평 받침 조건을 유지한다. 기존 위치 부근에서 같은 장비를 찾으며, 크게 옮겼다면 수동 재정렬로 근처에 배치한 뒤 실행한다. 유리/반사면/가림, 기존 모델의 형상 오차, D555 깊이 오차가 남으므로 정합 잔차를 절대 치수 정확도로 해석하면 안 된다. 검증을 통과하여 저장한 장비 배치는 연결된 MoveIt의 충돌 물체로 갱신된다. 실물 이동 명령은 보내지 않는다.

구현 흐름과 조건은 `docs/d555-location-update.md`, 측정 근거는 `evidence/position-measurement.json`, 화면 동작은 `evidence/position-ui-verification.json`에 기록한다. 원본 동기 RGB-D와 로그는 `.position-jobs/<id>/`에 남기며 배포 ZIP에는 넣지 않는다.

API:

- `POST /api/position-update` — `{ "targets": ["scale"], "etag": "GET /api/layout에서 받은 값" }` → 202와 job. 대상은 `scale`, `printer_left`, `printer_right`.
- `GET /api/position-update/<id>` — 촬영/측정/저장 진행, 결과, 실패 사유.
- `GET /api/position-update` — 최근 작업. 서버 재시작으로 중단된 작업은 중단 상태로 표시한다.

측정 도중 다른 창이 배치를 저장했으면 덮어쓰지 않고 conflict를 반환한다. 개별 장비가 실패하면 그 장비는 이전 값을 유지하고, 통과한 장비만 저장하며 partial로 표시한다. 카메라/분석 작업은 시간 제한을 두어 무한 대기를 방지한다. SDK Python 경로와 D555 serial/IP는 `registration/config.json`에 있다.

```bash
# 기존 자산에서 정합용 점군 재생성 (일반 실행에는 불필요)
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/prepare_registration.py
# 저장된 RGB-D에 카메라 축 90° 회전을 적용한 정합 재현 검사
OPENBLAS_NUM_THREADS=1 python3 outputs/ax4lab-workcell/verify_camera_frame.py \
  --capture outputs/ax4lab-workcell/.position-jobs/JOB_ID/capture
```

90° 검사는 카메라 좌표 회전을 합성한 재현 검사이며 실물 카메라를 다른 위치로 옮긴 시험은 아니다. 임의 시점에서의 정확도를 검증했다는 뜻은 아니다.

저울 짐판 자체는 기존 모델의 받침면 위83mm를 유지한다. 반사로 짐판 깊이가 없을 때는 새로 관측한 책상면+이 모델 높이에 RGB 원 테두리를 투영하고 본체 깊이·LCD 방향으로 검증한다. 이 경우 `pan_height_measured=false`이며, 짐판 높이를 새로 실측한 것으로 표시하지 않는다.

### 2026-12-02 프린터 공통 형상 갱신

`python3 refresh_printer.py`는 공통 프린터 모델의 최신 `scene.json`에서 작업셀 시각·충돌 자산, 공유 USD/URDF, MoveIt 메시 캐시를 다시 만든다. 저장된 프린터 배치와 베드 높이를 유지하고 AMS 덮개는 닫힌 자세로 반영한다. 실행 중 MoveIt 환경 브리지는 새 캐시를 다시 읽어야 한다. 모터 제어기를 재시작할 필요는 없다. 사진·깊이 추정 한계는 `../bambu-x2d-combo-model/docs/2026-12-02-rgbd-model-update.md` 참조.

저울 정합은 기존 위치 갱신에서 저울만 선택하거나 `../rebot-vr-moveit/tools/workcell_scan.py --target scale --wait`로 별도 실행한다. 시편 이송·계량 동작에 스캔 이동을 포함하지 않는다.

### Virtual Lab monitor and replay

Open **Live → Virtual Lab** or **Virtual Lab → Monitor**. Select a station label to frame it and **Fit** to return. The active run supplies station reservations, progress and estimates. Printer percentages are tied to the station and print job and expire after 60 seconds. Replay follows recorded events on the current layout. It hides live readings and does not reconstruct joint trajectories. **Results** opens the corresponding step in Progress.

The read-only viewer uses a lossless local mesh cache. Run `python build_display.py` from this directory after updating existing assets. Normal workcell builds and printer refreshes also regenerate the cache. It retains every visual triangle, original CAD normals and part transform. For meshes without normals, it shades smooth surfaces separately from hard edges. The cache uses compact indices and gzip. Missing, incompatible or unreadable cache entries fall back to the original model. Scene editing, collision geometry and exports use the source assets.

### Spatial HUD data

In the embedded scene window, use the read-only feed after the scene canvas reports `data-ready="true"`. The DOM overlay and a spatial renderer can share the same stream. Subscribers get independent copies and can render on their own clocks.

```js
const hud = window.workcell.hud;
const current = hud.getSnapshot();
const unsubscribe = hud.subscribe(frame => {
  const arm = frame.stations.right_arm;
  if (arm?.anchor.source === 'fk') {
    drawToolLabel(arm.anchor.position_m, arm.anchor.quaternion_xyzw, arm.metrics);
  }
});
// Call unsubscribe() when the renderer is disposed.
```

- `ax4lab.spatial-hud.v1` uses the right-handed AX4LAB world frame, Z up. Positions are in metres. Orientations are local-to-world quaternions in XYZW order. Compose an independently calibrated world-to-XR transform before positioning a label in a headset. Layout calibration does not provide headset registration.
- The station IDs are `printer_left`, `printer_right`, `left_arm`, `right_arm`, `utm` and `scale`. Anchors track the top of the build plate, the arm TCP, the underside of the upper platen and the top of the pan respectively. `anchor.source` distinguishes model, held, FK, depth and indicator-derived poses. Layout revision and bed revision advance independently.
- Timestamps use Unix seconds. Inspect each metric's `source`, `unit` and `sampled_at`. Null timestamps denote untimed model or cycle evidence. Numbers from a stale device can remain visible as last samples. An absent reading is distinct from zero. The UTM gap is independent of its raw displacement channels. Scope `recorded`, `virtual` or `replay` excludes physical metrics and uses current model anchors.
- The local monitor polls `GET /api/virtual-lab/telemetry` approximately once per second while visible. This endpoint returns `ax4lab.lab-telemetry.v1` from existing serial sessions and the two printer monitors. Printer updates are asynchronous, so a first response may contain only serial stations. No profile selection changes or scale readings are requested. The scene combines these channels with its own `/api/live` and `/api/scene` feeds and cycle evidence in `assets/hud_data.js`. The endpoint alone does not include robot poses.

### Activity and specimen tracking

- `frame.mission.agents` carries the active agent and task, including concurrent printing, with optional station and source. `next` is the ORC successor, or the scheduled pickup if no successor was issued. `pickup` retains the independent queue forecast. Replay uses the next distinct ledger operation.
- `mission.detected` contains fresh D555 world positions and held TCP references from the read-only Manipulation Bridge. Tracking expires after three seconds. A held reference follows live FK and has no position if FK is unavailable. Optical candidates are anonymous.
- `mission.specimens` carries workflow evidence, including specimen IDs when known. A position with `reference: "station"` is a station anchor, never a measured centroid. The UTM support is the lower platen. Compare source and timestamp before drawing a registration overlay.
- The 2D callouts use an independent visibility map built from projected part bounds. Their endpoints are screen annotations only. Spatial clients should use `stations[id].anchor` for placement.
