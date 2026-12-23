# B601 텔레옵 녹화와 학습 입력 검사

저장한 LeRobot v3 RGB-D 데이터셋을 검사하려면 실제 VR 작업공간에서 실행한다.

```bash
conda activate lerobot
cd /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit
HF_HUB_OFFLINE=1 python tools/audit_teleop_dataset.py ~/rebot_lerobot/recordings/vr/20261013-183151 --loader
```

기본 검사는 전방·양손목 RGB-D, 좌우 각각 7축의 상태와 명령, 에피소드 경계와 프레임 번호를 확인한다. 각 동영상의 모든 프레임을 디코딩해 크기와 표시 시각(PTS)을 해당 에피소드의 행과 대조한다. Star Arm 직접 녹화는 네 번째 OpenCV RGB 카메라의 시각도 기록할 수 있다. 현재 Quest native 프리셋은 전방·양손목 세 대다. 추가 RGB 카메라가 필수인 구성은 `--expect-camera utm`처럼 실제 키를 지정한다. `--loader`는 현재 설치된 LeRobot 학습기의 ACT 데이터셋 팩토리와 배치 로더를 CPU에서 실행한다. 배치 크기는 최대 2, action chunk는 4, 깊이 단위는 m다. 모델 가중치와 데이터셋 업로드는 필요 없다.

종료 코드 0은 검사가 끝났다는 뜻이다. 1은 구조 오류·디코딩 실패·시계 역행 같은 검사 실패다. `--strict`를 주면 반복 프레임, 시간 품질 경고, 수집 시각을 알 수 없는 경우에 2를 반환한다. 시각 차이 기준은 `--max-age-ms 100 --max-skew-ms 80`으로 조정할 수 있다. `sample_gaps_over_two_ticks`는 샘플 간격이 목표 주기의 두 배를 초과한 횟수다. 이는 카메라 장치 내부의 유실 프레임 개수와 다르다.

## 새 녹화 필드

`lerobot-record`가 새로 생성하는 `bi_rebot_b601_follower`와 `rebot_vr` 데이터셋에 적용한다.

| 필드 | 의미 |
|---|---|
| `action` | `robot.send_action()` 반환 위치 목표. Star Arm 경로는 팔로워 제한을 적용한 공개 좌표(deg), Quest 경로는 브로커가 발행한 ROS 기준 목표(관절 rad, 손가락 m). 실측 위치나 CAN 펌웨어 수신 시각을 뜻하지 않는다. |
| `recording.requested_action` | 팔로워로 넘기기 직전 같은 행의 위치 목표. `action`과 이름·순서가 같다. |
| `recording.source_time` | 호스트 단조 시계(초, float64). 열 순서는 `meta/info.json`의 `names`에서 읽는다. |
| `timestamp` | 프레임 번호 ÷ 설정 FPS인 LeRobot 재생 시간. 실제 시간 간격 계산에는 `recording.source_time`을 쓴다. |

Star Arm의 `state.left/right`는 각 팔의 관측 읽기가 끝난 시각이고, Quest의 `state`는 ROS 관절 상태 헤더를 호스트 단조 시계로 옮긴 시각이다. `send_return`은 두 팔에 대한 전송 함수가 반환한 시각이다. `camera.*`는 실제 사용한 프레임 버퍼의 호스트 시각이다. RealSense RGB와 depth는 한 프레임 묶음에서 읽고, 직접 연결한 OpenCV 카메라도 이미지와 버퍼 시각을 함께 읽는다. 이를 지원하지 않는 카메라는 `read.*`에 소비자가 읽기를 마친 시각을 기록하므로 노출 시각이나 중복 프레임 판정에 쓸 수 없다.

새 필드가 없는 기존 데이터셋에 이어 녹화하면 기존 스키마와 action 의미를 유지한다. 새 전송 목표 기록을 쓰려면 새 데이터셋을 시작한다. 과거 VR 독립 기록의 `observation.source_time`·`observation.sample_time`도 검사할 수 있다. 좌우 이름이 바뀌기 전 VR v1과 현재 v2는 카메라 시리얼과 좌표 스키마를 확인한 뒤 다뤄야 한다.

## 저장 자료 확인

- 2026-10-13 정지 검증 녹화는 1개 에피소드, 91행이며 전방·양손목 RGB-D 6개 스트림에서 각각 91프레임을 확인했다. 수집 시각 기준 평균 30.00 Hz, 소스 간 최대 38.56 ms, 카메라 시각 반복 0회였다. 작업 라벨에 `SYSTEM VALIDATION ONLY`가 명시되어 있어 모방학습 시연 수에 포함하지 않는다.
- 2026-11-26 Star Arm Rerun 저장본의 관절 상태·명령 28개 시계열에는 각각 138,233개 값이 있다. Rerun 기록 시각 기준 약 29.68 Hz이고 가장 긴 간격은 약 139 ms다. 카메라 RGB-D 6개 이미지 버퍼는 static으로 저장돼 있어 이 파일로 카메라 FPS나 프레임별 동기를 복원할 수 없다.

새 소프트웨어로 실제 시연을 수집하면 먼저 한 에피소드를 위 명령으로 검사한다. 세션별 카메라 갱신율·반복 횟수·상태와 전송의 시각 차이, 스키마·태스크 라벨을 확인한다. 학습/평가 분할은 동일한 시연의 이웃 프레임이 양쪽에 섞이지 않게 에피소드 단위로 한다.
