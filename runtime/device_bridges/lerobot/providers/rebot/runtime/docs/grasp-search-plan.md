# 왼팔 능동 탐색 구현 계획

승인 범위: 300×300mm 영역, 앞쪽 가장자리 200mm 이격, 가로 중앙. 마우스 편집/저장, 경로 미리보기, 명시적 왼팔 탐색, 정지 촬영, 시편 검출, GraspNet 후보 표시. 집기 제외.

- Geometry: world +X 안쪽, +Y 왼쪽. center=(.35,0), size=.3, table z=0. ROI yaw 이동 지원, 테이블 밖 거절.
- Observation: ROI 중심/4개 사분면 상공 0.25m, optical +Z 아래. 카메라→TCP 고정변환으로 목표 변환. 모든 자세는 MoveIt 계획 승인 필요.
- Preview: 각 자세를 현재 상태에서 plan-only. Start: 상태/ROI 변경 시 preview 무효; 각 이동 직전 다시 계획·실행. 물리 결과 확인 후 촬영.
- Perception: 현재 빨간 시편용 명시적 색상+depth+ROI 검출. 범용 검출기로 주장하지 않음. 검은 레이어 판정은 unknown으로 별도 유지.
- Inference: 기존 baseline, target mask로 대상 후보 제한, full-scene point cloud 충돌 필터 유지.
- UI: world marker와 interactive controls, 메뉴 save/preview/start/stop/capture-current. 상태를 화면과 JSON으로 표시.
- Tests: 영역 경계/회전, camera orientation, target selection, no target, invalid masks, state invalidation, cancellation.
- Live: 모터 이동 없이 표시·plan-only·현재 자세 촬영 검증. 실제 탐색 이동은 사용자의 Start에서만 시작.

Ruling: 승인한 작업의 실행 위치는 기존 live workspace이며, 격리 worktree에서 새 파일/좁은 infer 수정만 검증 후 해당 파일만 반영한다.
Ruling: right arm 감시와 기존 move_group 취소/물리 프록시를 사용한다. 임의 토크 OFF/오류 리셋 없음. 탐색 중 다른 수동 제어는 금지이며 현재 별도 global lease 시스템은 아직 없다.
