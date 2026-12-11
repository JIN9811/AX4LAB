# 경로 계획·ICP·파이프라인 성능 — 2026-12-09

## 범위

사용자 요청: 탐색 후보/예산을 줄여 해를 못 찾게 하지 않고 CPU 병렬화를 적용한 뒤 GPU와 비교. ICP와 다른 긴 처리도 조사. 로봇·카메라·운영 서비스를 실행하거나 재시작하지 않고 저장 데이터와 격리 컨테이너로 확인했다. 물리 사이클 속도, 모션 순서, 촬영 시점, 목표·보정, 그리퍼 동작은 변경하지 않았다.

## 적용한 CPU 개선

| 같은 입력의 저장 재생 | 이전 | 이후 | 범위 |
| --- | ---: | ---: | --- |
| 네이티브 이송 계획 | 17.723 s | 11.147 s | 직전 exact scene/trajectory reuse 작업 |
| 동일 이송 계획의 후속 비교 | 11.0415 s | 7.44187 s | 전체 로봇 FCL sample query를 최대20 CPU에서 병렬 계산 |
| 프린터·저울 위치 정합 10프레임 | 11.55447 s | 10.11741 s | 동일343 후보를 64개 청크·4 workers로 KD-tree 조회 |

이송 재생은 4후보, 선택 index3, 11개 팔 단계, 24 cache hits를 유지했다. 0.002rad 표본과 전체 로봇/부착체 형상도 그대로다. 독립 기하 계산만 병렬로 하고 접촉 허용 판정은 원래 순서로 수행한다. OMPL의 확률적 경로 좌표까지 동일하다고 주장하지 않는다. 최초17.723초 대비 최종7.442초는 약58% 단축이며, 전체 촬영/추론/실물 동작 시간 수치가 아니다.

ICP 재생의 최종 measurement.json은 변경 전후 SHA-256까지 일치했다. 프린터 앙상블6회 내부는4.884→3.448초. 임시 좌표 버퍼 최대1.85MB를 청크마다 재사용하고 요청이 끝나면 해제한다. 최종 ICP·반복성·수용 기준은 유지했다.

CPU 코드는 실제 `rebot-vr-moveit`와 배포 `rebot-b601-rs-setup/vr-moveit`에 동기화했고 현재 bind-mounted runtime plugin도 원자적으로 교체했다. ICP는 별도 실제 서비스 소스인 `outputs/ax4lab-workcell/printer_registration.py`에 반영했다. 이 파일은 다음 위치 정합 subprocess가 읽는다. 커밋·푸시는 하지 않았다.

## 검사와 제한

- 병렬 FCL 결과 순서·중간 충돌·ACM·반대팔·부착체·실패 전파 등11개 검사 통과. 실제 thread allocation 실패의 RED→GREEN 확인. 비root RLIMIT_NPROC 검사에서 실패 응답과 trajectory 폐기를 확인했다.
- 관련 네이티브 CTest9개와 홈 복구 통과. 역사적 scoped fixture는 원본의 비대칭 joint2 bound 때문에 수정 전후 모두15/16. 오프라인 사본의 해당 bound만 대칭으로 맞추면 둘 다16/16이며 판정/이유/접촉값 동일. 실장비 limit 변경 없음.
- ICP 관련17개, AX4LAB 자체 전체69개 통과. 최상위 bare pytest는 외부 VR/ROS 연결 소스까지 수집해 미설치 의존성과 중복 모듈로71개 수집 오류; AX4LAB 자체 범위와 구분한다.
- 독립 리뷰 후 thread failure가 SUCCESS로 남는 예외 경로를 수정했다. ICP 변경 리뷰에서 회귀는 발견되지 않았다.

## 추가 병목 조사

