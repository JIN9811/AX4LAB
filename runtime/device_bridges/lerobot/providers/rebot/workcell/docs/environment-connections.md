# AX4LAB 모델 / 환경 연결

## 2026-11-29 UTM 접면과 프린터 커버

- UTM 이전 배치 X−385mm에는 본체 기준 임의의 10mm 틈이 있었다. 실제 모델에는 본체 앞면보다 5mm 나온 체결부가 있어, 작업대 쪽으로 5mm 이동한 X−380mm에서 전면 외곽이 작업대 프레임 X0에 닿는다. Y10mm와 공통 바닥 높이 Z−565mm, 다른 모든 장비 좌표는 유지했다. 저장 배치 revision21, Reset 기본 배치, 원래 workcell 설정을 함께 수정했다. 본체의 넓은 면은 체결부보다 5mm 안쪽에 있으며, 이를 없애려고 프레임과 겹치게 밀지는 않았다. 새 실측이 아닌 모델 외곽 정렬이다.
- X2D 양쪽 Z축 커버 테두리를 사이드벤트/창턱 선에 맞춰 24mm 내리고, 카메라를 그 위로 함께 이동했다. 단독 프린터와 전체 환경의 두 프린터, USD·URDF·Blender가 같은 형상을 쓴다.
- RViz 메시 URI에 형상 해시를 사용하여 같은 장비 위치에서 모델만 수정했을 때 예전 메시가 캐시에 남는 문제를 방지한다. 모델 갱신 후 환경 연결기만 새 자산을 읽었으며 모터 제어기나 MoveIt 본체는 재시작하지 않았다. Isaac 출력 자산은 갱신했으며 실행은 필요할 때만 한다.

## 진입점

- AX4LAB 홈의 **Virtual Lab** → `/static/virtual-lab.html`.
- **Serial Communication → QM100T → 전체 모델**도 같은 Virtual Lab로 연결된다. 선택한 serial `profile_id`를 유지한다.
- 탭: 환경, 모델9개, UTM 기존 시리얼·플래튼 페이지, X2D 가동 모델, 작업 콘솔.
- 페이지는 한 iframe만 사용한다. 탭을 바꾸면 이전 3D 화면을 제거한다. 목록에 WebGL 캔버스9개를 미리 만들지 않는다.

## 공통 데이터와 반영

`layout.json` → `/api/scene` → `ax4lab_scene_bridge.py` → MoveIt collision objects / RViz markers.

`layout.json` → `isaac_scene.py` → native USD stage. 기존 URDF를 Isaac 6.2 공식 importer로 변환한 16개 가동 관절 모델을 참조한다. 장비 메시와 배치는 공통 자산을 쓴다. `exports/workcell.usda`는 정적 스냅샷이며, `exports/isaac/workcell.usda`가 native 로봇 모델을 포함한다.

- 책상, 두 프린터 본체/베드, 폼보드는 `ax4lab_*` collision IDs로 추가한다.
- 저울은 기존 `cas_scale_body/pan` 소유 노드가 새 배치를 읽는다. UTM은 기존 `qm100t_*` 소유 노드가 위치와 실시간 플래튼을 유지한다. 중복 저울/UTM을 추가하지 않는다.
- 첫 연결은 메시 ADD, 이후 위치/베드 변경은 MOVE만 전송한다.5초마다 존재 여부만 확인하며 메시를 반복 게시하지 않는다.
- 웹, Isaac은 `/hardware/joint_states` 읽기 전용 중계를 쓴다. 새 피드백이 없으면 마지막 상태를 유지한다. Isaac 기본은 일시정지 상태의 디지털 트윈 보기다. 물리 동역학, 접촉 튜닝, 실제 경로 실행은 이번 검증 범위가 아니다.
- 로봇 작업대/베이스 위치는 실행 중인 로봇 description과 일치해야 한다. 달라지면 반영 완료로 표시하지 않고 모델 재로딩 필요를 반환한다. 이 연결기가 실제 로봇의 기준좌표나 컨트롤러를 몰래 바꾸지 않는다.
- AX4LAB 배치 중계를 활성화한 동안 scale/UTM 장비 좌표의 공통 원본은 layout.json이다. 플래튼 값은 기존 시리얼 연결을 계속 따른다.

## 명령

```bash
ax4lab-scene start       # 웹 + 실행 중인 MoveIt의 환경 연결, 모터 시작 아님
ax4lab-scene status      # 실제 반영 revision / 연결 상태
ax4lab-scene moveit      # 환경 연결 재요청; MoveIt 본체는 rebot-planning으로 관리
ax4lab-scene isaac       # 필요할 때만 Isaac 창 실행
ax4lab-scene isaac-stop  # Isaac만 종료하여 메모리 해제
ax4lab-scene restart     # 장면 웹 재시작; 로봇 제어기 유지
ax4lab-scene stop        # 장면 웹/Isaac 종료; MoveIt의 기존 충돌 환경 유지
```

연결 옵션은 `connections.json`: `moveit_auto_connect`, `isaac_root`, `isaac_auto_start`(현재 false). Isaac 자동 시작은 사용하지 않으며 버튼/명령으로만 시작한다. 자동 MoveIt 연결도 실제 플래닝 컨테이너가 떠 있을 때만 작동한다.

