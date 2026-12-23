# 양팔 D405 GraspNet / MoveIt 계획 화면

2026-10-30. **후보 표시와 계획 전용**이다. 자동 집기·토크 ON/OFF·CAN 연결·
trajectory 실행은 이 도구에 없다. 실물 제어의 domain 73과 분리된 ROS domain
74를 사용한다. 기존 실물 피드백 JSON만 읽어 모델에 반영한다.

## 변경 경로와 이유

- `src/rebot_vr_mock/vendor/Camera/`: Seeed 공식 D405 마운트 URDF, 본체/마운트
  STL, 라이선스와 출처. `import.json`에 upstream revision과 SHA256을 기록했다.
  출처: Seeed-Projects/reBot-DevArm `4dc330ca519af324bdb030e44c7b213843184901`.
- `src/rebot_vr_mock/rebot_vr_mock/model.py`: 기존에는 양팔에 카메라가 없었다.
  이제 각 `*_gripper_end` 아래 공식 고정 조인트 체인을 접두사로 구분해 넣는다.
  기존 TCP와 관절 좌표·리밋·게인·설치 위치는 이 작업에서 변경하지 않았다.
  본체는 공식 collision box, 마운트는 공식 visual mesh를 collision에도 사용한다.
  고정된 link6/집게몸체/마운트/카메라 간 접합부만 충돌 제외한다. 움직이는 손가락,
  다른 관절, 반대 팔, 테이블은 제외하지 않는다.
- `grasp_geometry.py`: URDF FK와 GraspNet 후보 변환. 공식 RS `gripper_end`의
  접근축 +X, 집게 열림축 Y를 사용한다. GraspNet 추정 중심을 TCP 목표로 사용하는
  초기 정합이며, 실제 집게 접촉점/깊이/폭 매핑은 아직 실물 검증 전이다.
- `tools/grasp_capture.py`: 왼쪽 `262622274935`, 오른쪽 `262422272015`.
  SDK RGB 정렬 깊이와 SDK point cloud, 센서의 실제 depth scale을 사용한다.
  640×480, 30fps, 0.07~0.5m. 한 프레임과 그때의 실측 관절/월드 카메라 변환을
  함께 저장한다. 캡처 전후 관절 변화가 0.005rad 이상이면 거절한다.
  이는 정지 촬영용이며 하드웨어 timestamp 동기화나 동적 hand-eye가 아니다.
- `tools/graspnet_infer.py`: 공식 baseline과 미리 빌드한 별도 실험 환경을 사용한다.
  원본 네트워크, 충돌 필터, NMS 사용. 상위 30개 저장. 학습이나 모터 제어 없음.
- `tools/grasp_planning_preview.py`: 저장된 점군과 후보를 월드 좌표로 표시한다.
  팔별 상위 10개에 메뉴가 있다. 선택하면 `/plan_kinematic_path`로 해당
  `left_arm` / `right_arm` 계획만 요청한다. 8cm 뒤 pre-grasp 또는 grasp pose를
  각각 계획한다. 접근→닫기→들기 전체 작업 시퀀스는 아직 구현하지 않았다.
  캡처 후 관절이 0.02rad 넘게 바뀌면 재촬영을 요구한다.
- `launch/grasp_planning.launch.py`, `config/grasp_planning.rviz`: 양팔 모델,
  MoveIt, 후보 선택 UI. 컨트롤러를 시작하지 않고 execution을 비활성화한다.
  원본 OMPL YAML은 RRTConnect 이름만 참조하므로 이 launch에서 해당 planner
  정의를 추가한다. 다른 launch의 플래너/제어 설정은 변경하지 않는다.

## 카메라 장착 보정 수준

공식 마운트 사용을 사용자에게 확인했다. 공식 CAD의 장착 XYZ/RPY를 적용했으며,
측정된 hand-eye calibration은 없다. 실제 장착 방향, 체결 공차, 깊이 오차가
남아 있으므로 **월드 점군 정합과 TCP 접촉점 검증 전 실행용으로 사용하면 안 된다.**
카메라 스냅샷을 최신 손목 TF에 붙이지 않고 촬영 당시 변환으로 고정한다.

점군은 현재 시각화용이다. MoveIt Octomap 장애물로 삽입하지 않는다. MoveIt은
URDF 테이블/양팔/마운트/카메라 충돌을 검사하고, GraspNet의 별도 필터는 일반
가상 집게 대 점군 충돌만 검사한다. 실제 물체를 포함한 경로 전체의 충돌 검증,
로봇 손가락 점군 제거, 목표 물체 선택, 실제 집게 폭 적용은 후속 단계다.

## 실행

