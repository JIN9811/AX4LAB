<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: UTM 카메라 설정과 직접·ROS 영상 구분, 자세 진단, Live에서 픽업·배치·비움 판정 확인.
source_of_truth:
  - runtime/web/templates/vision_utm_device_bridge.html
  - runtime/web/static/vision_utm_device_bridge.js
  - runtime/app/main.py
  - runtime/app/routes/utm_camera.py
  - runtime/device_bridges/camera_vision/utm_runtime_bridge.py
  - runtime/app/workcell_camera.py
  - runtime/app/vision_review_recovery.py
  - runtime/web/static/live_cards.js
  - runtime/web/static/planning.js
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 비전 실습 — 카메라 설정과 근거 확인

[English](device_workspace_vision_camera_bridge_usage.en.md) · [튜토리얼 목록](first_autonomous_run.md)

## 목표와 준비

**Main → Device Workspaces → Vision**(`/device-bridge/vision-utm`)에서 저장된 카메라 설정과 최신 프레임을 대조하고 Live에서 특정 시편의 판정을 찾아봅니다. 허가된 UTM/ROS 환경을 사용하세요. 미리보기, ROS 시작, 프로필 변경 전에는 카메라를 사용 중인 운영자와 조율합니다. 서비스가 실행 중이면 페이지를 열 때 프레임을 불러올 수 있습니다.

2026년 12월 22일 촬영한 화면에서는 문서용 카메라 촬영이나 ROS 명령을 요청하지 않았습니다. 장비 없이 연습하려면 [Virtual Lab](first_autonomous_run.ko.md)을 실행하고 Step 6에서 모의 판정을 확인하세요. 실제 프레임을 받기 전까지 실장비 확인은 미완료로 남깁니다.

## Step 1 — 현재 카메라 설정 읽기

1. **Runtime Bridge → Load Config**를 선택합니다.
2. **Camera Profile**에서 장치 경로, 해상도, 카메라 FPS, 픽셀 형식과 런타임 상태를 읽습니다. 빈 칸이 있으면 조회 결과를 먼저 확인합니다.
3. 필요한 시야를 구분합니다. UTM 카메라는 시험 위치를, 프린터 카메라는 해당 프린터를 봅니다. 픽업은 Active Cam 또는 저장된 RS 작업의 카메라가 관측합니다. LeRobot의 상단·손목 카메라는 별도로 관리합니다.

![Vision Workspace의 Runtime Bridge와 Camera Profile](../gui/assets/screenshots/2026-12-22/device-bridge-vision-utm.png)

UTM에서 기대하는 장치와 토픽을 기록합니다. 소스를 바꾼 뒤에도 이전 영상이 남아 있을 수 있습니다. 픽업이 문제라면 UTM 설정 변경 전에 [프린터별 픽업 위치와 ActiveCam](device_workspace_3dp_usage.ko.md)을 먼저 대조하세요.

## Step 2 — 실제 장치 선택과 저장

1. 설정을 바꿔야 하면 **Detect Devices**를 누릅니다. 스트림을 열지 않고 V4L2 장치 후보를 찾습니다.
2. **Detected Cameras**에서 후보를 선택하고 이 컴퓨터의 **Device path**를 확인합니다. 추천 항목도 지원 형식과 실제 촬영 위치를 대조합니다.
3. 장치가 지원하는 **Width**, **Height**, **Camera FPS**, **Pixel format** 조합을 선택합니다. **Brightness**와 **Gain**이 검사 조건에 맞는지도 봅니다.
4. **Apply Camera → Load Config** 순으로 눌러 저장된 값을 대조합니다. 기본 로컬 기록 경로는 `memory/device_bridge/utm_camera_config.json`입니다.

**Apply Camera**는 다음 UTM 런타임 기동에 쓸 값을 저장합니다. 현재 영상 발행 프로세스에는 이전 설정이 남아 있을 수 있습니다. 승인된 기동 후 실제 해상도와 영상 출처를 확인하세요. 장치 경로와 시리얼은 설치 환경에 맞게 사용합니다. [UTM Vision Bridge](../../system/device_bridges/utm_vision_bridge.md)에 지원 조건이 있습니다.

## Step 3 — UTM ROS 런타임 확인하기

1. 현재 카메라 사용자와 실험을 확인합니다. 기동이 필요하고 카메라를 사용할 수 있을 때만 **ROS Loading**을 누릅니다. 진행 중인 런이 점유한 자원을 건드리지 마세요.
2. 프레임 요청이 허용된 경우 **Pre Start Check**를 누릅니다. **Bridge Result**에서 `config`, `devices`, `runtime_probe`, `graph`, `frame`을 비교합니다. 누락된 항목의 실패 코드도 읽습니다.
3. **Live Frame Evidence**의 토픽, 시각, 해상도를 확인하고 실제 촬영 위치와 대조합니다.

