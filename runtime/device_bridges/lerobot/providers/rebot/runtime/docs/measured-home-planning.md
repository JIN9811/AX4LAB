# 실측 홈 자세에서 MoveIt 계획 복구

현재 동작은 아래 **2026-11-03 HOLD 겹침 조건 수정** 및 **2026-11-13 한쪽 팔 Go Home 거절 수정**을 함께 적용한다. 앞부분은 2026-10-30의 원인과 검증 이력이다.

## 원인과 변경 경로

- `src/rebot_pinocchio_kinematics/src/plugin.cpp`: 실측 joint2가 공식 하한 0보다
  조금 작으면 정확한 IK가 초기값 검사에서 즉시 실패했다. 이제 정확한 planning
  IK의 수치 초기값만 한계 안으로 투영한다. FK와 제한된/approximate VR IK의
  기존 검사는 유지한다. 원본 센서 값, 영점, 관절 한계는 수정하지 않는다.
- `src/rebot_pinocchio_kinematics/src/measured_start_bounds.cpp`: 계획 요청 사본에서
  회전관절의 최대 0.05 rad 초과만 투영한다. 더 큰 초과/비정상 값은 거절한다.
  실제 planning scene의 관측값은 그대로다. 이 허용치는 프로젝트 정책이며
  Seeed 공식 허용치가 아니다.
- 정상 접힌 자세에서 왼팔 link2–link5 collision mesh의 약 0.328mm 겹침이
  검출되어 `CheckStartStateCollision`이 계획을 거절했다. 실제 접촉이 없다는
  계측 증거는 없으며, 정상 자세라는 사용자 확인에 따른 제한적인 복구 정책이다.
- `src/rebot_vr_mock/rebot_vr_mock/planning_home.py`: **명시적으로 사용하는 계획
  세션만** 두 팔의 link2–link5를 탐색용 SRDF에서 허용하고 아래 검증기를 함께
  설치한다. 일반 모델/VR 경로에는 적용하지 않는다. 검증기 없이 이 SRDF만
  가져다 쓰면 안 된다.
- `src/rebot_pinocchio_kinematics/src/home_contact_validation.cpp`: 최종 시간 매개화
  이후 두 collision pair 검사를 다시 켜고 원래 충돌 모델로 경로를 재검사한다.
  시작 겹침은 해당 pair의 0.5mm 이하만 허용하고, 시작보다 깊어지는 접촉,
  새 충돌, 불일치하는 경로 시작, 관절 한계 위반은 실패로 돌려 궤적을 삭제한다.
  최대 관절 간격 0.002rad로 샘플링한다. 이는 이산 모델 검사이며 실제 로봇의
  연속 충돌 안전성을 보증하지 않는다. 0.5mm는 공식 수치가 아닌 제한된 프로젝트 정책이다.

현재 물리 planning 세션은 `.runtime/planning/physical-planning.launch.py`에서
`measured_home_planning`을 호출한다. 이 세션 파일은 Git 배포 대상이 아니며,
재사용 시 원래 SRDF와 MoveIt 설정을 이 함수에 **함께** 전달해야 한다.
GraspNet의 별도 domain 74 프리뷰는 이번 세션에서 종료했다.

## 검증

- 변경 전: 양팔 원본 실측 seed IK 실패, 한계 안 seed만 성공. 왼팔 Plan 충돌 실패.
- 변경 후: 양팔 원본 실측 seed IK 성공. 현재 실측 시작에서 Plan-only 성공:
  left 12 points / right 11 points, error code 1. 이 시험은 Execute하지 않았다.
- RViz 왼팔 interactive marker를 FK 기반 목표로 옮기고 원래 목표로 복원:
  목표 위치 오차 약 0.081mm. 물리 모터 명령 없이 확인.
- C++ 82 FK/IK 사례 + 시작값 투영 + 작은 홈 겹침 경로 허용 + 접촉 악화 및
  시작 불일치 경로 거절 테스트 통과. Python 관련 테스트 6개 통과.

## 실행 오류와 이번 세션 복구