현재 컴퓨터의 별도 GraspNet 런타임:
`/home/jin/Documents/Codex/2026-10-08/w/work/graspnet-spike/venv`.
기존 conda의 torch/RealSense를 읽고 추가 의존성은 별도 venv에 설치했다.
공식 baseline `280c215129f759ed8649cb4e89fc5dfee55f4f80`, API
`eb57dd2092d8dbe05312a29c3d0c22f3226efbfc`. CUDA 13 / GB10 sm121 확장 빌드.
공식 Google Drive 다운로드 quota 때문에 공개 Hugging Face 미러 가중치를 사용했다.
원본 배포자 해시와 대조한 것은 아니다. 상세 URL/해시는 `work/graspnet-spike/README.md`.
`torch.load(weights_only=True)`로 로드한다.

다른 카메라 프로세스가 D405를 점유하지 않은 상태에서:

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
# 양팔을 정지한 상태로 순차 촬영·추론. 모터 명령을 보내지 않음.
for side in left right; do
  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 work/graspnet-spike/venv/bin/python \
    outputs/rebot-vr-moveit/tools/grasp_capture.py --side "$side" \
    --status-file work/rs-observer/hardware-sink-status.json \
    --output "outputs/rebot-vr-moveit/.runtime/graspnet/both/$side" || break
  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 work/graspnet-spike/venv/bin/python \
    outputs/rebot-vr-moveit/tools/graspnet_infer.py --runtime work/graspnet-spike \
    --capture "outputs/rebot-vr-moveit/.runtime/graspnet/both/$side" || break
done
# 기존 rebot-planning 컨테이너가 실행 중일 때, 별도 계획 전용 화면 시작.
# 이미 이 화면이 실행 중이면 중복 실행하지 말 것.
docker exec -e ROS_DOMAIN_ID=74 rebot-planning bash -lc \
  'source /workspace/install/setup.bash; exec ros2 launch rebot_vr_mock grasp_planning.launch.py'
```

RViz Interact 도구에서 하늘색(left) / 주황색(right) 작은 구를 우클릭한다.
`Plan pre-grasp (8cm back)` 또는 `Plan grasp pose only`를 선택한다.
성공 시 계획 경로가 나타난다. MotionPlanning 패널의 그룹도 left_arm/right_arm으로
선택해 일반 목표 계획을 할 수 있다. Execute는 사용하지 않는다.
화면 종료는 위 foreground launch 터미널에서 Ctrl-C. 실물 프로세스/토크와 별개다.
스냅샷을 갱신하면 이 계획 화면을 다시 시작해 새 파일을 읽는다.

CLI 요청도 가능하다(기본 후보 index 0):

```bash
docker exec -e ROS_DOMAIN_ID=74 rebot-planning bash -lc \
  'source /workspace/install/setup.bash; ros2 param set /grasp_planning_preview candidate 0'
docker exec -e ROS_DOMAIN_ID=74 rebot-planning bash -lc \
  'source /workspace/install/setup.bash; ros2 service call /graspnet/left/plan std_srvs/srv/Trigger "{}"'
# 오른팔은 /graspnet/right/plan
```

서비스 성공 응답은 요청 접수라는 뜻이다. 계획 성공 여부는 MoveIt 결과 코드와
`last-plan-<side>.json`으로 확인한다. 코드 1만 성공. 실행 완료를 뜻하지 않는다.

## 검증 및 현재 제한

- 양쪽 실제 D405 입력 추론 성공: left 438후보, 약0.80초 / right 375후보, 약0.68초.
  각각 후처리된 상위30개 저장, 화면 표시10개. 특정 목표 물체의 유효 집기임을
  의미하지 않는다.
- 양팔 mesh 경로, 고정 체인, FK, 좌표 변환, 요청 방향, 실제 ROS 직렬화,
  움직인 스냅샷 거절 및 기존 모델/계획지원 관련 테스트 **21개 통과**.
- 기존 `test_measured_start`의 큰 limit 초과 거절 테스트 하나는 기존 구현과 불일치.
  해당 함수는 HEAD와 동일하며 이번 작업에서 변경하지 않았다.
- 실제 후보 Plan 요청까지 양쪽 모두 도달. 현재 실측 시작 자세에서는 왼팔
  `left_link4 - right_gripper_end` 충돌, 오른팔 joint2 약-0.002812rad(하한0)로
  계획 거절. 충돌 검사나 관절 한계를 우회하지 않았다. 성공 경로 실증은 미완료.
- 실물 상태의 `left: Stale hold loop/feedback` fault는 이번 작업에서 reset하지 않았다.
  코드/창 적용은 실물 제어 복구를 뜻하지 않는다.
