# AX4LAB Manipulation Runtime

See the [Manipulation Bridge](../README.md) for Run, Resume, service ownership and deployment. The following sections document the original B601 and VR tools. Commands use this directory as the working directory.


**[공통 작업 시스템 규칙](docs/task-system-contract.md)** — MTC는 작업 정의·GUI·API·실행·상태 전체를 뜻합니다. 기존 알고리즘을 보존하는 변경 원칙과 [전체 작업 점검](docs/task-system-audit-2026-12-01.md)을 따릅니다.

**[주석 포함 명령어 치트시트](docs/commands-cheatsheet.md)** — 명령 추가·변경 시 함께 갱신합니다.

2026-10-15: **[최종 전송각 보간: none / linear / quadratic](docs/command-interpolation.md)**. 보간 추가 전 `fecc9fc` 코드에 적용했다. 기존 최종 관절각과 마지막 실제 전송각 사이만 Python으로 나누며 기본값은 `none`이다. 새 목표의 출발점은 미전송 예측값이 아닌 마지막 전송값이다. [옵션 구문](docs/commands-cheatsheet.md#최종-전송각-보간-선택).

2026-10-15: **[공통 연결 시 실측 자세 동기화](docs/session-pose-sync.md)**. 실행 중인 RViz/JTC를 재사용해도 새 `Robot.connect()`마다 가상 관절·대기 목표를 현재 실측으로 맞추고 완료 확인 뒤 출력을 허용한다. 텔레옵·녹화·추론 진입이 같은 로봇 초기화를 사용한다. 임의 VLA action 실행은 아직 지원하지 않는다.

2026-10-14: **[정식 LeRobot Quest 리더·양팔 로봇 연결](docs/lerobot-vr-integration.md)** 추가. **`lerobot-teleoperate --teleop.type=quest3 --robot.type=rebot_vr`에 `--robot.cameras`와 네트워크·영상 옵션을 넣어** 함께 시작한다. [전체 실행 구문](docs/commands-cheatsheet.md#정식-lerobot-cli-직접-실행)을 사용한다. 기존 상대좌표/Placo/JTC는 유지하고, 최종 관절값은 LeRobot `get_action()` → `send_action()`을 통과한다. 관측·action은 팔 rad/집게 ROS 좌표m이며 stock B601 degree 스키마와 다르다. native 녹화·VLA 정책 실행은 별도 작업이다.

## 현재 실물 VR 시작

`conda activate lerobot` 후 [카메라 3대를 포함한 LeRobot 전체 구문](docs/commands-cheatsheet.md#정식-lerobot-cli-직접-실행)을 실행한다. `rebot-vr start`는 선택적 편의 명령이다.

기존 RViz를 재사용하고 세션마다 새 CAN 연결·Quest 연결·LeRobot·카메라 영상을 준비합니다. **카메라 준비 후 양팔·집게 토크를 현재 실측 자세에서 자동 ON/HOLD**하며, X와 그립으로 조작을 시작합니다. `stop`/Ctrl-C는 모터 제어기와 CAN도 닫고 토크 OFF는 보내지 않습니다. 수동 토크·리셋은 세션이 없으면 한 번 실행 후 종료합니다. [종료·명령 수명과 집게 제약](docs/motor-process-lifecycle.md)을 참고하세요.


2026-10-12: 사용자가 확인한 공통 world 좌표와 Quest 좌우 매핑을 유지하면서 **Placo 위치 우선 IK → 기존 JTC 최종 관절값 → RS 실물 출력**을 연결했습니다. RViz는 실제 엔코더 값을 별도 TF로 표시합니다. 내부 IK/JTC는 기존 가상 목표 경로를 유지하므로 실측 IK 폐루프로 바뀐 것은 아닙니다.

2026-10-12 당시 최종 요청에 따라 **양팔·집게 총14개 모터의 토크 OFF 응답을 확인한 상태**로 저장했습니다. 당시 새 조작은 수동 ON과 사용자 활성화가 필요했습니다. 전체 모의 테스트192개가 통과했고 한 팔의 실제 Quest 입력/모터 움직임을 확인했습니다. 버튼 해제 HOLD 수정은 실물 출력기에 적용했으며 처짐 개선의 정량 실측은 남아 있습니다. 현재 시작 동작은 위 2026-10-14 설명을 따릅니다.

- [현재 실물 출력·측정 화면, 초기 자세, 수신/집게 수정](docs/placo-physical-output.md)
- [Placo IK 출처·위치 우선 가중치·비교 시험](docs/placo-ik.md)
- [버튼을 놓을 때 마지막 목표를 유지하는 수정](docs/release-hold.md)
- [수동 토크·오류 리셋 명령](docs/torque-commands.md)
- [자동 일괄 토크 해제 제거 이력](docs/torque-release-audit.md)

VR 조작에는 MoveIt Servo나 OMPL Plan/Execute를 사용하지 않습니다. Quest는 [XRoboToolkit](docs/xrobotoolkit.md), 모델은 Seeed 공식 RS 모델입니다. 기존 LeRobot Conda에 로컬 플러그인을 editable 설치했으며 의존성 버전은 변경하지 않았습니다. VLA 정책 실행은 아직 연결하지 않았습니다.

아래는 **독립 mock 구성**의 설명입니다. 현재 실물 구성과 같은 ROS domain73에서 mock을 추가 실행하지 마세요. 과거 mock 전용 명령과 현재 `rebot-vr start/restart`를 혼용하지 마세요. 현재 명령은 위 native 문서를 따릅니다.

## 실행과 조작

```bash
python3 ./tools/mock.py start --rviz
```

RViz는 NVIDIA GPU 렌더링을 사용합니다(NVIDIA Container Toolkit 필요). GPU가 없는 PC에서는 `--software-rendering`을 명시합니다. 화면 목표는60fps, TF 발행 상한은100Hz입니다. [화면 갱신 지연 수정](docs/rviz-latency.md)에 변경 경로와 측정 한계를 기록합니다.

양팔 시작은 Seeed 공식 home0입니다. RViz를 켜고 Quest adapter가 연결된 뒤, 양손 grip을 놓고 X로 활성화합니다. grip을 잡은 손의 상대 이동·회전이 해당 팔 목표가 됩니다. grip을 놓으면 그 자세에 머물고, 다시 잡으면 새 기준을 사용합니다. Y는 HOLD/reset입니다.

검지 트리거는 0에서 집게 열림, 1에서 닫힘입니다. 트리거를 놓고 활성화하면 집게가 열리는 매핑입니다. 입력 단절 후에는 손을 놓고 다시 활성화합니다. 새 버튼·자동 파지·접촉 제어는 없습니다.

집게는 공식 MoveIt 최대 속도0.2m/s 설정을 사용합니다. 기존 고정 이동량 제한을 제거해 모의 환경에서 열기·닫기 각각 약0.4~0.5초로 확인했습니다. [변경 이유와 검증](docs/gripper-speed.md)을 참고하세요.

## 현재 구조

```text
Quest → XR SDK → 인증 WebSocket → /vr/input
 → grip 기준 상대 pose → /left|right/target_pose
 → Placo soft frame task IK → /left|right/ik_targets
 → supervisor → position-only JointTrajectoryController
 → GenericSystem → joint_states → TF/RViz
```

제어/피드백 목표는100Hz입니다. 위치·회전1:1, 테이블900×900×50mm, 양팔 모서리 배치와 공식 TCP를 유지합니다. 공식 joint1 범위 ±2.8rad, joint2/3 범위0~3.14rad를 넓히지 않았습니다. IK 해는 사용자 설정 속도 한계2.5rad/s×실행 시간20ms 범위 내 다음 위치로 제한합니다. 이전10ms 계산/20ms 실행의 불일치를 수정했습니다([설명](docs/arm-speed.md)). 실패한 팔만 hold하며 한쪽 IK 실패로 양팔을 영구 잠그지 않습니다.

사용자가 요청한 mock 충돌 검사 off를 유지합니다. 별도의 acceleration smoothing은 제거됐으며 이 경로를 실물 제어로 검증한 것은 아닙니다. GenericSystem은 물리 엔진이 아니므로 접촉력·파지 성공률을 모사하지 않습니다.

## 검사와 문서

```bash
# 조작 전 시작 자세·단위 검사·테이블 geometry 확인
python3 tools/mock.py check
# 로그 / 종료
python3 tools/mock.py logs
python3 tools/mock.py stop
```

원점 출발과 반복 추종은 `tools/check_home_motion.py`, 안팎 왕복·집게는 `tools/check_outward.py`로 **별도 mock graph**에서 검사합니다. 사람의 Quest와 합성 입력을 같은 graph에서 동시에 실행하지 마세요.

- [실물 위치 → MoveIt/RViz 읽기 전용 연결](docs/hardware-observation.md)
- [현재 Placo IK와 이전 계산 비교](docs/placo-ik.md)
- [이전 직접 pose IK](docs/direct-pose-ik.md)
- [공식 기준 전체 대조·남은 연결 설정](docs/configuration-audit.md)
- [Pinocchio plugin 출처와 이전 Servo 연결](docs/pinocchio-moveit.md)
- [XRoboToolkit 설치·연결](docs/xrobotoolkit.md)

다른 PC에서는 `python3 tools/mock.py build`로 공식 모델과 Docker 이미지를 준비합니다. mock 빌드 자체는 Conda를 변경하지 않습니다. native 연결은 위 플러그인 설치가 필요하며 VLA 정책 실행은 별도 작업입니다. 양팔/집게 실물 연결과 실제 검증 범위는 위 최신 실물 문서를 따릅니다.

## 공식 구성요소 출처

- [Seeed reBotArmController_ROS2](https://github.com/Seeed-Projects/reBotArmController_ROS2), 모델 커밋 `7506dc0fc5c2a7787dcb974d89d13f9f49d16d61`.
- [MoveIt Servo](https://moveit.picknik.ai/main/doc/examples/realtime_servo/realtime_servo_tutorial.html).
- [ros2_control GenericSystem](https://control.ros.org/jazzy/doc/ros2_control/hardware_interface/doc/mock_components_userdoc.html).

모델/mesh는 공식 출처에서 별도로 받으며 Git에는 포함하지 않습니다. 상위 저장소 모델의 라이선스 권리를 이 저장소가 재부여하지 않습니다. 전체 확장 로드맵은 `docs/vr-moveit-design.md`, 이번 릴리스 범위와 판단 기록은 `docs/progress.md`를 참고하세요.

이전 실물 경로 개발 이력: [양팔 VR 연결](docs/hardware-vr-dual.md). 현재 `stop`은 LeRobot·카메라·CAN 제어기 종료이며 토크 OFF가 아닙니다. 현재 연결은 위 최신 문서를 따릅니다.

## 2026-10-13 좌우 이름 및 영상 배치

사용자 요청으로 양팔·손목의 left/right 이름을 모두 교환한다. 실제 컨트롤러→팔 연결은 유지한다. 영상은 왼손목 | 큰 전방 | 오른손목이다. [새 매핑·캘리브레이션·실물 적용 상태](docs/side-renaming.md)를 확인한다.
