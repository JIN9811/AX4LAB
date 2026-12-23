# Rebot Tasks: BT.ROS2 web console

User selected a custom web GUI using official BehaviorTree.ROS2, instructed us to derive features from other tools' manuals, and explicitly waived further questions and approval gates. This implements that choice, retaining existing MoveIt physical execution. Native motor gains, torque management, CAN owners, teleoperation, teaching and RViz configuration are outside the change.

## Functional scope
Task library with create/save/duplicate/delete; versioned task JSON; visual tree editing with palette, order/reparent/duplicate/delete, inspector, undo/redo, pan/zoom; JSON and supported BT XML import/export; validation; workflow execution/cancel through official TreeExecutionServer; per-node state/events and persistent run history. Initial leaves: stored MoveIt state (left/right/both), gripper open/close (left/right), wait. Controls: Sequence, Fallback, Repeat count/time, Retry. No Parallel motor dispatch. Time-repeat completes the current cycle before stopping, clearly stated in UI/docs. No auto-run on load, reconnect, or page refresh. Cancel remains pending until action terminal response. An uncertain action blocks replacement until resolved; never silently retry motion.

## Approach and contract
Use React+Vite with @xyflow/react for code-native web editor; Python stdlib HTTP/API plus rclpy bridge in a separate container process; official GitHub BehaviorTree.ROS2 pinned to 6c6aa078ee7bc52fec98984bed4964556abf5beb, not reimplemented. C++ derived TreeExecutionServer and narrow MTC nodes; old RViz repeat route remains intact. GUI and CLI consume same REST API and saved definitions. External UI is loopback only, rejects cross-site mutation; no arbitrary shell, ROS topics, or arbitrary BT plugins/XML accepted.

Alternative considered: RViz Qt panel would reuse desktop chrome but complicates AX4LAB integration; MoveIt Pro would provide tooling but needs commercial license. User selected web and own GUI. Runtime and GUI independently packaged in new console/ and src/rebot_bt_console/.

## Task schema, shared across components
JSON: {schema_version:1,id:string slug,name:string,description:string,root:Node,layout:{nodeId:{x:number,y:number}}}.
Node: {id:string slug,type:string,label:string,params:object,children:Node[]}.
Types: Sequence/Fallback >=1 child, Repeat/Retry exactly1, Wait/MoveTo/Gripper 0.
Repeat params {mode:'count'|'duration',count:integer 1..10000,duration_s:number 0.1..86400}; Retry {attempts:integer 1..100}; Wait {seconds:number 0..3600}; MoveTo {group:'left_arm'|'right_arm'|'both_arms',state:string,velocity:number (0,1],acceleration:number (0,1]}; Gripper {arm:'left'|'right',command:'open'|'close'}.
Max 256 nodes, depth24, unique node IDs, no NaN/Inf. Run uses immutable validated snapshot + XML digest. Save uses expected revision to prevent lost edits; run button requires saved matching revision.
XML root BTCPP_format=4; BehaviorTree ID=task id. Node name=id. Sequence/Fallback builtins; Repeat count -> Repeat num_cycles; Repeat duration -> RepeatFor seconds; Retry -> RetryUntilSuccessful num_attempts; Wait -> RebotWait seconds; MoveTo -> RebotMoveTo group,state,velocity,acceleration; Gripper -> RebotGripper arm,command. Import only this vocabulary, no SubTree/include/Script/blackboard expressions/external paths.

## ROS contract
Official action /bt_console/execute_tree (btcpp_ros2_interfaces/action/ExecuteTree): target_tree=task.id; payload JSON {run_id,xml}. Runtime validates supplied vocabulary and rejects busy goals. Runtime publishes JSON String /bt_console/events: {run_id,event:'node'|'run',node_id,status,message?}; status enum IDLE/RUNNING/SUCCESS/FAILURE/SKIPPED. Trigger /bt_console/info returns JSON {mode:'simulation'|'planning',busy,ready}; Trigger /bt_console/list_states -> JSON {states:[string,...]}. Simulation means workflow-only dry run, NOT kinematic/path success; UI calls it '동작 모의'. Planning mode uses real MTC planning and /mtc_native/execute_task_solution, only on explicit run, requires existing healthy planning session.

Run lifecycle via Python: STARTING/RUNNING/CANCELING/SUCCEEDED/FAILED/CANCELED/UNKNOWN. POST cancel can never claim physical completion based only on cancel request acknowledgment. New run rejected while one unresolved. Reconnect does not reexecute. Status reflects executor actual mode/readiness. On bridge disappearance active run UNKNOWN. API never performs torque, reset, or process ownership changes. Sim runtime has no CAN mount and isolated ROS_DOMAIN_ID=178.

## Web API
GET /api/status -> {backend:{connected,mode,ready,message},active_run:Run|null}; GET /api/catalog -> {nodes:[{type,label,category,defaults}],groups:[],arms:[]}; GET /api/states -> {states:[],available,message}; GET /api/tasks -> {tasks:[{id,name,description,revision,updated_at}]}; GET /api/tasks/{id} -> {task,revision}; PUT /api/tasks/{id} body {task,revision:null|int} -> {task,revision}; DELETE /api/tasks/{id}?revision=N.
POST /api/validate {task} -> {valid,errors:[{node_id,message}],xml}; POST /api/import {format:'json'|'xml',content:string} -> {task}; GET /api/tasks/{id}/xml -> text/xml. POST /api/runs {task_id,revision,mode} -> Run; GET /api/runs -> {runs:Run[]}; GET /api/runs/{id} -> Run; POST /api/runs/{id}/cancel -> Run.
Run: {id,task_id,task_name,revision,mode,status,started_at,finished_at,error,node_states:{id:status},events:[{seq,time,node_id,status,message}],xml_sha256}.
Errors HTTP {error:string,details?:...}. Mutations require X-Rebot-Token from GET /api/session {token}. API requires local Host and same-origin, payload <=1MiB. Tasks/runs persist atomically in separate console data directory; no secrets or existing robot config copied.

## Verification and delivery
Validate invalid trees, XML escape/roundtrip, persistence revision conflicts, no-auto-run, action reject/cancel/late acceptance/disconnect, history replay, frontend tree ordering and undo, browser core workflow. Build official BTROS2 and own runtime in isolated image. Run workflow simulation through real official ROS action; planning connection verified read-only; no physical motion during this implementation. Ship reproducible pinned source lock, build/start/stop/status CLI, cheat sheet, feature/source matrix. Open working console. Report exact physical validation limits.
