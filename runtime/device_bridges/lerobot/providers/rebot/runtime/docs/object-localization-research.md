# 양팔 능동 관측을 이용한 실험 물품 위치 갱신

작성일: 2026-11-02. 구현 대상: Rebot B601 RS 양팔, 손목 D405, 기존 MoveIt 2, AX4LAB 상위 에이전트.

## 초록

상위 에이전트가 특정 실험 장비의 위치 갱신을 요청하면, 양팔의 관측 후보를 평가하고 접근 가능한 팔로 RGB-D 관측을 수행한 뒤 등록된 물품의 위치와 방향을 갱신하는 작업 계층을 구현한다. 시작 팔을 고정하지 않는다. 여러 시점의 측정은 공통 좌표계에 통합하며, 내부 재구성 데이터와 사용자에게 표시하는 물품 모델을 분리한다. 이번 검증은 가상 작업 실행, 분리된 MoveIt 계획 그래프, 저장된 RGB-D 재처리에 한정한다. 이번 턴에 실물 이동·토크 변경·오류 리셋은 수행하지 않는다.

본 구현은 카메라 위치까지 추정하는 완전한 SLAM이나 이동 플랫폼용 Navigation 시스템이 아니다. 로봇 관절 실측과 명목 손목–카메라 변환을 이용하는 물품 중심 능동 관측 및 TSDF 재구성이다. 현재 지원 인식기는 CAS MWII PLUS-300이며, 3D 프린터는 등록된 모델·인식기 없이 지원한다고 표시하지 않는다.

## 1. 문제 정의 및 요구사항

입력은 `{"task":"update_object_pose","object_id":"scale_01","views":2}`이다. 자연어 “저울 위치 갱신”을 이 요청으로 바꾸는 책임은 AX4LAB 상위 에이전트에 둔다. 로봇 프로그램은 임의 자연어를 모터 명령으로 해석하지 않는다.

출력은 작업 ID, 상태, 공통 좌표계의 물품 변환, 관측 근거, 지도 revision, 보정 여부다. 위치를 못 찾은 경우 기존 물품을 최신 관측으로 위장하지 않는다. 요청의 성공은 위치 갱신을 의미하며, 정밀 안착이나 물리 파지 성공을 뜻하지 않는다.

- 각 촬영 시점에서 물품에 가까운 베이스의 팔부터 검사하고, 계획·인식 실패 시 반대팔로 전환한다.
- 접근 불가능/인식 실패는 다음 후보로 진행하되 실행·피드백 오류는 자동 반대팔 실행으로 넘기지 않음.
- 순차 이동·정지 촬영. 양팔 동시 이동은 이번 구현 범위 밖.
- RViz에는 등록된 물품 모델을 표시하고 내부 점군·TSDF는 게시하지 않음.
- 새로운 갱신은 같은 물품의 기존 지도 layer를 교체. 이동 전후 점군의 무조건 누적 금지.
- motor owner, MIT gains, VR 입력·좌표 매핑은 변경하지 않음.

## 2. 관련 연구와 채택 범위

| 연구/공식 구현 | 관련 원리 | 이번 적용 | 적용하지 않은 부분 |
|---|---|---|---|
| Lauri et al., 2020 [1] | 다중 깊이 센서의 공동 NBV 선택, 중복 관측의 효용 감소 | 다중 관측의 중복을 피하는 설계 참고. 현재 실행은 기존 시편 방식의 순차 탐색 | 전역 NBV 점수 비교는 지연 때문에 제거. 논문의 matroid 최적화 및 근사 보장은 구현하지 않음 |
| Hornung et al., 2013 [2] | 점유/빈 공간/미관측 공간을 구분하는 확률적 3D 지도 | 공간 지도와 의미 있는 물품 모델의 역할 구분에 참고 | 이번 물품 지도는 OctoMap이 아니며 자유공간을 인증하지 않음 |
| Open3D RGB-D integration [3] | 알려진 카메라 자세와 깊이를 이용한 TSDF 융합 | 실제 Open3D `UniformTSDFVolume` 호출 | 카메라 자세 ICP·루프 폐쇄 없음. 물품 자세의 별도 정합은 §5 참조 |
| Jatavallabhula et al., RSS 2023 [4] | 언어로 질의할 수 있는 의미적 3D 지도 | object ID와 기하 지도를 분리하는 구조에 참고 | CLIP/SAM/ConceptFusion 모델을 설치하거나 실행한 것은 아님 |
| Schmid et al., RA-L 2023 [5] | 시간 변화와 관측 불확실성을 고려한 동적 물체 검출 | 오래된 점군과 새 위치를 무조건 합치지 않는 갱신 정책에 참고 | Dynablox 자유공간 기반 동적 검출기를 구현한 것은 아님 |
| Yang et al., 2023 [6] | eye-in-hand 보정 불확실성을 줄이는 NBV 선택 | 실제 보정과 반복 관측 오차를 구분하는 검증 설계 | 자동 hand-eye 보정은 아직 없음 |
| nvblox [7] | GPU TSDF/ESDF 재구성 및 계획용 거리장 | 향후 넓은 작업 공간의 지도 backend 후보 | 이번에 설치·실행하지 않음 |
| MoveIt Planning Scene Monitor [8] | 센서 지도와 명시적 CollisionObject를 함께 관리 | 기존 물품 CollisionObject를 인식 결과로 교체 | 전역 OctoMap의 실시간 충돌 연동은 이번 구현에 포함되지 않음 |

이 연구들은 설계 근거다. 본 구현의 성능, 정확도 또는 안전성 수치를 해당 논문의 결과에서 가져오지 않는다. 논문 코드를 복사한 구현이라고도 주장하지 않는다.

## 3. 시스템 구성

```mermaid
flowchart LR
  A[AX4LAB 상위 에이전트] -->|구조화 요청| B[로컬 작업 API]
  B --> C[작업 상태·중복 요청 관리]
  C --> D[양팔 관측 후보 평가]
  D --> E[MoveIt 계획·순차 실행]
  E --> F[정지 후 RGB-D 촬영]
  F --> F1[기존 시편 함수로 측정 점군 누적·저장]
  F1 --> G0[기존 검출기로 초기 위치 추정]
  G0 --> G[합친 점군과 고정 실측 기준 점군 정합]
  G --> H[내부 TSDF·물품 지도]
  G --> I[MoveIt 물품 위치 갱신]
  I --> J[RViz: 등록된 물품 모델]
  I --> C
```

`simulation` backend는 ROS·CAN·카메라 프로세스를 사용하지 않는다. 기본값이며 별도 지도 디렉터리를 사용한다. `hardware` backend만 기존 ROS domain 73에 연결한다. 가상 MoveIt 검증은 domain 175이며 trajectory execution을 꺼 둔다. 이 구분은 결과에도 명시한다.

## 4. 관측 선택 방법

### 4.1 좌표 변환

로봇 실측 관절을 q, 월드–TCP FK를 T_WT(q), 명목 TCP–카메라 장착 변환을 T_TC라 하면:

`T_WC = T_WT(q) T_TC`

촬영 목표 카메라 변환 C에 대응하는 TCP 목표는 `T_WT_target = C inverse(T_TC)`이다. 좌우 카메라의 고유 프레임과 시리얼을 사용하고 좌우를 화면 방향으로 재정의하지 않는다. 카메라 광학축은 +Z다.

### 4.2 기존 시편 방식의 순차 관측

기존 `grasp_search.py`와 같은 5개 시점과 각 시점의 24개 높이·roll 대안을
`observation_candidates_at`에서 가져온다. 각 시점에서 가능한 대안 하나를 찾으면
즉시 이동·정지·촬영하고, 아직 방문하지 않은 나머지 후보를 전부 계획하지 않는다.

양팔은 마지막 물품 위치에서 각 베이스까지의 거리로 검사 순서만 정한다. 거리 계산은
FK로 읽은 설치 위치를 사용하며 MoveIt 계획을 호출하지 않는다. 가까운 팔이 실패하면
같은 시점의 반대팔을 검사한다. 따라서 한쪽 팔이 항상 먼저인 정책은 아니다.
이 거리 순서는 도달 가능성이나 최단 경로를 보장하지 않으며, 실제 허용 여부는 기존
MoveIt 계획과 충돌 검사가 결정한다.

유효한 촬영을 마친 시점은 반대팔·다른 roll로 중복 촬영하지 않는다. 실패한 후보도
같은 작업에서 반복 계획하지 않는다. 계획 결과의 `cost`/`joint_travel_rad`는 진단용
관절 이동량이며 전역 후보 순위를 결정하지 않는다. 기존 NBV 표면 이득 계산과
매 촬영 전 모든 후보를 재평가하는 선택 루프는 제거했다.

`plan_only`는 시편 Preview처럼 각 시점의 첫 유효 경로만 모아서 반환하며 이동·촬영·
위치 갱신은 하지 않는다. 실제 실행에서는 요청한 유효 시점 수에 도달하면 갱신한다.

### 4.3 실패와 실행 직전 재계획

계획 실패 또는 인식 실패 시 다음 후보로 진행한다. **선택한 다음 목표 하나만**
현재 유지 명령과 실측 상태를 반영하여 실행 직전에 다시 계획한다. 이는 이전 이동 전
계산한 오래된 궤적을 그대로 실행하지 않기 위한 기존 동작이다. 후보 전체 재평가와는
구분된다.

