<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Practical operator exercises for devices, evidence, recovery and read-only replay.
source_of_truth:
  - runtime/web/templates
  - runtime/web/static
  - runtime/app/main.py
  - runtime/app/routes/pages.py
  - runtime/app/routes/run_control.py
  - runtime/app/run_review_routes.py
last_verified: 2026-09-29
verified_against: fcfba9f
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 운영자 실습 가이드

[English](user_manual.en.md) · [첫 실행](first_autonomous_run.ko.md) · [튜토리얼 목차](first_autonomous_run.md)

## 시작 전

첫 가상 런을 마친 뒤 각 실습의 목표·버튼·완료 기준을 확인합니다.
첫 장비 설정은 숙련된 운영자와 진행합니다. 이 문서는 무인 로봇/UTM 동작을 승인하지 않습니다.

설치는 [Requirements](../project/REQUIREMENTS.md)를 따릅니다. 설치가 끝났으면
Linux 체크아웃 최상위에서 `bash runtime/install/run_local.sh`를 실행한 뒤
`http://localhost:7861`에 접속합니다. `ax4lab up`은 해당 체크아웃의 별칭을 명시적으로
설치한 경우에만 사용합니다. 기존 별칭은 다른 설치를 가리킬 수 있습니다.
프로필 설정과 이동 후 환경 재생성은 [설치 안내](../../runtime/install/README.md)를 따릅니다.
문서 실습 때문에 진행 중인 런을 재시작하지 않습니다.

기본 설정에서는 이 PC에서만 제어 서버에 접속할 수 있습니다. 원격 브라우저를 쓰려면
사용자를 인증하는 HTTPS 프록시에서 공개 호스트와 접속 방식을 유지하고, HTTP와
WebSocket 요청에 `Authorization: Bearer <AX4LAB_REMOTE_TOKEN>` 헤더를 설정하세요.
이 토큰은 모델·장비 인증 정보와 별개입니다. URL에 넣지 마세요.

그림은 2026-09-29의 1920 × 1080 캡처로, 과거 런과 유휴 상태도 포함합니다.
연결 정보·로컬 경로는 마스킹했습니다.

- 캡처는 새 물리 실험의 증거가 아닙니다.
- 화면의 숫자를 모든 장비의 기본값으로 사용하지 않습니다.

## Exercise 1 — 올바른 워크스페이스 찾기

### 모델을 사용하는 기능 실행 전

Main의 **Connection Settings ↗**에서 **Local LLM Connection** 또는
**API Connection**을 선택하고 **Add Endpoint**를 누릅니다. 고유한 엔드포인트 ID,
표시 이름, 접속 가능한 API 기본 주소, 서버가 받는 **Served model ID**를 직접 입력합니다.
필요하면 토큰을 넣고, 이미지 입력을 지원하는 경우 **Supports vision input**을 선택한 뒤
**Save Endpoint**로 등록합니다. 같은 모델 ID라도 주소가 다르면 별도의 엔드포인트로 등록할 수 있습니다.

로컬 엔드포인트의 **Server management target**은 AX4LAB이 시작·중지할
설정된 서버에만 연결합니다. 이 경우 **Current Mode**의 **Load / Unload**를
계속 사용합니다. 관리 대상을 지정하지 않은 외부 서버는 **Registered**로 표시되며,
서버가 있는 PC에서 직접 시작·중지합니다. 엔드포인트 등록 자체는 모델을 로드하거나 내려받지 않습니다.

**Load**는 기존 모델 배포를 재사용합니다. 기존 클러스터가 꺼져 있으면 먼저 켜며,
새 서버를 만들지는 않습니다. 저장된 배포 상태뿐 아니라 실제 서버가 선택한 모델을
제공하는지 확인한 뒤 성공으로 표시합니다. 실패하면 오류를 표시하고, 화면을 열거나
상태를 새로고침하는 것만으로는 클러스터를 켜지 않습니다.

