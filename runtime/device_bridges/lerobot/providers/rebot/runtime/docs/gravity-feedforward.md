# MoveIt 실물 MIT 중력보상

## 적용 범위와 공식 근거

현재 양팔 MoveIt 물리 실행의 motor owner에 적용했다. 기존 VR/Star Arm의 좌표계, IK, Kp/Kd, 토크 한도, 영점은 변경하지 않았다. 새로운 모터 위치 모드로 전환하지 않는다.

공식 기준은 Seeed `reBotArm_control_py` 커밋 `6415d43130d1e143c70dc106096a857ac5556f81`의 `dynamics/inverse_dynamics.py::compute_generalized_gravity`, `controllers/gravity_compensation.py::_gravity_comp_torque`, `config/rebotarm_rs.yaml`이다. `pin.computeGeneralizedGravity(model, data, measured_q)`를 기존 MIT feedforward에 사용하며 공식 RS 배율 `[1, 0.98, 0.98, 1, 1, 1]`을 각 팔에 적용한다.

공식 예제의 `start()`에는 전체 disable/enable이 있으므로 해당 객체나 시작/종료 절차를 호출하지 않는다. 종료 시 자동 원점 복귀도 도입하지 않았다.

## 변경 파일과 실제 동작

**2026-11-11 전달 경로 변경:** 물리 planning은 화면용 DDS 발행과 분리된 로컬 datagram으로 아래의 동일 중력 계산을 요청·수신하도록 수정했다. `gravity_feedforward.py --ipc-address rebot-planning-gravity-73`가 계산을 담당하며, 기존 ROS 토픽 방식은 다른 호출을 위해 유지한다. [발행 정지 진단 및 수정](control-latency-2026-11-11.md)을 참고한다. 아래 ROS 발행자 수 검사는 ROS 모드에만 해당하며, 로컬 모드는 단일 주소 바인딩과 요청 세션/순번으로 출처를 확인한다. 두 모드 모두 100ms 원본 데이터 신선도 기준을 유지한다.

- `src/rebot_vr_mock/rebot_vr_mock/gravity_model.py`: 현재 양팔 합성 URDF를 Pinocchio 동역학 모델로 읽는다. 관절 이름으로 q/torque 인덱스를 대응하므로 내부 순서에 의존하지 않는다. 기존 ROS 경로의 raw motor radians를 그대로 사용한다. 양팔 베이스 yaw ±90도 및 세계 중력 `(0,0,-9.81)`를 모델에 포함한다.
- 모델은 기존 `model.py`가 붙인 D405와 마운트를 포함한다. 공식 카메라 URDF의 질량 0.072kg은 계산에 포함된다. 마운트·케이블·쥔 물체에 대해 모델에 없는 질량을 임의로 추가하지 않았다. 그런 추가 하중은 별도 실측/보정 대상이다.
- `tools/gravity_feedforward.py`: `/hardware/joint_states` 실측으로 계산하고 `/hardware/gravity_feedforward`의 `JointState.effort`에 12축 토크를 보낸다. 원본 관측 timestamp를 유지한다. CAN 연결과 모터 쓰기는 전혀 없다.
- `src/rebot_vr_mock/rebot_vr_mock/gravity_feedforward.py`: 기존 feedforward에서 g(q)로 공식 smoothstep 형태의 0.5초 전환. finite 검사와 기존 토크 한도(1–3축 36Nm, 4–6축 14Nm)를 유지한다. 보상을 기존 torque에 매번 더해 누적하지 않고 해당 feedforward 값으로 교체한다.
- `tools/hardware_sink.py`: `--gravity-compensation` opt-in. 목표각·속도입력·Kp/Kd는 그대로 두고 MIT feedforward만 갱신한다. 최초 신선한 g(q)를 받기 전에는 이전 지지 토크로 대기한다. 전환 완료 전 이동 목표를 적용하지 않는다. 데이터가 100ms보다 오래됐거나 발행자가 없거나 둘 이상이면 새 목표 진행을 멈추고 마지막 지지 목표각·토크를 유지한다. 입력 지연만으로 영구 모터 오류를 만들지 않으며, 중단된 실행은 새 Execute가 필요하다. 0Nm나 OFF로 바꾸지 않는다. 아래 2026-11-17 수정 내용을 참고한다.
- `tools/planning_execution.py`: 중력보상 사용 시 `gravity_ready`까지 확인하고 계획 실행을 받아들인다.
- `tools/physical_planning.launch.py` 및 실제 `.runtime/planning/physical-planning.launch.py`: 계산 노드 자동 시작을 추가했다. 현재 세션은 RViz 재시작 없이 동일 계산 노드를 별도로 실행해 적용했다.

