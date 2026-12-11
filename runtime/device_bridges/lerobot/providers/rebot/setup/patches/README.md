# 패치 안내: 이유, 수정 위치, 변경 전후

이 저장소는 장비 설정과 수정 이력을 보관하는 저장소다. **LeRobot 전체 소스는 포함하지 않고, 아래 `.patch` 파일에 소스 변경분과 테스트를 보관한다.** `.patch`를 GitHub에서 열면 `-`는 변경 전, `+`는 변경 후 코드다. 실제 실행 소스는 현재 PC의 `/home/jin/rebot_lerobot/lerobot-main`에 있으며 `lerobot` Conda 환경이 editable 설치로 참조한다.

| 패치 | 필요한 이유 | 적용 대상 / 상태 | 상세 설명 |
|---|---|---|---|
| [lerobot-main-dds.patch](lerobot-main-dds.patch) | D555 PoE 탐색·연결, USB/DDS context 공유, USB 전용 정보 조회 오류 처리 | 공식 LeRobot 기준 commit → 현재 적용 | [수정 경로·전후 코드](../docs/patches/01-lerobot-dds.md) |
| [lerobot-main-depth-meters.patch](lerobot-main-depth-meters.patch) | D405/D555의 서로 다른 원시 깊이 단위를 통일하고 카메라별 거리 필터 추가 | 위 DDS 패치 다음 → 현재 적용 | [수정 경로·전후 코드](../docs/patches/02-depth-meters-range.md) |
| [uid-change.patch](../firmware/utc-t01/build/uid-change.patch) | USB 시리얼이 없는 UTC-T01 두 대를 MCU UID로 구분 | PCAN/CANable 펌웨어 → 양쪽 어댑터 기록 완료 | [수정 경로·전후 코드](../docs/patches/03-utc-t01-uid.md) |
| [lerobot-d555.patch](../archive/seeed-d555/lerobot-d555.patch) | 구 Seeed 브랜치에 D555 모델·DDS 지원 추가 | Seeed DepthCameraSupport → 과거 구현 | [수정 경로·전후 코드](../docs/patches/04-legacy-seeed.md) |
| [dds-compatibility.patch](../archive/lerobot-main/dds-compatibility.patch) | main 전환 당시 DDS 수정 보관 | 현재 `lerobot-main-dds.patch`와 바이트가 같은 사본 | [중복 파일 설명](../docs/patches/01-lerobot-dds.md#보관본과의-관계) |

## 현재 LeRobot에 적용하는 순서

기준은 Hugging Face LeRobot `ca69a2068462a37f7cdcb74180927a2f863d2bf7`이다. 다른 commit에 적용하려면 해당 버전과 차이를 검토해야 한다. 다음은 **수정되지 않은 기준 소스에 재현할 때**의 명령이며, 이미 적용된 현재 PC에는 반복 적용하지 않는다.

```bash
export SETUP_REPO=/absolute/path/to/rebot-b601-rs-setup
cd /absolute/path/to/lerobot-main
git rev-parse HEAD
git status --short
git apply --check "$SETUP_REPO/patches/lerobot-main-dds.patch"
git apply "$SETUP_REPO/patches/lerobot-main-dds.patch"
git apply --check "$SETUP_REPO/patches/lerobot-main-depth-meters.patch"
git apply "$SETUP_REPO/patches/lerobot-main-depth-meters.patch"
```

`.patch`를 이 설정 저장소에 두는 것만으로 다른 PC의 LeRobot이 바뀌지는 않는다. 실행 환경이 참조하는 LeRobot 소스에 적용해야 한다. SDK 설치·editable 설치·DDS 환경 변수는 [환경 재구성 절차](../docs/02-installation.md)를 따른다.

깊이 범위는 [카메라 설정](../configs/cameras.json), 실제 양팔 실행 설정은 [teleop-dual-rgbd.json](../configs/teleop-dual-rgbd.json)에 보관한다. 두 JSON 모두 참고용 보관 파일이며, 실행 시 지정한 설정만 읽힌다. 명령행에 직접 넣는 방법은 [teleop 구문](../docs/04-calibration-teleop.md)에 있다.

## 적용 여부 확인과 되돌리기

현재 변경분이 남아 있는 소스에서는 `git apply --reverse --check`로 역적용 가능 여부를 확인할 수 있다. 이는 확인만 수행한다. 적용 이후 추가 수정이 있으면 확인이 실패할 수 있으므로 실패를 미적용으로 단정하지 않는다.

```bash
git apply --reverse --check "$SETUP_REPO/patches/lerobot-main-depth-meters.patch"
# DDS 역적용 확인은 depth 패치를 실제로 되돌린 소스에서 수행
git apply --reverse --check "$SETUP_REPO/patches/lerobot-main-dds.patch"
```

실제 소스 롤백은 변경 사항을 보관한 뒤 **depth → DDS 역순**으로 위 명령의 `--check`를 빼서 수행한다. depth 패치를 제거하면 실행 설정에서 `depth_min_m`/`depth_max_m`도 제거해야 한다. 롤백은 이미 저장한 데이터셋을 변환하지 않는다. 펌웨어 복구는 Python 패치 역적용과 별개이며 [UTC-T01 복구 절차](../docs/05-utc-t01-firmware.md)를 따른다.


## Quest 녹화 버튼 패치 (2026-10-20)

`lerobot-main-quest-record-controls.patch`는 `lerobot_record.py`에 선택적인
`teleop.recording_controls` context hook을 추가한다. 좌측 스틱 오른쪽=구간 종료, 좌측 스틱 왼쪽=현재
미저장 에피소드 재녹화는 VR 플러그인·브로커에서 제공한다. 다른 리더와 일반 텔레옵은 유지된다.
실제 `/home/jin/rebot_lerobot/lerobot-main`에는 적용 완료다. 다른 환경에서는 해당 소스 기준으로
`git apply --check` 후 적용한다. 실물 녹화 검증과 파일 저장/재생 시험은 별도다.
[녹화 버튼 구현 경로와 시험 범위](../vr-moveit/docs/gripper-contact-haptics-handoff.md#추가-요청-녹화-세션-전용-quest-버튼-조작).


## Star Arm 원본 복원 (2026-10-22)

`lerobot-main-no-bulk-torque-release.patch`는 과거 이력이며 현재 적용하지 않는다.
직접 B601 팔로워는 기준 commit의 원본 구현·설정을 사용하고, VR은 `vr-moveit/`의
전용 출력 제어기로 기존 토크 처리 방식을 유지한다. 카메라·Quest 녹화 패치는 그대로다.
[원본 복원 범위와 토크 동작 차이](../docs/patches/05-no-bulk-torque-release.md).

## B601 녹화 데이터와 수집 시각

새 B601 녹화는 팔로워가 반환한 목표와 카메라·관절의 호스트 시각을 기록한다. 기준 소스에 DDS, depth, Quest 녹화 버튼 패치를 적용한 뒤 [녹화 시각 패치](lerobot-main-recording-times.patch)를 적용한다. Quest 녹화에는 같은 버전의 배포 저장소에 있는 VR 플러그인과 브로커도 필요하다. [저장 자료 검사 및 학습 로더 점검](../vr-moveit/docs/teleop-dataset-audit.md).

## Star Arm 관절 진단

기준 커밋 `ca69a2068462a37f7cdcb74180927a2f863d2bf7`에서 재구성할 때는 [11월 26일까지의 Star Arm 제어 기준](lerobot-main-star-teleop-baseline.patch), [관절 진단](lerobot-main-star-joint-diagnostics.patch) 순서로 적용한다. 첫 패치는 이 PC에 이미 적용돼 있던 연속각 처리, 측정 자세에서 시작하는 보간, RS 어깨의 공개각 범위 −200~0°를 보관한다. 두 번째 패치는 선택한 관절의 입력·요청·제출·측정값을 시각화한다. 두 패치가 다루는 파일은 카메라·녹화 패치와 겹치지 않는다. 현재 editable 소스에는 두 단계가 적용돼 있다. [사용법과 관측 근거](../vr-moveit/docs/joint-diagnostics.md).
