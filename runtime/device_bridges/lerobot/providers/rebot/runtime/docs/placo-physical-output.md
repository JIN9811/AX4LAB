# Placo VR 최종 관절 출력과 실물 연결 — 2026-10-12

**2026-10-14 현재 경로:** [정식 LeRobot 연결](lerobot-vr-integration.md)을 통해 최종 JTC 관절값을 보낸다. 아래 직접 출력 설명은 개발 이력이며, 현재 owner는 `/lerobot/targets`만 구독한다. `start`는 카메라까지 시작하고 `stop`은 native 세션 종료/HOLD, 토크는 유지한다.

2026-10-13 이름 v2 적용 사항은 [좌우 교환](side-renaming.md)을 따른다. 아래 과거 실측·evidence의 left/right는 시험 당시 이름이다.

사용자가 확인한 공통 world 좌표, Quest 좌우 매핑, Placo 위치:회전 가중치 1000:1은 그대로 유지했다. `rebot-vr-physical` 컨테이너와 기존 단일 `tools/hardware_sink.py`가 ROS domain73에서 연결된다. 이전 domain174 `rebot-vr-axis-mock`은 정지했다.

```text
Quest → SDK bridge → VR supervisor → Placo → 기존 가상 JTC
  → /joint_states → 단일 hardware_sink → RS 모터

RS 실측 → /hardware/joint_states → measured_robot_state_publisher
  → /measured/tf, /measured/tf_static → RViz
```

**RViz는 실제 엔코더를 표시한다.** 내부 IK/JTC의 기준 상태는 기존 가상 목표 경로이며, 이번 연결이 실측 관절 피드백 기반의 IK 폐루프로 바뀐 것은 아니다. 입력·IK 경로를 유지하고 마지막 모터 출력을 붙이라는 요청에 따른 구성이다. 실물의 추종 오차가 없어졌거나 충돌 회피가 추가됐다는 뜻이 아니다.

## 연결 시 시작 자세

**2026-10-15 보완:** 아래 파일 기반 초기화는 그래프를 처음 띄울 때의 처리다. 이제 실행 중인 그래프를 재사용하는 경우도 공통 `Robot.connect()`에서 실측으로 JTC·대기 목표를 다시 맞춘다. [실행 중인 제어기 동기화](session-pose-sync.md)를 따른다.

`mock.launch.py`의 `measured_display:=true`와 `measured_start_file:=/runtime-state/hardware-sink-status.json`을 사용한다. OFF 상태의 최신 실측으로 가상 JTC 초기값을 잡는다. 파일이 2초보다 오래됐거나 오류/활성 세션이 있으면 시작을 거부한다. 양팔 전체 관절값이 필요하다.

`model.py:seed_mock_from_measured`는 공식 명령 범위에서 조금 벗어난 초기 측정값을 **가상 명령 상태에만** 투영하며 차이를 출력한다. 1도 넘는 투영은 거부한다. 이번 시작에서는 left_joint2 약 +0.00814rad, right_joint2 약 +0.00213rad의 투영이 있었고 초기 실측과 가상 팔 관절 최대 차이는 약 0.474도였다. 실측 표시와 모터 영점에는 보정값을 쓰지 않는다. 수동 ON은 가상 목표로 이동하지 않고 실제 측정 위치에서 HOLD한다.

## 함께 수정한 기존 연결 문제

| 경로 | 수정 전 | 수정 후 |
|---|---|---|
| `rs_status.py` | 모든 CAN 프레임을 상태 수신 소켓에 저장. OFF 중 계속되는 위치조회 응답도 누적 | 커널 필터로 host0xFD 대상 확장 Type2 응답만 수신. 모드·오류 비트는 필터링하지 않아 고장 응답 보존 |
| `hardware_sink.py:canonical_gripper` | 닫힌 집게의 약간 음수인 값도 modulo로 약6.2rad가 됨 | 0~270도 구간에 가장 가까운 동치 회전을 선택. −0.102rad는 그대로, −1.60rad는 +4.68rad |
| `hardware_gripper.py:start` | 측정값이 명령 범위 밖이면 현재 위치 HOLD도 거부 | 유한한 측정값으로 무점프 HOLD. 이후 새 목표의 0~270도 검사는 유지 |
| `mock.launch.py`, `physical-output.rviz` | 화면이 가상 JTC 위치만 표시 | 별도 measured TF와 실제 joint_states로 표시. 기존 가상 TF 발행자와 충돌하지 않음 |

