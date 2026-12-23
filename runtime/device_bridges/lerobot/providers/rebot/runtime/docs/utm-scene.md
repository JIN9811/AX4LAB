# QM100T와 테이블의 MoveIt 통합

2026-11-09: 사진으로 재구성한 QM100T를 기존 MoveIt 작업공간에 추가했다.
설정은 `src/rebot_vr_mock/config/workcell.json`, 테이블 URDF 조립은
`workcell.py`, UTM 변환/충돌 형상은 `utm_scene.py`, ROS 등록은 `utm_node.py`가 맡는다.
기존 로봇 베이스 좌표, 관절 영점, 제어 경로는 바꾸지 않는다.

## 좌표와 치수

world Z=0은 테이블 상면이며 +X는 가까운 끝에서 테이블 안쪽이다.
사용자가 UTM을 **양팔 베이스가 가까운 X=0 끝**에 놓도록 지정했다.
UTM 앞면은 +X를 향하고, 본체 원점은 world (-0.380, 0.010, -0.560)m,
yaw=+90°다. 사용자 배치 정정에 따라 UTM 오른쪽 베이스 끝을 오른팔 쪽
테이블 끝선 Y=-0.450m에 맞췄다. UTM 폭920mm와 테이블 폭900mm의
차이20mm는 왼쪽으로만 나오며, UTM 왼쪽 끝은 Y=+0.470m다.
테이블과의 X 방향10mm 이격은 미측정 배치값이다.
2026-11-30에 압축면의 Z를 보정했다.
`placement_calibrated=false`는 전체 3차원 좌표 등록 상태를 나타낸다.

| 항목 | 모델값 | 근거 |
|---|---:|---|
| 테이블 상판 면적 | 900×900mm | 기존 지정값 유지 |
| 바닥에서 상판 높이 | 약565mm, 판독 오차 약±10mm | 사진30613/30614의 줄자와 나무 가장자리 |
| 나무 상판 두께 | 약25mm, 판독 오차 약±3mm | 사진30613 |
| 알루미늄 프로파일 | 약40×40mm | 사진30612/30613의 프레임 비례 |
| 프로파일 외곽 | 900×900mm, 상판과 같은 외곽 | 사용자 수정: 가장자리 여유 없이 채움 |
| 바퀴 지름 / 하부 선반 두께 | 약60 / 18mm | 사진 비례 추정 |
| 하부 선반 윗면 | 바닥에서158mm | 위 프레임 치수로 구성 |
| UTM 베이스 / 전체 높이 | 920×750 / 1910mm | 사용자 실측값 |
| UTM 검은 베이스판 윗면 | 바닥에서531mm | 사용자 실측값 |
| UTM 프레임 가로 | 205+472+205=882mm | 왼쪽부터205,677,882mm 누적 실측 |
| UTM 앞 여유 / 기둥 깊이 / 뒤 여유 | 120 / 320 / 310mm | 사용자 지정 |
| 기본 압축판 간격 | 367mm | 2026-11-30 압축면 보정 |

UTM 하부 압축판 접촉면은 world Z=85mm, 상부는 기본 Z=452mm다.
상부 아랫면은 오른팔 손가락 브라켓의 위쪽 대각면 접촉 자세로 추정했다.
45° 받침대의 테이블 접촉면은 양팔 모두 X=60mm에서 시작하며, 양옆 테이블 끝에서
각각 130mm 안쪽이다. 현재 base_link 중심은 left=(185,+263.078,56.922)mm,
right=(185,−263.078,56.922)mm다. 받침대 바닥의 STL 기준점은 [테이블 배치](table-layout.md)에 있다.

TF에서는 `world → qm100t_base → qm100t_lower_platen → qm100t_upper_platen`으로
두 압축면 중심을 조회한다. 두 프레임 모두 +Z가 위쪽이고 상부 중심은 하부에서
승인된 간격만큼 위에 있다. 고정 변환은 최초 MoveIt 장면 승인 후 발행하고
가동 변환은 마지막 승인 간격으로 10Hz 갱신한다. 저장 캡처·실측점 검증은
[좌표 점검](workcell-frame-check.md)을 참조한다.

## 모델과 충돌 형상