점검 중 motor gate가 내려간 동안 RViz의 Plan+Execute가 가상 JTC만 진행했다.
이어진 Execute에서 가상 목표와 실물이 벌어져 `Invalid planning support torque`
검사가 실물 출력을 막았다. 이는 위 Plan-only/marker 시험이 모터를 움직였다는
뜻이 아니다. `hardware_sink`는 HOLD를 유지했고 토크 OFF를 보내지 않았다.
기존 오류 저장 코드는 마지막 acknowledged HOLD 목표를 디스크에서 지우므로,
사용자에게 받침을 요청했다. 양팔 지지 확인 후 기존 서비스로 양팔 torque OFF
확인 → reset_errors/both의 stopped/fault-free 확인 → torque ON measured-position
HOLD를 수행했다. 실행 gate를 RViz보다 먼저 시작하고, 실측 상태로 가상 JTC를
새로 초기화해 연결했다. 최종 fault는 빈 문자열, enabled=true, feedback_errors={}다.
이번 복구 후 실물 Execute 동작 시험은 별도로 하지 않았다. 가상 JTC와 실물의
동작 성공을 동일시하면 안 되며, gate가 없는 상태에서 가상 Execute한 후 그대로
실물에 재연결하면 안 된다. 오류 시 HOLD 목표 저장 삭제 정책은 이번에 변경하지 않았다.

최종 재동기화 후 재검증: S1 이외 관절을 고정한 목표(각도 허용오차 1e-8rad)로
양팔 Plan 성공(left 12/right 11 points). 일반 ±0.001rad 목표 허용오차에서는
플래너가 선택한 손목 변화가 시작 겹침을 깊게 하면 최종 검증에서 거절될 수 있다.
이 경우 검증기를 우회하지 말고 접힘이 풀리는 목표를 사용해야 한다.
이후 사용자가 RViz에서 실행한 왼팔 궤적을 관측했고, 2초간 실측 joint2가
0.649→0.892rad, joint3가 0.486→0.661rad로 변화했다. 컨트롤러 Execute 성공과
fault 빈 문자열/feedback_errors={}를 확인했다. 오른팔은 Plan-only 확인 범위다.


## 2026-11-03 HOLD 겹침 조건 수정

### 왜 필요한가

계획은 실측 각도를 새 목표로 덮어쓰지 않고 기존 지지 명령(HOLD)에서 출발한다.
이는 정지 자세에서 생긴 작은 추종 오차를 지워 지지 토크가 바뀌는 문제를 피하기
위한 기존 동작이다. 저장된 실제 상태를 동일한 FCL 모델에 넣으면 실측은 무충돌이지만,
HOLD 목표에서는 왼팔 link2–link5 0.658 mm, 오른팔 1.925 mm 겹침이 계산됐다.
전 관절의 HOLD–실측 차이는 약 0.36° 이내였다. 기존의 일률적인 0.5 mm 시작 한도는
이 상태에서 **겹침을 줄이는 경로까지 전부 거절**했다.

### 변경 전후와 적용 경로

- `src/rebot_pinocchio_kinematics/src/home_contact_validation.cpp`: 기존 0.5 mm
  이하 정책은 유지한다. 이를 넘는 경우에는 아래 조건을 모두 만족하는 물리 계획만
  탈출 경로로 심사한다. 모터 목표, 실측 값, 게인, 지지 토크, 영점, 일반 URDF는
  수정하지 않는다.
- `src/rebot_pinocchio_kinematics/src/home_contact_policy.hpp`: 접촉 깊이의 NaN,
  무한대와 음수도 거절한다. 새 접촉과 깊이 증가를 거절하는 공통 판정은 유지한다.
- `src/rebot_pinocchio_kinematics/test/check_home_recovery.cpp` 및
  `test/fixtures/home_recovery/`: 실제로 저장한 두 팔의 실측/HOLD로 플러그인을
  직접 불러와 FCL 회귀 검사를 수행한다. 하드웨어나 궤적 실행 클라이언트는 없다.
- `src/rebot_vr_mock/rebot_vr_mock/planning_home.py`: 정책 설명 주석만 갱신한다.
  탐색 중 두 pair를 허용하고 최종 검증에서 원래 충돌 검사를 복원하는 구조는 같다.

