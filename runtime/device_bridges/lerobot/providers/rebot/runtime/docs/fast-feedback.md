# 빠른 실물 위치 피드백과 축 매핑 대조

2026-10-11. 범위: 모터를 움직이지 않고 최신 위치를 빠르게 읽어 MoveIt/RViz에 전달한다. 실제 모터 목표, enable/disable, 영점, 모드, active-report 설정은 전송하지 않았다.

## 느렸던 이유와 변경

설치된 [MotorBridge v0.5.6 getter](https://github.com/motorbridge/motorbridge/blob/c652ce420e7da1008fa1864cc7f47d7d7c57fdb6/motor_vendors/robstride/src/motor.rs#L694)는 응답 캐시가 아직 없으면8ms sleep 후 다시 확인한다. 기존 코드는 모터7개를 순서대로 호출해 한 팔 약57ms가 필요했다. 이 값은 물리 CAN 응답시간이나 모터 제어 한계가 아니었다.

공식 SDK에는 [모터마다 별도의 parameter cache/Mutex](https://github.com/motorbridge/motorbridge/blob/c652ce420e7da1008fa1864cc7f47d7d7c57fdb6/motor_vendors/robstride/src/motor.rs#L143)가 있으며 수신 frame은 motor ID로 분배된다. 서로 다른 모터의 getter를7개 worker에서 동시에 호출해 기다리는 시간을 겹쳤다. 같은 motor handle에 두 요청을 동시에 보내지는 않는다. SDK의 소스·바이너리를 패치하지 않았다.

| 항목 | 이전 | 현재 | 파일 |
|---|---|---|---|
| 한 팔 조회 |7개 순차 실행, 약57ms|서로 다른7개 동시 실행, 평균약9.4ms|`hardware_observation.py:PositionReader`|
| getter |host 후보 자동 재시도|공식 explicit-host API,0xFD, timeout100ms|같은 파일|
| 겹친 batch/cleanup |순차 호출|reader lock, 모든 future 완료 후 반환/해제|같은 파일|
| 조회 목표 |10Hz|100Hz|`tools/read_hardware_state.py`|
| 새 결과 발행 확인 |20ms timer|2ms timer; 두 팔 새 결과가 있을 때만 발행|같은 파일|
| 허용 표본 나이 |250ms|100ms, 실제 acquisition timestamp 보존|같은 파일|
| publisher queue |10|1: 새 구독자에게 과거100ms 분량을 밀어내지 않음|같은 파일|

getter에서 한 모터라도 실패하면 해당 팔의 batch를 발행하지 않는다. 다른 motor future도 모두 끝나야 다음 batch를 시작하거나 handle을 해제한다. explicit-host API는 알려진0xFD만 사용해 호스트 후보 검색으로 timeout이 늘어나는 것도 피한다.

## 실제 측정

1. 초기 probe: 팔별200회, 평균9.43ms, p99약9.7ms, 오류0. `evidence/parallel-position-probe.json`.
2. 10초 CAN 수동 캡처: 양쪽 모두 위치 조회 comm_type17/register0x7019 요청·응답만 관측. 각 포트 약6,944쌍, 평균 왕복0.87/0.91ms, p99약1.29/1.33ms. 캡처 프로그램의 송신0. `evidence/fast-feedback-can.json`.
3. 첫30초 시험: 약99.4Hz, 오류0이었으나 새 구독자의 초기 큐에서108.6ms짜리 표본을 받아 freshness 검사에 실패했다. 실패 결과는 `evidence/feedback-timing-before-queue-fix.json`에 보관했다.
4. publisher queue1 수정 후30초 재검사:2,968개 표본,99.16Hz. 조회 시작부터 ROS 수신까지 평균15.64ms/p9919.11ms/최대20.02ms. 가장 긴 수신 간격12.49ms. 조회 실패0, 잘못된 관절값0. `evidence/feedback-timing.json`, `passed=true`.
5. MoveIt 내부 상태는 실제 JointState와 일치. 새 구독 직후 짧은 검사에서 출력된109.6Hz는 초기 전달을 포함한 짧은 구간값이므로 지속 주파수로 사용하지 않는다. 지속 주파수는 위30초 결과를 기준으로 한다.
6. 양쪽 CAN error/drop/bus-off0. `evidence/can-after-fast-feedback.txt`.
7. 회귀 검사77개 통과. 병렬 실행/순서 보존/한 요청 실패 시 전체 batch 완료 후 종료 검사 포함.

재현:

```bash
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=75 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
python3 tools/check_feedback_timing.py
```

`check_feedback_timing.py`는 ROS 구독만 한다. 첫 구독 표본을 제외하거나 깊은 수신 큐를 숨기지 않고 전부 측정한다. 위 결과는 이 PC에서의 위치 피드백 검사이며, 실시간 마감 보장이나 부하/통신 장애 전체에 대한 증명은 아니다. 현재 모터 위치 외 velocity/torque/status는 발행하지 않는다.

## 축 매핑 확인 범위

공식 ROS 모델과 현재 raw motor radians를 Pinocchio FK에 넣어 각 관절의 world 회전축을 계산했다. `evidence/physical-axis-model.json`.

- 모터1~6 → ROS joint1~6, scale+1, 단위rad. 좌우 같은 규칙이며 베이스 설치 yaw는 URDF에서 적용한다.
- 양쪽 joint1의 world 양의 회전축은(0,0,-1). 따라서 모델 기준으로는 위에서 내려다볼 때 시계 방향 회전이 양의 joint1 변화다.
- 왼쪽joint3 실측은 약-0.000895rad(약-0.051°)로 공식 하한0보다 약간 작다. 관찰값을0으로 clamp하거나 영점을 다시 저장하지 않았다. 실물 명령 연결 전에 이 원점 근처 값과 측정 변동을 다뤄야 한다.
- 지금까지 확인한 것은 **공식 모델/코드상의 매핑**이다. 실물 접힌 자세/집게 방향 비교와 각 실제 축의 움직임을 확인한 것은 아니다. 사용자에게 실물과 화면의 자세 일치 여부를 질문한 상태다.

실제 축 방향은 모터를 활성화해 자동으로 추정하지 않는다. 먼저 실물과 RViz 자세가 맞는지 확인하고, 지지와 수동 이동 가능 상태를 확인한 다음 한 축씩 변화와 표시를 비교해야 한다. 정지한 encoder 숫자만 보고 물리 방향이 맞다고 결론 내리지 않는다.
