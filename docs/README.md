<!-- atr-doc
doc_type: index
subtype: index
status: active
authority: navigation
audience:
  - user
  - operator
  - developer
  - maintainer
scope:
  - repository_documentation
summary: Audience-, type-, and domain-oriented index for AX4LAB documentation.
related_docs:
  - docs/tutorials/harness_workshop.en.md
  - README.md
  - docs/concepts/agent_harness.en.md
  - system/standards/documentation_standard.md
  - system/templates/document_types.md
  - system/agents/README.md
  - system/agents/agent_api_connection_matrix.md
  - system/device_bridges/README.md
  - system/device_bridges/bridge_api_connection_matrix.md
  - system/retained-history/README.md
  - system/runtime/current_code_snapshot.md
  - system/runtime/agent_harness.md
  - system/runtime/runtime_ide.md
  - system/runtime/three_level_control_model.md
  - system/modularity.md
supersedes: []
-->

# Documentation Index

[Project overview](../README.md) · [한국어 안내](README.ko.md) · [첫 실행](tutorials/first_autonomous_run.ko.md) · [사용자 설명서](tutorials/user_manual.ko.md)

Start with the task you have in front of you. The [operator manual](tutorials/user_manual.en.md) follows a complete session. The sections below explain individual screens and decisions.

