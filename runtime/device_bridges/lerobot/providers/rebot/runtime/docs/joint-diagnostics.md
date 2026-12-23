# Star Arm · VR · MoveIt 관절 진단

2026-11-28 실행 소스에서 양팔의 `shoulder_lift`는 ROS의 `left_joint2`, `right_joint2`에 각각 대응한다. 리더의 공개 목표 −180°는 직접 연결한 RS 팔로워의 모터 좌표 +180°에 해당한다. 양팔 J2의 소프트웨어 명령 범위는 직접 텔레옵과 VR·MoveIt에서 모두 모터 좌표 0~200°다.

| 경로 | 좌표와 단위 | 어깨 범위 |
|---|---|---|
| Star Arm 리더 출력 | 연속 서보각에 방향 −1 적용, 공개 ° | −200 ~ +1° |
| 직접 LeRobot RS 팔로워 | 공개 ° → 부호 반전 → 모터 rad | 공개 −200 ~ 0°, 모터 0 ~ +200° |
| VR 출력 가드 및 생성 MoveIt 모델 | 모터와 같은 부호, rad | 0 ~ +200° |
| 11월 12일 저장한 ROS 파라미터 | 당시 `move_group`과 `grasp_search_rviz`의 모델 | 양팔 모두 0 ~ +170° |

## 저장 자료로 확인

실제 VR 작업공간 또는 배포본의 `vr-moveit/`에서 실행한다. 기본 출력은 현재 Python 환경의 Star Arm 및 RS 기본 설정, 해당 작업공간에서 생성한 모델과 출력 가드의 범위다. 아래 세 파일 옵션은 각각 독립적이다.

```bash
conda activate lerobot
python tools/joint_diagnostics.py --side right --joint shoulder_lift

# 현재 PC의 실행 작업공간에서 11월 기록을 함께 조회
python tools/joint_diagnostics.py --side right --joint shoulder_lift \
  --loaded-limits ../../work/rs-joint-limits-20261112/loaded-limits.json \
  --sink-status ../../work/rs-observer/hardware-sink-status.json \
  --rrd /tmp/rebot-star-20261126-1623.rrd
```

11월 26일 15:53:25.068 KST에 오른쪽 어깨의 저장된 `action`은 −199.70°였다. Rerun 기록 시각 기준 0.745 ms 앞의 피드백은 −172.64°였다. 두 채널 모두 138,233개 샘플이다. 이 파일에는 당시 드라이버의 제출각이 따로 없어 제한이 적용된 단계와 실제 반전 여부는 확정할 수 없다. 도구는 절댓값이 가장 큰 action 시점에서 앞선 50 ms 이내의 피드백을 찾아 표시한다. 이는 로그 시각 간격이며 센서 지연 측정치는 별도다.

## 다음 Star Arm 텔레옵에서 보기

기존 `lerobot-teleoperate` 명령에 `--display_data=true --trace_joint=right_shoulder_lift`를 지정한다. 좌우 팔의 회전 관절 6개 중 한 개를 고를 수 있다. Rerun에서 `observation.trace.right_shoulder_lift.*`를 열면 다음 값이 같은 제어 반복에서 나온다.

| 채널 | 의미 |
|---|---|
| `servo_raw_deg`, `servo_unwrapped_deg` | 리더 UART 원시각과 회전 경계를 연결한 연속각 |
| `leader_fresh` | 1이면 이번 읽기 성공, 0이면 직전 유효 샘플을 재사용 |
| `leader_unclipped_deg`, `leader_deg` | 방향 적용 후의 리더각과 리더 자체 범위를 적용해 내보낸 공개각 |
| `startup`, `requested_deg` | 시작 보간 활성 여부와 보간·프로세서 적용 후 팔로워에 넘긴 각도 |
| `follower_min_deg`, `follower_max_deg` | 선택한 팔의 실행 설정에서 읽은 공개 좌표 제한 |
| `sent_deg`, `sent_native_rad` | 팔로워가 제출 후 반환한 각도와 모터 좌표 환산값. `sent_minus_requested_deg`가 0이 아니면 팔로워에서 목표가 조정됨 |
| `feedback_pre_deg` | 해당 명령을 보내기 전에 읽은 팔로워 측정값 |

## VR·MoveIt 상태

`hardware-sink-status.json`의 `last_accepted_reference_rad`는 출력 가드가 수락한 최근 참조의 J1~J6이다. 참조의 경과 시간은 `reference_age_ms`에 있다. 직접 교시나 로컬 궤적처럼 참조 경로를 우회하는 모드에서는 이 값의 의미가 달라지므로 `tracking` 및 모드와 함께 본다. `last_submitted_arm_rad`는 관절별로 마지막 제어 전송 함수가 반환한 목표다. 일부 관절만 전송된 경우 각 항목이 서로 다른 시점일 수 있다. 값이 없는 항목은 `null`이다. `raw`의 앞 여섯 값이 최신 모터 피드백이다.

현재 어깨의 기계적 끝점과 170° 이상 구간에서 부하를 건 추종 오차는 실측 과제로 남아 있다.
