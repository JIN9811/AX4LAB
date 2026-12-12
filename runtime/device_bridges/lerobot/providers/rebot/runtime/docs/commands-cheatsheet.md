# VR 텔레옵 명령어 치트시트

**조건부 오류 복구:** RViz Go Home 패널의 `Automatic recovery`(기본 OFF), `Recover & Home`, `Cancel`을 사용한다. 설정은 `config/error-recovery.json`에 저장한다. [API·설정·허용 조건·명령 예시](error-recovery.md). 자동 전체 토크 OFF 또는 중단 작업 자동 재개는 하지 않는다.

**좌우 이름 v2:** 실물 owner와 ROS 입력에 적용했다. `status`의 `side_schema=operator_left_right_v2`를 확인한다. 구형 이름을 쓰는 제어기의 한 팔 토크/리셋 명령은 거부된다. [교환·적용 절차](side-renaming.md).

갱신: **2026-10-15**. 기본 실행은 아래 **[VR 전체 실행 구문 — Quest 3 + 양팔 + RGB-D 카메라 3대](#정식-lerobot-cli-직접-실행)**이다. `rebot-vr`는 선택적 관리 명령이며 필수 시작 명령이 아니다. CLI는 `lerobot` Conda에서 실행하고 `cd`는 필요 없다.
**아래는 실행 예시 모음이다. 전체를 한꺼번에 실행하지 말고 필요한 명령만 골라 실행한다.**

## 웹 작업 콘솔 — BehaviorTree.ROS2 / MTC (2026-11-17)

웹에서 저장 자세·집게·대기·반복을 편집하고 실행한다. [설계·사용법·검증 범위](task-console.md), [공식 설명서 기능 조사](task-console-references.md).

```bash
# 모터 없이 순서/반복/취소만 시험하는 웹 콘솔 시작
rebot-tasks start
# 웹 주소: http://127.0.0.1:8787/
# 상태/현재 실행/로그 조회
rebot-tasks status
rebot-tasks logs
# 콘솔만 종료. 진행 중 작업 취소 후 종료하며 토크 OFF 명령은 보내지 않는다.
rebot-tasks stop

# 이미 실행 중인 기존 플래닝 세션에 연결 (자동 모터 ON/오류 리셋 없음)
rebot-tasks start --mode planning
# 저장 작업·이력 조회
rebot-tasks task list
rebot-tasks history
# GUI와 동일하게 저장된 리비전을 모드 지정해 실행
rebot-tasks run workflow_demo --revision 1 --mode simulation
# 현재 작업에 취소 요청. 완료 응답 전에는 새 작업을 실행하지 않는다.
rebot-tasks cancel
# 소스 변경 후 새 콘솔 이미지/웹 번들 빌드 (실물 자동 시작 없음)
rebot-tasks build
```

처음에는 왼쪽 **순서와 반복 · 동작 모의** 예제를 선택해 **검증 → 동작 모의 실행**을 누른다. 실제 반복은 **반복 → 순서 실행 → 저장 자세 이동 1 → 저장 자세 이동 2**로 만든다. 시간 반복은 현재 사이클을 끝낸 뒤 종료한다. 실행 중 순서·파라미터를 편집해도 현재 실행 스냅샷은 바뀌지 않는다.

**저장 자세 이동 → 그리퍼 동작**: 기본은 **현재 그리퍼 상태 유지**(`gripper_mode=preserve`). **저장된 그리퍼값 적용**(`saved`)을 고르면 팔 이동 후 저장된 집게값까지 적용한다. 운반은 `A 이동(유지) → 집게 닫기 → B 이동(유지) → 집게 열기`로 연결한다. 포즈에는 집게값을 계속 저장하며, 녹화 궤적 재생의 집게 타이밍은 변경하지 않는다.


## 그리퍼 실측 개폐 폭 보정 (2026-11-18)

[측정할 금속 면·적용 순서·저장 경로](gripper-assets.md#2026-11-18-실측-개폐-폭-환산). 팁 사이 틈이 아니라 **양쪽 금속 캐리지 바깥면 간 거리(mm)**를 입력한다. 서로 다른 폭 최소 두 점, 중간 폭 포함 세 점 권장. 아래 명령 자체는 모터를 움직이지 않는다.

```bash
# 조회: right도 동일
rebot-planning gripper-calibrate show --arm left
# 기존 조작으로 폭을 바꾼 뒤, 정지한 각 자세에서 측정·입력
read -r -p '금속 캐리지 바깥면 간 실측 거리(mm): ' width_mm
rebot-planning gripper-calibrate sample --arm left --width-mm "$width_mm"
# 계산 확인
rebot-planning gripper-calibrate fit --arm left
# 제어/플래닝/작업 콘솔 종료 후 저장. 다음 정상 시작에 적용
rebot-planning gripper-calibrate apply --arm left
# 측정 초안만 삭제 (활성 보정 유지)
rebot-planning gripper-calibrate clear-samples --arm left
```

## 직접 티칭 — 손으로 움직여 자세 저장 (2026-11-13)

플래닝 실행 후 RViz **Teaching** 패널에서 팔 선택 → Start teaching → 손으로 이동 → 이름을 넣고 Save measured pose → End teaching 순서로 사용한다. 같은 기능의 명령은 아래와 같다. 시작·종료 응답은 요청 접수이며 `status`에서 ACTIVE/HOLD 전환 완료를 확인한다.

```bash
# 기존 플래닝 모터 owner에서 왼팔 티칭 시작. right / both도 지원.
rebot-planning teach-start --arm left
# 현재 실측 양팔·그리퍼 스냅샷 저장. 새 이름을 사용한다.
rebot-planning teach-save --arm left --name utm_entry
# 토크를 풀지 않고 현재 위치 HOLD로 복귀
rebot-planning teach-stop --arm left
# 실제 티칭 상태와 기존 모터 상태 조회
rebot-planning status
```

저장 자세는 MotionPlanning **Stored States**에서 Goal로 불러온다. 자동 이동·반복은 하지 않는다. [동작·저장 위치·변경 경로·검증 범위](direct-teaching.md).

## 선택적 관리 명령: 시작과 연결 복구

**공통 시작 동기화:** 새 로봇 연결마다 실제 관절값으로 가상 JTC·대기 목표를 맞춘다. 새 세션의 RViz/JTC에도 적용된다. 완료 전에는 action 출력을 막으며 `enable_torque_on_connect=false`도 이 확인을 건너뛰지 않는다. 텔레옵·녹화·추론의 `rebot_vr` 연결 공통 동작이고 별도 수동 명령은 필요 없다. 임의 VLA action 실행까지 지원된다는 뜻은 아니다. [변경 경로·전후 차이·범위](session-pose-sync.md).

```bash
# 필요한 구성 전체 시작. 정상 실행 중인 LeRobot 세션이면 그대로 사용한다.
# 새 세션은 남아 있는 VR 프로세스를 정리하고 최신 코드로 실행한다.
# RViz/Placo, 단일 모터 제어기, Quest 입력 + 정식 LeRobot 텔레옵 + RGB-D 3대/영상 서버를 준비한다.
# 새 세션: 카메라 준비 → 실측으로 가상 JTC 동기화 → 현재 자세 ON/HOLD → 출력 허용.
# TELEOP 활성화는 Quest Y → X이며, 종료 시 자동 토크 OFF는 없다.
rebot-vr start

# LeRobot·카메라·broker·Quest 입력·ROS/RViz 전체를 종료 후 다시 시작한다.
# 가상 JTC 자세는 새 실측으로 맞춘다.
# CAN 제어기는 종료 후 USB 시리얼로 새 연결을 연다. 자동 OFF 없음.
rebot-vr restart

# restart와 동일한 기존 호환 명령. 새로 사용할 때는 restart를 권장한다.
rebot-vr restart-control

# HOLD로 전환하고 LeRobot·카메라 세션을 종료한다. 토크 해제는 아니다.
# 모터 제어기/CAN, broker, Quest 입력 서비스, ROS/RViz도 종료한다.
rebot-vr stop
```

컨테이너가 꺼져 있거나 없는 경우, `start`는 새 제어기의 최신 실측으로 RViz/JTC를 시작한다. 이는 실제 모터의 OFF 판정이 아니며 **자동 OFF하지 않는다**. 새 세션에서는 기존 RViz/JTC도 정리한 뒤 다시 실행한다. 저장된 모터 오류는 새 시작만으로 지워지지 않는다.

전체 ROS 컨테이너가 꺼져 있으면 RViz·MoveIt·Placo/JTC도 함께 시작한다. 컨테이너는 살아 있고 **RViz 창만 닫은 경우에는 현재 창을 자동 재실행하지 않는다.**

자동 ON은 **새 Robot 연결 시 한 번**이다. 이미 실행 중인 세션에 `start`를 다시 입력해도 토크를 다시 켜지 않는다. `restart`는 새 세션이므로 기본 자동 ON을 수행한다. 명시적으로 자동 ON을 생략하려면 아래 LeRobot 구문에 `--robot.enable_torque_on_connect=false`를 추가한다. 이 옵션은 이미 켜진 토크를 끄는 기능이 아니다.

## 상태와 로그

```bash
# 구성요소 PID, RViz 실행 여부, 토크, 오류, HOLD/TELEOP, 추종 상태 확인
# 프로세스 실행 여부만으로 Quest 추적 프레임 수신을 보장하지는 않는다.
rebot-vr status

# LeRobot, 모터 제어기, ROS 입력 서버, Quest adapter, SDK 서비스, ROS 그래프의 최근 로그
rebot-vr logs

# 지원 명령과 인수 확인
rebot-vr --help
```

## 토크 ON / OFF

ON은 현재 실측 자세에서 HOLD를 시작한다. 홈 이동이나 모터 영점 변경은 하지 않는다.
텔레옵 실행 중에는 기존 제어기에 요청한다. 텔레옵이 꺼져 있으면 선택한 팔의 CAN을 열고 명령·응답 확인 후 종료한다. 수동 명령만으로 백그라운드 모터 제어기를 남기지 않는다.
팔 관절은 마지막 MIT 목표·게인을 남긴다. 집게는 PC의 임피던스 계산이 종료되므로 마지막 토크·댐핑 명령만 남으며, 지속적인 파지 힘 조절은 텔레옵 실행 중에만 동작한다.
**OFF는 지지력을 없앤다. 팔을 받친 상태에서 선택한 명령만 실행한다.**

```bash
# 양팔과 양쪽 집게 토크 ON — 이후 Quest에서 별도로 X 활성화
rebot-vr torque on --arm both

# logical left(can1, 아래 시리얼 기준) 팔과 집게만 ON
rebot-vr torque on --arm left

# logical right(can0, 아래 시리얼 기준) 팔과 집게만 ON
rebot-vr torque on --arm right

# 양팔과 양쪽 집게 토크 OFF — 지지한 뒤 실행
rebot-vr torque off --arm both

# logical left 팔과 집게만 OFF — 해당 팔을 지지한 뒤 실행
rebot-vr torque off --arm left

# logical right 팔과 집게만 OFF — 해당 팔을 지지한 뒤 실행
rebot-vr torque off --arm right
```

- `left`: USB serial `0044003E4646570E20323433` — 현재 can1, Quest **왼손**에 연결.
- `right`: USB serial `002A00174346570220333833` — 현재 can0, Quest **오른손**에 연결.
- 화면에서 보이는 좌우가 아니라 위 식별자 기준이다. CAN 이름은 시리얼로 다시 찾는다.
- 수동 OFF된 팔은 실행 중인 세션의 Quest X/재접속/목표 송신으로 다시 켜지지 않는다. `torque on` 또는 새 텔레옵 세션 시작으로 켠다.
- ON/OFF 명령이 시간 초과되면 결과는 미확인이다. `status`와 `logs`로 확인하며 자동 재시도하지 않는다.

## 모터 오류 리셋

리셋은 **선택한 팔의 모든 모터가 실제 OFF인 경우에만** 실행된다. 저장된 OFF 요청 기록은 조건으로 사용하지 않는다. ON/HOLD 상태면 거부하며, OFF가 필요하면 팔을 지지한 뒤 명시적으로 `torque off`를 실행한다. 리셋 후 토크는 자동으로 켜지지 않는다.

```bash
# 양팔 오류 리셋 — 양팔 모든 모터의 실제 OFF 확인 필요.
# 양팔 모두 성공해야 제어기의 전역 오류 latch도 해제된다.
rebot-vr reset-errors --arm both

# logical left 오류만 리셋 — left 모든 모터의 실제 OFF 확인 필요.
# 한 팔 리셋만으로 전역 오류 latch를 해제하지 않는다.
rebot-vr reset-errors --arm left

# logical right 오류만 리셋 — right 모든 모터의 실제 OFF 확인 필요.
rebot-vr reset-errors --arm right
```

오류 리셋 성공 응답(서비스의 `success=True`, 단독 명령의 `fresh stopped/fault-free responses confirmed`)을 확인한 뒤 아래 **VR 전체 실행 구문을 다시 실행**하면 현재 자세에서 자동 ON/HOLD한다. 기존 세션을 계속 쓰면서 수동 OFF만 복구할 때는 `torque on`을 사용한다. `restart`/Quest Y는 모터 오류 삭제 명령이 아니다.

`Network is down`이 나오면 먼저 실제 CAN 상태를 확인한다. 이 확인 명령은 포트나 토크를 변경하지 않는다.

```bash
ip -details link show can0
ip -details link show can1
rebot-vr status
```

CAN 포트가 DOWN이거나 USB-CAN 재연결 후 1Mbps 설정을 다시 적용해야 할 때:

```bash
# 텔레옵을 종료한 상태에서 실행: can0/can1을 1Mbps로 다시 연다.
# CAN 통신을 잠시 끊는 명령이며, 모터 오류 리셋이나 토크 ON/OFF 명령은 아니다.
sudo ip link set can0 down 2>/dev/null
sudo ip link set can0 type can bitrate 1000000
sudo ip link set can0 up
sudo ip link set can1 down 2>/dev/null
sudo ip link set can1 type can bitrate 1000000
sudo ip link set can1 up

# 두 포트의 UP 및 bitrate 1000000 확인
ip -details link show can0
ip -details link show can1
```

포트가 이미 UP이면 일상적인 시작/리셋 절차로 다시 down/up하지 않는다. `stop`/Ctrl-C는 기존 소켓을 닫고 다음 시작이나 단독 명령은 새 소켓을 연다. 리셋 실패를 성공으로 간주하거나 무한 반복하지 않는다. CAN 자체가 DOWN이면 여전히 1Mbps UP 설정이 필요하며 이 변경이 OS의 포트 설정을 대신하지는 않는다.

USB 재연결 후 `No such device or address`가 나오면 `rebot-vr stop`으로 이전 연결을 닫는다. 포트 UP을 확인한 뒤 새 시작은 USB 시리얼로 다시 연결한다. 운전 중 발생한 오류는 보존되므로 필요하면 명시적 OFF/리셋 후 시작한다. `restart`는 연결을 교체하지만 오류를 자동 삭제하지 않는다. [종료·단독 명령 변경](motor-process-lifecycle.md).

OFF 대기 중 일시적인 위치 조회 실패는 이제 `feedback_errors`로 표시하고 정상 수신 후 해소한다. 실제 모터 fault나 운전 중 통신 오류는 여전히 명시적 복구가 필요하다. 재부팅 후 중계 소켓 파일만 남아 발생하던 `Connection refused`는 실제 연결 준비를 기다리도록 수정했다.

### LeRobot 시작 시 조건부 오류 리셋

새 LeRobot VR 세션은 시작 전에 양팔 14개 모터의 실제 상태를 조회한다.
모두 토크 OFF로 확인되면 오류 리셋을 한 번 수행하고 기존 시작 순서를 진행한다.
하나라도 ON/HOLD이면 전체 리셋을 건너뛰어 토크를 유지한다.
통신 실패나 상태 불명확 시에는 리셋·자동 ON 없이 시작을 중단한다.
저장된 OFF 기록만으로 판단하지 않으며, 자동으로 ON 상태의 모터를 OFF하지 않는다.
별도 옵션은 필요 없다. 수동 `reset-errors`도 저장 기록 대신 실제 OFF 상태를 확인한다.

## Quest 조작 순서

1. PC에서 아래 `lerobot-teleoperate` 전체 구문 실행. 편의 명령 `rebot-vr start`도 동일한 native 경로를 사용한다.
2. Quest의 XRoboToolkit 앱에서 Controller 모드와 Send ON.
3. 기본 시작은 토크 ON/HOLD까지 수행한다. 자동 ON을 생략했거나 실행 중 수동 OFF한 경우에만 `rebot-vr torque on --arm both`를 사용한다. 시작 오류는 `logs`로 확인한다.
4. 양손 그립을 놓고 **Y → X**. Y는 HOLD/reset, X는 TELEOP 활성화다.
5. **그립을 누르는 동안** 상대 이동·회전을 추종한다. 놓으면 자세를 유지한다.
6. 검지 트리거는 집게 제어다. 0은 열림, 1은 닫힘이다.

연결이 끊기면 새 움직임을 멈추고 정상 모터의 HOLD를 유지한다. 연결 복구 후에는 그립을 놓고 다시 Y → X로 활성화한다.

## 적용 설정과 상세 문서

- 양팔 팔 관절 IK 속도 상한: **2.5 rad/s(약 143.2°/s)**. 20 ms 명령 구간의 목표 변화량 상한은 **0.05 rad**. 실측 모터 속도 보장값은 아니다.
- [정식 LeRobot 연결·직접 실행·관측 단위](lerobot-vr-integration.md)
- [시작 경로·콜드 스타트 조건·검증 범위](placo-physical-output.md)
- [토크와 오류 리셋 상세](torque-commands.md)
- [속도 제한 변경](arm-speed.md)

## 갱신 원칙

명령·옵션·기본값·실제 동작을 추가/변경/삭제할 때 **같은 변경에서 이 문서를 갱신**한다. 명령마다 목적, 토크/움직임 영향, 선행 조건을 주석으로 적고 실행 여부와 검증 범위를 구분한다.

## Quest 카메라 영상

```bash
# native start가 카메라·영상까지 켠다. 실행 중인 세션이면 재사용한다.
rebot-vr start

# 현재 카메라별 나이/shape/단위, Quest 영상 연결과 인코더 확인
rebot-vr media status

# native 실행 중에는 LeRobot 세션 로그를 표시한다.
rebot-vr media logs

# native 실행 중 media start는 동일 세션 상태만 반환한다. 카메라를 추가로 열지 않는다.
rebot-vr media start
```

Quest 앱: **Controller Send ON**, 영상은 **ZEDMINI → Listen → 192.168.50.146**. 양눈에 영상이 나뉘어 보이면 **오른쪽 컨트롤러 B를 한 번 눌렀다 놓아 일반 영상 창으로 전환**한다. B는 표시 모드 토글이므로 이미 일반 창이면 누르지 않는다. 일반 창에서 왼손목 | 큰 전방 | 오른손목을 각각 한 번 표시한다. PC 송신기는 이미 한 장을 보내며, 헤드셋의 3D 표시 모드까지 원격으로 바꾸지는 않는다. 영상 표시를 켜는 것만으로 로봇이 활성화되지는 않는다. [표시 모드 근거와 확인 범위](quest-video-recording.md#2026-10-14-quest-양눈-분할-표시-확인).

native 실행 중 `media stop/restart`는 혼용을 거부한다. 위 전체 세션 `stop/restart`를 사용한다. 카메라만 별도로 쓰려면 native를 `stop`한 뒤 `media start/status/logs/stop/restart`를 쓴다. 독립 media 종료는 미저장 에피소드를 폐기하므로 먼저 저장 여부를 결정한다.

## 기본 / Stable 실행 구문 (사용자 지정)

XYZ 배율 1.5 · 집게 감쇠 0.75 · 이동/유지 토크 한도 3.5/1.0 N·m · linear 보간 · RGB-D 카메라 3대 · PC Rerun 표시.
`lerobot` conda 환경에서 아래 전체 구문을 실행한다.

```bash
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

## 정식 LeRobot CLI 직접 실행

**Quest 3가 리더이며, 양팔 RS와 전방 D555·양손목 D405의 컬러+뎁스를 한 세션으로 실행한다.** 아래 구문은 자동 토크 ON을 명시한다. 별도 배시 파일이나 추가 시작 명령은 필요 없다.

```bash
# 이전 세션이 실행 중인 경우 정리: HOLD 및 세션 종료. 토크 OFF 아님.
rebot-vr stop
conda activate lerobot

# 기존 IK/JTC를 Quest 리더로 사용하고, 관측·action을 정식 LeRobot 루프로 전달
# 카메라 준비 후 양팔·집게가 현재 실측 자세에서 자동 토크 ON/HOLD.
# Ctrl-C는 세션 종료/HOLD이며 자동 토크 OFF가 아니다.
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

`--robot.cameras`를 지정하면 저장된 `config/media.json`을 읽지 않고 명령의 설정을 사용한다. RGB·depth와 최소/최대 거리도 위 JSON이 실제 입력이다. `--robot.dds_interface_ip`는 D555 전용 NIC 주소다. `--robot.video_host`, `--robot.video_port`, `--robot.video_encoder`로 영상 서버를 설정할 수 있다. 카메라 옵션을 생략한 이전 구문만 기존 설정 파일을 사용한다.

실행 후 Quest에서 **Controller Send ON → 양손 grip을 놓고 Y → X → grip을 누른 동안 조작**한다. 영상은 **ZEDMINI → Listen → `192.168.50.146`**이며, 양눈 분할로 보이면 **오른쪽 B를 눌렀다 놓아 일반 2D 창으로 전환**한다. 표시 배치는 왼손목 | 큰 전방 | 오른손목이다. PC 명령이 Quest 앱의 Send/Listen 버튼까지 자동으로 누르지는 않는다.

자동 ON을 생략하려면 위의 `true`를 `false`로 바꾼다. Ctrl-C는 모터 제어기/CAN도 닫고 마지막 모터 명령을 남긴다. 토크 OFF는 팔을 지지한 뒤 위의 명시적 OFF 명령으로 수행한다.

## 바이매뉴얼 캘리브레이션 — Star Arm 리더 / RS 팔로워

현재 매핑은 **left: `/dev/ttyUSB0` → `can1`**, **right: `/dev/ttyUSB1` → `can0`**이다.
아래 두 명령은 별도로 실행한다. `lerobot-calibrate`는 한 번에 리더 또는 팔로워 하나만 선택한다.
카메라와 VR 서버는 필요 없으며, CAN/리더를 사용하는 텔레옵은 먼저 종료한다.

**파일 생성만 하는 명령이 아니다.** 재캘리브레이션은 각 팔의 모든 모터 영점을 다시 설정한다.
팔로워 연결·캘리브레이션·종료 과정에는 토크 해제가 있으므로 양팔을 확실히 지지한다.
각 팔의 안내가 나오면 공식 영점 자세에 맞추고 **집게를 완전히 닫은 상태**에서 Enter를 누른다.
기존 파일 재사용 질문에서 Enter만 누르면 재사용한다. 새 영점 설정을 하려면 `c` + Enter를 입력한다.
왼팔 다음 오른팔 순서로 진행되며, 아래 구문을 추가했다고 현재 캘리브레이션이 변경되지는 않는다.

```bash
conda activate lerobot

# 1. Star Arm 양팔 리더 캘리브레이션
lerobot-calibrate \
  --teleop.type=bi_rebot_102_leader \
  --teleop.id=bi_leader \
  --teleop.left_arm_config.port=/dev/ttyUSB0 \
  --teleop.right_arm_config.port=/dev/ttyUSB1

# 2. RS 양팔 팔로워 캘리브레이션 (CAN 인터페이스가 UP인 상태)
lerobot-calibrate \
  --robot.type=bi_rebot_b601_follower \
  --robot.id=bi_follower \
  --robot.left_arm_config.motor_family=rs \
  --robot.left_arm_config.port=can1 \
  --robot.left_arm_config.can_adapter=socketcan \
  --robot.right_arm_config.motor_family=rs \
  --robot.right_arm_config.port=can0 \
  --robot.right_arm_config.can_adapter=socketcan
```

텔레옵과 동일한 ID를 사용한다. 각 팔의 실제 ID는 리더 `bi_leader_left` / `bi_leader_right`,
팔로워 `bi_follower_left` / `bi_follower_right`이며, 저장 경로는 실행 로그에 표시된다.
현재 그리퍼 문제의 원인이 캘리브레이션 오류로 확정된 것은 아니다.

## Star Arm 리더 — 양팔 RS + RGB-D 3대 + Rerun

Star Arm 두 대를 `bi_rebot_102_leader`로 사용한다. 현재 좌우 이름 기준으로
좌측은 `/dev/ttyUSB0 → can1`, 우측은 `/dev/ttyUSB1 → can0`이다.
USB 재연결 후 포트 번호가 바뀔 수 있으므로 위 CAN 준비 항목과 실제 연결을 확인한다.
기존 `bi_leader` / `bi_follower` 캘리브레이션 ID를 유지한다.

```bash
# 기존 VR 세션의 CAN·카메라 연결을 정리한 뒤 실행한다. 토크 OFF 명령은 아니다.
rebot-vr stop
conda activate lerobot

# Star Arm 양팔 리더 + RS 양팔 팔로워, 카메라 3대 RGB/depth, PC Rerun
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 \
lerobot-teleoperate \
  --robot.type=bi_rebot_b601_follower \
  --robot.id=bi_follower \
  --robot.left_arm_config.motor_family=rs \
  --robot.left_arm_config.port=can1 \
  --robot.left_arm_config.can_adapter=socketcan \
  --robot.right_arm_config.motor_family=rs \
  --robot.right_arm_config.port=can0 \
  --robot.right_arm_config.can_adapter=socketcan \
  --robot.cameras='{"front":{"type":"intelrealsense","serial_number_or_name":"262522301213","width":896,"height":504,"fps":30,"use_rgb":true,"use_depth":true,"depth_min_m":0.5,"depth_max_m":1.5}}' \
  --robot.left_arm_config.cameras='{"wrist":{"type":"intelrealsense","serial_number_or_name":"262622274935","width":640,"height":480,"fps":30,"use_rgb":true,"use_depth":true,"depth_min_m":0.07,"depth_max_m":0.5}}' \
  --robot.right_arm_config.cameras='{"wrist":{"type":"intelrealsense","serial_number_or_name":"262422272015","width":640,"height":480,"fps":30,"use_rgb":true,"use_depth":true,"depth_min_m":0.07,"depth_max_m":0.5}}' \
  --teleop.type=bi_rebot_102_leader \
  --teleop.id=bi_leader \
  --teleop.left_arm_config.port=/dev/ttyUSB0 \
  --teleop.right_arm_config.port=/dev/ttyUSB1 \
  --fps=30 \
  --display_data=true
```

이 구문은 LeRobot의 직접 리더/팔로워 경로다. Quest용 IK·보간·XYZ 배율·영상 송신·햅틱 옵션은 적용하지 않는다.
집게는 이 팔로워의 원본 RS 제어 설정을 사용한다. 2026-10-22 요청에 따라 직접 팔로워 구현을
LeRobot `ca69a2068462a37f7cdcb74180927a2f863d2bf7` 원본으로 복원했다.
**Star Arm 경로는 시작 시 전체 disable 후 모드 설정·enable, 종료 시 기본 토크 OFF와 오류 초기화,
집게 피드백 오류 시 전체 disable도 원본대로 동작한다.** VR의 종료/HOLD 동작과 다르다.
VR(`robot.type=rebot_vr`)의 전용 출력 제어기·토크 처리에는 변경이 없다.
원본 회귀 테스트만 수행했으며 이 복원 후 실물 텔레옵은 실행하지 않았다.

## LeRobot VR 녹화 전체 구문

기본/Stable 텔레옵과 동일한 로봇·카메라·집게 설정으로 녹화한다.
아래 task 문구는 예시이므로 실제 수행할 작업으로 바꾼다. 자동 Hugging Face 업로드는 끈다.
60초 × 10개 에피소드, 에피소드 사이 환경 정리 시간은 15초다. 정리 시간에도 텔레옵은 동작한다.
새 실행마다 날짜·시간 폴더를 만들며, 같은 데이터셋 이어쓰기는 이 구문의 범위가 아니다.
기존 텔레옵이 실행 중이면 먼저 `rebot-vr stop` 후 conda `lerobot`에서 실행한다.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 \
lerobot-record \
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
  --dataset.repo_id=JIN9811/rebot_vr \
  --dataset.root="/home/jin/rebot_lerobot/recordings/vr/$(date +%Y%m%d_%H%M%S)" \
  --dataset.single_task="Pick up the object and place it in the target location" \
  --dataset.fps=30 \
  --dataset.num_episodes=10 \
  --dataset.episode_time_s=60 \
  --dataset.reset_time_s=15 \
  --dataset.push_to_hub=false \
  --display_data=true
```

키보드 오른쪽 화살표: 현재 녹화/정리 구간을 일찍 마친다.
왼쪽 화살표: 현재 에피소드를 버리고 재녹화한다. Esc: 녹화 종료 요청.
Quest 녹화 버튼도 연결되어 있다(현재 PC 코드에 적용, 실물 입력 시험은 별도).
- 좌측 조이스틱 오른쪽: PC 오른쪽 화살표와 동일. 현재 녹화/정리 구간 종료.
- 좌측 조이스틱 왼쪽: PC 왼쪽 화살표와 동일. 현재 미저장 에피소드 폐기 후 재녹화.
- 구간이 바뀌면 스틱을 중립으로 돌린 뒤 다시 기울인다. 중립은 |axisX| ≤ 0.25, 입력은 |axisX| ≥ 0.75다. B의 영상 전환, X/Y·그립·트리거는 유지된다.
- 일반 텔레옵/추론에서는 녹화 버튼 처리가 활성화되지 않는다. 추가 CLI 옵션·APK 수정은 필요 없다.
- 첫 녹화는 기존대로 자동 시작한다. 저장된 이전 에피소드 탐색/삭제 버튼은 아니다.
정상 종료는 기존 연결 정리 경로를 사용하며 자동 토크 OFF는 하지 않는다.

검증 범위: 현재 설치 소스의 RecordConfig 옵션 해석. 실물 녹화·저장된 RGB-D 재생은 미검증.
팔 관절은 기존 ROS rad, 집게는 기존 ROS 좌표 m다. depth는 float32 metre 입력이며
기본 depth 비디오 인코더에서 양자화되어 저장되므로 원본 float32 무손실 저장으로 간주하면 안 된다.

## PC Rerun 뷰어 함께 실행

기본 구문에도 `--display_data=true`가 포함되어 있다. 아래는 같은 설정의 전체 구문이다. 기본 표시 모드는 `rerun`이며, 카메라·로봇·VR 옵션은 동일하다.

```bash
# 이전 세션이 실행 중인 경우 정리: HOLD 및 세션 종료. 토크 OFF 아님.
rebot-vr stop
conda activate lerobot

# Quest VR 텔레옵·RGB-D 3대·Quest 영상과 함께 PC Rerun 뷰어 표시
# 카메라 준비 후 양팔·집게가 현재 실측 자세에서 자동 토크 ON/HOLD.
# Ctrl-C는 세션 종료/HOLD이며 자동 토크 OFF가 아니다.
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

Rerun 표시를 끄려면 마지막 옵션만 `--display_data=false`로 바꾼다. 이 옵션은 데이터셋 녹화를 시작하지 않는다. 문서의 명령만 추가했으며 이 갱신에서 로봇이나 뷰어를 실행하지 않았다.

## 최종 전송각 보간 선택

위 전체 구문은 보간 전 동작을 유지하도록 `none`이다. 보간을 사용할 때는 **위 구문의 두 옵션 줄만 교체**한다. 아래 조각만 단독으로 실행하는 명령은 아니다.

```bash
# Linear: 마지막 실제 전송각 → 새 목표각을 일정 비율로 나눔 (30Hz 목표 / 기존 100Hz 송신)
  --robot.command_interpolation=linear \
  --robot.command_interpolation_duration_s=0.0333333333 \
```

```bash
# Quadratic: 같은 두 끝점 사이에서 진행률 t² 적용 (느리게 시작, 뒤로 갈수록 빠름)
  --robot.command_interpolation=quadratic \
  --robot.command_interpolation_duration_s=0.0333333333 \
```

```bash
# 보간 없이 기존 최종 관절각 그대로 전송 (옵션을 생략해도 이 모드)
  --robot.command_interpolation=none \
```

`--fps=60`으로 목표를 전달한다면 구간 시간은 `0.0166666667`로 맞춘다. 이 값은 카메라 FPS가 아니라 **목표 전달 주기**에 맞춘다. 모드/구간 시간은 세션 시작 때 정하며, `rebot-vr start` 편의 명령은 기존대로 `none`이다. [원본 출처·정확한 수식·파일별 변경·HOLD 처리](command-interpolation.md).

## 기록 명령의 현재 범위

현재 native 연결 검증 범위는 텔레옵·영상이다. **native 실행 중 기존 `rebot-vr record`는 차단한다.** 별도 recorder는 native와 카메라를 중복으로 열 수 없으며, native `lerobot-record`의 저장/학습 연결은 아직 검증하지 않았다.

아래는 native를 종료한 뒤 별도 media에서만 사용하는 기존 명령이다. 기록은 최신 양팔 실측·적용 action·정상 토크 상태가 있어야 하므로, 독립 media만 켠 것으로 녹화 준비가 완료되지는 않는다.

```bash
# 독립 recorder의 상태 확인
rebot-vr record status
# 독립 recorder가 준비되었을 때만 새 에피소드 시작
rebot-vr record start --task "초록 블록을 파란 블록 위에 올리기"
# 현재 에피소드 저장; status=idle 및 episodes 증가로 완료 확인
rebot-vr record save
# 현재 미저장 에피소드 폐기
rebot-vr record discard
```

기존 저장 위치: `~/rebot_lerobot/recordings/vr/날짜-시간/`. 팔 rad, 집게 ROS 좌표m; 기존 degree 스키마와 다르다. depth를 metre로 읽을 때 `depth_output_unit="m"` 필요. [데이터 의미·구현 이력](quest-video-recording.md).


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


### 전체 세션 관리 (2026-10-16)

`lerobot-teleoperate --teleop.type=quest3 --robot.type=rebot_vr ...`도 동일한
준비/종료 코드를 사용하므로 `rebot-vr start`를 먼저 실행할 필요가 없다.
새 세션은 기존 모터 연결 → Quest 어댑터 → broker → ROS/RViz 컨테이너를
정리한 뒤 다시 실행한다. 실행 중인 XRoboToolkit 서비스는 재사용한다.
Ctrl-C 또는 텔레옵 정상 종료에서는 HOLD·카메라 종료 후 위 구성요소를 정리하되
XRoboToolkit 서비스는 유지한다. `rebot-vr stop`은 툴킷 서비스까지 종료한다.
토크 OFF, 오류 리셋은 자동 수행하지 않는다. 프로세스 종료는 모터 토크 상태의
실측 확인을 뜻하지 않는다. 카메라만 독립 실행한 `media` 세션은 별도 관리다.

`rebot-vr start`의 기본값은 30Hz, Rerun OFF, XYZ 1.0, 보간 none이며
카메라는 저장된 프리셋을 사용한다. 직접 입력했던 LeRobot 옵션을 기억하지 않는다.
원하는 XYZ·보간·카메라·Rerun 설정은 위 전체 LeRobot 명령에 지정한다.
`restart`와 `restart-control`은 전체 세션을 종료한 뒤 이 기본 start를 실행한다.
`status`에는 broker PID도 표시하고 `logs`에는 broker 로그도 포함한다.


## 집게 실물 감쇠·토크 한도 직접 지정

기존 `lerobot-teleoperate` 명령에 아래 세 줄을 추가한다. 표시한 값은 기존 기본값이며
양팔 집게에 동일하게 적용된다. 배율로 자동 변경되지 않는다.

```bash
  --robot.gripper_damping=1.5 \
  --robot.gripper_moving_torque_limit=3.5 \
  --robot.gripper_holding_torque_limit=1.0 \
```

- `gripper_damping`: 모터 내부 MIT 속도 감쇠 Kd. 입력 범위 0~5.
- `gripper_moving_torque_limit`: 측정 이동 속도가 0.25rad/s보다 클 때 PC 임피던스 토크 항의 절댓값 상한(N·m).
- `gripper_holding_torque_limit`: 나머지 구간의 상한(N·m). 정지 상태에서 출발할 때도 적용된다.
- 두 토크 옵션의 입력 범위는 RS-00 SDK 명령 범위인 0~14N·m다. 이는 연속 운전 권장값이 아니다.
- 토크 한도는 PC가 보내는 토크 항에 적용된다. 모터 내부 감쇠 항까지 합친 실제 토크나 손끝 힘을 보장하는 값은 아니다.
- 낮은 감쇠는 운동 저항을 줄이지만 정지·진동 특성이 달라진다. 실제 여닫는 속도를 일정 배율로 보장하지 않는다.

다음 새 LeRobot 세션에서 적용된다. 별도 `rebot-vr start`와 독립 토크 명령은 기존 기본값을 사용한다.
`rebot-vr status`의 모터 상태 `gripper_control`에서 적용값을 확인할 수 있다.

## Quest 집게 접촉 햅틱

PC 측은 기존 VR 텔레옵/레코딩 경로에서 접촉 추정 이벤트를 전송한다. 별도 CLI 옵션은 없다.
Quest에는 `quest-addon/RebotGripperContactHaptics.cs`를 포함해 Windows에서 빌드한 APK가 필요하다.
기존 APK는 새 이벤트를 받아도 진동하지 않는다. 해당 손에 강도 0.3 / 100ms로 한 번 진동한다.
접촉은 위치·속도로 추정하므로 마찰이나 걸림도 알림을 만들 수 있다.
코드·빌드 절차·검증 범위: [집게 햅틱과 녹화 조작](gripper-contact-haptics-handoff.md).


## 양팔 D405 GraspNet + MoveIt 계획 전용

양쪽 촬영·추론 전체 구문, 후보 선택 메뉴, 종료 방법은 [GraspNet 계획 문서](graspnet-moveit.md#실행)를 참고한다.

```bash
# 기존 rebot-planning 컨테이너가 켜져 있어야 함. domain 74, 모터 실행 없음.
# 이미 켜져 있으면 중복 실행하지 않음. 종료: 이 명령 터미널에서 Ctrl-C.
docker exec -e ROS_DOMAIN_ID=74 rebot-planning bash -lc \
  'source /workspace/install/setup.bash; exec ros2 launch rebot_vr_mock grasp_planning.launch.py'
```

공식 CAD 장착값만 적용된 상태이며 hand-eye 검증 전이다. 현재 실측 시작 자세의 충돌/관절 하한 문제는 문서에 기록했다.

## MoveIt 실물 중력보상 (2026-10-30)

현재 물리 planning 세션은 Pinocchio 중력보상 계산 노드와 `hardware_sink.py --gravity-compensation`을 함께 사용한다. 이미 owner가 실행 중이면 중복 실행하지 않는다. 이 옵션은 LeRobot CLI 옵션이 아니다. 재시작 시 보상 토크를 고정 torque로 잘못 재사용하지 않도록 중력보상 옵션과 계산 노드를 함께 유지해야 한다. 구현·검증·현재 범위는 [gravity-feedforward.md](gravity-feedforward.md)를 참조한다.

### MoveIt 계획 실행의 관절별 목표 속도

실물에서 끊김이 악화돼 현재 물리 planning owner의 `--trajectory-velocity`를 해제했다. 목표각은 기존 `/joint_states`에서 받고 MIT 목표 속도는 0이다. 실험용 옵션을 활성화하면 JTC가 계산한 목표 속도를 MIT에 전달하지만, 현재 사용하지 않는다. `--preserve-planning-support`와 direct 입력에서만 사용한다. LeRobot/VR 기본 명령에는 추가하지 않는다. 실행 중인 owner를 중복 실행하면 안 된다. [입력 경로·전환 동작·검증](trajectory-velocity.md)을 참조한다.

### MoveIt 전체 궤적의 로컬 시간 샘플링 (실물 비교용)

**적용 중단·원복됨.** 현재 수동 planning 세션은 `--local-trajectory`와 `local_trajectory:=true`를 모두 사용하지 않는다. 기존 JTC 목표각 입력 + MIT 속도 0으로 실행한다. 이전의 `--trajectory-velocity` 중계는 꺼져 있다. LeRobot/VR/Star Arm 기본 구문은 변경하지 않는다. 적용·원복·오프라인 검증과 한계는 [local-trajectory.md](local-trajectory.md)를 참조한다.

### 실물 MoveIt 시작·정지·상태 확인

VR 텔레옵과 별개의 관리 명령이며 conda 활성화나 cd 없이 사용한다.

```bash
rebot-planning start       # 실제 OFF이면 조건부 오류 리셋 후 실측·MoveIt·중력보상·RViz 시작
rebot-planning status      # 연결·오류·HOLD·중력보상 확인
rebot-planning logs        # 최근 로그
rebot-planning hold        # 이동 중단, 지지 목표 유지
rebot-planning torque on --arm both  # ON/HOLD 복원 후 플래닝 재개
rebot-planning stop        # HOLD 후 연결·프로세스 종료. 토크 OFF 아님
rebot-planning restart     # 정지 후 다시 시작. 같은 조건부 리셋 포함, 자동 토크 OFF 없음
rebot-planning start --no-auto-reset-errors  # 자동 오류 리셋을 생략하고 시작
rebot-planning rviz        # 같은 검색/놓기 창·메뉴 열기. 기존 창/worker는 재사용

# 양팔을 받친 뒤에만 토크 해제. left/right/both 지정 가능
rebot-planning torque off --arm both
rebot-planning reset-errors --arm both  # 실제 OFF 상태일 때만 리셋
# start/restart의 자동 리셋도 이 기존 절차를 사용한다.
# 실제 ON/HOLD 또는 응답 없음이면 자동 OFF/강제 리셋하지 않고 중단한다.
```

start/restart/rviz는 현재 사용하는 검색·놓기 창 하나로 통일했다. 검색 메뉴 worker도 없으면 함께 시작하고, 촬영·이동은 사용자가 메뉴를 눌러야 시작한다. 기존 Place와 별도 면 지정 Place 모두 유지한다.

MTC 에디터(8787), 실행 대상 중계 서버(8790), 작업셀 형상 서버(8795)도 함께 준비한다. 기존 서버·저장 작업·컨테이너는 재사용한다. RViz의 `Open MTC Editor`도 중계 서버와 에디터를 준비한 뒤 기존 작업판을 열며, 새 작업을 자동 생성하지 않는다. 에디터 준비 여부는 브라우저와 같은 대상 헤더로 저장 작업 API를 확인하므로 모터가 HOLD여도 목록과 편집은 가능하다.

플래닝은 기존 OMPL을 사용한다. [상세 동작 및 검증 범위](planning-commands.md).

Ruckig 스무딩은 사용자 요청으로 철회했다. 현재 기존 OMPL/TOTG 및 양팔 `both_arms`를 사용한다. [시험 및 철회 기록](ompl-smoothing.md).

현재 물리 OMPL의 목표점 시간 간격은 **10ms**다. 변경 전 계획 대신 **Plan을 새로 생성**해야 적용된다. 모터 전송 주기는 이번 변경에 포함되지 않는다. [설정·검증](planning-commands.md).

## D405 탐색 영역과 집기 backend

300×300mm, 테이블 앞쪽 변에서 200mm 안쪽. [사용 방법·설정·검증](grasp-search.md).

```bash
# 탐색 UI 시작: 이 명령 자체는 로봇을 움직이지 않음
rebot-grasp start
# 검색 RViz 열기: 영역 우클릭 → Left/Right arm → 3-view scan / 3-view scan and PICK
rebot-grasp rviz
# 상태 확인
rebot-grasp status
# 검색만 정지·종료 (토크 OFF 없음, 기존 planning 유지)
rebot-grasp stop
```

### 지정 영역 3시점 촬영·집기 — 양팔 선택

```bash
source /opt/ros/jazzy/setup.bash
# 왼팔: 윗면·앞 대각선·오른 대각선 촬영 → 공통 STL 자세 검증 → 홈. 집게 미작동.
ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ros2 service call /grasp_search/left/scan std_srvs/srv/Trigger '{}'
# 오른팔: 같은 3시점 스캔. 두 팔을 동시에 요청하지 않음.
ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ros2 service call /grasp_search/right/scan std_srvs/srv/Trigger '{}'
# 왼팔: 새 3시점 촬영·검증 → 집기 → 5cm 상승 → 홈. 실제 집게 작동.
ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ros2 service call /grasp_search/left/pick std_srvs/srv/Trigger '{}'
# 오른팔: 새 3시점 촬영·검증 후 실제 집기. 이미 잡고 있는 시편이 있으면 거부함.
ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ros2 service call /grasp_search/right/pick std_srvs/srv/Trigger '{}'
# 탐색/집기 정지. 토크 OFF 아님.
ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ros2 service call /grasp_search/stop std_srvs/srv/Trigger '{}'
```

진행 상태는 `rebot-grasp status`. 서비스의 accepted는 완료가 아니며 `PICK_DONE`도 접촉 추정 기반이므로 실제 물체가 잡혔는지 확인한다. 카메라는 아직 CAD 기준 외부 파라미터이고 hand-eye 보정은 미완료다.

## RViz physical gripper control

Planning Group: `left_gripper` or `right_gripper`. Start State: `<current>`. Goal State: `open`, `half_open`, or `closed`. Click Plan, then Execute. These route to physical gripper action proxies using the existing motor owner; no separate CAN connection or torque switching. Arbitrary targets must keep the two finger joints coupled (joint2 = joint1), within the native 0–270 degree motor range. Execution success requires measured arrival; an object preventing closure can yield a gripper-only goal tolerance failure. Opening does not automatically detach an object in the planning scene.

### 저울 자동 위치 갱신 — 현재 카메라 자세에서 촬영
```bash
# 기존 MoveIt이 켜져 있고, 왼팔 D405에 저울 본체·짐판이 보이며 양팔이 정지한 상태에서 실행.
# RGB-D 3회 촬영 → 태그 없는 형상/색 검출 → 기존 장면의 저울 위치 갱신.
# 팔 이동·토크 변경 없음. 다른 카메라 촬영/탐색과 동시 실행하지 않음.
rebot-grasp locate-scale
```
검출 실패 시 기존 위치 유지. 현재 위치 추정은 실험 단계이며 실제 안착 정확도는 미검증. 상세: `scale-scene.md`.

## 상위 에이전트용 물품 위치 갱신 — 가상 검증 / 실물 준비

2026-11-03: 아래 `update` 명령은 기존 검출기로 초기 위치를 구한 뒤, 여러 시점 점군을 고정 실측 기준 점군과 정합해 최종 위치를 갱신한다. 명령 옵션은 그대로다. 기준 생성·저장 데이터 재생 구문은 [연구 문서의 저장 데이터 재현 절](object-localization-research.md#저장-데이터로-재현--로봇-이동-없음)에 있다.

기본은 가상 backend다. 실물 motor owner를 시작·리셋·토크 변경하지 않는다. 내부 TSDF/점군은 화면에 게시하지 않고 등록된 물품 모델만 갱신한다. 현재 지원 물품은 `scale_01`이며 프린터는 모델·인식기 등록 전에는 거절한다. [연구 근거·구현·검증](object-localization-research.md).

```bash
# 터미널 1: 가상 작업 API 시작. Ctrl-C로 서버 및 진행 중 가상 작업 종료.
rebot-objects serve --backend simulation

# 터미널 2: 지원 기능 확인
rebot-objects capabilities

# 가상 양팔 선택 → 관측 → 위치·내부 지도 갱신 (실물 이동 없음)
rebot-objects update scale_01 --views 2

# 응답의 job_id를 넣어 결과 확인 / 해당 작업 취소
rebot-objects status <job_id>
rebot-objects cancel <job_id>

# 저장 RGB-D로 실제 검출기·TSDF까지 재생하려면 서버를 아래 구문으로 시작
# 같은 시점의 3프레임 데이터이며, 실제 양팔 다시점 검증 데이터는 아님.
rebot-objects serve --backend simulation --replay "/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/.runtime/scale-localization/20261102-223328-f443f8"

# 설치 파일과 의존성만 확인: 모터·카메라 연결 없음
rebot-objects ready --software-only

# 실물 상태 및 ROS endpoint 조회만 수행. 이동·토크·오류 리셋 없음.
# ready_for_scan:true가 실제 스캔 제출 조건. false이면 출력에 표시된 원인부터 해결.
rebot-objects ready

# 추후 실물 테스트: 기존 Planning을 정상 상태로 준비한 후 사용.
# 이 서버를 켜는 것만으로 로봇이 움직이지 않음.
# 새 planning proxy가 로드되어야 함. 스캔 중 일반 Execute는 예약으로 거절됨.
# VR 모드 전환·직접 모터 명령을 동시에 실행하지 않음.
# 이번 구현 턴에는 아래 hardware backend를 실행하지 않았음.
rebot-objects serve --backend hardware

# 실물 상태에서 계획 후보만 평가: 이동·촬영·장면 갱신 없음
rebot-objects update scale_01 --views 2 --plan-only

# 실제 자동 스캔 시작: 이 명령은 로봇을 움직이며 양팔 중 적합한 팔을 선택함.
rebot-objects update scale_01 --views 2
```

AX4LAB에서 사용할 HTTP 요청 예시(현재 실행 중인 서버 backend를 먼저 확인):

```bash
curl http://127.0.0.1:8768/v1/capabilities
curl -X POST http://127.0.0.1:8768/v1/jobs \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: experiment-001-scale-refresh-001' \
  -d '{"task":"update_object_pose","object_id":"scale_01","views":2}'
```

동일 키·동일 요청은 재실행하지 않는다. 새로운 스캔은 새로운 키를 사용한다. 서버는 loopback에서만 수신한다. `object-scan-blocked.json`이 존재하면 이전 이동 또는 장면 반영 결과가 불확실하므로 실제 결과를 확인하기 전 파일만 지우고 재시도하지 않는다.


### 물품 갱신의 현재 준비 범위 (2026-11-03)

- 실물 실행 코드·의존성 준비와 가상 양팔/두 시점 통합 검증 완료. 실제 모터·카메라를 이용한 자동 스캔은 아직 실행하지 않음.
- 이번에 기존 실물 세션을 리셋하거나 재시작하지 않았으므로, 남아 있는 `Stale gravity feedforward` HOLD를 기존 절차로 복구하고 다음 Planning 실행에서 새 proxy를 로드해야 함. `ready`에서 `fault_clear`, `idle`, `scan_reservation_proxy`를 확인.
- 실물 시작점은 기존 MIT 유지 명령, 촬영 좌표는 실측 FK를 사용. 토크/gain/보간 파라미터는 변경하지 않음.
- 실행 결과 불확실(`outcome_uncertain`/`update_uncertain`)이면 자동 재시도하지 않음. 취소 명령 전송만으로 물리적 취소 완료가 되는 것은 아님.
- AX4LAB 등록용 패키지: `integrations/ax4lab/rebot_objects/`. 배포·등록 방법은 `integrations/ax4lab/README.md`.
- 가상 실제 MoveIt/RGB-D 재현 전체 구문과 검증 근거: `docs/object-localization-research.md` §8. 합성 오차를 실물 교정 오차로 해석하지 않음.

## 오른팔 시편 → 저울 시험 (2026-11-03)

현재 실물 안착 검증 미완료. [구현·시험 결과](right-pick-scale.md)를 먼저 확인한다. 아래 명령은 모터를 켜지 않고 기존 physical planning에 탐색 worker만 연결한다. 반대 팔 worker가 이미 실행 중이면 전환을 거부한다.

```bash
# 오른팔 탐색 worker 시작 (즉시 이동 없음)
rebot-grasp start --arm right --grasp-backend yolo_obb
# 탐색 기능이 포함된 RViz 열기 (기존 기본 RViz를 교체)
rebot-grasp rviz
# 상태 확인
rebot-grasp status
```

이전 영역의 단일 스캔·저울 안착 메뉴는 제거했다. 저울 안착은 아래 저울 본체 메뉴를 사용한다. `yolo_obb`는 기존 ROS 서비스용 비교 backend이며 새 영역의 3시점 메뉴는 `yolo_foundationpose` 세션에서 사용한다.

### 저울 메뉴 — 가상 재생 / 실물 집기·안착

탐색 RViz에서 **저울 본체 우클릭**:

- **Replay pick to scale (VIRTUAL ONLY)**: 저장된 접근·상승·저울 운반·하강·후퇴 경로를 `Scale Virtual Replay` 표시에서 재생한다. MotionPlanning 재생 슬라이더와 독립적이며 다시 선택하면 처음부터 재생한다. 모터·그리퍼·토크 명령을 보내지 않는다.
- **Pick and place on scale (REAL RIGHT ARM)**: 실제 오른팔로 기존 `pick_place` 작업을 실행한다. 현재 관절 상태에서 관측 위치로 이동하고 새로 촬영·정합·YOLO/OBB 추론·계획한 뒤 집기와 저울 안착을 실행한다. 작업자를 왼팔로 시작하면 메뉴도 `REAL LEFT ARM`으로 표시된다. 실행 중·모터 오류 등 기존 시작 조건은 그대로 적용된다.

[표시/실행 연결 상세](table-registration.md).

### YOLO/OBB 비교 경로 (기존 서비스)

2026-11-06부터 기본 backend는 `yolo_foundationpose`다. 기존 `yolo_obb`와 `graspnet`은 명시적으로 선택할 수 있지만 새 3시점 영역 메뉴에서는 실행하지 않는다. [YOLO/OBB 공식 코드 범위·설치·검증 결과](yolo-obb-grasp.md). 검출 성공과 실제 도달 가능한 집기 자세는 별도로 확인한다.

기존 YOLO/OBB는 물체 하나를 고른 뒤 같은 집기점에서 OBB 두 방향과 제한된 접근 기울기를 검사한다. 시편 메뉴 `Plan pregrasp ONLY (NO EXECUTE)`는 사전 접근 경로만 표시한다. 기존 `/grasp_search/pick` 서비스와 저울 메뉴는 유지한다. 실행 시 새 촬영과 계획을 거치며, 모든 후보가 실패하면 집기 이동을 시작하지 않는다.


### YOLO + FoundationPose (STL 기반 시편 자세, 2026-11-05)

```bash
# 검색 worker가 종료된 상태에서 새 인식 방식으로 시작. 모터 자동 이동 없음.
rebot-grasp start --arm right --grasp-backend yolo_foundationpose
# 창이 없을 때만 열기. 이미 열린 검색 RViz는 유지한다.
rebot-grasp rviz
rebot-grasp status
```

영역 우클릭 → `Left arm` 또는 `Right arm` → `3-view scan` / `3-view scan and PICK`. 첫 항목은 촬영·검증·홈복귀, 두 번째는 집기까지 실행한다. backend 기본값도 `yolo_foundationpose`다. 저울 안착은 기존 저울 메뉴, 기존 Place와 면 번호 Place는 주황색 공 메뉴를 사용한다. 잡고 있는 시편을 먼저 놓은 뒤 새 스캔을 시작한다. [모델·단위·설치·실제 검증 범위](foundationpose-grasp.md).

집기 순서: **윗면·앞 대각선·오른 대각선 촬영·점군 합치기 → 세 시점에서 같은 STL 자세 검증 → 집기 → 5cm 상승 → 홈복귀**. 저울 안착은 안착·후퇴 뒤 홈복귀한다. 작업 실패 시에도 모터 정상·정지가 확인되면 충돌 검사 후 홈복귀를 한 번 시도한다. Stop·모터 오류·미확인 정지 상태에는 강제 복귀하지 않는다. 집게 HOLD와 부착 시편을 유지한다. 상판과의 모델 겹침은 최대 3mm까지 Z 높이 보정으로 허용하며 보정 후 깊이 검사를 다시 한다. 이전 `Start search`, `Capture current pose`, 단일 촬영 항목은 영역 우클릭 메뉴에서 제거했다.

### 공으로 지정한 XYZ에 현재 시편 놓기 (2026-11-06)

기존 검색 RViz의 **주황색 공**을 XYZ로 드래그 → **Set Z = 0** → **Plan placement (NO MOTION)** 또는 **Place held specimen (RIGHT ARM)**. 이 두 기존 메뉴는 촬영 당시 지지면을 수평으로 놓고, 선택된 면 번호의 영향을 받지 않는다.

면을 지정하려면 **Set UP face number…**로 1~6 입력 후, **Plan placement with UP face N (NO MOTION)** 또는 **Place held specimen with UP face N (RIGHT ARM)**을 사용한다. 번호는 위로 향할 CAD 면: 1=+X, 2=−X, 3=+Y, 4=−Y, 5=+Z, 6=−Z. FoundationPose로 인식해 잡고 CAD 출처가 저장된 시편이 필요하다. 직접 놓기 → 1회 인계 → 2회 재파지 순서로 찾고, 내려놓기·집게 열기·후퇴·홈복귀까지 전부 계획된 뒤 실행한다. **Plan all 6 UP faces (NO MOTION)**은 현재 파지 상태에서 여섯 면을 모두 계획만 한다. 양팔 인계 실행 경로는 연결했으며 실제 건네잡기는 아직 검증 전이다. 공 이동·면 입력만으로는 움직이지 않는다. [자세한 사용법](held-placement.md).

## Spinodoid 6면 배치·양팔 인계 (가상 전용)

[모델·면 번호·동작 순서·검증 범위](spinodoid-bimanual.md)

가상 공 우클릭 **Set UP face number…**에서 번호 입력 → **Pick and place here (UP face N, virtual)**로 선택한 면을 위로 놓는다. 입력·드래그 후 선택값이 저장된다.

아래 명령은 전용 domain176만 사용하며 실물 모터를 켜지 않는다. [자세한 사용법](spinodoid-bimanual.md).

```bash
# 가상 MoveIt·RViz·시편 및 놓기 공을 시작
rebot-reorient start
# 6면 모두, 양팔 인계를 포함해 계획
rebot-reorient plan --handover
# 진행/완료 확인
rebot-reorient status
# 6면 순차 재생
rebot-reorient replay
# 1번(+X) 면이 위로 오도록 한 경로만 재생
rebot-reorient replay --face 1
# 가상 작업만 중단
rebot-reorient pause
# 가상 창과 가상 프로세스 종료
rebot-reorient stop
```

## RViz Go Home (2026-11-10)

화면의 **Robot Home** 패널에서 `Left arm` / `Right arm` / `Both arms`를 고르고 **Go Home**을 누른다. 양팔은 왼팔, 오른팔 순서로 기존 MoveIt 경로 계획·충돌 검사·실물 전송 경로를 통해 홈으로 복귀한다. 집게 열림, 시편 부착 정보, 토크와 MIT 설정은 유지한다. 첫 팔이 실패하면 다음 팔을 실행하지 않는다.

클릭 요청 수락은 완료가 아니다. 패널의 `HOME_DONE`이 실측 홈 복귀 확인 결과이며, 기존 기준인 관절 오차 3도 이내를 확인한다. 실행 중 중복 요청은 거부하며, worker 연결이 없거나 상태가 오래되면 버튼을 비활성화한다. 기존 관절 범위/충돌/오류 잠금은 우회하지 않고 실패 이유를 표시한다. 창을 여는 것만으로 복귀하거나 모터를 켜지 않는다.

구현: `src/rebot_rviz_controls` RViz 패널 → `/grasp_search/home_left`, `/grasp_search/home_right`, `/grasp_search/home_both` (`std_srvs/Trigger`) → 기존 `tools/grasp_search.py` 작업 큐와 `return_scan_home()`. 별도 CAN 제어기를 만들지 않는다. 패널이 닫혀도 이미 수락된 이동을 자동 취소하지 않는다.

## RViz 저장 자세·장면 (SQLite)

`MotionPlanning → Context → Connect`로 저장소에 연결한다. Host는
`/workspace/.runtime/warehouse/moveit.sqlite3`, 플러그인은
`warehouse_ros_sqlite::DatabaseConnection`이며 포트는 사용하지 않는다.
`Stored States → Save Goal/Save Start`로 이름을 붙여 저장하고,
선택 후 `Set as Goal`로 목표를 불러온다. 불러오기만으로 로봇은 움직이지 않는다.
`Stored Scenes → Save Scene/Load Scene`은 충돌 장면 저장·복원이다.

설정: `config/warehouse.yaml`. 실파일은 실행 작업공간의
`.runtime/warehouse/moveit.sqlite3`에 남으며 컨테이너 재시작 후에도 유지된다.
DB는 Git에 포함하지 않는다. 다른 설치 위치로 옮긴 뒤에는 이전에 저장한 장면이
현재 실물 배치와 일치하는지 확인한다. MTC 설치나 작업 연결과는 독립된 기능이다.

빈 SQLite 컬렉션의 메타데이터 열 누락 문제([MoveIt #3607](https://github.com/moveit/moveit2/issues/3607))를
피하기 위해 시작 시 `warehouse_init`이 공식 Warehouse API로 임시 항목을 넣었다가
즉시 제거해 열을 초기화한다. 기존 자세·장면은 삭제하지 않는다.

## MTC: 저장 자세 1 ↔ 2를 10분 반복

DB의 `dual_rebot_rs_state_0000`을 State 1,
`dual_rebot_rs_state_0001`을 State 2로 사용한다. `both_arms`의 12개 팔 관절만
이동하며 집게는 변경하지 않는다. 속도/가속도 배율은 현재 플래닝 기준 1.0이며
URDF/MoveIt 관절 제한은 그대로 적용된다.

```bash
# 새 MTC 실행 기능을 반영해서 시작 (이미 실행 중인 세션은 restart)
rebot-planning start

# 저장 자세나 현재 자세가 바뀌었다면 작업을 다시 계획. 이동하지 않는다.
rebot-planning prepare-repeat

# 반복 중지 요청. 토크 OFF가 아니다.
rebot-planning stop-repeat
```

RViz 오른쪽 **Motion Planning Tasks**에서
**State 1 <-> State 2 | 10 min** 작업 행을 먼저 클릭하고, 오른쪽에 나타나는
`# 1 / cost ...` 해 행도 클릭한 뒤 **Exec**을 누른다. 최상위
`Motion Planning Tasks` 폴더나 개별 State 단계만 선택하면 전체 반복 실행이 아니다.
공식 패널은 해 행을 선택하지 않으면 Exec을 눌러도 요청을 보내지 않는다.
처음에는 현재 유지 목표 → State 1 → State 2 → State 1을 실행하고,
이후 State 2 → State 1을 반복한다. Exec 수락 시점부터 600초가 지나면
실행 중인 MTC 액션을 취소하고 종료 응답을 기다린다. 완료/중지 시 토크를
끄거나 자동 홈복귀하지 않는다. 오류·HOLD·피드백 상실 시 다음 반복은 중단한다.
모터 오류는 이 기능이 자동으로 리셋하지 않는다.

작업 생성은 공식 MTC `FixedState`/`MoveTo`/`PipelinePlanner(OMPL)`을 사용한다.
MTC 표준 Exec 액션 `/execute_task_solution`의 반복 래퍼가 공식
`move_group/ExecuteTaskSolutionCapability`의
`/mtc_native/execute_task_solution`을 순차 호출한다. 최종 실행은 기존
`physical_*_arm_controller` 액션 프록시와 단일 모터 제어기를 그대로 사용한다.
첫 시작은 실측에 맞춰 목표를 바꾸지 않고 현재 유지 중인 목표로 계획한다.
반복용 후속 단계는 직전 단계 결과에서 계획하며, 폐곡선의 관절 목표 오차를
1e-6 rad 이하로 확인한다. 준비 후 로봇이 다른 자세로 움직였으면 다시 준비한다.

공식 참고: [MTC 튜토리얼](https://moveit.picknik.ai/main/doc/tutorials/pick_and_place_with_moveit_task_constructor/pick_and_place_with_moveit_task_constructor.html),
[공식 MTC 실행 capability](https://github.com/moveit/moveit_task_constructor/blob/ros2/capabilities/src/execute_task_solution_capability.cpp).

MTC Exec 메시지는 RViz의 `DisplaySolution::fillMessage()`를 거치며 작업 ID와
표시용 메타데이터가 빠진다. 따라서 전체 메시지 해시로 실행을 거절하지 않고,
준비한 전체 경로의 관절각·속도·가속도·제어기·순서를 비교한다. 시간은 공식
변환의 부동소수점 반올림 1ns만 허용한다. 일치하면 저장된 원본 해를 실행하므로
패널에서 바뀐 scene diff를 실물 실행에 전달하지 않는다.
검증은 실제 설치된 RViz `DisplaySolution`의 변환 결과와 격리 ROS 액션 서버로 수행했다.
[공식 패널 Exec 코드](https://github.com/moveit/moveit_task_constructor/blob/ros2/visualization/motion_planning_tasks/src/task_panel.cpp),
[공식 실행 메시지 변환](https://github.com/moveit/moveit_task_constructor/blob/ros2/visualization/visualization_tools/src/display_solution.cpp).


### 포즈 저장·트래젝토리·공통 GUI 연결

```bash
# 현재 환경·지원 기능 조회
rebot-tasks connector
# 현재 실측 자세 저장: 팔과 그리퍼 포함
rebot-tasks pose save inspection --arm both
# 녹화만 시작. 티칭 모드/토크를 자동으로 켜지 않는다.
rebot-tasks trajectory record transfer --arm both
rebot-tasks trajectory status
rebot-tasks trajectory stop       # 종료 후 저장
rebot-tasks trajectory cancel     # 진행 중 녹화 폐기
rebot-tasks trajectory list
# 외부 ROS 플래닝 환경에 연결. 기존 콘솔 종료 후 사용.
rebot-tasks start --mode planning --external-planning --ros-domain 91
```

웹 상단 연결 표시 또는 RViz Teaching에서 같은 포즈·녹화 기능을 사용한다. BT의 **녹화 재생 / ReplayTrajectory**에서 녹화 ID와 속도(0.1~1.0)를 선택한다. [커넥터 API·Python 예제](gui-connector.md).


## AX4LAB Virtual Lab / 장면

```bash
ax4lab-scene start       # 장면 웹 + 실행 중 MoveIt 환경 연결 (모터 시작 없음)
ax4lab-scene status      # 웹/MoveIt/Isaac의 반영 revision
ax4lab-scene isaac       # Isaac 창 필요 시 실행
ax4lab-scene isaac-stop  # Isaac만 종료
ax4lab-scene restart     # 장면 웹만 재시작
ax4lab-scene stop        # 장면 웹/Isaac 종료, 기존 MoveIt 충돌 환경 유지
```

AX4LAB → Virtual Lab 또는 Serial QM100T → 전체 모델. 직접 주소는 http://127.0.0.1:8795/ , 모델 목록은 /library.html. 환경의 좌표 저장은 로봇 이동 명령이 아니다.
