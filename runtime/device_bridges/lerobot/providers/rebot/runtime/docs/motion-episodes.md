<!-- atr-doc
doc_type: design
subtype: feature
status: draft
authority: proposal
audience: [operator, developer]
scope: [b601_motion_demonstrations]
summary: Collect ten B601 motion-planning demonstrations for axis-conditioned specimen transfer and evaluate synthetic augmentation.
decision_status: proposed
related_docs:
  - system/device_bridges/lerobot_bridge.md
  - system/runtime/lerobot_dataset_policy_naming.md
  - runtime/device_bridges/lerobot/providers/rebot/runtime/docs/vla-node.md
supersedes: []
-->

# B601 motion-planning demonstrations

## Summary

Collect **ten physical episodes total**, five per arm. One episode follows one specimen from HOME through the printer, scale and UTM, ending back at HOME. The axis names refer to the printed specimen. The chosen axis should stand vertically between the platens.

The [collection plan](motion-episode-seeds.json) lists intended recordings. The recorder and exporter are available in **Manipulation Bridge → LeRobot → Record → 6.1 MTC RECORDING**. Collection, policy training and the proposed augmentation pilot are separate activities.

## Record a physical skill

For a dedicated recording workflow, save it as its own task in the MTC editor, select that revision in the bridge and use **Training · project dataset** or **Holdout · separate dataset**. The collector does not require a seed slot. Include the preceding BT actions in the recording. The training range is independent of the execution graph. A HOME move, table approach or VLA node does not trim the recording.

1. Open **Manipulation Bridge → LeRobot → Record → 6.1 MTC RECORDING** at `/lerobot#physical-skills-tab`. Choose a project and a saved task. **Record task** in **Tasks · Vision · Workcell** and **MTC Recording** in the managed MTC editor pass the selected task and revision to this section. The same controls cover printer pickup, table transfers and UTM removal, including the automatic arm branch.
2. Choose a matching collection slot or a dataset split. Set the folder's **Episode count**, review the instructions and select the cameras. The default uses all three RGB-D cameras. For ordinary tasks, **Pre-roll** includes 1, 2 or 3 seconds before the run. **Node instructions** are editable per saved path in the detailed modes.
3. **Start recording** runs the physical robot once. After the cameras are ready the initiating tab submits the selected task revision. Keep the tab visible during preparation. On success the recorder saves the full take, creates the first label revision and exports LeRobot. **Stop recording** ends capture only. Use **Cancel run** to cancel motion. The standalone task console retains separate arming and execution.
4. Go to **Trajectories**. Select the take and camera, play or step through the footage, and pause at a boundary. **Split here** starts a new skill at that frame. **Merge back** keeps the previous instruction. Frame ranges in the editor include both displayed endpoints. Recorded events identify individual nodes where possible. Stages without distinct timing stay under their enclosing node. Use **Node for selected frames** to assign a more precise path and edit the instruction for that range. **Save instructions** creates an annotation revision.
5. In **Trajectories**, choose the first and last training frames with **Start here** and **End here**. Both displayed frames are included. **Full take** restores the original range. Select **LeRobot task**, edit the instruction and save. **Export LeRobot** creates one episode for that range. Each label revision exports to a separate folder and preserves the complete recording.
6. **Ready for training** appears when the project dataset has been published. The initiating tab selects the complete training dataset. **Open in Dataset Manage** selects the same source. **Use for training** opens Train with that dataset, including after a page reload. **Use profile dataset** clears that selection. Holdout recordings remain available for dataset review. These actions do not launch training or augmentation.

### Record X/Y/Z transfers from HOME

In **UTM Handling · Recording**, choose **X PICK**, **Y PICK** or **Z PICK** for the left or right arm. These six tasks are independent copies of the production transfers. Select **Training · project dataset**, then **Start recording**.

The folder counts successful captures across all six tasks. Replace the specimen, then use **Next episode** to run once more. In manual mode, **Episode count** tracks the project goal. Each button press runs one task. **Retry episode** runs the same task with a fresh observation and plan. A successful replacement keeps the original episode's position. An interrupted retry leaves the previous take in place. **Rewind** seeks the preview to frame zero. **Delete episode** removes the take from the active list and count. **Undo delete** restores the last archived take. Existing files and merged datasets are preserved.

