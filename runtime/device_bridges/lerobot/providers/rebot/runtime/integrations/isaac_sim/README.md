# AX4LAB · Isaac Sim execution

기존 AX4LAB 작업 API, BT.ROS2, 네이티브 MTC와 MoveIt 설정을 Isaac Sim 6.2 PhysX에 연결한다. 웹의 기존 `simulation` 모드는 순서 검사용이다. 이 연결은 공통 콘솔 **8787 독립 MTC의 Isaac 실행 대상 / planning 모드**에서 실제 물리 시뮬레이션을 실행한다.

```text
독립 MTC (:8787, target=isaac) → 내부 실행 대상 라우터 (:8790)
  → 기존 작업 API / BT / MTC → MoveIt OMPL
  → FollowJointTrajectory → PhysX articulation drives
  ← measured joint_states / clock / action feedback

RTX RGB + depth + camera_info + optical TF → ROS 2 perception input
```

## 실행

현재 워크스테이션에는 `~/.local/bin/ax4lab-isaac` 진입점이 설치돼 있다. 다른 체크아웃에서는 `python3 integrations/isaac_sim/control.py`를 같은 인자로 실행한다.

```bash
ax4lab-isaac start --gui                   # Isaac 창 + 전경 카메라 1대
ax4lab-isaac start --gui --cameras all --specimen # 손목 2대와 시험 큐브도 포함
ax4lab-isaac start --gui --cameras all --printer-specimen printer_right # 50×50×50 mm 기존 gyroid
ax4lab-isaac status
ax4lab-isaac stop
ax4lab-isaac restart --gui --cameras front
```

`--gui`를 빼면 headless, `--cameras off`면 렌더 카메라를 만들지 않는다. 기본 카메라는 전경 640×480 한 대, 선택 손목 카메라는 각각 320×240이다. RGB-D는 5 Hz 이하로 발행하고 최신 프레임만 보관한다. 전체 프레임/점군을 디스크에 계속 쌓지 않는다.

필수 조건: 설치된 Isaac Sim 6.2 (`ISAAC_SIM_PATH`로 변경), Docker 이미지 `rebot-tasks:jazzy`, 현재 작업공간의 `install/`, Node/npm과 `console/web`의 설치된 의존성(`npm ci`), 인접 `ax4lab-workcell`의 USD·URDF·SRDF, 실행 중인 AX4LAB scene API. 시작할 때 현재 웹 소스를 전용 `.runtime/isaac-execution/web`에 빌드하며 실물 콘솔의 `dist`는 변경하지 않는다. 자산 디렉터리는 `AX4LAB_SCENE_ASSETS`로 지정할 수 있다. 시작 시 scene API에서 장비 배치와 프린터 베드 리비전을 고정하여 PhysX와 MoveIt이 같은 스냅샷을 사용한다. 실행 중 실측 배치 변경은 자동으로 끼워 넣지 않으며 재시작으로 반영한다.

Isaac / MoveIt / console은 **ROS domain 75**, 실물은 기존 **domain 73**이다. 장치·CAN·시리얼을 마운트하지 않는다. 종료는 `ax4lab-isaac-*` 라벨 컨테이너와 해당 Isaac 프로세스 그룹만 정리한다. 시작 중 실패해도 부분 실행 자원을 정리한다. 실물 `rebot-planning`이나 `rebot-task-console`을 종료하지 않는다.

## 웹과 작업