실물 실행 거절·시간 초과·상태 오류는 작업을 종료하며 반대팔 이동으로 넘기지 않는다.
공통 `scan_motion`의 MoveGroup 계획 → ExecuteTrajectory → 기존 물리 컨트롤러
경로, scan reservation, 다른 팔 고정 검사, 정지 확인은 유지한다. 토크 OFF나 오류
리셋은 호출하지 않는다. 취소의 terminal 결과를 확인할 수 없으면
`object-scan-blocked.json`에 불확실 상태를 남기고 새 스캔을 막는다.

## 5. 인식, 융합 및 위치 갱신

각 시점에서 정지 상태로 3개 프레임을 촬영한다. 먼저 기존 시편의 `grasp_fusion.fuse_clouds()`로 현재 작업의 모든 촬영 점군을 누적해 `world-cloud.npz`에 저장한다. 개별 영상의 인식 실패도 점군을 삭제하지 않는다. 청색 패널/짐판 검출은 **초기 위치·방향만** 제공하고, 최종 위치는 합친 점군과 고정 실측 기준 점군의 정합으로 정한다. 아직 초기값을 얻지 못했는데 검출이 전부 실패하면 기존 순서대로 다른 팔/시점을 시도한다. 한 번 초기값을 얻은 이후에는 검출이 없는 뒤쪽 시점도 점군 관측으로 완료 처리한다. 그때 찍은 점군도 최종 정합과 재구성에 포함된다.

초기값은 성공한 검출들의 XY 거리와 wrapped yaw 거리로 선정한 medoid다. 기존 8mm·5° 검출 일관성 검사는 이 다중 시점 작업의 최종 승인 조건에서 제거했다. 최종 정합이 실패하면 검출 초기값으로 대체하지 않고 기존 장면을 유지한다. 수동 단일 촬영 명령 `scale_localize.py`의 기존 검출 경로는 별도이며 그 경로의 일관성 검사는 유지한다.

정합 기준은 기존 성공 작업 `f20f6d30721d4985a2fdc7abe7e1f368`의 두 시점·6프레임을 물품 로컬 좌표로 바꾼 **34,550점의 고정 실측 모델**이다. 파일은 `assets/cas_mwii_plus_300/registration-reference.npz`이고 생성 근거·SHA256은 같은 이름의 JSON에 있다. 기준 모델을 매 작업 결과로 덮어쓰지 않는다. 표시용 근사 CAD는 실물 정합 기준으로 사용하지 않으며, 정확한 CAD로 렌더링하는 가상 시험에서만 CAD 표면을 사용한다.

점대평면 ICP [9–11]는 대응점의 법선 n에 대한 `nᵀ(T(q)⁻¹p − r)` 잔차를 최소화한다. q는 X/Y/yaw 세 변수이며 Z/roll/pitch는 기존 테이블 지지 조건을 유지한다. 최근접 대응점을 갱신하고 SciPy `least_squares(loss="soft_l1", f_scale=0.003)`로 반복 최적화한다. 이는 공식 ICP의 대응점–최적화 구조를 평면 제약에 맞게 구현한 것이며, Open3D의 6축 솔버를 그대로 호출하는 구현은 아니다. 카메라 FK·장착 변환을 조정하거나 테이블 높이 오차를 임의 보정하지 않는다.

| 항목 | 현재 값 / 판정 |
|---|---|
| 물품 초기 ROI | local X ±175mm, Y ±135mm, Z 15–120mm |
| 계산용 다운샘플 | 2mm voxel; 누적 원본 점군은 기존 0.4mm 유지 |
| 대응점 / 최종 inlier | 각각 거리 20mm 미만 / 8mm 미만 |
| 최적화 | 최대 60회; XY 변화 0.02mm, yaw 변화 0.0002rad 미만이면 수렴 |
| 초기값 대비 보정 | XY 벡터 크기 ≤40mm, yaw ≤20° |
| 표면 일치 | fitness ≥0.65, inlier RMSE ≤6mm, inlier ≥200점 |
| 자세 관측성 | yaw를 0.1m 길이로 정규화한 Jacobian 정보행렬 최소/최대 고유값 비 ≥0.002 |
| 실제 관측 범위 | inlier source 5–95% X/Y/Z 범위 ≥100/80/15mm |
| 실제 관측 입체성 | inlier source 공분산 최소/최대 고유값 비 ≥0.001 |

마지막 두 검사는 기준 점군의 잡음 있는 법선 때문에 평평한 촬영 조각만으로 위치를 승인하는 경우를 막는다. 이 임계치는 현재 저울에 대한 공학적 기준이며 일반 물체의 정확도 보증이 아니다. worker와 scene consumer가 같은 `validate_registration()`을 사용한다.

깊이 단위는 이미 m인 XYZ의 Z를 이용하므로 Open3D의 `depth_scale=1.0`을 사용한다. 카메라 외부 파라미터는 object-to-camera로 변환한다. 물품 로컬 좌표의 300mm 정육면체에 1mm 격자, 5mm TSDF truncation을 적용한다. 원본 RGB-D와 카메라 intrinsics·변환을 보존한다. 외곽 envelope 안의 관측 표면만 추출하며 CAD로 빈 부분을 채우지 않는다. envelope 안에 다른 물체가 겹치면 함께 들어올 수 있으므로 완전한 semantic segmentation으로 간주하지 않는다.

설치된 Open3D 0.20.0 환경에서 `ScalableTSDFVolume`은 단순 평면 입력에도 빈 결과를 반환했다. 동일 RGB-D의 직접 점군 생성 및 `UniformTSDFVolume`은 정상 반환하여 고정 크기 물품 ROI에 적합한 Uniform 구현으로 연결했다. Open3D 전체 버전을 교체하거나 다른 실행 환경의 의존성을 바꾸지 않았다.

새 작업은 새 volume을 만들고 검증된 결과로 같은 object ID의 layer를 원자적으로 교체한다. 따라서 이동 전 저울 점군이 이동 후 저울 옆에 잔상으로 남지 않는다. 등록되지 않은 배경을 지우거나 빈 공간으로 판정하는 알고리즘은 아니다. MoveIt 충돌 계산은 현재 등록된 저울의 본체·짐판 모델을 사용한다. TSDF 자체를 전역 충돌 지도로 전송하지 않는다.

장면 갱신은 `/scale/detection`에 request ID와 근거를 보내고 `/scale/status`의 같은 ID acknowledgment를 기다린다. `updated=false`, `updated=true`, `updated=null`을 구분해 미반영·반영·불확실을 표현한다. 장면은 반영됐으나 파일 저장이 실패한 경우에도 반영되지 않았다고 보고하지 않는다.

## 6. 구현 파일과 실행 경계

| 파일 | 책임 |
|---|---|
| `tools/object_tasks.py` | loopback REST API, CLI, backend 분리, worker lease |
| `src/rebot_vr_mock/rebot_vr_mock/object_jobs.py` | SQLite 작업 저장, idempotency, 중복 실행 거절 |
| `src/rebot_vr_mock/rebot_vr_mock/object_localization.py` | 후보 선택·fallback·상태 흐름 |
| `tools/object_scan_worker.py` | 실물용 MoveIt/카메라 adapter. 이번에는 실행하지 않음 |
| `tools/object_scan_simulate.py` | 가상 workflow 및 저장 RGB-D 검출 재생 |
| `src/rebot_vr_mock/rebot_vr_mock/object_map.py` | 관측 범위 점수, 물품별 map, Open3D TSDF |
| `tools/object_reference.py` | 이전 성공 촬영으로 고정 실측 기준 생성; ROS/모터 접근 없음 |
| `tools/object_register.py` / `scale_registration.py` | 누적 점군 정합 및 공통 승인 기준; ROS/모터 접근 없음 |
| `tools/object_reconstruct.py` | ROS 환경과 분리된 기존 시편 점군 합치기 / TSDF 프로세스 |
| `tools/object_scan_virtual.launch.py` / `object_scan_virtual_probe.py` | domain 175의 실제 MoveIt 계획 검증; 실행 컨트롤러 없음 |

API: `GET /v1/capabilities`, `POST /v1/jobs`, `GET /v1/jobs/{id}`, `POST /v1/jobs/{id}/cancel`. 작업 제출에는 `Idempotency-Key`가 필요하다. 같은 키·같은 요청은 기존 결과를 돌려주며, 다른 요청으로 키를 재사용하면 거절한다. 서버 재시작 후 미종료 작업은 interrupted이며 자동 재실행하지 않는다.

기본 포트는 8768이고 loopback에서만 수신한다. 다른 PC의 AX4LAB은 SSH tunnel 또는 별도의 인증된 gateway로 연결해야 한다. 이 작업은 AX4LAB 저장소 자체의 Bridge 등록까지 변경하지 않는다. 새 API와 `integrations/ax4lab/rebot_objects/`의 ToolRegistry 등록 adapter를 제공한다. 로컬 HTTP와 등록 계약을 검증했으며 AX4LAB 전체 앱 배포는 별도다.

## 7. 검증 방법과 해석

### 7.1 자동 테스트

오른팔 우선 선택, 한쪽 접근 불가 시 반대팔 선택, 인식 실패 후 후보 전환, 실행 오류 시 handoff 금지, plan-only에서 이동·촬영·commit 금지, 중복 키/충돌 키, 작업 복구 상태, 물품 layer 교체, 카메라 변환을 이용한 다시점 융합, 미터 단위 TSDF 평면을 검증한다.

### 7.2 저장 영상 재생

저장된 CAS D405 데이터 `20261102-223328-f443f8/view-{0,1,2}`를 실제 기존 검출기로 재처리한다. 이 데이터는 **같은 시점의 3개 프레임**이다. 가상 후보 전환은 test double이며 이 데이터로 실제 양팔·다시점 정확도를 검증했다고 주장하지 않는다. 결과의 `virtual_views`, `unique_capture_batches`, `replay_batch_reused`, `physical_updated=false`가 이를 구분한다.

