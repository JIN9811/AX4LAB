# XRoboToolkit Quest 입력 연결

## 왜 교체했는가

이전 `web/index.html`은 컨트롤러 입력을 전송하지만 VR framebuffer 배경만 지워서 헤드셋에 검은 화면이 나타났다. 사용자가 이미 구현된 VR 텔레옵 프로젝트 재사용을 요청해 XRoboToolkit의 Quest 앱·ARM64 PC 서비스·공식 SDK로 입력 경로를 바꿨다. Meta의 그래픽 튜토리얼은 적용하지 않았다.

현재 경로는 **Quest XRoboToolkit 앱 → Wi-Fi → 공식 PC 서비스 → 공식 C SDK → Python 연결 어댑터 → 기존 인증 WebSocket → ROS supervisor → MoveIt Servo → 모의 양팔**이다. Quest 앱의 화면과 연결 UI를 직접 다시 구현하지 않는다.

원본 Python 텔레옵 예제는 Placo IK를 사용한다. 우리 구성은 이미 만든 MoveIt Servo와 supervisor의 clutch/제한을 사용하므로 원본 `BaseTeleopController`와 Placo를 통째로 실행하지 않는다. 공식 앱·서비스·SDK를 실제 재사용하며, 이 저장소에 새로 작성한 것은 입력 메시지 변환과 기존 mock 연결 코드다. 같은 상대 이동/스케일링을 두 번 적용하지 않는다.

## 사용한 배포본과 출처

