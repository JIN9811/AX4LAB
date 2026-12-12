# Seeed YOLO/OBB 집기 경로 — 2026-11-05 갱신

## 범위와 현재 결과

기존 GraspNet이 실제 시편을 집지 못했다는 사용자 확인 후, 공식 YOLO/OBB 경로로 교체했다. 검출·집기 자세 생성만 교체하며 MoveIt 계획/실행, 모터 소유 프로세스, MIT 게인, 토크, 접촉 확인은 기존 코드를 사용한다. 공식 `scripts/main.py`는 직접 모터에 연결하고 종료 시 그리퍼를 풀 수 있으므로 실행하지 않는다.

저장된 오른팔 D405 촬영 `20261104-151852-76258f/view-0`에서 YOLOE는 `red object` 1개를 검출했다. 검출 신뢰도 0.89698, 유효 시편 깊이 4,136점, 계산한 집기 폭 27.60mm, 중심 픽셀 (407, 206). world TCP 중심은 (0.61223, 0.02349, 0.02942)m다. 첫 모델 다운로드를 제외한 CPU 한 스레드 추론/로딩 시간은 약 2.06초였다. 신뢰도는 물체 검출 점수이며 실제 집기 성공 확률이 아니다.

초기 연결에서는 공식 카메라 시선 방향 자세가 pregrasp 계획(code 99999) 및 IK(code -31)에 실패했다. 위치와 회전을 교차 비교하면 **같은 YOLO 위치에 기존 도달 가능한 회전을 넣었을 때만 성공**했다. 공식 자세를 그대로 강제하는 것이 이 프레임의 실패 조건이었다. 실제 로봇이 절대 도달 불가능하다고 일반화한 결과는 아니다.

현재는 동일 검출점에서 OBB의 두 축을 대상으로 접근 자세를 탐색한다. 저장된 프레임에서는 긴 변 방향으로 집게를 닫고 수직에서 30° 기울인 후보 #24가 선택됐다. 필요 집기 폭은 점군에서 다시 계산한 33.61mm다. 실물과 분리한 ROS domain 175에서 **접근 → 닫힘 형상 검사 → 시편 부착 → Cartesian 50mm 상승 → 저울 운반·하강·후퇴 계획**이 통과했다. 실물 이동·집기 검증은 수행하지 않았다. CAD 기반 카메라 외부파라미터 X/Y/yaw와 실제 접촉은 여전히 실물 확인 대상이다.

## 공식 구현 및 변경 경계

