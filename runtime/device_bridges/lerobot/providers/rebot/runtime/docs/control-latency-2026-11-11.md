# ROS 상태 발행 정지와 Go Home 후 계획 거절 — 2026-11-11

## 서로 다른 두 원인

Go Home 후 Plan이 거절되는 문제와, 약 350ms 제어 정지 후 중력보상 값이 만료되는 문제는 별개였다. 모터 오류를 먼저 리셋하면 두 원인의 증거를 잃으므로 현재 목표, 실측, ROS 수신 시간, 모든 Python 스레드의 정지 위치를 먼저 기록했다.

### Go Home 뒤 남아 있던 RViz 목표

실제 오른팔 HOLD의 `right_joint2`는 약 +0.00003666rad였지만 RViz 오른팔 목표를 IK로 역산한 값은 −0.03077772rad였다. 홈 복귀 전 목표가 남아 있었다. 초기 실측을 수용하기 위해 생성한 세션 모델의 임시 하한은 −0.03293798rad였지만, 이미 정상 범위로 복귀한 관절을 다시 공식 하한 0 아래로 보내는 경로는 기존 recovery 검사에서 거절된다.

- 저장한 두 팔 RViz 목표로 계획하면 5회 모두 거절됐다.
- 왼팔의 편집된 목표는 유지하고 오른팔 목표만 SRDF `home`으로 바꾸면 5회 모두 성공했다.
- `tools/grasp_search.py`는 기존 실행 및 실측 홈 도달 확인을 통과한 팔만 `home_completion`에 기록한다.
- `src/rebot_rviz_controls/`의 HomePanel은 새 완료 이벤트를 받아 MoveIt의 `getQueryGoalState()` / `setQueryGoalState()`로 해당 팔 목표만 SRDF home으로 맞춘다. 다른 팔과 집게의 편집값은 유지한다.
- 버튼·우클릭 메뉴·서비스 호출로 시작한 홈 복귀를 모두 처리한다. 시작 시 남아 있던 상태, 중복 이벤트, 오래된/미래 이벤트는 적용하지 않는다. 일부 팔만 성공하면 그 팔만 갱신한다.

공식 관절 제한, 충돌 검사, 모터 좌표계와 제어 게인은 변경하지 않았다. `home_contact_validation.cpp`의 변경은 거절한 관절·경로점·값을 로그에 남기는 진단 보강이다.

## 347ms 정지의 직접 증거

2026-11-11 18:54:11 KST (`1794390851`) RViz 재연결 중 motor owner의 루프 간격이 **346.675ms**로 늘었다. 120ms와 241ms 시점에 외부 감시 프로세스가 `faulthandler`로 전체 스레드를 기록했다.

두 스택 모두 같은 위치였다.

```text
motor-telemetry
  rclpy/publisher.py:70  publish
  tools/hardware_sink.py:632  self.states.publish(msg)
  rebot_vr_mock/latest_telemetry.py:38  callback()

main executor
  gravity_reference 진입 직전 진단 write 이후 Python 실행 재개 대기

arm / position worker threads
  concurrent.futures.thread._worker:89  다음 작업 대기
```

설치된 rclpy의 native `Publisher::publish()`는 Python 메시지를 변환한 뒤 GIL을 보유한 채 `rcl_publish()`를 호출한다. 따라서 별도 **Python 스레드**로 발행을 옮겨도 native 발행이 지연되면 같은 프로세스의 제어 실행까지 정지할 수 있다. 이번 기록은 실제 발행 호출이 정지 지점임을 확인한다. DDS 내부의 어느 mutex/전송 연산인지까지 native stack을 수집한 것은 아니다.

이후 루프가 재개됐을 때 중력 토크의 원본 관절 timestamp는 이미 약 400ms 전이었다. 기존 100ms 신선도 검사에 걸려 새 이동이 잠겼다. 모터 파라미터 읽기나 Pinocchio 중력 계산이 350ms 걸렸다는 증거는 없다. 오류를 기록한 **다음 정상 tick**의 읽기 9ms/작업 19ms만 보면 원인이 가려지는 이유도 이 때문이다.

