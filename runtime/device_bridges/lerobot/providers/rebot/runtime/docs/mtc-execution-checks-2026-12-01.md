# MTC 실행 검사 목록 — 2026-12-01

범위: 현재 작업판의 네이티브 MTC, 기존 MoveTo/교시/그리퍼, 테이블→UTM 이송, 프린터 파지 및 이들이 호출하는 프로젝트 코드. 각 분기의 검사를 합친 목록이며 한 작업에 전부 실행되는 것은 아니다. ROS/MoveIt 라이브러리 내부와 모터 펌웨어까지 전부 열거한 목록은 아니다.

## 이번에 제거하고 실행기에 적용한 항목

- 비활성 팔·손가락까지 포함하던 별도 전체 관절 시작 범위 검사.
- 네이티브 MTC의 측정값↔유지 목표 이중 비교와 두 상태 사이 별도 충돌 샘플링.
- 네이티브 MTC의 계획 후 장면 재조회·모든 경로 재샘플링 검사·계획 중 값 변경 거절.
- FixedState에 덧붙인 별도 범위 검사. 표준 플래너의 시작/목표 한계 검사는 유지한다.
- 테이블 이송과 프린터 파지의 접촉 후 gripper raw 값 변화가 0.11 rad를 넘으면 중단하는 검사. 원시 모터 각도 기준이며 0.1 mm와는 다른 값이다.

후속 정리(22시대):

- 파지 직전 D405 재촬영, 열린 집게 외곽/손가락 사이 점군 재검사를 이송 실행에서 제거했다.
- 별도 TCP 8 mm/5°, 닫힌 폭 4 mm, 부착 오차 4 mm/0.05 rad, 프린터 홈 3° 중단 조건을 제거했다. 액션 종료/접촉/부착 상태는 기존 실행 응답을 따른다.
- 일반 이송의 lift/place 재촬영 검증도 제거했다. 실제 새 부착 형상을 사용하는 일반 경로의 충돌 계산은 남긴다.
- 이송 목적지가 같은 형상인데 리비전 숫자만 바뀐 경우에는 그 이유로 중단하지 않는다. 실제 목적지/여유 공간 변화는 계속 확인한다.
- 후보 응답을 내보낼 때 반복하던 MoveIt 장면 조회를 제거했다. 팔 선택 시 장면 조회는 명령 잠금 밖의 비전 워커로 옮겼다. 잠금을 기다리는 상태 콜백 때문에 ROS 응답 처리가 막히던 경로를 고쳤다.
- 공통 헤더의 재연결 버튼을 연결 여부와 무관하게 표시한다. 실행 중에는 비활성화하며, 연결된 상태에서는 상태를 갱신하고 끊겼을 때만 기존 재접속 API가 유휴 BT를 복구한다. 작업 재실행/모터 재시작 버튼이 아니다.

0.1 mm는 계획용 그리퍼 시작 상태의 한계 끝단 오차 처리이며, 새 중단 조건이 아니다. 원시 피드백과 명령 범위는 유지한다.

## 공통 실행·모터·입력

| 검사 | 조건·실패 결과 |
|---|---|
| 작업 중복/점유 | 실행 중 작업, 경로 예약, 모델 변경, 복구 작업이 있으면 새 요청 거절 |
| 미확정 실행 | 액션 수락·취소·종료 결과가 불명확하면 UNKNOWN으로 새 실행 차단 |
| 복구 상태 | 중단 뒤 시편/이동 상태 정리가 필요하면 RECOVERY_REQUIRED |
| 모터 상태 | enabled, gravity_ready, fault, hold_requested, released_sides, feedback_errors 확인 |
| 피드백 신선도 | 탐색 상태/네이티브 측정값 0.75초; 기존 직접 그리퍼 경로 0.5초; 유지 목표/owner 1초 |
| 좌우/관절 데이터 | 좌우 스키마, 관절명·중복·누락·유한 숫자·시간 형식 확인 |
| 반대팔 변화 | pick_check/MoveIt 래퍼에서 기준 대비 0.02 초과 시 중단. 팔은 rad, 가상 손가락은 m |
| 서비스 준비 | MoveIt 장면, 실행 액션, 설정 서비스, 탐색/취소 서비스, 지정 플래너 확인 |
| API/그래프 형식 | 작업 ID·리비전·타입, plan/run, 팔·구역·backend, 노드·연결·중복·허용 속성 확인 |
| 경로 구성 | 시작 CurrentState/FixedState(current), 존재하는 group/link/pose/monitor, 컨테이너 연결 의미 확인 |
| 저장 목표 | 존재·관절 완전성·유한 값·관절 범위; 저장/교시 그리퍼 연동값·단위 확인 |
| 속도/교시 | 스케일 범위, 교시 시간 순서·기간·보간 한계·충돌 검사 |
| 실행 액션 | 수락/성공 코드, 취소 응답, timeout, 실행 후 모터 idle 확인 |
| 빈/불완전 결과 | 해 없음, 궤적 수·단계 순서 불일치, 잘못된 같은 시각의 서로 다른 위치 거절 |
| 기본 계획 검사 | MoveIt/MTC의 IK·관절 한계·장애물/자기 충돌 검사 |
| 명시한 keepout | 작업에 직접 설정한 금지 구역과 로봇/부착물 겹침 검사 |

## 현재 테이블→UTM 시편 이송에 남은 검사

| 검사 | 조건·실패 결과 |
|---|---|
| 구역/리비전 | 출발/도착 표면 존재 및 허용 조합 확인 |
| 표면 변경 | 약 0.2초마다 목적지/여유 공간 비교, 수치 1 mm를 넘는 형상 차이 시 중단 |
| UTM 끊김 처리 | 현재 specimen_faces 경로에서는 시리얼이 끊겨도 보존된 모델 사용; 경계 시점 장면 확인 |
| 표면 모델 일치 | UTM 상·하 플래튼, 저울 짐판, 프린터 베드 중심·높이·크기와 MoveIt 장면 비교: 주로 2 mm |
| 기존 시편 부착 | 이미 부착된 payload가 있으면 새 파지 차단 |
| D555 | 신선한 노출/활성 상태, 테이블 안 시편 1개, 표면 내부 위치 확인 |
| D405 | 선택 팔의 등록 optical frame, 현재 표면·관측 데이터 확인 |
| 촬영 후 경과 | 캡처 120초 이내, 촬영 후 팔 관절 변화 0.02 rad 이내 확인 |
| 검출/형상 | 후보 존재, 충돌 모델 생성용 점 최소 수, 목적지와 집게에 들어가는 시편 확인 |
| 50 mm 시편 프로필 | 관측 형상이 기록된 시편 크기 범위에 맞는지 확인 |
| 환경 변경 | 계획 중 장애물 환경 변경 시 다시 계획; 재계획 뒤 또 변경되면 거절 |
| 그리퍼 열림 | 최대 개방 모터값 대비 5° 이내 도달, 10초 timeout |
| 그리퍼 접촉 | 닫을 때 raw <0.10이면 빈 닫힘; 새 접촉 신호 또는 raw >0.15에서 0.03 이내 안정 상태 0.5초; 10초 timeout |
| 부착/해제 | MoveIt의 시편 attach/detach 적용 성공 여부, 해제 중 pending 상태 추적 |
| 동작 종료 | 각 액션 결과와 모터 idle, 반대팔 유지 확인. 현재 경로의 settle 시점은 유지 |

## 일반 이송·기존 파지 경로에만 추가로 있는 검사

- 파지 뒤 lift/carry/place 구간 재검사 (`validate_transfer`). 현재 specimen_faces 경로는 이 분기를 타지 않는다.
- 놓기 직전 기하학 검사: 지지면 footprint·기울기·접촉 높이·UTM 상판 여유.
- 놓기 위치에서 손가락을 11단계로 열며 충돌 검사.
- 해제 후 후퇴 경로 재검사 및 완전 열림 확인. 현재 specimen_faces 경로는 미리 계산한 release scene/후퇴 경로를 사용한다.
- 별도 GraspCandidate 노드는 계획 뒤 검출 후보가 같은지 재확인한다.
- 별도 재개 lift는 그리퍼가 빈 닫힘이 아닌지, 해당 TCP에 시편 한 개가 부착됐는지, 관측 중 부착물이 바뀌지 않았는지 확인한다.

## 프린터 파지 경로의 추가 검사

- 선택 프린터, 외부 관측 위치, 열려 있는 문, D555 배치, D405 관측/베드 리비전·동일 관측 세션 확인.
- 관측 좌표계와 프린터 본체/베드 변환 일치, 베드 높이 일치(2 mm).
- 베드 위 탐색 마스크·높이 범위·시편 하나, GraspNet 후보 존재.
- YOLO/FoundationPose 선택 시 backend·분할·등록 STL/포즈·변환·관측 데이터 일치.
- 완전한 pregrasp→grasp→lift→exit→home 경로와 환경 변경 확인.
- 파지 뒤 남은 이송 경로 재검사.
- 실행 중 베드/표면 변경 확인(약 0.2초).
- 홈 액션 종료와 해당 TCP에 동일 시편 부착 상태 확인.