완성된 UTM의130개 시각 부품을 고정 본체, 가동 크로스헤드, 네 벨로즈의
6개 COLLADA 묶음으로 내보냈다. 분리된 인디케이터와 지지암, 뒷면 로드셀
명판, 속이 빈 상·하 지그 및 압축판을 유지한다. 인디케이터 케이블/커넥터와
앞면·오른쪽 외장 스티커는 없다. 라이선스는 `assets/qm100t/ATTRIBUTION.md`에 있다.

MoveIt에는 `qm100t_fixed`, `qm100t_crosshead`, 네 `qm100t_bellows...` 물체로
등록한다. 지그 구멍과 플래튼 표면은 삼각형 mesh로 보존하며, 시각용 작은
나사/글자는 충돌 모델에서 생략한다. 테이블은 상판·프레임·선반·바퀴·바닥의
URDF 충돌 형상을 갖는다. 프로파일의 홈은 시각 표현이며 충돌은 사각 단면이다.
하부 선반은 프로파일 외곽까지 확장하고 네 기둥 자리만40×40mm로 따내어 하부 가로보 위에 놓인다.

UTM 바퀴와 바닥의 정상 접촉만 `qm100t_fixed`↔`workcell_floor`로 허용한다.
기존 ACM을 조회하여 이 한 쌍을 추가하므로 기존 로봇/물체의 설정을 보존한다.
간격 변경은 ACM을 변경하지 않는다. 2초 간격의 조회로 장면 누락 또는 접촉
설정 유실을 복구하며 서비스 응답이5초 동안 없으면 해당 요청을 취소하고 재시도한다.

## 실행 및 데이터 경로

기존 mock / observe / grasp_planning / hardware_vr / physical_planning /
reorient_virtual / object_scan_virtual launch에 `utm_scene`가 포함된다.
held_route는 원본 장면의 전체 스냅샷을 가져오므로 별도 UTM 게시자를 시작하지 않는다.
RViz의 `QM100T`는 `/utm/interactive`의 고정 InteractiveMarker를 표시한다.
`Interact` 도구에서 UTM 본체를 우클릭하면 `Reconnect`, `Input range (mm)`를 사용할 수 있다.
기존 `/utm/visual` MarkerArray도 호환용으로 발행하지만 같은 RViz에서 중복 표시하지 않는다.

| 경로 | 형식 | 용도 |
|---|---|---|
| `/utm/model_gap_mm` | `std_msgs/Float64` | 수동 모델 간격 입력, mm. Reconnect 전까지 자동 갱신을 멈춤 |
| `/utm/visual` | `visualization_msgs/MarkerArray` | MoveIt 반영 승인을 받은 시각 형상 |
| `/utm/interactive` | InteractiveMarkerServer | UTM 형상과 우클릭 메뉴 |
| `/utm/status` | `std_msgs/String` JSON | 마지막 승인 간격, 접촉면 좌표, 배치/시리얼 보정 상태 |

간격은0~740mm의 유한수만 받는다. 이 범위는 모델 기하 범위이며 실물 운전
범위가 아니다. 입력을 받으면6개 충돌 물체를 한 장면 diff로 갱신하고,
MoveIt이 성공 응답한 뒤 대응하는 시각 형상을 발행한다.

### 실시간 간격과 우클릭 메뉴 (2026-11-10)

읽기 전용 진단은 호스트에서 `rebot-grasp utm-status`를 사용한다. `serial.measurement_fresh`가
참이면 `serial.disp2_mm`은 기존 AX4LAB 세션에서 GET으로 읽고 검증한 현재 DISP2다.
`serial.gap_mm`은 domain 73의 보정 기준을 적용한 값이다.
측정이 없거나 수동 모드·보정 파일 오류일 때 현재 간격은 `null`이다. `moveit_scene`은 별도로
`.runtime/workcell-scene/live.json`의 캐시 시각과 장면 속 측정 시각을 확인한다. MoveIt 중지 등으로
캐시가 오래됐다는 사실만으로 시리얼 단절을 판단하지 않는다. `comparison: same_gap`은 간격 비교 결과일
뿐이며 실행 준비 판정이 아니다. 이 명령은 재연결하거나 상태를 저장하지 않는다.

이전에는 웹 뷰어만 시리얼 값을 읽고 RViz는 기본30mm로 시작했다.
이제 `utm_live.py`가 기존 AX4LAB 시리얼 세션을 읽고 `utm_node.py`가 같은 간격으로
충돌 mesh와 RViz mesh를 갱신한다. 시리얼 포트를 직접 열지 않으므로 AX4LAB과 포트가 충돌하지 않는다.

