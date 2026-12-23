> 이 문서는 이전 domain 75 경로를 포함한 개발 이력입니다. 최신 명령과 현재 정지 상태는 [수동 토크 문서](torque-commands.md), 실제 복원 경로는 [현재 통합](current-integration.md)을 따릅니다. 아래 “현재 실행”은 당시 상태입니다.

역사적 실측 기록: 아래 left/right는 시험 당시 이름이다. 현재 이름은 [좌우 교환](side-renaming.md)을 따른다.

> 2026-10-11 사고 후 일괄 토크 해제 처리를 제거했다. 아래의 과거 종료 동작은 [토크 해제 감사](torque-release-audit.md)가 대체한다. 수정 코드는 실물 재검증 전이며 재가동하지 않았다.

## 현재 실행 상태 — 사용자가 요청한 실물 연결 전 VR 경로 복원

2026-10-11: `387c6e2`의 기존 SDK → WebSocket → VR supervisor → Pinocchio IK → mock JTC 경로를 복원했다. 핵심 입력/좌표/클러치/IK/launch 8개 파일이 해당 커밋과 바이트 단위로 일치함을 확인했다. `tools/xrobotoolkit_bridge.py`에서 전송하는 input packet의 side만 left↔right로 교환한다(3줄). X/Y 활성화 버튼은 기존 그대로다. 사용자가 이미 확인한 테이블 좌우 설치 위치는 유지한다.

현재 실행: `rebot-vr-mock` + `bridge-restored-swapped.log`의 SDK bridge. 기존 실물 `hardware_vr.py`와 `rebot-rs-vr` 컨테이너는 중지했다. 실물 출력이 연결된 상태로 오인하지 말 것. 아래 직접 출력 경로는 중지한 진단 이력이다. 관련 입력/좌표/제어 테스트 34개 통과, WebSocket 인증 및 HOLD reset 성공, 양팔 mock 피드백 수신 확인.

---

## 현재 경로: VR → Pinocchio IK → RS MIT (2026-10-11)

실물 연결 후 추가했던 `CollisionClient`의 proposed/checked pair 승인 단계를 런타임에서 제거했다. `tools/hardware_vr.py`는 `/left/ik_targets`, `/right/ik_targets`의 유효한 관절 목표를 그대로 각 HoldSession의 MIT 출력으로 보낸다. 이전 코드의 두 번째 속도 판정, 승인 세대 갱신, 측정값 envelope 재판정은 더 이상 모터 명령을 취소하지 않는다. `hardware_vr.launch.py`의 `hardware_collision_guard` 실행도 제거했다. 기존 파일은 과거 진단 재현용으로 남겨둔다.

실시간 기록에서 can1의 목표 변경 94회 중 39회가 현재 측정값으로 되돌아갔다. 기록된 조합 경로 검사 2,909회는 모두 승인됐지만, 이후 envelope 판정에서 hold가 발생했다. IK 출력 자체도 458회 중 165회가 비어 있었으므로 이 변경만으로 모든 IK 거절 원인이 해결됐다고 단정하지 않는다.

기존 mock VR과 같은 `command_duration_s=0.02`를 사용한다(이전 실물 전용 값 0.01). IK 내 관절 한계·작은 경로 충돌 검사, 원본 timestamp 만료, 그립 해제 시 hold, 모터 오류/추종 오차 검사는 유지한다. 다만 제거한 별도 검사기가 제공하던 **양팔·그리퍼 동시 진행 조합 검사**는 현재 경로에 없다. IK는 각 팔의 경로를 다른 팔의 최신 측정 상태에 대해 검사하며, 두 팔의 미래 동시 동작 전체를 보장하지 않는다.

컨트롤러 매핑은 왼손→can1(`right`), 오른손→can0(`left`)이다. 원점·모터 부호·MIT 게인은 변경하지 않았다. X 활성화/Y hold 및 재시작 후 X로 활성화하는 방식도 동일하다.

