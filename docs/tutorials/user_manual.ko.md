<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: ORC에서 연속 실험을 검토하고 LangGraph 셋업을 저장한 뒤 측정 근거와 원래 런의 복구 경로를 확인하는 실습.
source_of_truth:
  - runtime/web/templates
  - runtime/web/static
  - runtime/app/main.py
  - runtime/app/unified_conversation.py
  - runtime/agents/harness/turn_trace.py
  - runtime/app/routes/pages.py
  - runtime/app/routes/run_control.py
  - runtime/app/run_review_routes.py
  - runtime/app/routes/tutorials.py
  - runtime/reporting/research.py
  - runtime/workshops/harness/compare.py
  - runtime/workshops/harness/12_Reproduce_a_report.ipynb
  - runtime/app/research_setups.py
  - runtime/app/workcell_review.py
  - runtime/app/planning_schedule.py
  - runtime/experiments/specimen_queue.py
  - runtime/orchestrator/operator_followups.py
  - runtime/web/static/tool_evidence.js
  - runtime/web/static/saved_runs.js
last_verified: 2026-12-28
verified_against: cc2fab9 working tree for report export and workshop replay, d6df050 for the earlier walkthrough captures
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 운영자 실습 가이드

[English](user_manual.en.md) · [첫 실행](first_autonomous_run.ko.md) · [튜토리얼 목차](first_autonomous_run.md) · [Jupyter 하네스 실습](harness_workshop.ko.md)

장비 연결 없이 실습하려면 **Tutorials → Lab setup & reproduction**을 엽니다. 10~12번에서 40분 동안 실습 환경을 만들고 가상 실험과 보고서 재현을 진행합니다. Offline kit에 실행 예제가 포함돼 있습니다.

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
이 토큰은 모델·장비 인증 정보와 별개입니다. URL에 넣지 마세요. 실험 셋업 관리처럼 로컬 전용인 기능은 AX4LAB 서버에서 `localhost` 또는 `127.0.0.1`로 Live에 직접 접속해야 합니다.