### 7.3 실물 실행 준비 조건

물리 adapter의 import/메시지 생성/가상 계획과 실제 동작은 별개의 검증이다. 실물 실행에는 기존 Planning owner가 정상이고 idle이어야 한다. 현재 확인된 `Stale gravity feedforward` 오류는 이 작업에서 자동 해제하지 않았다. 기존 RViz Execute·Grasp search·VR 동작을 동시에 시작하지 않아야 한다. 스캔은 기존 Planning 실행 프록시에서 양팔·집게를 한 작업 동안 예약한다. 일반 RViz Execute/Grasp Search의 FJT 요청은 예약 중 거절된다. 다만 ROS 전체의 보안 장벽은 아니며, 직접 모터 토픽/서비스를 보내거나 VR 모드로 전환하는 별도 프로그램까지 통제하지 않는다. 스캔 중 다른 운전 모드를 시작하지 않는다.

실물 camera hand-eye는 아직 명목 CAD다. 정밀 안착에 필요한 정확도 검증과 처음부터 끝까지 자동 스캔하는 물리 실험은 남아 있다. 실물 준비 명령을 제공했다는 것을 실물 검증 완료로 해석해서는 안 된다.

### 7.4 이번 실행 결과 (2026-11-02)

| 검증 | 결과 | 해석 |
|---|---|---|
| 기능·회귀·ROS 메시지 기반 lifecycle 테스트 | **22 passed** | ROS lifecycle 테스트는 fake client이며 실제 goal을 보내지 않음 |
| HTTP API 통합 | 제출·동일 키 재조회·충돌 키 거절·미지원 물품 거절·동시 작업 거절·취소 통과 | simulation backend에서 수행 |
| 실제 검출기 + TSDF 저장 영상 재생 | 성공, **155,498개 표면 점** | 같은 위치에서 촬영한 기존 3프레임; 실제 다시점 성능 수치 아님 |
| 분리된 MoveIt(domain 175) 계획 | 최종 실행에서 오른팔 **3/8**, 왼팔 **0/8** 후보 성공 | virtual home, 기본 저울 scene 위치 사용. 실패가 영구적 도달 불가능의 증명은 아님 |
| 실물 motor owner | PID 1061992 유지, 기존 gravity feedforward HOLD 오류 유지 | 이번 턴에 이동·토크·리셋·실물 장면 갱신을 수행하지 않음 |

가상 MoveIt 계획 결과는 저장됐지만 종료 시 기존 컨테이너의 `move_group`/rclcpp 소멸 경로에서 segmentation fault가 관찰됐다. 이는 가상 그래프(domain 175)의 종료 문제로 분리 기록하며, clean shutdown 검증을 통과했다고 보고하지 않는다. 실물 graph(domain 73)는 재시작하지 않았다. 가상 API/저장 영상 실행은 MoveIt 프로세스를 시작하지 않으므로 해당 종료 경로를 사용하지 않는다.

실행 근거는 실제 작업공간의 `.runtime/object-tasks/verification.json`, `virtual-moveit-plans.json`, `virtual-moveit.log`와 각 job 폴더의 request/result/events/map 파일이다. 소스 리뷰에서 지적된 늦은 goal 수락, 취소 불확실성, 장면 반영 후 실패, worker 비정상 종료 상태를 처리하도록 수정했다. 모든 외부 ROS producer까지 강제하는 전역 예약은 이번 구현에 없으며 독점 사용 조건은 §7.3에 명시한다.

## 8. 재현 방법

[명령어 치트시트](commands-cheatsheet.md)의 물품 위치 갱신 절을 따른다. 단위 테스트:

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
PYTHONPATH=outputs/rebot-vr-moveit/src/rebot_vr_mock \
work/graspnet-spike/venv/bin/python -m pytest outputs/rebot-vr-moveit/tests/test_object_localization.py outputs/rebot-vr-moveit/tests/test_object_jobs.py outputs/rebot-vr-moveit/tests/test_object_map.py -q
```

새 배포에서 명령어를 등록할 때:

```bash
chmod +x /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/object_tasks.py
ln -s /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/object_tasks.py ~/.local/bin/rebot-objects
```

이미 링크가 있으면 덮어쓰지 말고 `readlink -f ~/.local/bin/rebot-objects`로 실행 소스를 확인한다. 검증 환경의 실행 의존성은 ROS Jazzy/MoveIt 2.12.4와 기존 graspnet-spike 가상환경(Open3D 0.20.0, NumPy, SciPy, OpenCV, pyrealsense2)이다. 이 기능을 위해 기존 LeRobot 환경을 재설치하지 않았다.

배포 저장소는 `rebot-b601-rs-setup/vr-moveit`, 실제 실행 소스는 `outputs/rebot-vr-moveit`이다. 실행 경로에 복사한 scoped 변경만 반영되며 motor/VR 프로세스를 재시작하지 않는다. worktree에서 실행할 때는 `REBOT_WORK_DIR=/home/jin/Documents/Codex/2026-10-08/w/work`를 지정한다.

## 참고문헌

[1] M. Lauri, J. Pajarinen, J. Peters, S. Frintrop, “Multi-Sensor Next-Best-View Planning as Matroid-Constrained Submodular Maximization,” IEEE Robotics and Automation Letters, 2020. DOI: 10.1109/LRA.2020.3007445. [논문](https://arxiv.org/abs/2007.02084), [저자 설명 및 알고리즘](https://laurimi.github.io/research/2020/07/04/multirobot-nbv.html).

[2] A. Hornung et al., “OctoMap: An Efficient Probabilistic 3D Mapping Framework Based on Octrees,” Autonomous Robots, 2013. DOI: 10.1007/s10514-012-9321-0. [저자 원문](https://www.arminhornung.de/Research/pub/hornung13auro.pdf), [공식 구현](https://github.com/OctoMap/octomap).

[3] Open3D, “RGBD integration,” 공식 문서. [워크플로우](https://www.open3d.org/docs/release/tutorial/pipelines/rgbd_integration.html). 이번 실행 환경 Open3D 0.20.0; 링크 문서의 버전은 0.19.0이며 실제 API 동작을 테스트로 확인.

[4] K. M. Jatavallabhula et al., “ConceptFusion: Open-set Multimodal 3D Mapping,” RSS, 2023. [논문](https://arxiv.org/abs/2302.07241), [프로젝트](https://concept-fusion.github.io/), [공식 구현](https://github.com/concept-fusion/concept-fusion).

[5] L. Schmid et al., “Dynablox: Real-time Detection of Diverse Dynamic Objects in Complex Environments,” IEEE RA-L 8(10), 6259–6266, 2023. DOI: 10.1109/LRA.2023.3305239. [논문](https://arxiv.org/abs/2304.10049), [공식 구현](https://github.com/ethz-asl/dynablox). 공개 구현은 Ubuntu 20.04/ROS Noetic 기반으로 소개되므로 Jazzy에 그대로 동작한다고 가정하지 않음.

[6] J. Yang, J. Rebello, S. L. Waslander, “Next-Best-View Selection for Robot Eye-in-Hand Calibration,” 2023. [원문](https://arxiv.org/abs/2303.06766).

[7] NVIDIA, nvblox. [공식 구현](https://github.com/nvidia-isaac/nvblox), [연구 논문](https://arxiv.org/abs/2311.00626).

[8] MoveIt, “Planning Scene Monitor.” [공식 구조 및 OctoMap updater 설명](https://moveit.picknik.ai/main/doc/concepts/planning_scene_monitor.html).


## 8. 실물 실행 준비 보완 (2026-11-03)

![물품 위치 갱신 실행 계통도](assets/object-localization-workflow.svg)

### 8.1 MIT 유지 목표와 실측 기하의 분리

기존 실물 실행 프록시는 궤적의 첫 점이 `/hardware/accepted_targets`의 현재 유지 목표와 1e-4 rad 이내로 일치해야 수락한다. 이는 자중으로 처진 실측각을 새 MIT 목표로 보내 지지력이 순간 바뀌는 일을 피하기 위한 기존 동작이다. 새 scanner의 초기 구현은 실측각을 계획 시작점에 넣었으므로 실제로는 프록시가 거절할 수 있었다.

수정 후 팔 12개 관절의 계획 시작점은 유지 목표, 두 집게의 URDF 기하는 실측 finger joint를 사용한다. accepted_targets의 `gripper_motor`는 두 finger joint와 다른 필드이므로 직접 대체하지 않는다. 카메라 pose와 RGB-D의 세계 좌표 변환은 계속 **실측 관절 FK**를 쓴다. 모터 gain, 토크 ON/OFF, 중력보상, 보간 방식은 변경하지 않았다.

### 8.2 한 스캔 작업의 실행 예약

`object_lease.py`와 기존 `planning_execution.py`의 `/planning/scan_lease/{request,status}`가 양팔/집게 FJT 입구를 예약한다. scanner가 claim → 0.5초 주기 renew → 종료 시 release한다. 이미 이동/집게 실행 중이면 claim을 거절한다. 예약 token은 FJT header에 전달되며 일반 Execute 요청은 예약 중 거절한다. 5초 넘게 갱신되지 않으면 해당 스캔 궤적을 기존 cancel 경로로 종료하고 마지막 지지 목표를 유지한다. 토크 OFF나 전체 오류 reset은 호출하지 않는다. 만료된 예약은 새로운 주인에게 자동 양도하지 않는다.

Goal 수락/취소 결과가 불확실하면 `outcome_uncertain`과 `motion_outcome_uncertain:true`를 반환하고 interlock을 남긴다. `updated`는 별도로 장면 반영 상태(false/true/null)를 나타낸다. 취소 요청을 보냈다는 이유로 취소 완료라고 보고하지 않는다. 장면 적용 callback은 해당 revision의 request ID를 보관하므로 뒤의 요청 ID와 섞이지 않는다.

### 8.3 실제 계획을 사용하는 가상 통합 실험

ROS domain 175는 기존 실물 domain 73과 분리했다. 실제 동일 모델/OMPL로 경로를 계산하고 계획된 관절점을 가상 joint state에 적용했다. 도달점의 FK로 D405 명목 optical frame을 구하고, 저울 CAD와 테이블을 Open3D ray casting하여 640×480 RGB-D를 생성했다. 실제 `detect_scale`과 TSDF, 실제 MoveIt ApplyPlanningScene/GetPlanningScene으로 검출/융합/충돌체 갱신을 검증했다. 이전의 같은 저장 영상 반복 재생과 구분된다.

초기 저울 prior는 (0.700, ±0.270) m, 실제 가상 저울은 (0.685, ±0.260) m로 옮겼다. 카메라 intrinsics는 명시적인 합성 pinhole이며 실제 D405 교정값이 아니다. 각 시점의 정지 3프레임은 결정론적 렌더라 동일하지만 **시점 사이 RGB-D는 서로 다르다**. 조명/깊이 잡음과 모터 동역학은 모사하지 않는다. 실행 시간도 실제 궤적의 벽시계 시간이 아니라 순서대로 관절점을 재생한 것이다.

| 조건 | 선택된 팔/시점 | 경로 점 수 | 최종 위치 오차 | TSDF 점 수 |
|---|---|---:|---:|---:|
| 테이블 오른쪽 저울 | 오른팔 view 3 → 0 | 77 → 38 | 1.84 mm | 69,439 |
| 테이블 왼쪽 저울 | 왼팔 view 2 → 0 | 78 → 43 | 2.76 mm | 72,188 |

이 오차는 합성 장면 정답과 비교한 값이며 실물 정확도나 hand-eye 교정 완료를 의미하지 않는다. 각 실험에서 CAD object와 MoveIt collision object의 갱신 pose도 일치했다. 실제 ROS 왕복으로 예약 claim/중복 거절/잘못된 release 거절/정상 release를 추가 확인했다. 실제 팔에는 목표를 보내지 않았다.

### 8.4 준비 상태와 실행 절차

`rebot-objects ready --software-only`는 파일·Python/ROS 메시지 import·카메라 및 Open3D 의존성을 확인한다. `rebot-objects ready`는 여기에 실제 상태 파일과 ROS graph를 읽어 모터 healthy/idle, planner, scale scene, 양팔 FJT와 새 예약 endpoint를 확인한다. 둘 모두 모터나 카메라를 작동하지 않으며 실패 시 종료 코드 1이다.

이번 확인은 `software_ready:true`, `ready_for_scan:false`다. 기존 실물 세션의 `left: Stale gravity feedforward; retain last torque and HOLD`와 아직 새 코드를 로드하지 않은 Planning proxy가 원인이다. 사용자의 이번 턴 무동작 조건에 따라 기존 세션을 재시작/리셋하지 않았다. 다음 실물 세션에서 기존 절차로 Planning을 정상 준비하고 새 proxy를 로드한 뒤 `ready_for_scan:true`를 확인해야 한다. 현재 세션에서 곧바로 이동 가능하다는 뜻은 아니다.

지원 범위는 `scale_01`의 위치 갱신이다. 프린터 인식기/모델, 전체 방 SLAM, 미등록 물체 충돌회피, hand-eye 교정, 실물 다중 시점 end-to-end 검증, AX4LAB 앱 전체 배포는 완료 항목이 아니다.

### 8.5 가상 재현

설치 작업공간에서 다음과 같이 분리 실행한다. `/workspace`는 실제 설치 작업공간의 컨테이너 bind 경로이며 domain은 반드시 175다. 기존 physical planning 컨테이너를 정지하지 않는다.

```bash
# 터미널 1: 실행 controller 없는 가상 MoveIt graph
# 종료는 이 가상 launch만 Ctrl-C. 실물 RViz/컨테이너 종료 명령이 아님.
docker exec -it -e ROS_DOMAIN_ID=175 -e ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
  rebot-planning bash -c 'source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; ros2 launch /workspace/tools/object_scan_virtual.launch.py'