검증: 직접 출력·만료·좌우 매핑·hold·그리퍼 검사 20개 통과. ROS76에서 가상 입력/가상 모터로 실행한 실제 IK 재생은 양팔 각각 유효 결과 156회, 시작 구간 빈 결과 1회이며 오류 없이 관절 이동을 생성했다(`evidence/physical-direct-replay.json`). 이 재생은 실제 모터의 마찰·하중 추종 검증을 대신하지 않는다. 실물 재시작 직후에는 모터 OFF와 VR 입력 대기 상태를 확인했다.

추가 실물 모니터링에서 can1의 베이스·어깨·손목 관절 이동은 관측됐으나, 목표 위치와 관절값 기반 FK 위치 차이는 평균 약 11.5cm, 최대 약 20.3cm였다(유효 IK 417개 표본). 정상 추종으로 판정하지 않는다. 기존 `xr_input.py`, `mapping.py`, `control.py`, `ros_node.py`는 HEAD 대비 변경 없음. 새 측정 FK는 MoveIt `/compute_fk`와 양팔 모두 위치 약 1e-16m, 회전 약 1e-15rad 내에서 일치했다. 입력 방향/좌우 문제와 실제 추종 부족을 구분해야 하며, 원인은 아직 확정하지 않았다.

관찰 말미에 CAN `0x7019` 위치 응답 100ms timeout으로 fault가 기록되고 모터 출력이 비활성화됐다. Quest SDK도 disconnected 상태였다. 이 장애를 앞선 추종 문제의 원인으로 단정하지 않는다. 실물 자동 재활성화는 수행하지 않았다. 원본 기록은 `work/rs-observer/monitor-2026-10-11/`에 보존했다.

아래는 이전 구현과 진단 이력이다. 별도 pair 승인 경로에 관한 설명은 현재 런타임에 적용되지 않는다.

---

# 실물 양팔 + RS 집게 VR — 2026-10-11

## 실행과 종료

이 PC에는 `~/.local/bin/rebot-vr`가 `tools/physical.py`로 연결되어 있다. Conda 활성화나 작업 디렉터리 변경은 필요 없다.

```sh
rebot-vr start
rebot-vr stop
rebot-vr restart
rebot-vr status
rebot-vr logs
```

`start`는 Quest PC 서비스, Docker `rebot-rs-vr`(RViz/MoveIt/Pinocchio/충돌 검사), 호스트 모터 어댑터를 함께 시작한다. 모터는 OFF로 시작한다. 이미 실행 중이면 중복 실행하지 않는다. `stop`과 실행 중인 제어기의 `restart`는 HOLD를 요청하고 제어 프로세스를 유지한다. 코드 재로딩이나 토크 해제를 수행하지 않는다. 자동 홈 이동은 하지 않는다. 정상 종료가 지연되면 강제 kill하지 않고 오류를 출력한다.

명령을 찾지 못하는 기존 터미널에서는 `~/.local/bin/rebot-vr start`처럼 전체 명령 경로를 쓴다. CAN 인터페이스는 이미 1Mbps UP이어야 한다. 재부팅 후 CAN이나 장비가 준비되지 않았다면 `logs`의 원인을 해결하고 다시 시작한다. SDK/venv 경로는 이 작업공간의 `work` 디렉터리에서 찾는다. 이 런처는 소스 빌드나 CAN 관리자 설정을 자동으로 변경하지 않는다.

## 조작

