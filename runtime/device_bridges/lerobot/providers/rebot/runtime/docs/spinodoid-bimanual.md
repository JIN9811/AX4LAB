# Spinodoid 6면 배치와 양팔 인계 — 가상 검증

2026-11-06. `Spinodoid_00_15_15_SEED_02.stl`의 6면을 각각 위로 향하게 놓는다. **실제 MoveIt IK·OMPL·Cartesian·충돌 검사로 계획한 관절 경로를 가상으로 재생**한다. 물리 시뮬레이터의 접촉/마찰/미끄러짐 검증이나 실제 카메라 자세 추정·실물 실행은 아니다.

## 모델과 목표

- 사용자 확인 출력 크기: 25.6 × 25.6 × 25.6mm.
- STL 원본 좌표: 각 축 0~1. `0.0256 m/unit`로 변환한다. 기존 Gyroid의 `0.001`을 적용하면 1mm로 잘못 계산된다.
- SHA256: `fe7a9105dc80ee461358dca72826f1e23b545e50e09ae67c410e8552ed394ea4`.
- 형상: 71,280 삼각형, 연결 성분 1개, 경계 edge 0개. 원본을 변형하지 않는다.
- 면 번호: 1=+X, 2=−X, 3=+Y, 4=−Y, 5=+Z, 6=−Z. **선택 면의 바깥 법선이 위(+world Z)를 향한다.** 실제 물체의 임의 번호를 자동 판별했다는 뜻은 아니다.
- STL 시각화는 원본 mesh를 쓴다. 충돌에는 모델 크기와 방향이 일치하는 25.6mm 외접 박스를 쓴다. 내부 구멍을 집기 공간으로 가정하지 않는다.
- 가상 시작 물체: 중심 `(0.40, -0.12, 0.0130)m`, 회전 identity. 카메라 실측이 아닌 알려진 시험 자세다.
- 주황색 공: 바닥면 중심 XY, 지지면 높이 Z. 기본 `(0.45,0,0)m`. Set Z = 0은 상판으로 맞춘다.

![6면](../assets/spinodoid/six-faces.png)

## 흐름

1. 공식 모델의 양팔 home에서 오른팔이 접근하고 시편을 잡아 든다.
2. 직접 놓을 수 있으면 한 팔 경로를 우선 검사한다. `--handover`는 양팔 인계를 반드시 포함한다.
3. 두 팔이 함께 닿는 인계 위치·물체 회전·받는 집게의 방향을 탐색한다.
4. 주는 팔 운반 → 받는 팔 사전 접근 → 직선 접근 → 받는 집게 닫기 순서로 계획한다.
5. 받는 집게가 가상 목표 폭에 도달한 뒤 `T_receiver_object = inverse(T_world_receiver) × T_world_donor × T_donor_object`로 부착 대상을 변경한다. 물체의 월드 자세는 유지된다.
6. 주는 집게 열기 → 물체와 주는 손가락의 접촉 예외 해제 → 후퇴·홈복귀한다. 직선 후퇴가 IK 한계에서 막히면 충돌을 계속 검사하는 OMPL 관절 경로로 빠져나온다.
7. 받는 팔이 선택 면을 위로 맞추고 공 위로 운반 → 수직 하강 → 4mm 간격에서 열기 → 가상 안착 → 후퇴·홈복귀한다.

양팔끼리, 손가락끼리, 카메라·마운트·테이블과의 충돌은 유지된다. 물체-손가락 접촉만 해당 집기 단계에 허용한다. 손가락은 공식 단일 모터 모델의 0.05:0.0715 이동 비율을 따른다. 실물 접촉/파지 신호는 이 가상 경로에 연결하지 않았다.

## 명령

```bash
# 새 가상 창·MoveIt·재생 서버 시작. 실물 제어기는 시작하지 않는다.
rebot-reorient start

# 6면 모두 계획. 한 팔로 가능하면 직접 배치.
rebot-reorient plan

# 6면 모두 양팔 인계를 포함해서 계획.
rebot-reorient plan --handover

# 작업 상태 확인. plan/replay는 요청을 큐에 넣고 즉시 반환한다.
rebot-reorient status

# 검증한 경로 6개를 순서대로 가상 재생.
rebot-reorient replay

# 특정 면 하나 재생: 예를 들어 1번(+X)이 위로 향하게 놓기.
rebot-reorient replay --face 1

# 가상 작업 중지 / 가상 세션 전체 종료.
rebot-reorient pause
rebot-reorient stop
```

RViz 공 우클릭 **Set UP face number (current: N)…**에서 1~6을 입력한 뒤 **Pick and place here (UP face N, virtual)**를 누르면 그 점과 면으로 가상 집기·배치를 재생한다. 번호 입력 자체는 재생하지 않는다. XYZ와 선택 면은 `.runtime/reorient/point.json`에 저장하고, 드래그·재시작 후 유지한다. 전체 계획·양팔 강제 계획·전체 재생 메뉴도 유지한다. 공을 옮기거나 시편의 크기·배율·원본 경계 설정이 바뀌면 저장 경로를 재사용하지 않고 새로 계획한다. 전체 계획은 한 면에서 경로를 찾지 못해도 나머지 면을 계속 검사하고 `plan-summary.json`에 면별 실패를 남긴다. 작업 중 공 편집과 중복 작업 요청은 거절한다. 한 사례의 재생 시작은 가상 물체와 관절을 시험 초기 상태로 초기화한다.

