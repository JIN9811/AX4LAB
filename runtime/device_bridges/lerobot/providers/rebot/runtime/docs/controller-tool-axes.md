# Quest 좌표계와 TCP 대응 — 2026-10-12

> IK 후속 업데이트: VR 경로는 [Placo IK](placo-ik.md)로 교체했다. 아래 Pinocchio 측정값은 교체 전 이력이다.

> **현재 적용:** 후속 요청에 따라 XYZ와 Rx/Ry/Rz 모두 공통 table/world 기준이다. 아래 tool 회전 및 팔별 이동/Y 반전 항목은 변경 이력이며 현재 활성 설정이 아니다. 논리 left/right는 화면상 좌우 명칭을 뜻하지 않는다.

사용자는 양팔 모두 손목을 비트는 동작과 위아래로 까딱이는 동작이 서로 바뀐다고 확인했다. 기존 구현은 테이블/world 축의 회전 변화를 TCP에 왼쪽에서 곱했다. 서로 마주보도록 ±90° 설치된 팔에서는 이 방식이 컨트롤러 자체의 롤·피치를 그리퍼 자체의 롤·피치로 대응시키지 않는다. SDK quaternion 순서 오류나 두 Euler 성분을 직접 교환하는 문제로 처리하지 않았다.

## 변경 경로와 전후 차이

- `src/rebot_vr_mock/rebot_vr_mock/control.py`: `Clutch`에 `rotation_frame='tool'`을 추가했다. 기존 world 동작은 기본값으로 보존해 과거 별도 제어 경로의 동작을 암묵적으로 바꾸지 않는다.
- `src/rebot_vr_mock/rebot_vr_mock/ros_node.py`: 현재 VR→IK→JTC 경로의 양팔 clutch에 tool 모드를 명시했다.
- `tests/test_mapping.py`: 양쪽 설치 방향, 기울어진 컨트롤러 초기 자세, 세 회전축, XYZ 이동 및 재그립 검사를 추가했다.

그립을 잡은 순간의 컨트롤러 회전을 C0, 현재 회전을 C, 같은 순간의 TCP 회전을 T0라고 하면:

- 이전: `T = C * inverse(C0) * T0` (world 기준 회전 변화)
- 변경: `T = T0 * inverse(C0) * C` (컨트롤러 로컬 변화 → 캡처한 TCP 기준축)

입력은 이미 XR 좌표를 forward/left/up = X/Y/Z로 변환하고 각 팔 base에 표현한 상태다. base 회전은 `inverse(C0) * C`에서 소거된다. 공식 URDF의 `gripper_end`에서 TCP X는 그리퍼 전방 축이다. 원본 URDF, 손 좌우 교환, 모터 방향과 IK는 수정하지 않았다.

| 손 동작 | 입력 로컬축 | TCP 회전축 |
|---|---|---|
| 전방 축을 중심으로 비틀기 | XR −Z | TCP +X (롤) |
| 끝을 위로 까딱이기 | XR +X | TCP −Y (노즈업 피치) |
| 위 축을 중심으로 돌리기 | XR +Y | TCP +Z (요) |

피치의 부호는 오른손 좌표계에서 +X 전방을 위로 올리는 회전이 −Y이기 때문이다. quaternion 성분을 직접 뒤집거나 Euler 값을 교환하지 않는다. 회전 순서도 quaternion 곱으로 보존한다.

## 함께 확인한 입력 동작

- 위치 이동은 후속 사용자 요청으로 각 팔의 **베이스 기준**으로 변경했다: Quest 전방→각 base +X(테이블 중앙), 오른쪽→왼팔 base −Y / 오른팔 base +Y, 위→각 base +Z. 오른팔 Y 입력은 사용자 재확인에 따라 별도로 반전했다. 손을 기울여도 이동축은 바뀌지 않는다. 좌우 마운트가 ±90°이므로 전방 입력은 world에서 왼팔 +Y, 오른팔 −Y가 된다. Z는 양팔 모두 world 위쪽이다.
- 기존 물리 팔 배치에 맞춘 좌우 교환은 `tools/xrobotoolkit_bridge.py`에서 한 번만 한다. pose/grip/trigger를 같은 손의 패킷 단위로 교환한다. X/Y 활성화 버튼은 원래 왼손 버튼이다.
- grip은 0.9 초과에서 작동한다. grip 해제 후 다시 잡으면 컨트롤러와 TCP 기준점을 새로 잡는다.
- trigger=0은 열기, trigger=1은 닫기다. HOLD에서는 두 손가락의 현재 위치를 각각 유지한다.
- 이동 배율 1, quaternion xyzw, 위치 m, 관절 rad, 관절 범위와 속도 제한은 변경하지 않았다.