## API

기존 loopback 동일 출처 제한과 ETag 저장 검사를 유지한다.

- `GET /api/scene`: revision, world 좌표계의 metre 변환행렬, 장비별 bed offset.
- `GET /api/environments`: MoveIt/Isaac 수신 revision 및 연결·대기·오류 상태. source 수신 실패를 지난 성공 상태로 덮지 않는다.
- `GET /api/live`: 측정 관절과 UTM/저울 상태. 장비 명령을 받지 않는다.
- `POST /api/connectors`: `{ "action":"moveit-start" | "isaac-start" | "isaac-stop" }`.

상위 Virtual Lab은 같은 API/모델 목록을 사용하면 된다. 기존 UTM 페이지와 장비 통신 API를 교체하거나 별도 장비 제어 세션을 생성하지 않았다.

## 메모리와 검증

- 단독 모델 URL `/?model=scale`은 scale.bin 한 개만 요청하는 것을 브라우저에서 확인했다. 목록은 HTML만 사용한다.
- 프린터 두 대는 웹 geometry/material과 USD asset을 공유한다. 갱신 시 bbox/좌표만 바꾸며 전체 모델을 재로딩하지 않는다. 숨겨진 탭은 polling을 줄인다.
- native robot USD를 ASCII193MB에서 binary18.2MB로 변환했다.
- 실측 RSS: 장면 서버 약164MiB, MoveIt 연결기 약280MiB. Isaac GUI는 이 환경에서 약5.9GiB로 별도 비용이 있어 사용 후 종료한다. GPU/OS 전체 사용량이나 모든 자세에서의 최대치 보장은 아니다.
- 웹 정상 저장 revision19를 MoveIt과 Isaac 양쪽에서 확인했다. 카메라 갱신 UI 애니메이션 검사는 브라우저 내 모의 응답으로 검사했으며, 새 D555 캘리브레이션 성공으로 보고하지 않는다.
- 초기 카메라·배치·상태 검사19개에 그리퍼 검사2개를 추가해21개 통과. 받침대 설치 검사3개도 통과. 실 MoveIt collision readback과 native Isaac load/render40–60frames 확인. 양팔16가동 관절(12회전+4그리퍼 prismatic), 기존장비6개 확인.
- 실제 로봇의 이동/토크/리셋 요청은 보내지 않았다. 기존 모터 제어기와 MoveIt 본체도 재시작하지 않았다.

## 2026-11-29 그리퍼 / 받침대 보완

- RViz의 managed gripper는 손가락을 URDF 밖에서 붙인다. Virtual Lab도 같은 `config/gripper-assets.json`을 읽고 선택된 하드/소프트 손가락만 연결한다. 양팔은 같은 geometry를 공유하며 종류 전환 시 이전 인스턴스를 제거한다. 화면 조회는 설정을 변경하지 않는다.
- `/api/grippers`는 기존 선택값과 읽기 전용 카탈로그다. 관절 피드백을 적용하는 웹 코드의 변수 이름 중복 오류도 수정했다. 브라우저 모의 피드백 20mm를 정확히 반영하고 하드/소프트 반복 전환에 메시가 중복되지 않는 것을 확인했다.
- 단독 USD·URDF·Blender·Isaac 로봇 파일도 현재 선택된 손가락을 포함하도록 재생성했다. 웹은 이후 선택 변경도 따라가며, 내보낸 파일은 생성 시점의 스냅샷이다. 실 MoveIt은 기존 그리퍼 소유 노드를 계속 사용한다.
- 받침대 원본은 Google Drive의 `robot45_FINAL.stp`. 기존 4개 장착 홀 중심, 170×90mm 간격, 설치 변환은 동일하다. 기존 URDF의 `vendor/robot45/robot45.stl`은 최종 STL을 가리키는 상대 링크이며 런타임/배포 저장소 모두 동기화했다. 이미 메모리에 올라간 MoveIt 로봇 충돌 메시는 다음 플래닝 시작/재시작에 새 파일을 읽는다. 이 작업에서 로봇 제어기/MoveIt 본체는 재시작하지 않는다.

## 2026-12-02 Align with D555 복구

촬영 프로세스의 전체 카메라 검색이 이미 상시 연결된 USB D405를 열면서 `failed to set power state`로 실패했다. `capture_d555.py`의 context를 DDS 전용 D500 mask(`sw_only | D500`)로 제한했다. SDK의 DDS factory는 유지하고 USB backend는 만들지 않으므로 손목 카메라 연결을 해제할 필요가 없다. 검색 직후 serial 선택과 기존 촬영·정합·부분 적용 알고리즘은 유지했다.

손목 D405 양쪽과 D555 추적이 수신 중인 상태에서 직접 10프레임 촬영 성공, RViz 버튼과 동일한 AX4LAB API 작업 `138afaa7b7d746fe86af228b5d64334d`의 촬영·정합·저장까지 확인했다. 결과는 partial: 저울/왼쪽 프린터 위치, 책상 높이와 양쪽 베드 높이 갱신. 오른쪽 프린터 본체 코너는 관측 부족으로 기존 위치 유지. MoveIt 배치 revision44/bed revision115 반영을 확인했다. 실물 로봇 이동은 수행하지 않았다.
