# X2D Combo · MoveIt / Isaac Sim asset

MoveIt과 Isaac Sim에서 같은 헤드 XY, 베드 Z, 문, AMS 덮개 상태와 같은 충돌 표면을 사용하는 독립 모델이다. 기존 로봇 환경에는 설치하지 않았으며 실물 명령을 보내지 않는다.

현재 결과는 **공식 자료·공개 부품 치수로 보강한 시뮬레이션 모델**이다. 실물 정합까지 검증한 제조사 정밀 CAD는 아니다. 엔진 구동 검증과 실제 치수 검증을 구분한다.

## 변경한 형상과 치수

[최신 상세 사진·익스트루더 수정](docs/detail-photo-revision.md): 검은 빈 액정과 평면 X2D 인쇄, 측면 벨트, 헤드 카메라 덮개, 좌우 비대칭 통풍구, 베드 앞 커버·보정판 탭을 반영했다. 주 익스트루더는 공식 분해 사진의 모터·기어·급지 롤러·센서·커버로 분리했다. 케이블·튜브·체인은 사용자 요청으로 제외했다.

카메라에 보이는 내부도 별도로 보완했다. [X2D 사진 기반 엔드캡·Z축 개정](docs/x2d-z-endcaps.md)에서는 나사산·상하단 지지부를 보완하고, 잘못 들어간 뒤쪽 가이드를 제거했다. 베드 지지부·퍼지 와이퍼·내부 카메라와 LED를 수정하고, [세 가지 카메라 시점 RGB/깊이 및 남은 차이](docs/interior-camera-model.md)를 기록했다. 케이블 전체 경로는 사용자 요청으로 제외했고, 실측 광학 특성·실제 카메라 보정은 아직 미완료다. [사용자 실물 사진 기준 개정](docs/user-interior-photo-audit.md)으로 양쪽 측면 내장판·송풍구·중공 캡·후면 세로 그릴을 복원하고 앞쪽 축 배치를 수정했다. 절대 높이와 숨은 체결 구조는 미확정이며, 현재 간섭 검사를 실물 치수 검증으로 해석하지 않는다.

전체 조립 상태도 다시 대조하여 검은 디스플레이 베젤, 차콜 외함, 투과 유리 재질, AMS 급지기·잠금부·측면 홈, 챔버 후면 커버를 수정했다. [전체 모델 사진 대조와 남은 차이](docs/assembly-photo-audit.md)에 변경 전후와 미확인 치수를 구분했다.

이번 수정에서는 **X2D 공식 FAE053/FAE054/FAE055 헤드 부품 및 FAC219 히트베드 사진**을 대조했다. 전면·후면 커버는 공식 사진에서 추출한 외곽선으로 교체했고, 팬·타공·가이드 관통 구멍을 실제 입체 형상으로 만들었다. 원본에서 같은 높이에 놓였던 X봉 두 개도 공식 사진처럼 수직 배치로 수정했다. [부품별 수정 전후·치수 가정](docs/photo-reconstruction.md).

| 항목 | 기존 사진 기반 CAD / 이전 출력 | 현재 모델 | 근거·한계 |
|---|---|---|---|
| 베드 판 | 259 mm 사각판 + 별도 탭 | X2D 프로필이 지정한 공식 Bambu Studio 판 메시 | 원본 축척 유지. 전체 윤곽 258×276 mm, 표시 두께 0.4 mm. 슬라이서 모델은 실측 인증서가 아님 |
| 상부 유리 두께 | 4 mm | 2.8 mm | MakerWorld X2D 유리 지지대 제작자가 명시한 값 |
| 노즐 높이 | 원본 316 mm, 이전 버전에서 근거 없이 340 mm로 이동 | 342.2 mm | 478 − 2.8 − 133. 공칭 높이의 상단이 유리 윗면이라는 기준면 가정 포함 |
| 노즐–하부 봉 간격 | 44.6 mm | 32.8 mm | 공식 X2D 슬라이서의 충돌 회피 치수. X봉·캐리지·Y가이드를 함께 정렬 |
| 노즐 X 간격 | 26 mm | 20.5 mm | 공식 주/보조 출력 폭 차이 및 보조 출력영역 X 시작점으로 추론 |
| 베드/헤드/문 충돌 | 부품별 단순 박스 포함 | 원본·복원 표면 224개 | MoveIt와 USD가 같은 정점·삼각형 사용. 빈 내부와 곡선 윤곽 유지 |
| 헤드 전면 / X봉 | 57×53 mm 단순 커버 / 동일 Z에 두 봉 | 공식 사진 외곽선 / 수직으로 쌓인 두 봉 | 복원 축척과 간격은 미실측. `photo_dimensions.json`에 분리 기록 |