상태 파일 `work/rs-observer/hardware-sink-status.json`에 `gravity_compensation`, `gravity_ready`, `support_torque`가 표시된다. g(q)가 바뀌어도 기존 motor owner 하나만 실제 CAN 명령을 쓴다.

## 실행과 재시작 주의

`--gravity-compensation`은 **`tools/hardware_sink.py`의 옵션**이며 `lerobot-teleoperate` 옵션이 아니다. 현재 MoveIt owner에는 이미 적용돼 있으므로 두 번째 owner를 실행하면 안 된다. 계산 노드는 현재 물리 planning launch에 포함됐으며, owner 재시작 시 기존 인자에 이 옵션을 유지한다.

`motor-hold-targets.json`은 중력보상 사용 여부를 저장한다. 보상 세션의 RUNNING HOLD를 보상 없는 owner가 재개하면 마지막 g(q)가 잘못된 고정 토크로 남을 수 있으므로, 해당 재시작은 명확한 오류로 차단한다. 명시적 torque-off/reset 명령은 이 설정 검사로 막지 않는다. 보상을 끄는 과정은 단순히 0Nm로 만들면 처질 수 있으므로 이 작업에 포함하지 않았다.

## 검증과 관측 결과

- Pinocchio `g(q)`와 정지 상태 RNEA, 퍼텐셜 에너지 미분을 비교했다. 같은 관절각의 양팔에서 베이스 yaw 차이에도 중력 토크가 일치함을 확인했다.
- 기존 torque에서 시작, 첫 신선한 데이터 대기, 0.5초 전환, 데이터 상실 후 토크 보존, Kp/Kd/목표각 불변, 보상 없는 재시작 차단을 포함해 관련 Python/ROS 테스트 **73개 통과**.
- 첫 적용은 초기 모터 상태 조회가 ROS 콜백을 직렬화하는 동안 g(q)가 오래된 것으로 판정돼 시작 전에 HOLD에 머물렀다. 그때 torque는 기존 값 그대로였다. 최초 데이터 대기와 실행 중 데이터 상실을 구분해 수정하고 회귀 테스트를 추가했다. 신선한 RUNNING 상태를 14개 모터에서 확인해 기존 HOLD 목표/토크를 복원했으며 disable/reset을 보내지 않았다.
- 수정 후 현재 자세의 정지 상태 오차(deg): 왼 J2 `0.667 → -0.158`, J3 `0.760 → 0.223`, J4 `0.737 → 0.216`; 오른 J2 `0.414 → -0.060`, J3 `2.003 → 0.213`, J4 `1.805 → 0.438`. 12축 목표각 변경은 0이었다. 이때 보상 토크는 양팔 J3 약 6.9Nm, J4 약 2.15Nm.
- 근거 파일: 실제 workspace의 `work/rs-observer/gravity-before.json`, `gravity-after.json`, `gravity-ramp-check.json`.

이 결과는 해당 자세에서의 정지 검증이다. 모든 자세·속도·물체 하중에서의 정확도나 안정성을 검증했다는 뜻은 아니다. 주행 속도 배율은 바꾸지 않았다.


## 2026-11-17: 보상 요청 순서와 일시 지연 복구

### 원인과 변경 전후

