<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: 프린터 등록과 검증, 전송 없는 슬라이싱, 종료 동작 검토, SPC 작업 추적과 미확인 요청 복구 절차.
source_of_truth:
  - runtime/web/templates/printer.html
  - runtime/web/static/printer.js
  - runtime/device_bridges/printer_fleet/bridge.py
  - runtime/device_bridges/printer_fleet/management.py
  - runtime/device_bridges/printer_fleet/dispatch.py
  - runtime/device_bridges/printer_fleet/artifact_delivery.py
  - runtime/utils/bambu_material_priority.py
  - runtime/experiments/support_free.py
  - runtime/experiments/specimen_queue.py
  - runtime/app/printer_wait_recovery.py
  - runtime/scripts/prepare_x2d_first_layer_lower_bed.py
  - runtime/scripts/import_printer_profile.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 3D 프린터 실습 — 저장·슬라이싱·확인 후 출력하기

[English](device_workspace_3dp_usage.en.md) · [튜토리얼 목록](first_autonomous_run.md)

## 목표와 준비

**Main → Device Workspaces → 3D Printer**(`/printer`)에서 어떤 모델과 프린터 설정으로 만든 파일인지 확인할 수 있게 준비합니다. **슬라이싱만 실습한다면 Step 4에서 마칩니다.** 기존 프린터 프로필과 슬라이서 프리셋, 런타임 서버에서 읽을 수 있는 STL 또는 지원 형식의 3MF가 필요합니다. 기본값을 저장하면 설치 환경의 설정이 바뀝니다. 공유 장비 설정을 변경할 권한이 없다면 조회만 하세요.

화면은 2026년 12월 22일에 촬영했습니다. 예시 값을 복사하기 전에 프린터, 재료, 시편, 픽업 경로에 맞게 검증한 설정을 확인하세요. 장비 없이 전체 순서를 연습하려면 [Virtual Lab 첫 실습](first_autonomous_run.ko.md)으로 시작하세요.

**전체 화면 둘러보기**

[장비 워크스페이스](../assets/device_workspace_usage/01_main_device_workspaces.png) → [프린터 콘솔](../assets/device_workspace_usage/02_3dp_console_overview.png) → [연결 및 출력 기본값](../assets/device_workspace_usage/03_3dp_print_defaults_connection.png) → [자동 배출 설정](../assets/device_workspace_usage/04_3dp_autoejection_handoff.png)

## Step 1 — 사용할 프린터 선택하기

![Printer fleet의 대상 프린터와 준비·실행 버튼](../gui/assets/screenshots/2026-12-22/printer.png)

**Printer fleet**에서 고유 프로필 ID와 시리얼 번호를 대조합니다. Main이나 SPC 보고서에서 프린터 탭을 바꾸면 화면에서 볼 대상이 바뀝니다. 실제 배정 설정은 프린터 작업공간에서 적용합니다.

1. **등록된 프린터**는 ID를 고른 뒤 **Apply**로 활성화하고 대상 장비를 다시 확인합니다. **LAN connection**에서 연결 정보를 수정했다면 **Set Bridge Connection**으로 저장합니다. 접근 코드를 비워 두면 기존 코드가 유지됩니다. **Reload Connection**은 저장된 값을 다시 읽습니다.
2. **새 프린터**는 **New printer → Printer registration**에서 **Registration name**, **Pickup station**, **Priority**를 입력합니다. 지원 장비는 **Bambu LAN · MQTT / FTPS**를 선택합니다. **LAN connection**에 호스트, 시리얼 번호, 기기 이름, 모델, 사용자 이름, LAN 접근 코드를 입력합니다. 로컬 별칭이 비어 있으면 기기 이름을 사용합니다. 프린터에서 LAN 전용 모드와 개발자 모드를 직접 확인한 뒤 항목을 체크합니다. **Save details → Apply** 순서로 진행합니다. 주소와 시리얼 번호가 다른 장비와 중복되지 않아야 합니다.
3. **경로 확인**은 픽업 위치를 먼저 저장하고 실제 **ActiveCam key**를 입력한 뒤 **Verify**를 누릅니다. 확인 창에서 프린터 ID, 위치, 로봇 경로, 카메라를 대조합니다. 이 단계는 상태를 읽고 카메라 연결 정보를 저장합니다. 로봇 동작 검증, 경로 비움 확인, 출력 승인은 별도 절차입니다.
4. **Assignment**에서 한 대로 고정할 때는 **Fixed**를 유지합니다. **Auto · approved printers**를 쓰려면 현재 선택한 장비를 포함해 활성화와 검증이 끝난 프린터만 체크하고 **Apply**를 누릅니다. 각 장비의 프린터 프로필, 배치, 재료를 확인한 뒤 실험 승인을 요청합니다. 검토한 장비 목록이나 설정이 바뀌면 다시 검토합니다.

