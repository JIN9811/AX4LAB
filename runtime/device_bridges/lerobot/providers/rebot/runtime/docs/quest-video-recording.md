# Quest 실시간 영상과 LeRobot 기록

현재 native 녹화에서 전송 목표와 수집 시각을 확인하고 저장 자료를 학습 로더로 읽는 방법은 [B601 녹화 데이터셋 검사](teleop-dataset-audit.md)를 따른다.

2026-10-13 추가. 기존 Quest → Placo → JTC → 단일 모터 출력 경로는 유지한다. 새 모듈은 **카메라 수신·영상 송신·관측 기록만** 담당한다. 모터 제어기를 만들거나 토크·HOLD 서비스를 호출하지 않는다.

**2026-10-14 현재 통합:** [정식 LeRobot Quest 리더](lerobot-vr-integration.md)를 추가했다. `rebot-vr start`가 `lerobot-teleoperate`와 RGB-D·반환 영상까지 함께 시작한다. 아래 독립 media/recorder 설명은 이전 구현 이력이다. native와 독립 media/record를 동시에 실행하지 않는다. native의 `media start/status/logs`는 현재 세션으로 연결하고, 독립 종료·기록 명령은 혼용을 거부한다. 녹화보다 텔레옵을 먼저 연결한다는 사용자 요청에 따라 native recording은 아직 검증하지 않았다.

## 이전 독립 서비스 시작

```bash
# native 세션이 꺼져 있을 때만 아래 독립 서비스를 사용한다.
# 카메라 3대와 Quest 영상 요청 서버 시작. 이미 실행 중이면 재사용한다.
rebot-vr media start

# 카메라별 최신 프레임 나이, Quest 연결, 기록 가능 여부 확인
rebot-vr media status
```

Quest XRoboToolkit 앱에서 카메라 소스 **ZEDMINI** → **Listen** → PC 주소 `192.168.50.146`을 입력한다. 양눈에 다른 부분이 보이면 **오른쪽 컨트롤러 B를 한 번 눌렀다 놓아 일반 영상 창으로 전환**한다. 이 소스 이름은 기존 앱의 영상 해상도·표시 프리셋으로 사용하는 것이며 실제 ZED 카메라가 필요한 것은 아니다. 기존 컨트롤러 전송 ON과 영상 Listen은 별개다.

PC TCP13579로 OPEN_CAMERA 요청을 받고, 요청한 Quest의 TCP 포트(기본12345)로 H.264 영상을 보낸다. PC는 유선망, Quest는 같은 접근 가능한 LAN이어야 한다. 기본 서버는 `0.0.0.0:13579`이고 공식 앱 규격 자체에는 인증이 없다. 인터넷 포트 개방은 필요 없다. 영상 주소는 요청한 연결의 peer IP로 제한한다.

제어 TCP에는 두 겹의 프레이밍이 있다. 공식 Android `TcpClient.send()`가 **big-endian uint32 전체 길이**를 먼저 붙이고, 그 안에 Unity가 만든 **little-endian 명령 이름 길이 + 명령 이름 + little-endian payload 길이 + payload**가 들어간다. 최초 구현은 바깥 헤더를 누락해 실제 Quest 요청을 `invalid command length`로 거부했다. `media_video.py:Protocol.feed()`가 바깥 패킷을 먼저 모아 내부 길이를 검증하도록 수정했으며 테스트·loopback 클라이언트도 실제 Android 헤더를 보내도록 수정했다. TCP 분할·합쳐진 패킷과 잘못된 내부 길이를 검증한다.

일반 영상 창에 **2D 화면 한 개**를 넣는다. 왼쪽에 left_wrist, 가운데 크게 front, 오른쪽에 right_wrist를 각각 한 번씩 표시한다. 최초 구현은 양눈용으로 화면을 두 번 붙여 보냈으나, 사용 중인 일반 영상 창에서 그대로 중복 표시되어 제거했다. 요청 해상도는 유지하고 가로 영역을 20%/60%/20%로 나눈다. 손목 영상은 옆쪽에서 수직 중앙에 놓는다. 각 카메라 종횡비를 유지하고 스테레오 합성이나 좌우 복제를 하지 않는다. 500ms 넘게 새 프레임이 없으면 해당 칸을 검게 만들고 `NO FRESH FRAME`을 표시한다. 화면 좌우와 logical arm 좌우는 다를 수 있으므로 카메라 이름과 아래 시리얼로 식별한다.