오케스트레이터·워커 역할에는 모델 이름 대신 엔드포인트 ID를 선택합니다.
이전 fallback 엔드포인트도 교체하거나 비운 뒤 **Save & Apply**로 저장하고 각 역할을 테스트합니다.
**Edit**는 기존 ID를 유지하며, **Remove**는 역할과 fallback을 다른 엔드포인트로 바꾼 후에만
가능합니다. 등록을 제거해도 모델 파일은 삭제되지 않고 서버도 중지되지 않습니다.
`ax4lab backend vllm`을 선택하고 **Current Mode**에서 오케스트레이터와 워커의 모델을 확인합니다.
각 역할은 등록한 로컬 모델이 준비되면 해당 모델을 우선 사용합니다. **API Key → Loading**을
켜면 로컬 모델을 사용할 수 없을 때 새 요청에 API를 사용합니다. **Unloading**은 API 사용을
끕니다. 모듈에 직접 지정한 경로는 유지됩니다. 공용 키는 대화상자에 표시된 주소용으로만 저장합니다.
엔드포인트별 토큰은 Add/Edit에서 입력할 수 있습니다.

모델 서버는 다른 PC에 있어도 됩니다. 모델 파일을 AX4LAB PC로 복사할 필요는 없으며,
브라우저가 아닌 **AX4LAB 서버에서 접속할 수 있는 주소**를 사용합니다.
다른 PC라면 `localhost` 대신 해당 PC의 접속 가능한 주소를 넣습니다.
비전 에이전트용 워커는 이미지 입력도 지원해야 합니다. 연결 테스트는 짧은 텍스트
응답만 확인하며 실험이나 장비를 실행하지 않습니다.
자세한 조건과 오류별 확인 사항은 [원격 엔드포인트 연결 안내](../gui/gui.md#connect-a-model-server-on-another-machine)를 봅니다.

### 워크스페이스 이동

**목표:** 설정 화면과 그 설정을 사용하는 실험 런을 구분합니다.

1. Main에서 **Device Workspaces**로 스크롤합니다.
2. 설정하려는 장비를 고릅니다.
3. 런의 지시·승인·리포트는 Live GUI에서 처리합니다.

![메인 워크스페이스 목록](../gui/assets/screenshots/2026-09-29/main-workspaces.png)

| 작업 | 워크스페이스 | 따라 할 문서 |
|---|---|---|
| 출력 설정·슬라이싱·전송 | 3D Printer, `/printer` | [프린터 실습](device_workspace_3dp_usage.ko.md) |
| 포트·녹화·롤아웃 | Manipulation, `/lerobot` | 아래 실습 3–4 |
| UTM 카메라·ROS | Vision, `/device-bridge/vision-utm` | [비전 실습](device_workspace_vision_camera_bridge_usage.ko.md) |
| Windows 브릿지·Skills | Windows Automation, `/equipment/windows` | 실습 5 |
| BO 설정 | Bayesian Optimization, `/bo` | 실습 6 |
| 장비 인터록 | PLC Safety, `/plc` | [PLC 브릿지](../../system/device_bridges/plc_safety_bridge.md) |
| 축적 지식 | Knowledge, `/knowledge` | 실습 7 |

**완료 확인:** 다른 장비 동작을 시작하지 않고 기존 Live 런으로 돌아올 수 있습니다.
페이지를 연 것은 에이전트 단계 완료가 아닙니다.

### Chat에서 근거 찾기

**Auto**에서는 한국어와 영어로 질문할 수 있습니다. “자이로이드 논문 찾아줘”처럼 공개 자료나 최신 정보가 필요하면 자동으로 검색합니다. “우리 런과 논문을 비교해 줘”처럼 내부 자료가 섞이면 외부로 보낼 검색어를 확인하고 **Search**를 누르세요. 검색 서비스에는 대화 기록이나 런 대신 검색어만 전달됩니다. 선택한 언어 모델에는 질문이 전달되니 비밀번호 등은 입력하지 마세요.

- **Web**, **Papers**, **Check DOI**, **arXiv ID**를 직접 선택하면 입력한 검색어나 식별자를 조회한 뒤 Auto로 돌아갑니다. 웹 검색에는 Tavily 또는 Serper 설정이 필요합니다. 논문은 Crossref·OpenAlex·arXiv에서 찾습니다. DOI 일치는 서지정보만 확인한 것입니다. **Evidence**에서 초록이나 본문 발췌 등 실제로 읽은 범위를 확인하고, **Add to brief**로 출처를 초안에 추가하세요.
- **Wiki**와 **Workspaces**는 등록된 API에서도 사용할 수 있습니다. 매뉴얼, 장비 상태, 에이전트, 오류, 런 결과, 산출물은 localhost에서 로컬 모델을 사용할 때 조회합니다. 장비 상태는 마지막 기록이며 장비를 다시 조회하지 않습니다.
- 설정이나 코드 변경은 초안을 검토한 뒤 **Open in System**, 실험 요청은 **Open in ORC**로 옮깁니다. 직접 **To System**이나 **To ORC**를 선택해도 됩니다. ORC는 Orchestrator / Ask로 열립니다. 기존 입력은 덮어쓰지 않으며 자동으로 전송·승인·실행하지 않습니다. System 변경에는 로컬 모델과 기존 검토 절차가 필요합니다.

### Chat에서 실험 계획 만들기

같은 PC의 다른 브라우저에서 대화를 이어가려면 **Saved**를 확인한 뒤 Live의 **History**를 여세요. 로컬 브라우저는 한 사람의 기록을 공유합니다. **New chat**은 새 대화를 시작하고, **Temporary chat**은 대화 기록을 남기지 않습니다. 두 창에서 같은 대화를 수정했다면 **Save as new chat**으로 두 버전을 모두 남길 수 있습니다. 대화 기록과 Memory는 별개입니다. 첨부 파일·직접 검색·System 대화는 복원하지 않습니다.

텍스트 대화 중 모델이 **Research brief**나 실험 순서 제안(**ORC plan**)을 띄울 수 있습니다. 정보가 부족하면 한 항목만 묻습니다. **Add to message**는 답을 입력창에 넣을 뿐 전송하지 않습니다. 편집 중인 초안은 그대로 유지되며, **Create draft**를 눌러야 ORC에 전달됩니다.

1. Live가 대기 중일 때 Chat·ORC·Experimental Setup에서 **Research brief**를 열거나 **Graph**에서 같은 카드를 펼칩니다. Chat에서 내 메시지 아래의 **Plan with ORC**를 누르면 질문이 채워집니다. 같은 탭에서 화면을 옮겨도 편집한 내용은 유지됩니다. 모델과 질문·조건·참고 자료·미확인 사항을 확인하세요. 직접 적은 참고 자료는 검증된 근거가 아닙니다.
2. **Create draft**를 누르면 네 항목만 전달되고 같은 자리에서 **ORC review**가 열립니다. 추가 질문에는 ORC에서 답합니다. **Recheck**로 현재 모듈과 Setup을 대조하고 **Open graph**로 경로를 살펴보세요. 그래프가 만들어져도 실행에 필요한 기능이 없을 수 있습니다. Runtime IDE에서 같은 버전을 확인하세요. 이 단계에서는 장비가 작동하지 않습니다.

   Gemma가 초안을 작성하면 ORC의 **LangGraph Runtime Map**에 **Streaming · Draft only**가 표시됩니다. 모델이 단계를 제안하면 노드가, 전환 조건이나 다음 단계를 정하면 연결선이 나타납니다. **Fit**으로 지도를 화면에 맞추세요. **Replay**는 완성된 초안의 편집 순서를 다시 보여줄 뿐 실험을 실행하지 않습니다.

   첫 수정 후 신호가 없을 때의 분기나 모듈 간 데이터 전달에 새 문제가 드러나면 **Repairing route contracts**가 표시됩니다. ORC는 남은 시간 안에 같은 모델에 한 번만 더 수정을 요청합니다. **Route repair verified**는 경로 검증만 통과했다는 뜻입니다. 수정안을 검증하지 못하면 **Previous draft retained**가 표시되고 이전 초안이 유지됩니다. 측정 조건과 장비 준비 상태를 확인한 뒤 별도로 승인해야 하며, 수정만으로 실험이 시작되지는 않습니다.
3. **Keep alternative**로 현재 검토 결과를 보관하고 이름을 붙입니다. **New alternative**는 기존 승인을 이어받지 않고 새 초안으로 교체합니다. 설정이나 근거가 바뀌면 재검증하거나 새 계획을 요청합니다.
4. **Preview in Live Canvas**에서 제안한 측정 항목과 현재 사이클의 실측값을 구분해 확인하세요. **Unavailable**은 0이 아니라 자료가 없다는 뜻입니다. **Return to ORC**로 돌아가 보류 사유를 확인하세요. 복원한 비교안은 다시 검증해야 하며 이전 승인은 복원되지 않습니다.
5. **Export review**는 질문 원문을 제외한 검토 기록을 저장합니다. **Compare file**로 불러온 기록은 미검증으로 표시됩니다. 2~6개를 모아 **Export RPT**로 비교표를 받습니다. 표의 시간은 실험이 아닌 계획 작성·검증 시간입니다. 실행 중인 초안은 ORC에서 관리합니다.

**Save brief**는 네 입력 항목을 평문으로 저장합니다. **Load brief**로 다시 불러온 뒤 내용을 확인하고 새 초안을 만드세요. 그래프·측정 결과·승인은 가져오지 않습니다.

후속 질문은 원래 엔드포인트에서 이어가세요. 다른 모델에 전달하려면 새 초안의 내용을 다시 확인해야 합니다. **Recheck**는 Setup 요청값과 모듈에서 읽은 값, 제안된 측정 항목을 구분합니다. 고정값과 범위는 다르게 취급합니다. 추가 답변이나 수정 조건이 다르거나 검토가 만료된 경우, 파일에서 불러온 경우에는 참고용으로만 비교하세요. 같은 버전에서 **Keep alternative**를 다시 누르면 최신 검사 결과로 갱신됩니다.

## Exercise 2 — 가상 테스트에서 실제 장비로 전환하기

**목표:** 새 런을 시작하기 전에 물리 실행 범위를 정합니다.

1. Main의 **Test Mode Settings**를 엽니다.
2. **Installed Printer**, **Physical Print**를 비교합니다.
3. 각 에이전트 경계, 출력 본문·냉각, 자동 배출을 확인합니다.
4. 사용할 프로필만 저장하고 다시 읽어 확인합니다.
5. Live에 `테스트 모드, 실제 프린터` 또는 `테스트 모드, 실제 출력`으로
   선택한 경로를 명시합니다.

![출력 본문 없이 배출 경로를 사용하는 Installed Printer](assets/screenshots/2026-09-29/profile-installed.png)

![출력과 냉각을 수행하는 Physical Print](assets/screenshots/2026-09-29/profile-physical.png)

**완료 확인:** 승인된 계약과 선택한 프로필이 일치합니다.

- Installed Printer는 dry-run이 아닙니다. 배출과 후속 단계에서 실제 장비를 작동시킬 수 있습니다.
- 시편을 직접 공급할 때는 현재 확인 요청에 따라 시편을 놓거나 치운 뒤 응답합니다.
- Physical Print는 전체 출력 경로를 사용합니다.

실제 프린터 경로 통과만으로 첫 층 접착·전체 출력 시간·노즐 정리가 검증되지는
않습니다. 실제 출력은 별도 현장 감독하에 검증합니다. 프로필 변경은 다음
승인 런부터 적용됩니다. 상세는 [Test Mode](../../system/runtime/test_mode.md)를 봅니다.

## Exercise 3 — 로봇 포트 설정과 데모 한 편 녹화하기

**목표:** 녹화·학습·실험 실행을 구분하고 식별 가능한 로컬 데모를 만듭니다.

1. **Manipulation → Profile**에서 사용할 로봇 프로필을 선택합니다.
2. **2. Device Port Setup**을 펼쳐 follower·leader·카메라 저장값을 확인합니다.
3. 설정이 필요하면 대상 장치에서 **Baseline → ID Detect & Save** 순으로 화면
   안내를 따릅니다. 수동 설정은 **Manual Port Override**의 역할/카메라 키를
   고른 뒤 **Save Manual Port**를 사용합니다. 이 단계는 설정 저장과 장치 탐색입니다.
4. 동작 전에 [LeRobot 브릿지](../../system/device_bridges/lerobot_bridge.md)에 따라
   캘리브레이션과 카메라 점유 상태를 확인합니다.

![펼친 로봇 포트와 카메라 설정](assets/screenshots/2026-09-29/robot-devices.png)

5. **4. Local Paths**에 데이터셋 루트와 데이터셋 저장소 ID/로컬 이름을 지정합니다.
   새 녹화는 새 데이터셋 이름을 사용합니다. **Resume dataset**은 호환되는
   기존 데이터셋에만 사용하며, 폴더를 삭제하는 것은 재개 방법이 아닙니다.
6. **6. Recording**에서 **Task Instruction**, **Episodes**,
   **Episode Time (s)**, **Reset Time (s)**를 입력합니다.
   첫 녹화는 감독하에 한 에피소드만 진행합니다.
7. 로봇 동작 범위를 비운 뒤 **Start Record**를 누릅니다.

![녹화 입력과 에피소드 조작 버튼](assets/screenshots/2026-09-29/robot-recording.png)

8. **Save / Next →**는 수락, **Retry Current ←**는 현재 에피소드 재시도,
   **Finish Gracefully (Esc)**는 정상 종료입니다.
   **Force Stop**은 비상 정리이며 일반 저장 버튼이 아닙니다.
9. 학습 전에 동작 상태·로그와 데이터셋 저장 결과를 확인합니다.

**완료 확인:** 지정한 경로에 카메라·관절 채널을 포함한 에피소드가 저장됩니다.

- 프로세스 실행만으로 녹화 성공을 판단하지 않습니다.
- 실패하면 세션 로그·포트·캘리브레이션·데이터셋 이름을 확인합니다.
- 다른 세션이 점유한 장치를 재연결하거나 캘리브레이션을 삭제해 해결하려 하지 않습니다.

## Exercise 4 — 단독 인퍼런스와 에이전트 설정 구분하기

**목표:** 설정을 적용할 경로에 맞는 저장 버튼을 구분합니다.

1. 감독하의 단독 시험은 **10. Inference / Rollout**에서 설정합니다.
2. 정책 체크포인트·태스크·동작 주파수를 확인합니다.
3. 선형 보간과 RTC 사용 여부를 명시합니다. 보간 출력 Hz는 정책/동작 FPS와
   별개이며 입력 주파수보다 낮으면 안 됩니다. GUI 상한은 100 Hz입니다.
4. **Save Rollout Defaults**로 저장합니다. 주변이 안전할 때만 실행합니다.

![단독 롤아웃 설정](../gui/assets/screenshots/2026-09-29/lerobot-inference.png)

5. 루프에 사용할 값은 **11. Manipulation Agent Bridge**에서 설정합니다.
6. 해당 태스크를 선택하고 그 태스크의 정책·동작 주파수·옵션을 확인한 뒤
   **Save Task Defaults**를 누릅니다. 단독 설정 저장과 에이전트 태스크 저장은 별개입니다.

![태스크별 에이전트 브릿지 설정](../gui/assets/screenshots/2026-09-29/lerobot-agent-bridge.png)

**완료 확인:** 다음 세션의 태스크별 저장값이 의도와 일치합니다.
실행 중에는 MAN의 텔레메트리·정책 추적 정보·산출물(artifact)을 확인합니다.
3D 로봇 표시만으로 파지/배치 성공을 판단하지 않습니다.
루프가 MAN을 사용 중일 때 단독 롤아웃을 중복 실행하지 않습니다.

## Exercise 5 — Windows/UTM 자동화 준비하기

**목표:** 실행 승인 전에 실제 대상 화면과 장비 순서를 확인합니다.

1. **Windows Automation**에서 브릿지·worker 연결을 확인합니다.
   다른 UTM을 추가하려면 **Profile name**에 이름을 입력하고 **New Profile**을 누르거나 Enter를 누릅니다.
   아래 패널은 새 장비의 설정으로 전환됩니다. 해당 Worker를 페어링한 뒤
   **Profile & Worker → Apply**로 다음 실행에 사용할 조합을 저장합니다.
   프로파일 선택만으로 실행 중인 실험의 장비가 바뀌거나 장비가 작동하지는 않습니다.
   **Delete Profile**은 확인창에서 승인해야 사용자 프로파일을 목록에서 삭제합니다.
   기본·적용 중인 프로파일은 삭제할 수 없으며, 런이나 장비 작업 중에도 삭제가 차단됩니다.
   저장된 설정과 과거 실험 산출물은 보존합니다.
2. 수신 화면이 로그인·업데이트·다른 창이 아닌 의도한 UTM 앱인지 확인합니다.
   장비 운영자와 조율합니다.
3. 사용할 Skills와 증거를 읽습니다. 화면을 채우려는 목적으로 실행하지 않습니다.

![Windows 자동화 워크스페이스](../gui/assets/screenshots/2026-09-29/equipment-windows.png)

4. `/equipment/agent-manager`에서 **Equipment Flow**와 프로필을 확인합니다.
5. Skill 순서·Vision slot을 사용할 메소드와 대조합니다.
   [Equipment Agent](../../system/agents/equipment_agent.md),
   [Windows 브릿지](../../system/device_bridges/windows_pyautogui_bridge.md)를 따릅니다.
   실패한 동작을 건너뛰려고 실행 중인 흐름을 편집하지 않습니다.

![Equipment Agent Manager의 흐름 구성](../gui/assets/screenshots/2026-09-29/equipment-agent-manager.png)

**완료 확인:** 워커·화면·시험 방법·흐름이 일치하고 EQP 진입 전 관측 근거가
이번 런에 연결됩니다. 초록색 연결 표시는 압축·높이 복귀 완료를 뜻하지 않습니다.

## Exercise 6 — 한 후보를 설계부터 BO까지 추적하기

**목표:** 서로 다른 사이클의 결과를 섞지 않습니다.

1. Live의 **DSN → Report**에서 후보 ID, cell size, wall thickness,
   형상 파일, 제약 결과를 기록합니다.
2. **ANL → Report**에서 선택 사이클·SS/FD 축과 단위·원본 CSV·SEA 질량
   출처·실제 적분/변형률 근거를 확인합니다.
3. **BO → Report**에서 목적함수·최대화/최소화·관측 개수를 확인합니다.
4. GP가 있으면 2D/3D 평균·불확실성·획득함수·다음 후보를 봅니다.
5. **ANL → Artifacts → Data**에서 시편 ID나 CSV 파일명을 검색합니다.
   같은 이름의 파일은 **Cycle**과 **Attempt**를 확인한 뒤 엽니다.
   **Folders**는 원래 폴더 구조를 보여 주고, **All files**는 선택한 런의
   필터를 모두 해제합니다. Live에서 내보내기 아이콘을 누르면 파일 자체가
   아니라 검색 결과 목록이 JSON으로 저장됩니다.

![ANL 곡선과 물성 근거](../gui/assets/screenshots/2026-09-29/live-analysis.png)

![BO 포스테리어와 추천](../gui/assets/screenshots/2026-09-29/live-bo.png)

**완료 확인:** 설계 → 원본 측정 → 분석 물성 → BO 관측이 같은 ID로 이어집니다.

- 슬라이싱 전 질량 공란은 미확인 상태입니다. 이후에는 분석에 사용한 기록값을 사용하고 다른 형상의 추정치로 대체하지 않습니다.
- 추천 후보는 이미 실험한 시편이 아닙니다.
- 초기 LHS 단계에는 GP가 없을 수 있습니다.

[ANL](../../system/agents/analysis_agent.md), [BO](../../system/agents/bo_agent.md)를 참고합니다.

## Exercise 7 — 축적 지식의 출처 확인하기

1. **Knowledge → Wiki**를 엽니다.
2. 글을 선택하고 출처·적용 범위를 읽습니다.
3. **Source Library**로 원문 출처를 봅니다.
   Memory·Agent Delivery는 별도 조회 화면이지 추가 물리 센서가 아닙니다.

![출처가 연결된 Knowledge Wiki](../gui/assets/screenshots/2026-09-29/knowledge-wiki.png)

**완료 확인:** 과거 정보·절차 설명·현재 실험 근거를 구분할 수 있습니다.
Wiki의 문장이 오늘의 장비 실행을 증명하지 않습니다.
비공개 화면은 접근 권한이 필요하며 401 인증 오류를 우회하지 않습니다.
[Knowledge 운영](../../system/knowledge/markdown_memory_operations.ko.md)을 참고합니다.

## Exercise 8 — 같은 런을 진단하고 재개하기

1. run ID·cycle·agent와 정확한 미해결 사유를 기록합니다.
2. 해당 에이전트의 **Timeline**, **Artifacts**, 필요시 **Backend**를 봅니다.
3. 실제 원인인 연결·입력·물리 상태를 수정하며 현재 근거를 보존합니다.
4. 런타임이 복구를 제공하면 기존 **Resume**을 사용합니다.
5. 같은 run ID·의도한 재개 지점·새 근거를 확인합니다.

![멈춘 단계를 찾는 Timeline](../gui/assets/screenshots/2026-09-29/live-timeline.png)

**완료 확인:** 완료 플래그를 복사한 새 런이 아니라 기존 런의 복구로 기록됩니다.
Resume은 복구 가능한 단계를 반복할 수 있으므로 물리 동작의 단 한 번 실행을 보장하지 않습니다.

- 동작 승인 전에 요청 경로와 실제 장비 상태를 확인합니다.
- 과거 실패 기록을 삭제하거나 PLC를 무조건 해제하지 않습니다.
- Start를 Resume 대신 사용하지 않습니다.

[런타임 흐름·복구](../../system/runtime/closed_loop_and_pages_reference.md)를 참고합니다.

## Exercise 9 — 읽기 전용 다시보기 열기

1. Main에서 **Mode = replay**를 고릅니다.
2. **Experiment session → Start**로 새 창을 엽니다.
3. Contract 영역의 시점 선택을 사용합니다.
4. 좌우 키는 저장 시점, 상하 키는 존재하는 사이클 사이를 이동합니다.
   텍스트 입력란이나 선택 메뉴를 조작할 때는 이 단축키가 적용되지 않습니다.

![Main의 Replay 세션 선택](assets/screenshots/2026-09-29/main-replay.png)

![기존 Live 구조를 사용하는 Replay](../gui/assets/screenshots/2026-09-29/replay.png)

**완료 확인:** **REPLAY** 표시와 선택 run/cycle/point가 바뀌고 장비 동작은 없습니다.
없는 스냅샷을 새 카메라 촬영으로 채우지 않습니다.
파일은 선택 시점 이후에 생성됐을 수도 있으므로 시점 근거와 일반 보관 파일을
구분합니다. [Replay](../gui/run_replay.md)를 참고합니다.

## Exercise 10 — 루프를 바꾸지 않고 런타임 구조 살펴보기

1. `/ide`에서 그래프와 노드/모듈 설정을 읽습니다.
2. 연결 계약과 관련 실행 근거를 찾아봅니다.
3. 별도의 개발 작업에서만 draft validation/compile/dry-run 후 저장 버전 적용을
   진행합니다. 이 실습에서는 편집본을 활성화하지 않습니다.

![Runtime IDE 그래프와 검사 영역](../gui/assets/screenshots/2026-09-29/ide-graph.png)

생성한 핸들러의 소스가 바뀌었거나 이전 등록 정보에 해시가 없으면 코드를 다시 검토하고
등록하세요. 등록만으로 실행 환경이 격리되지는 않으므로 신뢰할 수 있는 코드만 사용합니다.

**완료 확인:** UI 리포트·모듈 구현·패키지 연결 계약·실행 그래프를 구분합니다.
화면 표시 정보 변경이 장비 권한을 부여하지 않습니다.
[Runtime IDE](../../system/runtime/runtime_ide.md), [모듈화](../../system/modularity.md),
[Module Management 화면](../../system/runtime/gui/visual_structure.md)을 참고합니다.

## 완료 체크와 추가 문서

### 선택 기능: Equipment computer use — 합성 검증만 완료

기본값은 **Skill flow**(`skill_flow`)입니다. Equipment Workspace 또는 Runtime
IDE의 Equipment 화면에서 올바른 Profile을 선택한 뒤 **Computer use**와 제한을
저장합니다. 기본값은 64턴, 요청 제한 120초, 화면 최대 나이 150초이며 허용 범위는
각각 1–256, 1–300, 1–600입니다. 저장은 다음 실행에만 적용되고 실행 중 설정은
고정됩니다. Vision Link와 기존 검증은 독립적으로 유지됩니다. 설정 저장과 준비
상태 확인은 실행이나 모델 시작·로드를 수행하지 않습니다.

실행 전 별도 승인된 Windows worker 업데이트가 필요합니다. 준비 상태에서
`computer_use_v1`을 확인하고, 등록 프로그램을 쓰면
`computer_use_limits.program_hash_binding`도 확인합니다. 예전 단일 파일 worker는
기존 실행만 지원할 수 있습니다. 이미 구성된 vision 지원 OpenAI 호환/vLLM
endpoint를 선택합니다. 다른 모델/provider로 자동 전환하지 않으며 준비 상태는
메타데이터 확인이지 모델 품질 검증이 아닙니다.

Workspace에서 정확한 편집 가능 Skill 버전을 선택하여 **Workflow Editor**를
엽니다. `workflow.computer_use`에 정확한 창 제목, 대상·동작과 픽셀 해시 앵커,
보호·마스킹 영역, 허용 키·키 조합·런타임 값, 등록 프로그램과 실제 완료 조건을
작성합니다. **Apply → Check → Save** 후 기존 compile/validate/deploy 절차를
따릅니다. 배포 버전은 수정할 수 없습니다. 합성 좌표를 실제 장비에 복사하지
마세요. 물리 동작은 등록 프로그램으로, 근거 검사는 읽기 전용 프로그램으로
선언합니다. 자세한 권한·worker 조건은
[브리지 참조](../../system/device_bridges/windows_pyautogui_bridge.md#optional-computer-use-protocol)를 확인합니다.

모델의 완료 응답만으로 성공하지 않습니다. worker 완료 조건과 lease 해제 확인이
필요하며 기존 Vision·현재 cycle CSV·clearance 검증도 유지됩니다. 실행의
턴/observation, receipt, verification과 해시로 연결된 `output_artifacts` /
`request_log_ref`를 확인합니다. 실패 시 이 자료와 worker ledger를 보존합니다.
효과가 불명확한 동작, 중단된 요청, 재시작으로 잃은 lease는 숙련 운영자가 실제
화면·장비·기록을 대조해야 합니다. 새 ID로 재시도하거나 기록을 삭제하지 말고,
timeout을 미실행 근거로 보지 마세요. 자동 reset API는 없고 해제 실패도 성공이
아닙니다.

중지하려면 다음 실행용 설정을 **Skill flow**로 저장합니다. 진행 중이거나 효과가
불명확한 실행의 잠금 해제·기존 모드 전환은 하지 않습니다. 공개
`computer_use_demo_v1` fixture는 테스트 임시 경로의 합성 이미지와 결과 파일만
사용하고 운영 Profile에 자동 설치하지 않습니다. 실제 모델 추론, Windows
focus/DPI, 실제 UTM 하드웨어 검증은 수행하지 않았습니다. 이 코드는 UI-TARS
모델 의존성이 없는 독자 Python 통합이며 고정 upstream 설계 참조는 위 브리지
문서에 있습니다.

- 새 런 전에 물리 실행 범위를 선택할 수 있습니다.
- 프린터·단독 롤아웃·에이전트 태스크별 저장 버튼을 구분합니다.
- 한 후보의 원본 근거와 보관 파일을 찾을 수 있습니다.
- Resume, 새 Start, 읽기 전용 Replay를 구분합니다.
- 과거 스크린샷을 현재 물리 증거로 사용하지 않았습니다.

보관할 때 `runs/<run-id>/`와 참조 산출물을 함께 유지합니다.
`memory/`의 연결·설정에는 비밀정보가 있을 수 있으므로 공개 첨부하지 않습니다.

개발 환경·테스트·기여 절차는 [CONTRIBUTING](../project/CONTRIBUTING.md),
전체 화면 지도는 [GUI 구조](../../system/runtime/gui/visual_structure.md)를 참고합니다.