![프레임을 요청하기 전 Camera Profile, Live Frame Evidence와 ROS 그래프 영역](assets/screenshots/2026-12-22/vision-frame.png)

| 사전 점검 상태 | 프레임으로 확인할 수 있는 범위 |
|---|---|
| 런타임 실행 중 | 런타임 프레임을 요청합니다. 기대한 토픽인지, 시각이 최신인지, 그래프가 연결됐는지 확인합니다. |
| 정상적으로 상태를 읽었고 런타임은 중지됨 | 카메라에서 **직접 프레임을 읽을 수 있습니다**. 장치 접근을 확인한 뒤 ROS 전달은 기동 후 따로 확인합니다. |
| 상태 확인 불가 또는 점검 실패 | 상세 사유를 읽습니다. 그래프 그림, 프로세스 표시나 이전 프레임만으로 현재 영상 출처를 확인할 수 없습니다. |

**ROS Unloading**과 **Release Camera Ports**는 카메라 서비스나 구독 프로세스를 종료할 수 있습니다. 조율된 점검 시간에만 사용하세요. Live 작업셀에서 각 시편 전 UTM 카메라 재시작 권한을 묻는다면 검토한 카메라 대상과 런을 확인합니다. 대상이 바뀌거나 런을 복원하면 새로운 요청이 있는지 확인합니다.

## Step 4 — 프리뷰와 카메라 FPS 구분하기

1. **Live Frame Evidence**의 **Preview FPS**를 설정합니다. 범위는 1~60이며 초기값은 30입니다.
2. **Play Live**를 누릅니다. 기대한 소스가 표시되고 프레임 시각이 계속 갱신되는지 확인합니다. 압축판과 검사 영역이 보이는지 대조합니다.
3. 관찰을 마치면 **Stop Live**로 미리보기를 닫습니다. ROS 시작과 종료는 별도 버튼으로 관리합니다.

**Camera FPS**는 저장된 카메라 취득 설정입니다. **Preview FPS**는 브라우저로 전달할 MJPEG 속도를 요청합니다. 원본에서 얻지 못한 프레임은 프리뷰 값을 높여도 복구할 수 없습니다. 느릴 때는 USB와 장치의 취득 속도, ROS 발행 속도, 브라우저 전달 속도 순서로 봅니다. [UTM ROS 브리지](../../system/hardware/utm_ros_vision_runtime_bridge.md)를 참고하세요.

## Step 5 — Pose 진단의 목적 구분하기

**Specimen Pose Test → Load Pose Status**에서 추적기 상태와 카메라 점유 주체를 확인한 뒤 촬영 여부를 결정합니다.

![촬영이나 테스트 요청 전 Specimen Pose Test 상태와 입력란](assets/screenshots/2026-12-22/vision-pose.png)

| 버튼 | 실제 출처와 용도 |
|---|---|
| **Virtual Pose Test** | 자세 추정 인터페이스에 테스트 모드 요청을 보냅니다. 카메라 없이 입력과 결과 구조를 확인합니다. |
| **Live D455F Snapshot** | 설정한 컬러, 정렬된 깊이, 카메라 정보 토픽으로 실장비에 요청합니다. 세 토픽이 모두 해당 D455F를 가리키는지 확인합니다. |
| **D405 Smoke Snapshot** | 카메라 ID `d405_smoke`와 D405 토픽을 쓰는 실장비 진단입니다. 해당 장치를 사용할 수 있는지 따로 확인합니다. |

**Snapshot Payload**에서 시편 ID, 카메라 ID, 결과 폴더, 제한 시간, 신뢰도 기준, 최소 윤곽 면적을 확인합니다. **Pose Summary**와 **Pose API Result**를 대조해 모드, 출처, 신뢰도, 깊이(mm), 원본 JSON이나 진단 이미지 경로를 기록합니다. 각 진단 결과는 해당 출처와 시편에만 적용됩니다. 작업셀 D555 정렬 도구와 저장된 RS 작업의 관측은 별도로 확인합니다.

**Release VLA Camera**는 카메라 점유를 바꿉니다. 추론 또는 로봇 세션의 운영자와 조율하고 반환 결과를 확인합니다. 자세 결과가 없다는 이유만으로 사용 중인 카메라를 해제하지 마세요.

## Step 6 — 실제 런의 verification 확인하기

대상 런의 **Live → VIS → Report**를 엽니다. 판정을 읽기 전에 런 ID, 사이클, 시편, 픽업 위치, 카메라 키, 시각을 대조합니다.

![Live의 VIS 관측과 검증 카드](../gui/assets/screenshots/2026-12-22/live-vision.png)

