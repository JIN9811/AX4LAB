# Rebot Tasks ROS runtime

The C++ process derives from the official `BT::TreeExecutionServer` in
BehaviorTree.ROS2 commit `6c6aa078ee7bc52fec98984bed4964556abf5beb`.
`btros2-lifecycle.patch` is applied to that pinned source before building. It
joins the execution thread before derived callback data is destroyed, halts
children on executor exceptions/shutdown, and invokes the completion hook on
exceptions. It adds an overridable monitor hook, enabled by default upstream;
the console disables the unused Groot2 network monitor. Tree construction, ticking, ROS action acceptance/results and cancel
routing remain in the official executor.

Build the two official packages and `src/rebot_bt_console` with colcon. Required
extra system packages are `ros-jazzy-behaviortree-cpp`,
`ros-jazzy-generate-parameter-library`, `nlohmann-json3-dev`, `libtinyxml2-dev`,
`libsqlite3-dev`; ROS/MTC/warehouse dependencies are declared in package.xml.

Simulation is the default. It exercises the workflow and official ROS action,
but does not check robot models, stored states, inverse kinematics, collisions,
paths, controllers or physical motion. Its stored-state list is empty.

```sh
export ROS_DOMAIN_ID=178
ros2 run rebot_bt_console bt_console --ros-args \
  --params-file /path/to/rebot_bt_console/config/simulation.yaml
python3 /path/to/console/tests/ros_smoke.py
```

Use an isolated Docker network with no hardware mounts for simulation. The unused Groot2 network monitor is disabled by the console. The web API is
the supported external entry.

## Attach an existing planning session

`planning_parameters.py` makes read-only parameter requests to the existing
`/move_group`; it never launches a planning session or sends an execution goal.
Run it with the existing domain explicitly selected (currently 73), mount the
warehouse directory read-only, then pass the generated YAML to `bt_console`.
The runtime must also see the existing scene service, native MTC action,
`/hardware/output_status`, and `/hardware/accepted_targets`.

```sh
ROS_DOMAIN_ID=73 python3 planning_parameters.py \
  --output /console-data/planning.yaml --warehouse-path /warehouse/moveit.sqlite3
ROS_DOMAIN_ID=73 ros2 run rebot_bt_console bt_console --ros-args \
  --params-file /console-data/planning.yaml
```

Starting either process does not execute a tree. Planning readiness requires a
fresh healthy owner status and retained accepted targets plus the existing
native MTC/scene services. The runtime snapshots SQLite through an explicitly
read-only connection and loads stored states through MoveIt's warehouse API
from the private snapshot. It filters states by the current robot model.

MoveTo plans an MTC stage from the current scene with the selected group's
retained targets, then calls `/mtc_native/execute_task_solution` exactly once.
Grippers use the model's `open`/`closed` SRDF states through an MTC joint
interpolation stage. There is no CAN, torque, gain, reset, or joint-target
publisher in this package. Time repeat always finishes the active child cycle.

## 파지 모델과 MTC 경로 계획