## 적용과 검증

후속 수정: Python 이송/프린터/비전 68개, GUI 관련 31개 테스트 통과. 프로덕션 빌드 성공(기존 번들 크기 경고 유지). 실제 8787 화면에서 재연결 버튼 클릭→성공 이벤트 확인, 브라우저 오류 없음. 기존 저장 작업 5개의 내용/리비전은 보존한다. 정적 화면과 유휴 비전 워커에 적용했고 다음 시작용 `rebot-tasks:jazzy` 이미지에도 화면을 반영했다. 모터 제어기·토크·기존 경로/속도·보정값은 변경하지 않는다.

실제 후속 관측: 오른쪽 프린터 표면을 선택한 뒤 `/grasp_search/right/mtc_detect/graspnet` 호출이 성공했다. 실행 ID `20261201-221659-c29a3c`, GraspNet 후보 7개 검출·기존 API 상한에 따라 상위 5개 반환, 비전 상태 FOUND/유휴, 복구 요구 없음. 기존 팔 선택 경로의 ROS 시간 초과는 수정 전 재현하고 수정 후 같은 오른팔 검출 요청 성공으로 확인했다. 로봇 이동·그리퍼 명령은 보내지 않았다. 다음 동작은 이 D405 관측을 입력으로 파지→프린터 밖 후퇴→쥔 채 홈 전체 경로를 기존 MTC 구성으로 연결하는 단계다.

이전 적용 기록:

네이티브 C++ 세 테스트 묶음 통과. Python 이송/프린터 관련 40개 테스트 통과.
그리퍼 raw 값이 +0.2/-0.2 rad 변해도 원래 순서·settle 설정으로 해제/후퇴/홈까지 이어지는 회귀 사례를 확인했다.
실제 bt_console과 GraspNet 플래너 바이너리를 교체하고 유휴 탐색 워커를 다시 시작했다.
모터 제어기와 토크는 변경하지 않았으며 이 검증에서 실제 로봇 동작을 실행하지 않았다.

## 코드의 거절문 전체 색인

아래는 명시된 파일들의 raise/assert/require/throw 및 예외를 반환하는 조건문을 줄 번호와 함께 추출한 목록이다. 데이터 형식 검사와 선택적·구형 경로도 포함하며, 동작 중 전부 호출되는 목록은 아니다. 위 표는 실행 의미를 묶은 설명이다.

### tools/mtc_transfer.py

- [L51](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:51): `raise ValueError('The specimen-face workflow transfers from table to UTM')`
- [L65](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:65): `raise ValueError('Expected project_id, revision, side, source, destination and operation')`
- [L69](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:69): `raise ValueError(f'Invalid {p.name} type')`
- [L72](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:72): `raise ValueError('Invalid project ID or revision')`
- [L81](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:81): `raise ValueError('Expected a supported MtcPrinterPick request')`
- [L85](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:85): `raise ValueError('run_id and vision_backend are reserved for MtcPrinterPick')`
- [L87](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:87): `raise ValueError('Choose two different registered supports')`
- [L90](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:90): `raise ValueError('Automatic arm assignment requires a tabletop endpoint')`
- [L92](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:92): `raise ValueError('Operation must be plan or run')`
- [L95](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:95): `raise ValueError('Invalid MTC transfer node ID')`
- [L107](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:107): `raise RuntimeError('Search is busy or the held specimen requires reconciliation')`
- [L119](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:119): `raise RuntimeError('Workcell support unavailable: ' + ', '.join(missing))`
- [L122](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:122): `raise RuntimeError('Workcell changed while resolving the transfer supports')`
- [L135](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:135): `raise`
- [L138](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:138): `raise RuntimeError(detail)`
- [L232](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:232): `raise RuntimeError('No grasp candidate approach inside source support')`
- [L289](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:289): `raise RuntimeError('Specimen does not fit the destination or the selected gripper')`
- [L297](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:297): `raise RuntimeError('Transfer canceled')`
- [L300](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:300): `raise RuntimeError('Specimen capture expired; acquire a fresh view')`
- [L303](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:303): `raise RuntimeError('An arm moved after the planned capture')`
- [L312](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:312): `raise RuntimeError('Invalid arm trajectory order returned by MTC')`
- [L320](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:320): `raise RuntimeError('The native plan did not resolve a saved MTC candidate branch')`
- [L324](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:324): `raise RuntimeError('The native plan does not match the saved MTC stage order')`
- [L326](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:326): `raise RuntimeError('Physical transfer requires the monitored pick and placement sequence')`
- [L345](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:345): `raise ValueError('Overhead specimen lies outside the registered table')`
- [L357](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:357): `raise RuntimeError(f'Transfer requires the registered {node.side} D405 frame')`
- [L416](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:416): `raise`
- [L424](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:424): `raise RuntimeError('Transfer destination or clearance changed; plan again')`
- [L440](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:440): `raise`
- [L447](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:447): `raise RuntimeError('Transfer canceled')`
- [L467](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:467): `raise RuntimeError('No grasp candidates in stationary RGB-D view')`
- [L497](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:497): `raise RuntimeError('Collision environment changed again after replanning')`
- [L522](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:522): `raise`
- [L531](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:531): `raise`
- [L538](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:538): `raise RuntimeError('No arm has a complete transfer route: ' + '; '.join(errors))`
- [L566](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:566): `raise`
- [L573](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:573): `raise RuntimeError(f'{node.side} torque is released')`
- [L603](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:603): `raise RuntimeError('Grasp contact was not detected')`
- [L611](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_transfer.py:611): `raise`

### tools/mtc_printer_pick.py

- [L35](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:35): `raise RuntimeError(f'{printer}: apply its D555 registration before planning an exterior view')`
- [L64](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:64): `raise RuntimeError('GraspNet found no candidate above the selected printer bed')`
- [L85](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:85): `raise ValueError('D405 capture and measured bed must match the applied printer region')`
- [L101](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:101): `raise ValueError('YOLO mask must locate one depth-supported specimen in this D405 bed capture')`
- [L115](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:115): `raise ValueError('FoundationPose result must match the registered STL, D405 frame and printer bed')`
- [L119](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:119): `raise ValueError('Incomplete FoundationPose grasp candidates')`
- [L124](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:124): `raise ValueError('FoundationPose CAD box lies outside the selected printer bed')`
- [L142](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:142): `raise ValueError('FoundationPose grasp does not match its CAD box, approach or D405 capture')`
- [L150](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:150): `raise ValueError('No CAD grasp fits the observed specimen on the selected printer bed')`
- [L170](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:170): `raise ValueError(f'Unsupported printer vision backend: {vision_backend}')`
- [L186](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:186): `raise RuntimeError('No measured specimen grasp fits the gripper opening')`
- [L207](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:207): `raise RuntimeError('MTC returned an incomplete printer pickup')`
- [L210](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:210): `raise RuntimeError('Workcell collision geometry changed while solving printer pickup')`
- [L226](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:226): `raise RuntimeError(f'{node.side} torque is released')`
- [L238](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:238): `raise RuntimeError('MoveIt rejected the observed specimen')`
- [L244](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:244): `raise RuntimeError('Gripper did not confirm specimen contact')`
- [L296](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:296): `raise RuntimeError(f'{side} torque is released')`
- [L338](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:338): `raise RuntimeError('D405 bed differs from the applied scene; refresh it before planning the pickup')`
- [L356](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:356): `raise`
- [L358](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:358): `raise`
- [L369](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:369): `raise RuntimeError('Exterior return did not reach home')`
- [L372](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:372): `raise RuntimeError(f'{exc}; empty home return failed: {home_error}') from home_error`
- [L374](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/mtc_printer_pick.py:374): `raise RuntimeError('Printer pickup unavailable: ' + '; '.join(errors))`

### tools/grasp_pick.py

