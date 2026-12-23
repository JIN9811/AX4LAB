# 양팔·손목 카메라 이름 교환 — 2026-10-13

사용자가 양팔과 손목 카메라의 left/right 이름을 모두 교환하도록 요청했다. 기존에 정상 동작한 실제 컨트롤러→실물 팔 대응, 관절 부호, 영점, IK, 속도 제한은 유지한다.

| 새 이름 | 이전 이름 | CAN USB 시리얼 | 현재 CAN | StarArm 리더 | 손목 D405 | Quest |
|---|---|---|---|---|---|---|
| left | right | 0044003E4646570E20323433 | can1 | /dev/ttyUSB0 | 262622274935 | 왼손 |
| right | left | 002A00174346570220333833 | can0 | /dev/ttyUSB1 | 262422272015 | 오른손 |

CAN 번호는 재열거될 수 있으므로 VR 경로는 계속 시리얼로 조회한다. USB UART 번호는 기존 방식이며 MCU 시리얼 식별을 새로 추가한 것이 아니다. 전방 D555 262522301213과 front 키는 그대로다.

## 바뀐 곳

- `src/rebot_vr_mock/rebot_vr_mock/side_identity.py`: 어댑터·컨트롤러 매핑과 `operator_left_right_v2` 버전.
- `tools/hardware_sink.py`, `hardware_vr.py`, `read_hardware_state.py`: 공통 어댑터 매핑 사용.
- `tools/xrobotoolkit_bridge.py`: 기존 한 번의 좌우 교환을 제거. 새 이름에서는 왼손→left다.
- `model.py:MOUNTS`: mount 이름도 교환하여 실물 위치를 유지. left는 world +Y, right는 −Y다.
- `ros_node.py`, `hardware_sink.py`, `mock.launch.py`: 구형/신형 좌우 명칭이 섞인 시작·제어 입력을 거부한다.
- `tools/physical.py`: 구형 owner를 새 입력 경로에 재사용하지 않으며, 혼동되는 한 팔 토크/리셋 명령을 거부한다. both/HOLD는 기존 명칭에서도 대상이 같다.
- `config/media.json`: 손목 시리얼 교환. 영상은 왼손목 | 큰 전방 | 오른손목, 가로 20%/60%/20%, 종횡비 유지.
- `media_service.py`, `media_record.py`: 모터 명칭 v2 확인 전 기록 차단. 새 데이터셋 스키마 v2와 시리얼을 기록. 기존 녹화 파일은 재명명하지 않는다.
- 상위 setup 저장소 `configs/teleop-dual-rgbd.json`, `configs/cameras.json`: LeRobot 팔 포트·리더 포트·손목 카메라를 쌍으로 교환.
- 설치 환경과 setup 저장소 `calibration/robots/rebot_b601_follower/bi_follower_left/right.json`, `calibration/teleoperators/rebot_102_leader/bi_leader_left/right.json`: 기존 JSON 바이트를 서로 교환. 모터 캘리브레이션 명령은 실행하지 않는다. 기존 단일 팔 ID는 유지한다.

캘리브레이션 백업·전후 SHA256: `/home/jin/Documents/Codex/2026-10-08/w/work/side-rename-v2-20261013/calibration-migration.json`. 같은 교환을 두 번 하면 원복되므로 이 기록을 확인한다.

## 실행 중 프로세스 적용 상태

2026-10-14 적용 완료. 시작 전 기존 owner가 `enabled=false`, 양팔 released 상태임을 확인한 뒤 구형 OFF 프로세스와 ROS 그래프를 종료하고 v2 owner·모델·입력을 시작했다. 토크 OFF/ON, 모터 영점, 오류 리셋 명령은 보내지 않았다.

현재 `rebot-vr status`는 `operator_left_right_v2`, 위 시리얼 대응, `input_source=lerobot`, `/lerobot/targets`를 보고한다. 카메라 세 대도 위 시리얼로 수신한다. 실물 추종을 새로 움직여 확인한 것은 아니며, 토크 OFF에서 실측·단일 입력 경로를 확인했다. LeRobot 세션 재시작 시 기존 CAN owner와 RViz 그래프를 재사용한다.

과거 firmware/evidence/단일 팔 시험의 이름은 당시 증거이므로 원문을 보존하고 현재 매핑을 안내한다. 기존 v1 데이터셋과 v2 데이터를 좌우 같은 의미로 합치면 안 된다.