## 근거와 적용 범위

기존 world 회전 합성은 [XRoboToolkit 예제의 geometry.py](https://github.com/XR-Robotics/XRoboToolkit-Teleop-Sample-Python/blob/79e5cb8a56e3455515ce1b476e993c764ec58739/xrobotoolkit_teleop/utils/geometry.py)의 방식과 일치했다. 이번 tool 기준 대응은 사용자가 요구한 손/그리퍼 축 대응을 위한 연결 정책이며, Rebot 공식 IK 자체의 변경이나 XRoboToolkit 기본 동작이라고 표시하지 않는다.

## 검증과 실행 상태

- 호스트 ROS Jazzy 환경에서 전체 Python 테스트 158개 통과.
- Docker `/workspace` 경로에서 실행한 전체 테스트는 기존 `tools/physical.py`의 `ROOT.parents[1]` 가정 때문에 CLI 관련 4개가 실패했다. 호스트 실제 경로에서 같은 전체 테스트를 실행해 모두 통과했다. 이 경로 의존성은 별도 이슈이며 이번 축 수정에 섞지 않았다.
- ROS domain 174에서 실행 중인 supervisor에 합성 입력을 보내 양팔 3축의 TCP 상대 회전을 확인했다. 각 축 0.1 rad 입력이 의도한 단일 축으로 전달됐고 위치 목표는 바뀌지 않았다. 트리거 시험에서 양팔 손가락이 약 0.05 m→0 m로 닫혔다.
- 테스트 후 모의 그래프를 재시작해 공식 home0(팔 12축 모두 0 rad)으로 복원했다. 입력 브리지의 인증 및 HOLD reset 응답을 확인했다. PC 서비스도 재시작했으며, 마지막 조회에서는 실제 Quest 프레임을 기다리고 있었다. Quest 앱에서 PC 서비스를 다시 선택하고 Send를 켜야 한다.
- RViz/IK/WebSocket은 `rebot-vr-axis-mock`, **domain 174**를 사용한다. 기존 실물 출력 제어기는 domain 73의 HOLD에 남아 있으며 이 모의 입력/관절 토픽을 수신하지 않는다. domain 174에 `/hardware/accepted_targets` publisher가 없는 것을 확인했다.
- 이 검사는 소프트웨어 축 대응 검증이다. 실제 손 동작의 체감 방향은 Quest→RViz로 사용자가 재확인해야 하며, 이번 수정의 실물 동작 시험은 수행하지 않았다.

## 후속: 앞으로 밀면 양팔이 테이블 중앙으로

사용자가 “작업자가 컨트롤러를 앞으로 밀면 팔이 테이블 중앙을 향하게”라고 방향을 지정했다. `mapping.py:controller_in_base()`에 `translation_frame='base'`를 추가하고 현재 `ros_node.py`에서 명시적으로 선택했다. 기존 world 모드는 과거 경로/비교 검사에 보존한다. XYZ를 모두 음수로 뒤집는 방식이 아니라 팔별 설치 방향을 기준으로 수평축을 맞춘다. 위아래 및 앞서 수정한 TCP 회전 합성은 유지한다.

전체 호스트 테스트 164개 통과. 실행 중인 domain 174 supervisor에 전방·오른쪽·위쪽 합성 입력을 보내 양팔 base 목표 변위를 확인하고, 동시에 가한 0.1 rad 손목 롤도 TCP X축으로 유지되는지 확인했다. 전방 30 mm 입력은 world에서 왼팔 `[0,+0.03,0]`, 오른팔 `[0,-0.03,0]`로 변환된다. 실물 출력이 없는 영역에서만 검사했다.

## 후속: 오른팔 Y 입력만 반전

사용자가 실제 Quest 확인 후 오른팔 Y 이동 방향이 반대라고 지적했다. `mapping.py:controller_for_arm()`에서 오른팔의 위치 입력 Y에만 −1을 적용하고 `ros_node.py`가 이 함수를 사용하도록 했다. 원점과 현재 위치에 동일하게 적용한 뒤 clutch에서 차이를 계산하므로 재그립 시 점프하지 않는다. 오른팔 URDF/모터 축이나 quaternion을 반사하지 않으며 왼팔, 양팔 X/Z와 TCP 회전은 유지한다.

호스트 전체 테스트 166개 통과. domain 174의 실제 supervisor에 오른쪽 20 mm 입력을 보내 왼팔 base Y −20 mm / 오른팔 base Y +20 mm 목표와 X/Z·orientation 불변을 확인했다. 실물 출력은 연결하지 않았다.


## 현재: 위치·회전 모두 통합 world 좌표계

사용자가 직전 Y 반전을 되돌리고 통합 좌표계를 사용하며 XYZ/RxRyRz를 실제 RViz 경로로 검증하도록 요청했다.

- `mapping.py`: 팔별 이동축 선택 및 논리 오른팔 Y 반전 함수를 제거했다. `controller_in_base()`는 같은 world pose를 각 팔의 base에 강체변환으로 표현한다.
- `ros_node.py`: 양팔 `Clutch(rotation_frame='world')`를 명시한다. 위치는 `p = p0 + (c - c0)`, 회전은 `R = C * inverse(C0) * R0`이며, 이를 각 base에 표현하더라도 최종 world 기준 변위·회전축은 동일하다. 이전 tool 모드의 `R0 * inverse(C0) * C`와 다르다.
- XR 입력의 전방(−Z)/왼쪽(−X)/위(+Y)은 world +X/+Y/+Z다. 양팔은 같은 입력에 같은 world 방향으로 움직인다. 서로 마주보는 팔 각각의 안쪽을 향하도록 만드는 별도 반전은 없다.
- 회전은 Euler 성분 교환이 아닌 quaternion 상대회전으로 처리한다. Rx/Ry/Rz는 이 문서에서 world 축을 중심으로 한 상대회전을 뜻한다.
- Quest left→논리 right, Quest right→논리 left의 기존 연결은 유지한다. 이 연결과 화면에서의 좌우는 구분해야 한다.
- `tests/test_mapping.py`: 기울어진 컨트롤러·TCP 및 양쪽 마운트에서 XYZ와 회전 3축의 ±방향, 재그립 불변을 검증한다.
- `tools/check_world_axes.py`: 분리된 domain174에서 합성 WebXR 입력→supervisor→Pinocchio IK→모의 JTC→측정 TF를 검사한다. 목표 topic뿐 아니라 실제 TCP world 변위와 회전 오차를 `evidence/world-axes-live.json`에 기록한다. 실물은 연결하지 않는다.

설정 적용을 위해 모의 그래프/RViz를 한 번 재시작했다. 입력 브리지에서 중복 좌표변환하는 우회 경로는 추가하지 않았다.


### 이번 검증 결과

- 전체 호스트 Python 테스트 **170개 통과**.
- 실제 모의 경로에서 양팔 × 6축 × ±방향 × 원점 근처/공식 준비 자세 = **48건**을 측정했다. XYZ는 ±20 mm, 회전은 ±5°를 입력했다. 양팔 모두 world 목표축 매핑 오차는 수치 정밀도 수준이었다.
- 공식 준비 자세의 24건 모두 측정 TCP 추종 성공: 최대 위치 오차 **0.08178 mm**, 최대 회전 오차 **0.004871°**. 목표 메시지만 검사한 결과가 아니라 모의 관절 상태로 갱신된 TCP TF 결과다.
- 접힌 원점 근처에서는 일부 순수축 목표가 끝까지 추종되지 않았다. 예를 들어 첫 −X 20 mm 목표는 양팔에서 약 3.2/4.3 mm만 이동했다. 이때도 목표 world 좌표는 정확했다. 자세에 따른 IK/관절 가동 범위 문제로 남아 있으며, 모든 시작 자세에서 6축 운동이 가능하다고 주장하지 않는다. 원점 단계는 축별 복귀 오차가 남을 수 있으므로 각 측정의 시작 TF 대비 변위를 사용했다.
- 테스트 후 같은 VR→IK 경로로 시작 TCP 포즈로 복귀하고 HOLD했다. 12개 팔 관절의 0 대비 최대 잔차는 약 **0.000101 rad (0.0058°)**였다. 원점 정의나 모터 캘리브레이션은 바꾸지 않았다.
- 실물 domain73에는 시험 입력을 보내지 않았다. 모의 domain174에 실물 accepted target publisher가 없음을 확인했다. RViz 재시작은 설정 적용 시 한 번만 했다.
