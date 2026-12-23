# 모의 그리퍼 속도 수정 — 2026-10-11

트리거로 집게를 여닫는 속도가 느리다는 보고를 재현했다. `src/rebot_vr_mock/rebot_vr_mock/ros_node.py`의 `tick()`은 측정 위치에서 매번 최대0.0002m만 떨어진 목표를 생성했다. 100Hz 호출뿐 아니라20ms JointTrajectoryController 보간과 피드백 지연까지 거쳐50mm 이동에7초 이상 걸렸다. 이 고정 이동량은 Seeed 공식 설정에서 가져온 값이 아니었다.

## 변경

- 이전: `clip(goal-current, -0.0002, 0.0002)` 고정.
- 이후: 시작할 때 `robot_description_planning.joint_limits.<side>_gripper_joint1.max_velocity`를 읽고, `최대 속도 × 궤적 시간`으로 목표 이동량을 제한한다.
- 설정 출처: `src/rebot_vr_mock/config/seeed/joint_limits_rs.yaml`에 고정한 Seeed ROS2 커밋 `7506dc0fc5c2a7787dcb974d89d13f9f49d16d61`, 그리퍼 `max_velocity: 0.2`m/s.
- 발행 시간과 이동량 계산은 같은20ms를 사용한다. 이후 [팔 시간 기준 수정](arm-speed.md)에서 공통 launch 파라미터 `command_duration_s=.02`로 통합했다. 현재 그리퍼 최대 목표 이동량은0.004m다.
- 트리거0=열림,1=닫힘,0~50mm 범위, grip 해제 시HOLD는 그대로다. 팔 IK와 팔 속도는 변경하지 않는다.

URDF의 그리퍼 velocity에는10이 들어 있지만 이번 수정은 더 낮은 **공식 MoveIt 설정0.2m/s**를 사용한다. 이 prismatic joint 좌표는 한쪽 그리퍼 관절 위치이며 양쪽 손가락 사이 전체 개구폭과 구분해야 한다.

## 실제 모의 환경 측정

별도 ROS_DOMAIN_ID74에서 동일한 트리거 입력으로 양팔을 검사했다. 완료 기준은 목표 위치1mm 이내다.

| 동작 | 수정 전 | 수정 후 |
|---|---:|---:|
| 열기 | 약7.36초 | 약0.38~0.40초 |
| 닫기 | 약7.24초 | 약0.39초 |

회귀 검사는1초 이내 완료, 측정 속도가0.2m/s+5% 샘플링 허용치 이내, grip 해제 후 드리프트0.1mm 미만을 확인한다. 수정 후 최대 차분 속도는 열기0.200m/s, 닫기0.210m/s 미만이었다. 타임스탬프와 이산 제어의 영향이 있으므로 실제 속도의 엄밀한 상한이나 실물 성능 검증으로 해석하지 않는다.

검사 코드: `tools/check_gripper_speed.py`. 수정 전에는7초대 이동 시간으로 실패했고 수정 후 통과했다. 결과는 `evidence/gripper-speed-before.json`, `evidence/gripper-speed.json`에 기록한다. 이 검사는 실제 Quest와 충돌하지 않도록 테스트 domain74에서만 실행된다. 실물 모터, 파지력, 가속도 제어는 이번 변경 범위가 아니다.

## 공식 구성 정렬 후

두 손가락을 공식처럼 독립 command로 복원했고, 임의 GenericSystem dynamics override도 제거했다. 각 관절의 feedback을 검증하며 HOLD는 각자의 측정 위치를 유지한다. 네 손가락 모두 완전히 닫힌 상태에서 다시 측정해 열기·닫기 약0.5초를 확인했다. 현재 측정 파일은 이 최종 구성을 반영한다. 단일100Hz 차분 속도는 스케줄링 간격 때문에0.223m/s까지 나타났고,40ms 이상 구간 평균은0.123m/s 미만이었다. 회귀 검사는 raw peak를 숨기지 않고 기록하면서40ms 구간의0.2m/s+5% 한도를 평가한다. 이는 실물 순간 속도 보증이 아니다.