- [Seeed 공식 RS visual grasping 문서](https://wiki.seeedstudio.com/rebot_arm_b601_rs_grasping_demo/): Method 1, Python SDK + YOLO/OBB.
- [공식 저장소](https://github.com/Seeed-Projects/reBot-DevArm-Grasp/tree/52714f61297f39a7b9f0d40b0a422e38362b800e), 고정 commit `52714f61297f39a7b9f0d40b0a422e38362b800e`.
- 직접 호출: `utils/yolo_utils.py`의 모델 로딩/검출, `utils/ordinary_grasp.py`의 OBB 단축·중앙 단면·깊이 분위수 계산 및 최고 점수 선택, `utils/transforms.py`의 평행 집게 회전 정규화. 공식 Python 파일은 수정하거나 복사하지 않고 고정 checkout에서 import한다.

전: RGB/깊이/영역 기반 빨간 시편 필터 → 합친 점군 → GraspNet 6D 후보 → MoveIt.

후: YOLOE instance mask → 공식 OBB 단축과 깊이 중앙값 → 명시적 world TCP/pregrasp → 기존 MoveIt. 기본 모델은 공식 저장소에 포함된 `yoloe-26s-seg.pt`; 클래스 문구는 `red object`, `cube`, `3d printed object`. 마스크 내 유효 깊이 45점 이상, 선택 영역 포함률 50% 이상, 폭 0~80mm를 요구한다. 여러 촬영에서는 최고 검출 점수의 물체/촬영 한 개를 사용하고, 그 물체의 접근 자세 후보들을 모두 보존한다. 점군은 기존 방식으로 합친다. YOLO 미검출 시 빨간색 검출이나 GraspNet으로 자동 우회하지 않는다.

우리 연결부의 변경:

1. 저장 RGB를 공식 YOLO 입력 BGR로 바꾼다.
2. 저장 XYZ 깊이(m)를 공식 계산 입력(mm)로 바꾼다. 카메라 유효 깊이·사용자 ROI 밖의 점과 상판 반환 깊이를 제외한다. TPMS 구멍 너머 상판을 집기 깊이로 잘못 쓰지 않기 위해서다. 모델 자체나 OBB 수식은 바꾸지 않는다.
3. 기존 촬영별 상판 정합 변환을 점군과 TCP에 동일하게 적용한다. CAD 외부파라미터의 X/Y/yaw는 여전히 검증되지 않았다.
4. 공식 TCP는 이미 손끝 목표점이다. 기존 GraspNet 경로의 insertion-depth 보정을 추가 적용하지 않는다. pregrasp는 tool X 반대 방향 80mm다.
5. 마커/폭 확인용 기존 17열 배열은 호환 메타데이터로만 사용한다. 실행 자세는 `candidates.json`의 명시적인 `target`/`pre` 행렬이다.
6. 여러 촬영의 후보 출처 관절값은 JSON에 보존하고, 메뉴의 최신 상태 검사는 마지막 촬영 관절값을 사용한다.
7. 공식 자세/평행 집게 180° 동등 회전을 먼저 시도한다. 이어서 OBB 단축을 상판 평면에 투영한 닫힘 축과 그 직교 축을 사용한다. 접근은 world −Z에서 닫힘 축을 중심으로 0°, ±15°, ±30°, ±45° 기울인다. **이 접근 선택은 우리 MoveIt 연결부의 추가이며 Seeed 공식 기본 동작이라고 주장하지 않는다.** `config/yolo-grasp.json`의 `tabletop_approach.tilt_degrees`에서 설정하며 최대 절대값은 45°다.
8. 모든 후보는 공식 검출점 위치를 보존한다. 선택 mask의 실측 world 점들을 각 닫힘 축으로 투영해 `2 × max(abs((점−검출점)·닫힘축))`로 중심 기준 필요 폭을 계산한다. 80mm를 넘으면 제외한다. 긴 변 후보에 짧은 변 폭을 재사용하지 않는다. 시편을 옮기거나 다른 과거 집기 자세를 복사하지 않는다.
9. `PickMixin.pick_candidate_reachable()`가 기존 `/compute_ik`에 정확한 target/pregrasp IK와 충돌 검사를 요청한다. 통과한 후보에만 기존 OMPL pregrasp 및 Cartesian 접근·상승 계획을 수행한다. 모든 후보가 실패하면 실행하지 않는다. 관절 제한·IK 솔버·MIT 게인·토크·접촉 확인 조건은 바꾸지 않았다.
10. RViz에는 같은 물체의 후보 30개를 겹쳐 그리지 않고 한 집게만 표시한다. 물체 메뉴의 `Plan pregrasp ONLY (NO EXECUTE)`도 도달 가능한 후보를 찾아 표시하며, 자동 집기에서는 선택한 후보로 표시를 갱신한다.

## 파일과 실행

- `config/yolo-grasp.json`: 모델, 클래스, 신뢰도, 깊이 분위수, 접근 거리, ROI 기준, 접근 기울기 후보.
- `config/requirements-yolo-grasp.txt`: 별도 추론 환경 추가 패키지 버전.
- `tools/yolo_grasp_infer.py`: 파일 기반 추론, ROS/CAN/실물 카메라 접근 없음.
- `rebot_vr_mock/yolo_grasp.py`: RGB/단위/좌표 경계.
- `tools/grasp_search.py`: 촬영별 YOLO mask와 자세를 기존 점군/MoveIt 후보에 연결.
- `tools/grasp_search_cli.py`: `--grasp-backend yolo_obb|graspnet`, 기본 `yolo_obb`.

```bash
# 기존 MoveIt이 켜진 상태에서 검색 프로세스만 시작. 이 명령 자체로 로봇은 움직이지 않음.
rebot-grasp start --arm right --grasp-backend yolo_obb
rebot-grasp status
# 후보 생성/계획/실물 실행은 기존 RViz 메뉴를 사용한다.
# 기존 GraspNet 비교: 검색이 종료된 뒤 start --arm right --grasp-backend graspnet
```

실행 중인 검색이 다른 backend이면 start는 조용히 무시하지 않고 오류를 알린다. `rebot-grasp stop`은 기존대로 탐색 RViz도 종료하므로 메뉴를 보존하려고 임의로 반복 실행하지 않는다.

실제 실행 경로는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`이며 배포 저장소의 `vr-moveit`와 별개다. 개발 worktree, 실행 경로, 배포 경로의 수정 파일을 같이 반영한다.

## 같은 환경 재현

기존 conda `lerobot`의 장비용 PyTorch/NumPy를 재사용하고 YOLO 추가 패키지만 `work/yolo-grasp/venv`에 설치한다. 기존 LeRobot 환경의 패키지를 교체하지 않는다.

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
# 최초 설치만
/home/jin/miniforge3/envs/lerobot/bin/python -m venv --system-site-packages work/yolo-grasp/venv
git clone https://github.com/Seeed-Projects/reBot-DevArm-Grasp.git work/seeed-yolo-grasp
git -C work/seeed-yolo-grasp checkout 52714f61297f39a7b9f0d40b0a422e38362b800e
work/yolo-grasp/venv/bin/pip install -r outputs/rebot-vr-moveit/config/requirements-yolo-grasp.txt
curl -fL https://github.com/ultralytics/assets/releases/download/v8.4.0/mobileclip2_b.ts -o work/seeed-yolo-grasp/models/mobileclip2_b.ts
work/yolo-grasp/venv/bin/pip check
```

YOLO 가중치 SHA256: `6f62bc7ed9f86056112c383e9b85023291a3929086af26b1a8762335fe39a17d`.
텍스트 인코더 SHA256: `35d7f213e4d75f38514e4656ad3cb91158bd33e3805d8ac349f23b186f66982f`.
런타임은 고정 upstream commit과 수정되지 않은 `utils`를 검사하고 모델/텍스트 인코더가 없으면 실패한다. 모델 다운로드나 패키지 자동 설치는 스캔 도중 수행하지 않는다.

```bash
# 저장된 RGB-D만 재처리. registered-metadata.json이 있어야 한다.
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
work/yolo-grasp/venv/bin/python outputs/rebot-vr-moveit/tools/yolo_grasp_infer.py \
  --capture outputs/rebot-vr-moveit/.runtime/grasp-search/20261104-151852-76258f/view-0 \
  --output work/yolo-grasp/replay-check \
  --upstream work/seeed-yolo-grasp \
  --region outputs/rebot-vr-moveit/config/search-region.json
```

출력: `detection.json`, `candidates.json`, `target-mask.npy`, `overlay.png`. 실시간 작업에서는 각 `view-N/yolo/`에 저장한다. 검출 JSON의 `executable:false`는 인식만으로 실행 가능성을 보증하지 않는다는 뜻이다. 실제 선택 시 기존 MoveIt 접근·상승·운반 사전 계획을 통과해야 한다.

## 검증 및 반영 기록

### 2D 검출은 맞지만 3D 박스가 커지는 문제

`20261105-181910-a08c46/view-0`에서는 `overlay.png`의 2D 시편 검출 영역 안에 있던 깊이점 두 개가 world Z 약 81mm로 튀었다. 나머지 2,188점의 최고 Z는 약 30mm였다. 기존 연결부는 YOLO mask의 유효 깊이를 모두 시편 점군으로 넘겼고, `fit_specimen_box()`는 그 점들의 최대·최소 범위를 사용했기 때문에 반투명 충돌 박스 높이가 77.32mm로 늘어났다. 영상에서 영역을 잘 검출한 것과 깊이값이 정확한 것은 별개의 조건이다.

수정 위치는 `rebot_vr_mock/yolo_grasp.py`의 `clean_object_mask()`와 `tools/yolo_grasp_infer.py`다. YOLO instance mask 안의 유효 깊이점을 world 좌표로 변환한 뒤, 4mm 이내 공간 연결을 검사한다. 전체 점의 90% 이상이 하나의 주된 덩어리에 속할 때만 그 덩어리를 유지한다. 두 덩어리의 크기가 비슷하면 임의로 작은 박스를 선택하지 않고 해당 검출을 거부한다. 설정은 `config/yolo-grasp.json`의 `object_component`에 저장한다. 원본 RGB-D는 변경하지 않는다.

정리된 mask는 시편 점군, 후보별 집기 폭, 반투명 충돌 박스에 공통으로 사용된다. 공식 OBB/TCP 위치·회전 계산이나 접근 깊이를 임의로 바꾸지는 않았다. 따라서 박스를 고치면 초록 집기 후보의 자세까지 자동으로 바뀌는 구조는 아니다. 이번 저장 촬영에서는 후보 위치·회전과 선택 후보 #9의 폭이 전후 동일했다.

같은 촬영 재처리 결과 박스는 **45.22 × 23.84 × 77.32mm → 45.22 × 23.84 × 26.26mm**로 바뀌었다(각 면 1mm 여유 포함). 이전 정상 촬영 `20261104-151852-76258f/view-0`의 4,136점은 모두 유지됐고 박스 크기도 그대로였다. 이는 관측된 점군의 범위이며, 집게에 가려진 부분까지 복원하거나 실제 시편의 전체 치수를 보장하는 결과는 아니다. 비교 기록은 `work/yolo-fit/box-comparison.json`이다.

검색 worker는 촬영마다 별도 YOLO 추론 프로세스를 실행하므로 이 수정은 다음 촬영부터 사용된다. 현재 화면에는 저장 촬영으로 계산한 시편 충돌 박스만 갱신한다. RViz·MoveIt·모터 owner 재시작이나 로봇 이동은 필요하지 않다.

### 재현 입력과 결과

- 입력: `outputs/rebot-vr-moveit/.runtime/grasp-search/20261104-151852-76258f/view-0`의 RGB-D와 `registered-metadata.json`, 실제 사용 ROI.
- 추론 출력: `work/yolo-grasp/replay-approaches/`. 같은 물체 1개, 깊이 4,136점, 접근 자세 30개. CPU 한 스레드로 모델 로딩 포함 약 2.21초.
- 분리된 가상 검증: `work/yolo-grasp/virtual_pick_check.py`, `virtual-pick-result.json`, `virtual-pick-paths.json`. 저장 관측 자세를 가상 시작 상태로 사용하고 기존 시편 박스/저울을 적용했다. 모터·그리퍼 실행 인터페이스는 호출하지 않는다.
- 선택 #24: OBB long, tilt −30°, flip false, 폭 33.61mm. 시편 충돌 박스 32.79 × 33.40 × 24.56mm. 상판/로봇/저울 충돌 검사를 유지했다.
- pregrasp 45점, Cartesian 접근 35점, 부착 상태 Cartesian 상승 29점. 집게 완전 열림~닫힘 11단계 형상 검사 통과. FK 목표 오차는 접근 0.0783mm, 상승 0.0793mm. 이는 모델상의 오차이며 실물 정밀도/접촉 성공을 뜻하지 않는다.
- 기존 `prepare_place()`의 저울 운반·하강·해제 후 후퇴 계획도 yaw 0에서 성공했다. 전체 검증 약 3.09초. OMPL은 매번 다른 경로점 수/시간을 낼 수 있다.
- 검증 초기에 start state에만 부착물을 넣고 world 시편을 남긴 probe는 Cartesian 상승에 실패했다. 실제 `pick_attach_object()`와 동일하게 가상 scene에서 world→attached 전환 후 재검증해 통과했다. 이 검증 도구 수정 때문에 실물 코드의 부착 동작을 바꾸지는 않았다.

관련 회귀 테스트 51개를 실행한다. 위치·회전·폭 경계, 모든 접근 후보 유지, 이전 촬영 후보의 최신성 검사, 첫 후보 실패 시 RViz의 대안 선택, 기존 GraspNet·접촉·부착 경로를 포함한다. 전체 프로젝트 pytest도 시도했으나 시스템 Python에 `websockets`가 없어 `tests/test_haptic_relay.py` 수집 단계에서 중단됐다. 이 작업을 위해 기존 환경 패키지를 바꾸지는 않았다.

수정 파일은 개발 worktree, 실행 작업공간, 배포 저장소에 같은 내용으로 반영한다. 적용할 때 idle 검색 worker만 재로딩하고 기존 RViz/MoveIt/모터 owner를 유지한다. 실물 성공을 검증했다고 보고하지 않으며 커밋·푸시는 별도 요청 시 수행한다.