- [L62](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:62): `if not client.wait_for_service(timeout_sec=2.):raise RuntimeError('Pick service unavailable: '+client.srv_name)`
- [L65](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:65): `if self.stop_event.is_set():raise RuntimeError('Canceled')`
- [L67](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:67): `if s.get('fault') or s.get('hold_requested') or not s.get('enabled') or not s.get('gravity_ready'):raise RuntimeError('Pick motor owner not ready')`
- [L68](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:68): `if any(abs(q[k]-v)>.02 for k,v in self.pick_right.items()):raise RuntimeError('Other arm moved during pick')`
- [L72](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:72): `if getattr(self,'specimen_model',None) is None:raise RuntimeError('Fresh accepted FoundationPose geometry required')`
- [L81](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:81): `if payload_attachments(old.robot_state):raise RuntimeError('An object is already attached; resolve it before another pick')`
- [L84](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:84): `if cad_geometry is None:raise RuntimeError('Fresh accepted FoundationPose geometry required')`
- [L93](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:93): `if len(points)<45:raise RuntimeError('Not enough target points for collision object')`
- [L125](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:125): `if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=scene)).success:raise RuntimeError('Cannot apply specimen collision object')`
- [L152](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:152): `if r.error_code.val!=1 or r.fraction<.999 or len(r.solution.joint_trajectory.points)<2:raise RuntimeError('Cartesian approach/lift incomplete or colliding')`
- [L155](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:155): `if times[-1]<=0 or any(b<=a for a,b in zip(times,times[1:])):raise RuntimeError('Cartesian trajectory has no valid timing')`
- [L176](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:176): `if not self.pick_gripper_model.wait_for_server(timeout_sec=2.):raise RuntimeError('Gripper collision model controller unavailable')`
- [L183](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:183): `if not handle.accepted:raise RuntimeError('Gripper collision geometry sync rejected')`
- [L185](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:185): `if result.status!=4 or result.result.error_code!=0:raise RuntimeError('Gripper collision geometry sync failed')`
- [L188](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:188): `if self.pick_held is None or not 0<=time.monotonic()-self.pick_held[0]<=.25:raise RuntimeError('No fresh retained motor target for Cartesian start')`
- [L198](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:198): `if not result.success:raise RuntimeError(result.message)`
- [L214](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:214): `if opening:raise RuntimeError('Gripper did not reach open position')`
- [L221](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:221): `raise VerificationStopped(reason+'; lift not executed')`
- [L227](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:227): `if s['raw'][arm(self)][6]<=.15:raise RuntimeError('Gripper is closed/empty; no lift')`
- [L232](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:232): `raise RuntimeError('Expected one specimen attached to selected TCP; no lift')`
- [L242](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:242): `raise VerificationStopped('Specimen attachment changed during pre-lift observation')`
- [L269](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:269): `raise RuntimeError('Could not attach held object')`
- [L303](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:303): `raise RuntimeError('A specimen is already attached; complete Place before another scan/pick')`
- [L311](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:311): `raise  # Keep the current settled pose until the specimen is reconciled.`
- [L314](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:314): `raise`
- [L322](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:322): `raise RuntimeError(f'{exc}; home return failed/skipped: {home_error}') from exc`
- [L324](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:324): `raise`
- [L345](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:345): `raise RuntimeError('No feasible observation pose for current region')`
- [L351](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:351): `if not self.candidates:raise RuntimeError('No grasp candidates from one scan; inspect detection result')`
- [L380](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_pick.py:380): `raise RuntimeError('No candidate has a complete collision-checked approach and lift')`

### tools/graspnet_mtc_pick.py

- [L101](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:101): `raise RuntimeError("Invalid MTC transfer trajectory count")`
- [L109](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:109): `raise RuntimeError("Incomplete MTC pick trajectory")`
- [L123](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:123): `raise RuntimeError("Wrist capture expired; capture the specimen again")`
- [L126](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:126): `raise RuntimeError("An arm moved after the wrist capture; capture again")`
- [L155](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:155): `raise RuntimeError("Unexpected MTC viewpoint")`
- [L209](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:209): `raise RuntimeError("MTC approach/lift leaves the 45-degree parallel-grasp orientation limits")`
- [L219](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:219): `raise RuntimeError("MTC approach deviates from the gripper insertion axis")`
- [L222](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:222): `raise RuntimeError("MTC approach has no forward movement along the gripper insertion axis")`
- [L288](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:288): `raise RuntimeError("Gripper did not reach the full-open motor preset")`
- [L318](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:318): `raise RuntimeError("Select and load GraspNet before starting this pick")`
- [L335](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:335): `raise RuntimeError("Scan return did not reach measured home")`
- [L350](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:350): `raise RuntimeError("No unique specimen in the wrist camera ROI")`
- [L358](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:358): `raise RuntimeError("GraspNet found no 45-degree tabletop grasp with parallel jaws")`
- [L359](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:359): `raise RuntimeError("GraspNet found no valid specimen grasp in the selected region")`
- [L365](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:365): `raise RuntimeError("MTC returned an unknown candidate")`
- [L383](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:383): `raise RuntimeError("Approach and payload lift must be planned before motion")`
- [L399](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:399): `raise RuntimeError(f"Pregrasp wrist check failed; returned home: {error}") from error`
- [L407](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:407): `raise RuntimeError("Measured TCP missed the grasp; returned home before closing")`
- [L414](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:414): `raise RuntimeError(f"Before-close check failed; returned home: {error}") from error`
- [L421](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:421): `raise`
- [L424](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/graspnet_mtc_pick.py:424): `raise RuntimeError("No gripper contact; returned home without a lift")`

### tools/grasp_overhead.py

- [L65](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:65): `raise RuntimeError("Missing fixed-camera specimen position")`
- [L68](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:68): `raise RuntimeError("Specimen moved since the wrist scan; capture again")`
- [L88](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:88): `raise RuntimeError("Capture canceled")`
- [L90](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:90): `raise D555ExposureUnavailable("No fresh D555 exposure from the table tracker")`
- [L94](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:94): `raise RuntimeError("Unexpected D555 exposure")`
- [L109](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:109): `raise RuntimeError('D555 is disabled')`
- [L115](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:115): `raise`
- [L126](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:126): `raise RuntimeError(f"Expected one tabletop specimen, detected {len(ids)}")`
- [L180](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:180): `raise RuntimeError("No unique specimen at pregrasp")`
- [L186](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:186): `raise RuntimeError("Wrist point cloud no longer centers on the planned specimen")`
- [L189](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:189): `raise RuntimeError("Wrist point cloud extends outside the planned specimen bounds")`
- [L206](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:206): `raise RuntimeError("Open finger tip not visible in wrist depth")`
- [L211](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:211): `raise RuntimeError("Too few wrist depth points on the open finger")`
- [L216](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:216): `raise RuntimeError("Open finger tips cannot be resolved in wrist depth")`
- [L252](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:252): `raise RuntimeError("No specimen-sized depth patch at the fingers")`
- [L258](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:258): `raise RuntimeError("Specimen has not entered the open fingers")`
- [L263](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_overhead.py:263): `raise RuntimeError("Specimen is outside the measured open finger gap")`

### tools/grasp_support_scene.py

- [L20](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_support_scene.py:20): `raise RuntimeError(f'{region.surface}: {reason}; synchronize the MoveIt workcell scene and replan')`
- [L75](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_support_scene.py:75): `raise ValueError(f'Unknown support surface {region.surface}')`

### tools/grasp_mtc_bridge.py

- [L26](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:26): `raise ValueError("Invalid grasp pose transform")`
- [L34](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:34): `raise RuntimeError("Stationary feedback required; finish motion or recovery before detecting")`
- [L40](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:40): `raise ValueError(f"No fresh completed detection for {side}; run GraspDetect")`
- [L43](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:43): `raise ValueError("Completed detection backend differs from the requested source")`
- [L48](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:48): `raise ValueError("Missing wrist capture")`
- [L51](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:51): `raise ValueError("Wrist capture differs from selected arm")`
- [L55](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:55): `raise ValueError("Wrist capture expired; run GraspDetect again")`
- [L66](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:66): `raise ValueError("Robot moved since detection; run GraspDetect again")`
- [L109](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:109): `raise RuntimeError("Search or model operation in progress")`
- [L151](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:151): `raise ValueError(f"Unknown model operation: {op}")`
- [L157](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:157): `raise`
- [L166](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:166): `raise ValueError("Latest detection belongs to the standalone MTC plan; run GraspDetect again")`
- [L175](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:175): `raise RuntimeError(reason)`
- [L180](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:180): `raise TimeoutError("Capture/inference still running; inspect grasp search status")`
- [L182](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:182): `raise RuntimeError("Capture was superseded")`
- [L184](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_mtc_bridge.py:184): `raise RuntimeError(self.detail)`

### tools/moveit_motion.py