| 항목 | 고정 버전 / 출처 |
|---|---|
| Quest 앱 | [XRoboToolkit-Quest 1.0.1](https://github.com/XR-Robotics/XRoboToolkit-Unity-Client-Quest/releases/tag/v1.0.1) |
| ARM64 headless PC 서비스 / C SDK | [PC-Service v1.0.0](https://github.com/XR-Robotics/XRoboToolkit-PC-Service/releases/tag/v1.0.0), deb 내부 버전 1.0.0.0 |
| 텔레옵 구조 참고 | [Teleop-Sample-Python](https://github.com/XR-Robotics/XRoboToolkit-Teleop-Sample-Python/tree/79e5cb8a56e3455515ce1b476e993c764ec58739), MIT |
| SDK 인터페이스 | 배포본 `SDK/include/PXREARobotSDK.h`; PC-Service Apache-2.0 |
| 메시지 스키마 확인 | Quest 소스 `TrackingData.cs`, `QuestTrackingDataSource.cs`, `Utils.cs`, 검토 커밋 `07a28333341629008187e988b73b48bced316092` |

GitHub release metadata SHA256과 다운로드 파일이 일치함을 확인했다.

- ARM64 deb: `532c605dfa1a02b05b7c285b856c91771c78623cded30ef5b16ea371de49ed5f`
- Quest APK: `c8a077451e7f6b66ca688668d7b32f5a6a6c19a8c0fa4657f2e1344493c174df`

바이너리는 저장소에 재배포하지 않는다. 원본 배포본·라이선스는 upstream 링크와 runtime 추출 디렉터리에 남아 있다.

## 변경 파일과 전후 차이

| 경로 | 변경 내용 |
|---|---|
| `rebot_vr_mock/xr_sdk.py` | 공식 C SDK의 원자적인 JSON callback을 ctypes로 수신. 헤드셋 ID, 원본 timestamp, focus/입력 모드, 두 컨트롤러를 함께 취급한다. 독립적으로 캐시된 pose getter들을 합쳐 가짜 최신 프레임으로 만들지 않는다. |
| `rebot_vr_mock/xr_input.py` | Quest JSON을 기존 `/vr/input` 형식으로 변환. metre와 xyzw quaternion을 보존하고 기존 WebXR 축 변환을 사용한다. SDK가 이미 Unity 좌표계 handedness를 변환하므로 추가 Z 반전은 하지 않는다. |
| `tools/xrobotoolkit_bridge.py` | 공식 SDK와 localhost 인증 WebSocket 연결. 시작할 때 HOLD reset 성공을 확인하고 입력을 받는다. grip/trigger와 X/Y 버튼을 전달한다. |
| `tools/calibrate_quest_clock.py` | 과거 시계 차이 조사용 도구. 현재 텔레옵은 이 도구와 보정 파일을 사용하지 않는다. |
| `tests/test_xr_input.py` | 양손, 원본 시간, stale/replay, focus, 누락된 손, 다른 장치, 버튼 edge, 복구, 큐 overflow 회귀 검사. |
| `tools/check_websocket.py` | 실제 WebSocket→ROS 검사에 XRoboToolkit 형식의 양손 합성 프레임을 추가했다. 실제 Quest 시험과 구분한다. |

`rebot_vr_mock/` 상대 경로는 `src/rebot_vr_mock/rebot_vr_mock/`를 뜻한다. 기존 B601 모델, 900×900×50 mm 테이블, RViz 설정, ROS controller와 LeRobot 환경은 변경하지 않았다.

## 설치 위치와 실행 상태

이 장비의 임시 runtime 루트:

`/home/jin/Documents/Codex/2026-10-08/w/work/xrobotoolkit-runtime`

- `service/opt/apps/roboticsservice/`: deb를 root 설치 없이 추출했다.
- `icu/usr/lib/aarch64-linux-gnu/`: Ubuntu 22.04용 서비스가 요구하는 `libicu70`. Ubuntu Jammy 공식 package metadata의 SHA256으로 확인하고 로컬 추출했다. 시스템 ICU 교체 없음.
- `venv/`: Python 3.12와 websockets 10.4. 기존 `lerobot` Conda 환경과 별개다.
- `adb/`: Ubuntu Noble 공식 ARM64 ADB와 필요한 라이브러리를 로컬 추출했다.
- `service.log`, `bridge.log`, `service.pid`, `bridge.pid`: 실행 로그/PID.
- `clock-calibration.json`: 과거 진단 자료. 현재 실행에는 필요하지 않다.

PC 서비스 SDK는 `127.0.0.1:60061`, Quest 연결은 TCP 63901로 동작하는 것을 관찰했다. Quest는 `192.168.50.103`, PC 서비스 선택 주소는 `192.168.50.146`이다. 현재 서비스는 자동 시작 등록을 하지 않았다.

서비스 실행 시 runtime 디렉터리를 `R`로 놓으면 필요한 환경은 다음과 같다.

```bash
R=/home/jin/Documents/Codex/2026-10-08/w/work/xrobotoolkit-runtime
S="$R/service/opt/apps/roboticsservice"
cd "$S"
LD_LIBRARY_PATH="$S:$S/lib:$S/SDK/arm64:$R/icu/usr/lib/aarch64-linux-gnu" ./RoboticsServiceProcess
```

기존 mock 그래프와 인증 bridge/localhost forwarding이 실행 중이어야 한다. 연결 어댑터는 별도 터미널에서 다음처럼 실행한다. 동시에 기존 웹페이지의 연결 버튼을 누르면 단일 조작자 인증에 의해 거절될 수 있다.

```bash
R=/home/jin/Documents/Codex/2026-10-08/w/work/xrobotoolkit-runtime
P=/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit
"$R/venv/bin/python" "$P/tools/xrobotoolkit_bridge.py" \
  --sdk "$R/service/opt/apps/roboticsservice/SDK/arm64/libPXREARobotSDK.so" \
  --token-file /home/jin/Documents/Codex/2026-10-08/w/work/quest-access/token.txt
```

현재는 USB 시계 보정이나 보정 파일 만료 검사가 없다. Quest timestamp는 프레임 순서 검사와 원본 메타데이터로 보존하고, 입력 끊김은 PC monotonic 수신 타이머로 판단한다.

## 헤드셋 사용 순서

1. Quest의 **알 수 없는 출처 → XRoboToolkit-Quest** 앱을 연다. 웹페이지는 사용하지 않는다.
2. PC 서비스 주소 `192.168.50.146`을 선택한다.
3. Tracking에서 **Controller**, **Send**를 켠다. **Switch w/ A Button**은 초기 시험에서 끈다.
4. 양손 컨트롤러를 잡고 깨운다. 실제 `Controller` 메시지의 pose와 버튼을 사용한다. 손 skeleton은 제어 입력으로 사용하지 않는다.
5. 양쪽 grip을 놓은 뒤 **왼쪽 X**를 눌러 mock 조작 활성화를 요청한다.
6. 각 손 grip을 90% 이상 누르는 동안 해당 팔을 상대 이동하고 trigger로 집게를 조작한다. **왼쪽 Y**는 HOLD reset이다.
7. 손실/복구 후에는 grip과 X를 놓고 다시 X로 활성화한다. FAULT면 Y reset부터 한다.

앱 설치에 USB를 사용했지만 pose 전송은 Wi-Fi로 이뤄지며 실행 중 USB 시계 보정은 필요 없다. 이후 USB를 분리해도 같은 LAN에서 통신한다. USB 없이 재설치하려면 무선 ADB 등 별도 설치 경로가 먼저 준비돼 있어야 한다.

## 시간·중단 처리와 제한

- [XRoboToolkit 기반 UR_ros2의 `_xr_is_fresh()`](https://github.com/jiaxuan0lin0/UR_ros2/blob/c788c92b0adaca7eadf5b3129500b3a9ff9945c7/src/teleop/teleop.py#L1299-L1314)를 참고해 source timestamp의 갱신과 PC `time.monotonic()` 경과 시간을 사용한다. 기본 timeout도 해당 프로젝트의 `XrConfig.timeout_sec=0.2`와 같은 200 ms다.
- `xr_input.py`에서 Quest 시각을 PC Unix 시각과 빼던 비교와 fixed offset을 제거했다. `/vr/input.timestamp`는 SDK callback 수신 시각을 PC 시간으로 표현한 값이며, 로컬 큐에서 대기한 시간은 차감한다. 원본은 `source_timestamp_ns`로 별도 보존한다.
- `control.py:INPUT_TIMEOUT_S`를 decoder, ROS InputGuard와 Supervisor가 공유한다. Servo/관절 피드백/TF의 100 ms 기준과 충돌·특이점 보호는 변경하지 않았다.
- 갱신이 200 ms 넘게 멈추거나 로컬 큐에서 200 ms 넘게 대기한 frame은 차단한다. 중복·역순 timestamp는 타이머를 갱신하지 않는다. focus 상실, Controller 누락, SDK disconnect는 reset/rearm을 요구한다.
- 참고 구현의 timestamp<=0 허용 및 timestamp 변화만 확인하는 부분은 그대로 복사하지 않았다. 이 연결은 유효한 양의 정수 source stamp 및 증가 순서를 요구한다. 공식 SDK와 기존 focus·버튼·큐 검사는 유지한다.
- 이 방식은 장치 시계 차이로 오인 정지하지 않지만, PC에 도착하기 전 네트워크에서 누적된 **절대 지연**을 증명하지 않는다. 카메라·로봇 데이터의 정밀 시각 정렬은 별도 동기화 과제이며 수신 시각을 촬영/생성 시각으로 표기하지 않는다.
- callback은 순서대로 처리한다. 용량 64 초과 시 모든 backlog를 폐기하고 fault barrier를 유지한다. 짧은 Y 누름/focus 상실을 마지막 pose로 덮어쓰지 않는다.
- 시작 시 인증 후 HOLD reset 성공을 기다린다. 이전 프로세스가 비정상 종료되어 supervisor가 TELEOP에 남아 있어도 재시작만으로 움직이지 않는다.
- **현재 upstream APK는 개별 컨트롤러의 tracking-valid 정보를 메시지에 넣지 않는다.** focus·입력 모드·데이터 시간·grip 검사는 가능하지만 손별 광학 추적 손실을 확실하게 판별할 수 없다. 이 단계는 mock 전용이며 실물 적용 전에 upstream 앱의 tracking flag 전달과 검증이 추가로 필요하다.
- Quest 1.0.1은 `GetActiveInputDevice()`에서 손 visual이 보이면 컨트롤러 연결보다 `Input=2`를 우선 반환한다. 실제 장비에서도 이 값인 동안 양쪽 grip/trigger 및 X/Y 변화가 수신됐다. 따라서 `Input=1`만 허용하던 초기 연결 조건을 수정해 `Input=1/2`에서 **양손 Controller payload가 모두 유효할 때** 받는다. Controller가 없거나 focus가 없으면 계속 거부한다. 이 수정은 원본 앱의 전역 모드 필드와 실제 컨트롤러 입력이 함께 존재하는 경우를 처리한다.
- 카메라 영상 스트리밍, LeRobot 기록, 실물 RS 제어는 이번 연결에 포함되지 않는다. 팔의 움직임은 기존 RViz에서 확인한다.

## 검증 기록

- ARM64 PC 서비스 실행 및 공식 C SDK의 실제 연결 callback 확인.
- Quest 3에 APK 설치 성공, 실제 Quest JSON 데이터 수신 확인.
- source clock 차이 실측; 실제 컨트롤러 버튼 변화와 `Input=2` 동시 발생 확인 및 처리 수정.
- 단위 검사 34개 통과.
- 합성 양손 frame → 실제 인증 WebSocket → ROS 전달 및 원본 timestamp 보존 통과. 이 검사는 자동 arm을 호출하지 않는다.
- 실제 Quest X 버튼으로 `TELEOP` 전환, 양손 grip으로 양팔 `allowed=true`, 실제 mock `/joint_states` 변화까지 확인했다. 35초 관찰에서 시작 대비 최대 관절 변화는 왼팔 0.0415365 rad, 오른팔 0.0391159 rad였다. 관찰 종료 시 HOLD이고 양팔 grip=false였다.
- 컨트롤러 이동 방향과 마주보는 베이스 좌표의 최종 정렬, 장시간 연속 조작, 손별 추적 손실은 추가 검증 대상이다. 짧은 연결·이동 확인을 실물 운용 검증으로 보지 않는다.

## 2026-10-11: RViz에서 잠깐 움직인 뒤 정지하는 현상

사용자 재시험에서 지속 조작이 되지 않았다. RViz 프로세스와 TF 구독은 살아 있었고, 실제 Quest 입력 중 `/joint_states`와 `/tf`가 함께 변했다. 40초 관찰에서 왼팔 최대 관절 변화 범위는 0.21149 rad, 오른팔은 0.15270 rad였다. 이것은 전달 경로가 잠깐 동작했다는 근거이며, 지속 조작 성공으로 해석하지 않는다.

서로 다른 두 정지 경로를 확인했다.

1. **입력 수신 중단:** SDK callback 간격이 약 130~168 ms로 벌어지는 구간이 반복됐다. PC Ethernet 인터페이스의 커널 수신 timestamp도 같은 시점에 벌어졌다. 25초 동안 Quest→PC TCP 데이터 패킷 2,258개 중 수신 간격 100 ms 초과가 42회였고 최대는 167.786 ms였다. 뒤늦게 도착한 frame의 원본 생성 간격은 약 11 ms여서 PC의 ROS/WebSocket 처리만으로 생긴 지연은 아니다. 약 10초 주기로 수초간 집중되는 패턴이 관측됐다. 정확한 무선/AP/송신 측 원인은 아직 미확정이다. 20 Hz ping을 보내는 비교 시험에서도 지연은 남았고 RTT 최대 353 ms였다. 입력 유효기간 150 ms를 늘리거나 자동 재활성화하지 않았다.
2. **특이점 정지:** MoveIt이 `right: Very close to a singularity, emergency stop`을 보고해 FAULT로 전환됐다. 이전 ready 자세의 실제 MoveIt Jacobian condition number는 양팔 모두 26.9124로, hard stop 30에 가까웠다. 단순히 통신만 복구해도 이 정지는 발생할 수 있다.

자세 수정은 다음 경로에 적용했다.

- `src/rebot_vr_mock/rebot_vr_mock/model.py`: `INITIAL`을 `(0, 0.9, 1.5, -0.3, 0.3, 0)`에서 `(0, 1.2, 0.9, 1.2, 0.3, 0)` rad로 변경했다. 새 자세의 condition number는 양팔 13.4134, 모델의 최소 비제외 링크 간격은 약 9.00068 mm다. 양팔과 테이블을 포함한 충돌 검사를 통과한 mock 시작 자세다.
- `src/rebot_vr_mock/launch/mock.launch.py`: Panda simulated 예제에서 가져온 감속 시작 10을 설치된 MoveIt Servo 기본값 17로 변경했다. hard stop 30, 충돌 검사, 속도 제한과 입력 만료는 유지했다. 작은 condition number가 곧 물리적 안전을 보장하는 것은 아니며 이 값은 현재 mock 모델에서만 확인했다.
- `tools/collision_probe/main.cpp`: 실제 MoveIt 모델의 양팔 ready Jacobian을 계산해 condition number가 17 미만이고 최소 링크 간격이 5 mm보다 큰지 검사하도록 보강했다. 변경 전 양팔 26.9124로 검사 실패, 변경 후 13.4134로 통과했다.

이 패치는 초기 자세 때문에 곧바로 특이점 보호에 걸릴 가능성을 줄인다. 전체 작업 영역의 특이점 회피나 무선 통신 끊김을 해결했다는 뜻은 아니다. Quest를 다시 연결한 연속 조작 시험이 추가로 필요하다.

후속 비교에서 PC Wi-Fi를 25초 분리해도 SDK 수신 간격 약 140~156 ms가 지속돼 원래 연결로 복원했다. 공유기 클라이언트 목록에서 Quest의 5 GHz 연결과 약 2.4 Gbit/s 링크를 확인했다. 5 GHz WMM APSD를 잠시 끄는 시험은 Quest 송신이 중단되어 유효한 전후 비교를 얻지 못했으므로 원래 사용 상태로 되돌렸다. 무선 절전이 원인이라고 확정하지 않는다.

새 자세 적용 후 단위 검사 34개, 양팔 독립 이동·입력 만료 정지·실제 장애물에 대한 충돌 보호 검사는 통과했다. 그러나 실제 Quest 후속 관찰에서는 앱 focus 상실, 한 차례 stale joint feedback, 이후 collision proximity FAULT도 관측돼 연속 조작은 아직 미해결이다. `evidence/quest-posture-retest.json`과 `evidence/quest-network-retest.json`은 이 실패를 포함한 관찰 기록이다.

마지막 상태 조회에서는 양팔 Servo code 4(`DECELERATE_FOR_COLLISION`)가 지속됐다. 현재 `ros_node.py:on_servo_status()`는 `(2, 4, 5, 6)` 모두를 FAULT로 승격하므로, MoveIt의 충돌 근접 감속도 이 연결 계층에서는 완전 정지가 된다. code 5(`HALT_FOR_COLLISION`)와의 구분이 필요한지 다음 수정에서 검토해야 하며, 이번 변경에서는 이 동작을 바꾸지 않았다.

위의 code 4와 궤적/좌표 변환 문제는 후속 코드 비교에서 확인해 수정했다. 상세 경로, 변경 전후 차이, GitHub 출처와 검증 범위는 [MoveIt Servo 연결 오류 수정](moveit-servo-integration.md)에 기록했다. 이전 문단의 “이번 변경에서는 바꾸지 않았다”는 당시 자세 수정 커밋의 상태이며 현재 구현 상태가 아니다.

## PC 수신 타이머 전환 검증

시간 처리 변경 후 단위 검사 63개, 실제 ROS 양팔 독립 이동·입력 만료 hold·재입력 자동 재개 차단·장애물 충돌 정지 검사가 통과했다. Quest 시계가 PC보다 1시간 앞선 합성 프레임도 decoder→인증 WebSocket→ROS 경로에서 정상 전달됐고, PC 수신 시각과 원본 source timestamp를 각각 보존했다.

실제 adapter를 USB 보정 옵션 없이 재시작해 SDK/인증 연결을 확인했다. 이후 25초 관찰에서는 Quest 프레임이 수신되지 않아 실제 컨트롤러 연속 조작은 판정하지 않았다 (`evidence/quest-receive-clock.json`). 네트워크 소켓의 마지막 데이터 수신도 수분 전이어서 시계 필터가 현재 데이터를 차단하는 상태와 구분했다. RViz와 입력 adapter는 HOLD 상태로 실행해 두었다.