# 터미널 2: 실제 MoveIt 계획 → 가상 관절 → 서로 다른 RGB-D → 장면 갱신
cd /home/jin/Documents/Codex/2026-10-08/w
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=175 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONPATH="$PWD/work/grasp-search-ros/root/opt/ros/jazzy/lib/python3.12/site-packages:$PWD/outputs/rebot-vr-moveit/src/rebot_vr_mock:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="$PWD/work/grasp-search-ros/root/opt/ros/jazzy/lib:${LD_LIBRARY_PATH:-}"
/usr/bin/python3 outputs/rebot-vr-moveit/tools/object_scan_virtual_run.py \
  --region right --output /tmp/rebot-object-virtual-right
# 반대쪽 물품: --region left와 다른 새 output 디렉터리 사용.
```

output은 새 디렉터리로 실행한다. 각 capture의 RGB-D, intrinsics, FK, 검출 결과 및 result.json이 근거다. 실물 API의 기본 software path는 설치 작업공간, 배포 저장소, worktree 모두 상위의 실제 `work/`를 찾아 쓰며 별도 배치는 `REBOT_WORK_DIR`로 지정한다.


### 8.6 테스트 및 남은 운영 제한

관련 기능·회귀 테스트 **41 passed**: 후보/fallback, API/idempotency, map/TSDF, 실물 메시지 필드의 유지 목표와 finger 분리, 예약/취소 불확실 결과, scene request ID, AX4LAB registry 계약을 포함한다. 실제 ROS domain 175 예약 왕복과 AX4LAB adapter→로컬 HTTP→가상 작업도 통과했다. 기존 모터 프로세스 PID 1061992와 물리 domain 73은 유지했다.

가상 graph 종료에서는 설치된 MoveIt 2.12.4의 `TrajectoryExecutionManager`→rclcpp callback-group 소멸 경로 segmentation fault가 다시 나타났다. 가상 Python scale scene은 정상 종료했다. 별도 가상 planning proxy의 기존 종료 코드도 rclpy context 종료 후 최종 publish에서 예외를 냈다. 동작 중 스캔 결과와 구분하며, 이 턴에서 공용 MoveIt 라이브러리나 기존 물리 종료 정책을 교체하지 않았다. 두 현상은 로그에 남겼고 clean shutdown 검증 통과로 기록하지 않는다.


## 9. 첫 실물 시도 (2026-11-03)

사용자의 지지/이동 공간 확인 후 기존 CLI로 양팔 OFF → 실제 stopped 확인 및 오류 리셋 → 현재 자세 ON을 수행했다. 기존 `Stale gravity feedforward` 오류가 해제됐고 중력보상·양팔 feedback·새 scan reservation endpoint가 준비됐다. 모터 게인/보간/토크 정책은 변경하지 않았다.

첫 작업 `bcf3f7af6fb24b21b1ded9c3852d13b4`는 오른팔 첫 관측 위치까지 도달했으나 action 성공 응답 직후의 상태 파일에 tracking=true가 잠시 남아 촬영 전에 종료됐다. 이제 정상 tracking 전환만 최대 4초 내에서 기다리고, 연속 0.4초의 안정된 실측값을 확인한다. 실제 fault/HOLD/disabled/stale feedback은 기다림으로 무시하지 않는다. 이 회귀는 실패 테스트 후 수정 및 통과로 검증했다.

두 번째 작업 `8042008683ad40dc9f534eb71a656b5d`는 이동과 정지 확인을 통과했으나 오른팔 D405 `262422272015`가 USB에서 없어 `No device connected`로 촬영이 실패했다. 당시 RealSense SDK에서 왼팔 `262622274935` 한 대만 확인됐다. 이후 후보 생성/계획/실행 직전에 SDK의 `camera_info.serial_number`로 등록 카메라 존재를 확인하도록 보완했다. 실제 USB descriptor에는 `262723071369`가 표시되어 SDK 시리얼과 달랐으므로 sysfs 시리얼 비교는 제거했다. SDK 열거는 별도 스레드의 제한 시간 있는 subprocess에서 수행하며, 기다리는 동안 ROS 피드백 수신과 예약 heartbeat를 계속 처리한다. 연결되지 않은 팔은 스캔 후보에서 제외한다. 이 검사는 존재 확인이며 실제 스트림이 정상임을 보장하지 않는다.

관련 회귀 **44 passed**. 두 작업 모두 장면 위치는 갱신되지 않았고, 예약은 정상 해제됐으며 모터 오류·추가 토크 해제는 없었다. 아직 실물 RGB-D 두 시점 촬영·융합·장면 갱신 완료로 기록하지 않는다.


추가 실물 점검에서 왼팔 D405는 실제 RGB-D 촬영에 성공했다(`work/object-camera-check-20261103/left/`, 유효 깊이점 83,889개). SDK 열거와 카메라 pipeline 시작을 동시에 실행한 진단은 `failed to set power state`를 발생시켰으므로, 실제 작업에서는 조회와 촬영을 순차 실행한다. SDK 조회 중 ROS callback 정지를 막은 회귀까지 포함해 관련 테스트 **45 passed**다.

최종 무동작 계획 작업 `6a0f811083ff42e7b7053858663f3baf`는 연결된 왼팔의 4개 위치 × 2개 roll 후보를 평가했으나 모두 `GOAL_STATE_INVALID`로 거절됐다. 시작 자세 bounds/collision 검사는 통과했고 목표에 유효한 상태를 찾지 못했다. 이는 현재 후보 8개의 결과이며 왼팔이 가능한 모든 시점에 도달 불가능하다는 증명은 아니다. 이 작업은 `unreachable`, `updated:false`, 예약 정상 해제로 종료됐다. 오른팔 카메라를 SDK에서 다시 인식시키기 전에는 오른팔 관측을 재실행하지 않는다. 최종 확인 시 양팔은 enabled=true, fault 없음, gravity_ready=true, tracking=false이며 추가 토크 OFF는 보내지 않았다.


### 9.1 양쪽 카메라 재연결 후 실물 관측과 검출 수정

작업 `cb232a354b5745ca9de30c989bfe8a2f`에서 양쪽 SDK 시리얼을 확인하고 오른팔을 view 3, view 2로 이동하여 실제 RGB-D 6장을 얻었다. 파란 fascia의 픽셀 중앙값은 LCD 구멍, 반사 및 깊이 유효점 분포에 따라 치우쳐, 같은 물체가 약 −9.53°~+8.41°로 추정됐다. 기존 5° 반복성 기준이 이를 거절해 장면은 갱신되지 않았다. 세 번째 view 0 이동은 S1 최종 오차 1.197°로 기존 허용치 1°를 넘어 실패했다. 마지막 MIT 목표와 토크는 유지됐으며 예약은 해제됐다.

`src/rebot_vr_mock/rebot_vr_mock/scale_detection.py`의 패널 중심을 기존 PCA 축에서 2~98 percentile 외곽 범위 중점으로 변경했다. 파란 픽셀 밀도에 의존하던 중앙값 대신 기하학적 fascia 중심을 이용한다. 반사/가림이 외곽까지 훼손되면 여전히 실패할 수 있으며, 기존 metric 판정과 반복성 임계치는 유지했다. LCD 때문에 한쪽 파란 픽셀이 부족한 합성 사례로 기존 약 17° 오차를 재현한 실패 테스트를 먼저 작성하고 수정 후 2° 이내를 검증했다.

위 실물 6장의 오프라인 재처리에서는 최대 위치 평균편차 4.33 mm, yaw 평균편차 2.81°로 기존 기준을 통과했다(`detector-replay-check.json`). 이는 반복성 수치이며 절대 위치 정확도/hand-eye 교정 결과가 아니다. 이전 촬영을 재처리해 실제 장면에 게시하지 않았고, 새 실물 스캔으로 최종 갱신을 검증한다. 관련 테스트 **46 passed**. 모터 게인·속도·보간·토크·1° 도달 허용치는 변경하지 않았다.


수정 적용 후 새 실물 작업 `e24d9aaee2de4d6b95369ca4a4fc40df`는 오른팔 view 2 이동을 선택했으나 S1 오차 −1.282°로 촬영 전에 실패했다. 종료 후 약 1분 뒤 신선한 `/hardware/accepted_targets`(age 약 31 ms)와 실측을 비교해도 S1 −1.285°가 남아 있었다. 단순 메시지 지연이나 2초 정지 대기 부족으로 단정할 수 없고, 현재 유지 목표에 대한 실물 정상상태 오차가 남는 상황이다. 원인별 MIT/마찰/하중 검증 없이 게인을 변경하거나 1° 기준을 완화하지 않았다. 결과는 `updated:false`, `motion_outcome_uncertain:false`, `reservation_released:true`다. 양팔 enabled/중력보상은 유지되고 fault 및 tracking은 없다. 자동 다중 시점 갱신의 실물 end-to-end 성공은 아직 검증되지 않았다.


사용자의 재실행 요청으로 동일 설정 작업 `3c6c6fb7bda44c56a9a0e475abdf33ba`를 수행했다. 오른팔 view 3 이동과 정지 확인, 새 RGB-D 3장 촬영 및 검출 일치 검사를 통과하여 `observed`가 기록됐다. 이후 view 2 이동에서 S1 −1.090°가 기존 1° 허용치를 넘어 중단됐다(나머지 관절 최대 절대 오차 0.235°). 장면은 갱신되지 않았고 예약은 해제됐다. 이 재시도에서는 코드·게인·허용치를 변경하지 않았으며 양팔 토크와 마지막 MIT 목표를 유지했다.


### 9.2 스캔 대기와 도달 판정의 시간 분리

작업 `3c6c6fb7bda44c56a9a0e475abdf33ba`의 로그를 시간 순으로 비교했다. 최초 SDK 확인 후 후보 평가에는 44.29초, 첫 `observed` 후 다음 후보 선택에는 32.87초가 소요됐다. `plan()`이 후보마다 새 RealSense 프로세스/SDK context를 열어 평균 약 2.1초의 연결 조회를 반복하고 있었다. 후보 생성 시 연결 필터와 실행 직전 재확인을 유지하면서 후보별 중복 조회만 제거했다. 모터/ROS 제어 경로는 바꾸지 않았다. 무동작 계획 `9c5ac13ec4a043a6b4f1b82fd9905135`에서는 전체 16개 후보 평가가 SDK 확인 후 9.80초에 끝났고 4개 유효 후보를 얻었다(전체 작업 12.27초). 같은 카메라 구성의 단일 재계획 비교이며 통계적 성능 보증은 아니다. 관련 테스트 **48 passed**, 실행 직전 카메라 분리 거절도 유지된다.

실패한 두 번째 이동은 가상 JTC goal 수락 1793697458.051초 → 완료 1793697463.038초 → 물리 proxy 실패 1793697465.070초 순서였다. 즉 가상 궤적 완료 후 약 2.032초에 기존 도달 검사 timeout이 발생했다. 실측 마지막 목표 적용 시점부터 시간을 재는 구조는 아니며, 이 부분의 충분성은 동작 중 시간별 목표/실측 trace로 별도 검증해야 한다. 한편 정지 이후 5초간 읽기 전용 측정 457개에서 S1 오차는 −1.110~−1.083°, 목표/실측 message age는 최대 약 33.2/31.2 ms였다. 따라서 장시간 후보 평가 대기와 남아 있는 S1 오차를 같은 원인으로 단정하지 않는다. 이번 점검에서는 실제 팔을 이동시키지 않았고 1° 허용치·2초 정착 시간·게인·토크 정책을 변경하지 않았다.


### 9.3 동작 중 시간 측정과 기존 시편 스캔 비교

작업 `c116bb0599444561b23a0eaa2985f2d2`에서 첫 오른팔 view 3 이동·RGB-D 3장·일치 검사는 통과했다. 후보별 SDK 조회 제거 후 첫 관측에서 다음 선택까지 대기는 32.87초에서 7.66초로 줄었다. 두 번째 view 2는 S1 −1.452°로 실패했다. 읽기 전용 ROS trace(`work/object-timing-20261103-retry/analysis.json`)에서는 가상 JTC 완료 72.05 ms 뒤 최종 6관절 목표가 hardware accepted targets에 도달했고, 그 뒤 약 1.935초에 물리 도달 검사가 실패했다. S1 오차는 완료 후 2초 −1.456°, 10초 −1.427°, 20초 −1.413°였다. 이 실행의 실패를 단순 전송 지연이나 2초 대기 부족으로 설명할 수 없다. 최종 목표/토크는 유지됐고 fault는 없으며 장면은 갱신되지 않았다.

기존 `tools/grasp_search.py`의 성공 기록 `20261031-043518-1413cc`와 새 `tools/object_scan_worker.py`를 비교했다.

| 항목 | 기존 시편 스캔 | 새 물품 위치 갱신 |
|---|---|---|
| 관측 후보 | 왼팔, 시점당 최대 24개 높이/roll 후보 | 양팔 평가, 팔마다 4시점 × 2 roll |
| 카메라 높이 | 테이블 기준 0.20/0.25/0.30 m | 현재 scale prior 기준 약 0.41/0.45 m |
| 계획 요청 | OMPL, 4초·2회 | OMPL, 1초·1회 |
| 실행 진입 | MoveGroup action `/move_action` | 계획 서비스 후 physical FJT 직접 요청 |
| 실제 모터 경로 | 공통 physical planning proxy → JTC → hardware sink | 동일 |
| 현재 물리 도달 판정 | 1°·2초 | 동일 |
| 촬영/완료 조건 | 시점당 1프레임, 기존 성공 예는 1회 스캔 후 pick | 시점당 3프레임, 서로 다른 2시점 일치 후 융합/갱신 |

기존 성공 예는 테이블 중앙 부근의 왼팔 관측이고 현재 실패는 오른쪽 저울에 대한 오른팔 관측이므로 같은 자세의 대조 실험이 아니다. 카메라 촬영 유틸리티는 공통이지만, 새 기능은 기존 스캔의 관측 자세 생성/실행을 그대로 재사용하지 않았다.

같은 현재 시작 상태와 실패 관측 목표에 대해 두 요청을 **계획만** 수행했다(`work/object-scan-path-comparison/results.json`, `no_execution:true`). 양쪽 모두 MoveIt code 1이었고 시작 관절값도 같았다. 최종 관절 해와 경로 시간은 달랐으나, OMPL/IK의 표본 선택 및 목표 허용 영역이 있으므로 단일 결과로 API 차이가 실물 오차의 원인이라고 단정하지 않는다. 기존 방식이 같은 오른팔 자세에서 실제 성공하는지도 아직 확인하지 않았다. 이번 비교에서는 추가 실물 이동, 게인·1° 허용치·토크 정책 변경을 하지 않았다.


### 9.4 2번 모터 오류와 오류 후 유지 목표 재설정 결함 (2026-11-03)

18:34:57 KST에 기존 모터 owner(PID 1061992)가 `right: motor 2 fault 18`을 기록했다. 이는 type-2 feedback의 6-bit fault 필드 `0x12`(CAN ID bit17 과전류, bit20 스톨/과부하)다. 이후 상태 조회에서는 양쪽 SocketCAN ENOBUFS, raw feedback 없음, 오른팔 2/4/5 및 왼팔 4/5의 소프트웨어 격리가 확인됐다. 초기 오류 이후 사건 순서를 모두 저장한 CAN trace가 없으므로 추가 격리의 원인과 최초 처짐의 기계/전기적 원인을 확정하지 않는다. `work/rs-observer/incidents/20261103-183457-motor2/`에 읽기 전용 로그·상태·CAN counter 스냅샷을 보관했다. 사용자는 이후 팔을 홈으로 옮겼다고 알렸다. 이 진단에서는 이동/토크 OFF/리셋을 보내지 않았다.

[RS06 공식 매뉴얼](https://files.seeedstudio.com/products/RobStride/Product%20Literature/RS06/RS06User%20Manual251112.pdf)의 과부하 시험표는 11 N·m 정격, 17 N·m 200초, 20 N·m 36초, 25 N·m 18초, 30 N·m 8초, 36 N·m 4초다(주변 25°C, 24 rpm, 권선 제한 135°C). 이 표를 정지 HOLD의 펌웨어 차단 임계값이나 현재 설치 펌웨어의 몇 A/몇 초 조건으로 대체해서는 안 된다. 사고 직전 전류·온도 연속 기록 및 설치 펌웨어별 차단 임계값이 없으므로 '10분 유지로 누적 과부하 확정'이라고 결론 내리지 않는다.

별도 소프트웨어 결함을 재현했다. `hardware_hold.py:HoldSession.check_status()`가 단일 MotorFault를 받으면 `stop()`을 호출하고, 다음 tick의 `hold_pending` 분기에서 같은 팔 전체 목표를 실측 위치로 바꿨다. 이는 정상 관절의 하중을 지지하던 위치 오차(P항)를 지워 지지력을 바꿀 수 있다. MotorFault 경로에서는 오류 모터만 격리하고 정상 관절의 기존 위치 목표·게인·feedforward를 유지하며 목표 속도만 0으로 둔다. 일반 사용자의 명시적 stop 동작과 모터 보호 기능/게인/허용치/실제 토크 ON/OFF는 바꾸지 않았다. 이 수정은 오류 이후의 지지 목표 보존이며 최초 모터 오류나 처짐의 원인 해결을 입증하지 않는다.

가상 모터 회귀 `test_motor_fault_preserves_loaded_targets_of_healthy_joints`에서 기존 코드가 목표를 0.20→0.17 rad로 바꾸는 실패를 재현했고 수정 후 통과했다. `test_hardware_hold.py` 28개 통과. 관련 6파일 검증은 65개 통과/1개 실패: `test_gravity_changes_only_feedforward_then_freezes_on_source_loss`가 기존 planning S2 Kd 15를 기본 GAINS Kd 10과 비교하는 불일치다. 이번 수정에서 게인을 바꾸지 않았으며 전체 테스트 통과로 보고하지 않는다.

수정 파일은 개발 worktree, 실제 실행 소스, 배포 저장소에 동기화했다. **현재 실행 중 모터 프로세스는 재시작하지 않아 이 수정이 아직 로드되지 않았다.** 자동 복구/재시작 없이 검증된 지지 상태에서 별도 복구가 필요하다. 기존 시편 스캔을 공통화하는 작업은 이 사고 진단 때문에 아직 구현 완료되지 않았다.


### 오류 후 지지 목표 보존 수정의 런타임 적용 (2026-11-03 18:48 KST)

사용자의 적용 요청으로 모터 owner만 SIGINT 정상 종료 후 동일 인수/ROS domain 73으로 다시 시작했다(PID 1061992 → 3646926). 종료 전 양팔 tracking=false, 목표 속도 0을 확인했다. 기존 종료 경로는 disable/clear/zero 명령 없이 CAN transport를 닫는다. RViz·MoveIt 컨테이너와 planning proxy는 재시작하지 않았다. `--manual-enable`과 저장된 `right: motor 2 fault 18` 잠금을 유지했으며 자동 enable/reset/torque OFF/trajectory를 요청하지 않았다.

새 프로세스의 신선한 상태 파일과 단일 owner를 확인했고, 실행/배포/worktree의 수정 `hardware_hold.py` SHA-256은 모두 `e0c906f10373ddcb21c015ec66547f17fb8dd64a63689ffc7b8852723e30bea3`이다. 실제 실행 소스에서 회귀 테스트 28개를 다시 통과했다. 적용 기록은 `work/rs-observer/incidents/20261103-183457-motor2/apply/`에 보관했다. 이 기록은 앞선 '아직 로드되지 않았다' 시점 이후의 적용 결과다.

수정 코드 로드는 완료됐지만 CAN ENOBUFS 및 실측 없음은 계속된다. 새 상태의 enabled=false는 새 프로세스에 활성 제어 session이 없다는 뜻이며, 실제 모터 토크 OFF를 확인한 값이 아니다. 실물 오류 복구·과부하 원인 규명·실물 회귀 동작은 수행하지 않았다.

### 9.5 기존 시편 스캔 경로의 공통화 (2026-11-03)

사용자가 승인한 수정은 기존 시편의 이동·정지·촬영 재사용이다. `tools/scan_motion.py`로 기존 `grasp_search.py`의 요청 생성, action 결과 감시, 새 idle 피드백 확인, 4초 한도/0.4초 안정화 및 `grasp_capture.py` 호출 구문을 분리했다. `grasp_search.py`는 이 공통 함수를 호출하며 기존 MoveGroup 계획+실행 동작을 유지한다. 공통 기하 생성기는 `src/rebot_vr_mock/rebot_vr_mock/grasp_search.py::observation_candidates_at`이다. 기존 120개 관측 변환을 수정 전 스냅샷과 비교하며 기존 순서를 보존한다.

`object_scan_worker.py`는 이전의 높은 4시점×2 roll 대신 같은 5시점·높이/roll 후보를 사용한다. 당시 구현은 팔/시점당 최대 24개를 순서대로 검사해 첫 유효 자세를 얻은 뒤, 그 결과끼리 양팔 이동량/새 표면 관측량을 비교했다. 이 전역 비교가 실물 지연의 원인으로 확인되어 아래 순차 탐색 복구에서 제거됐다. 이전 1초·1회 계획 요청은 기존 시편과 같은 4초·2회, 속도/가속도 0.15, 목표 구 5mm·회전 허용 0.05rad 요청으로 통일했다. 촬영은 공통 명령을 사용하지만 물품 위치 갱신의 시점당 3프레임 반복성 검사는 유지한다.

예약된 새 스캔은 MoveGroup의 `plan_only` 결과를 MoveIt `/execute_trajectory`에 넘긴다. 직접 physical FJT 전송은 제거했다. 기존 시편의 단일 MoveGroup 요청과 완전히 같은 API 호출 순서는 아니다. 차이는 기존 scan lease를 `RobotTrajectory.joint_trajectory.header.frame_id`에 유지하기 위해 계획/실행을 분리한다는 점이다. 물리 시작점은 계속 retained command이며 측정값으로 덮어쓰지 않는다. MoveIt이 실제 제어기에 전달한 결과를 성공/실패로 처리하고, 실패를 촬영 성공으로 간주하지 않는다.

MoveIt 2.12.4의 [TrajectoryExecutionManager](https://github.com/moveit/moveit2/blob/2.12.4/moveit_ros/planning/trajectory_execution_manager/src/trajectory_execution_manager.cpp)는 관절별 궤적 분배 시 header를 복사한다. [FollowJointTrajectoryControllerHandle](https://github.com/moveit/moveit2/blob/2.12.4/moveit_plugins/moveit_simple_controller_manager/src/follow_joint_trajectory_controller_handle.cpp)은 이를 FJT에 전달한다. 별도 ROS domain 176에서 실제 MoveIt과 가짜 제어기만 사용해 양팔 성공, 제어기 abort, 잘못된 예약 token 거절, 실행 취소가 전달되는 것을 확인했다. 결과는 `work/scan-reuse-20261103/transport-results.json`에 있다. 실물 모터에는 이 실험 목표를 보내지 않았다.

관련 회귀 76개가 통과했다. 전체 tests 실행은 변경하지 않은 `test_gravity_model.py`의 ROS Pinocchio import에서 segmentation fault가 나 완료되지 않았다. 해당 파일 제외 후 수집은 `test_haptic_relay.py`에서 이 테스트 환경의 `websockets` 미설치로 중단됐다. 이를 전체 테스트 통과로 보고하지 않으며, 이번 변경에서 환경 패키지나 모터 코드를 수정하지 않는다.

실물 계획 전 상태 조회에서 오른팔 motor 2 fault 18, 양쪽 CAN `No buffer space available`, gravity_ready=false/HOLD 상태가 확인돼 계획 전에 중단됐다. 이번 수정 턴에는 실물 이동, 오류 리셋, 토크 OFF, 모터 제어기 재시작을 실행하지 않았다. 따라서 이 변경 후 실물 다중 시점 스캔 성공은 아직 미검증이다.

운영 절차: 실물 테스트 이후 추가 코드 수정/장시간 디버깅이 필요하면 먼저 정상 홈 복귀를 수행하고 실측 복귀를 확인한 뒤 수정한다(사용자 지시). 오류로 홈 복귀가 불가능하면 해당 상태를 먼저 알리고 복구/지지 절차를 따른다. 이 절차를 이유로 고장 상태에서 홈을 강제로 보내거나 자동 토크 OFF를 하지 않는다. 자동 홈 동작을 프로그램에 새로 삽입한 것은 아니다.

공통화 후 별도 domain 175의 실제 MoveIt/OMPL + CAD ray casting 가상 실험에서 오른팔 view 1 → view 2(카메라 높이 0.25 m)를 선택했다. 두 시점 RGB-D → 기존 검출기 → TSDF → MoveIt 저울 충돌체 갱신이 성공했다. 최종 합성 정답 대비 위치 차이는 0.281 mm이며 잡음 없는 CAD 가상 실험 수치로 실물 정확도를 의미하지 않는다. 경로는 66/47점이고 실제 모터 동역학은 모사하지 않았다. 기록은 `work/scan-reuse-20261103/virtual-right-ready/result.json`이다. 가상 graph 준비 전에 보낸 첫 실험은 prior scene 응답 시간 초과였으며, planner 준비를 확인한 뒤 재실행한 결과다.

독립 코드 검토에서도 중요한 결함은 발견되지 않았다. 수정 후 기존 시편 실행 테스트를 포함한 관련 76개 회귀가 통과했고, 가상 전체 흐름과 실제 MoveIt의 가짜 제어기 전송 검증을 구분해서 기록했다. 정상 홈 복귀 후 수정한다는 운영 지시도 위에 반영했다. 실물과 별도의 검증용 graph만 종료하며 실물 RViz/MoveIt은 재시작하지 않는다.


### 9.6 2026-11-03 실물 재시도: 전원 복구 후 출발 HOLD 목표의 충돌 검사 차단

사용자가 본체 전원이 꺼져 있었다고 확인하고 전원을 켠 후 양팔 위치 피드백이 복구됐다. 기존 `rebot-planning reset-errors --arm both`의 실제 정지 상태 조회를 통과해 오류를 지웠고, 현재 자세에서 양팔 HOLD 및 중력보상을 재개했다. 새 실측 범위를 반영하기 위해 기존 lifecycle이 MoveIt 모델을 갱신했다. 토크 OFF, 모터 영점 변경, 게인 변경은 하지 않았다.

실물 작업 `73b6d5e57da74c35b441137d500f26e7`은 양팔 후보의 계획 단계에서 차단되어 취소했다. ExecuteTrajectory까지 진행한 후보와 촬영은 없으며, 예약 해제 및 `updated:false`를 확인했다. 따라서 이번 공유 경로의 실물 다중 시점 촬영 성공은 여전히 미검증이다.

독립 ROS domain 177의 읽기 전용 MoveIt/FCL 검사에서 동일 모델의 (a) 실측 자세, (b) 유지 중인 HOLD 목표각, (c) 정확한 공식 영점을 비교했다. 실측 자세와 공식 영점은 자기 충돌이 없었다. HOLD 목표각에서는 `left_link2–left_link5` 0.6579 mm, `right_link2–right_link5` 1.9249 mm 겹침이 계산됐다. `HomeContactValidation`은 출발 상태의 알려진 접촉도 0.5 mm 이하여야 허용한다. 기존 `MeasuredStartBounds`가 지지 명령의 연속성을 위해 HOLD 목표를 계획 출발점으로 사용하므로, 관측 경로뿐 아니라 영점 복귀 계획도 거절된다. 초기의 ‘영점 자체 충돌’ 추정은 이 비교로 배제됐다.

HOLD 목표와 실측 사이의 차이는 이 샘플에서 최대 약 0.36°였다. 이것이 모델 겹침의 원인이지만, 그 차이가 발생한 물리적 이유까지 이번 검사로 확정한 것은 아니다. 목표를 단순히 실측으로 재설정하면 MIT 위치항이 달라지므로 수행하지 않았다. 0.5 mm 제한 완화, 충돌 검사 해제, 명령각을 실측각으로 덮어쓰기 역시 적용하지 않았다. 실물 재시도를 위해서는 지지 토크의 연속성을 유지하면서 실제 자세와 계획 출발 상태의 불일치를 해결해야 한다.

마지막 상태는 `enabled:true`, `gravity_ready:true`, 양팔 tracking=false, fault 및 feedback_errors 없음이다. 팔은 이번 스캔으로 이동하지 않은 출발 접힘 자세를 유지한다. 공식 영점 도착을 검증했다는 뜻은 아니다. 증거: `work/scan-reuse-20261103/physical-result.json`, 실행 작업공간 `.runtime/home-diagnostic/{actual,held,zero}-result.log`, 위 작업의 `events.jsonl` 및 `result.json`.


## 2026-11-03 순차 탐색 복구 기록

수정 전 실제 작업 `f20f6d30721d4985a2fdc7abe7e1f368`은 두 시점으로 저울 위치
갱신에 성공했지만 약 192초가 걸렸다. 후보 계획 124회(82.22초) 후 첫 이동,
다시 99회(62.07초) 후 두 번째 이동을 수행했다. 실제 이동은 합계 약 17초,
촬영·인식은 약 28.6초였다. 즉 주 지연은 카메라가 아니라 매번 전체 후보를
계획한 선택 루프였다.

이번 수정 범위는 `object_localization.py`의 순차 선택, `object_scan_worker.py`의
팔 검사 순서 및 불필요한 NBV 계산 제거, 이에 맞춘 가상 fixture와 회귀 검사다.
기존 시편 스캔 본체, 모터 제어, MIT 게인, 좌표계, HOLD/충돌 검증은 변경하지 않는다.
세 프레임 일관성 검사와 촬영 코드도 이번에는 유지한다. 실제 작업은 이미 양팔
홈 복귀를 확인한 뒤 수정했다.
검증: 순차 선택·공통 스캔·작업 예약·시작 전 검사·실행·홈 관련 회귀 44개,
기존 Open3D 환경의 가상 스캔·물품 지도·저울 인식 회귀 12개가 통과했다.
실제 MoveIt의 계획 전용 작업 `bacd8e6ccaa0434293b1532afd6b0164`는 5개 시점
모두 첫 후보에서 계획에 성공했다. 후보 계획 요청은 총 5회였고, 카메라 가용성
확인 후 마지막 계획 완료까지 약 4.35초였다(작업 시작부터 약 7.05초).
이 수치는 5시점 계획 미리보기이며, 이전 2시점 실물 실행 전체 시간과 직접 비교하지 않는다.
새 순차 정책으로 실제 이동·촬영하는 전체 시간은 아직 재측정하지 않았다.

실행 작업공간과 배포 저장소에 같은 소스를 반영했다. 기존 서버가 작업마다 새 worker를
실행하므로 다음 요청부터 적용되며, 실물 제어기나 RViz를 재시작하지 않았다.
계획 검사 후 `enabled:true`, `gravity_ready:true`, 양팔 tracking=false,
fault와 side_errors 없음, 작업 예약 해제를 확인했다. 모터 이동 및 토크 변경은 없었다.


## 2026-11-03 시편 점군 합치기 재사용

실물 작업 `74e69c95c9ea401089d0ea5c3c63a756`은 3개 시점에서 총 7프레임을
저장했다(첫 시점은 인식 실패로 1프레임, 나머지 두 시점은 각각 3프레임).
모든 이동은 성공했고, 첫 프레임에서는 그리퍼가 패널을 가렸다. 최종 6프레임 중
한 프레임의 yaw가 9.858°로 나머지 2.170–2.621°에서 벗어났다. 전체 평균 대비
최대 편차 6.257°가 기존 5° 기준을 넘어 갱신이 거절됐다. 작업은 약 75.94초에
종료됐고, 기존 저울 위치를 유지했다. 이후 양팔을 홈으로 복귀시킨 뒤 수정했다.

기존 시편 `tools/grasp_search.py::add_capture()`는 인식 성공 여부와 별개로
실측 카메라 변환을 적용해 `fuse_clouds()`를 호출한다. 저울 쪽은 일관성 검사
뒤에만 TSDF를 호출해서, 인식 실패 시 합쳐진 점군이 아예 남지 않는 차이가 있었다.

이번에는 `object_map.merge_capture_clouds()`가 같은 `fuse_clouds()`를 호출하게
하고, `Scanner.observe()`가 시점당 촬영을 마치면 인식 전에 전체 촬영을 합친다.
원본의 유효 깊이 mask와 실측 관절 FK + 명목 CAD 카메라 변환을 그대로 이용한다.
물품 mask가 아직 없으므로 이 내부 파일의 모든 유효 점은 기존 시편의 0.4mm
voxel로 유지한다. 배경을 포함한 내부 측정 점군이며 RViz에 전역 장애물로 게시하지 않는다.
다른 작업의 오래된 촬영은 합치지 않는다. `fusion-captures.json`에 원본 경로를 남기고
출력은 임시 파일을 거쳐 교체한다. 하위 프로세스를 기다리는 동안 기존 ROS callback과
예약 heartbeat 처리를 유지한다.

이 변경은 ICP나 점군 기반 물품 자세 추정기를 추가한 것이 아니다. 위치 갱신은
여전히 청색 패널/짐판 검출 및 기존 8mm·5° 일관성 검사를 사용하고, 통과한 경우의
물품 TSDF 및 장면 갱신 경로는 유지한다. 따라서 점군 합치기 성공과 위치 갱신 성공을
구분해야 한다. 모터 코드, 토크, 게인, 충돌 검사, 검출 허용치는 변경하지 않았다.

저장한 7프레임을 새 measured 경로로 오프라인 재처리해 **1,118,293개 컬러 점**의
통합 점군을 생성했다. 증거는 `work/scan-fusion-20261103/replay/{captures.json,world-cloud.npz}`다.
인식 실패 프레임도 누적되는지, 카메라 변환/깊이 mask가 적용되는지, 다음 시점에
기존 촬영이 유지되는지 포함한 관련 회귀 40개가 통과했다. 실제 로봇은 추가로 움직이지 않았다.

기존 Open3D 환경의 물품 지도·검출·가상 영상 회귀 14개도 통과했다. 독립 코드 검토에서 중요한 결함은 발견되지 않았다.


## 2026-11-03 합친 점군으로 최종 위치 추정

앞의 “시편 점군 합치기 재사용” 기록은 당시에는 합치기만 바꿨다는 이력이다. 현재 실행 경로는 §5의 **검출 초기화 → 실측 점군 정합 → TSDF → 장면 확인**으로 변경됐다. 기존 MoveIt 촬영 이동·정지 확인·MIT/토크·관절 매핑은 변경하지 않았다. 명령은 기존 `rebot-objects update scale_01 --views 2` 그대로다.

검증에는 새 실물 촬영 대신 저장 작업 `74e69c95c9ea401089d0ea5c3c63a756`을 썼다. 그 작업의 검출 각도 최대 편차는 6.257°로 기존 5° 기준을 넘었으나, 변경 후에는 검출값을 초기화에만 사용하므로 그 편차 자체로 중단되지 않는다.

| 저장 데이터 검증 | 결과 |
|---|---|
| 7프레임·3개의 서로 다른 촬영 자세 전체 | 15회 반복 수렴, fitness 0.6995, inlier RMSE 2.721mm, 정합 처리 약 1.70초 |
| 그중 첫 두 촬영 자세·4프레임 | 23회 수렴, fitness 0.7276, RMSE 2.465mm |
| 최종 자세로 같은 7프레임 TSDF 재구성 | 64,116개 표면 점 |
| 인식·융합·정합 회귀 | 31 passed |
| ROS 메시지/fake-client lifecycle·순차 탐색 회귀 | 36 passed; 실제 이동 goal 없음 |

최종 정합 XY는 (0.712730, −0.328676)m, yaw는 약 1.156°였다. **이 수치는 오프라인 계산 결과이며 실물 장면에 게시하지 않았다.** RMSE는 관측 점군과 기준 표면 사이 잔차이지 절대 위치 오차가 아니다. 기준 모델 자체가 이전 검출 자세와 명목 hand-eye 오차를 포함하므로 정밀 안착 전에는 별도의 절대 정확도 검증이 필요하다. 특히 이번 성공 데이터와 같은 방향의 관측이 중심이며 반대편·큰 이동·강한 가림에서의 물리 검증은 남아 있다.

독립 코드 검토에서 작은/큰 평면 조각 오승인과 초기 검출 실패 시 fallback 누락을 재현했다. 각각 source 입체성·범위 검사와 검출 실패 시점의 미완료 처리로 수정하고 실패→통과 테스트를 확인했다. 검출 실패 프레임도 `fusion-captures.json`과 최종 TSDF에 남는다. 진단 파일은 `work/cloud-registration-20261103/`에 있다.

### 저장 데이터로 재현 — 로봇 이동 없음

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
# 성공했던 촬영으로 기준 모델을 다시 만드는 경우. 실행 모델 대신 임시 파일로 출력.
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 work/graspnet-spike/venv/bin/python \
  outputs/rebot-vr-moveit/tools/object_reference.py \
  --result outputs/rebot-vr-moveit/.runtime/object-tasks/hardware/f20f6d30721d4985a2fdc7abe7e1f368/result.json \
  --output work/cloud-registration-20261103/reference-rebuilt.npz

# 이미 합친 점군을 읽어 최종 위치만 계산. 장면/모터에는 전송하지 않음.
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 work/graspnet-spike/venv/bin/python \
  outputs/rebot-vr-moveit/tools/object_register.py \
  --manifest work/scan-fusion-20261103/replay/captures.json \
  --cloud work/scan-fusion-20261103/replay/world-cloud.npz \
  --output work/cloud-registration-20261103/registration-replayed.json
```