- Quest XRoboToolkit 앱을 연결하고 양쪽 그립을 놓은 상태에서 왼쪽 **X**: 양팔6축과 양쪽 집게가 현재 측정 위치로 활성화.
- 각 손 **grip**을 누르고 움직이면 해당 팔에 상대 자세 명령. 놓으면 현재 위치 유지.
- grip을 잡은 동안 각 손 **trigger**: 누르면 닫고, 놓으면 연다. grip 자체를 놓으면 집게도 그 위치 유지.
- **Y**: 양팔 조작 해제/위치 유지. 모터 전원 차단 버튼은 아니다.
- 재시작/Quest 끊김 후에는 자동으로 조작을 재개하지 않는다. 두 그립 해제 후 X로 다시 활성화한다. 모터 피드백 오류는 새 이동을 차단하고 정상 피드백이 있는 모터의 HOLD 루프를 유지한다. 전체 disable을 보내지 않는다.

## 오른팔 홈 충돌 원인과 수정

`evidence/home-collision-comparison.json`은 실제 측정값을 좌우 모델에 교차 적용한 읽기 전용 검사다. 정확한0은 양팔 모두 유효했다. 왼팔 측정값을 양쪽에 넣으면 둘 다 유효하고, 오른팔 측정값을 양쪽에 넣으면 둘 다 `link2/link5` 접촉이었다. 따라서 좌우 ACM/설치각 차별이 원인이 아니었다. 실제 오른팔의 비영점 관절값을 그대로 모델에 반영한 결과다. 이 검사는 실제 접촉인지 메시 오차인지를 확정하지 않는다.

이전 물리 bridge는 현재 상태가 충돌이면 첫 경로 지점에서 모든 움직임을 거부했다. 접촉에서 빠져나오는 방향도 차단하는 문제가 있었다. `src/rebot_pinocchio_kinematics/src/home_contact_policy.hpp`는 **현재 이미 존재하는 동일 팔 link2/link5 접촉에 한해서** 전체 contact의 최대 침투 깊이가 현재보다 커지지 않는 후보 경로를 허용한다. 새로운 접촉 쌍, 접촉 심화, 다른 링크/상판/팔 사이 접촉은 거부한다. 양팔에 동일하게 적용한다. 공식 ACM, 메시, motor zero, ROS 좌표/측정값은 바꾸지 않았다. 이 정책은 이 프로젝트에 추가한 제한적 접촉 탈출 정책이며 Seeed 공식 기본값이라고 부르지 않는다.

측정값을0.1도 한계로 거부하던 별도 제한도 제거했다. 관절 목표 한계와 센서값의 유효성은 다르다. 실제 값을 보존하여 표시하고 현재 위치 유지하며, 새로운 IK 목표는 여전히 공식 한계를 만족해야 한다. 수치 IK seed만 범위에 맞추고, 원래 측정 위치로부터의 이동량 한계도 검사한다. 영점 보정값을 몰래 더하거나 소프트웨어에서 현재 자세를0으로 만드는 처리는 없다.

## 양팔 및 집게 연결 변경

`tools/hardware_vr.py`가 좌우 gate/clutch/입력/모터 session을 각각 관리한다. USB 어댑터 시리얼로 좌우 CAN을 찾고, 두 버스는 독립 worker로 처리한다. X 활성화 중 한쪽 실패 시 두 팔의 이미 활성화한 모터 모두 정리한다. 기존 6축 공식 MIT gains는 유지한다.

`hardware_gripper.py`는 설치된 LeRobot `motor_family.py`의 RS 프로필과 `rebot_b601_follower.py`의 impedance 계산을 옮겼다. kp12, kd0.05, 목표 속도 LPF0.3/최대3rad/s, 움직임 판정0.25rad/s, feedforward torque 제한 움직임3.5Nm/정지1Nm, 모터 내부 MIT damping1.5다. torque 제한은 추가 damping torque까지 포함한 실측 힘 보장이 아니다. 위치 응답 후 속도 register0x701B를 새로 읽고, 송신 뒤 kernel timestamp와 motor7 running/stopped 응답을 확인한다. 트리거 범위는 LeRobot RS의0~270도(4.712rad)다. 공식 ROS 시각화의0~5rad→손가락 이동거리 매핑은 그대로 사용한다.