## 에피소드 기록

```bash
# 카메라·양팔 실측·적용 목표·상태가 최신일 때 기록 준비 후 시작
# 작업 설명은 실제 시연 내용으로 바꾼다.
rebot-vr record start --task "초록 블록을 파란 블록 위에 올리기"

# state=recording이면 수집 중. frames, queue, error 확인
rebot-vr record status

# 현재 에피소드 수집 종료 → 영상 인코딩·메타데이터 저장
rebot-vr record save

# state=idle, episodes 증가를 확인해야 저장 완료
rebot-vr record status

# 저장하지 않을 현재 에피소드 폐기. 로봇 제어에는 영향 없음
rebot-vr record discard
```

서버 시작마다 `~/rebot_lerobot/recordings/vr/YYYYMMDD-HHMMSS/` 아래 새 로컬 데이터셋을 사용한다. 같은 서버에서 start/save를 반복하면 에피소드가 추가된다. 자동 Hub 업로드는 없다. 저장 완료 때 `finalize()`로 parquet footer까지 닫고 다음 에피소드에서 `resume()`한다. 기록 시작 시 LeRobot을 처음 불러오느라 `preparing` 시간이 있을 수 있다.

`rebot-vr media stop`은 미저장 에피소드를 폐기한다. 이미 `saving` 중이면 저장 완료를 기다린다. 반드시 보존하려면 먼저 `record save` 후 상태를 확인한다. 저장 중 인코딩·메타데이터 오류가 나면 `fatal=true`, 가능한 경우 `RECORDING_FAILED.json`을 남긴다. 해당 데이터셋은 재사용·학습하지 말고 `media restart`로 새 데이터셋을 시작한다. 이전 성공 에피소드 복구는 별도 작업이다.

## 무엇을 저장하는가

LeRobot v3 구조에 RGB 영상 3개, depth 영상 3개, 관측·액션·타임스탬프를 저장한다.

| 키 | 의미 |
|---|---|
| `observation.state` | 실측 14차원: logical left의 joint1~6 + gripper_joint1, 이어서 right 같은 순서 |
| `action` | `/hardware/accepted_targets`의 적용한 위치 목표, 관측과 같은 순서·단위 |
| `observation.images.front/left_wrist/right_wrist` | 각 카메라 원래 크기 RGB 영상. Quest 합성 화면을 저장하는 것이 아님 |
| `observation.depth.front/left_wrist/right_wrist` | metre float32 입력을 LeRobot depth 영상으로 인코딩 |
| `observation.source_time` | state, action, front, left_wrist, right_wrist의 호스트 monotonic 시각 |
| `observation.sample_time` | 30Hz 기록 샘플을 만든 호스트 monotonic 시각 |

팔 관절은 **rad**. 집게는 ROS 모델의 **gripper_joint1 좌표(m)**다. 실제 두 집게 끝 간 거리나 모터 회전각이 아니다. 액션의 집게 모터 rad를 기존 RViz 매핑 `clip(q, 0, 5) × 0.01`로 바꿔 관측과 맞춘다. 현재 모터 출력 토픽으로는 원시 집게 관측각 전체를 보존할 수 없으므로 범위 밖 측정 정보는 이 특징에서 복원할 수 없다.

이 데이터셋은 기존 LeRobot 리더 텔레옵의 degree/sign 스키마와 **자동 호환되지 않는다**. schema는 `bi_rebot_b601_rs_vr_ros_v2`; 이후 정책 출력도 동일한 이름·순서·단위로 연결해야 한다. 액션은 관절/집게 **위치 목표**이며 모터에 최종 전송되는 MIT 토크·전류 명령을 기록한 것은 아니다.

### depth 단위와 정밀도