| 관측 | 따라갈 근거 |
|---|---|
| **Active Cam** | 픽업 위치를 봅니다. 검토한 RS 작업을 쓰면 저장된 작업이 관측을 맡습니다. MAN의 **Task camera → Requested** 또는 **Step executed**는 관측 단계의 상태입니다. 실제 이송 결과도 확인합니다. |
| **Verification 1 — UTM placement** | 같은 시편의 이송과 배치를 대조합니다. 새 미리보기가 먼저 보이고 판정이 `pending`에서 `confirmed`로 바뀔 수 있습니다. |
| **Verification 2 — UTM clear** | 제거 작업과 제거 후 화면을 대조합니다. `clear`일 때 비움 근거가 됩니다. `occupied`, `unknown`, 대기 중 상태는 다음 시편 배치 전에 해결합니다. |

1. **기존 시편**은 대상 프린터의 빈 베드 하강 작업이 끝났는지 먼저 확인합니다. 실제 시편 배치와 작업자의 손이 빠진 상태를 확인하고 해당 안내에서만 응답합니다. **Resume**으로 배치 확인을 대신할 수 없습니다.
2. **동일한 촬영 건**의 원본과 표시 이미지를 나란히 봅니다. 관심 영역(ROI), 대상, 경계 상자가 영상과 맞는지 확인합니다. 좌표가 유효해도 대상 식별이 틀릴 수 있습니다. 카메라가 움직였으면 원래 시야로 맞추거나 검토한 보정 변경 절차를 따릅니다.
3. 촬영 시각, 이미지 판정 시각, 이후 재시도를 구분합니다. 미리보기는 판정보다 먼저 올 수 있습니다. MAN과 EQP에서 이송, 압축, 제거, 폐기 결과를 대조합니다. 압축판이 비어 있어도 폐기 완료는 따로 확인해야 합니다.
4. 모의 판정인지 확인합니다. 시뮬레이션에는 실제 사진 없이 결과가 표시될 수 있습니다. Replay에서는 해당 시점의 저장된 영상과 시도를 확인합니다. [Live 카드와 도구 기록](../gui/gui.md#live-cards-and-tool-evidence)에서 관측 요청과 결과를 따라가는 방법을 확인할 수 있습니다.

`active_cam / image_review`가 실패하면 원래 시도, 이미지, 해시를 보존합니다. [비전 판정 복구](../gui/vision_review_recovery.md)는 같은 사이클의 프린터 완료와 보관된 `VISION_REVIEW_REQUIRED` 결과를 확인한 비활성 런에서 제한적으로 같은 런의 재시도를 준비합니다. 대상 범위가 바뀌었거나 안전 차단이 남아 있거나 해당 사이클의 후속 단계가 실행됐다면 이 경로는 차단됩니다. 복구 준비가 끝난 뒤 **Resume**을 누르면 인터록을 다시 확인하고 Vision에서 새로 촬영합니다. 이 절차로 출력을 반복하지 않습니다. 다른 중단은 [Saved runs](../gui/run_resume.md#saved-runs)와 [Vision Agent](../../system/agents/vision_agent.md)를 확인하세요.

## Step 7 — 필요할 때만 보정하기

1. 실제 체커보드를 준비하고 한 칸의 크기를 미터로 측정합니다. **Checkerboard size**, **Square size m**와 사용할 **Calibration YAML**을 입력합니다. `9x6`은 화면에 표시된 예시입니다.
2. 저장된 프로필과 카메라 사용 가능 여부를 확인합니다. 점검 시간에만 **Calibrate**를 실행합니다.
3. 보정 결과, 파일과 장치 식별 정보를 확인합니다. **Stop Calibrate**는 해당 세션을 닫습니다.
4. 새 보정값을 쓰기 전에 최신 시야와 ROI를 다시 확인합니다. 이전 결과에는 원래 설정을 연결해 둡니다.

## 문제 해결과 완료

| 증상 | 먼저 확인할 내용 |
|---|---|
| 장치가 보이지 않음 | USB 연결, 컴퓨터의 권한과 **Detect Devices** 결과 |
| 직접 영상은 보이지만 ROS 화면이 없음 | 런타임 상태, 발행자, 그래프와 선택한 토픽 |
| 프리뷰가 멈춘 것처럼 보임 | 소스와 프레임 시각, 취득과 전달 속도 |
| 카메라 사용 중 | 점유 주체와 실행 중인 세션을 확인하고 해제 전 조율 |
| 자세 진단 성공 후에도 VIS가 대기 | 진단 모드와 카메라를 런이 요구하는 관측과 대조 |
| 판정 전에 이미지만 표시됨 | 같은 시도의 검토 상태와 판정 시각 |
| 배치는 확인됐으나 다음 사이클이 차단됨 | 제거, **Verification 2**, 폐기 근거와 안전 차단 상태 |

마지막으로 저장된 프로필, 실제 출처, 프레임 시각, 시편, 필요한 단계별 판정을 기록합니다. 장비 없이 실습했다면 모의 결과로 표시하고 실장비 확인은 미완료로 남깁니다. 다음은 [운영자 실습](user_manual.ko.md)입니다.
