# 모든 LeRobot 연결의 실측 자세 동기화 — 2026-10-15

새 `RebotVR.connect()`는 **현재 실측으로 실행 중인 가상 관절 제어기와 대기 목표를 맞춘 뒤** 제어 출력을 허용한다. RViz를 매번 닫고 켜는 것으로 대신하지 않는다. 기존 Quest 상대좌표 → Placo → 가상 JTC → LeRobot → 모터 경로를 유지한다.

## 왜 필요했나

기존 `model.py:seed_mock_from_measured()`는 ROS 그래프를 **처음 생성할 때** GenericSystem의 `initial_value`를 채웠다. `tools/physical.py:ensure_graph()`는 이미 실행 중인 컨테이너를 재사용하므로, 다음 LeRobot 세션에서 이 초기화가 실행되지 않았다. 실제 팔을 다른 자세로 옮겼거나 이전 가상 목표가 남으면, RViz의 실측 화면과 별개로 IK/JTC 내부 자세가 과거 값일 수 있었다.

Rerun 표시 옵션 자체는 관절 목표를 만드는 입력원이 아니다. 이번 수정은 표시 옵션이나 개별 CLI 분기에 넣지 않고 `Robot.connect()`가 공유하는 세션과 출력 broker에 넣었다.

## 변경 후 연결 순서

1. 기존 카메라 준비가 끝나면 공통 `Session.finish_connect()`가 동기화를 요청한다. 이전 action ticket과 가상 reference를 폐기하고 `/lerobot/targets` 출력을 막는다.
2. 기존 `/hardware/hold`와 `/vr/reset`의 성공 응답을 기다린다. HOLD 요청은 토크 OFF나 모터 오류 리셋이 아니다.
3. `/vr/synchronize`가 최신 `/hardware/joint_states`를 읽는다. 양팔의 팔 관절 12개와 표시용 집게 관절 4개를 기존 JTC에 전달한다. 이전 상대 pose 기준, IK 대기 목표, 트리거 대기값을 비운다. 동기화 도중에는 X로 TELEOP를 활성화할 수 없다.
4. 가상 `/joint_states`에서 **요청 이후 취득한 피드백이 실제 동기화 목표에 도달했는지** 확인한다. 명령을 발행했다는 이유만으로 성공 처리하지 않는다.
5. 기본 설정이면 기존 토크 ON 서비스를 통해 현재 실측 자세에서 HOLD한다. `enable_torque_on_connect=false`이면 ON만 생략한다. 어느 경우든 동기화는 필수다.
6. `/vr/complete_sync`에서 실측·가상 자세를 재확인한다. 이후에 취득한 새 가상 reference만 broker가 받는다. 이때 준비 완료가 되며, 기존 Y → X 및 grip 조작을 사용한다.

동기화 실패 시 제어 출력을 열지 않는다. 동기화에 실패하면 후속 ON을 요청하지 않는다. ON 이후 최종 확인에서 실패한 경우도 자동 OFF나 일괄 해제는 하지 않는다. 기존 종료 처리와 HOLD 정책을 따른다.

종료·소켓 재접속 시 출력 허용 상태와 ticket/reference를 폐기한다. 새 로봇 연결에서 다시 동기화해야 한다. Quest 입력만 끊겼다가 돌아오는 것은 새 `Robot.connect()`가 아니며, 기존 입력 유효시간·버튼 재활성화 규칙을 따른다. 이 패치는 Quest 재접속으로 자동 토크 ON하거나 자동 조작을 재개하지 않는다.

## 적용 범위와 아직 지원하지 않는 범위

| 진입 경로 | 동기화 적용 |
|---|---|
| `rebot-vr start/restart` | 내부의 정식 LeRobot 로봇 연결에서 적용 |
| `lerobot-teleoperate --robot.type=rebot_vr` | Rerun 사용 여부에 관계없이 적용 |
| `lerobot-record`에서 `rebot_vr` 로봇 연결 | 같은 `Robot.connect()`에서 적용. 실제 RGB-D 데이터셋 저장 전체 검증은 별도 |
| 추론 코드에서 `RebotVR.connect()` 호출 | 리더 유무와 무관하게 같은 초기화 적용. **임의 정책 action 실행은 여전히 미지원** |
| 기존 독립 `rebot-vr record` | 관측을 저장하는 별도 recorder이며 모터 제어 연결을 생성하지 않음. native와 동시 실행 금지 규칙 유지 |

현재 `ReferenceExchange.accept()`는 VR 리더가 발급한 일회용 ticket과 동일한 action만 허용한다. 공통 초기화를 넣었다고 VLA policy 출력 검사가 해제되거나 정책 실행 기능이 구현된 것은 아니다. 향후 정책 출력 경로를 추가할 때도 이 연결 초기화를 통과해야 한다. 별도 B601 follower나 외부에서 직접 CAN을 여는 프로그램까지 이 플러그인이 통제하지는 않는다.

