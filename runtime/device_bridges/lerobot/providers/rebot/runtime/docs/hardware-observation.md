# 실물 위치 → MoveIt/RViz: 읽기 전용 연결

**좌우 이름 v2:** 실행 중인 구형 제어기는 아직 이전 이름일 수 있다. `status`의 `side_schema=operator_left_right_v2`를 확인한다. 전환 전 한 팔 토크/리셋 명령은 거부된다. [교환·적용 절차](side-renaming.md).

2026-10-11. 사용자 승인 범위는 모터를 움직이지 않고 실제 위치를 읽어 표시하는 첫 단계다. Quest에서 실물로 명령을 보내는 단계는 아직 아니다.

## 현재 연결

```text
왼팔 CAN / 오른팔 CAN
 → MotorBridge 0.5.6 mechPos(0x7019) 조회
 → 공식 ROS 좌표·집게 표시 변환
 → /joint_states
 → robot_state_publisher → TF → RViz
 → MoveIt current_state_monitor
```

ROS_DOMAIN_ID는75이며 기존 Quest/mock73과 분리한다. 기존 mock 컨테이너와 Quest adapter는 중지했다. 관찰 graph에는 controller_manager, GenericSystem, VR supervisor, IK target bridge가 없다. MoveIt의 `allow_trajectory_execution=false`이며 실물 명령을 받는 서비스·action·subscriber도 구현하지 않았다.

어댑터는 `can1/1` 이름을 고정 가정하지 않고 USB serial로 찾는다. 현재 매핑:

| 팔 | USB serial | 현재 인터페이스 |
|---|---|---|
| 왼팔 |0044003E4646570E20323433|can1|
| 오른팔 |002A00174346570220333833|can0|

등록된 serial이 없거나 중복이면 시작하지 않는다. 펌웨어/udev/CAN 설정/모터 영점을 변경하지 않았다.

## 공식 코드와 좌표 변환