단순 idle 확인, 작은 메시지 1개 구독자 실험, Python CAN 모의 실행에서는 재현되지 않았다. 이 결과를 근거로 해결됐다고 판단하지 않는다. 실제 연결 전환에서 재현된 native 발행 정지를 기준으로 수정·검증해야 한다.

## 적용 범위와 실물 복구

홈 완료 목표 동기화는 실제 실행 소스와 배포 저장소에 함께 반영했다. 새 HomePanel 바이너리와 탐색 작업자도 실행 중이다. 이후 실제 MoveIt의 계획 요청은 20회 모두 성공했다. 이는 계획만 요청한 결과이며, 실물 Execute 성공을 뜻하지 않는다.

발생 지점 확인 후 기본 발행 모드와 `RMW_FASTRTPS_PUBLICATION_MODE=ASYNCHRONOUS`를 별도 환경에서 비교했지만 두 경우 모두 347ms 정지가 재현되지 않았다. 따라서 발행 모드만 바꾸는 방법은 채택하지 않았다. 아래 프로세스 분리 수정은 소스와 실제 실행 제어기에 반영했다.

지연을 포착한 뒤에는 오류 HOLD를 유지했다. 이후 사용자가 받침을 전제로 한 복구를 승인하여 양팔 OFF → 실제 정지 응답 확인 및 오류 리셋 → 수정 제어기 재시작 → 현재 자세 HOLD를 수행했다. 오른팔 2번의 유지 목표가 이전 세션 모델 하한보다 약 0.000128rad 낮아 기존 자동 복구가 모델을 한 번 더 갱신했다. 이 갱신에서는 토크 OFF를 보내지 않았다. 타임아웃·충돌 검사·게인·토크 한도는 완화하지 않았다.

복구 후 15초 동안 상태 보고 61개를 수집했다. 오류 없이 양팔 토크 ON, 중력보상 준비, 단일 CAN owner, `gravity_transport=local_datagram`, DDS 자식 프로세스 정상 및 전송 누락 0을 확인했다. 이 보고에 포함된 루프 간격은 평균 20.20ms, 최대 23.08ms였다. 보고 주기는 약 250ms이므로 모든 제어 tick을 계측한 값은 아니다. 시작·서비스 처리 구간을 포함한 owner 전체 최대 간격 227.48ms도 기록에 남겨 두었다. 실물 이동 경로 또는 여닫기 명령은 이 검증에서 실행하지 않았다. 자료는 `work/control-process-isolation-20261111/recovery-*.json`에 있다.

## 제어와 화면 발행 분리 수정

변경 전에는 모터 제어와 ROS 발행이 같은 Python 프로세스의 서로 다른 스레드였다. 중력 계산도 화면과 같은 `/hardware/joint_states` 토픽을 입력으로 받아 다시 ROS로 반환했다. 화면 발행이 막히면 제어 실행과 중력 입력 둘 다 영향을 받았다.

변경 후 물리 planning의 경로는 다음과 같다.

```text
기존 CAN owner ── 비차단 local datagram ── DDS 발행 자식 프로세스 ── RViz/MoveIt
      │
      └── 실측 + 원본 획득시각 ── 로컬 중력 계산 프로세스 ── 같은 Pinocchio g(q)
                                      └── 요청 세션/순번에 대응한 응답 ── CAN owner
```

