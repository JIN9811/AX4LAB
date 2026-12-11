# 공통 작업 편집 시스템 Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement inline. The user has already authorized implementation and explicitly prohibited changing existing algorithms.

**Goal:** 모든 기존 작업을 같은 노드 라이브러리·편집 안내·모드·리비전 처리로 다루고 기존 실행 정의를 그대로 보존한다.

**Architecture:** 편집 표현을 공통 컴포넌트와 노드 개념 레지스트리에 모은다. BT/native/기존 이송 저장 형식과 실행 어댑터는 그대로 둔다.

**Tech Stack:** React, React Flow, Vite/Vitest, 기존 Python HTTP API와 BT/MTC 실행기.

**Spec:** [공통 시스템 계약](../../task-system-contract.md).

## Global Constraints

- 기존 알고리즘, 작업 데이터, 리비전, 실행 순서, 속도, 보정값을 변경하지 않는다.
- 하나의 노드 라이브러리. 중복 개념은 명시적 형식 선택으로 제공한다.
- GUI 전용 작업으로 하드웨어 실행/제어기 재시작을 하지 않는다.

## Review Focus

- 네이티브 컨테이너 안에서 BT 형식을 선택했을 때 기존 내용을 지우지 않는가.
- 같은 이름의 MoveTo가 저장 자세/경로 단계 의미를 숨기지 않는가.
- 원격 리비전 변경이 편집 중인 초안을 덮어쓰지 않는가.
- 구성 완료 문구가 계획/실행 성공을 암시하지 않는가.
- 기존 이송의 브랜치·13개 단계·워커 연결이 그대로인가.

### Task 1: 공통 노드 라이브러리

Files: `console/web/src/nodeLibrary.js`, `components/Library.jsx`, `App.jsx`, 노드 추가 회귀 테스트.

- [x] 현재 저장 작업 5개와 예제의 실행 정의 보존을 검사하는 테스트를 작성한다.
- [x] 단일 라이브러리 및 Sequence/SerialContainer, Fallback/Fallbacks, MoveTo, Merger 변형 선택 테스트 실패를 확인한다.
- [x] 공통 개념 레지스트리와 명시적 추가 선택 UI를 구현한다. 기존 onAdd/onAddStage 어댑터를 재사용한다.

### Task 2: 공통 캔버스·속성

Files: `components/CanvasStatus.jsx`, `components/CanvasControls.jsx`, `components/ExecutionModeField.jsx`, 기존 Canvas/Inspector, `locale.js`.

- [x] 모든 캔버스의 공통 상태/보기 도구와 동작 방식 조작 테스트를 작성한다.
- [x] 기본 트리·기존 이송·네이티브 그래프에 공통 컴포넌트를 적용한다. 기존 편집 동작은 보존한다.

### Task 3: 원격 리비전과 배포

Files: `useConsole.js`, `App.jsx`, 리비전 회귀 테스트, 프로젝트 규칙/감사 문서.

- [x] 새 서버 리비전 알림, 명시적 열기, dirty 초안 보존 테스트를 작성한다.
- [x] 기존 API를 이용해 서버 갱신을 표시하고 명시적 재로드를 제공한다. 자동 저장/실행을 추가하지 않는다.
- [x] GUI 검사와 빌드, 저장 데이터/알고리즘 해시 비교 후 실제 정적 프런트와 배포 저장소에 반영한다. 모터/백엔드 재시작은 하지 않는다.
- [x] 문서의 완료 증거를 갱신한다.

## 실행 기록

- 공통 시스템 테스트 10개 실패를 확인한 뒤 공유 컴포넌트·라이브러리·리비전 표시를 구현했다.
- 지원 형식 28종과 4쌍의 명시적 형식 선택 테스트를 추가했다. 기존 작업 알고리즘과 저장 포맷은 변경하지 않았다.
- 전체 프런트엔드 141/141, Vite 빌드 성공. 별도 읽기 전용 리뷰에서 중대한 문제 없음.
- 최종 수정: 노드 선택 대화상자 Ctrl+S의 배경 저장 재현 → 공통 dialog 단축키 제외 → 회귀 검사와 전체 검사 통과.
- 저장 작업 5개 envelope와 실행 XML, 실행 파일 252개 해시 동일. 실제 8787 정적 화면 및 다음 시작용 이미지 반영, 배포 폴더 동기화.
