# MoveIt 궤적 목표 속도를 MIT에 전달

## 현재 상태: 실물 적용 중단

실물에서 끊김이 악화됐다는 피드백으로 owner의 `--trajectory-velocity`를 제거하고 기존 위치 입력과 목표 속도 0으로 복구했다. 중력보상·게인·기존 위치 보간은 유지한다. relay도 기본 비활성화했다(`relay_trajectory_velocity=false`).

관찰한 로그에는 실행 중 피드백 신선도 조건에 의한 중단이 있다. 정지 상태 4초 측정에서 기존 `/joint_states` 원본 stamp 간격은 평균 10ms / 최대 10.25ms, 새 relay는 평균 약 12.6ms / 최대 79.9ms였다. 실제 출력 간격도 최대 100.2ms였다. 이는 추가 경로에서 누락/지연이 있다는 증거이며, 움직일 때의 전체 떨림 원인이 하나로 확정된 것은 아니다. 새 경로는 목표각 입력도 바꾸며 보간된 위치와 전달 속도의 미분 일치도 보장하지 않는다. 현재 재활성화하지 않는다.

## 이유와 전후 차이
기존 실물 출력은 MIT 목표각을 갱신하면서 목표 속도는 항상 0 rad/s를 보냈다. 이제 물리 MoveIt 세션에서 `tools/hardware_sink.py --trajectory-velocity --preserve-planning-support`를 지정하면 JTC가 계산한 관절별 목표 속도를 전달한다. 일정 속도 상수나 실측 오차로 만든 속도가 아니다. 이 옵션은 LeRobot CLI 옵션이 아니며 VR/Star Arm 기본 경로는 바뀌지 않는다.

## 입력과 변경 경로
- `tools/planning_execution.py`: `/{left,right}_arm_controller/controller_state`의 **reference.positions / reference.velocities**를 원본 timestamp와 함께 `/planning/{left,right}_joint_targets`로 전달한다. position-only 가상 하드웨어의 feedback.velocities나 `/joint_states.velocity`는 사용하지 않는다.
- `tools/hardware_sink.py`: 같은 메시지의 q(rad)와 v(rad/s)를 관절명으로 정렬한다. 기존 위치 보간 가중치를 q/v 쌍에 동일 적용한다. 위치 보간식을 바꾸거나 미분해서 속도를 새로 만들지 않는다. 따라서 전달 속도는 JTC 속도의 보간값이며, 기존 선형 위치 보간의 수학적 미분과 같다고 보장하지 않는다.
- `src/rebot_vr_mock/rebot_vr_mock/hardware_hold.py`: `send_mit(q, v, kp, kd, feedforward)`에 각 관절의 속도를 전달한다. Kp/Kd, 좌표 부호, g(q), 집게 설정은 유지한다.

## 전환과 검사
첫 Execute tick은 기존 지지 각도와 속도 0으로 시작한다. HOLD, 입력 만료, 잘못된/중복 발행 소스에서는 새 이동을 중단하고 기존 위치 지지와 중력보상을 유지하며 속도 목표만 0으로 만든다. 정상 종료도 마지막 확인된 q·Kp/Kd·토크를 보존한 채 v=0을 보낸 후 연결을 닫는다. 토크 OFF 명령은 보내지 않는다.

원본 데이터 최대 나이는 100ms이며 여섯 관절명·유한값·속도 절댓값 2.5rad/s 이내를 검사한다. 2.5는 기존 최대 속도에 맞춘 입력 검증 상한이며 실제 명령 속도가 아니다. 실제 속도는 RViz scaling과 계획 궤적에서 나온다. `/hardware/accepted_targets.velocity`와 상태 파일의 `commanded_velocity`에서 전송 후 상태 확인된 값을 볼 수 있다.

검증: `tests/test_mit_velocity.py`, `tests/test_trajectory_velocity.py`. 가짜 CAN을 사용해 관절별 다른 속도, q/v 쌍 보간, 최초 0, 소스 누락/만료/NaN/중복, HOLD·종료 시 지지 유지, reference와 feedback 구분을 검사한다. 실제 운동의 추종성 개선 정도는 별도 실행 비교가 필요하다.
