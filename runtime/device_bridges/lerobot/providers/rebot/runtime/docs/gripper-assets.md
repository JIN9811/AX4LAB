# Hard / Soft 그리퍼 에셋

웹 작업공간과 RViz에서 해당 팔의 **그리퍼 손가락을 우클릭 → Hard gripper / Soft gripper**를 선택한다. 양팔은 각각 선택할 수 있다. 최초 설정은 양팔 Soft이며, 이후 선택을 `config/gripper-assets.json`에 저장한다. 브라우저 저장소가 아니라 실행 작업공간의 이 파일이 기준이므로 새로고침, RViz 재시작, 다음 planning 시작에도 유지된다.

웹은 `/api/grippers`로 같은 파일을 읽고 쓴다. RViz의 `/gripper_assets/interactive` 메뉴도 같은 파일을 쓴다. 파일은 잠금 후 원자적으로 교체하여 웹과 RViz에서 동시에 서로 다른 팔을 변경해도 다른 팔 선택이 사라지지 않는다. 별도 환경에서는 `REBOT_GRIPPER_CONFIG`로 파일을 지정할 수 있다. 실제 실행 작업공간과 배포 저장소는 별개이므로 실행 중 선택은 실행 작업공간 파일에 저장된다.

## 적용 범위

- 공식 금속 구동부·관절은 유지하고 교체형 손가락 형상만 바꾼다.
- 웹과 RViz의 시각 형상, MoveIt의 손가락 충돌 삼각형이 함께 바뀐다. RViz는 MoveIt 적용 응답 후 표시를 바꾼다. MoveIt이 없는 관찰 모드는 시각 형상만 제공한다.
- 전환에는 모터 명령·토크 전환·리셋·PID 변경·그리퍼 개폐 명령이 없다. 기존 TCP, 개폐 범위, IK 및 실제 모터 제어 설정을 변경하지 않는다. 실제 장착물과 같은 에셋을 선택하고, 실행 중인 동작이 끝난 뒤 전환한다.
- 최초 기능 적용 시 기존 URDF의 중복 손가락을 제거하기 위한 모델 재로드가 필요하다. 이후 Hard/Soft 전환은 프로세스 재시작 없이 반영된다.
- 소프트 그리퍼는 변형되지 않은 공식 CAD 형상이다. TPU 변형·접촉력 시뮬레이션은 아니다. 소프트 팁은 기존 하드 팁보다 약 28.6mm 길다. 현재 TCP는 유지하므로 실제 자동집기에 사용하기 전 소프트 장착물 기준 접촉 위치·개폐 폭을 별도로 확인해야 한다.

## 공식 에셋과 장착 기준

