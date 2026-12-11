# 시편 점군의 상판 기준 정합

2026-11-03 구현. 사용자 지시에 따라 저장 RGB-D와 격리한 가상 MoveIt에서만 실행했다. 실물 촬영·이동·그리퍼·토크·오류 리셋과 실물 프로세스 재시작은 수행하지 않았다.

## 문제와 변경 범위

기존 보라색 충돌 박스는 스캔 점들을 포함했지만, 점군 전체가 로봇의 테이블 좌표와 어긋나 있었다. 명목 Seeed D405 마운트 CAD와 관절 FK로 변환한 상판은 모델 Z=0보다 약 26–27mm 높고 약 2° 기울어졌다. 박스 크기만 줄여서는 집기 목표 높이도 함께 틀어지는 문제를 해결할 수 없다.

`src/rebot_vr_mock/rebot_vr_mock/table_registration.py`에서 매 프레임의 주변 상판을 RANSAC으로 찾고 SVD로 평면을 다듬는다. 평면 법선을 world +Z에 맞춘 다음 ROI 중심의 상판점을 Z=0에 맞추는 하나의 강체 변환 C를 계산한다. 임의의 고정 26mm 오프셋은 사용하지 않는다.

`tools/grasp_search.py::add_capture`가 검출·융합 **전에** 다음 변환을 적용한다.

```text
T_world_camera_corrected = C × T_world_camera_nominal
점군 world 좌표          = T_world_camera_corrected × camera 점
집기 / 접근 목표         = T_world_camera_corrected × camera 목표
충돌 박스                = 보정한 시편 점군의 XY 회전 박스 + 관측 Z 범위
```

따라서 화면 점군, 시편 검출, 여러 촬영의 융합, GraspNet 출력의 world 변환, 충돌 박스가 같은 보정을 공유한다. 보정 행렬은 회전·이동만 포함하므로 물체 자체의 길이 단위나 비율을 바꾸지 않는다. 모터 게인, VR 축 매핑, 관절 제한, 충돌 허용 정책은 이 변경에 포함하지 않았다.

## 관측 조건과 한계

현재 탐색기의 빨간 시편 판별과 같은 색 조건으로 시편을 평면 추정에서 제외한다. 유효한 깊이 중 명목 world 높이 ±80mm, ROI 주변의 점을 사용한다. ROI가 작아도 평면 추정에는 최소 150×150mm의 주변 영역을 사용한다. 시편 검출 ROI 자체는 확장하지 않는다.

프로젝트의 승인 조건은 다음과 같다. 수치는 이번 장면에 적용한 공학적 기준이며 Open3D의 기본값이나 로봇 공식 사양이 아니다.

| 검사 | 기준 |
|---|---:|
| 평면 입력 / 내부점 최소 수 | 각각 300개 |
| RANSAC 표본 / 시도 | 최대 5,000점 / 200회, seed 42 |
| 내부점 거리 | 2mm 이하 |
| 내부점 비율 | 55% 이상 |
| 평면 RMSE | 1.5mm 이하 |
| ROI 중심 높이 보정 | ±50mm 이내 |
| 법선 기울기 | 8° 이하 |
| XY 표본 범위 | 양축 각각 80mm 이상 |
| XY 공분산 최소 고유값 | 0.0003m² 이상 |

기준을 통과하지 못하면 그 촬영의 정합/집기 후보 생성을 실패 처리한다. 보정 안 된 후보로 자동 대체하거나 충돌 검사를 풀지 않는다.

상판 평면은 **높이·roll·pitch만 관측**한다. X/Y 이동과 yaw는 추정할 수 없어 ROI 중심의 기존 명목 X/Y를 유지한다. 따라서 `calibrated=False`를 유지하고, 완전한 손-눈 보정이나 시편 STL의 6D 정합이라고 표시하지 않는다. 상판 모델이 실제 기준이라는 가정도 남아 있다.

박스는 보이는 시편 점들의 경계이며 완전한 물체 재구성이 아니다. 기존 검출기는 보정 후 Z>6mm인 빨간 점을 선택하므로 아래쪽/가려진 면은 박스에 복원되지 않는다. 이번 최신 촬영의 박스 높이 24.2mm를 실제 시편 전체 높이로 해석하면 안 된다. 한 평면 정합만으로 다중 시점 X/Y 오차까지 제거했다고 주장하지 않는다.

## 저장과 재현

- 촬영 원본 `view-N/metadata.json`, `rgbd.npz`는 유지한다.
- `view-N/registered-metadata.json`에 `nominal_world_camera`, 보정한 `world_camera`, `table_registration`을 저장한다.
- 정합 보고서는 평면 계수, 높이·각도·RMSE, 내부점 수, ROI 기준점, C, 관측/비관측 자유도를 포함한다.
- `fused/metadata.json`의 `registration`은 `table_plane_rigid_v1`이다. 이미 보정한 메타데이터를 다시 입력하면 중복 보정을 거부한다.
- 수정 소스는 개발 worktree, 실제 실행 작업공간, 배포 저장소에 동일하게 복사했다. 실행 중인 실물 탐색 worker는 재시작하지 않았으므로 그 프로세스의 메모리는 이전 버전이다.

이번 증거는 상위 작업공간 `work/table-registration-20261103/`에 있다. `ros-env.sh`는 ROS domain 175를 강제하고, `virtual_check.py`는 저장 프레임에 대한 계획·관절 재생만 수행한다. `init_pick`을 호출하지 않아 실물 그리퍼/실행 클라이언트가 생성되지 않으며 MoveGroup 요청은 `plan_only=True`다. 가상 launch의 `allow_trajectory_execution=False`도 유지했다. 이 파일들은 작업용 검증 자료이며 물리 실행 명령이 아니다.

