---
doc_type: reference
subtype: system
status: active
authority: descriptive
audience:
  - user
  - contributor
  - maintainer
  - researcher
scope:
  - repository_changes
summary: Records public, research-artifact-relevant changes to AX4LAB.
source_of_truth:
  - .git
  - runtime/app/research_setups.py
  - runtime/app/specimen_pipeline.py
  - runtime/app/saved_runs.py
  - runtime/app/tool_evidence.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - README.md
  - docs/README.md
supersedes: []
---

# Changelog

This changelog highlights public, paper, runtime, safety, and reproducibility
changes. Detailed implementation history remains in Git.

## Unreleased

### 2026-12-22 integration

The operator guides reflect the `d6df050` application baseline. This entry records changes within the existing release line.

- **Live and ORC.** [Plan a campaign](../gui/gui.md#orc-chat-route) with quantities, geometry, printer assignments and QM100T settings. Ask for a readback, revise selected inputs or queue a note for the next orchestrator review.
- **Setup reuse.** [Experiment setups](../gui/gui.md#save-and-load-an-experiment-setup) saves the selected LangGraph version and editable inputs. [Saved runs](../gui/run_resume.md#saved-runs) restores an eligible checkpoint in a paused state.
- **Design and scheduling.** [Fixed design lists and adaptive searches](../gui/design_workspace.md#fixed-geometry-series) use separate contracts. The [workcell scheduler](../concepts/workcell.md) can overlap independent prints while serializing access to shared test equipment.
- **Inspection.** Live displays queue, transfer, test and [tool evidence](../gui/gui.md#live-cards-and-tool-evidence). Virtual Lab compares specimen histories and curves. [Replay](../gui/run_replay.md#cycle-results) shows archived results, including planned-window and full-travel peaks.
- **Recovery.** [Printer monitoring](../gui/printer_wait_recovery.md) follows matching status evidence. Dedicated recovery steps distinguish reviewing a completed compression from physically collecting the specimen.
- **Verification.** The [December summary](../gui/gui.md#physical-and-virtual-evidence) separates supplied-specimen physical tests, support-free slicer checks and 20 virtual cycles. The 450 trial proceeded automatically after placement. The 425 trial required recovery.
- **Documentation.** Updated the English and Korean entry points, operating tutorials, GUI references and [screen tour](../../system/runtime/gui/visual_structure.md). Dated campaign reports retain their original scope.

### Added

The following entries describe earlier development milestones.

- [Retained 15-observation campaign audit](https://github.com/JIN9811/autonomous_researcher/blob/862f36a/docs/paper/evidence/2026-09-28-campaign-archive-audit.md), distinguishing accepted measurements from failed attempts, recoveries, and unsupported claims of unattended operation.
- Screenshot-based GUI reference and bilingual tutorials for the existing application, with capture conditions and publication manifests.
- Earlier one-cycle integration demonstration (`E-LIVE-LOOP-002`) for
  `run-20260907T043145Z-f6152b`: measured compression CSV, placement/clearance
  verification, Analysis-to-BO feedback, and next-design entry. Includes a
  public artifact hash index, explicit mixed-mode limitations, and synchronized
  evaluation/README navigation. Documentation only; no runtime changes.

- Paper-first dual documentation structure under `docs/paper/`, with the
  closed-loop system contribution primary and the platform contribution
  secondary.
- Six editable Graphviz figures with deterministic SVG renderings.
- Research questions, evaluation matrix, reproduction tiers, safety/ethics
  limitations, interface/deployment appendices, and human-readable
  claim-evidence traceability.
- Machine-readable `docs/paper/artifact_manifest.yaml` with bounded inspection
  and documentation-test evidence.
- Paper-specific authoring and review rules in
  `docs/standards/paper_documentation_standard.md`.
- Publication validator and focused tests for file structure, narrative order,
  claim/evidence IDs, evidence paths and hashes, figure pairs, and private-path
  rejection.
- Public citation, contribution, security, license-status, and changelog files.
- Canonical References for all ten executable agents, covering actual roles,
  handoffs, contracts, internal execution, APIs, tools, services, device
  connections, safety gates, evidence, recovery, and operator surfaces.
- Cross-agent API and connection matrix for responsibility, contract, service,
  external-effect, safety, and recovery comparisons.
- Twenty-nine agent architecture figures with editable Graphviz sources and
  checked-in SVG renderings: closed-loop and execution/effect views for all ten
  agents plus nine connection views (including the supplementary BO view).
- Root README and agent-index navigation tables linking every canonical agent
  Reference and figure directly.
- Automated documentation checks for required agent figure sources,
  renderings, embeddings, captions, and root README links.

### Changed

Earlier research documentation changes are retained below.

- Root English and Korean READMEs now act as synchronized paper-first landing
  pages while preserving links to detailed operator and developer guides.
- Documentation navigation now places the paper/reviewer path before domain
  runtime paths.
- Agent References now include step-to-state-to-evidence traces, connection
  lifecycles, uncertain-effect recovery rules, and visual authority boundaries.

### Evidence Boundary

- Architecture inspection supports the dated graph and route counts recorded
  in the paper package.
- Focused documentation tests support only the documentation contracts they
  execute.
- Supervised hardware operation and retained multi-cycle measurement artifacts
  have dated evidence; see the campaign audit above. Controlled comparative
  scientific benefit, generalized safety effectiveness and reliability across
  independent campaigns remain unevaluated. Historical test results are not
  evidence that every current deployment is ready for hardware operation.

## Release History

No stable public release or archival DOI is declared. Add versioned sections
only when a release tag and its evidence package exist.