- **시작:** AX4LAB API가 이미 연결돼 있으면 최신 `DISP2`를 읽는다. 연결이 없으면 저장된 마지막 승인 간격을 유지하며, 저장값도 없을 때만 기본 367mm를 쓴다.
- **Reconnect:** QM100T 프로필을 다시 조회한다. 2초 이내의 유효한 DISP2 측정이 있으면 기존 세션을 유지한다. 포트가 열려 있어도 측정이 없거나 오래됐거나 유효하지 않으면 선택된 QM 프로필의 `disconnect` → `connect` API로 수신 세션을 다시 연다. 끊긴 세션은 `connect`만 호출한다. 이동·영점 명령은 보내지 않는다. 일반 조회는 유지하며, 자동 모드에서 유효한 최신 측정을 60초 동안 못 받으면 아래 자동 재요청 규칙을 적용한다.
- **Input range (mm):** 현재 실제 위·아래 압축판 간격을0~740mm 숫자로 입력한다. 연결 중이면 현재 DISP2와 입력 간격을 한 쌍의 기준으로 저장하고 이후 상대 변위를 반영한다. 취소하면 변경하지 않는다.
- **연결 없이 입력:** 수동 간격을 유지한다. 자동 수신이 돌아와도 덮어쓰지 않고, 사용자가 Reconnect를 눌렀을 때 기존 보정 기준으로 실시간 표시를 재개한다. 연결되지 않은 상태의 입력은 새 시리얼 기준을 만들지 않는다.
- **중간 연결 끊김:** 마지막 승인 위치를 유지한다. 일반 실시간 모드에서는 정상 수신이 재개되면 다시 갱신한다. 누락값·체크섬 오류·2초 초과 데이터·잘못된 단위·모델 범위 밖 값도 위치를 바꾸지 않는다.

보정 계산식은 다음과 같다.
`gap_mm = reference_gap_mm - (abs(DISP2_mm) - reference_abs_mm)`.
기본 기준은 `abs(DISP2)=314.46mm → gap=367mm`다. 324.46mm에서는 간격이 357mm다.
Input range로 입력한 기준은 QM 프로필 ID별로 저장한다. 브라우저의 localStorage와는 별도다.

실행 작업공간의 `.runtime/utm-live/domain-73.json`에 마지막 승인 간격·수동/자동 모드·보정 기준을 저장한다.
다른 ROS domain은 다른 파일을 쓴다. `state_file` 파라미터로 위치를 지정할 수도 있다.
기본 API는 `http://127.0.0.1:7861`이며 `serial_base_url`로 바꿀 수 있지만 loopback만 허용한다.
QM 프로필이 여러 개면 `serial_profile_id`를 지정해야 한다. `serial_enabled:=false`는 시리얼을 읽지 않는 격리 시험용이다.

수신은 별도 worker에서0.05초마다(20Hz 목표) 조회하고, 완료 확인 및 장면 반영은10ms 타이머로 처리한다. HTTP를 기다리는 동안 ROS 콜백은 계속 동작한다.
숫자 입력창도 별도 프로세스다. UTM 또는 로봇의 이동·토크·영점 명령은 보내지 않는다.
실물 설치 좌표가 미보정인 사실은 그대로이며, 간격 보정과 장비의 공간 위치 보정은 별개다.

## 재생성과 검증

에셋 재생성: `python3 tools/build_utm_assets.py --source /path/to/utm-model`.
이미 생성된 에셋은 패키지에 포함하므로 정상 실행에는 원본 사진/모델 폴더가 필요 없다.

관련 단위 검증은 `test_table_layout.py`, `test_utm_scene.py`, `test_utm_node.py`다.
ROS Jazzy 컨테이너에서 테이블 기준면, 동일한 시각/충돌 변환, 범위 거부,
장면 거절/응답 유실/복구, 기존 ACM 보존을 검사한다.
`tools/check_utm_scene.py`는 고립된 ROS domain176에서 실제 MoveIt/FCL을 사용해
기본 상태 유효성, 두 압축판 접촉,30mm 틈의 여유, 간격 변경 시 충돌 물체 이동,
NaN 거부를 확인한다. 실제 컨트롤러나 CAN 장치를 연결하지 않는다.