- `process_telemetry.py` / `tools/telemetry_publisher.py`: 기존 관절 실측·수락 목표·상태·집게 접촉 토픽을 전용 자식 프로세스에서 발행한다. owner는 크기가 제한된 비차단 UNIX datagram만 보낸다. ROS 메시지 시각을 유지하고, 밀린 상태는 최신값으로 병합한다. 같은 배치의 양팔 접촉 이벤트는 보존한다. 자식은 CAN 핸들을 갖지 않으며 owner 종료 시 함께 정리된다.
- `gravity_ipc.py`: 화면 발행과 독립된 로컬 중력 요청/응답이다. owner가 저장한 원본 획득시각, 요청 세션 및 순번을 검증한다. 오래된·중복·다른 세션·비정상 토크 응답은 사용하지 않는다. 수신 시각으로 오래된 관측을 새 값처럼 만들지 않는다. 두 팔 관측 중 오래된 획득시각을 적용한다.
- `tools/gravity_feedforward.py`: 새 `--ipc-address` 모드에서도 기존 `GravityModel.compute()`를 그대로 호출한다. ROS를 통한 기존 모드도 유지한다. Kp/Kd, 목표각, 중력 배율, 0.5초 전환, 100ms 신선도 및 토크 한도는 변경하지 않았다.
- `tools/planning.py` / `tools/physical_planning.launch.py`: 물리 planning 시작 시 새 경로를 함께 선택한다. 기존 `rebot-planning start/restart` 구문을 그대로 쓴다. VR/Star Arm 실행 옵션에는 추가하지 않았다.

화면/상태 전송이 오래 멈추면 MoveIt의 기존 실측 신선도 검사에서 해당 실행을 중단할 수 있다. 이 수정은 표시 장애가 CAN 제어와 중력보상을 같이 정지시키는 의존성을 없애며, 오래된 실측으로 이동을 계속하도록 검사를 풀지 않는다. 중력 계산 프로세스 자체가 멈추면 기존 오류 HOLD와 마지막 지지 토크 유지가 그대로 작동한다.

회귀검증은 실제 모터가 없는 ROS domain 181 및 네트워크 격리 컨테이너에서 수행했다. 네이티브 GIL 정지 재현, 화면 발행 자식 450ms 정지 중 실제 Pinocchio/모의 CAN 제어 지속, 중력 계산 중단 시 원래 HOLD 동작, 큰 상태 메시지와 양팔 접촉 전달, 기존 제어·집게·리셋·종료 회귀검사 **193개가 통과**했다. 실물 적용 후의 짧은 정지 상태 관측은 위 복구 기록과 구분하며, 장시간 실행이나 모든 DDS 장애 조건을 실물에서 검증했다는 뜻은 아니다.

변경 전 복사본, 실패→성공 테스트 기록 및 검토 기록은 `work/control-process-isolation-20261111/`에 보관한다.

## 근거 및 검증 자료

작업 루트의 `work/gravity-home-stall-20261111/`에 다음 자료를 보관했다.

- `owner-delays.jsonl`, `owner-stacks.log`: 120/241ms 정지 시점과 전체 스레드 스택.
- `captured-publish-stall-status.json`: 최대 루프 간격, 첫 오류, 실제 모터 상태.
- `home-evidence/marker-ik.json`, `marker-probe-results.json`, `marker-synced-results.json`: 동일 목표의 수정 전후 계획 결과.
- `home-source-manifest.json`, `home-scoped.diff`: 변경 경로와 변경 전후 내용.
- `home-evidence/goal-sync-test.log`, `panel-test.log`, `recovery-test.log`: 선택 팔 갱신, 중복/과거 이벤트, Qt 패널, 기존 경로 검사 검증.
- `live-plan-delay-probe.json`: 변경 후 실제 MoveIt 계획 전용 요청 20회 결과.
- `pub-rviz-evidence/report.json`, `pub-rviz-evidence/comparison.json`: 별도 환경의 발행 모드 비교와 재현 한계.

참고 구현: [rclpy Jazzy Publisher](https://github.com/ros2/rclpy/blob/jazzy/rclpy/src/rclpy/publisher.cpp), [Fast DDS 2.14.6 DataWriterImpl](https://github.com/eProsima/Fast-DDS/blob/v2.14.6/src/cpp/fastdds/publisher/DataWriterImpl.cpp), [ROS rmw_fastrtps 발행 모드](https://github.com/ros2/rmw_fastrtps#change-publication-mode).