- 독립 MTC <http://127.0.0.1:8787/>에서 실제 로봇과 Isaac Sim 실행을 선택한다. Virtual Lab에는 MTC를 넣지 않으며 향후 매니퓰레이션 에이전트와 연결한다. `?target=physical` 또는 `?target=isaac`으로 처음 조회할 대상을 선택한다.
- **모든 작업**의 공통 도구에 `실제 로봇 실행`과 `Isaac Sim 실행`이 함께 표시된다. 계획 전용으로 저장한 작업은 해당 대상의 `계획` 버튼으로 표시한다. 선택/열기/전환만으로 모드나 작업 정의를 바꾸지 않는다.
- 상단의 실물/Isaac **연결 상태와 재연결**은 각각 독립적이다. 실물 재연결은 기존 MTC 연결을 복구하며 모터·토크·제어기를 재시작하지 않는다. Isaac 프로세스/콘솔이 끊기거나 물리 실행 준비가 풀렸으면 소유한 가상 실행기만 재시작한다. HTTP 연결만 살아 있는 오류 상태도 복구 대상이다. 중단된 실행은 완료로 표시하지 않고 원래 상태와 미확정 결과를 기록한다.
- 저장 작업의 원본은 기존 8787 API에 한 벌만 유지한다. Isaac 실행 시 선택한 ID와 리비전의 정확한 사본을 8789에 설치한다. 취소·일시정지·결과는 실행을 시작한 대상에 귀속된다. Isaac 실패 시 실물로 대신 보내지 않는다.
- `rebot-tasks start` 또는 `ax4lab-isaac start`로 공통 gateway도 기동된다. 독립 관리: `PYTHONPATH=console python3 -m rebot_tasks.gateway_control start|stop|restart|status`. Gateway 정지는 로봇/가상 작업 종료 명령이 아니다.
- **8787**이 단일 관리 화면이다. 8790은 내부 라우터이고 브라우저 진입은 8787로 이동한다. 8789는 Isaac 실행 서버이다. 작업 원본은 8787 저장소에만 저장하며 Isaac에는 실행할 리비전의 스냅샷만 전달한다. 기존 물리 API 클라이언트는 대상 헤더 없이 기존 동작을 유지한다.
- `--cameras all`에서는 기존 Search/MTC 검색·이송 워커를 ROS 75의 `ax4lab-isaac-search` 컨테이너로 기동한다. 기존 파지 알고리즘·저장 단계는 유지하고, RGB-D·관절 피드백·계획기 연결만 Isaac 입력으로 교체한다. 전용 이미지 `Dockerfile.search`는 최초 실행 시 필요한 영상 패키지를 설치하며 이후 빌드 캐시를 사용한다. 워커 기동 실패를 전체 연결 성공으로 표시하지 않는다. 티칭 녹화·리플레이와 실물 오류 복구 서비스는 이 컨테이너에서 제공하지 않는다.
- Isaac Lab 학습 환경 및 Cosmos 데이터 생성 작업은 자동 시작하지 않는다.

## 프린터 50 mm 시편

`assets/gyroid_50mm.npz`는 기존 `gyroid_sheet_50x50x50mm_a7a8f3ef0056.stl`을 mm→m로 변환한 자산이다. 원본 SHA-256과 변환 정보는 같은 폴더 JSON에 있다. 시각 메시 811,908면을 유지하고 충돌용 메시만 경량화했다. 질량 30g은 실측값이 아닌 가정이다.

`--printer-specimen printer_right`/`printer_left`는 현재 합성 USD의 `official_build_plate` 상면을 읽어 50mm 시편을 놓는다. 도어/베드/프린터 위치를 고정 좌표로 중복 작성하지 않는다. 로봇과 물체 모두 PhysX 접촉으로 움직이며 시편을 강제로 붙이지 않는다. `check_pick.py --printer --probe`는 충돌 포함 IK만, `--printer`는 접근→접촉→들기→이송→베드로 놓기를 실행한다. 이 검증은 알려진 시편 위치를 사용하며 카메라 인식 시험은 아니다.

로봇의 기존 단일 convex hull은 손목 내부 공간을 메워 MoveIt과 다른 접촉을 만들었다. 가상 overlay에서 원본 충돌 메시를 convex decomposition(최대64 hull, 오차0.5%, shrink-wrap)으로 계산한다. 실물 URDF·MIT·SRDF 충돌 허용 조건은 변경하지 않는다. 50mm 시편을 닫는 검증에서는 물체에 막혀 멈추는 집게에 한해 2mm 도착 허용치를 요청하며, 파지 성공은 이후 실제 시편 상승으로 확인한다.

복잡한 충돌 메시에서 시작 시 접촉 쌍이 누락되지 않도록 PhysX aggregate-pair 버퍼를 16,384개로 설정한다. 전체 점군이나 영상 이력을 메모리에 보관하지 않는다.

재현 명령(시편을 새로 스폰한 세션에서 실행):

```bash
ax4lab-isaac restart --gui --cameras all --printer-specimen printer_right
docker exec ax4lab-isaac-moveit bash -c \
  'source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; python3 /workspace/integrations/isaac_sim/check_pick.py --printer'
```

2026-12-03 50mm gyroid 짧은 접촉 검증에서는 약 **60.5mm 상승 → 86.6mm 수평 이송 → 베드 위 해제**를 실측했다. 물체를 강제 부착하지 않았으며 1,178개 위치 샘플을 기록했다. 결과는 `.runtime/isaac-execution/printer-contact-check.json`에 저장한다. 이 결과는 별도 25.6mm 큐브 검증과 구분한다.

