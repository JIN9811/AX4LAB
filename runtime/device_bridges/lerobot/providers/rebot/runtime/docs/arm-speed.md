# 팔 속도 제한의 시간 기준 수정

2026-10-11. 공식 arm `max_velocity=1.0rad/s`는 유지했지만 기존 bridge가10ms 이동량(.01rad)을20ms 궤적으로 실행하게 만들어, 공식 최대 속도보다 추가로 느려지는 문제가 있었다.

`src/rebot_pinocchio_kinematics/src/pose_bridge.cpp`의 consistency 범위를 `max_velocity × command_duration_s`로 변경했다. `src/rebot_vr_mock/launch/mock.launch.py`가 `command_duration_s=.02`를 IK와 supervisor에 함께 전달한다. `ros_node.py`의 JTC 시간과 그리퍼 이동량도 같은 파라미터를 사용한다. 반복 주기는100Hz, 실행 시간은20ms이며 서로 다른 개념이다.

모의 원점에서 joint2=.1rad/joint3=.2rad에 해당하는 TCP 목표로 바꿨을 때 목표2mm/회전.02rad 이내 도달이 약.773초에서.414초로 줄었다. 이어 Seeed IK 수렴 기준과1:1 입력을 반영한 최종 결과는 `evidence/arm-speed.json`에 기록한다. 이 수치는 특정 목표의 모의 추종 시간이며 모든 관절의 최대 속도 또는 사람의 체감 지연을 보장하지 않는다.

20ms 궤적 시간 자체는 Seeed VR 기본값이 아니다. Seeed에는 이 양팔 Quest 연결의 공식 설정이 없으므로 최소 연결 코드의 시간 기준으로 남긴다. 실제 관절 위치 한계는 URDF, 최대 속도와 가속도 값은 공식 MoveIt YAML에서 가져온다. IK의 seed 기준 이동량 제한은 지연/반전 상황의 실제 속도나 가속도를 엄밀하게 제한하는 실행 제어기와 같지 않다.

## 2026-10-13: 사용자 요청으로 2.5 rad/s 적용

`src/rebot_vr_mock/config/seeed/joint_limits_rs.yaml`의 joint1~6 `max_velocity`를 1.0에서 2.5 rad/s(약 143.2°/s)로 변경했다. `load_moveit_config`가 양팔에 같은 값을 적용하고 Placo가 시작 시 읽는다. 20 ms 기준 목표 변화량 상한은 0.02에서 0.05 rad로 증가한다. 이는 IK 목표 생성 제한이며 실측 모터 속도를 보장하는 값은 아니다. 그리퍼 속도, 가속도 설정, MIT 게인과 토크 설정은 변경하지 않았다. 이전 문단의 1 rad/s는 당시 설정을 설명한다.