- [L23](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:23): `raise ValueError('Velocity and acceleration scaling must be in (0, 1]')`
- [L39](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:39): `raise RuntimeError(f'Cannot read the RViz MotionPlanning scaling from {config}: {exc}') from exc`
- [L56](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:56): `if side not in ("left","right"):raise ValueError("Unknown arm")`
- [L94](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:94): `if node.stop_event.is_set():raise RuntimeError('Canceled')`
- [L95](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:95): `if not client.wait_for_server(timeout_sec=server_timeout):raise RuntimeError(description+' action unavailable')`
- [L96](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:96): `if node.stop_event.is_set():raise RuntimeError('Canceled')`
- [L102](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:102): `raise`
- [L105](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:105): `raise RuntimeError(description+' rejected')`
- [L110](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:110): `if node.stop_event.is_set():raise RuntimeError('Canceled')`
- [L119](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:119): `raise RuntimeError('Fault or other-arm movement during '+description)`
- [L120](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:120): `if time.monotonic()>deadline:raise RuntimeError(description+' execution timeout')`
- [L128](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:128): `raise RuntimeError('Physical '+description+' failed; code '+str(result.result.error_code.val)+'; retained target')`
- [L135](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:135): `raise`
- [L146](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:146): `if not goal.planning_options.plan_only:raise ValueError('Plan-only request required')`
- [L147](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:147): `if node.stop_event.is_set():raise RuntimeError('Canceled')`
- [L148](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:148): `if not node.move.wait_for_server(timeout_sec=2.):raise RuntimeError('MoveGroup unavailable')`
- [L153](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:153): `raise`
- [L154](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:154): `if not handle.accepted:raise RuntimeError('Place planning rejected')`
- [L156](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:156): `except BaseException:handle.cancel_goal_async();raise`
- [L157](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:157): `if result.status==5 or result.result.error_code.val==-7:raise RuntimeError('Planning canceled or preempted')`
- [L158](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:158): `if result.result.error_code.val==-2:raise InvalidMotionPlan('Computed path failed collision/response validation')`
- [L159](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:159): `if result.status!=4 or result.result.error_code.val!=1:raise PlanningFailure('No collision-checked carry path; MoveIt code '+str(result.result.error_code.val))`
- [L167](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:167): `if self.stop_event.is_set():raise RuntimeError('Explicit Stop requested')`
- [L170](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:170): `raise RuntimeError('Owner not healthy after action result')`
- [L171](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:171): `if any(abs(q[k]-v)>.02 for k,v in right.items()):raise RuntimeError('Other arm changed')`
- [L175](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/moveit_motion.py:175): `raise RuntimeError('Controller idle state unconfirmed')`

### tools/grasp_search.py

- [L115](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:115): `raise ValueError('Expected a saved capture directory')`
- [L119](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:119): `if not trajectory.trajectory:raise ValueError('Saved plan has no trajectories')`
- [L121](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:121): `if self.busy or self.recovery_required:raise RuntimeError('Search is busy')`
- [L123](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:123): `raise RuntimeError('Scene attachment state is unknown or a payload is attached')`
- [L151](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:151): `if side not in ('left','right'):raise ValueError('Unknown scan arm')`
- [L163](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:163): `if not 0<=time.time()-s['timestamp']<.75 or s.get('feedback_errors'):raise RuntimeError('Measured feedback unavailable/stale')`
- [L164](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:164): `if s.get('side_schema')!='operator_left_right_v2' or set(s.get('raw',{}))!={'left','right'}:raise RuntimeError('Invalid side mapping')`
- [L168](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:168): `if ready and recovery.get('busy') and (not getattr(self,'recovery_attempt_id',None) or self.recovery_attempt_id!=recovery.get('attempt_id') or not recovery.get('homing_allowed')):raise RuntimeError('Motor recovery owns planning; normal motion is blocked')`
- [L169](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:169): `if ready and (not s.get('enabled') or s.get('fault') or s.get('hold_requested') or not s.get('gravity_ready') or any(s.get('tracking',{}).values())):raise RuntimeError('Owner not ready/idle; finish manual motion or restore planning first')`
- [L179](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:179): `if getattr(self,'model_change',None):return False,'A model change is in progress'`
- [L180](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:180): `if self.busy or getattr(self,'recovery_attempt_id',None):return False,'Search worker busy; Stop first'`
- [L181](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:181): `if getattr(self,'route_cleanup_token',None):return False,'Previous route reservation is being released; retry after cleanup'`
- [L204](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:204): `raise RuntimeError('Finish the pending motion or specimen release before returning home')`
- [L211](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:211): `raise RuntimeError('Select and load GraspNet before this MTC pick')`
- [L213](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:213): `raise RuntimeError('Three-view menu requires --grasp-backend yolo_foundationpose; no one-view fallback')`
- [L222](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:222): `raise RuntimeError(f"Grasp models required for {required}: {', '.join(missing)}")`
- [L224](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:224): `raise RuntimeError('Grasp models are not ready; check rebot-grasp model-status or run rebot-grasp load')`
- [L231](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:231): `if op=='start' and not self.gate.valid(self.region,q,time.monotonic()):raise RuntimeError('Preview missing, older than 5min, or robot/region changed; Preview again')`
- [L279](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:279): `if self.stop_event.is_set() and not ignore_stop:raise RuntimeError('Canceled')`
- [L280](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:280): `if time.monotonic()>end:raise RuntimeError('ROS request timed out')`
- [L282](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:282): `if not f.done():raise RuntimeError('ROS stopped')`
- [L285](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:285): `if not self.plan.wait_for_service(timeout_sec=1.):raise RuntimeError('MoveIt plan service unavailable')`
- [L397](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:397): `if self.stop_event.is_set():raise RuntimeError('Canceled')`
- [L409](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:409): `if any(abs(after[k]-q[k])>.02 for k in q):raise RuntimeError('Robot changed during preview')`
- [L411](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:411): `if not good:raise RuntimeError('All observation plans failed; inspect MoveIt start-state/goal errors (not proof that targets are unreachable)')`
- [L426](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:426): `if self.stop_event.is_set():raise RuntimeError('Canceled')`
- [L428](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:428): `if any(abs(current[k]-v)>.02 for k,v in right.items()):raise RuntimeError('Other arm moved; stop search')`
- [L494](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:494): `raise RuntimeError('Camera/inference canceled or timed out')`
- [L498](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:498): `raise RuntimeError(f'{stage} failed; see {self.run_dir / "worker.log"}')`
- [L530](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:530): `if op not in sides:raise ValueError('Unknown home selection')`
- [L536](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:536): `raise RuntimeError(f'{side} home feedback is invalid')`
- [L543](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:543): `raise RuntimeError(f'{side} home not reached within 3 degrees ({math.degrees(error):.2f} deg)')`
- [L551](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:551): `if self.stop_event.is_set():raise RuntimeError('Canceled; home return not started')`
- [L552](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:552): `if self.moving:raise RuntimeError('Motion not confirmed stopped; home return not started')`
- [L554](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:554): `if side not in ('left','right'):raise ValueError('Unknown home arm')`
- [L571](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:571): `raise`
- [L626](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:626): `if mask.dtype!=np.bool_ or mask.shape!=data['mask'].shape:raise ValueError('Invalid detector mask')`
- [L643](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:643): `if not self.capture_frames:raise RuntimeError('No captured views')`
- [L709](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:709): `if any(abs(now[k]-v)>.02 for k,v in q.items()):raise RuntimeError('Robot moved since capture; recapture')`
- [L718](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:718): `if self.stop_event.is_set():raise RuntimeError('Canceled')`
- [L828](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/grasp_search.py:828): `if os.environ.get('ROS_DOMAIN_ID')!='73':raise RuntimeError('Search uses physical planning domain 73; no other graph allowed')`

### tools/scan_motion.py

- [L20](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/scan_motion.py:20): `if cancelled():raise RuntimeError('Canceled')`
- [L23](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/scan_motion.py:23): `raise RuntimeError('Owner not ready during settling')`
- [L24](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/scan_motion.py:24): `if any(abs(q[k]-v)>.02 for k,v in unchanged.items()):raise RuntimeError('Other arm moved during settling')`
- [L32](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/scan_motion.py:32): `raise RuntimeError('Arm did not settle for capture')`
- [L36](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/scan_motion.py:36): `if side not in ('left','right'):raise ValueError('Unknown arm')`

### tools/printer_graspnet.py

- [L27](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:27): `raise ValueError('Expected a rigid transform')`
- [L35](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:35): `raise ValueError('Expected organised D405 XYZ, a bool depth mask and a valid height envelope')`
- [L71](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:71): `raise ValueError('Seed XY must be within the printable bed in millimeters')`
- [L74](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:74): `raise ValueError(f'Expected one isolated specimen above the bed; found {len(components)}')`
- [L85](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:85): `raise ValueError('Use a capture from the selected D405 optical frame')`
- [L91](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:91): `raise ValueError('D405 bed measurement and layout revision must match the selected printer')`
- [L97](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:97): `raise ValueError('Use a capture made after bed measurement within the same observation session')`
- [L101](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_graspnet.py:101): `raise ValueError('The measured printer body transform differs from the layout')`

### tools/printer_wrist_bed.py