`tests/test_utm_live.py`는 시리얼 검증, 연결 끊김, 재연결, 수동 기준, 프로필별 보정 저장을 확인한다.
`tools/check_utm_live.py`는 격리 ROS domain179에서 모의 시리얼/장면 서비스와 실제 ROS 메뉴 이벤트를 사용해
시작 간격, 입력, 이후 변위, 연결 끊김, 수동 유지, Reconnect, 시각/충돌 일치 및 저장을 검사한다.

전체 저장소 테스트는 ROS/LeRobot/영상 의존성 누락 및 범위 밖 테스트 실패가 있어 전체 통과로
보고하지 않았다. 이번 범위의 검증 결과 및 동기화 목록은 로컬 작업 증거에 보관한다.

2026-11-10 실행 확인: 실제 DISP2=560.26mm → 플래튼 간격147.54mm가
MoveIt 승인 장면과 RViz에 반영됐다. crosshead mesh Z 좌표 일치 오차는0m였고,
UTM interactive marker 메뉴2개와 RViz 구독을 확인했다. 관련 단위 검사46개 및
격리 ROS 메뉴/통신 상태 시험을 통과했다. 실제 통신을 강제로 끊는 시험은 하지 않았다.

### 반영 주기 개선 (2026-11-10)

초기 구현은 시리얼0.5초 조회와 장면0.25초 타이머 때문에 지연이 컸고,
매번 고정 본체까지6개 mesh를 다시 만들고 전송했다. 실측으로 전체 메시지는987,881bytes,
생성 약78.8ms와 직렬화 약17.8ms가 걸렸다.