![선택한 프린터의 LAN connection과 확인 항목](assets/screenshots/2026-12-22/printer-connection.png)

**모니터링 전용**은 새로 등록할 때 **Read only · monitoring only**를 선택합니다. **Refresh status**는 명령을 보내거나 활성 장비를 바꾸지 않고 LAN 보고를 기다립니다. **Registration → Save name**으로 별칭을 바꿀 수 있습니다. AX4LAB이 이 장비를 출력 배정에서 제외하며 프린터 자체의 LAN 권한은 그대로 유지됩니다.

| 구성 | 대조할 항목 |
|---|---|
| 공용 픽업 위치 | 모든 후보가 같은 위치와 ActiveCam을 사용해야 합니다. 실제 픽업 경로도 공용인지 확인합니다. |
| 좌우 독립 픽업 위치 | `printer_left`와 `printer_right`에 한 대씩 지정합니다. 작업셀에서 장비별 위치, 카메라, 실제 MTC 픽업 작업의 버전을 함께 검토합니다. |
| 출력 배정 가능 상태 | 최신 상태 보고, 승인된 프로필과 재료, 노즐, 서포트 지원 여부, 출력 가능 크기, 기존 점유를 확인합니다. 적합한 장비 중 우선순위 숫자가 작은 장비부터 검토합니다. |

**AMS / Material Slots**는 재료 슬롯 순서를 정합니다. 보고된 재료를 확인하고 ▲/▼로 순서를 바꾼 뒤 **Enable priority → Save priority**를 선택합니다. 프린터마다 저장된 순서를 확인하세요. 시작할 때 브리지가 해당 순서대로 재료가 들어 있는 슬롯을 찾고 요구 재료 및 슬라이스의 필라멘트와 대조합니다. 보고가 오래됐거나 호환 슬롯이 없으면 시작이 차단될 수 있습니다. 출력 도중 필라멘트는 이 설정으로 바뀌지 않습니다.

![AMS 우선순위와 등록 항목을 보여 주는 화면. MQTT 재료 보고가 없는 상태](../gui/assets/screenshots/2026-12-22/printer-materials.png)

**기존 설정 이관**이 필요하면 `runtime/`에서 `../.venv/bin/python -m scripts.import_printer_profile SOURCE DESTINATION`으로 지원되는 X2D PLA 0.4 mm FTPS 프리셋을 한 번 가져옵니다. 설치 루트 기준 첫 장비는 `memory/printer_profile.json`, 추가 장비는 `memory/printers/<id>/printer_profile.json`을 씁니다. 대상 파일이 이미 있으면 덮어쓰지 않습니다. 연결 정보와 프로필은 비공개로 관리하세요.

## Step 2 — 배치와 기본 출력 설정하기

1. **Print Defaults**에서 재료, 프린터 모델과 프로필, 노즐 지름, 층 높이, 베드 온도를 검증한 조건에 맞춥니다.
2. **Specimen placement**를 고릅니다. **Custom center X / Y**에는 시편의 **중심 좌표**를 mm로 입력합니다. 시편 전체가 베드에 들어가는지, 로봇이 집을 수 있는 위치인지 확인합니다.
3. 스커트·브림·래프트와 상하 캡 스킨을 확인합니다. 캡은 시편 표면을 바꾸고 압축 결과에 영향을 줄 수 있으므로 설계와 함께 기록합니다.
4. 서버의 **Bambu Source STL / 3MF Path**를 입력합니다. 생성물의 **Bambu Sliced Artifact Path**와 구분하세요.

