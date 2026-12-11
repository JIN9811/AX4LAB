# OMPL 공식 Ruckig 스무딩 시험 — 적용 철회

2026-10-31 시험 후 사용자가 동작 악화를 보고해 Ruckig 적용을 철회했다. 현재 런처는 기존 TOTG만 사용하며 아래는 시험 기록이다. 기존 OMPL/RRTConnect, `both_arms`, JTC→MIT 실행, 중력보상, MIT 게인, 모터 속도 입력, 33.3ms 최종 선형 보간은 유지한다. VR/LeRobot 공용 설정 및 그리퍼 한도는 변경하지 않는다.

`src/rebot_vr_mock/rebot_vr_mock/planning_smoothing.py`의 `smooth_ompl()`을 `tools/physical_planning.launch.py`에서 적용한다. 처리 순서:

1. AddTimeOptimalParameterization (기존 TOTG)
2. AddRuckigTrajectorySmoothing (추가)
3. HomeContactValidation (기존 접힌 자세 접촉 검사)
4. ValidateSolution (기존 충돌/유효성 검사)
5. DisplayMotionPath

양팔 12개 관절에 `has_jerk_limits: true`, `max_jerk: 5.0` rad/s³를 지정했다. **제조사가 제공한 한도가 아니라 초기 시험값**이다. 기존 관절 속도 2.5rad/s, 가속도 1rad/s²와 RViz 배율 0.5는 유지한다. 해당 값이 실제 모터 목표의 저크를 보장한다는 뜻은 아니다.

## 검증과 한계

실물 도메인 73과 분리된 도메인 89에서 현재 측정 자세를 복사하여 왼팔, 오른팔, 양팔 통합 계획을 검사했다. 기존 TOTG와 Ruckig 추가 구성을 각각 요청해 모두 성공했으며, 스무딩 이후 기존 충돌 검사가 실행됐다. CAN 또는 trajectory execution 호출은 하지 않았다.

S1 +0.05rad 시험에서 양팔 통합 계획의 시간은 기존 약 0.632456초, 추가 후 약 0.632597초로 차이가 매우 작았다. 저장된 waypoint 가속도의 차분으로 계산한 최대 변화율도 양쪽 모두 약 10rad/s³였다. 독립 OMPL 요청이므로 완전히 동일한 경로를 고정한 비교는 아니며, 이 결과로 개선 또는 5rad/s³ 준수를 주장하지 않는다.

설치된 MoveIt 2.12.4의 공식 Ruckig 어댑터 호출은 로그로 확인했다. 해당 버전의 `runRuckig()` 구현은 성공 구간의 내부 Ruckig 샘플을 모두 출력 trajectory로 교체하지 않는다. 따라서 이 설정 추가만으로 JTC가 실제로 보간하는 구간 전체의 저크 제한이 성립한다고 볼 수 없다. 이번 구성은 공식 어댑터의 실제 체감 효과를 평가하기 위한 시험이며, 움직임이 더 부드러워졌다는 실물 검증은 아직 없다. 전송 중단이나 추종 오차를 고친 변경도 아니다.

격리된 테스트 move_group의 종료 시 기존과 같은 ROS 소멸자 segmentation fault가 관찰됐다. 계획 생성 성공과 종료 오류를 구분한다.

사용법은 기존과 동일하다. Pipeline은 `ompl`, 그룹은 `both_arms` 또는 단일 팔을 선택하고 Plan 확인 후 Execute한다. 재시작은 `rebot-planning restart`로 수행한다. 스무딩만 철회하려면 런처에서 `smooth_ompl()` 호출을 제거하고 동일한 HOLD 보존 재시작을 한다.

공식 문서: https://moveit.picknik.ai/main/doc/examples/time_parameterization/time_parameterization_tutorial.html
설치 버전 구현: https://github.com/moveit/moveit2/blob/2.12.4/moveit_core/trajectory_processing/src/ruckig_traj_smoothing.cpp