- [L41](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:41): `raise ValueError('Invalid rigid world transform')`
- [L47](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:47): `raise ValueError('A registered printer and workcell layout revision are required')`
- [L50](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:50): `raise ValueError(f'{name} is missing from the registered workcell')`
- [L55](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:55): `raise ValueError(f'{name} is tilted in the registered workcell')`
- [L57](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:57): `raise ValueError(f'{name} has an invalid saved bed height')`
- [L93](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:93): `raise ValueError('The mounted camera cannot see the bed from an exterior wrist target')`
- [L103](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:103): `raise ValueError('D405 does not have an exterior printer view')`
- [L106](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:106): `raise ValueError('D405 exterior printer view misses the bed')`
- [L111](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:111): `raise ValueError('Measured D405 pose differs from the planned exterior printer view')`
- [L119](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:119): `raise ValueError('D405 capture has incomplete joint feedback') from exc`
- [L121](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:121): `raise ValueError('D405 capture has invalid joint feedback')`
- [L128](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:128): `raise RuntimeError(f'AX4LAB height measurement code is missing from {path}')`
- [L146](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:146): `raise ValueError('Invalid aligned D405 RGB-D frame or intrinsics')`
- [L150](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:150): `raise ValueError('Invalid D405 optical intrinsics')`
- [L166](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:166): `raise ValueError('D405 bed plane residual exceeds 1.5 mm')`
- [L178](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:178): `raise ValueError('Unknown D405 side')`
- [L181](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:181): `raise ValueError('At least three distinct D405 captures are required')`
- [L188](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:188): `raise ValueError('Missing D405 frame or joint feedback time') from exc`
- [L190](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:190): `raise ValueError('Distinct D405 frame arrival times are required')`
- [L193](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:193): `raise ValueError('A fresh D405 frame burst is required')`
- [L195](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:195): `raise ValueError('Distinct D405 joint feedback samples are required')`
- [L199](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:199): `raise ValueError('Capture lacks synchronized D405 optical and joint feedback')`
- [L206](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:206): `raise ValueError('Capture lacks synchronized D405 optical and joint feedback')`
- [L219](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:219): `raise ValueError('Arms moved between D405 bed captures')`
- [L224](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:224): `raise ValueError('D405 view moved between bed captures')`
- [L227](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:227): `raise ValueError('Too few reliable depth planes in D405 printer bed captures')`
- [L230](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:230): `raise ValueError('Repeated D405 printer bed planes disagree')`
- [L232](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:232): `raise ValueError('; '.join(result['issues']))`
- [L254](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:254): `raise RuntimeError('Printer workcell changed; plan the wrist view again')`
- [L327](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:327): `raise RuntimeError('Unexpected MTC printer viewpoint')`
- [L330](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:330): `raise RuntimeError('Robot moved during printer view planning')`
- [L344](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:344): `raise RuntimeError('Selected camera changed after printer view planning')`
- [L356](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:356): `raise RuntimeError('Arms moved while measuring printer bed')`
- [L414](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/printer_wrist_bed.py:414): `raise SystemExit(main())`

### tools/held_place.py

- [L46](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:46): `raise RuntimeError('One specimen attached to selected arm TCP required')`
- [L48](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:48): `if obj.header.frame_id not in ('',a.link_name):raise RuntimeError('Unexpected specimen attachment frame')`
- [L50](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:50): `raise RuntimeError('Expected one attached specimen box')`
- [L67](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:67): `raise RuntimeError('Numbered CAD face requires a freshly attached FoundationPose specimen')`
- [L70](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:70): `if s['raw'][arm(self)][6]<=.15:raise RuntimeError('Gripper appears closed/empty; held placement rejected')`
- [L72](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:72): `if self.specimen_world is None:raise RuntimeError('Captured specimen reference pose unavailable')`
- [L80](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:80): `raise RuntimeError('Attached specimen no longer matches the FoundationPose CAD reference')`
- [L104](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:104): `raise RuntimeError('UTM support or clearance changed during placement')`
- [L118](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:118): `if not result.valid:raise RuntimeError('Gripper opening would collide at placement')`
- [L136](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:136): `raise ValueError('UTM opening is too small for the carry pose')`
- [L152](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:152): `raise RuntimeError('No complete collision-checked level placement/open/retreat route')`
- [L172](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:172): `raise RuntimeError('Released, but scene detach failed')`
- [L176](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:176): `raise RuntimeError('Released, but placed scene update failed')`
- [L182](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:182): `raise RuntimeError('Released specimen scene update not confirmed')`
- [L233](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:233): `raise`
- [L247](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:247): `if self.point_release_pending:raise RuntimeError('Previous release needs scene reconciliation before placement')`
- [L249](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:249): `if getattr(self,'place_face',None) is None:raise RuntimeError('Choose an UP face number before numbered placement')`
- [L263](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:263): `raise`
- [L267](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:267): `raise RuntimeError(f'{exc}; release state needs scene reconciliation; no automatic home') from exc`
- [L271](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:271): `raise RuntimeError(f'{exc}; home return failed/skipped: {home_error}') from exc`
- [L272](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/held_place.py:272): `self.log('POINT_PLACE_FAILED_HOME_RETURNED',error=str(exc));raise`

### src/rebot_vr_mock/rebot_vr_mock/point_place.py

- [L12](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:12): `if p.shape!=(3,) or not np.isfinite(p).all():raise ValueError('Placement XYZ must be finite metres')`
- [L14](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:14): `raise ValueError('Invalid placement support radius')`
- [L17](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:17): `raise ValueError('Placement point is outside the registered support plane')`
- [L19](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:19): `raise ValueError('Placement point must be over the table, Z >= 0')`
- [L33](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:33): `if dims.shape!=(3,):raise ValueError('Expected three box dimensions')`
- [L37](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:37): `if not np.isfinite(yaw):raise ValueError('Invalid placement yaw')`
- [L58](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:58): `raise ValueError('Specimen footprint extends beyond the placement support')`
- [L61](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:61): `raise ValueError('Specimen footprint extends beyond the placement support')`
- [L64](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:64): `raise ValueError('Specimen footprint extends beyond table')`
- [L76](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:76): `raise ValueError('Invalid held-face geometry')`
- [L82](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:82): `if tilt>(.025 if contact else .08):raise ValueError('Specimen face is not level at release')`
- [L87](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:87): `if gaps.min()<low or gaps.max()>high:raise ValueError('Measured specimen bottom is outside release clearance')`
- [L89](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:89): `raise ValueError('Measured specimen footprint extends beyond the placement support')`
- [L91](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:91): `raise ValueError('Measured specimen footprint extends beyond the placement support')`
- [L93](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/point_place.py:93): `if xy_error>.008:raise ValueError('Measured specimen missed placement XY')`

### src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py

- [L24](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:24): `raise ValueError('No accepted free-space RGB-D fit')`
- [L29](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:29): `raise ValueError('Invalid observed mesh bounds')`
- [L68](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:68): `raise ValueError('Insufficient segmented specimen depth')`
- [L73](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:73): `raise ValueError('Segment does not match specimen size')`
- [L86](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:86): `raise ValueError('Invalid measured centre or depth uncertainty')`
- [L88](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:88): `raise ValueError('A measured pre-lift reference is required')`
- [L90](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:90): `raise ValueError('A finite placement surface is required')`
- [L134](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/specimen_verification.py:134): `raise ValueError('Unknown specimen verification stage')`

### src/rebot_vr_mock/rebot_vr_mock/single_pick.py

- [L9](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock/rebot_vr_mock/single_pick.py:9): `if not ops.close():raise RuntimeError('No fresh gripper contact estimate; lift not executed')`

### console/rebot_tasks/mtc_spec.py

- [L30](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:30): `raise ValueError('Invalid MTC stage or branch fields.')`
- [L33](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:33): `raise ValueError('MTC stage and branch IDs must be valid and unique.')`
- [L37](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:37): `raise ValueError('MTC stage and branch names must be single-line and 1–160 characters.')`
- [L44](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:44): `raise ValueError('MTC planning requires a strategy and ordered branches.')`
- [L47](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:47): `raise ValueError('Unsupported MTC grasp profile.')`
- [L49](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:49): `raise ValueError('Select Fallbacks or Alternatives for MTC candidates.')`
- [L52](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:52): `raise ValueError('MTC planning requires 1–4 candidate branches.')`
- [L58](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:58): `raise ValueError('Each MTC candidate branch requires 1–14 stages.')`
- [L64](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:64): `raise ValueError('Unsupported MTC planning scene action.')`
- [L74](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:74): `raise ValueError('The selected MTC solver does not support this target.')`
- [L78](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:78): `raise ValueError('Changing the specimen face MTC stage order or solvers requires the Plan only operation.')`
- [L79](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:79): `raise ValueError('A changed MTC stage sequence requires the Plan only operation.')`
- [L88](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:88): `raise ValueError('MTC configuration is too large. Shorten stage and branch names.')`
- [L94](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:94): `raise ValueError('Invalid encoded MTC configuration.')`
- [L99](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/console/rebot_tasks/mtc_spec.py:99): `raise ValueError('Invalid encoded MTC configuration.') from exc`

### src/rebot_bt_console/src/mtc_task.cpp