가상 재생 기본 배속은 3배이며 `start --speed 1`로 원래 계획 시간을 쓸 수 있다. 배속은 화면 재생만 바꾼다. 데스크톱 없는 검증은 `start --headless`를 쓴다.

## 격리와 구현

전용 컨테이너 `rebot-reorient-virtual`, ROS domain **176**. domain 73 실물, domain 175 기존 가상 검사와 구분한다. `allow_trajectory_execution=false`, CAN 장치·모터 상태 경로를 mount하지 않으며 실행 액션 클라이언트와 토크 제어 인터페이스를 만들지 않는다. 기존 물리 MoveIt의 MeasuredStartBounds 어댑터는 이 가상 계획에 설치하지 않아 각 후속 계획이 직전 가상 경로 끝에서 이어진다. 물리 모델·제어 파라미터는 수정하지 않는다.

- `bimanual_reorient.py`: 면 회전, metric geometry, 부착 좌표 변환, 가상 경로 검증.
- `reorient_planner.py`: 실제 MoveIt 서비스와 단계별 장면/집게/관절 경로.
- `reorient_task.py`: 직접 배치·한 번/두 번 인계 후보 탐색.
- `reorient_virtual.py`: 단일 가상 관절 발행자, RViz 공/메뉴, mesh 표시, 재생.
- `reorient_virtual.launch.py`, `reorient.py`: 격리 실행과 시작·정지·명령.
- `.runtime/reorient/face-N.json`: 모델 해시, 목표점, 각 단계 관절/물체/소속/시간, 최종 포즈. 다른 모델·목표점·끊어진 경로는 재생 전에 거절한다.

## 검증 결과

6면 모두 **양팔 인계를 포함하는 전체 계획**을 생성했다. 1·2·3·4·6번은 오른팔→왼팔 한 번, 5번은 오른팔→왼팔→오른팔 두 번 인계했다. 한 팔로 가능한 5번 면도 강제 인계 검사에서 제외하지 않았다.

최종 저장 경로를 관절 0.015rad 이하/집게 1mm 이하 간격으로 나눠 **9,070개 상태**를 다시 검사했고 충돌 검사를 통과했다. 관련 회귀 테스트 76개도 통과했다. RViz 세션에서 여섯 경로를 연속 재생하여 전부 완료했고, 단일 관절 발행자·메뉴 11개·실물 실행 비활성 상태를 확인했다. 모든 면의 물체 법선이 위를 향하고, 가상 안착 후 바닥 높이가 Z=0이며, 인계 전후 월드 변환이 부동소수점 오차 이내에서 유지됐다. 근거는 작업 폴더의 `work/spinodoid-bimanual-20261106/audit-results.json`, `verified/face-N.json`에 있고, 현재 재생 경로는 `.runtime/reorient/face-N.json`에 있다. 이 수치는 **CAD와 가상 관절값 기준**이다.

실물 전환에는 새 시편의 RGB-D 자세 정합, 집기 접촉·미끄러짐 확인, 인계 양쪽 파지 상태, 동작별 하중 검증이 남아 있다. 화면에서 인계가 끝났다고 실물 파지가 입증된 것은 아니다. 실물 `config/foundationpose.json`도 Spinodoid의 같은 mesh·SHA·배율 0.0256으로 갱신했다. 실물 검색 RViz의 놓기 공에는 기존 Place를 유지하고, 별도 `with UP face N` 계획/실행 메뉴에 숫자 면 입력을 연결했다([사용법](held-placement.md)). 현재 실물 실행은 새로 인식해 잡은 시편의 한 팔 직접 배치이고, 위의 양팔 인계 재생을 실물로 실행하는 기능은 아직 연결하지 않았다.

## 참조

- [MoveIt 공식 양팔 구성](https://moveit.picknik.ai/main/doc/examples/dual_arms/dual_arms_tutorial.html): prefix, 독립 팔 그룹과 공유 planning scene 구조.
- [MoveIt 공식 MTC pick-and-place](https://github.com/moveit/moveit2_tutorials/blob/main/doc/tutorials/pick_and_place_with_moveit_task_constructor/pick_and_place_with_moveit_task_constructor.rst): 접근·집기·부착·이동·해제 단계 및 접촉 예외 범위. 이번 구현은 기존 Python MoveIt 서비스 경로를 재사용하며 MTC 실행기를 새로 설치한 것은 아니다.
- [ROSCon 2018 MoveIt Task Constructor](https://roscon.ros.org/2018/presentations/ROSCon2018_MoveitTaskPlanning.pdf): handover와 소유 손 변경을 포함한 단계별 작업 구성.
- [NVIDIA FoundationPose](https://github.com/NVlabs/FoundationPose): CAD 기반 6D 자세 추정. 이번 가상 검증에서는 인식 성공으로 간주하지 않고 알려진 CAD 자세를 입력으로 사용했다.
