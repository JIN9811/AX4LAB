## 웹 작업 콘솔 — BehaviorTree.ROS2 / MTC (2026-11-17)

오류 복구 API: `GET /api/recovery`, `PATCH /api/recovery/config`, `POST /api/recovery/start`, `POST /api/recovery/cancel`. [인증 포함 예시·RViz 설정·허용 조건](error-recovery.md). 설정 기본값 OFF이며 기존 작업을 자동 재개하지 않는다.

웹에서 저장 자세·집게·대기·반복을 편집하고 실행한다. [설계·사용법·검증 범위](task-console.md), [공식 설명서 기능 조사](task-console-references.md).

```bash
# 모터 없이 순서/반복/취소만 시험하는 웹 콘솔 시작
rebot-tasks start
# 웹 주소: http://127.0.0.1:8787/
# 상태/현재 실행/로그 조회
rebot-tasks status
rebot-tasks logs
# 콘솔만 종료. 진행 중 작업 취소 후 종료하며 토크 OFF 명령은 보내지 않는다.
rebot-tasks stop

# 이미 실행 중인 기존 플래닝 세션에 연결 (자동 모터 ON/오류 리셋 없음)
rebot-tasks start --mode planning
# 저장 작업·이력 조회
rebot-tasks task list
rebot-tasks history
# GUI와 동일하게 저장된 리비전을 모드 지정해 실행
rebot-tasks run workflow_demo --revision 1 --mode simulation
# 현재 작업에 취소 요청. 완료 응답 전에는 새 작업을 실행하지 않는다.
rebot-tasks cancel
# 소스 변경 후 새 콘솔 이미지/웹 번들 빌드 (실물 자동 시작 없음)
rebot-tasks build
```

### 파지 모델과 MTC 경로

작업 콘솔의 **파지 모델** 창에서 선택된 백엔드, 모델별 상주 상태와 PID를 확인하고 로드·언로드할 수 있다. 탐색 프로세스가 시작될 때 해당 백엔드의 모델을 미리 로드한다. 같은 세션에서 다시 촬영하면 이미 준비된 모델을 사용한다.

```bash
rebot-grasp start --arm right --grasp-backend graspnet
rebot-grasp model-status
rebot-grasp unload
rebot-grasp load
rebot-tasks start --mode planning
```

백엔드는 `graspnet`, `yolo_obb`, `yolo_foundationpose` 중 하나를 선택한다. 마지막 옵션은 YOLO와 FoundationPose를 함께 로드한다. 작업 실패로 순서 실행이 중단되면 모델 창의 **언로드**를 이용할 수 있다.

작업 편집기에 **파지 모델 관리(로드) → 파지 후보 검출 → 파지 후보에 접근 → 파지 모델 관리(언로드)** 순서로 연결한다. 검출과 접근에 같은 팔을 지정한다. 검출 단계는 현재 손목 카메라 위치에서 촬영하므로 대상이 이미 화면에 들어와 있어야 한다. 접근 노드의 기본 모드는 **계획**이다. **실행**을 선택하면 준비 자세에서 파지 위치까지 선택한 경로로 접근하며, 집게 닫기는 별도 동작이다.

| MTC 연결 방식 | 경로 구성 |
| --- | --- |
| 선택 후보 · 순차 | 선택한 후보의 준비 자세로 이동한 뒤 직선으로 접근 |
| Fallbacks · 순서대로 시도 | 선택한 후보부터 최대 다섯 개의 완전한 접근 경로를 시도하여 처음 성공한 경로 선택 |
| Alternatives · 비용 비교 | 여러 후보의 성공 경로 중 MTC 비용이 낮은 경로 선택 |
| Merger · 양팔 경로 병합 계획 | 별도 노드에서 왼팔과 오른팔의 저장 자세로 가는 경로를 병합하고 충돌 검사 |

