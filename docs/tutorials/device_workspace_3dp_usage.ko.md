<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Printer profile persistence, slicing-only verification and guarded physical execution.
source_of_truth:
  - runtime/web/templates/printer.html
  - runtime/web/static/printer.js
  - runtime/device_bridges/printer_fleet/bridge.py
last_verified: 2026-09-29
verified_against: fcfba9f
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 3D 프린터 실습 — 저장·슬라이싱·확인 후 출력하기

[English](device_workspace_3dp_usage.en.md) · [튜토리얼 목차](first_autonomous_run.md)

## 목표와 준비

출력 설정을 저장하고 **출력을 시작하지 않은 채** 슬라이싱 파일을 검증합니다.
실제 출력은 마지막의 별도 단계입니다.

- 프린터·슬라이서 프로필과 로컬 STL 또는 지원되는 3MF 입력을 준비합니다.
- 장비 작업에는 올바른 연결 정보와 현장 감독이 필요합니다. 장비 동작 범위도 비워 둡니다.

**Main → Device Workspaces → 3D Printer** 또는 `/printer`를 엽니다.
그림은 2026-09-29의 1920 × 1080 캡처입니다. 저장값 예시이지 권장 프로필이
아닙니다. 촬영 때문에 슬라이싱·전송·출력·설정 저장을 실행하지 않았습니다.

## Step 1 — 사용할 프린터 선택하기

**Printer fleet**의 **Device name**은 장비에 설정된 이름입니다. **Registration name**은 AX4LAB에서만 쓰는 별칭으로, 비워 두면 장비명으로 등록합니다. 배정에는 고정 ID를, 통신에는 **Protocol**을 사용합니다.

조회만 하려면 **New printer → Read only**를 선택하고 저장하세요. **Refresh status**는 현재 프린터를 바꾸거나 명령을 보내지 않고 LAN 상태 보고를 기다립니다. **Registration**에서 별칭만 바꿀 수 있습니다. 조회 전용 장비는 수동 출력이나 자동 배정에 사용할 수 없습니다. 이 제한은 AX4LAB에만 적용되며 장비의 LAN 접속 권한 자체는 바뀌지 않습니다.

1. **Device Workspaces**, **Printer fleet**, **Live → SPC → Report**에서 프린터 탭을 선택합니다. 탭은 조회 화면만 바꿉니다. 출력 대상을 바꾸려면 프린터 워크스페이스에서 **Output target**을 확인하고 **Apply**를 누르세요. Live에서 **Assigned**는 현재 작업에 배정된 프린터입니다. 다른 탭에는 해당 프린터의 대기열과 수신한 기록만 표시됩니다.
2. 두 번째 장비는 **New printer**를 누릅니다. 이름, 픽업 위치, 우선순위, 호스트, 시리얼 번호, 액세스 코드를 입력합니다. X2D는 **Bambu LAN · MQTT / FTPS**를 선택하고 **Save details**로 등록합니다. 같은 주소나 시리얼을 중복 등록할 수 없습니다.
3. 실제 프린터에서 LAN 모드와 개발자 모드를 확인하고 연결 설정을 저장합니다. **ActiveCam key**에 현재 실험의 카메라 키(기본값 `wrist`)를 입력하고 **Verify**를 누릅니다. 선택한 ID의 픽업 위치·로봇 경로·카메라가 실제로 맞는지 확인합니다. 통신 확인만 자동으로 진행되며 장비를 움직이거나 출력을 승인하지 않습니다.
4. 한 대만 쓰면 **Fixed**를 선택합니다. **Auto · approved printers**에는 현재 장비를 포함해 검증된 프린터만 선택하세요. 픽업 경로와 카메라를 공유할 때만 같은 위치를 씁니다. 좌우가 다르면 **Pickup station**을 각각 `printer_left`, `printer_right`로 지정하고 **Apply**를 누릅니다. 각 시편에 해당 위치의 작업과 카메라가 지정돼 있어야 합니다. 읽기 전용 장비는 자동 배정에서 제외됩니다.
5. 장비별 배치와 출력 설정을 확인한 뒤 실험을 승인합니다. 후보나 설정이 달라지면 다시 승인해야 합니다.

**배정 대기 시:** 픽업 위치, 진행 중인 작업, 소재, 출력 크기, 노즐과 프리셋을 확인하세요. 시작한 시편은 다른 프린터로 넘기지 않습니다. 수동 출력은 원래 장비에서 같은 작업 번호의 완료가 확인된 뒤 베드 확인으로 배정을 해제합니다. 배정 전 대기라면 준비 후 `재시도`라고 입력합니다. 시작 여부가 불확실하면 재전송하지 마세요.

