# 첫 실물 팔 VR 연결 — 2026-10-11

> 이 문서는 한 팔 단계의 기록이다. 현재 양팔·집게 동작/실행 명령은 [hardware-vr-dual.md](hardware-vr-dual.md)를 따른다.

양팔 베이스30° 왕복과 모델 설치 위치 교환 후 사용자가 실물/모델 대응을 확인했다. 다음 단계로 can0의6축 현재 자세 유지5초 시험을 실행했다. 관절별 최대 목표 오차는0.056/0.020/0.085/0.011/0.022/0.092°였고, 종료 시 각 모터의 stopped 상태를 확인했다. 근거: `evidence/left-arm-current-hold.json`.

## 이전과 현재

이전 `observe.launch.py`는 실제 위치를 표시할 뿐이고, 기존 `mock.launch.py`의 VR 제어는 GenericSystem 전용이었다. `hardware_vr.launch.py`는 실제 측정 모델, MoveIt 표시 및 물리 모드의 Pinocchio IK를 실행한다. 모터 IO는 별도 호스트 `tools/hardware_vr.py`가 맡는다. 기존 mock guard를 우회해서 CAN으로 연결하지 않는다.

- `hardware_hold.py`: 공식 Seeed RS MIT6축 gains를 사용한다. 모드 변경, 영점 설정, flash 저장 없이 현재 측정 위치로 시작한다. 활성화가 지연되거나 위치가 변하면 전체 gain 적용 전에 중단한다. 각 송신 이후의 kernel timestamp와 running/stopped mode를 확인한다. 일부 모터만 활성화된 경우에도 해당 모터 모두 disable을 시도한다.
- `rs_status.py`: SocketCAN 수신 전용. 명령 전의 큐에 남은 응답은 성공 근거로 쓰지 않는다.
- `hardware_vr_gate.py`: fresh feedback100ms, human input200ms, IK100ms를 각각 검사한다. 원본 입력이 끊긴 것을 반복 IK가 숨기지 못한다. 데이터 복구만으로 재구동하지 않는다.
- `hardware_vr.py`: 기본은 shadow(모터 출력 없음). `--drive`에서도 시작은 모터OFF다. 신선한 입력과 그립 해제 상태에서 X를 누르면 can0의6축을 현재 자세로 유지한다. 왼쪽 grip은 기존 상대 pose1:1 clutch, Y는 유지/조작 해제다. control read가 끝난 직후 입력 lease를 다시 검사한다. 만료 시 최신 측정 위치에 유지한다. right/can1과 양쪽 집게는 읽기만 한다.
- `pose_bridge.cpp`: 명시적인 `measured_hardware_model`에서만 실제 모델을 허용한다. 양팔6축+손가락 전체의 유효성/시각을 함께 검사한다. 실제 encoder 경계 오차0.1° 이내는 측정 상태 그대로 보존하고, 수치 IK seed만 공식 범위로 제한한다. 출력 한계는 원본 측정값을 기준으로 계산한다. 물리 mode는 해당 팔의 후보와5개 구간으로 나눈 경로를 공식 URDF/SRDF 충돌 모델로 검사한다. 수치상 알려진 오른팔 홈 self-contact를 전역 면제하지 않았다.

호스트는 충돌 검사 이후 임의로 관절별 중간값을 만들지 않는다. 검사된6축 목표를 그대로 보내거나, 공식 arm velocity1rad/s 기준을 넘으면 이전 목표를 유지한다. physical IK의 한 단계 시간은10ms이며 mock의 기존20ms 실행 시간은 유지한다. 목표100Hz는 실제 제어 주기를 보장한다는 의미가 아니다. launch 준비 확인 시 모터OFF 상태 read loop 최대 작업시간15.1ms를 관측했다.

## 조작

1. Quest의 XRoboToolkit 앱을 PC에 연결한다.
2. 두 그립을 놓고 왼쪽 X를 누른다. can0 팔이 현재 자세를 유지한다.
3. 왼쪽 그립을 잡고 손을 작게 움직인다. 놓으면 현재 위치 유지. Y는 조작 해제/유지이며 전원 차단 버튼이 아니다.
4. 오류 시 자동 재활성화하지 않는다. 피드백 오류는6축 disable을 시도하며, 전원 차단 수단은 별도다.

첫 단계는 can0 한 팔6축이다. 다른5개 관절의 개별 물리 축 방향, 실제 Quest 자유 동작, 장시간 지연/추종, 양팔 동시 출력, 집게 힘 제어는 아직 실측 완료로 표시하지 않는다. 충돌 검사는 고정 URDF의 테이블/로봇이며 카메라 장애물이나 연속시간 안전 보증이 아니다. 프로세스 강제 종료/호스트 고장에 대한 firmware watchdog은 이번 작업에서 설정하지 않았다.

## 검증과 실행 위치

ROS 환경 전체 테스트99개 통과. `tools/check_hardware_ik.py`는 별도ROS76에서 경계 seed, 실제 측정 기준 step 한계, 알려진 충돌 거부, 손가락 데이터 누락 시 정지 및 복구를 검사했고 통과했다. `evidence/hardware-ik-validation.json`, `hardware-full-tests.log`에 기록했다. 코드 검토의 startup freshness, status mode, command 이후시각, 입력 lease 재검사, 검사되지 않은 중간 명령 문제를 수정했다. 이후 사용자가 필요한 검사만 요청해서 추가 범위 검사는 하지 않았다.

실행 graph는 Docker `rebot-rs-vr`, ROS_DOMAIN_ID75. 호스트 전용 venv는 `work/rs-observer/venv`, SDK는 `work/xrobotoolkit-runtime/service/opt/apps/roboticsservice/SDK/arm64/libPXREARobotSDK.so`. `tools/hardware_vr.py --sdk <SDK 경로> --drive`로 실행한다. 소스 경로를 PYTHONPATH에 넣고 `/opt/ros/jazzy/setup.bash`를 source해야 한다. `read_hardware_state.py`와 동시에 실행하지 않는다. 현재 제어 프로세스 PID와 로그는 `work/rs-observer/hardware-vr.pid`, `hardware-vr-drive.log`에 있다. LeRobot Conda 환경은 변경하지 않았다.