![Print Defaults와 시편 중심 좌표](assets/screenshots/2026-12-22/printer-defaults.png)

배치가 바뀌면 원본을 다시 슬라이싱합니다. 기존 G-code에는 이전 좌표가 남아 있습니다.

## Step 3 — 시작·속도·보정 옵션 저장하기

![Print Start & Early Layers의 독립적인 시작 옵션](assets/screenshots/2026-12-22/printer-start-options.png)

**Print Start & Early Layers**에서 실험에 필요한 옵션을 확인합니다.

| 설정 | 확인할 내용 |
|---|---|
| 첫 층 설정 | 첫 층 높이, 속도, 베드 온도는 입력칸이 각각 따로 있습니다. |
| XYZ speed scale (%) | 1~100을 입력합니다. 100이면 감속하지 않습니다. 내부 키는 기존 이름 `xy_speed_scale_percent`를 씁니다. |
| Start-Point Prime | 사용 여부와 압출할 길이(mm)를 지정합니다. Z축 상승량과 구분합니다. |
| Layers 2–5 Speed Cap | 사용 여부와 제한 속도(mm/s)를 지정합니다. |
| Layers 1–5 Z Speed Cap | 출력 속도와 별도로 Z축 제한을 확인합니다. |
| 베드 레벨링과 유량 보정 | 시작 시 수행을 요청하는 옵션입니다. 실제 수행 여부는 장비에서 확인합니다. |

값을 입력하고 적용할 항목만 체크한 뒤 아래 **Test Specimen Defaults → Save Print Defaults**로 스크롤합니다. 이 공통 버튼으로 저장한 다음 페이지를 다시 열어 숫자와 체크 상태를 모두 확인합니다. 비활성 항목도 값은 남아 있을 수 있습니다. **Reset Fields**는 마지막으로 불러온 프로필을 복원합니다. 여기서 정하는 대체 시편 크기와 셀 크기는 BO 탐색 범위와 별도로 관리합니다. 저장해도 진행 중인 출력과 기존 파일은 바뀌지 않습니다.

## Step 4 — 출력하지 않고 슬라이싱하기

1. 원본 경로와 프린터 ID를 대조한 뒤 상단의 **Slice Bambu Artifact**를 누릅니다.
2. **Bridge Evidence Log**에서 성공 여부, 반환 경로, 해시, 배치 근거를 확인합니다. **Bambu Sliced Artifact Path**에 새 경로가 표시되는지 대조합니다.
3. 플레이트와 G-code에서 방향, 층, 서포트, 베드 접착 구조, 종료 동작을 확인합니다. 파일에 표시된 질량과 소요 시간은 슬라이서 추정치로 기록합니다.
4. 원본, 저장한 프로필, 결과 경로와 해시, 검증 결과를 남깁니다. **업로드와 MQTT 발행이 없었는지 확인한 뒤 슬라이싱 실습을 마칩니다.**

기존 경로가 표시돼 있어도 이번 요청이 성공했는지 응답에서 확인해야 합니다. 슬라이서 오류가 나면 실행 파일, 프리셋, 입력 경로, 실패 코드를 먼저 점검하세요.

### 선택 실습 — X2D 첫 층 파일 준비

`runtime/`에서 패치하지 않은 X2D 단일 플레이트의 여러 층짜리 원본 슬라이스로 별도 파일을 만들 수 있습니다. 서포트와 브림이 없는 지원 형식이어야 합니다.

```bash
../.venv/bin/python -m scripts.prepare_x2d_first_layer_lower_bed /absolute/path/to/source.gcode.3mf
```

`artifacts/bambu_cleanup_trials/`에 생긴 새 파일과 `report.json`에서 원본과 결과 해시, `printed_layers=1`, `park_z_mm=256`, `will_publish=false`를 확인합니다. `estimates_scope=full_source`는 원본 전체 작업의 추정치를 뜻합니다. 이 명령은 파일만 준비합니다. 나중에 별도 승인 후 실행하면 첫 층만 출력하고 베드를 내리며 작업자가 직접 제거해야 합니다. 전체 높이의 출력 가능 여부는 이 시험만으로 확인할 수 없습니다.

