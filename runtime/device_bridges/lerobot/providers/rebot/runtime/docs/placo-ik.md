# VR IK를 XRoboToolkit 방식의 Placo로 교체 — 2026-10-12

> 후속 조정: 회전 입력에서 손끝이 이동한다는 사용자 확인에 따라 frame task의 위치/회전 가중치를 **1000/1**로 바꿨다. 아래 1/1의 비교 결과는 첫 Placo 적용 당시 이력이며, 마지막 후속 검증 항목이 현재 설정이다.

초기 검증 범위는 **Quest → mock/RViz**와 ROS domain174였다. 이후 사용자 요청으로 domain73에서 [실물 출력과 측정 화면](placo-physical-output.md)을 연결했다. 아래 IK 테스트는 실물 연결 전 모의 검증 결과다.

## 왜 바꿨나

기존 `rebot_pinocchio_kinematics/src/plugin.cpp`는 직접 작성한 위치 우선 근사 IK였다. 위치를 먼저 풀고 회전을 위치 Jacobian의 nullspace에서 풀며, 후보마다 위치와 회전 오차를 각각 제한했다. 순수 이동에서 회전 오차를 약 0.0057° 이내로 유지하는 조건 등이 원점 근처에서 진행할 수 있는 후보까지 거부할 수 있었다. 원점에서 world −X 20 mm를 요청한 실제 mock 시험은 양팔 약 3.2/4.3 mm 이동 후 정지했다. 이것만으로 로봇 자체의 가동 범위 한계라고 판정할 수 없었다.

