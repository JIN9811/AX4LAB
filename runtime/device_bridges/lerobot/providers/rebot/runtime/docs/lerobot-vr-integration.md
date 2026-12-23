# Quest를 LeRobot 리더로 연결 — 2026-10-14

**2026-10-15 종료 방식 변경:** CAN 제어기는 LeRobot 세션 동안만 실행한다. stop/Ctrl-C에서 CAN도 닫으며 자동 토크 OFF는 없다. 수동 명령은 세션이 없으면 1회 실행 후 종료한다. 아래 날짜별 검증 기록은 당시 동작이며 최신 동작은 [모터 프로세스 수명](motor-process-lifecycle.md)을 따른다.

기존 코드는 LeRobot의 카메라·데이터셋 기능을 별도 서비스에서 사용했지만, 자세 명령은 JTC에서 모터 제어기로 바로 보냈다. 이제 실제 `lerobot-teleoperate`가 `quest3` 리더와 `rebot_vr` 로봇을 생성한다. `get_action()`과 `send_action()`을 통과한 관절값만 기존 CAN 제어기에 전달한다. 기존 Quest 상대좌표·Placo IK·가상 JTC 보간은 그대로다.

```text
Quest 컨트롤러 → XRoboToolkit → 기존 상대 pose → Placo IK → 가상 JTC
  → /joint_states → ROS broker → Quest3.get_action()
  → LeRobot teleop loop → RebotVR.send_action() → ROS broker
  → /lerobot/targets → 기존 단일 CAN owner → RS 모터

실측 /hardware/joint_states → broker → RebotVR.get_observation()
RealSense 3대 → 같은 RGB-D FrameHub → get_observation()
                                └→ Quest H264 영상
```

`/vr/status`는 기존 그립·HOLD 허용 신호다. 모터 owner는 LeRobot 모드에서 `/joint_states`를 직접 구독하지 않는다. CAN을 여는 프로세스도 하나다. RViz는 기존 실측 관절 표시를 유지한다.

## 실행