## 저장 촬영 및 가상 검증 결과

서로 다른 저장 촬영 5개 모두 정합 조건을 통과했다. ROI 중심에서의 높이는 +26.81~+27.24mm, 평면 RMSE는 0.74~0.87mm였다. 앞선 점검의 +26.19~+26.59mm는 **시편 중심**에서 계산한 높이로, 기울어진 평면에서 평가 기준점이 달라 수치 차이가 난다. RMSE는 피팅한 평면의 내부 잔차이며 절대 위치 정확도가 아니다.

최근 촬영 `20261103-230708-73741d`의 결과:

- 보정한 시편 점 3,826개. MoveIt에서 다시 조회한 박스 33.379×32.079×24.178mm. 모든 점이 박스 안에 있고 각 축 외곽 여유 1mm.
- 보정한 마스크로 GraspNet을 다시 실행해 후보 13개 생성. 인덱스 11이 접근, 부착 물체 상승, 저울 운반, 하강, 놓은 후 후퇴의 충돌 검사 계획을 통과했다.
- 실제 MoveIt OMPL/Cartesian 경로를 격리 domain 175의 합성 관절값으로 재생했다. 모터 전송이나 물리 시뮬레이터의 접촉/중력 검증은 아니다.
- 단계별 FK 위치 오차: 사전 접근 4.67mm, 접근 0.076mm, 상승 2.89mm, 운반 4.75mm, 하강 0.036mm, 후퇴 4.43mm. OMPL 요청의 기존 위치 허용범위는 5mm이며 이번 변경으로 완화하지 않았다.
- 정합·집기 연결·융합·충돌 박스·안착 기하 관련 테스트 **40개 통과**. 중복 정합 거부, 잘못된 평면 거부, 작은 ROI 주변 상판 사용, 점군과 집기 목표에 동일 변환 적용을 포함한다.

원자료: `real-capture-results.json`, `virtual-result.json`, `virtual-replay.json`, `virtual-check.log`, `virtual-launch.log`. 이 결과는 가상 경로 검증이며 실물 집기·저울 안착 성공을 의미하지 않는다.

## 저울 우클릭: 가상 재생과 실물 실행 (2026-11-04)

탐색 RViz에서 저울 본체를 우클릭하고 **Replay pick to scale (VIRTUAL ONLY)**을 선택한다. 저장된 6단계(사전 접근·접근·상승·운반·하강·후퇴)의 관절 경로를 전용 `Scale Virtual Replay` 로봇 표시로 재생한다. 다시 선택하면 처음부터 재생한다.

`tools/scale_replay.py`가 기존 탐색 인터랙티브 마커 서버에 저울 메뉴를 추가한다. 저울 위치는 `/scale/status`를 따른다. 재생 데이터는 `assets/replays/registered-pick-scale.json`에 보관한다. 이는 위 가상 검증에서 저장한 경로이며, 클릭할 때 재촬영·재계획하거나 현재 로봇 자세로 재생 경로를 바꾸지 않는다. 물체를 물리적으로 잡는 접촉 시뮬레이션도 아니다.

기존 코드는 `/display_planned_path`에 메시지를 한 번 보내기만 했다. 수신 확인만으로 RViz의 실제 애니메이션까지 확인할 수 없었고, MotionPlanning의 슬라이더/일시정지 상태에 의존했다. 수정 후 `tools/scale_replay.py`의 50ms 타이머가 `/scale_replay/display_state`로 `moveit_msgs/DisplayRobotState`를 발행하고, `config/grasp-search.rviz`의 공식 `moveit_rviz_plugin/RobotState` 표시가 직접 갱신된다. `/joint_states`, 모터 목표, 그리퍼, 토크, ExecuteTrajectory에는 보내지 않는다. 저장된 radian 값을 그대로 사용하며 이 50ms는 화면 재생 간격이다. 모터 제어 주기와 계획 실행 타이밍은 바꾸지 않는다.

**Pick and place on scale (REAL RIGHT ARM)**은 `pick_place_from_scale()` → 기존 `Search.command('pick_place')` → `single_pick(plan_only=False, place=True)` → `run_place()`로 연결된다. 저장된 가상 경로를 실물에 전송하지 않고, 현재 측정 자세와 새 촬영 자료로 기존 집기·안착 절차를 실행한다. 기존 busy/피드백/모터 준비 상태 검사를 유지한다. 클릭 시 가상 표시를 숨겨 실측 로봇과 혼동하지 않게 한다. 사용 팔은 탐색 작업자의 `--arm` 설정을 따른다.

재생 진행·완료·재시작, 실물 메뉴의 기존 실행 함수 연결 및 거부 전달을 포함한 관련 테스트 29개 통과. 실제 집기 성공 검증과 메뉴 연결 검증은 별개다.

## 참고 구현

RANSAC 평면 분할과 내부점 기반 추정 방식은 [Open3D 공식 Point cloud 문서의 Plane segmentation](https://www.open3d.org/docs/release/tutorial/geometry/pointcloud.html#Plane-segmentation), [공식 예제](https://github.com/isl-org/Open3D/blob/main/examples/python/geometry/point_cloud_plane_segmentation.py), [공식 평면 분할 구현](https://github.com/isl-org/Open3D/blob/main/cpp/open3d/geometry/PointCloudSegmentation.cpp)을 참고했다. 이번 ROS 작업자의 새 Open3D 의존성을 피하기 위해 NumPy로 구현했다. ROI 중심 고정, 높이·기울기 한도, 빨간 시편 제외 및 메타데이터 전달은 본 프로젝트의 구현이다.