HOLD 탈출 조건:

1. 물리 실행용 계획 세션이며, 두 팔의 `/hardware/joint_states`와
   `/hardware/accepted_targets`가 송신 시각·수신 시각 모두 100 ms 이내여야 한다.
   계획 서비스가 오래 실행되어도 이 피드백은 별도 Reentrant callback group에서 받는다.
2. 12개 팔 관절의 요청 시작점은 현재 HOLD와 1e-6 rad 이내로 같고,
   실측과는 각각 1° 이내여야 한다. 네 손가락 변수도 실측과 0.1 mm 이내여야 한다.
   빠진 값·NaN·미래 시각·오래된 피드백은 허용하지 않는다.
3. 처음 겹치는 pair는 좌우 `link2–link5`만 가능하다. 그 팔의 joint2/3는
   실측과 HOLD 모두 ±0.05 rad 안의 접힌 자세여야 하고, **실측 상태는 전체
   원래 충돌 모델에서 무충돌**이어야 한다. 이 수치는 프로젝트의 제한적 복구 정책이며
   제조사가 제공한 충돌 허용치나 실물 접촉 부재의 보증이 아니다.
4. 시작점부터 최종점까지 관절 간격 최대 0.002 rad로 검사한다. 겹침 깊이는
   직전까지의 최소 깊이보다 커질 수 없다(수치 오차 1e-9 m). 해소된 pair가 다시
   나타나면 거절한다. 이동한 팔은 최종점에서 해당 접촉을 완전히 해소해야 한다.
   움직이지 않은 반대팔의 기존 겹침은 같은 깊이로 유지될 수 있다.
5. 다른 링크·테이블·환경 물체의 새 충돌, 경로 첫점의 점프, 관절 한계에서 더
   벗어나는 동작은 계속 거절한다. 손가락 단독 그룹으로 이 예외를 사용할 수 없다.

따라서 한도를 2 mm 등으로 전역 확대하거나 link2–link5를 항상 무시하는 변경이 아니다.
실측에도 충돌이 있으면 이 추가 예외를 사용하지 않는다. RRTConnect가 겹침을 잠깐
늘렸다가 빠져나오는 후보를 만들면 최종 검증에서 실패할 수 있다. 실패한 후보를
실행하거나 검사를 우회하지 않는다.

### 검증과 재현

기존 코드에서는 저장 상태의 탈출 경로가 거절되는 것을 먼저 재현했다. 변경 후
양팔 탈출 성공, 명령 불변, 더 깊어지는 경로/재진입/미탈출/새 장애물/첫점 점프/
누락·노후·미래·불일치 피드백/실측 충돌/1° 초과 오차/NaN 거절을 확인했다.
250 ms 계획 서비스가 기본 callback group을 점유해도 피드백이 갱신되는 회귀 검사도
통과했다. 기존 82개 FK/IK 수용 검사와 관련 Python 검사 30개도 통과했다.
독립 ROS domain의 실제 OMPL 계획에서도 양팔 탈출 경로가 생성됐다.

다음 회귀 명령은 모터에 명령을 보내지 않는다. 모델은 현재 소스로 생성하므로,
모델 형상이 바뀌면 저장 fixture가 더 이상 같은 접촉을 만들지 않을 수 있다.

