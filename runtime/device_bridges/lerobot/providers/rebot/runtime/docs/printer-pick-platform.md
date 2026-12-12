# 프린터 관측 → 파지 → 시편을 쥔 홈 복귀

B601 Tasks의 `printer-pick`은 기존 공통 노드로 작성한다. 외부 Sequence 안에서 관측용 MtcTask 다음에 MtcTransfer를 연결한다. 저장 작업 r4는 오른팔로 실행하며, 관측 목표와 속도 설정은 기존 r2를 유지한다.

- 관측: CurrentState → Connect → ComputeIK(GeneratePose). IK 프레임은 `right_camera_color_optical_frame`, 목표 기준은 `ax4lab_printer_right_bed_z`다. 위치 `[0, -0.425, 0.33]`m, quaternion `[0.8696749694366505, 0, 0, -0.4936248044166349]`을 사용한다.
- 파지·복귀: 공통 MtcTransfer의 출발 표면을 `printer_right` 또는 `printer_left`, 도착을 `held_home`으로 선택한다. 팔과 비전 백엔드도 공통 속성에서 선택한다. 작업에 있는 관측 노드의 팔·카메라·베드 목표는 선택한 출발 표면에 맞춰 편집한다.
- 비전: `graspnet`은 D405 깊이로 STL 없이 검출한다. `yolo_foundationpose`는 YOLO 분할과 등록된 STL의 FoundationPose 결과를 사용한다. 실제 이번 성공은 오른팔 GraspNet 경로이며 다른 팔·백엔드의 실물 성공을 의미하지 않는다.

내부 경로는 공통 계층 편집기로 다음 실제 MTC 단계를 추가·삭제·편집한다. 실행 가능한 전체 경로는 접근 준비(MoveTo/OMPL), 파지 자세(MoveTo/Cartesian), 닫기(MoveTo/JointInterpolation), 장착(ModifyPlanningScene), 들기(MoveRelative), 지지면 접촉 허용 해제(ModifyPlanningScene), 외부 후퇴(MoveRelative), 쥔 채 홈(MoveTo/OMPL)이다. 계획 모드에서는 지원되는 부분 구성을 사용할 수 있다.

관측 위치에서 베드를 갱신하고 같은 D405로 시편을 검출한다. 파지부터 쥔 홈 복귀까지 전체 경로를 먼저 계산한 후 실행한다. 계산 실패 시 미리 계산한 빈 집게 홈 복귀 경로로 돌아간다. 속도·가속도는 기존 RViz 스케일링을 따른다.

## 2026-12-01 수정

1. **후보 선택**: 60개 제한에 앞의 10개 파지 자세의 방향·거리 변형만 들어가, 뒤의 도달 가능한 자세가 누락됐다. 프린터 GraspNet 경로는 기존 `pick_candidate_reachable`의 정확한 IK 판별을 재사용해 불가능한 자세가 후보 한도를 차지하지 않도록 한다. 기존 테이블 호출의 순서는 유지한다.
2. **점군 분리**: 측정한 베드 평면으로 높이를 계산하고, 깊이 픽셀 간격에 맞춘 연결성으로 경계 잡음을 분리한다. 높이 범위 끝에서 잘린 벽은 시편 후보에서 제외한다. 단일 시편 촬영에서 가장 큰 성분이 다음 성분의 3배 이상이면 작은 분리 조각 대신 주 성분을 선택한다. 비슷한 크기의 여러 물체는 기존처럼 명시적 선택이 필요하다.
3. **충돌 장면 비교**: `fixed_frame_transforms`의 실시간 베드 미리보기 변화가 세계 좌표의 고정 CAD 변경으로 오인됐다. 충돌 형상이 참조하는 좌표 변환만 비교한다. 실제 장애물 위치·형상 및 참조 좌표 변화는 계속 구분한다.
4. **추가 점군 충돌 제외**: 사용자 지시로 `observed_printer_*_walls` 자동 추가를 해제하고 현재 MoveIt에서 제거했다. 기존 `ax4lab_printer_*_fixed`와 `ax4lab_printer_*_bed_z` 충돌 모델은 유지한다. 시편 검출용 D405 점군은 계속 사용한다. `printer_collision_cloud.py`는 현재 실행 경로에서 호출하지 않는다.
5. **복귀**: 기존 공통 홈 플래너를 사용해 관측점에서의 복귀를 계획한다. 수신 확인을 기다리는 홈 복구 조회는 명령 수락 락 밖에서 수행한다.

실행 ID `0d506bc84dc747a6b26d14a451b2eecc`에서 저장 작업 r4가 SUCCEEDED를 반환했다. 관측 → 파지 → 들기 → 외부 후퇴 → 시편을 쥔 홈 복귀를 실장비로 완료했고 D555 영상에서도 오른팔 집게의 시편을 확인했다. 성공 촬영은 `20261201-231437-430b21`, 선택 후보는 138이다. 이 성공 기록을 이후 GUI 이관 명목으로 다른 알고리즘·촬영 순서·속도로 대체하지 않는다.

로컬 증거는 `.runtime/task-console/printer-walls-2026-12-01/`에 보관하며 배포 파일에는 영상·관절 런타임 상태를 포함하지 않는다.