## Step 5 — 자동 배출을 별도로 검토하기

**Bambu G-code Autoejection → Post-print action**에서 픽업 계획에 맞는 종료 동작을 고릅니다.

| 선택 | 생성된 프로그램에서 확인할 내용 |
|---|---|
| **Default · Slicer shutdown** | 원래 슬라이서의 종료 루틴 |
| **Lower Bed · Z256, no ejection** | 시편은 베드에 남겨 둡니다. 마지막 하강 동작이 있고 밀기와 스윕이 없는지 확인합니다. |
| **Auto Ejection** | 제공자, 방향, Z 오프셋, 밀기 위치와 속도, 스윕 설정이 표시됩니다. 베드 온도 **High · 100 °C**는 재가열할 수 있습니다. |

![Auto Ejection을 선택해 온도와 밀기·스윕 항목을 펼친 화면](assets/screenshots/2026-12-22/printer-ejection.png)

1. **Fill Native G-code Defaults**는 화면에 기본값을 채웁니다. 각 항목을 확인하고 **Save Autoejection Config**로 저장합니다.
2. **Validate G-code Preview**로 패치 파일을 만들기 전에 루틴을 검토합니다.
3. 검토한 패치를 쓰려면 **Generate Patched Artifact**로 별도 파일을 만듭니다. 반환 경로, 해시, 마지막 동작, 검증 결과를 다시 확인합니다. 배출·스윕 시험 파일도 실행하면 장비가 움직입니다.

**이번 Live 실험에만 적용**하려면 Chat에서 대상 프린터와 **Lower Bed**, **This experiment only**를 지정합니다. 변경 내용을 검토하고 적용한 뒤 **Pending**을 확인하고 ORC 설정을 다시 봅니다. 기존 시편은 빈 베드만 내리는 별도 작업을 마친 뒤 시편을 놓고 배치를 확인합니다. 새 시편을 서포트 없이 출력하려면 실제 출력, 오버행 위험, 베드 하강과 픽업을 작업셀에서 함께 명시적으로 검토합니다. 시편 한 개에 서포트·브림·스커트·래프트가 모두 꺼진 슬라이스인지 확인합니다. 서포트 경로가 없어도 형상 위험 경고는 남을 수 있습니다.

## Step 6 — 실제 완료 증거와 시작 게이트 구분하기

![Physical Proof Package와 완료 감사 버튼](assets/screenshots/2026-12-22/printer-proof.png)

**Build Fail-Closed Proof Template**은 실제 관찰을 기록할 양식을 만들고 **Run Completion Audit**은 입력한 근거를 점검합니다. 대상 작업의 종료와 실제 베드 비움을 모두 확인한 뒤에만 **Mark Bed Clear**를 사용하세요. 시편이 남아 있으면 점유를 유지합니다. **Mark Not Clear**로 비어 있지 않음을 기록할 수 있습니다.