- [L35](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:35): `require(state.name.size() == state.position.size(), "Malformed joint state");`
- [L43](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:43): `require(positions.count(name), "Measured state is missing joint: " + name);`
- [L54](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:54): `throw std::runtime_error("Tool frame unavailable for " + group.getName());`
- [L59](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:59): `require(object && !object->shapes_.empty(), "Missing MTC scene object: " + id);`
- [L72](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:72): `require(goal.matrix().allFinite(), "Invalid scene TCP goal: " + target.object);`
- [L110](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:110): `require(center.matrix().allFinite(), "Invalid MTC keepout transform: " + box.object);`
- [L112](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:112): `require(!scene->getWorld()->hasObject(id), "Existing scene object conflicts with MTC keepout: " + id);`
- [L140](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:140): `require(stages.emplace(stage.id, result.get()).second, "Duplicate native stage ID: " + stage.id);`
- [L146](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:146): `require(scene->knowsFrameTransform(stage.pose_frame), "Unknown MTC pose frame: " + stage.pose_frame);`
- [L161](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:161): `require(found != stages.end(), "MTC monitor must refer to an earlier stage: " + stage.monitor);`
- [L168](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:168): `require(stage.object.rfind("__mtc_private_keepout_", 0) != 0, "Private keepouts cannot be modified");`
- [L174](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:174): `require(group != nullptr, "Unknown planning group: " + group_name);`
- [L184](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:184): `require(state.setToDefaultValues(group, stage.target), "Unknown SRDF pose for " + group_name + ": " + stage.target);`
- [L198](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:198): `require(static_cast<bool>(solver), "OMPL planning pipeline unavailable");`
- [L210](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:210): `require(group->getVariableDefaultPositions(stage.target, named), "Unknown SRDF pose for " + group_name + ": " + stage.target);`
- [L236](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:236): `require(static_cast<bool>(solver), "OMPL planning pipeline unavailable");`
- [L250](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:250): `require(scene->getRobotModel()->getEndEffector(stage.eef), "Unknown end effector: " + stage.eef);`
- [L269](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:269): `require(scene->getRobotModel()->getEndEffector(stage.eef), "Unknown end effector: " + stage.eef);`
- [L270](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:270): `require(scene->getRobotModel()->hasLinkModel(stage.ik_frame), "Unknown IK frame: " + stage.ik_frame);`
- [L285](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:285): `require(scene->getRobotModel()->hasLinkModel(stage.link), "Unknown attachment link: " + stage.link);`
- [L290](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:290): `require(scene->getRobotModel()->hasLinkModel(link), "Unknown collision link: " + link);`
- [L313](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:313): `throw std::logic_error("Unsupported native MTC stage");`
- [L340](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:340): `require(changed->processAttachedCollisionObjectMsg(attachment), "Failed authored " + stage.operation + ": " + stage.object);`
- [L417](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:417): `require(request.operation == "plan" || request.operation == "run", "Invalid MTC task operation");`
- [L420](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:420): `require(!simulation, "MTC run requires the physical planning runtime");`
- [L421](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:421): `require(native_starts_with_current(spec.stages), "MTC run must begin with CurrentState or FixedState(current)");`
- [L423](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:423): `require(error.empty(), error);`
- [L426](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:426): `require(readiness.empty(), readiness);`
- [L429](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:429): `require(group != nullptr, "Unknown planning group: " + spec.group);`
- [L434](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:434): `require(selected, "Unknown planning group: " + stage.group);`
- [L442](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:442): `require(planning->model->hasLinkModel(tcp), "Visual MoveTo requires TCP link: " + tcp);`
- [L447](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:447): `require(capture->backend == spec.vision_backend, "Grasp capture backend mismatch");`
- [L454](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:454): `require(fresh_measured_locked(), "Fresh measured joint feedback unavailable");`
- [L458](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:458): `require(std::chrono::steady_clock::now() - targets_received_ < 1s, "Retained targets are stale");`
- [L462](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:462): `require(targets.count(name), "Retained arm target missing: " + name);`
- [L524](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:524): `throw std::runtime_error("MTC task planning failed: " + details.str());`
- [L550](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:550): `require(!display.trajectory.empty() || !scene_edits.empty(), "MTC run contains no trajectory or scene operation");`
- [L571](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/mtc_task.cpp:571): `require(error.empty(), error);`

### src/rebot_bt_console/src/motion.cpp