현재는 직접 작성한 수치 반복문 대신 **Placo 0.10.1의 KinematicsSolver**를 호출한다. [XRoboToolkit BaseTeleopController](https://github.com/XR-Robotics/XRoboToolkit-Teleop-Sample-Python/blob/79e5cb8a56e3455515ce1b476e993c764ec58739/xrobotoolkit_teleop/common/base_teleop_controller.py)의 고정 베이스, soft frame task, manipulability task 설정을 따른다. upstream 커밋은 `79e5cb8a56e3455515ce1b476e993c764ec58739`이며 MIT 고지는 `THIRD_PARTY_NOTICES.md`에 보관한다.

## 바뀐 경로와 전후 차이

| 경로 | 변경 내용 |
|---|---|
| `src/rebot_vr_mock/rebot_vr_mock/placo_ik.py` | 공식 URDF를 읽어 Placo에 전달한다. TCP 위치·회전을 soft weight 1000/1로 구성한다(초기 upstream 1/1에서 사용자 증상에 따라 조정). manipulability는 upstream과 같은 soft weight 0.01을 유지한다. 현재 관절 피드백에서 매번 한 QP step을 계산한다. |
| `src/rebot_vr_mock/rebot_vr_mock/placo_node.py` | 기존 `/left|right/target_pose`를 받아 `/left|right/ik_targets`를 발행한다. 입력 pose를 base에서 world로 바꾼 뒤 계산한다. 원본 입력 timestamp를 유지하며 오래된 pose/피드백, 잘못된 frame/관절값은 해당 팔의 빈 결과로 반환한다. |
| `src/rebot_vr_mock/launch/mock.launch.py` | `ik_backend:=placo`가 기본이다. 이전 `pinocchio`는 비교용 선택으로 보존한다. 두 IK가 동시에 같은 토픽을 발행하지 않는다. |
| `src/rebot_vr_mock/setup.py` | Placo ROS 실행 진입점을 등록한다. |
| `requirements-placo.txt`, `Dockerfile` | Placo·NumPy·SciPy를 전용 Python 환경에 설치한다. 기존 LeRobot Conda/ROS 시스템 패키지를 덮어쓰지 않는다. |
| `tests/test_placo_ik.py`, `tests/test_placo_node.py` | 원점 이동 재현, 측정 seed 사용, 관절/속도 제한, 다른 팔·그리퍼 비간섭, ROS 입력 유효성·timestamp를 검사한다. |
| `tools/check_placo_axes.py`, `tools/check_world_axes.py` | 독립 원점/공식 준비 자세의 수치 비교 및 VR 입력부터 실제 mock TCP TF까지 측정한다. |

## 그대로 유지되는 설정

- XYZ 및 상대 회전은 공통 table/world 기준이다. 좌우 컨트롤러 연결, clutch, trigger, TCP 이름, 테이블/베이스 마운트, URDF 관절 범위는 그대로다.
- Placo의 관절 제한을 켜고, 팔 속도 2.5 rad/s와 명령 실행 시간 20 ms를 사용한다. 2026-10-13 사용자 요청으로 공식 YAML의 1 rad/s를 로컬에서 변경했다. 계산 결과를 다시 검사하여 피드백 대비 관절 변화가 0.05 rad를 넘으면 거부한다.
- 각 팔 solver에서 고정 베이스, 반대 팔, 양쪽 그리퍼를 mask한다. 그리퍼는 기존 supervisor가 처리한다.
- IK용 URDF 복사본에서 visual/collision geometry만 제외해 별도 Python 런타임의 mesh 경로 의존성을 없앴다. 관절 transform, limits, inertia 및 RViz/MoveIt 원본 모델은 바꾸지 않았다. 기존 mock 충돌 검사 off 상태를 유지한다.
- 실패한 팔은 기존 supervisor 계약에 따라 위치를 유지한다. 모터 토크를 끄는 코드나 전송 장치는 없다.
- MoveIt `move_group`의 비교/계획용 IK 플러그인은 이전 Pinocchio 그대로다. **VR 목표는 Placo 노드가 처리**하며 MoveIt Servo/OMPL 계획 실행을 거치지 않는다.

## 중요한 동작 차이

Placo의 soft task는 불가능한 목표에서도 가능한 해를 찾으며 위치와 회전 오차 사이에 절충을 허용한다. 따라서 기존처럼 `no_target`으로 멈추던 상황에서도 움직일 수 있지만, 도달 불가능한 순수 회전에서 TCP 위치가 이동할 수 있다. 이 차이를 숨기거나 “어떤 자세에서도 정확한 6축 추종”이라고 표현하면 안 된다.

독립된 원점에서 각 목표를 시작하는 수치 시험에서는 일부 바깥 방향 Y, 아래 Z, 한쪽 부호의 world Rx 목표에 여전히 큰 오차가 남았다. 특히 해당 Rx 5° 목표에서는 위치 오차가 약 23.3 mm까지 발생했다. 관절 범위를 넓히거나 다른 원점으로 자동 이동시켜 이 결과를 감추지 않았다. 이 문단은 초기1:1 가중치 시험이다. 아래 후속1000:1 설정과 최신 실물 연결 문서를 함께 따른다.

## 런타임과 재실행

현재 작업 폴더의 `.runtime/placo`가 전용 환경이다. 컨테이너 내부에서는 `/workspace/.runtime/placo/bin/python`으로 사용한다. 새 Docker 이미지는 `/opt/placo-venv`에 같은 요구사항을 설치하며, launch는 설치된 런타임을 선택한다.

Placo가 쓰는 Pinocchio/NumPy ABI가 ROS 시스템 버전과 달라서 Placo 노드에만 `PYTHONPATH`와 `LD_LIBRARY_PATH`의 private `cmeel.prefix` 경로를 우선 적용한다. 이 설정은 다른 ROS 노드나 호스트 전역 환경에 적용하지 않는다.

```bash
# 새 PC/새 이미지 준비
python3 tools/mock.py build
# 기존 mock 실행 방식 유지
python3 tools/mock.py start --rviz
```

비교용 이전 IK는 launch에서 `ik_backend:=pinocchio`로 선택한다. 현재 mock의 시작 자세 기본값은 여전히 `home`이며, 별도 `seeed_demo` 요청 없이 바꾸지 않는다.

검증용 합성 입력 도구는 사람이 쓰는 Quest 입력 브리지를 먼저 중지한 domain174 mock에서만 실행한다. 다른 `/vr/input` 발행자가 있으면 검사 도구가 거부한다.

```bash
# 컨테이너의 ROS 환경에서 실행
python3 /workspace/tools/check_world_axes.py \
  --output /workspace/evidence/world-axes-placo.json \
  --position-tolerance-mm 0.5
```

이 0.5 mm는 공식 준비 자세에서 결과를 판정하는 **검사 기준**이다. 제어 코드의 오차 제한이나 작업 범위를 변경하는 옵션이 아니다.


## 검증 결과

- 전용 Placo/ROS 환경에서 전체 Python 테스트 **179개 통과**. 의존성 내부 `hppfcl`→`coal` 이름 변경 권고 1건이 남으며 테스트 실패는 없다.
- 독립된 시작 상태의 수치 시험 48건은 `evidence/placo-offline-axes.json`에 저장했다. 이 파일은 후속 위치 우선 설정으로 다시 측정한 최신값이다. 평균 solver 호출은 약 0.09 ms였다. 이 값은 ROS/렌더링/실물 통신 지연을 포함하지 않는다.
- 실제 VR 입력→Placo→mock JTC→TCP TF 시험 **48건** 완료. 결과는 `evidence/world-axes-placo.json`, 이전 비교값은 `evidence/world-axes-live.json`이다.
- 처음의 원점 −X 20 mm 입력: 기존 left −3.207 mm / right −4.275 mm에서, Placo left −19.985 mm / right −19.986 mm로 개선됐다. 둘 다 1초 동안 같은 목표를 넣고 측정했다.
- 공식 준비 자세 24건: 최대 위치 오차 **0.28624 mm**, 최대 회전 오차 **0.003315°**.
- 모든 원점 방향이 해결된 것은 아니다. 위 soft-task 절충/남은 가동 범위 항목을 함께 읽어야 한다.
- 시험 종료 시 원래 시작 TCP 목표로 복귀시키고 HOLD했다. RViz는 Placo 적용 시 한 번만 재시작했다.


## 후속: 제자리 회전 시 손끝 이동 억제

사용자는 컨트롤러를 제자리에서 돌릴 때 로봇 손끝 위치까지 움직인다고 확인했다. URDF의 `gripper_end`와 여기에 offset 없이 고정된 `left/right_tcp` 정의는 변경되지 않았다. 문제는 기존 Placo soft frame task가 위치(m)와 회전(rad)에 1/1 가중치를 주어, 회전을 맞추기 위해 위치 오차를 허용한 데 있었다.

독립된 원점의 world Rx ±5° 시험에서 기존 설정은 최종 약 23.3 mm, 도중 최대 약 28.4 mm의 TCP 이동을 보였다. 위치 가중치만 1, 10, 100, 1000, 10000으로 비교했으며, 1000에서는 최대 약 0.298 mm였다. `placo_ik.py`의 `frame.configure(..., 'soft', 1000.0, 1.0)`을 현재값으로 선택했다. 이는 upstream 기본값이나 물리 단위 변환이 아니라, 사용자가 요구한 위치 보존을 위한 로컬 비용 가중치다. 회전 입력 배율·좌표계·TCP offset·관절 속도는 바꾸지 않았다.

- 위치는 soft task이므로 완전히 고정된다는 보장은 없다. 이 0.3 mm는 원점에서 5° 회전을 요구한 시험값이다.
- 해당 원점에서 위치를 유지하며 5°를 돌 수 없는 방향은 약 0.06°만 돌아간다. 목표 회전을 달성했다고 보고하지 않는다.
- 반대로 위치 우선이므로 일부 도달 곤란한 이동에서는 회전 오차를 허용한다. 독립 원점의 일부 Y 이동에서 약 7.8° 회전 오차가 측정됐다. 위치와 회전을 동시에 정확히 맞출 수 없는 목표의 절충을 없앤 것은 아니다.
- 공식 준비 자세의 24건 수치 시험에서 최대 위치 오차 약 0.000288 mm, 최대 회전 오차 약 0.00335°였다.
- 양팔의 문제 회전 구간 전체에서 TCP 이동 <0.5 mm를 확인하는 회귀 테스트를 추가했다. 이전 설정에서 실패(약 28.4 mm), 변경 후 통과했다. 전체 Python 테스트는 181개 통과했다.

이 시험 당시에는 mock/RViz에만 적용했다. 이후 같은 설정으로 실물 출력을 연결한 범위는 [실물 연결 문서](placo-physical-output.md)에 기록했다.

후속 실제 VR 입력→mock TCP TF 시험도 48건 통과했다(`evidence/world-axes-placo-position-priority.json`). 순수 회전 시험의 최대 TCP 변위는 0.2984 mm, 공식 준비 자세의 최대 위치 오차는 0.000288 mm, 최대 회전 오차는 0.003347°였다. 검증 후 HOLD로 복귀하고 Quest 입력 브리지를 다시 연결했다.
