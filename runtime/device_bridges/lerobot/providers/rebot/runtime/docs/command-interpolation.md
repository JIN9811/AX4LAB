# 최종 모터 전송각 보간 — linear / quadratic

## 기준 코드와 적용 위치

보간 추가 전 `fecc9fc` 트리를 기준으로 구현했다. 로컬 `242bef8`은 그 트리와 같으며, 이전 보간 구현 `769bde7`을 복원해서 확장한 것이 아니다.

참고 코드는 [JIN9811/joint-linear-interpolation](https://github.com/JIN9811/joint-linear-interpolation/tree/1640943ce7035ae07e99174f55ee43afe953367d), 고정 revision `1640943ce7035ae07e99174f55ee43afe953367d`의 `LinearInterpolator`다. **첫 목표는 마지막 실제 전송각에서 시작**한다. 진행 중 새 목표가 오면 기존 구간을 현재 시각까지 계산한 값을 이번 tick에 전송하고, 그 전송값에서 새 구간을 시작한다. 미래 시점으로 외삽하지 않는다. 원본은 linear만 제공하며 quadratic은 아래 정의로 추가했다. MIT 출처 고지는 `vendor/licenses/joint-linear-interpolation.txt`에 있다.

```text
기존 Quest → 상대 좌표 변환 → Placo IK → JTC 최종 관절각
  → 기존 LeRobot get_action/send_action → /lerobot/targets
  → 기존 허용·신선도 검사 → Python 각도 보간 → 기존 MIT 전송 (목표 100Hz)
```

원본의 `LinearTransmit`는 `bus.sync_write("Goal_Position", ...)`를 감싸고 별도 송신 스레드를 만든다. 현재 RS 경로는 기존 CAN owner가 `send_mit(...)`를 호출하므로 **보간 계산만 이식**했다. 추가 CAN 연결·송신 스레드·ROS 설정 서비스는 만들지 않는다.

## 옵션과 계산

| 옵션 | 값 / 의미 |
|---|---|
| `--robot.command_interpolation` | `none`(기본), `linear`, `quadratic` |
| `--robot.command_interpolation_duration_s` | 한 구간 시간(초), 기본 `1/30`. 유한한 양수 |
| `--fps=30` | 기존 LeRobot 목표 전달 주기. 보간 출력 주기와 별개 |

기존 100Hz 송신 루프를 그대로 사용한다. 30Hz 입력에는 `0.0333333333`, 60Hz 입력에는 `0.0166666667`을 지정한다. `--fps`를 자동 추론하지 않는다. 기본 전체 구문과 `rebot-vr start`는 `none`이므로 보간을 명시적으로 선택해야 한다.

마지막 실제 전송각을 `q0`, 새 최종 목표각을 `q1`, 진행률을 `t = clamp(경과시간 / 구간시간, 0, 1)`로 둔다. 모든 관절에 같은 진행률을 적용한다.

| 모드 | 출력각 | 0° → 8° 구간의 25%, 50%, 75%, 100% 시점 |
|---|---|---|
| `none` | 기존처럼 `q1` 즉시 전달 | 8°, 8°, 8°, 8° |
| `linear` | `q0 + t × (q1 − q0)` | 2°, 4°, 6°, 8° |
| `quadratic` | `q0 + t² × (q1 − q0)` | 0.5°, 2°, 4.5°, 8° |

여기서 quadratic은 **두 끝점 사이 진행률을 제곱하는 ease-in**이다. 과거 세 목표를 통과하는 2차 외삽, IK 변경, 가속도 제한기가 아니다. 천천히 시작하고 구간 끝으로 갈수록 빨라지며, 같은 구간 시간에서 끝부분 기울기는 linear의 약 두 배다. 부드러운 정지나 연속 속도·가속도를 보장하지 않는다.

새 목표를 처음 처리하는 송신 tick에서 마지막 전송각을 출발점으로 잡고, 이후 tick마다 경과시간으로 중간각을 계산한다. 도중에 새 목표가 오면 먼저 기존 구간의 현재 중간각을 이번 tick의 전송값으로 선택하고, 그 값에서 새 구간으로 대체한다. 새 목표를 받는 tick에도 기존 구간의 경과분을 버리지 않는다. 오래된 목표를 큐로 모아 나중에 따라가지 않는다. 목표각이 동일한 반복 메시지는 구간을 다시 시작하지 않는다. 끝점에 도달하면 기존 모터 루프가 같은 목표를 유지한다. 두 끝점 밖으로 외삽하지 않으며 관절 순서·부호·단위를 변경하지 않는다.

## 변경 파일과 전후 차이

| 경로 | 변경 전 → 변경 후 |
|---|---|
| `src/rebot_vr_mock/rebot_vr_mock/joint_interpolation.py` | 계산 모듈 추가. 마지막 전송각/목표각/시간만 입력받아 linear 또는 quadratic 중간각 반환 |
| `tools/hardware_sink.py` | 허용된 `goal[:6]`을 즉시 전송 → `none`이면 동일, 선택 모드에서는 양팔 joint1~6만 계산 후 같은 `HoldSession.tick`에 전달 |
| `lerobot_plugin/lerobot_teleoperator_quest3/devices.py` | LeRobot RobotConfig에 두 옵션 추가. 장치 연결 전 검증·세션 설정 |
| `lerobot_plugin/lerobot_teleoperator_quest3/runtime.py` | 기존 `_prepare-lerobot` 실행 인자에 선택값 전달. `finish_connect()`와 기존 동기화 → 토크 ON → 활성화 순서 유지 |
| `tools/physical.py` | 기존 모터 프로세스를 만드는 명령에 두 인자 전달. 프로세스/토크 수명 정책 유지 |

로컬 적용 소스는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`이고 `lerobot` Conda 환경의 editable 플러그인이 이를 참조한다. 보관용 저장소는 `rebot-b601-rs-setup/vr-moveit/`이다. CLI 지원 대상은 현재 `rebot_vr`이며, 독립 계산 모듈은 다른 전송 경로에서도 사용할 수 있다. 모든 stock LeRobot 로봇 타입에 옵션을 추가한 것은 아니다.

## 유지하는 동작

- VR 좌표계, 양팔 이름, 축 방향, IK, 로봇 모델, 기존 관절 제한/게인은 그대로다. 집게는 기존 별도 제어를 사용한다.
- 그립 해제 시 진행 중 보간을 버리고 기존 정책대로 마지막 전송각을 HOLD한다. 명시적 HOLD·입력 만료·오류는 기존 실측 HOLD로 처리한다. 자동 토크 OFF를 추가하지 않는다.
- 카메라·관측·LeRobot action 값은 바꾸지 않는다. `/hardware/accepted_targets`는 실제 선택된 중간 목표를 보여준다. RViz는 기존 실측 TF 표시를 사용한다.
- 초기 자세 동기화와 활성화 RPC는 변경하지 않았다. 옵션은 기존 프로세스의 시작 인자로 전달하며 실행 도중 변경하지 않는다.

보간은 한 입력 주기 정도의 추종 지연을 추가할 수 있다. 관절각을 나누는 기능이므로 Cartesian 손끝 경로·동작 시점의 완전한 일치를 보장하지 않는다. 현재 ROS/CAN 전송 루프의 100Hz는 목표 주파수다.

## 확인 범위

순수 계산 시험과 가짜 CAN을 사용하는 실제 `MotorSink` 시험으로 모드별 전송값, 마지막 실제 전송각에서의 재시작, 끝점 범위, 좌우 독립, 그립 해제 및 stale 입력의 HOLD를 확인한다. LeRobot CLI → 세션 → 기존 프로세스 시작 인자 전달도 시험한다. 이번 작업에서 실물 모터·VR 세션·RViz를 시작하거나 재시작하지 않는다.

주요 시험: `tests/test_joint_transmit_interpolation.py`, `tests/test_motor_interpolation.py`, `tests/test_lerobot_plugin.py`, `tests/test_lerobot_runtime.py`, `tests/test_physical_lifecycle.py`.

2026-10-15 결과: ROS/Placo 278개 + 실제 LeRobot/영상 Conda 환경 49개, **총 327개 통과**. 기존 `hppfcl → coal` 명칭 경고 1건이 있다. 최초 ROS 환경의 영상 검사 4건(`test_flat_montage_shows_each_camera_once`, `test_actual_annex_b_packet_decodes`, `test_process_encoder_returns_real_video_and_closes_worker`, `test_native_control_and_video_over_real_tcp`)은 NumPy/OpenCV ABI 차이와 `av` 미설치로 실패했으나, 실제 영상용 Conda 환경에서 모두 통과했다. 설치된 패키지는 변경하지 않았다.

기준 `fecc9fc`와 파일/함수를 비교해 좌표 변환·IK·모델·좌우 대응·모터 게인·집게·broker 코드 및 `finish_connect()`의 동기화/토크/활성화 순서가 동일함을 확인했다. 이는 코드 및 모의 검증 결과이며 실물 추종 성능을 확인했다는 의미는 아니다.

## 2026-10-22 연속 목표 수신 시 보간 정체 수정

기존 `hardware_sink.py`는 새 목표마다 `retarget(..., now)` 직후 `sample(now)`를 호출했다.
진행률이 매번 0으로 돌아가므로 목표가 모든 송신 tick에서 바뀌면 출력이 정지할 수 있었다.
`JointInterpolator.advance()`는 기존 구간을 현재 시각까지 먼저 계산해 이번 송신값으로 반환하고,
그 값에서 새 목표 구간을 시작한다. 첫 입력·clear 이후에는 마지막 전송각을 사용한다.
`none`은 목표를 즉시 전송하고, linear/quadratic의 계산식과 구간 시간은 유지한다.
이는 속도·가속도 연속성을 보장하는 변경이 아니며 실제 송신 주파수를 올리지 않는다.

변경 범위: 보간 계산 모듈, `tools/hardware_sink.py`의 보간 호출, 해당 시험 및 이 문서.
MIT 게인·좌표계·IK·집게·토크 정책은 변경하지 않았다.
검증: 순수 계산 및 가짜 CAN을 사용하는 실제 MotorSink 시험 총 25개 통과.
100Hz/30Hz/불규칙 간격, 연속 목표 교체, 반대 방향 목표, none, HOLD를 검증했다.
실물·Quest·RViz는 실행하지 않았으며 실제 추종 개선은 미검증이다.

## 2026-10-23: 양팔 S1 감쇠 변경

실물 S1 저속 왕복에서 연속 목표각을 보내도 실측각이 정체 후 급히 따라오는 현상을 확인했다. 사용자의 최종 지정에 따라 `src/rebot_vr_mock/rebot_vr_mock/hardware_hold.py`의 `GAINS[0]`을 `(50, 3)`에서 `(50, 18)`로 변경했다. 양팔 공통 S1 설정이며 원본 Seeed 기본값과 다른 로컬 튜닝이다.

MIT 목표 속도는 기존 `0`을 유지한다. 진단에서 시험한 각도 미분 기반 속도 입력은 적용하지 않는다. Kp 50, 나머지 관절, 그리퍼 및 보간 동작은 변경하지 않는다. 이 변경은 `rebot_vr` 실물 출력 경로에 적용되며 별도의 Star Arm 네이티브 팔로워 기본값은 변경하지 않는다.

Kd 15·목표 속도 0으로 ±15°/1.5초 왕복 시험을 마쳤으며, 18은 사용자가 후속 지정한 값이다. 18에서 같은 왕복 검증을 완료했다고 해석하면 안 된다.

후속 요청으로 양팔 S1 Kd를 18에서 **0**으로 변경했다. 현재 적용값은 `(Kp, Kd) = (50, 0)`이며 목표 속도는 0이다. 감쇠 제거 비교용 설정으로, 떨림 개선이 확인된 최종 튜닝값은 아니다. 다른 관절과 그리퍼는 그대로다.

최종 요청: 감쇠 비교를 종료하고 양팔 S1을 공식 기본값 `(Kp, Kd) = (50, 3)`으로 원복했다. 현재 목표 속도는 기존 0이며, 위의 Kd 18·0 기록은 이전 실험 이력이다.
