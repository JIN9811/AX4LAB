# 집게 접촉 햅틱 및 Quest 녹화 조작

2026-10-20. PC 실행 소스와 Quest Unity 수신 코드를 구현했다. Python 모의 테스트를 수행했으며,
APK 빌드·Quest 실제 진동·실물 접촉 판정은 아직 검증하지 않았다. 실행 중 서비스와 모터를 재시작하지 않았다.

## 녹화: 좌측 조이스틱 좌우

| 입력 | 녹화 중 | 정리 구간 중 |
|---|---|---|
| 좌측 스틱 오른쪽 | 현재 녹화 구간 종료 → 정리 구간 | 정리 구간 종료 → 기존 루프에서 저장 후 다음 녹화 |
| 좌측 스틱 왼쪽 | 현재 미저장 에피소드 폐기 후 재녹화 요청 | 현재 미저장 에피소드 폐기 후 재녹화 요청 |

기존 키보드 오른쪽/왼쪽 화살표와 같은 LeRobot 이벤트에 연결한다. 저장된 이전 에피소드를
탐색하거나 삭제하는 기능은 아니다. 첫 녹화는 기존대로 자동 시작한다.

- `left.axisX`만 사용한다. A/B/스틱 클릭은 녹화에 사용하지 않는다.
- 중립 `|axisX| ≤ 0.25`를 확인한 뒤 `|axisX| ≥ 0.75`에서 한 번 입력한다.
- 매 녹화/정리 구간마다 중립 복귀가 필요하다. 이전 구간 입력을 다음 구간에서 재사용하지 않는다.
- 200ms 넘은 입력, 추적 무효, 역순 입력은 무시한다.
- 일반 텔레옵/추론에는 녹화 이벤트가 활성화되지 않는다. 기존 X/Y/B/그립/트리거 기능을 유지한다.
- 스틱 데이터는 기존 Quest 앱이 이미 송신한다. **녹화 조작에는 APK 변경이 필요 없다. 햅틱에는 필요하다.**

변경 경로:
1. `src/rebot_vr_mock/rebot_vr_mock/xr_input.py`: 기존 왼손 입력 패킷에 `record_axis` 추가.
2. `recording_buttons.py`: 중립·구간·유효기간 검사.
3. `tools/lerobot_broker.py`: `record_begin/record_poll/record_end` RPC.
4. `lerobot_plugin/lerobot_teleoperator_quest3/devices.py`: 구간별 context와 polling.
5. 실제 LeRobot `src/lerobot/scripts/lerobot_record.py`: 선택적인 context를 열어 기존
   `apply_recording_control`에 전달. 배포 저장소 `patches/lerobot-main-quest-record-controls.patch`에 보관한다.

## 햅틱: 기존 위치·속도에서 접촉 추정

기존에는 로봇 피드백을 Quest 진동으로 보내는 경로가 없었다. 이번 변경은
집게가 닫히려는데 멈춘 상황을 추정해 해당 손에 짧은 진동 한 번을 추가한다.
**힘 센서 측정이 아니며 마찰·걸림과 물체 접촉을 확실히 구분할 수 없다.**

`src/rebot_vr_mock/rebot_vr_mock/gripper_haptics.py`의 `ContactDetector` 초기 임계값:

| 항목 | 값 |
|---|---|
| 닫힘 목표와 실측 차이 | 0.15 rad 초과 |
| 실측 속도 절댓값 | 0.1 rad/s 미만 |
| 위 조건 지속 시간 | 0.15초 |
| 완전 닫힘 제외 범위 | 실측 위치 ≤ 0.15 rad |
| 다음 알림 재무장 | 열림 요청 중 실측이 직전 접촉보다 0.15 rad 이상 열림 |

단위는 집게 모터의 canonical rad/rad/s다. 손가락 거리나 힘 단위가 아니다.
임계값은 초기값이며 실물 로그로 조정해야 한다. HOLD만 했다가 다시 잡는 것으로는 같은
접촉을 반복 알리지 않는다. 피드백 간격이 100ms를 넘으면 후보 지속 시간을 초기화한다.
유효한 제어 목표가 없거나 OFF/오류 상황에서는 알리지 않는다.

`hardware_gripper.py`는 기존 tick의 위치·속도·목표를 사용해 **기존 명령 ACK 확인 후**
판정한다. 추가 CAN 조회, 제어식·감쇠·토크 한도·IK·좌표계 변경은 없다.

## 전송 경로

```text
GripperSession.contact_event
 → tools/hardware_sink.py → ROS /hardware/gripper_contact
 → web_bridge.py → 기존 인증된 WebSocket
 → tools/xrobotoolkit_bridge.py → 제한된 비동기 작업 큐
 → xr_sdk.py: PXREADeviceControlJson
 → PC Service gRPC 127.0.0.1:60061
 → 기존 Quest TCP 63901, 명령 0x5F
 → TcpHandler.ReceiveFunctionEvent (Unity 메인 스레드)
 → RebotGripperContactHaptics → 해당 손 SendHapticImpulse
```