`planning-motor.log`의 `1794920638` 시점에는 루프 시작에서 받아 둔 관측의 나이가
19.896ms였다. 같은 루프의 모터 위치 조회가 왼팔 61.589ms, 오른팔 63.195ms
소요되었고, 실제 보상을 적용할 때에는 원본 관측이 각각 105.545ms/107.212ms
지난 상태였다. 이는 **관절 관측의 나이**이며, Pinocchio 계산 시간이나 LAN 지연
자체를 뜻하지 않는다.

기존 `tools/hardware_sink.py::tick()`은 루프 시작에서만 응답을 받았고,
양팔의 위치 조회와 MIT 전송이 모두 끝나야 다음 계산을 요청했다. 위치 조회 중
더 새로운 응답이 도착해도 사용 직전에 다시 확인하지 않았다. 100ms를 한 번
넘으면 `record_fault()`가 전체 오류와 HOLD를 저장하여, 입력이 정상으로 돌아와도
오류 리셋 전에는 다음 Execute를 받을 수 없었다.

변경 사항은 같은 파일의 다음 경로에 한정한다.

- `observe_gravity()`: 각 팔의 위치 조회가 끝나면 MIT 전송 전에 계산을 요청한다.
  다른 팔은 가장 최근 실측을 사용하며, 두 팔 중 오래된 **원본 조회 시작 시각**을
  보존한다. 한쪽 팔이 다른 팔의 CAN 조회 완료를 기다리는 장벽을 추가하지 않는다.
- `poll_gravity()` / `update_gravity_control()`: 보상을 사용할 때 다시 비차단 응답
  수신을 수행한다. 두 작업 스레드가 같은 소켓과 요청 순번을 동시에 수정하지
  않도록 짧은 잠금으로 보호한다. 계산 응답을 기다리는 sleep이나 blocking read는 없다.
- 보상값이 여전히 오래됐으면 그 값을 새로 적용하지 않는다. 팔의 마지막 목표각,
  Kp/Kd와 지지 feedforward는 유지하고 목표 속도만 0으로 둔다. 집게도 기존 목표를
  유지한다. 실제 모터 fault·관절 피드백 지연의 기존 오류 처리는 그대로다.
- 버퍼 실행은 기존 경로를 취소한다. 연속 목표 스트림은 실행 측의 idle 확인까지
  `gravity_rearm`으로 재진입을 막는다. 입력이 회복되었다는 이유만으로 지난 실행의
  시간상 앞선 목표로 점프하지 않는다. 신선한 입력과 idle 확인 뒤 새 Execute가 가능하다.
- 직접 티칭 중이면 기존 EXITING 전환으로 일반 HOLD에 복귀한다. 다음 티칭은
  사용자가 다시 시작한다. 원래 모터 오류나 사용자 HOLD를 자동 해제하지 않는다.

100ms 데이터 신선도, 0.5초 초기 블렌딩, Pinocchio 계산식·중력 배율·게인·토크
한도·좌표계는 변경하지 않았다. 상태 파일에는 `gravity_waiting`,
`gravity_wait_count`, `gravity_rearm`, `gravity_diagnostic`을 추가했다.

### 검증 및 적용 범위

분리된 ROS domain 179에서 모의 CAN과 실제 Pinocchio 계산 프로세스를 사용했다.
조회 중 응답 도착, MIT 이전 계산 요청, 반대쪽 팔 조회 지연, 100ms 초과 시 지지
유지, 계산 프로세스 중단/재개, 티칭 종료, 중단 경로 재진입 방지, 실제 motor fault
유지에 대한 회귀 시험을 수행했다. 실물 이동 검증은 포함하지 않는다.
자료: 작업 루트 `work/gravity-order-20261117/`의 `red-tests.log`,
`teaching-red.log`, `stream-red.log`, `validation.log`, `deployment.json`.

실행 소스에 파일을 반영해도 이미 실행 중인 Python owner는 이전 함수를 계속
사용한다. 기존 버전에서 저장한 오류 잠금은 이 패치가 소급 삭제하지 않는다.
현재 owner 교체와 기존 오류 복구는 별도 절차로 진행해야 한다.