- [L71](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:71): `if(fd<0) throw std::runtime_error("Cannot create private state snapshot");`
- [L76](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:76): `throw std::runtime_error("Stored state database unavailable");`
- [L80](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:80): `if(schema_result!=SQLITE_OK)throw std::runtime_error("Stored state database schema unavailable; save a state in the existing planning session first");`
- [L82](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:82): `throw std::runtime_error("State snapshot unavailable");`
- [L84](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:84): `if(!backup) throw std::runtime_error("Cannot snapshot state database");`
- [L87](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:87): `if(result!=SQLITE_DONE) throw std::runtime_error("Stored state database busy; retry after saving");`
- [L90](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:90): `if(from)sqlite3_close(from);if(to)sqlite3_close(to);std::filesystem::remove(path);throw;`
- [L117](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:117): `throw std::runtime_error("Only the existing SQLite warehouse is supported");`
- [L188](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:188): `throw std::runtime_error("Planning scene request timed out");`
- [L206](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:206): `db->setParams(snapshot.path,0);if(!db->connect())throw std::runtime_error("Cannot open state snapshot");`
- [L225](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:225): `require(planning->model->getJointOfVariable(t.joints[j])!=nullptr,"Unknown recorded joint");`
- [L226](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:226): `require(t.joint_units[j]==(planning->model->getJointOfVariable(t.joints[j])->getType()==moveit::core::JointModel::PRISMATIC?"m":"rad"),"Recorded joint unit differs from model");`
- [L228](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:228): `require(!bounds.position_bounded_||(p.positions[j]>=bounds.min_position_&&p.positions[j]<=bounds.max_position_),"Recorded joint outside model bounds");`
- [L242](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:242): `db->setParams(snapshot.path,0);if(!db->connect())throw std::runtime_error("Cannot open state snapshot");`
- [L248](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:248): `require(storage.getRobotState(saved,name,robot),"Stored state not found for this robot: "+name);`
- [L250](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:250): `require(joints.name.size()==joints.position.size(),"Malformed stored state");`
- [L253](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:253): `require(values.emplace(joints.name[i],joints.position[i]).second,"Duplicate stored joint");`
- [L263](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:263): `if(stop)throw std::runtime_error("Grasp service wait canceled");`
- [L264](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:264): `if(std::chrono::steady_clock::now()>=discovery)throw std::runtime_error(name+" unavailable");`
- [L267](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:267): `if(stop)throw std::runtime_error("Grasp service wait canceled");`
- [L273](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:273): `throw std::runtime_error(name+(stop?" wait canceled; request may still finish":" response timed out"));`
- [L277](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:277): `require(response->success,name+" failed: "+response->message);`
- [L313](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:313): `require(identifier(request.task_id) && request.revision>0,"MTC transfer requires saved task provenance");`
- [L321](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:321): `require(error.empty(),error);`
- [L323](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:323): `require(ready(),"Planning session is not ready for MTC transfer");`
- [L328](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:328): `if(std::chrono::steady_clock::now()>=discovery)throw std::runtime_error("MTC transfer or cancel service unavailable");`
- [L350](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:350): `require(error.empty(),error);`
- [L352](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:352): `require(healthy(),"Planning owner became unhealthy before MTC transfer");`
- [L361](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:361): `catch(const std::exception&) {throw unknown("MTC transfer dispatch outcome unavailable");}`
- [L378](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:378): `throw error;`
- [L382](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:382): `catch(const std::exception&) {throw unknown("MTC transfer acceptance outcome unavailable");}`
- [L383](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:383): `if(!acceptance)throw unknown("MTC transfer returned no acceptance");`
- [L385](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:385): `throw std::runtime_error("MTC transfer rejected: "+acceptance->result.reason);`
- [L388](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:388): `catch(const std::exception&) {throw unknown("MTC transfer acceptance identity unavailable");}`
- [L418](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:418): `throw std::runtime_error("RECOVERY_REQUIRED: "+detail);`
- [L420](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:420): `if(!interruption.empty())throw std::runtime_error(interruption+" ("+phase+"): "+job->detail);`
- [L423](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:423): `if(phase!=expected)throw std::runtime_error("MTC transfer "+phase+": "+job->detail);`
- [L439](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:439): `throw unknown("MTC transfer terminal status unconfirmed after cancellation");`
- [L443](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:443): `throw unknown("ROS stopped while an accepted MTC transfer was active");`
- [L447](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:447): `if(unresolved() || recovery_required())throw std::runtime_error("Runtime blocked pending operator reconciliation");`
- [L450](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:450): `if(simulation)throw std::runtime_error("MTC transfer requires the planning runtime and grasp search services");`
- [L454](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:454): `if(merge && simulation)throw std::runtime_error("MTC Merger requires a planning scene and stored poses");`
- [L460](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:460): `throw std::runtime_error("Grasp tasks require the planning runtime and grasp search services");`
- [L463](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:463): `require(request.operation=="load" || request.operation=="unload","Invalid grasp model operation");`
- [L484](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:484): `require(request.gripper_mode=="preserve"||request.gripper_mode=="saved","Invalid MoveTo gripper mode");`
- [L486](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:486): `throw std::runtime_error("Specimen attachment requires a planning scene; workflow simulation has none");`
- [L489](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:489): `if(!ready())throw std::runtime_error("Planning session is not ready (owner health, targets, scene or MTC action)");`
- [L495](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:495): `require(group&&group->getVariableDefaultPositions("closed",closed)&&group->getVariableDefaultPositions("open",opened),"Calibrated gripper named states unavailable");`
- [L505](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:505): `require(std::isfinite(request.speed)&&request.speed>=.1&&request.speed<=1.,"Invalid replay speed");`
- [L508](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:508): `require(control!=nullptr,"Native teaching control group unavailable; planning model update required");`
- [L509](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:509): `require(std::set<std::string>(control->getVariableNames().begin(),control->getVariableNames().end())==std::set<std::string>(recording.joints.begin(),recording.joints.end()),"Native teaching control group differs from recorded joints");`
- [L510](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:510): `for(size_t j=0;j<recording.joints.size();j++)require(recording.joint_units[j]==(planning->model->getJointOfVariable(recording.joints[j])->getType()==moveit::core::JointModel::PRISMATIC?"m":"rad"),"Recorded joint unit differs from model");`
- [L511](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:511): `require(replay_client_->service_is_ready(),"Timed teaching execution coordinator unavailable");`
- [L517](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:517): `if(!group)throw std::runtime_error("Unknown configured planning group");`
- [L521](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:521): `if(!group->getVariableDefaultPositions(request.state,target))throw std::runtime_error("SRDF gripper state unavailable: "+request.state);`
- [L528](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:528): `require(arm_group!=nullptr,"Missing arm group for MTC Merger");`
- [L531](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:531): `require(pose.count(joint),"Stored "+side+" state missing joint "+joint);`
- [L532](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:532): `require(all.emplace(joint,pose.at(joint)).second,"MTC Merger requires disjoint arm joints");`
- [L535](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:535): `require(all.size()==group->getVariableNames().size(),"Arm groups differ from combined planning group");`
- [L538](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:538): `require(all.count(joint)&&std::isfinite(all.at(joint)),"Stored state missing valid joint "+joint);target[joint]=all.at(joint);`
- [L543](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:543): `require(fingers!=nullptr,"Selected gripper group unavailable");`
- [L546](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:546): `require(present==fingers->getVariableNames().size(),"Stored state contains partial selected gripper");`
- [L548](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:548): `for(const auto& joint:fingers->getVariableNames()){require(std::isfinite(all.at(joint)),"Invalid saved gripper value");values[joint]=all.at(joint);}`
- [L555](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:555): `require(std::isfinite(value)&&(!bounds.position_bounded_||(value>=bounds.min_position_&&value<=bounds.max_position_)),"Stored target outside robot bounds: "+joint);`
- [L560](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:560): `require(values.count(first)&&values.count(second),"Incomplete physical gripper target");validate_gripper(name.substr(0,name.find('_')),values.at(first),values.at(second));`
- [L584](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:584): `require(body==specimen || jaws.count(body->getName()),"Unexpected additional payload: "+body->getName());`
- [L590](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:590): `if(std::chrono::steady_clock::now()-targets_received_>1s)throw std::runtime_error("Retained targets are stale");`
- [L591](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:591): `if(targets_.name.size()!=targets_.position.size())throw std::runtime_error("Malformed retained targets");`
- [L593](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:593): `for(size_t i=0;i<targets_.name.size();i++)require(held.emplace(targets_.name[i],targets_.position[i]).second,"Duplicate retained joint");`
- [L597](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:597): `require(std::chrono::steady_clock::now()-measured_received_<500ms&&age>=0&&age<=.5,"Measured gripper state is stale");`
- [L598](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:598): `require(measured_.name.size()==measured_.position.size(),"Malformed measured state");`
- [L599](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:599): `for(size_t i=0;i<measured_.name.size();i++)require(measured.emplace(measured_.name[i],measured_.position[i]).second,"Duplicate measured joint");`
- [L608](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:608): `require(values.count(joint)&&std::isfinite(values.at(joint)),"Current state missing joint "+joint);`
- [L616](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:616): `else {require(planning->pipeline!=nullptr,"Arm planning pipeline unavailable");planner=planning->pipeline;}`
- [L643](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:643): `require(request.grasp_strategy=="selected","Invalid grasp strategy");`
- [L686](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:686): `throw std::runtime_error("MTC planning failed for "+state_name+": "+failures.str());`
- [L688](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:688): `throw std::runtime_error("MTC planning failed");`
- [L691](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:691): `if(!healthy())throw std::runtime_error("Planning owner became unhealthy before execution");`
- [L695](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:695): `require(!goal.solution.sub_trajectory.empty(),"Empty MTC Merger solution");`
- [L708](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:708): `require(!goal.solution.sub_trajectory.empty(),"Empty MTC grasp solution");`
- [L713](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:713): `require(it!=approach_stages.end(),"MTC solution does not end in a recognized candidate approach");`
- [L717](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:717): `require(approach.points.size()>=2,"Cartesian grasp approach is empty");`
- [L726](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:726): `require(std::any_of(current.begin(),end,[&](const auto& entry){return winner.same_selection(entry);}),`
- [L738](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:738): `require(bounds.velocity_bounded_&&bounds.max_velocity_>0&&bounds.acceleration_bounded_&&bounds.max_acceleration_>0,"Recording requires configured velocity and acceleration limits: "+recording.joints[j]);`
- [L744](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:744): `require(std::isfinite(scale)&&recording.points.back().time*scale<=86400,"Replay timing exceeds supported duration");`
- [L763](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:763): `require(cubic_abs_peak(difference)<=.02,"Interpolated gripper fingers exceed coupled motor tolerance");`
- [L772](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:772): `require(!bounds.position_bounded_||(value>=bounds.min_position_-1e-10&&value<=bounds.max_position_+1e-10),"Recorded path exceeds joint bounds");`
- [L775](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:775): `state.update();require(checked->isStateValid(state,"",false),"Recorded path collides or violates current scene constraints");`
- [L785](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:785): `if(!path.points.empty())require(rclcpp::Duration(point.time_from_start)>rclcpp::Duration(path.points.back().time_from_start),"Recorded times are below native time resolution");`
- [L808](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:808): `if(!healthy())throw std::runtime_error("Planning owner became unhealthy before execution");`
- [L815](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:815): `try{prepare_replay({{"op","cancel"},{"id",prepared.at("id")}},stop);}catch(...){}throw;`
- [L830](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:830): `replay_client_->remove_pending_request(pending);throw std::runtime_error("Timed replay coordinator response unavailable");`
- [L834](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:834): `require(response->results.size()==1&&response->results.front().successful,"Timed replay coordinator rejected preparation: "+(response->results.empty()?std::string("no result"):response->results.front().reason));`
- [L835](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:835): `if(!cancel)require(response->results.front().reason==request.at("id"),"Timed replay preparation id mismatch");`
- [L839](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:839): `if(!healthy())throw std::runtime_error("Planning owner became unhealthy before execution");`
- [L844](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:844): `throw std::runtime_error("UNKNOWN: native dispatch outcome unavailable; replacement blocked");`
- [L860](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:860): `throw std::runtime_error("UNKNOWN: native goal acceptance timed out; replacement blocked");`
- [L866](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:866): `throw std::runtime_error("UNKNOWN: native acceptance outcome unavailable; replacement blocked");`
- [L868](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:868): `if(!handle)throw std::runtime_error("Native MTC action rejected");`
- [L884](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:884): `throw std::runtime_error("UNKNOWN: native cancellation unconfirmed; replacement blocked");`
- [L889](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:889): `throw std::runtime_error("Native server lost terminal action state");`
- [L891](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:891): `if(health_failure)throw std::runtime_error("Owner health/timeout interrupted native execution");`
- [L894](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/motion.cpp:894): `throw std::runtime_error("Native MTC execution failed");`

### src/rebot_bt_console/src/graspnet_pick_plan.cpp