**응답이 끊겼을 때:** 작업 ID가 있으면 기존 복구 절차에서 원래 장비와 작업을 대조합니다. ID가 저장되지 않았다면 운영자가 완료와 픽업 위치 비움을 각각 확인해야 합니다. 아래 명령은 배정만 해제합니다. 실험 재개나 출력은 하지 않습니다.

`python -m app.printer_wait_recovery RUN_ID --reconcile-claim evidence.json`

- `evidence.json`: 원래 `device_assignment`(원본 `action` 포함), 확인한 `task_id`(문자열), 사유 `reason`, 별도 JSON 파일 경로 `terminal_file`과 `clearance_file`.
- 각 파일에는 같은 `action`, `resource`, `station`, `printer_profile_id`, `task_id`와 확인 시각 `timestamp`, `verified: true`, 해당 `kind`(`terminal` 또는 `clearance`)를 기록합니다. 근거를 확인할 수 없으면 배정을 유지합니다.

**기존 설정 이관:** `runtime/`에서 `python -m scripts.import_printer_profile 원본파일 대상파일`을 한 번 실행합니다. 기존 첫 장비는 `memory/printer_profile.json`, 추가 장비는 `memory/printers/<id>/printer_profile.json`을 사용합니다. 원본과 이미 존재하는 대상 파일은 변경하지 않습니다. 연결 정보와 설정 파일은 공개하지 마세요.

## Step 2 — 배치와 기본 출력 설정하기

**Print Defaults**로 이동합니다.

1. 재료·프린터/노즐 프로필·레이어 높이·베드 온도를 실제 구성과
   검증한 실험에 맞춥니다.
2. **Specimen placement**를 고릅니다. **Custom center X / Y**는 시편 중심을
   mm로 입력합니다. 모서리 좌표와 혼동하지 않습니다.
3. skirt/brim/raft와 cap skin을 시편 설계에 맞게 확인합니다.
4. **Bambu Source STL / 3MF Path**에 슬라이싱할 모델 경로를 넣습니다.

![Print Defaults와 시편 중심 좌표](assets/screenshots/2026-09-29/printer-defaults.png)

**확인:** 단위·프로필·배치가 의도와 일치하고, 시편이 베드와 예정된 이송 경로에 맞게 배치됩니다.
X/Y를 바꾸면 원본 모델을 다시 슬라이싱해야 합니다.
기본값 저장만으로 기존 G-code 위치가 바뀌지 않습니다.

## Step 3 — 시작·속도·보정 옵션 저장하기

**Print Start & Early Layers**에서 필요한 항목만 조정합니다.

![독립적인 시작 옵션과 저장 버튼](assets/screenshots/2026-09-29/printer-start-options.png)

| 항목 | 확인할 의미 |
|---|---|
| First-layer override | 첫 층 높이·속도·베드 온도는 별도 입력 |
| XYZ speed scale (%) | 1 이상 100 이하, 100은 비율 조정에 따른 감속 없음 |
| Start-point prime | 독립 체크박스와 mm 단위 토출량; Z 상승량 아님 |
| Layer 2–5 speed cap | 별도 활성화와 mm/s 속도 |
| Early-layer Z cap | 설정된 초반 레이어 구간에 대한 독립 활성화 |
| Bed leveling / flow calibration | 요청 옵션이며 실제 보정 수행 증거와 별개 |

공통 비율은 **XYZ 이동**에 적용합니다.
저장 키는 호환성을 위해 `xy_speed_scale_percent`를 사용합니다.

1. 체크박스가 꺼져 있어도 원하는 숫자를 입력할 수 있습니다.
2. 적용할 옵션만 체크합니다.
3. **Save Print Defaults**를 누릅니다.
4. 새로고침 후 숫자와 체크 상태가 유지되는지 확인합니다.

**확인:** 저장값이 유지됩니다. 비활성 옵션의 값은 적용되지 않으며,
기존 파일·진행 중 출력도 바뀌지 않습니다.
**Test Specimen Defaults**는 대체 시편 설정이지 BO 탐색 범위 편집기가 아닙니다.

## Step 4 — 출력하지 않고 슬라이싱하기

1. 원본 경로가 원하는 시편을 가리키는지 확인합니다.
2. 상단 **Slice Bambu Artifact**를 누릅니다.
3. **Bridge Evidence Log**의 응답을 기다립니다.
4. 결과 파일 경로·해시·배치 검증을 확인합니다. 성공하면
   **Bambu Sliced Artifact Path**에 결과가 들어갑니다.
5. 생성 프로젝트/G-code와 제공된 슬라이서 질량·시간 근거를 확인합니다.

![상단 준비·실행 버튼](../gui/assets/screenshots/2026-09-29/printer.png)