| 항목 | 근거 | 다음 개선 방향 |
| --- | --- | --- |
| 계획기 예열 실패 후 첫 사용 기동 | 실제 저장 run에서11.325초 startup 구간, native load3.686초 포함 | 이번에 첫 모션 전 readiness 회복 및 구간별 timing 적용. 아래 배포 기록 참조 |
| GraspNet | 최근 저장 run6.393초, 60개 forward/filter 순회 | 동일 후보를 유지하며 GPU forward/전송/CPU filter 분리 계측 후 batch 검토 |
| 전체 scene 전송 | 대표 물리 CDR 약16MiB, 매 요청 재직렬화 | 정확한 revision/ACM/attachment에 묶인 transaction-local 전송 재사용. 이득 아직 미측정 |
| 프린터 코너 탐색 | 10프레임 재생2.326초 | 같은 yaw별 정렬/연결선 재사용. 최종 fallback·진단 유지 |
| 저울 RGB-D 관측 | 같은 재생1.405초 | 프레임 공통 특징 재사용 |
| 상태 API | 선택하지 않은 대상까지 기다리는 구조를 오프라인 재현 | 선택 대상 응답·다른 대상 polling 분리, freshness/UNKNOWN 유지 |
| RViz 변경 키/NPZ 재읽기 | 각각 수ms | 반복 JSON/array 할당 축소; 주 계획 지연의 주원인은 아님 |
| 베드 저장 | scalar 갱신에도 전체export, 최근 저장 약0.2초 | 같은 revision의 geometry/transform 분리 export |

모델·카메라·계획기 상주화, D405 단일촬영 재사용, world mesh shallow-copy, bed-only MoveIt MOVE, 표면당800점 표시 제한은 **이미 구현된 내용**이다. 이번 성과로 중복 계산하지 않는다. 단일 스레드 BLAS 제한을 전역 해제하지 않고 병렬성이 확인된 경로에만 CPU를 배분했다.

## 계획기 준비 및 실제 런타임 적용

기존 resident worker의 준비 실패/MoveIt 설정 변경을 작업의 첫 준비 단계에서 회복하도록 했다. 준비된 worker는 재사용하고, 준비되지 않았으면 기존 reload 경로로 다시 띄운다. 작업 도중 임의 재시작이나 후보/탐색 시간 축소는 추가하지 않았다. 준비 과정의 startup/parameter/native-load/check 시간과 오류를 상태에 분리해 기록한다.

취소 직후 촬영으로 진행하는 경로, 로그 저장 실패가 프로세스 정리를 막는 경로, 설정 확인 실패 뒤 ready가 남는 경로까지 오프라인 회귀로 확인했다. 관련 Python 77개와 전체 해당 패키지 네이티브 CTest 13개가 통과했다. 격리된 실제 native worker에 `warm`을 두 번 보내 resident 재사용을 확인했고, 설정 변경 뒤 `configuration_ready:false, reload:true`를 확인했다. 계획/장비 호출은 하지 않았다.

소스와 네이티브 바이너리를 함께 적용했다. 새 운영 이미지에서도 같은 protocol 검사를 통과했고, warm 확인은 2.476ms / 1.472ms였다. **예열 비용 자체가 없어졌다는 의미는 아니다.** 재기동이 필요할 때 그 대기를 촬영/모션 전에 처리하고 상태를 알 수 있게 한 것이다.

- `rebot-tasks:jazzy`: `sha256:1fabdea85f2e5edad7b0bd54b1a8736afcea87a74e6e26db4343793d44a39c7b`
- source/native build ID: `e29d6e3ae6e9655926bf9ebaf08d68954f6cfff989f43481cc74b42833839d3a`
- 이전 이미지: `rebot-tasks:before-planner-readiness-20261209`에 보관.
- 기존 이미지의 entrypoint/environment 등 runtime config 동일. 테스트 컨테이너의 ROS domain/명령을 운영 이미지에 넣지 않았다.
- 운영 서비스 재시작이나 장비 실행은 하지 않았다. 새 이미지는 준비되어 있으나, 후속 기동 감사에서 기존 중지된 `rebot-task-console`은 구 이미지(79c6da2576b6)에 남아 있고 `ensure_editor_running()`은 이를 `docker start`로 재사용하는 것을 확인했다. 따라서 이 자동 시작 경로에는 새 native 바이너리가 아직 적용되지 않는다. 최신 이미지로 컨테이너를 재생성하는 배포 연결이 추가로 필요하다. 앞선 “다음 정상 시작 때 사용” 설명을 정정한다.