- [L67](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:67): `require(static_cast<bool>(model), "Current MoveIt robot model could not be loaded");`
- [L75](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:75): `require(trajectory && trajectory->getWayPointCount() >= 2, "Transfer stage has no motion");`
- [L298](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:298): `require(remaining > 0., "Printer pick planning deadline reached");`
- [L300](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:300): `require(held && held->getAttachedLinkName() == tcp_, "Missing specimen on selected TCP");`
- [L307](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:307): `if (exit_plane_) require(projection(*end) >= *exit_plane_ - .0001, "TCP did not reach printer exit plane");`
- [L380](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:380): `throw std::runtime_error("Unknown transfer stage type: " + stage.name());`
- [L536](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:536): `require(condition, "Invalid MTC transfer " + field);`
- [L611](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:611): `require(choice.contains(key), "Missing " + key);`
- [L613](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:613): `require(values.is_array() && values.size() == 6, "Invalid " + key);`
- [L617](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:617): `require(value.is_number() && std::isfinite(value.get<double>()), "Invalid " + key);`
- [L768](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:768): `require(z.is_number() && std::isfinite(z.get<double>()), "Invalid transfer support height");`
- [L770](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:770): `require(table_valid, "Missing rigid table collision box");`
- [L775](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:775): `require(scene.getWorld()->hasObject(id), "Missing transfer support collision object: " + id);`
- [L783](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:783): `require(size > 0 && size <= 128 * 1024 * 1024, "Invalid scene snapshot size");`
- [L787](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:787): `require(static_cast<bool>(in.read(reinterpret_cast<char*>(raw.buffer), size)), "Incomplete scene snapshot");`
- [L815](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:815): `require(std::find(names.begin(), names.end(), joint) != names.end(), "Unexpected joint in preplanned segment start");`
- [L826](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:826): `require(state.satisfiesBounds(arm), "Measured arm is outside joint bounds");`
- [L830](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:830): `require(!scene->isStateColliding(sample, group), "Collision joining preplanned " + group + " trajectory");`
- [L841](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:841): `require(side == "right" || side == "left", "Invalid arm");`
- [L852](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:852): `require(!transfer || request.value("preview", false), "Transfer planning requires a private preview scene");`
- [L853](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:853): `require(!printer_pick || request.value("preview", false), "Printer pick planning requires a private preview scene");`
- [L855](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:855): `require(!authored || transfer, "Invalid MTC transfer phase");`
- [L859](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:859): `require(model && model->hasLinkModel(tcp), "Unknown TCP");`
- [L860](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:860): `require(model->getJointModelGroup(group), "Unknown arm group");`
- [L908](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:908): `require(payload && payload->getAttachedLinkName() == tcp, "Missing specimen on selected TCP");`
- [L909](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:909): `else if (observation || home) require(!payload, "Scan and empty return require an empty gripper");`
- [L910](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:910): `else require(!payload && scene->getWorld()->hasObject(specimen), "Missing observed specimen");`
- [L913](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:913): `require(count.is_number_integer() && (count == 3 || count == 4), "Invalid held segment count");`
- [L967](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:967): `require(fingers && fingers->getVariableCount() == 2, "Selected gripper group is unavailable");`
- [L983](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:983): `require(scene->getWorld()->hasObject(specimen), "No placed specimen for home return");`
- [L998](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:998): `require(choices.is_array() && !choices.empty() && choices.size() <= (observation ? 32u : 60u), "Unexpected number of candidates");`
- [L1047](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1047): `require(plane.is_number() && std::isfinite(plane.get<double>()), "Invalid printer exit plane");`
- [L1087](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1087): `throw std::runtime_error("MTC planning failed: " + error.str());`
- [L1096](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1096): `require(paths.size() == 5 && held && held->getAttachedLinkName() == tcp, "Incomplete MTC printer pick solution");`
- [L1098](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1098): `require(authored || paths.size() == 6, "Incomplete MTC transfer solution");`
- [L1103](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1103): `require(winner != transfer_branches.end(), "Unknown MTC transfer branch");`
- [L1123](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1123): `require(paths.size() == (phase == "approach" ? 3u : round_trip ? 2u : 1u), "Incomplete MTC pick solution");`
- [L1128](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1128): `require(winner != end_stages.end(), "Unknown MTC solution branch");`
- [L1181](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1181): `throw std::runtime_error("Active MoveIt configuration service unavailable");`
- [L1183](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1183): `require(current.wait_for(3s) == std::future_status::ready, "Active MoveIt configuration read timed out");`
- [L1218](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/src/graspnet_pick_plan.cpp:1218): `require(argc >= 2, "Pass the private pick planning directory");`

### src/rebot_bt_console/include/rebot_bt_console/arm_path.hpp

- [L27](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/arm_path.hpp:27): `require(!result.collision, "Robot or attached geometry intersects an MTC keepout box");`
- [L42](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/arm_path.hpp:42): `require(!path.points.empty(),"Planned path is empty");`
- [L48](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/arm_path.hpp:48): `require(ns>previous_ns && point.positions.size()==names.size(),"Planned path has invalid timing or positions");`
- [L67](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/arm_path.hpp:67): `require(!scene->isStateColliding(sample,group_name),"Collision on final "+group_name+" trajectory");`

### src/rebot_bt_console/include/rebot_bt_console/validation.hpp

- [L15](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:15): `inline void require(bool ok,const std::string& error) { if(!ok) throw std::invalid_argument(error); }`
- [L21](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:21): `const char* value=e->Attribute(key); require(value!=nullptr,std::string("Missing ")+key);`
- [L26](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:26): `require(end==value.size() && std::isfinite(n) && (low_open?n>low:n>=low) && n<=high && (!integer || std::floor(n)==n),std::string("Invalid ")+key);`
- [L32](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:32): `require(allowed.count(a->Name()),std::string("Unsupported attribute: ")+a->Name());`
- [L33](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:33): `require(value.find_first_of("{}") == std::string::npos,"Blackboard expressions are unsupported");`
- [L34](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:34): `for(unsigned char c:value) require(c>=32,"Control characters are unsupported");`
- [L40](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:40): `require(n->ToElement()!=nullptr,"Only XML elements are allowed");result.push_back(n->ToElement());`
- [L61](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:61): `require(++count<=256 && depth<=24,"Tree size/depth limit exceeded");`
- [L63](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:63): `require(identifier(id) && ids.insert(id).second,"Invalid/duplicate node id");`
- [L75](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:75): `require(attrs.count(type),"Unsupported node: "+type);attributes(e,attrs.at(type));`
- [L79](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:79): `if(control) require(!kids.empty(),"Empty control node");`
- [L80](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:80): `else if(decorator) require(kids.size()==1,"Decorator requires one child");`
- [L81](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:81): `else require(kids.empty(),"Leaf cannot have children");`
- [L90](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:90): `require(operation=="plan" || operation=="run","Invalid MTC task operation");`
- [L103](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:103): `require(!state.empty() && state.size()<=160,"Invalid stored state name");`
- [L109](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:109): `require(operation=="load" || operation=="unload","Invalid grasp model operation");`
- [L113](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:113): `require(group=="left_arm" || group=="right_arm","Grasp requires one arm");`
- [L118](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:118): `require(strategy=="selected" || strategy=="fallbacks" || strategy=="alternatives","Invalid grasp strategy");`
- [L122](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:122): `require(mode=="plan" || mode=="execute","Invalid grasp mode");`
- [L132](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:132): `require(backend=="graspnet" || backend=="yolo_foundationpose","Invalid printer pick vision backend");`
- [L134](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:134): `require(printer_support(attr(e,"printer")),"Choose a registered printer bed");`
- [L135](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:135): `require(arm=="left" || arm=="right" || arm=="auto","Invalid printer pick arm");`
- [L143](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:143): `require(operation=="plan" || operation=="run","Invalid MTC operation");`
- [L156](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:156): `require(attr(e,"task_id")==tree_id,"Transfer task id differs from tree id");`
- [L161](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:161): `require(parsed.ec==std::errc{} && parsed.ptr==end && revision>0,"Invalid transfer revision");`
- [L165](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:165): `auto group=attr(e,"group");require(group=="left_arm"||group=="right_arm"||group=="both_arms","Invalid motion group");`
- [L166](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:166): `auto state=attr(e,"state");require(!state.empty() && state.size()<=160,"Invalid stored state name");`
- [L168](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:168): `const auto mode=attr(e,"gripper_mode");require(mode=="preserve"||mode=="saved","Invalid MoveTo gripper mode");`
- [L172](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:172): `require(payload=="any" || payload=="specimen","Invalid MoveTo payload");`
- [L180](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:180): `require(identifier(attr(e,"trajectory")),"Invalid trajectory id");number(e,"speed",.1,1.);`
- [L184](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:184): `require(arm=="left" || arm=="right","Invalid gripper arm");`
- [L185](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:185): `require(command=="open" || command=="close","Invalid gripper command");`
- [L190](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:190): `require(identifier(tree_id),"Invalid tree id");require(xml.size()<=1024*1024,"XML too large");`
- [L191](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:191): `require(xml.find("<!")==std::string::npos && xml.find("<?")==std::string::npos,"XML declarations/directives are unsupported");`
- [L192](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:192): `tinyxml2::XMLDocument doc;require(doc.Parse(xml.data(),xml.size())==tinyxml2::XML_SUCCESS,"Malformed XML");`
- [L193](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:193): `auto docs=children(&doc);require(docs.size()==1 && std::string(docs[0]->Name())=="root","Expected one root");`
- [L195](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:195): `require(attr(root,"BTCPP_format")=="4","BTCPP_format must be 4");`
- [L196](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:196): `if(root->Attribute("main_tree_to_execute")) require(attr(root,"main_tree_to_execute")==tree_id,"Wrong main tree");`
- [L197](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:197): `auto trees=children(root);require(trees.size()==1 && std::string(trees[0]->Name())=="BehaviorTree","Expected one BehaviorTree");`
- [L198](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:198): `attributes(trees[0],{"ID"});require(attr(trees[0],"ID")==tree_id,"Tree id mismatch");`
- [L199](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_bt_console/include/rebot_bt_console/validation.hpp:199): `auto nodes=children(trees[0]);require(nodes.size()==1,"Expected one tree root node");`
