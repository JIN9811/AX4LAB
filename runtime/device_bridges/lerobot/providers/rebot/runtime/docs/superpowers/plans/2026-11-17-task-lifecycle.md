# AX4LAB 작업 관리 사용성 개선

사용자 승인 범위: 추가 질문 없이 기존 작업을 마무리하고, 과하지 않은 가상 작동 확인과 생성·삭제·프로젝트 보관 등 일반 사용성을 레퍼런스에 맞춰 개선한다.

## 범위

기존 작업 문서를 관리 단위로 유지한다. 새 프로젝트 계층이나 로봇 제어 경로를 추가하지 않는다. Node-RED의 작업 생성/이름 변경/파일 교환 흐름과 Groot2의 편집/실행 이력 구분을 참고한다. 보관/복원은 n8n 공식 설명서의 보관 후 복원/영구 삭제 흐름을 참고한다. 엔진이나 파일 형식까지 동일하다고 주장하지 않는다.

1. 빈 초기 초안의 불필요한 이탈 경고 수정, 실제 변경만 경고. 저장 후 이동 선택 추가.
2. 이름을 정해 새 초안/복제 생성. 보관함과 복원, 대상 이름을 명시한 영구 삭제.
3. 원자적 리비전 저장과 실행 중 변경 제한으로 기존 작업 및 이력 보존.
4. 데스크톱/작은 화면의 목록·속성·캔버스 접근성 확인. 필요 부분만 수정.
5. 실제 브라우저에서 생성→편집→저장→새로고침→가상 실행/취소, 보관→복원→삭제를 확인.
6. 실제 실행 작업공간과 배포 저장소에 선택적으로 반영. 모의 실행 콘솔만 재시작.

참고 문서:
- https://nodered.org/docs/user-guide/projects/
- https://nodered.org/docs/user-guide/editor/workspace/flows
- https://nodered.org/docs/user-guide/editor/workspace/import-export
- https://www.behaviortree.dev/groot/
- https://support.n8n.io/article/how-to-delete-a-workflow
- https://support.n8n.io/article/i-accidentally-deleted-my-workflow
