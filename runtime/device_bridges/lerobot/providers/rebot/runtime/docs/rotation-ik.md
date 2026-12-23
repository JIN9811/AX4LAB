# 회전 추종 시 끝점이 밀리는 근사 IK 수정 — 2026-10-11

## 문제와 재현

Quest 회전이 RViz에서도 이상하다는 보고를 조사했다. XRoboToolkit의 xyzw 순서, XR→ROS 축 변환, 양팔 설치 TF, 비항등 clutch 기준 자세의 상대 회전을 비교한 결과, 합성 입력의 세 축 회전은 목표 자세까지 전달됐다. 실제 Quest 손동작을 이번 검사에서 캡처한 것은 아니다.

별도 ROS domain 176에서 **설치된 실제 C++ Pinocchio 플러그인**을 호출하고 출력 관절값을 다음 가상 피드백으로 돌렸다. 공식 원점에서 TCP 위치를 고정하고 base-Y 방향 -15° 회전을 요구하면 양팔 모두 끝점이 약 69.858 mm 밀린 뒤 추가 해를 못 찾았다. 이전 회전 잔차는 약 1.151°였다. 즉 입력 quaternion이 빠진 것이 아니라, 근사 IK가 회전을 맞추기 위해 위치를 희생한 재현 사례다. 이것이 사용자가 보았던 모든 손목 증상의 유일한 원인이라고 단정하지 않는다.

원인은 `options.return_approximate_solution=true`에서 위치·회전을 합친 SE(3) 오차 norm만 줄면 결과를 성공으로 반환하던 정책이다. 미터와 라디안의 합성 오차 감소만으로는 이미 맞은 끝점 위치가 유지되지 않는다.

## 수정한 파일과 전후

`src/rebot_pinocchio_kinematics/src/plugin.cpp`:

- 이전: exact/approximate 모두 같은 LOCAL DLS step, 혼합 norm 감소만 검사. 일부 오차를 크게 늘려 다른 오차를 줄여도 근사 성공.
- 이후: **teleop 근사 쿼리**는 위치를 우선 보정하고 그 위치 Jacobian의 nullspace에서 회전을 보정한다. exact 쿼리는 기존 Seeed DLS를 유지한다.
- 근사 line search에서는 실제 TCP translation 거리와 SO(3) 회전각을 별도로 검사한다. 각 오차는 `max(쿼리 시작 시 해당 오차, 1e-4)`보다 커지는 결과를 허용하지 않는다. 반복마다 여유를 더하는 방식이 아니므로, 회전-only 명령의 위치 허용량이 계속 누적되지 않는다.
- 기존 backtracking, 관절 범위, 속도×20ms consistency bound, callback 거부, NaN/Inf 검사, 명시적 approximate opt-in을 유지한다.
- 위치와 회전을 모두 개선할 수 없으면 유효한 새 관절 목표를 반환하지 않는다. 기존 supervisor가 그 팔의 현재 자세를 유지하며, 다음 실행 가능한 목표가 들어오면 재시도한다. 전체 제어기 fault나 모터 torque OFF를 추가하지 않는다.

기존 수치 tolerance `1e-4`를 각 작업 단위로 해석하면 **모델상 반환 관절해의 TCP 위치 0.1 mm**, 회전 약 0.00573°다. 이는 실물 센서 정밀도·추종 성능 보장이 아니다. 시작부터 목표 위치가 떨어져 있으면 그 초기 오차를 악화하지 않으면서 줄이는 조건이다. 목표 변경, 가상 JTC 보간, 실제 모터 응답의 연속 경로 전체에 대한 보장은 아니다.

`test/check_plugin.cpp`에는 양팔 원점에서 문제 방향을 100회 연속 요청해 위치 오차 누적이 없는지 검사하고, 이어서 실행 가능한 +15° 회전으로 재활성화 없이 회복하는 검사를 추가했다. `tools/check_rotation.py`는 양팔의 회전 48개와 입력 좌표 비교 6개를 별도 domain 176에서 실행한다. CAN이나 기존 VR domain에 명령을 보내지 않는다.