## 수정 경로와 전후 차이

아래 경로는 `vr-moveit/` 기준이다. 작업 디렉터리는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`이다.

| 파일 | 이전 | 이후 |
|---|---|---|
| `lerobot_plugin/lerobot_teleoperator_quest3/runtime.py` | 카메라 준비 → ON/HOLD → ready | 공통 sync → 기존 ON/HOLD → 최종 activate 확인 → ready. 리더 없이 로봇만 연결해도 동일 |
| `tools/lerobot_broker.py` | 새 소켓에서도 최신 가상 reference를 즉시 ticket으로 발급 가능 | 연결마다 출력 차단, HOLD 응답과 가상 동기화 응답 대기, 새 reference만 승인 |
| `src/rebot_vr_mock/rebot_vr_mock/ros_node.py` | 시작 파일로만 JTC 초기화 | 실행 중인 JTC를 실측으로 맞추는 내부 서비스 두 개와 완료 확인 추가. VR pose/IK 대기값 폐기 |
| `src/rebot_vr_mock/rebot_vr_mock/lerobot_contract.py` | `clear()`가 pending ticket만 제거 | 이전 `latest` reference도 제거 |
| `tests/test_lerobot_runtime.py`, `test_broker_sync.py`, `test_pose_sync.py`, `test_lerobot_contract.py` | 재연결 동기화 검증 없음 | 실패 시 ON/출력 차단, 오래된 ticket, 실제·가상 자세 변경 등 회귀 검증 |
| `tests/test_release_hold.py` | 테스트 입력에 좌우 이름 v2 식별자가 누락되어 HOLD 테스트 6개가 제어 진입 전에 실패 | 실제 메시지와 같은 `side_schema`를 fixture에 추가. 실물 HOLD 코드는 변경 없음 |
| `tools/check_pose_sync.py` | 없음 | 네트워크 격리 컨테이너에서 실제 GenericSystem/JTC의 시작·재연결 동기화를 검증 |

IK 계산, 좌우·축 매핑, 모터 부호, 영점, 게인, 최대 관절 속도 2.5 rad/s, 집게 모터 제어법, `AGENTS.md`는 바꾸지 않았다. 연속 추종 중에 실측 기반 IK로 전환하는 패치도 아니다.

## 값과 실패 조건

- 실측/가상 관절 피드백은 기존처럼 100 ms 이내의 값을 사용한다.
- 기존 초기화와 같이 팔 엔코더가 URDF 한계를 **1도 이내**로 조금 벗어나면 가상 초기 목표만 한계로 투영한다. 차이는 `/vr/status.pose_sync.adjusted`에 남긴다. 실제 엔코더 값, 모터 영점, 관측에는 보정을 쓰지 않는다. 1도 초과는 거부한다.
- 가상 도달 확인 오차는 팔 0.0001 rad, 표시용 집게 0.00001 m다. 2초 안에 도달하지 않으면 실패한다.
- 동기화 중 실제 자세가 팔 0.01 rad 또는 표시용 집게 0.001 m보다 변하면 오래된 스냅샷으로 활성화하지 않고 재연결을 요구한다. 이는 **초기화 확인**이며 동작 중 추종 오차로 토크를 끄는 제한이 아니다.
- 동기화·활성화 RPC만 응답 대기 상한을 10초로 두었다. 일반 RPC는 기존 3초다. 동기화 내부 대기 상한을 포함하기 위한 것으로, 제어 주기나 카메라 지연 한도를 바꾼 것이 아니다.

## 검증

ROS/Placo와 LeRobot/영상 환경을 나누어 테스트한다. `tools/check_pose_sync.py`는 CAN 장치와 모터 owner가 없는 `--network none` 컨테이너에서 실행한다. 같은 ROS 그래프를 유지한 채 가상 관절과 서로 다른 두 실측 자세를 만들고, 16개 가상 관절 도달·출력 차단·새 ticket·stale 측정 거부를 확인한다.

최종 결과: ROS/Placo 271개 + LeRobot/영상 34개, 총 **305개 테스트 통과**. 별도 GenericSystem/JTC 통합 검사와 패키지 빌드도 통과했다. Placo의 기존 `hppfcl` → `coal` 명칭 변경 경고 1개가 있으며 테스트 실패는 없다.

실물 토크 ON/OFF, 오류 리셋, 팔 움직임, Quest를 착용한 실물 재검증은 이 변경의 검증 과정에서 수행하지 않았다.