노즐 절대 높이 342.2 mm는 **간접 치수 관계로 산출한 값**이다. 근거 없는 간섭 회피용 이동과는 다르지만, 아직 실측 정확도를 보증하지 않는다. 공칭 높이의 기준면, 접촉 위치, 원본의 다른 상세 형상에 대한 불확실성은 남아 있다. 미확인 공차를 임의의 ±값으로 만들지 않았다.

[치수 근거와 계산](docs/dimension-chain.md), [정밀도 감사 결과](exports/precision_audit.json), [출처](SOURCES.md)를 함께 확인한다.

## 미리보기

```bash
cd /home/jin/Documents/Codex/2026-10-08/w/outputs/bambu-x2d-combo-model
python3 -m http.server 8794 --bind 127.0.0.1
```

<http://127.0.0.1:8794/>에서 헤드 XY, 베드 하강, 문, 덮개를 조작한다. `내부`, `외함 표시`, `충돌 형상`으로 접근 경로를 확인할 수 있다. `헤드 앞`, `헤드 뒤`, `베드`는 부품 확대 보기이며 `헤드 커버`를 끄면 내부가 나타난다. 조작은 오프라인이다.

`build.py`가 완료되면 웹 버전 파일도 갱신한다. 열린 탭은 표시 중에 5초 간격 및 다시 포커스를 받을 때 버전을 확인하고, 바뀐 경우 새로 읽는다. 형상 파일은 원자적으로 교체하고, JS·형상 요청에 같은 버전을 붙여 이전 브라우저 캐시가 남지 않게 했다. 웹 코드만 수정했다면 `python3 publish_web_revision.py`를 실행한다. 이 갱신 기능 도입 이전에 열어둔 탭은 최초 한 번 새로고침해야 한다. `후면`은 정후면이며, 측후면은 `3D`에서 마우스로 돌려 확인한다.

`전면 도어 제거`를 체크하면 유리·도어 프레임·손잡이 및 해당 충돌 형상이 빠지고 고정 경첩 두 개만 남는다. 해제하면 원래 도어가 복원된다. `현재 좌표 JSON`에는 `configuration.door_installed`도 저장한다. 기본 USD/GLB/URDF 다운로드는 도어가 설치된 모델이며, 정적 URDF가 필요하면 `exports/x2d_combo_door_removed.urdf`를 사용한다. Blender에는 `X2D CONTROLS`의 `door_installed` 체크박스가 있다.

MoveIt·USD 어댑터에서도 동일한 옵션을 적용할 수 있다. 다음 코드는 오프라인 상태를 바꾸며 실제 로봇에 명령을 보내지 않는다.

```python
state.configure(door_installed=False)
state.apply_usd(stage)  # 도어 표시·물리 충돌을 함께 OFF
diff = state.moveit_scene()  # 도어 REMOVE, 본체 경첩은 유지
# state.configure(door_installed=True)로 재장착
```