## 근거와 공식 설정과의 차이

[Pinocchio 공식 다중 작업 IK 예제 §3.2](https://gepetto.github.io/doc/pinocchio/doxygen-html/md_doc_d-practical-exercises_3-invkine.html)의 pseudoinverse/nullspace 작업 우선순위 공식을 사용한다. 위치를 1순위, 회전을 2순위로 배치한 것은 이번 VR 연결 정책이며 **Seeed 원본에 있던 설정이라고 표시하지 않는다**.

구현은 Eigen CompleteOrthogonalDecomposition으로 pseudoinverse/최소제곱을 계산한다. rank 상대 임계값 `1e-6`은 이 구현의 수치 파라미터이며 Seeed의 damping과 역할이 다르다. 단계 배율 .5, 최대 반복 1000, backtracking 8회 등 기존 수치는 유지한다. 공식 예제도 nullspace 계산의 수치 임계값이 작업 간 간섭에 영향을 준다고 설명한다.

원점/home=0, 관절 범위, 양팔 설치 방향, Quest 좌우 교환, controller→base 변환, 손 움직임 배율, MIT 게인, torque 정책은 수정하지 않았다. 원점에서 한 방향을 못 푼다고 임의 준비 자세를 넣거나 범위를 늘리지 않는다.

## 검증 결과

- 기존 native FK/IK 82개, bounds/consistency/callback/입력 오류 검사를 통과했다. 추가 회전-only 반복 및 회복 검사도 통과했다.
- 좌표 비교 6개 + 실제 C++ IK 회전 48개 통과. 원점·별도 합성 굽힌 자세, 양팔, base X/Y/Z ±15° 및 FK로 만든 joint4/5/6 목표를 검사했다.
- 문제였던 원점 base-Y -15°는 위치를 밀지 않고 해를 반환하지 않아 시작 자세를 유지했다. 요구한 -15° 자체를 달성했다고 주장하지 않는다. 원점의 다른 다섯 회전 방향과 굽힌 자세의 여섯 방향은 수렴했다.
- 실행 가능한 회전 사례의 최종 각도 오차는 0.006° 미만, 위치 오차는 0.1 mm 미만이었다.
- 별도 domain 74의 실제 VR→IK→mock JTC 경로에서 원점 출발 step-response 통과: 양팔 도달 약 0.396초, 최종 위치 오차 약 0.082 mm, grip release 이후 관절 drift 0.
- Python 회귀 검사 139개 통과.
- 검증한 `.so`를 원자적으로 교체한 뒤 **mock 컨테이너만 재시작**했다. 컨테이너의 시작 명령이 다시 빌드한 설치 바이너리로도 native 회귀 검사를 통과했다. 시작 직후 피드백 대기 중 생긴 mock FAULT는 `/vr/reset`으로 해제했고, GenericSystem 16관절·HOLD·원점 상태를 확인했다. 실물 제어기/Quest bridge는 시작하지 않았고 CAN·토크·오류 리셋 명령도 실행하지 않았다.

증거: `evidence/rotation-ik-before.json`, `rotation-ik-after.json`, `rotation-ik-step-response.json`. before의 `world_x/y/z`라는 진단 라벨은 실제로 base-frame 축을 뜻한다. after 도구에서는 `base_x/y/z`로 바로잡았다. 측정 자세·source frame은 두 버전에서 동일하다.

## 재검증

ROS/Pinocchio가 준비된 mock 컨테이너에서 패키지를 빌드하고 새 install을 source한 뒤 실행한다. 첫 명령은 다른 graph와 분리된 자체 IK 프로세스만 생성한다.

```bash
python3 /workspace/tools/check_rotation.py --output /tmp/rotation-results.json
```

기본 RViz/domain 73에 합성 시험 입력을 보내지 않는다. native 테스트의 URDF/SRDF는 현재 `build_model()`로 생성해야 한다. 오래된 `evidence/model.*`는 과거 모델일 수 있으므로 최신 검사 입력으로 재사용하지 않는다.