출처는 [Seeed reBot-DevArm](https://github.com/Seeed-Projects/reBot-DevArm/tree/d9d28a06b2636dad88e4286d12188f6bdba3b021/hardware/reBot_B601_RS/3D_Printed_Parts/Soft_Gripper) 커밋 `d9d28a06b2636dad88e4286d12188f6bdba3b021`의 `Soft_Gripper_Mount.step`, `Soft_Gripper_Finger.step`이다. [공식 제품 설명](https://www.seeedstudio.com/reBot-Soft-Gripper-p-6989.html)은 PLA 마운트와 TPU 손가락의 수동 변형 구조이며 기존 구동 방식으로 교체한다고 명시한다.

`vendor/SoftGripper/source/`에 원본 STEP, `LICENSE.upstream`에 상위 저장소의 CERN-OHL-W-2.0 라이선스를 함께 보관한다. `import.json`에는 원본 SHA-256, mm→m 단위 변환, 부품 간 회전·이동 행렬, 장착 기준을 기록했다.

기존 공식 `1-CLIP.step`과 RS 손가락 링크의 형상을 정합한 뒤 10×15mm 나사 구멍 및 장착면을 소프트 마운트에 맞췄다. TPU 부품은 마운트의 20×14mm 삼각형 나사 패턴으로 결합했다. 반대 손가락은 링크 좌표계 Z축으로 180° 회전한다. 원본 치수는 변경하지 않았으며 0.08mm / 0.16rad 테셀레이션을 사용한다. 변환 결과는 `meshes/*.stl`이다.

재생성은 OCP가 설치된 빌드 환경에서 `python tools/build_soft_gripper_assets.py`로 수행한다. 운영 환경에는 CAD 라이브러리가 필요 없다.

## 구현 경로와 기존 동작 보존

`gripper_assets.py`는 카탈로그·설정 저장·단위 및 원본 금속 구동부를 담당한다. `model.py`의 `managed_grippers=True`는 정적 URDF에서 플라스틱 손가락만 제거한다. `gripper_asset_node.py`가 각 손가락 링크에 충돌 메시를 AttachedCollisionObject로 부착하고 메뉴를 표시한다. 다른 시편·UTM·테이블을 수정하지 않는다. 2초 주기의 검사는 ID뿐 아니라 실제 형상도 확인하므로 오래된 scene 스냅샷이 덮어쓴 형상을 복구한다.

손가락 에셋 네 개는 잡고 있는 시편이 아니다. 기존 pick/place/양팔 재배치 코드에서 이 네 ID를 시편 수 검사에서 제외하고, 시편 교체·전달·해제 시에도 손가락 에셋을 보존한다. 기존 손가락 접촉 허용 범위만 새 에셋 ID에 확장한다. 특히 면 재배치의 finger-only 접촉 정책은 그리퍼 본체까지 확대하지 않는다. 실물에서 캡처한 격리 계획 스냅샷은 해당 캡처의 에셋을 유지한다.

## 검증

- 설정 파일 검증, 동시 좌우 변경, 재생성·재시작 지속성, 관절/TCP 원본 유지, 미터 단위 및 좌우 정합.
- 실제 MoveIt 격리 도메인 180: 좌우 메뉴 전환, 네 충돌 에셋 확인, 기존 시편 보존, scene 삭제 및 같은 ID의 오래된 형상 복구, 손가락과 장애물의 FCL 접촉.
- 웹 우클릭 선택·새로고침 후 유지, 양방향 설정 반영, 교차 출처 및 임의 명령 거부. 검증용 스크립트는 `tools/check_gripper_assets.py`이며 모터 실행 클라이언트가 없다.


## 2026-11-11 LM 가이드/엔드 스토퍼 수정

양팔 모델에서 두 번째 캐리지가 프레임 밖으로 나가는 원인은 서로 다른 가상 이동량이었다. 기존 URDF/실측 변환은 동일 모터 입력을 첫 캐리지 50mm, 두 번째 캐리지 71.5mm로 변환했다. 전체 열림에서 두 번째 금속 캐리지 끝은 그리퍼 프레임 Y=102.9mm까지 이동하지만, 고정 스토퍼 메시의 외곽은 Y=92.035mm이다. 따라서 Hard/Soft 손가락 선택과 관계없이 두 번째 금속 구동부가 스토퍼를 통과했다.

합성 모델에서 두 캐리지의 최대 이동량을 각각 **50mm**로 맞춘다. 이때 캐리지 외곽은 Y=±81.4mm로 고정 스토퍼 외곽 안에 남는다. 원본 vendor CAD/URDF는 보존하고 `model.py`의 합성 단계에서 관절 상한과 SRDF 열림 자세에 적용한다. 실제 레일 유효 스트로크의 정밀 측정이 아니라, 현재 CAD의 스토퍼 외곽을 넘지 않는 모델 보정이다.

- `gripper_coordinates.py`: 모델의 공통 이동량 0.05m 및 모터 환산 기준 5rad를 정의한다.
- `hardware_observation.py`: 양팔 실측→모델 변환을 동일 이동량으로 변경한다. 웹 `workcell_live.robot_snapshot()`도 이 변환을 사용한다.
- `planning_gripper.py`: 모델 목표→기존 모터 목표 역변환을 같은 비율로 맞춘다. 270° 모터 목표 상한은 그대로다.
- `bimanual_reorient.py`: 집기 폭을 양쪽 캐리지에 반씩 분배하며, 집기 후보의 중심 편향도 함께 제거한다.
- `held_route_bridge.py`: 양팔 전달 직전 접촉 확인이 실측 표시와 같은 개폐 폭을 사용한다. 기존 121.5mm 합산 비율을 남기면 25.6mm 시편을 약 30.9mm로 잘못 판정한다.

실제 모터 영점, 팔 관절, TCP, MIT Kp/Kd와 토크 한도는 이 수정으로 바뀌지 않는다. 기존 Hard/Soft 선택은 유지한다. 모델을 사용하는 MoveIt/RViz는 재로드하고, 웹 미리보기는 `python3 tools/export_workcell_preview.py`로 다시 내보낸 뒤 서버 재시작 및 페이지 새로고침을 한다.

회귀 검사는 양팔 금속 캐리지 STL 정점의 전체 열림 범위, 모터↔모델 변환, 시편 중심 정렬, 전달 직전 접촉 폭 일관성을 확인한다. 장착물의 물리적 스트로크를 검증한 것으로 해석하지 않는다.


## 2026-11-18 실측 개폐 폭 환산

### 필요한 이유와 측정 기준

기존에는 모터 5rad를 캐리지 한쪽 50mm로 환산했다. 하드/소프트 충돌 메시를 올바르게 바꿔도 이 비율이나 닫힘 위치의 기하학적 기준이 실물과 다르면, 화면과 충돌 검사에서 계산한 간격이 실제와 달라질 수 있다. 이번 충돌 당시 경로에는 소프트 손가락 메시 네 개가 있었고 양팔 사이 충돌 검사는 동작했다. 따라서 에셋 전환 누락을 원인으로 확정하지 않았으며, 실측 환산 오차를 별도로 확인한다.

양팔 각각 **양쪽 움직이는 금속 캐리지의 바깥면 사이 거리**를 mm로 잰다. 왼쪽 캐리지가 바깥으로 이동하는 쪽 면부터 오른쪽 캐리지가 바깥으로 이동하는 쪽 면까지, 레일 이동 방향과 평행하게 측정한다. 랙의 중앙을 가로지르는 꼬리, 나사 머리, 고정 레일, 플라스틱 마운트나 TPU 손가락은 측정에 포함하지 않는다. 매번 동일한 두 면을 사용한다. 팁 사이의 틈을 입력하는 기능이 아니다.

공식 RS CAD에서 두 면 사이 기준 거리는 관절 0에서 약 **62.80035mm**다. 이는 CAD 기준이며 실측값이 아니다. 금속 캐리지의 거리로 구동부 이동을 보정하므로 Hard/Soft 모두에 적용된다. 소프트 팁 변형, 서로 다른 손가락 조립 위치, 양쪽 캐리지의 비대칭은 이 1차원 보정으로 해결되지 않는다.

### 사용 순서

1. 정상 모터 피드백이 있는 상태에서 기존 집게 조작으로 원하는 열림 폭에 둔다. 움직임이 멈춘 뒤 위 두 면 사이를 측정한다.
2. `sample`에 실측 mm를 입력하면 기존 모터 owner의 상태 파일에서 약 0.75초간 새 각도를 모아 짝지어 저장한다. 이 명령은 CAN 연결이나 개폐 명령을 만들지 않는다.
3. 다른 열림 폭에서도 반복한다. 최소 두 점이 필요하며 모터 각도 차이 0.5rad 이상, 실측 폭 차이 10mm 이상이어야 한다. 중간 폭을 세 번째로 측정하면 직선 환산의 잔차를 확인할 수 있다. 세 점 이상에서 최대 잔차가 1mm를 넘으면 적용하지 않는다.
4. `fit`으로 결과를 확인한다. 실행 세션과 작업 콘솔을 정상 종료한 뒤 `apply`로 저장하고, 다음 정상 시작에서 로드한다. 도구가 자동 정지·재시작·토크 변경을 하지는 않는다.

```bash
# 현재 환산과 측정 목록 (right도 같은 방식)
rebot-planning gripper-calibrate show --arm left

# 각 열림 자세에서 실제 측정값을 입력하고 한 번씩 실행
read -r -p '금속 캐리지 바깥면 간 실측 거리(mm): ' width_mm
rebot-planning gripper-calibrate sample --arm left --width-mm "$width_mm"

# 계산만 확인 — 아직 활성 환산은 변경하지 않음
rebot-planning gripper-calibrate fit --arm left

# 제어/플래닝/작업 콘솔 종료 후 저장. 다음 정상 시작부터 사용
rebot-planning gripper-calibrate apply --arm left

# 잘못 입력한 측정 목록만 지움. 이미 적용된 환산은 유지
rebot-planning gripper-calibrate clear-samples --arm left
```

기존 종료 명령은 사용 중인 경로에 따라 `rebot-tasks stop`, `rebot-planning stop` 또는 `rebot-vr stop`이다. 이 예시는 종료나 재시작을 자동 실행하지 않는다. 좌우 각각 측정·적용하며 다른 팔의 프로필은 보존한다. 오래된 피드백, 모터 오류, 이동 중 각도, 변경된 영점은 측정/적용 대상에서 제외한다.

### 파일·변환·적용 경로

측정 초안은 실제 작업공간의 `.runtime/gripper-width/left.json`, `right.json`에, 활성 프로필은 `config/gripper-width.json`에 저장한다. 프로필은 USB-CAN 시리얼과 `config/gripper-zero.json`의 기존 닫힘 영점에 묶는다. 기존 영점과 다르면 다시 측정해야 한다. 별도 실행환경은 `REBOT_GRIPPER_WIDTH_CONFIG`로 경로를 지정할 수 있으며 같은 폴더의 `gripper-zero.json`을 사용한다. 공식 CLI는 현재 작업공간의 config를 대상으로 한다.

```
W_mm = CAD_기준폭_mm + 2000 × (offset_m + slope_m_per_rad × motor_rad)
finger_joint_m = offset_m + slope_m_per_rad × motor_rad
motor_rad = (finger_joint_m − offset_m) / slope_m_per_rad
```

- `src/rebot_vr_mock/rebot_vr_mock/gripper_width.py`: 실측 직선 피팅, CAD 기준면 계산, 시리얼·영점 검증, 프로세스별 고정 프로필.
- `gripper_coordinates.py`, `hardware_observation.py`, `model.py`: 실측→모델 관절, URDF 범위·초기값, SRDF open/half_open/closed. 연결된 시각·충돌 메시가 같은 관절 위치를 따른다. CAD 메시 크기는 바꾸지 않는다.
- `planning_gripper.py`, `hardware_sink.py`, `ros_node.py`, `tools/teaching_replay.py`, `tools/planning_gripper_execution.py`: 플래닝·VR·티칭의 모델 목표→모터 역변환. 기존 모터 0~270° 명령 범위는 유지한다.
- `src/rebot_bt_console/src/motion.cpp`, `include/rebot_bt_console/trajectory.hpp`: 실제 모델의 closed/open을 이용한 MTC·녹화 재생 범위 검사.
- `media_core.py`, `media_record.py`: 녹화 action에도 같은 환산을 사용하고 데이터셋 `meta/vr_media.json`에 좌우 환산과 영점을 보관한다. 다른 환산으로 기존 데이터셋을 이어 녹화하지 않는다.
- `tools/gripper_calibrate.py`, `tools/planning.py`: 위 명령, 정지 상태 확인, 기존 CAN/시작 잠금과 함께 원자적 저장. 실행 중 환산이 바뀌지 않도록 프로세스는 시작 시 읽은 프로필을 유지한다.

보정 전 기본값은 `slope=0.01`, `offset=0`이다. 프로필이 없는 팔은 이 값을 그대로 사용한다. 모터 영점·팔 관절·TCP·MIT 게인·토크 한도는 변경하지 않는다. 음수 실측 각도도 관찰값에서 자르지 않는다. 새 보정으로 저장 자세의 집게 좌표 의미가 달라질 수 있으므로 기존 저장 자세의 집게 값을 확인하고 필요하면 다시 저장한다. 녹화 궤적은 모델 지문 변경을 검사하므로 새 모델에서 다시 기록해야 할 수 있다.

실행 코드는 `outputs/rebot-vr-moveit`, 배포 코드는 `outputs/rebot-b601-rs-setup/vr-moveit`에 각각 반영한다. MTC C++ 변경은 작업 콘솔 런타임 이미지에도 빌드해야 하며 소스 복사만으로 기존 프로세스가 바뀌지는 않는다.

### 확인 범위

합성 측정값으로 오프셋·기울기 피팅, 좌우 시리얼과 영점 결합, 기본값 보존, 정방향/역방향 변환, named open 경계, 측정 거부 조건, 원자적 저장, 녹화 환산 변경 감지와 C++ 재생 검사를 수행한다. 실제 측정이 입력되기 전에는 활성 보정 파일을 만들지 않는다. 이것만으로 실물 충돌 원인이 확정되거나 실물 간격 검증이 끝난 것은 아니다.