The printer pickup node uses **During GraspNet → Return HOME before pickup** (`mtc.start_from_home`). The wrist D405 observes the specimen once. The empty arm returns HOME while the planner uses that observation and the planned HOME joint state to solve the connected transfer. The first D405 pose stays in `specimen_pose.json` even though the preparation frames are excluded.

Recording starts at departure after both HOME and planning complete. The recorder matches the pickup node and run IDs on `pick_ready` or the first `pregrasp` marker. Pre-roll is disabled for this mode. A run that never reaches departure produces no training take. Keep **Full take** to include pickup, weighing, table regrasp, UTM placement and the final empty return.

**Grouped skills** is the default for HOME departures with a printer pickup, weighing and either an X/Y table regrasp or a direct Z transfer. Both the frame task and the native language subtask follow the action markers and measured passage times of that run. Loaded HOME waypoints retain their transfer instruction. No new motion or pause is needed.

| Instruction | Recorded interval |
| --- | --- |
| `PRINTER PICK` | Depart HOME, pick the specimen and exit the printer |
| `WEIGH` | Approach the scale, weigh and pick up the specimen again |
| `TABLE PLACE` | Leave the scale, set the specimen down on the table and retract |
| `X PICK` or `Y PICK` | Approach for the selected regrasp, carry to the UTM and release |
| `Z PICK` | Regrasp at the scale, carry directly to the UTM and release without a table turn |
| `HOMEPOSE` | Withdraw the empty gripper and return HOME |

The original node timings remain in the recording and in the export's `node_segments`. **Task + HOMEPOSE** retains the earlier two-label mode. **Per segment** remains available for individual node instructions.

### Collect a series with Auto Reset

Enable **Auto Reset** on the selected recording task. Choose a saved return task for its source bed. Use **Add next task** to mix arms or axes in the same recording folder. A single row repeats one recording. The browser remembers the links for this project and starting task. If the specimen starts on the platen, select **Reset before first episode**.

**Start auto collection** runs the list in order until the project reaches **Episode count**, including previously saved takes. Each reset matches the incoming recording. For example, after left X followed by right Y, the right arm picks from the platen, passes through loaded HOME and places on the right printer bed. The final recording leaves the specimen on the platen. **Stop after episode** and **Stop after reset** finish the active task. **Cancel run** cancels active motion. A failed task or publication ends the series. A page reload reconnects to the running collection without submitting another start.

Open **UTM Handling · Auto Reset** in the MTC editor to change either return. The **Place on printer bed** transfer uses the measured grasp, registered bed pose and supported placement solver. **Bed spread radius (mm)** defaults to 30. Zero selects the center. Each bed has its own scrambled Sobol sequence. A square-root radial transform distributes one center per reset over the disk, limited by the specimen footprint and bed edge. All IK alternatives use that point. The cursor advances only on release. Retrying before release preserves the target, including after a worker restart.

The D405 uses the UTM removal detector first. The most recent release pose can supply a grasp hint for the same platen. Pickup and loaded return include the same stationary depth obstacles. The search worker retains the latest applied UTM position across serial gaps within the same workcell revision. Changes to actual collision geometry or the held object still invalidate a cached path.

To preview several simultaneous specimens offline, run `python3 tools/bed_sampling.py --count 3 --width-mm 50 --depth-mm 50 --tool-width-mm 170 --approach-mm 25`. This example reserves 170 mm for the open gripper, 25 mm in front of the next row and a 5 mm margin. Coordinates are bed-local. The entrance is at negative Y. Fill the back first and unload the front first. The preview does not command a robot or increment a cursor. Automatic collection reuses one specimen per series.

The recorder closes the take before the reset starts. Encoding and publication overlap the reset. The next HOME-based recorder warms its cameras and encoder during bed placement once the previous dataset is published. For a linked printer observation, MoveIt also solves an empty exit to the next task's camera pose during the bed carry. The shortcut uses the released scene and the next task's own printer frame. If the recorder or route is late, the original empty HOME return remains available. The incoming task reuses an already reached view only when its current goal still matches. A fresh stationary D405 view supplies GraspNet. Planning uses the endpoint of the empty return and overlaps that move. Capture starts at pickup departure. Reset motion, observation and planning are excluded from training.

