# RViz 공 이동의 위치 우선 IK — 2026-11-12

> 현재 설정: 사용자 요청으로 위치 우선 IK를 비활성화했다. 양팔 `rviz_position_priority=false`, `position_only_ik=false`, RViz `MoveIt_Allow_Approximate_IK=false`로 복원했다. 공 이동은 기존 손끝 방향을 유지하며, 회전 고리로 명시적으로 방향을 조절할 수 있다. 아래 내용은 시험 당시 구현 기록이다. 관절 각도 범위는 유지한다.

공을 이동할 때는 지정 위치를 우선하고, 그 위치에 도달하는 데 필요한 손목 방향 변화는 허용한다. 회전 고리처럼 현재 TCP 위치를 유지하는 요청은 기존 Pinocchio 회전 계산을 사용한다. 이 설정은 플래닝 RViz에만 전달한다.

## 원인과 변경

이전 `grasp-search.rviz`는 `MoveIt_Allow_Approximate_IK: false`였다. 위치와 방향을 모두 만족하는 해가 없으면 마커가 가리킨 위치에 로봇 목표가 따라오지 않았다. 기존 Pinocchio approximate 모드도 회전 오차가 초기보다 커지는 후보를 거절하므로, 방향 변화가 필요한 이동에는 충분하지 않았다.

현재 구현은 새 위치가 seed TCP에서 0.1mm보다 멀고, RViz 전용 옵션이 켜졌으며, approximate 요청이고 consistency limits가 없는 경우에만 **공식 MoveIt KDL의 position-only IK**로 계산한다. KDL에는 approximate=false를 전달한다. 그래야 첫 번째 부정확한 해에 멈추지 않고 다른 seed를 탐색하며, 도달할 수 없는 위치를 먼 중간 결과로 성공 처리하지 않는다. 시간 예산은 기존 요청의 남은 시간을 사용한다. KDL 공유 상태는 mutex로 보호한다.

위치 변화가 0.1mm 이내인 회전 요청, 일반 exact pose planning, consistency limits가 있는 Quest VR 요청은 기존 Pinocchio 계산을 유지한다. 관절 한계와 callback 검사는 유지한다. 마커를 드래그하는 것만으로 실물에 명령을 보내지 않으며, 실제 Plan/Execute의 충돌 검증도 유지한다. 로봇의 도달 범위 밖이거나 관절 제한 때문에 위치 자체가 불가능한 목표는 거절될 수 있다.

## 파일과 적용 범위

- `src/rebot_pinocchio_kinematics/src/plugin.cpp`: RViz 전용 요청만 공식 KDL로 위임. 기존 Pinocchio 수치 알고리즘은 보존.
- `config/rviz-ik.yaml`: 양팔 `rviz_position_priority=true`, `position_only_ik=true`. MoveGroup이나 Quest에 이 파일을 주지 않는다.
- `config/grasp-search.rviz`: `MoveIt_Allow_Approximate_IK=true`. UI에서 Allow Approx IK Solutions를 끄면 기존 full-pose 조건으로 돌아간다.
- `tools/physical_planning.launch.py`, `tools/grasp_search_cli.py`: 최초 창 시작과 나중에 창 다시 열기 모두 RViz에만 위 설정 파일을 전달.
- `src/rebot_pinocchio_kinematics/package.xml`: 공식 KDL이 포함된 `moveit_kinematics` 런타임 의존성 명시.

## 검증

실물 graph와 분리된 ROS domain 182에서 최신 양팔·45° 받침대 모델을 사용했다. 양팔 각각 5개 FK로 생성한 도달 가능한 목표의 위치를 주되 기존 방향을 유지하도록 입력했다. 기존 solver가 한 시험에서 약 484mm 위치 오차를 남기는 현상을 재현했다. 최종 KDL 위임 경로는 10개 위치 목표 모두 0.1mm 이내의 **모델 FK 수치 오차**로 도달했다. 이는 실제 로봇의 위치 정확도 측정이 아니다.

같은 native 시험에서 관절 제한, 거절 callback, 양팔 회전 고리의 TCP 유지, exact 요청의 위치·방향 유지, 도달 불가 목표 거절을 확인했다. 관련 모델/MoveIt 설정 Python 테스트 7개도 통과했다. 시험 실행 파일은 `check_drag_ik`이며 URDF/SRDF 두 경로를 받는다. `--kdl`을 마지막에 붙이면 공식 KDL 위치 전용 기준 경로를 비교할 수 있다.

## 참고

- [MoveIt 공식 Position Only IK 설정](https://moveit.picknik.ai/main/doc/examples/kinematics_configuration/kinematics_configuration_tutorial.html#position-only-ik): KDL의 `position_only_ik` 옵션.
- [사용 중 MoveIt 2.12.4 KDL 구현](https://github.com/moveit/moveit2/blob/2.12.4/moveit_kinematics/kdl_kinematics_plugin/src/kdl_kinematics_plugin.cpp): 위치 전용 계산, 시간 예산 및 seed 재시도. 이 구현을 pluginlib로 호출하며 복제하지 않는다.

실행 적용: RViz에서 양팔 위치 우선 옵션 true와 KDL/Pinocchio 초기화를 확인했다. MoveGroup의 양팔 `position_only_ik`는 false로 유지됨을 조회했다. 실제 motor owner PID 803149는 교체하지 않았다. 상태 조회에서 오른팔 motor 2 fault 18이 확인되어 실물 실행 성공으로 보고하지 않는다. 이 작업에서는 실물 이동, 토크 OFF, 오류 리셋을 실행하지 않았다. 증거는 작업공간 `work/rviz-position-ik-20261112/`에 보관했다.