최종 모터 전송각만 나누려면 `--robot.command_interpolation=linear` 또는 `quadratic`을 사용한다. 기본값 `none`은 보간 전 동작이다. [정의·적용 위치·변경 전후](command-interpolation.md)와 [옵션 구문](commands-cheatsheet.md#최종-전송각-보간-선택)을 참고한다.

PC Rerun 뷰어를 함께 켜려면 `--display_data=true`를 사용한다. [RGB-D 3대를 포함한 Rerun 전체 실행 구문](commands-cheatsheet.md#pc-rerun-뷰어-함께-실행)을 참고한다.

**사용 기준은 아래 `lerobot-teleoperate` 전체 구문이다.** `rebot-vr`는 선택적 시작/정지 관리 명령이다. VR 리더와 RGB-D 3대, 네트워크·영상 옵션을 LeRobot 명령 자체에 넣는다.

```bash
# Conda 활성화나 cd 불필요. 실제 LeRobot 세션과 3대 카메라·영상 서버까지 시작
# 카메라 준비 후 양팔·집게를 현재 실측 자세에서 토크 ON/HOLD
rebot-vr start

# LeRobot 세션, 카메라 나이, 영상 연결, 단일 모터 owner 상태
rebot-vr status
rebot-vr media status

# LeRobot·카메라·CAN 연결 재시작. RViz는 재사용하고 자동 OFF는 하지 않음
rebot-vr restart

# LeRobot·카메라·CAN owner 종료. 마지막 모터 명령 유지; 토크 OFF 아님
rebot-vr stop
```

표준 CLI로 직접 실행한다. 백그라운드 세션과 동시에 실행하지 않는다.

```bash
# 위 start로 실행 중이라면 먼저 stop. 이 명령도 토크를 해제하지 않는다.
rebot-vr stop
conda activate lerobot

# 정식 LeRobot CLI, 추가 bash 파일 불필요
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 \
lerobot-teleoperate \
  --teleop.type=quest3 \
  --teleop.translation_scale=1.5 \
  --teleop.id=quest3 \
  --robot.gripper_damping=0.75 \
  --robot.gripper_moving_torque_limit=3.5 \
  --robot.gripper_holding_torque_limit=1.0 \
  --robot.type=rebot_vr \
  --robot.id=bi_follower_vr \
  --robot.enable_torque_on_connect=true \
  --robot.command_interpolation=linear \
  --robot.command_interpolation_duration_s=0.0333333333 \
  --robot.dds_interface_ip=192.168.11.70 \
  --robot.video_port=13579 \
  --robot.cameras='{
  "front": {
    "type": "intelrealsense",
    "serial_number_or_name": "262522301213",
    "width": 896,
    "height": 504,
    "fps": 30,
    "use_rgb": true,
    "use_depth": true,
    "depth_min_m": 0.5,
    "depth_max_m": 1.5
  },
  "left_wrist": {
    "type": "intelrealsense",
    "serial_number_or_name": "262622274935",
    "width": 640,
    "height": 480,
    "fps": 30,
    "use_rgb": true,
    "use_depth": true,
    "depth_min_m": 0.07,
    "depth_max_m": 0.5
  },
  "right_wrist": {
    "type": "intelrealsense",
    "serial_number_or_name": "262422272015",
    "width": 640,
    "height": 480,
    "fps": 30,
    "use_rgb": true,
    "use_depth": true,
    "depth_min_m": 0.07,
    "depth_max_m": 0.5
  }
}' \
  --fps=30 \
  --display_data=true
```

직접 실행은 Ctrl-C로 끝낸다. **시작은 카메라 준비 후 현재 실측 자세에서 양팔·집게 토크 ON/HOLD**다. 종료·입력 단절은 HOLD이며 자동 토크 해제가 없다. 기존 `torque on/off`, `reset-errors`, Quest Y/X와 그립 동작을 유지한다. 자동 ON만 생략하려면 `--robot.enable_torque_on_connect=false`를 추가한다. 이미 ON인 모터를 OFF하는 옵션은 아니다. [전체 명령·주석](commands-cheatsheet.md).

Quest 앱에서는 **Controller Send ON**, 영상은 **ZEDMINI → Listen → 192.168.50.146**을 사용한다. 양눈 분할로 보이면 **오른쪽 B를 한 번 눌렀다 놓아 일반 영상 창으로 전환**한다. PC가 보내는 한 장은 왼손목 | 큰 전방 | 오른손목 배치이며, 앱의 3D 모드에서는 이 한 장도 양눈에 나뉘어 보인다. 영상 서버 재시작 후 앱에서 Listen을 다시 켜야 할 수 있다. PC에서 헤드셋 UI를 자동으로 누르는 기능은 없다. [공식 앱 코드 근거](quest-video-recording.md#2026-10-14-quest-양눈-분할-표시-확인).

## 관측·액션과 시간

시작 토크 동작 변경은 [아래 설명](#시작-시-현재-자세-토크-on--2026-10-14)을 따른다.

| 항목 | 내용 |
|---|---|
| action / joint observation | `left_joint1.pos`~`left_joint6.pos`, `left_gripper_joint1.pos`, right 같은 순서: 총14개 |
| 팔 단위 | ROS 관절 rad |
| 집게 단위 | ROS `gripper_joint1` 좌표 m; 실제 턱 간격이나 모터 rad가 아님 |
| RGB | `front` 504×896×3, `left_wrist`/`right_wrist` 480×640×3, uint8 |
| depth | `<camera>_depth`, 같은 H×W×1, float32 m |
| 카메라 설정 | `--robot.cameras`의 CameraConfig; 기존 거리 범위·SDK 단위 변환 사용. 옵션 생략 때만 `config/media.json` 호환 프리셋 |
| 좌우 이름 | `operator_left_right_v2`; [시리얼·캘리브레이션 매핑](side-renaming.md) |

LeRobot 루프와 카메라는30Hz다. 기존 IK/JTC 경로와 CAN owner의100Hz 루프는 유지한다. 이는 물리 모터가 어떤 부하에서도100Hz를 달성한다는 보장은 아니다. 카메라는 비동기 최신 프레임을 공유하므로 RGB/depth 한 쌍의 일관성은 유지하지만 세 카메라 노출의 하드웨어 동기화는 아니다.

broker는 관절 소스 시각을 보존한다. `get_action()`마다 한 번만 쓸 수 있는 ticket을 발급하고 `send_action()`이 같은14개 값을 보내는지 확인한다. 원본 프레임은100ms를 넘기면 거부한다. 최신 목표가 뒤에 들어와도 이미 발급한 오래된 목표가 새 시각으로 갱신되지는 않는다. 측정 관절100ms, owner 상태600ms, RGB-D500ms의 신선도 검사도 유지한다.

이 follower는 **현재 VR 리더 경로 전용**이다. stock B601의 degree/sign 스키마와 호환되는 일반 정책 실행 로봇으로 간주하면 안 된다. action을 바꾸는 processor나 임의의 VLA 출력을 넣으면 ticket 검사가 거부한다. VLA 정책 연결과 정식 `lerobot-record`의 RGB-D 저장 경로 검증은 별도 작업이다. 이번 범위는 먼저 텔레옵과 반환 영상을 한 세션으로 연결하는 것이다.

## 파일별 변경과 필요한 이유

| 파일 | 이전 → 이후 |
|---|---|
| `lerobot_plugin/pyproject.toml`, `lerobot_teleoperator_quest3/devices.py` | VR 리더 등록 없음 → LeRobot 기본 factory가 `quest3`/`rebot_vr`를 생성 |
| `lerobot_plugin/lerobot_teleoperator_quest3/runtime.py` | 별도 카메라 프로세스 → native Robot이 카메라를 한 번 열고 관측/영상이 같은 프레임 사용 |
| `tools/lerobot_broker.py` | Conda와 ROS 사이 연동 없음 → 로컬0600 Unix socket으로 action/observation 전달, CAN 접근 없음 |
| `src/rebot_vr_mock/rebot_vr_mock/lerobot_contract.py` | 중계하면 오래된 값에 새 시각이 붙을 위험 → source timestamp·일회용 ticket·동일 action 검사 |
| `tools/hardware_sink.py` | `/joint_states` 직접 모터 입력 → `--input-source lerobot`일 때 `/lerobot/targets`만 구독 |
| `tools/native.py`, `tools/physical.py` | start가 VR 구성만 준비 → 같은 구성 준비 뒤 정식 LeRobot CLI 실행; stop/restart에 native cleanup 연결 |
| `tools/media.py`, `media_service.py` | native/독립 media의 중복 카메라 가능성 → 공통 lock, 녹화 중 인계 거부, idle 확인과 종료를 한 명령으로 처리 |
| `src/rebot_vr_mock/rebot_vr_mock/media_encoder.py`, `media_video.py` | native 내부 NVENC 초기화가 Python 스레드를 정지 → 카메라를 열지 않는 별도 인코더 프로세스, 한 프레임씩 bounded pipe 전달 |

플러그인은 기존 `lerobot` Conda에 editable 설치했고 의존성 버전을 갱신하지 않았다. 이 변경에서 LeRobot 코어, RealSense SDK, IK 계산, 모터 영점, AGENTS.md는 수정하지 않았다. 새 PC에 설치할 때는 해당 소스 경로에서 아래를 한 번 실행한다:

```bash
conda activate lerobot
python -m pip install --no-deps --no-build-isolation -e /실제/소스/경로/lerobot_plugin
```

네이티브 세션은 `work/lerobot-vr/session.lock`, 카메라는 기존 `work/vr-media/daemon.lock`으로 중복 사용을 막는다. 카메라 cleanup이 끝나지 않으면 소유권을 유지하고 오류를 표시한다. 영상 close 오류가 있어도 카메라 close를 시도한다. 저장 중인 독립 recorder를 강제로 인계하거나 미저장 에피소드를 폐기하지 않는다.

native 실행 중 `media start/status/logs`는 native 상태/로그를 사용한다. `media stop/restart`와 기존 독립 `record` 명령은 혼용을 거부한다. 한 세션을 종료·재시작하려면 위 `stop/restart`를 사용한다. 구형 독립 recorder 구현과 이력은 [영상·기록 문서](quest-video-recording.md)에 남긴다.

## 확인 범위

초기 통합 때 정식 CLI의 플러그인 등록, 실제 LeRobot teleop loop 호출, stale/replay/변조 action 거부, 중복 세션 거부, startup 실패·cleanup을 테스트했다. 당시 실제 장치 확인은 양팔 **토크 OFF**, 관절 실측 읽기와 목표 중계, RGB-D 수신으로 제한했다. 당시 전원/영점/토크 명령이나 인위적인 관절 이동을 보내지 않았다. 아래 시작 동작 변경의 검증과 구분한다.

## 공통 연결 시 가상 관절 동기화 — 2026-10-15

텔레옵 명령에만 넣지 않고 공통 `RebotVR.connect()` → `Session.finish_connect()`에 적용했다. 기존 그래프를 재사용할 때도 실측 자세로 JTC와 대기 목표를 초기화하고 피드백 도달을 확인한다. 이후 기존 ON/HOLD와 최종 확인이 끝나야 출력을 허용한다. 녹화·정책 코드가 같은 로봇을 연결하면 초기화도 동일하다. 정책 action 지원 여부는 기존 ticket 제한과 별개이며 아직 미지원이다. [원인, 파일별 전후 차이, 검증 범위](session-pose-sync.md).

## 시작 시 현재 자세 토크 ON — 2026-10-14

### 이유와 전후 차이

기존 B601 follower는 `connect()` → `configure()` → `bus.enable_all()`로 시작하면서 토크를 켠다. VR 연결부는 별도 CAN owner를 `--manual-enable`로 시작하고 카메라/중계만 연결했으므로, 같은 `lerobot-teleoperate` 명령인데도 토크 OFF인 채 준비 완료를 보고했다. 사용자 요청에 따라 VR도 새 로봇 연결 시 토크 ON/HOLD까지 수행한다.

| 경로 | 이전 | 이후 |
|---|---|---|
| `lerobot_plugin/lerobot_teleoperator_quest3/devices.py` | 로봇 연결은 session attach + 카메라 시작 | 카메라 준비 후 `finish_connect()`를 한 번 호출. `enable_torque_on_connect=True`가 기본 |
| `lerobot_plugin/lerobot_teleoperator_quest3/runtime.py` | 첫 카메라 프레임에서 ready=true | 기존 `physical.py torque on --arm both` 성공 응답 후 ready=true. ON 전에 owner fault 확인/HOLD 요청 |
| `tools/physical.py` | 준비 안내가 토크를 별도로 켜라고 설명 | core 준비와 후속 Robot.connect의 자동 ON을 구분해 안내 |

실행 순서: 기존 단일 CAN owner와 RViz/입력 경로 준비 → RGB-D 3대 준비 → 현재 실측 자세에서 양팔·집게 ON/HOLD → LeRobot 루프. Quest Y → X와 grip은 기존대로다. 홈 이동, 영점 쓰기, IK/축/게인 변경은 없다. CAN은 기존 owner만 연다.

### 재시작·수동 OFF·실패 처리

- `--manual-enable` 자체는 유지한다. 입력 패킷/X/Quest 재접속으로 OFF가 취소되는 것을 막기 위한 owner 설정이다. Robot.connect에서 기존 ON 서비스를 명시적으로 호출하므로 이 설정과 시작 자동 ON은 함께 동작한다.
- 같은 연결에 `connect()`를 다시 호출하면 ON을 중복 요청하지 않는다. 이미 실행 중인 세션에 `rebot-vr start`를 다시 실행해도 세션을 재사용한다. 새 `lerobot-teleoperate` 실행이나 `restart`는 새 연결이므로 자동 ON한다.
- `--robot.enable_torque_on_connect=false`는 시작 ON만 생략한다. 기존 ON 상태를 OFF하지 않으며, 동작 중의 토크나 VR 제어 기능을 강제로 차단하는 옵션도 아니다.
- 카메라 준비 실패 시 ON을 요청하지 않는다. owner fault가 있으면 ON을 거부한다. 서비스 실패/시간 초과는 연결 실패이며 자동 재시도·오류 리셋·OFF 롤백은 없다. 시간 초과 시 요청이 처리됐을 수 있으므로 실제 상태를 확인한다.
- 시작 실패, Ctrl-C, 카메라/Quest 단절은 HOLD 경로를 유지한다. 정상 모터의 토크를 자동으로 해제하지 않는다. 수동 OFF와 오류 리셋 명령은 기존대로다.

### 확인 범위

플러그인/런타임/시작 관리/action 계약 검사 38개, 별도 ROS domain174에서 가짜 모터를 사용한 토크·HOLD·자동 해제 방지 검사 33개 통과. 기본 ON/옵션 생략, 카메라 준비 전 ON 금지, 연결당 한 번, 오류/시간 초과 시 ready 금지와 자동 재시도/OFF 없음, 측정 위치 HOLD를 검사했다. 실제 CLI에서 기본 true와 명시적 false 파싱도 확인했다.

20:09 KST 실물 적용: 실행 중인 LeRobot 프로세스의 전체 인수(3대 카메라 설정 포함)를 그대로 보존해 새 세션으로 한 번 재시작했다. CAN owner PID3383425, RViz, 기존 SDK/입력 경로를 재사용했다. 새 LeRobot PID3546892가 카메라 준비 후 토크 ON을 요청하고 ready=true로 전환했다. 약 5초의 10개 상태 표본에서 양팔 HOLD, tracking=false, fault 없음, isolated motor 없음과 RGB-D 수신을 확인했다. 시작 전 표본 대비 팔 6관절의 관찰 최대 변화는 left 0.066°, right 0.046°였다. 샘플 사이 순간 변위나 전체 경로 추종 성능을 보장하는 수치는 아니다. 시작 관찰 중 실제 Quest 조작/영상 수신은 확인하지 않았다. 로컬 증거는 `work/lerobot-vr/auto-enable-before.json`, `auto-enable-after.json`에 보관한다.

헤드셋 착용 화면과 native 경로의 실물 추종은 이번 확인에 포함하지 않는다. 최종 실행 결과는 작업 기록 `docs/superpowers/plans/2026-10-14-lerobot-vr-progress.md`에 남긴다.

실제 native 영상 테스트에서 NVENC 최초 초기화 순간 teleop 구간이279ms 지연되어 오래된 action ticket을 거부하며 세션이 종료됐다. 로봇 없는 재현에서도 다른 Python 스레드가274.5ms 정지했다. 인코더만 자식 프로세스로 옮긴 뒤 동일 검사의 정지는1.2ms였고, 실제 카메라 H2645프레임을 디코딩하는 동안 native 루프가 계속 동작했다. stale100ms 기준을 늘리거나 모터 입력 검사를 생략하지 않았다. 인코더는 낮은 CPU 우선순위로 실행하고 IPC는 한 프레임만 처리하므로 오래된 영상 큐가 누적되지 않는다.

## 2026-10-14 LeRobot 구문에 카메라 옵션 포함

사용자가 별도 시작 명령 안내를 바로잡아, 카메라 설정을 LeRobot 옵션으로 노출했다. 이전 `RebotVRConfig`에는 `workspace`만 있었고 항상 `config/media.json`을 읽었다. 이제 `cameras: dict[str, CameraConfig]`, `dds_interface_ip`, `video_host`, `video_port`, `video_encoder`를 받는다. 카메라 옵션을 명시하면 파일 없이 설정을 만들고, `observation_features`와 실제 `Session.start_video(config)`에 같은 값을 전달한다. SDK나 LeRobot 코어를 변경하지 않았다.

`--robot.cameras`는 `front`, `left_wrist`, `right_wrist` 세 RealSense의 RGB+depth 구성을 받는다. 중복 시리얼과 잘못된 크기/주기를 하드웨어 연결 전에 거부한다. 현재 영상/관측 계약은 RGB, rotation=0이다. `fps=15` 같은 명시적 카메라 주기도 파싱되며 기록용 주기 제한을 텔레옵 설정에 잘못 적용하지 않는다.

정식 LeRobot parser → Robot feature/캡처 설정 전달을 테스트했다. 이 옵션 수정 때 실행 중인 세션·RViz·토크는 변경하지 않았다. 새 구문은 다음 세션 시작부터 적용된다.

## 2026-10-15 시작 실패와 USB 재연결 복구

이번에는 서로 다른 실패가 연속으로 발생했다. 동일한 timeout 문구만 보고 하나의 원인으로 취급하지 않는다.

1. 양팔 토크 OFF 대기 중 오른팔 `0x7019` 위치 조회가 100ms를 넘었다. 기존 `MotorSink.tick()`은 활성 제어 세션이 없어도 이 오류를 전역 `fault`로 영구 유지하여, 이후 위치 수신이 회복돼도 다음 LeRobot 시작을 막았다.
2. USB 재연결로 CAN 장치의 커널 interface index가 바뀌었다. 같은 `can0`/`can1` 이름이어도 기존 소켓은 사라진 장치에 묶여 `No such device or address`가 발생했다. 포트가 DOWN인 순간 새 조회도 `Network is down`으로 실패했다. 재부팅 직후 한 구간에는 UP 상태에서 조회 요청만 나가고 모터 응답이 0건이었다. 그 구간의 물리 원인은 확정하지 않았다.
3. CAN 복구 후 native 첫 시작은 `Session.attach()`의 `broker.sock` 연결에서 `ConnectionRefusedError`로 종료됐다. `physical.ensure_broker()`가 재부팅 전에 남은 소켓 파일의 존재만 보고 새 broker를 준비 완료로 판단했다. broker 프로세스는 뒤이어 정상적으로 listen을 시작했다.

| 수정 경로 | 이전 | 이후 |
|---|---|---|
| `tools/hardware_sink.py` | 모든 위치 조회 실패가 전역 fault로 고정 | 활성 제어 세션이 없으면 `feedback_errors`에 기록하고 실패한 관측을 제외. 최신 조회가 성공하면 해당 관측 오류만 해소. 오류가 현재 남아 있으면 ON 거부 |
| `tools/hardware_sink.py` | 대기 오류와 운전 오류가 같은 처리 | 어느 팔이든 활성 세션이 있으면 기존 fault/HOLD 처리 유지. 기존 모터 오류·수동 명령 실패의 fault는 정상 위치 수신만으로 지우지 않음 |
| `tools/physical.py:ensure_broker()` | 프로세스 또는 소켓 파일 존재만 확인 | 기존/새 프로세스 모두 UNIX 소켓에 실제 연결 가능한지 최대 10초 확인한 뒤 LeRobot에 반환 |
| `tests/test_manual_torque.py` | OFF 대기 중 일시적 조회 실패 회복 검사 없음 | 최초 대기/수동 OFF 후 회복, 관측 실패 중 ON 차단, 운전 중 오류 유지, 기존 모터 fault 보존 검사 |
| `tests/test_physical_lifecycle.py` | 재부팅 후 남은 소켓 파일 검사 없음 | 실제 UNIX 소켓을 이용해 죽은 파일 거부 및 listen 이후 준비 완료 검사 |

기존 `tests/test_no_bulk_release.py`의 stop 검사도 native 세션 종료가 추가된 현재 동작에 맞췄다. VR reset → 모터 HOLD → native stop 순서를 검사하며 모터 owner 종료 금지를 유지한다. 가짜 모터/ROS domain174 검사 41개, native 플러그인·시작 처리 검사 40개가 통과했다.

실물 복구 시 새 연결로 양팔 각각 위치 요청 7건/응답 7건을 확인했다. 기존 owner는 활성 HOLD 세션 없이 양팔에 명시적 OFF가 요청된 상태였다. 이 owner만 정상 종료하고 새 연결로 교체한 후, 양팔 OFF 재확인과 명시적 reset에서 14개 모터의 정지·오류 없음 응답을 확인했다. RViz/IK 그래프는 이 CAN 교체 때문에 재시작하지 않았다. 자동 재연결로 실제 모터 오류를 지우는 기능을 추가한 것은 아니다.

이후 native PID73898에서 카메라 3대 준비 → 현재 자세 ON/HOLD → 30Hz LeRobot 루프를 확인했다. 약 5초의 10개 표본에서 ready=true, fault/feedback_errors 없음, 양팔 HOLD와 RGB-D 수신이 유지됐고 중계 횟수는 0.5초마다 15회 증가했다. 증거: 로컬 `work/lerobot-vr/recovered-start-20261015.json`. Quest 영상 클라이언트는 연결되지 않았고 실제 VR 이동 추종은 이 확인에 포함하지 않는다.

위 복구 당시에는 owner를 유지했다. 같은 날 후속 변경으로 `stop`/Ctrl-C는 owner도 종료하며 다음 start에서 새 CAN 소켓을 연다. 운전 중 무조건 자동 재접속하거나 fault를 지우는 기능은 추가하지 않았다. [최신 종료 정책](motor-process-lifecycle.md).


### Quest XYZ 이동 배율

기존 LeRobot 명령에 `--teleop.translation_scale=1.5`를 추가한다.
기본값은 `1.0`, 허용 범위는 `0.5`부터 `5.0`까지(양 끝 포함)다.
양팔 XYZ 상대 이동에만 적용하며 RX/RY/RZ 회전, 축 매핑, IK 설정,
관절 속도 제한, 최종 모터 보간은 변경하지 않는다.
예: 컨트롤러 10cm 이동 → 0.5배는 목표 5cm, 1.5배는 15cm, 5배는 50cm.
실제 도달 거리·속도는 기존 관절 제한과 IK에 따른다.

```bash
# 기존 전체 teleoperate/record 명령의 옵션에 추가
--teleop.translation_scale=1.5
```

Quest 리더 연결 때 배율을 전달한다. 양쪽 그립을 놓고 실행한다.
접속할 때마다 기본값도 전달하므로 이전 실행의 배율이 남지 않는다.
업데이트 전부터 실행 중인 VR supervisor와 broker는 새 옵션을 지원하지 않으므로
업데이트 후 프로세스를 다시 실행해야 한다. 이 코드 업데이트 자체는 실행 중인
프로세스를 재시작하거나 모터를 작동시키지 않는다.


### 세션 프로세스 관리 업데이트 (2026-10-16)

새 LeRobot 연결은 기존 broker·Quest SDK/입력·ROS/RViz를 재사용하지 않고
정리 후 실행한다. 이미 정상 실행 중인 `rebot-vr start` 호출은 현재 세션을 유지한다.
Ctrl-C / `rebot-vr stop` / 연결 실패 정리는 모터 제어 연결부터 닫은 뒤 관련
프로세스를 종료한다. 토크 OFF 명령과 오류 리셋은 자동 수행하지 않는다.
수정 경로는 `tools/physical.py`(공통 전체 정리), `tools/native.py`와
`lerobot_plugin/lerobot_teleoperator_quest3/runtime.py`(전체 정리 대기 시간)다.
이전에는 broker와 ROS가 남아 업데이트 뒤 `unknown broker command`가 발생했다.
이제 다음 새 세션은 최신 소스를 로드한다. 상세 명령은 commands-cheatsheet.md 참조.


### 2026-10-16 시작 자세 갱신 및 방향 회귀 조사

전체 프로세스 관리 기능은 유지한다. 안정 버전으로 시작/종료 방식을 되돌리는
시도는 취소했고 lifecycle 파일은 전체 관리 버전으로 복구했다.
확인된 시작 순서 결함: `finish_connect`가 토크 ON 전에만 가상 관절을
동기화하여, HOLD 활성화 중 실측이 변하면 활성화 시점의 기준이 낡아질 수 있었다.
기존 사전 동기화는 유지하고 토크 ON 응답 후 다시 실측 동기화한 뒤 activate한다.
토크 OFF 자동 처리나 각도·속도·IK·축 변환 수정은 추가하지 않았다.

격리 ROS 영역 178에서 실제 모터 없이 RViz/Placo 축 입력을 시험했다.
공식 준비 자세는 양팔 XYZ +20mm, Rx/Ry/Rz +5도를 따라갔다.
문제 발생 뒤 저장된 자세에서 XYZ는 맞았으나, XYZ 이동 후 왼팔 Rx +5도는
Rx 0.2373도 / Ry 0.8045도 / Rz 0.6516도로 분산되었다.
이때 left_joint4는 모델 하한 -89.9544도에 도달했다.
동일 모델·관절값·목표로 안정 커밋 92a76a2의 PlacoIK와 현재 PlacoIK를
각각 실행한 수치 결과는 일치했다. 따라서 이 재현은 관절 제약에서 soft IK가
다른 회전축을 섞는 현상을 입증하지만, 실제 Quest 입력 전체의 방향 이상이나
패키지 변경이 그 자세에 도달하게 했다는 인과관계까지 입증하지 않는다.
실물 재실행/해결 확인은 수행하지 않았다.


### 2026-10-16 시작 시 HOLD 유지 수정

문제: `hardware_hold.py:HoldSession.start`와 `hardware_gripper.py:GripperSession.start`
가 기존 모터의 실행 상태와 무관하게 zero-gain MIT 명령과 enable을 보냈다.
이미 힘을 주고 있던 모터도 재접속 때 지지력이 순간적으로 줄어들 수 있었다.

수정: 시작 전에 새 type-2 상태 응답의 실행 상태(0=stopped, 2=running)를 확인한다.
RobStride 일반 request_feedback은 SDK에서 no-op이므로, 모터별 active report를
잠깐 켜서 현재 응답을 받고 finally에서 끈다. 이 처리는 상태 보고만 바꾸며
enable/disable, 토크, run_mode, 영점, 영구 파라미터는 변경하지 않는다.
커널 수신 시각으로 오래된 응답을 제외하고 fault/timeout/그 외 상태는 실패로 처리한다.
상태 확인이 끝나기 전에는 모터 제어 명령을 보내지 않는다.

running 팔 모터는 zero-gain과 enable을 생략하고 기존 게인의 현재 자세 HOLD로
연결한다. running 그리퍼는 시작 시 MIT/enable 명령 자체를 생략하고 일반 HOLD
갱신으로 이어진다. stopped 모터만 기존 cold enable 경로를 사용한다.
`rs_status.py`는 기존 검증에 더해 수신한 실행 상태를 반환한다.

상태 조회 테스트와 실제 제어 노드의 가짜 CAN 회귀 테스트 66개 통과.
실제 장비의 active-report 응답과 재접속 동작은 아직 시험하지 않았다.
이 수정은 0 게인 초기화에 의한 지지력 제거를 막는 것이며, HOLD 목표 갱신이나
하중에 따른 모든 미세 움직임이 사라졌다는 실물 검증 결과는 아니다.


### 2026-10-16: 모터 전송 루프 대기 중첩

실행 중 읽기 전용 측정에서 `/hardware/accepted_targets`는 45.106 Hz,
`/hardware/joint_states`는 45.109 Hz, `/lerobot/targets`는 29.873 Hz였다.
타이머 설정 100 Hz는 실제 전송 주파수를 보장하지 않는다. SDK의
`get_parameter_with_host_id`는 응답이 아직 없으면 8 ms씩 대기한다.

수정 전에는 위치 조회 → 팔 명령/ACK → 집게 속도 조회 → 집게 명령/ACK
순서였다. 이제 위치 조회 완료 후 팔 명령/ACK와 집게 속도 조회를 겹친다.
`src/rebot_vr_mock/rebot_vr_mock/hardware_gripper.py`의 `tick_with_arm`과
`tools/hardware_sink.py`의 호출부에 적용했다. 기존 위치 조회용 스레드 풀을
재사용하며 같은 모터의 두 파라미터 조회를 동시에 실행하지 않는다.
팔·집게 ACK 읽기는 여전히 순차 실행하며, 예외에도 조회를 끝까지 회수한다.
좌표 매핑, IK, 목표 보간, 제어 게인, 오류 및 HOLD 동작은 변경하지 않았다.

관련 모의 테스트 89개 통과. 위치 8 ms·팔 처리 5 ms·집게 속도 8 ms를
가정한 모의 비교는 평균 21.277 → 16.478 ms였다. 이는 실물 성능 측정이
아니다. 실행 중 실물 프로세스는 재시작하지 않았으며 실제 개선 주파수는
다음 정상 시작 후 측정해야 한다. 남아 있는 SDK 대기 때문에 이 수정만으로
100 Hz 달성을 보장하지 않는다.


### 2026-10-16: 반복 HOLD의 지지 목표 보존

ON/HOLD 뒤 두 번째 자세 동기화는 `/hardware/hold`를 다시 호출한다.
기존 `MotorSink.hold()`는 호출 때마다 팔과 집게의 `stop()`을 호출하여
다음 tick에 목표를 실측 위치로 다시 설정했다. 이로 인해 하중을 지지하던
MIT 위치 오차가 사라지고 처진 위치를 반복해서 받아들일 수 있었다.

`tools/hardware_sink.py`를 변경해 이미 HOLD 상태라면 기존 목표를 유지한다.
실제 tracking에서 HOLD로 전환할 때만 기존 실측 포착을 한 번 수행한다.
집게도 이미 HOLD라면 목표와 임피던스 상태를 다시 초기화하지 않는다.
토크 OFF 명령, 게인, 좌표 매핑, 동기화 허용 오차는 변경하지 않았다.

처진 가짜 피드백으로 반복 HOLD 시 목표가 내려가는 현상을 재현한 뒤
수정했고 관련 테스트 77개가 통과했다. 실물은 재실행하지 않았으므로
이번 수정만으로 실제 순간 지지력 저하가 모두 해소됐다고 판정하지 않는다.


### 시작 시 ON 모터의 HOLD 목표 이어받기

반복 HOLD 수정 이후에도 `HoldSession.start()`가 이미 ON인 모터의 목표를
현재 실측값으로 초기화하는 별도 경로가 남아 있었다. 이는 MIT 제어의
하중 지지 위치 오차를 지우므로, 최초 재연결 때 처짐을 유발할 수 있다.

이제 정상 세션은 모터 ACK가 확인된 팔·집게 목표와 마지막 실측 자세를
`work/rs-observer/motor-hold-targets.json`에 종료/상태 저장 시 기록한다.
다음 연결에서 이미 ON인 모터에는 이 목표를 이어 사용한다. USB 시리얼과
좌우 스키마가 일치해야 하며, 실측 자세가 저장 당시보다 0.01 rad 이상
달라지면 이전 목표를 전송하지 않는다. OFF인 모터만 기존 현재 자세 초기화를 쓴다.
OFF/오류 발생 시 해당 재연결 기록은 폐기한다. 토크 ON 자체를 자동으로
OFF로 바꾸거나 예전 목표를 추측하지 않는다.

이전 버전에서 종료되어 목표 기록이 없는 ON 모터는 재연결을 거부한다.
이 경우 팔을 지지한 뒤 명시적 OFF 상태에서 새로 시작해야 한다. 현재
실행 중 명령을 읽기 전용으로 확보하려 했지만 세션이 이미 종료되어
스냅샷은 생성되지 않았다. 모의 테스트 81개 통과, 실물 재시작은 하지 않았다.


### 2026-10-16: 실물 집게 감쇠·토크 옵션과 Toolkit 수명

목표 속도 제한 배율만 올려도 실물 집게는 기존 임피던스 토크 상한과 MIT 감쇠의 영향을 받는다.
배율에 따라 감쇠를 자동 변경하는 방안 대신 사용자가 세 값을 직접 지정하도록 했다.
`lerobot_plugin/lerobot_teleoperator_quest3/devices.py`의 `RebotVRConfig`에
`gripper_damping=1.5`, `gripper_moving_torque_limit=3.5`, `gripper_holding_torque_limit=1.0`을 추가했다.
`runtime.py`가 세션 시작 인자로 전달하고 `tools/physical.py`가 CAN 소유자
`tools/hardware_sink.py`에 전달한다. 양팔 `GripperSession`은 해당 설정으로 생성된다.
`src/rebot_vr_mock/rebot_vr_mock/hardware_gripper.py`에서 이전 상수 Kd=1.5와
이동/정지 토크 상한 3.5/1.0을 설정값으로 대체했다. HOLD 전환 시에도 설정을 유지한다.
기본값, kp12/kd0.05 임피던스 식, 속도 판정 기준, 목표 범위, 팔 관절 제어는 유지한다.
입력 검증은 설치된 MotorBridge RS-00의 명령 인코딩 범위(Kd≤5, |torque|≤14)에 따른다.
음수·NaN·무한대·범위 초과 값은 연결 전에 거부한다. 이 범위는 실물 운전 권장 범위가 아니다.

`tools/physical.py`의 `close_stack(keep_toolkit=True)`는 모터 소유자·Quest 어댑터·broker·
ROS/RViz를 종료하되 `RoboticsServiceProcess`를 유지한다. LeRobot 종료와 다음 준비 단계에서
이 경로를 사용한다. 기존 `ensure_service()`가 살아 있는 단일 툴킷 서비스를 재사용한다.
명시적 `rebot-vr stop`은 기본 `close_stack()`으로 툴킷도 종료한다. `restart`도 전체 종료 후 시작한다.
자동 토크 OFF는 추가하지 않았다. 단위 테스트로 설정 전달·모터 명령·HOLD 및 종료 경로를 검증했으며
이 변경 후 실물 속도/안정성 시험은 수행하지 않았다.


### 집게 속도 배율 옵션 제거

사용자 요청으로 `--teleop.gripper_speed_scale`과 관련 RPC·ROS 파라미터를 제거했다.
집게 목표 이동 제한은 기존 `max_velocity × trajectory_time`으로 유지하며,
실물 감쇠·이동 토크 한도·유지 토크 한도는 `--robot.gripper_*` 세 옵션으로 직접 지정한다.
이전 실행 구문의 `--teleop.gripper_speed_scale=...` 줄은 삭제해야 한다.


### 집게 옵션 추가 후 플러그인 import 순서 수정

`runtime.py`가 소스 검색 경로 등록 전에 `GripperControlConfig`를 import하여
일반 conda 실행에서 `ModuleNotFoundError: rebot_vr_mock`가 발생했다.
경로 등록 후 import하도록 이동했다. 기존 pytest 환경은 소스 경로를 미리 등록해
이 문제를 숨겼으므로, PYTHONPATH 없이 별도 격리 Python 프로세스에서 설치된
플러그인을 import하는 회귀 테스트를 추가했다. CLI 도움말과 사용자 전체 옵션 파싱을
확인했으며 로봇 연결·토크 명령은 실행하지 않았다.


### XYZ 배율 서비스 시작 대기 수정

브로커 소켓과 상태 토픽이 준비돼도 ROS 파라미터 서비스의 DDS 발견은 늦을 수 있다.
`tools/lerobot_broker.py`가 1초만 기다리고 코드 업데이트를 요구하며 실패하던 경로를 수정했다.
서비스 탐색은 최대 5초, 설정 응답은 최대 2초 기다리고 실제 거부 응답은 그대로 전달한다.
`runtime.py`의 해당 RPC 응답 대기는 10초로 맞춰 클라이언트가 먼저 끊지 않도록 했다.
실제 ROS 서비스를 1.5초 늦게 제공하는 격리 테스트에서 수정 전 실패, 수정 후 성공을 확인했다.
이 변경은 시작 시 설정 전달에만 적용되며 제어 루프·카메라 타임아웃·토크 동작은 변경하지 않는다.