리셋 중 CAN에서 정지 응답을 관측했지만 기존 상태 소켓은 시간 초과가 났다. 필터를 적용하고 OFF 상태에서 출력기를 재시작한 뒤 전체14개 모터의 stopped/fault-free 응답으로 리셋 완료를 확인했다. 필터와 새 소켓 생성이 함께 적용됐으므로 패킷 유실 자체를 독립 실험으로 확정한 것은 아니다.

## 현재 조작과 확인 범위

- Quest 전송 ON, 양손 grip 해제 후 X 활성화. grip을 잡고 움직인다. v2 이름에서는 왼손→left, 오른손→right다. 시리얼과 모델 mount도 함께 교환하여 실제 제어 대상은 유지한다.
- Y 또는 `rebot-vr stop`은 HOLD다. 토크 해제가 아니다.
- 수동 ON/OFF와 오류 리셋은 기존 [토크 명령](torque-commands.md)을 사용한다. OFF는 지지력을 없앤다.
- 2026-10-13부터 `rebot-vr start`가 이 구성 전체를 준비한다. 아래 시작 명령 설명을 따른다. 활성 모터 제어기를 kill하거나 이 컨테이너를 임의 복제하지 않는다.

전체 모의 테스트186개 통과. `/joint_states`, `/hardware/joint_states`, `/vr/input`, 양팔 `/ik_targets`, `/measured/tf`의 발행자가 각각 한 개임을 확인했다. 실제 TF는 조회 순간 약28ms 이내였고 수동 ON 후 양팔/집게가 오류·격리 모터 없이 HOLD했다. 3초30회 상태 표본은 `evidence/placo-physical-hold.json`에 저장했다. 그 시점 Quest 입력은 대기 중이었으므로 실제 VR 움직임 추종은 아직 확인하지 않았다. 모터 enable/reset 시 timeout이 재발하면 성공으로 간주하지 말고 상태와 CAN 응답을 확인한다.

이어 사용자의 실제 Quest 입력이 들어왔다. 추가3초 관찰에서 logical left(can0)는30회 모두 tracking이며 실측 팔 관절 변화 범위가 최대 약20.0도였다. right(can1)는 해당 구간 조작하지 않는 HOLD 상태(최대0.022도 변화)였다. fault는 전 구간 비어 있었다. `evidence/placo-physical-quest-live.json`에 기록했다. 이는 한 팔의 실제 동작 확인이며 양팔 전체 작업영역·정량 추종 오차 검증은 아니다.

## 최종 저장 상태

2026-10-12 사용자 요청으로 VR HOLD 후 양팔·집게14개 모터에 명시적 OFF를 실행했고 `both: torque OFF confirmed` 응답을 확인했다. 코드 적용 완료와 토크 ON 상태를 혼동하지 않는다. 저장 시 자동 재활성화는 차단되어 있다.


## 2026-10-13: 단일 시작 명령

```bash
rebot-vr start
```

Conda 활성화, cd, 별도 Docker/WebSocket/SDK 명령이 필요 없다. `~/.local/bin/rebot-vr`는 이 저장소의 `tools/physical.py`를 가리킨다. 기존 PC의 설치된 ROS/SDK/모터 런타임과 인증 파일을 사용한다.

### 왜 변경했는가

기존 `start`는 이전 domain75의 `hardware_vr.py`와 `rebot-rs-vr` 경로를 실행했다. 현재 `hardware_sink.py`가 살아 있으면 바로 반환했으므로, RViz 컨테이너 재시작으로 별도 입력 서버와 Quest adapter가 종료되어도 복구하지 못했다. 모터 토크가 ON이어도 `/vr/input` 발행자가 0개인 상태가 발생했다.