### Use a shared VLA policy

**One task instruction** writes the same text to every training frame across all selected stages. **Per segment** uses each segment's instruction and preserves the previous behavior for older recordings. Both modes keep the node path, timing and original annotation. The exported segment's `task` field identifies the actual LeRobot label.

Both modes also export native LeRobot 0.7 language annotations. The exporter uses the reviewed instructions and the timestamps in the finalized episode. Each segment starts a persistent `subtask` with role `assistant`. The first retained segment starts at frame zero, even when the selection begins inside a node. The rows in `language_persistent` cover the whole episode. Resolve the current instruction with `active_at(t, persistent=rows, style="subtask")`. Node boundaries create no speech or question events, so `language_events` is empty. SmolVLA still uses the frame's `task_index` and `meta/tasks.parquet`.

Only the selected frames enter the exported episode. The complete recording stays in the archive. Keep the setup stages in the selection to include them in training. At runtime, the behavior tree determines when to switch to **VLA → Play loaded**. An annotation alone does not start playback.

The collection plan suggests `X PICK` or `Y PICK` from the saved compression axis on either arm. The suggestions are editable. They only label training examples. Changing a label does not change the demonstrated motion or verify its outcome. Match the label to the observed action.

Compatible training episodes in the same project share one LeRobot dataset. Use **Dataset Manage** to combine different projects manually. Keep each demonstration as a separate episode and hold out evaluation takes. SmolVLA uses the recorded RGB views and joint state. Depth is retained for other uses. After training, use [VLA](vla-node.md) with the same checkpoint and the exact training text.

Recordings live under `~/rebot_lerobot/recordings/physical-skills/<MTC run ID>/`. When a wrist D405 detects the specimen, the recorder saves the first fitted box from that run in `specimen_pose.json`. It includes the estimated center in world millimeters (`position_isaac_world_mm`), orientation (`orientation_xyzw`), transform in meters (`world_transform`), camera serial and capture time. Moving or regrasping the specimen and trimming the clip leave this observation unchanged. If no D405 box is available, the recorder omits the snapshot without consulting the D555.

New recordings stream RGB and quantized depth directly into the native LeRobot dataset under `lerobot/`. The station retains one synchronized RGB-D still per camera and numeric samples in `trajectory.npz`. Label and trim revisions share the video files with the original and reference the selected time range. The recorder can still review and export older recordings that store per-frame archives.

The [dataset publisher](../tools/skill_dataset.py) builds immutable LeRobot snapshots in `physical-skills/datasets/<repo_id>/<version>/`. Each project, split, recording rate and camera layout gets its own dataset. Only exported successful episodes contribute. The folder count includes successful captures in both splits. The training count excludes holdout episodes.

The publisher uses the LeRobot aggregate API and shares finalized video files locally when the filesystem permits. A snapshot becomes available only after the dataset is complete. The ordered `meta/physical_skills.json` contains each episode's node times and instructions. The initial D405 observation follows the same episode index in the attempts sidecar. Retrying, exporting a revised label, deleting or restoring a recording updates the selected set. **Retry dataset save** retries publication without moving the robot.

Each exported `rN/` contains the following files.

| Path | Contents |
| --- | --- |
| `lerobot/` | LeRobot dataset with joint state, accepted actions, timestamps and the selected RGB and depth streams |
| `lerobot/meta/physical_skill.json` | Task and segment instructions, node paths and timing evidence when available, split, arm, stage evidence, sampling gaps, scale result and half-open ranges [start, end) |
| `lerobot/sidecar/attempts/episode_000/<attempt_id>/specimen_pose.json` | Optional first D405 observation. Dataset Manage carries this file with the episode on merge and split. |
| `before/` | Last synchronized RGB and depth stills before the run, or frame zero for a HOME departure, 0.1 mm per depth count |
| `run.json`, `scene.json` | Original execution snapshot, workcell and available camera calibration |
| `mimic.hdf5` | Source demonstration with measured joints, commanded and measured TCP transforms, estimated specimen track when available and subtask signals |