NPZ 기준 파일의 SHA256은 `64319be5536944564d77ec8122d238356a11e950b835b05bcae22b419c82cb18`이다. 소스 원본 경로와 결과 hash는 `registration-reference.json`에 보존한다. 다른 PC에서는 원본 촬영 파일과 manifest 경로를 함께 옮겨야 재생할 수 있고, 실행 정합은 배포된 기준 NPZ만 읽으므로 원본 촬영 폴더가 없어도 동작한다.

### 정합 구현의 추가 참고문헌

[9] Open3D, “ICP registration,” 공식 문서. [대응점 반복 및 점대평면 목적함수](https://www.open3d.org/docs/release/tutorial/pipelines/icp_registration.html).

[10] Open3D, “Robust kernels,” 공식 문서. [이상치의 잔차 가중치와 robust loss](https://www.open3d.org/docs/release/tutorial/pipelines/robust_kernels.html). 여기서는 SciPy soft-L1을 사용하므로 튜토리얼과 동일한 커널/솔버 실행을 주장하지 않는다.

[11] SciPy, `scipy.optimize.least_squares`, 공식 API 문서. [경계 조건·Jacobian·soft_l1](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html).

[12] Open3D, “Distance Queries,” 공식 문서. [가상 CAD 표면의 최근접 점·법선 조회](https://www.open3d.org/docs/release/tutorial/geometry/distance_queries.html). 실물 기준 점군에는 SciPy KDTree를 사용한다.


### 실행 경로 반영 확인

실제 실행 작업공간과 배포 저장소의 해당 16개 파일을 동기화하고 내용 hash를 확인했다. 저울 scene consumer와 유휴 상태의 object API만 다시 불러왔다. `/scale/status`의 기존 pose·source·request ID는 그대로이고 새 `fused_cloud_model_icp_v1` 지원이 표시된다. motor owner PID 3744054와 RViz/MoveIt은 유지했으며 양팔 tracking=false, enabled=true, gravity_ready=true, fault 없음 상태를 확인했다. 실제 실행 작업공간에서 관련 67개 테스트도 다시 통과했다. 새 촬영·모터 목표·오프라인 추정 위치의 실물 게시를 수행하지 않았다. 근거는 `work/cloud-registration-20261103/runtime-verification.json`이다.


## 2026-11-03 새 점군 정합 방식의 실물 실행

실물 작업 `f41d39cb7f2e436e8b8228ce787818d1`에서 RGB-D 촬영부터 실측 기준 정합, TSDF 재구성, MoveIt/RViz 저울 pose 갱신까지 성공했다. 초기값을 찾지 못한 view 0의 3프레임도 보존했고, view 1에서 초기값을 얻은 뒤 view 2는 패널 검출 없이 점군으로 처리했다. 요청의 완료 시점 수는 2이고 총 촬영 데이터는 3시점·9프레임이다. 중복/과거 작업의 영상은 포함하지 않았다.

최종 X=0.713304m, Y=−0.329735m, yaw≈1.367°이며 fitness=0.70792, inlier RMSE=2.682mm, ICP 15회 수렴이다. RMSE는 기준 점군과의 잔차이며 절대 정확도의 측정값이 아니다. `/scale/status`의 source=`fused_cloud_model_registration`, request ID 및 pose가 실제 작업 결과와 일치하는 것을 확인했다. 원본·정합·장면 검증은 해당 작업 폴더의 `fusion-captures.json`, `cloud-registration.json`, `result.json`, `verified-scene.json`에 있다.

앞선 시도 `0547912aa18b4023af43fcb20ca3f35a`는 오른팔 S1 도달 오차 1.09°가 기존 1° 기준을 넘어 첫 이동에서 중단됐다. 재시도 `5b13664392cb489f9fab02280d05922b`에서는 9프레임까지 촬영했지만 초기 검출을 얻은 뒤에도 모든 시점에 검출을 요구해 불필요하게 view 3으로 진행했고, 그 이동에서 S1 1.128°로 중단됐다. 모터 오류나 토크 OFF는 없었다. 이후 기존 경로로 양팔을 홈에 복귀시키고 `Scanner.seed_available`을 추가했다. 최초 검출 전 fallback은 유지하며, 초기값 확보 후에는 패널이 보이지 않아도 점군 정합까지 진행한다. 실제/가상 scanner 모두 동일하게 적용했다. 실패→통과 회귀를 확인했고 관련 lifecycle/policy 테스트 38개가 통과했다. 도달 허용치·MIT gain·이동 제어 코드는 변경하지 않았다.

성공한 촬영을 마친 뒤 기존 MoveIt 복귀 경로로 양팔을 홈에 보냈다. 실측 최대 오차는 오른팔 0.913°, 왼팔 0.388°로 기존 1° 기준 안이다. 종료 시 모터 오류 없음, 양팔 tracking=false, 토크/HOLD 유지 상태를 확인했다. 스캔 API에 자동 홈 복귀 기능을 추가한 것은 아니며, 이 시험의 복귀는 기존 단발 복귀 도구로 수행했다.