```bash
# rebot-planning 컨테이너 안, 소스 빌드 후 실행
source /workspace/install/setup.bash
export ROS_DOMAIN_ID=178
export PYTHONPATH=/workspace/src/rebot_vr_mock:${PYTHONPATH:-}
python3 - <<'PYCODE'
from pathlib import Path
from rebot_vr_mock.model import build_model
from rebot_vr_mock.planning_home import recovery_planning_model
root = Path('/workspace')
f = root / 'src/rebot_pinocchio_kinematics/test/fixtures/home_recovery'
def read(name):
    return {k: float(v) for k, v in (line.split() for line in (f/name).read_text().splitlines())}
a, h = read('actual.txt'), read('held.txt')
actual = {s: [a[f'{s}_joint{i}'] for i in range(1, 7)] for s in ('left', 'right')}
held = {s: [h[f'{s}_joint{i}'] for i in range(1, 7)] for s in ('left', 'right')}
urdf, srdf = build_model(root / 'src/rebot_vr_mock/vendor')
urdf, _ = recovery_planning_model(urdf, actual, held)
out = root / '.runtime/home-recovery-test'
out.mkdir(exist_ok=True)
(out/'model.urdf').write_text(urdf)
(out/'model.srdf').write_text(srdf)
PYCODE
ros2 run rebot_pinocchio_kinematics check_home_recovery \
  /workspace/.runtime/home-recovery-test/model.urdf \
  /workspace/.runtime/home-recovery-test/model.srdf \
  /workspace/src/rebot_pinocchio_kinematics/test/fixtures/home_recovery/actual.txt \
  /workspace/src/rebot_pinocchio_kinematics/test/fixtures/home_recovery/held.txt
```


### 실제 실행 확인 (2026-11-03)

- 수정 라이브러리를 실제 bind-mounted 작업공간에 적용하고 기존 HOLD 보존
  lifecycle로 재시작했다. 전후 12개 팔 관절의 retained HOLD 목표가 동일함을 확인했다.
- 현재 실측 상태에서 스캔 계획 6개(left 1/right 5)가 통과했다.
- 물리 작업 `025a37473d714196894a5536733b55ac`에서 오른팔 촬영 위치 이동 3회가
  모두 MoveIt `SUCCEEDED` / code 1로 완료됐다. 이 중 2개 시점에서 저울 관측이
  유효했다. 위치 갱신은 `Inconsistent pose across captures`로 거절됐으며 기존
  저울 위치를 유지했다. 두 시점의 yaw 추정은 약 −7.1°와 +6.7°로 달랐다.
  이는 별도의 영상 기반 방향 추정/보정 문제이며 이번 충돌 조건 수정에서 임계치를
  느슨하게 만들지 않았다.
- 이후 공식 zero home 목표로 오른팔·왼팔 복귀 실행을 모두 완료했다. 복귀 직후
  최대 관절 오차는 오른팔 0.874°, 왼팔 0.464°로 기존 1° 도착 기준 안이었다.
  최종 모터 fault는 빈 문자열, 양팔 tracking=false, enabled=true,
  gravity_ready=true였다. 토크 OFF는 보내지 않았다.
- 상세 작업 결과·회귀 로그·복귀 결과는 실행 머신의
  `work/home-overlap-20261103/result.json` 및
  `.runtime/home-overlap-test/`에 보관한다. 이번 요청에서는 커밋/푸시하지 않았다.


## 2026-11-11 Go Home 뒤 RViz 목표 갱신

Go Home은 실제 팔을 홈으로 이동했지만 MotionPlanning의 편집 중인 목표는
이전 자세로 남아 있었다. 관측 당시 오른팔 HOLD joint2는 +0.000036658 rad였고,
RViz 오른쪽 목표 마커의 IK는 -0.030777725 rad였다. 왼팔 마커만 옮겨도
`both_arms` 요청은 이 오래된 오른팔 목표를 함께 포함해 공식 하한 0을
벗어나는 경로로 거절됐다. 시작 시 복구용 계획 모델의 하한은
-0.032937977 rad여서 IK/탐색은 가능했지만 최종 검증은 올바르게 차단했다.

`grasp_search.go_home`은 각 팔의 기존 실행 및 실측 확인을 통과한 뒤에만
작업 시작/완료 시각과 완료한 팔을 상태에 기록한다. RViz HomePanel은
첫 상태를 기준으로 보관하고, 이후 버튼/메뉴/CLI 작업의 새 완료를 받으면 MoveIt `MotionPlanningDisplay`의 공식 query-state
API로 해당 팔의 목표만 SRDF `home`으로 갱신한다. 다른 팔의 편집 목표,
그리퍼 목표, 실제 HOLD 시작점 및 실행 명령은 바꾸지 않는다. 일부 팔이
실패하면 성공이 확인된 팔만 갱신하며, 오래된/중복/미래 완료는 무시한다.
외부 `update_custom_goal_state` 토픽은 전체 현재 상태를 기초로 목표를
만들어 다른 팔의 편집을 지울 수 있으므로 이 패널에는 사용하지 않는다.