The HDF5 file preserves the first D405 observation in the optional JSON attribute `specimen_pose` on `data/demo_0`. The separate specimen track starts at the selected clip boundary and uses the grasp observation, measured tool poses and support placements. Export runs no simulation, augmentation or training. A successful task result alone cannot certify the final axis.

## Recorder service and API

On the planning host, the user service `ax4lab-physical-skills.service` runs `bash tools/skill_station.sh` from the Rebot runtime. On a new installation run that command as the planning user. It accepts `--console`, `--root` and `--python` overrides. The daemon uses the task console's shared directory for its local socket and starts its passive ROS subscriptions only while armed. Camera owners supply the existing RGB-D streams. The control process never waits on disk or video encoding.

Use `GET /api/manipulation/skills` for recorder state, per-folder `projects` progress, `datasets` with readiness and episode counts, slots, `instruction_presets` and recent takes. POST to the same endpoint with the existing editor session and a JSON `command` field. Set `instruction_source` to `grouped`, `task` or `segment`. The recorder is passive. The bridge submits individual runs. The task console coordinates an explicitly started series and returns its state in `collection`.

| Command | Fields |
| --- | --- |
| `arm` | `task_id`, `revision`, optional `instruction`, `instruction_source`, `seed_id`, `split`, `specimen_id`, `print_id`, `cameras` (subset of `front`, `left_wrist`, `right_wrist`), `pre_seconds` (1–3), `node_instructions` (node path to text) |
| `arm` options | `num_episodes`, `auto_export`, `group_instructions` (skill to text), `action` (`start`, `next`, or `retry` with the previous take's `id`) |
| `auto_start` | `task_id`, `revision`, project goal `num_episodes`, ordered `sequence` of `{task_id, revision, reset: {task_id, revision}}` entries, optional `reset_first` and recording options. The first entry is the selected recording. |
| `auto_stop` | `id` from `collection.id` to stop after the active task |
| `archive`, `restore` | Recording `id` |
| `preview`, `stop` | No additional fields |
| `detail` | Recording `id` |
| `frame` | `id`, zero-based `index`, `camera` |
| `label` | `id`, `label_revision`, optional `instruction`, `instruction_source`, `training_range` with source `start` inclusive and `end` exclusive, optional `segments` and `groups` covering the original take. Omitted fields retain their values. |
| `export` | `id`, saved `label_revision` |

## Available motion tasks

In **Manipulation → Tasks**, open **Printer → Scale → Table → UTM** for the arm and axis you need. Select **Weigh, regrasp on table and place on UTM**. The **Compression axis** selector switches between the direct Z path and an X or Y path with twelve extra stages. The existing direct tasks retain their original routes.

| Setting | Left | Right |
| --- | --- | --- |
| Table X (mm), world frame | 345 | 345 |
| Table Y (mm), world frame | +85 | −85 |
| Print yaw (°), relative to the printer bed | 0 | 0 |

The planner uses the printer observation, the print orientation and the set-down transform to locate the specimen on the table. It plans a new grip and turns the selected printed axis vertical during transfer to the UTM. Either end of that axis may face up. There is no second image acquisition at the table. A specimen that slips or rotates after release can invalidate the estimated grip. Set **Print yaw** to the job's actual bed rotation, especially for symmetric specimens.

The table points are planning defaults. Offline MoveIt checks used one saved scene per arm starting with the specimen already held after printer withdrawal. All four arm and axis pairs produced 20 arm segments through weighing, table regrasp, UTM placement and HOME. The replay checked attachment changes and the final vertical axis. Printer pickup, real contact and repeatability remain unmeasured for the new routes.

## Current context

The local task history reviewed on 2026-12-29 included successful revision 13 transfers on both sides. Their [run records](../console/rebot_tasks/runs.py) contain task snapshots, node events and scale readings. They do not link synchronized images to accepted motor targets. Neither those logs nor a separate VR recording count toward these ten demonstrations.

The [recorder](../tools/skill_station.py) reuses the [media observer](../tools/media_observer.py) and [sample format](../src/rebot_vr_mock/rebot_vr_mock/media_core.py). The [exporter](../tools/skill_export.py) runs in the LeRobot environment. The [VLA node](vla-node.md) handles checkpoint playback.

## Collection plan

| Printed axis | Saved Physical Task, substituting left or right | Right arm | Left arm |
| --- | --- | --- | --- |
| Z | `printer-scale-utm-{arm}` | S01 | S02 |
| X | `printer-scale-table-x-utm-{arm}` | S03, S09 | S04, S07 |
| Y | `printer-scale-table-y-utm-{arm}` | S05, S08 | S06, S10 |

1. Use **Tasks** in the Manipulation workspace. Match the slot to the saved task and actual revision. Keep its execution settings. Task IDs are references for collection and carry no special editor behavior.
2. Use a fresh specimen for each slot. Record the print orientation and actual starting pose. S07–S08 repeat table transfers. Reserve S09–S10 for independent sessions with unseen specimens. Keep all images, clips and generated variants from a source in its original split.
3. Record the existing execution continuously. Select a slot before recording and count it only after reviewing and exporting the run. Preserve incomplete attempts with their failure phase and keep the slot available. A recording failure should never hold the arm at a waypoint.
4. Use a consistent instruction vocabulary across examples. The longer template in the collection plan can describe a full transfer. Keep IDs, outcomes, scale readings and future poses out of the policy input.

### Other Physical Tasks

Keep the first ten focused on transfers. Record post-test UTM removal separately. The remaining maintenance tasks can use manually defined segments.

| Task family | What to label in its own recording |
| --- | --- |
| `mtc_workcell_transfer` | Table pickup, UTM release and the selected arm. A fresh table pickup begins with a different object reference from a known set-down. |
| `utm-pick-{arm}`, `utm-pick-auto` | Post-test condition, actual arm branch, pickup, release at TR or TR_R and HOME. Keep the compression test itself in the experiment record. |
| `bed-clear-*`, `x2d-purge-pull-both-5mm` | Seek, sweep or taught pull, contact estimate when available, withdrawal and arm order. |
| `printer-clear-scale-utm-*`, `unit-cell-printer-clear-scale-utm-*` | Mark clearing as a distinct phase, retaining any overlap with inference. Keep all derived clips under the same parent run. |

### Phase labels within one episode

| Label | End boundary in the executed sequence |
| --- | --- |
| Observe | Reach the printer view and acquire the D405 observation |
| Pick | Close on the specimen and lift clear of the bed |
| Transfer to scale | Withdraw, reach the pan and release |
| Weigh | Finish the scale read or record its unavailability |
| Regrasp at scale | Close and lift clear of the pan |
| Set down on table, X/Y only | Place flat at the saved table point and open |
| Reorient, X/Y only | Regrasp, lift and turn the selected axis vertical |
| Place on UTM | Release on the lower platen |
| Return | Retreat and complete HOME |

The revision 13 graph groups this work under `pick`, `printer-held-home` and `scale-utm`. Use the actual execution clock and offsets within joined trajectories. High-level node events alone cannot locate every close or release inside a [weigh transfer](../tools/mtc_weigh_transfer.py). Store frame ranges per phase and generate termination signals offline. These boundaries add no commands, pauses or vision requests.

For X/Y, save the resolved `mtc.table_regrasp` fields `axis`, `point_xy_m` and `print_yaw_deg`. Z omits this field. Carry the specimen pose from the grasp transform and executed tool pose to the table support plane. Use the settled pose for the next grasp and update the attachment after closing. Record this pose as estimated. No second localization is needed at the table. Turning X upright involves rotation about printed Y, and turning Y upright involves rotation about printed X. A yaw change alone leaves Z vertical.

For both arms, X/Y setdown uses the scale release FK to estimate the specimen's horizontal position and heading on the pan. The registered support and measured box dimensions determine its settled height. After the fingers close, the measured TCP defines the new grasp transform. The saved table specimen pose includes the 0.5 mm clearance once. No fixed table Z bias is applied.

The worker updates only the loaded descent and open-jaw withdrawal during the existing carry. It keeps the solved carry and subsequent regrasp endpoints and uses the same MoveIt scaling. When `pick_planner.compact_cartesian` is true, the resident planner sends the complete future state to MoveIt for collision checking and removes the echoed start state from the reply before Python reads it. Older planners use the direct service call.

The run log records `MTC_TABLE_GRASP_MEASURED` and `MTC_TABLE_FEEDBACK_APPLIED` with the Cartesian adjustment and calculation time. If the local solve is late or fails, the worker immediately uses both original MTC segments and logs `MTC_TABLE_FEEDBACK_FALLBACK` with the estimated bottom gap. A late result cannot change the withdrawal once descent starts. The scale lift and direct scale-to-UTM calibration are independent.

## Capture contract

Subscribe to the active camera owners and controller outputs without reopening devices. Use a bounded writer queue. Preserve the original [camera configuration](../config/media.json) and report actual rates and gaps.

| Per-frame data | Source and units |
| --- | --- |
| `observation.state` | Measured positions from `/hardware/joint_states` |
| `action` | Controller-accepted positions from `/hardware/accepted_targets` |
| `observation.images.*` | RGB uint8, D555 `front` 896×504 and D405 `left_wrist`, `right_wrist` 640×480 |
| `observation.depth.*` | Matching float32 depth in metres, zero invalid |
| `observation.source_time`, `observation.sample_time` | Monotonic host seconds per source and sample |
| Capture diagnostics | `/hardware/output_status`, dropped samples, missing channels and phase boundaries |

Use the media layout for both 14-element float32 vectors. In operator left then right order, each arm has joints 1–6 in radians followed by `gripper_joint1` in metres of single-finger travel. Convert gripper commands with `joint_vector(action=True)`. At the proposed 30 Hz export rate, pair each observation with the first accepted target at or after it within one tick. Flag gaps. Never fill missing actions from joint feedback or a planned path.

Store a sidecar per attempt with the seed ID, MTC run `id`, task ID, revision, snapshot hash, actual target, `plan_only`, status, specimen and print IDs, calibration revision, object and tool transforms, observed outcomes and optional experiment context. Keep the enclosing experiment `run_id` separate. Verify physical execution from the target and recorded output. A planning result alone is insufficient.

Track transfer, axis, HOME and weighing outcomes separately. Preserve `measurement_state` and nullable `weight_g`. A missing reading does not invalidate a successful transfer. If symmetry or occlusion prevents confirming the final axis, label it unknown and retain the estimated transform separately.

## Offline pilot and evaluation

1. Export S01–S08 to a local LeRobot dataset such as `local/b601_compression_seed`. Reserve the `eval_` prefix for later policy rollouts. Keep S09–S10 out of training, normalization and augmentation. Start with RGB, measured state and instruction. Retain depth and stage labels for reconstruction and analysis.
2. Implement the B601 workcell and subtask mapping in the Isaac Lab integration. The existing OMX cube example and joint replay do not establish B601 manipulation success. Use the [HDF5 contract](../../../../../../device_bridges/isaac_lab_hdf5.py) with the matching environment, `data/demo_N/actions`, `initial_state` and `obs/datagen_info` containing `object_pose`, `eef_pose`, `target_eef_pose` and `subtask_term_signals`. Include both arms, the specimen, printer bed, pan, table and platen.
3. Try five Mimic retargets per training seed within the observed print-pose range. Recompute the grasps and placements for each changed geometry. After a simulated transfer succeeds, render a nominal view set and two randomized sets using the plan's lighting and exposure ranges. Preserve camera geometry and axis labels. Log parent ID, random seed, transforms and outcome. The budget is **40 trajectory attempts and at most 120 rendered episodes**.
4. Compare real-only and augmented policies under the same training budget. Report arm error in degrees and finger error in millimetres by phase on each held-out recording. Separately report simulated pickup, pan release, regrasp, correct-axis placement and HOME outcomes. Two held-out transfers cannot establish Z generalization or real rollout reliability.
5. Package the selected checkpoint, configuration, processors and dataset `meta/info.json` together. Check the calibrated conversion between the recorded ROS coordinates and native B601 degree commands before using the VLA worker. Keep physical rollout separate from this pilot.
