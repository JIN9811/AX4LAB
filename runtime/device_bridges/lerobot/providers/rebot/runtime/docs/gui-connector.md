# AX4LAB GUI Connector v1

웹 콘솔, RViz, CUI, AX4LAB 프로그램이 같은 포즈·녹화 기능을 사용한다. RViz 위젯을 호출하거나 RViz 프로세스에서 데이터를 꺼내는 구조가 아니다. ROS 어댑터가 독립된 저장·녹화 서비스와 BT 실행기를 연결한다.

```mermaid
flowchart LR
  Web[AX4LAB 웹] --> API[GUI Connector HTTP API]
  CLI[CUI / Python client] --> API
  API --> Adapter[환경 어댑터]
  Adapter --> Capture[실측 포즈·트래젝토리 저장]
  RViz[RViz Teaching] --> Capture
  Adapter --> BT[BT.ROS2 → MTC]
  Capture --> Assets[포즈 DB / 녹화 JSON]
  BT --> Assets
```

## 연결

기본 주소는 `http://127.0.0.1:8787`이다. 웹 상단 연결 표시를 누르면 환경 이름, 모드, ROS domain과 지원 기능을 확인하고 포즈 저장·녹화를 사용할 수 있다. 지원되지 않는 기능은 비활성화된다. KO/EN은 표시 언어만 바꾸며, 저장 이름·노드 ID·작업 리비전은 바꾸지 않는다.

```bash
# 모터 없이 BT 실행 순서 시험
rebot-tasks start

# 이미 준비된 기존 플래닝 환경에 연결
rebot-tasks start --mode planning

# 다른 ROS 환경에 연결. 그 환경에 필요한 모델/MoveIt/BT 연동 서비스가 있어야 한다.
# 고정 이름의 rebot-planning 컨테이너 존재 검사만 생략한다.
rebot-tasks start --mode planning --external-planning --ros-domain 91
rebot-tasks connector
```

모드를 바꿀 때는 기존 콘솔을 `rebot-tasks stop`으로 종료한다. 콘솔 시작은 모터 ON·오류 리셋·RViz 시작을 하지 않는다. 현재 구현된 환경 어댑터는 `bt_simulation`, `ros2_moveit`이다. Isaac/다른 로봇은 같은 계약을 구현하는 어댑터가 추가로 필요하다. `--external-planning`만으로 임의 시뮬레이터를 지원하는 것은 아니다.

## HTTP 계약

| 요청 | 응답/동작 |
|---|---|
| `GET /api/connector` | `api_version`, `id`, `label`, `transport`, `mode`, `ros_domain`, `connected`, `ready`, `capabilities` |
| `GET /api/states` | 저장 자세 목록과 가용 상태 |
| `GET /api/trajectories` | 녹화 ID·이름·팔·길이·샘플 수; 원시 관절 배열은 보내지 않음 |
| `GET /api/teaching/status` | `available`, `recording`, 이름·팔·샘플 수·시간·상태 |
| `POST /api/teaching/pose` | `{"name":"inspection","arm":"both"}` |
| `POST /api/teaching/trajectory` | 시작 `{"action":"start","name":"transfer","arm":"both"}` |
| 동일 POST | 저장 종료 `{"action":"stop"}`, 취소 폐기 `{"action":"cancel"}` |

`capabilities`는 `workflow`, `stored_poses`, `trajectory_replay`, `pose_capture`, `trajectory_recording`을 각각 알려준다. 포즈 저장 기능은 RViz나 BT 액션 서버 연결 여부에 종속되지 않는다. 녹화 상태가 오래되면 가용하지 않다고 표시하며, 이미 녹화 중인 사실은 임의로 false로 바꾸지 않는다.

변경 요청에는 `GET /api/session`으로 받은 `token`을 `X-Rebot-Token` 헤더에 넣는다. 같은 출처·루프백 검사를 유지한다. 원격 AX4LAB에서는 SSH 포워딩 같은 기존 연결을 통해 로컬 API에 붙인다. 이 서버는 공개 인터넷용 인증 서버가 아니다.

요청 결과를 못 받았을 때 자동 재전송하지 않는다. 저장 목록·녹화 상태를 먼저 조회한다. 녹화 중 BT 실행, BT 실행 중 새 녹화는 거절한다. 녹화 종료/취소는 실행 잠금과 별개로 요청할 수 있다.

## Python 및 CUI

```python
# console/을 PYTHONPATH에 넣어 사용한다. 추가 Python 패키지는 필요 없다.
from rebot_tasks.client import ConnectorClient

connector = ConnectorClient("http://127.0.0.1:8787")
print(connector.info())
connector.save_pose("inspection", arm="both")
connector.start_recording("transfer", arm="both")
# 실제 티칭은 기존 제어 기능으로 수행한다. 녹화 자체는 움직이지 않는다.
print(connector.status())
connector.stop_recording()
print(connector.recordings())
# 기존 저장 작업도 같은 API 사용: 명시적 실행 요청에만 움직임
# run = connector.run("workflow_demo", revision=1, mode="simulation")
# print(connector.result(run["id"]))
# connector.cancel_run(run["id"])
```

```bash
rebot-tasks pose save inspection --arm both
rebot-tasks trajectory record transfer --arm both
rebot-tasks trajectory status
rebot-tasks trajectory stop     # 파일로 저장
rebot-tasks trajectory cancel   # 진행 중 녹화 폐기
rebot-tasks trajectory list
```

새 환경은 `console/rebot_tasks/connector.py`의 `GUIConnector` 계약을 구현하고, 동일 HTTP API에 연결한다. 사용자 입력을 임의 ROS 서비스 이름이나 셸 명령으로 전달하지 않는다. 기존 워크플로 API·리비전·실행 취소 규칙은 [task-console.md](task-console.md)를 따른다.


포즈 저장은 기존 `/teaching/save` → `teaching_store` → MoveIt `RobotStateStorage` 흐름을 그대로 사용한다. DB 경로는 기존 `config/warehouse.yaml`에서 정한 `.runtime/warehouse/moveit.sqlite3`이며 별도 포즈 저장소를 만들지 않는다. 웹·RViz에서 저장한 이름은 MotionPlanning **Stored States**와 BT **저장 자세 이동** 목록에서 공통으로 사용한다. Stored States는 목록 새로고침, 웹 목록은 다음 폴링에서 반영된다. 같은 이름 덮어쓰기는 기존 규칙대로 거절한다.

### 작업 보관 API

GUI와 CUI가 같은 작업 리비전을 사용한다. `GET /api/tasks`는 활성 작업을 반환하며 `?archived=true`는 보관함, `?archived=all`은 전체를 반환한다. 목록과 상세 응답의 `archived_at`은 ISO 시각 또는 `null`이다. 기존 파일은 필드가 없어도 읽을 수 있다.

`POST /api/tasks/{id}/archive` 또는 `/restore`에 `{"revision": N}`을 보내면 갱신된 문서를 반환한다. 성공 시 리비전은 1 증가한다. 보관 상태에서 저장/실행은 거절하며, 실행 중이거나 결과가 미확정인 작업의 보관/복원/삭제도 거절한다. 이는 문서 관리 기능이며 로봇 정지/토크 해제 명령을 호출하지 않는다. 삭제된 작업의 실행 스냅샷은 실행 이력에 남는다.