최신 내부 수정은 [클리닝부 단차 수정과 줄자 사진의 창 크기 대조](docs/scan-drive-revision.md#클리닝부-양옆-상단-단차-재수정)에 기록했다. 측면 창은 테두리 약 100 mm·투명부 약 80 mm로 복원했으며 사진 판독에 따른 근사치다.

## 좌표와 파일

원점은 프린터 바닥 중심, X 오른쪽, Y 뒤쪽, Z 위쪽이다. 메시·URDF·USD는 m, UI 입력은 mm/degree다. `bed_down_mm`는 바닥 높이가 아니라 **주 노즐 끝에서 베드 표면까지 내려간 거리**다. 기본 160 mm에서 판 표면은 Z=182.2 mm다.

| 파일 | 용도 |
|---|---|
| `exports/x2d_combo.usdc` / `.usda` | Isaac Sim용 정적 외함 + 가동부 kinematic rigid bodies + 실제 윤곽 충돌 |
| `exports/x2d_combo.urdf`, `exports/meshes/` | MoveIt/ROS 기구학 및 같은 충돌 형상. 메시 폴더와 함께 보관 |
| `exports/asset_manifest.json` | 양쪽 어댑터가 공유하는 상태·기준점·콜라이더 목록 |
| `runtime.py` | 공통 상태 → USD 위치 / MoveIt PlanningScene 메시지 변환 |
| `exports/x2d_combo.glb` | 재질과 가동부 계층을 포함한 미리보기 |
| `exports/x2d_combo.blend` | Blender 편집용 원본. 부품별 메시·6개 조작값·숨긴 충돌 컬렉션·공식 사진 포함 |
| `exports/x2d_motion_demo.usda` | 별도 8초 가상 동작 레이어 |
| `parameters.json` | 각 치수의 값·근거·가정·관절 범위 |
| `photo_dimensions.json`, `rebuild_photo_parts.py` | X2D 사진 기반 부품 치수와 FreeCAD 재생성 |
| `assembly_dimensions.json`, `rebuild_assembly_parts.py` | 조립 상태 대조 후 추가한 부품과 추정 치수 |
| `interior_dimensions.json`, `rebuild_interior_parts.py` | 카메라에 보이는 내부 부품과 조명 가정 |
| `render_interior_cameras.py`, `previews/interior/` | 검토용 RGB·광학 Z 깊이·카메라 파라미터 |
| `sources/photo-reconstruction/*_local.step` | 수정 부품의 링크 로컬 STEP. 전체 조립 STEP은 아님 |
| `sources/` | 보존한 원본 CAD, 공식 베드, 공식 프로필, 치수 출처 |

관절: `x2d_head_x`, `x2d_head_y`, `x2d_bed_down`, `x2d_door_open`, `x2d_ams_lid_open`, `x2d_nozzle_select`. 보조 종속 관절은 `x2d_aux_lift`, `x2d_blocker_cam_lift`다. 기준점: `x2d_main_nozzle`, `x2d_bed_surface`, `x2d_aux_nozzle_visual`.

헤드 0–256 mm, 베드 0–260 mm는 공칭 주 노즐 출력 범위다. 펌웨어의 파킹·와이핑·호밍 한계는 별도다. 문 120°, AMS 덮개 80°는 미리보기 범위이며 기계식 스토퍼 실측값이 아니다. `nozzle_select_mm` 0–20.5로 노즐 마개·보조 노즐 전환을 시각적으로 확인한다. 리프트 치수는 미실측 예시이며 실제 펌웨어 설정이 아니다.

URDF의 effort=0, velocity=1은 기구학 파일의 문법용 값이며 실제 모터 사양이 아니다. 이 장비를 로봇과 같은 동적 articulation으로 구동하는 모델로 오해하지 않는다.

## MoveIt 연결

`runtime.EquipmentState.moveit_scene()`는 모든 가동부가 같은 상태를 반영하는 PlanningScene diff를 만든다. 자체적으로 실행 중 장면에 전송하지 않는다.

```python
from runtime import EquipmentState
state = EquipmentState()
state.update(head_x_mm=200, head_y_mm=60, bed_down_mm=180, door_deg=105)
scene_diff = state.moveit_scene(frame_id="printer_base")
# 통합 프로그램이 보정된 printer_base TF와 /apply_planning_scene을 사용한다.
```

충돌 오브젝트 ID는 `x2d/base`, `x2d/gantry_y`, `x2d/toolhead_x`, `x2d/bed_z`, `x2d/door`, `x2d/ams_lid`, `x2d/aux_hotend`, `x2d/nozzle_blocker`다. 같은 ID로 전체 상태를 갱신하여 이전 베드 충돌 형상이 남지 않게 한다. 고정 장비의 URDF를 기존 로봇 URDF에 합치지 않고도 적용 가능하다. 별도 로봇 모델로 사용할 때는 URDF의 상대 메시 경로를 패키지 URI 또는 실제 파일 URI로 해석해야 한다.

## Isaac Sim 연결

```python
from runtime import EquipmentState
state = EquipmentState()
state.update(head_x_mm=200, head_y_mm=60, bed_down_mm=180, door_deg=105)
state.apply_usd(stage, prim_path="/X2D")  # 물리 step 직전에 적용
```

프린터의 서보/벨트 구동력을 재현하는 대신 외부에서 지정한 장비 상태를 따르는 **kinematic 환경 물체**다. 정적 외함과 가동부 모두 충돌이 있으며 베드 위의 동적 시편과 접촉한다. 동역학 조인트는 이중 제어되지 않게 비활성화하고, URDF와 같은 조인트 정의를 좌표 관계로 보존했다. 질량·관성·구동력을 지어내지 않았다.

PhysX contact offset=0.5 mm, rest offset=0이다. 접촉 생성용 수치이고 모델 형상을 그만큼 부풀리는 값이 아니다. 시편 마찰·접착·판 휨을 실물처럼 재현하려면 해당 재료와 물성 모델이 별도로 필요하다.

## 실제 엔진에서 한 점검

- MoveIt RobotModel 순기구학과 공통 상태 좌표 비교.
- MoveIt FCL: 닫힌 문 충돌 → 열린 문 진입 가능, 베드 3개 높이에서 충돌면 갱신.
- Isaac Sim 6.2 PhysX: 같은 문 동작·베드 높이의 raycast, 움직인 노즐 충돌 위치.
- Isaac Sim: 20 mm 가상 시험 물체를 떨어뜨려 베드에 안착하는지 확인.

결과 파일: `exports/validation.json`, `exports/moveit_validation.json`, `exports/isaac_validation.json`. 이 검사는 **엔진 안의 모델 일치**를 확인하며 물리 장비의 치수 정확도를 증명하지 않는다. 실행 중 MoveIt·모터 서비스와 분리된 프로세스에서 확인했다.

## 재생성·검증

```bash
python -m pip install -r requirements.txt
python build.py
python validate_photo_geometry.py
python audit_precision.py
python validate.py

# MoveIt Python 바인딩이 설치된 환경. 로봇에 연결하지 않음.
python validate_moveit.py

# 현재 PC의 Isaac Sim. ROS 환경 로드 없이 별도 headless 실행.
/home/jin/IsaacSim-6.2.0/python.sh --no-ros-env validate_isaac.py

python set_pose.py --head-x-mm 200 --head-y-mm 75 --bed-down-mm 240 \
  --door-deg 105 --ams-lid-deg 45 --output exports/inspection_pose.usda
```

F3D 재변환에는 FreeCAD 1.0.0, InventorLoader(e94bdf5e29052a0dc7ce6fdf755e956ae507caec), Zstandard/olefile이 필요하다. 이미 변환한 부품 메시가 포함되어 있어 일반 재빌드에는 FreeCAD가 필요 없다. 자세한 변환 경위는 `convert_source.py`와 `SOURCES.md`에 남아 있다.

## 프린터 위치 수신

[조사 문서](docs/printer-position-telemetry.md)에 공식 Studio 소스·X2D 매뉴얼·원본 연동 프로젝트의 근거를 모았다. LAN MQTT 출력 상태 경로는 있지만, 순정 X2D의 실제 헤드 XY·베드 Z를 연속 수신하는 공개 필드는 확인하지 못했다. `xyz_ctrl`은 제어 명령이고 `home_flag`·층 번호는 좌표가 아니다. 현재 모델의 `EquipmentState`는 외부에서 지정한 오프라인 값이며, 프린터 실측 동기화가 구현됐다는 뜻이 아니다.

## Blender 편집

이 PC에는 Ubuntu ARM64 패키지 `blender 4.0.2+dfsg-1ubuntu8`을 설치했다.

```bash
blender /home/jin/Documents/Codex/2026-10-08/w/outputs/bambu-x2d-combo-model/exports/x2d_combo.blend
```

- `X2D - Editable visual parts`: 링크별로 분리된 458개 편집 메시.
- `X2D CONTROLS - mm and degrees` 선택 → Object Properties → Custom Properties: 헤드 XY, 베드 하강 Z, 문 및 AMS 덮개 수치 조절. 표시 단위 mm, 내부 길이 단위 m. 문이 열린 가상 자세로 저장했다.
- `X2D - Collision surfaces (hidden)`: 같은 메시를 공유하는 별도 충돌 컬렉션. 기본 숨김.
- 공식 부품 사진 4장을 파일 안에 패킹했다. Image Editor의 이미지 목록에서 선택할 수 있다.
- Blender의 `START HERE - X2D.txt`에도 사용법을 넣었다. 프린터나 로봇 접속 코드는 없다.

`build_blender.py`는 현재 공통 메시에서 이 파일을 다시 만든다. 기존 Blender 수동 편집을 덮어쓰므로 편집본은 다른 이름으로 보관한다.

```bash
blender --background --factory-startup --python-exit-code 1 --python build_blender.py
blender --background --factory-startup --threads 8 --python-exit-code 1 --python validate_blender.py
```

현재 Ubuntu ARM64 빌드는 native USD 지원이 빠져 있다(`bpy.app.build_options.usd == False`). USD·URDF는 기존 `build.py` 변환 경로를 사용한다. **Blender에서 수정한 형상이 기존 USD/URDF·실행 환경으로 자동 역반영되는 기능은 아직 없다.** 따라서 Blender 파일을 바꿨다는 사실만으로 MoveIt·Isaac의 모델도 갱신됐다고 보면 안 된다.

## RGB-D 스캔 이후 개정

[스캔·부품별 최종 대조표](docs/scan-drive-revision.md)에 바뀐 형상, 유지한 치수와 미확정 항목을 구분했다. 보정판은 오른쪽 중앙·얇은 두께·베드와 틈을 반영했고, 벨트는 12개 아이들러·뒤쪽 모터·헤드 클램프로 연결했다. 노즐 아래 FAC207/FAC208 마개, 하부 렌즈, 핫엔드 외형도 수정했다.

[선별 RGB-D 참조](sources/d555-scan-reference/index.json)는 직접 저장한 SDK XYZ(m)와 같은 프레임셋의 RGB다. 전체 녹화 1,347쌍은 원래 로컬 경로에 보관했으며 모델 ZIP에는 참조 1프레임·메타데이터·검토 기록만 넣었다. 전체 프린터의 실측 정합 완료를 뜻하지 않는다.