**확인:** 업로드나 MQTT 발행 없이 슬라이싱 완료(sliced artifact ready) 결과가 남습니다.
슬라이싱만 검증하려면 여기서 끝냅니다. 경로만 적혀 있고 응답이 실패했다면
완료가 아닙니다. 원본 경로·슬라이서 실행 파일/프로필·실패 코드를 확인합니다.

## Step 5 — 자동 배출을 별도로 검토하기

승인된 자동 배출 구성을 준비할 때 **Bambu G-code Autoejection**을 봅니다.

1. provider·방향·push offset/lane·sweep 설정을 확인합니다.
2. 변경하면 **Save Autoejection Config**로 저장합니다.
3. **Validate G-code Preview**로 루틴을 검토합니다.
4. 배출이 포함된 파일을 만들 때 **Generate Patched Artifact**를 사용하고
   결과 경로와 검증 근거를 확인합니다.

![자동 배출 구성과 파일 생성](assets/screenshots/2026-09-29/printer-ejection.png)

**확인:** 파일 생성·검증 근거가 남습니다. 실제 배출 완료를 뜻하지는 않습니다.

- **Fill Native G-code Defaults**는 로컬 입력만 채웁니다. 저장·생성은 별도로 수행합니다.
- 배출·스윕 테스트 파일도 실행 시 장비를 움직입니다. 버튼 확인용으로 실행하지 않습니다.

## Step 6 — 실제 완료 증거와 시작 게이트 구분하기

![Physical Proof Package와 완료 감사](assets/screenshots/2026-09-29/printer-proof.png)

- **Build Fail-Closed Proof Template**는 증거 양식을 만들고 **Run Completion Audit**는 검사합니다. 어느 쪽도 실제 배출을 증명하지 않습니다.
- **Mark Bed Clear**는 베드 상태를 확인하는 진술이지 오류 해제 버튼이 아닙니다. 실제 상태를 확인한 후에만 사용합니다.

현장 감독하에 실제 출력할 때는 기존 Live 루프의 SPC 인계 경로를 우선 사용합니다.
단독 준비의 **Pre-start Check**, **Print Command Draft**,
**Start Gate Check**, **Publish Start**는 서로 다릅니다.

- 명령 초안 작성은 프린터 명령 실행이 아닙니다.
- 시작 게이트 통과는 출력 실행이 아닙니다.
- **Publish Start**는 실제 장비를 시작할 수 있어 슬라이싱 실습 범위 밖입니다.
- 업로드 경로 점검·전송도 프린터 접속이나 쓰기를 수행할 수 있습니다.

현재 준비된 파일·승인을 사용하고 과거 성공 근거로 대체하지 않습니다.
전송·정리·완료 계약은 [Bambu 브릿지](../../system/device_bridges/bambu_x2d_bridge.md)를 봅니다.

## Step 7 — 런 소유 SPC 근거 확인하기

Live의 **SPC → Report**에서 현재 작업 ID, 전송/시작 결과, 텔레메트리 시각,
남은 시간, 카메라, 출력 이후 인계 근거를 확인합니다.

![런에 속한 SPC 모니터링](../gui/assets/screenshots/2026-09-29/live-specimen.png)

**확인:** 근거가 이번 런·파일에 속합니다.

- 프린터가 유휴 상태이거나 이전 작업이 완료됐다는 이유로 이번 작업도 완료됐다고 판단하지 않습니다.
- 영상 정지는 출력 정지를 뜻하지 않습니다. 텔레메트리와 프레임 시각을 따로 확인합니다.

## 문제 해결과 완료

| 증상 | 먼저 확인 |
|---|---|
| 저장 후 체크 상태가 달라짐 | Save Print Defaults 응답·재로딩, 기존 파일과 구분 |
| 위치·속도가 안 바뀜 | 원본 재슬라이싱 및 새 파일/해시 사용 여부 |
| 슬라이서 입력 없음 | 서버 로컬 경로와 선택 프로필 |
| 업로드만 되고 시작 안 함 | 현재 시작 게이트의 차단 사유와 명시적 실행 승인 |
| FTPS·영상·MQTT 상태가 다름 | 채널별 상태와 최신성, 서로 대체 증거가 아님 |
| 배출 configured만 표시 | 설정·검증·실제 완료는 별개 |
| 문서 그림과 숫자가 다름 | 그림 대신 저장된 검증 프로필 사용 |

원본 경로·저장 설정·결과 경로/해시·검증 결과를 기록해 실습을 마칩니다.
슬라이싱만 한 실습은 그렇게 명시합니다.

## 다음 문서

- [Printer fleet](../../system/device_bridges/printer_fleet_bridge.md)
- [Bambu 설정과 구현](../../system/device_bridges/bambu_x2d_bridge.md)
- [SPC 근거](../../system/agents/specimen_agent.md)
- [실행 프로필](../../system/runtime/test_mode.md)
- [운영자 실습](user_manual.ko.md)