작업 편집기의 **파지 모델 관리**에서 활성 백엔드를 선택하고 GraspNet, YOLO, FoundationPose를 개별 로드하거나 해제할 수 있다. 각 모델의 상주 여부, PID, 워커가 확인한 버전을 표시한다. 버전 정보가 없으면 `version`은 `null`이다. [파지 모델 관리 열기](http://127.0.0.1:8787/#grasp-models)

탐색 워커를 `rebot-grasp start --arm left --grasp-backend yolo_foundationpose`로 시작하면 선택한 백엔드의 모델을 미리 로드한다. 실행 중 백엔드 선택은 이후 탐색과 BT가 사용할 조합을 정하며 각 모델의 상주 상태는 유지된다. `graspnet`은 GraspNet, `yolo_obb`는 YOLO, `yolo_foundationpose`는 YOLO와 FoundationPose를 사용한다. 두 모델 중 하나만 로드되면 백엔드 상태는 `partial`이며 두 모델 모두 로드되면 `ready`다.

| HTTP 요청 | 본문과 결과 |
| --- | --- |
| `GET /api/grasp/models/status` | 활성 `backend`, 백엔드 `state`, 모델별 `models`, 백엔드별 필요 모델 목록 `backends`, `error`, 연결 여부 `available`을 돌려준다. 구버전 워커에서는 버전과 필요 모델 목록이 생략될 수 있다. |
| `POST /api/grasp/models/{name}/load`, `…/{name}/unload` | 본문은 `{}`다. 이름은 `graspnet`, `yolo`, `foundationpose` 중 하나다. 워커가 해당 모델의 변경을 확인하면 갱신된 상태를 돌려준다. |
| `POST /api/grasp/models/backend` | 예를 들어 `{"backend":"yolo_foundationpose"}`를 보내면 선택을 확인한 워커의 상태를 돌려준다. |
| `POST /api/grasp/models/load`, `…/unload` | 본문은 `{}`다. 활성 백엔드에 필요한 모델들을 함께 로드하거나 해제한다. CLI의 `rebot-grasp load`, `rebot-grasp unload`와 같은 동작이다. |

변경 요청에는 콘솔 세션의 `X-Rebot-Token`이 필요하다. planning 모드에서 워커가 연결된 동안 사용할 수 있으며 실행 중인 워크플로 또는 진행 중인 모델·STL 변경과 겹치면 `409`를 돌려준다. 워커를 사용할 수 없거나 응답이 시간 초과되면 변경 요청은 `503`을 돌려준다. 시간 초과 뒤에도 워커가 처리할 수 있으므로 상태를 다시 조회한다. CLI에서는 `rebot-grasp model-status`로 조회한다.

**가져오기 → 파지 접근 예제 열기**는 새 초안에서 `GraspModel(load) → GraspDetect → GraspCandidate(plan) → GraspModel(unload)`를 연다. CLI에서는 [동일한 예제](../examples/grasp-candidate.json)를 저장하고 XML을 확인할 수 있다. 다음 명령은 실행 중인 콘솔의 API를 사용한다.

```sh
rebot-tasks task validate console/examples/grasp-candidate.json
rebot-tasks task save console/examples/grasp-candidate.json
rebot-tasks task xml grasp_candidate_plan
```

| 노드 | 동작 |
| --- | --- |
| `GraspModel` | `operation=load` 또는 `unload`로 활성 백엔드의 모델 수명주기를 제어한다. |
| `GraspDetect` | `group=left_arm` 또는 `right_arm`과 일치하는 워커에서 현재 손목 자세를 유지한 채 새로 촬영하고 파지 후보 검출을 기다린다. |
| `GraspCandidate` | 검출과 같은 팔에서 최신 유효 후보를 받아 현재 자세 → 접근 준비 자세 → 파지 자세의 MTC 경로를 만든다. `mode=plan`이 기본이며 경로만 계획한다. `mode=execute`는 성공한 경로 하나를 기존 네이티브 MTC 실행기로 보낸다. 그리퍼는 현재 상태를 유지한다. |
| `MtcMerge` | `left_state`와 `right_state`로 선택한 저장 자세까지 각 팔의 경로를 계획한다. 네이티브 Merger가 좌우 경로를 병합하고 충돌을 검사한다. 이 노드는 계획 전용이다. |

`GraspCandidate`의 `strategy=selected`는 선택 후보 하나의 준비·접근 단계를 차례로 연결한다. `fallbacks`는 최대 다섯 후보 중 첫 번째로 경로가 성립한 후보를 사용한다. `alternatives`는 최대 다섯 후보의 가능한 경로를 비용으로 비교해 하나를 고른다. `GraspCandidate`와 `MtcMerge`의 속도·가속도 비율은 0 초과 1 이하이며 기본값은 각각 0.1이다.

이 노드들은 기존 전역 `planning` 모드에서 사용한다. `simulation`에는 탐색 워커와 로봇 계획 장면이 없으므로 해당 노드가 실패한다. 예제의 중간 단계가 실패하거나 취소되면 Sequence가 끝나 뒤쪽의 모델 해제를 건너뛸 수 있다. 모델 관리 화면에서 상주 상태를 확인하고 **모델 해제**를 선택하거나 `rebot-grasp unload`를 실행한다.

Cancel halts the leaf, cancels a native action if dispatched, and waits for its
terminal result. If acceptance times out, any late accepted goal is canceled.
If action termination cannot be verified, the result starts with `UNKNOWN:`;
`busy` stays true and `ready` becomes false. Clients must prioritize this marker
over the outer action's terminal code. No new tree is accepted. Reconciliation
requires inspection by the operator; restarting the runtime must never be used
to assume an unknown physical action has stopped.

The isolated synthetic planning suite uses a one-joint fixture and a fake native
MTC server to verify real gripper stage planning, read-only warehouse snapshots,
plugin error handling, delayed native cancellation, late acceptance and unknown
termination. It never connects to the physical planning domain. Real robot arm
planning, collision geometry, stored physical states and motor execution remain
unverified by these tests.

## 파지 대상 STL 라이브러리

작업 편집기의 **파지 모델 관리 → STL 파일 관리**에서 대상 파일을 등록하고 FoundationPose에 적용할 파일을 선택한다. [STL 파일 관리 열기](http://127.0.0.1:8787/#grasp-stls) 업로드할 때 파일 좌표 한 단위의 실제 길이를 미터로 지정한다. 예를 들어 밀리미터로 만든 STL의 `scale_to_m`은 `0.001`이며 미터로 만든 파일은 `1`이다. 등록 결과의 `dimensions_m`은 X, Y, Z 방향의 실제 크기다. 각 축 길이는 1 mm 초과, 150 mm 미만이어야 하며 삼각형은 최대 1,000,000개까지 지원한다.

파일과 선택 정보는 실행 작업공간의 `.runtime/task-console/stls/`에 저장된다. 콘솔은 시뮬레이션이나 워커 연결이 끊긴 상태에서도 파일을 등록·조회하고 비활성 항목을 삭제할 수 있다. 적용하려면 planning 모드에서 파지 탐색 워커가 연결되어 있어야 한다. 워커가 변경을 확인하면 목록의 `active_id`가 갱신된다. 현재 사용 중인 항목은 다른 항목을 적용한 뒤 삭제할 수 있다.

| HTTP 요청 | 응답 |
| --- | --- |
| `GET /api/grasp/stls` | `200`과 `{active_id, items}`. 라이브러리에서 적용한 항목이 없으면 `active_id`는 `null`이다. |
| `POST /api/grasp/stls?name=...&scale_to_m=...` | URL 인코딩한 파일명과 단위 배율을 전달한다. `201`과 등록된 항목의 ID, 이름, SHA-256, 배율, 바이트 수, 삼각형 수, 실제 크기를 돌려준다. |
| `POST /api/grasp/stls/{id}/apply` | JSON `{}`를 보낸다. 워커가 확인하면 `200`과 `{active_id, item, ...}`을 돌려준다. |
| `DELETE /api/grasp/stls/{id}` | `200`과 `{deleted: id}`를 돌려준다. |

다음 명령은 로컬 콘솔의 세션 토큰을 읽고 `./part.stl`을 밀리미터 단위로 등록한다. 적용과 삭제는 별도 요청이다.

```sh
api=http://127.0.0.1:8787/api
token=$(curl -fsS "$api/session" | jq -er .token)
id=$(curl -fsS -H "X-Rebot-Token: $token" -H 'Content-Type: model/stl' \
  --data-binary @./part.stl "$api/grasp/stls?name=part.stl&scale_to_m=0.001" | jq -er .id)
curl -fsS "$api/grasp/stls" | jq
```

선택한 항목을 적용하려면 다음 명령을 사용한다.

```sh
curl -fsS -H "X-Rebot-Token: $token" -H 'Content-Type: application/json' \
  -d '{}' "$api/grasp/stls/$id/apply" | jq
```

비활성 항목을 삭제할 때는 해당 ID를 지정한다.

```sh
curl -fsS -X DELETE -H "X-Rebot-Token: $token" "$api/grasp/stls/$id"
```

업로드 본문은 최대 64 MiB의 원본 STL 바이트이며 `Content-Length`가 필요하다. 지원하는 미디어 유형은 `model/stl`, `application/octet-stream`이다. 길이를 생략하면 `411`, 제한을 넘으면 `413`, 지원하지 않는 미디어 유형이면 `415`를 돌려준다. 잘못된 파일이나 단위 배율은 `400`, 활성 파일 삭제와 실행 중인 작업과의 충돌은 `409`, 적용 워커의 연결 또는 응답 문제는 `503`이다. 적용 응답이 시간 초과되면 목록을 다시 조회해 실제 선택을 확인한다.

콘솔은 `/grasp_search/stls/apply` (`rcl_interfaces/srv/SetParametersAtomically`)에 문자열 매개변수 `stl_id` 하나를 보낸다. 워커는 `result.successful`과 JSON 형식의 `result.reason`에 적용 결과 또는 오류를 기록한다.

## Reproduce the synthetic planning tests

The delivered harness is `console/runtime/tests/planning_adapter_smoke.py`.
From the addon workspace root, with `rebot-tasks:jazzy` already built, run:

```sh
docker run --rm --network none --entrypoint bash \
  --env ROS_DOMAIN_ID=178 \
  --env BT_CONSOLE_BINARY=/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/bt_console \
  --mount "type=bind,src=$PWD/console/runtime/tests,dst=/tests,readonly" \
  rebot-tasks:jazzy -lc \
  'source /opt/rebot-bt/install/setup.bash; python3 /tests/planning_adapter_smoke.py'
```

The only bind mount is the test script directory. The container has no hardware,
warehouse, host-network or device mounts. All synthetic owner topics, planning
scene responses, temporary SQLite databases and fake native MTC actions stay
inside its isolated domain 178. The harness refuses any other domain and starts
and stops its own console runtime. Expected result: five tests pass in roughly
25 seconds, including the deliberate 15-second unresolved-cancel timeout.
