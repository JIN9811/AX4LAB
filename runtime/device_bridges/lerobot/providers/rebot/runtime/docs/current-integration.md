# 최종 소스 구성과 재현 범위 — 2026-10-11

> 2026-10-12 최신 실행 구성: [Placo VR 최종 관절 출력과 실물 연결](placo-physical-output.md). 아래 정지/Pinocchio 경로 설명은 이전 상태다.

> 2026-10-11 회전 IK 후속 수정: [위치 우선 근사 IK](rotation-ik.md). 아래의 이전 DLS/기준 파일 일치 기록에서 teleop `plugin.cpp`는 이번 수정으로 달라졌다. 원점·관절 범위·입력 좌표 변환은 유지한다.


## 현재 상태

사고 후 실물 CAN 출력과 Quest bridge는 중지했다. 모의 테스트만 수행했으며 토크 ON/OFF, 오류 삭제, 실물 재가동을 하지 않았다. 하드웨어 상태 점검과 수정 코드의 실물 검증은 남아 있다. 아래는 저장한 소스 구조이며 현재 실행 중이라는 뜻이 아니다.

```text
Quest 3 controllers
 → XRoboToolkit SDK → tools/xrobotoolkit_bridge.py (left/right 한 번 교환)
 → 기존 인증 WebSocket /vr/input
 → 기존 grip 상대 pose → Pinocchio MoveIt IK → 기존 supervisor/JTC
 → /joint_states (GenericSystem의 가상 최종 관절값)
 → tools/hardware_sink.py (ROS domain 73, 유일한 실물 명령 송신자)
 → HoldSession / GripperSession → MotorBridge → serial로 식별한 CAN 양팔

실물 측정: /hardware/joint_states
수동 제어: /hardware/hold, /hardware/torque/{left,right,both},
           /hardware/reset_errors/{left,right,both}
```

`/joint_states`는 실제 관절 센서가 아니다. RViz 목표 모델이 움직여도 실물 추종 성공을 의미하지 않는다. 카메라/데이터 기록/VLA 연결은 이 VR 경로의 구현 범위가 아니다. 이전 domain 75 `hardware_vr.py`는 비교·개발 이력으로 보존했으며 복원 경로의 런타임으로 사용하지 않는다.

## 변경 이유·경로·전후

| 변경 | 이유 | 경로 | 전후 |
|---|---|---|---|
| 모델 설치 방향 수정 | 실제 양팔 배치와 화면 좌우 혼동 해소 | `model.py`, `docs/table-layout.md`, `test_table_layout.py` | 베이스 left=(0.1,-0.38,0), yaw=+π/2 / right=(0.1,+0.38,0), yaw=-π/2로 교환. 관절 부호/영점을 임의 수정하지 않음 |
| VR 입력 좌우 교환 | 성공했던 VR 계산 경로를 유지하면서 손과 실물 팔 연결만 교환 | `tools/xrobotoolkit_bridge.py` | SDK packet의 side 이름만 한 번 교환. 상대 pose/IK/JTC 재작성 안 함 |
| 최종 관절 출력 연결 | 검증했던 HoldSession/MotorBridge 경로 재사용 | `tools/hardware_sink.py`, 모듈 `hardware_sink.py` | 기존 가상 JTC 관절값을 추가 실물 sink에 연결. 실제 측정은 별도 topic |
| 실물 제어·집게 | 6축 위치와 7번 집게를 서로 다른 제어 계약으로 송신 | `hardware_hold.py`, `hardware_gripper.py` | arm MIT 게인 유지. 집게는 RS impedance/이동3.5Nm·정지1Nm cap. 송신 단계에서 새 IK나 좌표 매핑 안 함 |
| 5° 추종 오차 정책 | 사용자의 운전 중 오차 정지 제거 요청 | `hardware_hold.py:tick` | 운전 중 목표-현재 차이만으로 중단하는 조건 제거. start의 별도 움직임 검사, 유한값·피드백 만료 검사는 유지 |
| 전체 토크 해제 제거 | 한 모터 고장이 양팔 낙하로 이어진 코드 오류 | [토크 감사](torque-release-audit.md) | 자동 예외/종료에서 전체 disable → 새 움직임 차단·정상 피드백 모터 HOLD. 모터 자체 보호 차단은 소프트웨어가 해제하지 않음 |
| 수동 토크·고장 리셋 | 명시적 조작 명령 필요 | `tools/physical.py`, `tools/hardware_sink.py`, `rs_status.py` | [명령 문서](torque-commands.md)에 팔별 요청, 확인 응답, 부분 실패·미확인 처리 설명 |
| LeRobot도 같은 자동 해제 제거 | VR 외 B601 경로 재발 방지 | setup `patches/lerobot-main-no-bulk-torque-release.patch` | disconnect/feedback/configure/calibrate의 자동 일괄 해제 제거, 별도 기존 단일 모터 수동 API 유지 |

짧은 Python 모듈명은 `src/rebot_vr_mock/rebot_vr_mock/` 아래다. 사고 원본과 변경 전 소스는 `evidence/incident-20261011-081118/`, `evidence/torque-audit-before/`에 보존한다. 여기에 들어 있는 과거 disable 코드는 실행 코드가 아니라 원인 증거다.

이전 시도의 `hardware_collision_guard.cpp`, `home_contact_policy.hpp`, `hardware_vr_gate.py`, `hardware_vr.launch.py`도 출처·진단 이력으로 저장했다. 이 파일이 저장소에 있다는 사실이 최종 domain 73 경로에서 사용한다는 뜻은 아니다. mock 충돌 검사를 해제한 원래 경로는 별도의 실물 충돌 회피 보장을 제공하지 않는다.

## 유지한 기준과 테스트

아래 8개 파일은 정상 동작했던 로컬 기준 커밋 `387c6e2`와 byte 단위로 동일하다.

- `src/rebot_vr_mock/rebot_vr_mock/{xr_input,mapping,control,ros_node,web_bridge}.py`
- `src/rebot_vr_mock/launch/mock.launch.py`
- `src/rebot_pinocchio_kinematics/src/{pose_bridge,plugin}.cpp`

VR 139개 모의 테스트 및 LeRobot B601 50개 테스트가 통과했다. ROS 테스트는 domain 174/localhost에서 가짜 모터를 사용한다. 검사는 실제 부하·지연·지지력·충돌 안전성을 증명하지 않는다.

```bash
source /opt/ros/jazzy/setup.bash
ROS_DOMAIN_ID=174 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST python3 -m pytest -q tests
```

## 저장소 복원

기존 비공개 setup 저장소의 `vr-moveit/`는 이 개발 저장소의 tracked snapshot이다. 기준과 snapshot 커밋은 setup의 `docs/vr-integration.md`에 적는다. 모델 mesh, Docker image, install/build, MotorBridge venv, XR SDK binary, 인증 token/PIN, TLS private key는 포함하지 않는다. 원래 VR 모델/이미지 준비는 `python3 tools/mock.py build`, XR 준비는 [XRoboToolkit 문서](xrobotoolkit.md)를 참고한다. 이는 새 PC의 실물 실행이 즉시 검증된다는 뜻은 아니다.

현재 PC의 실물 런타임은 `/home/jin/Documents/Codex/2026-10-08/w/work/rs-observer/venv`, 개발 소스는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`에 있다. 보관용 `vr-moveit/`를 checkout했다고 기존 `rebot-vr` symlink가 자동으로 그쪽을 가리키지는 않는다. 다른 위치에서 실행할 때 source 경로, venv, SDK, ROS, CAN serial 설정을 맞춰야 한다.