네트워크가 격리된 domain 182에 실제 모델/장면/HOLD를 복사해 검증했다.
정상 lift/base/home 계획은 15/15 성공했고, 음수 오른팔 목표는 5/5 거절됐다.
실제 RViz 마커 목표도 거절됐으며 오른팔 목표만 홈으로 갱신하고 왼팔
편집 목표를 유지한 계획은 5/5 성공했다. 모터 실행은 하지 않았다.
`check_home_goal_sync`는 부분 성공, 선택 범위, 그리퍼 보존 및 완료 상태
시각 처리를 검사한다. 기존 충돌/한계 검증은 유지되며 거절 로그에 관절,
이전/다음 값, 공식 한계, waypoint와 최종 값을 추가했다.

적용에는 planning worker의 Python 소스 재로드와 RViz 패널 공유 라이브러리
재로드가 필요하다. `home_contact_validation`의 새 로그는 move_group의
플러그인 재로드 후 적용된다. 이미 로드된 공유 라이브러리는 직접 덮어쓰지
말고 새 inode로 원자적으로 교체한 뒤 관련 프로세스를 재로드한다.

### 같은 날 양팔 홈 중단과 복구 기록

20:20:19 요청은 양팔 모두 성공했다. 이후 수동 양팔 이동을 마친 뒤
20:20:58에 요청한 `home_both`는 왼팔 복귀 도중
`Fault or other-arm movement during observation move`로 취소됐다.
모터 오류는 없었고, 탐색 작업자의 `recovery_required`와 owner HOLD가
남아 재시도가 막혔다. Go Home 변경 전 복사본과 비교하면 순차 복귀,
3° 도달 검사 및 공통 `moveit_motion.py`의 반대팔 변화 검사는 그대로였다.
새 변경은 성공한 팔의 완료 상태를 발행하고 RViz 목표를 홈으로 갱신하는 것이다.
기존 로그에는 중단을 유발한 관절과 변화량이 없으므로 정확한 관절이나
최근 변경과의 간접적 연관까지 단정하지 않는다.

토크를 유지한 채 기존 rearm과 대기 중인 탐색 worker 복구를 수행한 후
양팔 Go Home을 실행했다. 왼팔 최대 홈 오차 0.6372°, 오른팔 0.9912°로
각각 실측 확인을 통과했고 `HOME_DONE`, 오류 없음, 중력보상 정상으로 끝났다.
RViz·모터 owner 재시작 및 토크 OFF는 하지 않았다.

`moveit_motion.py`의 중단 조건과 허용값은 유지하고, 해당 조건이 발생하면
`MOTION_GUARD`에 관절명·기준값·현재값·차이·관측 시각·모터 오류를 기록하도록
진단만 추가했다. 기존 공통 이동/홈 검사 18개가 통과했다.
당시 상태와 재시도 관측은 `work/home-guard-20261111/`에 보관한다.

### 시작 직후 RViz가 다시 열리는 원인 (2026-11-11)

20:35:03 첫 모델의 왼팔 2번 복구 하한은 −0.0001704428rad였고, 토크 ON 후
확정된 유지 목표는 −0.0002130932rad였다. 차이 약 0.00004265rad(0.00244°)로
`Manager.rearm()`의 모델 검사에서 벗어나 20:35:24에 전체 컨테이너와 RViz를
다시 시작했다. 사용자가 본 것은 RViz 창의 재시작이었다.

`recovery_planning_model()`에서 이미 관측된 범위 초과에만 0.001rad의
측정 여유를 둔다. 기존 복구 허용폭 0.05rad 밖으로 확장하지 않으며,
공식 URDF·모터 한도와 최종 경로의 원래 한도/안쪽 복귀 검사는 유지한다.
이렇게 시작 중 미세한 실측 변화만으로 두 번째 전체 시작이 발생하는 것을 막는다.
정상 범위의 관절은 그대로이며 큰 차이에서 기존 재구성 절차를 없애지는 않는다.
저장된 두 실측값을 사용한 재현 검사가 통과했다. 이 모델 생성 변경은 다음
정상 시작부터 적용하고, 적용 확인만을 위한 RViz 재시작은 하지 않는다.


