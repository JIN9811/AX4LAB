# MoveTo gripper mode Implementation Plan

> **For agentic workers:** use the existing isolated worktree; follow the approved scope without further design questions.

**Goal:** 이동 노드에서 현재 집게 상태 유지와 저장된 집게값 적용을 선택한다.
**Architecture:** `MoveTo.params.gripper_mode` → BT XML port → MotionRequest → MTC 집게 복원 단계 포함 여부. 값은 `preserve`(기본) 또는 `saved`. 기존 JSON/XML에서 생략한 값도 preserve로 해석한다.
**Tech Stack:** React, Python, BehaviorTree.ROS2, C++17, MTC.
**Spec:** 사용자가 승인한 직전 대화: 포즈에는 팔·집게값을 저장하고 이동 시 적용을 분리한다. 일반 이동 기본은 현재 집게 상태 유지, 궤적 녹화·재생은 집게 동작을 시간대로 재현한다.

## Global Constraints
- 포즈 저장/녹화 데이터, 별도 Gripper 노드, ReplayTrajectory 경로는 유지한다.
- 실물 로봇은 실행하지 않는다. 콘솔은 idle simulation일 때만 갱신한다.
- 실제 실행 경로와 배포 저장소에 같은 소스를 적용한다. 기존 파일은 삭제하지 않는다.

## Implementation
- [x] 기존 포즈에 집게값이 있어도 기본 MoveTo가 팔 궤적만 생성하는 실패 테스트와 명시 saved 테스트를 작성한다.
- [x] Python/JS 문서 기본값, 하위호환 검증, XML 교환, KO/EN 속성 선택을 연결한다.
- [x] BT 포트·검증에 옵션을 추가하고 saved 또는 replay에서만 기존 집게 복원 단계를 추가한다.
- [x] 격리 ROS에서 기본 유지 / saved 적용 / 기존 녹화 재생의 실제 MTC 출력과 브라우저 저장·재읽기를 확인한다.
- [x] 문서·치트시트 예제와 실행 소스/이미지를 갱신한다.

## Review Focus
- 기존 문서에 필드가 없어도 동작하고 현재 집게 상태를 유지한다.
- saved 옵션에 기록된 집게값이 없으면 임의값을 생성하지 않는다(기존 팔 전용 자세 호환).
- ReplayTrajectory는 옵션과 무관하게 녹화된 집게값을 재생한다.