촬영 후 120초가 지나거나 기준 관절 자세가 달라지면 검출을 다시 실행한다. 현재 구성은 손목 카메라의 기존 CAD 외부 파라미터를 사용한다. 연결 방식의 의미는 [MoveIt Task Constructor 문서](https://moveit.picknik.ai/main/doc/concepts/moveit_task_constructor/parallel_containers.html)에서 확인할 수 있다.

처음에는 왼쪽 **순서와 반복 · 동작 모의** 예제를 선택해 **검증 → 동작 모의 실행**을 누른다. 실제 반복은 **반복 → 순서 실행 → 저장 자세 이동 1 → 저장 자세 이동 2**로 만든다. 시간 반복은 현재 사이클을 끝낸 뒤 종료한다. 실행 중 순서·파라미터를 편집해도 현재 실행 스냅샷은 바뀌지 않는다.

**첫 노드(PLAY 포함) 변경·삭제:** 노드를 선택 → 오른쪽 **노드 유형**에서 변경한다. 순서 전체에 반복·재시도를 붙이려면 **부모로 감싸기**를 사용한다. **노드만 삭제 · 자식 유지**는 자식 하나를 남기고 부모만 지운다. **하위 트리 삭제**는 하위 동작까지 지우며 실행 취소로 복구할 수 있다. 첫 노드를 모두 지운 뒤에는 팔레트에서 원하는 새 첫 노드를 추가한다. 저장된 작업은 **저장**을 눌러야 바뀐다.

**저장 자세 이동 → 그리퍼 동작**: 기본은 **현재 그리퍼 상태 유지**(`gripper_mode=preserve`). **저장된 그리퍼값 적용**(`saved`)을 고르면 팔 이동 후 저장된 집게값까지 적용한다. 운반은 `A 이동(유지) → 집게 닫기 → B 이동(유지) → 집게 열기`로 연결한다. 포즈에는 집게값을 계속 저장하며, 녹화 궤적 재생의 집게 타이밍은 변경하지 않는다.


### 포즈 저장·트래젝토리·공통 GUI 연결

```bash
# 현재 환경·지원 기능 조회
rebot-tasks connector
# 현재 실측 자세 저장: 팔과 그리퍼 포함
rebot-tasks pose save inspection --arm both
# 녹화만 시작. 티칭 모드/토크를 자동으로 켜지 않는다.
rebot-tasks trajectory record transfer --arm both
rebot-tasks trajectory status
rebot-tasks trajectory stop       # 종료 후 저장
rebot-tasks trajectory cancel     # 진행 중 녹화 폐기
rebot-tasks trajectory list
# 외부 ROS 플래닝 환경에 연결. 기존 콘솔 종료 후 사용.
rebot-tasks start --mode planning --external-planning --ros-domain 91
```

웹 상단 연결 표시 또는 RViz Teaching에서 같은 포즈·녹화 기능을 사용한다. BT의 **녹화 재생 / ReplayTrajectory**에서 녹화 ID와 속도(0.1~1.0)를 선택한다. [커넥터 API·Python 예제](gui-connector.md).

### 작업 보관·복원

웹의 **작업** 목록에서 선택해 보관하고 **보관함**에서 복원한다. 영구 삭제는 보관함에서 대상 이름을 확인한다. 보관 중에는 수정/실행할 수 없다. 삭제해도 실행 이력은 유지한다.

```bash
# 활성 작업, 보관한 작업, 전체 목록
rebot-tasks task list
rebot-tasks task list --archived
rebot-tasks task list --all
# ID와 현재 revision은 list/show 출력으로 확인한다.
rebot-tasks task show TASK_ID
# 아래 N 대신 현재 revision 숫자를 입력한다. 보관/복원마다 1 증가한다.
rebot-tasks task archive TASK_ID --revision N
rebot-tasks task restore TASK_ID --revision N
# 영구 삭제: 복원 불가. CLI는 기존 호환성을 위해 활성 작업도 직접 삭제할 수 있다.
rebot-tasks task delete TASK_ID --revision N
```

생성·복제는 이름을 정한 초안으로 연다. 노드 추가 → 저장 → 검증 → 실행 순서다. 작업을 바꿀 때는 실제로 수정한 내용이 있을 때만 이탈 경고를 띄우며, **저장 후 이동**도 선택할 수 있다.