## 2026-11-13 한쪽 팔 Go Home 거절 수정

이 절은 위 2026-11-03 조건 중 시작 자세 비교와 접힌 각도 가정을 대체한다.
현재 설정의 기본 홈 겹침 한도는 3 mm이며 이번 수정에서 늘리지 않았다.

실패 당시 실제 두 팔은 원래 FCL 모델에서 무충돌이었지만, 오른팔의 보존된 MIT
목표에서는 link2–link5가 약 3.596 mm 겹쳤다. 단일 팔 요청은 움직이는 팔만
HOLD로 치환하고 반대팔은 실측값을 유지한다. 검증기는 반대팔까지 HOLD와 정확히
같아야 한다고 요구했고, joint3가 ±0.05 rad 밖이라는 이유로도 탈출을 거절했다.
같은 각도를 왼팔 모델에 넣어도 같은 겹침이 나와 좌우 형상 차이는 아니었다.

- `src/rebot_pinocchio_kinematics/src/home_contact_validation.cpp`: 요청 그룹만
  HOLD와 1e-6 rad 이내 일치하도록 검사한다. 양팔 모두 시작–실측 및 HOLD–실측
  차이 1° 이내, 100 ms 피드백, 실제 전체 모델 무충돌 조건은 유지한다.
  joint2/3의 임의 접힘 각도 가정은 제거하고 실제 형상으로 판단한다.
  겹침 감소, 해소 후 재진입 금지, 새 충돌 금지, 첫 목표 보존 검사는 그대로다.
- `tools/home_motion.py`, `tools/grasp_search.py`: Go Home은 먼저 기존 경로를
  Plan-only로 검증한 뒤 같은 MoveIt ExecuteTrajectory로 실행한다. 계획 실패 시
  요청 사본의 해당 팔 link2–link5 충돌 검사를 켜 OMPL이 우회 경로를 찾도록 한다.
  시작 HOLD 자체가 겹친 경우 joint4/3/2 중 하나를 실측 방향으로 최대 1° 이내
  움직이는 분리 후보만 심사한다. 전체 궤적이 HOLD와 후보 목표 사이 구간 안에
  있어야 하며 기존 응답 검증기를 통과한 후보만 실행한다. 이후 홈 경로를 새로
  계획한다. 후속 계획 실패 시 그 지점에서 HOLD하며 토크를 풀지 않는다.
- `tools/moveit_motion.py`: 반환된 계획 실패를 `PlanningFailure`로 구분한다.
  MoveIt은 응답 검증 실패를 `99999`로 감싸 반환하기도 한다. 통신 오류, 취소,
  PREEMPTED, 실행 실패에서는 홈 복구 재시도를 하지 않는다. 실행 직전 반대팔
  변화도 기존 0.02 rad 기준으로 다시 확인한다. 전역 ACM, 집게 목표, MIT 게인,
  영점, CAN 소유권은 변경하지 않는다.

검증: 실제 실패 상태와 UTM/테이블 장면을 네트워크·장치가 없는 ROS domain 188에
복제했다. 기존 직행 홈 경로는 충돌 증가로 거절되며, 수정 경로는 약 0.36°의 손목
분리와 충돌을 피하는 홈 계획으로 성공했다. 실제 MoveGroup plan-only 액션과
`home_motion`을 연결하고 실행 단계만 가상 상태 갱신으로 대체했다. 실물 Go Home
실행 성공을 뜻하지 않는다. C++ 양팔 회귀, 기존 HOLD 복구 회귀, Python 관련
79개 테스트를 통과했다.

회귀 파일: `tests/test_home_motion.py`, `tests/test_go_home.py`,
`src/rebot_pinocchio_kinematics/test/check_scoped_home.cpp`,
`test/fixtures/scoped_home/`. 해당 fixture는 당시 설치·관절 모델의 기록이다.