## GPU 비교 결과와 남은 조건

NVIDIA GB10에 공식 cuMotion 2.0.0 / CUDA 13.0 aarch64를 별도 설치했다. 예제 로봇의 GPU 계획은 성공했지만 **실제 장비의 GPU 계획은 아직 성공하지 않았다.** 따라서 현재 CPU 플래너를 GPU로 교체하지 않았다.

실제 저장 장면·관절 한계·반대팔 상태·부착 시편·ACM에서 GPU용 모델을 변환했다. 전체 링크의 FK는 MoveIt 대비 최대 행렬 원소 오차 4.17e-15 이내였다. GPU의 구 형상과 SDF는 경로 제안용이고, 반환된 경로는 원래 FCL 형상/0.002rad 기준을 통과해야 한다. 원본 충돌모델이나 수용 기준은 바꾸지 않았다.

저장된 왼팔 경로의 4개 시작/목표 관절쌍을 각 3회 비교했다. 이 시험은 **하나의 초기 장면을 사용한 12개 joint-goal 요청**이며 전체 MTC의 단계별 ACM/attachment 변경을 재생한 벤치마크가 아니다.

| 비교 | 유효 경로 | 시간 해석 |
| --- | ---: | --- |
| 현행 CPU OMPL + 원래 FCL 판정 | 12/12 | 이 소규모 비교의 단일 구간 중앙값 약1.09초 |
| cuMotion GPU + 변환된 장비 형상 | 0/12 | 성공 경로가 없어 속도 배수 산정 불가 |

GPU 변환 실험에서 전체 형상을 모두 구로 넣으면 공유메모리 자원 오류가 났다. 정적 장면을 10mm SDF로 분리하고 로봇 구를 3,760개로 구성한 경우에도 SDK의 `atemporal_path_collision_validation.cu:921`에서 CUDA invalid argument가 발생했다. 일부 HOME 시작/목표는 구 근사 형상에서 `left_link4`–`left_link2` 자기충돌로 거절됐다. 원래 FCL에서는 풀리는 요청이다. ROS와 분리한 순수 Python GPU 프로세스 및 NVIDIA Jetson용 validation batch 설정에서도 같은 실패를 재현했다.

GPU 후속 필수 작업은 이 로봇의 좁은 자기 간격을 보존하는 전용 구 충돌모델 제작과 GB10에서 해당 모델 크기에 맞는 SDK 경로 검증 설정 확인이다. 실패를 숨기거나 자기충돌을 무시해 성공률로 세지 않았다. 구체적인 비교 입력/출력과 실험 코드는 `work/motion-gpu/`에 보관했다. optional GPU backend의 운영 연결은 유효 경로 비교가 통과하지 않아 미완료다.

## 재현 자료

- `.runtime/planning-performance-20261209/`: 직전 exact reuse 전후.
- `.runtime/planning-performance-followup-20261209/`:20 CPU·native regression·원본plugin backup·application hash.
- `.runtime/performance-audit-20261209/icp.md`, `icp-change/`: ICP 전후 full replay, test output, 원본 source와patch.
- `.runtime/performance-audit-20261209/pipeline.md`: 카메라·모델·MTC·API·RViz 감사 및 과거/현행 코드 구분.
- `.runtime/pick-planner-readiness-20261209/`: Python/native 회귀, 운영 이미지 적용 내역, 실제 worker protocol 결과.
- `work/motion-gpu/`: 별도 GPU SDK/venv 및 격리 비교 실험. NVIDIA binary는 저장소 소스에 포함하지 않는다.
