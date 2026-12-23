# B601-RS 양팔 Quest 3 텔레옵 설계안

작성일: 2026-10-09. 상태: 검토용 설계. 설치·실기 구동·코드 변경은 수행하지 않았다.

## 목표와 범위

Quest 3 컨트롤러로 B601-RS 두 팔을 실시간 조작한다. ROS2/MoveIt2를 중심으로 자동 경로 계획, LeRobot 기록, 시뮬레이터를 연결할 수 있는 제어 인터페이스를 만든다. 첫 완성 범위는 RViz 검증, 한 팔 실기, 양팔 실기, 기존 RGB-D 카메라 3대와 함께 기록하는 단계까지다. Isaac Sim/Lab, 깊이 기반 동적 장애물, 양팔로 한 물체를 강체처럼 함께 운반하는 제약 IK는 후속 단계다.

## 확인한 현재 상태

- 호스트: Ubuntu 24.04.4, aarch64. `/opt/ros/jazzy/setup.bash`와 `bin/ros2`가 존재한다. 현재 셸에는 ROS가 source되지 않았다. 표준 설치 위치와 dpkg 조회에서 MoveIt·controller_manager·RViz 패키지는 확인되지 않았다. 다른 overlay 설치 여부는 실행 전 환경 감사에서 확인한다.
- 기존 LeRobot: `/home/jin/rebot_lerobot/lerobot-main`. RealSense 카메라 2개 파일 수정과 관련 테스트 2개가 미커밋 상태다. 별도 변경으로 취급한다.
- 사용자 제공 매핑: 왼팔 can0, 오른팔 can1. 실기 시작 전 어댑터 USB 고유 식별자와 실제 인터페이스 대응을 다시 조회한다.
- Seeed ROS2 참조 체크아웃: `work/seeed-ros2-vr-review`, commit `7506dc0fc5c2a7787dcb974d89d13f9f49d16d61`.
- Seeed RS 모델과 MoveIt 설정은 재사용 가능하다. `rebotarm_rs.ros2_control.xacro`의 하드웨어는 `mock_components/GenericSystem`이다. 실기 ROS 드라이버는 별도 Python SDK 기반이다.
- 실기 드라이버에는 개별 관절 MIT/pos_vel 입력이 있으나, 이를 그대로 Servo 전체 관절 스트림으로 볼 수 없다. 궤적 실행과 저수준 명령 사이의 상태 전환 및 중재도 존재한다.
- 기존 LeRobot RS 집게 힘 제한은 해당 LeRobot 구현에 있다. Seeed ROS 드라이버로 전환한다고 같은 동작이 자동으로 유지되지 않는다.

## 선택한 접근과 대안

권장: MoveIt Servo + ros2_control 표준 컨트롤러 + 토픽 기반 하드웨어 인터페이스 + 단일 CAN 소유 드라이버. Seeed 모델·SDK를 재사용하고, 전체 관절 명령·감시·집게 제어를 담당하는 얇은 어댑터를 추가한다. SDK 호환성은 최초 실기 이전 검증 항목이다.

대안 1: Servo 출력을 Seeed 개별 MIT 토픽으로 직접 분배. 초기 연결은 짧지만 명령 일관성, 감시, 궤적 실행과의 통합을 따로 처리해야 하므로 기본안으로 선택하지 않는다.

대안 2: SocketCAN을 직접 소유하는 C++ ros2_control 하드웨어 플러그인. 장기적으로 통신 경로를 단순화할 수 있지만 초기 모터 프로토콜·집게 제어 재구현이 커진다. 토픽 어댑터 지연 측정 결과가 목표를 충족하지 못할 때 별도 설계한다.

## 데이터와 명령 흐름

Quest 앱 → 입력 정규화 → 좌우 클러치·상대 목표 → 좌우 MoveIt Servo → 명령 중재기 → 좌우 JointTrajectoryController → 토픽 하드웨어 → 단일 실기 드라이버 → CAN.

자동 계획은 move_group에서 같은 컨트롤러로 연결하되 Servo와 동시 명령을 금지한다. 상태는 실기 드라이버 → 하드웨어 state → joint_state_broadcaster → robot_state_publisher와 planning scene으로 돌아온다. 카메라 수신·저장·영상 전송은 제어 루프와 다른 프로세스에서 수행한다.

ROS2 토픽 기반 하드웨어는 공식 `joint_state_topic_hardware_interface/JointStateTopicSystem`을 우선 검증한다. 정지 중에도 감시 신호가 유지되도록 command threshold=-1을 검토한다. 컨트롤러가 같은 명령을 계속 재발행하는 경우를 입력 정상으로 오인하지 않도록, VR 입력 freshness와 하드웨어 명령 freshness를 별도로 감시한다.

Quest 입력 후보는 Quest2ROS2의 Quest 앱/ROS–TCP 수신부다. 참고 환경은 Humble이므로 Jazzy 메시지와 빌드 호환성을 팔 연결 전에 검사한다. 입력 인터페이스는 PoseStamped, 버튼/트리거, tracking-valid, 수신 단조시각, source timestamp/sequence로 고정한다. 소스 앱이 유효성·sequence를 제공하지 않으면 추가해야 한다. 호환성 실패 시 WebXR 입력으로 교체하되 이후 제어 계층은 유지한다.

## 좌표·관절·집게 계약