2026년 12월 22일 캡처는 격리한 환경에서 화면 위치를 안내하기 위한 예시입니다. 실제 운영에는 해당 장비에 저장된 설정과 최신 상태를 사용하세요. 필요한 단계로 바로 가려면 [ORC 실험 계획](#chat-campaign), [실험 설정 저장과 복원](#setup-versions), [진행 중인 실험 확인](#follow-up), [측정값 검토](#measurement-audit)를 선택합니다.

| 현재 상황 | 열 화면 | 결과 |
|---|---|---|
| 아이디어와 참고 자료가 있음 | **Chat → Research brief** | 수정할 수 있는 글과 경로 제안 |
| 사용할 실험 경로가 정해짐 | **Chat → ORC** | 현재 세션에서 조건 검토와 실행 판단 |
| 이름을 붙여 저장한 계획이 있음 | **Setups** | 저장한 그래프 버전과 입력값으로 새 초안 작성 |
| 중단한 실험이 있음 | **Saved runs** | 같은 런의 복구 가능한 지점 조회 |
| 끝난 실험을 비교하고 싶음 | **Replay** 또는 **Virtual Lab → Progress** | 저장된 기록 재생 또는 비교 |

## Exercise 1 — 올바른 워크스페이스 찾기

### 모델을 사용하는 기능 실행 전

1. Main의 **Connection Settings ↗**에서 **Local LLM Connection** 또는 **API Connection**을 고르고 **Add Endpoint**를 누릅니다. 고유한 **Endpoint ID**, 표시명, **API base URL**(일반적으로 `/v1`로 끝남), 서버가 받는 정확한 **Served model ID**를 입력합니다. 다른 PC의 모델은 AX4LAB 서버에서 접속할 수 있는 주소를 씁니다. 가중치는 모델 서버에 그대로 둘 수 있습니다.
2. 필요하면 토큰을 넣습니다. 토큰을 비우면 주소가 같을 때만 저장된 값이 유지됩니다. 이미지 입력을 지원할 때 **Supports vision input**을 체크하고 **Save Endpoint**로 등록합니다. 같은 모델을 여러 주소에 별도 등록할 수 있습니다.
3. **Role Assignments**에서 **Orchestrator endpoint**와 **Worker / vision endpoint**를 등록 ID로 지정합니다. **Optional fallback endpoints**까지 확인한 뒤 **Save & Apply**로 저장합니다. 역할마다 **Test role → Test Connection**을 진행합니다. 짧은 텍스트 요청을 보내므로 API 비용이 발생할 수 있습니다. 이미지 입력 지원은 별도로 확인합니다.
4. **Current Mode**에서 두 역할의 연결 대상과 실제 제공 중인 모델을 확인합니다. **Save & Apply**로는 역할 배정을 변경하고, Main의 **Inference**에서 추론 방식을 선택합니다. CLI가 설치돼 있다면 `ax4lab backend vllm`으로 로컬 백엔드를 선택할 수 있습니다.

![엔드포인트와 역할을 선택하는 Connection Settings](../gui/assets/screenshots/2026-12-22/llm-connections.png)

**Server management target**은 AX4LAB이 관리할 서버에만 설정합니다. **Load**는 기존 클러스터가 꺼져 있으면 가동한 뒤 실제 모델 제공 여부를 확인합니다. 관리 대상 없이 **Registered**로 보이는 외부 서버는 해당 PC에서 관리합니다. 등록이나 상태 새로고침만으로 모델을 설치하거나 로드하지 않습니다.

로컬 우선 경로에서 **API Key → Loading**을 켜면 로컬 모델을 사용할 수 없을 때 새 요청에 API를 쓸 수 있습니다. **Unloading**은 API 사용을 끄며 모듈에 직접 지정한 경로가 우선합니다. 공용 키는 대화상자에 표시된 주소에만 사용합니다. **Edit**는 등록 ID를 유지합니다. **Remove** 전에 역할과 대체 엔드포인트를 재배정하세요. 등록을 제거해도 서버와 모델 파일은 유지됩니다. [원격 엔드포인트 연결 안내](../gui/gui.md#connect-a-model-server-on-another-machine)를 참고하세요.

### 워크스페이스 이동

**Main → Device Workspaces**를 엽니다. 설정마다 저장하는 작업공간이 다릅니다. 실행을 지시하고 결과를 볼 Live 창은 그대로 둡니다.

![Device Workspaces와 Experiment devices](../gui/assets/screenshots/2026-12-22/main-workspaces.png)

| 워크스페이스 | 등록하거나 확인할 항목 |
|---|---|
| [Design](../gui/design_workspace.md) · `/design` | 형상 프로필과 리비전, 방향, 최종 STL |
| [3D Printer](device_workspace_3dp_usage.ko.md) · `/printer` | 프린터, 픽업 위치, 재료와 슬라이싱 프로필 |
| Manipulation · `/lerobot` | RS 태스크 리비전 또는 LeRobot 장치와 정책. 실습 3~4 참고 |
| [Serial Communication](../gui/serial_communication.md) · `/serial` | CAS 저울과 QM100T 수신 데이터 |
| [Vision](device_workspace_vision_camera_bridge_usage.ko.md) · `/device-bridge/vision-utm` | UTM 카메라와 ROS 영상 |
| Windows Automation · `/equipment/windows` | UTM 프로필, Windows 워커, Skill 버전. 실습 5 참고 |
| Bayesian Optimization · `/bo` | 목적함수, 초기 설계, 획득함수 |
| [PLC Safety](../../system/device_bridges/plc_safety_bridge.md) · `/plc` | 인터록과 현재 오류 |
| Knowledge · `/knowledge` | Source Library, Wiki, 보관한 참고 자료 |

새 런에 쓸 장비는 Main의 **Experiment devices**에서 **Robot**과 **UTM**을 하나씩 선택합니다. **Apply**로 선택을 적용합니다. **Pin**은 상속한 값을 명시적으로 고정합니다. 왼쪽·오른쪽 태스크 리비전, CAS 연결, 회수 태스크를 확인하세요. **Saved only**는 저장된 목록을 읽은 상태입니다. 동작 전에 실제 준비 상태를 확인합니다. 프린터 탭을 바꾸면 조회 대상만 바뀝니다. 배정 방식은 프린터 작업공간에 저장합니다.

저울은 **Serial Communication → CAS MWII Plus**에서 프로필을 고릅니다. 새로 등록하려면 이름을 입력하고 **New**를 누른 뒤 포트와 통신 설정을 확인해 **Set**으로 저장합니다. 장치를 사용할 수 있다면 **Connect** 후 **Read once**로 `P` 요청 한 번을 보냅니다. CAS는 자체적으로 시편을 식별하지 않습니다. RS 이송 시에는 사용 가능한 CAS 프로필 하나만 두고 현재 리비전으로 연결한 뒤 폴링을 끕니다. 이송 단계가 영점 확인과 계량을 담당하므로 별도 포트를 열거나 폴링을 시작하지 마세요. QM100T 시리얼은 수신 전용입니다. 시험과 원본 파일 수집은 Windows 워커가 담당합니다. [장비 등록](../gui/gui.md#register-devices)을 참고하세요.

### Chat에서 근거 찾기

**Auto**에서는 한국어와 영어로 질문할 수 있습니다. “자이로이드 논문 찾아줘”처럼 공개 자료나 최신 정보가 필요하면 자동으로 검색합니다. “우리 런과 논문을 비교해 줘”처럼 내부 자료가 섞이면 외부로 보낼 검색어를 확인하고 **Search**를 누르세요. 검색 서비스에는 대화 기록이나 런 대신 검색어만 전달됩니다. 선택한 언어 모델에는 질문이 전달되니 비밀번호 등은 입력하지 마세요.

- **Web**, **Papers**, **Check DOI**, **arXiv ID**를 직접 선택하면 입력한 검색어나 식별자를 조회한 뒤 Auto로 돌아갑니다. 웹 검색에는 Tavily 또는 Serper 설정이 필요합니다. 논문은 Crossref·OpenAlex·arXiv에서 찾습니다. DOI 일치는 서지정보만 확인한 것입니다. **Evidence**에서 초록이나 본문 발췌 등 실제로 읽은 범위를 확인하고, **Add to brief**로 출처를 초안에 추가하세요.
- **Wiki**와 **Workspaces**는 등록된 API에서도 사용할 수 있습니다. 매뉴얼, 장비 상태, 에이전트, 오류, 런 결과, 산출물은 localhost에서 로컬 모델을 사용할 때 조회합니다. 장비 상태는 마지막 기록이며 장비를 다시 조회하지 않습니다.
- 설정이나 코드 변경은 초안을 검토한 뒤 **Open in System**, 실험 요청은 **Open in ORC**로 옮깁니다. 직접 **To System**이나 **To ORC**를 선택해도 됩니다. ORC는 Orchestrator / Ask로 열립니다. 기존 입력은 덮어쓰지 않으며 자동으로 전송·승인·실행하지 않습니다. System 변경에는 로컬 모델과 기존 검토 절차가 필요합니다.

### 답변의 처리 과정과 근거 확인하기

1. **Live → Evidence → Review a saved cycle**에서 런과 사이클을 고릅니다. **Ask in Chat**을 누른 뒤 “시편 질량, 평가에 사용한 최대 하중, 이송 시도 횟수를 알려 줘”처럼 질문을 보내세요. 저장된 사이클 검토에는 연결된 로컬 모델을 사용합니다.
2. 답변을 기다리는 동안 진행 표시를 누르거나, 답변 옆 **Inspect request**를 누릅니다. **Harness**에 실제로 보고된 모델 호출, 담당 에이전트, 도구 결과와 소요 시간이 표시됩니다. Chat에서 에이전트 이름을 누르면 해당 작업으로 이동합니다. 병렬 호출은 시간이 겹치므로 전체 소요 시간은 요청 상단에서 확인하세요.
3. 답변의 **Evidence**를 엽니다. 지원되는 UTM 기록에서 **Load–displacement curve**를 펼치면 전체 곡선을 볼 수 있습니다. 평가 한계가 기록돼 있으면 **Full curve**와 해당 평가 구간을 전환할 수 있습니다. **Source CSV**로 원본을 열고 **View request**와 **Show in Chat**으로 같은 대화에 돌아갈 수 있습니다.

저장된 사이클의 원래 실험 작업은 Harness의 **Recorded tasks**에서 펼쳐 볼 수 있습니다. **All requests**는 대화의 요청 목록으로 돌아갑니다. **Run activity**는 현재 실험의 작업을 따로 표시합니다. **Roles & tools**에서는 모듈이 선언한 도구를 확인합니다. 탭을 바꾸거나 도구를 선택해도 실행되지 않습니다. 도구를 직접 실행하려면 **MCP tool catalog → Use in chat**에서 JSON을 확인한 뒤 **Run tool**을 선택하세요.

### Chat에서 실험 계획 만들기

같은 PC의 다른 브라우저에서 대화를 이어가려면 **Saved**를 확인한 뒤 Live의 **History**를 여세요. 로컬 브라우저는 한 사람의 기록을 공유합니다. **New chat**은 새 대화를 시작하고, **Temporary chat**은 대화 기록을 남기지 않습니다. 두 창에서 같은 대화를 수정했다면 **Save as new chat**으로 두 버전을 모두 남길 수 있습니다. 대화 기록과 Memory는 별개입니다. 첨부 파일·직접 검색·System 대화는 복원하지 않습니다.

텍스트 대화 중 모델이 **Research brief**나 실험 순서 제안(**ORC plan**)을 띄울 수 있습니다. 정보가 부족하면 한 항목만 묻습니다. **Add to message**는 답을 입력창에 넣을 뿐 전송하지 않습니다. 편집 중인 초안은 그대로 유지되며, **Create draft**를 눌러야 ORC에 전달됩니다.

1. Live가 대기 중일 때 Chat·ORC·Experimental Setup에서 **Research brief**를 열거나 **Graph**에서 같은 카드를 펼칩니다. 브리프의 **Use a chat message…**에서 내 메시지를 선택하면 연구 질문만 채워지고 나머지 입력값은 유지됩니다. 같은 탭에서 화면을 옮겨도 편집한 내용은 유지됩니다. 모델과 질문·조건·참고 자료·미확인 사항을 확인하세요. 직접 적은 참고 자료는 검증된 근거가 아닙니다.
2. **Create draft**를 누르면 네 항목만 전달되고 같은 자리에서 **ORC review**가 열립니다. 추가 질문에는 ORC에서 답합니다. **Recheck**로 현재 모듈과 Setup을 대조하고 **Open graph**로 경로를 살펴보세요. 그래프가 만들어져도 실행에 필요한 기능이 없을 수 있습니다. Runtime IDE에서 같은 버전을 확인하세요. 이 단계에서는 장비가 작동하지 않습니다.

   Gemma가 초안을 작성하면 ORC의 **LangGraph Runtime Map**에 **Streaming · Draft only**가 표시됩니다. 모델이 단계를 제안하면 노드가, 전환 조건이나 다음 단계를 정하면 연결선이 나타납니다. **Fit**으로 지도를 화면에 맞추세요. **Replay**는 완성된 초안의 편집 순서를 다시 보여줄 뿐 실험을 실행하지 않습니다.

   첫 수정 후 신호가 없을 때의 분기나 모듈 간 데이터 전달에 새 문제가 드러나면 **Repairing route contracts**가 표시됩니다. ORC는 남은 시간 안에 같은 모델에 한 번만 더 수정을 요청합니다. **Route repair verified**는 경로 검증만 통과했다는 뜻입니다. 수정안을 검증하지 못하면 **Previous draft retained**가 표시되고 이전 초안이 유지됩니다. 측정 조건과 장비 준비 상태를 확인한 뒤 별도로 승인해야 하며, 수정만으로 실험이 시작되지는 않습니다.
3. **Keep alternative**로 현재 검토 결과를 보관하고 이름을 붙입니다. **New alternative**는 기존 승인을 이어받지 않고 새 초안으로 교체합니다. 설정이나 근거가 바뀌면 재검증하거나 새 계획을 요청합니다.
4. **Preview in Live Canvas**에서 제안한 측정 항목과 현재 사이클의 실측값을 구분해 확인하세요. **Unavailable**은 0이 아니라 자료가 없다는 뜻입니다. **Return to ORC**로 돌아가 보류 사유를 확인하세요. 복원한 비교안은 다시 검증해야 하며 이전 승인은 복원되지 않습니다.
5. **Export review**는 질문 원문을 제외한 검토 기록을 저장합니다. **Compare file**로 불러온 기록은 미검증으로 표시됩니다. 2~6개를 모아 **Export RPT**로 비교표를 받습니다. 표의 시간은 실험이 아닌 계획 작성·검증 시간입니다. 실행 중인 초안은 ORC에서 관리합니다.

**Save brief**는 네 입력 항목을 평문으로 저장합니다. **Load brief**로 다시 불러온 뒤 내용을 확인하고 새 초안을 만드세요. 그래프·측정 결과·승인은 가져오지 않습니다.

후속 질문은 원래 엔드포인트에서 이어가세요. 다른 모델에 전달하려면 새 초안의 내용을 다시 확인해야 합니다. **Recheck**는 Setup 요청값과 모듈에서 읽은 값, 제안된 측정 항목을 구분합니다. 고정값과 범위는 다르게 취급합니다. 추가 답변이나 수정 조건이 다르거나 검토가 만료된 경우, 파일에서 불러온 경우에는 참고용으로만 비교하세요. 같은 버전에서 **Keep alternative**를 다시 누르면 최신 검사 결과로 갱신됩니다.

<a id="chat-campaign"></a>

### ORC 대화로 실험 수량과 순서 정하기

이미 설치된 실험 경로를 쓸 때는 Main에서 **Experimental Package**를 선택하고 **Setup & requirements**를 읽습니다. **Plan in Chat / ORC**로 Live를 열고 **Chat → ORC**를 선택합니다. 대상과 유형이 **Orchestrator / Ask**인지 확인하세요. **Open in ORC**는 초안을 입력창에 옮깁니다. 내용을 확인한 뒤 **Send**로 전송합니다.

![Gyroid 50 mm 셋업을 불러온 ORC 대화창](../gui/assets/screenshots/2026-12-22/live-chat-orc.png)

다음은 계획 검토용 예시입니다. 계획만 연습할 때는 **실행 승인 전에 마칩니다**.

> 현재 실험 경로로 압축시험 계획을 잡아줘. 목표는 에너지 흡수 최대화, 재료 PLA, Gyroid 시편 50×50×50 mm, 셀 크기 범위 8~12 mm, 벽 두께 범위 0.8~1.2 mm. 시편 총 8개 중 초기 LHS 4개, 나머지는 BO로 탐색하고 두 프린터에 병렬로 출력할 거야.

시험 조건은 다음 메시지로 보냅니다. **Requested trial**에서 속도, 하중 범위와 종료 변위를 각각 확인합니다.

> UTM 압축 속도 50 mm/min, 하중 범위 2,000 kgf, 종료 변위 35 mm로 계획해 줘.

1. **Review setup and route**에서 지표, 최적화 방향, 시편, 범위와 단위를 확인합니다. **Configured route**에서 그래프 ID, 버전, 시작 단계를 봅니다. 목표 지표가 다르면 흡수 에너지(mJ 또는 J 확인), 질량당 흡수 에너지(J/g), 체적당 흡수 에너지(MJ/m³) 중 원하는 것을 명시합니다. 해당 경로에서 그 측정 방법과 원하는 변형률 구간을 지원하는지 확인합니다.

   수정 전후를 비교하려면 이 시점에 [8개 조건을 셋업으로 저장](#setup-versions)합니다. 이름은 `Gyroid 50 mm A`로 지정합니다.
2. “전체 시편 총 6개로 변경하고 LHS 3개로 조정해 줘.”라고 보냅니다. **총 6개, LHS 3개, BO 3개, 프린터 2대**인지 확인합니다. Live의 시편 총수는 1~100개입니다. 초기 LHS 수를 명시할 때는 2 이상, 시편 총수 이하인 정수를 씁니다. 나머지는 BO에 배정됩니다. Main의 **Total Cycles**는 별도의 테스트 설정입니다.
3. “시험 속도만 25 mm/min으로 변경해 줘.”라고 보낸 뒤 “어느 프린터와 시험 조건으로 계획했어? 총수와 초기 설계 수도 알려 줘.”라고 묻습니다. 속도만 바뀌고 2,000 kgf와 35 mm가 유지되는지 확인합니다. 조회 질문을 했을 때에는 값이 유지돼야 합니다. 프린터를 지정하려면 “425번과 450번 프린터 두 대에서 출력”처럼 해당 현장의 등록 번호를 사용하고 두 픽업 위치를 확인합니다.
4. ORC 에이전트 보고서에서 채팅 창을 접어 **Experimental Setup**을 엽니다. 대화로 저장한 입력값, 검토할 제안, 현재 런에 이미 적용한 값을 구분합니다. 수정할 항목은 **Edit**로 요청하고 새 제안을 확인하세요.

**대기열을 확인하기 전에 설계 방식을 정합니다.**

| 목표 | 요청하고 확인할 내용 |
|---|---|
| Gyroid 변수 두 개 최적화 | 셀 크기와 벽 두께 범위를 모두 지정합니다. LHS 초기점은 서로 독립적으로 준비할 수 있습니다. BO 후보는 채택한 관측값을 사용합니다. |
| 저장된 형상에서 변수 하나 최적화 | **Design → Save profile → Plan with saved revision**으로 준비된 선택 메시지를 전송하고 이어서 목표를 입력합니다. 지원되는 탐색이라면 Experimental Setup에서 같은 프로필 리비전의 **BO search space** 초안을 확인하고 확정합니다. 검토 화면에 수치 변수 한 개와 범위, 고정값, 초기 수량이 보이는지 확인합니다. 예를 들어 Simple cubic의 셀은 10 mm로 고정하고 스트럿 지름을 1.6~2.2 mm로 바꿉니다. BoTorch와 최소 두 개의 초기 LHS 점을 사용합니다. 탐색 변수가 표시되지 않으면 고정 설계로 취급합니다. |
| 다른 형상을 정해진 순서로 비교 | 별도 초안에 공통 외형 치수와 시편을 순서대로 모두 적습니다. **Catalog sequence**에서 항목별 구조와 변수를 확인합니다. 같은 형상을 두 번 넣어도 시편 ID는 다릅니다. 이 목록에는 BO 범위를 함께 지정하지 않습니다. |
| 기존 시편 시험 | 시편 하나와 픽업 위치 한 곳을 검토합니다. 실습 2의 기존 시편 배치 절차를 따릅니다. |

다른 형상을 비교하려면 별도 계획에서 다음 예시를 사용합니다.

> 현재 실험 경로로, PLA 시편 두 종류를 정해진 순서로 만들어 압축 에너지 흡수를 비교하는 실험계획 잡아줘. 둘 다 50×50×50 mm, 첫 번째는 Simple cubic 셀 10 mm 스트럿 지름 1.5 mm, 두 번째는 Schwarz P sheet 셀 12 mm 벽 1.6 mm야. 시편 총 2개, 프린터 2대 병렬 출력이야. 최적화는 하지 않아.

“확정 전이야. 시편 순서와 두께를 알려 줘.”라고 질문합니다. 첫 항목에는 **스트럿 지름**, 두 번째에는 **벽 두께**가 나타나야 합니다. 고정 목록에는 외형 치수가 같은 시편을 2~100개 지정할 수 있습니다. 해당 치수에 맞는 픽업·회수 경로도 필요합니다. 최종 형상과 메시 확인법은 [Design Workspace](../gui/design_workspace.md)를 참고하세요.

<a id="setup-versions"></a>

### LangGraph 실험 버전과 입력값 저장·복원하기

실험 그래프는 작업 순서와 모듈을 정의합니다. 이름을 붙인 셋업은 불러올 그래프 버전과 연구 입력값을 보관합니다. AX4LAB이 실행 중인 컴퓨터에서 Live에 직접 접속합니다. 설치된 그래프를 그대로 사용할 때는 3번부터 진행하세요.

1. 새 경로를 만들 때는 Main의 **Edit in IDE**로 들어갑니다. **View**에서 **Graph Explorer**, **Node Inspector**, **Graph JSON Draft**를 확인합니다. **Graph** 메뉴에서 **Validate**, **Compile**, **Dry Run**을 진행합니다. **Dry-run Trace**와 **Activation Checklist**를 읽고 빠진 핸들러나 맞지 않는 입력을 해결합니다.
2. 모듈 편집을 먼저 마친 뒤 기본 그래프 탭에서 **File → Save as experiment…**를 누릅니다. 기존에 저장한 실험을 열고 그 이름을 유지하면 다음 버전이 생깁니다. 다른 이름을 쓰면 새 실험으로 분리됩니다. **Graph → Save & Apply**는 앞으로 쓸 구성을 활성화합니다. 대안만 보관할 때는 **Save as experiment…**를 사용합니다.

   Main에서 **Experimental Package** 목록을 새로고침하고 저장한 버전을 선택합니다. 패키지를 전환하면 새 Setup이 열립니다. **Dry run**을 눌러 그 버전에 **Dry-run passed**가 표시되는지 확인합니다. IDE에서 미저장 초안을 검사한 결과는 이 단계에 쓰이지 않습니다. **Test only**는 Live 실행을 지원하지 않습니다. **ORC review only**는 ORC의 원래 제안에서 검토합니다. [패키지 상태](../gui/gui.md#check-the-selected-package)를 확인한 뒤 **Plan in Chat / ORC**로 엽니다.
3. 조건을 입력한 뒤 **Chat → Setups**, **Experiment details → Experiment setups** 또는 **Experimental Setup → Save or load setup**을 엽니다. **Current setup**에서 LangGraph 이름, 버전, 노드·연결 수, 시편, 수량, 프린터, UTM 조건을 확인합니다. **All inputs**를 펼쳐 **Graph SHA-256**과 단계, 리비전을 봅니다. 따로 확인해야 하는 장비 항목은 **Review separately**에 표시됩니다.
4. `Gyroid 50 mm A`처럼 한 줄에 1~80자로 고유한 이름을 입력하고 **Save setup**을 누릅니다. 변형안을 보관할 때는 새 이름을 씁니다. 저장이 비활성화돼 있으면 저장한 그래프를 선택하거나 연구 조건을 먼저 입력합니다. 단축 명령은 **Chat → Auto** 또는 **ORC**에서 파일을 첨부하지 않고 한 번에 하나씩 보냅니다. `/셋업 저장 Gyroid 50 mm A`와 `/셋업 불러오기 Gyroid 50 mm A`에 같은 이름을 정확히 적습니다.

![현재 셋업과 저장한 그래프 버전](../gui/assets/screenshots/2026-12-22/live-setup-library.png)

화면은 수정 전인 총 8개, LHS 4개, BO 4개, 50 mm/min 예시입니다. 앞에서 조건을 변경했다면 총 6개, LHS 3개, BO 3개, 25 mm/min인지 확인한 뒤 다른 이름으로 저장하세요.

5. Live가 유휴 상태일 때 유지할 초안을 먼저 저장합니다. A의 **Load as draft**를 눌러 ORC가 다시 열리면 원래 버전과 해시가 일치하는지 확인합니다. 같은 실험에서 구성만 달라졌을 때는 **Use current settings**로 현 설정에 입력값을 가져와 다시 검토할 수 있습니다. 그래프 해시가 바뀌었다면 원래 버전을 Run Control에서 다시 열어야 합니다. 세션이 바뀌었다는 안내가 나오면 목록을 새로고침합니다. 채팅 명령에서 변경된 설정을 검토하라고 안내하면 셋업 목록을 엽니다.
6. ORC 보고서에서 **Hide**로 채팅 창을 접고 **Research objective**, **Design range**, **BO settings** 중 해당 블록을 엽니다. 복원된 목표, BO 탐색 공간, 획득함수 초안을 검토합니다. 각 제안을 **Edit**, **Confirm** 또는 **Discard**로 처리합니다. 일반 대화 입력값은 ORC에서 수정합니다. 누락 항목을 채운 뒤 계획을 다시 검토해 달라고 요청합니다.

![복원된 ORC 셋업의 목표 초안과 검토 버튼](../gui/assets/screenshots/2026-12-22/live-setup-restored.png)

![Experimental Setup의 BO 탐색 공간 제안](../gui/assets/screenshots/2026-12-22/live-setup-domain.png)

정상적으로 불러와도 **Planning · not started**, 검토 대기 3개, 승인 0개로 표시될 수 있습니다. 격리 검증에서는 `1.0.0`과 `1.0.1`을 저장한 뒤 앞 버전의 셋업을 복원했습니다. 프로세스를 다시 열어도 원래 SHA-256과 노드 19개, 연결 73개가 일치했습니다. 지도에는 49개 연결선이 보였습니다. 버전을 비교할 때는 저장된 개수와 해시를 기준으로 대조합니다. 그래프마다 개수는 달라집니다.

**Setups**는 이전 승인, 장비 동작과 측정 결과를 복원하지 않습니다. **Remove → Remove setup**으로 해당 이름의 항목만 삭제해도 런과 초안은 남습니다. 장비별로 필요한 항목을 다시 확인하세요. **Save brief**는 글을 보관하며 **Saved runs**는 중단한 실험의 복구 지점을 엽니다. [셋업 저장 및 버전 점검](../gui/gui.md#save-and-load-an-experiment-setup)을 참고하세요.

## Exercise 2 — 가상 테스트에서 실제 장비로 전환하기

<a id="virtual-test"></a>

### 가상 테스트의 첫 메시지 정하기

[첫 실습](first_autonomous_run.ko.md) 2단계처럼 **Virtual Bridge · Virtual Lab**의 네 항목이 모두 **Preflight only**인지 다시 확인합니다. 테스트 시나리오가 계획 검토에 자동으로 답하고 실험을 시작할 수 있습니다. 계획만 작성할 때는 [일반 ORC 대화](#chat-campaign)를 사용하세요.

유휴 세션의 **Live → Chat → ORC**에서 첫 메시지로 아래 두 형식 중 하나만 사용합니다. `테스트 모드, 가상 브릿지`는 저장된 **Total Cycles**를 사용합니다. 이번 요청에만 수량을 지정하려면 첫 메시지에 총수와 LHS, BO 순서를 함께 적습니다.

```text
테스트 모드, 가상 브릿지, 총 8개, LHS 4개 이후 BO 4개
```

위 수량은 예시입니다. **총 N개 = 초기 LHS m개 + 후속 BO n개**로 맞춥니다. 초안이 열려 있으면 **ORC → Report → Research draft → Schedule**에서 수량을 대조하세요. 이 요청은 저장된 테스트 설정을 바꾸지 않습니다.

**Gyroid 경계 정리**가 필요하면 같은 첫 메시지 끝에 `, 경계 정리 사용`을 한 번 붙입니다. 명시적으로 끄려면 `, 경계 정리 해제`를 붙입니다. 선택을 생략하면 이 대화에서 정리 옵션을 전달하지 않습니다.

분리된 조각이 모두 시편 경계에 닿고 합산 부피가 원래 재료 부피의 **0.1% 이하**이며 본체만 남겨도 외형 치수가 유지돼야 제거 대상이 됩니다. 내부 조각과 다른 메시 결함은 그대로 남습니다. 제거가 보장되지는 않으며 최종 STL 검사에서 실패할 수 있습니다. 정리를 켠 뒤 결과 파일이 저장됐다면 `experiment_spec.json`의 `design_workspace_export.boundary_cleanup.removed_components`에서 실제 제거 개수를 확인하세요.

- **입력 대기 또는 보류** 시 같은 세션의 요청과 사유를 읽습니다. 확인한 조건만 답하고 실장비 확인 요청은 승인하지 않습니다.
- **설계 실패** 시 앞선 회차만 끝났을 수 있습니다. 대화에 표시된 오류(예를 들어 `Planning handoff 실패했습니다.`)와 **Timeline**의 마지막 완료 회차를 대조하고 기존 결과를 보존하세요. 첫 명령을 다시 보내지 마세요. [진행 상황과 후속 요청](#follow-up)을 확인하고 복구 지점이 있으면 [같은 런에서 재개](../gui/run_resume.md#saved-runs)합니다.

### 테스트 프로필과 Live 작업 셀 검토하기

**Test Mode Settings**에서 **Installed Printer**와 **Physical Print**를 비교합니다. 네 에이전트의 장비 실행 범위, **Print body**, **Cooling wait**, **Auto-ejection**을 확인합니다. 앞으로의 테스트 설정을 변경하려는 경우에만 저장한 뒤 다시 읽습니다. `테스트 모드, 실제 프린터`와 `테스트 모드, 실제 출력`은 각각 해당 경로에서 실장비를 가동할 수 있는 ORC 명령입니다. 계획만 연습할 때는 보내지 마세요.

![배출 전용 작업을 사용하는 Installed Printer](assets/screenshots/2026-12-22/profile-installed.png)

![실제 출력과 냉각을 수행하는 Physical Print](assets/screenshots/2026-12-22/profile-physical.png)

배출 전용 테스트로 첫 층 접착이나 전체 높이 출력은 검증할 수 없습니다. 조건을 직접 지정한 Live 실험에서는 위에서 검토한 ORC 계획을 사용합니다. **Review workcell**이 표시되면 다음 항목을 현재 리비전에서 확인합니다.

1. **Review setup and route → Review workcell**에서 **Specimens**, **Parallel printers**, **First pickup**, CAS 프로필, 이송 태스크 버전과 카메라를 대조합니다. **Suggest with ORC**로 순서 제안을 받을 수 있습니다. 지원 경로에서 시편은 최대 100개, 프린터는 한 대 또는 두 대를 지정할 수 있습니다. 두 대에는 독립된 픽업 위치가 필요하며 시편이 여러 개면 회수 태스크를 검토해야 합니다.
2. 지그와 시편의 적합성, 픽업 경로, 빈 저울 팬, 회수 구역을 현장에서 확인합니다. 실제로 확인한 항목만 체크하세요. **Speed (mm/min)**, **Travel (mm)**, **Range (kgf)**를 시험 조건과 대조합니다. 고정된 입력은 ORC에서 수정합니다.
3. 추가 승인 문구를 읽습니다. MAN 서비스 시작은 모터 토크를 켤 수 있습니다. 카메라 승인 시 검토한 시편마다 지정된 UTM 카메라를 재시작할 수 있습니다. 무서포트 출력 승인은 런 승인 후 실제 출력, 베드 하강과 픽업을 포함합니다. 표시된 프린터와 오버행 위험을 확인하세요.
4. **Confirm workcell**로 작업 셀 검토를 기록합니다. 요약과 유효시간을 확인하세요. 일반적으로 15분, 기존 시편은 5분입니다. 조건을 바꾸거나 시간이 지나면 다시 검토합니다. **Measurement plan**이 표시된다면 측정에 필요한 근거, 단위, 방법과 보류 사유를 확인합니다. 이 확인은 계획에만 적용됩니다.
5. 실제 실행 의사가 있을 때만 같은 ORC 세션에서 현재 계획의 실행 요청을 명시적으로 승인합니다. 추가 **Approval required**가 나오면 그래프와 단계를 확인하세요. 접수된 런 ID와 단계 진행을 대조합니다. 작업 셀 검토만으로 장비가 움직이지는 않습니다.

### 기존 시편으로 시작하기

별도 ORC 계획에서 사용할 프린터와 미출력 하강, 기존 시편의 치수, 목표, 시험 조건을 요청합니다. 예를 들어 “450번 미출력 하강 후 기존 50×50×50 mm 시편으로 에너지 흡수량 압축시험 계획을 잡아줘. UTM 시험 속도 50 mm/min, 하중 범위 2,000 kgf, 종료 변위 35 mm.”라고 입력할 수 있습니다.

**Chat**에서 해당 프린터의 **Post-print action**을 **This experiment only** 범위로 **Lower Bed**로 지정해 달라고 요청합니다. 대상과 변경 항목을 확인하고 필요시 **Review** 후 **Apply**를 누릅니다. 다음 실험에 대한 **Pending** 표시를 확인한 뒤 ORC로 돌아와 갱신된 계획을 검토합니다.

승인한 원점 복귀·하강을 시작하기 전에 베드가 **비어 있고** 이동 경로가 확보됐는지 확인합니다. 해당 작업 번호가 종료되고 시편 배치 요청이 나올 때까지 기다립니다. 그때 지시된 곳에 시편을 놓고 작업 구역에서 빠져나온 뒤 실제 배치를 확인합니다. **Design only after final review**를 선택하면 검토한 범위 안에서 캡이 없는 독립 Gyroid 후보 하나를 설계합니다. 내부 형상을 모르는 기존 시편은 학습에서 제외됩니다. 이 선택으로 후속 출력이 예약되지 않습니다.

<a id="follow-up"></a>

### 진행 중인 실험 확인과 후속 요청

- 대기열이 활성화되면 ORC, SPC, BO 또는 Guardian의 **Specimen queue**에서 순번, 프린터, 위치, 작업 번호, 상태를 대조합니다. **Test** 번호는 실제 채택 순서를 나타냅니다. 독립된 고정 설계와 남은 초기 LHS 점은 동시에 출력할 수 있습니다. CAS 계량과 UTM 시험은 순차로 진행합니다. 예약 또는 `ready` 상태의 출력물은 측정을 기다립니다. BO는 필요한 관측값이 채택될 때까지 기다릴 수 있습니다.
- 프린터 두 대와 BoTorch 기대 개선량을 사용하면 시편 한 개가 측정을 기다리는 동안 다음 후보 한 개를 준비할 수 있습니다. 예를 들어 LHS 4개와 BO 6개를 지정하면 첫 BO 후보를 고를 때 측정한 LHS 3개의 결과와 네 번째 시편의 대기 좌표(`X_pending`)를 사용합니다. 모델은 측정값만 학습하며, 대기 중인 시편도 총 10개에 포함됩니다.
- **RS** 카드에서 태스크 카메라, MTC 결과, **CAS · net mass**, **Platen**을 확인합니다. **Requested**와 **Step executed**는 서로 다른 시점입니다. 카드가 멈춘 것 같으면 **Experiment details → Event stream / State sync**와 **Timeline**을 확인하고 **Refresh runtime state**로 갱신합니다.
- 정상적인 단계 전환에는 채팅 입력이 필요 없습니다. 상태만 보려면 “현재 상태가 어때? 장비를 조작하지 말고 설명해 줘.”라고 묻습니다. 다음 검토에 의견을 전달하려면 “현재 시편의 다음 오케스트레이터 검토에서 25 mm 구간 최대 하중과 전체 시험 최대 하중을 따로 구분해서 보고해 줘.”라고 보냅니다. 응답과 **Operator Follow-up**을 확인하세요. 메모는 다음 해당 ORC 검토에서 전달됩니다. 런, 사이클, 시편이나 검토 지점이 바뀌면 만료될 수 있습니다. 적용 여부는 검토 결과로 확인하세요.
- 메모를 보내도 현재 동작은 계속됩니다. 일시정지나 정지는 런 제어 기능을 사용합니다. 현장 확인, 승인 또는 복구가 필요하면 화면에 표시된 사유를 따르세요. [Live 카드와 도구 기록](../gui/gui.md#live-cards-and-tool-evidence), [테스트 프로필](../../system/runtime/test_mode.md)을 참고하세요.

## Exercise 3 — 로봇 포트 설정과 데모 한 편 녹화하기

실험에서 사용할 이송 방식에 맞는 탭을 선택합니다.

- **Rebot B601-RS**는 **Manipulation → Tasks · Vision · Workcell → Saved task**를 엽니다. **Latest saved revision**, **Target**, **Task binding**에서 픽업 위치, 태스크 ID, 리비전, 카메라를 계획과 대조합니다. **Refresh status**로 서비스 상태를 확인합니다. Isaac 대상 선택, 편집기 열기, 설정 복사만으로는 실제 이송 여부를 판단할 수 없습니다. 단순 확인 중에는 **CAN On**이나 서비스 제어 버튼을 누르지 않습니다.
- **LeRobot** 시연 녹화는 별도 **LeRobot** 탭을 사용합니다. 아래 순서는 이 경로에서 학습할 데이터셋에 한 편을 저장하는 방법입니다.

1. **Manipulation → LeRobot → Profile**에서 사용할 로봇 프로필을 선택합니다.
2. **2. Device Port Setup**을 펼쳐 follower·leader·카메라 저장값을 확인합니다.
3. 설정이 필요하면 대상 장치에서 **Baseline → ID Detect & Save** 순으로 화면
   안내를 따릅니다. 수동 설정은 **Manual Port Override**의 역할/카메라 키를
   고른 뒤 **Save Manual Port**를 사용합니다. 이 단계는 설정 저장과 장치 탐색입니다.
4. 동작 전에 [LeRobot 브릿지](../../system/device_bridges/lerobot_bridge.md)에 따라
   캘리브레이션과 카메라 점유 상태를 확인합니다.

![펼친 로봇 포트와 카메라 설정](assets/screenshots/2026-12-22/robot-devices.png)

5. **4. Local Paths**에 데이터셋 루트와 데이터셋 저장소 ID/로컬 이름을 지정합니다.
   새 녹화는 새 데이터셋 이름을 사용합니다. **Resume dataset**은 호환되는
   기존 데이터셋에만 사용하며, 폴더를 삭제하는 것은 재개 방법이 아닙니다.
6. **6. Recording**에서 **Task Instruction**, **Episode count**,
   **Episode Time (s)**, **Reset Time (s)**를 입력합니다.
   첫 녹화는 감독하에 한 에피소드만 진행합니다.
7. 로봇 동작 범위를 비운 뒤 **Start Record**를 누릅니다.

![녹화 입력과 에피소드 조작 버튼](assets/screenshots/2026-12-22/robot-recording.png)

8. **Save & next →**는 수락, **Retry episode ←**는 현재 에피소드 재시도,
   **Finish Gracefully (Esc)**는 정상 종료입니다.
   **Force stop recording**은 녹화가 멈췄을 때 쓰는 강제 종료입니다. 저장하려면 정상 종료를 사용하세요.
9. 학습 전에 동작 상태·로그와 데이터셋 저장 결과를 확인합니다.

**완료 확인** — 지정한 경로에 카메라·관절 채널을 포함한 에피소드가 저장됩니다.

- 프로세스 실행만으로 녹화 성공을 판단하지 않습니다.
- 실패하면 세션 로그·포트·캘리브레이션·데이터셋 이름을 확인합니다.
- 다른 세션이 점유한 장치를 재연결하거나 캘리브레이션을 삭제해 해결하려 하지 않습니다.

## Exercise 4 — 단독 인퍼런스와 에이전트 설정 구분하기

단독 실행의 기본값과 루프에 쓰는 태스크별 기본값을 각각 해당 화면에 저장합니다.

1. 감독하의 단독 시험은 **10. Inference / Rollout**에서 설정합니다.
2. 정책 체크포인트·태스크·동작 주파수를 확인합니다.
3. 선형 보간과 RTC 사용 여부를 명시합니다. 보간 출력 Hz는 정책/동작 FPS와
   별개이며 입력 주파수보다 낮으면 안 됩니다. GUI 상한은 100 Hz입니다.
4. **Save Rollout Defaults**로 저장합니다. 주변이 안전할 때만 실행합니다.

![단독 롤아웃 설정](../gui/assets/screenshots/2026-12-22/lerobot-inference.png)

5. 루프에 사용할 값은 **11. Manipulation Agent Bridge**에서 설정합니다.
6. 해당 태스크를 선택하고 그 태스크의 정책·동작 주파수·옵션을 확인한 뒤
   **Save task defaults**를 누릅니다. 단독 설정 저장과 에이전트 태스크 저장은 별개입니다.

![태스크별 에이전트 브릿지 설정](../gui/assets/screenshots/2026-12-22/lerobot-agent-bridge.png)

**SmolVLA 원격 추론(선택)** — 기본값은 **Local**입니다. 카메라 수집·기록·보간과 로봇 제어는 이 PC에서 처리하고, 원격 서버는 관측값과 지시문을 받아 동작을 계산합니다.

- **Inference servers → Add endpoint**에서 이름과 Zenoh 주소(SSH 터널 예: `tcp/127.0.0.1:17447`)만 입력합니다. 서버는 로봇과 독립적입니다. 연결할 때 서버가 알리는 모델과 동작 주기를 읽습니다. 기존 고정 배포 설정도 사용할 수 있습니다.
- 외부에서 실행한 서버는 정책 서버와 터널을 먼저 켠 뒤 **Check**로 배포 정보를 확인합니다. 관리형 서버는 아래의 MTC **Load**가 터널과 서버를 함께 실행합니다.
- **Inference target**에서 원격 대상을 선택합니다. 단독 실행은 **Save Rollout Defaults**로 저장합니다. MAN에서는 선택이 현재 태스크에 자동 저장됩니다. 원격은 서버의 동작 FPS와 청크 방식을 사용하며, 실패해도 로컬 모델로 자동 전환하지 않습니다.

**MTC 작업 편집기 → VLA** — **Inference server**에서 로컬 또는 관리형 원격 서버를 고르고 **Model file**에서 `model.safetensors`를 선택합니다. **Load**는 로봇을 연결하지 않습니다. 원격에서는 추론 파일만 전송하고 체크섬이 일치하면 서버 GPU에 로딩합니다. 같은 모델은 캐시를 재사용합니다. 로컬과 관리형 원격 모두 CUDA를 사용할 수 없으면 CPU로 전환하지 않습니다.

**Play loaded**로 재생하거나 **Load & play**로 한 번에 실행합니다. 재생 중 **Live instruction → Apply instruction**은 이번 재생에만 적용됩니다. **Unload**는 이 워커가 실행한 GPU 서버와 터널을 종료하며, 전송한 파일은 남깁니다. [워커 실행과 장비 연결](../../runtime/device_bridges/lerobot/providers/rebot/runtime/docs/vla-node.md)

**완료 확인** — 다음 세션의 태스크별 저장값이 의도와 일치합니다.
실행 중에는 MAN의 텔레메트리·정책 추적 정보·산출물(artifact)을 확인합니다.
3D 로봇 표시만으로 파지/배치 성공을 판단하지 않습니다.
루프가 MAN을 사용 중일 때 단독 롤아웃을 중복 실행하지 않습니다.

## Exercise 5 — Windows/UTM 자동화 준비하기

1. **Windows Automation → Equipment Profile**에서 **Selected profile**을 확인합니다. Qmesys 장비를 새로 등록하려면 **New equipment profile**을 열고 **Profile name**을 입력한 뒤 **Equipment module → Qmesys QM100T**를 골라 **New Profile**을 누릅니다. 연결과 Skill은 자동으로 복제되지 않습니다.
2. **Worker connection**에서 **Saved Workers** 목록을 보거나 설정된 범위에서 대상을 찾아 페어링한 Windows 워커를 선택합니다. 장비 운영자와 함께 실제 프로그램 창, 포커스와 관측 근거를 확인하세요. 다음 실행에 사용할 조합은 **Equipment Profile**의 **Apply**로 적용합니다. 목록 조회만으로는 기존 선택이 바뀌지 않습니다.
3. **Delete Profile**은 사용자 프로필을 확인 후 삭제합니다. 기본 프로필, 적용 중인 프로필과 작업 중인 프로필은 보호됩니다. 기존 설정과 실험 기록을 보존하세요.

![장비 프로필과 워커를 확인하는 Lab Equipment Workspace](../gui/assets/screenshots/2026-12-22/equipment-windows.png)

4. **Open Agent Manager**(`/equipment/agent-manager`)에서 선택한 프로필, Skill 순서, 분기와 Vision 슬롯을 시험 방법과 대조합니다. 검토한 QM100T 경로는 13개 블록이고 일반 `utm_windows_v1` 경로는 8개입니다. QM 정지 버전 `0.5.2`와 `0.5.3`을 포함한 각 배포 버전과 해시가 같은 Windows 워커에 대응하는지 확인합니다.
5. 작업공간의 **QM100T trial parameters**를 확인합니다. Live 런에 적용할 치수, 속도, 하중 범위, 종료 변위는 ORC에서 검토한 값을 확인하세요. **Agentic Progress**와 **Execution details**에서 실행 ID, 현재 블록, 워커, 복귀, RAW 수집을 따라갑니다. **Agentic Progress Run**은 별도의 실행을 시작할 수 있으므로 카드 갱신용으로 누르지 않습니다.
6. 새 Skill을 작성할 때는 원본 시연을 보존하고 근거가 빠지지 않았는지 확인합니다. **Create Draft**, **Edit workflow**로 각 동작과 완료 조건을 검토한 뒤 컴파일·검증·배포합니다. Linux 코드와 실행 중인 Windows 워커는 각각 업데이트해야 합니다. [장비 시연 안내](../gui/equipment_demonstration.md)를 참고하세요.

![작업 순서를 검토하는 Equipment Agent Manager](../gui/assets/screenshots/2026-12-22/equipment-agent-manager.png)

연결 표시는 워커의 가용성을 나타냅니다. 시험 번호, CSV와 복귀 상태로 실제 시험을 확인하세요. 이미 끝났거나 결과가 불명확한 작업을 새로 실행하지 않습니다. [Equipment Agent](../../system/agents/equipment_agent.md)와 [Windows 브리지](../../system/device_bridges/windows_pyautogui_bridge.md)를 참고하세요.

## Exercise 6 — 한 후보를 설계부터 BO까지 추적하기

<a id="measurement-audit"></a>

1. **DSN → Report**에서 시편·후보 ID, 형상, 변수 값, 최종 STL 해시를 기록합니다. **SPC**와 이송 태스크에서 같은 시편을 대조합니다. 기존 시편에 참고용 형상이 연결돼 있으면 그 용도를 표시하세요.
2. 실제 RS 이송이라면 CAS 근거를 확인합니다. 빈 팬의 영점을 맞춘 뒤(`Z`) 세 번 읽습니다(`P`). 같은 저울 세션에서 시편을 올린 후 세 번 측정한 값이 이송과 연결됩니다. 순질량은 시편을 올린 뒤 측정한 값의 중앙값에서 빈 팬의 중앙값을 뺀 값입니다. 저울 근거가 없으면 슬라이서 예측값으로 대체하지 마세요.
3. **EQP**에서 시험 번호, 원본 CSV, SHA-256이 이 시편에 연결되는지 확인합니다. **ANL → Artifacts → Data**에서 시편 ID나 CSV 이름을 검색하고 **Cycle**과 **Attempt**를 봅니다. **Folders**는 원래 경로, **All files**는 필터를 해제한 목록입니다. Live의 내보내기로는 검색한 파일 목록을 JSON으로 받습니다.
4. **ANL → Report**에서 하중이 가해지는 구간, 하중–변위 단위, 응력–변형률 축, 적분 구간, 질량과 물성을 확인합니다. **Virtual Lab → Progress**에서 해당 시편의 마지막 지점을 고른 뒤 **계획 구간**과 **전체**를 번갈아 봅니다. 출처, 치수, 지표와 단위를 대조한 뒤 **비교 실험**으로 곡선을 겹쳐 봅니다. **설계 형상 보기**에는 참고 형상이나 아직 시험하지 않은 다음 설계도 나타날 수 있습니다.

**가상 실험에서 같은 시편을 찾는 예시**

[DSN 설계 목록](../gui/assets/screenshots/2026-12-22/live-design-20.png)에 설계 20개와 미리보기 19개가 표시됩니다. 첫 입력에는 이미지가 저장되지 않았습니다. [17회차 하중 곡선](../gui/assets/screenshots/2026-12-22/virtual-lab.png)에서 **설계 형상 보기**를 누르면 [같은 회차의 Gyroid](../gui/assets/screenshots/2026-12-22/virtual-lab-design.png)가 보입니다. 시편 ID 끝자리 `bf9633c4`, 셀 크기 9.69411 mm, 벽 두께 0.601403 mm가 같은지 대조하세요. 0.0653986 J/g는 이 가상 시편의 평가값입니다.

![곡선과 평가 조건을 확인하는 ANL 보고서](../gui/assets/screenshots/2026-12-22/live-analysis.png)

**450번의 기존 시편을 시험한 예**입니다. 초기 높이가 50 mm이므로 50% 압축 시 변위는 25 mm입니다. 시험기 종료점은 35 mm였습니다. 두 최대 하중은 각각 해당 구간에 유효합니다.

| 항목 | 기록값 |
|---|---|
| CAS 영점 보정 순질량 | 31.31 g |
| 25 mm까지의 최대 하중 | 2.69 mm에서 39.2266 N |
| 전체 기록의 최대 하중 | 35.00 mm에서 3,685.33907 N |
| 25 mm까지 초기 하중을 보정한 흡수 에너지 | 10.473502 mJ, 질량당 약 0.00033451 J/g |
| 전체 변위에서 원본 하중으로 구한 일 | 4,841.425425 mJ, 약 4.84 J |

**Target travel not reached**가 표시되면 평가 구간을 채우지 못한 기록으로 남깁니다. 전체 구간 값으로 대신하지 않습니다. **Measurement unavailable**가 나오면 원래 시험과 CSV의 연결부터 대조합니다.

### BO에서 측정값을 학습에 썼는지 확인하기

**BO → Report**에서 목표와 방향, 관측 수, 이번 측정의 학습 포함 여부를 확인합니다. 가우스 과정 모델이 만들어졌다면 평균, 불확실성, 획득함수와 후보 좌표를 읽습니다. 다음 DSN 결과가 제안과 맞는지 확인하세요. 초기 LHS 단계에는 모델이 없을 수 있습니다. 지정한 횟수를 마치면 최종 보고와 후속 출력 유무를 확인합니다.

![BO 관측과 탐색 진행 상태](../gui/assets/screenshots/2026-12-22/live-bo.png)

이 **Test** 화면에서 **OBSERVATIONS 20**은 모의 관측값 20개를 뜻합니다. **Live Posterior**는 20단계 결과입니다. **Initial Design / LHS**의 **7 / 8 observed**는 19단계에 저장된 그래프에서 초기 설계점 8개 중 7개를 관측했다는 뜻입니다. 목적함수 버전과 **Run Benchmark**, **Run BO Agent**의 차이는 [BO 작업공간](../gui/gui.md#objective-and-bo-workspace)을 참고하세요.

### 모델의 도구 호출과 실제 장비 동작 확인하기

**ORC → Report → Response Evidence** 또는 **Virtual Lab → Progress**에서 **도구 기록**을 찾습니다. 먼저 전체 런, 특정 에이전트 또는 선택한 회차 중 어디에 해당하는 수치인지 확인하세요.

| 화면 항목 | 확인할 수 있는 내용 |
|---|---|
| **Native 응답** | 저장된 모델의 네이티브 도구 응답입니다. 직접 확인된 함수명과 제공자의 종료 사유 `finish_reason=tool_calls`를 구분합니다. **미확인**은 저장된 근거만으로 직접 호출 여부를 판단할 수 없다는 뜻입니다. |
| **도구 실행 요청** | 런타임에서 발생한 요청입니다. 모델의 한 번의 선택에서 여러 요청이 나올 수 있습니다. |
| **그중 상태 조회** | 상태를 읽은 요청입니다. 여러 번 조회해도 장비가 그만큼 움직였다는 뜻은 아닙니다. |
| **작업 이력**, 작업·시험별 완료 기록 | 해당 단계의 실제 결과, 시도, 식별 정보와 검증 상태를 확인합니다. |

425번과 450번 기록에는 Design의 `inspect_candidate`와 `accept_candidate` 호출, Equipment의 선택과 종료 검토 단계에서 네이티브 응답이 남았습니다. 이 기록으로 모든 에이전트가 직접 도구를 호출했다고 판단할 수는 없습니다. 정해진 형식의 응답만으로도 네이티브 호출을 입증할 수 없습니다.

**실장비 검증 범위**를 구분해 기록합니다. 450번에서는 빈 베드를 내린 후 작업자가 기존 시편을 놓았습니다. 이후 이송, 계량, 압축 1회, 회수·폐기, 분석과 독립적인 다음 설계까지 추가 개입 없이 진행됐습니다. 내부 형상을 모르는 기존 시편은 학습에서 제외했습니다(`used_as_training_point=false`). 425번에서는 중간 복구가 필요했습니다. 두 프린터에서 별도로 확인한 출력 범위는 첫 층입니다. 무서포트 50 mm 높이 전체를 새로 출력해 이 모든 물리 단계를 연속 완료한 사례는 아직 확인하지 않았습니다. [실장비와 가상 검증 범위](../gui/gui.md#physical-and-virtual-evidence), [ANL](../../system/agents/analysis_agent.md), [BO](../../system/agents/bo_agent.md)를 참고하세요.

**가상 평가값의 해석**

이 예시에서 20회 모두 같은 모의 압축 데이터로 15 mm까지의 일을 적분했습니다. 2회차부터 나타나는 **앞 회차와 같은 가상 곡선** 안내는 이번 런에서 분석에 연결된 원본 CSV 해시가 이전 회차와 같다는 뜻입니다. 460.929427 mJ를 J 단위로 바꾼 뒤 각 시편의 모의 질량으로 나눴기 때문에 J/g가 달라졌습니다. 이 결과는 스케줄과 평가값 전달을 검증하는 데 쓸 수 있습니다. 어느 형상이 더 강한지는 이 기록만으로 판단할 수 없습니다.

<a id="reproduce-a-run"></a>

### 실험 결과를 Jupyter에서 재현하기

1. **Live → Evidence → Research report**에서 런 ID를 선택합니다. **Open report**로 시편 수와 계측 출처를 확인한 다음 **Reproduction ZIP**을 내려받습니다. 내려받은 시점까지의 결과가 포함되므로 이후 회차까지 보려면 다시 내려받습니다.
2. **Main → Run Control → Tutorials**에서 **12 · Reproduce a report**를 엽니다. **JupyterLab**에서 노트북이 있는 `runtime/workshops/harness/` 폴더에 ZIP을 올리고 `ARCHIVE`에 따옴표로 감싼 파일명을 입력합니다. `ARCHIVE = None`이면 같은 실습 폴더에서 11번으로 만든 최근 결과를 사용하고, 결과가 없으면 동봉 예제를 사용합니다.
3. **Run → Run All Cells**로 실행합니다. **Evidence**에서 일치한 출력 수를 보고 `comparison.json`에서 파일별 결과를 확인합니다. 일치 여부는 같은 입력에서 같은 결과가 나오는지를 뜻합니다. 실측과 합성 데이터의 구분은 런의 계측 출처에서 확인합니다.
4. `MASS_FACTOR`를 `1.10`에서 `1.0`으로 바꾸고 다시 실행합니다. 압축 일이 일정할 때 질량이 10% 증가하면 단위 질량당 에너지 흡수량(SEA)은 9.09% 감소합니다. 배수를 1로 되돌리면 원래 값과 같아집니다. 새 비교 폴더에만 기록하므로 원본 런과 최적화 이력은 바뀌지 않습니다.

## Exercise 7 — 축적 지식의 출처 확인하기

1. **Knowledge → Wiki**를 엽니다.
2. 글을 선택하고 출처·적용 범위를 읽습니다.
3. **Source Library**로 원문 출처를 봅니다.
   Memory·Agent Delivery는 별도 조회 화면이지 추가 물리 센서가 아닙니다.

![출처가 연결된 Knowledge Wiki](../gui/assets/screenshots/2026-12-22/knowledge-wiki.png)

**완료 확인** — 과거 정보·절차 설명·현재 실험 근거를 구분할 수 있습니다.
Wiki의 문장이 오늘의 장비 실행을 증명하지 않습니다.
비공개 화면은 접근 권한이 필요하며 401 인증 오류를 우회하지 않습니다.
[Knowledge 운영](../../system/knowledge/markdown_memory_operations.ko.md)을 참고합니다.

## Exercise 8 — 같은 런을 진단하고 재개하기

[Operator Attention 화면](../gui/assets/screenshots/2026-12-22/live-attention.png)에서 **ATT → Runtime Faults / Warnings**를 확인하세요. 캡처 당시 최근 기록 242개 중 경고 이벤트 14개에 같은 사건의 두 쌍이 포함돼 있어 경고는 12건입니다. 그중 2건은 열려 있고 10건은 해결 여부가 확인되지 않았습니다. 현재 목록 밖에 열린 기록도 4건 있습니다. **Open Backend**로 해당 시각의 원본을 열 수 있습니다. **Mark Read**로 8건을 읽으면 미읽음은 4건이 되고 경고 12건은 유지됩니다. 재개 여부를 판단할 때는 각 사건의 종료 기록을 확인하세요.

1. 런 ID, 사이클, 시편, 시도 번호, 에이전트, 프린터 작업 또는 시험 번호와 보류 사유를 기록합니다. **Timeline**, **Artifacts**, **Backend**를 확인하고 실제 입력·연결·작업 셀 문제를 해결합니다.
2. 원래 런이 Live에서 일시정지 상태이면 해당 복구 기능을 사용합니다. 재시작 후에는 Chat 또는 **Experiment details → Saved runs**를 엽니다. 원래 체크포인트를 골라 **Mode**, **Cycle**, **Specimen**, **Test**, **Robot task** 등 표시된 항목을 대조합니다. **View run**으로 기록을 볼 수 있습니다.
3. Live가 유휴 상태일 때 복구 가능한 지점에서 **Restore paused**를 누릅니다. Live 체크포인트에는 누락된 지원 프로그램을 불러오는 옵션이 기본 선택될 수 있으므로 먼저 확인합니다. **Refresh**로 AI 모델, 카메라, PLC와 로봇 서비스 상태를 확인합니다. **Load missing programs**는 지원 서비스를 시작할 수 있습니다. 복원 자체는 로봇 전원과 움직임을 바꾸지 않습니다.
4. 복원한 단계에 맞는 동작을 선택합니다.

| 복구 지점 | 이어가는 방법 |
|---|---|
| 대기열, 프린터 대기, 상태 조회 중단 | 원래 작업과 예약을 대조한 후 제공되는 **Resume**을 사용합니다. 요청 시 중단된 작업 셀과 실제 빈 팬을 확인합니다. 검토 후 **Resume**을 다시 눌러야 할 수 있습니다. 전송 결과가 모호한 시작 명령을 재발행하지 않습니다. |
| QM 측정이 이미 끝남 | **Review completed test**는 압축과 로봇을 보류한 채 원래 CSV를 대조하고 시험 화면을 캡처합니다. |
| 시험한 시편이 하판에 남음 | **Review disposal**에서 양팔, 경로, 시험기 상하판, 수거함을 확인합니다. **Start pickup & disposal** 또는 **Start disposal & finish results**는 실제 로봇 동작을 승인합니다. 후자는 하판이 비었다는 확인 후 결과 처리도 이어갑니다. |
| 회수 완료와 원본 연결이 확인됨 | 현재 복구 지점이 분석부터 이어지는지 확인합니다. 완료된 물리 단계의 기록을 유지합니다. |
| 복구 가능한 지점이 없거나 동작 여부 불명 | 실패 근거를 보존하고 원래 작업과 실제 상태를 대조합니다. **Run archive**에서 이력을 볼 수 있습니다. |

![해결되지 않은 단계를 찾는 Timeline](../gui/assets/screenshots/2026-12-22/live-timeline.png)

같은 런 ID와 의도한 재개 지점이 맞는지 확인합니다. 복구 과정에서 해당 단계가 다시 실행될 수 있습니다. 복구 대신 새 실행, 강제 초기화, PLC 래치 해제를 시도하지 않습니다. [Saved runs](../gui/run_resume.md#saved-runs), [프린터 대기](../gui/printer_wait_recovery.md), [런타임 흐름·복구](../../system/runtime/closed_loop_and_pages_reference.md)를 참고하세요.

## Exercise 9 — 읽기 전용 다시보기 열기

1. Main에서 **Mode = replay**를 고릅니다.
2. **Experiment session → Open recording**로 새 창을 엽니다.
3. 새 창의 **Replay point**로 시점을 고릅니다. **Cycle results**에서 시험 번호, **Peak through…**, **Full curve peak**, 회수 상태와 Guardian 결정을 대조합니다. 가능하면 **Download CSV**로 내려받아 SHA-256을 비교하세요. 선택한 시점 이후에 보관된 결과도 표시될 수 있습니다.
4. 좌우 키는 저장 시점, 상하 키는 존재하는 사이클 사이를 이동합니다.
   텍스트 입력란이나 선택 메뉴를 조작할 때는 이 단축키가 적용되지 않습니다.

![Main의 Replay 세션 선택](assets/screenshots/2026-12-22/main-replay.png)

![기존 Live 구조를 사용하는 Replay](../gui/assets/screenshots/2026-12-22/replay.png)

예시 화면은 시뮬레이션의 1·2·8·12·20번째 사이클에서 보관한 BO와 Guardian 시점 열 개를 사용합니다. 그 외 사이클은 이 예시에 포함되지 않았습니다.

**완료 확인** — **REPLAY** 표시를 확인합니다. 런·사이클·시점을 바꿔도 장비는 동작하지 않습니다.
없는 스냅샷을 새 카메라 촬영으로 채우지 않습니다.
파일은 선택 시점 이후에 생성됐을 수도 있으므로 시점 근거와 일반 보관 파일을
구분합니다. [Replay](../gui/run_replay.md)를 참고합니다.

## Exercise 10 — 루프를 바꾸지 않고 런타임 구조 살펴보기

1. `/ide`에서 그래프와 노드/모듈 설정을 읽습니다.
2. 연결 계약과 관련 실행 근거를 찾아봅니다.
3. 별도의 개발 작업에서만 draft validation/compile/dry-run 후 저장 버전 적용을
   진행합니다. 이 실습에서는 편집본을 활성화하지 않습니다.

![Runtime IDE 그래프와 검사 영역](../gui/assets/screenshots/2026-12-22/ide-graph.png)

표시를 바꾸려면 **Modules → Live Canvas**에서 에이전트와 레이아웃 프로필을 선택합니다. 카드의 **Data contract**를 확인하고 **Desktop**과 **Mobile**에서 미리 봅니다. 이곳의 **Revision history**는 화면 배치 이력입니다. 실험 흐름을 바꾸려면 [실험 버전 저장 절차](#setup-versions)를 따릅니다.

![Live Canvas의 배치 라이브러리와 검사 영역](../gui/assets/screenshots/2026-12-22/ide-live-canvas.png)

생성한 핸들러의 소스가 바뀌었거나 이전 등록 정보에 해시가 없으면 코드를 다시 검토하고
등록하세요. 등록만으로 실행 환경이 격리되지는 않으므로 신뢰할 수 있는 코드만 사용합니다.

**완료 확인** — UI 리포트·모듈 구현·패키지 연결 계약·실행 그래프를 구분합니다.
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

### 실습을 마치며 확인할 사항

- 새 런 전에 물리 실행 범위를 선택할 수 있습니다.
- 프린터·단독 롤아웃·에이전트 태스크별 저장 버튼을 구분합니다.
- 한 후보의 원본 근거와 보관 파일을 찾을 수 있습니다.
- Resume, 새 Start, 읽기 전용 Replay를 구분합니다.
- 과거 스크린샷을 현재 물리 증거로 사용하지 않았습니다.

보관할 때 `runs/<run-id>/`와 참조 산출물을 함께 유지합니다.
`memory/`의 연결·설정에는 비밀정보가 있을 수 있으므로 공개 첨부하지 않습니다.

개발 환경·테스트·기여 절차는 [CONTRIBUTING](../project/CONTRIBUTING.md),
전체 화면 지도는 [GUI 구조](../../system/runtime/gui/visual_structure.md)를 참고합니다.