영상 포트 13579와 Android 영상 플러그인은 바꾸지 않는다.
arm→hand는 `CONTROLLER_TO_ARM`의 역매핑을 사용한다. 현재 유효한 Quest device ID로만 송신한다.

- PC 큐 크기는 2이고, 전송 전에 200ms 넘은 이벤트를 버린다. 무한 재시도하지 않는다.
- 인증 연결이 없으면 ROS 이벤트를 버리고, WebSocket 연결 시작/종료 시 큐를 비운다.
- SDK 호출은 전용 daemon thread에서 수행한다. 느린 SDK 호출이 VR 입력/CAN tick을 막지 않는다.
- SDK 오류는 로그에만 남긴다. 모터 정지·토크 해제와 연결하지 않는다.
- SDK의 gRPC 함수에는 deadline이 없어 이미 시작한 호출의 완료 시간은 보장하지 못한다.
  종료 시 worker가 아직 막혀 있으면 SDK Deinit을 동시에 호출하지 않고 프로세스 종료에 정리를 맡긴다.
- PC TTL은 전송 전까지의 제한이다. SDK/TCP 내부의 지연까지 보장하거나 Quest와 시계를 동기화하지 않는다.
- SDK 성공은 전송 API 성공이며 Quest 진동 확인 응답은 아니다.

## 메시지 규약 v1

SDK에 전달하는 UTF-8 JSON이다. `value`는 기존 Toolkit 규약에 맞춰 **JSON 문자열**이다.

```json
{
  "functionName": "RebotGripperContactHaptic",
  "value": "{\"version\":1,\"session_id\":\"SESSION_UUID\",\"event_id\":1,\"hand\":\"left\",\"amplitude\":0.3,\"duration_ms\":100}"
}
```

PC 세션 UUID와 증가 event_id로 중복을 식별한다. 기본 진동 강도 0.3, 길이 100ms다.
Quest는 알려지지 않은 버전/손, 잘못된 필드, 0 초과~1 범위를 벗어난 강도,
1~200ms 범위를 벗어난 길이를 거부한다. 최근 32개 세션의 순서 기록을 보관한다.
손별 250ms 이내 반복은 무시한다. pause/포커스 상실/연결 종료에서는 진동을 중지한다.
`Time.realtimeSinceStartup`을 사용해 Unity timeScale과 독립적으로 종료한다.

## Windows에서 Quest APK 빌드

구현 파일: `quest-addon/RebotGripperContactHaptics.cs`.
로컬 upstream의 `Assets/Scripts/Rebot/RebotGripperContactHaptics.cs`에도 같은 파일을 적용했다.
조사 기준 upstream 커밋 `07a2833`, Unity `2021.3.45f2`.

1. Windows에서 `XR-Robotics/XRoboToolkit-Unity-Client-Quest` 프로젝트를 연다.
2. 위 C# 파일을 `Assets/Scripts/Rebot/`에 복사한다. RuntimeInitializeOnLoadMethod가
   DontDestroyOnLoad 객체를 한 개 만들므로 씬에 수동으로 붙일 필요가 없다.
3. 기존 `Robot.TcpHandler.ReceiveFunctionEvent`와 `SocketState.WORKING`을 사용한다.
   UnityEngine.XR의 `TryGetHapticCapabilities/SendHapticImpulse/StopHaptics`를 사용한다.
   새 서버·입력 매핑·영상 배치는 추가하지 않는다.
4. Unity Console 컴파일 오류를 확인하고 기존 Android/Quest 설정대로 APK를 빌드한다.
5. 기존 APK와 서명키가 다르면 덮어쓰기 설치가 거절될 수 있다. 기존 설정과 서명 방식을
   확인하고 설치한다. 앱 삭제를 전제로 하지 않는다.
6. 모터와 무관한 테스트 메시지로 좌/우 각각 100ms 진동, 중복 차단,
   앱 pause/연결 종료 시 정지를 먼저 확인한다. 이후 사용자 준비 상태에서 실제 집게 접촉을 시험한다.

Windows는 빌드할 때만 필요하다. 설치 후 로봇 PC와 Quest가 기존 Toolkit 연결로 동작한다.
현재 이 PC에는 Unity Editor가 없어 C#의 Unity 컴파일 및 APK 빌드는 하지 않았다.

## 적용 위치와 검증

실제 실행: `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`.
배포 사본: `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-b601-rs-setup/vr-moveit`.
LeRobot editable: `/home/jin/rebot_lerobot/lerobot-main`.
서비스를 재시작하거나 모터를 켜지 않았다. 다음 정상 시작에서 갱신 소스를 사용한다.

Python 테스트는 스틱 중립/반복/오래된 입력, 실제 Broker와 record_loop 이벤트 전달,
접촉 후보·닫힘 끝점·HOLD·재열림, GripperSession의 기존 토크 유지,
SDK 지연 시 비차단 및 큐 만료, 좌우 손 메시지 매핑을 확인한다.
실물 녹화·저장 RGB-D 재생, 실제 Quest 진동, 접촉 임계값 보정은 별도 검증 대상이다.
