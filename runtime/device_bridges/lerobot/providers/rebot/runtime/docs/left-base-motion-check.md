# Left base physical direction check

역사적 실측 기록: 아래 left/right는 시험 당시 이름이다. 현재 이름은 [좌우 교환](side-renaming.md)을 따른다.

2026-10-11: the user authorized a visible 30° out-and-back test and confirmed that the sweep was clear and power could be cut. Only left joint1 was enabled and commanded. The right arm and joints2–7 received position queries only. This is a standalone diagnostic, not a Quest-to-hardware bridge.

`tools/probe_left_base.py` uses MotorBridge 0.5.6. Adapter serial 002A00174346570220333833 resolves the left arm to can0; motor1 is RS-06, host0xFD. It verifies the existing native MIT mode0 without rewriting it. Positions and commands use raw motor radians, matching Seeed ROS. It does not change motor zero, persistent parameters, or the LeRobot configuration.

Gains kp50/kd3, zero desired velocity, and zero feedforward torque follow Seeed reBotArm_control_py commit 6415d43130d1e143c70dc106096a857ac5556f81, config/rebotarm_rs.yaml and actuator/rebotarm.py. The 30° distance, 3°/s command ramp, 2s hold, 2s return settling period, 5° tracking bound, 32° measured displacement bound, and 100ms feedback/loop bound are diagnostic choices, not vendor defaults. A fresh status response is required after commands; faults/timeouts stop the test. The tested motor is disabled in cleanup, without a group disable. The user remained the physical emergency-stop operator; this Python diagnostic is not a safety-rated controller.

The measured starting pose was sampled along left_arm's +30° path every2°. MoveIt's left_arm validity check returned valid at all16 samples. A whole-robot check reported a pre-existing right_link2/right_link5 contact even at0°; the right arm was stationary and excluded from the moving-group check. The model check does not prove physical clearance, and this right-arm model contact remains unresolved before a right-arm motion test.

Results (`evidence/left-base-30-probe.json`):

- 958 measured samples over24.018s.
- Maximum measured displacement:28.936° for30° demand.
- Maximum measured tracking error:1.841°.
- Return displacement from first sample:0.068°.
- No reported fault/timeout; disable acknowledged.
- The read-only observer was restarted after the test.

Physical-vs-RViz direction agreement still requires the user's visual confirmation. The model predicts positive joint1 as clockwise viewed from above. Do not infer confirmed physical direction solely from encoder data.

`src/rebot_vr_mock/rebot_vr_mock/base_probe.py` contains the bounded trajectory and feedback guards; `tests/test_base_probe.py` checks return, rate, and rejection of stale/faulted/out-of-range readings. Host test run:67 passed,6 skipped (optional dependencies). The executable deliberately requires `--execute-left-30-return`; its path-check snapshot location is specific to this workspace. Do not invoke it as a generic launch task or unattended test.

## 배치 교환 후 양팔 확인

사용자가 모델의 물리 팔별 설치 위치 교환을 지정한 뒤 `left-base-30-probe-swapped.json`으로 can0 왕복을 재검사했다. 이어 `right-base-30-probe.json`에서 can1만 같은 시험을 실행했고, 사용자가 “잘 맞음”으로 실물과 모델의 대응을 확인했다. can1의 최대 실측 이동29.546°, 복귀 잔차0.537°이며 시험 종료 후 모터 disable 응답을 받았다.

right_link2/right_link5의 홈 접촉을 전체 접촉점으로 다시 분석했다. 앞서 서비스가 반환한 첫 접촉 깊이0.014mm와 달리, 전체 접촉의 최대 깊이는 약1.180mm였다. 공식 collision geometry를 바꾸지 않은 별도 로컬 PlanningScene에서 전체 로봇의 접촉을 최대10000개까지 수집하고 베이스0~30°를1° 간격으로 검사했다. 기존 두 링크 접촉만 존재했고 최대 겹침 깊이도 모든 표본에서 동일했다. 베이스 회전은 두 링크를 함께 강체 회전시키므로 내부 상대 배치가 변하지 않는다. 이 사실을 해당 베이스 시험에만 적용했으며, 다른 관절 움직임에 대한 충돌 면제나 공식 SRDF 수정은 하지 않았다. 근거: `evidence/right-base-all-contacts.txt`.

시험 도구는 명시적인 `--execute-left-30-return` 또는 `--execute-right-30-return` 중 하나만 받도록 확장했다. 경로명 `probe_left_base.py`는 기존 호출 호환성을 위해 유지한다.