각 팔을 상대 팔의 현재 위치에 대해서만 검사하면 동시 이동을 놓칠 수 있어, `hardware_collision_guard.cpp`에서 송신 예정 양팔+손가락 목표를 한 묶음으로 검사한다. 팔2개/집게2개의 진행률을 독립적으로0/50/100%로 샘플링한다. 검사 거부나 응답 시간 초과는 측정 자세 유지로 처리한다. IK와 인간 입력 유효 시간을 검사 전뿐 아니라 송신 직전에도 확인한다. 집게도 결합 검사 결과를 통과해야 새 목표로 움직인다.

## 확인 범위

- focused Python 검사20개 통과: 좌우 라우팅, 집게 torque/해제 유지, 전체 목표 검사, 검사 중 IK 만료 시 측정 자세 유지, motor7 응답 및 부분 활성화 정리.
- `check_pair_collision.py`: 별도 ROS76, 모터 접근 없음. 홈 유지/접촉 탈출 방향/심화 방향/새 접촉 차단/양 집게 열림 경로 검증. `evidence/dual-collision-validation.json`.
- `check_hardware_ik.py`: 양팔 홈 IK, 측정값 기준 이동 한계, 손가락 피드백 누락 시 거부 및 복구. `evidence/hardware-ik-validation.json`.

모델 검사는 고정 상판/로봇만 포함하며 카메라로 관측한 장애물은 포함하지 않는다. 샘플링 검사는 연속시간 충돌 안전 보장이 아니다. 실제 Quest 양팔/집게 동작의 사용자 확인과 장시간 실측은 별도다. 프로세스 강제 종료·호스트 장애용 펌웨어 watchdog은 이번 작업에서 설정하지 않았다.

재시작 시 최초 `guards` 속성명이 rclpy Node 예약 속성과 충돌하여 관절 송신이 종료되는 회귀가 있었다. `input_guards`로 변경하고 실제 ROS 노드 생성(장비만 stub) 검사를 추가했다. 양팔 `/joint_states`와 `world→left_tcp/right_tcp`의100ms 이내 TF를 확인하여 표시 경로를 복구했다. 현재 실행은 모터OFF 준비 상태이며 Quest 재연결 및 사용자 활성화가 필요하다.


## 실제 연결 후 정지 문제 수정

사용자 시험에서 모터 활성화와 Quest 입력이 정상이어도 결합 검사에 막혔다. 유지 목표의 left joint3=-0.003366rad와 실제 센서=-0.003409rad처럼 미세한 차이가 있을 때, 이미 유지 중인 범위 밖 측정 자세를 새로운 범위 밖 이동으로 오인했다. 정지 팔은 결합 검사에 실제 측정 geometry를 제공하고, 모터의 기존 고정 유지 목표는 그대로 유지하도록 분리했다. release/거부 때만 측정 위치로 한 번 전환하며 매 tick 센서값을 따라 유지 목표를 갱신하지 않는다.

또한70ms의 동기 충돌 응답 대기가100ms 피드백 마감 시간을 소진하여 `Stale hold loop/feedback`를 유발했다. `collision_client.py`를 비동기 요청/응답으로 변경했다. 모터 피드백 루프는 검사를 기다리지 않으며, 신선한 승인이 없으면 기존 자세를 유지한다. 승인은100ms 이내이고 원본 IK 및 grip lease가 유효해야 한다. 검사 출발값도 보존하여 현재 측정값이 검사된 시작-목표 범위에서 벗어나면 거부한다. 범위 비교에는 RS MIT 위치 필드의1양자(8π/65535rad)만 허용한다. 다른 목표 묶음을 실제 송신하면 미완료 승인들을 세대별로 무효화한다.

focused 검사23개가 통과했다. 실제 측정 자세 그대로의 결합 검사가 통과하는 것도 읽기 전용 요청으로 확인했다. 추가 실행 명령 `rebot-vr restart-control`은 실행 중인 모터 제어기를 종료하지 않고 HOLD를 요청한다. 사고 후 일괄 종료 방식은 제거했다.

