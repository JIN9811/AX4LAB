# 비전 연결 관리

2026-12-02. 기존 MTC 작업과 로봇 실행 알고리즘을 유지하면서 카메라 연결 수명을 관리한다.

## 화면

- MTC 작업판 상단 **비전** → `http://127.0.0.1:8787/#vision`. 기존 `#grasp-cameras` 주소도 유지한다.
- RViz **Robot Home**은 Home movement / Motors·torque / Error recovery / Vision / Workcell alignment로 나눈다. 각 구역을 접어도 상태 갱신은 유지한다. 작은 창에서는 패널 내부를 스크롤한다.
- Vision에 상부 D555, 왼손목 D405, 오른손목 D405 각각 Connect / Disconnect와 실시간 상태·마지막 프레임 경과 시간을 표시한다. 수신 중은 녹색, 연결 중은 노란색, 오류·상태 수신 끊김은 빨간색이다.
- 연결 성공 응답과 실제 프레임 수신을 구분한다. 워커 상태가 오래되면 이전 수신 상태를 계속 정상으로 표시하지 않는다. 오류일 때 Connect로 재연결할 수 있다.

## 사전 연결과 API

D405 양쪽을 `connected`로 설정했다. 기존 `CameraControls`의 resident 카메라를 작업 사이에 유지하고, 촬영 세션은 이 연결을 재사용한다. `.runtime/grasp-search/wrist-cameras.json`에 저장되며 검색 워커 재시작 시 `start_pinned()`가 복원한다. Disconnect는 장치를 해제하고 `disabled`로 저장한다. MTC 화면의 기존 작업 시 연결(`auto`) 선택도 남아 있다. 화면 진입만으로 연결 정책을 바꾸지는 않는다.

- `GET /api/grasp/cameras`: `available`, `busy`, 카메라별 `mode`, `state`, `last_frame_at`, `error`, `in_use`.
- `PATCH /api/grasp/cameras/{d555|d405_left|d405_right}`: `{"mode":"connected"}` 또는 `{"mode":"disabled"}`. D405는 `auto`도 지원한다.
- HTTP 변경 요청은 `GET /api/session`에서 받은 토큰을 `X-Rebot-Token` 헤더로 전달한다.
- RViz는 `/grasp_search/status`의 동일한 `camera_status`를 구독하고, 기존 `/grasp_search/cameras/config` (`rcl_interfaces/srv/SetParametersAtomically`, 문자열 `camera`·`mode`)를 호출한다. 별도 카메라 소유자나 촬영 파이프라인을 만들지 않는다.

## 적용·확인

- 세 카메라 각각 실제 Disconnect → Connect → 새 프레임 수신을 확인했다. 최종 상태는 모두 상시 연결·수신 중이다.
- 웹 164개 테스트와 프로덕션 빌드, RViz Home 패널 8개 Qt 테스트 통과. 기존 홈/모터/복구/정렬 조작 경로를 유지했다.
- MTC 정적 파일과 RViz 플러그인을 실제 실행 환경에 적용했다. 다음 컨테이너 생성용 `rebot-tasks:jazzy` 이미지도 갱신했다. RViz 창만 같은 설정·실행 인자로 다시 열었다. 로봇 이동·토크 명령은 보내지 않았다.
- 전체 7개 저장 작업의 정의·리비전 비교와 카메라 연결 왕복 결과는 `.runtime/task-console/vision-controls-2026-12-02/`에 보관한다.

## D555 재접속 수정 — 2026-12-02

프레임 수신 timeout 이후 상시 추적기가 `Advanced mode expects camera to have a depth sensor`를 반복했다. 정렬용 촬영에 적용했던 DDS 전용 D500 검색이 상시 추적기에는 빠져 있었고, 오류 후에도 동일 context/pipeline을 재사용했다. `tools/d555_specimen_tracker.py`도 `sw_only | D500` mask를 사용하도록 수정하여 USB D405를 검색에서 제외했다. 매 재접속마다 context/pipeline을 다시 만들며, 이미 끊긴 스트림의 stop 오류가 재연결 루프를 종료하지 않게 했다.

기존 카메라 Connect API로 D555 추적기만 교체했다. 두 D405와 로봇 제어기·MoveIt은 유지했다. 첫 재검색에는 장치가 발견되지 않았고 이후 DDS 장치가 다시 나타나 컬러/깊이 수신이 복구됐다. 최초 프레임 단절의 하드웨어 원인은 확정하지 않았다. 유선 링크와 카메라에서 오는 DDS 패킷을 확인했다.


### D555 본체 위치 갱신 검출기 (2026-12-02)

Align with D555의 실제 RGB-D 정합 코드는 별도 실행 폴더
`/home/jin/Documents/Codex/2026-10-08/w/outputs/ax4lab-workcell`에 있다.
`printer_registration.py`는 하단/본체 ICP와 모서리 후보를 관측 품질에 따라 결합한다.
코너 결측만으로 본체 갱신을 막지 않으며, 결과의 `fit.ensemble`에 후보별 근거를 남긴다.
기존 AX4LAB 정렬 API, MoveIt scene bridge, 배치/베드 revision 분리는 그대로 사용한다.
배포 저장소 수정만으로 이 별도 검출기 실행 코드가 자동 갱신되는 것은 아니다.