실험은 [ORC 계획과 Live의 SPC 인계](user_manual.ko.md#chat-campaign)를 따릅니다. **Review setup and route → Review workcell**에서 픽업 위치, 작업 버전, 카메라, 픽업 순서를 대조합니다. **Confirm workcell** 다음에 별도 실행 승인이 필요합니다. 같은 작업을 독립 실행 화면에서 중복 제출하지 마세요.

| 독립 실행 화면 | 확인할 내용 |
|---|---|
| **SPC Readiness**, **Pre-start Check** | 준비 조건, 차단 사유, 대상 프린터와 파일을 확인합니다. |
| **Upload Path Probe**, 전송, **Prepare HTTP Artifact** | 프린터 저장소에 접근하거나 준비한 파일을 내려받을 수 있게 만듭니다. 승인된 방식만 사용합니다. 관리형 HTTP 전송은 대상과 해시를 확인하고 만료되거나 프린터가 파일 전체를 내려받으면 닫힙니다. |
| **Print Command Draft** | 전송할 대상, 플레이트, 파일, AMS 매핑, 옵션을 미리 확인합니다. |
| **Start Gate Check** | 해당 파일의 현재 차단 사유와 권한을 조회합니다. |
| **Publish Start** | 실제 출력이 시작될 수 있습니다. 별도로 승인하고 감독하는 독립 출력에만 사용합니다. |

전송 URL은 비공개로 관리합니다. 완료와 정리 조건은 [Bambu 브리지](../../system/device_bridges/bambu_x2d_bridge.md)를 참고하세요.

## Step 7 — 런 소유 SPC 근거 확인하기

![선택한 런의 SPC 보고서](../gui/assets/screenshots/2026-12-22/live-specimen.png)

1. **Live → SPC → Report**에서 런 ID, 시편, 프린터, 위치, 파일과 작업 ID를 대조합니다. 전송 응답, 시작 결과, 마지막 상태 수신 시각, 진행률, 남은 시간, 카메라 시각을 나눠 봅니다.
2. 여러 시편이면 **Specimen queue**에서 시편 순번과 작업 번호, **Test** 순서를 확인합니다. 서로 의존하지 않는 설계는 검토한 독립 위치에서 병렬 출력할 수 있습니다. 계량과 압축은 한 번에 하나씩 진행합니다.
3. 최신 상태에서 해당 작업이 종료될 때까지 확인합니다. 예상 시간, 경과 시간, 정지 화면, 유휴 상태나 이전 작업의 완료만으로 이번 출력의 완료를 판단할 수 없습니다. 이송 전 종료 동작, 베드 상태, 비전 인계를 확인합니다.

![프린터 자체의 Control Gate와 Speed / Queue. 현재 상태 보고가 없는 예시](../gui/assets/screenshots/2026-12-22/printer-queue.png)

**확인한 범위**는 425번과 450번에서 각각 첫 층 출력까지입니다. 450번에서 압축과 다음 설계까지 이어진 사례는 빈 베드를 내리고 작업자가 기존 시편을 올린 뒤 시작했습니다. 425번 사례에는 복구가 필요했습니다. 새 50 mm 시편을 서포트 없이 끝까지 출력한 뒤 같은 물리 절차 전체를 마친 사례는 아직 없습니다. [측정값 확인 실습](user_manual.ko.md#measurement-audit)에서 근거를 확인하세요.

## 문제 해결과 완료

| 증상 | 먼저 확인할 내용 |
|---|---|
| 다시 열면 값이 달라짐 | 활성 ID와 **Save Print Defaults** 응답 |
| 배치나 속도가 그대로임 | 원본을 다시 슬라이싱하고 해시 비교 |
| 입력을 읽을 수 없음 | 런타임 서버의 경로, 실행 파일, 프리셋 |
| 배정 가능한 프린터가 없음 | 위치, 점유, 재료, 노즐, 크기, 프리셋. **배정 전** 재시도 가능한 대기에만 `retry` 사용 |
| 전송 성공 후 시작이 막힘 | 게이트 사유, 최신 승인, 재료 선택, 베드 상태 |
| FTPS·카메라·MQTT가 서로 다름 | 각 채널의 상태와 마지막 수신 시각 |
| 배정 후 응답이 사라짐 | 점유를 유지하고 원래 프린터와 런을 확인합니다. 시작 여부가 불확실할 때 재전송하지 마세요. |

### 미확인 작업 식별하기

작업 ID를 알면 원래 런의 [프린터 대기 복구](../gui/printer_wait_recovery.md)를 따릅니다. 수동 작업은 해당 작업의 종료 근거를 확보한 뒤 베드 비움을 확인해야 점유를 해제할 수 있습니다.

Chat에 **Not applied · Reconcile the previous printer job**이 표시되면 설정을 반복 적용하지 마세요. `runtime/`에서 `RUN_ID`를 원래 런 ID로 바꿉니다. 첫 번째 명령은 로컬 기록을 읽고, 두 번째는 보관된 빈 베드 하강 요청을 원래 프린터의 현재 상태와 대조합니다.

```bash
../.venv/bin/python -m app.printer_wait_recovery RUN_ID --inspect-claims
../.venv/bin/python -m app.printer_wait_recovery RUN_ID --compare-park
```

| 근거 | 해석 |
|---|---|
| `park_attempt` | 전송 번호, 고유 파일명, SHA-256을 보관된 요청과 대조합니다. |
| `previous_job` | 이번 요청 이전의 작업입니다. 이 작업 번호나 MQTT 전송 번호를 이번 시도의 작업 ID로 쓰지 마세요. |
| `matching_finish` 또는 `matching_cancel` | 새 작업 번호와 파일명이 일치하고 대기열이 비어 있습니다. 조회만으로 점유 해제나 시편 배치 승인은 이뤄지지 않습니다. |
| `rejection` | 일치하는 명시적 거절과 최신 경로 오류가 함께 기록됐습니다. 시간 초과나 빈 이력만으로 거절을 확정할 수 없습니다. |

결과가 불분명하면 원래 장비의 진단 기록을 확인합니다. 대조 결과가 허용하는 경우 `--compare-park --report-no-motion SUBTASK`로 작업자가 움직임을 보지 못했다는 관찰만 남길 수 있습니다. `SUBTASK`는 `park_attempt.subtask_name`을 사용합니다. 이 관찰로 작업 종료를 입증하거나 점유를 해제할 수 없습니다.

### 운영자가 독립 근거로 점유 해제하기

독립 확인을 마친 뒤에만 `../.venv/bin/python -m app.printer_wait_recovery RUN_ID --reconcile-claim evidence.json`으로 점유 해제를 검토합니다. 런 재개, 명령 전송이나 시편 배치 승인은 따로 이뤄집니다.

- 원본의 `action`을 포함한 `device_assignment`, 확인한 문자열 `task_id`, `reason`과 서로 다른 JSON 기록의 경로 `terminal_file`, `clearance_file`을 준비합니다.
- 두 기록의 `action`, `resource`, `station`, `printer_profile_id`, `task_id`가 일치해야 합니다. 각각 `timestamp`와 `verified: true`, 용도에 맞는 `kind` 값 `terminal` 또는 `clearance`를 넣습니다.
- **작업 번호가 늦게 확인된 경우**에는 문서와 두 기록 모두에 `outcome: "observed_park_terminal"`, `task_id: null`, 반환된 `park_attempt`를 넣습니다. 복구 시 프린터를 다시 조회해 해당 작업의 종료를 확인합니다.
- **거절이 기록된 경우**에는 세 파일 모두에 `outcome: "rejected_before_start"`와 `task_id: null`을 넣습니다. 두 확인 기록에는 조회한 `rejection`을 그대로 넣습니다.
- 위 두 특수한 경우 모두 두 확인 기록에 원래 `revision`과 최근 5분 이내의 시간대 포함 시각을 넣습니다. 위치 확인 기록에는 `station_clear: true`와 `pending_jobs: 0`도 필요합니다. 근거가 빠지면 점유를 유지합니다.

**종료된 실험의 빈 베드 하강 요청**에 한해 원래 실행 프로세스가 끝난 뒤 `../.venv/bin/python -m app.printer_wait_recovery RUN_ID --release-idle-park SUBTASK`로 해당 점유만 해제할 수 있습니다. 프린터와 픽업 위치를 다른 작업이 사용하지 않아야 합니다. 원래 프린터를 다시 조회해 대기열이 비었고 작업 번호 없이 유휴 상태이거나 이전 작업이 종료 상태인지 확인합니다. 진행 중, 일시 정지, 상태 불명일 때는 점유를 유지합니다. 기록에는 `idle_park_released`와 이전 명령의 결과 `unknown`이 남습니다. 같은 시도를 재전송하거나 배치를 승인하지 않습니다. 새 요청은 Live에서 다시 검토합니다.

## 다음 문서

- [프린터 관리](../../system/device_bridges/printer_fleet_bridge.md)
- [Bambu 설정과 구현](../../system/device_bridges/bambu_x2d_bridge.md)
- [SPC 에이전트 근거](../../system/agents/specimen_agent.md)
- [실행 프로필](../../system/runtime/test_mode.md)
- [운영자 실습](user_manual.ko.md)