현재는 초기 등록·장면 복구에만 전체 mesh를 보내고, 정상 간격 갱신에서는
고정 본체를 유지한다. 강체 크로스헤드는 마지막 전체 등록 위치에 대한 **절대 이동값**을
CollisionObject MOVE로 전달하고, 길이가 달라지는 작은 벨로즈4개만 mesh를 갱신한다.
이는 [MoveIt Jazzy의 MOVE 처리](https://github.com/moveit/moveit2/blob/jazzy/moveit_core/planning_scene/src/planning_scene.cpp)를 따른다.
시각/충돌 형상 승인 순서는 유지한다. 새 메시지는19,545bytes이며 생성+직렬화 약2.8ms다.
프로필 목록은10초 캐시하며 Reconnect는 즉시 다시 조회한다. 동일 상태의 불필요한 파일 저장도 생략한다.

2초 주기 장면 점검은 간격 갱신과 독립적으로 진행한다. 계속 움직이는 동안에도
다른 게시자가 지운 UTM 고정 물체를 복구하며, MOVE가 거부되면 전체 장면을 다시 등록한다.
격리된 실제 MoveIt에서20Hz 목표100회 시험:100회 승인,19.84Hz, 평균12.8ms,
p95 17.8ms(모델 입력→MoveIt 승인), 전 부품의 world mesh 오차0m.
이 지연 수치는 시리얼 센서 자체의 지연이나 RViz 렌더링 시간을 포함하지 않는다.


## 2026-11-12: UTM 메뉴는 우클릭으로만 열기

`utm_node.py::make_interactive()`의 `MENU` 모드는 RViz Jazzy에서 좌클릭에도
메뉴를 연다. `BUTTON`으로 바꾸고 좌클릭 콜백을 등록하지 않아, 좌클릭은
아무 작업도 실행하지 않고 우클릭의 `Reconnect` / `Input range (mm)`만 유지한다.
근거: [RViz Jazzy InteractiveMarkerControl 구현](https://github.com/ros2/rviz/blob/jazzy/rviz_default_plugins/src/rviz_default_plugins/displays/interactive_markers/interactive_marker_control.cpp).

UTM 관련 기존 테스트 34개 통과. 실행 중 `/utm/interactive/get_interactive_markers`
응답에서 `BUTTON` 모드와 두 메뉴 항목을 확인했다. UTM 노드만 다시 로드했으며,
RViz와 모터 제어기는 재시작하지 않았다.

## 2026-11-13: 측정이 없는 연결에서 Reconnect 복구

실제 API가 `state=connected`, `measurement=null`, `age_s=null`, `stale=false`를
반환했다. 기존 코드는 `connected`만 보고 재연결을 건너뛰었다. AX4LAB의
`connect` API 자체도 이미 열린 세션에서는 아무것도 하지 않으므로, 명시적인
Reconnect는 유효한 최신 DISP2가 없는 연결에 한해 수신 세션을 닫았다 다시 연다.
새 측정이 도착하기 전에는 기존 승인 간격을 유지하고, 정상 측정 중인 공유 세션은 유지한다.

회귀 검증은 측정 없음·stale·오래된 타임스탬프에서 재연결, 정상 연결 유지,
일반 조회의 무변경, 다른 장비 프로필 거부, 연결 해제 실패 시 중단을 확인한다.
UTM/테이블 관련 단위 테스트 42개와 격리 ROS 메뉴/간격 수용 검사를 통과했다.

실제 장비 확인에서는 수신 세션 ID가 변경되어 재연결 요청 실행은 확인했으나,
이후에도 `rx_bytes=0`, `tx_bytes=0`, `parse_errors=0`, `measurement=null`이었다.
USB 고유 ID `CQEAb2A8J14`의 현재 `/dev/ttyUSB0`는 AX4LAB 프로세스만 열고 있었고,
열린 파일과 현재 장치의 inode/장치 번호도 일치했다. 서버 오류나 다른 reader는
확인되지 않았다. 이 결과만으로 장비 전원·출력 설정·케이블·드라이버 중 원인을
확정할 수 없으며, 실측 데이터 수신 복구로 보고하지 않는다.

Python 소스는 editable 설치이므로 빌드가 필요하지 않지만, 실행 중 UTM 노드는
변경 전 코드를 유지하므로 새 프로세스로 로드해야 한다. AX4LAB 서버나 모터 제어기
재시작은 이 수정에 필요하지 않다.


### 2026-11-13 수신 복구와 어댑터 고정

AX4LAB QM100T 프로필은 USB 시리얼 `CQEAb2A8J14` 및
`/dev/serial/by-id/usb-Prolific_Technology_Inc._USB-Serial_Controller_CQEAb2A8J14-if00-port0`
으로 저장했다. 현재 장치명은 `/dev/ttyUSB0`이며 번호 대신 고유 ID로 재탐색한다.
통신 설정은 기존 115200/8N1, flow control 없음, `observed60`을 유지한다.

사용자는 UTM 프로그램을 꺼둔 것이 수신 중단 원인으로 보인다고 알렸다.
같은 어댑터에서 원시 데이터 수신이 시작됐고, 브릿지 재연결 후 `receiving`,
checksum 정상, parse error 0, DISP2=479.25 mm를 확인했다. 브릿지의 TX는
0바이트로, 이 복구에서 장비 동작·영점·송신 시작 명령은 보내지 않았다.
프로그램 실행과 송신 시작의 관계는 관측 및 사용자 설명에 근거하며,
정확한 송신 활성화 프로토콜은 아직 검증하지 않았다. 이 장비 구성에서는
UTM 프로그램도 실행한 상태로 연결하고, 포트 열림과 실제 수신 상태를 구분한다.

### 2026-11-17: 갱신 중단 시 1분마다 재요청

`utm_node.py::poll_serial()`은 자동 수신 모드에서 유효한 최신 측정을 받지 못하는
상태가 60초간 지속될 때 기존 `Reconnect` 경로로 한 번 요청한다. 실패가 계속되면
마지막 요청부터 60초가 지난 뒤 한 번씩만 재시도한다. 실제 API 호출 직전에도
최신 측정을 다시 검사하므로 그 사이 수신이 복구되면 세션을 재연결하지 않는다.

- 같은 간격을 계속 수신하는 정상 정지 상태는 갱신 실패가 아니다.
- 정상 수신이 돌아오면 재요청 타이머를 해제한다.
- 수동 간격 모드와 `serial_enabled=false`에서는 자동 재연결하지 않는다.
- 우클릭 `Reconnect`는 즉시 실행하며, 다음 자동 요청까지 다시 60초를 기다린다.
- 대기·실패 중에는 마지막 승인 간격을 유지한다. 새 장비 이동 명령은 없다.

이 정책은 시리얼 수신 복구용이다. 정상 20Hz 목표 조회와 MoveIt 장면 승인·유실
복구 주기는 유지한다. 시간 경계, 반복 실패, 정상 동일값, 수동 입력, 명시적
재연결과의 간격을 모의 시간으로 검사한다.