- ROS 내부 단위: m, rad, rad/s. quaternion 순서 xyzw. 관절 이름으로 재정렬하며 배열 순서를 가정하지 않는다.
- `world` 아래 양팔 고정 베이스, `left_*`/`right_*` 링크·관절, 좌우 TCP. 실제 설치 위치·회전과 TCP 오프셋은 측정한다. 임의 값을 실제 충돌 검사에 사용하지 않는다.
- 양팔 12개 팔 관절을 한 URDF/SRDF와 공유 planning scene에 포함한다. 팔별 Servo를 구성하되 둘 중 충돌/상태 이상이 있으면 초기 버전은 양팔 모두 pause한다.
- 독립 Servo 두 개는 양팔 협업 경로 최적화와 같지 않다. 공통 물체를 잡는 상대 자세 제약은 별도 후속 기능이다.
- ROS 모델 관절 ↔ SDK motor joint의 부호·영점·단위를 한 매핑 계층에서 변환한다. LeRobot calibration을 검증 없이 ROS에 복사하지 않는다.
- 각 집게는 실제 모터 1개를 구동한다. 모델의 반대편 손가락은 mimic 상태이며 별도 모터 명령을 보내지 않는다.
- 기존 LeRobot 집게의 이동/유지 토크 제한 알고리즘과 설정을 확인한 뒤 ROS 드라이버에 명시적으로 이식하고 동등성을 시험한다. 새 gains를 임의로 지정하지 않는다.
- 기존 기록 형식이 degree이면 exporter에서만 rad→degree와 이름 매핑을 적용하고 메타데이터에 기록한다.

## 조작과 제어 모드

양쪽 grip은 각 팔 클러치다. 누르는 순간 컨트롤러 원점과 실제 로봇 TCP를 다시 잡고 상대 위치·방향을 적용한다. release 시 감속 후 hold하며 재engage 때 목표가 튀지 않아야 한다. trigger는 집게 개폐 목표다.

초기 모드: DISARMED, HOLD, TELEOP, PLAN, FAULT. 초기화·재연결·추적 복구 뒤 자동으로 TELEOP에 복귀하지 않는다. 모드 변경은 기존 궤적 취소, 정지 확인, 새 원점 설정 후 진행한다. FAULT는 명시적 reset과 유효한 상태 확인 후 해제한다.

Servo 목표가 계속 낡은 상태로 재발행되지 않도록 입력 원본 시각과 추적 상태를 검사한다. 하드웨어 드라이버도 독립적으로 명령·피드백 freshness를 확인한다. 오래된 상태를 새 timestamp로 다시 포장하지 않는다.

## 최초 검증용 수치

아래는 측정 전 설계값이며 안전 인증값이나 실측 성능이 아니다.

- Servo·controller_manager·목표 명령: 100 Hz 목표. 실제 CAN 피드백 fresh rate와 부하 측정 후 유지 가능 여부 결정.
- 기록·카메라: 기존 30 Hz. 헤드셋 입력은 실제 수신 속도를 측정한다.
- 초기 Cartesian 속도 상한: 0.05 m/s, 각속도 0.3 rad/s. 관절 속도·가속도 상한은 제조사 모델과 현재 실기 값을 대조해 더 보수적인 값을 사용한다.
- 입력 age >150 ms: TELEOP pause/hold. 새 hardware command 없음 >100 ms: hold/fault. 실제 motor feedback age >100 ms: FAULT. 타이머 주기에 따른 반응 오차를 로그에 포함한다.
- tracking loss·NaN·불완전 joint state·역순 메시지·실기/모의 데이터 혼입은 즉시 거부한다.
- feedback가 정상인 입력 단절은 감속/hold한다. feedback 상실 시 측정 위치 기반 hold가 가능하다고 가정하지 않는다. 드라이버의 fault stop과 물리적 정지 절차를 실기 연결 전 확정한다. 구동 토크 해제 시 중력 낙하도 고려한다.
- 전체 프로세스 정지/OS 정지까지 소프트웨어 watchdog이 해결한다고 가정하지 않는다. SDK/모터 자체 timeout과 물리 정지 수단을 별도 확인한다.

## 합격 기준

모의 하드웨어: 단위·부호·클러치·관절 제한·모드 중재·tracking loss·timestamp 오류 테스트 통과, 한 CAN 장치에 명령 소유자 하나.

한 팔: RViz와 실제 관절/방향 일치, 제한된 작업 영역에서 위치와 방향 조작, release와 입력 중단 시 지정된 정지 동작, 집게 제어 동등성 확인.

양팔: 공유 모델에서 서로 접근할 때 pause 동작을 모의 환경으로 먼저 검증. 실제 팔을 충돌시키는 시험은 하지 않는다. 이후 양팔 30분, 마지막에는 카메라 3대 포함 30분 운용으로 command age, state age, loop 주기, CAN 오류, 정지 이벤트, 카메라 stale을 기록한다. VR pause 이후 하드웨어 목표가 계속 진행하지 않는 것을 확인한다.

데이터: 실제 관측, 중재/제한 적용 후 명령, 카메라별 acquisition timestamp와 validity를 기록한다. 누락 영상을 현재 프레임으로 위장하지 않는다. 정상적인 clutch hold와 장애 구간을 구분한다. 저장된 짧은 에피소드를 재로딩하고 joint order·단위·시간 정렬을 검증한다.

## 근거

- https://wiki.seeedstudio.com/rebot_arm_b601_rs_ros2_integration/
- https://github.com/Seeed-Projects/reBotArmController_ROS2
- https://moveit.picknik.ai/main/doc/examples/realtime_servo/realtime_servo_tutorial.html (main 문서는 설치 Jazzy 버전과 API를 대조해야 함)
- https://control.ros.org/jazzy/doc/topic_based_hardware_interfaces/doc/index.html
- https://control.ros.org/jazzy/doc/ros2_controllers/joint_trajectory_controller/doc/userdoc.html
- https://github.com/Taokt/Quest2ROS2