기존 패치가 SDK frame units를 읽어 float32 metre로 변환한 뒤 거리 범위를 필터링한다. 여기서는 추가 스케일 보정을 하지 않는다. 유효하지 않은 값은 0이다. 저장은 LeRobot 기본 depth 파이프라인을 사용하되 **12bit 선형 0~2m**로 설정한다. 양자화 간격은 약0.488mm, 이론상 반올림 오차는 약0.244mm이며 원래 float32 배열과 비트 단위로 같지는 않다. HEVC는 양자화된 코드에 lossless 설정을 사용한다.

설치된 LeRobot의 데이터 로더는 기본 출력 단위가 **mm**다. metre로 읽으려면 명시한다:

```python
from lerobot.datasets.lerobot_dataset import LeRobotDataset

dataset = LeRobotDataset(
    "local/데이터셋폴더이름",
    root="/home/jin/rebot_lerobot/recordings/vr/데이터셋폴더이름",
    video_backend="pyav",
    depth_output_unit="m",
)
```

단위·카메라 설정·액션 의미는 데이터셋 `meta/vr_media.json`에도 남긴다. 향후 카메라 유효 최대 거리를 2m 이상으로 넓히면 저장 양자화 범위도 함께 변경해야 한다.

## 시간과 실패 처리

카메라 RGB/depth는 기존 카메라 백엔드의 동일한 frame lock에서 함께 복사한다. 영상과 기록 소비자는 이 불변 버퍼를 공유하며 카메라 장치를 다시 열지 않는다. 카메라 시간은 **호스트에서 프레임을 받은 시각**이고 센서 노출 시각이 아니다. 카메라 간 하드웨어 동기화를 보장하지 않는다.

기록은 기본30Hz, source age100ms 이하, source 간 시각 차이80ms 이하를 요구한다. 입력 카메라와 샘플 루프는 비동기이므로 같은 카메라 프레임이 인접 샘플에 반복될 수 있으며 source_time으로 식별할 수 있다. 샘플 간격이 2tick을 넘거나 버퍼가 가득 차거나 입력이 오래되면 에피소드를 실패 처리한다. 실패 후 건강한 데이터처럼 save하는 것은 거부한다. 이 판단은 모터 제어로 전달되지 않는다.

LeRobot 자체 이미지 비동기 큐 대신 로컬 `StrictImageWriter`가 한 샘플의 최대6개 이미지 저장을 모두 완료한 뒤 다음 샘플을 처리한다. 파일 쓰기 오류는 숨기지 않고 Recorder에 전달한다. 전체 대기 큐는24샘플로 제한한다. 디스크 지연 시 큐가 무한히 커지거나 이미지 누락으로 영상과 액션이 밀리는 문제를 방지한다.

## 설정·변경 경로

| 파일 | 담당 |
|---|---|
| `config/media.json` | 시리얼, 해상도, RGB/depth, 거리 범위, 저장 루트, DDS 인터페이스, 영상 포트 |
| `tools/media.py` | Conda Python으로 별도 미디어 프로세스 시작/상태/정지 및 기록 명령 |
| `tools/media_observer.py` | ROS 실측·목표·상태를 읽기만 하고 Unix socket으로 전달 |
| `media_core.py` | 공유 프레임, 관절 순서/단위, timestamp 검증, LeRobot feature 정의 |
| `media_service.py` | 카메라 단일 수신 및 로컬 서비스 |
| `media_video.py` | 공식 Quest 요청 파싱, 중복 없는 일반 화면, NVENC/PyAV 영상 송신 |
| `media_record.py` | 유한 큐, 엄격한 이미지 저장, LeRobot 에피소드 저장·폐기 |

`media_*.py` 라이브러리 경로는 `src/rebot_vr_mock/rebot_vr_mock/`다. 2026-10-13 단계에서 `tools/physical.py`에는 media/record 위임을 추가했다. 2026-10-14 native 단계는 시작·종료 경로와 모터 입력 토픽을 추가로 변경했다. 자세한 전후 차이는 native 연결 문서를 따른다.

현재 카메라 설정: front D555 `262522301213` 896×504, 0.5~1.5m; left_wrist D405 `262622274935`, right_wrist D405 `262422272015`는640×480, 0.07~0.5m. 모두 RGB+depth30fps. DDS 인터페이스 `192.168.11.70`은 설정에서 읽어 미디어 프로세스에 전달한다. PC에 해당 IP가 있어야 한다.