### 전체 경로 검증

`check_full_route.py`는 저장 작업 `printer-scale-utm-right`의 파지·계량/이송 MTC 단계 정의를 읽어 **프린터에서 집기 → 저울에 놓기 → 다시 집기 → UTM에 놓기 → 빈 팔 HOME**을 검증한다. 기존 C++ `graspnet_pick_plan`과 `scale_transfer_candidates`를 사용하고, 모든 구간을 계획한 뒤에만 실행한다. 네이티브 계획기의 연속 구간도 그대로 사용한다. 원본 작업과 실물 실행기는 수정하지 않는다. OMPL 샘플이 네이티브 재타이밍 후 충돌 검사에서 거절되면 동일 조건으로 계획만 최대 3회 시도하며, 검사에 통과하지 않은 경로는 실행하지 않는다.

```bash
# 새 시편을 스폰한 Isaac 세션에서, 먼저 이동 없이 전체 계획
docker exec ax4lab-isaac-console bash -c \
  'source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; source /opt/rebot-bt/install/setup.bash; python3 /workspace/integrations/isaac_sim/check_full_route.py'
# 동일 검사에 실제 PhysX 접촉 실행 포함
docker exec ax4lab-isaac-console bash -c \
  'source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; source /opt/rebot-bt/install/setup.bash; python3 /workspace/integrations/isaac_sim/check_full_route.py --execute'
```

이 검증의 위치 입력은 **스폰한 STL의 알려진 자세**다. GraspNet 카메라 검출 성공으로 보고하지 않는다. 기본 파지 기울기는 10°이며 `--grasp-pitch`로 다른 파지를 계획할 수 있다. 저울 센서는 연결하지 않으므로 물리 안착만 확인하고 `weight_g:null`로 기록한다. 시편의 실제 상승·재파지·최종 위치와 방향을 확인하며, 보고서와 네이티브 계획 결과는 `.runtime/isaac-execution/full-route/`에 남긴다. 실행 중 오류가 나면 실패로 기록하고 남은 동작을 진행하지 않는다.

### 내부 조명과 확대

프린터마다 기존 `interior_chamber_led` 형상의 상단 좌우에 면광원 두 개를 배치한다. LED 형상에는 발광 재질도 적용한다. 광원 크기·위치는 기존 메시에서 읽으며 광량은 시뮬레이션 표시 설정으로, 실측 조도 보정값은 아니다. 추가 렌더 카메라나 프레임 이력을 만들지 않는다.

Isaac 관찰 카메라의 근거리 절단면은 1mm, 원거리는 100m다. 미터 단위 장면에 USD 기본 근거리 1m가 적용돼 휠로 가까이 가면 물체가 잘리던 문제를 수정했다. RGB-D 센서 카메라의 깊이 범위 설정과는 별개다.

## ROS 인터페이스

모든 명령에서 `ROS_DOMAIN_ID=75`를 사용한다. MoveIt의 모든 노드는 `use_sim_time=true`다.

| 인터페이스 | 내용 |
|---|---|
| `/{left,right}_{arm,gripper}_controller/follow_joint_trajectory` | 표준 FJT 액션. 위치 목표를 물리 드라이브에 전달 |
| `/physical_*_controller/follow_joint_trajectory` | 기존 MTC 이름 호환 별칭. domain 75 내에서만 존재 |
| `/joint_states`, `/clock` | PhysX 실측 관절값, 시뮬레이션 시각 |
| `/isaac/output_status`, `/isaac/accepted_targets` | 활성 목표, 오류, 배치 리비전 |
| `/hardware/{joint_states,output_status,accepted_targets}` | 기존 MTC 소비자용 별칭. 상태에 `simulation:true` 명시 |
| `/hardware/planning_gripper/{left,right}` | 기존 여닫기 서비스. 실제 개폐 캘리브레이션 변환을 재사용해 양쪽 PhysX finger 목표 설정 |
| `/hardware/planning_gripper_position/{left,right}` | 기존 `motor_radians` 위치 서비스. 독립 finger 목표는 단일 모터 계약에 따라 거절 |
| `/planning/scan_lease/{request,status}` | 기존 전체 경로 예약. ROS 75의 팔 목표에만 적용 |
| `/isaac/play` (`std_srvs/SetBool`) | 물리 일시정지/재개. 정지 중 신규 목표 거절 |
| `/isaac/cameras/{front,left_wrist,right_wrist}/color/image_raw` | `rgb8` |
| 동일 prefix의 `/depth/image_raw`, `/camera_info` | `32FC1` 깊이(m), K |
| `/isaac/cameras/capture` (`std_srvs/Trigger`) | 최신 RGB-D와 보정 메타데이터를 `cameras/`에 1회 저장 |
| `/isaac/specimen_pose` | 시험 큐브의 실측 world pose |

