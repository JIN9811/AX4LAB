# BehaviorTree web console: reference research

Checked 2026-11-17. Scope: primary manuals and official repositories only. This document records observed product capabilities and proposed requirements; it does not claim that the local console already implements them.

**Recommendation:** build the console around the official [BehaviorTree.ROS2 runtime](https://github.com/BehaviorTree/BehaviorTree.ROS2), with a searchable task library, ordered tree canvas, typed inspector, XML interchange, validation, run/cancel controls, repeat, and truthful runtime feedback. Borrow interaction patterns from the products below. Their engines and document formats are not interchangeable.

| Area | Capability verified in official documentation | Proposed MVP requirement |
|---|---|---|
| Task library | MoveIt Pro exposes searchable Behaviors/Objectives and reusable Subtrees; FlexBE supports filtering the behavior list and state classes. [MoveIt introduction](https://docs.picknik.ai/tutorials/quick_start_intro/), [FlexBE execution](https://flexbe.readthedocs.io/en/latest/fbetut_3.html), [FlexBE editor](https://flexbe.readthedocs.io/en/latest/fbetut_2.html) | Searchable catalog of **actually registered** node types and saved tasks. Categories for actions, conditions, controls and decorators; readable descriptions. |
| Block ordering and tree structure | Groot2 offers drag-and-drop tree editing. MoveIt Pro supports inserting, moving and grouping sibling Behaviors, plus Undo/Redo. FlexBE draws state/outcome transitions, a different execution model. [Groot2](https://behaviortree.dev/groot/), [MoveIt introduction](https://docs.picknik.ai/tutorials/quick_start_intro/), [FlexBE editor](https://flexbe.readthedocs.io/en/latest/fbetut_2.html) | Ordered children in an explicit tree model; add, remove, duplicate and move up/down. Show child numbers. Canvas positions must not silently determine execution order. Undo/redo for edits. |
| Parameter inspector | MoveIt Pro edits node ports; FlexBE shows a selected state's property panel with parameter references and autocomplete; Node-RED offers per-type properties and documentation. [MoveIt specifications](https://docs.picknik.ai/technical_specifications/), [FlexBE editor](https://flexbe.readthedocs.io/en/latest/fbetut_2.html), [Node-RED nodes](https://nodered.org/docs/user-guide/editor/workspace/nodes) | Selected node inspector generated from manifests: name, node type, input/output direction, type, default, required flag, description and literal/blackboard binding. Reject invalid values visibly. |
| XML import/export | Groot2 provides live XML preview and multiple files. MoveIt objectives are plain XML files. Node-RED supports paste/upload import and copy/download export, but in JSON. [Groot2](https://behaviortree.dev/groot/), [MoveIt introduction](https://docs.picknik.ai/tutorials/quick_start_intro/), [Node-RED import/export](https://nodered.org/docs/user-guide/editor/workspace/import-export) | Import, preview, validate and download BehaviorTree.CPP v4 XML. Keep layout metadata separate. Preserve unknown XML or clearly reject unsupported constructs; never silently strip them. |
| Validation | Node-RED marks configuration errors directly on nodes. BT.CPP documents XML structure and, in version 4.11, offline XSD/Schematron tools. [Node-RED nodes](https://nodered.org/docs/user-guide/editor/workspace/nodes), [BT.CPP XML](https://behaviortree.dev/docs/learn-the-basics/xml_format/) | Check one root per tree, valid child counts, no cycles, no multiple parents, reachable nodes, known node IDs, port types and subtree references. Return structured errors with node IDs. Validate through the actual registered BT factory before execution. |
| Run and cancel | MoveIt Pro has Run/Stop Objective controls and breakpoints. FlexBE starts execution from a distinct Runtime Control view. BehaviorTree.ROS2 provides an executor with a ROS action interface. [MoveIt introduction](https://docs.picknik.ai/tutorials/quick_start_intro/), [FlexBE execution](https://flexbe.readthedocs.io/en/latest/fbetut_3.html), [BehaviorTree.ROS2](https://github.com/BehaviorTree/BehaviorTree.ROS2) | Run a validated saved revision; show accepted/running/cancel-requested/terminal states. Cancel requests cancellation of the active goal. Do not report stopped until the runtime confirms completion/cancellation. |
| Repeat | BT.CPP `Repeat` uses `num_cycles`; `-1` means infinite. It repeats successes, fails immediately on child failure, and preserves a running iteration. [BT.CPP decorators](https://behaviortree.dev/docs/nodes-library/DecoratorNode/) | Explicit Repeat decorator with an iteration field. Default to one finite run; expose infinite mode deliberately. Keep Repeat and RetryUntilSuccessful distinct. |
| Status and logs | Groot2 monitors nodes, records transitions and replays logs. FlexBE shows the active state, feedback and state documentation. MoveIt Pro highlights failures and supports an alert sidebar. [Groot2](https://behaviortree.dev/groot/), [FlexBE execution](https://flexbe.readthedocs.io/en/latest/fbetut_3.html), [MoveIt introduction](https://docs.picknik.ai/tutorials/quick_start_intro/) | Persistent connection indicator; active run ID/revision; timestamped status events and logs; textual status plus color; failure details linked to a node. Stale/disconnected is not success. |
| Save conflicts | Node-RED's API compares a supplied `rev` with the runtime revision and returns HTTP 409 for a mismatch. [Node-RED POST /flows](https://nodered.org/docs/api/admin/methods/post/flows/) | Save with expected revision/hash. On conflict retain the local draft and offer reload or save-as. This is a proposed adaptation, not proof that the robotics products have this behavior. |
| Execution conflicts | The inspected product manuals do not establish an API contract for competing clients, robot ownership or automatic preemption. | Backend-enforced single active run and explicit busy response. Keep the active run's XML immutable; edits affect a future run. Resource ownership/preemption requires an explicit runtime design, not just disabling a browser button. |

**Useful product boundaries**

- [Groot2's official feature table](https://behaviortree.dev/groot/) distinguishes free editor features from PRO blackboard visualization, breakpoints and fault injection. The free monitor/log viewer is listed with a 20-node limit. Use these as reference capabilities, not an assumption that Groot2 assets/code may be copied or redistributed.
- [MoveIt Pro's current introduction](https://docs.picknik.ai/tutorials/quick_start_intro/) includes version notes, including a port-favorites feature explicitly marked unreleased until 10.3. That future feature is excluded from the verified MVP baseline.
- [FlexBE WebUI](https://github.com/FlexBE/flexbe_webui/blob/main/README.md) is an HFSM editor using a JavaScript browser UI with Python/FastAPI. Its runtime supervision is a good reference, but outcome forcing and autonomy levels must not be transplanted as if they were BT.CPP semantics.
- [BehaviorTree.ROS2](https://github.com/BehaviorTree/BehaviorTree.ROS2) documents BT.CPP 4.6+ and ROS2 Humble+ compatibility, action/service/topic wrappers and runtime-loaded plugins. The console must discover what the installed runtime actually supports.
- The [BT.CPP XML documentation](https://behaviortree.dev/docs/learn-the-basics/xml_format/) supports compact and explicit node notation, blackboard references and SubTree IDs. Its new validation tools are labeled **since 4.11**; do not assume they exist in a 4.6 installation. Generate node models from the runtime factory instead of maintaining a second handwritten schema.

**Web graph library: @xyflow/react**

The official [React Flow repository license](https://github.com/xyflow/xyflow/blob/main/LICENSE) is MIT: use, modification and distribution are permitted subject to preserving the copyright and permission notice. The [Pro page](https://reactflow.dev/pro) says the library remains MIT; Pro provides extra examples/support. Do not assume paid example code has the same terms as the core package.

| Need | Official library mechanism | Application work still required |
|---|---|---|
| Custom action/control blocks | [Custom nodes](https://reactflow.dev/learn/customization/custom-nodes) | Node appearance, port inspector, manifests and BT state styling |
| Valid connections | [isValidConnection](https://reactflow.dev/examples/interaction/validation) | Child count, one-parent constraints and control/decorator rules |
| Prevent cycles | [getOutgoers example](https://reactflow.dev/examples/interaction/prevent-cycles) | BT-aware validation, disconnected-node detection |
| Editor persistence | [Save and restore](https://reactflow.dev/examples/interaction/save-and-restore) via `toObject()` or controlled node/edge state | XML conversion, durable backend saves, revision conflicts, schema migration |
| Pan/zoom and controls | [Quick start and API entry point](https://reactflow.dev/learn) | Ordered tree layout and responsive console composition |

React Flow is a graph renderer/editor foundation, not a BehaviorTree.CPP parser or execution engine. Store ordered children in the domain model; treat React Flow nodes/edges as its view. Pin the implementation's selected package version and consult matching API docs.

**Suggested first acceptance checks (design recommendations)**

1. A saved Sequence with two test-only nodes exports valid XML, reimports with the same child order and ports, and reloads after refreshing the browser.
2. Missing required ports, a cycle, an unknown registered ID and an invalid Repeat value produce node-specific validation errors.
3. A finite test-only Repeat reports the expected iterations; an injected failure stops repetition according to BT.CPP semantics.
4. Run, failure and cancellation are confirmed by runtime responses; disconnected telemetry cannot produce a successful result.
5. A second browser with an old revision cannot overwrite a newer save; a second run request cannot replace the active run silently.

Research only: no installation, running robot command, process restart or application implementation was performed.


## 작업 생성·정리·보관 UX 조사 (2026-11-17)

이 절은 기존 조사 후 실제 콘솔 개선을 위해 추가 확인한 내용이다. 다른 프로그램의 이름이나 엔진을 도입하지 않고 상호작용 방식을 참고한다.

| 공식 레퍼런스 | 확인한 동작 | AX4LAB 적용 |
|---|---|---|
| [Node-RED Projects](https://nodered.org/docs/user-guide/projects/), [Flows](https://nodered.org/docs/user-guide/editor/workspace/flows) | 이름 있는 작업을 생성·열고, 이름/설명을 편집한다. | 기존 작업 문서 단위를 유지하고 새 작업/이름 변경/복제를 구분한다. 새 프로젝트 계층이나 Git UI를 도입하지 않는다. |
| [Node-RED Import/Export](https://nodered.org/docs/user-guide/editor/workspace/import-export) | 파일/붙여넣기로 가져오고 파일/클립보드로 내보낸다. | 기존 JSON/XML 교환을 유지하며, 가져온 문서는 기존 작업을 덮지 않는 새 초안으로 연다. |
| [n8n: 삭제](https://support.n8n.io/article/how-to-delete-a-workflow), [보관함 복원](https://support.n8n.io/article/i-accidentally-deleted-my-workflow) | 먼저 보관하고 보관 목록에서 복원 또는 영구 삭제한다. | 활동 목록과 보관함을 나누고 복원 가능 여부를 명확히 한다. 영구 삭제는 대상 이름을 보여 확인한다. AX4LAB은 실행 이력을 별도로 남기므로 n8n의 이력 삭제 동작과 다르다. |
| [Groot2](https://www.behaviortree.dev/groot/) | 트리 편집, 실행 상태 관찰, 실행 로그 재생을 구분한다. | 작업 파일 정리와 실행 이력은 분리한다. 보관/삭제가 실행 취소나 로봇 정지 명령이 되지 않는다. |

직접 확인한 문제: 손대지 않은 빈 초안에도 변경 경고가 나타났고, 1280×720 화면에서는 노드 팔레트가 작업 목록 높이를 0으로 밀어냈다. 실제 변경 여부를 기준으로 이탈 경고를 띄우고, 목록/팔레트의 스크롤 배치를 수정한다.