비동기 검사 중 다음 승인을 기다리는 짧은 공백에는 이미 적용한 승인을 원래100ms 유효 시간 안에서만 유지한다. 새 목표 송신 시 과거 미완료 요청은 무효화하되, 정상적인 한 목표의 추종을 매 tick 중단하지 않는다. 관련 회귀 검사를 추가했다.

### VR 단일 입력과 clutch 기준 TCP

실행 프로세스와 ROS endpoint를 조회하여 `/left/target_pose`, `/right/target_pose`, `/hardware/accepted_targets` publisher가 모두 `physical_vr_adapter` 한 개임을 확인했다. LeRobot 텔레옵, joy, mock supervisor/controller manager는 실행되지 않았다. VR가 유일한 제어 입력이며 모터 관절값은 feedback이다.

TF 관측에서 TCP 전송 시각이 최대259ms 지연되는 구간이 있었다. clutch 기준을 TF 왕복 수신에 의존하지 않도록 `measured_kinematics.py`를 추가했다. pinned 공식 URDF의 joint origin/axis와 신선한6축 모터값으로 base→gripper_end FK를 계산하고, 기존 MOUNTS의 역변환으로 컨트롤러를 base 좌표에 표현한다. IK는 기존 Pinocchio다. 모터 피드백100ms 검사와 VR200ms 검사는 유지한다. 표시용 TF는 robot_state_publisher가 계속 제공한다. 입력 오류는 `last_input_error`에도 남겨 다음 정상 프레임의 수신 문구가 원인을 숨기지 않도록 했다.


### 설치 위치 교환 후 VR 라우팅 수정과 IK 경계 회귀

모델의 MOUNTS를 교환한 후 컨트롤러 라우팅을 그대로 둔 누락을 수정했다. `CONTROLLER_TO_ARM`은 왼 컨트롤러→logical right/can1(serial0044003E4646570E20323433), 오른 컨트롤러→logical left/can0(serial002A00174346570220333833)이다. pose, grip, trigger 모두 함께 해당 팔로 전달하고 해당 팔 base 좌표로 변환한다. 양팔의 모터 시리얼 식별, 관절 방향, 영점은 바꾸지 않는다. X/Y는 기존 왼 컨트롤러 전체 활성화/해제 버튼이다. 라우팅 회귀 검사로 pose와 trigger가 같은 팔에 들어가는 것을 확인했다.

`tools/replay_physical_pipeline.py`는 별도ROS76에서 실제 host 제어기 코드, Pinocchio, 결합 충돌 검사를 실행하되 SDK와 MotorBridge는 로드하지 않고 합성 VR/모터 sink로 대체한다. 같은 입력에서 수정 전 logical left는 유효 IK17/빈 IK125, 주요 관절 변화 약0.003rad에 그쳤으나 right는 약0.128rad 움직였다. 원인은 음수 실측 joint3를 solver seed0으로 clipping하면서 consistency limit 중심도0으로 옮긴 뒤, 최종 단계는 원래 음수 실측값에서0.01rad를 검사하여 경계 방향 목표를 거부한 것이었다.

`pose_bridge.cpp`에서 solver consistency budget만 seed 이동량만큼 줄이고 최종 실제 이동 budget은 그대로 유지했다. 새 목표 한계/속도 제한을 완화하지 않았다. 수정 후 양팔 모두 유효 IK141개, 각각 주요 관절 약0.128rad 변화가 재현됐다. `evidence/physical-pipeline-replay.json`은 수정 후 결과다. 이는 실물 움직임 확인이 아니라 전체 software pipeline 재현이다. 이 단계에서 live IK 노드와 host adapter만 다시 로드했으며 RViz와 Quest PC 서비스는 유지했다.