## 출처와 적용 범위

- [Seeed reBot VR recording/session.py](https://github.com/Seeed-Projects/lerobot-teleoperator-rebot-vr/blob/4b84c483bd413d19a873b7d27777d1adf9790c6f/src/lerobot_teleoperator_rebot_vr/recording/session.py): 제어와 카메라·기록 분리, timestamp 검사·유한 큐 구조 참고. 해당 프로젝트의 IK/홈/토크 처리는 가져오지 않았다.
- [HEI ReBot Lift VR](https://github.com/lipengdong/hei-rebot-lift/blob/4880a1c2bb569eb6e6676a31bcf9afbe0b9f76b9/software/lerobot-hei-rebot-lift/examples/hei_rebot_lift/VR_mujoco_ik/README.md): 전방·양손목 관측과 VR 영상 소비자 분리 참고. 현재 설치된 native Quest 앱을 유지하기 위해 WebRTC는 사용하지 않는다.
- [XRoboToolkit Quest](https://github.com/XR-Robotics/XRoboToolkit-Unity-Client-Quest): `NetworkDataProtocolSerializer.cs`, `CameraRequestSerializer.cs`, `UICameraCtrl.cs`의 실제 요청 규격에 맞췄다.
- [Android TcpClient.java](https://github.com/XR-Robotics/RobotVisionUnityPluginQuest/blob/main/app/src/main/java/com/xrobotoolkit/visionplugin/quest/TcpClient.java): `send()`가 Unity 요청에 추가하는 바깥 big-endian 길이 헤더의 근거.
- [XRoboToolkit Orin Video Sender](https://github.com/XR-Robotics/XRoboToolkit-Orin-Video-Sender/blob/main/main_web_gst.cpp): big-endian 4byte 길이 + Annex-B H264 전송 규격. Jetson 전용 GStreamer 대신 현재 PC PyAV/NVENC 사용.

일반 영상 창을 기준으로 한다. 앱의 별도 양안 스테레오 표시 기능에는 맞추지 않는다. 아래 B 버튼 전환이 필요할 수 있다. 헤드셋에서 실제로 보기 좋게 표시되는지, 장시간 동시 제어·기록 성능은 개별 확인 항목이다. 단순 TCP 연결 또는 인코딩 성공을 헤드셋 시각 검증으로 간주하지 않는다.

## 2026-10-14 Quest 양눈 분할 표시 확인

사용자가 이전 연결에서 양눈 영상으로 보였다고 보고했다. PC의 `media_video.py:compose()`는 이미 카메라마다 한 번씩만 들어간 한 장을 만든다. 이 사실만으로 헤드셋에서도 일반 창이 선택되었다고 볼 수 없다. 이전 안내에는 Quest 표시 모드 전환 단계가 누락되어 있었다.

공식 Unity Quest 소스 `07a28333341629008187e988b73b48bced316092`를 확인했다:

- [`Assets/Scripts/Li/SampleRT.shader`](https://github.com/XR-Robotics/XRoboToolkit-Unity-Client-Quest/blob/07a28333341629008187e988b73b48bced316092/Assets/Scripts/Li/SampleRT.shader): 3D 표시는 `unity_StereoEyeIndex`에 따라 입력 텍스처의 왼쪽/오른쪽 절반을 각 눈에 보여준다. 평면 합성 영상을 이 모드로 보면 양눈에 서로 다른 부분이 나타난다.
- [`Assets/Scripts/Li/ToggleCameraClippingPlane.cs`](https://github.com/XR-Robotics/XRoboToolkit-Unity-Client-Quest/blob/07a28333341629008187e988b73b48bced316092/Assets/Scripts/Li/ToggleCameraClippingPlane.cs): 영상 창이 켜져 있을 때 오른쪽 B의 **release**에서 표시 전환을 처리한다. `centerCamera.nearClipPlane`을 0.1/0.35로 바꿔 두 표시 경로를 전환한다. [공식 README](https://github.com/XR-Robotics/XRoboToolkit-Unity-Client-Quest/blob/07a28333341629008187e988b73b48bced316092/README.md)에도 B 전환이 안내되어 있다.
- `Assets/Scripts/UI/UICameraCtrl.cs`: `OPEN_CAMERA` 요청은 표시 전환과 별개로 `renderMode=2`를 보낸다. PC에서 이 요청 숫자만 바꿔도 앱의 로컬 셰이더가 일반 창으로 바뀌는 것은 아니다.

변경 전후: 세 문서의 Listen 안내에 **B로 일반 창 선택**을 추가했다. 카메라 시리얼, 영상 합성·전송 코드, IK·모터 제어, Quest APK는 변경하지 않았다. 앱에는 이 버튼 상태를 저장하는 코드가 없으므로 재실행 후 표시를 확인한다. 기존 PC 프로토콜에는 표시 모드를 원격 설정하는 명령이 없다.

확인 범위: 공식 소스에서 전환 기능과 양눈 분할 로직을 확인했다. 현재 ADB 연결은 없으며, 사용자가 B를 누른 뒤 한 화면으로 보이는지 확인은 대기 중이다. 이번 조사에서 PC는 실제 Quest로 570프레임을 보낸 이력이 있었지만 현재 연결은 끊겨 있었다. 전송 이력을 헤드셋 표시 성공으로 기록하지 않는다.

## 2026-10-13 독립 서비스 확인 이력

- 미디어·명령 위임 테스트34개 통과. 분할/합쳐진 TCP 요청, 실제 H264 인코딩·디코딩, stale 입력, 큐 overflow, 디스크 오류 전달, 저장 실패 후 재사용 금지, 빈 에피소드 저장을 포함한다.
- `tools/check_media_dataset.py`: 최종 StrictImageWriter로 합성 RGB3/depth3 데이터셋을2회 저장·resume하고8프레임을 읽었다. RGB shape, depth0.25m/invalid0, 관절·액션·시간 값 확인.
- 실제3대 카메라 수신 확인. 기존 상태 토픽을 읽어3초간91프레임을 기록·저장했다. 이 최초 실측 기록은 StrictImageWriter 보강 이전이며, 보강 후 실측 동시 기록은 아직 다시 확인하지 않았다.
- `tools/check_media_video.py`: 실제 카메라 합성 화면을 native Quest 프로토콜로 요청하고 NVENC H264를5프레임 디코딩했다. `/work/vr-media/preview-loopback.png`는 로컬 진단 산출물이다.
- 실제 Quest 착용 화면은 아직 사용자 확인 전이다. 서버는 켜져 있고 헤드셋 요청을 기다린다.
- 당시 작업 중 기존 모터 제어기가 `Stale hold loop/feedback`을 보고했다. 토크 상태는ON, HOLD 요청/FAULT이며 새 기록은 차단된다. 원인은 미확정이다. 미디어의 nice10과 BLAS/OMP 스레드1 제한을 **라이브러리 import 전** 적용하도록 수정했지만 이것으로 모터 지연 문제가 해결됐다고 검증하지 않았다. 모터 제어기 재시작·리셋·토크 변경은 수행하지 않았다.

다음 실물 동시 운전에서는 모터 FAULT의 원인/회복을 별도로 확인하고, 영상·기록 부하가 제어 주기에 미치는 영향까지 확인해야 한다. 이 모듈의 단위 테스트 통과를 실물 제어 성능 보장으로 해석하지 않는다.

2026-10-13 좌우 이름 v2: 카메라 시리얼, 모터 시리얼, 모델 mount, 컨트롤러 이름을 함께 교환한다. 기록 메타데이터에 side_schema와 어댑터 시리얼을 저장한다. 모터 제어기가 구형 이름을 보고하면 기록을 차단한다. 기존 v1 데이터셋 파일은 수정하지 않는다. [상세](side-renaming.md).

2026-10-14: 이전 OFF owner를 v2/LeRobot 입력으로 교체했고 현재 토크 OFF에서 카메라/실측/관절 목표 중계를 확인했다. 영상 인코더 최초 실행의 Python GIL 정지 문제는 `media_encoder.py` 자식 프로세스로 분리했다. 카메라 acquisition은 여전히 한 번이며 native 관측과 영상이 같은 프레임을 사용한다. 최신 검증 결과는 native 연결 문서·작업 기록을 따른다.
