# AX4LAB Tutorials

**처음이라면** 장비 없이 압축 곡선을 계산한 뒤 가상 실험을 한 번 진행합니다. 실장비 운용자는 [채팅으로 실험 계획하기](user_manual.ko.md#chat-campaign)와 [중단한 런 복구하기](../gui/run_resume.md#saved-runs)를 먼저 확인하세요.

**First visit?** Start with a known compression curve. Then run one virtual cycle and follow the same specimen through the reports. For installation, see [Requirements](../project/REQUIREMENTS.md) and [Install](../../runtime/install/README.md).

| What you want to do | 한국어 | English | What to check |
|---|---|---|---|
| Teach the harness and experiment cycle in Jupyter | [학회 실습](harness_workshop.ko.md) | [Harness workshop](harness_workshop.en.md) | 01–03 agent harness and Design handoff · 04–09 Gyroid, transfer, measurement, optimization, recovery and MCP review |
| Run a virtual study on another computer | [실습 키트 설정](harness_workshop.ko.md#다른-pc에서-수업할-때) | [Classroom setup](harness_workshop.en.md#teaching-on-another-computer) | 10–11 room settings, Gyroid or airless tire, four LHS and six BO trials |
| Recompute a report from a ZIP | [실험 결과 재현](user_manual.ko.md#reproduce-a-run) | [Reproduce a run](user_manual.en.md#reproduce-a-run) | 12 output hashes and the effect of changing the mass in the SEA calculation |
| Check analysis without a model or devices | [압축 리허설](experiment_recipes.ko.md) | [Compression rehearsal](experiment_recipes.en.md) | 200 N over the planned window, 1 J and 0.1 J/g with 10 g |
| Start from Live, inspect one virtual cycle and replay it | [첫 자율 실험](first_autonomous_run.ko.md) | [First autonomous run](first_autonomous_run.en.md) | Run ID, specimen ID, virtual source and terminal result |
| Plan in ORC, schedule LHS and BO or compare fixed geometries | [실험 계획과 순서](user_manual.ko.md#chat-campaign) | [Plan a campaign](user_manual.en.md#chat-campaign) | Design variables, count, printer routes, measurement and review |
| Save a LangGraph version and load editable inputs | [실험 설정 저장·복원](user_manual.ko.md#setup-versions) | [Reuse a setup](user_manual.en.md#setup-versions) | Graph version, SHA-256 and drafts pending review |
| Register models and devices, record a demonstration, recover a run | [운영자 실습](user_manual.ko.md) | [Operator walkthroughs](user_manual.en.md) | Active profile, owner, job and next allowed action |
| Prepare a Bambu print without sending it | [프린터](device_workspace_3dp_usage.ko.md) | [3D printer](device_workspace_3dp_usage.en.md) | Source, placement, materials, sliced file and digest |
| Check UTM video and distinguish the sources of pose evidence | [비전·카메라](device_workspace_vision_camera_bridge_usage.ko.md) | [Vision](device_workspace_vision_camera_bridge_usage.en.md) | Camera, timestamp, specimen and decision |
| Review a force curve, mass, next proposal and native tool calls | [실험 결과 검토](user_manual.ko.md#measurement-audit) | [Audit a result](user_manual.en.md#measurement-audit) | Measurement window, full trace, source records and accepted observations |

**Jupyter 실습**은 Live 런을 시작하지 않습니다. Open **Main → Run Control → Tutorials** for the notebooks. The [workshop kit](../../runtime/web/static/tutorials/AX4LAB-Harness.zip?raw=true) contains the launcher and lessons. The [study ZIP](../../runtime/web/static/tutorials/example-study.zip?raw=true) contains inputs and outputs for lesson 12.

**Test 모드도 실제 장비를 구동할 수 있습니다.** 가상 실습은 **Virtual Bridge · Virtual Lab**에서 네 장비 항목 모두 **Preflight only**인지 확인한 뒤 진행합니다. **Installed Printer** can operate a printer even when it skips the print body. **Physical Print** can fabricate the specimen. Check every saved device setting before requesting either path.

## Before following a screenshot

The [22 December 2026 capture record](assets/screenshots/2026-12-22/capture_manifest.json) describes the tutorial figures. They illustrate controls in an isolated installation. Use your own run ID, device profiles, checkpoints and measured values. The [screen reference](../../system/runtime/gui/visual_structure.md) covers the surrounding pages.

| To return to… | Use… | Effect |
|---|---|---|
| A conversation | **Chat → History** | Opens messages |
| A plan for a new experiment | **Setups → Load as draft** | Loads the saved graph and editable inputs for review |
| An interrupted experiment | **Saved runs → Restore paused** | Restores an eligible original checkpoint. Review the permitted continuation separately. |
| Recorded evidence | **replay → Open recording** or **Virtual Lab → Progress** | Reads recorded events without sending device commands |

## What to keep at the end

Retain the run, cycle, attempt and specimen IDs with geometry, print job, mass source, UTM test number and raw-file references when present. Label simulated results explicitly. Preserve the analysis window and units, the BO observation decision and any next-design reference. A proposed STL alone documents a design. Check separate fabrication and test records before counting it as a tested specimen.