| Goal | Start here |
|---|---|
| Teach AX4LAB in Jupyter | **Main → Run Control → Tutorials** opens a separate window. [Choose one of three tracks](tutorials/harness_workshop.en.md). The agent harness takes 45 minutes, the Gyroid experiment takes 85 minutes and the lab setup and reproduction track takes 40 minutes. [한국어](tutorials/harness_workshop.ko.md) |
| Use another computer | [Download the workshop kit](../runtime/web/static/tutorials/AX4LAB-Harness.zip?raw=true) and run `python start.py` in the extracted folder. See [room setup](tutorials/harness_workshop.en.md#teaching-on-another-computer) for installation and offline use. |
| Recalculate a result | [Export a run from Live](tutorials/user_manual.en.md#reproduce-a-run) → [Rebuild a report](../system/runtime/autonomous_experiment_runtime.md#offline-workflow) or open lesson 12 with the [example study](../runtime/web/static/tutorials/example-study.zip?raw=true). |
| Explore a 15-cycle campaign | [Gyroid selection](../runtime/web/static/tutorials/01_Gyroid_selection.ipynb) · [Harness audit](../runtime/web/static/tutorials/02_Harness_audit.ipynb) |
| Install and run the application | [Installation](../runtime/install/README.md) → [Tutorial selector](tutorials/first_autonomous_run.md) |
| Look up a command or screen | [AX4LAB cheat sheet](cheatsheet.md) |
| Plan from a chat message | [ORC and follow-ups](gui/gui.md#orc-chat-route) · [English worked example](tutorials/user_manual.en.md#chat-campaign) · [한국어 예시](tutorials/user_manual.ko.md#chat-campaign) |
| Choose or change specimens | [Design Workspace](gui/design_workspace.md) → [Specimen schedule and shared equipment](concepts/workcell.md#plan-a-series-in-live) |
| Reuse a plan or continue a stopped run | [Setup versions](gui/gui.md#save-and-load-an-experiment-setup) · [Saved runs and Resume](gui/run_resume.md#saved-runs) |
| Prepare the workcell | [Register devices](gui/gui.md#register-devices) · [Weighing and serial data](gui/serial_communication.md) · [Equipment Skills](gui/equipment_demonstration.md) |
| Check an active run | [Live cards and tool evidence](gui/gui.md#live-cards-and-tool-evidence) · [Active hardware alerts](gui/hardware_alert_lifecycle.md) |
| Inspect a result | [Virtual Lab](gui/gui.md#virtual-lab) · [Replay](gui/run_replay.md) · [Original files](gui/artifact_preservation.md) |
| Understand the existing screens | [Screen tour and illustrated examples](../system/runtime/gui/visual_structure.md) |
| Review or extend operator controls | [Operator interaction contract](../system/standards/operator_interaction.md) |
| Understand the system and retained results | [Control model](../system/runtime/three_level_control_model.md) → [Recorded results](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md) |
| Change or extend a module | [Modularity](../system/modularity.md) → [Runtime IDE](../system/runtime/runtime_ide.md) → [Packages](../runtime/packages/README.md) |
| Inspect an agent or device contract | [Agent references](../system/agents/README.md) · [Bridge references](../system/device_bridges/README.md) |
| Find older decisions | [Historical archive](../system/retained-history/README.md), not current operating instructions |

## Summary

Current references describe the checked-in implementation. Guides explain how
to use it. Evidence reports describe only the dated checks and runs they name.
Designs and plans do not establish implemented behavior.

## Scope

This index covers public project documentation, including the separate
[historical archive](../system/retained-history/README.md). Generated run data, credentials,
datasets, and local-only retired artifacts are not made public by linking them.
The [documentation manifest](../system/document_manifest.yaml) defines the subset with
machine-enforced metadata; it is not the complete repository file inventory.

## Evidence Basis

- [December integration, 2026-12-22](gui/gui.md#physical-and-virtual-evidence) covers the supplied-specimen physical runs, the virtual series, isolated local-model planning, graph restoration and slicer checks. Each has a separate scope.

- [Campaign archive audit, 2026-09-28](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md):
  15 retained experimental observations and their STL, curves, properties and BO
  records; not a new unattended hardware trial.
- [Earlier supervised one-cycle report, 2026-09-07](../system/runtime/evidence/2026-09-07-supervised-closed-loop.md):
  mixed-mode demonstration with explicit deposition and specimen-identity limits.
- [Code/documentation audit, 2026-09-28](../system/maintenance/code_documentation_audit_20260928.md):
  dated main-code, test, campaign and separate RPT-worktree distinctions.
- [Documentation standard](../system/standards/documentation_standard.md):
  authority, classification and verification rules.

## 1. Audience Paths

| Reader | Recommended sequence |
|---|---|
| New operator | [Install](../runtime/install/README.md), [first run EN](tutorials/first_autonomous_run.en.md) / [Korean](tutorials/first_autonomous_run.ko.md), [user manual EN](tutorials/user_manual.en.md) / [Korean](tutorials/user_manual.ko.md) |
| Existing operator | [GUI reference](../system/runtime/gui/visual_structure.md), [Live details](gui/gui.md), [Replay](gui/run_replay.md), relevant workspace guide below |
| Researcher / reviewer | [System architecture](../system/runtime/architecture.md), [recorded results](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md), [inspection protocol](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md#reproduction-protocol), [safety boundaries](../system/runtime/guardian_graphwide_safety.md) |
| Developer | [Code snapshot](../system/runtime/current_code_snapshot.md), [control model](../system/runtime/three_level_control_model.md), [runtime](../system/runtime/langgraph_runtime.md), [module contracts](../system/modularity.md) |
| Documentation contributor | [Writing standard](../system/standards/documentation_standard.md), [templates](../system/templates/document_types.md), [contributing](project/CONTRIBUTING.md) |

## 1.1 Documents by Type

| Type | Meaning | Entry point |
|---|---|---|
| Index | Navigation, not a second runtime specification | This page |
| Standard | Authoring, evidence and publication requirements | [Standards](../system/standards/documentation_standard.md) |
| Reference | Current implemented behavior with source ownership | [Runtime snapshot](../system/runtime/current_code_snapshot.md) |
| Guide | Operator/developer procedure | [Tutorials](tutorials/first_autonomous_run.md) |
| Design / Plan | Proposed decisions or implementation work; check lifecycle and branch | [Plans](../system/plans) · [Designs](../system/specs) |
| Evidence | Dated observations and checks, with limits | [Evidence map](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md) |
| Archive | Historical intent; never a current execution instruction | [Archive index](../system/retained-history/README.md) |

## 1.2 Authority and Conflict Resolution

Actual code, active graph/module configuration and run evidence establish
implementation and execution facts. A reference can explain those facts but
cannot override them. Follow the [standard's authority rules](../system/standards/documentation_standard.md)
when documents disagree; do not treat a past successful run as current device readiness.

<a id="2-documents-by-domain-실제-런타임-구조-요약"></a>

## 2. Documents by Domain: Runtime Structure

| Domain | Maintained owner documents |
|---|---|
| Execution, routes and modes | [Current snapshot](../system/runtime/current_code_snapshot.md), [closed loop and pages](../system/runtime/closed_loop_and_pages_reference.md), [experiment API](../system/runtime/autonomous_experiment_runtime.md) |
| Graph and module lifecycle | [LangGraph](../system/runtime/langgraph_runtime.md), [Runtime IDE](../system/runtime/runtime_ide.md), [modularity](../system/modularity.md), [packages](../runtime/packages/README.md) |
| Graph-owner tasks and inference | [Agent harness](concepts/agent_harness.en.md) → [Task and decision runtime](../system/runtime/agent_harness.md) |
| Check a specimen route and follow a handoff | [Workcell and station ownership](concepts/workcell.md) |
| Understand shared queues and compare schedules | [Common workcell execution](concepts/workcell_execution.md) · [Adaptive scheduling](concepts/adaptive_scheduling.md) |
| Review a research archive | [Report and reproduction API](../system/runtime/autonomous_experiment_runtime.md#research-reports-and-experiment-reproduction) |
| Models and credentials | [Agent program baseline](../system/runtime/agent_program_baseline.md), [API keys](../system/runtime/api_keys.md) |
| Safety and recovery evidence | [Guardian](../system/runtime/guardian_graphwide_safety.md), [hardware alerts](gui/hardware_alert_lifecycle.md) |
| Run persistence and playback | [Loop artifacts](../system/runtime/loop_artifact_archiving.md), [read-only Replay](gui/run_replay.md) |
| Knowledge | [Wiki and memory](../system/knowledge/wiki_memory.md), [operations (Korean)](../system/knowledge/markdown_memory_operations.ko.md), [Source Library (Korean)](../system/knowledge/manual_rag_knowledge.ko.md), [runtime reference boundary](../system/knowledge/runtime_reference_safety.md), [publication](../system/knowledge/publication.md) |
| Platform explanations | [English AX4LAB Wiki](../system/knowledge/wiki/platform-overview.md) |

Test mode is not a universal guarantee of no physical effects. Installed-printer
and physical-printing scenarios have different boundaries; use the
[tutorial's mode procedure](tutorials/first_autonomous_run.en.md) and the
[scenario reference](../system/runtime/autonomous_experiment_runtime.md).
Package loading, module application, graph activation and run execution are
separate actions; see [modularity](../system/modularity.md).

<a id="3-페이지별-문서-맵"></a>

## 3. Documentation by Page

The [screen reference](../system/runtime/gui/visual_structure.md) contains the screenshot tour.
The table below points to operating instructions, not archived design proposals.

| Page | Route | Instructions |
|---|---|---|
| Main GUI | `/` | [User manual](tutorials/user_manual.en.md), [register and assign devices](gui/gui.md#register-devices) |
| Live GUI | `/live`, `/planning` | [Live reference](gui/gui.md), [Setup and Chat contracts](gui/reference/live_gui_reference_alignment.md) |
| LLM Connections | `/llm-connections` | [Register a model endpoint](gui/gui.md#llm-connections-window) |
| Test Mode Settings | `/test-mode-settings` | [Check device modes and length](gui/gui.md#test-mode-settings-run-length) |
| Virtual Lab | `/static/virtual-lab.html#progress` | [Compare two specimens](gui/gui.md#virtual-lab) |
| Design | `/design` | [Profiles, final STL and DesignAgent](gui/design_workspace.md) |
| Serial Communication | `/serial` | [CAS and QM100T](gui/serial_communication.md), [QM100T display calibration](gui/qm100t_model.md) |
| PLC Safety | `/plc` | [PLC bridge](../system/device_bridges/plc_safety_bridge.md) |
| Tutorials | `/tutorials` | [12 Jupyter notebooks](tutorials/harness_workshop.en.md), a sample report and two supplementary exercises on [15 archived cycles](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md). |
| Jupyter workshop | `/tutorials/workshop#11` | Lessons 1–12 open in a separate tab. Start at 11 for the two-printer exercise or 12 for a reproduction ZIP. |
| Replay | `/replay` | [Read-only replay](gui/run_replay.md) |
| Runtime IDE | `/ide` | [Runtime IDE](../system/runtime/runtime_ide.md) |
| Live Canvas | `/ide/live-canvas` | [Report layout and module settings](gui/gui.md#module-management) |
| Module Management | `/module-management` | [Module lifecycle](../system/modularity.md) |
| Knowledge | `/knowledge` | [Find a source or delivery receipt](gui/gui.md#knowledge-and-sources), [Wiki and memory](../system/knowledge/wiki_memory.md) |
| 3DP | `/printer` | [English](tutorials/device_workspace_3dp_usage.en.md) / [Korean](tutorials/device_workspace_3dp_usage.ko.md), [Bambu runtime](../system/hardware/bambulab_x2d_device_bridge_runtime_guideline.md) |
| Vision Camera Bridge | `/device-bridge/vision-utm` | [English](tutorials/device_workspace_vision_camera_bridge_usage.en.md) / [Korean](tutorials/device_workspace_vision_camera_bridge_usage.ko.md), [ROS runtime](../system/hardware/utm_ros_vision_runtime_bridge.md) |
| LeRobot | `/lerobot` | [Robot workspace](../system/hardware/lerobot_robotis_manipulation_runtime_guideline.md), [dataset naming](../system/runtime/lerobot_dataset_policy_naming.md) |
| BO | `/bo` | [Objective and bounds](gui/gui.md#objective-and-bo-workspace), [BO reference](../system/agents/bo_agent.md) |
| Windows Automation | `/equipment/windows` | [Equipment profile and evidence](gui/gui.md#windows-equipment-evidence-proof-checklist), [Windows equipment guide](../system/hardware/windows_pyautogui_equipment_agent_guideline.md) |
| Equipment Agent Manager and Expert Teaching | `/equipment/agent-manager`, `/equipment/teaching` | [Author and review Skills](gui/equipment_demonstration.md) |

For a paused run, first identify the **last confirmed effect**. Start with [Resume routing](gui/run_resume.md), then check [printer monitoring](gui/printer_wait_recovery.md), [Vision review](gui/vision_review_recovery.md), or [Equipment selection](gui/equipment_selection_recovery.md). A missing receipt calls for reconciliation before any retry.

<a id="4-에이전트별-문서-맵"></a>

## 4. Documentation by Agent

The [agent index](../system/agents/README.md) owns the complete ten-agent inventory and
figure navigation; the [connection matrix](../system/agents/agent_api_connection_matrix.md)
compares their APIs, effects and evidence.

[ORC](../system/agents/orchestrator_agent.md) · [DSN](../system/agents/design_agent.md) ·
[SPC](../system/agents/specimen_agent.md) · [VIS](../system/agents/vision_agent.md) ·
[MAN](../system/agents/manipulation_agent.md) · [EQP](../system/agents/equipment_agent.md) ·
[ANL](../system/agents/analysis_agent.md) · [KNW](../system/agents/knowledge_agent.md) ·
[BO](../system/agents/bo_agent.md) · [GRD](../system/agents/guardian_agent.md)

Legacy `.txt` guides are not interchangeable with these current references.
Some are still consumed by runtime code; consult their explicit scope before editing.

<a id="41-디바이스-브릿지별-문서-맵"></a>

## 4.1 Documentation by Device Bridge

[The device bridge references](../system/device_bridges/README.md) cover Printer
Fleet, Bambu, LeRobot, Windows PyAutoGUI, UTM Vision, and simulators.
[PLC Safety](../system/device_bridges/plc_safety_bridge.md) is a supplementary integration.
The [bridge matrix](../system/device_bridges/bridge_api_connection_matrix.md) distinguishes
graph-projected entries from provider, sidecar and tool registrations.

Printer setup belongs in the [3DP tutorial](tutorials/device_workspace_3dp_usage.en.md);
the [pre-ejection cleanup guide](../system/device_bridges/x2d_pre_eject_cleanup.md) explains
the specific tested nozzle sequence. Neither document replaces a live readiness check.

<a id="5-폴더별-책임"></a>

## 5. Repository Folder Responsibilities

| Location | Responsibility |
|---|---|
| `runtime/app/`, `runtime/orchestrator/`, `runtime/graphs/` | API, run coordination, graph versions and module configuration |
| `runtime/agents/`, `runtime/packages/`, `runtime/device_bridges/` | Agent implementation, packages and device integrations |
| `runtime/web/`, `runtime/workspaces/` | Web pages, browser assets and workspaces |
| `runtime/knowledge/`, `runtime/memory/` | Knowledge and memory code. Private generated records use installation-specific paths. |
| `runtime/tests/`, `runtime/scripts/`, `runtime/install/` | Tests, utilities and installation |
| `docs/`, `system/` | Operator guides, technical references, evidence reports and figures |

Keep the outer `.env` and `.venv` separate from executable source. Resolve runs, private memory and artifacts using the installation's path bindings. Moving a checkout does not transfer that state.

<a id="6-설명용-문서-폴더"></a>

## 6. Documentation Folders

Operator procedures live in `docs/tutorials/`, `docs/gui/` and `docs/concepts/`. Technical references live under `system/runtime/`, `system/agents/`, `system/device_bridges/`, `system/hardware/` and `system/knowledge/`. Dated evidence belongs to the matching reference's evidence folder. Standards and templates are under `system/`. [Retained history](../system/retained-history/README.md) preserves earlier design decisions.

<a id="7-이전-개발-자료"></a>

## 7. Historical Development Material

Use the [archive index](../system/retained-history/README.md) only for development history.
Older system prompts, UI packages, solver plans and screenshots are not current
instructions. Local-only retired evidence is identified as unavailable to public
readers rather than linked to nonexistent public paths.

<a id="8-문서-유지-규칙"></a>

## 8. Documentation Maintenance

- Update the owning reference when its implementation changes, then review
  dependent tutorials, Wiki explanations and figures.
- Keep current instructions separate from dated evidence and proposed work.
- Check file paths, heading anchors, images and external references, not just
  Markdown syntax. A reachable URL can still be the wrong destination.
- Preserve original experiment evidence; do not relabel a test or inspection
  as physical validation.
- Follow [publication rules](../system/knowledge/publication.md) before adding screenshots
  or private run material.

## Migration Status

The manifest's governed subset and the repository-wide document inventory have
different purposes. Files outside the manifest still require review; they must
not be silently described as unused. The 2026-09-14 relocation is documented in
[repository cleanup](../system/maintenance/repository_cleanup.md).

## Limitations and Known Gaps

Historical test results remain dated. External sites may require authentication,
rate-limit automated requests, or retire URLs. Such cases must be distinguished
from a missing local file and from a verified replacement source.
Runtime-consumed guidance needs a separate behavior review; ordinary documentation
cleanup must not silently change experiment decisions.

## Index Verification

The [file-by-file review](../system/maintenance/documentation_review_20260929.md) records
repository-wide coverage, corrections, link checks and preserved runtime inputs.

The operator walkthroughs use the 2026-12-22 captures from `d6df050`. On 2026-12-28 the workshop routes, downloadable kit and report replay were checked in the working tree based on `cc2fab9`. Check routes in `runtime/app/` and labels in `runtime/web/` when updating this index. Run the governed-document validator from the repository root.

```bash
.venv/bin/python runtime/scripts/validate_documentation.py
```

## Related Documents

- [Documentation standard](../system/standards/documentation_standard.md)
- [Document templates](../system/templates/document_types.md)
- [Current code snapshot](../system/runtime/current_code_snapshot.md)
- [Historical governance design](../system/retained-history/superpowers/specs/2026-08-08-documentation-governance-design.md)