RGB-D와 optical TF는 같은 렌더 제품의 `ReferenceTime`, `CameraParams`를 사용한다. 중복 프레임은 다시 보내지 않는다. 전경 카메라는 합성 관찰 시점이며 **실제 D555의 외부 파라미터 보정값은 아니다**. 손목은 현재 URDF의 camera_link 장착 위치를 따른다.

검색 워커의 촬영 파일은 기존 `rgbd.npz`·`metadata.json` 형식을 사용하되 `simulation:true`, `source:isaac_rtx`, `domain:75`를 명시한다. 새 프레임과 그 이후의 관절 피드백을 확인하며 USB 카메라를 열지 않는다. 프린터 베드 관측은 가상 스냅샷과 비교하며 실물 AX4LAB 배치에 쓰지 않는다. 다음 이송 노드 조회도 8789의 실행 사본을 사용한다. 저울 계측은 `unavailable`로 보고하며, 계측 실패 후 진행 여부는 기존 저장 작업의 처리에 따른다. 무게를 생성하지 않는다.

프린터 body/bed 충돌 객체는 실물 MoveIt과 같은 로컬 좌표계를 가진다. 합성 USD의 월드 메시를 객체 로컬 좌표로 역변환해 월드 충돌 형상은 유지한다. 베드 기준으로 저장한 관측 목표가 월드 원점 기준으로 잘못 해석되지 않는다.

실물에서는 여닫기 후 별도 가상 finger 제어기에 측정 간격을 보내지만, Isaac은 PhysX 관절 자체가 MoveIt 상태를 제공한다. 따라서 그 표시 동기화 단계는 최신 실측 확인만 하고 닫힘 drive 목표를 덮어쓰지 않는다. 실측 간격을 구동 목표로 다시 보내 파지 힘이 풀리는 것을 막는다. 형상·장착 좌표와 드라이브 이득은 이 수정에서 변경하지 않는다.

## 물리·충돌 계약

PhysX 120 Hz, TGS, 고정 베이스 양팔 articulation을 사용한다. 각도 rad, 이동 m, 힘 N, 토크 Nm. 조인트 이름·한계·home·self-collision 제외 쌍은 현재 export URDF/SRDF에서 읽는다. 책상·프린터·폼보드는 실물 MoveIt의 `assets/ax4lab-scene` 충돌 아카이브를 고정한 배치로 변환해 **PhysX와 MoveIt 모두**에 적용한다. 렌더용 상세 형상은 유지한다. 프린터 베드 충돌체의 상대 좌표계도 실물과 동일하게 보존한다. UTM은 합성 USD의 충돌 메시를 사용한다. 저울의 MoveIt 짐판·본체·로봇 여유 영역은 기존 `ScaleScene.scene()`을 같은 고정 배치에 적용한다. 시편 지지에 사용하는 높이와 지름은 USD 짐판과 대조한다. 조립 접촉과 저울 여유 영역의 시편 접촉 허용도 기존 규칙을 따른다.