### 변경 경로와 전후 차이

`tools/physical.py`의 `start`를 현재 domain73 Placo 경로로 연결했다. 순서는 다음과 같다.

1. 단일 `hardware_sink.py`를 재사용한다. 없을 때만 `--drive --manual-enable`로 시작해 실측을 읽는다. 기존 owner가 있으면 새 CAN 제어기를 만들지 않는다.
2. `rebot-vr-physical`의 RViz/Placo/JTC를 재사용한다. 컨테이너가 정지/미생성 상태라면 최신 실측, 오류 없음, 토크 OFF를 확인한 뒤 시작한다. 토크 ON인 상태에서 가상 기준을 다시 만들지 않으며 자동 OFF도 하지 않는다.
3. XRoboToolkit PC 서비스를 재사용하거나 시작한다.
4. localhost:8766의 ROS 입력 서버를 재사용하거나 시작한다. 인증값은 기존 파일에서 환경변수로 전달하며 명령 출력에 표시하지 않는다.
5. ROS 상태와 관절 피드백이 실제로 준비될 때까지 기다린 뒤 Quest SDK adapter를 시작한다. 단순 포트 개방만 기다리면 `fresh mock backend not available` 오류가 발생할 수 있어, 인증 후 읽기 전용 status로 확인한다.
6. 새 adapter는 기존 프로토콜대로 HOLD reset 성공을 확인하고 입력을 받는다. 이미 실행 중이면 중복 실행하거나 텔레옵 모드를 다시 바꾸지 않는다.

위 준비 단계 자체는 토크 ON이나 TELEOP 활성화를 보내지 않는다. **2026-10-14 후속 변경:** 이어지는 LeRobot Robot.connect가 카메라 준비 후 기존 토크 서비스를 한 번 호출해 양팔·집게를 현재 실측 자세에서 ON/HOLD한다. 이미 ON인 팔은 재초기화하지 않는다. Quest Y/X와 grip으로 조작을 시작한다. 실행 중 수동 OFF한 팔을 다시 켜려면 아래 명령을 사용한다. 새 세션 시작/재시작도 기본 자동 ON을 수행한다.

```bash
rebot-vr torque on --arm both
```

Quest 앱에서 Send ON → 양손 grip 놓기 → Y → X → grip을 누르고 조작한다. X만으로 수동 OFF된 모터가 켜지지는 않는다.

```bash
rebot-vr status                    # 구성요소와 최신 모터/VR 모드 상태
rebot-vr logs                      # 모터·입력 서버·SDK adapter·ROS 로그
rebot-vr stop                      # native/CAN 종료. 자동 토크 OFF 없음
rebot-vr restart                   # 그래프 재사용, CAN은 시리얼로 새 연결
rebot-vr torque off --arm both     # 사용자가 명시하는 토크 해제
rebot-vr reset-errors --arm both   # 명시적 OFF 이후 모터 오류 리셋
```

2026-10-15 변경: `restart`는 RViz를 재사용하고 모터 제어기/CAN은 종료 후 새로 연결한다. 자동 토크 OFF는 없다. [모터 프로세스 수명](motor-process-lifecycle.md). 프로세스가 살아 있다는 것과 Quest가 실제 추적 프레임을 보내는 것은 다르며, `status`도 이를 구분해 안내한다. 토크 OFF는 지지력을 없애므로 기존 수동 해제 절차를 따른다.

### 확인 범위

모의 테스트로 기존 owner 재사용, 중복 owner 거부, 토크 ON 상태의 그래프 재생성 거부, 오래된 상태 거부, 외부 점유 포트 거부, SDK 연결 준비 순서를 검사했다. 실제 PC에서는 기존 모터 owner/RViz를 유지한 채 꺼진 두 입력 프로그램 복구와 인증 HOLD 성공을 확인했다. 완전 재부팅 이후 콜드 스타트와 실제 팔 움직임은 이 변경 검증에서 수행하지 않았다.