- 모터1~3 `rs-06`,4~7 `rs-00`, host ID0xFD: [Seeed SDK 설정](https://github.com/Seeed-Projects/reBotArm_control_py/blob/6415d43130d1e143c70dc106096a857ac5556f81/config/rebotarm_rs.yaml).
- 팔6관절: raw motor radians를 그대로 ROS joint1~6에 배치한다. LeRobot의 public degrees 및 -1 방향 변환을 여기에 다시 적용하지 않는다. [공식 ROS HardwareManager](https://github.com/Seeed-Projects/reBotArmController_ROS2/blob/7506dc0fc5c2a7787dcb974d89d13f9f49d16d61/src/rebotarmcontroller/rebotarmcontroller/hardware_manager.py).
- 집게 motor7: 공식 open5rad/close0rad로 정규화하고0..1로 제한한 뒤, 시각화 joint1에0.05m, joint2에0.0715m를 곱한다. 두 손가락의 표시 범위가 다르다는 공식 모델을 유지한다. [공식 publisher](https://github.com/Seeed-Projects/reBotArmController_ROS2/blob/7506dc0fc5c2a7787dcb974d89d13f9f49d16d61/src/rebotarmcontroller/rebotarmcontroller/ros_publishers.py).
- 팔 실제 값은 URDF 경계 바깥이더라도 표시를 위해 clamp하지 않는다. 예를 들어 왼쪽joint3의 약-0.0008rad는 원점 근처 측정값 그대로 보존한다. 자동 영점 보정은 하지 않는다.
- velocity/effort는 이번 위치 조회로 측정하지 않으므로 빈 배열이다. 0으로 측정했다고 꾸미지 않는다.

이 변환은 공식 ROS 코드와 일치함을 확인한 것이다. 실제 로봇의 조립·영점·축 방향이 물리적으로 맞는지는 육안/축별 검증이 별도로 필요하다. 상태 표시 성공이 명령 출력의 안전성과 동역학 검증을 뜻하지 않는다.

## 변경 파일과 전후 차이

| 경로 | 역할 |
|---|---|
|`rebot_vr_mock/hardware_observation.py`|serial 검색, MotorBridge 위치 조회, 공식 ROS 변환. enable/disable/mode/set-zero/목표 전송을 호출하지 않는다.|
|`tools/read_hardware_state.py`|양팔 각각의 polling worker, 새 완전한 측정만 JointState 발행, 오류·raw값 상태 토픽.|
|`launch/observe.launch.py`|실측 JointState를 받는 RViz/MoveIt/TF만 실행. 모델에서 ros2_control 요소도 제거.|
|`config/observe.rviz`|기존 테이블 화면에 REAL / READ ONLY 표시. 화면 해상도 변경 없음.|
|`tools/check_hardware_observation.py`|실측 지속 수신, MoveIt 내부 상태 일치, 실행 비활성 확인. 읽기만 수행.|
|`tests/test_hardware_observation.py`|rad/sign, 두 finger 범위, serial 교체, 유효하지 않은 값, 누락·오래된·중복 표본 발행 금지 검사.|

이전에는 GenericSystem 모의값을 보였다. 관찰 launch는 모의 관절 발행기를 띄우지 않으며 실측값만 표시한다. `mock.launch.py`는 그대로 mock 전용으로 유지한다.

## 조회 주기와 신선도

현재 설치된 MotorBridge0.5.6의 동기 parameter getter에는 응답 캐시를 검사하는 [8ms sleep](https://github.com/motorbridge/motorbridge/blob/c652ce420e7da1008fa1864cc7f47d7d7c57fdb6/motor_vendors/robstride/src/motor.rs#L728)이 있다.7개를 순서대로 읽어 한 팔 약57ms가 측정됐다. 모터 자체의 응답 시간이57ms이거나 CAN 제어 최대 주파수가17Hz라는 뜻은 아니다.

최초 관찰은 팔별10Hz였다. 다음 단계 승인 후 공식 getter를 서로 다른 모터에 동시에 호출하도록 수정했고, 현재 목표100Hz/실측약99Hz다. 자세한 비교와 검증은 [빠른 위치 피드백](fast-feedback.md)에 있다. SDK 내부·모터 설정은 변경하지 않았다. RS의 `request_feedback()`는 이 버전에서 no-op이고 현재 수동 수신에서는 자동 status frame이 없었다. 오래된 `get_state()` 캐시를 새 표본처럼 재발행하는 방식으로 속도 수치를 높이지 않았다.

두 팔 모두 새 표본이 준비돼야 발행한다. timestamp는 두 팔 중 가장 먼저 조회를 시작한 시각이다. 현재100ms보다 오래된 표본이나 실패한 팔은 발행하지 않는다(최초10Hz 버전은250ms). 이 기준은 관찰용 신선도 기준이며 실물 제어 watchdog이 아니다. RViz는 수신 중단 시 마지막 자세를 남겨 보일 수 있으므로 `/hardware_observation/status`의 `errors`와 `age_ms`를 같이 확인해야 한다.

종료 시 MotorBridge `Controller.__exit__`/`shutdown`의 disable 동작을 피하고, CAN transport를 먼저 닫은 뒤 handle을 정리한다. 이번 프로그램은 원래 모터 활성화 상태를 변경하지 않는다.

## 실행 환경 및 재현

- 호스트 ROS Jazzy + 독립 venv `work/rs-observer/venv` (`--system-site-packages`, motorbridge==0.5.6). 기존 lerobot Conda는 변경하지 않았다.
- 호스트 reader PID/log는 `work/rs-observer/observer.pid`, `observer-fast.log`(최초 버전은 `observer.log`).
- RViz/MoveIt 컨테이너: `rebot-rs-observe`, 기존 Jazzy GPU 이미지, host network/IPC, domain75, non-root, cap-drop ALL, 저장소 read-only mount.

호스트 reader의 재실행 구문(기존 reader를 먼저 종료하고 실행):

```bash
cd /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=75 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export PYTHONPATH="$PWD/src/rebot_vr_mock:$PYTHONPATH"
/home/jin/Documents/Codex/2026-10-08/w/work/rs-observer/venv/bin/python tools/read_hardware_state.py
```

RViz 컨테이너는 `docker start rebot-rs-observe`, 종료는 `docker stop rebot-rs-observe`. reader는 별도 프로세스이므로 reader 터미널의Ctrl-C로 종료한다. 이 PC에서 백그라운드 실행 중인 reader는 위 pid 파일에 기록돼 있다. 다른 PC에서는 ROS/MoveIt 환경에서 `ros2 launch rebot_vr_mock observe.launch.py`로 같은 표시 graph를 실행할 수 있다.

검증:

```bash
docker exec rebot-rs-observe bash -c 'source /workspace/install/setup.bash && python3 /workspace/tools/check_hardware_observation.py --output /tmp/hardware-observation.json'
```

## 최초 연결 결과 (285f42e)

- 양팔 모터 총14개, 각3회 최초 위치 조회 성공.
- 회귀 검사75개 통과.
- 연속60표본, 약10Hz 발행. MoveIt 내부16관절 값이 실제 JointState와 정확히 일치하는 표본 확인.
- RViz Global Status: Ok, GPU 렌더링 약62fps. 화면fps와 실측 조회10Hz는 다르다.
- 양쪽 CAN error/drop/bus-off 카운터0.
- 각CAN2초 수신 감사: comm_type17, register0x7019 요청/응답만 확인. 감사 구간에 enable/제어/영점 명령 없음. 프레임 수의1개 차이는 수신 구간의 시작·끝 경계이며 드롭으로 단정하지 않는다.
- 증거: `evidence/hardware-observation.json`, `hardware-readonly-can.json`, `hardware-observation-rviz.png`.

빠른 위치 피드백 검증은 후속 작업으로 완료했다. 다음 실물 구동 단계에는 실제 축 방향 확인, 위치 이외의 상태/오류 피드백과 명령·중단 처리, RS 집게 제어를 연결해야 한다. 이번 관찰 경로에는 자동 활성화나 움직임 테스트를 포함하지 않았다.