각 집게의 두 prismatic 관절은 PhysX mimic 제약으로 같은 이동량을 유지한다(`q2 - q1 = 0`). 실물의 단일 모터 연동을 표현하며, 좌우 손가락에 같은 목표만 보내고 독립적으로 움직이도록 두지 않는다. 명령 단위·실물 보정·집게 드라이브 이득과 힘 제한은 그대로다. 구현은 [NVIDIA articulation mimic joint 문서](https://docs.omniverse.nvidia.com/kit/docs/omni_physics/latest/dev_guide/rigid_bodies_articulations/articulations.html#articulation-mimic-joints)와 설치 SDK의 `MimicJointDemo`를 따른다.

120 Hz는 **시뮬레이션 시간**의 물리 주파수다. 실제 경과 시간 대비 속도는 별도 측정해야 한다. 2026-12-03 GUI·RGB-D 3대 실행에서는 실제 8.00초에 `/clock`이 0.98초 진행해 실시간 배율 약 0.123이었다. 저장 작업 r9의 첫 관측 이동 속도·가속도는 0.3이고, 이후 파지·이송은 기존 RViz 설정 1.0을 사용한다. 시뮬레이터 시간 지연은 이 스케일링과 별개이며, 이 확인을 이유로 속도를 변경하지 않았다.

목표점 사이 선형/속도 지정 시 cubic Hermite 보간을 사용하고 중간 극값까지 관절 제한을 검사한다. 도착 성공은 실제 관절 오차가 허용치 안에서 0.1 s 유지될 때만 반환한다. 기본 허용치는 팔 0.015 rad, 집게 1 mm이며 FJT goal/path tolerance로 조정할 수 있다. 취소 시 측정 자세를 유지하고, 물리가 1초 이상 멈추면 진행 액션은 실패한다. 물리 정지 중 수락한 취소는 CANCELED다.

Isaac 창의 **Stop → Play**에서는 SDK가 물리 핸들을 다시 만들 때까지 기다린 후, 실측 관절값을 새 유지 목표로 삼는다. 이전 경로와 시뮬레이션 시각을 이어 쓰지 않는다. Stop으로 중단한 작업은 새로 계획·실행해야 한다. 물리 핸들의 일시적인 무효화는 영구 오류로 남기지 않으며, 다른 제어 오류는 재연결 전까지 유지한다.

가상 드라이브는 팔 stiffness 800 / damping 40, 집게 2000 / 40, 집게 force limit 25 N이다. 이것은 Isaac 전용이며 실물 MIT 이득을 변경하지 않는다. 마찰 0.8/0.6, restitution 0.0. 시험 큐브는 25.6 mm, 20 g이다. 질량·관성·마찰·탄성 및 카메라 노이즈는 실물 동정이 완료된 값이 아니므로 이 결과를 실물 토크·발열·정밀 파지 성능으로 해석하지 않는다. 소프트 그리퍼 변형은 강체 모델에 포함되지 않는다.

`check_pick.py`는 알려진 위치의 큐브에 대해 접근→접촉→들기→옆으로 이동→놓기를 검증한다. **PhysX에서 물체를 붙이거나 이동시키지 않는다.** 운반 중 MoveIt의 AttachedCollisionObject는 계획용 형상만 갱신한다. 성공 판정은 큐브 실측 상승과 놓인 위치로 한다.

## 재현 점검

```bash
python3 -m pytest -q integrations/isaac_sim/tests
docker exec ax4lab-isaac-moveit bash -c \
  'source /workspace/install/setup.bash; python3 /workspace/integrations/isaac_sim/check_execution.py'
docker exec ax4lab-isaac-moveit bash -c \
  'source /workspace/install/setup.bash; python3 /workspace/integrations/isaac_sim/check_controls.py'
# --specimen으로 새 세션을 시작한 후 실행
docker exec ax4lab-isaac-moveit bash -c \
  'source /workspace/install/setup.bash; python3 /workspace/integrations/isaac_sim/check_pick.py'
```

상태·로그·검증 결과는 `.runtime/isaac-execution/`에 있다. `execution-check.json`, `control-check.json`, `contact-check.json`은 측정 결과이고 `isaac.log`, `moveit.log`와 `docker logs ax4lab-isaac-console`은 원인 분석용이다.

## 2026-12-03 검증 결과

- 배치 revision 57 / 프린터 베드 revision 195. 양팔·양쪽 집게 FJT, 양팔 MoveIt Plan/Execute 통과. MoveIt 최종 관절 오차 최대 약 0.0007933 rad(0.046°).
- 네이티브 MTC `Isaac MTC Home` 실행 SUCCEEDED. 알려진 위치의 큐브를 물리 접촉으로 약 73.83 mm 들어 올려 50 mm 이송한 후 해제했고, 놓인 XY 오차는 약 0.64 mm였다(실측 398 samples).
- 관절 제한 초과·음수 timeout·중복 목표 거절, 이동 중/일시정지 중 취소, 물리 정지 timeout 처리 통과. Python 13개, 관련 웹 9개 테스트 통과.
- RGB-D 3대의 영상·깊이·카메라 좌표·동일 렌더 시각 확인. 당시 Virtual Lab iframe에 연결했으나, 아래 후속 수정에서 제거하고 기존 독립 MTC 페이지로 복원했다.
- 현재 충돌 환경은 명시적 메시 기반이며 카메라 OctoMap 자동 갱신은 켜지 않는다. 기존 비전 워커 연결은 위 지원 범위를 따른다.

## 공식 참고 자료

- [NVIDIA Isaac Sim 6.2 — MoveIt 2](https://docs.isaacsim.omniverse.nvidia.com/6.2.0/ros2_tutorials/robot_control/tutorial_ros2_moveit.html): ROS를 통해 계획기와 시뮬레이터를 연결하는 공식 구조.
- [NVIDIA ROS 2 Bridge standalone workflow](https://docs.isaacsim.omniverse.nvidia.com/latest/ros2_tutorials/bridge_configuration/tutorial_ros2_python.html): standalone 앱의 ROS bridge 기동.
- [MoveIt 공식 Isaac 연동 예제](https://github.com/moveit/moveit2_tutorials/blob/main/doc/how_to_guides/isaac_panda/isaac_panda_tutorial.rst): 같은 MoveIt 계획기를 시뮬레이션 하드웨어 인터페이스에 연결하는 예제.

이 구현은 기존 MTC의 결과·취소 계약을 보존하기 위해 FJT action adapter를 사용한다. NVIDIA 예제의 로봇별 토픽 구성 자체를 그대로 복사한 것은 아니다.

### 전체 경로 실행 결과 (2026-12-03)

프린터 파지·저울 안착·재파지·UTM 안착·빈 팔 HOME까지 PhysX 실행이 통과했다. 연속 구간 3개도 네이티브 계획 결과 그대로 실행했다. 최종 시편 위치 오차 1.620mm, 방향 오차 0.007°였으며 배치 revision 57 / 베드 revision 197를 사용했다. 무게는 계측하지 않았고 알려진 STL 자세를 사용했다. 관련 Python 테스트 17개 통과, 읽기 전용 코드 검토의 연속 경로 누락 지적도 수정 후 재실행으로 확인했다.


### 원본 GUI 작업과 카메라 입력 연결 확인 (2026-12-03 후속)

저장 작업 `printer-scale-utm-right` r9를 공통 gateway에서 Isaac 대상으로 실행했다. 실행 ID `9c5751564dd347ee9d8356f007eb7106`은 RTX 촬영 → 기존 GraspNet → 기존 MTC 프린터 파지 → 저울 안착·재파지 → UTM 안착 → HOME까지 `SUCCEEDED`였다. 알려진 스폰 자세를 인식 결과로 사용하지 않았다. 기존 7개 저장 작업의 파일 해시와 리비전은 그대로다. 실물 제어기는 재시작하거나 작동시키지 않았다.

- 그리퍼 형상·장착 축은 실물 MoveIt 자산과 일치했다. 문제는 표시용 실측 폭 동기화가 PhysX 닫힘 목표를 덮어쓰는 경로와 빠진 손가락 연동이었다. 전자는 실측 확인으로 분리했고, 후자는 1:1 mimic으로 연결했다. 전체 실행 기록 592개에서 오른쪽 집게의 양쪽 이동량 차이는 최대 **0.0136 mm**였으며 수정 전 실행의 최대 **26.77 mm**와 비교했다. 양팔의 열기·닫기 서비스도 다시 통과했다.
- 프린터 베드 상대 좌표계, 검색 워커·모델 실행 환경, 저울 원통 짐판 계약을 기존 실행기에 맞췄다. 프린터/책상 충돌 메시를 기존 아카이브로 통일하니 MoveIt 장면 응답이 63.03 MB/4.45초에서 14.89 MB/1.05초로 줄었다. 재연결 후 바뀐 내부 세션 토큰도 명시적인 인증 거절일 때 한 번 갱신한다.
- 실제 PhysX 시편은 UTM 면 위에 정착했다. 다만 최종 물체 중심의 XY는 계획한 물체 목표에서 **17.60 mm**, 압반 중앙에서 **19.86 mm** 떨어졌다. 따라서 이 결과는 전체 실행·접촉 검증이며 정밀 중앙 안착 검증은 아니다. 단일 시점에서 얻은 관측 박스 깊이가 약 32.4 mm로 실제 50 mm 시편보다 작게 추정된 기록도 남았다. 이를 숨기려고 원본 인식 알고리즘이나 저장 경로를 변경하지 않았다. 저울 계측값은 `null`/`unavailable`이며 원래 작업의 계측 실패 후 진행 정책을 유지했다.

검증 파일: `.runtime/isaac-execution/unchanged-task-final-metrics.json`, `unchanged-task-observation.json`, `gripper-service-check.json`, `speed-check.json`. 관련 호스트 테스트 43개 통과(ROS 전용 2개 파일 제외), ROS 컨테이너 회귀 테스트 24개 통과. 실제 손가락 연동은 SDK 인메모리 USD 확인과 위 전체 접촉 실행으로 검증했다.

### 속도와 관측 기반 배치 오차 개선 (2026-12-03)

**현재 적용 상태:** 아래 시간 따라잡기 변경은 재생 중 GUI 지연을 일으켜 철회했다. 한 앱 프레임의 물리 계산이 2회에서 12회로 늘면서 화면 갱신이 2.08 FPS로 내려갔다. 원래 standalone 수동 1/60초 방식으로 복구한 동일 세션에서는 8.11 FPS / 프레임당 물리 2회였다. 물리는 계속 시뮬레이션 시간 기준 120 Hz다. 따라서 아래 0.203배·작업 시간 20% 단축은 철회한 설정의 실험 결과이며 현재 성능이라고 보고하지 않는다. 컬러 윤곽으로 격자 시편 깊이 성분을 복원하는 위치 오차 수정은 유지한다. 재생 중 부하의 추가 최적화는 남아 있다.

위의 0.123배와 17.60 mm는 수정 전 기준이다. 렌더 업데이트마다 앱 시간이 1/60초만 진행하던 standalone 수동 루프를 실제 경과 시간 기반으로 바꿨다. 물리는 고정 1/120초 간격을 유지하고, 한 앱 프레임의 따라잡기는 100 ms로 제한한다. 센서 변환 이력은 앱 생성 시 32개로 설정한다. 관절 드라이브·접촉·마찰·충돌체·기존 작업 속도와 목표는 변경하지 않았다. RGB-D 3대의 해상도와 기존 5 Hz 설정도 유지했다.

별도 A/B 측정에서 카메라 렌더링이 큰 비용을 차지했지만, 카메라 tick rate 감소와 Fabric 전환은 이 환경에서 추가 효과가 없었다. 따라서 그 변경은 채택하지 않았다. 시뮬레이션 시간과 실제 시간의 구분 및 따라잡기 제한은 [NVIDIA 성능 최적화 안내](https://docs.isaacsim.omniverse.nvidia.com/latest/reference_material/sim_performance_optimization_handbook.html)를 참고했다. 현재 속도는 실시간에 미치지 않으며, 물리 120 Hz를 실제 시간 120 Hz라고 해석하면 안 된다.

최종 배치 오차의 주요 원인은 격자 시편의 깊이 표면이 여러 성분으로 나뉘어 한쪽만 검출된 것이었다. 실제 50 mm 시편이 여유 포함 약 32.4 mm 폭으로 추정됐고 중심이 한쪽으로 치우쳤다. 기존 RGB-D 검출에서 관측한 시편/베드 색 대비를 이용해 동일 컬러 윤곽 안의 분리된 깊이 성분을 복원했다. 색 대비가 불충분하면 기존 깊이 성분을 유지하며, 떨어진 물체·베드·과도한 확장은 제외한다. 특정 색, STL 크기, 시뮬레이터 정답 자세를 인식 입력으로 쓰지 않는다. 기존 실측 RGB-D 회귀 자료도 통과했다.

첫 수정 실행 `c121f5f1c3114da897ea41a17be2e1fb`는 원본 `printer-scale-utm-right` r9의 프린터 촬영·파지 → 저울 안착·재파지 → UTM 안착 → HOME 전체를 성공했다. 목표 XY 오차는 **1.17 mm**, 총 소요는 **254.27초**였다(수정 전 319.71초). 이는 단일 실행 비교이며 플래너와 인식 시간 변동을 포함한다. 계획된 물체 목표에는 기존 압반 중심 대비 10 mm Y 오프셋이 있으므로 이 수치는 압반 중앙까지의 거리가 아니다. 실제 무게는 여전히 `unavailable`이다.

수정 및 측정 자료: `work/isaac-speed-placement-20261203/`(상위 작업공간), `.runtime/isaac-execution/improved-task-observation-first.json`. 실제 장비는 움직이지 않았으며 실물 프로세스도 재시작하지 않았다.

최종 설정으로 재시작한 뒤 두 번째 실행 `5121d66b08464f198276eee1fc8a40a4`도 동일 r9 전체 경로를 성공했다. 목표 XY 오차 **1.31 mm**, 전체 **255.50초**, 양쪽 손가락 이동량 차이 최대 **0.0116 mm**였다. 이동 중 실제 8.00초에 시뮬레이션 시간이 1.625초 진행해 **0.203배**로 측정됐으며, 수정 전 0.123배 대비 약 1.65배다. 전체 작업 소요는 약 20% 감소했다. 플래닝·비전·대기 시간도 포함하므로 전체 작업 시간과 물리 진행 배율은 같은 지표가 아니다.

최종 결과는 `.runtime/isaac-execution/improved-task-final-metrics.json`과 `improved-task-observation.json`에 기록했다. 저장 작업 7개는 해시까지 동일했다. 관련 호스트 테스트 42개 통과·ROS 메시지 의존 파일 1개 건너뜀, ROS 컨테이너에서 인식·배치·집게·취소 회귀 테스트 51개 통과. 실행 코드와 회귀 자료·문서는 별도 배포 저장소 `rebot-b601-rs-setup/vr-moveit`에도 동기화했다.

### 독립 MTC 복원과 Stop → Play 후 촬영 복구 (2026-12-03)

MTC 편집 화면은 기존 `http://127.0.0.1:8787/` 하나를 사용한다. 이 화면에서 실물/Isaac 대상을 선택하며 저장 작업은 같은 원본을 사용한다. Virtual Lab의 작업 탭과 iframe은 제거했다. 8790은 내부 대상 라우터, 8789는 Isaac 실행 사본용 API다. 두 주소의 브라우저 진입은 기존 MTC로 이동한다. 향후 상위 통합 대상은 매니퓰레이션 에이전트이며 Virtual Lab에 MTC 편집기를 추가하지 않는다. 대상 API 요청은 인증 후 전달하고, Isaac 연결 실패를 실물 실행으로 대체하지 않는다.

실패 실행 `3a06e3b650c94ea5822cdf816f691c1b`는 파지 이전의 `No new RTX frame after capture request`로 중단됐다. Stop → Play 후 렌더 시각은 약 77초인데 이전 세션의 최댓값 285.7초를 계속 비교해 새 영상을 모두 버린 것이 원인이었다. Stop 또는 시간 역행 시 캐시와 시각을 초기화하고 새 세션 영상만 받도록 수정했다. RGB·깊이는 Replicator의 CPU 복사 버퍼로 받아 물리 재시작 뒤 이전 GPU 버퍼를 참조하지 않게 했다. 해상도, 5 Hz 설정, 실물 제어, 저장 작업, 파지 계획은 변경하지 않았다.

실제 Stop → Play 재현 점검에서 세 카메라 모두 캐시 무효화와 새 프레임 수신을 통과했고, 복구 직후 영상 나이는 14~16 ms였다. 동시에 CLI 재시작과 웹 재연결이 실행돼 서로의 프로세스를 종료하는 경합도 확인해, 시작·정지·재시작 전체를 프로세스 간 잠금으로 직렬화했다. 중복 요청은 진행 중이라는 오류를 반환하며 다른 시작을 정리하지 않는다. 관련 인증·대상 라우팅·카메라·프로세스 수명 테스트 34개가 통과했다.

기존 8787 API에서 Isaac 대상으로 원본 `printer-scale-utm-right` r9 전체를 실행한 `539378ba03db48ec93d8ffc4fba88078`은 프린터 촬영·파지 → 저울 안착·재파지 → UTM 안착 → HOME까지 성공했다. PhysX 물체·관절 1,088개 표본에서 물체 상승은 최대 167.74 mm, 최종 계획 목표 XY 오차는 1.085 mm, 오른팔 HOME 관절 오차는 최대 0.025°였다. 오류 표본은 없었고, 카메라 영상 나이는 전체 실행에서 최대 0.47초였다. 총 소요는 345.97초로, 철회한 시간 따라잡기 설정의 속도 개선 결과를 유지한다고 주장하지 않는다. 실물 실행 기록과 저장 작업 7개의 해시는 모두 그대로였다. 무게 계측은 기존과 같이 `unavailable`이다.

재현 자료는 상위 작업공간의 `work/mtc-standalone-20261203/`에 보관한다. `camera-reset-live.json`, `observation.json`, `latest-run.json`, `final-metrics.json`이 각각 Stop → Play 재현, 물리 관측, 전체 작업 결과, 최종 오차 기록이다.
