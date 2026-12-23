# 배포 점검과 진단

## 실행본과 배포 커밋 비교

배포 저장소 루트에서 실행한다. 첫 명령은 현재 작업 중인 VR 소스, 배포 커밋의 `vr-moveit/`, 배포 작업 폴더의 `vr-moveit/`를 비교한다. LeRobot은 원본 커밋 `ca69a20`에 해당 배포 커밋의 DDS → depth-meters → Quest 녹화 패치를 임시 Git 인덱스에서 적용한 결과와 editable 소스를 비교한다. 10월에 철회한 토크 패치는 제외한다.

```bash
conda run -n lerobot python diagnostics/deployment_audit.py
conda run -n lerobot python diagnostics/deployment_audit.py --json > /tmp/rebot-deploy.json
```

`--check`는 차이 또는 미확인 연결이 있으면 종료 코드 1, 점검 자체에 실패하면 2를 반환한다. 기본 모드는 차이가 있어도 보고서를 출력하고 0으로 종료한다. `--json`에는 모든 상대 경로, 소스 커밋, 비교 대상 파일 집합의 SHA-256 지문, 패치 결과 Git 트리 ID, Python·주요 패키지 버전, Docker 이미지 ID가 들어간다. 연속 편집 중에는 실행 시점에 따라 목록이 바뀔 수 있다.

| 보고서 항목 | 어느 쪽을 기준으로 보는가 |
|---|---|
| `release_to_runtime_vr` | 배포 커밋 → 실제 VR 작업공간 |
| `release_to_packaging_vr` | 배포 커밋 → 배포 작업 폴더 |
| `packaging_to_runtime_vr` | 배포 작업 폴더 → 실제 VR 작업공간 |
| `patched_release_to_editable_lerobot` | 원본과 배포 패치 3개 → 실제 editable 소스 |

`extra`는 오른쪽에만 있는 파일, `missing`은 왼쪽에만 있는 파일, `changed`는 내용·실행 비트·심볼릭 링크 대상이 다른 파일이다. Git 추적 파일과 무시되지 않은 비추적 파일을 대상으로 한다. 양쪽에서 무시된 빌드 결과, 별도 vendor 다운로드, 사용자별 캘리브레이션은 비교 범위 밖이다. 패치 순서는 이 셋업의 설치 기준이며 다른 패치 구성을 배포할 때는 점검 기준도 함께 갱신한다.

현재 PC의 기본 위치는 배포 폴더의 형제 `rebot-vr-moveit`, `~/rebot_lerobot/lerobot-main`이다. 다른 설치에서는 `--vr-root`, `--lerobot-root`, `--entrypoint`, `--container`를 지정한다. `rebot-vr`가 가리키는 파일과 선택한 Python의 LeRobot import 경로, 컨테이너의 `/workspace` bind mount를 확인한다. 종료 상태의 컨테이너도 inspect로 확인할 수 있다. Docker 조회 불가 또는 Python 환경이 다를 때는 해당 연결을 미확인으로 표시한다.

## 장비 없이 mock과 저장 궤적 검증

```bash
/usr/bin/python3 diagnostics/offline_regression.py
/usr/bin/python3 diagnostics/offline_regression.py --vr-root ../rebot-vr-moveit
```

첫 명령은 Git `HEAD`에서 검사 대상 VR 코드와 테스트만 임시 폴더에 꺼낸다. 특정 릴리스나 롤백 후보는 `--revision <commit>`, 배포 전 로컬 변경은 `--vr-root vr-moveit`로 검사한다. 두 번째 명령은 실제 VR 작업공간의 소스를 같은 저장 입력으로 검사한다. 장비·네트워크 서비스와 연결할 필요가 없다. CPython 3.12에서 별도 검증 환경이 필요하면 venv 안에서 `python -m pip install -r diagnostics/offline-requirements.txt`로 직접 의존성을 설치한다.

검사는 클러치·입력 유효 시간, 가짜 모터가 받은 HOLD 명령, 궤적 보간을 확인한다. 리플레이는 2026-10-31 MoveIt에서 계획만 생성한 좌우 궤적 JSON과 당시 오프라인 출력 CSV를 사용한다. 원본은 VR 작업공간의 `.runtime/planning/local-replay-{left,right}.json`, rs-observer의 동명 CSV다. [보관된 입력과 기대 출력](fixtures/local-replay/)에서 팔당 65개 시각의 6축 위치(rad)·속도(rad/s)를 당시의 `elapsed_s`로 재계산한다. 허용 절대 오차는 각 단위에서 `1e-9`다. 기록된 CSV 재생으로 확인할 수 있는 범위는 소프트웨어 계산까지다. 실물 추종 오차와 CAN 지연은 별도 측정 대상이다.

복귀 후보를 고를 때는 정상 동작 시 저장해 둔 JSON의 `revision`으로 회귀 검사를 실행하고 같은 `--revision`으로 현재 차이를 확인한다. 배포 커밋 밖에 있던 파일은 그 커밋만으로 복원되지 않으므로 적용 전에 런타임 변경 및 설정의 별도 사본을 확보한다. LeRobot 패치별 복원 순서는 [패치 안내](../patches/README.md)에 있다.

## 장치 읽기 명령

오늘 실제 실행한 조회 코드를 CLI 인자를 받는 형태로 보관했다. 환경은 `conda activate lerobot`. 장치를 쓰는 teleop/뷰어를 종료하고 CAN이 UP인 상태에서 실행한다. 다음 명령은 이 보관본을 만들면서 다시 구동한 것이 아니라, 앞서 성공한 실장치 조회 절차를 재현하기 위한 것이다.

```bash
python diagnostics/read_motor_positions.py --channel can0 --expected-serial 002A00174346570220333833
python diagnostics/read_motor_positions.py --channel can1 --expected-serial 0044003E4646570E20323433
python diagnostics/read_stararm_identifiers.py --port /dev/ttyUSB0
python diagnostics/read_stararm_identifiers.py --port /dev/ttyUSB1
```

CAN 테스트는 지정한 인터페이스의 USB 시리얼을 먼저 검사하고 모터 위치 파라미터 `0x7019`를 읽는다. 리더 테스트는 제조사 Read Data 명령 `0x03`으로 모델/버전/시리얼을 읽는다. ID 변경, 토크 enable, 이동 명령을 포함하지 않는다. USB 포트를 여는 일반 동작 자체는 수행된다.

펌웨어의 독립 호스트 회귀 테스트는 `firmware/utc-t01/source/tests/test_usb_serial.c`에 있다.
