/*
File purpose:
- Runtime IDE frontend logic for graph/module config validation, versioning, and live node dashboard.

Key classes/functions:
- loadGraph
- renderGraph
- selectNode
- applyTransitionEdit
- connectEventStream

Inputs/outputs:
- Input: Runtime graph/module API responses and SSE runtime events
- Output: graph/module validation, compile, dry-run, versioned saves, and active-node visualization

Dependencies:
- Fetch API
- EventSource

Modification guide:
- Safe places to edit: rendering details and log labels.
- Risky places to edit: endpoint paths and payload shapes.
*/

const statusDot = document.getElementById("ide-status-dot");
const statusLabel = document.getElementById("ide-status-label");
const statusDetail = document.getElementById("ide-status-detail");
const graphIdBadge = document.getElementById("ide-graph-id");
const graphSelect = document.getElementById("ide-graph-select");
const graphCanvas = document.getElementById("ide-graph-canvas");
const packageCompositionOutput = document.createElement("div");
packageCompositionOutput.id = "ide-package-composition";
packageCompositionOutput.setAttribute("role", "tabpanel");
packageCompositionOutput.setAttribute("aria-label", "Device Bridges");
packageCompositionOutput.hidden = true;
graphCanvas?.after(packageCompositionOutput);
const draftSafetyStrip = document.getElementById("ide-draft-safety-strip");
const graphTabsOutput = document.getElementById("ide-graph-tabs");
const minimapOutput = document.getElementById("ide-minimap");
const graphJson = document.getElementById("ide-graph-json");
const dryRunOutput = document.getElementById("ide-dry-run-output");
const moduleSelect = document.getElementById("ide-module-select");
const moduleTabsOutput = document.getElementById("ide-module-tabs");
const moduleJson = document.getElementById("ide-module-json");
const moduleSummary = document.getElementById("ide-module-summary");
const moduleGraphOutput = document.getElementById("ide-module-graph");
const equipmentFlowWorkspace = document.getElementById("ide-equipment-flow-workspace");
const equipmentFlowOutput = document.getElementById("ide-equipment-flow-editor");
const openEquipmentAgentManagerBtn = document.getElementById("ide-open-equipment-agent-manager");
const handlersOutput = document.getElementById("ide-handlers-output");
const logOutput = document.getElementById("ide-log-output");
const eventFilterButtons = Array.from(document.querySelectorAll("[data-event-filter]"));
const selectedNodeBadge = document.getElementById("ide-selected-node");
const nodeInspector = document.getElementById("ide-node-inspector");
const transitionSource = document.getElementById("ide-transition-source");
const transitionTarget = document.getElementById("ide-transition-target");
const transitionConditionPreset = document.getElementById("ide-transition-condition-preset");
const transitionConditionInput = document.getElementById("ide-transition-condition");
const transitionApplyBtn = document.getElementById("ide-transition-apply-btn");
const edgeConnectBtn = document.getElementById("ide-edge-connect-btn");
const edgeDeleteBtn = document.getElementById("ide-edge-delete-btn");
const edgeRoutePreview = document.getElementById("ide-edge-route-preview");
const edgeEditStatus = document.getElementById("ide-edge-edit-status");
const liveStatusOutput = document.getElementById("ide-live-status");
const runTimelineOutput = document.getElementById("ide-run-timeline");
const artifactLineageOutput = document.getElementById("ide-artifact-lineage");
const artifactPreviewOutput = document.getElementById("ide-artifact-preview");
const agentStatusOutput = document.getElementById("ide-agent-status");
const deviceStatusOutput = document.getElementById("ide-device-status");
const metricsPanelOutput = document.getElementById("ide-metrics-panel");
const runtimeReadinessOutput = document.getElementById("ide-runtime-readiness");
const approvalQueueOutput = document.getElementById("ide-approval-queue");
const replayOutput = document.getElementById("ide-replay-output");
const eventDetailOutput = document.getElementById("ide-event-detail");
const zoomOutBtn = document.getElementById("ide-zoom-out-btn");
const zoomResetBtn = document.getElementById("ide-zoom-reset-btn");
const fitGraphBtn = document.getElementById("ide-fit-graph-btn");
const zoomInBtn = document.getElementById("ide-zoom-in-btn");
const exportYamlBtn = document.getElementById("ide-export-yaml-btn");
const importYamlBtn = document.getElementById("ide-import-yaml-btn");
const exportPackageBtn = document.getElementById("ide-export-package-btn");
const importPackageBtn = document.getElementById("ide-import-package-btn");
const graphVersionsBtn = document.getElementById("ide-versions-btn");
const graphVersionPanel = document.getElementById("ide-version-panel");
const graphVersionOutput = document.getElementById("ide-version-output");
const activationChecklistOutput = document.getElementById("ide-activation-checklist");
const activationOverallBadge = document.getElementById("ide-activation-overall");
const yamlImportFile = document.getElementById("ide-yaml-import-file");
const packageImportFile = document.getElementById("ide-package-import-file");
const runStatusLabel = document.getElementById("ide-run-status");
const operator = window.AX4LABOperator;
const controlFeedback = document.getElementById("ide-control-feedback");
const pendingControls = new Set();
const pendingDecisions = new Set();
let launchPending = false;
const runIdLabel = document.getElementById("ide-run-id");
const elapsedLabel = document.getElementById("ide-elapsed");
const ideCycleLabel = document.getElementById("ide-cycle-label");
const objectiveSummary = document.getElementById("ide-objective-summary");
const activeAgentLabel = document.getElementById("ide-active-agent");
const currentStageLabel = document.getElementById("ide-current-stage");
const runtimeHealthLabel = document.getElementById("ide-runtime-health");
const runLauncherBadge = document.getElementById("ide-run-launcher-badge");
const runTargetSummaryOutput = document.getElementById("ide-run-target-summary");
const runLauncherDrawer = document.getElementById("ide-run-launcher-drawer");
const runModeSelect = document.getElementById("ide-run-mode");
const runBackendSelect = document.getElementById("ide-run-backend");
const runFaultStageInput = document.getElementById("ide-run-fault-stage");
const runFaultInput = document.getElementById("ide-run-fault");
const runGoalInput = document.getElementById("ide-run-goal");
const runLiveConfirmInput = document.getElementById("ide-run-live-confirm");
const livePreflightOutput = document.getElementById("ide-live-preflight");
const recordLiveGateBtn = document.getElementById("ide-record-live-gate-btn");
const runTestBtn = document.getElementById("ide-run-test-btn");
const runLiveBtn = document.getElementById("ide-run-live-btn");
const runLaunchOutput = document.getElementById("ide-run-launch-output");
const pauseRunBtn = document.getElementById("ide-pause-run-btn");
const resumeRunBtn = document.getElementById("ide-resume-run-btn");
const stopRunBtn = document.getElementById("ide-stop-run-btn");
const settingsBtn = document.getElementById("ide-settings-btn");
const nodeSearchInput = document.getElementById("ide-node-search");
const moduleSearchInput = document.getElementById("ide-module-search");
const nodeListOutput = document.getElementById("ide-node-list");
const infraListOutput = document.getElementById("ide-infra-list");
const runtimeContractMapOutput = document.getElementById("ide-runtime-contract-map");
const templateListOutput = document.getElementById("ide-template-list");
const moduleManagementOpenBtn = document.getElementById("ide-module-management-open-btn");
const moduleManagementInlineBtn = document.getElementById("ide-module-management-inline-btn");
const trashZone = document.getElementById("ide-trash-zone");
const designerModuleIdInput = document.getElementById("ide-designer-module-id");
const designerLabelInput = document.getElementById("ide-designer-label");
const designerCategoryInput = document.getElementById("ide-designer-category");
const designerHandlerSelect = document.getElementById("ide-designer-handler");
const designerLlmRoleInput = document.getElementById("ide-designer-llm-role");
const designerPythonFileInput = document.getElementById("ide-designer-python-file");
const designerNotesInput = document.getElementById("ide-designer-notes");
const designerCreateBtn = document.getElementById("ide-designer-create-btn");
const designerStatus = document.getElementById("ide-designer-status");

const GRAPH_GRID = 16;
const GRAPH_NODE_WIDTH = 184;
const GRAPH_NODE_HEIGHT = 76;
const GRAPH_NODE_COLLISION_GAP_X = 44;
const GRAPH_NODE_COLLISION_GAP_Y = 34;
const MODULE_GRAPH_COLUMN_GAP = 560;
const MODULE_GRAPH_ROW_GAP = 256;
const MODULE_GRAPH_START_X = 56;
const MODULE_GRAPH_PRE_Y = 64;
const MODULE_GRAPH_INTERNAL_Y = 220;
const MAIN_GRAPH_TAB_ID = "main-system";
const MODULE_TAB_PREFIX = "module:";
const BRIDGE_GRAPH_TAB_ID = "infra:device-bridges";
const PACKAGE_MANAGER_TAB_ID = "infra:package-manager";
const DISPLAY_EDGE_TYPES = new Set(["logical_transition", "control_overlay", "device_bridge", "evidence_flow", "runtime_sidecar"]);
const PORT_SIDES = ["top", "right", "bottom", "left"];
const GRAPH_GEOMETRY = window.ATRRuntimeGraphGeometry;
const EDGE_LEGEND_META = {
  default_route: { label: "Default route", detail: "primary executable transition", swatchClass: "edge-default edge-type-logical-transition" },
  candidate_route: { label: "Candidate route", detail: "conditional alternate transition", swatchClass: "edge-candidate edge-type-logical-transition" },
  control_overlay: { label: "Guardian / control", detail: "graph-wide validation or control gate", swatchClass: "edge-type-control-overlay" },
  device_bridge: { label: "Device bridge", detail: "hardware or bridge interaction", swatchClass: "edge-type-device-bridge" },
  evidence_flow: { label: "Evidence flow", detail: "artifact, data, or result propagation", swatchClass: "edge-type-evidence-flow" },
  runtime_sidecar: { label: "Runtime sidecar", detail: "support service or memory plane", swatchClass: "edge-type-runtime-sidecar" },
};

const ICON_MAP = {
  orchestrator: "/static/runtime_icons/orchestrator.svg",
  play: "/static/runtime_icons/play.svg",
  design_agent: "/static/runtime_icons/design_agent.svg",
  specimen_maker: "/static/runtime_icons/specimen_maker.svg",
  vision_agent: "/static/runtime_icons/vision_agent.svg",
  manipulation_agent: "/static/runtime_icons/manipulation_agent.svg",
  equipment_agent: "/static/runtime_icons/equipment_agent.svg",
  analysis_agent: "/static/runtime_icons/analysis_agent.svg",
  knowledge_agent: "/static/runtime_icons/knowledge_agent.svg",
  bo_agent: "/static/runtime_icons/bo_agent.svg",
  guardian_agent: "/static/runtime_icons/guardian_agent.svg",
  complete: "/static/runtime_icons/complete.svg",
  error: "/static/runtime_icons/error.svg",
  artifact: "/static/runtime_icons/artifact.svg",
  mcp_tools: "/static/runtime_icons/mcp_tools.svg",
  nemoclaw_ollama: "/static/runtime_icons/nemoclaw_ollama.svg",
  memory_logs: "/static/runtime_icons/memory_logs.svg",
  device_bridges: "/static/runtime_icons/device_bridges.svg",
};

let activeGraph = null;
let availableGraphs = [];
let availableModules = [];
let availableTools = [];
let graphTabs = [];
let activeGraphTabId = MAIN_GRAPH_TAB_ID;
let modulePayloadCache = new Map();
// A graph refresh must never rebase a module editor's unsaved document.
const moduleEditDigests = new Map();
const moduleExecutionContracts = new Map();
const moduleRequestTokens = new Map();
let moduleOpenToken = null;
let packageCatalogPayload = null;
let packageCatalogErrors = [];
// null means the catalog has not initialized membership; [] is an intentional empty draft.
let experimentalPackageRefs = null;
let experimentalPackageDraft = null;
let experimentalPackageBindings = [];
let experimentalPackageExportToken = 0;
let experimentalPackageImportToken = 0;
let packageCompositionNotice = null;
const outerConditionPresets = transitionConditionPreset?.innerHTML || '';

function rememberExecutionContract(moduleId, result, adoptDigest = true) {
  if (adoptDigest && result.module_digest) moduleEditDigests.set(moduleId, result.module_digest);
  moduleExecutionContracts.set(moduleId, {catalog:result.execution_catalog, revision:result.execution_graph_revision});
}

function moduleRequestFingerprint(moduleId, tab) {
  let payload=tab?.modulePayload || modulePayloadCache.get(moduleId) || null;
  let graph=tab?.graph || null;
  const activeTabKind=graphTabs.find(item=>item.id===activeGraphTabId)?.kind || "";
  const auxiliaryView=["packages","bridges"].includes(activeTabKind);
  if(activeModuleId===moduleId && !auxiliaryView && (!tab || activeGraphTabId===tab.id)) {
    try { payload=parseModuleEditor(); } catch { payload={invalid_json:moduleJson.value}; }
  }
  if(tab && activeGraphTabId===tab.id) {
    try { graph=parseGraphEditor(); } catch { graph={invalid_json:graphJson.value}; }
  }
  return JSON.stringify([modulePayloadFingerprint(payload),graph]);
}

function captureModuleRequest(moduleId) {
  const tab=graphTabs.find(item=>item.id===`${MODULE_TAB_PREFIX}${moduleId}`) || null;
  const request={moduleId,tab,token:Symbol(moduleId),fingerprint:moduleRequestFingerprint(moduleId,tab),
    expectedModuleDigest:moduleEditDigests.get(moduleId) || "missing",
    viewTabId:activeGraphTabId,viewModuleId:activeModuleId};
  moduleRequestTokens.set(moduleId,request.token);
  return request;
}

function moduleRequestOwnsView(request) {
  return (!request.openToken || request.openToken===moduleOpenToken)
    && activeGraphTabId===request.viewTabId && activeModuleId===request.viewModuleId;
}

function moduleRequestDraftState(request) {
  const {moduleId}=request;
  if(moduleRequestTokens.get(moduleId)!==request.token)return {owns:false,unchanged:false,tab:null};
  const tab=graphTabs.find(item=>item.id===`${MODULE_TAB_PREFIX}${moduleId}`) || null;
  if(tab!==request.tab)return {owns:false,unchanged:false,tab};
  return {owns:true,unchanged:moduleRequestFingerprint(moduleId,tab)===request.fingerprint,tab};
}

function ownerPlanRequestDraftState(request) {
  const state=moduleRequestDraftState(request);
  const controlsFingerprint=JSON.stringify(ownerPlanControlValues(request.moduleId));
  return {...state,unchanged:state.unchanged && controlsFingerprint===request.ownerPlanControlFingerprint};
}

function applyModuleResponse(request,result,{saved=false}={}) {
  const {moduleId}=request;
  const requestState=moduleRequestDraftState(request);
  if(!requestState.owns)return false;
  const payload=normalizedModulePayload(result.module);
  if(payload.module?.id!==moduleId) throw new Error(`Unexpected module response for ${moduleId}`);
  const {tab}=requestState;
  const unchanged=requestState.unchanged && (saved || !tab?.dirty);
  rememberExecutionContract(moduleId,result,unchanged || saved);
  const backendGraph=modulePayloadToGraph(payload);
  if(tab) {
    tab.baselineModulePayload=cloneConfig(payload);
    tab.baselineModuleDigest=result.module_digest;
    tab.baselineGraph=cloneConfig(backendGraph);
    if(unchanged) {
      tab.modulePayload=cloneConfig(payload);
      tab.graph=backendGraph;
      tab.dirty=false;
    } else {
      tab.dirty=true;
      const evidence=moduleEvidenceRecord(moduleId);
      evidence.dirty=true;
      evidence.reason='newer local draft preserved';
    }
  }
  if(!unchanged) {
    log(`Updated ${moduleId} backend baseline; newer local edits are preserved.`, 'warn');
    renderGraphTabs();
    return false;
  }
  modulePayloadCache.set(moduleId,cloneConfig(payload));
  if(moduleRequestOwnsView(request)) {
    activeModuleId=moduleId;
    if(moduleSelect)moduleSelect.value=moduleId;
    setModuleJson(payload);
    updateModuleSummary(payload.module);
    renderModuleGraph(payload);
    if(tab && activeGraphTabId===tab.id)renderGraph(tab.graph);
    renderModuleTabs();
  }
  renderGraphTabs();
  return true;
}

function isExecutionGraph(graph = activeGraph) {
  return Boolean(graph?.metadata?.execution_graph);
}

function executionTraceProjection(graph = activeGraph, runId = '') {
  const tab = graphTabs.find(item => item.id === graph?.id);
  return AX4LABExecutionEditor.trace(graph, recentRuntimeEvents, runId || currentRunId || latestStateSnapshot?.state?.run_id || '', Boolean(tab?.dirty));
}

function commitExecutionDraft(graph) {
  setGraphJson(graph);
  applyModuleGraphDraftToEditor(graph);
  markActiveTabDirty(graph);
  renderGraph(graph);
}

function addExecutionOperation(handler, position) {
  const graph = parseGraphEditor();
  const node = AX4LABExecutionEditor.addNode(graph, handler, position);
  selectedNodeId = node.id;
  commitExecutionDraft(graph);
}
let runtimeEquipmentFlowPayload = null;
let runtimeEquipmentFlowProfileId = "utm_windows_v1";
let runtimeEquipmentFlowLoadGeneration = 0;
let runtimeComputerUseSaveGeneration = 0;
let runtimeEquipmentFlowLoadPending = null;
let runtimeComputerUseSavePending = null;
let runtimeEquipmentProfiles = [];
let runtimeComputerUseDraft = null;
let runtimeComputerUseSettingsStatus = null;
let modulePayloadFetches = new Set();
let activeModuleId = "";
let availableHandlers = [];
let availableHandlerMetadata = new Map();
let latestStateSnapshot = null;
let nodeSearchQuery = "";
let selectedNodeId = "";
let canvasAutoSelectNode = true;
let visitedRuntimeStages = new Set();
let activeRuntimeStage = "";
let activeRuntimeEdge = null;
let observedRuntimeEdge = null;
let runContextRequest = 0;
let runSyncTimer = null;
const runtimeTasks = new Map();
const edgeLayer = document.getElementById("ide-edge-layer");
let recentRuntimeEvents = [];
let runtimeIdeRenderQueued = false;
let runtimeIdeGraphRenderQueued = false;
let currentRunId = "";
let currentArtifacts = [];
let artifactLoopFilter = "";
let currentApprovals = { approvals: [], pending: [], resolved: [] };
let selectedTimelineEventIndex = -1;
let graphZoom = 1;
let graphAutoFit = true;
let graphViewportTab = "";
let nodeDrag = null;
let trashZoneHover = false;
let suppressNextNodeClick = false;
let edgeConnectMode = false;
let edgeConnectSource = "";
let edgeConnectDraft = null;
let edgeDrag = null;
let edgeDragHoverNodeId = "";
let nodeClickTimer = null;
let graphLegendDrag = null;
let graphLegendPositions = new Map();
let activationEvidence = { validation: null, compile: null, dry_run: null, save: null, dirty: false, reason: "initial" };
let modulePreflightEvidence = new Map();
let liveGateSnapshot = { graph_id: "", gate_ok: false, has_record: false, dry_run_record: {}, checking: false };
let ideActionLogs = [];
let eventLogFilter = "all";

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function runtimeIdeUrlParams() {
  return new URLSearchParams(window.location.search || "");
}

function deepLinkGraphId() {
  const params = runtimeIdeUrlParams();
  return params.get("graph") || params.get("graph_id") || "";
}

function deepLinkNodeRef() {
  const params = runtimeIdeUrlParams();
  return params.get("node") || params.get("node_id") || params.get("stage") || "";
}

function deepLinkModuleId() {
  const params = runtimeIdeUrlParams();
  return params.get("module") || params.get("module_id") || "";
}

function deepLinkAction() {
  const params = runtimeIdeUrlParams();
  return params.get("action") || "";
}


// The sealed receipt identifies a detached editor document and its native edit program.
const agentDraftPanel = document.getElementById("ide-agent-edit-trace");
const agentDraftStatus = document.getElementById("ide-agent-edit-status");
const agentDraftActions = document.getElementById("ide-agent-edit-actions");
const agentPlaybackButton = document.getElementById("ide-agent-replay");
const agentOpenButton = document.getElementById("ide-agent-open-draft");
let agentReviewWatch = null;
const scratchLink = new URLSearchParams(location.search);
if (scratchLink.has("route_review") && scratchLink.get("session_id")) document.documentElement.setAttribute("data-scratch-pending","");
let agentPlaybackTimer = null;
let agentReviewRequest = 0;

const agentDesignPhases = {awaiting_model:"The model is drafting the experiment plan.",
  repairing_contract:"The model is revising branch conditions and data handoffs.",
  authoring_graph:"The agent is designing nodes and connections.", checking_transitions:"Checking graph connections."};

function agentActionLabel(action, operatorRevision = null) {
  if (action.op === "add_node") return `${operatorRevision ? "Node" : "Add node"} · ${action.stage}`;
  const guard = action.when === "requested" ? "Conditional" : action.when;
  const isDefault = action.default_route ?? !action.when;
  const condition = ` (${[guard, isDefault ? "Default" : ""].filter(Boolean).join(" · ")})`;
  return `Connect · ${action.source} → ${action.target}${condition}`;
}

function agentRevisionActionLabel(revision, index) {
  const status = revision?.action_changes?.[index];
  return ({added:"Added in this revision", revised:"Changed in this revision", retained:"Kept from previous draft"})[status] || "";
}

function answerOperationLabel(op) {
  if (op.op === "node") return op.stage + " node";
  if (op.op === "outbound") return "Outgoing connections from " + op.source;
  if (op.op === "protocol") return "Experiment protocol · " + op.field;
  return ({itinerary:"Stage order", insert_visits:"Add visits", handoffs:"Stage handoffs", summary:"Plan summary", sampling_basis:"Sampling plan"})[op.op] || op.op;
}

function answerEvidence(revision, selected = null) {
  if (revision?.goal_link_version !== 1 || typeof revision.request !== "string"
      || !["proposal","clarification"].includes(revision.answer_to?.kind) || typeof revision.answer_to.text !== "string"
      || !Array.isArray(revision.goals) || !Array.isArray(revision.operations)) return null;
  const chars = Array.from(revision.request);
  const block = document.createElement("section");
  block.dataset.answerEvidence = selected ? "selection" : "all";
  const title = document.createElement("h4");
  title.textContent = "Changes based on your reply";
  block.append(title);
  let count = 0;
  for (const goal of revision.goals) {
    // Backend offsets are Python Unicode code points, including supplementary characters.
    if (!goal || typeof goal.reason !== "string" || !Number.isInteger(goal.start) || !Number.isInteger(goal.end) || goal.start < 0 || goal.end > chars.length
        || goal.start >= goal.end || chars.slice(goal.start,goal.end).join("") !== goal.quote || !Array.isArray(goal.changes)) return null;
    const ops = document.createElement("ul");
    let matched = false;
    for (const i of goal.changes) {
      const op = revision.operations[i];
      if (!Number.isInteger(i) || !op) return null;
      if (selected && !(selected.op === "connect" && op.op === "outbound" && selected.source === op.source)
          && !(selected.op === "add_node" && op.op === "node" && selected.stage === op.stage)) continue;
      const entry = document.createElement("li");
      entry.dataset.answerOperationIndex = String(i);
      entry.textContent = "Action [" + i + "] " + op.op + " · " + answerOperationLabel(op);
      ops.append(entry);
      matched = true;
    }
    if (!matched) continue;
    const quote = document.createElement("p"), reason = document.createElement("p");
    quote.dataset.answerGoal = "";
    quote.textContent = "“" + goal.quote + "”";
    reason.dataset.answerReason = "";
    reason.textContent = "Agent explanation · " + goal.reason;
    block.append(quote, ops, reason);
    count++;
  }
  return count ? block : null;
}

function scientificReviewDetails(review, operatorRevision) {
  if (!review) return null;
  const detail = document.createElement("details");
  detail.id = "ide-agent-scientific-review";
  const summary = document.createElement("summary");
  const patch = review.amendment;
  const revision = operatorRevision ? "Draft revised at your request" : patch?.outcome === "applied" ? "Draft updated by the model"
    : review.response_count === 2 ? "Model revision" : "Model draft";
  summary.textContent = "Design rationale · " + revision + (review.status === "held" ? " · Review on hold" : "");
  detail.append(summary);
  function line(label, value) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = label + " · " + value;
    detail.append(p);
    return p;
  }
  if (operatorRevision) {
    const evidence = answerEvidence(operatorRevision);
    if (evidence) line(operatorRevision.answer_to.kind === "clarification" ? "Agent question" : "Agent proposal", operatorRevision.answer_to.text);
    line(evidence ? "Your reply" : "Your revision request", operatorRevision.request).style.whiteSpace = "pre-line";
    line("Parent draft", `r${operatorRevision.parent_revision} · ${operatorRevision.parent_digest}`);
    if (evidence) detail.append(evidence);
    const removed = Object.entries(operatorRevision.removed_by_source || {});
    if (removed.length) line("Removed connections by source", removed.map(([source, count]) => `${source} (${count})`).join(", "));
  }
  if (patch?.outcome === "applied") {
    line("Model edits", patch.operations.map(edit => edit.op + (Number.isInteger(edit.index)
      ? " [" + edit.index + "]" : "")).join(" · ") || "Follow-up question");
  } else if (patch?.outcome === "unconfirmed" || patch?.outcome === "invalid") {
    line("Revision", patch.outcome === "unconfirmed" ? "Unconfirmed response · Original draft retained" : "Validation failed · Original draft retained");
  }
  for (const example of review.behavior_examples || []) {
    const observation = example.signals.length ? example.signals.join(" + ") : "No signal";
    const actual = example.selected ?? "Undetermined";
    line(example.passed ? "Behavior matched" : "Behavior mismatch",
      `“${example.quote}” · ${example.source} (${observation}) · Expected ${example.expected} / Actual ${actual}`);
  }
  for (const endpoint of review.endpoints) {
    line("Proposed measurement", [endpoint.metric, endpoint.unit, endpoint.method].filter(Boolean).join(" · "));
  }
  const basis = review.design_basis;
  if (basis) {
    const initial = {new:"Collect new observations", available_rows:"Use supplied observations", none:"No initial observations"};
    line("Sampling plan", [basis.sampling_mode === "adaptive" ? "Choose conditions from observations" : "Fixed in advance",
      initial[basis.initial_observations]].filter(Boolean).join(" · "));
    for (const h of basis.handoffs) {
      line(h.use === "next_trial" ? "Next trial" : "Same trial", h.producer + " → " + h.artifact + " → " + h.consumer);
    }
  }
  if (review.response_count === 2 || patch?.outcome === "applied") {
    for (const issue of review.initial_findings) line("Draft review", issue);
  }
  for (const issue of review.findings) line("Needs review", issue);
  return detail;
}

function paintAgentReview(tab = activeGraphTab()) {
  const authored = isAuthoredReviewTab(tab);
  const edit = authored ? agentReviewWatch.contractReview : tab?.agentReview;
  const operatorRevision = edit?.operatorRevision;
  const origin = operatorRevision ? ` · Requested revision r${operatorRevision.parent_revision + 1}`
    : edit?.origin === "initial_request" ? " · First draft" : "";
  document.getElementById("ide-agent-watch").textContent = authored || agentReviewWatch?.scratch ? "End review" : "Agent design";
  syncAuthoredReviewControls(tab);
  agentDraftPanel.hidden = !edit && !agentReviewWatch?.notice;
  agentDraftStatus.textContent = authored
    ? `Main System · ${edit.binding.identity.graph_id} v${edit.binding.identity.version} · ${edit.author}${origin} · ${operatorRevision ? "Revision steps" : "Edit history"} ${edit.step}/${edit.actions.length}${edit.held ? " · Compilation on hold" : ""}${edit.wiringSummary || ""}`
    : edit
    ? `Revision ${edit.revision} · Agent edits ${edit.step}/${edit.actions.length}${tab.dirty ? " · Local edits" : ""}${agentReviewWatch?.notice ? " · " + agentReviewWatch.notice : ""}`
    : agentReviewWatch?.notice || "";
  agentOpenButton.hidden = !agentReviewWatch?.available;
  agentPlaybackButton.hidden = !edit;
  agentPlaybackButton.disabled = Boolean(tab?.dirty || edit?.error);
  graphJson.readOnly = authored || Boolean(edit?.working);
  graphCanvas.inert = Boolean(edit?.working);
  nodeInspector.inert = Boolean(edit?.working);
  if (edit?.error) agentDraftStatus.textContent = edit.error;
  const association = authored && edit.binding.actions[edit.step - 1];
  const action = (authored || edit?.working) && !edit.error && edit.actions[edit.step - 1];
  const current = document.getElementById("ide-agent-current-action");
  current.hidden = !action;
  if (association) current.dataset.contractMatch = association.status;
  else delete current.dataset.contractMatch;
  if (action) current.textContent = [agentRevisionActionLabel(operatorRevision, edit.step - 1),
    association && contractMatchLabel(association), agentActionLabel(action, operatorRevision), action.reason || action.purpose].filter(Boolean).join(" · ");
  agentPlaybackButton.textContent = edit && edit.step < edit.actions.length ? "View final draft"
    : operatorRevision ? "Replay revision" : "Replay edits";
  if (!authored && edit?.systemOrder?.size && !tab.dirty && !edit.error) {
    agentDraftStatus.textContent += ` · Registered connections ${edit.systemStep}/${edit.systemOrder.size}`;
    if (edit.working) agentPlaybackButton.textContent = edit.manual
      ? (edit.step < edit.actions.length ? "Next step" : "Next system connection") : "View final draft";
  }
  if (edit?.scratch) {
    const scope = operatorRevision ? "Revision steps" : "Draft steps";
    agentDraftStatus.textContent = `Graph Canvas · ${edit.author}${origin} · ${scope} ${edit.step}/${edit.actions.length}${edit.held ? " · Compilation on hold" : ""}${edit.wiringSummary || ""}`;
    agentPlaybackButton.textContent = edit.working ? "View final draft" : !hasNextReviewStep(edit)
      ? "Replay from start" : edit.step === edit.actions.length ? "Next system connection" : edit.step ? "Next step" : "Play steps";
  }
  const key = authored ? edit.binding.identity.draft_digest : edit ? tab.id : "";
  if (agentDraftActions.dataset.trace !== key) {
    agentDraftActions.dataset.trace = key;
    document.getElementById("ide-agent-scientific-review")?.remove();
    const science = authored && scientificReviewDetails(edit.scientificReview, edit.operatorRevision);
    if (science && edit.held) {
      for (const reason of edit.holds) {
        const line = document.createElement("p");
        line.className = "hint";
        line.textContent = "Compilation on hold · " + reason;
        science.append(line);
      }
    }
    if (science) document.getElementById("ide-agent-actions-detail").before(science);
    agentDraftActions.replaceChildren();
    for (const [index, action] of (edit?.actions || []).entries()) {
      const item = document.createElement("li");
      const label = document.createElement("strong");
      const association = authored && edit.binding.actions[index];
      if (association) item.dataset.contractMatch = association.status;
      label.textContent = [agentRevisionActionLabel(operatorRevision, index), association && contractMatchLabel(association),
        agentActionLabel(action, operatorRevision)].filter(Boolean).join(" · ");
      item.append(label, document.createTextNode(" · " + (action.purpose || action.reason)));
      if (association?.status === "proposal_only") item.append(document.createTextNode(" · " + association.reason));
      agentDraftActions.append(item);
    }
  }
  Array.from(agentDraftActions.children).forEach((row, i) => {
    if (i === edit.step - 1) row.setAttribute("aria-current", "step"); else row.removeAttribute("aria-current");
  });
  const history = document.getElementById("ide-agent-actions-detail");
  history.hidden = !edit;
  history.querySelector("summary").textContent = operatorRevision ? "Revised nodes and connections" : "Node and connection edits";
  document.getElementById("ide-save-btn").disabled = Boolean(edit);
}

function contractMatchLabel(item) {
  return item.status === "registered" ? "Registered" : "Proposed only";
}

function clearAuthoredPreview(watch) {
  const review = watch?.contractReview;
  if (!review) return;
  window.clearTimeout(agentPlaybackTimer);
  watch.contractReview = null;
  watch.applied = null;
  if (activeGraphTab() === review.tab) renderGraph(review.tab.graph);
}

function isCurrentContractReview(review) {
  if (agentReviewWatch?.contractReview !== review || activeGraphTab() !== review.tab) return false;
  if (!review.tab.dirty && review.tab.baselineGraph === review.base && review.tab.graphDigest === review.binding.identity.base_digest)
    return true;
  if (review.scratch) document.documentElement.setAttribute("data-scratch-pending","");
  clearAuthoredPreview(agentReviewWatch);
  agentReviewWatch.notice = "The graph contract changed. Review it again.";
  paintAgentReview();
  return false;
}

function classifyReviewWires(graph, bindings) {
  const authored = new Set();
  const systemOrder = new Map();
  for (const edge of logicalGraphEdges(graph)) {
    if (Number.isInteger(edge.contractIndex) && bindings.has(edge.contractIndex)) authored.add(edge.key);
    else systemOrder.set(edge.key, systemOrder.size + 1);
  }
  return {authored, systemOrder};
}

function hasNextReviewStep(review) {
  return review.step < review.actions.length || review.systemStep < review.systemOrder.size;
}

function advanceReviewStep(review) {
  if (review.step < review.actions.length) review.step++;
  else if (review.systemStep < review.systemOrder.size) review.systemStep++;
}

function replayContractActions(review, animate) {
  if (!isCurrentContractReview(review)) return;
  window.clearTimeout(agentPlaybackTimer);
  review.selectedEdge = null;
  review.step = animate ? (review.scratch ? review.step : 0) : review.actions.length;
  review.systemStep = animate && review.scratch ? review.systemStep : animate ? 0 : review.systemOrder.size;
  function next() {
    if (!isCurrentContractReview(review)) return;
    advanceReviewStep(review);
    review.working = hasNextReviewStep(review);
    renderGraph(review.tab.graph);
    if (review.working) agentPlaybackTimer = window.setTimeout(next, review.step < review.actions.length ? 500 : 1200);
  }
  if (animate && review.scratch) {
    review.working = true;
    renderGraph(review.tab.graph);
    agentPlaybackTimer = window.setTimeout(next, 500);
  } else next();
}

// Fixed runtime wiring is retained. Only the compiler's exact node and edge bindings
// may be inserted by an authored action, including when several edges share endpoints.
function initializeAgentDocument(tab) {
  const edit = tab.agentReview;
  const document = edit.document;
  const added = new Set(edit.bindings.map(b => b.node_id).filter(Boolean));
  edit.edgeIndices = new Set(document.edges.map((_, i) => i));
  for (const binding of edit.bindings) edit.edgeIndices.delete(binding.edge_index);
  tab.graph = cloneConfig(document);
  tab.graph.nodes = tab.graph.nodes.filter(node => !added.has(node.id));
  tab.graph.stage_dispatch = Object.fromEntries(Object.entries(document.stage_dispatch).filter(([, id]) => !added.has(id)));
  tab.graph.transitions = {};
  edit.step = 0;
  edit.systemStep = 0;
  const bound = new Set(edit.bindings.map(row => row.edge_index).filter(Number.isInteger));
  edit.wires = classifyReviewWires(document, bound);
  edit.systemOrder = edit.wires.systemOrder;
  syncAgentWiring(tab);
}

function syncAgentWiring(tab) {
  const { document, edgeIndices } = tab.agentReview;
  const nodes = new Set(tab.graph.nodes.map(node => node.id));
  tab.graph.edges = document.edges.filter((edge, index) =>
    edgeIndices.has(index) && nodes.has(edge.source) && nodes.has(edge.target)).map(cloneConfig);
}

function applyAgentAction(tab) {
  const edit = tab.agentReview;
  const { document, actions, bindings } = edit;
  if (edit.step === actions.length) {
    edit.systemStep++;
    edit.working = hasNextReviewStep(edit);
    return;
  }
  const action = actions[edit.step], binding = bindings[edit.step];
  if (action.op === "add_node") {
    const node = document.nodes.find(n => n.id === binding.node_id);
    if (!node || document.stage_dispatch[action.stage] !== node.id || action.stage in tab.graph.stage_dispatch)
      throw new Error("Node edits do not match the validated document.");
    tab.graph.nodes.push(cloneConfig(node));
    tab.graph.stage_dispatch[action.stage] = node.id;
    selectedNodeId = node.id;
  } else {
    const edge = document.edges[binding.edge_index];
    if (!Number.isInteger(binding.edge_index) || !edge ||
        tab.graph.stage_dispatch[action.source] !== edge.source || tab.graph.stage_dispatch[action.target] !== edge.target)
      throw new Error("Connection edits do not match the validated document.");
    edit.edgeIndices.add(binding.edge_index);
    if (action.default_route ?? !action.when) tab.graph.transitions[action.source] = action.target;
    selectedNodeId = edge.target;
  }
  syncAgentWiring(tab);
  edit.step += 1;
  if (edit.step === actions.length) {
    const order = new Map(document.nodes.map((node, index) => [node.id,index]));
    tab.graph.nodes.sort((a,b) => order.get(a.id) - order.get(b.id));
    if (JSON.stringify(stableConfigValue(tab.graph)) !== JSON.stringify(stableConfigValue(document)))
      throw new Error("The result does not match the validated graph.");
    edit.working = hasNextReviewStep(edit);
    edit.edgeIndices = null;
  }
}

function advanceAgentDocument(tab, finish = false) {
  const edit = tab?.agentReview;
  if (!edit?.working || edit.error) return;
  try {
    do { applyAgentAction(tab); } while (finish && edit.working);
  } catch (error) {
    edit.error = error.message;
    window.clearTimeout(agentPlaybackTimer);
  }
}

function finishAgentReplay(tab = activeGraphTab()) {
  window.clearTimeout(agentPlaybackTimer);
  agentPlaybackTimer = null;
  if (tab?.agentReview?.working && !tab.agentReview.error) {
    advanceAgentDocument(tab, true);
    if (activeGraphTab() === tab) setGraphJson(tab.graph);
  }
}

function replayAgentActions(tab, animate = true) {
  if (tab.dirty || activeGraphTab() !== tab) return;
  window.clearTimeout(agentPlaybackTimer);
  if (!tab.agentReview.working) initializeAgentDocument(tab);
  tab.agentReview.working = true;
  function next() {
    if (activeGraphTab() !== tab || tab.dirty) return;
    advanceAgentDocument(tab, !animate);
    renderGraph(tab.graph);
    if (tab.agentReview.working && !tab.agentReview.error)
      agentPlaybackTimer = window.setTimeout(next, tab.agentReview.step < tab.agentReview.actions.length ? 500 : 1200);
  }
  next();
}

function openAgentReview(result) {
  if (result.authored_graph || (result.compilation_status === "held" && result.uncompiled_graph)) {
    const tab = graphTabs.find(item => item.id === MAIN_GRAPH_TAB_ID);
    if (!tab?.baselineGraph || !tab.graphDigest || tab.dirty || !tab.graph
        || graphConfigFingerprint(tab.graph) !== graphConfigFingerprint(tab.baselineGraph)
        || (activeGraphTab() === tab && graphJson.value !== JSON.stringify(tab.graph, null, 2)))
      throw new Error("Check the Main System contract and pending edits, then reopen the design.");
    const binding = window.RuntimeAgentReview.bindContract(result, tab.baselineGraph, tab.graphDigest);
    const returnTabId = activeGraphTabId;
    if (activeGraphTab() !== tab) {
      parseGraphEditor();
      activateGraphTab(tab.id);
    }
    clearAuthoredPreview(agentReviewWatch);
    const scratch = agentReviewWatch.scratch;
    const review = {tab, returnTabId, base:tab.baselineGraph, binding, actions:result.actions, author:result.author_agent,
      scratch:scratch ? (result.authored_graph || result.uncompiled_graph) : null,
      scientificReview:result.scientific_review, operatorRevision:result.operator_revision, origin:result.draft_origin,
      held:result.compilation_status === "held", holds:result.holds || [],
      step:scratch ? 0 : result.actions.length, working:false, systemStep:0, systemOrder:new Map()};
    if (scratch && binding.wholeStudy) {
      const reviewed = new Set(binding.actions.filter(row => row.action.op === "connect" && row.status === "registered")
        .map(row => row.edge_index).filter(Number.isInteger));
      // Preserve the renderer's canonical order and index for each distinct visible wire.
      review.systemOrder = classifyReviewWires(tab.graph, reviewed).systemOrder;
    }
    agentReviewWatch.contractReview = review;
    renderGraph(tab.graph);
    document.documentElement.removeAttribute("data-scratch-pending");
    return;
  }
  clearAuthoredPreview(agentReviewWatch);
  const receipt = result.ide_edit;
  if (!receipt?.graph?.id || !Array.isArray(receipt.actions) || !receipt.actions.length ||
      !Array.isArray(receipt.action_bindings) || receipt.action_bindings.length !== receipt.actions.length ||
      !receipt.actions.every(a => a.op === "add_node" || a.op === "connect"))
    throw new Error("Unable to open the validated graph edits.");
  const id = "agent-review:" + result.draft_digest;
  const existing = graphTabs.find(t => t.id === id);
  if (existing) {
    if (activeGraphTab() !== existing) activateGraphTab(id);
    return;
  }
  // Switching away from invalid, unsaved JSON would discard the operator's text.
  parseGraphEditor();
  const tab = { id, kind: "agent_draft", title: "Agent design", subtitle: receipt.graph.name,
    graphId: receipt.graph.id, baselineGraph: receipt.graph, returnTabId: activeGraphTabId,
    dirty: false, agentReview: { revision: result.revision, author: result.author_agent, document: receipt.graph,
      actions: receipt.actions, bindings: receipt.action_bindings, step: 0 } };
  initializeAgentDocument(tab);
  tab.agentReview.working = true;
  upsertGraphTab(tab);
  activateGraphTab(id);
  graphZoom = graphFitZoom(graphViewBounds(receipt.graph));
  document.documentElement.removeAttribute("data-scratch-pending");
  tab.agentReview.manual = tab.agentReview.systemOrder.size > 0 && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (tab.agentReview.manual) renderGraph(tab.graph);
  else replayAgentActions(tab, !window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

async function loadAgentReview(watch, digest = watch.digest, explicit = false) {
  const request = ++agentReviewRequest;
  const query = new URLSearchParams({ session_id: watch.session, route_review: digest });
  try {
    const response = await fetch("/api/planning/route-design/ide?" + query, { cache: "no-store" });
    const result = await response.json();
    if (watch !== agentReviewWatch || request !== agentReviewRequest) return;
    if (response.status === 202) {
      if (watch.scratch) document.documentElement.setAttribute("data-scratch-pending","");
      clearAuthoredPreview(watch);
      watch.notice = agentDesignPhases[result.status] || "Waiting for the agent’s design in this Live chat.";
      paintAgentReview();
      return;
    }
    if (!response.ok || result.stale || result.session_id !== watch.session ||
        !/^[a-f0-9]{64}$/.test(result.draft_digest) || (digest !== "pending" && result.draft_digest !== digest))
      throw new Error(response.ok ? "The design does not match the current chat." : String(result.detail || "Unable to open the design."));
    if (watch.applied === result.draft_digest) return;
    watch.available = result;
    watch.notice = "A new agent design is ready for review.";
    const current = activeGraphTab();
    if (!explicit && (watch.localChanged || activeGraphTabId !== watch.fromTab || current?.dirty || (current?.graph && !current.agentReview && graphJson.value !== watch.editorText))) {
      paintAgentReview();
      return;
    }
    openAgentReview(result);
    watch.applied = result.draft_digest;
    watch.fromTab = activeGraphTabId;
    watch.editorText = graphJson.value;
    watch.localChanged = false;
    watch.available = null;
    watch.notice = "";
    paintAgentReview();
  } catch (error) {
    if (watch !== agentReviewWatch || request !== agentReviewRequest) return;
    watch.available = null;
    if (watch.scratch) document.documentElement.setAttribute("data-scratch-pending","");
    clearAuthoredPreview(watch);
    watch.notice = String(error.message || error);
    paintAgentReview();
  }
}

async function watchAgentReview(session, digest = "pending") {
  clearAuthoredPreview(agentReviewWatch);
  const watch = {session, digest, scratch:Boolean(session), fromTab:activeGraphTabId, editorText:graphJson.value, notice:"Checking the agent design."};
  agentReviewWatch = watch;
  paintAgentReview();
  if (!session) {
    try {
      const current = await requestJson("/api/planning/session");
      if (agentReviewWatch !== watch) return;
      watch.session = current.planning_session_id;
      if (!watch.session) throw new Error("Start the experiment design in Live chat.");
    } catch (error) { watch.notice = String(error.message || error); paintAgentReview(); return; }
  }
  await loadAgentReview(watch);
}

function consumeAgentReviewEvent(event) {
  const watch = agentReviewWatch;
  if (!watch || event.payload?.session_id !== watch.session) return;
  const type = event.event_type || event.type;
  const {status, digest} = event.payload;
  if (watch.contractReview && ((type === "route_design_progress" && agentDesignPhases[status]) ||
      (type === "route_design_recorded" && digest !== watch.applied))) {
    if (watch.scratch) document.documentElement.setAttribute("data-scratch-pending","");
    clearAuthoredPreview(watch);
    watch.notice = "The design changed. Review the current draft.";
    paintAgentReview();
  }
  if (watch.digest !== "pending") return;
  if (type === "route_design_progress") {
    if (agentDesignPhases[status]) {
      watch.notice = agentDesignPhases[status];
      paintAgentReview();
      return;
    }
    if (status !== "finished") return;
    if (!digest) {
      ++agentReviewRequest;
      watch.available = null;
      watch.notice = "No new design has been published.";
      paintAgentReview();
      return;
    }
  } else if (type !== "route_design_recorded") return;
  if (digest && digest !== watch.applied) loadAgentReview(watch, digest);
}

document.getElementById("ide-agent-watch").addEventListener("click", () => {
  if (!isAuthoredReviewTab() && !agentReviewWatch?.scratch) return watchAgentReview(null);
  ++agentReviewRequest;
  const returnTabId = agentReviewWatch.contractReview?.returnTabId || activeGraphTabId;
  clearAuthoredPreview(agentReviewWatch);
  agentReviewWatch = null;
  document.documentElement.removeAttribute("data-scratch-pending");
  if (returnTabId !== activeGraphTabId && graphTabs.some(tab => tab.id === returnTabId)) activateGraphTab(returnTabId);
  paintAgentReview();
});
agentPlaybackButton.addEventListener("click", () => {
  const tab = activeGraphTab();
  if (isAuthoredReviewTab(tab)) {
    const review = agentReviewWatch.contractReview;
    if (review.scratch) {
      if (!isCurrentContractReview(review)) return;
      window.clearTimeout(agentPlaybackTimer);
      review.selectedEdge = null;
      if (review.working) {
        replayContractActions(review, false);
      } else if (!hasNextReviewStep(review)) {
        review.step = 0;
        review.systemStep = 0;
        review.working = false;
        renderGraph(tab.graph);
      } else if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        advanceReviewStep(review);
        renderGraph(tab.graph);
      } else {
        replayContractActions(review, true);
      }
      return;
    }
    const motion = !review.working && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!motion) document.getElementById("ide-agent-actions-detail").open = true;
    return replayContractActions(review, motion);
  }
  if (!tab?.agentReview || tab.dirty) return;
  if (tab.agentReview.manual) {
    if (!tab.agentReview.working) {
      initializeAgentDocument(tab);
      tab.agentReview.working = true;
    } else advanceAgentDocument(tab);
    renderGraph(tab.graph);
  } else if (tab.agentReview.working) { finishAgentReplay(tab); renderGraph(tab.graph); }
  else {
    const motion = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!motion) document.getElementById("ide-agent-actions-detail").open = true;
    replayAgentActions(tab, motion);
  }
});
agentOpenButton.addEventListener("click", () => {
  const watch = agentReviewWatch;
  if (watch?.available) loadAgentReview(watch, watch.available.draft_digest, true);
});

function cloneConfig(value) {
  if (value === undefined || value === null) return value;
  return JSON.parse(JSON.stringify(value));
}

function stableConfigValue(value) {
  if (Array.isArray(value)) return value.map((item) => stableConfigValue(item));
  if (!value || typeof value !== "object") return value;
  return Object.keys(value)
    .sort()
    .reduce((acc, key) => {
      acc[key] = stableConfigValue(value[key]);
      return acc;
    }, {});
}

function graphConfigFingerprint(graph) {
  if (!graph || typeof graph !== "object") return "";
  const normalized = cloneConfig(graph);
  if (normalized?.nodes) normalizeNodePositions(normalized);
  return JSON.stringify(stableConfigValue(normalized));
}

function slugify(value, fallback = "module") {
  const clean = String(value || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return clean || fallback;
}

function titleFromSlug(value) {
  return String(value || "")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function moduleIconName(module) {
  const explicitIcon = String(module?.icon || module?.metadata?.icon || "").trim();
  if (explicitIcon) return explicitIcon;
  const id = String(module?.id || "").toLowerCase();
  const category = String(module?.category || "").toLowerCase();
  if (id.includes("design") || category.includes("design")) return "design_agent";
  if (id.includes("specimen") || category.includes("fabrication") || category.includes("printer")) return "specimen_maker";
  if (id.includes("vision") || category.includes("vision")) return "vision_agent";
  if (id.includes("manip") || category.includes("manipulation") || category.includes("robot")) return "manipulation_agent";
  if (id.includes("equipment") || category.includes("equipment")) return "equipment_agent";
  if (id.includes("analysis") || category.includes("analysis") || category.includes("cae")) return "analysis_agent";
  if (id.includes("knowledge") || category.includes("knowledge")) return "knowledge_agent";
  if (id.includes("bo") || category.includes("optimization")) return "bo_agent";
  if (id.includes("guardian") || category.includes("guardian")) return "guardian_agent";
  if (id.includes("orchestrator") || category.includes("orchestration")) return "orchestrator";
  return "artifact";
}

function runtimeNodeIconMarkup(iconName) {
  const key = String(iconName || "").trim();
  const url = ICON_MAP[key];
  if (url) {
    return `<span class="runtime-ide-node-icon"><img src="${escapeHtml(url)}" alt="${escapeHtml(key)}" loading="lazy" /></span>`;
  }
  return `<span class="runtime-ide-node-icon">${escapeHtml(String(key || "node").slice(0, 2).toUpperCase())}</span>`;
}

function compiledGraphSummaryMarkup(compiledGraph) {
  if (!compiledGraph || typeof compiledGraph !== "object") return "";
  const edges = Array.isArray(compiledGraph.executable_edges) ? compiledGraph.executable_edges : [];
  const logicalEdges = Array.isArray(compiledGraph.logical_edges) ? compiledGraph.logical_edges : [];
  const edgeRows = edges
    .slice(0, 10)
    .map((edge) => {
      const condition = edge.condition ? ` <small>if ${escapeHtml(edge.condition)}</small>` : "";
      return `<div>${escapeHtml(edge.source)} -> ${escapeHtml(edge.target)}${condition}</div>`;
    })
    .join("");
  return `
    <div class="runtime-compiled-summary">
      <strong>Compiled executable graph</strong>
      <small>entry=${escapeHtml(compiledGraph.entry_node)} · nodes=${escapeHtml(compiledGraph.node_count)} · runtime_edges=${escapeHtml(compiledGraph.edge_count)} · logical_edges=${escapeHtml(compiledGraph.logical_edge_count ?? logicalEdges.length)}</small>
      <div class="runtime-compiled-edge-list">${edgeRows || "<div>No executable edges.</div>"}</div>
    </div>
  `;
}

function moduleValidationResultMarkup(result, moduleId = "") {
  const errors = Array.isArray(result?.errors) ? result.errors : [];
  const ok = Boolean(result?.ok);
  return `
    <div class="runtime-module-evidence-card ${ok ? "ok" : "error"}">
      <div class="runtime-module-evidence-head">
        <strong>Module validation ${ok ? "passed" : "failed"}</strong>
        <small>${escapeHtml(moduleId || "module")} · handler/tool/safety schema check</small>
      </div>
      ${
        errors.length
          ? `<ul>${errors.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`
          : `<p>Module config is schema-valid and uses allowlisted runtime handlers/tools.</p>`
      }
    </div>
  `;
}

function moduleDryRunResultMarkup(result, moduleId = "") {
  if(result?.mode==='structural_preview') {
    return `<div class="runtime-module-evidence-card ${result.ok?'ok':'error'}"><strong>Structural preview ${result.ok?'passed':'failed'}</strong>
      <p>Owner operations not executed. This validates routes and dependencies; it is not execution evidence.</p>
      <small>${escapeHtml(moduleId)} · revision ${escapeHtml((result.graph_revision || '').slice(0,12))}</small>
      ${(result.paths || []).map(path=>`<div>${escapeHtml(path.nodes.join(' → '))}${path.edges?.length?` <small>(${escapeHtml(path.edges.map(edge=>edge.on).join(' / '))})</small>`:''}</div>`).join('')}
      ${(result.errors || []).map(error=>`<p>${escapeHtml(error)}</p>`).join('')}</div>`;
  }
  const sequence = Array.isArray(result?.sequence) ? result.sequence : [];
  const summary = result?.summary && typeof result.summary === "object" ? result.summary : {};
  const ok = Boolean(result?.ok);
  const rows = sequence
    .map((item) => {
      const executable = item.executable ? "handler-backed" : "checkpoint";
      const handler = item.handler || item.kind || "checkpoint";
      return `
        <div class="runtime-module-evidence-step">
          <strong>${escapeHtml(item.step)}. ${escapeHtml(item.label || item.id || "step")}</strong>
          <small>${escapeHtml(item.phase || "internal_graph")} · ${escapeHtml(handler)} · ${escapeHtml(executable)}</small>
        </div>
      `;
    })
    .join("");
  return `
    <div class="runtime-module-evidence-card ${ok ? "ok" : "error"}">
      <div class="runtime-module-evidence-head">
        <strong>Module dry-run ${ok ? "passed" : "failed"}</strong>
        <small>${escapeHtml(moduleId || "module")} · ${escapeHtml(sequence.length)} step(s) · no hardware calls</small>
      </div>
      <div class="runtime-module-evidence-metrics">
        <span><strong>${escapeHtml(summary.pre_execution_count ?? 0)}</strong><small>pre</small></span>
        <span><strong>${escapeHtml(summary.internal_graph_count ?? 0)}</strong><small>internal</small></span>
        <span><strong>${escapeHtml(summary.executable_count ?? 0)}</strong><small>executable</small></span>
        <span><strong>${escapeHtml(summary.checkpoint_count ?? 0)}</strong><small>checkpoint</small></span>
      </div>
      <div class="runtime-module-evidence-steps">${rows || "<div>No configured module steps.</div>"}</div>
    </div>
  `;
}

function setStatus(kind, label, detail) {
  if (label !== "Loading" && label !== "Graph Loaded") globalThis.AX4LABWorkbench?.message(kind, label, detail);
  statusDot.className = `status-dot ${kind}`;
  statusLabel.textContent = label;
  statusDetail.textContent = detail;
}

function eventConsoleSeverity(kind) {
  const value = String(kind || "info").toLowerCase();
  if (value.includes("error") || value.includes("fail")) return "error";
  if (value.includes("warn") || value.includes("blocked") || value.includes("pending")) return "warn";
  return "info";
}

function eventConsoleTimestampLabel(value, fallbackMs = Date.now()) {
  const raw = String(value || "").trim();
  const date = raw ? new Date(raw) : new Date(fallbackMs);
  if (!Number.isNaN(date.getTime())) return date.toLocaleTimeString();
  return raw || new Date(fallbackMs).toLocaleTimeString();
}

function eventConsoleSortValue(row) {
  const parsed = Date.parse(row.timestamp || "");
  return Number.isNaN(parsed) ? Number(row.createdMs || 0) : parsed;
}

function runtimeEventConsoleRows() {
  return recentRuntimeEvents.slice(0, 80).map((event, index) => {
    const severity = eventConsoleSeverity(eventSeverity(event));
    const stage = eventStage(event) || event.node_id || "runtime";
    const node = eventNode(event);
    const handler = node?.handler || event.agent || event.payload?.agent || "runtime";
    return {
      source: "runtime",
      severity,
      type: eventTypeName(event),
      timestamp: eventTimestamp(event),
      createdMs: Date.now() - index,
      stage,
      detail: `${stage} · ${handler}`,
      message: eventPayloadSummary(event),
      event_id: event.event_id || "",
    };
  });
}

function renderEventLog() {
  if (!logOutput) return;
  const rows = [...runtimeEventConsoleRows(), ...ideActionLogs]
    .sort((a, b) => eventConsoleSortValue(b) - eventConsoleSortValue(a))
    .slice(0, 120);
  const filtered = eventLogFilter === "all" ? rows : rows.filter((row) => row.severity === eventLogFilter);
  eventFilterButtons.forEach((button) => {
    const active = button.getAttribute("data-event-filter") === eventLogFilter;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  if (!filtered.length) {
    const label = {info:"informational ",warn:"warning ",error:"error "}[eventLogFilter] || "";
    logOutput.innerHTML = `<div class="runtime-event-console-empty">No ${label}events in the current buffer.</div>`;
    return;
  }
  const counts = rows.reduce((acc, row) => {
    acc[row.severity] = (acc[row.severity] || 0) + 1;
    acc.total += 1;
    return acc;
  }, { total: 0, info: 0, warn: 0, error: 0 });
  logOutput.innerHTML = `
    <div class="runtime-event-console-summary">
      <span><strong>${escapeHtml(counts.total)}</strong><small>all</small></span>
      <span class="info"><strong>${escapeHtml(counts.info)}</strong><small>info</small></span>
      <span class="warn"><strong>${escapeHtml(counts.warn)}</strong><small>warn</small></span>
      <span class="error"><strong>${escapeHtml(counts.error)}</strong><small>error</small></span>
    </div>
    <div class="runtime-event-console-list">
      ${filtered.map((row) => `
        <div class="runtime-event-console-row ${escapeHtml(row.severity)}">
          <span class="runtime-event-source ${escapeHtml(row.source)}">${escapeHtml(row.source)}</span>
          <span class="runtime-timeline-severity-dot ${escapeHtml(row.severity === "info" ? "ok" : row.severity)}"></span>
          <div>
            <strong>${escapeHtml(row.type || "event")}</strong>
            <small>${escapeHtml(eventConsoleTimestampLabel(row.timestamp, row.createdMs))} · ${escapeHtml(row.detail || "runtime")}</small>
            <p>${escapeHtml(row.message || "no message")}</p>
          </div>
          ${row.source === "runtime" && row.event_id ? `<button type="button" class="btn tiny runtime-event-console-inspect" data-event-log-event-id="${escapeHtml(row.event_id)}">Inspect</button>` : ""}
        </div>
      `).join("")}
    </div>
  `;
  logOutput.querySelectorAll("[data-event-log-event-id]").forEach((button) => {
    button.addEventListener("click", () => {
      const index = timelineIndexForEventId(button.getAttribute("data-event-log-event-id") || "");
      if (index >= 0) inspectTimelineEvent(index).catch((err) => log(String(err), "error"));
    });
  });
}

function log(message, kind = "info") {
  const severity = eventConsoleSeverity(kind);
  ideActionLogs.unshift({
    source: "ide",
    severity,
    type: `ide.${severity}`,
    timestamp: new Date().toISOString(),
    createdMs: Date.now(),
    detail: "operator action",
    message: String(message || ""),
  });
  ideActionLogs = ideActionLogs.slice(0, 80);
  renderEventLog();
}

function isAuthoredReviewTab(tab = activeGraphTab()) {
  return Boolean(tab && tab === agentReviewWatch?.contractReview?.tab);
}

function syncAuthoredReviewControls(tab) {
  const locked = isAuthoredReviewTab(tab);
  const selector = ".runtime-ide-command-row, .runtime-ide-transition-editor, #ide-run-launcher-drawer, " +
    "#ide-version-panel";
  document.querySelectorAll(selector).forEach(el => {
    if (locked && !el.inert) {
      el.dataset.agentReviewLock = "1";
      el.inert = true;
    } else if (!locked && el.dataset.agentReviewLock) {
      delete el.dataset.agentReviewLock;
      el.inert = false;
    }
  });
}

async function requestJson(url, options = {}) {
  // A detached proposal can be inspected while other runs are active. Never write on their behalf.
  if (isAuthoredReviewTab() && !["GET", "HEAD"].includes(String(options.method || "GET").toUpperCase())) {
    throw new Error("Agent route review is read only.");
  }
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...(!options.method ? {signal: AbortSignal.timeout(15000)} : {}),
    ...options,
  });
  const data = await res.json();
  if (!res.ok) {
    if (res.status === 409 && data.detail?.code === "MODULE_REVISION_CONFLICT") {
      return {ok:false, errors:[data.detail.message], conflict:data.detail};
    }
    throw new Error(data.detail || data.message || `${res.status} ${res.statusText}`);
  }
  return data;
}

function graphStages(graph) {
  const nodes = Array.isArray(graph?.nodes) ? graph.nodes : [];
  const stages = nodes.map((node) => node.stage).filter(Boolean);
  const terminal = Array.isArray(graph?.terminal_stages) ? graph.terminal_stages : ["complete", "error"];
  return Array.from(new Set([...stages, ...terminal]));
}

function findNodeById(nodeId) {
  const nodes = Array.isArray(activeGraph?.nodes) ? activeGraph.nodes : [];
  return nodes.find((node) => node.id === nodeId) || null;
}

function findNodeByStage(stage) {
  const nodes = Array.isArray(activeGraph?.nodes) ? activeGraph.nodes : [];
  return nodes.find((node) => node.stage === stage || node.id === stage) || null;
}

function snapToGrid(value) {
  return Math.max(0, Math.round(Number(value || 0) / GRAPH_GRID) * GRAPH_GRID);
}

function defaultNodePosition(index) {
  const columns = 5;
  return { x: 36 + (index % columns) * 220, y: 36 + Math.floor(index / columns) * 156 };
}

function defaultModuleNodePosition(record) {
  const columns = 5;
  const row = Math.floor(Number(record?.index || 0) / columns);
  const column = Number(record?.index || 0) % columns;
  const baseY = record?.phase === "pre_execution" ? MODULE_GRAPH_PRE_Y : MODULE_GRAPH_INTERNAL_Y;
  return {
    x: MODULE_GRAPH_START_X + column * MODULE_GRAPH_COLUMN_GAP,
    y: baseY + row * MODULE_GRAPH_ROW_GAP,
  };
}

function normalizeNodePositions(graph) {
  return GRAPH_GEOMETRY.normalizeNodePositions(graph, {
    ...graphGeometryOptions(),
    grid: GRAPH_GRID,
    collisionGapX: GRAPH_NODE_COLLISION_GAP_X,
    collisionGapY: GRAPH_NODE_COLLISION_GAP_Y,
    defaultPosition: defaultNodePosition,
  });
}

function graphBounds(nodes) {
  const maxX = Math.max(...nodes.map((node, index) => (node.position?.x ?? defaultNodePosition(index).x) + GRAPH_NODE_WIDTH), GRAPH_NODE_WIDTH);
  const maxY = Math.max(...nodes.map((node, index) => (node.position?.y ?? defaultNodePosition(index).y) + GRAPH_NODE_HEIGHT), GRAPH_NODE_HEIGHT);
  return { width: maxX + 96, height: maxY + 96 };
}

function graphViewBounds(graph) {
  const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
  const bounds = graphBounds(nodes);
  if (graph.metadata?.control_view && typeof AX4LABControlView !== 'undefined') {
    const groups = AX4LABControlView.groupBoxes(nodes, graph.metadata.control_view);
    bounds.width = Math.max(bounds.width, ...groups.map(group => group.x + group.width + 48));
    bounds.height = Math.max(bounds.height, ...groups.map(group => group.y + group.height + 48));
  }
  return bounds;
}

function nodeStage(node) {
  return node?.stage || node?.id || "";
}

function nodeMapByStageOrId(nodes) {
  const map = new Map();
  for (const node of nodes) {
    map.set(node.id, node);
    if (node.stage) map.set(node.stage, node);
  }
  return map;
}

function classToken(value, fallback = "item") {
  return String(value || fallback).trim().toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "") || fallback;
}

function edgeRuntimeType(edge = {}) {
  return String(edge.runtimeEdgeType || edge.metadata?.runtime_edge || "logical_transition").trim() || "logical_transition";
}

function nodeRuntimePlane(node = {}) {
  return String(node.metadata?.plane || node.metadata?.runtime_node || node.kind || "runtime").trim();
}

function asArray(value) {
  if (Array.isArray(value)) return value;
  if (value === undefined || value === null || value === "") return [];
  return [value];
}

function compactJson(value, fallback = "n/a") {
  if (value === undefined || value === null || value === "") return fallback;
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value);
  } catch (_error) {
    return fallback;
  }
}

function graphGeometryOptions() {
  return {
    nodeWidth: GRAPH_NODE_WIDTH,
    nodeHeight: GRAPH_NODE_HEIGHT,
    edgeSpacing: 14,
    parallelSpacing: 26,
    handlePercent: 0.28,
    outwardOffset: 8,
  };
}

function inferPortPair(source, target) {
  return GRAPH_GEOMETRY.inferPorts(source, target, graphGeometryOptions());
}


function portPoint(node, side = "right") {
  return GRAPH_GEOMETRY.portPoint(node, side, 0, 0, graphGeometryOptions());
}


function stageDisplayLabel(stage = "") {
  const raw = String(stage || "");
  const parts = raw.split(":");
  if (parts.length >= 2 && parts[0] === "pre_execution") return `pre:${parts[1]}`;
  if (parts.length >= 2 && parts[0] === "internal_graph") return `step:${parts[1]}`;
  return raw;
}

function edgeDisplayLabel(edge = {}) {
  const type = edgeRuntimeType(edge);
  const metadata = edge.metadata || {};
  if (type !== "logical_transition") {
    return String(metadata.overlay_relation || metadata.bridge || metadata.condition || type).replace(/_/g, " ");
  }
  const raw = String(edge.condition || "").trim();
  if (!raw || raw === "default" || raw === "continue" || raw === "always") return "default";
  if (raw.startsWith("next_stage:")) return `next:${raw.split(":", 2)[1] || edge.targetStage || "stage"}`;
  if (raw.startsWith("guardian_decision:")) return `guard:${raw.split(":", 2)[1] || "decision"}`;
  if (raw.startsWith("decision:")) return `decision:${raw.split(":", 2)[1] || "value"}`;
  return raw;
}

function edgeTitle(edge = {}) {
  const condition = String(edge.condition || edge.metadata?.condition || "default").trim() || "default";
  const type = edgeRuntimeType(edge);
  const kind = edge.isDefault ? "default" : type === "logical_transition" ? "candidate" : type;
  return `${kind} ${edge.sourceStage || edge.source?.id || "source"} -> ${edge.targetStage || edge.target?.id || "target"} · ${condition}`;
}

function edgeLegendKey(edge = {}) {
  const type = edgeRuntimeType(edge);
  if (type === "logical_transition") return edge.isDefault ? "default_route" : "candidate_route";
  return EDGE_LEGEND_META[type] ? type : "";
}

function edgeLegendEntries(edges = []) {
  const seen = new Set();
  const entries = [];
  for (const edge of edges) {
    const key = edgeLegendKey(edge);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    const meta = EDGE_LEGEND_META[key];
    entries.push({ key, ...meta });
  }
  return entries;
}

function graphLegendTabKey() {
  return normalizeGraphTabId(activeGraphTabId || MAIN_GRAPH_TAB_ID);
}

function edgeLegendMarkup(edges = [], moduleGraph = false, wiring = null) {
  const bridgeView = activeGraph?.metadata?.read_only && !isAuthoredReviewTab();
  const entries = edgeLegendEntries(edges).map(entry => bridgeView
    ? { ...entry, label: "Contract link", detail: "uses · contains · exposes; not an execution route" } : entry);
  if (wiring) {
    entries.unshift(
      {key:"authored-registered", label:"Agent · Registered", detail:"Matches an existing transition and branch condition", swatchClass:"swatch-authored"},
      {key:"authored-proposal", label:"Agent · Proposed only", detail:"New connection or changed branch condition", swatchClass:"swatch-proposal"},
    );
    if (wiring.references.length) entries.push({key:"contract-reference", label:"Original connections", detail:`dispatch / return · ${wiring.references.length}`, swatchClass:"swatch-reference"});
  }
  if (!entries.length) return "";
  const scope = bridgeView ? "bridge contracts" : moduleGraph ? "module internal" : "current graph";
  return `
    <aside class="runtime-ide-edge-legend" data-edge-legend="1" data-legend-scope="${escapeHtml(scope)}" aria-label="Visible edge legend">
      <div class="runtime-ide-edge-legend-head" data-edge-legend-drag="1" title="Drag legend">
        <strong>Legend</strong>
        <small>${escapeHtml(scope)} · ${escapeHtml(entries.length)} line type${entries.length > 1 ? "s" : ""}</small>
      </div>
      <div class="runtime-ide-edge-legend-list">
        ${entries.map((entry) => `
          <div class="runtime-ide-edge-legend-row" data-edge-legend-key="${escapeHtml(entry.key)}">
            <span class="runtime-ide-edge-legend-swatch ${escapeHtml(entry.swatchClass)}" aria-hidden="true"></span>
            <span><strong>${escapeHtml(entry.label)}</strong><small>${escapeHtml(entry.detail)}</small></span>
          </div>
        `).join("")}
      </div>
    </aside>
  `;
}

// Pointer events use viewport pixels; offsets and scroll use editor pixels.
function editorScale() {
  return graphCanvas?.offsetWidth ? graphCanvas.getBoundingClientRect().width / graphCanvas.offsetWidth || 1 : 1;
}

function clampGraphLegendPosition(position, legend) {
  const margin = 12;
  const width = Number(legend?.offsetWidth || 220);
  const height = Number(legend?.offsetHeight || 120);
  const maxLeft = Math.max(margin, graphCanvas.clientWidth - width - margin);
  const maxTop = Math.max(margin, graphCanvas.clientHeight - height - margin);
  return {
    left: Math.max(margin, Math.min(maxLeft, Number(position?.left ?? margin))),
    top: Math.max(margin, Math.min(maxTop, Number(position?.top ?? margin))),
  };
}

function defaultGraphLegendPosition(legend) {
  return clampGraphLegendPosition({
    left: Number(graphCanvas?.offsetWidth || graphCanvas?.clientWidth || 0) - Number(legend?.offsetWidth || 232) - 14,
    top: Number(graphCanvas?.offsetHeight || graphCanvas?.clientHeight || 580) - Number(legend?.offsetHeight || 168) - 14,
  }, legend);
}

function applyGraphLegendPosition() {
  const legend = graphCanvas?.querySelector?.("[data-edge-legend]");
  if (!legend || !graphCanvas) return;
  const key = graphLegendTabKey();
  const stored = graphLegendPositions.get(key);
  const viewportPosition = clampGraphLegendPosition(stored || defaultGraphLegendPosition(legend), legend);
  if (stored) graphLegendPositions.set(key, viewportPosition);
  legend.style.left = `${graphCanvas.scrollLeft + viewportPosition.left}px`;
  legend.style.top = `${graphCanvas.scrollTop + viewportPosition.top}px`;
}

function beginGraphLegendDrag(event) {
  const legend = event.currentTarget?.closest?.("[data-edge-legend]");
  if (!legend || !graphCanvas) return;
  event.preventDefault();
  event.stopPropagation();
  const key = graphLegendTabKey();
  const current = clampGraphLegendPosition(graphLegendPositions.get(key) || defaultGraphLegendPosition(legend), legend);
  graphLegendDrag = {
    key,
    scale: editorScale(),
    startX: event.clientX,
    startY: event.clientY,
    originLeft: current.left,
    originTop: current.top,
  };
  graphLegendPositions.set(key, current);
  legend.classList.add("dragging");
  window.addEventListener("pointermove", dragGraphLegend);
  window.addEventListener("pointerup", endGraphLegendDrag, { once: true });
  window.addEventListener("pointercancel", endGraphLegendDrag, { once: true });
}

function dragGraphLegend(event) {
  if (!graphLegendDrag) return;
  const legend = graphCanvas?.querySelector?.("[data-edge-legend]");
  const next = clampGraphLegendPosition({
    left: graphLegendDrag.originLeft + (event.clientX - graphLegendDrag.startX) / graphLegendDrag.scale,
    top: graphLegendDrag.originTop + (event.clientY - graphLegendDrag.startY) / graphLegendDrag.scale,
  }, legend);
  graphLegendPositions.set(graphLegendDrag.key, next);
  applyGraphLegendPosition();
}

function endGraphLegendDrag() {
  window.removeEventListener("pointermove", dragGraphLegend);
  window.removeEventListener("pointerup", endGraphLegendDrag);
  window.removeEventListener("pointercancel", endGraphLegendDrag);
  graphCanvas?.querySelector?.("[data-edge-legend]")?.classList.remove("dragging");
  graphLegendDrag = null;
}

function bindGraphLegendDrag() {
  const handle = graphCanvas?.querySelector?.("[data-edge-legend-drag]");
  if (!handle) return;
  handle.addEventListener("pointerdown", beginGraphLegendDrag);
  requestAnimationFrame(applyGraphLegendPosition);
}

function logicalGraphEdges(graph) {
  const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
  const transitions = graph.transitions || {};
  const nodeByKey = nodeMapByStageOrId(nodes);
  const edges = [];
  const seen = new Set();
  const pushEdge = (sourceStage, targetStage, source, target, metadata = {}, label = "", condition = "", sourceNodeId = "", targetNodeId = "", contractIndex = null) => {
    if (!source || !target) return;
    const runtimeEdgeType = String(metadata.runtime_edge || (graph.metadata?.ide_tab_kind === "module" ? "logical_transition" : "logical_transition")).trim() || "logical_transition";
    const rawCondition = String(condition || metadata.condition || metadata.transition_condition || metadata.overlay_relation || metadata.bridge || "").trim();
    const cleanCondition = rawCondition || (runtimeEdgeType === "logical_transition" ? "" : runtimeEdgeType);
    const conditionDefaultLike = ["", "default", "continue", "always"].includes(cleanCondition || "");
    const metadataDefault = metadata.default_transition === true;
    const isDefault = runtimeEdgeType === "logical_transition" && Boolean(transitions[sourceStage]) && transitions[sourceStage] === targetStage && (metadataDefault || conditionDefaultLike);
    const displayCondition = cleanCondition || (isDefault ? "default" : runtimeEdgeType === "logical_transition" ? "candidate" : runtimeEdgeType);
    const baseKey = `${sourceNodeId || source.id}:${targetNodeId || target.id}:${sourceStage}->${targetStage}:${runtimeEdgeType}:${displayCondition}`;
    const key = runtimeEdgeType === "logical_transition"
      ? baseKey + JSON.stringify([isDefault, metadata.condition_key ?? null, metadata.condition_value ?? null])
      : baseKey;
    if (seen.has(key)) return;
    seen.add(key);
    const inferred = inferPortPair(source, target);
    const autoPorts = metadata.auto_ports !== false && metadata.lock_ports !== true;
    edges.push({
      key,
      sourceStage,
      targetStage,
      source,
      target,
      label,
      condition: displayCondition,
      isDefault,
      runtimeEdgeType, contractIndex,
      sourceSide: autoPorts ? inferred.sourceSide : (metadata.source_port || metadata.source_side || inferred.sourceSide),
      targetSide: autoPorts ? inferred.targetSide : (metadata.target_port || metadata.target_side || inferred.targetSide),
      metadata,
      sourceNodeId: source.id,
      targetNodeId: target.id,
    });
  };

  for (const [contractIndex, edge] of (Array.isArray(graph.edges) ? graph.edges : []).entries()) {
    const runtimeEdgeType = String(edge?.metadata?.runtime_edge || "").trim();
    if (graph.metadata?.ide_tab_kind !== "module" && !DISPLAY_EDGE_TYPES.has(runtimeEdgeType)) continue;
    const source = nodeByKey.get(edge.source);
    const target = nodeByKey.get(edge.target);
    const sourceStage = edge.metadata?.from_stage || nodeStage(source) || edge.source;
    const targetStage = edge.metadata?.to_stage || nodeStage(target) || edge.target;
    const edgeCondition = edge.condition || edge.metadata?.condition || edge.metadata?.transition_condition || edge.metadata?.overlay_relation || edge.metadata?.bridge || (runtimeEdgeType === "logical_transition" ? "" : runtimeEdgeType) || "";
    pushEdge(sourceStage, targetStage, source, target, edge.metadata || {}, edge.label || "", edgeCondition, edge.source, edge.target, contractIndex);
  }

  for (const [sourceStage, targetStage] of Object.entries(transitions)) {
    const source = nodeByKey.get(sourceStage);
    const target = nodeByKey.get(targetStage);
    const defaultTargetAlreadyRepresented = edges.some((edge) => edge.sourceStage === sourceStage && edge.targetStage === targetStage);
    if (defaultTargetAlreadyRepresented) continue;
    pushEdge(sourceStage, targetStage, source, target, { default_transition: true, auto_ports: true }, `default transition: ${sourceStage} -> ${targetStage}`, "default");
  }

  return GRAPH_GEOMETRY.assignOffsets(edges, graphGeometryOptions());
}

function logicalTransitionEdges(graph) {
  return logicalGraphEdges(graph).filter((edge) => edgeRuntimeType(edge) === "logical_transition");
}

function reviewWiringProjection(graph, nativeEdges, review) {
  const nodes = new Map();
  for (const node of graph.nodes) nodes.set(node.id, nodes.has(node.id) ? null : node);
  const byIndex = new Map(nativeEdges.map(edge => [edge.contractIndex, edge]));
  const availableScratchEdges = review.scratch ? new Set(graph.edges.map(edge => edge.metadata.authored_index)) : null;
  const stages = new Set(Object.values(graph.stage_dispatch));
  const finishes = new Set(graph.finish_nodes);
  const references = [];
  for (const [index, raw] of graph.edges.entries()) {
    const source = nodes.get(raw.source), target = nodes.get(raw.target);
    if (raw.metadata?.runtime_edge || !source || !target) continue;
    const dispatch = raw.source === graph.entry_node && stages.has(raw.target);
    const returns = stages.has(raw.source) && finishes.has(raw.target);
    if (dispatch || returns) references.push({source, target, index, key:String(index),
      kind:dispatch ? "dispatch" : "return", ...inferPortPair(source, target)});
  }
  GRAPH_GEOMETRY.assignOffsets(references, graphGeometryOptions());

  const pairKey = (a, b) => JSON.stringify([a, b].sort());
  const fan = new Map();
  for (const edge of nativeEdges) {
    const key = pairKey(edge.source.id, edge.target.id);
    fan.set(key, Math.max(fan.get(key) || 0, Math.abs(edge.parallelOffset) || 0));
  }
  const wires = [], authoredNodes = new Map(), selfLoops = new Map();
  let unplaced = 0;
  for (const item of review.binding.actions.slice(0, review.step)) {
    if (item.action.op === "add_node") {
      const id = review.scratch ? item.action.stage : item.node_ids[0];
      if (nodes.get(id)) authoredNodes.set(id, item.index + 1);
      continue;
    }
    if (item.action.op !== "connect") continue;
    const [from, to] = review.scratch ? [item.action.source, item.action.target] : item.node_ids;
    const source = nodes.get(from), target = nodes.get(to);
    if (!source || !target || (availableScratchEdges && !availableScratchEdges.has(item.index))) { unplaced++; continue; }
    let edge = byIndex.get(item.edge_index);
    if (!review.scratch && item.status === "registered") {
      if (!Number.isInteger(item.edge_index) || edge?.source.id !== from || edge?.target.id !== to) {
        unplaced++;
        continue;
      }
    } else {
      // Allocate proposal lanes outside the contract's native curves. A new step must
      // never move an earlier wire or collapse a different predicate on the same pair.
      const key = pairKey(from, to);
      const offset = fan.has(key) ? fan.get(key) + graphGeometryOptions().parallelSpacing : 0;
      fan.set(key, offset);
      edge = {source, target, ...inferPortPair(source, target), parallelOffset:from <= to ? offset : -offset};
    }
    let path = edgePath(edge);
    if (from === to && edge.sourceSide === edge.targetSide) {
      // The native distance-based handles coincide on a same-port edge. Draw a
      // directional loop at that exact port so parallel retry predicates stay visible.
      const lane = selfLoops.get(from) || 0;
      selfLoops.set(from, lane + 1);
      const opts = graphGeometryOptions();
      const p = GRAPH_GEOMETRY.portPoint(source, edge.sourceSide, 0, opts.outwardOffset, opts);
      const [nx, ny] = {top:[0,-1], right:[1,0], bottom:[0,1], left:[-1,0]}[edge.sourceSide];
      const depth = 40 + 20 * lane, width = 32 + 10 * lane;
      const cx = p.x + nx * depth, cy = p.y + ny * depth;
      path = `M ${p.x} ${p.y} C ${cx - ny * width} ${cy + nx * width}, ${cx + ny * width} ${cy - nx * width}, ${p.x} ${p.y}`;
    }
    wires.push({item, path});
  }
  return {references, wires, authoredNodes, unplaced};
}

function reviewWiringMarkup(scene, step, selectedIndex = null, changes = []) {
  return scene.wires.map(({item, path}) => {
    const a = item.action, current = item.index + 1 === step;
    const isDefault = a.default_route ?? !a.when;
    const title = [`#${item.index + 1} ${a.source} → ${a.target}`, a.when,
      isDefault ? "Default" : "", item.status === "registered" ? "Matches contract" : "Proposed only"].filter(Boolean).join(" · ");
    return `<path class="ide-authored-wire" d="${path}" data-authored-action-index="${item.index + 1}"
      ${changes[item.index] ? 'data-action-change="' + escapeHtml(changes[item.index]) + '"' : ""} data-authored-status="${escapeHtml(item.status)}" data-authored-source="${escapeHtml(a.source)}" data-authored-target="${escapeHtml(a.target)}"
      data-authored-condition="${escapeHtml(a.when || "")}" data-authored-default="${isDefault}" data-authored-current="${current}"
      role="button" tabindex="0" aria-pressed="${selectedIndex === item.index}" aria-label="${escapeHtml(title)}"><title>${escapeHtml(title)}</title></path>`;
  }).join("");
}


function edgeControlPoints(edge) {
  return GRAPH_GEOMETRY.controlPoints(edge, graphGeometryOptions());
}

function edgePath(edge) {
  return GRAPH_GEOMETRY.path(edge, graphGeometryOptions());
}

function edgeLabelPoint(edge) {
  return GRAPH_GEOMETRY.labelPoint(edge, graphGeometryOptions());
}


function setGraphJson(graph) {
  const value = activeGraphTab()?.unfinishedJson ?? JSON.stringify(graph, null, 2);
  if (graphJson.value !== value) graphJson.value = value;
}

function setModuleJson(payload) {
  moduleJson.value = JSON.stringify(payload, null, 2);
  const normalized = payload?.module ? payload : { module: payload || {} };
  const moduleId = normalized.module?.id || activeModuleId;
  if (moduleId) modulePayloadCache.set(moduleId, normalized);
}

function parseRunCreatedAt(runId) {
  const match = String(runId || "").match(/run-(\d{8})T(\d{6})Z/);
  if (!match) return null;
  const [, date, time] = match;
  return Date.UTC(
    Number(date.slice(0, 4)),
    Number(date.slice(4, 6)) - 1,
    Number(date.slice(6, 8)),
    Number(time.slice(0, 2)),
    Number(time.slice(2, 4)),
    Number(time.slice(4, 6)),
  );
}

function formatElapsed(runId) {
  const created = parseRunCreatedAt(runId);
  if (!created) return "n/a";
  const totalSec = Math.max(0, Math.floor((Date.now() - created) / 1000));
  const hours = Math.floor(totalSec / 3600);
  const minutes = Math.floor((totalSec % 3600) / 60);
  const seconds = totalSec % 60;
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}` : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function stageAgentLabel(stage) {
  const handler = latestStateSnapshot?.runtime_ide_contract?.stage_handlers?.[stage];
  return handler?.startsWith("agent.") ? handler.slice(6) : "none";
}

function statusFromSnapshot(snapshot) {
  const status = operator.runState(snapshot);
  return status === "IDLE" && snapshot?.state?.stage === "complete" ? "COMPLETE" : status;
}

function syncGlobalControls(snapshot) {
  const run = snapshot?.state?.run_id;
  const bound = Boolean(run && run === currentRunId);
  const status = statusFromSnapshot(snapshot);
  const recovery = operator.canRequestResume(snapshot);
  pauseRunBtn.hidden = recovery;
  resumeRunBtn.hidden = !recovery;
  pauseRunBtn.disabled = !bound || status !== "RUNNING" || pendingControls.has(run + "/pause");
  resumeRunBtn.disabled = !bound || !recovery || pendingControls.has(run + "/resume");
  stopRunBtn.disabled = !bound || pendingControls.has(run + "/stop") ||
    (snapshot.is_running === false && !snapshot.state.is_paused);
  for (const button of [pauseRunBtn, resumeRunBtn, stopRunBtn]) {
    button.title = bound ? button.textContent.trim() + " run " + run : "Waiting for the current run ID";
  }
}

function formatRuntimeIdeCycleLabel(state = {}, isRunning = false) {
  return window.ATRRuntimeCycle.format(state, isRunning, { prefix: "C:" });
}

function renderRuntimeHeader(snapshot = latestStateSnapshot) {
  if (!snapshot) return;
  latestStateSnapshot = snapshot;
  const state = snapshot.state || {};
  const stage = activeRuntimeStage || state.stage || "unknown";
  const runId = state.run_id || currentRunId || "n/a";
  const status = statusFromSnapshot(snapshot);
  syncGlobalControls(snapshot);
  if (runStatusLabel) {
    runStatusLabel.textContent = status;
    runStatusLabel.className = `runtime-status-pill ${status.toLowerCase()}`;
  }
  if (runIdLabel) {
    runIdLabel.textContent = `Run ${runId}`;
    runIdLabel.title = runId;
    globalThis.AX4LABWorkbench?.runId(runId);
  }
  if (elapsedLabel) elapsedLabel.textContent = formatElapsed(runId);
  if (ideCycleLabel) ideCycleLabel.textContent = formatRuntimeIdeCycleLabel(state, Boolean(snapshot.is_running));
  if (objectiveSummary) objectiveSummary.textContent = `objective: ${state.active_goal || "not set"}`;
  if (activeAgentLabel) activeAgentLabel.textContent = snapshot.is_running === false ? "none" :
    snapshot.is_running && stage !== "unknown" ? stageAgentLabel(stage) : "unknown";
  if (currentStageLabel) currentStageLabel.textContent = status === "IDLE" && stage !== "idle" ? "Last: " + stage : stage;
  if (runtimeHealthLabel) {
    const health = state.device_health || {};
    const resources = systemResources(snapshot);
    const bad = Object.entries(health).filter(([, value]) => String(value) !== "ready");
    const warningCount = bad.length + resourceWarningCount(resources);
    const ramLabel = formatResourcePercent(resources.ram?.used_percent);
    const vramLabel = formatResourcePercent(gpuAggregate(resources).memory_used_percent);
    const healthLabel = warningCount ? `${warningCount} warning` : Object.keys(health).length ? "ready" : "unknown";
    runtimeHealthLabel.textContent = `${healthLabel} · RAM ${ramLabel} · VRAM ${vramLabel}`;
  }
}


function graphViewportCoverage(bounds, zoom = graphZoom) {
  const width = Math.max(1, Number(bounds?.width || 1) * zoom);
  const height = Math.max(1, Number(bounds?.height || 1) * zoom);
  const visibleWidth = Math.min(1, (graphCanvas?.clientWidth || width) / width);
  const visibleHeight = Math.min(1, (graphCanvas?.clientHeight || height) / height);
  return { width: visibleWidth, height: visibleHeight, area: visibleWidth * visibleHeight };
}

function updateCanvasViewHint(bounds) {
  const hint = document.getElementById("ide-canvas-view-hint");
  if (!hint || !bounds) return;
  const coverage = graphViewportCoverage(bounds);
  const percent = Math.round(coverage.area * 100);
  const zoomPercent = Math.round(graphZoom * 100);
  const needsFit = coverage.width < 0.82 || coverage.height < 0.82;
  const readableFit = graphFitZoom(bounds);
  const canImproveWithFit = Math.abs(graphZoom - readableFit) > 0.04;
  const tab = activeGraphTab();
  const context = tab?.kind === "module"
    ? `module: ${tab.moduleId || activeGraph?.metadata?.module_id || "internal"}`
    : tab?.kind === "bridges" ? (tab.bridgeId ? `bridge: ${tab.bridgeId}` : "device bridge plane")
    : isAuthoredReviewTab(tab) ? "agent review" : "main system";
  const action = needsFit ? (canImproveWithFit ? "use Fit" : "scroll/map") : "ready";
  hint.textContent = `${context} · view: ${percent}% · zoom: ${zoomPercent}%${needsFit ? ` · ${action}` : ""}`;
  hint.className = `runtime-canvas-view-hint${needsFit ? " warn" : " ok"}`;
}

function graphFitZoom(bounds) {
  if (!bounds || !graphCanvas) return 1;
  const availableWidth = Math.max(1, graphCanvas.clientWidth - 32);
  const availableHeight = Math.max(1, graphCanvas.clientHeight - 32);
  const scaleX = availableWidth / Math.max(1, Number(bounds.width || availableWidth));
  const scaleY = availableHeight / Math.max(1, Number(bounds.height || availableHeight));
  return Math.min(1.15, scaleX, scaleY);
}

// Only move the viewport. Fitting must not parse or rewrite the draft.
function layoutGraphViewport() {
  const world = graphCanvas?.querySelector(".runtime-ide-canvas-world");
  if (!world || !graphCanvas.clientWidth || !graphCanvas.clientHeight) return;
  const bounds = {width:world.offsetWidth, height:world.offsetHeight};
  if (graphAutoFit) graphZoom = graphFitZoom(bounds);
  // A transform alone leaves the entire unscaled world in the scroll range.
  const extent = world.parentElement;
  extent.style.width = `${bounds.width * graphZoom}px`;
  extent.style.height = `${bounds.height * graphZoom}px`;
  extent.style.marginTop = `${Math.max(0,(graphCanvas.clientHeight - bounds.height * graphZoom) / 2)}px`;
  world.style.transform = `scale(${graphZoom})`;
  if (graphAutoFit) {
    graphCanvas.scrollLeft = 0;
    graphCanvas.scrollTop = 0;
  }
  updateCanvasViewHint(bounds);
  applyGraphLegendPosition();
  updateMiniMapViewport();
}

function fitGraphToCanvas() {
  graphAutoFit = true;
  layoutGraphViewport();
}

function setManualGraphZoom(zoom) {
  graphAutoFit = false;
  graphZoom = Math.min(1.8, Math.max(Math.min(graphZoom, 0.05), zoom));
  layoutGraphViewport();
}

function renderGraphExplorer(graph = activeGraph) {
  if (!nodeListOutput || !graph) return;
  const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
  const query = nodeSearchQuery.trim().toLowerCase();
  const filtered = nodes.filter((node) => {
    const haystack = `${node.id} ${node.label || ""} ${node.stage || ""} ${node.handler || ""}`.toLowerCase();
    return !query || haystack.includes(query);
  });
  nodeListOutput.innerHTML = filtered.length
    ? filtered.map((node) => {
        const stage = node.stage || node.id;
        const stateClass = isAuthoredReviewTab() ? "" : stage === activeRuntimeStage ? " active" : visitedRuntimeStages.has(stage) ? " visited" : "";
        return `
          <button type="button" class="runtime-explorer-node${stateClass}" data-explorer-node="${escapeHtml(node.id)}" title="${escapeHtml(stage)} · ${escapeHtml(node.handler || "no-handler")}">
            <strong>${escapeHtml(node.label || node.id)}</strong>
          </button>
        `;
      }).join("")
    : "<div>No nodes match the filter.</div>";
  nodeListOutput.querySelectorAll("[data-explorer-node]").forEach((el) => {
    el.addEventListener("click", () => selectNode(el.getAttribute("data-explorer-node") || ""));
  });
  renderModuleCatalog();
}

function renderModuleCatalog() {
  if (!templateListOutput) return;
  if (!availableModules.length) {
    templateListOutput.innerHTML = "<div>No module library entries found.</div>";
    return;
  }
  const linkedModuleId = deepLinkModuleId();
  const query = moduleSearchInput?.value.trim().toLowerCase() || "";
  const groups = new Map();
  for (const module of availableModules) {
    const category = String(module.category || "runtime");
    if (query && ![module.id, module.label, category, module.handler].some(
      value => String(value || "").toLowerCase().includes(query)
    )) continue;
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(module);
  }
  if (!groups.size) {
    templateListOutput.textContent = "No matching modules.";
    return;
  }
  templateListOutput.innerHTML = Array.from(groups.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([category, modules]) => `
      <section class="runtime-module-catalog-group">
        <div class="runtime-module-catalog-heading">
          <strong>${escapeHtml(category)}</strong>
          <small>${modules.length} ${modules.length === 1 ? "module" : "modules"}</small>
        </div>
        ${modules
          .sort((a, b) => String(a.label || a.id).localeCompare(String(b.label || b.id)))
          .map((module) => {
            const deepLinked = linkedModuleId && String(module.id || "") === linkedModuleId;
            return `
            <button type="button" draggable="true" class="runtime-module-catalog-item${deepLinked ? " deep-link-focus" : ""}" data-module-catalog-id="${escapeHtml(module.id)}" data-module-deep-link="${deepLinked ? "true" : "false"}" title="${escapeHtml(module.handler || "runtime.step_complete")} · tools ${escapeHtml(module.tool_count || 0)}${module.pending_handler_registration ? " · registration pending" : ""}${deepLinked ? " · attach target" : ""}">
              ${runtimeNodeIconMarkup(moduleIconName(module))}
              <span>
                <strong>${escapeHtml(module.label || module.id)}</strong>
                ${deepLinked ? `<small>Attach target</small>` : ""}
              </span>
            </button>
          `;
          })
          .join("")}
      </section>
    `)
    .join("");
  templateListOutput.querySelectorAll("[data-module-catalog-id]").forEach((el) => {
    el.addEventListener("dragstart", (event) => {
      const moduleId = el.getAttribute("data-module-catalog-id") || "";
      event.dataTransfer.setData("application/x-atr-module", moduleId);
      event.dataTransfer.setData("text/plain", moduleId);
      event.dataTransfer.effectAllowed = "copy";
      log(`Dragging module ${moduleId}; drop it on the canvas to add it to the active draft.`, "ok");
    });
  });
}

function moduleCatalogElement(moduleId = "") {
  if (!templateListOutput || !moduleId) return null;
  return templateListOutput.querySelector(`[data-module-catalog-id="${CSS.escape(moduleId)}"]`);
}

async function focusDeepLinkedModule() {
  const moduleId = deepLinkModuleId();
  if (!moduleId) return;
  const module = availableModules.find((item) => item.id === moduleId);
  if (!module) {
    log(`Deep-linked module not found in catalog: ${moduleId}`, "error");
    return;
  }
  if (moduleSelect && Array.from(moduleSelect.options).some((option) => option.value === moduleId)) {
    moduleSelect.value = moduleId;
    activeModuleId = moduleId;
  }
  if (moduleSearchInput) moduleSearchInput.value = "";
  renderModuleCatalog();
  const target = moduleCatalogElement(moduleId);
  globalThis.AX4LABWorkbench?.showPane("modules");
  target?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  flashRuntimeElement(target, "deep-link-focus");
  if (deepLinkAction() === "attach") {
    setStatus("busy", "Attach Module", `${module.label || module.id}: Drag the highlighted module onto the main graph canvas, connect ports, validate, dry-run, then Save & Apply.`);
    dryRunOutput.innerHTML = `
      <div class="runtime-version-draft-note">
        <strong>Attach Module</strong>
        <p>Drag the highlighted module onto the main graph canvas, connect its ports, run Validate and Dry Run, then Save & Apply to activate the checked graph draft.</p>
      </div>
    `;
    log(`Attach deep link ready for ${moduleId}. Drag the highlighted module onto the main graph canvas, connect ports, validate, dry-run, then Save & Apply.`, "ok");
  } else {
    log(`Deep-linked module selected: ${moduleId}`, "ok");
  }
}

function uniqueName(base, existing) {
  const clean = slugify(base, "module");
  if (!existing.has(clean)) return clean;
  let index = 2;
  while (existing.has(`${clean}_${index}`)) index += 1;
  return `${clean}_${index}`;
}

async function addCatalogModuleAsGraphNode(module, event) {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const tab = activeGraphTab();
  if (tab?.kind !== "main") return;
  const original = graphJson.value;
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  graph.nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
  graph.stage_dispatch = graph.stage_dispatch || {};
  const existingIds = new Set(graph.nodes.map((node) => node.id));
  const existingStages = new Set(graph.nodes.map((node) => node.stage || node.id));
  const base = slugify(module.id || module.label, "module");
  const nodeId = uniqueName(base, existingIds);
  const stage = uniqueName(base, existingStages);
  const point = clientToWorldPoint(event);
  const node = {
    id: nodeId,
    label: module.label || titleFromSlug(base),
    handler: module.handler || "runtime.step_complete",
    stage,
    kind: "module",
    description: `Catalog module: ${module.category || "runtime"}`,
    module_id: `modules/${module.id}`,
    position: { x: snapToGrid(point.x), y: snapToGrid(point.y) },
    metadata: {
      icon: moduleIconName(module),
      category: module.category || "runtime",
      added_from_catalog: true,
    },
  };
  const result = await requestJson(`/api/graphs/${encodeURIComponent(graph.id)}/attach-stage`, {
    method: "POST", body: JSON.stringify({ graph, node }),
  });
  if (tab !== activeGraphTab() || original !== graphJson.value) {
    log("Draft changed. Drop the module again.", "warn");
    return;
  }
  Object.assign(graph, result.graph);
  selectedNodeId = nodeId;
  setGraphJson(graph);
  markActiveTabDirty(graph);
  renderGraph(graph);
  log(`Added module ${module.id} as graph node ${nodeId}. Connect ports, validate, then save.`, "ok");
}

function addCatalogModuleAsInternalStep(module, event) {
  const graph = parseGraphEditor();
  if (isExecutionGraph(graph)) {
    log('Use the registered owner operation selector in the inspector to add executable nodes.', 'warn');
    return;
  }
  const moduleId = graph.metadata?.module_id || activeModuleId;
  const payload = normalizedModulePayload(modulePayloadCache.get(moduleId) || parseModuleEditor());
  const targetModule = payload.module || {};
  targetModule.internal_graph = Array.isArray(targetModule.internal_graph) ? targetModule.internal_graph : [];
  const existing = new Set(targetModule.internal_graph.map((step) => step.id));
  const base = slugify(module.id || module.label, "module_step");
  const stepId = uniqueName(base, existing);
  const point = clientToWorldPoint(event);
  targetModule.internal_graph.push({
    id: stepId,
    label: module.label || titleFromSlug(base),
    kind: `${module.category || "runtime"}_module`,
    handler: module.handler || "runtime.step_complete",
    metadata: {
      linked_module_id: module.id,
      category: module.category || "runtime",
      position: { x: snapToGrid(point.x), y: snapToGrid(point.y) },
    },
  });
  modulePayloadCache.set(moduleId, payload);
  markModulePreflightDirty(moduleId, "module internal step added");
  setModuleJson(payload);
  updateModuleSummary(targetModule);
  renderModuleGraph(payload);
  const nextGraph = modulePayloadToGraph(payload);
  const tab = activeGraphTab();
  if (tab) {
    tab.graph = nextGraph;
    tab.dirty = true;
  }
  renderGraph(nextGraph);
  log(`Added catalog module ${module.id} as internal step ${stepId}. Validate and save the module.`, "ok");
}

function addCatalogModuleToCanvas(moduleId, event) {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const module = availableModules.find((item) => item.id === moduleId);
  if (!module) {
    log(`Module catalog item not found: ${moduleId}`, "error");
    return;
  }
  const graph = parseGraphEditor();
  if (graph.metadata?.ide_tab_kind === "module") addCatalogModuleAsInternalStep(module, event);
  else addCatalogModuleAsGraphNode(module, event).catch(error => {
    setStatus("error", "Not attached", error.message);
    log(error.message, "error");
  });
}

function handleCanvasCatalogDrop(event) {
  const moduleId = event.dataTransfer?.getData("application/x-atr-module") || "";
  if (!moduleId) return;
  event.preventDefault();
  addCatalogModuleToCanvas(moduleId, event);
}

function removeGraphNodeFromDraft(nodeId) {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return false;
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  const node = (Array.isArray(graph.nodes) ? graph.nodes : []).find((item) => item.id === nodeId);
  if (!node) return false;
  const stage = nodeStage(node);
  graph.nodes = graph.nodes.filter((item) => item.id !== nodeId);
  graph.stage_dispatch = Object.fromEntries(
    Object.entries(graph.stage_dispatch || {}).filter(([key, value]) => key !== stage && key !== nodeId && value !== nodeId),
  );
  graph.transitions = Object.fromEntries(
    Object.entries(graph.transitions || {}).filter(([source, target]) => source !== stage && source !== nodeId && target !== stage && target !== nodeId),
  );
  graph.edges = Array.isArray(graph.edges)
    ? graph.edges.filter((edge) => {
        const from = edge.metadata?.from_stage;
        const to = edge.metadata?.to_stage;
        return edge.source !== nodeId && edge.target !== nodeId && from !== stage && to !== stage && from !== nodeId && to !== nodeId;
      })
    : [];
  if (graph.entry_node === nodeId) graph.entry_node = graph.nodes[0]?.id || "";
  selectedNodeId = graph.nodes[0]?.id || "";
  setGraphJson(graph);
  markActiveTabDirty(graph);
  renderGraph(graph);
  log(`Removed node ${nodeId} from graph draft. Validate before saving.`, "ok");
  return true;
}

function removeModuleStepNodeFromDraft(nodeId) {
  const graph = parseGraphEditor();
  if (isExecutionGraph(graph)) {
    AX4LABExecutionEditor.removeNode(graph,nodeId);
    selectedNodeId=graph.nodes[0]?.id || '';
    commitExecutionDraft(graph);
    return true;
  }
  const node = (Array.isArray(graph.nodes) ? graph.nodes : []).find((item) => item.id === nodeId);
  if (!node) return false;
  const phase = node.metadata?.module_step_phase || "internal_graph";
  const index = Number(node.metadata?.module_step_index);
  const moduleId = graph.metadata?.module_id || activeModuleId;
  const payload = normalizedModulePayload(modulePayloadCache.get(moduleId) || parseModuleEditor());
  const module = payload.module || {};
  const steps = moduleStepsForPhase(module, phase);
  if (index < 0 || index >= steps.length) return false;
  const [removed] = steps.splice(index, 1);
  modulePayloadCache.set(moduleId, payload);
  markModulePreflightDirty(moduleId, "module step removed");
  setModuleJson(payload);
  updateModuleSummary(module);
  renderModuleGraph(payload);
  const nextGraph = modulePayloadToGraph(payload);
  const tab = activeGraphTab();
  if (tab) {
    tab.graph = nextGraph;
    tab.dirty = true;
  }
  selectedNodeId = nextGraph.nodes[0]?.id || "";
  renderGraph(nextGraph);
  log(`Removed ${phase} step ${removed?.id || nodeId} from module draft. Validate before saving.`, "ok");
  return true;
}

function removeNodeById(nodeId) {
  const graph = parseGraphEditor();
  if (graph.metadata?.ide_tab_kind === "module") return removeModuleStepNodeFromDraft(nodeId);
  return removeGraphNodeFromDraft(nodeId);
}

function safeNumber(value, fallback = null) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function formatMetricValue(value, unit = "") {
  const number = safeNumber(value);
  if (number === null) return "n/a";
  const abs = Math.abs(number);
  const digits = abs >= 100 ? 1 : abs >= 10 ? 2 : 3;
  return `${number.toFixed(digits).replace(/\.?0+$/, "")}${unit ? ` ${unit}` : ""}`;
}

function compactJson(value) {
  if (value === undefined || value === null || value === "") return "n/a";
  if (typeof value === "object") return JSON.stringify(value).slice(0, 160);
  return String(value);
}

function formatVersionTimestamp(value) {
  if (!value) return "no timestamp";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString();
}

function versionLabel(version) {
  return `${version.version_id || "version"}${version.author ? ` · ${version.author}` : ""}`;
}

function activationEvidenceSummary(evidence) {
  if (!evidence) return "not run";
  if (evidence.ok === false) return evidence.errors?.join("; ") || "failed";
  return evidence.detail || evidence.timestamp || "ok";
}

function compiledGraphEvidenceText(compiledGraph) {
  if (!compiledGraph || typeof compiledGraph !== "object") return "no compiled graph summary";
  const transitions = compiledGraph.transitions || {};
  const transitionCount = Object.keys(transitions).length;
  const logicalCount = compiledGraph.logical_edge_count ?? (Array.isArray(compiledGraph.logical_edges) ? compiledGraph.logical_edges.length : 0);
  const candidateCount = compiledGraph.transition_candidates && typeof compiledGraph.transition_candidates === "object"
    ? Object.values(compiledGraph.transition_candidates).reduce((acc, items) => acc + (Array.isArray(items) ? items.length : 0), 0)
    : 0;
  return `entry=${compiledGraph.entry_node || "n/a"} · nodes=${compiledGraph.node_count ?? "n/a"} · runtime_edges=${compiledGraph.edge_count ?? "n/a"} · logical_edges=${logicalCount} · transitions=${transitionCount} · candidates=${candidateCount}`;
}

function activationShortDigest(value) {
  if (!value) return "none";
  return String(value).slice(0, 12);
}

function activationKeyValueMarkup(items) {
  return `
    <div class="runtime-activation-kv-grid">
      ${items.map((item) => `
        <span>
          <small>${escapeHtml(item.label)}</small>
          <strong>${escapeHtml(item.value ?? "n/a")}</strong>
        </span>
      `).join("")}
    </div>
  `;
}

function activationRouteListMarkup(title, routes, emptyText = "none") {
  const normalized = Array.isArray(routes) ? routes.filter(Boolean) : [];
  const visible = normalized.slice(0, 10);
  const overflow = Math.max(0, normalized.length - visible.length);
  return `
    <div class="runtime-activation-route-list">
      <strong>${escapeHtml(title)}</strong>
      ${visible.length ? visible.map((route) => `<span>${escapeHtml(route)}</span>`).join("") : `<span class="muted">${escapeHtml(emptyText)}</span>`}
      ${overflow ? `<small>+${escapeHtml(overflow)} more</small>` : ""}
    </div>
  `;
}

function activationCompiledGraphDetailMarkup(compiledGraph) {
  if (!compiledGraph || typeof compiledGraph !== "object") {
    return `<div class="runtime-activation-detail-note warn">No compiled graph summary returned by backend.</div>`;
  }
  const transitions = compiledGraph.transitions || {};
  const candidates = compiledGraph.transition_candidates || {};
  const logicalEdges = Array.isArray(compiledGraph.logical_edges) ? compiledGraph.logical_edges : [];
  const executableEdges = Array.isArray(compiledGraph.executable_edges) ? compiledGraph.executable_edges : [];
  const candidateRoutes = Object.entries(candidates).flatMap(([stage, items]) => (
    Array.isArray(items)
      ? items.map((item) => `${stage} -- ${item.condition || "candidate"} -> ${item.next_stage || item.target || "?"}`)
      : []
  ));
  const defaultRoutes = Object.entries(transitions).map(([stage, target]) => `${stage} -> ${target}`);
  const dispatchRoutes = Object.entries(compiledGraph.stage_dispatch || {}).map(([stage, node]) => `${stage} => ${node}`);
  return `
    ${activationKeyValueMarkup([
      { label: "graph", value: compiledGraph.graph_id || "n/a" },
      { label: "entry", value: compiledGraph.entry_node || "n/a" },
      { label: "nodes", value: compiledGraph.node_count ?? "n/a" },
      { label: "runtime edges", value: compiledGraph.edge_count ?? executableEdges.length },
      { label: "logical edges", value: compiledGraph.logical_edge_count ?? logicalEdges.length },
      { label: "finish", value: Array.isArray(compiledGraph.finish_nodes) ? compiledGraph.finish_nodes.join(", ") : "n/a" },
    ])}
    ${activationRouteListMarkup("Default Runtime Routes", defaultRoutes, "no default transitions")}
    ${activationRouteListMarkup("Conditional Candidate Routes", candidateRoutes, "no conditional candidate routes")}
    ${activationRouteListMarkup("Stage Dispatch", dispatchRoutes, "no stage dispatch mapping")}
  `;
}

function dryRunEvidenceText(evidence) {
  const sequence = Array.isArray(evidence?.sequence) ? evidence.sequence : [];
  const record = evidence?.dry_run_record || {};
  const route = sequence.slice(0, 10).map((item) => item.stage).filter(Boolean).join(" -> ") || "no sequence";
  const gate = record.live_gate_recorded === false ? "draft only" : record.digest ? "active gate recorded" : "not recorded";
  return `${sequence.length} step(s) · ${gate} · ${route}`;
}

function activationDryRunDetailMarkup(evidence) {
  const sequence = Array.isArray(evidence?.sequence) ? evidence.sequence : [];
  const record = evidence?.dry_run_record || {};
  const mode = evidence?.draft === true || record.draft === true || record.live_gate_recorded === false ? "draft payload" : "active config";
  const gate = record.live_gate_recorded === false ? "draft only, not a live gate" : record.digest ? "active live gate recorded" : "not recorded";
  const rows = sequence.slice(0, 14).map((item) => `
    <tr>
      <td>${escapeHtml(item.step ?? "-")}</td>
      <td>${escapeHtml(item.stage || "-")}</td>
      <td>${escapeHtml(item.next_stage || "-")}</td>
      <td>${escapeHtml(item.node_id || "-")}</td>
      <td>${escapeHtml(item.effective_handler || item.graph_handler || "-")}</td>
    </tr>
  `).join("");
  return `
    ${activationKeyValueMarkup([
      { label: "payload", value: mode },
      { label: "gate", value: gate },
      { label: "steps", value: record.step_count ?? sequence.length },
      { label: "start", value: record.start_stage || sequence[0]?.stage || "n/a" },
      { label: "digest", value: activationShortDigest(record.digest) },
      { label: "time", value: record.dry_run_at || evidence?.timestamp || "n/a" },
    ])}
    <div class="runtime-activation-table-wrap">
      <table class="runtime-activation-table">
        <thead><tr><th>#</th><th>stage</th><th>next</th><th>node</th><th>handler</th></tr></thead>
        <tbody>${rows || `<tr><td colspan="5">No dry-run sequence returned.</td></tr>`}</tbody>
      </table>
    </div>
    ${sequence.length > 14 ? `<small class="runtime-activation-overflow">${escapeHtml(sequence.length - 14)} additional step(s) hidden in checklist; use Dry Run output for the full trace.</small>` : ""}
  `;
}

function activationValidationDetailMarkup(validation) {
  if (!validation) return "";
  if (validation.ok) {
    return `
      <div class="runtime-activation-detail-note ok">Draft schema, handler allowlist, module references, and compile check passed.</div>
      ${activationCompiledGraphDetailMarkup(validation.compiled_graph)}
    `;
  }
  const errors = Array.isArray(validation.errors) ? validation.errors : [];
  return `
    <div class="runtime-activation-detail-note error">Validation failed. Fix these before compile/run.</div>
    ${activationRouteListMarkup("Validation Errors", errors, "no explicit error returned")}
  `;
}

function activationSaveDetailMarkup(save) {
  const version = save?.version || {};
  return `
    ${activationKeyValueMarkup([
      { label: "version", value: save?.version_id || version.version_id || save?.detail || "n/a" },
      { label: "activated", value: save?.activated === false ? "no" : "yes" },
      { label: "author", value: version.author || "runtime_ide" },
      { label: "saved", value: version.created_at || save?.timestamp || "n/a" },
    ])}
    ${activationCompiledGraphDetailMarkup(save?.compiled_graph)}
  `;
}

function activationEvidenceDetailsMarkup() {
  const rows = [];
  const validation = activationEvidence.validation;
  if (validation) {
    rows.push({
      title: "Validation Evidence",
      status: validation.ok ? "ok" : "error",
      summary: validation.ok ? "Draft config passed schema, handler, module, and compile checks." : (validation.errors || []).join("; ") || "validation failed",
      body: activationValidationDetailMarkup(validation),
    });
  }
  const compile = activationEvidence.compile;
  if (compile) {
    rows.push({
      title: "Compile Evidence",
      status: compile.ok ? "ok" : "error",
      summary: compiledGraphEvidenceText(compile.compiled_graph),
      body: activationCompiledGraphDetailMarkup(compile.compiled_graph),
    });
  }
  const dryRun = activationEvidence.dry_run;
  if (dryRun) {
    rows.push({
      title: "Dry-run Evidence",
      status: dryRun.ok ? "ok" : "error",
      summary: dryRunEvidenceText(dryRun),
      body: activationDryRunDetailMarkup(dryRun),
    });
  }
  const save = activationEvidence.save;
  if (save) {
    rows.push({
      title: "Version Activation Evidence",
      status: save.ok ? "ok" : "error",
      summary: `${save.version_id || save.detail || "versioned"}${save.activated === false ? " · draft only" : " · active config updated"}`,
      body: activationSaveDetailMarkup(save),
    });
  }
  if (!rows.length) return `<div class="runtime-activation-evidence empty">No validation, compile, dry-run, or save evidence yet.</div>`;
  return `
    <div class="runtime-activation-evidence">
      ${rows.map((row) => `
        <details class="runtime-activation-evidence-row ${escapeHtml(row.status)}" open>
          <summary>
            <strong>${escapeHtml(row.title)}</strong>
            <span>${escapeHtml(row.summary)}</span>
          </summary>
          <div class="runtime-activation-evidence-body">${row.body}</div>
        </details>
      `).join("")}
    </div>
  `;
}

function setActivationEvidence(key, payload = {}) {
  activationEvidence[key] = { ...payload, timestamp: new Date().toLocaleTimeString() };
  if (["validation", "compile", "dry_run", "save"].includes(key)) {
    activationEvidence.dirty = false;
    activationEvidence.reason = "checked";
  }
  renderActivationChecklist();
  renderRuntimeReadinessPanel();
}

function markActivationDirty(reason = "draft changed") {
  activationEvidence = { validation: null, compile: null, dry_run: null, save: null, dirty: true, reason };
  renderActivationChecklist();
  renderRuntimeReadinessPanel();
}

function modulePayloadFingerprint(payload) {
  return JSON.stringify(stableConfigValue(normalizedModulePayload(payload)));
}

function moduleEvidenceRecord(moduleId) {
  const key = String(moduleId || activeModuleId || "module");
  if (!modulePreflightEvidence.has(key)) {
    modulePreflightEvidence.set(key, { validation: null, dry_run: null, save: null, dirty: false, reason: "not checked" });
  }
  return modulePreflightEvidence.get(key);
}

function setModulePreflightEvidence(moduleId, key, payload = {}) {
  const record = moduleEvidenceRecord(moduleId);
  record[key] = { ...payload, timestamp: new Date().toLocaleTimeString() };
  if (["validation", "dry_run", "save"].includes(key)) {
    record.dirty = false;
    record.reason = "checked";
  }
  renderActivationChecklist();
  renderRuntimeReadinessPanel();
}

function markModulePreflightDirty(moduleId = activeModuleId, reason = "module draft changed") {
  const record = moduleEvidenceRecord(moduleId);
  record.validation = null;
  record.dry_run = null;
  record.save = null;
  record.dirty = true;
  record.reason = reason;
  renderActivationChecklist();
  renderRuntimeReadinessPanel();
}

function moduleSavePreflightStatus(moduleId, payload) {
  const record = moduleEvidenceRecord(moduleId);
  const fingerprint = modulePayloadFingerprint(payload);
  const validationOk = Boolean(record.validation?.ok && record.validation?.fingerprint === fingerprint);
  const dryRunOk = Boolean(record.dry_run?.ok && record.dry_run?.fingerprint === fingerprint);
  return { ok: validationOk && dryRunOk, validationOk, dryRunOk, dirty: Boolean(record.dirty), reason: record.reason || "not checked", fingerprint, record };
}

function moduleSavePreflightBlockedMarkup(moduleId, status) {
  const rows = [
    { label: "Validate module draft", ok: status.validationOk },
    { label: "Dry-run module draft", ok: status.dryRunOk },
  ];
  return `
    <div class="runtime-module-evidence-card error">
      <div class="runtime-module-evidence-head">
        <strong>Module save blocked</strong>
        <small>${escapeHtml(moduleId || "module")} · validate and dry-run this exact draft before saving</small>
      </div>
      <div class="runtime-module-save-gate-list">
        ${rows.map((row) => `<span class="${row.ok ? "ok" : "warn"}">${escapeHtml(row.ok ? "ok" : "missing")} · ${escapeHtml(row.label)}</span>`).join("")}
      </div>
      <p>Current draft evidence is ${escapeHtml(status.reason || "not checked")}. Run Validate and Dry Run from this module tab, then save the module version.</p>
    </div>
  `;
}

function moduleActivationEvidenceDetailsMarkup(moduleId, preflight) {
  const record = preflight.record || {};
  const rows = [];
  if (record.validation) {
    rows.push({
      title: "Module Validation Evidence",
      status: preflight.validationOk ? "ok" : record.validation.ok === false ? "error" : "warn",
      summary: preflight.validationOk ? "Current module draft passed schema and allowlist checks." : "Validation evidence does not match the current draft.",
      body: moduleValidationResultMarkup({ ok: Boolean(record.validation.ok), errors: record.validation.errors || [] }, moduleId),
    });
  }
  if (record.dry_run) {
    rows.push({
      title: "Module Dry-run Evidence",
      status: preflight.dryRunOk ? "ok" : record.dry_run.ok === false ? "error" : "warn",
      summary: preflight.dryRunOk ? record.dry_run.detail || "current draft dry-run passed" : "Dry-run evidence does not match the current draft.",
      body: moduleDryRunResultMarkup({ ok: Boolean(record.dry_run.ok), sequence: record.dry_run.sequence || [], summary: record.dry_run.summary || {} }, moduleId),
    });
  }
  if (record.save) {
    rows.push({
      title: "Module Save Evidence",
      status: record.save.ok && record.save.fingerprint === preflight.fingerprint ? "ok" : "warn",
      summary: record.save.detail || record.save.version_id || "module version saved",
      body: activationKeyValueMarkup([
        { label: "module", value: moduleId },
        { label: "version", value: record.save.version_id || record.save.detail || "n/a" },
        { label: "fingerprint", value: activationShortDigest(record.save.fingerprint || "") },
        { label: "time", value: record.save.timestamp || "n/a" },
      ]),
    });
  }
  if (!rows.length) return `<div class="runtime-activation-evidence empty">No module validation, dry-run, or save evidence yet.</div>`;
  return `
    <div class="runtime-activation-evidence runtime-module-activation-evidence">
      ${rows.map((row) => `
        <details class="runtime-activation-evidence-row ${escapeHtml(row.status)}" open>
          <summary>
            <strong>${escapeHtml(row.title)}</strong>
            <span>${escapeHtml(row.summary)}</span>
          </summary>
          <div class="runtime-activation-evidence-body">${row.body}</div>
        </details>
      `).join("")}
    </div>
  `;
}

function renderModuleActivationChecklist(graph) {
  const payload = modulePayloadForGraphDraft(graph);
  const module = payload.module || {};
  const moduleId = module.id || graph?.metadata?.module_id || activeModuleId || "module";
  const preflight = moduleSavePreflightStatus(moduleId, payload);
  const record = preflight.record || {};
  const saveOk = Boolean(record.save?.ok && record.save?.fingerprint === preflight.fingerprint);
  const checks = [
    { label: "Validate Module Draft", detail: "schema + handler/tool allowlist", status: preflight.validationOk ? "ok" : record.validation?.ok === false ? "error" : preflight.dirty ? "warn" : "idle", summary: preflight.validationOk ? "current draft validated" : activationEvidenceSummary(record.validation) },
    { label: "Dry-run Module Draft", detail: "pre/internal step sequence, no hardware", status: preflight.dryRunOk ? "ok" : record.dry_run?.ok === false ? "error" : preflight.dirty ? "warn" : "idle", summary: preflight.dryRunOk ? record.dry_run?.detail || "current draft dry-run passed" : activationEvidenceSummary(record.dry_run) },
    { label: "Save Module Version", detail: "blocked until validate + dry-run match", status: saveOk ? "ok" : preflight.ok ? "warn" : "idle", summary: saveOk ? record.save?.detail || "saved" : preflight.ok ? "ready to save" : "blocked" },
  ];
  const allReady = preflight.ok;
  if (activationOverallBadge) {
    activationOverallBadge.textContent = saveOk ? "saved" : allReady ? "ready to save" : preflight.dirty ? "draft changed" : "pending";
    activationOverallBadge.className = `badge ${saveOk || allReady ? "ok" : preflight.dirty ? "warn" : "idle"}`;
  }
  activationChecklistOutput.innerHTML = `
    <div class="runtime-activation-context">
      <span><strong>${escapeHtml(moduleId)}</strong><small>${escapeHtml(module.label || "Module draft")}</small></span>
      <span><strong>${escapeHtml(checks.filter((item) => item.status === "ok").length)}/${escapeHtml(checks.length)}</strong><small>module gates</small></span>
      <span><strong>${escapeHtml(preflight.reason || "pending")}</strong><small>check state</small></span>
    </div>
    <div class="runtime-activation-detail-note ${preflight.ok ? "ok" : "warn"}">${escapeHtml(preflight.ok ? "This module draft has matching validation and dry-run evidence." : "Validate and dry-run this exact module draft before saving a module version.")}</div>
    <div class="runtime-activation-steps runtime-module-activation-steps">
      ${checks.map((item) => `
        <div class="runtime-activation-step ${escapeHtml(item.status)}">
          <strong>${escapeHtml(item.label)}</strong>
          <span>${escapeHtml(item.detail)}</span>
          <small>${escapeHtml(item.summary || "pending")}</small>
        </div>
      `).join("")}
    </div>
    ${moduleActivationEvidenceDetailsMarkup(moduleId, preflight)}
  `;
  renderLivePreflight();
}


function livePreflightStatus(graph = null, mode = runModeSelect?.value || "test") {
  const draft = graph || activeGraph || (() => { try { return parseGraphEditor(); } catch { return {}; } })();
  const graphId = draft?.id || graphIdForRunLauncher();
  const normalizedMode = mode || "test";
  const liveMode = normalizedMode === "live";
  const tab = activeGraphTab();
  const diff = activeDraftRouteDiff(draft);
  const configDiff = activeDraftConfigDiff(draft);
  const draftClean = !tab?.dirty && !diff.changed && !configDiff.changed && !activationEvidence.dirty;
  const gateRecord = liveGateSnapshot?.dry_run_record || {};
  const gateForGraph = liveGateSnapshot?.graph_id === graphId;
  const gateOk = Boolean(gateForGraph && liveGateSnapshot?.gate_ok && gateRecord.digest && gateRecord.live_gate_recorded !== false);
  const confirmed = Boolean(runLiveConfirmInput?.checked);
  const moduleTab = draft?.metadata?.ide_tab_kind === "module";
  const issues = [];
  if (tab?.agentReview) issues.push("The agent design is a separate local draft.");
  if (typeof latestStateSnapshot?.is_running !== "boolean") issues.push("Refresh runtime status before starting.");
  if (tab?.kind !== "main" && !moduleTab) issues.push("Select Main System to run.");
  if (tab?.kind === "main" && (!tab.graphDigest || !tab.moduleDigests)) issues.push("Reload the active graph to verify its revision.");
  if (latestStateSnapshot?.is_running) issues.push("A run is already active.");
  if (moduleTab) issues.push("Run is only available from the Main System graph tab.");
  if (!draftClean) issues.push("Unsaved draft route/config changes are present. Validate and Save & Apply first.");
  if (liveMode && !gateOk) issues.push("Active dry-run gate is missing or stale. Click Record Active Dry-run Gate.");
  if (liveMode && !confirmed) issues.push("Live device execution confirmation is unchecked.");
  return {
    ready: issues.length === 0,
    graphId,
    mode: normalizedMode,
    liveMode,
    draftClean,
    gateOk,
    confirmed,
    moduleTab,
    issues,
    diff,
    configDiff,
    gateRecord,
    checking: Boolean(liveGateSnapshot?.checking),
  };
}

function runPreflightTargetStripMarkup(status = livePreflightStatus()) {
  const digest = activationShortDigest(status.gateRecord?.digest);
  const targetState = status.moduleTab
    ? "Module tab selected"
    : status.draftClean
      ? status.mode === "replay" ? "Last runtime trace" : "Saved active graph"
      : "Unsaved editor draft present";
  const gateState = status.gateOk
    ? `gate ${digest}`
    : status.checking
      ? "gate checking"
      : "gate missing/stale";
  return `
    <div class="runtime-run-target-strip ${status.ready ? "ok" : "warn"}">
      <span><strong>Execution Target</strong><em>${escapeHtml(targetState)}</em></span>
      <span><strong>Graph</strong><em>${escapeHtml(status.graphId || "graph")}</em></span>
      <span><strong>Mode</strong><em>${escapeHtml(status.mode || "test")}</em></span>
      <span><strong>Live Gate</strong><em>${escapeHtml(status.liveMode ? gateState : "not required")}</em></span>
    </div>
  `;
}

function runTargetSummaryMarkup(status = livePreflightStatus()) {
  const modeLabel = status.liveMode ? "live" : status.mode || "test";
  const loaded = graphTabs.find(tab => tab.kind === "main")?.graphDigest;
  const pinned = latestStateSnapshot?.run_graph?.graph_hash;
  const targetLabel = status.moduleTab
    ? "Module tab cannot launch runs"
    : status.draftClean
      ? status.mode === "replay" ? "Last runtime trace" : "Saved active graph"
      : "Blocked by unsaved editor draft";
  const requiredAction = status.ready
    ? status.mode === "replay" ? "Replay last trace" : `Run Saved ${modeLabel}`
    : status.moduleTab
      ? "Return to Main System tab"
      : !status.draftClean
        ? "Save & Apply or discard draft changes"
        : status.liveMode && !status.gateOk
          ? "Record Active Dry-run Gate"
          : status.liveMode && !status.confirmed
            ? "Confirm live device execution"
            : "Resolve run preflight issues";
  const issueText = status.issues.length ? status.issues.join("; ")
    : status.mode === "replay" ? "Checks the last completed runtime trace at launch. To open a recorded session, use Replay on the main page."
    : "Ready. This will execute the saved active graph config, not the editor draft.";
  return `
    <div class="runtime-run-target-summary-card ${status.ready ? "ok" : "warn"}">
      <div class="runtime-run-target-summary-head">
        <span>
          <strong>Saved active graph execution</strong>
          <small>Run buttons never execute unsaved editor JSON. Save & Apply first when the draft changes.</small>
        </span>
        <em>${escapeHtml(status.ready ? status.mode === "replay" ? "config ready" : "ready" : "blocked")}</em>
      </div>
      <div class="runtime-run-target-summary-grid">
        <span><small>Execution Target</small><strong>${escapeHtml(targetLabel)}</strong></span>
        <span><small>Graph</small><strong>${escapeHtml(status.graphId || "graph")}</strong></span>
        <span><small>Loaded revision</small><strong>${escapeHtml(loaded?.slice(0, 10) || "Unknown")}</strong></span>
        <span><small>${latestStateSnapshot?.is_running ? "Running" : "Last run"} revision</small><strong>${escapeHtml(pinned?.slice(0, 10) || "Not recorded")}</strong></span>
        <span><small>Selected Mode</small><strong>${escapeHtml(modeLabel)}</strong></span>
        <span><small>Required Action</small><strong>${escapeHtml(requiredAction)}</strong></span>
      </div>
      <p>${escapeHtml(issueText)}</p>
    </div>
  `;
}

function livePreflightMarkup(status = livePreflightStatus()) {
  const gateTime = status.gateRecord?.dry_run_at || "not recorded";
  const digest = activationShortDigest(status.gateRecord?.digest);
  const draftDetail = status.moduleTab
    ? "module tab"
    : status.draftClean
      ? "active config clean"
      : status.diff?.changed
        ? routeDiffSummaryText(status.diff)
        : configDiffSummaryText(status.configDiff);
  const items = [
    { label: "Mode", ok: true, detail: status.mode || "test" },
    { label: "Draft", ok: status.draftClean && !status.moduleTab, detail: draftDetail },
  ];
  if (status.liveMode) {
    items.push(
      { label: "Dry-run Gate", ok: status.gateOk, detail: status.gateOk ? `${digest} · ${gateTime}` : (status.checking ? "checking" : "missing/stale") },
      { label: "Live Confirm", ok: status.confirmed, detail: status.confirmed ? "operator confirmed" : "unchecked" },
    );
  }
  return `
    <div class="runtime-live-preflight-card ${status.ready ? "ok" : "warn"}">
      <div class="runtime-live-preflight-head">
        <strong>${escapeHtml(status.ready ? status.mode === "replay" ? "Trace checked at launch" : "Run preflight ready" : "Run preflight blocked")}</strong>
        <span>${escapeHtml(status.graphId || "graph")}</span>
      </div>
      ${runPreflightTargetStripMarkup(status)}
      <div class="runtime-live-preflight-items ${status.liveMode ? "live" : "standard"}">
        ${items.map((item) => `
          <span class="${item.ok ? "ok" : "warn"}">
            <strong>${escapeHtml(item.ok ? "OK" : "BLOCK")}</strong>
            <small>${escapeHtml(item.label)}</small>
            <em>${escapeHtml(item.detail)}</em>
          </span>
        `).join("")}
      </div>
      ${status.issues.length ? `<ul>${status.issues.map((issue) => `<li>${escapeHtml(issue)}</li>`).join("")}</ul>` : `<p>${escapeHtml(status.mode === "replay" ? "Replays the last completed runtime trace, not a recording selected on the main page." : status.liveMode ? "Live run will execute the saved active graph config after the recorded active dry-run gate." : "Run will execute the saved active graph config, not unsaved editor drafts.")}</p>`}
    </div>
  `;
}

function syncRunLauncherControls() {
  const selectedMode = runModeSelect?.value || "test";
  const selectedStatus = livePreflightStatus(null, selectedMode);
  const liveStatus = livePreflightStatus(null, "live");
  if (runLauncherBadge) {
    const label = selectedStatus.ready ? selectedMode === "replay" ? "config ready" : "ready" : "blocked";
    runLauncherBadge.textContent = selectedMode === "live" ? `live ${label}` : label;
    runLauncherBadge.className = `badge ${selectedStatus.ready ? "ok" : "warn"}`;
  }
  if (runTestBtn) {
    runTestBtn.hidden = selectedMode === "live";
    runTestBtn.disabled = launchPending || runTestBtn.hidden || !selectedStatus.ready;
    runTestBtn.textContent = ({test:"Run Saved Test", replay:"Replay last trace", "fault-injection":"Run Fault Injection"})[selectedMode] || "Run";
    runTestBtn.title = selectedStatus.issues.join("; ");
  }
  for (const field of [runFaultInput, runFaultStageInput]) {
    if (field) field.parentElement.hidden = selectedMode !== "fault-injection";
  }
  if (runLiveConfirmInput) runLiveConfirmInput.parentElement.hidden = selectedMode !== "live";
  if (runLiveBtn) {
    runLiveBtn.hidden = selectedMode !== "live";
    runLiveBtn.disabled = launchPending || runLiveBtn.hidden || !liveStatus.ready;
    runLiveBtn.title = liveStatus.ready ? "Run saved active graph in live mode." : liveStatus.issues.join("; ");
  }
  if (recordLiveGateBtn) {
    const canRecordGate = !activeGraphTab()?.agentReview && !selectedStatus.moduleTab && selectedStatus.draftClean;
    recordLiveGateBtn.disabled = !canRecordGate;
    recordLiveGateBtn.title = canRecordGate ? "Record active-config dry-run gate." : "Save or discard editor draft changes before recording an active gate.";
  }
}

function renderLivePreflight(mode = runModeSelect?.value || "test") {
  const status = livePreflightStatus(null, mode);
  if (runTargetSummaryOutput) runTargetSummaryOutput.innerHTML = runTargetSummaryMarkup(status);
  if (livePreflightOutput) livePreflightOutput.innerHTML = livePreflightMarkup(status);
  syncRunLauncherControls();
  renderDraftSafetyStrip();
}

async function loadGraphDryRunGate(graphId = graphIdForRunLauncher()) {
  if (!graphId) return;
  liveGateSnapshot = { graph_id: graphId, gate_ok: false, has_record: false, dry_run_record: {}, checking: true };
  renderLivePreflight();
  try {
    const result = await requestJson(`/api/graphs/${graphId}/dry-run-gate`);
    liveGateSnapshot = {
      graph_id: result.graph_id || graphId,
      gate_ok: Boolean(result.gate_ok),
      has_record: Boolean(result.has_record),
      dry_run_record: result.dry_run_record || {},
      checking: false,
    };
  } catch (err) {
    liveGateSnapshot = { graph_id: graphId, gate_ok: false, has_record: false, dry_run_record: {}, checking: false, error: String(err?.message || err) };
  }
  renderLivePreflight();
}

function setRunLauncherStatus(kind, label, detail = "") {
  if (runLaunchOutput) {
    runLaunchOutput.innerHTML = detail || `<div class="runtime-run-message ${escapeHtml(kind)}">${escapeHtml(label)}</div>`;
  }
  syncRunLauncherControls();
}

function runLauncherPayload() {
  const mode = runModeSelect?.value || "test";
  const tab = activeGraphTab();
  const backend = runBackendSelect?.value || "";
  const goal = runGoalInput?.value?.trim() || undefined;
  const fault = runFaultInput?.value?.trim() || "none";
  const fault_stage = runFaultStageInput?.value?.trim() || "";
  return {
    mode,
    ...(goal ? { goal } : {}),
    ...(backend ? { backend } : {}),
    ...(mode === "fault-injection" ? { fault, fault_stage } : {}),
    expected_graph_digest: tab?.graphDigest,
    expected_module_digests: tab?.moduleDigests,
  };
}

function graphIdForRunLauncher() {
  const graph = parseGraphEditor();
  return graph.id || activeGraph?.id || graphSelect?.value || "atr_closed_loop";
}

function launchRejection(result, fallback) {
  const reason = result?.run?.message || result?.errors?.[0];
  if (typeof reason !== "string" || /<[^>]*>|traceback|exception|error: |\bBearer\b/i.test(reason)) return fallback;
  return operator.actionError({ok:true}, {ok:false, message:reason});
}

function runStartResultMarkup(result, mode) {
  const dryRunRecord = result.dry_run_record || {};
  const run = result.run || {};
  return `
    <div class="runtime-run-result ${escapeHtml(result.ok ? "ok" : "warn")}">
      <strong>${escapeHtml(mode)} run ${escapeHtml(result.ok ? "started" : "failed")}</strong>
      <span>graph=${escapeHtml(result.graph_id || graphIdForRunLauncher())}</span>
      <span>run_id=${escapeHtml(run.run_id || run.id || "not reported")}</span>
      <small>dry_run_gate=${escapeHtml(dryRunRecord.dry_run_at || "not required/none")}</small>
    </div>
  `;
}

async function recordActiveDryRunGate() {
  const tab = activeGraphTab();
  if (tab?.agentReview) return;
  const graphId = graphIdForRunLauncher();
  setRunLauncherStatus("warn", "recording", "<div>Running active-config dry-run gate...</div>");
  const result = await requestJson(`/api/graphs/${graphId}/dry-run`, {
    method: "POST",
    body: JSON.stringify({ start_stage: "idle", max_steps: 24,
      expected_graph_digest: tab?.graphDigest, expected_module_digests: tab?.moduleDigests }),
  });
  const record = result.dry_run_record || {};
  liveGateSnapshot = {
    graph_id: graphId,
    gate_ok: Boolean(result.ok && record.digest && record.live_gate_recorded !== false),
    has_record: Boolean(record.digest),
    dry_run_record: record,
    checking: false,
  };
  renderLivePreflight(runModeSelect?.value || "test");
  setRunLauncherStatus(result.ok ? "ok" : "warn", result.ok ? "gate recorded" : "gate failed", `
    <div class="runtime-run-result ${escapeHtml(result.ok ? "ok" : "warn")}">
      <strong>Active dry-run gate ${escapeHtml(result.ok ? "recorded" : "failed")}</strong>
      <span>graph=${escapeHtml(graphId)}</span>
      <span>steps=${escapeHtml(record.step_count ?? (result.sequence || []).length)}</span>
      <small>${escapeHtml(record.dry_run_at || "no dry-run timestamp")}</small>
    </div>
  `);
  await loadRunContext().catch(() => undefined);
}

async function startRuntimeGraphFromIde() {
  if (launchPending || isAuthoredReviewTab()) return;
  const graphId = graphIdForRunLauncher();
  const payload = runLauncherPayload();
  const preflight = livePreflightStatus(null, payload.mode);
  renderLivePreflight(payload.mode);
  if (!preflight.ready) {
    setRunLauncherStatus("warn", "run blocked", livePreflightMarkup(preflight));
    log(`${payload.mode} run blocked: ${preflight.issues.join("; ")}`, "warn");
    return;
  }
  launchPending = true;
  setRunLauncherStatus("warn", "starting", `<div>Starting ${escapeHtml(payload.mode)} run for ${escapeHtml(graphId)}...</div>`);
  try {
    const {result,error} = await operator.submit(() => fetch(`/api/graphs/${encodeURIComponent(graphId)}/run`, {
      method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(payload),
      signal: AbortSignal.timeout(60000),
    }));
    if (error) {
      const reason = launchRejection(result, error);
      setRunLauncherStatus("warn", "run not confirmed", `<div role="alert">${escapeHtml(reason)} Review the launcher before retrying.</div>`);
      log(reason, "error");
    } else {
      setRunLauncherStatus("ok", "run started", runStartResultMarkup(result, payload.mode));
    }
    await loadRunContext().catch(() => log("Refresh runtime status before retrying.", "warn"));
  } finally {
    launchPending = false;
    syncRunLauncherControls();
  }
}

function renderActivationChecklist() {
  if (!activationChecklistOutput) return;
  const graph = (() => { try { return parseGraphEditor(); } catch { return activeGraph || {}; } })();
  renderDraftSafetyStrip(graph);
  if (isAuthoredReviewTab()) {
    activationChecklistOutput.textContent = "Live review · execution disabled";
    if (activationOverallBadge) {
      activationOverallBadge.textContent = "review";
      activationOverallBadge.className = "badge idle";
    }
    renderLivePreflight();
    return;
  }
  if (graph?.metadata?.ide_tab_kind === "module") {
    renderModuleActivationChecklist(graph);
    return;
  }
  const checks = [
    { key: "validation", label: "Validate Draft", detail: "schema + handler allowlist + compile check" },
    { key: "compile", label: "Compile Evidence", detail: "compiled graph summary available" },
    { key: "dry_run", label: "Dry-run Simulation", detail: "uses current editor draft payload" },
    { key: "save", label: "Saved Version", detail: "versioned config activation step" },
  ];
  const statuses = checks.map((item) => {
    const evidence = activationEvidence[item.key];
    if (evidence?.ok) return "ok";
    if (evidence?.ok === false) return "error";
    return activationEvidence.dirty ? "warn" : "idle";
  });
  const allReady = statuses.slice(0, 3).every((status) => status === "ok");
  if (activationOverallBadge) {
    activationOverallBadge.textContent = allReady ? "ready to save" : activationEvidence.dirty ? "draft changed" : "pending";
    activationOverallBadge.className = `badge ${allReady ? "ok" : activationEvidence.dirty ? "warn" : "idle"}`;
  }
  activationChecklistOutput.innerHTML = `
    <div class="runtime-activation-context">
      <span><strong>${escapeHtml(graph.id || "graph")}</strong><small>${escapeHtml(graph.name || "Runtime graph draft")}</small></span>
      <span><strong>${escapeHtml(graph.version || "draft")}</strong><small>config version</small></span>
      <span><strong>${escapeHtml(activationEvidence.reason || "pending")}</strong><small>check state</small></span>
    </div>
    ${routeDiffMarkup(activeDraftRouteDiff(graph))}
    ${configDiffMarkup(activeDraftConfigDiff(graph))}
    <div class="runtime-activation-steps">
      ${checks.map((item, index) => {
        const status = statuses[index];
        const evidence = activationEvidence[item.key];
        return `
          <div class="runtime-activation-step ${escapeHtml(status)}">
            <strong>${escapeHtml(item.label)}</strong>
            <span>${escapeHtml(item.detail)}</span>
            <small>${escapeHtml(activationEvidenceSummary(evidence))}</small>
          </div>
        `;
      }).join("")}
    </div>
    ${activationEvidenceDetailsMarkup()}
  `;
  renderLivePreflight();
}

function lastEventOfType(type) {
  return recentRuntimeEvents.find((event) => (event.type || event.event_type) === type) || null;
}

function latestEvaluation() {
  const evaluations = Array.isArray(latestStateSnapshot?.state?.experiment_evaluations) ? latestStateSnapshot.state.experiment_evaluations : [];
  return evaluations.length ? evaluations[evaluations.length - 1] : {};
}

function latestAnalysisPayload() {
  const stateAnalysis = latestStateSnapshot?.state?.latest_analysis;
  if (stateAnalysis && Object.keys(stateAnalysis).length) return stateAnalysis;
  const evaluation = latestEvaluation();
  return evaluation.analysis || evaluation.result || evaluation || {};
}

function metricCard(label, value, detail = "", level = "info") {
  return `
    <div class="runtime-metric-card ${escapeHtml(level)}">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value)}</strong>
      <small>${escapeHtml(detail)}</small>
    </div>
  `;
}

function systemResources(snapshot = latestStateSnapshot) {
  const resources = snapshot?.system_resources || snapshot?.runtime?.system_resources || {};
  return resources && typeof resources === "object" ? resources : {};
}

function resourceMetricLevel(status) {
  const clean = String(status || "unknown").toLowerCase();
  if (["ready", "ok", "active", "running"].includes(clean)) return "ok";
  if (["warn", "warning", "blocked", "pending"].includes(clean)) return "warn";
  if (["error", "failed", "offline", "stopped"].includes(clean)) return "error";
  return "idle";
}

function isFiniteMetricValue(value) {
  return value !== undefined && value !== null && value !== "" && Number.isFinite(Number(value));
}

function formatResourcePercent(value) {
  const number = Number(value);
  return isFiniteMetricValue(value) ? `${number.toFixed(1)}%` : "n/a";
}

function formatGb(value) {
  const number = Number(value);
  return isFiniteMetricValue(value) ? `${number.toFixed(1)} GB` : "n/a";
}

function formatRamDetail(ram = {}) {
  if (!ram || typeof ram !== "object") return "RAM metrics unavailable";
  if (isFiniteMetricValue(ram.used_gb) && isFiniteMetricValue(ram.total_gb)) {
    return `${formatGb(ram.used_gb)} / ${formatGb(ram.total_gb)} used`;
  }
  return ram.message || "RAM metrics unavailable";
}

function gpuAggregate(resources = systemResources()) {
  const gpu = resources.gpu || {};
  return gpu.aggregate && typeof gpu.aggregate === "object" ? gpu.aggregate : {};
}

function formatGpuDetail(gpu = {}) {
  if (!gpu || typeof gpu !== "object") return "GPU metrics unavailable";
  const aggregate = gpu.aggregate && typeof gpu.aggregate === "object" ? gpu.aggregate : {};
  const util = isFiniteMetricValue(aggregate.utilization_percent) ? ` · util ${Number(aggregate.utilization_percent).toFixed(0)}%` : "";
  if (isFiniteMetricValue(aggregate.memory_used_gb) && isFiniteMetricValue(aggregate.memory_total_gb)) {
    return `${formatGb(aggregate.memory_used_gb)} / ${formatGb(aggregate.memory_total_gb)} VRAM${util}`;
  }
  if (isFiniteMetricValue(aggregate.memory_used_gb)) {
    return `${formatGb(aggregate.memory_used_gb)} process VRAM${util}`;
  }
  return gpu.message || "GPU metrics unavailable";
}

function resourceWarningCount(resources = systemResources()) {
  const ramStatus = String(resources.ram?.status || "").toLowerCase();
  const gpuStatus = String(resources.gpu?.status || "").toLowerCase();
  return [ramStatus, gpuStatus].filter((status) => ["warn", "warning", "error", "failed", "offline"].includes(status)).length;
}

function statusBadgeClass(status) {
  const clean = String(status || "unknown").toLowerCase();
  if (["ready", "ok", "done", "completed", "success", "running", "active"].includes(clean)) return "ok";
  if (["warning", "warn", "blocked", "paused", "pending", "waiting_approval"].includes(clean)) return "warn";
  if (["error", "failed", "failure", "offline", "stopped"].includes(clean)) return "error";
  return "idle";
}

function renderInfraList(snapshot = latestStateSnapshot) {
  if (!infraListOutput) return;
  snapshot = snapshot || { state: {} };
  const state = snapshot.state || {};
  const runtime = snapshot.runtime || state.run_metadata || {};
  const backend = runtime.backend || state.run_metadata?.backend || {};
  const health = state.device_health || {};
  const bridges = Array.isArray(snapshot.runtime_ide_contract?.device_bridges)
    ? snapshot.runtime_ide_contract.device_bridges
    : [];
  const models = runtime.models || state.run_metadata?.models || {};
  const modelLines = Object.entries(models).slice(0, 4).map(([key, value]) => {
    const item = value || {};
    return `<div title="${escapeHtml(item.primary || "n/a")}"><strong>${escapeHtml(key)}</strong></div>`;
  }).join("");
  const bridgeDetail = bridges.map((item) => item.id || item.label).filter(Boolean).join(" · ") || Object.entries(health).map(([k, v]) => `${k}:${v}`).join(" · ") || "n/a";
  infraListOutput.innerHTML = `
    <div class="runtime-infra-item" title="${escapeHtml(backend.label || backend.name || "n/a")}"><strong>Backend</strong></div>
    <div class="runtime-infra-item" title="ToolRegistry / agent context"><strong>MCP Tools</strong></div>
    <div class="runtime-infra-item" title="${escapeHtml(snapshot.logs?.run_dir || "n/a")}"><strong>Memory / Logs</strong></div>
    <button type="button" class="runtime-infra-item runtime-infra-navigation" title="${escapeHtml(bridgeDetail)}" data-open-device-bridges aria-label="Inspect Device Bridge structure"><strong>Device Bridges</strong><small>bridge structure and providers</small></button>
    <button type="button" class="runtime-infra-item runtime-infra-navigation" data-open-package-composition aria-label="Open Package Manager"><strong>Package Manager</strong><small>composition and exchange</small></button>
    <div class="runtime-infra-models">${modelLines}</div>
    ${bridgeActionDescriptorEditor(bridges)}
  `;
}

function bridgeActionDescriptorEditor(bridges = []) {
  const bridgeOptions = bridges.map((bridge) => {
    const id = String(bridge.id || "").trim();
    if (!id) return "";
    return `<option value="${escapeHtml(id)}">${escapeHtml(bridge.label || id)}</option>`;
  }).join("");
  if (!bridgeOptions) {
    return `
      <div class="runtime-bridge-action-editor">
        <strong>Custom Bridge Action</strong>
        <small>No graph-backed bridge contracts are loaded yet.</small>
      </div>
    `;
  }
  return `
    <div class="runtime-bridge-action-editor" data-bridge-action-editor>
      <div class="runtime-bridge-action-head">
        <strong>Custom Bridge Action</strong>
        <small>descriptor_only · saved to graph metadata; hardware remains workspace handoff</small>
      </div>
      <label>Bridge
        <select data-bridge-action-field="bridge_id">${bridgeOptions}</select>
      </label>
      <label>Action ID
        <input data-bridge-action-field="id" value="custom_action" placeholder="run_custom_macro">
      </label>
      <label>Label
        <input data-bridge-action-field="label" value="Custom Action" placeholder="Run custom macro">
      </label>
      <label>Method
        <select data-bridge-action-field="method">
          <option value="GET">GET</option>
          <option value="POST" selected>POST</option>
          <option value="PUT">PUT</option>
          <option value="PATCH">PATCH</option>
          <option value="DELETE">DELETE</option>
        </select>
      </label>
      <label>Endpoint
        <input data-bridge-action-field="endpoint" value="/api/devices/state" placeholder="/api/...">
      </label>
      <label>Tool
        <input data-bridge-action-field="tool" value="" placeholder="registered.tool.name">
      </label>
      <div class="runtime-bridge-action-flags">
        <label><input type="checkbox" data-bridge-action-field="requires_confirmation" checked> confirmation</label>
        <label><input type="checkbox" data-bridge-action-field="read_only"> read-only</label>
      </div>
      <button type="button" class="btn tiny" data-bridge-action-save>Save Descriptor</button>
      <small data-bridge-action-status>Custom POST or confirmation-required actions are shown as workspace handoff, not Live card execution.</small>
    </div>
  `;
}

function bridgeActionFieldValue(field, fallback = "") {
  const root = infraListOutput?.querySelector("[data-bridge-action-editor]");
  const el = root?.querySelector(`[data-bridge-action-field="${field}"]`);
  if (!el) return fallback;
  if (el.type === "checkbox") return Boolean(el.checked);
  return String(el.value || fallback).trim();
}

async function saveBridgeCustomActionDescriptor() {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const root = infraListOutput?.querySelector("[data-bridge-action-editor]");
  const status = root?.querySelector("[data-bridge-action-status]");
  const bridgeId = bridgeActionFieldValue("bridge_id");
  if (!bridgeId) {
    if (status) status.textContent = "Select a bridge before saving.";
    return;
  }
  const action = {
    id: bridgeActionFieldValue("id", "custom_action"),
    label: bridgeActionFieldValue("label", "Custom Action"),
    kind: "api",
    method: bridgeActionFieldValue("method", "POST"),
    endpoint: bridgeActionFieldValue("endpoint", "/api/devices/state"),
    tool: bridgeActionFieldValue("tool", ""),
    requires_confirmation: bridgeActionFieldValue("requires_confirmation", true),
    read_only: bridgeActionFieldValue("read_only", false),
    mode_support: ["test", "live"],
  };
  if (status) status.textContent = "Saving bridge descriptor...";
  const result = await requestJson(`/api/bridges/${bridgeId}/actions`, {
    method: "POST",
    body: JSON.stringify({
      action,
      reason: "runtime_ide_bridge_action_descriptor",
      author: "runtime_ide",
    }),
  });
  if (status) {
    status.textContent = `${result.execution_scope || "descriptor_only"} saved: ${result.action?.id || action.id}`;
  }
  log(`Bridge descriptor saved: ${bridgeId}.${result.action?.id || action.id}`, "ok");
  await loadRunContext({ preserveSelectedEventId: true });
}

function handlerOptions(selected = "") {
  const clean = String(selected || "");
  const values = Array.from(new Set([...availableHandlers, clean].filter(Boolean))).sort();
  return values
    .map((handler) => `<option value="${escapeHtml(handler)}"${handler === clean ? " selected" : ""}>${escapeHtml(handler)}</option>`)
    .join("");
}

function handlerMetadata(handlerId = "") {
  const clean = String(handlerId || "").trim();
  return clean ? availableHandlerMetadata.get(clean) || null : null;
}

function handlerMetadataStatus(handlerId = "") {
  const clean = String(handlerId || "").trim();
  if (!clean) return { kind: "idle", label: "not configured", detail: "No handler id configured.", errors: [] };
  if (!availableHandlers.length) return { kind: "idle", label: "catalog loading", detail: "Handler catalog has not loaded yet.", errors: [] };
  const meta = handlerMetadata(clean);
  if (!meta) return { kind: "error", label: "not allowlisted", detail: `${clean} is not present in /api/handlers.`, errors: [] };
  const errors = Array.isArray(meta.errors) ? meta.errors : [];
  if (errors.length || meta.accepts_runtime_state === false) {
    return { kind: "error", label: "signature invalid", detail: errors[0] || "Handler cannot be called as handler(runtime_state).", errors };
  }
  return { kind: "ok", label: "runtime-callable", detail: meta.signature || "handler(runtime_state)", errors: [] };
}

function handlerSignatureText(handlerId = "") {
  const meta = handlerMetadata(handlerId);
  return meta?.signature || (handlerId ? "metadata unavailable" : "not configured");
}

function handlerOriginText(handlerId = "") {
  const meta = handlerMetadata(handlerId);
  if (!meta) return handlerId ? "metadata unavailable" : "not configured";
  return `${meta.module || "module"}.${meta.qualname || "handler"}`;
}

function handlerStatusPillMarkup(handlerId = "") {
  const status = handlerMetadataStatus(handlerId);
  return `<span class="runtime-node-status-pill ${escapeHtml(status.kind)}">${escapeHtml(status.label)}</span>`;
}

function handlerErrorListMarkup(handlerId = "") {
  const status = handlerMetadataStatus(handlerId);
  if (!status.errors.length) return "";
  return `<ul class="runtime-handler-error-list">${status.errors.map((error) => `<li>${escapeHtml(error)}</li>`).join("")}</ul>`;
}

function moduleTextLines(value) {
  if (Array.isArray(value)) return value.join("\n");
  if (value === undefined || value === null) return "";
  return String(value);
}

function moduleLlm(module) {
  return module.llm && typeof module.llm === "object" && !Array.isArray(module.llm) ? module.llm : {};
}

function modulePrompt(module) {
  if (typeof module.prompt === "string") return { system: module.prompt };
  return module.prompt && typeof module.prompt === "object" && !Array.isArray(module.prompt) ? module.prompt : {};
}

function moduleToolGroups(selectedTools = []) {
  const selected = new Set((Array.isArray(selectedTools) ? selectedTools : []).map((tool) => String(tool || "").trim()).filter(Boolean));
  const known = Array.from(new Set([...availableTools, ...selected].filter(Boolean))).sort();
  const groups = new Map();
  for (const tool of known) {
    const prefix = tool.includes(".") ? tool.split(".")[0] : "custom";
    if (!groups.has(prefix)) groups.set(prefix, []);
    groups.get(prefix).push(tool);
  }
  return { selected, groups };
}

function renderModuleToolPicker(selectedTools = []) {
  const { selected, groups } = moduleToolGroups(selectedTools);
  const customTools = Array.from(selected).filter((tool) => availableTools.length && !availableTools.includes(tool));
  const manualValue = availableTools.length ? customTools.join("\n") : Array.from(selected).join("\n");
  if (!groups.size) {
    return `
      <p class="hint">Unable to load ToolRegistry. Keeping the manual allowlist.</p>
      <textarea id="ide-module-tools" class="runtime-module-small-textarea" spellcheck="false">${escapeHtml(manualValue)}</textarea>
    `;
  }
  return `
    <div class="runtime-module-tool-groups">
      ${Array.from(groups.entries()).map(([group, tools]) => `
        <div class="runtime-module-tool-group">
          <strong>${escapeHtml(group)}</strong>
          <div class="runtime-module-tool-list">
            ${tools.map((tool) => `
              <label class="runtime-module-tool-chip">
                <input type="checkbox" data-module-tool-checkbox value="${escapeHtml(tool)}" ${selected.has(tool) ? "checked" : ""} />
                <span>${escapeHtml(tool)}</span>
              </label>
            `).join("")}
          </div>
        </div>
      `).join("")}
    </div>
    <details class="runtime-module-custom-tools">
      <summary><span>Custom / unregistered tools</span><small>one per line</small></summary>
      <textarea id="ide-module-tools" class="runtime-module-small-textarea" spellcheck="false">${escapeHtml(manualValue)}</textarea>
    </details>
  `;
}

function renderModuleTabs() {
  if (!moduleTabsOutput) return;
  if (!availableModules.length) {
    moduleTabsOutput.innerHTML = `<div class="runtime-module-tab-empty">No modules loaded.</div>`;
    return;
  }
  moduleTabsOutput.innerHTML = availableModules.map((module) => {
    const active = module.id === activeModuleId ? " active" : "";
    return `<button class="runtime-module-tab${active}" type="button" data-module-tab="${escapeHtml(module.id)}">
      ${runtimeNodeIconMarkup(moduleIconName(module))}
      <span class="runtime-module-tab-copy">
        <strong>${escapeHtml(module.label || module.id)}</strong>
        <small>${escapeHtml(module.category || "runtime")} · ${escapeHtml(module.handler || "handler")}</small>
      </span>
    </button>`;
  }).join("");
  moduleTabsOutput.querySelectorAll("[data-module-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      const moduleId = button.getAttribute("data-module-tab") || "";
      if (!moduleId || moduleId === activeModuleId) return;
      moduleSelect.value = moduleId;
      loadModule().catch((err) => log(String(err), "error"));
    });
  });
}

function updateModuleSummary(module) {
  const llm = moduleLlm(module);
  const prompt = modulePrompt(module);
  const retry = module.retry && typeof module.retry === "object" && !Array.isArray(module.retry) ? module.retry : {};
  const safety = module.safety && typeof module.safety === "object" && !Array.isArray(module.safety) ? module.safety : {};
  const preCount = Array.isArray(module.pre_execution) ? module.pre_execution.length : 0;
  const internalCount = Array.isArray(module.internal_graph) ? module.internal_graph.length : 0;
  const toolCount = Array.isArray(module.tools) ? module.tools.length : 0;
  moduleSummary.innerHTML = `
    <div class="runtime-module-agent-head">
      <div class="runtime-module-agent-title">
        ${runtimeNodeIconMarkup(moduleIconName(module))}
        <div>
          <span class="runtime-module-id-pill">${escapeHtml(module.id || activeModuleId || "module")}</span>
          <h3>${escapeHtml(module.label || module.id || "Module")}</h3>
          <p>${escapeHtml(module.handler || "runtime.step_complete")} · ${escapeHtml(module.llm_role || "inherit llm route")}</p>
        </div>
      </div>
      <div class="runtime-module-health-strip">
        <span><strong>${escapeHtml(preCount)}</strong><small>pre</small></span>
        <span><strong>${escapeHtml(module.execution_graph?.nodes?.length ?? internalCount)}</strong><small>${module.execution_graph?'operations':'steps'}</small></span>
        <span><strong>${escapeHtml(toolCount)}</strong><small>tools</small></span>
      </div>
    </div>
    <div class="runtime-module-config-cards">
      <section class="runtime-module-config-card">
        <div class="runtime-module-card-title"><strong>Basic Routing</strong><small>actual runtime handler</small></div>
        <label class="runtime-handler-select-label">Module Handler
          <select id="ide-module-handler-select" class="text-input" ${module.execution_graph?'disabled':''}>${handlerOptions(module.handler || "")}</select>
        </label>
        <label class="runtime-handler-select-label">LLM Role
          <input id="ide-module-llm-role" class="text-input" value="${escapeHtml(module.llm_role || "")}" placeholder="inherit route" />
        </label>
      </section>
      <section class="runtime-module-config-card">
        <div class="runtime-module-card-title"><strong>LLM Runtime</strong><small>backend/model override</small></div>
        <label class="runtime-handler-select-label">Backend
          <select id="ide-module-llm-backend" class="text-input">
            ${["", "openai", "vllm"].map((item) => `<option value="${item}"${item === (llm.backend || "") ? " selected" : ""}>${item || "inherit"}</option>`).join("")}
            ${llm.backend && !["openai", "vllm"].includes(llm.backend) ? `<option value="${escapeHtml(llm.backend)}" selected disabled>Unsupported saved backend: ${escapeHtml(llm.backend)}</option>` : ""}
          </select>
        </label>
        <label class="runtime-handler-select-label">Model
          <input id="ide-module-llm-model" class="text-input" value="${escapeHtml(llm.model || llm.primary || "")}" placeholder="inherit router default" />
        </label>
      </section>
      <section class="runtime-module-config-card">
        <div class="runtime-module-card-title"><strong>Execution Policy</strong><small>retry, timeout, approval</small></div>
        <div class="runtime-module-two-col">
          <label class="runtime-handler-select-label">Timeout seconds
            <input id="ide-module-timeout" class="text-input" type="number" min="0" step="1" value="${escapeHtml(module.timeout_s ?? "")}" />
          </label>
          <label class="runtime-handler-select-label">Retry max attempts
            <input id="ide-module-retry" class="text-input" type="number" min="0" max="10" step="1" value="${escapeHtml(retry.max_attempts ?? "")}" />
          </label>
        </div>
        <div class="runtime-module-checkboxes">
          <label><input id="ide-module-live-validation" type="checkbox" ${safety.live_requires_validation ? "checked" : ""} /> live validation</label>
          <label><input id="ide-module-dry-run-supported" type="checkbox" ${safety.dry_run_supported !== false ? "checked" : ""} /> dry-run</label>
          <label><input id="ide-module-human-approval" type="checkbox" ${safety.requires_human_approval ? "checked" : ""} /> human approval</label>
        </div>
      </section>
      <section class="runtime-module-config-card wide">
        <div class="runtime-module-card-title"><strong>Tool Allowlist</strong><small>checked tools are callable by this module</small></div>
        ${renderModuleToolPicker(module.tools || [])}
      </section>
      <section class="runtime-module-config-card wide prompt-card">
        <div class="runtime-module-card-title"><strong>Prompt Overrides</strong><small>leave empty to inherit defaults</small></div>
        <label class="runtime-handler-select-label">Prompt path
          <input id="ide-module-prompt-path" class="text-input" value="${escapeHtml(prompt.path || "")}" placeholder="docs/... or prompts/..." />
        </label>
        <div class="runtime-module-two-col prompt-columns">
          <label class="runtime-handler-select-label">System prompt override
            <textarea id="ide-module-prompt-system" class="runtime-module-small-textarea" spellcheck="false">${escapeHtml(prompt.system || "")}</textarea>
          </label>
          <label class="runtime-handler-select-label">Developer prompt override
            <textarea id="ide-module-prompt-developer" class="runtime-module-small-textarea" spellcheck="false">${escapeHtml(prompt.developer || "")}</textarea>
          </label>
        </div>
      </section>
    </div>
    <div class="runtime-module-config-footer">
      <button id="ide-module-config-apply-btn" class="btn primary" type="button">Apply Config Draft</button>
      <span id="ide-module-config-status" class="hint">draft ready · pre ${escapeHtml(preCount)} · internal ${escapeHtml(internalCount)}</span>
    </div>
  `;
  const select = document.getElementById("ide-module-handler-select");
  if (select) {
    select.addEventListener("change", () => updateModuleHandler(select.value));
  }
  moduleSummary.querySelectorAll("input, textarea, select").forEach((el) => {
    if (el.id === "ide-module-handler-select") return;
    const eventName = el.getAttribute("type") === "checkbox" ? "change" : "input";
    el.addEventListener(eventName, () => {
      const status = document.getElementById("ide-module-config-status");
      if (status) status.textContent = "draft has unapplied form edits";
    });
  });
  document.getElementById("ide-module-config-apply-btn")?.addEventListener("click", updateModuleConfigFromForm);
}


function logicalRouteRecords(graph) {
  const records = new Map();
  const transitions = graph?.transitions && typeof graph.transitions === "object" ? graph.transitions : {};
  for (const [source, target] of Object.entries(transitions)) {
    if (!source || !target) continue;
    const key = `${source}|${target}|default`;
    records.set(key, { key, source, target, condition: "default", type: "default" });
  }
  const edges = Array.isArray(graph?.edges) ? graph.edges : [];
  for (const edge of edges) {
    if (edge.metadata?.runtime_edge !== "logical_transition") continue;
    const source = edge.metadata?.from_stage || edge.source || "";
    const target = edge.metadata?.to_stage || edge.target || "";
    if (!source || !target) continue;
    const condition = logicalEdgeCondition(edge) || (edge.metadata?.default_transition ? "default" : `candidate:${target}`);
    const normalizedCondition = ["", "continue", "always"].includes(condition) ? "default" : condition;
    const type = normalizedCondition === "default" || edge.metadata?.default_transition ? "default" : "candidate";
    const key = `${source}|${target}|${normalizedCondition}`;
    records.set(key, { key, source, target, condition: normalizedCondition, type });
  }
  return records;
}

function graphRouteDiff(baselineGraph, draftGraph) {
  const base = logicalRouteRecords(baselineGraph || {});
  const draft = logicalRouteRecords(draftGraph || {});
  const added = [];
  const removed = [];
  const unchanged = [];
  for (const [key, route] of draft.entries()) {
    if (base.has(key)) unchanged.push(route);
    else added.push(route);
  }
  for (const [key, route] of base.entries()) {
    if (!draft.has(key)) removed.push(route);
  }
  return { added, removed, unchanged, changed: Boolean(added.length || removed.length) };
}

function routeRecordText(route) {
  const condition = route.condition === "default" ? "default" : route.condition;
  return `${route.source} -> ${route.target} (${condition})`;
}

function activeDraftRouteDiff(graph = null) {
  const tab = activeGraphTab();
  const draft = graph || activeGraph || (() => { try { return parseGraphEditor(); } catch { return {}; } })();
  return graphRouteDiff(tab?.baselineGraph || tab?.activeGraph || null, draft);
}

function graphConfigDiff(baselineGraph, draftGraph) {
  const baselineFingerprint = graphConfigFingerprint(baselineGraph || {});
  const draftFingerprint = graphConfigFingerprint(draftGraph || {});
  return {
    changed: Boolean(baselineFingerprint && draftFingerprint && baselineFingerprint !== draftFingerprint),
    baselineFingerprint,
    draftFingerprint,
  };
}

function activeDraftConfigDiff(graph = null) {
  const tab = activeGraphTab();
  const draft = graph || activeGraph || (() => { try { return parseGraphEditor(); } catch { return {}; } })();
  return graphConfigDiff(tab?.baselineGraph || tab?.activeGraph || null, draft);
}

function configDiffSummaryText(diff) {
  if (!diff?.changed) return "Full graph config matches active baseline.";
  return "Full graph config differs from active baseline.";
}

function configDiffMarkup(diff = activeDraftConfigDiff()) {
  const changed = Boolean(diff?.changed);
  const baseline = changed ? JSON.parse(diff.baselineFingerprint) : {};
  const draft = changed ? JSON.parse(diff.draftFingerprint) : {};
  const keys = [...new Set([...Object.keys(baseline), ...Object.keys(draft)])]
    .filter(key => JSON.stringify(baseline[key]) !== JSON.stringify(draft[key]));
  return `
    <div class="runtime-route-diff ${changed ? "changed" : "clean"}">
      <div class="runtime-route-diff-head">
        <strong>${escapeHtml(changed ? "Draft config changes" : "Config baseline clean")}</strong>
        <span>${escapeHtml(configDiffSummaryText(diff))}</span>
      </div>
      <p>${escapeHtml(changed ? "Changed: " + keys.join(", ") : "Matches the last loaded configuration.")}</p>
    </div>
  `;
}

function routeDiffSummaryText(diff) {
  if (!diff?.changed) return "No route changes from active baseline.";
  return `${diff.added.length} added · ${diff.removed.length} removed`;
}

function routeDiffMarkup(diff = activeDraftRouteDiff()) {
  const changed = Boolean(diff?.changed);
  const added = diff?.added || [];
  const removed = diff?.removed || [];
  const visibleAdded = added.slice(0, 5);
  const visibleRemoved = removed.slice(0, 5);
  return `
    <div class="runtime-route-diff ${changed ? "changed" : "clean"}">
      <div class="runtime-route-diff-head">
        <strong>${escapeHtml(changed ? "Draft route changes" : "Route baseline clean")}</strong>
        <span>${escapeHtml(routeDiffSummaryText(diff))}</span>
      </div>
      ${changed ? `
        <div class="runtime-route-diff-columns">
          <div>
            <small>Added / updated in draft</small>
            ${visibleAdded.length ? visibleAdded.map((route) => `<span class="added">+ ${escapeHtml(routeRecordText(route))}</span>`).join("") : `<span class="muted">none</span>`}
            ${added.length > visibleAdded.length ? `<em>+${escapeHtml(added.length - visibleAdded.length)} more</em>` : ""}
          </div>
          <div>
            <small>Removed from active baseline</small>
            ${visibleRemoved.length ? visibleRemoved.map((route) => `<span class="removed">- ${escapeHtml(routeRecordText(route))}</span>`).join("") : `<span class="muted">none</span>`}
            ${removed.length > visibleRemoved.length ? `<em>+${escapeHtml(removed.length - visibleRemoved.length)} more</em>` : ""}
          </div>
        </div>
      ` : `<p>Draft routes match the last loaded/saved active graph config.</p>`}
    </div>
  `;
}

function draftSafetyItemMarkup(item) {
  return `
    <span class="runtime-draft-safety-item ${escapeHtml(item.status || "idle")}" title="${escapeHtml(item.detail || "")}">
      <small>${escapeHtml(item.label || "Status")}</small>
      <strong>${escapeHtml(item.value || "pending")}</strong>
      <em>${escapeHtml(item.detail || "")}</em>
    </span>
  `;
}

function draftSafetyStripStatus(graph = null) {
  if (isAuthoredReviewTab()) return {
    mode:"authored_review", status:"idle", title:"Agent experiment route", summary:"This design is under review in Live.",
    nextAction:"Review conditions and request changes in Live.", items:[],
  };
  if (activeGraphTab()?.agentReview) return {
    mode:"agent_draft", status:"idle", title:"Agent draft", summary:"Edit on the canvas or export as YAML.",
    nextAction:"Applying the graph and running the experiment require separate reviews.", items:[],
  };
  const draft = graph || activeGraph || (() => { try { return parseGraphEditor(); } catch { return {}; } })();
  const tab = activeGraphTab();
  const graphId = draft?.id || tab?.graphId || graphSelect?.value || "graph";
  const routeDiff = activeDraftRouteDiff(draft);
  const configDiff = activeDraftConfigDiff(draft);
  const routeChanged = Boolean(routeDiff?.changed);
  const configChanged = Boolean(configDiff?.changed);
  const tabDirty = Boolean(tab?.dirty);
  const isModule = tab?.kind === "module" || draft?.metadata?.ide_tab_kind === "module";

  if (isModule) {
    const moduleId = draft?.metadata?.module_id || tab?.moduleId || activeModuleId || "module";
    let preflight = { ok: false, validationOk: false, dryRunOk: false, dirty: true, reason: "not checked", record: {} };
    try {
      preflight = moduleSavePreflightStatus(moduleId, modulePayloadForGraphDraft(draft));
    } catch (err) {
      preflight = { ...preflight, reason: String(err?.message || err || "module draft unavailable") };
    }
    const saveOk = Boolean(preflight.record?.save?.ok && preflight.record.save.fingerprint === preflight.fingerprint);
    const draftChanged = Boolean(tabDirty || routeChanged || configChanged || preflight.dirty);
    const nextAction = draftChanged && !(preflight.validationOk && preflight.dryRunOk)
      ? "Validate Module + Dry Run, then Save Module Version"
      : draftChanged
        ? "Save Module Version to activate checked module draft"
        : saveOk
          ? "Module version saved; return to Main System when ready"
          : preflight.validationOk && preflight.dryRunOk
            ? "Save Module Version"
            : !preflight.validationOk
              ? "Validate Module Draft"
              : "Dry-run Module Draft";
    const primaryAction = !preflight.validationOk
      ? { id: "validate", label: "Validate Module" }
      : !preflight.dryRunOk
        ? { id: "dry-run", label: "Dry Run Module" }
        : !saveOk || draftChanged
          ? { id: "save", label: "Save Module" }
          : { id: "focus-main", label: "Return Main" };
    const secondaryAction = draftChanged ? { id: "discard-draft", label: "Discard Draft" } : null;
    return {
      mode: "module",
      status: saveOk && !draftChanged ? "ok" : draftChanged || preflight.ok ? "warn" : "idle",
      title: `${moduleId} module draft`,
      summary: draftChanged ? "Internal module config differs from its saved baseline." : "Internal module graph matches its saved baseline.",
      nextAction,
      primaryAction,
      secondaryAction,
      items: [
        { label: "Draft", value: draftChanged ? "changed" : "clean", status: draftChanged ? "warn" : "ok", detail: tabDirty ? "tab has unsaved local edits" : preflight.reason || "module baseline check" },
        { label: "Routes", value: routeChanged ? `${routeDiff.added.length}+/${routeDiff.removed.length}-` : "clean", status: routeChanged ? "warn" : "ok", detail: routeChanged ? "module step routes changed" : "module step routes match baseline" },
        { label: "Config", value: configChanged ? "changed" : "clean", status: configChanged ? "warn" : "ok", detail: configChanged ? "module node/config fingerprint changed" : "module fingerprint matches baseline" },
        { label: "Validate", value: preflight.validationOk ? "ok" : "missing", status: preflight.validationOk ? "ok" : preflight.record?.validation?.ok === false ? "error" : "idle", detail: preflight.validationOk ? "current module draft validated" : "validate exact module draft" },
        { label: "Dry-run", value: preflight.dryRunOk ? "ok" : "missing", status: preflight.dryRunOk ? "ok" : preflight.record?.dry_run?.ok === false ? "error" : "idle", detail: preflight.dryRunOk ? "current module draft dry-run passed" : "dry-run exact module draft" },
        { label: "Save", value: saveOk && !draftChanged ? "active" : "needed", status: saveOk && !draftChanged ? "ok" : preflight.ok ? "warn" : "idle", detail: saveOk && !draftChanged ? "saved module version matches draft" : "save only after matching validate + dry-run" },
      ],
    };
  }

  const draftChanged = Boolean(tabDirty || routeChanged || configChanged || activationEvidence.dirty);
  const validationOk = Boolean(activationEvidence.validation?.ok && !activationEvidence.dirty);
  const compileOk = Boolean(activationEvidence.compile?.ok && !activationEvidence.dirty);
  const dryRunOk = Boolean(activationEvidence.dry_run?.ok && !activationEvidence.dirty);
  const liveGateOk = Boolean(liveGateSnapshot?.graph_id === graphId && liveGateSnapshot?.gate_ok && liveGateSnapshot?.dry_run_record?.digest);
  const nextAction = draftChanged && !(validationOk && dryRunOk)
    ? "Validate + Dry Run, then Save & Apply"
    : draftChanged
      ? "Save & Apply to activate checked graph draft"
      : !validationOk
        ? "Validate Draft"
        : !dryRunOk
          ? "Dry Run"
          : !liveGateOk
            ? "Record Active Dry-run Gate before live"
            : "Ready to run saved active graph";
  const primaryAction = !validationOk
    ? { id: "validate", label: "Validate Draft" }
    : !dryRunOk
      ? { id: "dry-run", label: "Dry Run Draft" }
      : draftChanged
        ? { id: "save", label: "Save & Apply" }
        : !liveGateOk
          ? { id: "record-gate", label: "Record Gate" }
          : { id: "open-run-launcher", label: "Open Run Launcher" };
  const secondaryAction = draftChanged ? { id: "discard-draft", label: "Discard Draft" } : null;
  return {
    mode: "graph",
    status: draftChanged ? "warn" : validationOk && dryRunOk ? "ok" : "idle",
    title: `${graphId} graph draft`,
    summary: draftChanged ? "Editor draft differs from the saved active graph." : "Editor matches the saved active graph.",
    nextAction,
    primaryAction,
    secondaryAction,
    items: [
      { label: "Draft", value: draftChanged ? "changed" : "clean", status: draftChanged ? "warn" : "ok", detail: tabDirty ? "tab has unsaved local edits" : activationEvidence.reason || "graph baseline check" },
      { label: "Routes", value: routeChanged ? `${routeDiff.added.length}+/${routeDiff.removed.length}-` : "clean", status: routeChanged ? "warn" : "ok", detail: routeChanged ? "runtime route table changed" : "routes match active baseline" },
      { label: "Config", value: configChanged ? "changed" : "clean", status: configChanged ? "warn" : "ok", detail: configChanged ? "full graph fingerprint changed" : "full graph fingerprint matches active baseline" },
      { label: "Validate", value: validationOk ? "ok" : "missing", status: validationOk ? "ok" : activationEvidence.validation?.ok === false ? "error" : "idle", detail: validationOk ? "draft validation evidence is present" : "validate exact graph draft" },
      { label: "Dry-run", value: dryRunOk ? "ok" : "missing", status: dryRunOk ? "ok" : activationEvidence.dry_run?.ok === false ? "error" : "idle", detail: dryRunOk ? "draft dry-run evidence is present" : "simulate exact graph draft" },
      { label: "Live Gate", value: liveGateOk ? "ready" : "needed", status: liveGateOk ? "ok" : "idle", detail: liveGateOk ? "active config has dry-run gate" : "record active dry-run gate before live mode" },
    ],
  };
}

function renderDraftSafetyStrip(graph = null) {
  if (!draftSafetyStrip) return;
  let status;
  try {
    status = draftSafetyStripStatus(graph);
  } catch (err) {
    status = {
      mode: "error",
      status: "error",
      title: "Draft safety unavailable",
      summary: String(err?.message || err || "unknown error"),
      nextAction: "Fix graph JSON before operating",
      primaryAction: null,
      items: [],
    };
  }
  const action = status.primaryAction || null;
  const secondaryAction = status.secondaryAction || null;
  draftSafetyStrip.className = `runtime-draft-safety-strip ${escapeHtml(status.status || "idle")}`;
  draftSafetyStrip.innerHTML = `
    <div class="runtime-draft-safety-head">
      <span>
        <strong>${escapeHtml(status.title)}</strong>
        <small>${escapeHtml(status.summary)}</small>
      </span>
      <em>${escapeHtml(status.mode === "authored_review" ? "review" : status.mode === "module" ? "module gate" : "graph gate")}</em>
    </div>
    <div class="runtime-draft-safety-items">
      ${(status.items || []).map(draftSafetyItemMarkup).join("")}
    </div>
    <div class="runtime-draft-safety-next">
      <span>
        <small>Next action</small>
        <strong>${escapeHtml(status.nextAction || "Review draft evidence")}</strong>
      </span>
      <span class="runtime-draft-safety-actions">
        ${secondaryAction ? `<button type="button" class="btn tiny runtime-draft-safety-action" data-draft-safety-action="${escapeHtml(secondaryAction.id)}">${escapeHtml(secondaryAction.label)}</button>` : ""}
        ${action ? `<button type="button" class="btn tiny primary runtime-draft-safety-action" data-draft-safety-action="${escapeHtml(action.id)}">${escapeHtml(action.label)}</button>` : ""}
      </span>
    </div>
  `;
  draftSafetyStrip.querySelectorAll("[data-draft-safety-action]").forEach((button) => {
    button.addEventListener("click", () => executeDraftSafetyAction(button.getAttribute("data-draft-safety-action") || "").catch((err) => log(String(err), "error")));
  });
}


async function discardActiveDraft() {
  const tab = activeGraphTab();
  if (!tab) return;
  delete tab.unfinishedJson;
  if (tab.kind === "module") {
    const moduleId = tab.moduleId || activeModuleId || activeGraph?.metadata?.module_id || "module";
    let payload = tab.baselineModulePayload ? cloneConfig(tab.baselineModulePayload) : null;
    if (!payload) {
      try {
        const result = await requestJson(`/api/modules/${moduleId}`);
        payload = result.module;
        tab.baselineModuleDigest = result.module_digest;
      } catch (_err) {
        payload = null;
      }
    }
    const normalized = normalizedModulePayload(payload || tab.modulePayload || modulePayloadCache.get(moduleId) || { module: { id: moduleId } });
    const graph = modulePayloadToGraph(normalized);
    activeModuleId = moduleId;
    if (moduleSelect) moduleSelect.value = moduleId;
    tab.modulePayload = cloneConfig(normalized);
    tab.baselineModulePayload = cloneConfig(normalized);
    if (tab.baselineModuleDigest) moduleEditDigests.set(moduleId, tab.baselineModuleDigest);
    tab.graph = graph;
    tab.baselineGraph = cloneConfig(graph);
    tab.dirty = false;
    modulePayloadCache.set(moduleId, cloneConfig(normalized));
    modulePreflightEvidence.set(moduleId, { validation: null, dry_run: null, save: null, dirty: false, reason: "discarded" });
    setModuleJson(normalized);
    updateModuleSummary(normalized.module || {});
    renderModuleGraph(normalized);
    setStatus("busy", "Module Draft Discarded", `${moduleId}: restored saved module baseline.`);
    renderGraph(graph);
    log(`Discarded module draft ${moduleId}; restored saved module baseline.`, "ok");
    return;
  }

  const baseline = cloneConfig(tab.baselineGraph || tab.graph || activeGraph || {});
  tab.graph = baseline;
  tab.baselineGraph = cloneConfig(baseline);
  tab.dirty = false;
  activationEvidence = { validation: null, compile: null, dry_run: null, save: null, dirty: false, reason: "discarded" };
  selectedNodeId = "";
  activeRuntimeEdge = null;
  edgeConnectMode = false;
  edgeConnectSource = "";
  edgeConnectDraft = null;
  renderGraph(baseline);
  renderLivePreflight(runModeSelect?.value || "test");
  if (baseline.id) loadGraphDryRunGate(baseline.id).catch((err) => log(String(err), "error"));
  setStatus("busy", "Draft Discarded", `${baseline.id || "graph"}: restored saved active baseline.`);
  log(`Discarded graph draft ${baseline.id || "graph"}; restored saved active baseline.`, "ok");
}

async function executeDraftSafetyAction(action) {
  if (!action) return;
  if (action === "validate") {
    await validateGraph();
    return;
  }
  if (action === "dry-run") {
    await dryRunGraph("idle", dryRunOutput);
    return;
  }
  if (action === "save") {
    await saveGraph();
    return;
  }
  if (action === "record-gate") {
    await recordActiveDryRunGate();
    return;
  }
  if (action === "discard-draft") {
    await discardActiveDraft();
    return;
  }
  if (action === "open-run-launcher") {
    globalThis.AX4LABWorkbench?.showPane("checks");
    if (runLauncherDrawer) runLauncherDrawer.open = true;
    runLauncherDrawer?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    renderLivePreflight(runModeSelect?.value || "test");
    return;
  }
  if (action === "focus-main") {
    activateGraphTab(MAIN_GRAPH_TAB_ID);
  }
}

function updateEdgeEditStatus(message = "") {
  if (!edgeEditStatus) return;
  if (message) {
    edgeEditStatus.textContent = message;
    renderEdgeRoutePreview();
    return;
  }
  edgeEditStatus.textContent = edgeConnectDraft
    ? `port connect: ${edgeConnectDraft.sourceStage || edgeConnectDraft.sourceNodeId}:${edgeConnectDraft.sourceSide}; choose target port`
    : edgeConnectMode
      ? edgeConnectSource
        ? `chain connect source=${edgeConnectSource}; click target node or port`
        : "connect mode: choose source node or port"
      : activeRuntimeEdge
        ? `selected edge ${activeRuntimeEdge.source} -> ${activeRuntimeEdge.target} · ${activeRuntimeEdge.condition || "default"}`
        : "select edge, or drag from node port";
  renderEdgeRoutePreview();
}

function conditionPresetFromCondition(condition = "") {
  const clean = String(condition || "default").trim();
  if (["", "default", "continue", "always"].includes(clean)) return "default";
  if (clean.startsWith("next_stage:")) return "next_stage";
  if (clean.startsWith("decision:")) return "decision";
  if (clean.startsWith("guardian_decision:")) return "guardian_decision";
  return "custom";
}

function transitionConditionSpec() {
  const source = transitionSource?.value || "";
  const target = transitionTarget?.value || "";
  if (isExecutionGraph()) return {source,target,condition:transitionConditionPreset.value,makeDefault:false};
  const preset = transitionConditionPreset?.value || "default";
  const rawValue = String(transitionConditionInput?.value || "").trim();
  if (preset === "default") return { source, target, condition: "default", makeDefault: true, label: "default" };
  if (preset === "next_stage") {
    const stage = rawValue.replace(/^next_stage:/, "").trim() || target;
    return { source, target, condition: `next_stage:${stage}`, makeDefault: false, label: `next_stage:${stage}` };
  }
  if (preset === "decision") {
    const decision = rawValue.replace(/^decision:/, "").trim() || target;
    return { source, target, condition: `decision:${decision}`, makeDefault: false, label: `decision:${decision}` };
  }
  if (preset === "guardian_decision") {
    const decision = rawValue.replace(/^guardian_decision:/, "").trim() || target;
    return { source, target, condition: `guardian_decision:${decision}`, makeDefault: false, label: `guardian_decision:${decision}` };
  }
  const custom = rawValue || `next_stage:${target}`;
  const makeDefault = ["", "default", "continue", "always"].includes(custom);
  return { source, target, condition: custom, makeDefault, label: custom };
}

function setTransitionConditionControls(condition = "default", target = "") {
  if (!transitionConditionPreset || !transitionConditionInput) return;
  if (isExecutionGraph()) {
    const node=activeGraph.nodes.find(item=>item.id===transitionSource.value);
    const outcomes=AX4LABExecutionEditor.operation(activeGraph,node?.handler)?.outcomes || [];
    transitionConditionPreset.innerHTML=outcomes.map(outcome=>`<option value="${escapeHtml(outcome)}">${escapeHtml(outcome)}</option>`).join('');
    transitionConditionPreset.value=outcomes.includes(condition)?condition:AX4LABExecutionEditor.nextOutcome(activeGraph,node?.id);
    transitionConditionInput.value=transitionConditionPreset.value;
    transitionConditionInput.disabled=true;
    return;
  }
  transitionConditionPreset.innerHTML=outerConditionPresets;
  transitionConditionInput.disabled=false;
  const clean = String(condition || "default").trim();
  const preset = conditionPresetFromCondition(clean);
  transitionConditionPreset.value = preset;
  if (preset === "default") transitionConditionInput.value = "default";
  else if (preset === "next_stage") transitionConditionInput.value = clean || `next_stage:${target}`;
  else if (preset === "decision") transitionConditionInput.value = clean;
  else if (preset === "guardian_decision") transitionConditionInput.value = clean;
  else transitionConditionInput.value = clean;
}

function updateTransitionConditionPlaceholder() {
  if (!transitionConditionInput || !transitionConditionPreset) return;
  if (isExecutionGraph()) {
    transitionConditionInput.value=transitionConditionPreset.value;
    renderEdgeRoutePreview();
    return;
  }
  const target = transitionTarget?.value || "target";
  const preset = transitionConditionPreset.value || "default";
  const placeholders = {
    default: "default",
    next_stage: `next_stage:${target}`,
    decision: "decision:retry",
    guardian_decision: "guardian_decision:stop",
    custom: `next_stage:${target}`,
  };
  transitionConditionInput.placeholder = placeholders[preset] || `next_stage:${target}`;
  if (preset === "default") transitionConditionInput.value = "default";
  renderEdgeRoutePreview();
}

function routeConditionExplanation(condition = "", target = "") {
  const clean = String(condition || "default").trim();
  if (["", "default", "continue", "always"].includes(clean)) {
    return `Default route from the source stage. The runtime uses it when no candidate condition is selected.`;
  }
  if (clean.startsWith("next_stage:")) {
    const stage = clean.split(":", 2)[1] || target;
    return `Candidate route selected when state/run metadata or agent_result requests next_stage=${stage}.`;
  }
  if (clean.startsWith("decision:")) {
    const decision = clean.split(":", 2)[1] || "value";
    return `Candidate route selected when transition_decision or routing_decision equals ${decision}.`;
  }
  if (clean.startsWith("guardian_decision:")) {
    const decision = clean.split(":", 2)[1] || "value";
    return `Candidate route selected when the Guardian decision equals ${decision}.`;
  }
  return `Custom route condition. Confirm GraphConfig.next_stage can evaluate this condition or add condition_key metadata.`;
}

function edgeRecordsForRoute(graph, source = "", target = "") {
  const edges = Array.isArray(graph?.edges) ? graph.edges : [];
  return edges.filter((edge) => {
    if (edge.metadata?.runtime_edge !== "logical_transition") return false;
    const from = edge.metadata?.from_stage || edge.source;
    const to = edge.metadata?.to_stage || edge.target;
    return (!source || from === source) && (!target || to === target);
  });
}

function routeInventoryMarkup(graph, source = "") {
  if (!source) return "";
  let outgoing = [];
  try {
    outgoing = logicalTransitionEdges(graph).filter((edge) => edge.sourceStage === source);
  } catch (_err) {
    outgoing = [];
  }
  if (!outgoing.length) {
    return `
      <div class="runtime-edge-route-inventory empty">
        <strong>No outgoing route candidates</strong>
        <small>Add a default route before live execution, then add conditional candidates if needed.</small>
      </div>
    `;
  }
  const sorted = outgoing.slice().sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || String(a.targetStage).localeCompare(String(b.targetStage)));
  return `
    <div class="runtime-edge-route-inventory">
      <div class="runtime-edge-route-inventory-head">
        <strong>Outgoing routes from ${escapeHtml(source)}</strong>
        <small>${escapeHtml(sorted.length)} runtime candidate(s)</small>
      </div>
      ${sorted.map((edge) => {
        const selected = activeRuntimeEdge?.source === edge.sourceStage && activeRuntimeEdge?.target === edge.targetStage && (!activeRuntimeEdge.condition || activeRuntimeEdge.condition === edge.condition);
        return `
          <button type="button" class="runtime-edge-route-row ${edge.isDefault ? "default" : "candidate"}${selected ? " selected" : ""}" data-route-source="${escapeHtml(edge.sourceStage)}" data-route-target="${escapeHtml(edge.targetStage)}" data-route-condition="${escapeHtml(edge.condition || "")}">
            <span><strong>${escapeHtml(edge.sourceStage)} -> ${escapeHtml(edge.targetStage)}</strong><small>${escapeHtml(edgeTitle(edge))}</small></span>
            <em>${escapeHtml(edge.isDefault ? "default" : edgeDisplayLabel(edge))}</em>
          </button>
        `;
      }).join("")}
    </div>
  `;
}

function bindRouteInventoryActions() {
  edgeRoutePreview?.querySelectorAll?.("[data-route-source]").forEach((button) => {
    button.addEventListener("click", () => {
      const source = button.getAttribute("data-route-source") || "";
      const target = button.getAttribute("data-route-target") || "";
      const condition = button.getAttribute("data-route-condition") || "";
      if (transitionSource) transitionSource.value = source;
      if (transitionTarget) transitionTarget.value = target;
      setTransitionConditionControls(condition || "default", target);
      activeRuntimeEdge = { source, target, condition: condition || "default" };
      updateEdgeEditStatus();
      renderGraph(parseGraphEditor());
    });
  });
}

function renderEdgeRoutePreview(graph = null) {
  if (!edgeRoutePreview || !transitionSource || !transitionTarget) return;
  let parsedGraph = graph;
  if (!parsedGraph) {
    try {
      parsedGraph = parseGraphEditor();
    } catch (_err) {
      parsedGraph = activeGraph || {};
    }
  }
  const { source, target, condition, makeDefault } = transitionConditionSpec();
  if (isExecutionGraph(parsedGraph)) {
    const selected=parsedGraph.edges.find(edge=>edge.source===activeRuntimeEdge?.source && edge.target===activeRuntimeEdge?.target && edge.condition===activeRuntimeEdge?.condition);
    edgeRoutePreview.innerHTML=`<p>Outcome <strong>${escapeHtml(condition)}</strong> routes ${escapeHtml(source)} → ${escapeHtml(target)}. Validate checks dependencies and complete outcomes.</p>
      <label>Relation kind <select id="ide-execution-edge-kind" class="text-input">${['execution','validation','evidence'].map(kind=>`<option ${kind===(selected?.kind || 'execution')?'selected':''}>${kind}</option>`).join('')}</select></label>
      ${routeInventoryMarkup(parsedGraph,source)}`;
    bindRouteInventoryActions();
    return;
  }
  if (!source || !target) {
    edgeRoutePreview.innerHTML = "Select source and target stages to preview route behavior.";
    return;
  }
  const transitions = parsedGraph?.transitions || {};
  const currentDefault = transitions[source] || "none";
  const effectiveMakeDefault = makeDefault || transitions[source] === target;
  const routeType = effectiveMakeDefault ? "default transition" : "candidate route";
  const sameRoute = edgeRecordsForRoute(parsedGraph, source, target);
  const sameCondition = sameRoute.filter((edge) => (logicalEdgeCondition(edge) || (edge.metadata?.default_transition ? "default" : "candidate")) === condition);
  const selectedCondition = String(activeRuntimeEdge?.condition || "").trim();
  const replaceNote = activeRuntimeEdge?.source === source && activeRuntimeEdge?.target === target && selectedCondition && selectedCondition !== condition
    ? `Will replace selected condition ${selectedCondition}.`
    : sameCondition.length
      ? "Will update the existing matching logical edge."
      : "Will create a new logical edge.";
  const transitionEffect = effectiveMakeDefault
    ? makeDefault
      ? `graph.transitions[${source}] becomes ${target}.`
      : `graph.transitions[${source}] already targets ${target}; this logical edge remains the default runtime route.`
    : `graph.transitions[${source}] remains ${currentDefault}; candidate is evaluated by GraphConfig.next_stage().`;
  const warnings = [];
  if (!effectiveMakeDefault && currentDefault === "none") warnings.push("No default route is configured for this source; consider setting a default first.");
  if (!effectiveMakeDefault && ["", "default", "continue", "always"].includes(condition)) warnings.push("Candidate route has a default-like condition; it may behave like a default.");
  edgeRoutePreview.innerHTML = `
    <div class="runtime-edge-route-preview-grid">
      <span><strong>${escapeHtml(routeType)}</strong><small>route type</small></span>
      <span><strong>${escapeHtml(source)} -> ${escapeHtml(target)}</strong><small>selected route</small></span>
      <span><strong>${escapeHtml(condition)}</strong><small>condition</small></span>
      <span><strong>${escapeHtml(currentDefault)}</strong><small>current source default</small></span>
    </div>
    <p>${escapeHtml(routeConditionExplanation(condition, target))}</p>
    <p>${escapeHtml(transitionEffect)}</p>
    <p>${escapeHtml(replaceNote)}</p>
    ${routeInventoryMarkup(parsedGraph, source)}
    ${routeDiffMarkup(activeDraftRouteDiff(parsedGraph))}
    ${configDiffMarkup(activeDraftConfigDiff(parsedGraph))}
    ${warnings.length ? `<ul>${warnings.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : ""}
  `;
  bindRouteInventoryActions();
}

function activeGraphTab() {
  return graphTabs.find((tab) => tab.id === activeGraphTabId) || graphTabs[0] || null;
}

function currentGraphTabKind() {
  return activeGraphTab()?.kind || activeGraph?.metadata?.ide_tab_kind || "main";
}

function runtimeIdeStateSnapshot() {
  const tab = activeGraphTab();
  const tabKind = tab?.kind || currentGraphTabKind();
  const currentModuleId = tabKind === "module" ? (tab?.moduleId || activeModuleId || activeGraph?.metadata?.module_id || "") : "";
  const tabDirtyState = (item) => {
    if (isAuthoredReviewTab(item) || ["bridges", "packages"].includes(item?.kind)) return false;
    const routeDiff = graphRouteDiff(item?.baselineGraph || null, item?.graph || {});
    const configDiff = graphConfigDiff(item?.baselineGraph || null, item?.graph || {});
    return Boolean(item?.dirty || routeDiff.changed || configDiff.changed);
  };
  const activeTabDirty = tabDirtyState(tab);
  return {
    activeGraphTabId,
    activeGraphTabKind: tabKind,
    activeGraphId: ["bridges", "packages"].includes(tabKind) ? activeGraphTabId : activeGraph?.id || "",
    activeModuleId: currentModuleId,
    activeTabDirty,
    selectedNodeId,
    edgeConnectSource,
    graphTabCount: graphTabs.length,
    graphTabs: graphTabs.map((item) => ({
      id: item.id,
      kind: item.kind || "main",
      title: item.title || item.id,
      moduleId: item.moduleId || "",
      dirty: tabDirtyState(item),
      active: item.id === activeGraphTabId,
    })),
    nodeCount: Array.isArray(activeGraph?.nodes) ? activeGraph.nodes.length : 0,
    logicalRouteCount: logicalTransitionEdges(activeGraph || {}).length,
  };
}

function syncRuntimeIdeState() {
  const snapshot = runtimeIdeStateSnapshot();
  window.atrRuntimeIdeState = snapshot;
  window.activeGraphTabId = activeGraphTabId;
  window.graphTabs = snapshot.graphTabs;
  window.activeGraph = cloneConfig(activeGraph);
  if (graphTabsOutput) {
    graphTabsOutput.dataset.activeGraphTab = snapshot.activeGraphTabId || "";
    graphTabsOutput.dataset.activeGraphKind = snapshot.activeGraphTabKind || "";
    graphTabsOutput.dataset.activeModuleId = snapshot.activeModuleId || "";
  }
  return snapshot;
}

function rememberActiveGraphDraft() {
  const tab = activeGraphTab();
  if (!tab || isAuthoredReviewTab(tab) || ["bridges", "packages"].includes(tab.kind)) return;
  try {
    tab.graph = parseGraphEditor();
    delete tab.unfinishedJson;
  } catch (_error) {
    tab.unfinishedJson = graphJson.value;
    tab.dirty = true;
  }
}

function upsertGraphTab(tab) {
  const existing = graphTabs.findIndex((item) => item.id === tab.id);
  if (existing >= 0) graphTabs[existing] = { ...graphTabs[existing], ...tab };
  else graphTabs.push(tab);
}

function normalizeGraphTabId(tabId = "") {
  const clean = String(tabId || "").trim();
  if (!clean || clean === "main" || clean === MAIN_GRAPH_TAB_ID) return MAIN_GRAPH_TAB_ID;
  if (graphTabs.some((tab) => tab.id === clean)) return clean;
  const moduleCandidate = clean.startsWith(MODULE_TAB_PREFIX) ? clean : `${MODULE_TAB_PREFIX}${clean}`;
  if (graphTabs.some((tab) => tab.id === moduleCandidate)) return moduleCandidate;
  const byModule = graphTabs.find((tab) => tab.moduleId === clean);
  return byModule?.id || clean;
}

function renderGraphTabs() {
  if (!graphTabsOutput) return;
  const current = activeGraphTab();
  if (graphVersionPanel && graphVersionPanel.historyTab !== current) {
    graphVersionPanel.open = false;
    graphVersionPanel.historyTab = current;
    graphVersionOutput.requestToken = null;
    graphVersionOutput.innerHTML = "";
    graphVersionsBtn.disabled = !current || !["main","module"].includes(current.kind) || Boolean(current.agentReview);
    runLiveConfirmInput.checked = false;
  }
  if (!graphTabs.length && activeGraph) {
    graphTabs = [{ id: MAIN_GRAPH_TAB_ID, kind: "main", title: "Main System", subtitle: activeGraph.id || "active graph", fixed: true, graph: activeGraph, baselineGraph: cloneConfig(activeGraph) }];
    activeGraphTabId = MAIN_GRAPH_TAB_ID;
  }
  graphTabsOutput.setAttribute("role", "tablist");
  graphTabsOutput.setAttribute("aria-label", "Open runtime graph tabs");
  graphTabsOutput.innerHTML = graphTabs
    .map((tab) => {
      const isActive = tab.id === activeGraphTabId;
      const active = isActive ? " active" : "";
      const diff = graphRouteDiff(tab.baselineGraph || null, tab.graph || {});
      const isDirty = !isAuthoredReviewTab(tab) && Boolean(tab.dirty || diff.changed);
      const dirty = isDirty ? " dirty" : "";
      const routeState = !isAuthoredReviewTab(tab) && diff.changed ? ` · routes ${diff.added.length}+/${diff.removed.length}-` : "";
      const tabState = isDirty ? "DRAFT" : isActive ? "OPEN" : "";
      const stateBadge = tabState ? `<em class="runtime-ide-tab-state ${isActive ? "active" : "dirty"}">${tabState}</em>` : "";
      const close = tab.fixed ? "" : `<span class="runtime-ide-tab-close" data-close-graph-tab="${escapeHtml(tab.id)}" aria-label="Close ${escapeHtml(tab.title || tab.id)} tab">x</span>`;
      return `
        <button type="button" role="tab" aria-selected="${isActive ? "true" : "false"}" aria-current="${isActive ? "page" : "false"}" tabindex="${isActive ? "0" : "-1"}" class="runtime-ide-tab${active}${dirty}" data-graph-tab="${escapeHtml(tab.id)}" data-tab-kind="${escapeHtml(tab.kind || "main")}" data-tab-active="${isActive ? "true" : "false"}">
          <strong title="${escapeHtml(tab.title || tab.id)}">${escapeHtml(tab.title || tab.id)}</strong>
          <small>${escapeHtml(tab.subtitle || (tab.kind === "module" ? "agent internal map" : "runtime graph"))}${escapeHtml(routeState)}</small>
          ${stateBadge}
          ${close}
        </button>
      `;
    })
    .join("");
  syncRuntimeIdeState();
  globalThis.AX4LABWorkbench?.revision(activeGraphTab(), graphTabsOutput.querySelector(".active.dirty"));
  graphTabsOutput.querySelectorAll("[data-graph-tab]").forEach((el) => {
    el.addEventListener("click", (event) => {
      if (event.target.closest("[data-close-graph-tab]")) return;
      activateGraphTab(el.getAttribute("data-graph-tab") || MAIN_GRAPH_TAB_ID);
    });
  });
  graphTabsOutput.querySelectorAll("[data-close-graph-tab]").forEach((el) => {
    el.addEventListener("click", (event) => {
      event.stopPropagation();
      closeGraphTab(el.getAttribute("data-close-graph-tab") || "");
    });
  });
}

function showRuntimeEquipmentFlowWorkspace(show) {
  if (!equipmentFlowWorkspace) return;
  equipmentFlowWorkspace.hidden = !show;
  equipmentFlowWorkspace.setAttribute("aria-hidden", show ? "false" : "true");
}

function activateGraphTab(tabId, options = {}) {
  if (isAuthoredReviewTab()) {
    if (normalizeGraphTabId(tabId) === activeGraphTabId) return;
    clearAuthoredPreview(agentReviewWatch);
  }
  if (activeGraphTabId !== tabId) finishAgentReplay();
  if (options.remember !== false) rememberActiveGraphDraft();
  const targetTabId = normalizeGraphTabId(tabId);
  const tab = graphTabs.find((item) => item.id === targetTabId);
  if (!tab) return;
  const auxiliary = ["bridges", "packages"].includes(tab.kind);
  if (auxiliary) paintAgentReview(tab);
  if (auxiliary && activeGraphTab()?.kind === "module") collectExperimentalModuleConfigurations();
  if (auxiliary && activeGraphTabId !== tab.id) {
    tab.returnTabId = ["bridges", "packages"].includes(activeGraphTab()?.kind)
      ? activeGraphTab().returnTabId : activeGraphTabId;
  }
  activeGraphTabId = tab.id;
  if (auxiliary) {
    moduleOpenToken = null;
    selectedNodeId = "";
    activeRuntimeEdge = null;
    edgeConnectDraft = null;
    edgeConnectSource = "";
    edgeConnectMode = false;
    showRuntimeEquipmentFlowWorkspace(false);
    showPackageCompositionWorkspace(tab.kind === "packages");
    renderGraphTabs();
    if (tab.kind === "bridges") renderDeviceBridges();
    else renderPackageComposition();
    return;
  }
  showPackageCompositionWorkspace(false);
  selectedNodeId = "";
  canvasAutoSelectNode = true;
  activeRuntimeEdge = null;
  edgeConnectDraft = null;
  edgeConnectSource = "";
  showRuntimeEquipmentFlowWorkspace(tab.kind === "module" && tab.moduleId === "equipment");
  if (tab.kind === "module" && tab.moduleId) {
    activeModuleId = tab.moduleId;
    if (moduleSelect) moduleSelect.value = tab.moduleId;
    const payload = tab.modulePayload || modulePayloadCache.get(tab.moduleId);
    if (payload) {
      const normalized = normalizedModulePayload(cloneConfig(payload));
      tab.modulePayload = normalized;
      modulePayloadCache.set(tab.moduleId, normalized);
      setModuleJson(normalized);
      updateModuleSummary((normalized.module ? normalized.module : normalized) || {});
      if (tab.moduleId === "equipment") renderRuntimeEquipmentSkillFlow();
      else renderModuleGraph(normalized);
    }
  }
  renderGraph(tab.graph);
}

function closeGraphTab(tabId) {
  const targetTabId = normalizeGraphTabId(tabId);
  const tab = graphTabs.find((item) => item.id === targetTabId);
  if (!tab || tab.fixed) return;
  if (tab.dirty && !window.confirm(`Discard unsaved changes to ${tab.title || tab.id}?`)) return;
  if (["bridges", "packages"].includes(tab.kind) && activeGraphTabId === targetTabId) closePackageCompositionView();
  const index = graphTabs.findIndex((item) => item.id === targetTabId);
  graphTabs.splice(index, 1);
  if (activeGraphTabId === targetTabId) {
    const origin = tab.kind === "authored_review" && graphTabs.find(item => item.id === tab.returnTabId);
    const nextId = origin?.id || graphTabs[Math.max(0, index - 1)]?.id || MAIN_GRAPH_TAB_ID;
    // The closed editor must not be remembered into its replacement tab.
    activateGraphTab(nextId, { remember: false });
    return;
  }
  renderGraphTabs();
  const next = activeGraphTab();
  showRuntimeEquipmentFlowWorkspace(next?.kind === "module" && next?.moduleId === "equipment");
  if (next?.graph) renderGraph(next.graph);
}

function markActiveTabDirty(graph = activeGraph) {
  finishAgentReplay();
  if (activeGraphTab()?.agentReview) finishAgentReplay();
  if (isAuthoredReviewTab() || graph?.metadata?.read_only) return;
  const tab = activeGraphTab();
  if (!tab) return;
  tab.graph = graph;
  tab.dirty = true;
  const isModule = tab.kind === "module" || graph?.metadata?.ide_tab_kind === "module";
  const label = isModule ? "Module Draft Changed" : "Graph Draft Changed";
  const target = isModule ? (tab.moduleId || graph?.metadata?.module_id || "module") : (graph?.id || tab.graphId || "graph");
  if (isModule) markModulePreflightDirty(target, "module draft changed");
  setStatus("warn", label, `${target}: validate and dry-run before saving.`);
  markActivationDirty("draft changed");
  renderGraphTabs();
}

function normalizedModulePayload(payload) {
  return payload?.module ? payload : { module: payload || {} };
}

function moduleGraphNodeId(phase, step, index) {
  const cleanId = String(step?.id || `step_${index + 1}`).replace(/[^A-Za-z0-9_.:-]/g, "_");
  return `${phase}:${cleanId}:${index}`;
}

function modulePayloadToGraph(modulePayload) {
  const payload = normalizedModulePayload(modulePayload);
  const module = payload.module || {};
  if (module.execution_graph) {
    const contract = moduleExecutionContracts.get(module.id) || {};
    return AX4LABExecutionEditor.project(payload, contract.catalog, contract.revision, AX4LABControlView);
  }
  const controlView = typeof AX4LABControlView !== "undefined" ? AX4LABControlView.layout(module) : null;
  const preSteps = Array.isArray(module.pre_execution) ? module.pre_execution : [];
  const internalSteps = Array.isArray(module.internal_graph) ? module.internal_graph : [];
  const records = [
    ...preSteps.map((step, index) => ({ phase: "pre_execution", step, index, phaseIndex: index })),
    ...internalSteps.map((step, index) => ({ phase: "internal_graph", step, index: preSteps.length + index, phaseIndex: index })),
  ];
  const nodes = records.map((record) => {
    const fallback = defaultModuleNodePosition(record);
    const controlNode = controlView?.nodes.find(node => node.key === `${record.phase}:${record.step.id}`);
    const pos = record.step?.metadata?.position || controlNode?.position || fallback;
    return {
      id: moduleGraphNodeId(record.phase, record.step, record.phaseIndex),
      label: record.step?.label || record.step?.id || `${record.phase} ${record.phaseIndex + 1}`,
      handler: record.step?.handler || module.handler || "module.step",
      stage: moduleGraphNodeId(record.phase, record.step, record.phaseIndex),
      kind: record.phase === "pre_execution" ? "pre_stage" : "internal_step",
      description: record.step?.kind || "",
      module_id: `modules/${module.id || activeModuleId || "module"}`,
      position: { x: snapToGrid(pos.x ?? fallback.x), y: snapToGrid(pos.y ?? fallback.y) },
      metadata: {
        ...(record.step?.metadata || {}),
        ...(controlNode ? { control_area: controlNode.area, display_label: controlNode.label, llm_decision: controlNode.llm } : {}),
        icon: record.phase === "pre_execution" ? "orchestrator" : "artifact",
        module_step_phase: record.phase,
        module_step_index: record.phaseIndex,
        module_step_id: record.step?.id || "",
      },
    };
  });
  const transitions = {};
  for (let index = 0; index < nodes.length - 1; index += 1) {
    transitions[nodes[index].stage] = nodes[index + 1].stage;
  }
  const edges = Object.entries(transitions).map(([sourceStage, targetStage]) => {
    const source = nodes.find((node) => node.stage === sourceStage);
    const target = nodes.find((node) => node.stage === targetStage);
    const ports = inferPortPair(source, target);
    return {
      source: source?.id || sourceStage,
      target: target?.id || targetStage,
      condition: null,
      label: `${source?.label || sourceStage} -> ${target?.label || targetStage}`,
      metadata: { runtime_edge: "logical_transition", from_stage: sourceStage, to_stage: targetStage, source_port: ports.sourceSide, target_port: ports.targetSide },
    };
  });
  const finishNode = nodes[nodes.length - 1] || null;
  return {
    id: `${MODULE_TAB_PREFIX}${module.id || activeModuleId || "module"}`,
    name: `${module.label || module.id || "Module"} Internal Graph`,
    version: "draft",
    entry_node: nodes[0]?.id || "module_empty",
    finish_nodes: finishNode ? [finishNode.id] : [],
    nodes,
    edges,
    stage_dispatch: Object.fromEntries(nodes.map((node) => [node.stage, node.id])),
    transitions,
    terminal_stages: finishNode ? [finishNode.stage] : [],
    metadata: { ide_tab_kind: "module", module_id: module.id || activeModuleId || "", module_label: module.label || "", ...(controlView ? {control_view: controlView} : {}) },
  };
}

function orderModuleNodesForPhase(graph, phase) {
  const nodes = Array.isArray(graph.nodes) ? graph.nodes.filter((node) => node.metadata?.module_step_phase === phase) : [];
  if (!nodes.length) return [];
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const outgoing = new Map();
  const incoming = new Set();
  for (const [sourceStage, targetStage] of Object.entries(graph.transitions || {})) {
    const source = nodes.find((node) => node.stage === sourceStage || node.id === sourceStage);
    const target = nodes.find((node) => node.stage === targetStage || node.id === targetStage);
    if (!source || !target) continue;
    outgoing.set(source.id, target.id);
    incoming.add(target.id);
  }
  const byPosition = [...nodes].sort((a, b) => Number(a.position?.y || 0) - Number(b.position?.y || 0) || Number(a.position?.x || 0) - Number(b.position?.x || 0));
  const starts = byPosition.filter((node) => !incoming.has(node.id));
  const ordered = [];
  const seen = new Set();
  for (const start of starts.length ? starts : byPosition) {
    let current = start;
    while (current && !seen.has(current.id)) {
      ordered.push(current);
      seen.add(current.id);
      current = nodeById.get(outgoing.get(current.id));
    }
  }
  for (const node of byPosition) {
    if (!seen.has(node.id)) ordered.push(node);
  }
  return ordered;
}

function refreshOpenModuleGraphTab(moduleId = activeModuleId, options = {}) {
  const tab = graphTabs.find((item) => item.id === `${MODULE_TAB_PREFIX}${moduleId}`);
  if (!tab) return;
  let payload = modulePayloadCache.get(moduleId) || tab.modulePayload || parseModuleEditor();
  payload = normalizedModulePayload(cloneConfig(payload));
  if ((payload.module?.id || "") !== moduleId) payload = modulePayloadForGraphDraft(tab.graph || activeGraph);
  const graph = modulePayloadToGraph(payload);
  tab.modulePayload = cloneConfig(payload);
  if (options.dirty === false) tab.baselineModulePayload = cloneConfig(payload);
  tab.graph = graph;
  tab.dirty = options.dirty !== false;
  if (options.renderIfActive !== false && activeGraphTabId === tab.id) renderGraph(graph);
  else renderGraphTabs();
}

function modulePayloadForGraphDraft(graph = activeGraph) {
  const moduleId = graph?.metadata?.module_id || activeGraphTab()?.moduleId || activeModuleId;
  const tab = activeGraphTab();
  const tabPayload = tab?.kind === "module" && tab.moduleId === moduleId ? tab.modulePayload : null;
  const cachedPayload = modulePayloadCache.get(moduleId);
  let editorPayload = null;
  try {
    const parsed = normalizedModulePayload(parseModuleEditor());
    if ((parsed.module?.id || "") === moduleId) editorPayload = parsed;
  } catch (_error) {
    editorPayload = null;
  }
  const source = tabPayload || cachedPayload || editorPayload || { module: { id: moduleId } };
  return normalizedModulePayload(cloneConfig(source));
}

function persistModuleTabPayload(moduleId, payload, graph = activeGraph) {
  const normalized = normalizedModulePayload(payload);
  activeModuleId = moduleId;
  if (moduleSelect) moduleSelect.value = moduleId;
  modulePayloadCache.set(moduleId, normalized);
  const tab = graphTabs.find((item) => item.id === `${MODULE_TAB_PREFIX}${moduleId}`);
  if (tab) {
    tab.modulePayload = cloneConfig(normalized);
    if (graph?.metadata?.ide_tab_kind === "module") tab.graph = graph;
  }
  setModuleJson(normalized);
  updateModuleSummary(normalized.module || {});
  renderModuleGraph(normalized);
}

function applyModuleGraphDraftToEditor(graph = activeGraph) {
  if (!graph || graph.metadata?.ide_tab_kind !== "module") return;
  const moduleId = graph.metadata?.module_id || activeModuleId;
  const payload = modulePayloadForGraphDraft(graph);
  if (isExecutionGraph(graph)) {
    persistModuleTabPayload(moduleId, AX4LABExecutionEditor.serialize(graph,payload), graph);
    return;
  }
  const module = payload.module || {};
  module.id = module.id || moduleId;
  module.pre_execution = Array.isArray(module.pre_execution) ? module.pre_execution : [];
  module.internal_graph = Array.isArray(module.internal_graph) ? module.internal_graph : [];
  const phaseSteps = { pre_execution: module.pre_execution, internal_graph: module.internal_graph };
  for (const node of Array.isArray(graph.nodes) ? graph.nodes : []) {
    const phase = node.metadata?.module_step_phase;
    const index = Number(node.metadata?.module_step_index);
    const steps = phaseSteps[phase];
    if (!steps || index < 0 || index >= steps.length) continue;
    steps[index].metadata = { ...(steps[index].metadata || {}), position: { x: Number(node.position?.x || 0), y: Number(node.position?.y || 0) } };
  }
  for (const phase of ["pre_execution", "internal_graph"]) {
    const orderedNodes = orderModuleNodesForPhase(graph, phase);
    if (!orderedNodes.length) continue;
    const sourceSteps = [...phaseSteps[phase]];
    const reordered = [];
    for (const node of orderedNodes) {
      const index = Number(node.metadata?.module_step_index);
      if (index >= 0 && index < sourceSteps.length && sourceSteps[index]) reordered.push(sourceSteps[index]);
    }
    for (const step of sourceSteps) {
      if (!reordered.includes(step)) reordered.push(step);
    }
    phaseSteps[phase].splice(0, phaseSteps[phase].length, ...reordered);
  }
  persistModuleTabPayload(moduleId, payload, graph);
}

async function openModuleGraphTab(moduleId) {
  if (!moduleId) return;
  const openToken=moduleOpenToken=Symbol(moduleId);
  rememberActiveGraphDraft();
  const existing = graphTabs.find(tab=>tab.id===`${MODULE_TAB_PREFIX}${moduleId}`);
  if(existing?.dirty) {
    activateGraphTab(existing.id);
    log('Unsaved module draft preserved. Save or discard it before reloading the backend.', 'warn');
    return;
  }
  let payload = modulePayloadCache.get(moduleId);
  if (!payload || payload.module?.execution_graph) {
    const request=captureModuleRequest(moduleId);
    request.openToken=openToken;
    const result = await requestJson(`/api/modules/${moduleId}`);
    const ownsView=moduleRequestOwnsView(request);
    if(!applyModuleResponse(request,result) || !ownsView)return;
    payload = result.module;
  }
  const normalized = normalizedModulePayload(payload);
  const module = normalized.module || {};
  activeModuleId = moduleId;
  if (moduleSelect) moduleSelect.value = moduleId;
  setModuleJson(normalized);
  updateModuleSummary(module);
  if (moduleId === "equipment") {
    showRuntimeEquipmentFlowWorkspace(true);
    await loadRuntimeEquipmentSkillFlow(runtimeEquipmentFlowProfileId);
  }
  if (moduleId === "equipment" && !module.execution_graph) {
    const flowGraph = runtimeEquipmentFlowPayload.graph;
    upsertGraphTab({
      id: `${MODULE_TAB_PREFIX}${moduleId}`,
      kind: "module",
      title: module.label || moduleId,
      subtitle: "shared Skill Flow",
      moduleId,
      modulePayload: cloneConfig(normalized),
      baselineModulePayload: cloneConfig(normalized),
      graph: flowGraph,
      baselineGraph: cloneConfig(flowGraph),
      fixed: false,
      dirty: false,
    });
    activeGraphTabId = `${MODULE_TAB_PREFIX}${moduleId}`;
    renderGraph(flowGraph);
    log(`Opened ${moduleId} shared Skill Flow runtime projection.`, "ok");
    return;
  }
  if (moduleId !== "equipment") showRuntimeEquipmentFlowWorkspace(false);
  renderModuleGraph(normalized);
  const graph = modulePayloadToGraph(normalized);
  upsertGraphTab({
    id: `${MODULE_TAB_PREFIX}${moduleId}`,
    kind: "module",
    title: module.label || moduleId,
    subtitle: "agent internal map",
    moduleId,
    modulePayload: cloneConfig(normalized),
    baselineModulePayload: cloneConfig(normalized),
    graph,
    baselineGraph: cloneConfig(graph),
    fixed: false,
    dirty: false,
  });
  activeGraphTabId = `${MODULE_TAB_PREFIX}${moduleId}`;
  renderGraph(graph);
  log(`Opened ${moduleId} internal graph tab. Save Module Version to activate changes.`, "ok");
}

function runtimeComputerUseFormValues() {
  const form = document.getElementById("ide-computer-use-settings-form");
  if (!form || form.dataset.profileId !== runtimeEquipmentFlowProfileId) return null;
  return {
    mode: document.getElementById("ide-equipment-execution-mode")?.value || "skill_flow",
    maxTurns: document.getElementById("ide-computer-use-max-turns")?.value || "64",
    requestTimeout: document.getElementById("ide-computer-use-request-timeout")?.value || "120",
    frameMaxAge: document.getElementById("ide-computer-use-frame-max-age")?.value || "150",
  };
}

function captureRuntimeComputerUseDraft(dirty = false) {
  const values = runtimeComputerUseFormValues();
  if (!values) return;
  if (dirty) runtimeComputerUseSettingsStatus = null;
  const fieldIds = new Set([
    "ide-equipment-execution-mode",
    "ide-computer-use-max-turns",
    "ide-computer-use-request-timeout",
    "ide-computer-use-frame-max-age",
  ]);
  const active = document.activeElement;
  const focusId = fieldIds.has(active?.id) ? active.id : "";
  const previous = runtimeComputerUseDraft?.profileId === runtimeEquipmentFlowProfileId ? runtimeComputerUseDraft : null;
  runtimeComputerUseDraft = {
    profileId: runtimeEquipmentFlowProfileId,
    dirty: Boolean(dirty || previous?.dirty),
    values,
    focusId,
    selectionStart: Number.isInteger(active?.selectionStart) ? active.selectionStart : null,
    selectionEnd: Number.isInteger(active?.selectionEnd) ? active.selectionEnd : null,
  };
}

function resetRuntimeComputerUseDraft() {
  runtimeComputerUseDraft = null;
}

function runtimeComputerUseValuesForRender(settings) {
  if (runtimeComputerUseDraft?.profileId === runtimeEquipmentFlowProfileId && runtimeComputerUseDraft.dirty) {
    return {...runtimeComputerUseDraft.values};
  }
  const value = settings && typeof settings === "object" ? settings : {};
  const limits = value.computer_use && typeof value.computer_use === "object" ? value.computer_use : {};
  return {
    mode: value.execution_mode === "computer_use" ? "computer_use" : "skill_flow",
    maxTurns: String(limits.max_turns ?? 64),
    requestTimeout: String(limits.request_timeout_s ?? 120),
    frameMaxAge: String(limits.frame_max_age_s ?? 150),
  };
}

function restoreRuntimeComputerUseDraftFocus() {
  if (runtimeComputerUseDraft?.profileId !== runtimeEquipmentFlowProfileId || !runtimeComputerUseDraft.focusId) return;
  const field = document.getElementById(runtimeComputerUseDraft.focusId);
  if (!field) return;
  field.focus();
  if (typeof field.setSelectionRange === "function" && runtimeComputerUseDraft.selectionStart !== null) {
    field.setSelectionRange(runtimeComputerUseDraft.selectionStart, runtimeComputerUseDraft.selectionEnd);
  }
}

function bindRuntimeComputerUseDraftControls() {
  const ids = [
    "ide-equipment-execution-mode",
    "ide-computer-use-max-turns",
    "ide-computer-use-request-timeout",
    "ide-computer-use-frame-max-age",
  ];
  ids.forEach((id) => {
    const field = document.getElementById(id);
    field?.addEventListener("input", () => captureRuntimeComputerUseDraft(true));
    field?.addEventListener("change", () => captureRuntimeComputerUseDraft(true));
    field?.addEventListener("focus", () => captureRuntimeComputerUseDraft(false));
  });
  restoreRuntimeComputerUseDraftFocus();
}

async function saveRuntimeComputerUseSettings() {
  const savedProfileId = runtimeEquipmentFlowProfileId;
  let loadGeneration = runtimeEquipmentFlowLoadGeneration;
  const saveGeneration = ++runtimeComputerUseSaveGeneration;
  const isCurrent = () => savedProfileId === runtimeEquipmentFlowProfileId
    && loadGeneration === runtimeEquipmentFlowLoadGeneration
    && saveGeneration === runtimeComputerUseSaveGeneration;
  const form = document.getElementById("ide-computer-use-settings-form");
  if (form && form.dataset.profileId !== savedProfileId) return;
  runtimeComputerUseSavePending = saveGeneration;
  try {
    const payload = window.AX4LABEquipmentComputerUseSettings.payload({
      mode: document.getElementById("ide-equipment-execution-mode")?.value,
      maxTurns: document.getElementById("ide-computer-use-max-turns")?.value,
      requestTimeout: document.getElementById("ide-computer-use-request-timeout")?.value,
      frameMaxAge: document.getElementById("ide-computer-use-frame-max-age")?.value,
    });
    await requestJson(`/api/equipment/profiles/${encodeURIComponent(savedProfileId)}/settings`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (!isCurrent()) return;
    resetRuntimeComputerUseDraft();
    runtimeComputerUseSettingsStatus = {
      profileId: savedProfileId,
      message: "Saved for the next execution. Active execution pins remain unchanged.",
    };
    const reloading = loadRuntimeEquipmentSkillFlow(savedProfileId, {preserveComputerUseDraft: false});
    loadGeneration = runtimeEquipmentFlowLoadGeneration;
    await reloading;
  } catch (error) {
    if (!isCurrent()) return;
    const status = document.getElementById("ide-computer-use-settings-status");
    if (status) status.textContent = error.message;
  } finally {
    if (runtimeComputerUseSavePending === saveGeneration) runtimeComputerUseSavePending = null;
  }
}

function renderRuntimeEquipmentSkillFlow() {
  if (!equipmentFlowOutput) return;
  const payload = runtimeEquipmentFlowPayload || {};
  const flow = payload.flow || { blocks: [] };
  const blocks = Array.isArray(flow.blocks) ? flow.blocks : [];
  const execution = payload.execution && typeof payload.execution === "object" ? payload.execution : {};
  const transitions = Array.isArray(execution.transitions) ? execution.transitions : [];
  const completed = new Set(transitions.filter(item => item.outcome !== "skipped" && item.success !== false).map((item) => String(item.node_id || "")));
  const transitionByNode = new Map(transitions.map((item) => [String(item.node_id || ""), item]));
  const visionTasks = Array.isArray(payload.vision_tasks) ? payload.vision_tasks : [];
  const visionTaskById = new Map(visionTasks.map((item) => [String(item.task_id || ""), item]));
  const activeNode = String(execution.active_node || "");
  const settings = payload.workspace_settings && typeof payload.workspace_settings === "object" ? payload.workspace_settings : {};
  const formValues = runtimeComputerUseValuesForRender(settings);
  const cuReadiness = payload.computer_use_readiness && typeof payload.computer_use_readiness === "object" ? payload.computer_use_readiness : {};
  const cuBlockers = Array.isArray(cuReadiness.blockers) ? cuReadiness.blockers : [];
  const computerUseSettingsStatus = runtimeComputerUseSettingsStatus?.profileId === runtimeEquipmentFlowProfileId
    ? runtimeComputerUseSettingsStatus.message
    : "Settings are unchanged.";
  const profileOptions = runtimeEquipmentProfiles.map((profile) => `<option value="${escapeHtml(profile.profile_id)}" ${profile.profile_id === runtimeEquipmentFlowProfileId ? "selected" : ""}>${escapeHtml(profile.label || profile.profile_id)}</option>`).join("");
  equipmentFlowOutput.innerHTML = `
    <section class="runtime-equipment-skill-flow" data-runtime-projection="equipment-skill-flow">
      <div class="panel-title-row runtime-ide-subtitle">
        <div><h3>Canonical Equipment Flow</h3><span class="hint">Read-only projection · edit in Agent Manager</span></div>
        <div class="button-row">
          <label>Equipment profile
            <select id="ide-equipment-flow-profile" class="text-input" ${profileOptions ? "" : "disabled"}>
              ${runtimeEquipmentProfiles.some(p => p.profile_id === runtimeEquipmentFlowProfileId) ? "" :
                `<option value="" disabled selected>${escapeHtml(runtimeEquipmentFlowProfileId || "Profile")} · not listed</option>`}
              ${profileOptions}
            </select>
          </label>
        </div>
      </div>
      <div class="runtime-equipment-flow-list">
        ${blocks.length ? blocks.map((block, index) => {
          const skillNode = `${block.id}.skill`;
          const visionNode = `${block.id}.vision`;
          const visionTransition = transitionByNode.get(visionNode) || {};
          const visionTaskId = String(visionTransition.vision_task_id || block.vision?.task_id || "");
          const visionTask = visionTaskById.get(visionTaskId) || {};
          const visionTaskLabel = String(visionTransition.vision_task_label || visionTransition.task_label || visionTask.label || visionTaskId || "Unbound Vision Task");
          const skillState = completed.has(skillNode) ? "complete" : transitionByNode.get(skillNode)?.outcome === "skipped" ? "skipped" : activeNode === skillNode ? "active" : "waiting";
          const visionState = completed.has(visionNode) ? "complete" : activeNode === visionNode ? "active" : "waiting";
          return `<article class="runtime-module-step" data-runtime-flow-block="${escapeHtml(block.id)}">
            <strong>${String(index + 1).padStart(2, "0")} · ${escapeHtml(block.agentic?.task || block.label || block.id)}</strong>
            <span>Skill ${escapeHtml(block.skill?.skill_id || "-")}@${escapeHtml(block.skill?.skill_version || "-")} · ${escapeHtml(skillState)}</span>
            <span>Agentic Task · completed=${escapeHtml(block.agentic?.completed || "next")} · failed=${escapeHtml(block.agentic?.failed || "__blocked__")}</span>
            ${(block.branches || []).map(branch => `<span>↳ No-contact branch · ${branch.enabled === false ? "Disabled" : escapeHtml(blocks.find(item => item.id === branch.target)?.label || (branch.target === "__stopped__" ? "Stop without results" : branch.target))}</span>`).join("")}
            <span>Vision ${block.vision?.enabled ? `${escapeHtml(visionTaskLabel)} · ${escapeHtml(visionTransition.outcome || visionState)}` : "disabled"}</span>
          </article>`;
        }).join("") : `<div class="runtime-module-empty">No bound flow. Open Agent Manager to add a Skill block.</div>`}
      </div>
      <section id="ide-computer-use-settings-form" class="runtime-module-step" data-profile-id="${escapeHtml(runtimeEquipmentFlowProfileId)}" aria-label="Computer-use next execution settings">
        <strong>Computer-use settings · next execution only</strong>
        <label>Mode <select id="ide-equipment-execution-mode" class="text-input"><option value="skill_flow" ${formValues.mode !== "computer_use" ? "selected" : ""}>Skill flow (legacy)</option><option value="computer_use" ${formValues.mode === "computer_use" ? "selected" : ""}>Computer use</option></select></label>
        <label>Max turns <input id="ide-computer-use-max-turns" class="text-input" type="number" min="1" max="256" step="1" value="${escapeHtml(formValues.maxTurns)}"></label>
        <label>Request timeout (seconds) <input id="ide-computer-use-request-timeout" class="text-input" type="number" min="1" max="300" step="0.1" value="${escapeHtml(formValues.requestTimeout)}"></label>
        <label>Frame max age (seconds) <input id="ide-computer-use-frame-max-age" class="text-input" type="number" min="1" max="600" step="0.1" value="${escapeHtml(formValues.frameMaxAge)}"></label>
        <button id="ide-save-computer-use-settings" class="btn tiny primary" type="button">Save Settings</button>
        <p id="ide-computer-use-settings-status" class="hint" role="status">${escapeHtml(computerUseSettingsStatus)}</p>
        <p id="ide-computer-use-readiness" class="hint" role="status">${cuReadiness.ready ? "Ready · worker, endpoint vision, Skill policy, and postconditions are available." : `Unavailable · ${escapeHtml(cuBlockers.map((item) => item.message || item.code).join(" · ") || "select an exact deployed Skill")}`}</p>
      </section>
      <p id="ide-equipment-flow-status" class="hint">${payload.readiness?.ready ? "Ready for Agent execution." : "Draft requires at least one exact deployed Skill."}</p>
    </section>`;
  document.getElementById("ide-equipment-flow-profile")?.addEventListener("change", (event) => loadRuntimeEquipmentSkillFlow(event.target.value).catch((err) => log(String(err), "error")));
  document.getElementById("ide-save-computer-use-settings")?.addEventListener("click", saveRuntimeComputerUseSettings);
  bindRuntimeComputerUseDraftControls();
}

async function loadRuntimeEquipmentSkillFlow(profileId = "utm_windows_v1", options = {}) {
  const nextProfileId = profileId || "utm_windows_v1";
  if (options.passive && nextProfileId === runtimeEquipmentFlowProfileId
      && (runtimeEquipmentFlowLoadPending !== null || runtimeComputerUseSavePending !== null)) return;
  const generation = ++runtimeEquipmentFlowLoadGeneration;
  runtimeEquipmentFlowLoadPending = generation;
  const isCurrent = () => generation === runtimeEquipmentFlowLoadGeneration && nextProfileId === runtimeEquipmentFlowProfileId;
  const profileChanged = nextProfileId !== runtimeEquipmentFlowProfileId;
  const preserveComputerUseDraft = options.preserveComputerUseDraft !== false;
  if (profileChanged || !preserveComputerUseDraft) {
    resetRuntimeComputerUseDraft();
    if (profileChanged) runtimeComputerUseSettingsStatus = null;
  }
  else captureRuntimeComputerUseDraft(false);
  runtimeEquipmentFlowProfileId = nextProfileId;
  try {
    const [profilesPayload, flowPayload] = await Promise.all([
      requestJson("/api/equipment/profiles"),
      requestJson(`/api/modules/equipment/equipment-skill-flow?profile_id=${encodeURIComponent(nextProfileId)}`),
    ]);
    if (!isCurrent()) return;
    const firstBlock = Array.isArray(flowPayload.flow?.blocks) ? flowPayload.flow.blocks[0] : null;
    const skill = firstBlock?.skill && typeof firstBlock.skill === "object" ? firstBlock.skill : {};
    const readinessQuery = new URLSearchParams();
    if (skill.skill_id) readinessQuery.set("skill_id", String(skill.skill_id));
    if (skill.skill_version) readinessQuery.set("version", String(skill.skill_version));
    const readinessSuffix = readinessQuery.toString() ? `?${readinessQuery.toString()}` : "";
    flowPayload.computer_use_readiness = await requestJson(`/api/equipment/profiles/${encodeURIComponent(nextProfileId)}/computer-use-readiness${readinessSuffix}`);
    if (!isCurrent()) return;
    if (preserveComputerUseDraft) captureRuntimeComputerUseDraft(false);
    runtimeEquipmentProfiles = Array.isArray(profilesPayload.profiles) ? profilesPayload.profiles : [];
    runtimeEquipmentFlowPayload = flowPayload;
    renderRuntimeEquipmentSkillFlow();
    const tab = graphTabs.find((item) => item.id === `${MODULE_TAB_PREFIX}equipment`);
    const catalogBacked = Boolean(tab?.modulePayload?.module?.execution_graph || tab?.modulePayload?.execution_graph);
    if (tab && !catalogBacked) {
      tab.graph = flowPayload.graph;
      tab.baselineGraph = cloneConfig(flowPayload.graph);
      tab.dirty = false;
    }
    if (activeGraphTabId === `${MODULE_TAB_PREFIX}equipment` && !catalogBacked) renderGraph(flowPayload.graph);
    return flowPayload;
  } catch (error) {
    if (!isCurrent()) return;
    throw error;
  } finally {
    if (runtimeEquipmentFlowLoadPending === generation) runtimeEquipmentFlowLoadPending = null;
  }
}

function focusModuleForNode(nodeId) {
  const node = findNodeById(nodeId);
  if (activeGraphTab()?.kind === "bridges") {
    if (node?.kind === "bridge") openDeviceBridgeInternal(node.metadata.bridge_id, node.label);
    return;
  }
  if (node?.kind === "bridge") return openPackageCompositionView("bridges");
  if (!node?.module_id) return;
  const moduleId = String(node.module_id).split("/").pop();
  if (!moduleId) return;
  const hasModuleOption = moduleSelect ? Array.from(moduleSelect.options).some((option) => option.value === moduleId) : false;
  if (hasModuleOption) moduleSelect.value = moduleId;
  openModuleGraphTab(moduleId).catch((err) => log(String(err), "error"));
}

function populateTransitionEditor(graph) {
  const stages = graphStages(graph);
  const options = stages.map((stage) => `<option value="${escapeHtml(stage)}">${escapeHtml(stage)}</option>`).join("");
  transitionSource.innerHTML = options;
  transitionTarget.innerHTML = options;
  if (activeRuntimeEdge?.source) {
    transitionSource.value = activeRuntimeEdge.source;
    transitionTarget.value = activeRuntimeEdge.target || graph.transitions?.[activeRuntimeEdge.source] || transitionTarget.value;
    setTransitionConditionControls(activeRuntimeEdge.condition || "default", transitionTarget.value);
    updateTransitionConditionPlaceholder();
    renderEdgeRoutePreview(graph);
    return;
  }
  const selected = findNodeById(selectedNodeId);
  if (selected?.stage) {
    transitionSource.value = selected.stage;
    transitionTarget.value = graph.transitions?.[selected.stage] || transitionTarget.value;
  } else {
    const source = transitionSource.value || stages[0] || "";
    transitionSource.value = source;
    transitionTarget.value = graph.transitions?.[source] || transitionTarget.value;
  }
  setTransitionConditionControls("default", transitionTarget.value);
  updateTransitionConditionPlaceholder();
  renderEdgeRoutePreview(graph);
}

function handleTransitionSourceChange() {
  let graph = activeGraph;
  try {
    graph = parseGraphEditor();
  } catch (_err) {
    graph = activeGraph || {};
  }
  const source = transitionSource?.value || "";
  if (source && transitionTarget && graph?.transitions?.[source]) {
    transitionTarget.value = graph.transitions[source];
  }
  setTransitionConditionControls("default", transitionTarget?.value || "");
  updateTransitionConditionPlaceholder();
}


function isBlankGraphCanvasClick(event) {
  const target = event.target;
  if (!target || !graphCanvas?.contains(target)) return false;
  if (target.closest?.("[data-node-id], [data-port-node], [data-edge-source], button, a, input, select, textarea, summary")) return false;
  return target === graphCanvas
    || Boolean(target.closest?.(".runtime-ide-canvas-world"))
    || Boolean(target.closest?.(".runtime-ide-edge-layer"));
}

function clearGraphCanvasSelection() {
  if (isAuthoredReviewTab()) agentReviewWatch.contractReview.selectedEdge = null;
  selectedNodeId = "";
  activeRuntimeEdge = null;
  edgeConnectMode = false;
  edgeConnectSource = "";
  edgeConnectDraft = null;
  edgeDragHoverNodeId = "";
  canvasAutoSelectNode = false;
  clearTimeout(nodeClickTimer);
  renderGraph(parseGraphEditor());
  updateEdgeEditStatus();
}

function handleGraphCanvasBlankClick(event) {
  if (!isBlankGraphCanvasClick(event)) return;
  clearGraphCanvasSelection();
}

function visibleRuntimeEdge(edge, layer) {
  if (layer === "all") return true;
  if (edge.runtimeEdgeType === "logical_transition") {
    return edge.isDefault || [edge.sourceNodeId, edge.targetNodeId].includes(selectedNodeId)
      || edge.sourceStage === activeRuntimeStage
      || (edge.sourceStage === observedRuntimeEdge?.source && edge.targetStage === observedRuntimeEdge?.target);
  }
  return ({ control: ["control_overlay", "runtime_sidecar"], devices: ["device_bridge"],
    evidence: ["evidence_flow"] })[layer]?.includes(edge.runtimeEdgeType) || false;
}

function renderGraph(graph) {
  if (activeGraphTab()?.kind === "packages") {
    renderPackageComposition();
    return;
  }
  if (activeGraphTab()?.kind === "bridges" && graph?.metadata?.ide_tab_kind !== "bridges") return renderDeviceBridges();
  showPackageCompositionWorkspace(false);
  const tab = activeGraphTab();
  const review = isAuthoredReviewTab(tab);
  const contract = review ? agentReviewWatch.contractReview : null;
  const completeStudy = contract?.binding.wholeStudy && contract.step === contract.actions.length;
  const scratch = completeStudy ? null : contract?.scratch;
  graphCanvas.toggleAttribute("data-complete-study", Boolean(completeStudy));
  activeGraph = scratch ? window.RuntimeAgentReview.scratchPrefix(scratch, contract.actions, contract.step, defaultNodePosition,
    contract.binding, {...graphGeometryOptions(), collisionGapY:GRAPH_NODE_COLLISION_GAP_Y})
    : review ? tab.graph : tab?.agentReview ? graph : normalizeNodePositions(graph);
  if (tab && !review) tab.graph = activeGraph;
  graphCanvas.toggleAttribute("data-authored-scratch", Boolean(scratch));
  graphIdBadge.textContent = activeGraph.metadata?.ide_tab_kind === "module"
    ? `${activeGraph.metadata?.module_id || "module"} internal`
    : completeStudy ? "Campaign contract · Matching branches" : scratch ? "Experiment route draft" : activeGraph.id || "graph";
  setGraphJson(activeGraph);
  renderGraphTabs();
  const nodes = activeGraph.nodes || [];
  const edges = logicalGraphEdges(activeGraph);
  const selectedNodeExists = nodes.some((node) => node.id === selectedNodeId);
  if (selectedNodeId && !selectedNodeExists) {
    selectedNodeId = "";
  }
  if (!selectedNodeId && canvasAutoSelectNode && nodes.length) {
    selectedNodeId = nodes[0].id;
  }
  const transitions = activeGraph.transitions || {};
  const bounds = graphViewBounds(activeGraph);
  const controlView = activeGraph.metadata?.control_view;
  graphCanvas.toggleAttribute('data-control-canvas', Boolean(controlView || activeGraph.metadata?.read_only));
  const moduleGraph = activeGraph.metadata?.ide_tab_kind === "module";
  const executionTrace=isExecutionGraph(activeGraph)?executionTraceProjection(activeGraph):null;
  const highlight = contract?.binding.actions[contract.step - 1];
  const wiring = contract && !completeStudy ? reviewWiringProjection(activeGraph, scratch ? [] : edges, contract) : null;
  if (completeStudy) {
    const matched = contract.binding.wholeStudy;
    contract.wiringSummary = ` · Matched branches ${matched.logical_edges} · Full contract ${matched.native_nodes} nodes / ${matched.native_edges} connections`;
    if (contract.systemOrder.size) contract.wiringSummary += ` · System connections ${contract.systemStep}/${contract.systemOrder.size}`;
  }
  const legacyReview = !review && tab?.agentReview && !tab.dirty ? tab.agentReview : null;
  const wireReview = completeStudy ? contract : legacyReview;
  edgeLayer.hidden = tab?.kind !== "main" || Boolean(review || wireReview || moduleGraph || controlView);
  const reviewedPorts = completeStudy ? new Map(contract.binding.actions
    .filter(row => row.action.op === "connect" && row.status === "registered" && Number.isInteger(row.edge_index))
    .map(row => [row.edge_index, row.index])) : null;
  if (wiring) {
    contract.wiringSummary = ` · Total connections ${wiring.wires.length}` + (wiring.unplaced ? ` · Unplaced ${wiring.unplaced}` : "");
  }
  paintAgentReview(tab);
  const nodeReadinessIssues = review ? new Map() : runtimeReadinessNodeIssueMap(runtimeReadinessStatus(activeGraph));
  const edgeViews = (scratch ? [] : edges).map((edge, index) => {
      const selection = review ? contract.selectedEdge : activeRuntimeEdge;
      const selectedEdge = review ? selection?.viewIndex === index :
        selection?.source === edge.sourceStage && selection.target === edge.targetStage && (!selection.condition || selection.condition === edge.condition);
      const executedEdge=executionTrace?.edge?.source===edge.sourceStage && executionTrace.edge.target===edge.targetStage && executionTrace.edge.on===edge.condition;
      const reviewEdge = highlight?.status === "registered" && Number.isInteger(highlight.edge_index)
        && edge.contractIndex === highlight.edge_index;
      const currentSystemWire = wireReview?.systemStep > 0 && wireReview.systemOrder.get(edge.key) === wireReview.systemStep;
      const observed = !edgeLayer.hidden && observedRuntimeEdge?.source === edge.sourceStage
        && observedRuntimeEdge.target === edge.targetStage && edge.runtimeEdgeType === "logical_transition"
        && (!observedRuntimeEdge.condition || observedRuntimeEdge.condition === edge.condition);
      const activeClass = selectedEdge || executedEdge || currentSystemWire || observed ? " edge-active" : "";
      const defaultClass = edge.isDefault ? " edge-default" : " edge-candidate";
      const relation = isExecutionGraph(activeGraph) ? edge.metadata?.execution_kind : controlView && typeof AX4LABControlView !== "undefined"
        ? AX4LABControlView.relation(edge.source?.metadata?.control_area, edge.target?.metadata?.control_area) : "";
      const typeClass = ` edge-type-${classToken(edgeRuntimeType(edge))}${relation ? ` control-relation-${relation}` : ""}`;
      const moduleClass = moduleGraph ? " edge-module-flow" : "";
      const path = edgePath(edge);
      const labelPoint = edgeLabelPoint(edge);
      const label = moduleGraph && edge.isDefault
        ? `${stageDisplayLabel(edge.sourceStage)} → ${stageDisplayLabel(edge.targetStage)}`
        : edgeDisplayLabel(edge);
      const simpleDefaultLabel = edge.isDefault && ["", "default", "continue", "always"].includes(String(edge.condition || "").trim());
      const conditionalRouteLabel = edgeRuntimeType(edge) === "logical_transition" && !simpleDefaultLabel;
      const samePairCount=edges.filter(item=>item.sourceStage===edge.sourceStage && item.targetStage===edge.targetStage).length;
      const showLabel = (!review && activeGraph.metadata?.read_only) || (isExecutionGraph(activeGraph) ? samePairCount===1 || Boolean(activeClass) : (moduleGraph && !controlView) || conditionalRouteLabel || Boolean(activeClass));
      const maxLabelChars = moduleGraph ? 42 : 28;
      const labelText = label.length > maxLabelChars ? `${label.slice(0, maxLabelChars - 1)}…` : label;
      const labelWidth = isExecutionGraph(activeGraph)
        ? Math.max(44, Math.min(220, labelText.length * 6.6 + 18))
        : Math.max(moduleGraph ? 168 : 74, Math.min(moduleGraph ? 340 : 158, labelText.length * (moduleGraph ? 7.4 : 7.2) + 28));
      const labelHeight = isExecutionGraph(activeGraph) ? 20 : moduleGraph ? 24 : 22;
      const actionIndex = reviewedPorts?.get(edge.contractIndex);
      const reviewPort = actionIndex === undefined ? "" : ` data-reviewed-action="${actionIndex}"`;
      const edgeData = `data-edge-index="${index}"${reviewPort}${currentSystemWire ? ' data-review-system-current="true"' : ""}${reviewEdge ? ' data-review-edge="registered"' : ""} data-edge-source="${escapeHtml(edge.sourceStage)}" data-edge-target="${escapeHtml(edge.targetStage)}" data-edge-condition="${escapeHtml(edge.condition || "")}" data-edge-default="${edge.isDefault ? "true" : "false"}"`;
      return {
        edge,
        index,
        activeClass,
        defaultClass,
        typeClass,
        moduleClass,
        path,
        labelPoint,
        labelText,
        labelWidth,
        labelHeight,
        edgeData,
        showLabel,
        simpleDefaultLabel,
      };
    }).filter(view => edgeLayer.hidden || visibleRuntimeEdge(view.edge, edgeLayer.value));
  if (wireReview?.systemStep > 0) {
    const latest = edgeViews.find(view => wireReview.systemOrder.get(view.edge.key) === wireReview.systemStep);
    const current = document.getElementById("ide-agent-current-action");
    if (latest && current) {
      current.hidden = false;
      current.textContent = `System connections ${wireReview.systemStep}/${wireReview.systemOrder.size} · ${edgeTitle(latest.edge)}`;
    }
  }
  const labelNodes = controlView ? [...nodes, ...AX4LABControlView.internalDetails(nodes, controlView).nodes] : nodes;
  const labelPadding = isExecutionGraph(activeGraph) ? 2 : 8;
  const labelObstacles = labelNodes.map((node) => {
    const x = Number(node.position?.x || 0);
    const y = Number(node.position?.y || 0);
    return {
      left: Math.max(0, x - labelPadding),
      top: Math.max(0, y - labelPadding),
      right: x + GRAPH_NODE_WIDTH + labelPadding,
      bottom: y + GRAPH_NODE_HEIGHT + labelPadding,
    };
  });
  if(isExecutionGraph(activeGraph) && controlView) {
    for(const group of AX4LABControlView.groupBoxes(nodes,controlView)) {
      labelObstacles.push({left:group.x+8,top:group.y+6,right:group.x+group.width-8,bottom:group.y+36});
    }
  }
  const resolvedLabelPoints = new Map(GRAPH_GEOMETRY.resolveLabelCollisions(
    edgeViews.filter((view) => view.showLabel).map((view) => ({
      key: String(view.index),
      x: view.labelPoint.x,
      y: view.labelPoint.y,
      width: view.labelWidth,
      height: view.labelHeight,
      ...(isExecutionGraph(activeGraph) ? {candidates:Array.from({length:81},(_,index)=>
        GRAPH_GEOMETRY.labelPoint(view.edge,{...graphGeometryOptions(),labelT:0.1+index*0.01}))} : {}),
    })),
    { gap: isExecutionGraph(activeGraph) ? 2 : 8, obstacles: labelObstacles, maxX: bounds.width, maxY: bounds.height },
  ).map((label) => [label.key, label]));
  const edgeMarkup = edgeViews
    .filter(({edge}) => {
      if (!wireReview) return true;
      if (legacyReview && legacyReview.step < legacyReview.actions.length) return legacyReview.wires.authored.has(edge.key);
      return (wireReview.systemOrder.get(edge.key) || 0) <= wireReview.systemStep;
    })
    .map((view) => {
      const {
        edge,
        index,
        activeClass,
        defaultClass,
        typeClass,
        moduleClass,
        path,
        labelText,
        labelWidth,
        labelHeight,
        edgeData,
        showLabel,
        simpleDefaultLabel,
      } = view;
      const labelPoint = resolvedLabelPoints.get(String(index)) || view.labelPoint;
      return `
        <path class="runtime-ide-edge-hitbox" d="${path}" ${edgeData} />
        <path class="runtime-ide-edge${activeClass}${defaultClass}${typeClass}${moduleClass}${simpleDefaultLabel ? " edge-simple-default" : ""}" d="${path}" ${edgeData}>
          <title>${escapeHtml(edgeTitle(edge))}</title>
        </path>
        ${showLabel ? `<g class="runtime-ide-edge-label${activeClass}${defaultClass}${typeClass}${moduleGraph ? " edge-module-flow" : ""}" ${edgeData}>
          <title>${escapeHtml(edgeTitle(edge))}</title>
          <rect x="${labelPoint.x - labelWidth / 2}" y="${labelPoint.y - labelHeight / 2}" width="${labelWidth}" height="${labelHeight}" rx="9"></rect>
          <text x="${labelPoint.x}" y="${labelPoint.y + (isExecutionGraph(activeGraph) ? 0 : 4)}">${escapeHtml(labelText)}</text>
        </g>` : ""}
      `;
    })
    .join("");
  const nodeMarkup = nodes
    .map((node) => {
      const stage = nodeStage(node);
      const next = transitions[stage] || transitions[node.stage] || "";
      const outgoing = edges.filter((edgeItem) => edgeItem.sourceStage === stage);
      const status=executionTrace?.statuses[node.id];
      const stateClass = review ? "" : executionTrace ? status==='running'?' active':status==='done'?' visited':status==='failed'?' execution-failed':status==='cancelled'?' execution-cancelled':'' : stage === activeRuntimeStage ? " active" : visitedRuntimeStages.has(stage) ? " visited" : "";
      const reviewNode = scratch && highlight ? [highlight.action.stage,highlight.action.source,highlight.action.target].includes(node.id)
        : highlight?.node_ids.includes(node.id);
      const selectedClass = node.id === selectedNodeId ? " selected" : "";
      const edgeActiveClass = (review ? contract.selectedEdge : activeRuntimeEdge)?.source === stage ? " edge-active" : "";
      const connectSourceClass = edgeConnectSource === stage || edgeConnectDraft?.sourceNodeId === node.id ? " connect-source" : "";
      const readinessIssue = nodeReadinessIssues.get(node.id) || null;
      const readinessClass = review ? "" : readinessIssue ? ` readiness-${readinessIssue.level}` : " readiness-ok";
      const extraRouteCount = Math.max(0, outgoing.length - (next ? 1 : 0));
      const edge = scratch ? (node.kind === "capability" ? node.description : "Boundary · " + node.kind)
        : activeGraph.metadata?.read_only ? node.metadata.structure_kind : next
        ? `${stageDisplayLabel(stage)} -> ${stageDisplayLabel(next)}${extraRouteCount > 0 ? ` · +${extraRouteCount}` : ""}`
        : outgoing.length
          ? `${outgoing.length} route candidate${outgoing.length > 1 ? "s" : ""}`
          : node.handler;
      const routeBadge = outgoing.length > 1 && (review || !activeGraph.metadata?.read_only) ? `<em class="runtime-ide-node-route-count" title="${escapeHtml(outgoing.length)} outgoing runtime routes">${escapeHtml(outgoing.length)} routes</em>` : "";
      const readinessBadge = readinessIssue ? `<em class="runtime-node-readiness-badge ${escapeHtml(readinessIssue.level)}" title="${escapeHtml(runtimeReadinessIssueTitle(readinessIssue))}">${escapeHtml(runtimeReadinessIssueLabel(readinessIssue))}</em>` : "";
      const runtimePlane = nodeRuntimePlane(node);
      const nodeKindClass = ` kind-${classToken(node.kind || "runtime")}`;
      const nodePlaneClass = ` plane-${classToken(runtimePlane)}`;
      const nonExecutableBadge = node.metadata?.runtime_node ? `<em class="runtime-node-plane-badge" title="${escapeHtml(node.description || runtimePlane)}">${escapeHtml(node.metadata.runtime_node)}</em>` : "";
      const outputCount = asArray(node.metadata?.outputs).length;
      const outputBadge = outputCount ? `<em class="runtime-node-output-badge" title="${escapeHtml(asArray(node.metadata?.outputs).join(", "))}">${escapeHtml(outputCount)} out</em>` : "";
      const role = scratch ? node.metadata.authored_role : "";
      const icon = node.metadata?.icon || (role === "capability" || role === "guard" ? moduleIconName({id:node.id})
        : role === "entry" ? "play" : node.kind) || "node";
      const x = Number(node.position?.x || 0);
      const y = Number(node.position?.y || 0);
      const ports = PORT_SIDES.map((side) => `<span class="runtime-ide-port runtime-ide-port-${side}" data-port-node="${escapeHtml(node.id)}" data-port-stage="${escapeHtml(stage)}" data-port-side="${side}" title="${escapeHtml(stage)} ${side} port"></span>`).join("");
      return `
        <button class="runtime-ide-node${stateClass}${selectedClass}${edgeActiveClass}${connectSourceClass}${readinessClass}${nodeKindClass}${nodePlaneClass}" data-control-area="${escapeHtml(node.metadata?.control_area || '')}"${reviewNode ? ' data-review-node="' + highlight.status + '"' : ""}${wiring?.authoredNodes.has(node.id) ? ' data-authored-node-index="' + wiring.authoredNodes.get(node.id) + '"' : ""} ${role ? 'data-authored-role="' + escapeHtml(role) + '"' : ''} data-node-id="${escapeHtml(node.id)}" data-node-stage="${escapeHtml(stage)}" type="button" style="left:${x}px;top:${y}px;">
          ${ports}
          ${runtimeNodeIconMarkup(icon)}
          ${routeBadge}
          ${readinessBadge}
          ${nonExecutableBadge}
          ${outputBadge}
          ${node.metadata?.llm_decision ? `<em class="runtime-control-llm">${node.metadata?.control_area === 'high' ? 'LLM' : 'LLM call'}</em>` : ''}
          <span class="runtime-ide-node-copy">
            <strong title="${escapeHtml(node.metadata?.display_label || node.label || node.id)}">${escapeHtml(node.metadata?.display_label || node.label || node.id)}</strong>
            <small title="${escapeHtml(edge)}">${escapeHtml(isExecutionGraph(activeGraph)?`${node.area} · ${node.handler}`:node.metadata?.control_area ? `${node.metadata.control_area} · ${node.metadata.module_step_phase === 'pre_execution' ? 'pre' : 'step'} ${Number(node.metadata.module_step_index) + 1}` : edge)}</small>
          </span>
        </button>
      `;
    })
    .join("");
  graphCanvas.innerHTML = `
    <div class="wb-map-extent">
    <div class="runtime-ide-canvas-world" style="width:${bounds.width}px;height:${bounds.height}px;">
      <svg class="runtime-ide-edge-layer" viewBox="0 0 ${bounds.width} ${bounds.height}" ${review || controlView || activeGraph.metadata?.read_only ? `style="width:${bounds.width}px;height:${bounds.height}px" aria-label="${review ? "Proposed experiment route" : "Code-owned internal relationships"}"`:''} aria-hidden="${review || controlView || activeGraph.metadata?.read_only ? 'false':'true'}">
        <defs>
          <marker id="ide-arrow" markerWidth="14" markerHeight="12" refX="9.8" refY="5" orient="auto" markerUnits="userSpaceOnUse" overflow="visible">
            <path d="M0,0 L10,5 L0,10 L2.4,5 z" fill="context-stroke" stroke="none"></path>
          </marker>
          <marker id="ide-arrow-module" markerWidth="18" markerHeight="14" refX="13.4" refY="6" orient="auto" markerUnits="userSpaceOnUse" overflow="visible">
            <path d="M0,1 L13.6,6 L0,11 L3.2,6 z" fill="context-stroke" stroke="none"></path>
          </marker>
        </defs>
        ${controlView && typeof AX4LABControlView !== "undefined" ? AX4LABControlView.backdrop(nodes, controlView, {selected:selectedNodeId}) : ''}
        ${wiring ? wiring.references.map(edge => `<path class="ide-review-reference" data-review-reference-edge="${edge.index}" d="${edgePath(edge)}"><title>${escapeHtml(`Original contract · ${edge.kind} · ${edge.source.id} → ${edge.target.id}`)}</title></path>`).join("") : ""}
        ${edgeMarkup}
        ${wiring ? reviewWiringMarkup(wiring, contract.step, contract.selectedEdge?.authoredIndex, contract.operatorRevision?.action_changes) : ""}
      </svg>
      ${nodeMarkup}
    </div>
    </div>
    ${scratch && !wiring.wires.length ? "" : edgeLegendMarkup(scratch ? [] : edges, moduleGraph, wiring)}
  `;
  if (graphViewportTab !== activeGraphTabId) {
    graphViewportTab = activeGraphTabId;
    graphAutoFit = true;
  }
  bindGraphLegendDrag();
  if (controlView && typeof AX4LABControlView !== "undefined") {
    const legend = graphCanvas.querySelector('[data-edge-legend] .runtime-ide-edge-legend-list');
    if (legend) {
      legend.innerHTML = AX4LABControlView.legend(controlView);
      legend.parentElement.dataset.controlLegend = '1';
      legend.parentElement.querySelector('.runtime-ide-edge-legend-head small').textContent = '5 areas · execution + internals';
    }
  }
  layoutGraphViewport();
  if (wiring) graphCanvas.querySelectorAll("[data-authored-action-index]").forEach(el => {
    const inspect = event => {
      event.preventDefault();
      event.stopPropagation();
      const actionIndex = Number(el.dataset.authoredActionIndex) - 1;
      const item = contract.binding.actions[actionIndex];
      if (contract.working || !item || item.index !== actionIndex || actionIndex >= contract.step) return;
      contract.selectedEdge = {source:item.action.source, authoredIndex:actionIndex};
      selectedNodeId = scratch ? item.action.source : item.node_ids[0];
      renderGraph(tab.graph);
      if (event.type === "keydown") graphCanvas.querySelector(`[data-authored-action-index="${actionIndex + 1}"]`)?.focus();
    };
    el.addEventListener("pointerdown", event => event.stopPropagation());
    el.addEventListener("click", inspect);
    el.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") inspect(event); });
  });
  graphCanvas.querySelectorAll('[data-implementation-owner]').forEach(el=>{
    const inspect=event=>{
      event.stopPropagation();
      const detailId=el.dataset.implementationNode;
      selectNode(el.dataset.implementationOwner);
      if(event.type==='keydown') {
        [...graphCanvas.querySelectorAll('[data-implementation-node]')].find(node=>node.dataset.implementationNode===detailId)?.focus();
      }
    };
    el.addEventListener('click',inspect);
    el.addEventListener('keydown',event=>{if(event.key==='Enter' || event.key===' '){event.preventDefault();inspect(event);}});
    el.addEventListener('pointerdown',event=>event.stopPropagation());
  });
  graphCanvas.querySelectorAll("[data-node-id]").forEach((el) => {
    const nodeId = el.getAttribute("data-node-id") || "";
    el.addEventListener("pointerdown", (event) => beginNodeDrag(event, nodeId));
    el.addEventListener("click", (event) => {
      if (suppressNextNodeClick) {
        suppressNextNodeClick = false;
        return;
      }
      if (event.detail > 1) return;
      clearTimeout(nodeClickTimer);
      nodeClickTimer = setTimeout(() => handleGraphNodeClick(nodeId), 190);
    });
    const target = nodes.find(node => node.id === nodeId);
    if (target?.module_id && tab?.kind === "main" && !review) {
      el.title = (target.label || nodeId) + " · Enter to open module";
      el.setAttribute("aria-keyshortcuts", "Enter");
      el.addEventListener("keydown", event => {
        if (event.key !== "Enter") return;
        event.preventDefault();
        clearTimeout(nodeClickTimer);
        focusModuleForNode(nodeId);
      });
    }
    el.addEventListener("dblclick", (event) => {
      event.preventDefault();
      clearTimeout(nodeClickTimer);
      focusModuleForNode(nodeId);
    });
  });
  graphCanvas.querySelectorAll("[data-port-node]").forEach((el) => {
    el.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      event.stopPropagation();
      beginPortConnect(el.getAttribute("data-port-node") || "", el.getAttribute("data-port-side") || "right", event);
    });
  });
  graphCanvas.querySelectorAll("[data-edge-source]").forEach((el) => {
    if (el.matches("path.runtime-ide-edge[data-reviewed-action]")) {
      el.setAttribute("tabindex", "0");
      el.setAttribute("role", "button");
      el.setAttribute("aria-label", agentActionLabel(contract.actions[Number(el.dataset.reviewedAction)]));
      el.addEventListener("keydown", event => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        el.dispatchEvent(new MouseEvent("click", {bubbles:true}));
        graphCanvas.querySelector(`path.runtime-ide-edge[data-reviewed-action="${el.dataset.reviewedAction}"]`)?.focus();
      });
    }
    el.addEventListener("click", () => {
      canvasAutoSelectNode = true;
      const source = el.getAttribute("data-edge-source") || "";
      const target = el.getAttribute("data-edge-target") || "";
      transitionSource.value = source;
      transitionTarget.value = target;
      const condition = el.getAttribute("data-edge-condition") || "";
      if (review) {
        contract.selectedEdge = { source, viewIndex:Number(el.getAttribute("data-edge-index")) };
        if (el.hasAttribute("data-reviewed-action")) contract.selectedEdge.authoredIndex = Number(el.dataset.reviewedAction);
        selectedNodeId = activeGraph.stage_dispatch?.[source] || source;
        renderGraph(tab.graph);
        return;
      }
      globalThis.AX4LABWorkbench?.inspect("routes", true);
      activeRuntimeEdge = { source, target, condition };
      updateEdgeEditStatus();
      renderGraph(parseGraphEditor());
      log(`Selected edge ${source} -> ${target}${condition ? ` (${condition})` : ""}`);
    });
  });
  populateTransitionEditor(activeGraph);
  renderNodeInspector();
  renderMiniMap(activeGraph, bounds);
  renderGraphExplorer(activeGraph);
  renderRuntimeHeader();
  renderActivationChecklist();
  renderRuntimeReadinessPanel();
  syncRuntimeIdeState();
}

function clientToWorldPoint(event) {
  const world = graphCanvas.querySelector(".runtime-ide-canvas-world");
  const canvasRect = graphCanvas.getBoundingClientRect();
  const worldRect = world?.getBoundingClientRect() || canvasRect;
  const scale = editorScale();
  return {
    x: Math.max(0, (event.clientX - worldRect.left) / (graphZoom * scale)),
    y: Math.max(0, (event.clientY - worldRect.top) / (graphZoom * scale)),
    canvasX: (event.clientX - canvasRect.left) / scale + graphCanvas.scrollLeft,
    canvasY: (event.clientY - canvasRect.top) / scale + graphCanvas.scrollTop,
  };
}

function elementContainsPoint(element, event) {
  if (!element || !event) return false;
  const rect = element.getBoundingClientRect();
  return event.clientX >= rect.left && event.clientX <= rect.right && event.clientY >= rect.top && event.clientY <= rect.bottom;
}

function canvasNodeElementFromPoint(event) {
  const elements = typeof document.elementsFromPoint === "function"
    ? document.elementsFromPoint(event.clientX, event.clientY)
    : [document.elementFromPoint(event.clientX, event.clientY)].filter(Boolean);
  for (const element of elements) {
    const node = element?.closest?.("[data-node-id]");
    if (node && graphCanvas.contains(node)) return node;
  }
  const candidates = Array.from(graphCanvas.querySelectorAll("[data-node-id]"));
  return candidates.find((node) => elementContainsPoint(node, event)) || null;
}

function expandedNodeElementFromPoint(event, margin = 34) {
  const exact = canvasNodeElementFromPoint(event);
  if (exact) return exact;
  const candidates = Array.from(graphCanvas.querySelectorAll("[data-node-id]"));
  return candidates.find((node) => {
    const rect = node.getBoundingClientRect();
    return event.clientX >= rect.left - margin
      && event.clientX <= rect.right + margin
      && event.clientY >= rect.top - margin
      && event.clientY <= rect.bottom + margin;
  }) || null;
}

function canvasPortElementFromPoint(event) {
  const elements = typeof document.elementsFromPoint === "function"
    ? document.elementsFromPoint(event.clientX, event.clientY)
    : [document.elementFromPoint(event.clientX, event.clientY)].filter(Boolean);
  for (const element of elements) {
    const port = element?.closest?.("[data-port-node]");
    if (port && graphCanvas.contains(port)) return port;
  }
  const candidates = Array.from(graphCanvas.querySelectorAll("[data-port-node]"));
  return candidates.find((port) => elementContainsPoint(port, event)) || null;
}

function setTrashZoneVisible(visible, active = false) {
  if (!trashZone) return;
  trashZone.classList.toggle("visible", Boolean(visible));
  trashZone.classList.toggle("active", Boolean(active));
  trashZoneHover = Boolean(active);
}

function updateTrashZoneHover(event) {
  if (!trashZone?.classList.contains("visible")) return false;
  const active = elementContainsPoint(trashZone, event);
  setTrashZoneVisible(true, active);
  return active;
}

function ensureConnectionPreview() {
  let preview = graphCanvas.querySelector(".runtime-ide-connection-preview");
  if (preview) return preview;
  const edgeLayer = graphCanvas.querySelector(".runtime-ide-edge-layer");
  if (!edgeLayer) return null;
  preview = document.createElementNS("http://www.w3.org/2000/svg", "path");
  preview.setAttribute("class", "runtime-ide-connection-preview");
  edgeLayer.appendChild(preview);
  return preview;
}

function connectionDragPlan(target = null) {
  if (!edgeDrag) return { valid: false, label: "No active connection", detail: "Drag from a node port to begin.", sourceStage: "", targetStage: "", condition: "" };
  const graph = parseGraphEditor();
  const sourceNode = graph.nodes?.find((node) => node.id === edgeDrag.sourceNodeId);
  const sourceStage = sourceNode ? nodeStage(sourceNode) : edgeDrag.sourceStage || edgeConnectSource || edgeDrag.sourceNodeId;
  if (!target?.nodeId) {
    return { valid: false, label: "Choose target node", detail: `${sourceStage} ready; drop on another node or its port.`, sourceStage, targetStage: "", condition: "" };
  }
  const targetNode = graph.nodes?.find((node) => node.id === target.nodeId);
  const targetStage = targetNode ? nodeStage(targetNode) : target.nodeId;
  if (!targetNode || target.nodeId === edgeDrag.sourceNodeId || targetStage === sourceStage) {
    return { valid: false, label: "Invalid target", detail: "Self connections are ignored; choose a different stage.", sourceStage, targetStage, condition: "" };
  }
  const defaultTarget = graph.transitions?.[sourceStage] || "";
  if (isExecutionGraph(graph)) {
    const condition=AX4LABExecutionEditor.nextOutcome(graph,sourceStage);
    return {valid:Boolean(condition),makeDefault:false,label:`Route outcome: ${condition}`,detail:`${sourceStage} → ${targetStage}; Validate checks the route.`,sourceStage,targetStage,condition};
  }
  const makeDefault = !defaultTarget || defaultTarget === targetStage;
  const condition = makeDefault ? "default" : `next_stage:${targetStage}`;
  const label = makeDefault ? "Create default route" : "Add candidate route";
  const detail = makeDefault
    ? `graph.transitions[${sourceStage}] -> ${targetStage}`
    : `default stays ${defaultTarget}; condition ${condition}`;
  return { valid: true, makeDefault, label, detail, sourceStage, targetStage, condition, defaultTarget };
}

function ensureConnectionTooltip() {
  let tooltip = graphCanvas.querySelector(".runtime-ide-connection-tooltip");
  if (tooltip) return tooltip;
  tooltip = document.createElement("div");
  tooltip.className = "runtime-ide-connection-tooltip";
  graphCanvas.appendChild(tooltip);
  return tooltip;
}

function updateConnectionTooltip(event, target = null) {
  if (!edgeDrag) return;
  const tooltip = ensureConnectionTooltip();
  const plan = connectionDragPlan(target);
  const point = clientToWorldPoint(event);
  tooltip.className = `runtime-ide-connection-tooltip ${plan.valid ? "valid" : "invalid"} ${plan.makeDefault ? "default" : "candidate"}`;
  tooltip.style.left = `${Math.max(10, point.canvasX + 16)}px`;
  tooltip.style.top = `${Math.max(10, point.canvasY + 16)}px`;
  tooltip.innerHTML = `
    <strong>${escapeHtml(plan.label)}</strong>
    <span>${escapeHtml(plan.targetStage ? `${plan.sourceStage} -> ${plan.targetStage}` : plan.sourceStage || "source")}</span>
    <small>${escapeHtml(plan.detail)}</small>
  `;
}

function updateConnectionPreview(event, target = null) {
  if (!edgeDrag) return;
  const preview = ensureConnectionPreview();
  if (!preview) return;
  const point = clientToWorldPoint(event);
  const sourceNode = findNodeById(edgeDrag.sourceNodeId);
  const sourcePoint = sourceNode ? portPoint(sourceNode, edgeDrag.sourceSide) : edgeDrag.startPoint;
  const bend = Math.max(44, Math.min(180, Math.abs(point.x - sourcePoint.x) / 2));
  preview.setAttribute("d", `M ${sourcePoint.x} ${sourcePoint.y} C ${sourcePoint.x + bend} ${sourcePoint.y}, ${point.x - bend} ${point.y}, ${point.x} ${point.y}`);
  updateConnectionTooltip(event, target);
}

function clearEdgeDragTarget() {
  graphCanvas.querySelectorAll(".runtime-ide-node.connect-target").forEach((node) => node.classList.remove("connect-target"));
  edgeDragHoverNodeId = "";
}

function highlightEdgeDragTarget(nodeId = "") {
  const cleanNodeId = String(nodeId || "");
  if (cleanNodeId === edgeDragHoverNodeId) return;
  clearEdgeDragTarget();
  if (!cleanNodeId || cleanNodeId === edgeDrag?.sourceNodeId) return;
  graphCanvas.querySelector(`[data-node-id="${CSS.escape(cleanNodeId)}"]`)?.classList.add("connect-target");
  edgeDragHoverNodeId = cleanNodeId;
}

function clearConnectionPreview() {
  graphCanvas.querySelector(".runtime-ide-connection-preview")?.remove();
  graphCanvas.querySelector(".runtime-ide-connection-tooltip")?.remove();
  clearEdgeDragTarget();
}

function cancelPortConnection(message = "Connection cancelled. Drag from a port and drop on a target node.") {
  edgeDrag = null;
  edgeConnectDraft = null;
  edgeConnectSource = "";
  edgeConnectMode = false;
  edgeConnectBtn?.classList.remove("active");
  clearConnectionPreview();
  updateEdgeEditStatus(message);
  renderGraph(parseGraphEditor());
}

function beginPortConnect(nodeId, side = "right", event = null) {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  const node = graph.nodes.find((item) => item.id === nodeId);
  if (!node) return;
  const cleanSide = PORT_SIDES.includes(side) ? side : "right";
  const stage = nodeStage(node);
  edgeConnectMode = true;
  edgeConnectSource = stage;
  edgeConnectDraft = { sourceNodeId: node.id, sourceStage: stage, sourceSide: cleanSide };
  selectedNodeId = node.id;
  edgeConnectBtn?.classList.add("active");
  updateEdgeEditStatus(`Drag from ${stage}:${cleanSide} and drop on another node.`);
  if (!event) {
    renderGraph(graph);
    return;
  }
  edgeDrag = { ...edgeConnectDraft, startPoint: portPoint(node, cleanSide), moved: false };
  graphCanvas.querySelector(`[data-node-id="${CSS.escape(node.id)}"]`)?.classList.add("connect-source");
  updateConnectionPreview(event, null);
  window.addEventListener("pointermove", dragPortConnection);
  window.addEventListener("pointerup", endPortConnection, { once: true });
}

function dragPortConnection(event) {
  if (!edgeDrag) return;
  edgeDrag.moved = true;
  const target = dropTargetFromEvent(event);
  const plan = connectionDragPlan(target);
  updateConnectionPreview(event, target);
  highlightEdgeDragTarget(plan.valid ? target.nodeId : "");
  if (edgeEditStatus) {
    edgeEditStatus.textContent = plan.valid
      ? `${plan.label}: ${plan.sourceStage} -> ${plan.targetStage} · ${plan.condition}`
      : plan.detail;
  }
}

function dropTargetFromEvent(event) {
  const port = canvasPortElementFromPoint(event);
  if (port) {
    return {
      nodeId: port.getAttribute("data-port-node") || "",
      side: port.getAttribute("data-port-side") || "left",
    };
  }
  const node = expandedNodeElementFromPoint(event);
  if (node) {
    const targetNodeId = node.getAttribute("data-node-id") || "";
    const graph = parseGraphEditor();
    const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
    const sourceNode = nodes.find((item) => item.id === edgeDrag?.sourceNodeId);
    const targetNode = nodes.find((item) => item.id === targetNodeId);
    const inferred = sourceNode && targetNode ? inferPortPair(sourceNode, targetNode) : { targetSide: "left" };
    return { nodeId: targetNodeId, side: inferred.targetSide || "left" };
  }
  return null;
}

function endPortConnection(event) {
  window.removeEventListener("pointermove", dragPortConnection);
  const target = dropTargetFromEvent(event);
  const sourceSide = edgeDrag?.sourceSide || "right";
  if (!edgeDrag || !target?.nodeId) {
    cancelPortConnection("Connection cancelled. Drag from a port and drop on a target node.");
    return;
  }
  clearConnectionPreview();
  edgeDrag = null;
  finishPortConnect(target.nodeId, target.side, { keepChaining: false, sourceSide });
}

function finishPortConnect(nodeId, side = "left", options = {}) {
  if (!edgeConnectDraft) {
    beginPortConnect(nodeId, side);
    return;
  }
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  const targetNode = graph.nodes.find((item) => item.id === nodeId);
  const sourceNode = graph.nodes.find((item) => item.id === edgeConnectDraft.sourceNodeId);
  if (!sourceNode || !targetNode) return;
  if (sourceNode.id === targetNode.id) {
    cancelPortConnection("Self connection ignored. Drag to a different target node.");
    return;
  }
  const sourceStage = nodeStage(sourceNode);
  const targetStage = nodeStage(targetNode);
  graph.transitions = graph.transitions || {};
  const hadDefault = Boolean(graph.transitions[sourceStage]);
  const makeDefault = !hadDefault || graph.transitions[sourceStage] === targetStage;
  const condition = makeDefault ? "default" : `next_stage:${targetStage}`;
  const edge = syncLogicalTransitionEdge(graph, sourceStage, targetStage, {
    makeDefault,
    condition,
    sourcePort: options.sourceSide || edgeConnectDraft.sourceSide,
    targetPort: PORT_SIDES.includes(side) ? side : "left",
    autoPorts: true,
  });
  activeRuntimeEdge = edge || { source: sourceStage, target: targetStage, condition };
  selectedNodeId = targetNode.id;
  edgeConnectSource = options.keepChaining ? targetStage : "";
  edgeConnectDraft = options.keepChaining ? { sourceNodeId: targetNode.id, sourceStage: targetStage, sourceSide: "right" } : null;
  edgeConnectMode = Boolean(options.keepChaining);
  edgeConnectBtn?.classList.toggle("active", edgeConnectMode);
  setGraphJson(graph);
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
  }
  markActiveTabDirty(graph);
  const detail = makeDefault
    ? `Connected default ${sourceStage} -> ${targetStage}.`
    : `Added candidate ${sourceStage} -> ${targetStage}; default remains ${graph.transitions[sourceStage]}.`;
  updateEdgeEditStatus(detail);
  renderGraph(graph);
  log(`${detail} Validate before saving.`, "ok");
}

function beginNodeDrag(event, nodeId) {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  if (event.button !== 0 || event.target.closest("[data-port-node]")) return;
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  const node = graph.nodes.find((item) => item.id === nodeId);
  if (!node) return;
  nodeDrag = {
    nodeId,
    startX: event.clientX,
    startY: event.clientY,
    originX: Number(node.position?.x || 0),
    originY: Number(node.position?.y || 0),
    moved: false,
  };
  setTrashZoneVisible(true, false);
  window.addEventListener("pointermove", dragNode);
  window.addEventListener("pointerup", endNodeDrag, { once: true });
}

function dragNode(event) {
  if (!nodeDrag) return;
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  const node = graph.nodes.find((item) => item.id === nodeDrag.nodeId);
  if (!node) return;
  const scale = graphZoom * editorScale();
  const dx = (event.clientX - nodeDrag.startX) / scale;
  const dy = (event.clientY - nodeDrag.startY) / scale;
  node.position = { x: snapToGrid(nodeDrag.originX + dx), y: snapToGrid(nodeDrag.originY + dy) };
  setGraphJson(graph);
  const el = graphCanvas.querySelector(`[data-node-id="${CSS.escape(nodeDrag.nodeId)}"]`);
  if (el) {
    el.style.left = `${node.position.x}px`;
    el.style.top = `${node.position.y}px`;
  }
  updateTrashZoneHover(event);
  nodeDrag.moved = true;
}

function endNodeDrag(event) {
  if (!nodeDrag) return;
  window.removeEventListener("pointermove", dragNode);
  const moved = nodeDrag.moved;
  const nodeId = nodeDrag.nodeId;
  const droppedOnTrash = moved && updateTrashZoneHover(event);
  nodeDrag = null;
  setTrashZoneVisible(false, false);
  if (droppedOnTrash) {
    suppressNextNodeClick = true;
    removeNodeById(nodeId);
    return;
  }
  if (moved) {
    suppressNextNodeClick = true;
    const graph = parseGraphEditor();
    if (graph.metadata?.ide_tab_kind === "module") {
      applyModuleGraphDraftToEditor(graph);
    }
    markActiveTabDirty(graph);
    renderGraph(graph);
    log(`Moved node ${nodeId} on ${GRAPH_GRID}px grid. Validate before saving.`, "ok");
  }
}

function canvasVisibleWorldRect() {
  if (!graphCanvas) return { x: 0, y: 0, width: 0, height: 0 };
  return {
    x: graphCanvas.scrollLeft / graphZoom,
    y: graphCanvas.scrollTop / graphZoom,
    width: graphCanvas.clientWidth / graphZoom,
    height: graphCanvas.clientHeight / graphZoom,
  };
}

function updateMiniMapViewport() {
  const world = minimapOutput?.querySelector?.(".runtime-ide-minimap-world");
  const viewport = minimapOutput?.querySelector?.(".runtime-ide-minimap-viewport");
  if (!world || !viewport) return;
  const scale = Number(world.dataset.scale || 1);
  const boundsWidth = Number(world.dataset.boundsWidth || 1);
  const boundsHeight = Number(world.dataset.boundsHeight || 1);
  const rect = canvasVisibleWorldRect();
  const left = Math.max(0, Math.min(boundsWidth, rect.x)) * scale;
  const top = Math.max(0, Math.min(boundsHeight, rect.y)) * scale;
  const width = Math.max(16, Math.min(boundsWidth, rect.width) * scale);
  const height = Math.max(16, Math.min(boundsHeight, rect.height) * scale);
  viewport.style.left = `${left}px`;
  viewport.style.top = `${top}px`;
  viewport.style.width = `${Math.min(width, Math.max(16, boundsWidth * scale - left))}px`;
  viewport.style.height = `${Math.min(height, Math.max(16, boundsHeight * scale - top))}px`;
}

function centerCanvasOnWorldPoint(worldX, worldY) {
  if (!graphCanvas) return;
  const targetLeft = worldX * graphZoom - graphCanvas.clientWidth / 2;
  const targetTop = worldY * graphZoom - graphCanvas.clientHeight / 2;
  graphCanvas.scrollLeft = Math.max(0, targetLeft);
  graphCanvas.scrollTop = Math.max(0, targetTop);
  updateMiniMapViewport();
}

function minimapWorldPointFromEvent(event) {
  const world = minimapOutput?.querySelector?.(".runtime-ide-minimap-world");
  if (!world) return null;
  const rect = world.getBoundingClientRect();
  const scale = Number(world.dataset.scale || 1) * editorScale();
  return {
    x: Math.max(0, Math.min(rect.width, event.clientX - rect.left)) / Math.max(0.001, scale),
    y: Math.max(0, Math.min(rect.height, event.clientY - rect.top)) / Math.max(0.001, scale),
  };
}

function panCanvasFromMiniMapEvent(event) {
  const point = minimapWorldPointFromEvent(event);
  if (!point) return;
  centerCanvasOnWorldPoint(point.x, point.y);
}

function beginMiniMapPan(event) {
  if (event.button !== 0 || event.target.closest("[data-minimap-node]")) return;
  event.preventDefault();
  panCanvasFromMiniMapEvent(event);
  const move = (moveEvent) => panCanvasFromMiniMapEvent(moveEvent);
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", () => window.removeEventListener("pointermove", move), { once: true });
}

function ensureMiniMapScrollBinding() {
  if (!graphCanvas || graphCanvas.dataset.minimapScrollBound === "1") return;
  graphCanvas.dataset.minimapScrollBound = "1";
  graphCanvas.addEventListener("scroll", updateMiniMapViewport, { passive: true });
}

function renderMiniMap(graph, bounds) {
  const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
  const viewportWidth = Math.max(240, (minimapOutput?.clientWidth || 300) - 18);
  const viewportHeight = Math.max(140, (minimapOutput?.clientHeight || 160) - 18);
  const scale = Math.min(1, viewportWidth / Math.max(bounds.width, 1), viewportHeight / Math.max(bounds.height, 1));
  minimapOutput.innerHTML = `
    <div class="runtime-ide-minimap-world" data-scale="${scale}" data-bounds-width="${escapeHtml(bounds.width)}" data-bounds-height="${escapeHtml(bounds.height)}" style="width:${Math.ceil(bounds.width * scale)}px;height:${Math.ceil(bounds.height * scale)}px;">
      <div class="runtime-ide-minimap-viewport" aria-hidden="true"></div>
      ${nodes
        .map((node) => {
          const x = Number(node.position?.x || 0) * scale;
          const y = Number(node.position?.y || 0) * scale;
          const activeClass = !isAuthoredReviewTab() && nodeStage(node) === activeRuntimeStage ? " active" : "";
          return `<button class="runtime-ide-minimap-node${activeClass}" data-minimap-node="${escapeHtml(node.id)}" style="left:${x}px;top:${y}px;width:${GRAPH_NODE_WIDTH * scale}px;height:${GRAPH_NODE_HEIGHT * scale}px" title="${escapeHtml(node.label || node.id)}"></button>`;
        })
        .join("")}
    </div>
  `;
  minimapOutput.querySelectorAll("[data-minimap-node]").forEach((el) => {
    el.addEventListener("click", () => selectNode(el.getAttribute("data-minimap-node") || ""));
  });
  minimapOutput.querySelector(".runtime-ide-minimap-world")?.addEventListener("pointerdown", beginMiniMapPan);
  ensureMiniMapScrollBinding();
  updateMiniMapViewport();
}

function handleGraphNodeClick(nodeId) {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return selectNode(nodeId);
  canvasAutoSelectNode = true;
  const graph = parseGraphEditor();
  normalizeNodePositions(graph);
  const node = graph.nodes.find((item) => item.id === nodeId);
  if (!node) return;
  const stage = node.stage || node.id;
  if (!edgeConnectMode) {
    selectNode(nodeId);
    return;
  }
  selectedNodeId = nodeId;
  if (!edgeConnectSource) {
    edgeConnectSource = stage;
    updateEdgeEditStatus();
    renderGraph(graph);
    log(`Edge source selected: ${stage}. Click target node.`, "ok");
    return;
  }
  if (edgeConnectSource === stage) {
    edgeConnectSource = "";
    updateEdgeEditStatus("Connect source cleared. Click source node.");
    renderGraph(graph);
    return;
  }
  graph.transitions = graph.transitions || {};
  const hadDefault = Boolean(graph.transitions[edgeConnectSource]);
  const makeDefault = !hadDefault || graph.transitions[edgeConnectSource] === stage;
  const condition = makeDefault ? "default" : `next_stage:${stage}`;
  activeRuntimeEdge = syncLogicalTransitionEdge(graph, edgeConnectSource, stage, { makeDefault, condition }) || { source: edgeConnectSource, target: stage, condition };
  edgeConnectMode = false;
  edgeConnectSource = "";
  setGraphJson(graph);
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
  }
  markActiveTabDirty(graph);
  updateEdgeEditStatus();
  renderGraph(graph);
  log(`Connected ${makeDefault ? "default" : "candidate"} edge ${activeRuntimeEdge.source} -> ${activeRuntimeEdge.target}. Validate before saving.`, "ok");
}

function toggleEdgeConnectMode() {
  if (isAuthoredReviewTab()) return;
  edgeConnectMode = !edgeConnectMode;
  edgeConnectSource = "";
  edgeConnectDraft = null;
  edgeConnectBtn.classList.toggle("active", edgeConnectMode);
  updateEdgeEditStatus();
  renderGraph(parseGraphEditor());
}

function deleteSelectedEdge() {
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const graph = parseGraphEditor();
  const source = activeRuntimeEdge?.source || transitionSource.value;
  const target = activeRuntimeEdge?.target || transitionTarget.value || graph.transitions?.[source];
  const condition = activeRuntimeEdge?.condition || "default";
  if (!source || !target) {
    log("No transition edge selected for deletion.", "error");
    return;
  }
  graph.edges = Array.isArray(graph.edges) ? graph.edges : [];
  const wasDefault = graph.transitions?.[source] === target && ["", "default", "continue", "always"].includes(condition || "default");
  const before = graph.edges.length;
  graph.edges = graph.edges.filter((edge) => {
    if (edge.metadata?.runtime_edge !== "logical_transition") return true;
    const from = edge.metadata?.from_stage || edge.source;
    const to = edge.metadata?.to_stage || edge.target;
    const edgeCondition = logicalEdgeCondition(edge) || (edge.metadata?.default_transition ? "default" : "candidate");
    return !(from === source && to === target && edgeCondition === condition);
  });
  if (graph.transitions && wasDefault) {
    delete graph.transitions[source];
    const replacement = graph.edges.find((edge) => edge.metadata?.runtime_edge === "logical_transition" && (edge.metadata?.from_stage || edge.source) === source);
    if (replacement) {
      const replacementTarget = replacement.metadata?.to_stage || replacement.target;
      graph.transitions[source] = replacementTarget;
      replacement.condition = null;
      replacement.metadata.condition = "default";
      replacement.metadata.transition_condition = "default";
      replacement.metadata.default_transition = true;
    }
  }
  normalizeDefaultLogicalEdges(graph, source);
  activeRuntimeEdge = null;
  edgeConnectMode = false;
  edgeConnectSource = "";
  edgeConnectDraft = null;
  edgeConnectBtn.classList.remove("active");
  setGraphJson(graph);
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
  }
  markActiveTabDirty(graph);
  updateEdgeEditStatus();
  renderGraph(graph);
  const deleted = before !== graph.edges.length || wasDefault;
  log(`${deleted ? "Deleted" : "Cleared"} edge ${source} -> ${target}${condition ? ` (${condition})` : ""}. Validate before saving.`, "ok");
}

function nodeInspectorJson(value, fallback = "n/a", limit = 1800) {
  if (value === undefined || value === null || value === "") return fallback;
  try {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return text.length > limit ? `${text.slice(0, limit)}\n... truncated` : text;
  } catch (err) {
    return String(value).slice(0, limit);
  }
}

function runtimeEventMatchesNode(event, node) {
  const stage = nodeStage(node);
  const eventNode = String(event?.node_id || event?.payload?.node_id || event?.payload?.node || "");
  const eventStageValue = String(event?.state?.stage || event?.payload?.stage || event?.timestamp_stage || "");
  return eventNode === node.id || eventNode === stage || eventStageValue === node.id || eventStageValue === stage;
}

function nodeRuntimeEvents(node) {
  if(isExecutionGraph())return executionTraceProjection().events.filter(event=>event.payload.node_id===node.id).slice(0,6);
  return recentRuntimeEvents.filter((event) => runtimeEventMatchesNode(event, node)).slice(0, 6);
}

function runtimeStatusForNode(node, lastEvent = null) {
  if(isExecutionGraph())return executionTraceProjection().statuses[node.id] || 'idle';
  const stage = nodeStage(node);
  const eventType = String(lastEvent?.type || lastEvent?.event_type || "").toLowerCase();
  const eventStatus = String(lastEvent?.status || lastEvent?.payload?.status || "").toLowerCase();
  if (activeRuntimeStage && activeRuntimeStage === stage) return "running";
  if (eventType.includes("fail") || eventStatus.includes("fail") || eventStatus.includes("error")) return "failed";
  if (visitedRuntimeStages.has(stage)) return "done";
  if (stage && activeGraph?.transitions?.[stage]) return "idle";
  return "pending";
}

function nodeConfigValue(node, key, fallback = "inherit") {
  if (node?.[key] !== undefined && node?.[key] !== null && node?.[key] !== "") return node[key];
  if (node?.metadata?.[key] !== undefined && node?.metadata?.[key] !== null && node?.metadata?.[key] !== "") return node.metadata[key];
  return fallback;
}

function nodeModuleId(node) {
  const raw = String(node?.module_id || node?.module || "").trim();
  if (!raw) return "";
  return raw.split("/").filter(Boolean).pop() || raw;
}

function modulePayloadForNode(node) {
  const moduleId = nodeModuleId(node);
  if (!moduleId) return null;
  return modulePayloadCache.get(moduleId) || null;
}

function ensureModulePayloadForInspector(moduleId = "", nodeId = selectedNodeId) {
  const clean = String(moduleId || "").trim();
  if (!clean || modulePayloadCache.has(clean) || modulePayloadFetches.has(clean)) return;
  modulePayloadFetches.add(clean);
  requestJson(`/api/modules/${encodeURIComponent(clean)}`)
    .then((result) => {
      if (result?.module && !modulePayloadCache.has(clean)) {
        modulePayloadCache.set(clean, result.module);
        rememberExecutionContract(clean, result);
      }
      const selected = findNodeById(selectedNodeId);
      if (selectedNodeId === nodeId || nodeModuleId(selected) === clean) renderNodeInspector();
    })
    .catch((err) => log(`Module payload load failed for ${clean}: ${err}`, "warn"))
    .finally(() => modulePayloadFetches.delete(clean));
}

function moduleConfigForNode(node) {
  const payload = modulePayloadForNode(node);
  if (payload?.module && typeof payload.module === "object") return payload.module;
  if (payload && typeof payload === "object") return payload;
  const moduleId = nodeModuleId(node);
  return availableModules.find((item) => item.id === moduleId) || null;
}

function moduleCatalogItem(moduleId) {
  return availableModules.find((item) => item.id === moduleId) || {};
}

function moduleConfigPath(node, module, catalog) {
  return catalog.path || module?.metadata?.module_config_path || (nodeModuleId(node) ? `graphs/modules/${nodeModuleId(node)}/module.yaml` : "n/a");
}

function firstPresentValue(...values) {
  for (const value of values) {
    if (value !== undefined && value !== null && value !== "") return value;
  }
  return "";
}

function schemaIssueValues(event) {
  const payload = event?.payload && typeof event.payload === "object" ? event.payload : {};
  const candidates = [
    event?.schema_mismatch,
    event?.schema_errors,
    event?.validation_errors,
    event?.contract_violation,
    payload.schema_mismatch,
    payload.schema_errors,
    payload.validation_errors,
    payload.contract_violation,
    payload.schema_warning,
    payload.schema_warnings,
  ];
  return candidates.filter((item) => item !== undefined && item !== null && item !== false && item !== "");
}

function hasPayloadValue(value) {
  if (value === undefined || value === null || value === "") return false;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value).length > 0;
  return true;
}

function nodeSchemaStatus(node, module, lastEvent, inputPayload, outputPayload) {
  const io = module?.io_contract && typeof module.io_contract === "object" ? module.io_contract : {};
  const issues = schemaIssueValues(lastEvent);
  const status = { kind: "ok", label: "contract declared", messages: [] };
  if (!module) {
    return { kind: "warn", label: "module not loaded", messages: ["Module config is not loaded yet; select/load the module to inspect its I/O contract."] };
  }
  if (!io.input && !io.output) {
    status.kind = "warn";
    status.label = "contract missing";
    status.messages.push("module.yaml does not declare io_contract.input/output.");
  }
  if (issues.length) {
    status.kind = "error";
    status.label = "schema mismatch";
    status.messages.push(...issues.map((item) => compactJson(item)));
  }
  const type = String(lastEvent?.type || lastEvent?.event_type || "").toLowerCase();
  if (lastEvent && io.output && (type.includes("completed") || type.includes("result")) && !hasPayloadValue(outputPayload)) {
    status.kind = status.kind === "error" ? "error" : "warn";
    status.label = status.kind === "error" ? status.label : "output missing";
    status.messages.push("A completion event exists but no output/result payload was captured.");
  }
  if (!lastEvent) {
    status.kind = status.kind === "error" ? "error" : "idle";
    status.label = status.kind === "error" ? status.label : "no runtime sample";
    status.messages.push("No node-scoped runtime event has been captured for schema comparison yet.");
  }
  if (!status.messages.length) {
    status.messages.push("No schema mismatch indicator was found in the latest node event.");
  }
  return status;
}

function nodeCodeMapping(node, module, lastEvent) {
  const moduleId = nodeModuleId(node);
  const catalog = moduleCatalogItem(moduleId);
  const metadata = module?.metadata && typeof module.metadata === "object" ? module.metadata : {};
  const prompt = module ? modulePrompt(module) : {};
  const moduleRuntime = lastEvent?.payload?.module_runtime || lastEvent?.state?.run_metadata?.module_runtime?.[nodeStage(node)] || {};
  const moduleHandler = module?.handler || catalog.handler || "";
  const graphHandler = node.handler || "";
  const effectiveHandler = moduleRuntime.effective_handler || moduleRuntime.handler || moduleHandler || graphHandler || "";
  return {
    moduleId,
    graphHandler: graphHandler || "n/a",
    graphHandlerSignature: handlerSignatureText(graphHandler),
    graphHandlerOrigin: handlerOriginText(graphHandler),
    graphHandlerStatus: handlerMetadataStatus(graphHandler),
    moduleHandler: moduleHandler || "n/a",
    moduleHandlerSignature: handlerSignatureText(moduleHandler),
    moduleHandlerOrigin: handlerOriginText(moduleHandler),
    moduleHandlerStatus: handlerMetadataStatus(moduleHandler),
    effectiveHandler: effectiveHandler || "n/a",
    effectiveHandlerSignature: handlerSignatureText(effectiveHandler),
    effectiveHandlerOrigin: handlerOriginText(effectiveHandler),
    effectiveHandlerStatus: handlerMetadataStatus(effectiveHandler),
    modulePath: moduleConfigPath(node, module, catalog),
    promptPath: prompt.path || metadata.prompt_path || "not configured",
    sourcePath: firstPresentValue(metadata.python_source_path, metadata.source_path, catalog.source_path, "not configured"),
    adapterPath: firstPresentValue(metadata.transformed_python_source_path, metadata.transformed_source_path, "not configured"),
    protocolContract: metadata.protocol_contract || module?.io_contract?.protocol || "AgentResult / OrchestratorState / AgentContext",
    pendingRegistration: Boolean(metadata.pending_handler_registration || catalog.pending_handler_registration),
  };
}

function nodeInspectorStatusMarkup(status) {
  return `
    <div class="runtime-schema-status ${escapeHtml(status.kind)}">
      <strong>${escapeHtml(status.label)}</strong>
      <ul>${status.messages.map((message) => `<li>${escapeHtml(message)}</li>`).join("")}</ul>
    </div>
  `;
}

function nodeRouteAudit(node, graph = activeGraph) {
  const stage = nodeStage(node);
  let routes = [];
  try {
    routes = logicalTransitionEdges(graph || {});
  } catch (_err) {
    routes = [];
  }
  const outgoing = routes.filter((edge) => edge.sourceStage === stage);
  const incoming = routes.filter((edge) => edge.targetStage === stage);
  const defaultTarget = graph?.transitions?.[stage] || "";
  const candidateCount = outgoing.filter((edge) => !edge.isDefault).length;
  return { stage, outgoing, incoming, defaultTarget, candidateCount };
}

function nodeRouteAuditRowMarkup(edge, direction = "outgoing") {
  const isOutgoing = direction === "outgoing";
  const peer = isOutgoing ? edge.targetStage : edge.sourceStage;
  const condition = edge.condition || (edge.isDefault ? "default" : "candidate");
  const role = edge.isDefault ? "default" : "candidate";
  const caption = isOutgoing ? routeConditionExplanation(condition, edge.targetStage) : `Incoming route from ${edge.sourceStage}. Inspect the source stage before changing live routing.`;
  return `
    <div class="runtime-node-route-row ${escapeHtml(role)}">
      <div>
        <strong>${escapeHtml(isOutgoing ? `to ${peer}` : `from ${peer}`)}</strong>
        <small>${escapeHtml(edgeTitle(edge))}</small>
        <p>${escapeHtml(caption)}</p>
      </div>
      <div class="runtime-node-route-actions">
        <em>${escapeHtml(edge.isDefault ? "default" : edgeDisplayLabel(edge))}</em>
        <button type="button" class="btn tiny" data-inspector-route-edit="1" data-route-source="${escapeHtml(edge.sourceStage)}" data-route-target="${escapeHtml(edge.targetStage)}" data-route-condition="${escapeHtml(condition)}">Edit</button>
        <button type="button" class="btn tiny" data-inspector-route-dry-run="${escapeHtml(edge.sourceStage)}">Dry-run</button>
      </div>
    </div>
  `;
}

function nodeRouteAuditMarkup(node, graph = activeGraph) {
  if (!node.stage || node.kind === "terminal" || graph?.terminal_stages?.includes(node.stage)
      || ["runtime.dispatch", "runtime.step_complete", "runtime.terminal"].includes(node.handler)) {
    return '<section class="runtime-node-inspector-card"><h3>Runtime Routes</h3>Outgoing stage route: not applicable.</section>';
  }
  const audit = nodeRouteAudit(node, graph);
  const outgoing = audit.outgoing.slice().sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || String(a.targetStage).localeCompare(String(b.targetStage)));
  const incoming = audit.incoming.slice().sort((a, b) => Number(b.isDefault) - Number(a.isDefault) || String(a.sourceStage).localeCompare(String(b.sourceStage)));
  const dispatch = graph?.stage_dispatch?.[audit.stage] || node.id || "n/a";
  const routeState = outgoing.length ? "configured" : "missing outgoing";
  return `
    <section class="runtime-node-inspector-card wide runtime-node-route-audit">
      <h3>Runtime Routes</h3>
      <div class="runtime-node-route-summary">
        <span><strong>${escapeHtml(audit.stage || "n/a")}</strong><small>stage</small></span>
        <span><strong>${escapeHtml(dispatch)}</strong><small>dispatch node</small></span>
        <span><strong>${escapeHtml(audit.defaultTarget || "none")}</strong><small>default out</small></span>
        <span><strong>${escapeHtml(audit.candidateCount)}</strong><small>candidate out</small></span>
        <span><strong>${escapeHtml(incoming.length)}</strong><small>incoming</small></span>
        <span><strong>${escapeHtml(routeState)}</strong><small>route state</small></span>
      </div>
      <div class="runtime-node-route-columns">
        <div>
          <div class="runtime-node-route-column-head"><strong>Outgoing</strong><small>${escapeHtml(outgoing.length)} route(s)</small></div>
          ${outgoing.length ? outgoing.map((edge) => nodeRouteAuditRowMarkup(edge, "outgoing")).join("") : `<div class="runtime-node-route-empty">No outgoing route is configured. Add a default route before live execution.</div>`}
        </div>
        <div>
          <div class="runtime-node-route-column-head"><strong>Incoming</strong><small>${escapeHtml(incoming.length)} route(s)</small></div>
          ${incoming.length ? incoming.map((edge) => nodeRouteAuditRowMarkup(edge, "incoming")).join("") : `<div class="runtime-node-route-empty">No incoming route in the current graph draft.</div>`}
        </div>
      </div>
    </section>
  `;
}

function nodeLatestProblemEvent(events = []) {
  return events.find((event) => ["error", "warn"].includes(eventSeverity(event))) || null;
}

function nodeRecoveryStatus(node, events = [], runtimeStatus = "idle", schemaStatus = {}, codeMapping = {}) {
  const stage = nodeStage(node);
  const moduleId = nodeModuleId(node);
  const audit = nodeRouteAudit(node, activeGraph);
  const finishNodes = new Set([...(activeGraph?.finish_nodes || []), ...(activeGraph?.terminal_stages || [])]);
  const dispatchable = Boolean(stage && activeGraph?.stage_dispatch?.[stage]);
  const controlNode = node?.kind === "runtime" && !node?.stage;
  const terminal = finishNodes.has(stage) || ["complete", "error"].includes(stage) || controlNode;
  const traceSummary = moduleTraceSummary(moduleTraceEventsForStage(stage, moduleId, 80));
  const problemEvent = nodeLatestProblemEvent(events);
  const readinessIssues = runtimeReadinessNodeIssueMap(runtimeReadinessStatus(activeGraph)).get(node?.id || "")?.items || [];
  const issues = [];
  readinessIssues.forEach((item) => {
    issues.push({ severity: item.level || "warn", text: `Readiness ${item.title}: ${item.detail || "check graph/module config"}` });
  });
  if (runtimeStatus === "failed") issues.push({ severity: "error", text: `Latest runtime status is failed${problemEvent ? ` (${eventTypeName(problemEvent)})` : ""}.` });
  if (!controlNode && schemaStatus.kind === "error") issues.push({ severity: "error", text: `I/O contract mismatch: ${schemaStatus.messages?.[0] || schemaStatus.label || "schema mismatch"}` });
  if (!controlNode && schemaStatus.kind === "warn") issues.push({ severity: "warn", text: `I/O contract warning: ${schemaStatus.messages?.[0] || schemaStatus.label || "contract warning"}` });
  if (codeMapping.pendingRegistration) issues.push({ severity: "warn", text: "Module adapter is pending handler registration; live execution will not use arbitrary Python." });
  if (moduleId && !moduleConfigForNode(node)) issues.push({ severity: "warn", text: `Module config for ${moduleId} is not loaded in the inspector cache yet.` });
  if (dispatchable && !terminal && !audit.outgoing.length) issues.push({ severity: "error", text: "No outgoing runtime route is configured for this non-terminal stage." });
  if (traceSummary.failed) issues.push({ severity: "error", text: `${traceSummary.failed} module internal step event(s) failed.` });
  if (!events.length && dispatchable) issues.push({ severity: "idle", text: "No node-scoped runtime event has been captured yet; dry-run from this node to create evidence." });
  const severity = issues.some((item) => item.severity === "error")
    ? "error"
    : issues.some((item) => item.severity === "warn")
      ? "warn"
      : runtimeStatus === "done"
        ? "ok"
        : "idle";
  const recommendations = problemEvent
    ? eventRemediationActions(problemEvent, node, stage)
    : [
        readinessIssues.length ? "Fix the readiness issue shown on the graph node before live execution." : "Dry-run from this node to confirm the saved/draft route and effective handler.",
        "Validate Draft if graph/module config changed since the last evidence.",
        moduleId ? "Open Module Management Tool if handler, prompt, tools, retry, or safety settings need edits." : "Inspect graph config before adding module-specific recovery actions.",
      ];
  return { stage, moduleId, audit, traceSummary, problemEvent, issues, severity, recommendations: Array.from(new Set(recommendations)).slice(0, 5) };
}

function nodeRuntimeRecoveryMarkup(node, events = [], runtimeStatus = "idle", schemaStatus = {}, codeMapping = {}) {
  const status = nodeRecoveryStatus(node, events, runtimeStatus, schemaStatus, codeMapping);
  const problemEventId = status.problemEvent?.event_id || "";
  const dryRunDisabled = status.stage && activeGraph?.stage_dispatch?.[status.stage] ? "" : "disabled";
  const moduleDisabled = status.moduleId ? "" : "disabled";
  const eventDisabled = problemEventId ? "" : "disabled";
  const primary = status.severity === "error" ? "Inspect latest event and replay this stage before editing config." : status.severity === "warn" ? "Review warnings, then dry-run from this node." : "No blocking node issue detected from current runtime evidence.";
  return `
    <section class="runtime-node-inspector-card wide runtime-node-recovery ${escapeHtml(status.severity)}">
      <div class="runtime-node-recovery-head">
        <span>
          <h3>Runtime Recovery</h3>
          <small>${escapeHtml(primary)}</small>
        </span>
        <em>${escapeHtml(status.severity.toUpperCase())}</em>
      </div>
      <div class="runtime-node-recovery-grid">
        <span><small>Stage</small><strong>${escapeHtml(status.stage || "n/a")}</strong></span>
        <span><small>Problem Event</small><strong>${escapeHtml(status.problemEvent ? eventTypeName(status.problemEvent) : "none")}</strong></span>
        <span><small>Routes</small><strong>${escapeHtml(`${status.audit.outgoing.length} out / ${status.audit.incoming.length} in`)}</strong></span>
        <span><small>Module Trace</small><strong>${escapeHtml(`${status.traceSummary.failed} failed / ${status.traceSummary.total} events`)}</strong></span>
      </div>
      <div class="runtime-node-recovery-issues">
        ${(status.issues.length ? status.issues : [{ severity: "ok", text: "Current node evidence has no explicit failure, schema mismatch, or missing route." }]).map((issue) => `<p class="${escapeHtml(issue.severity)}">${escapeHtml(issue.text)}</p>`).join("")}
      </div>
      <div class="runtime-node-recovery-actions">
        <button type="button" class="btn tiny" data-node-recovery-action="inspect-event" data-node-recovery-event-id="${escapeHtml(problemEventId)}" ${eventDisabled}>Inspect latest issue</button>
        <button type="button" class="btn tiny primary" data-node-recovery-action="dry-run" data-node-recovery-stage="${escapeHtml(status.stage || "idle")}" ${dryRunDisabled}>Dry-run from node</button>
        <button type="button" class="btn tiny" data-node-recovery-action="validate">Validate Draft</button>
        <button type="button" class="btn tiny" data-node-recovery-action="module-management" ${moduleDisabled}>Open Module Management</button>
      </div>
      <div class="runtime-node-recovery-next">
        <small>Recommended next actions</small>
        ${status.recommendations.map((item) => `<p>${escapeHtml(item)}</p>`).join("")}
      </div>
    </section>
  `;
}

function bindNodeRecoveryActions() {
  nodeInspector.querySelectorAll("[data-node-recovery-action]").forEach((button) => {
    button.addEventListener("click", () => {
      const action = button.getAttribute("data-node-recovery-action") || "";
      if (action === "dry-run") {
        const startStage = button.getAttribute("data-node-recovery-stage") || "idle";
        dryRunGraph(startStage, dryRunOutput).catch((err) => log(String(err), "error"));
      } else if (action === "validate") {
        validateGraph().catch((err) => log(String(err), "error"));
      } else if (action === "module-management") {
        openModuleManagementTool();
      } else if (action === "inspect-event") {
        const eventId = button.getAttribute("data-node-recovery-event-id") || "";
        const index = timelineIndexForEventId(eventId);
        if (index >= 0) inspectTimelineEvent(index).catch((err) => log(String(err), "error"));
        else log(`Runtime recovery event not found: ${eventId || "none"}`, "warn");
      }
    });
  });
}

function bindNodeRouteAuditActions() {
  nodeInspector.querySelectorAll("[data-inspector-route-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      const source = button.getAttribute("data-route-source") || "";
      const target = button.getAttribute("data-route-target") || "";
      const condition = button.getAttribute("data-route-condition") || "default";
      if (transitionSource) transitionSource.value = source;
      if (transitionTarget) transitionTarget.value = target;
      setTransitionConditionControls(condition || "default", target);
      activeRuntimeEdge = { source, target, condition: condition || "default" };
      updateEdgeEditStatus(`inspecting route ${source} -> ${target}`);
      renderGraph(parseGraphEditor());
      globalThis.AX4LABWorkbench?.inspect("routes");
      edgeRoutePreview?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
    });
  });
  nodeInspector.querySelectorAll("[data-inspector-route-dry-run]").forEach((button) => {
    button.addEventListener("click", () => {
      const startStage = button.getAttribute("data-inspector-route-dry-run") || "idle";
      dryRunGraph(startStage, dryRunOutput).catch((err) => log(String(err), "error"));
    });
  });
}

function contractListMarkup(title, values) {
  const items = asArray(values).filter((item) => item !== undefined && item !== null && item !== "");
  if (!items.length) return `<dt>${escapeHtml(title)}</dt><dd>not declared</dd>`;
  return `<dt>${escapeHtml(title)}</dt><dd>${items.map((item) => `<span class="runtime-contract-chip">${escapeHtml(compactJson(item))}</span>`).join("")}</dd>`;
}

function nodeRuntimeContractMarkup(node, module) {
  const meta = node?.metadata || {};
  const runtimeContract = module?.runtime_contract && typeof module.runtime_contract === "object" ? module.runtime_contract : {};
  const ioContract = module?.io_contract && typeof module.io_contract === "object" ? module.io_contract : {};
  const moduleDeviceContracts = Array.isArray(module?.device_bridge_contracts) ? module.device_bridge_contracts : [];
  const declaredBridgeRefs = asArray(meta.bridges);
  const runtimeBridgeContracts = Array.isArray(latestStateSnapshot?.runtime_ide_contract?.device_bridges)
    ? latestStateSnapshot.runtime_ide_contract.device_bridges
    : [];
  const graphBridgeContracts = Array.isArray(activeGraph?.metadata?.device_bridges) ? activeGraph.metadata.device_bridges : [];
  const knownBridgeContracts = runtimeBridgeContracts.length ? runtimeBridgeContracts : graphBridgeContracts;
  const resolvedBridgeContracts = declaredBridgeRefs.map((ref) => {
    const cleanRef = String(ref || "").toLowerCase();
    return knownBridgeContracts.find((bridge) => {
      const id = String(bridge?.id || "").toLowerCase();
      const label = String(bridge?.label || "").toLowerCase();
      return id === cleanRef || label === cleanRef || id.includes(cleanRef.replace(/\s+/g, "_")) || label.includes(cleanRef);
    }) || ref;
  });
  const deviceContracts = moduleDeviceContracts.length ? moduleDeviceContracts : resolvedBridgeContracts;
  const outputContracts = Array.isArray(module?.output_contracts) ? module.output_contracts : asArray(meta.outputs);
  const tools = Array.isArray(module?.tools) ? module.tools : [];
  const hasContract = Object.keys(runtimeContract).length || Object.keys(ioContract).length || deviceContracts.length || outputContracts.length || tools.length || meta.runtime_node || meta.plane;
  if (!hasContract) return "";
  return `
    <section class="runtime-node-inspector-card wide runtime-contract-card">
      <h3>Runtime Contract</h3>
      <dl>
        <dt>Plane</dt><dd>${escapeHtml(meta.plane || runtimeContract.plane || node?.kind || "runtime")}</dd>
        <dt>Runtime node</dt><dd>${escapeHtml(meta.runtime_node || "executable")}</dd>
        <dt>Authority</dt><dd>${escapeHtml(runtimeContract.authority || runtimeContract.supervisor || "module handler")}</dd>
        <dt>Live source</dt><dd>${escapeHtml(meta.live_source || runtimeContract.live_bridge_boundary || "configured handler")}</dd>
        ${contractListMarkup("Output contracts", outputContracts)}
        ${contractListMarkup("Tools", tools)}
        ${contractListMarkup("Bridge contracts", deviceContracts)}
        <dt>I/O</dt><dd>${escapeHtml(compactJson(ioContract, "not declared"))}</dd>
      </dl>
    </section>
  `;
}

function implementationInspectorMarkup(node, implementation) {
  if (!implementation) return '';
  return `<section class="runtime-implementation-inspector runtime-node-inspector-card wide"><h4>Internal implementation</h4>
    <p>Code-owned relationships, not additional executable operations. Select a CODE box to inspect its owner here.</p>
    <dl>${implementation.nodes.map(item=>`<dt>${escapeHtml(item.label)} · ${escapeHtml(item.area)}</dt><dd><code>${escapeHtml(item.source.symbol)}</code><br/><small>${escapeHtml(item.source.path)}</small></dd>`).join('')}</dl>
    <ul>${implementation.edges.map(edge=>`<li>${escapeHtml(edge.source==='$operation'?node.id:edge.source)} → ${escapeHtml(edge.target==='$operation'?node.id:edge.target)}: ${escapeHtml(edge.label)}</li>`).join('')}</ul></section>`;
}

function renderExecutionInspector(node) {
  const graph=activeGraph, operations=graph.metadata.execution_catalog?.operations || [];
  const op=AX4LABExecutionEditor.operation(graph,node?.handler);
  const selectOptions=(values,value)=>values.map(item=>`<option value="${escapeHtml(item)}" ${item===value?'selected':''}>${escapeHtml(item)}</option>`).join('');
  const trace=executionTraceProjection(graph);
  const implementation=graph.metadata.execution_catalog?.implementation_structure?.operations?.[node?.handler];
  nodeInspector.innerHTML=`<div class="runtime-execution-inspector">
    <p>Executable owner graph · ${activeGraphTab()?.dirty?'unsaved draft; trace paint paused':`revision ${escapeHtml((graph.metadata.execution_graph_revision || 'unavailable').slice(0,12))}`}</p>
    <button class="btn tiny" id="ide-execution-reload">Reload backend definition</button>
    <label>Add registered operation<select id="ide-execution-add-handler" class="text-input" ${operations.length ? '' : 'disabled'}>${selectOptions(operations.map(item=>item.handler),'') || '<option value="">No registered operations</option>'}</select></label>
    <button class="btn tiny" id="ide-execution-add" ${operations.length?'':'disabled'}>Add operation</button>
    ${node?`<h3>${escapeHtml(node.id)}</h3><p>Status: ${escapeHtml(trace.statuses[node.id] || 'idle')}${trace.invocation?` · invocation ${escapeHtml(trace.invocation.slice(0,12))}`:''}</p>
    <label>Label<input id="ide-execution-label" class="text-input" value="${escapeHtml(node.label)}" /></label>
    <label>Operation<select id="ide-execution-handler" class="text-input">${selectOptions([...new Set([node.handler,...operations.map(item=>item.handler)])],node.handler)}</select></label>
    <label>Responsibility area<select id="ide-execution-area" class="text-input">${selectOptions(['high','middle','low','guardian','knowledge'],node.area)}</select></label>
    <label><input id="ide-execution-entry" type="checkbox" ${graph.entry_node===node.id?'checked':''}/> Entry operation</label>
    <label><input id="ide-execution-terminal" type="checkbox" ${graph.finish_nodes.includes(node.id)?'checked':''}/> Terminal operation</label>
    ${op?.llm?`<label><input id="ide-execution-llm" type="checkbox" ${node.llm?'checked':''}/> LLM capability annotation</label><p>Composite bounded decision. Its internal tools and retry loop remain inside this operation.</p>`:''}
    <p>Requires: ${escapeHtml((op?.requires || []).join(', ') || 'none')}<br/>Produces: ${escapeHtml((op?.produces || []).join(', ') || 'none')}<br/>Outcomes: ${escapeHtml((op?.outcomes || []).join(', ') || 'unknown operation')}</p>
    ${Object.entries(op?.outcome_produces || {}).map(([outcome,keys])=>`<small>${escapeHtml(outcome)} produces: ${escapeHtml(keys.join(', '))}</small>`).join('')}
    ${Object.keys(op?.config || {}).length?Object.entries(op.config).map(([key,rule])=>`<label>Config: ${escapeHtml(key)} <small>${escapeHtml(JSON.stringify(rule))}</small><input class="text-input" data-execution-config="${escapeHtml(key)}" value="${escapeHtml(JSON.stringify(node.config?.[key]) || '')}" placeholder="JSON value"/></label>`).join(''):'<p>No per-operation configuration keys are registered.</p>'}
    <button class="btn tiny" id="ide-execution-apply">Apply operation</button>
    <button class="btn tiny danger" id="ide-execution-delete">Delete operation</button>
    <div id="ide-execution-inspector-error" role="alert"></div>
    ${implementationInspectorMarkup(node,implementation)}`:'<p>Select or add an operation.</p>'}
    <p>Entry: ${escapeHtml(graph.entry_node)} · terminal nodes: ${escapeHtml(graph.finish_nodes.join(', ') || 'none')}. Validate reports incomplete routes and dependencies.</p>
    </div>`;
  document.getElementById('ide-execution-reload').onclick=()=>loadModule(graph.metadata.module_id).catch(err=>log(String(err),'error'));
  document.getElementById('ide-execution-add').onclick=()=>addExecutionOperation(document.getElementById('ide-execution-add-handler').value);
  if(!node)return;
  document.getElementById('ide-execution-delete').onclick=()=>removeModuleStepNodeFromDraft(node.id);
  document.getElementById('ide-execution-handler').onchange=event=>{
    const draft=parseGraphEditor(),item=draft.nodes.find(item=>item.id===node.id);
    item.handler=event.target.value;
    // Preserve config for backend validation; changing operation never silently drops a draft key.
    if(!AX4LABExecutionEditor.operation(draft,item.handler)?.llm) {
      delete item.llm;
      item.metadata.llm_decision=false;
    }
    commitExecutionDraft(draft);
  };
  document.getElementById('ide-execution-apply').onclick=()=>{
    try {
      const draft=parseGraphEditor(),item=draft.nodes.find(item=>item.id===node.id);
      item.label=document.getElementById('ide-execution-label').value;
      item.area=document.getElementById('ide-execution-area').value;item.metadata.control_area=item.area;
      if(document.getElementById('ide-execution-entry').checked)draft.entry_node=item.id;
      else if(draft.entry_node===item.id)draft.entry_node='';
      draft.finish_nodes=draft.finish_nodes.filter(id=>id!==item.id);
      if(document.getElementById('ide-execution-terminal').checked)draft.finish_nodes.push(item.id);
      const llm=document.getElementById('ide-execution-llm');if(llm){item.llm=llm.checked;item.metadata.llm_decision=llm.checked;}
      nodeInspector.querySelectorAll('[data-execution-config]').forEach(input=>{item.config=item.config || {};const key=input.dataset.executionConfig;if(input.value.trim())item.config[key]=JSON.parse(input.value);else delete item.config[key];});
      commitExecutionDraft(draft);
    }catch(error){document.getElementById('ide-execution-inspector-error').textContent=String(error);}
  };
}

function renderNodeInspector() {
  const node = findNodeById(selectedNodeId);
  selectedNodeBadge.textContent = node?.label || node?.id || "No selection";
  selectedNodeBadge.title = node?.id || "";
  globalThis.AX4LABWorkbench?.node(node, activeGraph);
  if (isAuthoredReviewTab()) {
    const contract = agentReviewWatch.contractReview;
    if (!node) {
      nodeInspector.textContent = contract.scratch ? "Select a node or connection shown in the playback." : "Select a contract node in Main System.";
      return;
    }
    const index = contract.selectedEdge?.authoredIndex;
    const item = Number.isInteger(index) && index < contract.step ? contract.binding.actions[index] : null;
    const clause = item && contract.operatorRevision?.decision_clauses?.[index];
    const edge = item?.action.op === "connect" ? item.action : null;
    const examples = edge ? (contract.scientificReview?.behavior_examples || []).filter(row =>
      row.source === item.action.source && (item.action.when ? row.signals.includes(item.action.when) : !row.signals.length)) : [];
    const checked = examples.find(row => row.passed && row.expected === edge.target &&
      (edge.when ? row.signals.length === 1 : row.evidence_kind === "procedure_handoff"));
    const quote = clause?.quote || checked?.quote;
    const priority = edge && (clause?.position || contract.actions.slice(0,index + 1)
      .filter(action => action.op === "connect" && action.source === edge.source).length);
    const decision = edge ? `<section class="runtime-node-inspector-card wide" data-routing-decision>
      <h4>Connection rationale</h4>${quote ? `<blockquote>${clause ? "Operator instruction" : "Validation example"} · ${escapeHtml(quote)}</blockquote>` : ""}
      <p>${escapeHtml(edge.source)} · Priority ${priority} · ${escapeHtml(edge.when || "Default route")} → ${escapeHtml(edge.target)}</p>
      <p>${escapeHtml(item.action.reason || "")}</p>
      ${examples.map(row => `<p>${row.passed ? "Example matched" : "Example mismatch"} · Expected ${escapeHtml(row.expected)} · Selected ${escapeHtml(row.selected || "Undecided")}</p>`).join("")}
    </section>` : "";
    const scratchVisible = graphCanvas.hasAttribute("data-authored-scratch");
    const authored = item && (scratchVisible ? item.action.source : item.node_ids[0]) === node.id ? `<section class="runtime-node-inspector-card wide" data-authored-inspection="${index + 1}">
      <h4>${escapeHtml(agentActionLabel(item.action))}</h4>
      ${contract.operatorRevision ? `<p>${escapeHtml(agentRevisionActionLabel(contract.operatorRevision,index))}</p>` : ""}
      <p>${escapeHtml(contractMatchLabel(item))} · ${escapeHtml(item.reason)}</p>
      ${decision ? "" : `<p>${escapeHtml(item.action.reason || "")}</p>`}</section>${decision}` : "";
    const outgoing = logicalGraphEdges(activeGraph).filter(edge => edge.sourceNodeId === node.id);
    nodeInspector.innerHTML = `${authored}<section class="runtime-node-inspector-card wide"><h3>${escapeHtml(node.label || node.id)}</h3>
      <p>${escapeHtml(node.description || node.stage || node.id)}</p>
      ${outgoing.map(edge => `<div class="runtime-node-event-row"><strong>${escapeHtml(edge.targetNodeId)}</strong>
        <span>${escapeHtml(edge.runtimeEdgeType)} · ${escapeHtml(edge.condition || "default")}</span><small>${escapeHtml(edge.label || "")}</small></div>`).join("")}</section>`;
    if (contract.operatorRevision?.goal_link_version === 1) {
      const declared = item || contract.binding.actions.slice(0,contract.step).find(row => row.action.op === "add_node"
        && (contract.scratch ? row.action.stage : row.node_ids[0]) === node.id);
      const evidence = !clause && declared && answerEvidence(contract.operatorRevision, declared.action);
      if (evidence) nodeInspector.append(evidence);
    }
    return;
  }
  if (activeGraph?.metadata?.ide_tab_kind === "bridges") return renderBridgeNodeInspector(node);
  if (isExecutionGraph()) {
    renderExecutionInspector(node);
    return;
  }
  if (!node) {
    nodeInspector.innerHTML = "<div>No node selected.</div>";
    return;
  }
  const stage = nodeStage(node);
  const next = node.stage ? activeGraph?.transitions?.[node.stage] : "";
  const events = nodeRuntimeEvents(node);
  const lastEvent = events[0] || null;
  const agentName = node.handler?.startsWith("agent.") ? node.handler.replace("agent.", "") : "";
  const snapshotAgentStatus = agentName ? latestStateSnapshot?.state?.agent_status?.[agentName] || {} : {};
  const eventAgentStatus = agentName ? lastEvent?.state?.agent_status?.[agentName] || {} : {};
  const agentStatus = { ...snapshotAgentStatus, ...eventAgentStatus };
  const runtimeStatus = runtimeStatusForNode(node, lastEvent);
  const moduleId = nodeModuleId(node);
  if (moduleId && !modulePayloadCache.has(moduleId)) ensureModulePayloadForInspector(moduleId, node.id);
  const module = moduleConfigForNode(node);
  const inputPayload = lastEvent?.input || lastEvent?.payload?.input || lastEvent?.payload?.request || lastEvent?.payload?.arguments || null;
  const outputPayload = lastEvent?.output || lastEvent?.payload?.output || lastEvent?.payload?.result || lastEvent?.payload?.data || lastEvent?.payload || null;
  const schemaStatus = nodeSchemaStatus(node, module, lastEvent, inputPayload, outputPayload);
  const codeMapping = nodeCodeMapping(node, module, lastEvent);
  const eventRows = events.length
    ? events
        .map((event) => {
          const type = event.type || event.event_type || "event";
          const ts = event.ts || event.timestamp || "";
          const status = event.status || event.payload?.status || "n/a";
          return `<div class="runtime-node-event-row"><strong>${escapeHtml(type)}</strong><span>${escapeHtml(status)}</span><small>${escapeHtml(ts)}</small></div>`;
        })
        .join("")
    : `<div class="runtime-node-event-row empty">No node-scoped runtime event yet.</div>`;
  const problemEventId = nodeLatestProblemEvent(events)?.event_id || "";
  const nodeDryRunDisabled = stage && activeGraph?.stage_dispatch?.[stage] ? "" : "disabled";
  const nodeModuleDisabled = moduleId ? "" : "disabled";
  const nodeEventDisabled = problemEventId ? "" : "disabled";
  nodeInspector.innerHTML = `
    <div class="runtime-node-inspector-grid">
      ${implementationInspectorMarkup(node, activeGraph?.metadata?.control_view?.view?.checkpoint_details?.[`${node.metadata?.module_step_phase}:${node.metadata?.module_step_id}`])}
      <section class="runtime-node-inspector-card wide runtime-node-quick-actions">
        <span>
          <h3>Node Quick Actions</h3>
        </span>
        <div class="runtime-node-quick-action-row">
          <button type="button" class="btn tiny primary" data-node-recovery-action="dry-run" data-node-recovery-stage="${escapeHtml(stage || "idle")}" ${nodeDryRunDisabled}>Dry-run from node</button>
          <button type="button" class="btn tiny" data-node-recovery-action="validate">Validate Draft</button>
          <button type="button" class="btn tiny" data-node-recovery-action="module-management" ${nodeModuleDisabled}>Open Module Management</button>
          <button type="button" class="btn tiny" data-node-recovery-action="inspect-event" data-node-recovery-event-id="${escapeHtml(problemEventId)}" ${nodeEventDisabled}>Inspect latest issue</button>
        </div>
      </section>
      <section class="runtime-node-inspector-card">
        <h3>Info</h3>
        <dl>
          <dt>Label</dt><dd>${escapeHtml(node.label || node.id)}</dd>
          <dt>ID</dt><dd>${escapeHtml(node.id)}</dd>
          <dt>Stage</dt><dd>${escapeHtml(node.stage || "n/a")}</dd>
          <dt>Kind</dt><dd>${escapeHtml(node.kind || "runtime")}</dd>
          <dt>Description</dt><dd>${escapeHtml(node.description || "No description in graph config.")}</dd>
        </dl>
      </section>
      <section class="runtime-node-inspector-card">
        <h3>Runtime</h3>
        <dl>
          <dt>Status</dt><dd><span class="runtime-node-status-pill ${escapeHtml(runtimeStatus)}">${escapeHtml(runtimeStatus)}</span></dd>
          <dt>Next</dt><dd>${escapeHtml(next || "n/a")}</dd>
          <dt>Agent state</dt><dd>${escapeHtml(agentStatus.state || lastEvent?.status || "n/a")}</dd>
          <dt>Success</dt><dd>${escapeHtml(agentStatus.success ?? "n/a")}</dd>
          <dt>Last run</dt><dd>${escapeHtml(agentStatus.last_run_time || "n/a")}</dd>
          <dt>Events</dt><dd>${escapeHtml(events.length)}</dd>
        </dl>
        <div class="runtime-node-event-list">${eventRows}</div>
      </section>
      ${nodeRuntimeRecoveryMarkup(node, events, runtimeStatus, schemaStatus, codeMapping)}
      <section class="runtime-node-inspector-card wide">
        <h3>Module Step Trace</h3>
        ${renderModuleTraceMarkup(stage, moduleId)}
        ${moduleTraceEventsForStage(stage, moduleId).length ? "" : `<div class="runtime-event-detail-empty">No module step events captured for this node yet.</div>`}
      </section>
      ${nodeRouteAuditMarkup(node, activeGraph)}
      ${nodeRuntimeContractMarkup(node, module)}
      <section class="runtime-node-inspector-card">
        <h3>Config</h3>
        <dl>
          <dt>Graph handler</dt><dd>${escapeHtml(node.handler || "n/a")}</dd>
          <dt>Module</dt><dd>${escapeHtml(moduleId || node.module_id || "n/a")}</dd>
          <dt>Effective handler</dt><dd>${escapeHtml(codeMapping.effectiveHandler)}</dd>
          <dt>Model</dt><dd>${escapeHtml(nodeConfigValue(node, "model"))}</dd>
          <dt>Timeout</dt><dd>${escapeHtml(nodeConfigValue(node, "timeout_s", "inherit"))}</dd>
          <dt>Retry</dt><dd>${escapeHtml(nodeConfigValue(node, "retry", "inherit"))}</dd>
          <dt>Safety</dt><dd>${escapeHtml(nodeConfigValue(node, "safety_class", "standard"))}</dd>
        </dl>
      </section>
      <section class="runtime-node-inspector-card wide">
        <h3>I/O Contract</h3>
        <dl>
          <dt>Expected input</dt><dd>${escapeHtml(module?.io_contract?.input || "not declared")}</dd>
          <dt>Expected output</dt><dd>${escapeHtml(module?.io_contract?.output || "not declared")}</dd>
        </dl>
        ${nodeInspectorStatusMarkup(schemaStatus)}
        <details open>
          <summary>Last input</summary>
          <pre>${escapeHtml(nodeInspectorJson(inputPayload, "No captured input payload yet."))}</pre>
        </details>
        <details open>
          <summary>Last output / event payload</summary>
          <pre>${escapeHtml(nodeInspectorJson(outputPayload, "No captured output payload yet."))}</pre>
        </details>
      </section>
      <section class="runtime-node-inspector-card wide">
        <h3>Code Mapping</h3>
        <dl>
          <dt>Graph handler</dt><dd>${escapeHtml(codeMapping.graphHandler)} ${handlerStatusPillMarkup(codeMapping.graphHandler)}</dd>
          <dt>Graph signature</dt><dd><code class="runtime-handler-signature">${escapeHtml(codeMapping.graphHandlerSignature)}</code></dd>
          <dt>Module handler</dt><dd>${escapeHtml(codeMapping.moduleHandler)} ${handlerStatusPillMarkup(codeMapping.moduleHandler)}</dd>
          <dt>Module signature</dt><dd><code class="runtime-handler-signature">${escapeHtml(codeMapping.moduleHandlerSignature)}</code></dd>
          <dt>Effective handler</dt><dd>${escapeHtml(codeMapping.effectiveHandler)} ${handlerStatusPillMarkup(codeMapping.effectiveHandler)}</dd>
          <dt>Effective origin</dt><dd>${escapeHtml(codeMapping.effectiveHandlerOrigin)}</dd>
          <dt>Effective signature</dt><dd><code class="runtime-handler-signature">${escapeHtml(codeMapping.effectiveHandlerSignature)}</code>${handlerErrorListMarkup(codeMapping.effectiveHandler)}</dd>
          <dt>Module config</dt><dd>${escapeHtml(codeMapping.modulePath)}</dd>
          <dt>Prompt path</dt><dd>${escapeHtml(codeMapping.promptPath)}</dd>
          <dt>Source file</dt><dd>${escapeHtml(codeMapping.sourcePath)}</dd>
          <dt>AX4LAB adapter</dt><dd>${escapeHtml(codeMapping.adapterPath)}</dd>
          <dt>Protocol</dt><dd>${escapeHtml(codeMapping.protocolContract)}</dd>
          <dt>Registry state</dt><dd><span class="runtime-node-status-pill ${escapeHtml(codeMapping.pendingRegistration ? "warn" : "ok")}">${escapeHtml(codeMapping.pendingRegistration ? "pending registration" : "allowlisted/configured")}</span></dd>
        </dl>
        <button type="button" class="btn tiny" data-node-dry-run-stage="${escapeHtml(stage || "idle")}">Dry-run from this node</button>
      </section>
    </div>
  `;
  globalThis.AX4LABWorkbench?.groupEvidence(nodeInspector);
  if (node.stage && !activeRuntimeEdge) {
    transitionSource.value = node.stage;
    transitionTarget.value = next || transitionTarget.value;
    setTransitionConditionControls("default", transitionTarget.value);
    updateTransitionConditionPlaceholder();
  }
  if (node.module_id) {
    const moduleId = String(node.module_id).split("/").pop();
    const hasModuleOption = Array.from(moduleSelect.options).some((option) => option.value === moduleId);
    if (moduleId && moduleId !== activeModuleId && hasModuleOption) {
      moduleSelect.value = moduleId;
      loadModule()
        .then(() => {
          if (selectedNodeId === node.id) renderNodeInspector();
        })
        .catch((err) => log(String(err), "error"));
    }
  }
  nodeInspector.querySelectorAll("[data-node-dry-run-stage]").forEach((button) => {
    button.addEventListener("click", () => {
      const startStage = button.getAttribute("data-node-dry-run-stage") || stage || "idle";
      dryRunGraph(startStage, dryRunOutput).catch((err) => log(String(err), "error"));
    });
  });
  bindNodeRecoveryActions();
  bindNodeRouteAuditActions();
}

function resolveGraphNodeRef(graph, ref = "") {
  const clean = String(ref || "").trim();
  if (!clean) return "";
  const nodes = Array.isArray(graph?.nodes) ? graph.nodes : [];
  const matched = nodes.find((node) => node.id === clean || node.stage === clean || node.label === clean);
  return matched?.id || "";
}

function focusGraphNodeInCanvas(nodeId) {
  if (!nodeId) return;
  const el = graphCanvas?.querySelector?.(`[data-node-id="${CSS.escape(nodeId)}"]`);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
  el.classList.add("deep-link-focus");
  window.setTimeout(() => el.classList.remove("deep-link-focus"), 1800);
}

function selectNode(nodeId, options = {}) {
  globalThis.AX4LABWorkbench?.inspect(isAuthoredReviewTab() ? "config" : null, true);
  if (isAuthoredReviewTab()) agentReviewWatch.contractReview.selectedEdge = null;
  if (activeGraphTab()?.kind === "packages") closePackageCompositionView();
  if (!isAuthoredReviewTab() && activeGraphTab()?.kind !== "bridges" && findNodeById(nodeId)?.kind === "bridge") return openPackageCompositionView("bridges");
  canvasAutoSelectNode = true;
  selectedNodeId = nodeId;
  renderGraph(parseGraphEditor());
  if (options.focus !== false) requestAnimationFrame(() => focusGraphNodeInCanvas(nodeId));
}

function flashRuntimeElement(element, className = "runtime-readiness-focus") {
  if (!element) return;
  element.classList.remove(className);
  void element.offsetWidth;
  element.classList.add(className);
  window.setTimeout(() => element.classList.remove(className), 1800);
}

function focusNodeInspectorSurface() {
  globalThis.AX4LABWorkbench?.inspect("config");
  nodeInspector?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  flashRuntimeElement(nodeInspector);
}

function transitionTargetOptionExists(target = "") {
  if (!transitionTarget || !target) return false;
  return Array.from(transitionTarget.options || []).some((option) => option.value === target);
}

function routeRepairTargetForStage(graph = activeGraph, stage = "") {
  const cleanStage = String(stage || "");
  if (!cleanStage) return "";
  const currentDefault = graph?.transitions?.[cleanStage] || "";
  if (currentDefault && transitionTargetOptionExists(currentDefault)) return currentDefault;
  const tab = activeGraphTab();
  const baseline = tab?.baselineGraph || tab?.activeGraph || null;
  const baselineDefault = baseline?.transitions?.[cleanStage] || "";
  if (baselineDefault && transitionTargetOptionExists(baselineDefault)) return baselineDefault;
  try {
    const defaultEdge = logicalTransitionEdges(baseline || {}).find((edge) => edge.sourceStage === cleanStage && edge.isDefault);
    if (defaultEdge?.targetStage && transitionTargetOptionExists(defaultEdge.targetStage)) return defaultEdge.targetStage;
  } catch (_err) {
    // Baseline may be unavailable while graph data is loading; fall through to draft candidates.
  }
  try {
    const candidate = logicalTransitionEdges(graph || {}).find((edge) => edge.sourceStage === cleanStage)?.targetStage || "";
    if (candidate && transitionTargetOptionExists(candidate)) return candidate;
  } catch (_err) {
    return "";
  }
  return "";
}

function focusTransitionEditorForNode(nodeId = "") {
  globalThis.AX4LABWorkbench?.inspect("routes");
  const graph = (() => { try { return parseGraphEditor(); } catch { return activeGraph || {}; } })();
  const node = resolveGraphNodeRef(graph, nodeId) ? (graph.nodes || []).find((item) => item.id === resolveGraphNodeRef(graph, nodeId)) : findNodeById(nodeId);
  const stage = nodeStage(node);
  const suggestedTarget = routeRepairTargetForStage(graph, stage);
  if (stage && transitionSource) transitionSource.value = stage;
  if (stage && transitionTarget && suggestedTarget) transitionTarget.value = suggestedTarget;
  setTransitionConditionControls("default", suggestedTarget || transitionTarget?.value || "");
  activeRuntimeEdge = stage ? { source: stage, target: suggestedTarget || transitionTarget?.value || "", condition: "default" } : activeRuntimeEdge;
  updateEdgeEditStatus(stage ? `fix route coverage for ${stage}${suggestedTarget ? ` -> ${suggestedTarget}` : ""}` : "fix route coverage");
  renderEdgeRoutePreview(graph);
  document.querySelector(".runtime-ide-transition-editor")?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  flashRuntimeElement(document.querySelector(".runtime-ide-transition-editor"));
}

function focusModuleManagementEntryForNode(nodeId = "") {
  globalThis.AX4LABWorkbench?.showPane("modules");
  const node = findNodeById(nodeId);
  const moduleId = normalizeModuleIdRef(node?.module_id || "");
  if (moduleId) {
    if (moduleSelect && Array.from(moduleSelect.options).some((option) => option.value === moduleId)) moduleSelect.value = moduleId;
    openModuleGraphTab(moduleId).catch((err) => log(String(err), "error"));
  }
  const target = moduleManagementOpenBtn || moduleManagementInlineBtn;
  target?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  flashRuntimeElement(target);
}

function focusRuntimeReadinessIssue(nodeId = "", kind = "") {
  if (!nodeId) return;
  selectNode(nodeId);
  window.setTimeout(() => {
    const normalizedKind = String(kind || "");
    if (normalizedKind === "route") {
      focusTransitionEditorForNode(nodeId);
      return;
    }
    if (["module", "module_handler", "pending_registration"].includes(normalizedKind)) {
      focusModuleManagementEntryForNode(nodeId);
      return;
    }
    focusNodeInspectorSurface();
  }, 120);
}

function parseGraphEditor() {
  const tab = activeGraphTab();
  if (isAuthoredReviewTab(tab)) return cloneConfig(tab.graph);
  return JSON.parse(graphJson.value);
}

function parseModuleEditor() {
  return JSON.parse(moduleJson.value || "{}");
}

function populateGraphSelector(graphs, selectedId) {
  if (!graphSelect) return;
  graphSelect.innerHTML = graphs
    .map((item) => {
      const label = `${item.name || item.id}${item.immutable ? " · " + item.version + " · " + item.id.slice(-5) : ""}${item.primary ? " · primary" : item.workspace ? ` · ${item.workspace}` : ""}`;
      return `<option value="${escapeHtml(item.id)}"${item.id === selectedId ? " selected" : ""}>${escapeHtml(label)}</option>`;
    })
    .join("");
  graphSelect.value = selectedId;
}

async function loadGraph(graphId = "") {
  setStatus("busy", "Loading", "Reading graph config.");
  const list = await requestJson("/api/graphs");
  availableGraphs = Array.isArray(list.graphs) ? list.graphs : [];
  const urlGraphId = deepLinkGraphId();
  const requested = graphId || urlGraphId || graphSelect?.value || list.active_graph_id || availableGraphs[0]?.id || "atr_closed_loop";
  if ((graphId || urlGraphId) && !availableGraphs.some(item => item.id === requested)) throw Error("Requested graph unavailable. Reload Run Control.");
  const selected = availableGraphs.some((item) => item.id === requested) ? requested : availableGraphs[0]?.id;
  if (!selected) throw new Error("No Runtime graph config found.");
  populateGraphSelector(availableGraphs, selected);
  const graph = await requestJson(`/api/graphs/${selected}`);
  const useUrlFocus = !graphId || graphId === urlGraphId;
  const deepLinkedNodeId = useUrlFocus ? resolveGraphNodeRef(graph.graph, deepLinkNodeRef()) : "";
  selectedNodeId = deepLinkedNodeId || "";
  canvasAutoSelectNode = true;
  activeRuntimeEdge = null;
  edgeConnectMode = false;
  edgeConnectSource = "";
  edgeConnectDraft = null;
  if (agentReviewWatch?.contractReview) clearAuthoredPreview(agentReviewWatch);
  upsertGraphTab({
    id: MAIN_GRAPH_TAB_ID,
    kind: "main",
    title: "Main System",
    subtitle: graph.graph.name || graph.graph.id || selected,
    graphId: selected,
    graph: graph.graph,
    graphDigest: graph.graph_digest,
    moduleDigests: graph.module_digests,
    baselineGraph: cloneConfig(graph.graph),
    fixed: true,
    dirty: false,
  });
  activeGraphTabId = MAIN_GRAPH_TAB_ID;
  experimentalPackageDraft = null;
  experimentalPackageBindings = [];
  refreshExperimentalPackageRefs(graph.graph);
  activationEvidence = { validation: null, compile: null, dry_run: null, save: null, dirty: false, reason: "graph loaded" };
  liveGateSnapshot = { graph_id: selected, gate_ok: false, has_record: false, dry_run_record: {}, checking: true };
  renderGraph(graph.graph);
  if (deepLinkedNodeId) {
    requestAnimationFrame(() => focusGraphNodeInCanvas(deepLinkedNodeId));
    log(`Deep-linked to ${selected}:${deepLinkedNodeId}`, "ok");
  } else {
    requestAnimationFrame(() => fitGraphToCanvas({ silent: true }));
  }
  loadGraphDryRunGate(selected).catch((err) => log(String(err), "error"));
  setStatus("busy", "Graph Loaded", `${graph.graph.name} ${graph.graph.version}`);
  log(`Loaded graph ${graph.graph.id}`);
}

function moduleLifecyclePreviewMarkup(impact) {
  if (!impact || typeof impact !== "object") return "";
  const names = (items) => (Array.isArray(items) && items.length)
    ? items.map((name) => escapeHtml(name)).join(", ") : "None";
  return `<div class="runtime-version-draft-note">
    <strong>Module membership · Draft preview, not applied</strong>
    <dl>
      <dt>Applied</dt><dd>${names(impact.applied)}</dd>
      <dt>Draft</dt><dd>${names(impact.draft)}</dd>
      <dt>Add</dt><dd>${names(impact.added)}</dd>
      <dt>Remove</dt><dd>${names(impact.removed)}</dd>
    </dl>
    <p>Applying a valid graph updates execution admission, Live GUI, and owner/setup discovery.
    History, settings, installed code, and shared bridges are retained.</p>
    <p>${impact.running ? "Application is blocked while a run is active." : "Save & Apply applies this draft. Opening or closing a module editor does not change membership."}</p>
  </div>`;
}

async function validateGraph() {
  if (activeGraphTab()?.agentReview?.working) return;
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const graph = parseGraphEditor();
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
    await validateModule(dryRunOutput);
    return;
  }
  const result = await requestJson(`/api/graphs/${graph.id}/validate-draft`, {
    method: "POST",
    body: JSON.stringify({ graph, reason: "runtime_ide_validate", author: "runtime_ide", activate: false }),
  });
  setStatus(result.ok ? "busy" : "warn", result.ok ? "Valid" : "Invalid", result.errors.join("; ") || "Draft graph validated and compiled.");
  if (result.compiled_graph) {
    dryRunOutput.innerHTML = moduleLifecyclePreviewMarkup(result.module_lifecycle) + compiledGraphSummaryMarkup(result.compiled_graph);
  }
  setActivationEvidence("validation", { ok: result.ok, errors: result.errors || [], detail: result.ok ? "draft validated + compiled" : "validation failed", compiled_graph: result.compiled_graph || null });
  if (result.compiled_graph) setActivationEvidence("compile", { ok: true, detail: compiledGraphEvidenceText(result.compiled_graph), compiled_graph: result.compiled_graph });
  log(`Validate draft ${result.ok ? "ok" : "failed"}: ${result.errors.join("; ") || "compiled"}`, result.ok ? "ok" : "error");
}

async function compileGraph() {
  if (activeGraphTab()?.agentReview?.working) return;
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const graph = parseGraphEditor();
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
    await validateModule(dryRunOutput);
    setStatus("busy", "Module Validated", `${graph.metadata?.module_id || "module"} internal graph draft validated.`);
    return;
  }
  const result = await requestJson(`/api/graphs/${graph.id}/validate-draft`, {
    method: "POST",
    body: JSON.stringify({ graph, reason: "runtime_ide_compile_draft", author: "runtime_ide", activate: false }),
  });
  setStatus(result.ok ? "busy" : "warn", result.compiled ? "Compiled" : "Compile Failed", result.errors.join("; ") || "Draft graph compiled.");
  dryRunOutput.innerHTML = moduleLifecyclePreviewMarkup(result.module_lifecycle)
    + (compiledGraphSummaryMarkup(result.compiled_graph) || `<pre>${escapeHtml(JSON.stringify(result, null, 2))}</pre>`);
  setActivationEvidence("compile", { ok: result.compiled, errors: result.errors || [], detail: result.compiled_graph ? compiledGraphEvidenceText(result.compiled_graph) : "compile failed", compiled_graph: result.compiled_graph || null });
  log(`Compile draft ${result.compiled ? "ok" : "failed"}`, result.compiled ? "ok" : "error");
}

function normalizedHandlerName(value = "") {
  return String(value || "").toLowerCase().replace(/^agent\./, "").replace(/agent$/g, "").replace(/[^a-z0-9]+/g, "");
}

function replayCompareStatus(expected = "", actual = "", options = {}) {
  const cleanExpected = String(expected || "").trim();
  const cleanActual = String(actual || "").trim();
  if (!cleanExpected || !cleanActual) return { status: "warn", label: "not enough data" };
  const normalize = options.handler ? normalizedHandlerName : (value) => String(value || "").toLowerCase().trim();
  return normalize(cleanExpected) === normalize(cleanActual)
    ? { status: "ok", label: "match" }
    : { status: "warn", label: `${cleanExpected} vs ${cleanActual}` };
}

function replayValidationMarkup(event = null, startStage = "", result = {}) {
  if (!event) return "";
  const sequence = Array.isArray(result.sequence) ? result.sequence : [];
  const first = sequence[0] || {};
  const eventStageValue = eventStage(event);
  const route = selectedTransitionSummary(event);
  const expectedNext = route.target || event?.payload?.next_stage || event?.state?.next_stage || "";
  const actualNext = first.next_stage || "";
  const node = eventNode(event);
  const expectedHandler = node?.handler || event?.payload?.handler || event?.payload?.agent || event?.agent || "";
  const actualHandler = first.effective_handler || first.graph_handler || first.module_handler || "";
  const stageStatus = replayCompareStatus(eventStageValue || startStage, first.stage || startStage);
  const routeStatus = expectedNext ? replayCompareStatus(expectedNext, actualNext) : { status: "warn", label: actualNext ? `actual ${actualNext}` : "no selected route" };
  const handlerStatus = replayCompareStatus(expectedHandler, actualHandler, { handler: true });
  const overallOk = Boolean(result.ok) && stageStatus.status === "ok" && (!expectedNext || routeStatus.status === "ok") && handlerStatus.status !== "warn";
  const overallClass = overallOk ? "ok" : "warn";
  return `
    <div class="runtime-replay-validation ${overallClass}">
      <div class="runtime-replay-validation-head">
        <strong>${escapeHtml(overallOk ? "Replay matches selected event" : "Replay check needs review")}</strong>
        <span>${escapeHtml(sequence.length)} dry-run step(s) · ${escapeHtml(result.draft ? "draft payload" : "active config")}</span>
      </div>
      <div class="runtime-replay-validation-grid">
        <span class="${escapeHtml(stageStatus.status)}">
          <small>Stage</small>
          <strong>${escapeHtml(stageStatus.label)}</strong>
          <em>${escapeHtml(eventStageValue || startStage || "n/a")} -> ${escapeHtml(first.stage || "n/a")}</em>
        </span>
        <span class="${escapeHtml(routeStatus.status)}">
          <small>Route</small>
          <strong>${escapeHtml(routeStatus.label)}</strong>
          <em>${escapeHtml(expectedNext || "event route unknown")} -> ${escapeHtml(actualNext || "dry-run target unknown")}</em>
        </span>
        <span class="${escapeHtml(handlerStatus.status)}">
          <small>Handler</small>
          <strong>${escapeHtml(handlerStatus.label)}</strong>
          <em>${escapeHtml(expectedHandler || "event handler unknown")} -> ${escapeHtml(actualHandler || "dry-run handler unknown")}</em>
        </span>
        <span class="${result.ok ? "ok" : "error"}">
          <small>Dry-run</small>
          <strong>${escapeHtml(result.ok ? "compiled" : "failed")}</strong>
          <em>${escapeHtml(result.graph_id || activeGraph?.id || "graph")}</em>
        </span>
      </div>
    </div>
  `;
}

async function dryRunGraph(startStage = "idle", targetOutput = dryRunOutput) {
  if (activeGraphTab()?.agentReview?.working) return;
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  if (targetOutput === dryRunOutput) globalThis.AX4LABWorkbench?.dock("trace");
  const graph = parseGraphEditor();
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
    await dryRunModule(targetOutput);
    return;
  }
  const result = await requestJson(`/api/graphs/${graph.id}/dry-run`, {
    method: "POST",
    body: JSON.stringify({ graph, start_stage: startStage, max_steps: 24 }),
  });
  const sequenceMarkup = result.sequence
    .map((item) => {
      const moduleRuntime = item.module_runtime || {};
      const moduleText = item.module_id
        ? ` · module ${escapeHtml(item.module_id)} · pre ${escapeHtml(moduleRuntime.pre_execution_count || 0)} · internal ${escapeHtml(moduleRuntime.internal_graph_count || 0)}`
        : "";
      const handlerText = item.effective_handler || item.graph_handler
        ? `<small>node ${escapeHtml(item.node_id || "-")} · handler ${escapeHtml(item.effective_handler || item.graph_handler || "-")}${moduleText}</small>`
        : "";
      return `<div><strong>${escapeHtml(item.step)}. ${escapeHtml(item.stage)}</strong> -> ${escapeHtml(item.next_stage)} ${handlerText}</div>`;
    })
    .join("");
  const replayPreamble = targetOutput === replayOutput ? targetOutput.innerHTML : "";
  const replayValidation = targetOutput === replayOutput ? replayValidationMarkup(selectedTimelineEvent(), startStage, result) : "";
  targetOutput.innerHTML = `${replayPreamble}${replayValidation}${compiledGraphSummaryMarkup(result.compiled_graph)}${sequenceMarkup}`;
  if (targetOutput === dryRunOutput) {
    setActivationEvidence("dry_run", { ok: result.ok, errors: result.errors || [], detail: `${(result.sequence || []).length} steps · ${result.draft ? "draft payload" : "active config"}`, sequence: result.sequence || [], dry_run_record: result.dry_run_record || {}, compiled_graph: result.compiled_graph || null });
  }
  log(`Dry-run ${result.ok ? "ok" : "failed"} from ${startStage}`, result.ok ? "ok" : "error");
}

async function loadGraphVersions() {
  if (!graphVersionOutput) return;
  const tab = activeGraphTab();
  if (!tab || !["main","module"].includes(tab.kind) || tab.agentReview) return;
  const graph = activeGraph || parseGraphEditor();
  const graphId = tab.moduleId || graph.id;
  const scope = tab.kind === "module" ? "modules" : "graphs";
  const token = Symbol();
  graphVersionOutput.requestToken = token;
  if (graphVersionPanel) graphVersionPanel.open = true;
  graphVersionOutput.innerHTML = "<div>Loading versions…</div>";
  let result;
  try {
    result = await requestJson(`/api/${scope}/${encodeURIComponent(graphId)}/versions`);
  } catch (err) {
    if (tab === activeGraphTab() && graphVersionOutput.requestToken === token)
      graphVersionOutput.innerHTML = `<div role="alert">${escapeHtml(String(err))} · Select Refresh versions to retry.</div>`;
    return;
  }
  if (tab !== activeGraphTab() || graphVersionOutput.requestToken !== token) return;
  const versions = Array.isArray(result.versions) ? result.versions : [];
  if (!versions.length) {
    graphVersionOutput.innerHTML = `<div>No saved versions for ${escapeHtml(graphId)} yet.</div>`;
    return;
  }
  graphVersionOutput.innerHTML = versions
    .map((version) => `
      <div class="runtime-version-item">
        <div>
          <strong>${escapeHtml(versionLabel(version))}</strong>
          <small>${escapeHtml(formatVersionTimestamp(version.created_at))}</small>
          <span>${escapeHtml(version.reason || "no reason")}</span>
        </div>
        <button type="button" class="btn tiny" data-graph-version-load="${escapeHtml(version.version_id)}">Load Draft</button>
      </div>
    `)
    .join("");
  graphVersionOutput.querySelectorAll("[data-graph-version-load]").forEach((el) => {
    el.addEventListener("click", () => {
      if (tab !== activeGraphTab() || graphVersionOutput.requestToken !== token) return;
      loadGraphVersionDraft(el.dataset.graphVersionLoad).catch(err => {
        if (tab === activeGraphTab()) graphVersionOutput.innerHTML = `<div role="alert">${escapeHtml(String(err))}</div>`;
      });
    });
  });
}

async function loadGraphVersionDraft(versionId) {
  if (!versionId) return;
  const tab = activeGraphTab();
  if (!tab || !["main","module"].includes(tab.kind) || tab.agentReview) return;
  const graphId = tab.moduleId || activeGraph.id;
  if (tab.dirty && !window.confirm(`Replace unsaved changes in ${graphId} with this draft?`)) return;
  const signature = () => JSON.stringify([graphJson.value,moduleJson.value,tab.dirty,tab.modulePayload]);
  const before = signature();
  const token = graphVersionOutput.requestToken;
  const scope = tab.kind === "module" ? "modules" : "graphs";
  const result = await requestJson(`/api/${scope}/${encodeURIComponent(graphId)}/versions/${encodeURIComponent(versionId)}`);
  if (tab !== activeGraphTab() || token !== graphVersionOutput.requestToken || before !== signature()) return;
  if (tab.kind === "module") {
    const payload = normalizedModulePayload(result.version?.module);
    if (payload.module?.id !== graphId) throw Error("Module version does not match this tab.");
    tab.modulePayload = {module:cloneConfig(payload.module)};
    tab.graph = modulePayloadToGraph(tab.modulePayload);
    delete tab.unfinishedJson;
    tab.dirty = true;
    setModuleJson(tab.modulePayload);
    markModulePreflightDirty(graphId, "version loaded into draft");
    selectedNodeId = "";
    renderGraph(tab.graph);
    setStatus("warn", "Module draft loaded", `${graphId} · ${versionId} · not applied`);
    return;
  }
  const draft = result.version?.graph;
  if (!draft || typeof draft !== "object") throw new Error(`Graph version payload is missing: ${versionId}`);
  selectedNodeId = "";
  canvasAutoSelectNode = true;
  activeRuntimeEdge = null;
  if (draft.id !== graphId) throw Error("Graph version does not match this tab.");
  delete tab.unfinishedJson;
  setGraphJson(draft);
  tab.graph = draft;
  tab.dirty = true;
  markActivationDirty(`version draft ${versionId}`);
  experimentalPackageDraft = null;
  experimentalPackageBindings = [];
  refreshExperimentalPackageRefs(draft);
  renderGraph(draft);
  setStatus("busy", "Version Draft Loaded", `${graphId} ${versionId}`);
  dryRunOutput.innerHTML = `<div class="runtime-version-draft-note"><strong>Loaded graph version into draft.</strong> Validate, dry-run, then Save & Apply to activate.</div>`;
  log(`Loaded graph version draft ${versionId}`, "ok");
}

async function saveGraph() {
  if (activeGraphTab()?.agentReview) return;
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const graph = parseGraphEditor();
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
    const modulePayload = modulePayloadForGraphDraft(graph);
    const moduleId = modulePayload.module?.id || graph.metadata?.module_id || activeModuleId;
    const preflight = moduleSavePreflightStatus(moduleId, modulePayload);
    if (!preflight.ok) {
      setStatus("warn", "Module Save Blocked", `${moduleId}: validate and dry-run this exact draft before saving.`);
      dryRunOutput.innerHTML = moduleSavePreflightBlockedMarkup(moduleId, preflight);
      log(`Module save blocked for ${moduleId}: validation=${preflight.validationOk} dry_run=${preflight.dryRunOk}`, "warn");
      return;
    }
    return saveModule({ enforcePreflight: false });
  }
  const savedTab = activeGraphTab();
  const originalDraft = graphConfigFingerprint(graph);
  const result = await requestJson(`/api/graphs/${graph.id}`, {
    method: "PUT",
    body: JSON.stringify({ graph, reason: "runtime_ide_save", author: "runtime_ide", activate: true,
      expected_graph_digest: savedTab?.graphDigest, expected_module_digests: savedTab?.moduleDigests }),
  });
  if (savedTab !== activeGraphTab() || graphConfigFingerprint(parseGraphEditor()) !== originalDraft) {
    log("Graph save returned for an earlier draft. Reload the active version before running.", "warn");
    return result;
  }
  if (!result.ok) {
    const errors = result.errors || ["graph save failed"];
    setStatus("error", "Graph Save Failed", errors.join("; "));
    dryRunOutput.innerHTML = `<div class="runtime-version-draft-note danger"><strong>Graph save failed.</strong><p>${escapeHtml(errors.join("; "))}</p></div>`;
    setActivationEvidence("save", { ok: false, errors, detail: errors.join("; ") });
    log(`Graph save failed for ${graph.id}: ${errors.join("; ")}`, "error");
    return result;
  }
  const tab = activeGraphTab();
  if (tab) {
    tab.graph = graph;
    tab.baselineGraph = cloneConfig(graph);
    tab.graphDigest = result.graph_digest;
    tab.moduleDigests = result.module_digests;
    runLiveConfirmInput.checked = false;
    tab.dirty = false;
  }
  const dryRun = result.dry_run || {};
  const dryRunRecord = result.dry_run_record || dryRun.dry_run_record || {};
  if (dryRun.ok) {
    setActivationEvidence("dry_run", {
      ok: true,
      errors: [],
      detail: `${(dryRun.sequence || []).length} steps · server save preflight`,
      sequence: dryRun.sequence || [],
      dry_run_record: dryRunRecord,
      compiled_graph: dryRun.compiled_graph || result.compiled_graph || null,
    });
  }
  liveGateSnapshot = {
    graph_id: graph.id,
    gate_ok: Boolean(dryRunRecord.live_gate_recorded),
    has_record: Boolean(dryRunRecord.digest),
    dry_run_record: dryRunRecord,
    checking: false,
  };
  renderGraph(graph);
  if (!dryRunRecord.live_gate_recorded) loadGraphDryRunGate(graph.id).catch((err) => log(String(err), "error"));
  setStatus("busy", "Saved", `Version ${result.version?.version_id || "versioned"}`);
  if (result.compiled_graph || dryRun.sequence) {
    const sequenceMarkup = (dryRun.sequence || [])
      .map((item) => `<div><strong>${escapeHtml(item.step)}. ${escapeHtml(item.stage)}</strong> -> ${escapeHtml(item.next_stage)}</div>`)
      .join("");
    dryRunOutput.innerHTML = `${compiledGraphSummaryMarkup(result.compiled_graph || dryRun.compiled_graph)}${sequenceMarkup}`;
  }
  setActivationEvidence("save", { ok: result.ok, errors: result.errors || [], detail: result.version?.version_id || "versioned", version_id: result.version?.version_id || "", activated: result.activated, compiled_graph: result.compiled_graph || null });
  log(`Saved active graph ${result.version?.version_id || "version recorded"}; dry-run gate ${dryRunRecord.live_gate_recorded ? "recorded" : "not recorded"}.`, "ok");
  if (graphVersionPanel?.open) loadGraphVersions().catch((err) => log(String(err), "error"));
}

function currentExperimentalPackageGraph() {
  rememberActiveGraphDraft();
  const mainTab = graphTabs.find((tab) => tab.id === MAIN_GRAPH_TAB_ID);
  if (activeGraphTabId === MAIN_GRAPH_TAB_ID) {
    try { return cloneConfig(parseGraphEditor()); } catch (_error) { /* retain last valid main draft */ }
  }
  return cloneConfig(mainTab?.graph || activeGraph || {});
}

function collectExperimentalModuleConfigurations() {
  rememberActiveGraphDraft();
  if (activeGraphTab()?.kind === "module" && activeGraph?.metadata?.ide_tab_kind === "module") {
    try { applyModuleGraphDraftToEditor(parseGraphEditor()); } catch (_error) { /* use the last valid module draft */ }
  }
  const graph = currentExperimentalPackageGraph();
  return AX4LABExperimentalPackages.buildExportState({
    graph,
    catalogPayload: packageCatalogPayload,
    selectedAgentPackages: experimentalPackageRefs,
    modulePayloadCache,
    openModuleTabs: graphTabs,
  }).moduleConfigurations;
}

function packageDraftFingerprint() {
  return JSON.stringify(stableConfigValue({
    graph: currentExperimentalPackageGraph(),
    module_configurations: collectExperimentalModuleConfigurations(),
    agent_packages: experimentalPackageRefs === null ? null : experimentalPackageRefs,
    package_metadata: experimentalPackageDraft ? {
      id: experimentalPackageDraft.id,
      version: experimentalPackageDraft.version,
      bindings: experimentalPackageDraft.bindings || [],
    } : null,
  }));
}

function setExperimentalPackageRefs(refs) {
  experimentalPackageRefs = (Array.isArray(refs) ? refs : []).map((ref) => ({ id: String(ref.id || ""), version: String(ref.version || "") }));
}

function refreshExperimentalPackageRefs(graph = currentExperimentalPackageGraph(), explicitRefs = null) {
  if (Array.isArray(explicitRefs)) setExperimentalPackageRefs(explicitRefs);
  else if (packageCatalogPayload) setExperimentalPackageRefs(AX4LABExperimentalPackages.packageRefsForGraph(graph, packageCatalogPayload));
}

async function loadPackageCatalog() {
  try {
    const result = await requestJson("/api/packages");
    const catalog = AX4LABExperimentalPackages.normalizeCatalog(result);
    packageCatalogPayload = result;
    packageCatalogErrors = catalog.ok ? [] : catalog.errors;
    if (catalog.ok && !experimentalPackageDraft && experimentalPackageRefs === null) refreshExperimentalPackageRefs(currentExperimentalPackageGraph());
  } catch (error) {
    packageCatalogPayload = null;
    packageCatalogErrors = [String(error?.message || error)];
  }
  renderInfraList(latestStateSnapshot || { state: {} });
  if (activeGraphTab()?.kind === "bridges") renderDeviceBridges();
  if (activeGraphTab()?.kind === "packages") renderPackageComposition();
  return packageCatalogPayload;
}

function packageBindingRows(composition) {
  const graph = graphTabs.find(tab => tab.kind === "main")?.graph;
  return AX4LABExperimentalPackages.compositionBindings(graph, composition, experimentalPackageBindings)
    .map(binding => ({ ...binding, status: "requires_local_configuration" }));
}

function ownerPlanModulePayload(owner) {
  const tab = graphTabs.find((item) => item?.kind === "module" && item.moduleId === owner);
  return cloneConfig(tab?.modulePayload || modulePayloadCache.get(owner) || null);
}

function ownerPlanControlValues(owner) {
  const root = packageCompositionOutput.querySelector(`[data-owner-plan-card="${owner}"]`);
  const mode = root?.querySelector(`[data-owner-plan-mode="${owner}"]:checked`)?.value || "default";
  return {
    mode,
    id: root?.querySelector(`[data-owner-plan-id="${owner}"]`)?.value || `${owner}_reference`,
    version: root?.querySelector(`[data-owner-plan-version="${owner}"]`)?.value || "1.0.0",
    contractVersion: root?.querySelector(`[data-owner-plan-contract="${owner}"]`)?.value || "1.0.0",
    settingsText: root?.querySelector(`[data-owner-plan-settings="${owner}"]`)?.value || "{}",
  };
}

function storeOwnerPlanDraft(owner, payload) {
  const detached = cloneConfig(payload);
  modulePayloadCache.set(owner, detached);
  const tab = graphTabs.find((item) => item?.kind === "module" && item.moduleId === owner);
  if (tab) {
    tab.modulePayload = cloneConfig(detached);
    tab.graph = modulePayloadToGraph(detached);
    tab.dirty = true;
  }
  if (activeModuleId === owner && currentGraphTabKind() === "module") setModuleJson(detached);
  if (experimentalPackageDraft) {
    experimentalPackageDraft.module_configurations = {
      ...(experimentalPackageDraft.module_configurations || {}),
      [owner]: cloneConfig(detached),
    };
  }
  markModulePreflightDirty(owner, "owner plan draft changed");
  return detached;
}

function setOwnerPlanControlStatus(owner, state) {
  const output = packageCompositionOutput.querySelector(`[data-owner-plan-status="${owner}"]`);
  if (output) {
    output.className = `runtime-owner-plan-status ${state?.kind || "idle"}`;
    output.textContent = `${state?.title || "Draft"}: ${state?.detail || "Not applied."}`;
  }
  return state;
}

function updateOwnerPlanDraftFromControls(owner) {
  const source = ownerPlanModulePayload(owner);
  if (!source) {
    const result = { ok: false, errors: [`${owner} module draft is unavailable.`], modulePayload: source };
    setOwnerPlanControlStatus(owner, { kind: "error", title: "Draft unavailable", detail: result.errors[0] });
    return result;
  }
  const result = AX4LABExperimentalPackages.buildOwnerPlanDraft({
    owner,
    modulePayload: source,
    ...ownerPlanControlValues(owner),
  });
  if (!result.ok) {
    setOwnerPlanControlStatus(owner, { kind: "error", title: "Draft invalid", detail: result.errors.join("; ") });
    return result;
  }
  storeOwnerPlanDraft(owner, result.modulePayload);
  setOwnerPlanControlStatus(owner, {
    kind: "warn",
    title: "Draft changed",
    detail: "Unsaved and not active; validate, then explicitly apply for future runs.",
  });
  return result;
}

async function validateOwnerPlanControl(owner) {
  const draft = updateOwnerPlanDraftFromControls(owner);
  if (!draft.ok) return draft;
  const request = captureModuleRequest(owner);
  request.ownerPlanControlFingerprint = JSON.stringify(ownerPlanControlValues(owner));
  try {
    const result = await requestJson(`/api/modules/${owner}/validate`, {
      method: "POST",
      body: JSON.stringify({
        module: { module: { id: owner, owner_plan: draft.modulePayload.module.owner_plan } },
        owner_plan_only: true,
        expected_module_digest: request.expectedModuleDigest,
        reason: "runtime_ide_owner_plan_validate",
        author: "runtime_ide",
        activate: false,
      }),
    });
    const requestState = ownerPlanRequestDraftState(request);
    if (requestState.owns && requestState.unchanged) {
      setOwnerPlanControlStatus(owner, AX4LABExperimentalPackages.ownerPlanResponseState("validate", result));
    }
    return result;
  } catch (error) {
    const result = { ok: false, errors: [String(error?.message || error)] };
    const requestState = ownerPlanRequestDraftState(request);
    if (requestState.owns && requestState.unchanged) {
      setOwnerPlanControlStatus(owner, AX4LABExperimentalPackages.ownerPlanResponseState("validate", result));
    }
    return result;
  }
}

async function applyOwnerPlanControl(owner) {
  const draft = updateOwnerPlanDraftFromControls(owner);
  if (!draft.ok) return draft;
  const request = captureModuleRequest(owner);
  request.ownerPlanControlFingerprint = JSON.stringify(ownerPlanControlValues(owner));
  try {
    const result = await requestJson(`/api/modules/${owner}`, {
      method: "PUT",
      body: JSON.stringify({
        module: { module: { id: owner, owner_plan: draft.modulePayload.module.owner_plan } },
        owner_plan_only: true,
        expected_module_digest: request.expectedModuleDigest,
        reason: "runtime_ide_owner_plan_apply",
        author: "runtime_ide",
        activate: true,
      }),
    });
    const state = AX4LABExperimentalPackages.ownerPlanResponseState("apply", result);
    const requestState = ownerPlanRequestDraftState(request);
    if (!requestState.owns) return result;
    if (result?.ok === true && result?.activated === true) {
      if (result.module_digest) acknowledgeModuleRevision(owner, result.module_digest);
      const acknowledgedPayload = cloneConfig(result.applied_module);
      const tab = requestState.tab;
      if (tab) {
        tab.baselineModulePayload = cloneConfig(acknowledgedPayload);
        tab.baselineModuleDigest = result.module_digest;
        tab.baselineGraph = cloneConfig(modulePayloadToGraph(acknowledgedPayload));
        tab.dirty = !requestState.unchanged ||
          modulePayloadFingerprint(draft.modulePayload) !== modulePayloadFingerprint(acknowledgedPayload);
      }
      if (!requestState.unchanged) {
        log(`Applied ${owner} backend baseline; newer local owner plan edits are preserved.`, "warn");
        renderGraphTabs();
        return result;
      }
    }
    if (requestState.unchanged) {
      setOwnerPlanControlStatus(owner, state);
    }
    if (state.ok && result?.activated === true && requestState.unchanged) {
      log(`Applied ${owner} owner plan for future runs; no run was started.`, "ok");
    }
    return result;
  } catch (error) {
    const result = { ok: false, errors: [String(error?.message || error)] };
    const requestState = ownerPlanRequestDraftState(request);
    if (requestState.owns && requestState.unchanged) {
      setOwnerPlanControlStatus(owner, AX4LABExperimentalPackages.ownerPlanResponseState("apply", result));
    }
    return result;
  }
}

async function ensureOwnerPlanModuleDrafts() {
  for (const owner of ["knowledge", "guardian"]) {
    if (ownerPlanModulePayload(owner)) continue;
    try {
      const result = await requestJson(`/api/modules/${owner}`);
      if (result?.module && !ownerPlanModulePayload(owner)) {
        modulePayloadCache.set(owner, normalizedModulePayload(cloneConfig(result.module)));
        rememberExecutionContract(owner, result);
      }
    } catch (error) {
      log(`Owner plan module unavailable for ${owner}: ${error}`, "warn");
    }
  }
  if (activeGraphTab()?.kind === "packages") renderPackageComposition();
}

function renderDeviceBridges() {
  const tab = activeGraphTab();
  const runtimeBridges = latestStateSnapshot?.runtime_ide_contract?.device_bridges
    || graphTabs.find(item => item.id === MAIN_GRAPH_TAB_ID)?.graph?.metadata?.device_bridges || [];
  const graph = tab?.bridgeId
    ? AX4LABExperimentalPackages.projectBridgeInternal(packageCatalogPayload, tab.bridgeId, runtimeBridges, experimentalPackageRefs)
    : AX4LABExperimentalPackages.projectBridgeTopology(packageCatalogPayload, experimentalPackageRefs, runtimeBridges);
  tab.baselineGraph = cloneConfig(graph);
  tab.dirty = false;
  renderGraph(graph);
}

function openDeviceBridgeInternal(bridgeId, label) {
  if (!bridgeId) return;
  const id = `infra:bridge:${bridgeId}`;
  upsertGraphTab({ id, kind: "bridges", bridgeId, title: label || bridgeId,
    subtitle: "Bridge internals", fixed: false, parentTabId: BRIDGE_GRAPH_TAB_ID });
  activateGraphTab(id);
}

function renderBridgeNodeInspector(node) {
  const data = node?.metadata?.contract || {};
  const kind = node?.metadata?.structure_kind || "";
  const row = (label, value) => {
    if (value == null || value === "") return "";
    const items = Array.isArray(value) ? value : [value];
    const lines = items.map(item => {
      if (item?.id && Object.keys(item).every(key => key === "id" || key === "version"))
        return escapeHtml([item.id, item.version].filter(Boolean).join("@"));
      return escapeHtml(typeof item === "object" ? compactJson(item) : item);
    });
    return `<dt>${escapeHtml(label)}</dt><dd>${lines.join("<br>") || "—"}</dd>`;
  };
  nodeInspector.innerHTML = `<div class="runtime-node-inspector-grid">
    <section class="runtime-node-inspector-card wide runtime-node-quick-actions">
      <button type="button" class="btn tiny" data-bridge-back>Back</button>
      ${kind === "bridge" ? '<button type="button" class="btn tiny" data-bridge-enter>Open bridge internals</button>' : ""}
      <span>Contract view · read only</span>
    </section>
    <section class="runtime-node-inspector-card wide runtime-contract-card">
      <h3>${escapeHtml(node?.label || "Device Bridges")}</h3><dl>
      ${row("Type", kind === "package" ? "Agent Package" : kind === "bridge" ? "Device Bridge" : kind)}
      ${row("Version", data.version)}${row("Registration", data.registration_status || data.registration)}
      ${row("Draft membership", kind === "package" ? (data.inDraft ? "Included" : "Not included") : "")}
      ${row("Owners", data.owners)}${row("Root", data.root)}
      ${row("Component", data.component)}${row("Manager", data.manager)}
      ${row("Requirements", data.requirements)}${row("Tools", data.tools)}
      ${row("UI", data.ui)}${row("Storage", data.storage)}
      ${row("Bridge contracts", data.bridge_modules)}
      </dl>
      <p>${kind === "bridge" ? "Double-click to inspect this bridge. Package membership is edited in Package Manager."
        : "Declared structure only; no device action is executed."}</p>
    </section></div>`;
  nodeInspector.querySelector("[data-bridge-back]")?.addEventListener("click", closePackageCompositionView);
  nodeInspector.querySelector("[data-bridge-enter]")?.addEventListener("click", () =>
    openDeviceBridgeInternal(node.metadata.bridge_id, node.label));
}

function renderPackageComposition() {
  if (!packageCompositionOutput) return;
  delete packageCompositionOutput.dataset.bridgeStructureKey;
  const composition = packageCatalogPayload
    ? AX4LABExperimentalPackages.projectComposition(packageCatalogPayload, experimentalPackageRefs)
    : { ok: false, errors: packageCatalogErrors.length ? packageCatalogErrors : ["Package catalog has not loaded."], packages: [], bridges: [] };
  const notice = packageCompositionNotice
    ? `<div class="runtime-package-notice ${escapeHtml(packageCompositionNotice.kind || "idle")}"><strong>${escapeHtml(packageCompositionNotice.title)}</strong><small>${escapeHtml(packageCompositionNotice.detail || "")}</small></div>`
    : "";
  if (!composition.ok) {
    packageCompositionOutput.innerHTML = `<section class="runtime-package-composition" aria-label="Experimental Package composition">
      <div class="runtime-package-head"><button type="button" class="btn tiny" data-package-composition-back>Back</button><div><strong>Package Manager</strong><small>installed composition and current unsaved draft membership</small></div></div>
      ${notice}<div class="runtime-package-empty error"><strong>Package catalog unavailable</strong><small>${escapeHtml(composition.errors.join("; "))}</small></div>
    </section>`;
  } else {
    const bindings = packageBindingRows(composition);
    const packageRows = composition.packages.map((pkg) => `
      <label class="runtime-package-row${pkg.inDraft ? " in-draft" : ""}">
        <input type="checkbox" data-package-draft-toggle value="${escapeHtml(`${pkg.id}@${pkg.version}`)}" ${pkg.inDraft ? "checked" : ""} />
        <span class="runtime-package-copy"><strong>${escapeHtml(pkg.id)} <em>${escapeHtml(pkg.version)}</em></strong><small>${pkg.bridges.length ? pkg.bridges.map((bridge) => escapeHtml(`${bridge.id}@${bridge.version}`)).join(" · ") : "No Device Bridges"}</small></span>
        <span class="runtime-package-badges"><em>Installed dependency</em><em class="${pkg.inDraft ? "draft" : "excluded"}">${pkg.inDraft ? "Current draft membership" : "Not in current draft"}</em></span>
      </label>`).join("");
    const bridgeRows = composition.bridges.length ? composition.bridges.map((bridge) => `
      <div class="runtime-package-bridge${bridge.inDraft ? " in-draft" : ""}" data-package-bridge="${escapeHtml(bridge.id)}">
        <div><strong>${escapeHtml(bridge.id)} <em>${escapeHtml(bridge.version)}</em></strong><small>Installed Device Bridge · ${bridge.inDraft ? "referenced by current draft" : "not referenced by current draft"}</small></div>
        <div class="runtime-package-owner-list">${bridge.owners.map((owner) => `<span class="${owner.inDraft ? "draft" : "installed"}">${escapeHtml(owner.id)} · ${owner.inDraft ? "draft member" : "installed only"}</span>`).join("") || "<span>No Agent Package owners declared.</span>"}</div>
      </div>`).join("") : `<div class="runtime-package-empty"><strong>No Device Bridge modules installed</strong><small>The catalog returned no bridge modules.</small></div>`;
    const bindingRows = bindings.length ? bindings.map((binding) => `<div class="runtime-package-binding"><strong>${escapeHtml(binding.id)}</strong><small>${escapeHtml(binding.kind)} · ${escapeHtml(binding.owner_id)} · requires local configuration</small></div>`).join("") : `<div class="runtime-package-empty"><strong>No missing bindings</strong><small>The current package draft declares no local bindings.</small></div>`;
    const graph = currentExperimentalPackageGraph();
    const orchestrationReference = `<div class="runtime-package-binding" data-orchestration-plan-reference>
      <strong>${escapeHtml(graph.name || graph.id || "Current Orchestration graph")} <em>${escapeHtml(graph.version || "")}</em></strong>
      <small>Reference only · the existing graph remains the Orchestration Plan and is not copied into an owner declaration.</small>
    </div>`;
    const ownerPlans = ["knowledge", "guardian"].map((owner) => {
      const payload = ownerPlanModulePayload(owner);
      if (!payload) return `<article class="runtime-owner-plan-card" data-owner-plan-card="${owner}"><strong>${escapeHtml(owner)}</strong><small>Loading owner module draft…</small></article>`;
      const plan = AX4LABExperimentalPackages.ownerPlanControlState(owner, payload);
      const configured = plan.mode === "configured";
      return `<article class="runtime-owner-plan-card${configured ? " configured" : ""}" data-owner-plan-card="${owner}">
        <div class="runtime-owner-plan-head"><div><strong>${escapeHtml(owner === "knowledge" ? "Knowledge" : "Guardian")} Plan</strong><small>${configured ? "Configured detached draft" : "Default legacy behavior"}</small></div>
          <div class="runtime-owner-plan-modes" role="radiogroup" aria-label="${escapeHtml(owner)} plan mode">
            <label><input type="radio" name="owner-plan-${escapeHtml(owner)}" data-owner-plan-mode="${escapeHtml(owner)}" value="default" ${configured ? "" : "checked"}> Default</label>
            <label><input type="radio" name="owner-plan-${escapeHtml(owner)}" data-owner-plan-mode="${escapeHtml(owner)}" value="configured" ${configured ? "checked" : ""}> Configured</label>
          </div></div>
        <div class="runtime-owner-plan-fields" ${configured ? "" : "hidden"}>
          <label>ID<input data-owner-plan-id="${escapeHtml(owner)}" value="${escapeHtml(plan.id)}"></label>
          <label>Definition version<input data-owner-plan-version="${escapeHtml(owner)}" value="${escapeHtml(plan.version)}"></label>
          <label>Contract<input data-owner-plan-contract="${escapeHtml(owner)}" value="${escapeHtml(plan.contractVersion)}" readonly></label>
          <label class="wide">Settings JSON<textarea data-owner-plan-settings="${escapeHtml(owner)}" rows="5">${escapeHtml(JSON.stringify(plan.settings, null, 2))}</textarea></label>
        </div>
        <div class="runtime-owner-plan-actions">
          <button type="button" class="btn tiny" data-owner-plan-validate="${escapeHtml(owner)}">Validate Draft</button>
          <button type="button" class="btn tiny" data-owner-plan-apply="${escapeHtml(owner)}">Apply for Future Runs</button>
          <small class="runtime-owner-plan-status idle" data-owner-plan-status="${escapeHtml(owner)}">Draft only: active configuration is unchanged.</small>
        </div>
      </article>`;
    }).join("");
    packageCompositionOutput.innerHTML = `<section class="runtime-package-composition" aria-label="Experimental Package composition">
      <div class="runtime-package-head"><button type="button" class="btn tiny" data-package-composition-back>Back</button><div><strong>Package Manager</strong><small>composition only; installed code and active graphs are unchanged</small></div></div>
      ${notice}
      <div class="runtime-package-section"><h3>Agent Packages</h3>${packageRows || `<div class="runtime-package-empty"><strong>No Agent Packages installed</strong><small>The catalog returned no package manifests.</small></div>`}</div>
      <div class="runtime-package-section"><h3>Orchestration Plan</h3>${orchestrationReference}</div>
      <div class="runtime-package-section"><h3>Core Owner Plans</h3><div class="runtime-owner-plan-grid">${ownerPlans}</div></div>
      <div class="runtime-package-section"><h3>Device Bridges</h3>${bridgeRows}</div>
      <div class="runtime-package-section"><h3>Missing Local Bindings</h3>${bindingRows}</div>
    </section>`;
  }
  packageCompositionOutput.querySelector("[data-package-composition-back]")?.addEventListener("click", closePackageCompositionView);
  packageCompositionOutput.querySelectorAll("[data-package-draft-toggle]").forEach((input) => input.addEventListener("change", () => {
    const [id, version] = String(input.value || "").split("@");
    const key = `${id}@${version}`;
    const retained = (experimentalPackageRefs || []).filter((ref) => `${ref.id}@${ref.version}` !== key);
    if (input.checked) retained.push({ id, version });
    setExperimentalPackageRefs(retained);
    experimentalPackageDraft = experimentalPackageDraft ? { ...experimentalPackageDraft, agent_packages: cloneConfig(experimentalPackageRefs) } : null;
    packageCompositionNotice = { kind: "warn", title: "Package draft membership changed", detail: "Export captures this detached selection; installed dependencies are unchanged." };
    renderPackageComposition();
  }));
  packageCompositionOutput.querySelectorAll("[data-owner-plan-mode]").forEach((input) => input.addEventListener("change", () => {
    const owner = input.getAttribute("data-owner-plan-mode") || "";
    const result = updateOwnerPlanDraftFromControls(owner);
    if (result.ok) renderPackageComposition();
  }));
  packageCompositionOutput.querySelectorAll("[data-owner-plan-id], [data-owner-plan-version], [data-owner-plan-settings]").forEach((input) => input.addEventListener("input", () => {
    const owner = input.getAttribute("data-owner-plan-id") || input.getAttribute("data-owner-plan-version") || input.getAttribute("data-owner-plan-settings") || "";
    updateOwnerPlanDraftFromControls(owner);
  }));
  packageCompositionOutput.querySelectorAll("[data-owner-plan-validate]").forEach((button) => button.addEventListener("click", () =>
    validateOwnerPlanControl(button.getAttribute("data-owner-plan-validate") || "")));
  packageCompositionOutput.querySelectorAll("[data-owner-plan-apply]").forEach((button) => button.addEventListener("click", () =>
    applyOwnerPlanControl(button.getAttribute("data-owner-plan-apply") || "")));
}

function openPackageCompositionView(kind = "packages") {
  if (!packageCompositionOutput) return;
  packageCompositionNotice = packageCompositionNotice || { kind: "idle", title: "Composition view", detail: "Installed dependencies are shown separately from the current draft." };
  const bridgeView = kind === "bridges";
  const id = bridgeView ? BRIDGE_GRAPH_TAB_ID : PACKAGE_MANAGER_TAB_ID;
  upsertGraphTab({ id, kind: bridgeView ? "bridges" : "packages",
    title: bridgeView ? "Device Bridges" : "Package Manager",
    subtitle: bridgeView ? "Package → bridge contracts" : "Composition and exchange", fixed: false });
  activateGraphTab(id);
  if (!bridgeView) ensureOwnerPlanModuleDrafts();
  graphTabsOutput?.scrollIntoView?.({ behavior: "smooth", block: "start" });
}

function closePackageCompositionView() {
  const tab = activeGraphTab();
  const parentTab = graphTabs.find(item => item.id === tab?.parentTabId);
  const returnTabId = parentTab?.id || (graphTabs.some((item) => item.id === tab?.returnTabId && !["bridges", "packages"].includes(item.kind))
    ? tab.returnTabId : MAIN_GRAPH_TAB_ID);
  packageCompositionNotice = null;
  activateGraphTab(returnTabId);
}

function showPackageCompositionWorkspace(show) {
  packageCompositionOutput.hidden = !show;
  document.body.classList.toggle("runtime-package-tab-active", show);
  document.body.classList.toggle("runtime-bridge-tab-active", activeGraphTab()?.kind === "bridges");
  packageCompositionOutput.setAttribute("aria-label", activeGraphTab()?.kind === "bridges" ? "Device Bridges" : "Package Manager");
}

function downloadExperimentalPackage(pkg) {
  const blob = new Blob([`${JSON.stringify(pkg, null, 2)}\n`], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${pkg.id || "experimental_package"}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

async function exportExperimentalPackage() {
  if (isAuthoredReviewTab()) return;
  const graph = currentExperimentalPackageGraph();
  const exportState = AX4LABExperimentalPackages.buildExportState({
    graph,
    catalogPayload: packageCatalogPayload,
    selectedAgentPackages: experimentalPackageRefs,
    modulePayloadCache,
    openModuleTabs: graphTabs,
  });
  if (experimentalPackageRefs === null) setExperimentalPackageRefs(exportState.agentPackages);
  const payload = AX4LABExperimentalPackages.buildExportPayload({
    catalogPayload: packageCatalogPayload,
    graph,
    agentPackages: exportState.agentPackages,
    moduleConfigurations: exportState.moduleConfigurations,
    sourcePackage: experimentalPackageDraft,
  });
  const requestToken = ++experimentalPackageExportToken;
  const requestFingerprint = packageDraftFingerprint();
  const result = await requestJson("/api/packages/experimental/export", { method: "POST", body: JSON.stringify(payload) });
  const acceptance = AX4LABExperimentalPackages.acceptExportResult({
    requestToken,
    activeToken: experimentalPackageExportToken,
    requestFingerprint,
    currentFingerprint: packageDraftFingerprint(),
    result,
    currentDraft: experimentalPackageDraft,
  });
  if (acceptance.reason === "stale") {
    if (result?.ok && result.package) {
      downloadExperimentalPackage(result.package);
      log("Exported the requested Experimental Package snapshot; newer package draft state was preserved.", "warn");
    } else {
      log("Ignored a stale Experimental Package export failure; newer package draft state was preserved.", "warn");
    }
    return { ...result, stale: true };
  }
  if (!acceptance.applied) {
    const errors = acceptance.errors;
    packageCompositionNotice = { kind: "error", title: "Export failed", detail: errors.join("; ") };
    openPackageCompositionView();
    log(`Experimental Package export failed: ${errors.join("; ")}`, "error");
    return result;
  }
  experimentalPackageDraft = cloneConfig(acceptance.draft);
  setExperimentalPackageRefs(result.package.agent_packages || experimentalPackageRefs);
  experimentalPackageBindings = (result.package.bindings || []).map((binding) => ({ ...binding, status: "requires_local_configuration" }));
  packageCompositionNotice = { kind: "ok", title: "Experimental Package exported", detail: `${result.package.id}@${result.package.version} · detached JSON · not persisted or activated` };
  downloadExperimentalPackage(result.package);
  openPackageCompositionView();
  log(`Exported Experimental Package ${result.package.id}; active graph unchanged.`, "ok");
  return result;
}

function dirtyExperimentalPackageTargets(payload) {
  const targets = [];
  const main = graphTabs.find((tab) => tab.id === MAIN_GRAPH_TAB_ID);
  if (main?.dirty || graphConfigFingerprint(main?.graph) !== graphConfigFingerprint(main?.baselineGraph)) targets.push(main?.title || "Main System");
  for (const moduleId of Object.keys(payload?.module_configurations || {})) {
    const tab = graphTabs.find((item) => item.id === `${MODULE_TAB_PREFIX}${moduleId}`);
    if (tab?.dirty) targets.push(tab.title || moduleId);
  }
  return Array.from(new Set(targets));
}

function applyExperimentalPackageDraft(pkg, unresolvedBindings = []) {
  const graph = cloneConfig(pkg.graph);
  graph.metadata = {...(graph.metadata || {}), experimental_package: {
    id: pkg.id, version: pkg.version, display_name: pkg.display_name || pkg.id,
  }};
  const main = graphTabs.find((tab) => tab.id === MAIN_GRAPH_TAB_ID);
  upsertGraphTab({
    id: MAIN_GRAPH_TAB_ID, kind: "main", title: main?.title || "Main System", subtitle: graph.name || graph.id || "Experimental Package draft",
    graphId: graph.id || main?.graphId || "", graph, baselineGraph: main?.baselineGraph || null, fixed: true, dirty: true,
  });
  for (const [moduleId, configuration] of Object.entries(pkg.module_configurations || {})) {
    const payload = normalizedModulePayload(cloneConfig(configuration));
    if (!moduleEditDigests.has(moduleId)) moduleEditDigests.set(moduleId, main?.moduleDigests?.[moduleId] || "missing");
    modulePayloadCache.set(moduleId, payload);
    const existing = graphTabs.find((tab) => tab.id === `${MODULE_TAB_PREFIX}${moduleId}`);
    const moduleGraph = modulePayloadToGraph(payload);
    upsertGraphTab({
      id: `${MODULE_TAB_PREFIX}${moduleId}`, kind: "module", title: payload.module?.label || existing?.title || moduleId,
      subtitle: "imported package draft", moduleId, modulePayload: payload,
      baselineModulePayload: existing?.baselineModulePayload || null, graph: moduleGraph,
      baselineGraph: existing?.baselineGraph || null, fixed: false, dirty: true,
    });
    markModulePreflightDirty(moduleId, "Experimental Package import draft");
  }
  experimentalPackageDraft = cloneConfig(pkg);
  experimentalPackageBindings = cloneConfig(unresolvedBindings || []);
  refreshExperimentalPackageRefs(graph, pkg.agent_packages || []);
  activeGraphTabId = MAIN_GRAPH_TAB_ID;
  selectedNodeId = "";
  canvasAutoSelectNode = true;
  activeRuntimeEdge = null;
  markActivationDirty("Experimental Package import draft");
  renderGraph(graph);
}

async function importExperimentalPackageObject(payload, sourceJson = "") {
  if (isAuthoredReviewTab()) return;
  const dirtyTargets = dirtyExperimentalPackageTargets(payload);
  if (dirtyTargets.length && !window.confirm(`Replace unsaved drafts for ${dirtyTargets.join(", ")}? Imported graph and module configurations remain unsaved until you use the existing Save & Apply controls.`)) {
    packageCompositionNotice = { kind: "warn", title: "Import cancelled", detail: "Existing unsaved graph and module drafts were preserved." };
    openPackageCompositionView();
    return { ok: false, cancelled: true };
  }
  const requestToken = ++experimentalPackageImportToken;
  const requestFingerprint = packageDraftFingerprint();
  let result;
  try {
    result = await requestJson("/api/packages/experimental/import", { method: "POST", body: sourceJson || JSON.stringify(payload) });
  } catch (error) {
    result = { ok: false, errors: [String(error?.message || error)], draft: null };
  }
  const decision = AX4LABExperimentalPackages.acceptImportResult({
    requestToken, activeToken: experimentalPackageImportToken, requestFingerprint,
    currentFingerprint: packageDraftFingerprint(), result, currentDraft: experimentalPackageDraft,
  });
  if (!decision.applied) {
    packageCompositionNotice = decision.reason === "stale"
      ? { kind: "warn", title: "Stale import ignored", detail: "Newer local edits were preserved. Choose the file again to retry." }
      : { kind: "error", title: "Import failed", detail: decision.errors.join("; ") };
    openPackageCompositionView();
    log(`${packageCompositionNotice.title}: ${packageCompositionNotice.detail}`, decision.reason === "failed" ? "error" : "warn");
    return result;
  }
  applyExperimentalPackageDraft(decision.draft, result.unresolved_bindings || []);
  packageCompositionNotice = { kind: "ok", title: "Experimental Package draft loaded", detail: "Graph and module configurations are unsaved drafts; nothing was persisted or activated." };
  openPackageCompositionView();
  setStatus("warn", "Package Draft Loaded", `${decision.draft.id}@${decision.draft.version}: validate and use existing Save & Apply controls explicitly.`);
  log(`Loaded Experimental Package ${decision.draft.id} as an unsaved draft.`, "ok");
  return result;
}

async function importExperimentalPackageFile(file) {
  if (!file) return;
  try {
    const sourceJson = await file.text();
    const payload = AX4LABExperimentalPackages.parsePackageJson(sourceJson);
    return await importExperimentalPackageObject(payload, sourceJson);
  } catch (error) {
    packageCompositionNotice = { kind: "error", title: "Import file rejected", detail: String(error?.message || error) };
    openPackageCompositionView();
    log(`Experimental Package import file rejected: ${error?.message || error}`, "error");
  } finally {
    if (packageImportFile) packageImportFile.value = "";
  }
}

async function exportGraphYaml() {
  if (isAuthoredReviewTab()) return;
  if (activeGraphTab()?.agentReview?.working) return;
  const graph = parseGraphEditor();
  const res = await fetch(`/api/graphs/${graph.id}/export-yaml`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ graph, reason: "runtime_ide_export", author: "runtime_ide", activate: false }),
  });
  const text = await res.text();
  if (!res.ok) {
    throw new Error(text || `${res.status} ${res.statusText}`);
  }
  const blob = new Blob([text], { type: "application/x-yaml" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${graph.id || "runtime_graph"}.yaml`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  log(`Exported graph YAML for ${graph.id}`, "ok");
}

async function importGraphYamlText(yamlText) {
  if (isAuthoredReviewTab()) return;
  if (activeGraphTab()?.agentReview?.working) return;
  const current = parseGraphEditor();
  const graphId = current.id || activeGraph?.id || "atr_closed_loop";
  const result = await requestJson(`/api/graphs/${graphId}/import-yaml`, {
    method: "POST",
    body: JSON.stringify({ yaml_text: yamlText }),
  });
  if (!result.ok) {
    log(`Import YAML failed: ${result.errors.join("; ")}`, "error");
    return;
  }
  selectedNodeId = "";
  canvasAutoSelectNode = true;
  activeRuntimeEdge = null;
  const tab = activeGraphTab();
  if (tab) {
    tab.graph = result.graph;
    tab.dirty = true;
  }
  experimentalPackageDraft = null;
  experimentalPackageBindings = [];
  refreshExperimentalPackageRefs(result.graph);
  markActivationDirty("yaml import draft");
  renderGraph(result.graph);
  setStatus("busy", "YAML Imported", result.compiled ? "Imported draft compiled." : "Imported draft loaded.");
  if (result.compiled_graph) {
    dryRunOutput.innerHTML = compiledGraphSummaryMarkup(result.compiled_graph);
  }
  log(`Imported graph YAML ${result.graph.id}. Validate before saving.`, "ok");
}

async function importGraphYamlFile(file) {
  if (!file) return;
  await importGraphYamlText(await file.text());
  yamlImportFile.value = "";
}

function logicalEdgeCondition(edge) {
  return String(edge?.condition || edge?.metadata?.condition || edge?.metadata?.transition_condition || "").trim();
}

function normalizeDefaultLogicalEdges(graph, sourceStage = "") {
  if (isExecutionGraph(graph)) return;
  graph.transitions = graph.transitions || {};
  graph.edges = Array.isArray(graph.edges) ? graph.edges : [];
  const stages = sourceStage
    ? [sourceStage]
    : Array.from(new Set(graph.edges
      .filter((edge) => edge.metadata?.runtime_edge === "logical_transition")
      .map((edge) => edge.metadata?.from_stage || edge.source)
      .filter(Boolean)));
  for (const stage of stages) {
    const defaultTarget = graph.transitions?.[stage] || "";
    for (const edge of graph.edges) {
      if (edge.metadata?.runtime_edge !== "logical_transition") continue;
      const from = edge.metadata?.from_stage || edge.source;
      if (from !== stage) continue;
      edge.metadata = edge.metadata || {};
      const to = edge.metadata?.to_stage || edge.target;
      const condition = logicalEdgeCondition(edge);
      const isDefault = Boolean(defaultTarget) && to === defaultTarget && ["", "default", "continue", "always"].includes(condition || "default");
      edge.metadata.default_transition = isDefault;
      if (isDefault) {
        edge.condition = null;
        edge.metadata.condition = "default";
        edge.metadata.transition_condition = "default";
        edge.label = `default transition: ${stage} -> ${to}`;
      }
    }
  }
}

function syncLogicalTransitionEdge(graph, source, target, ports = {}) {
  if (isExecutionGraph(graph)) {
    const condition = ports.condition && !['default','next_stage'].some(value=>ports.condition.startsWith(value))
      ? ports.condition : AX4LABExecutionEditor.nextOutcome(graph,source);
    return AX4LABExecutionEditor.upsertEdge(graph,source,target,condition,ports.kind || 'execution',null,ports);
  }
  const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
  const sourceNode = nodes.find((node) => node.stage === source || node.id === source);
  const targetNode = nodes.find((node) => node.stage === target || node.id === target);
  if (!sourceNode || !targetNode) return null;
  graph.transitions = graph.transitions || {};
  graph.edges = Array.isArray(graph.edges) ? graph.edges : [];
  const hadDefault = Boolean(graph.transitions[source]);
  const sameAsDefault = graph.transitions[source] === target;
  const makeDefault = ports.makeDefault === true || !hadDefault || sameAsDefault;
  if (makeDefault) graph.transitions[source] = target;
  const inferred = inferPortPair(sourceNode, targetNode);
  const condition = String(ports.condition || (makeDefault ? "default" : `next_stage:${target}`)).trim() || "next_stage";
  graph.edges = graph.edges.filter((edge) => {
    if (edge.metadata?.runtime_edge !== "logical_transition") return true;
    const from = edge.metadata?.from_stage || edge.source;
    const to = edge.metadata?.to_stage || edge.target;
    const edgeCondition = logicalEdgeCondition(edge) || (edge.metadata?.default_transition ? "default" : "candidate");
    return !(from === source && to === target && edgeCondition === condition);
  });
  if (makeDefault) {
    graph.edges = graph.edges.filter((edge) => {
      if (edge.metadata?.runtime_edge !== "logical_transition") return true;
      const from = edge.metadata?.from_stage || edge.source;
      if (from !== source) return true;
      const to = edge.metadata?.to_stage || edge.target;
      const edgeCondition = logicalEdgeCondition(edge) || (edge.metadata?.default_transition ? "default" : "candidate");
      const defaultLike = ["", "default", "continue", "always"].includes(edgeCondition || "default");
      return !(to !== target && defaultLike);
    });
    for (const edge of graph.edges) {
      if (edge.metadata?.runtime_edge === "logical_transition" && (edge.metadata?.from_stage || edge.source) === source) {
        edge.metadata.default_transition = false;
      }
    }
  }
  graph.edges.push({
    source: sourceNode.id,
    target: targetNode.id,
    condition: condition === "default" ? null : condition,
    label: `${makeDefault ? "default" : "candidate"} transition: ${source} -> ${target}`,
    metadata: {
      runtime_edge: "logical_transition",
      from_stage: source,
      to_stage: target,
      condition,
      transition_condition: condition,
      default_transition: makeDefault,
      auto_ports: ports.autoPorts !== false,
      source_port: ports.sourcePort || inferred.sourceSide,
      target_port: ports.targetPort || inferred.targetSide,
    },
  });
  normalizeDefaultLogicalEdges(graph, source);
  return { source, target, condition, default: makeDefault };
}


function applyTransitionEdit() {
  if (isAuthoredReviewTab()) return;
  if (activeGraphTab()?.agentReview?.working) return;
  if (isAuthoredReviewTab() || activeGraph?.metadata?.read_only) return;
  const graph = parseGraphEditor();
  const { source, target, condition, makeDefault } = transitionConditionSpec();
  if (isExecutionGraph(graph)) {
    if (!source || !target) return;
    activeRuntimeEdge=AX4LABExecutionEditor.upsertEdge(graph,source,target,condition,document.getElementById('ide-execution-edge-kind')?.value || 'execution',activeRuntimeEdge);
    commitExecutionDraft(graph);
    return;
  }
  if (!source || !target) {
    log("Transition source/target is empty.", "error");
    return;
  }
  const previousCondition = String(activeRuntimeEdge?.condition || "").trim();
  const editingSameEdge = activeRuntimeEdge?.source === source && activeRuntimeEdge?.target === target && previousCondition && previousCondition !== condition;
  if (editingSameEdge) {
    graph.edges = Array.isArray(graph.edges) ? graph.edges.filter((edgeItem) => {
      if (edgeItem.metadata?.runtime_edge !== "logical_transition") return true;
      const from = edgeItem.metadata?.from_stage || edgeItem.source;
      const to = edgeItem.metadata?.to_stage || edgeItem.target;
      const edgeCondition = logicalEdgeCondition(edgeItem) || (edgeItem.metadata?.default_transition ? "default" : "candidate");
      return !(from === source && to === target && edgeCondition === previousCondition);
    }) : [];
  }
  const edge = syncLogicalTransitionEdge(graph, source, target, { makeDefault, condition });
  selectedNodeId = findNodeByStage(source)?.id || selectedNodeId;
  activeRuntimeEdge = edge || { source, target, condition };
  updateEdgeEditStatus();
  if (graph.metadata?.ide_tab_kind === "module") {
    applyModuleGraphDraftToEditor(graph);
  }
  markActiveTabDirty(graph);
  renderGraph(graph);
  const routeKind = edge?.default ? "default transition" : "candidate edge";
  renderEdgeRoutePreview(graph);
  log(`Set ${routeKind} ${source} -> ${target} (${condition}). Validate before saving.`, "ok");
}

function setDesignerStatus(message, kind = "info") {
  if (!designerStatus) return;
  designerStatus.textContent = message;
  designerStatus.className = `hint runtime-module-designer-status ${kind}`;
}

function designerModuleIdFromFile(file) {
  const name = String(file?.name || "custom_module.py").replace(/\.py$/i, "");
  return slugify(name, "custom_module");
}

function fillDesignerFromFile(file) {
  if (!file) return;
  const moduleId = designerModuleIdFromFile(file);
  if (designerModuleIdInput && !designerModuleIdInput.value.trim()) designerModuleIdInput.value = moduleId;
  if (designerLabelInput && !designerLabelInput.value.trim()) designerLabelInput.value = titleFromSlug(moduleId);
}

async function createModuleFromDesigner() {
  const file = designerPythonFileInput?.files?.[0];
  if (!file) {
    setDesignerStatus("Select a Python source file first.", "error");
    return;
  }
  fillDesignerFromFile(file);
  const moduleId = slugify(designerModuleIdInput?.value || designerModuleIdFromFile(file), "custom_module");
  const label = designerLabelInput?.value?.trim() || titleFromSlug(moduleId);
  const category = designerCategoryInput?.value?.trim() || "";
  const handler = designerHandlerSelect?.value || "runtime.step_complete";
  const llmRole = designerLlmRoleInput?.value?.trim() || "";
  const notes = designerNotesInput?.value?.trim() || "";
  const sourceText = await file.text();
  designerCreateBtn.disabled = true;
  setDesignerStatus("The configured module-designer endpoint is transforming the Python file into an ATR protocol adapter...", "busy");
  try {
    const result = await requestJson("/api/modules", {
      method: "POST",
      body: JSON.stringify({
        module_id: moduleId,
        label,
        category,
        handler,
        llm_role: llmRole,
        source_filename: file.name,
        source_text: sourceText,
        notes,
        transform_with_llm: true,
      }),
    });
    if (!result.ok) {
      setDesignerStatus(`Module transform failed: ${(result.errors || []).join("; ") || "unknown error"}`, "error");
      log(`Module Designer failed for ${moduleId}: ${(result.errors || []).join("; ")}`, "error");
      return;
    }
    modulePayloadCache.set(result.module_id, result.module);
    rememberExecutionContract(result.module_id, result);
    await loadModules({ preferredModuleId: result.module_id, skipLoad: true });
    moduleSelect.value = result.module_id;
    activeModuleId = result.module_id;
    setModuleJson(result.module);
    updateModuleSummary(result.module.module || {});
    renderModuleGraph(result.module);
    await openModuleGraphTab(result.module_id);
    const warningText = Array.isArray(result.warnings) && result.warnings.length ? ` · warnings: ${result.warnings.join("; ")}` : "";
    setDesignerStatus(`Added ${result.module_id} (${result.transform?.category || "custom"}) using the configured module-designer endpoint.${warningText}`, result.warnings?.length ? "warn" : "ok");
    log(`Module Designer added ${result.module_id}; transformed source: ${result.transform?.transformed_source_path || "handler.py"}`, "ok");
  } catch (err) {
    setDesignerStatus(String(err), "error");
    log(`Module Designer error: ${err}`, "error");
  } finally {
    designerCreateBtn.disabled = false;
  }
}

async function loadHandlers() {
  const result = await requestJson("/api/handlers");
  availableHandlers = Array.isArray(result.handlers) ? result.handlers.slice().sort() : [];
  const metadata = Array.isArray(result.handler_metadata) ? result.handler_metadata : [];
  availableHandlerMetadata = new Map(metadata.map((item) => [String(item.handler_id || ""), item]).filter(([handlerId]) => Boolean(handlerId)));
  handlersOutput.innerHTML = availableHandlers.map((handler) => {
    const status = handlerMetadataStatus(handler);
    const meta = handlerMetadata(handler);
    return `
      <div class="runtime-handler-row ${escapeHtml(status.kind)}">
        <strong>${escapeHtml(handler)}</strong>
        <span>${escapeHtml(status.label)}</span>
        <small>${escapeHtml(meta?.signature || status.detail)}</small>
      </div>
    `;
  }).join("");
  renderDesignerHandlerOptions();
  refreshRuntimeReadinessViews();
}

function renderDesignerHandlerOptions() {
  if (!designerHandlerSelect) return;
  const current = designerHandlerSelect.value || "runtime.step_complete";
  designerHandlerSelect.innerHTML = handlerOptions(current || "runtime.step_complete");
  if (Array.from(designerHandlerSelect.options).some((option) => option.value === current)) designerHandlerSelect.value = current;
  else if (Array.from(designerHandlerSelect.options).some((option) => option.value === "runtime.step_complete")) designerHandlerSelect.value = "runtime.step_complete";
}

async function loadTools() {
  try {
    const result = await requestJson("/api/tools");
    availableTools = Array.isArray(result.tools) ? result.tools : [];
  } catch (err) {
    availableTools = [];
    log(`Tool list unavailable: ${err}`, "warn");
  }
}

async function loadModules(options = {}) {
  const result = await requestJson("/api/modules");
  availableModules = Array.isArray(result.modules) ? result.modules : [];
  const activeTab = activeGraphTab();
  const tabModuleId = activeTab?.kind === "module" ? activeTab.moduleId : "";
  const previous = options.preferredModuleId || tabModuleId || activeModuleId || moduleSelect.value;
  moduleSelect.innerHTML = availableModules
    .map((module) => `<option value="${escapeHtml(module.id)}">${escapeHtml(module.label)} · ${escapeHtml(module.category || "runtime")}</option>`)
    .join("");
  if (previous && Array.from(moduleSelect.options).some((option) => option.value === previous)) moduleSelect.value = previous;
  activeModuleId = moduleSelect.value;
  renderModuleCatalog();
  renderModuleTabs();
  if (activeModuleId && options.skipLoad !== true) {
    const stillActiveTab = activeGraphTab();
    if (stillActiveTab?.kind === "module" && stillActiveTab.moduleId === activeModuleId && stillActiveTab.modulePayload) {
      persistModuleTabPayload(activeModuleId, stillActiveTab.modulePayload, stillActiveTab.graph);
    } else {
      await loadModule(activeModuleId);
    }
  }
  refreshRuntimeReadinessViews();
}

async function loadModule(moduleId = "", options = {}) {
  const requested = moduleId || moduleSelect.value || activeModuleId;
  if (!requested) return;
  const requestedTab=graphTabs.find(tab=>tab.id===`${MODULE_TAB_PREFIX}${requested}`);
  if (requestedTab?.dirty) {
    setStatus('warn','Draft preserved',`${requested}: save or discard local edits before reloading the backend.`);
    log('Backend reload skipped because this module has unsaved edits.','warn');
    return;
  }
  const activeTab = activeGraphTab();
  if (activeTab?.kind === "module" && activeTab.moduleId && requested !== activeTab.moduleId && options.force !== true) {
    const payload = activeTab.modulePayload || modulePayloadCache.get(activeTab.moduleId);
    if (payload) persistModuleTabPayload(activeTab.moduleId, payload, activeTab.graph);
    if (moduleSelect && Array.from(moduleSelect.options).some((option) => option.value === activeTab.moduleId)) moduleSelect.value = activeTab.moduleId;
    activeModuleId = activeTab.moduleId;
    log(`Skipped loading ${requested}; ${activeTab.moduleId} module tab is active.`, "warn");
    return;
  }
  const request=captureModuleRequest(requested);
  const result = await requestJson(`/api/modules/${requested}`);
  if(applyModuleResponse(request,result))log(`Loaded module ${requested}`);
}

function renderModuleGraph(modulePayload = parseModuleEditor()) {
  const payload = modulePayload.module ? modulePayload : { module: modulePayload };
  const module = payload.module || {};
  if (module.execution_graph) {
    moduleGraphOutput.innerHTML=`<p>${module.execution_graph.nodes.length} executable operations · ${module.execution_graph.edges.length} explicit outcome routes. Edit operations in the canvas inspector and routes with Apply/Delete Edge.</p>
      <p>${(module.pre_execution || []).length} outer pre-execution step(s) remain stage policy, outside this owner graph.</p>`;
    return;
  }
  const preSteps = Array.isArray(module.pre_execution) ? module.pre_execution : [];
  const internalSteps = Array.isArray(module.internal_graph) ? module.internal_graph : [];

  const renderSection = (title, hint, phase, steps, defaultKind) => `
    <div class="runtime-module-step-section" data-module-step-section="${escapeHtml(phase)}">
      <div class="panel-title-row runtime-ide-subtitle">
        <h3>${escapeHtml(title)}</h3>
        <span class="hint">${escapeHtml(hint)} · ${steps.length} step(s)</span>
      </div>
      ${steps.length ? steps.map((step, index) => `
        <div class="runtime-module-step" draggable="true" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}">
          <strong>${escapeHtml(step.label || step.id || `${title} ${index + 1}`)}</strong>
          <span>${escapeHtml(step.id || "no-id")} · ${escapeHtml(step.kind || defaultKind)}${step.enabled === false ? " · disabled" : ""}</span>
          <div class="runtime-module-step-fields">
            <label class="runtime-handler-select-label">id
              <input class="text-input runtime-module-step-field" data-module-step-field="id" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}" value="${escapeHtml(step.id || "")}" />
            </label>
            <label class="runtime-handler-select-label">label
              <input class="text-input runtime-module-step-field" data-module-step-field="label" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}" value="${escapeHtml(step.label || "")}" />
            </label>
            <label class="runtime-handler-select-label">kind
              <input class="text-input runtime-module-step-field" data-module-step-field="kind" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}" value="${escapeHtml(step.kind || defaultKind)}" />
            </label>
            <label class="runtime-handler-select-label">step handler
              <select class="text-input runtime-module-step-handler" data-module-step-handler="${index}" data-module-step-phase="${escapeHtml(phase)}">${handlerOptions(step.handler || module.handler || "")}</select>
            </label>
            ${phase === "pre_execution" ? `
              <label class="runtime-handler-select-label">output key
                <input class="text-input runtime-module-step-field" data-module-step-field="output_key" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}" value="${escapeHtml(step.output_key || "")}" />
              </label>
              <label class="runtime-handler-select-label">event type
                <input class="text-input runtime-module-step-field" data-module-step-field="event_type" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}" value="${escapeHtml(step.event_type || "")}" />
              </label>
              <label class="runtime-module-step-enabled">
                <input type="checkbox" data-module-step-field="enabled" data-module-step-index="${index}" data-module-step-phase="${escapeHtml(phase)}" ${step.enabled === false ? "" : "checked"} /> enabled
              </label>
            ` : ""}
          </div>
          <div class="runtime-module-step-actions">
            <button class="btn tiny" type="button" data-module-step-up="${index}" data-module-step-phase="${escapeHtml(phase)}">Up</button>
            <button class="btn tiny" type="button" data-module-step-down="${index}" data-module-step-phase="${escapeHtml(phase)}">Down</button>
            <button class="btn tiny danger" type="button" data-module-step-delete="${index}" data-module-step-phase="${escapeHtml(phase)}">Delete</button>
          </div>
        </div>
      `).join("") : `<div class="runtime-module-empty">No ${escapeHtml(title.toLowerCase())} steps.</div>`}
      <button class="btn tiny" type="button" data-module-step-add="${escapeHtml(phase)}">Add ${escapeHtml(title)} Step</button>
    </div>
  `;

  moduleGraphOutput.innerHTML = `
    ${renderSection("Pre-Execution", "runs before stage handler", "pre_execution", preSteps, "pre_stage")}
    ${renderSection("Internal Graph", "emitted as module trace", "internal_graph", internalSteps, "internal_step")}
  `;
  moduleGraphOutput.querySelectorAll("[data-module-step-up]").forEach((el) => {
    el.addEventListener("click", () => moveModuleStep(Number(el.getAttribute("data-module-step-up")), -1, el.getAttribute("data-module-step-phase") || "internal_graph"));
  });
  moduleGraphOutput.querySelectorAll("[data-module-step-down]").forEach((el) => {
    el.addEventListener("click", () => moveModuleStep(Number(el.getAttribute("data-module-step-down")), 1, el.getAttribute("data-module-step-phase") || "internal_graph"));
  });
  moduleGraphOutput.querySelectorAll("[data-module-step-delete]").forEach((el) => {
    el.addEventListener("click", () => deleteModuleStep(Number(el.getAttribute("data-module-step-delete")), el.getAttribute("data-module-step-phase") || "internal_graph"));
  });
  moduleGraphOutput.querySelectorAll("[data-module-step-handler]").forEach((el) => {
    el.addEventListener("change", () => updateModuleStepHandler(Number(el.getAttribute("data-module-step-handler")), el.value, el.getAttribute("data-module-step-phase") || "internal_graph"));
  });
  moduleGraphOutput.querySelectorAll("[data-module-step-field]").forEach((el) => {
    const eventName = el.getAttribute("type") === "checkbox" ? "change" : "input";
    el.addEventListener(eventName, () => updateModuleStepField(
      Number(el.getAttribute("data-module-step-index")),
      el.getAttribute("data-module-step-field") || "",
      el.getAttribute("type") === "checkbox" ? Boolean(el.checked) : el.value,
      el.getAttribute("data-module-step-phase") || "internal_graph",
    ));
  });
  moduleGraphOutput.querySelectorAll("[data-module-step-add]").forEach((el) => {
    el.addEventListener("click", () => addModuleStep(el.getAttribute("data-module-step-add") || "internal_graph"));
  });
  moduleGraphOutput.querySelectorAll("[data-module-step-index]").forEach((el) => {
    el.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/plain", JSON.stringify({
        index: Number(el.getAttribute("data-module-step-index") || "0"),
        phase: el.getAttribute("data-module-step-phase") || "internal_graph",
      }));
    });
    el.addEventListener("dragover", (event) => event.preventDefault());
    el.addEventListener("drop", (event) => {
      event.preventDefault();
      let source = { index: Number(event.dataTransfer.getData("text/plain")), phase: el.getAttribute("data-module-step-phase") || "internal_graph" };
      try {
        source = JSON.parse(event.dataTransfer.getData("text/plain"));
      } catch (_error) {
        source = { index: Number(event.dataTransfer.getData("text/plain")), phase: el.getAttribute("data-module-step-phase") || "internal_graph" };
      }
      const targetPhase = el.getAttribute("data-module-step-phase") || "internal_graph";
      if ((source.phase || "internal_graph") !== targetPhase) {
        log("Cross-phase drag is disabled; use add/delete to move between pre_execution and internal_graph.", "warn");
        return;
      }
      reorderModuleStep(Number(source.index), Number(el.getAttribute("data-module-step-index")), targetPhase);
    });
  });
}

function modulePayloadWithSteps() {
  const payload = parseModuleEditor();
  const wrapped = payload.module ? payload : { module: payload };
  wrapped.module.pre_execution = Array.isArray(wrapped.module.pre_execution) ? wrapped.module.pre_execution : [];
  wrapped.module.internal_graph = Array.isArray(wrapped.module.internal_graph) ? wrapped.module.internal_graph : [];
  return wrapped;
}

function moduleStepsForPhase(module, phase = "internal_graph") {
  module.pre_execution = Array.isArray(module.pre_execution) ? module.pre_execution : [];
  module.internal_graph = Array.isArray(module.internal_graph) ? module.internal_graph : [];
  return phase === "pre_execution" ? module.pre_execution : module.internal_graph;
}

function readInputValue(id) {
  return document.getElementById(id)?.value?.trim() || "";
}

function readNumberInput(id) {
  const raw = readInputValue(id);
  if (!raw) return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

function readCheckbox(id) {
  return Boolean(document.getElementById(id)?.checked);
}

function parseLineList(value) {
  return String(value || "")
    .split(/\r?\n|,/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function updateModuleConfigFromForm() {
  const payload = modulePayloadWithSteps();
  const module = payload.module;
  module.handler = document.getElementById("ide-module-handler-select")?.value || module.handler || "";
  module.llm_role = readInputValue("ide-module-llm-role");
  const backend = readInputValue("ide-module-llm-backend");
  const model = readInputValue("ide-module-llm-model");
  module.llm = {};
  if (backend) module.llm.backend = backend;
  if (model) module.llm.model = model;
  if (!Object.keys(module.llm).length) delete module.llm;
  const timeout = readNumberInput("ide-module-timeout");
  if (timeout === null) delete module.timeout_s;
  else module.timeout_s = timeout;
  const maxAttempts = readNumberInput("ide-module-retry");
  if (maxAttempts === null) delete module.retry;
  else module.retry = { ...(module.retry || {}), max_attempts: Math.trunc(maxAttempts) };
  const checkedTools = Array.from(document.querySelectorAll("[data-module-tool-checkbox]:checked"))
    .map((input) => input.value)
    .filter(Boolean);
  const manualTools = parseLineList(document.getElementById("ide-module-tools")?.value || "");
  module.tools = Array.from(new Set([...checkedTools, ...manualTools]));
  const promptPath = readInputValue("ide-module-prompt-path");
  const systemPrompt = document.getElementById("ide-module-prompt-system")?.value || "";
  const developerPrompt = document.getElementById("ide-module-prompt-developer")?.value || "";
  module.prompt = {};
  if (promptPath) module.prompt.path = promptPath;
  if (systemPrompt.trim()) module.prompt.system = systemPrompt.trim();
  if (developerPrompt.trim()) module.prompt.developer = developerPrompt.trim();
  if (!Object.keys(module.prompt).length) delete module.prompt;
  module.safety = {
    ...(module.safety || {}),
    live_requires_validation: readCheckbox("ide-module-live-validation"),
    dry_run_supported: readCheckbox("ide-module-dry-run-supported"),
    requires_human_approval: readCheckbox("ide-module-human-approval"),
  };
  markModulePreflightDirty(module.id || activeModuleId, "module config changed");
  setModuleJson(payload);
  updateModuleSummary(module);
  renderModuleGraph(payload);
  refreshOpenModuleGraphTab(module.id || activeModuleId);
  log(`Updated module config draft for ${module.id || activeModuleId}. Validate before saving.`, "ok");
}

function updateModuleHandler(handler) {
  const payload = modulePayloadWithSteps();
  payload.module.handler = handler;
  for (const step of [...payload.module.pre_execution, ...payload.module.internal_graph]) {
    if (!step.handler) step.handler = handler;
  }
  markModulePreflightDirty(payload.module?.id || activeModuleId, "module handler changed");
  setModuleJson(payload);
  updateModuleSummary(payload.module);
  renderModuleGraph(payload);
  refreshOpenModuleGraphTab(payload.module?.id || activeModuleId);
  log(`Updated module handler to ${handler}. Validate before saving.`, "ok");
}

function updateModuleStepHandler(index, handler, phase = "internal_graph") {
  updateModuleStepField(index, "handler", handler, phase, { rerender: true });
}

function updateModuleStepField(index, field, value, phase = "internal_graph", options = {}) {
  const payload = modulePayloadWithSteps();
  if(payload.module.execution_graph && phase==='internal_graph')return;
  const steps = moduleStepsForPhase(payload.module, phase);
  if (!field || index < 0 || index >= steps.length) return;
  if (field === "enabled") {
    steps[index][field] = Boolean(value);
  } else if (field === "id") {
    steps[index][field] = String(value || "").trim();
  } else if (String(value || "").trim()) {
    steps[index][field] = String(value).trim();
  } else {
    delete steps[index][field];
  }
  markModulePreflightDirty(payload.module?.id || activeModuleId, `module ${phase} step changed`);
  setModuleJson(payload);
  if (options.rerender) renderModuleGraph(payload);
  log(`Updated ${phase} step ${index + 1} ${field}. Validate before saving.`, "ok");
}

function moveModuleStep(index, delta, phase = "internal_graph") {
  reorderModuleStep(index, index + delta, phase);
}

function reorderModuleStep(fromIndex, toIndex, phase = "internal_graph") {
  const payload = modulePayloadWithSteps();
  const steps = moduleStepsForPhase(payload.module, phase);
  if (fromIndex < 0 || fromIndex >= steps.length || toIndex < 0 || toIndex >= steps.length || fromIndex === toIndex) return;
  const [item] = steps.splice(fromIndex, 1);
  steps.splice(toIndex, 0, item);
  markModulePreflightDirty(payload.module?.id || activeModuleId, `module ${phase} step reordered`);
  setModuleJson(payload);
  renderModuleGraph(payload);
  refreshOpenModuleGraphTab(payload.module?.id || activeModuleId);
  log(`Reordered ${phase} step ${fromIndex + 1} -> ${toIndex + 1}. Validate before saving.`, "ok");
}

function deleteModuleStep(index, phase = "internal_graph") {
  const payload = modulePayloadWithSteps();
  const steps = moduleStepsForPhase(payload.module, phase);
  if (index < 0 || index >= steps.length) return;
  const [removed] = steps.splice(index, 1);
  markModulePreflightDirty(payload.module?.id || activeModuleId, `module ${phase} step deleted`);
  setModuleJson(payload);
  renderModuleGraph(payload);
  refreshOpenModuleGraphTab(payload.module?.id || activeModuleId);
  log(`Deleted ${phase} step ${removed?.id || index + 1}. Validate before saving.`, "ok");
}

function addModuleStep(phase = "internal_graph") {
  const payload = modulePayloadWithSteps();
  if(payload.module.execution_graph) {
    log('Add a registered owner operation from the canvas inspector.','warn');
    return;
  }
  const steps = moduleStepsForPhase(payload.module, phase);
  const nextIndex = steps.length + 1;
  const defaultHandler = payload.module.handler || availableHandlers[0] || "";
  const isPre = phase === "pre_execution";
  steps.push({
    id: `${isPre ? "pre_step" : "step"}_${String(nextIndex).padStart(2, "0")}`,
    label: `${isPre ? "Pre Step" : "Step"} ${nextIndex}`,
    kind: isPre ? "pre_stage" : "internal_step",
    handler: defaultHandler,
    ...(isPre ? { output_key: `pre_step_${String(nextIndex).padStart(2, "0")}`, event_type: "module_pre_step_completed", enabled: true } : {}),
  });
  markModulePreflightDirty(payload.module?.id || activeModuleId, `module ${phase} step added`);
  setModuleJson(payload);
  renderModuleGraph(payload);
  refreshOpenModuleGraphTab(payload.module?.id || activeModuleId);
  log(`Added ${phase} step ${nextIndex}. Validate before saving.`, "ok");
}

async function saveModule(options = {}) {
  if(isExecutionGraph())applyModuleGraphDraftToEditor(parseGraphEditor());
  const modulePayload = parseModuleEditor();
  const module = modulePayload.module || modulePayload;
  const moduleId = module.id || activeModuleId;
  let saveFingerprint = modulePayloadFingerprint(modulePayload);
  if (options.enforcePreflight) {
    const preflight = moduleSavePreflightStatus(moduleId, modulePayload);
    if (!preflight.ok) {
      setStatus("warn", "Module Save Blocked", `${moduleId}: validate and dry-run this exact draft before saving.`);
      dryRunOutput.innerHTML = moduleSavePreflightBlockedMarkup(moduleId, preflight);
      log(`Module save blocked for ${moduleId}: validation=${preflight.validationOk} dry_run=${preflight.dryRunOk}`, "warn");
      return null;
    }
    saveFingerprint = preflight.fingerprint;
  }
  const request=captureModuleRequest(moduleId);
  const result = await requestJson(`/api/modules/${moduleId}`, {
    method: "PUT",
    body: JSON.stringify({ module: modulePayload, expected_module_digest: request.expectedModuleDigest,
      reason: "runtime_ide_module_save", author: "runtime_ide", activate: true }),
  });
  if (!moduleRequestDraftState(request).owns) return result;
  if (!result.ok) {
    const errors = result.errors || ["module save failed"];
    if(moduleRequestOwnsView(request)) {
      setStatus("error", "Module Save Failed", errors.join("; "));
      dryRunOutput.innerHTML = moduleValidationResultMarkup({ ok: false, errors }, moduleId);
    }
    setModulePreflightEvidence(moduleId, "save", { ok: false, fingerprint: saveFingerprint, detail: errors.join("; ") });
    log(`Module save failed for ${moduleId}: ${errors.join("; ")}`, "error");
    return result;
  }
  if (result.module_digest) acknowledgeModuleRevision(moduleId, result.module_digest);
  if (result.dry_run?.ok) {
    setModulePreflightEvidence(moduleId, "dry_run", {
      ok: true,
      sequence: result.dry_run.sequence || [],
      summary: result.dry_run.summary || {},
      fingerprint: saveFingerprint,
      detail: `${(result.dry_run.sequence || []).length} step(s), server verified`,
    });
  }
  setModulePreflightEvidence(moduleId, "save", { ok: true, fingerprint: saveFingerprint, detail: result.version?.version_id || "module version saved", version_id: result.version?.version_id || "" });
  log(`Saved module ${moduleId} ${result.version?.version_id || "version recorded"}`, "ok");
  const refreshed=await requestJson(`/api/modules/${moduleId}`);
  if (result.module_digest && refreshed.module_digest !== result.module_digest) {
    log(`${moduleId} changed again after saving. Local edits preserved; reload and review before retrying.`, "warn");
    return result;
  }
  applyModuleResponse(request,refreshed,{saved:true});
  return result;
}

function acknowledgeModuleRevision(id, digest) {
  moduleEditDigests.set(id, digest);
  const main = graphTabs.find(tab => tab.kind === "main");
  if (main?.moduleDigests && Object.hasOwn(main.moduleDigests,id)) {
    if (main.moduleDigests[id] !== digest) liveGateSnapshot.gate_ok = false;
    main.moduleDigests[id] = digest;
    runLiveConfirmInput.checked = false;
  }
}

async function validateModule(targetOutput = null) {
  const modulePayload = parseModuleEditor();
  const module = modulePayload.module || modulePayload;
  const moduleId = module.id || activeModuleId;
  const result = await requestJson(`/api/modules/${moduleId}/validate`, {
    method: "POST",
    body: JSON.stringify({ module: modulePayload, reason: "runtime_ide_module_validate", author: "runtime_ide", activate: false }),
  });
  const errors = Array.isArray(result.errors) ? result.errors : [];
  const fingerprint = modulePayloadFingerprint(modulePayload);
  setModulePreflightEvidence(moduleId, "validation", { ok: result.ok, errors, fingerprint, detail: errors.join("; ") || "module validated" });
  setStatus(result.ok ? "busy" : "warn", result.ok ? "Module Valid" : "Module Invalid", errors.join("; ") || `${moduleId} internal graph validated.`);
  if (targetOutput) {
    targetOutput.innerHTML = moduleValidationResultMarkup(result, moduleId);
  } else if (currentGraphTabKind() === "module") {
    dryRunOutput.innerHTML = moduleValidationResultMarkup(result, moduleId);
  }
  log(`Module validate ${result.ok ? "ok" : "failed"}: ${errors.join("; ") || "valid"}`, result.ok ? "ok" : "error");
}

async function dryRunModule(targetOutput = null) {
  const modulePayload = parseModuleEditor();
  const module = modulePayload.module || modulePayload;
  const moduleId = module.id || activeModuleId;
  const result = await requestJson(`/api/modules/${moduleId}/dry-run`, {
    method: "POST",
    body: JSON.stringify({ module: modulePayload, reason: "runtime_ide_module_dry_run", author: "runtime_ide", activate: false }),
  });
  const sequence = Array.isArray(result.sequence) ? result.sequence : [];
  updateModuleSummary(module);
  const status = document.getElementById("ide-module-config-status");
  if (status) {
    status.innerHTML = `module dry-run: ${escapeHtml(result.ok ? "ok" : "failed")} · ${escapeHtml(sequence.length)} step(s)`;
  }
  const fingerprint = modulePayloadFingerprint(modulePayload);
  setModulePreflightEvidence(moduleId, "dry_run", { ok: result.ok, sequence, summary: result.summary || {}, fingerprint, detail: `${sequence.length} step(s), no hardware calls` });
  const evidenceMarkup = moduleDryRunResultMarkup(result, moduleId);
  if (targetOutput) {
    targetOutput.innerHTML = evidenceMarkup;
  } else if (currentGraphTabKind() === "module") {
    dryRunOutput.innerHTML = evidenceMarkup;
  }
  moduleGraphOutput.insertAdjacentHTML(
    "afterbegin",
    `<div class="runtime-module-dry-run-result">${sequence.map((item) => `<div>${escapeHtml(item.step)}. [${escapeHtml(item.phase || "internal_graph")}] ${escapeHtml(item.label)} <small>${escapeHtml(item.handler || item.kind)}${item.executable ? " · executable" : " · checkpoint"}</small></div>`).join("")}</div>`,
  );
  setStatus(result.ok ? "busy" : "warn", result.ok ? "Module Dry-run Complete" : "Module Dry-run Failed", `${moduleId}: ${sequence.length} step(s), no hardware calls.`);
  log(`Module dry-run ${result.ok ? "ok" : "failed"}`, result.ok ? "ok" : "error");
}

function eventStage(event) {
  return String(
    event?.node_id ||
      event?.payload?.node_id ||
      event?.payload?.stage ||
      event?.timestamp_stage ||
      event?.state?.stage ||
      "",
  );
}

function eventTypeName(event) {
  if (event?.event_type === "replay_event") return "replay_event";
  return String(event?.type || event?.event_type || "event");
}

function eventSeverity(event) {
  const explicit = String(event?.severity || event?.level || event?.status || event?.payload?.status || "").toLowerCase();
  const type = eventTypeName(event).toLowerCase();
  if (explicit.includes("error") || explicit.includes("fail") || type.includes("error") || type.includes("fail")) return "error";
  if (explicit.includes("warn") || explicit.includes("blocked") || explicit.includes("pending") || type.includes("approval")) return "warn";
  if (explicit === "info" || explicit.includes("done") || explicit.includes("ok") || explicit.includes("success") || type.includes("complete") || type.includes("compiled") || type.includes("created")) return "ok";
  return "idle";
}

function eventTimestamp(event) {
  return String(event?.ts || event?.timestamp || event?.created_at || "");
}

function eventNode(event) {
  const nodeId = String(event?.node_id || event?.payload?.node_id || event?.payload?.node || eventStage(event) || "");
  return findNodeById(nodeId) || findNodeByStage(nodeId) || null;
}

function eventPayloadSummary(event) {
  const payload = event?.payload && typeof event.payload === "object" ? event.payload : {};
  const keys = Object.keys(payload).slice(0, 4);
  if (event?.message) return event.message;
  if (keys.length) return keys.map((key) => `${key}=${compactJson(payload[key])}`).join(" · ");
  return "no payload summary";
}

function isModuleTraceEvent(event) {
  const type = eventTypeName(event);
  return type.startsWith('execution.') || type.startsWith("module.step.") || type.startsWith("module.graph.") || type.startsWith("module.pre_step.");
}

function moduleIdFromEvent(event) {
  const payload = event?.payload && typeof event.payload === "object" ? event.payload : {};
  const moduleRuntime = payload.module_runtime && typeof payload.module_runtime === "object" ? payload.module_runtime : {};
  return String(payload.module_id || moduleRuntime.module_id || event?.module_id || "");
}

function moduleStepFromEvent(event) {
  const payload = event?.payload && typeof event.payload === "object" ? event.payload : {};
  return payload.module_step && typeof payload.module_step === "object" ? payload.module_step : {};
}

function moduleTraceEventsForStage(stage = "", moduleId = "", limit = 80, runId = "") {
  const cleanStage = String(stage || "");
  const cleanModule = String(moduleId || "").split("/").filter(Boolean).pop() || String(moduleId || "");
  const executionTab=graphTabs.find(tab=>tab.moduleId===cleanModule && isExecutionGraph(tab.graph));
  if(executionTab) return executionTraceProjection(executionTab.graph,runId).events.filter(event=>!stage || event.payload.node_id===stage).slice(0,limit).reverse();
  if(modulePayloadCache.get(cleanModule)?.module?.execution_graph) return [];
  const selectedRun = runId || currentRunId || latestStateSnapshot?.state?.run_id || "";
  const matchesTrace = (event, enforceRun = true) => {
    if (!isModuleTraceEvent(event)) return false;
    if (enforceRun && selectedRun && event.run_id && event.run_id !== selectedRun) return false;
    const rawEventModule = moduleIdFromEvent(event);
    const eventModule = rawEventModule.split("/").filter(Boolean).pop() || rawEventModule;
    const eventStageValue = eventStage(event) || event?.payload?.node_id || event?.node_id || "";
    const stageMatch = !cleanStage || eventStageValue === cleanStage || event?.payload?.node_id === cleanStage;
    const moduleMatch = !cleanModule || eventModule === cleanModule;
    return stageMatch && moduleMatch;
  };
  const scoped = recentRuntimeEvents.filter((event) => matchesTrace(event, true));
  const source = scoped.length ? scoped : recentRuntimeEvents.filter((event) => matchesTrace(event, false));
  return source.slice(0, limit).reverse();
}

function moduleTraceSummary(traceEvents = []) {
  return traceEvents.reduce(
    (acc, event) => {
      const type = eventTypeName(event);
      acc.total += 1;
      if (type.startsWith("module.graph.")) acc.graph += 1;
      if (type.startsWith("module.step.")) acc.step += 1;
      if (type.startsWith("module.pre_step.")) acc.pre += 1;
      if (type.endsWith("failed")) acc.failed += 1;
      if (event?.payload?.executable) acc.executable += 1;
      return acc;
    },
    { total: 0, graph: 0, step: 0, pre: 0, executable: 0, failed: 0 },
  );
}

function renderModuleTraceMarkup(stage = "", moduleId = "", selectedEvent = null) {
  const traceEvents = moduleTraceEventsForStage(stage, moduleId, 80, selectedEvent?.run_id || "");
  if (!traceEvents.length) return "";
  const summary = moduleTraceSummary(traceEvents);
  const selectedId = selectedEvent?.event_id || "";
  return `
    <section class="runtime-module-trace-panel">
      <div class="runtime-module-trace-head">
        <span><strong>${escapeHtml(summary.total)}</strong><small>module events</small></span>
        <span><strong>${escapeHtml(summary.step)}</strong><small>internal steps</small></span>
        <span><strong>${escapeHtml(summary.pre)}</strong><small>pre steps</small></span>
        <span><strong>${escapeHtml(summary.executable)}</strong><small>executable</small></span>
        <span class="${summary.failed ? "error" : "ok"}"><strong>${escapeHtml(summary.failed)}</strong><small>failed</small></span>
      </div>
      <div class="runtime-module-trace-list">
        ${traceEvents.map((event) => {
          const type = eventTypeName(event);
          const step = moduleStepFromEvent(event);
          const severity = eventSeverity(event);
          const selected = selectedId && event.event_id === selectedId ? " selected" : "";
          const executable = Boolean(event?.payload?.executable || step.executable);
          const handlerConfigured = Boolean(event?.payload?.handler_configured || step.handler);
          const label = step.label || step.id || type;
          const handler = step.handler || event?.payload?.module_runtime?.handler || event?.payload?.agent || event.agent || "checkpoint";
          return `
            <div class="runtime-module-trace-row ${escapeHtml(severity)}${selected}">
              <span class="runtime-timeline-severity-dot ${escapeHtml(severity)}"></span>
              <div>
                <strong>${escapeHtml(type)} · ${escapeHtml(label)}</strong>
                <small>${escapeHtml(step.id || "module")} · ${escapeHtml(handler)} · ${escapeHtml(eventTimestamp(event) || "no timestamp")}</small>
                <em>${escapeHtml(executable ? "handler-backed step" : handlerConfigured ? "configured checkpoint" : "checkpoint event")}</em>
              </div>
            </div>
          `;
        }).join("")}
      </div>
    </section>
  `;
}

function eventJsonPreview(value, limit = 2600) {
  try {
    const text = JSON.stringify(value ?? {}, null, 2);
    return text.length > limit ? `${text.slice(0, limit)}\n... truncated` : text;
  } catch (err) {
    return String(value || "").slice(0, limit);
  }
}

function timelineStats(events) {
  const counts = events.reduce(
    (acc, event) => {
      const severity = eventSeverity(event);
      acc.total += 1;
      acc[severity] = (acc[severity] || 0) + 1;
      return acc;
    },
    { total: 0, ok: 0, warn: 0, error: 0, idle: 0 },
  );
  const stages = Array.from(new Set(events.map((event) => eventStage(event)).filter(Boolean)));
  return { ...counts, stages };
}

function timelinePoints(events) {
  const points = events.map((event, index) => ({index, time: Date.parse(eventTimestamp(event))}))
    .filter(point => Number.isFinite(point.time)).sort((a,b) => a.time - b.time);
  return points.map(({index, time}) => ({index, offset: time - points[0].time}));
}

function renderRunTimeline() {
  const events = recentRuntimeEvents.slice(0, 40);
  if (!events.length) {
    selectedTimelineEventIndex = -1;
    runTimelineOutput.innerHTML = "<div>No runtime events yet.</div>";
    renderSelectedEventDetail();
    if (replayOutput) replayOutput.innerHTML = "<div>Select a runtime event to preview replay from that stage.</div>";
    return;
  }
  if (selectedTimelineEventIndex >= events.length) selectedTimelineEventIndex = -1;
  const stats = timelineStats(events);
  const tracks = globalThis.AX4LABWorkbench?.timeline(timelinePoints(events), events, selectedTimelineEventIndex) || "";
  const expanded = !tracks || runTimelineOutput.querySelector("details")?.open;
  runTimelineOutput.innerHTML = `
    ${tracks}
    <details ${expanded ? "open" : ""}><summary>Event list · ${events.length}</summary>
    <div class="runtime-timeline-summary">
      <span><strong>${escapeHtml(stats.total)}</strong><small>events</small></span>
      <span class="ok"><strong>${escapeHtml(stats.ok)}</strong><small>ok</small></span>
      <span class="warn"><strong>${escapeHtml(stats.warn)}</strong><small>warn</small></span>
      <span class="error"><strong>${escapeHtml(stats.error)}</strong><small>error</small></span>
      <span><strong>${escapeHtml(stats.stages.length)}</strong><small>stages</small></span>
    </div>
    <div class="runtime-timeline-list">
      ${events
        .map((event, index) => {
          const selected = index === selectedTimelineEventIndex ? " selected" : "";
          const type = eventTypeName(event);
          const stage = eventStage(event) || "n/a";
          const ts = eventTimestamp(event);
          const severity = eventSeverity(event);
          const node = eventNode(event);
          const handler = node?.handler || event.agent || event.payload?.agent || "runtime";
          return `
            <button class="runtime-timeline-item ${escapeHtml(severity)}${selected}" data-event-index="${index}" type="button">
              <span class="runtime-timeline-severity-dot ${escapeHtml(severity)}"></span>
              <strong>${escapeHtml(type)}</strong>
              <span>${escapeHtml(stage)}</span>
              <small>${escapeHtml(handler)} · ${escapeHtml(ts || "no timestamp")}</small>
            </button>
          `;
        })
        .join("")}
    </div>
    </details>
  `;
  runTimelineOutput.querySelectorAll("[data-event-index]").forEach((el) => {
    el.addEventListener("click", () => inspectTimelineEvent(Number(el.getAttribute("data-event-index"))));
  });
  renderSelectedEventDetail();
}

function selectedTimelineEvent() {
  return selectedTimelineEventIndex >= 0 ? recentRuntimeEvents[selectedTimelineEventIndex] : null;
}

function timelineIndexForEventId(eventId = "") {
  const clean = String(eventId || "");
  if (!clean) return -1;
  return recentRuntimeEvents.findIndex((event) => String(event.event_id || "") === clean);
}

function artifactRelatedEventId(artifact = {}) {
  const related = artifactRelatedEvent(artifact);
  return String(related?.event_id || "");
}

function relatedArtifactsForEvent(event = null) {
  if (!event) return [];
  const eventId = String(event.event_id || "");
  const payloadText = JSON.stringify(event.payload || {});
  return currentArtifacts
    .map((artifact, index) => ({ artifact, index, relatedId: artifactRelatedEventId(artifact) }))
    .filter(({ artifact, relatedId }) => {
      const path = String(artifact?.path || "");
      const name = String(artifact?.name || "");
      return (eventId && relatedId === eventId) || (path && payloadText.includes(path)) || (name && payloadText.includes(name));
    });
}

function selectedTransitionSummary(event = null) {
  if (!event) return { label: "n/a", target: "", candidateCount: 0 };
  const payload = event.payload && typeof event.payload === "object" ? event.payload : {};
  const selected = payload.selected_transition || payload.transition || event.selected_transition || {};
  const candidates = payload.transition_candidates || event.transition_candidates || [];
  const candidateCount = Array.isArray(candidates)
    ? candidates.length
    : candidates && typeof candidates === "object"
      ? Object.values(candidates).reduce((acc, items) => acc + (Array.isArray(items) ? items.length : 0), 0)
      : 0;
  if (selected && typeof selected === "object" && Object.keys(selected).length) {
    const condition = selected.condition || selected.route || selected.label || "selected";
    const target = selected.next_stage || selected.target || selected.to_stage || selected.node_id || "";
    return {
      label: target ? `${condition} -> ${target}` : String(condition),
      target: String(target || ""),
      candidateCount,
    };
  }
  const nextStage = payload.next_stage || payload.target_stage || payload.to_stage || event.next_stage || "";
  if (nextStage) {
    return { label: `next -> ${nextStage}`, target: String(nextStage), candidateCount };
  }
  return { label: candidateCount ? `${candidateCount} candidate(s)` : "no route change", target: "", candidateCount };
}

function selectedEventDecisionStripMarkup(event = null, node = null, stage = "") {
  if (!event) return "";
  const severity = eventSeverity(event);
  const relatedArtifacts = relatedArtifactsForEvent(event);
  const route = selectedTransitionSummary(event);
  const canReplay = Boolean(stage && activeGraph?.stage_dispatch?.[stage]);
  const moduleId = node?.module_id || event.module_id || event.payload?.module_id || moduleIdFromEvent(event) || "n/a";
  const runId = event.run_id || currentRunId || "n/a";
  return `
    <div class="runtime-event-decision-strip ${escapeHtml(severity)}">
      <span>
        <small>Event Status</small>
        <strong>${escapeHtml(severity.toUpperCase())}</strong>
        <em>${escapeHtml(eventTypeName(event))}</em>
      </span>
      <span>
        <small>Runtime Target</small>
        <strong>${escapeHtml(stage || "n/a")}</strong>
        <em>${escapeHtml(moduleId)}</em>
      </span>
      <span>
        <small>Route Decision</small>
        <strong>${escapeHtml(route.label)}</strong>
        <em>${escapeHtml(route.candidateCount ? `${route.candidateCount} candidate(s) checked` : "default/effective route")}</em>
      </span>
      <span>
        <small>Replay Basis</small>
        <strong>${escapeHtml(canReplay ? "available" : "snapshot only")}</strong>
        <em>${escapeHtml(canReplay ? `dry-run from ${stage}` : "no stage dispatch")}</em>
      </span>
      <span>
        <small>Artifacts</small>
        <strong>${escapeHtml(relatedArtifacts.length)}</strong>
        <em>${escapeHtml(runId)}</em>
      </span>
    </div>
  `;
}

function selectedEventActionMarkup(event = null, node = null, stage = "") {
  if (!event) return "";
  const relatedArtifacts = relatedArtifactsForEvent(event);
  const canReplay = Boolean(stage && activeGraph?.stage_dispatch?.[stage]);
  return `
    <div class="runtime-event-action-row">
      <button class="btn tiny" type="button" data-event-detail-action="focus-node" ${node ? "" : "disabled"}>Focus Node</button>
      <button class="btn tiny" type="button" data-event-detail-action="replay-stage" ${canReplay ? "" : "disabled"}>Replay From Stage</button>
      <button class="btn tiny" type="button" data-event-detail-action="show-artifacts" ${relatedArtifacts.length ? "" : "disabled"}>Related Artifacts (${escapeHtml(relatedArtifacts.length)})</button>
    </div>
  `;
}

function renderRelatedArtifactsForSelectedEvent(event = null) {
  const related = relatedArtifactsForEvent(event);
  if (!artifactPreviewOutput) return;
  globalThis.AX4LABWorkbench?.dock("artifacts");
  if (!related.length) {
    artifactPreviewOutput.innerHTML = `<div>No artifacts are linked to the selected event.</div>`;
    return;
  }
  artifactPreviewOutput.innerHTML = `
    <div class="runtime-artifact-related-head">
      <strong>Artifacts linked to ${escapeHtml(eventTypeName(event))}</strong>
      <small>${escapeHtml(related.length)} file(s)</small>
    </div>
    <div class="runtime-artifact-related-list">
      ${related.map(({ artifact, index }) => `
        <button type="button" class="runtime-artifact-related-item" data-artifact-preview-index="${index}">
          <strong>${escapeHtml(artifact.name || artifact.path)}</strong>
          <span>${escapeHtml(artifact.path || "artifact")}</span>
        </button>
      `).join("")}
    </div>
  `;
  artifactPreviewOutput.querySelectorAll("[data-artifact-preview-index]").forEach((el) => {
    el.addEventListener("click", () => previewArtifact(Number(el.getAttribute("data-artifact-preview-index"))));
  });
}

async function replaySelectedTimelineEvent() {
  const event = selectedTimelineEvent();
  if (!event) return;
  const stage = eventStage(event);
  if (stage && activeGraph?.stage_dispatch?.[stage]) {
    replayOutput.innerHTML = `<div class="runtime-replay-preamble"><strong>Replay basis:</strong> ${escapeHtml(eventTypeName(event))} at stage ${escapeHtml(stage)}</div>`;
    await dryRunGraph(stage, replayOutput);
    return;
  }
  replayOutput.innerHTML = `
    <div class="runtime-replay-preamble"><strong>Replay basis:</strong> ${escapeHtml(eventTypeName(event))}</div>
    <pre>${escapeHtml(eventJsonPreview(event.state || event.payload || event, 2200))}</pre>
  `;
}

function firstIssueValue(...values) {
  for (const value of values) {
    if (Array.isArray(value) && value.length) return value.map((item) => String(item)).join("; ");
    if (value && typeof value === "object" && Object.keys(value).length) return compactJson(value);
    if (value !== undefined && value !== null && String(value).trim()) return String(value).trim();
  }
  return "";
}

function approvalIdFromEvent(event = null) {
  const payload = event?.payload && typeof event.payload === "object" ? event.payload : {};
  return String(payload.approval_id || payload.id || event?.approval_id || "");
}

function focusApprovalQueueItem(approvalId = "") {
  globalThis.AX4LABWorkbench?.dock("approvals");
  const clean = String(approvalId || "");
  if (!clean || !approvalQueueOutput) return false;
  renderApprovalQueue(latestStateSnapshot);
  const item = approvalQueueOutput.querySelector(`[data-approval-item-id="${CSS.escape(clean)}"]`);
  if (!item) {
    log(`Approval item not found in queue: ${clean}`, "warn");
    return false;
  }
  approvalQueueOutput.querySelectorAll(".runtime-approval-item.focused").forEach((el) => el.classList.remove("focused"));
  item.classList.add("focused");
  item.scrollIntoView({ block: "center", behavior: "smooth" });
  setTimeout(() => item.classList.remove("focused"), 4200);
  log(`Focused approval queue item: ${clean}`, "ok");
  return true;
}

function approvalResolutionForEvent(event = null) {
  const approvalId = approvalIdFromEvent(event);
  if (!approvalId) return { approvalId: "", status: "n/a", decision: "", operator: "", resolved_at: "", resolved_event_id: "" };
  const fromQueue = [...(currentApprovals.approvals || []), ...(currentApprovals.resolved || []), ...(currentApprovals.pending || [])]
    .find((item) => String(item?.approval_id || "") === approvalId);
  const resolvedEvent = recentRuntimeEvents.find((item) => {
    const type = eventTypeName(item);
    const payload = item?.payload && typeof item.payload === "object" ? item.payload : {};
    return type === "approval.resolved" && String(payload.approval_id || payload.id || "") === approvalId;
  });
  const resolvedPayload = resolvedEvent?.payload && typeof resolvedEvent.payload === "object" ? resolvedEvent.payload : {};
  const status = fromQueue?.status || (resolvedEvent ? "resolved" : "pending");
  return {
    approvalId,
    status,
    decision: fromQueue?.decision || resolvedPayload.decision || "",
    operator: fromQueue?.operator || resolvedPayload.operator || "",
    resolved_at: fromQueue?.resolved_at || resolvedPayload.resolved_at || eventTimestamp(resolvedEvent) || "",
    resolved_event_id: fromQueue?.resolved_event_id || resolvedEvent?.event_id || "",
  };
}

function eventRemediationActions(event = null, node = null, stage = "") {
  const payload = event?.payload && typeof event.payload === "object" ? event.payload : {};
  const type = eventTypeName(event).toLowerCase();
  const actions = [];
  if (node) actions.push("Use Focus Node to locate the node in the graph and inspector.");
  if (stage && activeGraph?.stage_dispatch?.[stage]) actions.push("Use Replay From Stage to check the saved or draft graph.");
  if (relatedArtifactsForEvent(event).length) actions.push("Open Related Artifacts to find source files and the events that created them.");
  if (type.includes("approval") || payload.requires_human_approval || payload.status === "waiting_approval") actions.push("Review requests in the Human Approval Queue.");
  if (type.includes("validation") || type.includes("compiled") || payload.errors || payload.validation_errors) actions.push("Check Validate/Compile for schema, handler, module or route errors.");
  if (payload.device || payload.printer || payload.robot || payload.bridge || payload.failure_code) actions.push("Check Device Status and the workspace bridge connection.");
  if (!actions.length) actions.push("Compare Payload JSON and State JSON with a replay of the same stage.");
  return Array.from(new Set(actions)).slice(0, 5);
}

function eventRemediationMarkup(event = null, node = null, stage = "") {
  const severity = eventSeverity(event);
  if (!event || !["warn", "error"].includes(severity)) return "";
  const payload = event.payload && typeof event.payload === "object" ? event.payload : {};
  const cause = firstIssueValue(
    payload.failure_code,
    payload.error,
    payload.error_message,
    payload.reason,
    payload.errors,
    payload.validation_errors,
    event.error,
    event.message,
    payload.status,
  ) || "No explicit failure code; inspect payload/state JSON.";
  const impact = firstIssueValue(payload.blocked_stage, payload.stage, stage, event.node_id, payload.node_id) || "runtime";
  const evidence = firstIssueValue(payload.artifact, payload.log_path, payload.report_url, payload.preview_url, payload.connection_memory_path, payload.command_preview) || "No direct artifact/log reference.";
  const actions = eventRemediationActions(event, node, stage);
  const approvalState = approvalResolutionForEvent(event);
  const approvalId = approvalState.approvalId;
  const approvalResolved = approvalState.status === "resolved";
  const approvalAction = approvalId && !approvalResolved ? `<button type="button" class="btn tiny runtime-remediation-focus-approval" data-remediation-approval-id="${escapeHtml(approvalId)}">Focus Approval Queue</button>` : "";
  const approvalStatusMarkup = approvalId ? `
        <span class="runtime-event-approval-status ${escapeHtml(approvalResolved ? "ok" : "warn")}">
          <small>Approval Status</small>
          <strong>${escapeHtml(approvalResolved ? `resolved ${approvalState.decision || ""}`.trim() : "pending")}</strong>
          <em>${escapeHtml(approvalResolved ? `${approvalState.operator || "operator"} · ${approvalState.resolved_at || "resolved"}` : approvalId)}</em>
        </span>` : "";
  return `
    <section class="runtime-event-remediation ${escapeHtml(severity)}">
      <div class="runtime-event-remediation-head">
        <strong>${escapeHtml(severity === "error" ? "Error remediation" : "Warning remediation")}</strong>
        <span>${escapeHtml(eventTypeName(event))}</span>
        ${approvalAction}
      </div>
      <div class="runtime-event-remediation-grid">
        <span>
          <small>Likely Cause</small>
          <strong>${escapeHtml(cause)}</strong>
        </span>
        <span>
          <small>Impacted Target</small>
          <strong>${escapeHtml(impact)}</strong>
        </span>
        <span>
          <small>Evidence</small>
          <strong>${escapeHtml(evidence)}</strong>
        </span>
        ${approvalStatusMarkup}
      </div>
      <div class="runtime-event-remediation-actions">
        <small>Recommended next actions</small>
        ${actions.map((item) => `<p>${escapeHtml(item)}</p>`).join("")}
      </div>
    </section>
  `;
}

function bindSelectedEventDetailActions() {
  eventDetailOutput?.querySelectorAll?.("[data-event-detail-action]").forEach((button) => {
    button.addEventListener("click", () => {
      const event = selectedTimelineEvent();
      if (!event) return;
      const action = button.getAttribute("data-event-detail-action") || "";
      if (action === "focus-node") {
        const node = eventNode(event);
        if (node) selectNode(node.id, { focus: true });
      } else if (action === "replay-stage") {
        replaySelectedTimelineEvent().catch((err) => log(String(err), "error"));
      } else if (action === "show-artifacts") {
        renderRelatedArtifactsForSelectedEvent(event);
      }
    });
  });
  eventDetailOutput?.querySelectorAll?.("[data-remediation-approval-id]").forEach((button) => {
    button.addEventListener("click", () => focusApprovalQueueItem(button.getAttribute("data-remediation-approval-id") || ""));
  });
}

function renderSelectedEventDetail() {
  if (!eventDetailOutput) return;
  const event = selectedTimelineEvent();
  if (!event) {
    eventDetailOutput.innerHTML = `
      <div class="runtime-event-detail-empty">Select a Run Timeline event to inspect raw state, payload, and replay path.</div>
    `;
    return;
  }
  const node = eventNode(event);
  const stage = eventStage(event) || "n/a";
  const severity = eventSeverity(event);
  const payload = event.payload && typeof event.payload === "object" ? event.payload : {};
  const state = event.state && typeof event.state === "object" ? event.state : {};
  eventDetailOutput.innerHTML = `
    <div class="runtime-event-detail-head ${escapeHtml(severity)}">
      <div>
        <span class="runtime-node-status-pill ${escapeHtml(statusBadgeClass(severity))}">${escapeHtml(severity)}</span>
        <strong>${escapeHtml(eventTypeName(event))}</strong>
        <small>${escapeHtml(event.event_id || event.run_id || "event")}</small>
      </div>
      <div>
        <span>${escapeHtml(stage)}</span>
        <small>${escapeHtml(eventTimestamp(event) || "no timestamp")}</small>
      </div>
    </div>
    ${selectedEventActionMarkup(event, node, stage)}
    ${selectedEventDecisionStripMarkup(event, node, stage)}
    ${eventRemediationMarkup(event, node, stage)}
    <div class="runtime-event-detail-grid">
      <span><strong>Node</strong><small>${escapeHtml(node?.label || event.node_id || stage)}</small></span>
      <span><strong>Handler</strong><small>${escapeHtml(node?.handler || payload.agent || event.agent || "runtime")}</small></span>
      <span><strong>Module</strong><small>${escapeHtml(node?.module_id || event.module_id || payload.module_id || "n/a")}</small></span>
      <span><strong>Run</strong><small>${escapeHtml(event.run_id || currentRunId || "n/a")}</small></span>
    </div>
    <p class="runtime-event-summary">${escapeHtml(eventPayloadSummary(event))}</p>
    ${renderModuleTraceMarkup(stage, payload.module_id || node?.module_id || moduleIdFromEvent(event), event)}
    <details open class="runtime-event-json-block">
      <summary>Payload JSON</summary>
      <pre>${escapeHtml(eventJsonPreview(payload))}</pre>
    </details>
    <details class="runtime-event-json-block">
      <summary>State JSON at event</summary>
      <pre>${escapeHtml(eventJsonPreview(state))}</pre>
    </details>
  `;
  bindSelectedEventDetailActions();
}

async function inspectTimelineEvent(index) {
  const event = recentRuntimeEvents[index];
  if (!event) return;
  selectedTimelineEventIndex = index;
  const stage = eventStage(event);
  if (stage) {
    const node = findNodeByStage(stage);
    if (node) selectedNodeId = node.id;
  }
  renderRunTimeline();
  renderSelectedEventDetail();
  if (activeGraph) renderGraph(activeGraph);
  replayOutput.textContent = "Select Replay to request a dry run from this stage.";
  globalThis.AX4LABWorkbench?.dock("detail");
}

function artifactStageFromPath(path = "") {
  const parts = String(path || "").split("/").filter(Boolean);
  if (!parts.length) return "artifact";
  if (parts[0] === "runtime" && parts[1] === "loops") return (parts[3] || "runtime").replace(/_agent$/, "");
  if (parts[0] === "workspace") {
    const workspace = parts[1] || "workspace";
    const workspaceStages = {
      bo: "bo",
      printer: "specimen",
      lerobot: "manipulation",
      equipment: "equipment",
      windows: "equipment",
    };
    return workspaceStages[workspace] || workspace;
  }
  if (parts[0] === "runtime") {
    const runtimeStage = parts[1] || "runtime";
    const runtimeStages = {
      bo: "bo",
      analysis: "analysis",
      printer: "specimen",
      specimen: "specimen",
      lerobot: "manipulation",
      manipulation: "manipulation",
      equipment: "equipment",
    };
    return runtimeStages[runtimeStage] || runtimeStage;
  }
  if (parts[0] === "planning" && parts.length > 1) return "planning";
  if (parts[0] === "cae" || parts[0] === "fem") return "analysis";
  if (parts[0] === "printer" || parts[0] === "gcode") return "specimen";
  return parts[0];
}

function artifactRelatedEvent(artifact) {
  const path = String(artifact?.path || "");
  const name = String(artifact?.name || "");
  return recentRuntimeEvents.find((event) => {
    const payloadText = JSON.stringify(event.payload || {});
    return (path && payloadText.includes(path)) || (name && payloadText.includes(name));
  }) || null;
}

function artifactProvenanceMarkup(artifact = {}, related = null, kind = "download", url = "") {
  const stage = related ? eventStage(related) : artifactStageFromPath(artifact.path);
  const node = related ? eventNode(related) : null;
  const payload = related?.payload && typeof related.payload === "object" ? related.payload : {};
  const handler = node?.handler || payload.agent || related?.agent || "n/a";
  const previewable = kind === "image" || kind === "text";
  const sizeKb = Number(artifact.size_bytes || 0) / 1024;
  const canReplay = Boolean(stage && activeGraph?.stage_dispatch?.[stage]);
  return `
    <div class="runtime-artifact-provenance-strip ${related ? "linked" : "unlinked"}">
      <span>
        <small>Producer Stage</small>
        <strong>${escapeHtml(stage || "artifact")}</strong>
        <em>${escapeHtml(related ? eventTypeName(related) : "path-inferred")}</em>
      </span>
      <span>
        <small>Producer Handler</small>
        <strong>${escapeHtml(handler)}</strong>
        <em>${escapeHtml(related?.event_id || "no event link")}</em>
      </span>
      <span>
        <small>Artifact Type</small>
        <strong>${escapeHtml(kind || "file")}</strong>
        <em>${escapeHtml(`${sizeKb.toFixed(1)} KB`)}</em>
      </span>
      <span>
        <small>Preview</small>
        <strong>${escapeHtml(previewable ? "inline" : "download")}</strong>
        <em>${escapeHtml(url ? "url ready" : "missing url")}</em>
      </span>
      <span>
        <small>Replay</small>
        <strong>${escapeHtml(canReplay ? "available" : "blocked")}</strong>
        <em>${escapeHtml(canReplay ? `dry-run from ${stage}` : "no dispatch stage")}</em>
      </span>
    </div>
  `;
}

function renderArtifactLineage() {
  if (artifactLoopFilter !== "" && !currentArtifacts.some(a => String(a.loop_index) === artifactLoopFilter)) {
    artifactLoopFilter = "";
  }
  if (!currentArtifacts.length) {
    artifactLineageOutput.innerHTML = currentRunId ? "<div>No artifacts found for current run.</div>" : "<div>No active run loaded.</div>";
    artifactPreviewOutput.innerHTML = "<div>No artifact selected.</div>";
    return;
  }
  const artifacts = currentArtifacts.map((artifact, index) => {
    const related = artifactRelatedEvent(artifact);
    const stage = related ? eventStage(related) : artifactStageFromPath(artifact.path);
    return { artifact, index, related, stage };
  }).filter(({ artifact }) => artifactLoopFilter === "" || String(artifact.loop_index) === artifactLoopFilter);
  const groups = artifacts.reduce((acc, item) => {
    const a = item.artifact;
    const stage = a.loop_index != null
      ? `Loop ${Number(a.loop_index) + 1} / ${a.agent || item.stage} / Attempt ${a.attempt_index || "—"}`
      : `Legacy / ${item.stage || "artifact"}`;
    if (!acc.has(stage)) acc.set(stage, []);
    acc.get(stage).push(item);
    return acc;
  }, new Map());
  artifactLineageOutput.innerHTML = `
    <label>Loop <select data-artifact-loop-filter>
      <option value="">All / Legacy included</option>
      ${Array.from(new Set(currentArtifacts.filter(a => a.loop_index != null).map(a => a.loop_index))).sort((a, b) => a - b)
        .map(index => `<option value="${Number(index)}" ${String(index) === artifactLoopFilter ? "selected" : ""}>Loop ${Number(index) + 1}</option>`).join("")}
    </select></label>
    <div class="runtime-artifact-summary">
      <span><strong>${escapeHtml(artifacts.length)}</strong><small>files</small></span>
      <span><strong>${escapeHtml(groups.size)}</strong><small>groups</small></span>
      <span><strong>${escapeHtml(currentRunId || "n/a")}</strong><small>run</small></span>
    </div>
    <div class="runtime-artifact-lineage-groups">
      ${Array.from(groups.entries())
        .map(([stage, items]) => `
          <details class="runtime-artifact-group">
            <summary class="runtime-artifact-group-title"><strong>${escapeHtml(stage)}</strong><small>${escapeHtml(items.length)} artifact(s)</small></summary>
            ${items
              .map(({ artifact, index, related }) => {
                const sizeKb = Number(artifact.size_bytes || 0) / 1024;
                const kind = artifact.preview_kind || artifact.suffix || "file";
                return `
                  <div class="runtime-artifact-item">
                    <strong>${escapeHtml(artifact.name || artifact.path)}</strong>
                    <span>${escapeHtml(artifact.path)}</span>
                    <small>${escapeHtml(kind)} · ${sizeKb.toFixed(1)} KB${related ? ` · ${escapeHtml(eventTypeName(related))}` : ""}</small>
                    <div class="runtime-artifact-actions">
                      <button type="button" class="btn tiny" data-artifact-preview-index="${index}">Preview</button>
                      ${related?.event_id ? `<button type="button" class="btn tiny" data-artifact-trace-event="${escapeHtml(related.event_id)}">Trace Event</button>` : ""}
                      <a class="btn tiny" href="${escapeHtml(artifact.download_url || artifact.url || "#")}">Download</a>
                    </div>
                  </div>
                `;
              })
              .join("")}
          </details>
        `)
        .join("")}
    </div>
  `;
  artifactLineageOutput.querySelector("[data-artifact-loop-filter]")?.addEventListener("change", (event) => {
    artifactLoopFilter = event.target.value;
    renderArtifactLineage();
  });
  artifactLineageOutput.querySelectorAll("[data-artifact-preview-index]").forEach((el) => {
    el.addEventListener("click", () => previewArtifact(Number(el.getAttribute("data-artifact-preview-index"))));
  });
  artifactLineageOutput.querySelectorAll("[data-artifact-trace-event]").forEach((el) => {
    el.addEventListener("click", () => {
      const index = timelineIndexForEventId(el.getAttribute("data-artifact-trace-event") || "");
      if (index >= 0) inspectTimelineEvent(index).catch((err) => log(String(err), "error"));
    });
  });
}

async function previewArtifact(index) {
  globalThis.AX4LABWorkbench?.dock("artifacts");
  const artifact = currentArtifacts[index];
  if (!artifact) return;
  const url = artifact.url || artifact.download_url || "";
  const kind = artifact.preview_kind || "download";
  const related = artifactRelatedEvent(artifact);
  const relatedId = String(related?.event_id || "");
  const relatedStage = related ? eventStage(related) : artifactStageFromPath(artifact.path);
  const canReplayProducer = Boolean(relatedStage && activeGraph?.stage_dispatch?.[relatedStage]);
  const traceButton = relatedId ? `<button type="button" class="btn tiny" data-preview-trace-event="${escapeHtml(relatedId)}">Trace Event</button>` : "";
  const replayButton = canReplayProducer ? `<button type="button" class="btn tiny" data-preview-replay-producer="${escapeHtml(relatedId)}" data-preview-replay-stage="${escapeHtml(relatedStage)}">Replay Producer Stage</button>` : "";
  const headerMarkup = `
    <div class="runtime-artifact-preview-head">
      <strong>${escapeHtml(artifact.name || artifact.path)}</strong>
      <div class="runtime-artifact-preview-actions">
        ${traceButton}
        ${replayButton}
        <a class="btn tiny" href="${escapeHtml(artifact.download_url || url || "#")}">Download</a>
      </div>
    </div>
    ${artifactProvenanceMarkup(artifact, related, kind, url)}
  `;
  const bindPreviewActions = () => {
    artifactPreviewOutput.querySelector("[data-preview-trace-event]")?.addEventListener("click", () => {
      const eventIndex = timelineIndexForEventId(relatedId);
      if (eventIndex >= 0) inspectTimelineEvent(eventIndex).catch((err) => log(String(err), "error"));
    });
    artifactPreviewOutput.querySelector("[data-preview-replay-producer]")?.addEventListener("click", () => {
      const eventIndex = timelineIndexForEventId(relatedId);
      if (eventIndex >= 0) {
        inspectTimelineEvent(eventIndex).catch((err) => log(String(err), "error"));
        return;
      }
      if (relatedStage && activeGraph?.stage_dispatch?.[relatedStage]) {
        replayOutput.innerHTML = `<div class="runtime-replay-preamble"><strong>Replay basis:</strong> artifact ${escapeHtml(artifact.name || artifact.path)} at stage ${escapeHtml(relatedStage)}</div>`;
        dryRunGraph(relatedStage, replayOutput).catch((err) => log(String(err), "error"));
      }
    });
  };
  if (!url) {
    artifactPreviewOutput.innerHTML = `${headerMarkup}<div>Artifact URL is unavailable.</div>`;
    bindPreviewActions();
    return;
  }
  if (kind === "image") {
    artifactPreviewOutput.innerHTML = `
      ${headerMarkup}
      <img class="runtime-artifact-preview-image" src="${escapeHtml(url)}" alt="${escapeHtml(artifact.name || artifact.path)}" />
    `;
    bindPreviewActions();
    return;
  }
  if (kind === "text") {
    const res = await fetch(url);
    const text = await res.text();
    artifactPreviewOutput.innerHTML = `
      ${headerMarkup}
      <pre>${escapeHtml(text.slice(0, 6000))}</pre>
    `;
    bindPreviewActions();
    return;
  }
  artifactPreviewOutput.innerHTML = `
    ${headerMarkup}
    <div>Inline preview is not available for ${escapeHtml(kind)} artifacts.</div>
  `;
  bindPreviewActions();
}

const taskTerminalStates = new Set(["completed", "failed", "cancelled", "interrupted"]);

function mergeRuntimeTask(row) {
  if (!row?.task_id || row.run_id !== currentRunId) return;
  const old = runtimeTasks.get(row.task_id);
  if (old && (old.sequence ?? -1) > (row.sequence ?? -1)) return;
  runtimeTasks.delete(row.task_id);
  runtimeTasks.set(row.task_id, row);
  if (runtimeTasks.size > 200) {
    const finished = [...runtimeTasks.values()].find(task => taskTerminalStates.has(task.status));
    runtimeTasks.delete(finished?.task_id ?? runtimeTasks.keys().next().value);
  }
}

function renderRuntimeTasks() {
  const panel = document.getElementById("ide-task-panel");
  const rows = [...runtimeTasks.values()].reverse();
  const done = rows.filter(row => taskTerminalStates.has(row.status)).length;
  const running = rows.filter(row => row.status === "running").length;
  const queued = rows.filter(row => row.status === "queued").length;
  document.getElementById("ide-task-summary").textContent =
    `${running} running · ${queued} queued · ${rows.length - done - running - queued} waiting · ${done} ended`;
  const list = document.getElementById("ide-task-list");
  if (!panel.open || !rows.length) {
    list.textContent = "No task records for this run.";
    return;
  }
  const cells = row => [row.status, row.module_id, row.node_id || row.name,
    row.loop_index == null ? null : row.loop_index + 1, row.task_id, row.parent_task_id];
  list.innerHTML = `<table><caption>Recent task attempts (up to 200) · not equipment outcomes</caption>
    <thead><tr><th>Status</th><th>Owner</th><th>Node</th><th>Cycle</th><th>Task</th><th>Parent</th></tr></thead>
    <tbody>${rows.map(row => '<tr>' + cells(row).map(value => '<td>' + escapeHtml(value ?? "—") + '</td>').join("") + '</tr>').join("")}</tbody></table>`;
}

function requestRunSync() {
  if (runSyncTimer !== null) return;
  runSyncTimer = setTimeout(() => {
    runSyncTimer = null;
    loadRunContext().catch(error => log(String(error), "error"));
  }, 180);
}

function observedTransition(event) {
  const data = event?.payload;
  if (!["stage_transition", "edge.traversed"].includes(eventTypeName(event)) || !data?.from_stage || !data?.to_stage) return null;
  return { source: data.from_stage, target: data.to_stage,
    condition: data.selected_transition?.condition || data.condition || "" };
}

async function loadRunContext(options = {}) {
  const request = ++runContextRequest;
  const preserved = typeof options.preserveSelectedEventId === "string"
    ? options.preserveSelectedEventId : selectedTimelineEvent()?.event_id;
  const state = await requestJson("/api/state?view=display");
  if (request !== runContextRequest) return;
  const run = state?.state?.run_id || "";
  const changed = currentRunId !== run;
  if (changed) {
    currentRunId = run;
    controlFeedback.textContent = "";
    artifactLoopFilter = "";
    currentArtifacts = [];
    currentApprovals = { approvals: [], pending: [], resolved: [] };
    visitedRuntimeStages.clear();
    observedRuntimeEdge = null;
    recentRuntimeEvents = [];
    selectedTimelineEventIndex = -1;
    runtimeTasks.clear();
    runLiveConfirmInput.checked = false;
  }
  latestStateSnapshot = state;
  activeRuntimeStage = state.is_running ? state.state?.stage || "" : "";
  renderLivePreflight();
  renderRuntimeHeader(state);
  renderInfraList(state);
  if (changed || !run) {
    renderRuntimeIdeLivePanels({ graph: true });
    renderArtifactLineage();
  }
  if (!run) return;

  const base = "/api/runs/" + encodeURIComponent(run);
  const previousHead = recentRuntimeEvents[0];
  const [events, approvals, artifacts, attempts] = await Promise.all([
    requestJson(base + "/events?limit=40"), requestJson(base + "/approvals").catch(() => null), requestJson(base + "/artifacts"),
    requestJson(base + "?tasks_only=true").catch(() => null),
  ]);
  if (request !== runContextRequest || run !== currentRunId) return;

  const history = (events.events || []).filter(event => !event.run_id || event.run_id === run).slice(-40).reverse();
  const liveCount = previousHead ? recentRuntimeEvents.indexOf(previousHead) : recentRuntimeEvents.length;
  // Replayed events retain their source run ID and are absent from this run's history API.
  const live = recentRuntimeEvents.filter((event, index) =>
    liveCount < 0 || index < liveCount || eventTypeName(event) === "replay_event");
  const ids = new Set(live.map(event => event.event_id).filter(Boolean));
  recentRuntimeEvents = live.concat(history.filter(event => !ids.has(event.event_id))).slice(0,400);
  selectedTimelineEventIndex = !changed && preserved ? timelineIndexForEventId(preserved) : -1;
  for (const event of recentRuntimeEvents) {
    const stage = event.timestamp_stage || event.state?.stage;
    if (stage && eventUpdatesActiveStage(event)) visitedRuntimeStages.add(stage);
  }
  observedRuntimeEdge = recentRuntimeEvents.map(observedTransition).find(Boolean) || observedRuntimeEdge;
  for (const row of attempts?.task_snapshots || []) mergeRuntimeTask(row);
  currentApprovals = approvals?.ok === true && approvals.run_id === run && Array.isArray(approvals.pending)
    ? approvals : {};
  currentArtifacts = Array.isArray(artifacts.artifacts) ? artifacts.artifacts : [];
  renderRuntimeIdeLivePanels({ graph: true });
  renderArtifactLineage();
}

function renderAgentStatusPanel(snapshot = latestStateSnapshot) {
  if (!agentStatusOutput) return;
  const agentStatus = snapshot?.state?.agent_status || {};
  const agents = Array.isArray(snapshot?.agents) ? snapshot.agents : Object.keys(agentStatus);
  if (!agents.length) {
    agentStatusOutput.innerHTML = "<div>No registered agent snapshot.</div>";
    return;
  }
  agentStatusOutput.innerHTML = agents
    .map((agent) => {
      const status = agentStatus[agent] || {};
    const state = status.state || status.status || "unknown";
      const summary = status.summary || status.message || status.last_error || "no recent output";
      return `
        <div class="runtime-status-row ${statusBadgeClass(state)}">
          <span>${escapeHtml(agent)}</span>
          <strong>${escapeHtml(state)}</strong>
          <small>${escapeHtml(summary)}</small>
        </div>
      `;
    })
    .join("");
}

function renderDeviceStatusPanel(snapshot = latestStateSnapshot) {
  if (!deviceStatusOutput) return;
  const state = snapshot?.state || {};
  const runtime = snapshot?.runtime || state.run_metadata || {};
  const backend = runtime.backend || state.run_metadata?.backend || {};
  const health = state.device_health || {};
  const resources = systemResources(snapshot);
  const equipmentRuntime = snapshot?.equipment_runtime || {};
  const equipmentProjection = equipmentRuntime.projection || {};
  const ram = resources.ram || {};
  const gpu = resources.gpu || {};
  const baseRows = Object.entries(health).map(([name, status]) => ({ name, status, detail: "device bridge" }));
  const contractBridgeRows = Array.isArray(snapshot?.runtime_ide_contract?.device_bridges)
    ? snapshot.runtime_ide_contract.device_bridges.map((bridge) => {
        const id = String(bridge.id || bridge.label || "bridge");
        const healthStatus = health[id] || health[id.replace(/_bridge$/, "")] || "configured";
        return {
          name: bridge.label || id,
          status: healthStatus,
          detail: `${bridge.workspace || "workspace n/a"} · ${asArray(bridge.tools).slice(0, 3).join(", ") || "contract"}`,
        };
      })
    : [];
  const backendRows = [
    { name: "Model backend", status: backend.active === true ? "active" : backend.active === false ? "idle" : "unknown", detail: backend.label || backend.name || "not reported" },
    { name: "Host RAM", status: ram.status || "unknown", detail: formatRamDetail(ram) },
    { name: "GPU / VRAM", status: gpu.status || "unknown", detail: formatGpuDetail(gpu) },
  ];
  const gpuRows = Array.isArray(gpu.gpus) && gpu.gpus.length > 1
    ? gpu.gpus.slice(0, 4).map((item) => ({
        name: `GPU ${item.index}`,
        status: item.status || gpu.status || "unknown",
        detail: `${item.name || "NVIDIA"} · ${formatGb(item.memory_used_gb)} / ${formatGb(item.memory_total_gb)} · util ${formatResourcePercent(item.utilization_percent)}`,
      }))
    : [];
  const equipmentRows = equipmentProjection.execution_id ? [{
    name: "Equipment Runtime",
    status: equipmentProjection.status || equipmentProjection.lifecycle || "unknown",
    detail: `${equipmentProjection.execution_id} · ${equipmentProjection.profile_id || "profile n/a"}`,
  }] : [];
  const rows = [...equipmentRows, ...contractBridgeRows, ...baseRows, ...backendRows, ...gpuRows];
  deviceStatusOutput.innerHTML = rows.length
    ? rows.map((row) => `
        <div class="runtime-status-row ${statusBadgeClass(row.status)}">
          <span>${escapeHtml(row.name)}</span>
          <strong>${escapeHtml(row.status || "unknown")}</strong>
          <small>${escapeHtml(row.detail || "")}</small>
        </div>
      `).join("")
    : "<div>No device status snapshot.</div>";
}

function renderMetricsPanel(snapshot = latestStateSnapshot) {
  if (!metricsPanelOutput) return;
  const state = snapshot?.state || {};
  const analysis = latestAnalysisPayload();
  const utm = analysis.utm_metrics || analysis.metrics || {};
  const cae = analysis.cae_metrics || {};
  const trust_score = analysis.trust_score || {};
  const evaluation = latestEvaluation();
  const spec = state.current_experiment_spec || {};
  const geometry = spec.geometry || spec.design || {};
  const bo = state.run_metadata?.bo_agent || state.run_metadata?.bo || {};
  const metricEvent = lastEventOfType("metric.updated");
  const tokenEvent = recentRuntimeEvents.find((event) => event.payload?.token_usage || event.payload?.usage) || null;
  const resources = systemResources(snapshot);
  const ram = resources.ram || {};
  const gpu = resources.gpu || {};
  const gpuAgg = gpuAggregate(resources);
  const objective = analysis.objective_score ?? evaluation.objective_score ?? evaluation.score ?? bo.best_score;
  const trustValue = trust_score.score;
  const strength = utm.compressive_strength_MPa ?? utm.strength_MPa ?? cae.equivalent_strength_MPa;
  const density = geometry.relative_density ?? spec.relative_density ?? utm.relative_density;
  const boScore = bo.best_score ?? bo.objective_score ?? bo.last_score ?? objective;
  const latency = recentRuntimeEvents.length ? `${recentRuntimeEvents.length} events` : "n/a";
  const tokens = tokenEvent?.payload?.token_usage?.total_tokens ?? tokenEvent?.payload?.usage?.total_tokens ?? "n/a";
  metricsPanelOutput.innerHTML = `
    <div class="runtime-metric-grid">
      ${metricCard("Objective", formatMetricValue(objective), "latest analysis/evaluation", objective === undefined ? "idle" : "ok")}
      ${metricCard("Trust", formatMetricValue(trustValue), trust_score.gate || "trust_score", trustValue === undefined ? "idle" : trust_score.gate === "block" ? "warn" : "ok")}
      ${metricCard("Strength", formatMetricValue(strength, "MPa"), "UTM/CAE", strength === undefined ? "idle" : "ok")}
      ${metricCard("Density", formatMetricValue(density), "specimen relative density", density === undefined ? "idle" : "ok")}
      ${metricCard("BO Score", formatMetricValue(boScore), "knowledge -> BO", boScore === undefined ? "idle" : "ok")}
      ${metricCard("Latency", latency, "recent runtime buffer", "info")}
      ${metricCard("Tokens", compactJson(tokens), "last token usage event", tokens === "n/a" ? "idle" : "ok")}
      ${metricCard("RAM", formatResourcePercent(ram.used_percent), formatRamDetail(ram), resourceMetricLevel(ram.status))}
      ${metricCard("VRAM", formatResourcePercent(gpuAgg.memory_used_percent), formatGpuDetail(gpu), resourceMetricLevel(gpu.status))}
    </div>
    ${metricEvent ? `<pre>${escapeHtml(JSON.stringify(metricEvent.payload || metricEvent, null, 2).slice(0, 1200))}</pre>` : ""}
  `;
}

function derivedPendingApprovalItems() {
  // The server's current queue is authoritative, including an explicitly empty queue.
  if (!currentRunId || currentRunId !== latestStateSnapshot?.state?.run_id ||
      currentApprovals.run_id !== currentRunId || !Array.isArray(currentApprovals.pending)) return [];
  return currentApprovals.pending.filter(item => item?.approval_id && item.status === "pending" &&
    (!item.run_id || item.run_id === currentRunId) &&
    (!item.payload?.run_id || item.payload.run_id === currentRunId));
}

function normalizeModuleIdRef(value = "") {
  return String(value || "").replace(/^modules\//, "").trim();
}

function moduleCatalogById() {
  return new Map(availableModules.map((module) => [String(module.id || ""), module]));
}

function runtimeReadinessStatus(graph = activeGraph, snapshot = latestStateSnapshot) {
  const draft = graph || activeGraph || {};
  const nodes = Array.isArray(draft.nodes) ? draft.nodes : [];
  const edges = Array.isArray(draft.edges) ? draft.edges : [];
  const moduleTab = draft?.metadata?.ide_tab_kind === "module";
  const moduleId = moduleTab ? String(draft?.metadata?.module_id || "").trim() : "";
  const storedContract = moduleId ? moduleExecutionContracts.get(moduleId)?.catalog : null;
  const candidateCatalog = draft?.metadata?.execution_catalog || storedContract || {};
  const localCatalog = moduleId && candidateCatalog?.module_id === moduleId ? candidateCatalog : {};
  const localHandlerSet = new Set(
    (Array.isArray(localCatalog.operations) ? localCatalog.operations : [])
      .map((operation) => String(operation?.handler || "").trim()).filter(Boolean),
  );
  const handlerSet = new Set([...availableHandlers, ...localHandlerSet]);
  const moduleMap = moduleCatalogById();
  const handlerCatalogReady = availableHandlers.length > 0;
  const moduleCatalogReady = availableModules.length > 0;
  let routes = [];
  try {
    routes = logicalTransitionEdges(draft);
  } catch (_err) {
    routes = [];
  }
  const nodeByIdOrStage = nodeMapByStageOrId(nodes);
  const entryNode = nodeByIdOrStage.get(draft.entry_node || "");
  const entryStages = new Set([draft.entry_node, entryNode?.id, entryNode ? nodeStage(entryNode) : ""].filter(Boolean));
  const finishRefs = Array.isArray(draft.finish_nodes) ? draft.finish_nodes : [];
  const terminalRefs = Array.isArray(draft.terminal_stages) ? draft.terminal_stages : [];
  const terminalStages = new Set(["complete", "error", "step_complete"]);
  [...finishRefs, ...terminalRefs].forEach((ref) => {
    if (!ref) return;
    terminalStages.add(ref);
    const node = nodeByIdOrStage.get(ref);
    if (node) {
      terminalStages.add(node.id);
      terminalStages.add(nodeStage(node));
    }
  });
  const agentLikeNodes = nodes.filter((node) => ["agent", "module"].includes(String(node.kind || "")) || node.module_id);
  const missingHandlers = handlerCatalogReady ? nodes.filter((node) => node.handler && !handlerSet.has(node.handler)) : [];
  const invalidHandlers = handlerCatalogReady ? nodes.filter((node) => node.handler && handlerSet.has(node.handler) && !localHandlerSet.has(node.handler) && handlerMetadataStatus(node.handler).kind === "error") : [];
  const missingModules = moduleCatalogReady ? agentLikeNodes.filter((node) => node.module_id && !moduleMap.has(normalizeModuleIdRef(node.module_id))) : [];
  const pendingModules = moduleCatalogReady
    ? agentLikeNodes
      .map((node) => ({ node, module: moduleMap.get(normalizeModuleIdRef(node.module_id)) }))
      .filter(({ module }) => Boolean(module?.pending_handler_registration))
    : [];
  const moduleHandlerIssues = handlerCatalogReady && moduleCatalogReady
    ? agentLikeNodes
      .map((node) => ({ node, module: moduleMap.get(normalizeModuleIdRef(node.module_id)) }))
      .filter(({ module }) => module?.handler && !handlerSet.has(module.handler))
    : [];
  const moduleSignatureIssues = handlerCatalogReady && moduleCatalogReady
    ? agentLikeNodes
      .map((node) => ({ node, module: moduleMap.get(normalizeModuleIdRef(node.module_id)) }))
      .filter(({ module }) => module?.handler && handlerSet.has(module.handler) && handlerMetadataStatus(module.handler).kind === "error")
    : [];
  const catalogWarnings = [];
  if (!handlerCatalogReady) catalogWarnings.push(["handlers", "handler catalog pending"]);
  if (!moduleCatalogReady) catalogWarnings.push(["modules", "module catalog pending"]);
  const routeIssues = agentLikeNodes.filter((node) => {
    const stage = nodeStage(node);
    if (!stage || terminalStages.has(stage) || terminalStages.has(node.id)) return false;
    const outgoing = routes.some((edge) => edge.sourceStage === stage);
    const incoming = routes.some((edge) => edge.targetStage === stage);
    const needsIncoming = !entryStages.has(stage) && !entryStages.has(node.id);
    const needsOutgoing = !terminalStages.has(stage) && !terminalStages.has(node.id);
    return needsOutgoing && !outgoing || needsIncoming && !incoming;
  });
  const state = snapshot?.state || {};
  const deviceHealth = state.device_health || {};
  const deviceWarnings = Object.entries(deviceHealth).filter(([, status]) => String(status) !== "ready");
  const preflight = livePreflightStatus(draft, runModeSelect?.value || "test");
  const effectiveModuleTab = moduleTab || Boolean(preflight.moduleTab);
  let validationOk = Boolean(activationEvidence.validation?.ok && !activationEvidence.dirty);
  let dryRunOk = Boolean(activationEvidence.dry_run?.ok && !activationEvidence.dirty);
  let compileOk = Boolean(activationEvidence.compile?.ok && !activationEvidence.dirty);
  let modulePreflight = null;
  if (effectiveModuleTab) {
    const moduleId = draft?.metadata?.module_id || activeModuleId || "module";
    try {
      modulePreflight = moduleSavePreflightStatus(moduleId, modulePayloadForGraphDraft(draft));
      validationOk = Boolean(modulePreflight.validationOk);
      dryRunOk = Boolean(modulePreflight.dryRunOk);
      compileOk = validationOk;
    } catch (err) {
      modulePreflight = { ok: false, validationOk: false, dryRunOk: false, reason: String(err?.message || err || "module preflight unavailable") };
      validationOk = false;
      dryRunOk = false;
      compileOk = false;
    }
  }
  const hardIssues = [...missingHandlers, ...invalidHandlers, ...missingModules, ...moduleHandlerIssues, ...moduleSignatureIssues, ...routeIssues];
  const warnings = [...pendingModules, ...deviceWarnings, ...catalogWarnings];
  const catalogsReady = handlerCatalogReady && moduleCatalogReady;
  const canLaunch = preflight.ready === true && snapshot?.is_running === false && !effectiveModuleTab &&
    catalogsReady && !hardIssues.length && !warnings.length && validationOk && dryRunOk && preflight.draftClean;
  const readyForTest = canLaunch && preflight.mode === "test";
  const moduleDraftReady = effectiveModuleTab && hardIssues.length === 0 && validationOk && dryRunOk;
  const readyForLive = canLaunch && preflight.liveMode && preflight.gateOk && preflight.confirmed;
  const status = effectiveModuleTab
    ? hardIssues.length ? "error" : warnings.length || !moduleDraftReady ? "warn" : "ok"
    : hardIssues.length ? "error" : !canLaunch ? "warn" : "ok";
  return {
    status,
    moduleTab: effectiveModuleTab,
    moduleDraftReady,
    modulePreflight,
    handlerCatalogReady,
    moduleCatalogReady,
    catalogWarnings,
    nodes,
    edges,
    routes,
    agentLikeNodes,
    missingHandlers,
    invalidHandlers,
    missingModules,
    pendingModules,
    moduleHandlerIssues,
    moduleSignatureIssues,
    routeIssues,
    deviceWarnings,
    validationOk,
    compileOk,
    dryRunOk,
    readyForTest,
    readyForLive,
    preflight,
  };
}

function runtimeReadinessNodeIssueMap(status = runtimeReadinessStatus()) {
  const map = new Map();
  const add = (node, level, title, detail = "") => {
    if (!node?.id) return;
    const current = map.get(node.id) || { node, level: "ok", items: [] };
    if (level === "error" || current.level !== "error" && level === "warn") current.level = level;
    current.items.push({ level, title, detail });
    map.set(node.id, current);
  };
  status.missingHandlers.forEach((node) => add(node, "error", "handler", node.handler || "missing handler"));
  status.invalidHandlers.forEach((node) => add(node, "error", "handler signature", handlerMetadataStatus(node.handler).detail));
  status.missingModules.forEach((node) => add(node, "error", "module", node.module_id || "missing module"));
  status.moduleHandlerIssues.forEach(({ node, module }) => add(node, "error", "module handler", module?.handler || "unregistered"));
  status.moduleSignatureIssues.forEach(({ node, module }) => add(node, "error", "module signature", handlerMetadataStatus(module?.handler).detail));
  status.routeIssues.forEach((node) => add(node, "error", "route", "incoming/outgoing route coverage"));
  status.pendingModules.forEach(({ node, module }) => add(node, "warn", "registration", module?.id || node.module_id || "pending"));
  return map;
}

function runtimeReadinessIssueLabel(issue) {
  if (!issue || !issue.items?.length) return "ready";
  const first = issue.items[0];
  const extra = Math.max(0, issue.items.length - 1);
  return `${first.title}${extra ? ` +${extra}` : ""}`;
}

function runtimeReadinessIssueTitle(issue) {
  if (!issue || !issue.items?.length) return "No readiness issue detected.";
  return issue.items.map((item) => `${item.level.toUpperCase()}: ${item.title}${item.detail ? ` - ${item.detail}` : ""}`).join("\n");
}

function runtimeReadinessIssueRows(status) {
  const rows = [];
  if (!status.moduleTab && !status.preflight.ready) {
    rows.push({level:"warn", action:"open-run-launcher", title:"Launcher blocked", detail:status.preflight.issues.join(" ")});
  }
  status.missingHandlers.slice(0, 4).forEach((node) => rows.push({ level: "error", kind: "handler", node, title: "Unregistered graph handler", detail: `${node.id}: ${node.handler}` }));
  status.invalidHandlers.slice(0, 4).forEach((node) => rows.push({ level: "error", kind: "handler", node, title: "Invalid graph handler signature", detail: `${node.id}: ${handlerMetadataStatus(node.handler).detail}` }));
  status.missingModules.slice(0, 4).forEach((node) => rows.push({ level: "error", kind: "module", node, title: "Missing module config", detail: `${node.id}: ${node.module_id}` }));
  status.moduleHandlerIssues.slice(0, 4).forEach(({ node, module }) => rows.push({ level: "error", kind: "module_handler", node, title: "Unregistered module handler", detail: `${module?.id || node.id}: ${module?.handler || "handler"}` }));
  status.moduleSignatureIssues.slice(0, 4).forEach(({ node, module }) => rows.push({ level: "error", kind: "module_handler", node, title: "Invalid module handler signature", detail: `${module?.id || node.id}: ${handlerMetadataStatus(module?.handler).detail}` }));
  status.routeIssues.slice(0, 4).forEach((node) => rows.push({ level: "error", kind: "route", node, title: "Route coverage gap", detail: `${nodeStage(node)} requires incoming and outgoing logical transition routes` }));
  status.pendingModules.slice(0, 4).forEach(({ node, module }) => rows.push({ level: "warn", kind: "pending_registration", node, title: "Pending handler registration", detail: `${module?.id || node.id} needs code integration before live execution` }));
  status.deviceWarnings.slice(0, 4).forEach(([name, value]) => rows.push({ level: "warn", title: "Device/backend warning", detail: `${name}: ${value}` }));
  if (!status.handlerCatalogReady) rows.push({ level: "warn", title: "Handler catalog loading", detail: "Waiting for /api/handlers before declaring handler coverage." });
  if (!status.moduleCatalogReady) rows.push({ level: "warn", title: "Module catalog loading", detail: "Waiting for /api/modules before declaring module linkage." });
  if (!status.validationOk) rows.push({ level: "warn", action: "validate", title: "Validation evidence missing", detail: "Validate the exact current draft before save/run." });
  if (!status.dryRunOk) rows.push({ level: "warn", action: "dry-run", title: "Dry-run evidence missing", detail: "Run a no-hardware dry-run for the exact current draft." });
  if (!status.moduleTab && !status.preflight.draftClean) rows.push({ level: "warn", action: "open-run-launcher", title: "Unsaved editor draft present", detail: "Save & Apply or discard draft changes before saved test/live execution." });
  if (!status.moduleTab && !status.preflight.gateOk) rows.push({ level: "idle", action: "record-gate", title: "Live gate not recorded", detail: "Required only before live execution." });
  return rows;
}

function runtimeReadinessCard(label, value, detail, level = "info") {
  return `
    <span class="runtime-readiness-kpi ${escapeHtml(level)}">
      <small>${escapeHtml(label)}</small>
      <strong>${escapeHtml(value)}</strong>
      <em>${escapeHtml(detail)}</em>
    </span>
  `;
}

function refreshRuntimeReadinessViews() {
  let graph = activeGraph;
  try {
    graph = parseGraphEditor();
  } catch (_err) {
    graph = activeGraph;
  }
  if (graph) renderGraph(graph);
  else renderRuntimeReadinessPanel();
}

function runtimeReadinessHandlerCard(status) {
  if (!status.handlerCatalogReady) {
    return runtimeReadinessCard("Handlers", "loading", "handler catalog pending", "warn");
  }
  return runtimeReadinessCard(
    "Handlers",
    status.missingHandlers.length ? `${status.missingHandlers.length} missing` : status.invalidHandlers.length ? `${status.invalidHandlers.length} invalid` : "registered",
    `${availableHandlers.length} allowlisted`,
    status.missingHandlers.length || status.invalidHandlers.length ? "error" : "ok",
  );
}

function runtimeReadinessModuleCard(status) {
  if (!status.moduleCatalogReady) {
    return runtimeReadinessCard("Modules", "loading", "module catalog pending", "warn");
  }
  return runtimeReadinessCard(
    "Modules",
    `${status.agentLikeNodes.length - status.missingModules.length}/${status.agentLikeNodes.length}`,
    status.pendingModules.length ? `${status.pendingModules.length} pending registration` : "linked",
    status.missingModules.length ? "error" : status.pendingModules.length ? "warn" : "ok",
  );
}

function renderRuntimeReadinessPanel(snapshot = latestStateSnapshot) {
  if (!runtimeReadinessOutput) return;
  if (isAuthoredReviewTab()) {
    runtimeReadinessOutput.textContent = "Review only · Execution disabled";
    return;
  }
  if (activeGraph?.metadata?.read_only) {
    runtimeReadinessOutput.textContent = "Read-only bridge contracts. Execution readiness belongs to the orchestration plan; this view does not run devices.";
    return;
  }
  const status = runtimeReadinessStatus(activeGraph, snapshot);
  const issues = runtimeReadinessIssueRows(status);
  const headline = status.moduleTab
    ? status.moduleDraftReady
      ? "Module draft is ready to save after validation and dry-run."
      : status.status === "error"
        ? "Fix module blocking issues before saving this module."
        : "Validate and dry-run this module draft before saving."
    : !status.preflight.draftClean
      ? "Save or discard the editor draft before running the saved active graph."
      : !status.preflight.ready ? status.preflight.issues[0] : status.status === "ok"
        ? "Selected mode passed the IDE configuration checks."
        : status.status === "error"
          ? "Fix graph/module blocking issues before execution."
          : "Complete validation/dry-run evidence before relying on this graph.";
  const liveGateCard = status.moduleTab
    ? runtimeReadinessCard("Live Gate", "n/a", "module draft only", "idle")
    : runtimeReadinessCard("Live Gate", status.preflight.gateOk ? "recorded" : "needed", status.preflight.liveMode ? "required now" : "required for live", status.preflight.gateOk ? "ok" : "idle");
  const actionButtons = status.moduleTab
    ? `
        <button class="btn tiny" type="button" data-readiness-action="validate">Validate Module</button>
        <button class="btn tiny" type="button" data-readiness-action="dry-run">Dry Run Module</button>
        <button class="btn tiny" type="button" data-readiness-action="save-module">Save Module</button>
      `
    : `
        <button class="btn tiny" type="button" data-readiness-action="validate">Validate</button>
        <button class="btn tiny" type="button" data-readiness-action="dry-run">Dry Run</button>
        <button class="btn tiny" type="button" data-readiness-action="open-run-launcher">Run Launcher</button>
      `;
  runtimeReadinessOutput.innerHTML = `
    <section class="runtime-readiness-card ${escapeHtml(status.status)}">
      <div class="runtime-readiness-head">
        <span>
          <strong>${escapeHtml(headline)}</strong>
          <small>${escapeHtml(status.preflight.graphId || activeGraph?.id || "graph")} · ${escapeHtml(status.preflight.mode || "test")}</small>
        </span>
        <em>${escapeHtml(status.readyForLive ? "live-ready" : status.readyForTest ? "test-ready" : status.status)}</em>
      </div>
      <div class="runtime-readiness-kpis">
        ${runtimeReadinessCard("Graph", `${status.nodes.length} nodes / ${status.edges.length} edges`, `${status.routes.length} logical route(s)`, status.routeIssues.length ? "error" : "ok")}
        ${runtimeReadinessHandlerCard(status)}
        ${runtimeReadinessModuleCard(status)}
        ${runtimeReadinessCard("Evidence", `${status.validationOk ? "V" : "-"}${status.compileOk ? "C" : "-"}${status.dryRunOk ? "D" : "-"}`, status.moduleTab ? status.modulePreflight?.reason || "module evidence" : status.preflight.draftClean ? "draft clean" : "draft changed", status.validationOk && status.dryRunOk ? "ok" : "warn")}
        ${liveGateCard}
      </div>
      <div class="runtime-readiness-actions">
        ${actionButtons}
      </div>
      <div class="runtime-readiness-issues">
        ${issues.length ? issues.slice(0, 8).map((issue) => `
          <button type="button" class="runtime-readiness-issue ${escapeHtml(issue.level)}" ${issue.node ? `data-readiness-node="${escapeHtml(issue.node.id)}" data-readiness-kind="${escapeHtml(issue.kind || "node")}"` : issue.action ? `data-readiness-action="${escapeHtml(issue.action)}"` : ""}>
            <span class="runtime-timeline-severity-dot ${escapeHtml(issue.level)}"></span>
            <strong>${escapeHtml(issue.title)}</strong>
            <small>${escapeHtml(issue.detail)}</small>
            ${issue.node ? `<em>${escapeHtml(issue.kind === "route" ? "focus route editor" : ["module", "module_handler", "pending_registration"].includes(issue.kind || "") ? "focus module tools" : "focus node inspector")}</em>` : ""}
          </button>
        `).join("") : `<div class="runtime-readiness-empty">No blocking readiness issue detected.</div>`}
      </div>
    </section>
  `;
  runtimeReadinessOutput.querySelectorAll("[data-readiness-node]").forEach((el) => {
    el.addEventListener("click", () => focusRuntimeReadinessIssue(el.getAttribute("data-readiness-node") || "", el.getAttribute("data-readiness-kind") || ""));
  });
  runtimeReadinessOutput.querySelectorAll("[data-readiness-action]").forEach((el) => {
    el.addEventListener("click", () => executeRuntimeReadinessAction(el.getAttribute("data-readiness-action") || ""));
  });
}

function executeRuntimeReadinessAction(action = "") {
  if (action === "validate") return validateGraph().catch((err) => log(String(err), "error"));
  if (action === "dry-run") return dryRunGraph("idle", dryRunOutput).catch((err) => log(String(err), "error"));
  if (action === "save-module") return saveModule({ enforcePreflight: true }).catch((err) => log(String(err), "error"));
  if (action === "record-gate") return recordActiveDryRunGate().catch((err) => log(String(err), "error"));
  if (action === "open-run-launcher" && runLauncherDrawer) {
    globalThis.AX4LABWorkbench?.showPane("checks");
    runLauncherDrawer.open = true;
    runLauncherDrawer.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  return undefined;
}

function renderApprovalQueue(snapshot = latestStateSnapshot) {
  if (!approvalQueueOutput) return;
  const openItems = derivedPendingApprovalItems();
  globalThis.AX4LABWorkbench?.approvals(openItems.length);
  if (!currentRunId || currentApprovals.run_id !== currentRunId || currentRunId !== snapshot?.state?.run_id) {
    approvalQueueOutput.textContent = currentRunId ? "Approval queue unavailable. Refresh the runtime status." : "No controller run selected.";
    return;
  }
  if (!openItems.length) {
    approvalQueueOutput.textContent = "No pending human approval request.";
    return;
  }
  approvalQueueOutput.innerHTML = openItems
    .map((item) => `
      <div class="runtime-approval-item" data-approval-item-id="${escapeHtml(item.approval_id)}">
        <strong>${escapeHtml(item.title || "Approval required")}</strong>
        <span>${escapeHtml(item.stage || "runtime")}</span>
        <small>${escapeHtml(item.reason || item.status || "pending")}</small>
        <div class="runtime-approval-actions">
          <button type="button" class="btn tiny" data-approval-decision="approved" data-approval-id="${escapeHtml(item.approval_id)}">Approve</button>
          <button type="button" class="btn tiny danger" data-approval-decision="rejected" data-approval-id="${escapeHtml(item.approval_id)}">Reject</button>
        </div>
      </div>
    `)
    .join("");
  approvalQueueOutput.querySelectorAll("[data-approval-id]").forEach((el) => {
    el.disabled = isAuthoredReviewTab() || pendingDecisions.has(currentRunId + "/" + el.dataset.approvalId);
    el.addEventListener("click", () => resolveApproval(el.getAttribute("data-approval-id") || "", el.getAttribute("data-approval-decision") || "approved"));
  });
}

function renderRuntimeContractMap(snapshot = latestStateSnapshot) {
  if (!runtimeContractMapOutput) return;
  const contract = snapshot?.runtime_ide_contract || {};
  if (!contract?.ok) {
    runtimeContractMapOutput.innerHTML = `<div class="runtime-status-row warn"><span>contract</span><strong>unavailable</strong><small>${escapeHtml(contract?.error || "waiting for /api/state")}</small></div>`;
    return;
  }
  const planes = Array.isArray(contract.runtime_planes) ? contract.runtime_planes : [];
  const bridges = Array.isArray(contract.device_bridges) ? contract.device_bridges : [];
  const modules = Array.isArray(contract.module_contracts) ? contract.module_contracts : [];
  const moduleCounts = modules.reduce((acc, item) => {
    const key = String(item.category || "runtime");
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
  const planeMarkup = planes.slice(0, 5).map((plane) => `
    <div class="runtime-contract-row" title="${escapeHtml(asArray(plane.contract).join(" · ") || plane.source || "contract")}">
      <strong>${escapeHtml(plane.id || plane.node_id || "plane")}</strong>
    </div>`).join("");
  const bridgeMarkup = bridges.slice(0, 6).map((bridge) => {
    const status = contract.device_health?.[bridge.id] || contract.device_health?.[String(bridge.id || "").replace(/_bridge$/, "")] || "configured";
    return `
      <div class="runtime-contract-row bridge" title="${escapeHtml(status)} · ${escapeHtml(asArray(bridge.tools).slice(0, 3).join(", "))}">
        <strong>${escapeHtml(bridge.label || bridge.id || "bridge")}</strong>
      </div>`;
  }).join("");
  runtimeContractMapOutput.innerHTML = `
    <div class="runtime-contract-summary" title="version ${escapeHtml(contract.graph_version || "n/a")}">
      <span>graph</span><strong>${escapeHtml(contract.graph_id || "n/a")}</strong>
    </div>
    <div class="runtime-contract-chip-row">${Object.entries(moduleCounts).map(([key, count]) => `<span class="runtime-contract-chip">${escapeHtml(key)}:${escapeHtml(count)}</span>`).join("")}</div>
    <div class="runtime-contract-section-title">Runtime planes</div>
    ${planeMarkup || `<div class="runtime-contract-row empty">No runtime planes declared.</div>`}
    <div class="runtime-contract-section-title">Device bridges</div>
    ${bridgeMarkup || `<div class="runtime-contract-row empty">No device bridge contracts declared.</div>`}
  `;
}

function renderDashboardPanels(snapshot = latestStateSnapshot) {
  renderRuntimeContractMap(snapshot);
  renderRuntimeReadinessPanel(snapshot);
  renderAgentStatusPanel(snapshot);
  renderDeviceStatusPanel(snapshot);
  renderMetricsPanel(snapshot);
  renderApprovalQueue(snapshot);
}

function renderLiveStatus() {
  const events = recentRuntimeEvents.slice(0, 8);
  const current = activeRuntimeStage || latestStateSnapshot?.state?.stage || "unknown";
  const activeModuleStep = latestStateSnapshot?.state?.run_metadata?.active_module_step || {};
  liveStatusOutput.innerHTML = `
    <div><strong>${latestStateSnapshot?.is_running ? "Active" : "Last"} stage:</strong> ${escapeHtml(current)}</div>
    <div><strong>Last transition:</strong> ${escapeHtml(observedRuntimeEdge ? [observedRuntimeEdge.source + " → " + observedRuntimeEdge.target, observedRuntimeEdge.condition].filter(Boolean).join(" · ") : "none")}</div>
    <div><strong>active module step:</strong> ${escapeHtml(activeModuleStep.step?.id || activeModuleStep.step_id || "none")}</div>
    <div><strong>visited:</strong> ${escapeHtml(Array.from(visitedRuntimeStages).join(" -> ") || "none")}</div>
    <hr />
    ${events
      .map((event) => `<div><strong>${escapeHtml(event.event_type || event.type || "event")}</strong> ${escapeHtml(event.message || "")}</div>`)
      .join("")}
  `;
}

function mergeRuntimeEventState(event) {
  const eventState = event?.state && typeof event.state === "object" ? event.state : null;
  if (!eventState) return;
  const previousState = latestStateSnapshot?.state && typeof latestStateSnapshot.state === "object" ? latestStateSnapshot.state : {};
  const previousMetadata = previousState.run_metadata && typeof previousState.run_metadata === "object" ? previousState.run_metadata : {};
  const eventMetadata = eventState.run_metadata && typeof eventState.run_metadata === "object" ? eventState.run_metadata : {};
  latestStateSnapshot = {
    ...(latestStateSnapshot || {}),
    state: {
      ...previousState,
      ...eventState,
      run_metadata: {
        ...previousMetadata,
        ...eventMetadata,
      },
    },
  };
}

function renderRuntimeIdeLivePanels(options = {}) {
  renderRuntimeTasks();
  renderRuntimeHeader();
  renderGraphExplorer(activeGraph);
  renderDashboardPanels();
  renderLiveStatus();
  renderRunTimeline();
  renderEventLog();
  if (options.graph && activeGraph) renderGraph(activeGraph);
}

function scheduleRuntimeIdeLiveRender(options = {}) {
  runtimeIdeGraphRenderQueued = runtimeIdeGraphRenderQueued || Boolean(options.graph);
  if (runtimeIdeRenderQueued) return;
  runtimeIdeRenderQueued = true;
  window.requestAnimationFrame(() => {
    runtimeIdeRenderQueued = false;
    const renderGraphNow = runtimeIdeGraphRenderQueued;
    runtimeIdeGraphRenderQueued = false;
    renderRuntimeIdeLivePanels({ graph: renderGraphNow });
  });
}

function eventUpdatesRuntimeState(event) {
  const type = eventTypeName(event);
  if (type === "replay_event" || /^(graph|ide|execution)\./.test(type)) return false;
  return Boolean(event?.state && typeof event.state === "object");
}

function eventUpdatesActiveStage(event) {
  return eventTypeName(event) !== "replay_event" && !/^(graph|ide|execution|artifact)\./.test(eventTypeName(event));
}

function consumeRuntimeEvent(event) {
  const eventType = eventTypeName(event);
  const replay = eventType === "replay_event";
  if (!replay) consumeAgentReviewEvent(event);
  if (replay && (!latestStateSnapshot?.is_running || latestStateSnapshot.state?.mode !== "replay")) return;
  const run = event.run_id || event.state?.run_id;
  if (!replay && run && run !== currentRunId) {
    requestRunSync();
    return;
  }
  if (eventType.startsWith("execution.task.")) {
    mergeRuntimeTask(event.payload);
    scheduleRuntimeIdeLiveRender();
    return;
  }
  if (eventUpdatesRuntimeState(event)) mergeRuntimeEventState(event);
  recentRuntimeEvents.unshift(event);
  if (selectedTimelineEventIndex >= 0 && ++selectedTimelineEventIndex >= 40) selectedTimelineEventIndex = -1;
  recentRuntimeEvents = recentRuntimeEvents.slice(0, 400);
  const transition = observedTransition(event);
  if (transition) observedRuntimeEdge = transition;
  const stage = transition?.target || event.state?.stage || event.timestamp_stage;
  if (stage && eventUpdatesActiveStage(event)) {
    visitedRuntimeStages.add(stage);
    if (latestStateSnapshot?.is_running) activeRuntimeStage = stage;
  }
  scheduleRuntimeIdeLiveRender({ graph: true });
  if (/^run[._](created|start|stop|complet|fail|error|paus|resum)/.test(eventType)
      || ["paused","resumed","replay_complete","replay_empty","artifact.created","approval.requested","approval.resolved"].includes(eventType)) {
    requestRunSync();
  }
}

async function resolveApproval(approvalId, decision) {
  const run = currentRunId;
  const key = run + "/" + approvalId;
  if (isAuthoredReviewTab() || pendingDecisions.has(key) || !["approved","rejected"].includes(decision) ||
      !derivedPendingApprovalItems().some(item => item.approval_id === approvalId)) return;
  pendingDecisions.add(key);
  renderApprovalQueue();
  try {
    const result = await requestJson(`/api/runs/${encodeURIComponent(run)}/approvals/${encodeURIComponent(approvalId)}/resolve`, {
      method: "POST", signal: AbortSignal.timeout(30000),
      body: JSON.stringify({ decision, operator: "runtime_ide", note: "Resolved from Runtime IDE" }),
    });
    if (currentRunId !== run) return;
    if (!result.ok || result.run_id !== run || result.approval_id !== approvalId) throw Error();
    currentApprovals = result;
    log(`Approval ${decision}: ${approvalId}`, "ok");
  } catch {
    if (currentRunId !== run) return;
    currentApprovals = {};
    controlFeedback.textContent = "Decision not confirmed. Check the refreshed approval queue before retrying.";
  } finally {
    if (currentRunId === run) {
      await loadRunContext().catch(() => log("Refresh the approval queue before retrying.", "warn"));
    }
    pendingDecisions.delete(key);
    renderApprovalQueue();
  }
}

async function controlRuntimeRun(action) {
  // These global actions belong only to the controller, never to the editor or a recorded event.
  const run = latestStateSnapshot?.state?.run_id;
  if (!run || run !== currentRunId || !["pause", "resume", "stop"].includes(action)) return;
  const key = run + "/" + action;
  if (pendingControls.has(key)) return;
  pendingControls.add(key);
  const label = `Run ${run} · ${action}`;
  const pending = label + " pending…";
  controlFeedback.textContent = pending;
  syncGlobalControls(latestStateSnapshot);
  try {
    const {error} = await operator.submit(() => fetch(`/api/runs/${encodeURIComponent(run)}/${action}`, {
      method: "POST", signal: AbortSignal.timeout(30000),
    }));
    if (currentRunId !== run) return;
    const message = label + (error ? ": " + error + (/check runtime status/i.test(error) ? "" : " Check runtime status.") : " accepted.");
    if (controlFeedback.textContent === pending) controlFeedback.textContent = message;
    log(message, error ? "error" : "ok");
    await loadRunContext().catch(() => log("Refresh runtime status before retrying.", "warn"));
  } finally {
    pendingControls.delete(key);
    syncGlobalControls(latestStateSnapshot);
  }
}

function handleRuntimeIdeKeydown(event) {
  if (event.key === "Escape" && (edgeDrag || edgeConnectDraft || edgeConnectMode)) {
    event.preventDefault();
    cancelPortConnection("Connection cancelled with Escape.");
  }
}


function openModuleManagementTool(event) {
  event?.preventDefault?.();
  const opened = window.open("/module-management", "_blank");
  if (opened) {
    opened.opener = null;
    opened.focus?.();
  } else {
    window.location.assign("/module-management");
  }
  return false;
}

graphCanvas?.addEventListener("click", handleGraphCanvasBlankClick);
document.addEventListener("click", (event) => {
  if (event.target?.closest?.("[data-open-device-bridges]")) {
    event.preventDefault();
    openPackageCompositionView("bridges");
    return;
  }
  const packageComposition = event.target?.closest?.("[data-open-package-composition]");
  if (packageComposition) {
    event.preventDefault();
    openPackageCompositionView();
    return;
  }
  const bridgeActionSave = event.target?.closest?.("[data-bridge-action-save]");
  if (bridgeActionSave) {
    event.preventDefault();
    saveBridgeCustomActionDescriptor().catch((err) => {
      const status = infraListOutput?.querySelector("[data-bridge-action-status]");
      if (status) status.textContent = `Bridge descriptor save failed: ${err.message || err}`;
      log(String(err), "error");
    });
    return;
  }
  const trigger = event.target?.closest?.("[data-open-module-management]");
  if (trigger) {
    openModuleManagementTool(event);
  }
});
document.addEventListener("keydown", handleRuntimeIdeKeydown);

function openSettingsFocus() {
  const tab = activeGraphTab();
  if (["bridges","packages"].includes(tab?.kind)) return;
  globalThis.AX4LABWorkbench?.showPane("settings");
  if (!tab?.dirty && tab?.unfinishedJson == null && graphJson.settingsTab !== tab) {
    graphJson.setSelectionRange(0, 0);
    graphJson.scrollTop = graphJson.scrollLeft = 0;
  }
  graphJson.settingsTab = tab;
  graphJson.focus({preventScroll:true});
}

function connectEventStream() {
  if (!window.EventSource) return;
  const source = new EventSource("/api/events/stream");
  source.addEventListener("open", () => {
    requestRunSync();
    if (agentReviewWatch?.digest === "pending") loadAgentReview(agentReviewWatch);
  });
  source.addEventListener("update", (msg) => {
    try {
      consumeRuntimeEvent(JSON.parse(msg.data));
    } catch (err) {
      log(`SSE parse failed: ${err}`, "error");
    }
  });
  source.onerror = () => {
    source.close();
    setTimeout(connectEventStream, 1400);
  };
}

async function boot() {
  try {
    await loadGraph();
    await loadPackageCatalog();
    await loadHandlers();
    await loadTools();
    await loadModules({ preferredModuleId: deepLinkModuleId() });
    await focusDeepLinkedModule();
    await loadRunContext();
    connectEventStream();
    const params = runtimeIdeUrlParams();
    if (params.has("route_review") && params.get("session_id"))
      await watchAgentReview(params.get("session_id"), params.get("route_review"));
  } catch (err) {
    setStatus("warn", "IDE Error", String(err));
    log(String(err), "error");
  } finally {
    window.dispatchEvent(new Event('ax4lab:live-ready'));
  }
}

document.getElementById("ide-load-btn").addEventListener("click", () => loadGraph(graphSelect?.value || "").catch((err) => log(String(err), "error")));
graphSelect?.addEventListener("change", async () => {
  const previous = graphTabs.find(t => t.id === MAIN_GRAPH_TAB_ID)?.graphId;
  if (graphTabs.some(t => t.dirty) && !confirm("Leave the current graph draft? Unsaved graph edits will be lost.")) {
    graphSelect.value = previous;
    return;
  }
  try { await loadGraph(graphSelect.value); }
  catch (err) { graphSelect.value = previous; log(String(err), "error"); }
});
document.getElementById("ide-save-experiment")?.addEventListener("click", async event => {
  const button = event.currentTarget, tab = activeGraphTab();
  try {
    if (!tab || tab.id !== MAIN_GRAPH_TAB_ID || tab.agentReview || isAuthoredReviewTab()) {
      throw Error("Save sealed proposals from ORC. Use the main graph tab for an IDE experiment.");
    }
    if (graphTabs.some(t => t.kind === "module" && t.dirty)) throw Error("Apply or discard pending module edits before saving.");
    const graph = parseGraphEditor();
    const name = prompt("Experiment name · keep the current name for a new version", graph.metadata?.experimental_package?.display_name || graph.name);
    if (!name?.trim()) return;
    button.disabled = true;
    const fingerprint = graphConfigFingerprint(graph);
    const {experiment} = await requestJson("/api/experiments", {method:"POST",body:JSON.stringify({
      display_name:name.trim(),source_id:tab.graphId,graph,expected_graph_digest:tab.graphDigest,
      expected_module_digests:tab.moduleDigests,
    })});
    if (tab === activeGraphTab() && graphConfigFingerprint(parseGraphEditor()) === fingerprint) {
      await loadGraph(experiment.id);
      const url = new URL(location.href);
      url.searchParams.set("graph", experiment.id);
      history.replaceState(null, "", url);
    }
    log("Saved "+experiment.name+" · "+experiment.version+" · Select it in Run Control.", "ok");
  } catch (err) { log(err.message, "error"); setStatus("error", "Not saved", err.message); }
  finally { button.disabled = false; }
});
document.getElementById("ide-validate-btn").addEventListener("click", () => validateGraph().catch((err) => log(String(err), "error")));
document.getElementById("ide-compile-btn").addEventListener("click", () => compileGraph().catch((err) => log(String(err), "error")));
edgeLayer.addEventListener("change", () => renderGraph(parseGraphEditor()));
document.getElementById("ide-task-panel").addEventListener("toggle", renderRuntimeTasks);
document.getElementById("ide-dry-run-btn").addEventListener("click", () => dryRunGraph("idle", dryRunOutput).catch((err) => log(String(err), "error")));
exportYamlBtn.addEventListener("click", () => exportGraphYaml().catch((err) => log(String(err), "error")));
importYamlBtn.addEventListener("click", () => yamlImportFile.click());
yamlImportFile.addEventListener("change", () => importGraphYamlFile(yamlImportFile.files?.[0]).catch((err) => log(String(err), "error")));
exportPackageBtn?.addEventListener("click", () => exportExperimentalPackage().catch((err) => log(String(err), "error")));
importPackageBtn?.addEventListener("click", () => packageImportFile?.click());
packageImportFile?.addEventListener("change", () => importExperimentalPackageFile(packageImportFile.files?.[0]).catch((err) => log(String(err), "error")));
document.getElementById("ide-save-btn").addEventListener("click", () => saveGraph().catch((err) => log(String(err), "error")));
graphVersionsBtn?.addEventListener("click", () => loadGraphVersions().catch((err) => log(String(err), "error")));
document.getElementById("ide-module-load-btn").addEventListener("click", () => openModuleGraphTab(moduleSelect.value || activeModuleId).catch((err) => log(String(err), "error")));
document.getElementById("ide-module-validate-btn").addEventListener("click", () => validateModule(dryRunOutput).catch((err) => log(String(err), "error")));
document.getElementById("ide-module-dry-run-btn").addEventListener("click", () => dryRunModule(dryRunOutput).catch((err) => log(String(err), "error")));
document.getElementById("ide-module-save-btn").addEventListener("click", () => saveModule({ enforcePreflight: true }).catch((err) => log(String(err), "error")));
transitionApplyBtn.addEventListener("click", applyTransitionEdit);
transitionConditionPreset?.addEventListener("change", updateTransitionConditionPlaceholder);
transitionSource?.addEventListener("change", handleTransitionSourceChange);
transitionTarget?.addEventListener("change", updateTransitionConditionPlaceholder);
edgeConnectBtn.addEventListener("click", toggleEdgeConnectMode);
edgeDeleteBtn.addEventListener("click", deleteSelectedEdge);
zoomOutBtn.addEventListener("click", () => setManualGraphZoom(graphZoom - 0.1));
fitGraphBtn?.addEventListener("click", fitGraphToCanvas);
zoomResetBtn.addEventListener("click", () => setManualGraphZoom(1));
zoomInBtn.addEventListener("click", () => setManualGraphZoom(graphZoom + 0.1));
if (graphCanvas && window.ResizeObserver) new ResizeObserver(layoutGraphViewport).observe(graphCanvas);
recordLiveGateBtn?.addEventListener("click", () => recordActiveDryRunGate().catch((err) => { setRunLauncherStatus("warn", "gate failed", `<pre>${escapeHtml(String(err))}</pre>`); log(String(err), "error"); }));
runTestBtn?.addEventListener("click", () => {
  if (runModeSelect.value !== "live") startRuntimeGraphFromIde().catch((err) => log(String(err), "error"));
});
runLiveBtn?.addEventListener("click", () => {
  if (runModeSelect.value === "live") startRuntimeGraphFromIde().catch((err) => log(String(err), "error"));
});
runLiveConfirmInput?.addEventListener("change", () => renderLivePreflight(runModeSelect?.value || "test"));
runModeSelect?.addEventListener("change", () => {
  runLiveConfirmInput.checked = false;
  const mode = runModeSelect.value || "test";
  renderLivePreflight(mode);
  setRunLauncherStatus("idle", mode, `<div class="runtime-run-message idle">Selected run mode: ${escapeHtml(mode)}. Preflight status remains authoritative.</div>`);
});
pauseRunBtn?.addEventListener("click", () => controlRuntimeRun("pause").catch((err) => log(String(err), "error")));
resumeRunBtn?.addEventListener("click", () => controlRuntimeRun("resume").catch((err) => log(String(err), "error")));
stopRunBtn?.addEventListener("click", () => controlRuntimeRun("stop").catch((err) => log(String(err), "error")));
settingsBtn?.addEventListener("click", openSettingsFocus);
nodeSearchInput?.addEventListener("input", () => { nodeSearchQuery = nodeSearchInput.value || ""; renderGraphExplorer(activeGraph); });
moduleSearchInput?.addEventListener("input", renderModuleCatalog);
moduleSelect.addEventListener("change", () => openModuleGraphTab(moduleSelect.value || activeModuleId).catch((err) => log(String(err), "error")));
graphCanvas?.addEventListener("dragover", (event) => {
  if (event.dataTransfer?.types?.includes("application/x-atr-module")) {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  }
});
graphCanvas?.addEventListener("drop", handleCanvasCatalogDrop);
graphCanvas?.addEventListener("scroll", applyGraphLegendPosition);
designerPythonFileInput?.addEventListener("change", () => fillDesignerFromFile(designerPythonFileInput.files?.[0]));
designerCreateBtn?.addEventListener("click", () => createModuleFromDesigner().catch((err) => {
  setDesignerStatus(String(err), "error");
  log(String(err), "error");
}));
graphJson.addEventListener("input", () => {
  const tab = activeGraphTab();
  if (!tab || graphJson.readOnly) return;
  tab.unfinishedJson = graphJson.value;
  if (!tab.dirty) {
    tab.dirty = true;
    renderGraphTabs();
    renderLivePreflight();
  }
  if (agentReviewWatch?.fromTab === activeGraphTabId) agentReviewWatch.localChanged = true;
  if (activeGraphTab()?.agentReview) { finishAgentReplay(); activeGraphTab().dirty = true; paintAgentReview(); }
});
graphJson.addEventListener("change", () => {
  const tab = activeGraphTab();
  if (!tab || graphJson.readOnly) return;
  try {
    const graph = parseGraphEditor();
    delete tab.unfinishedJson;
    if (graph.metadata?.ide_tab_kind === "module") applyModuleGraphDraftToEditor(graph);
    markActiveTabDirty(graph);
    renderGraph(graph);
  } catch (err) {
    tab.unfinishedJson = graphJson.value;
    tab.dirty = true;
    renderGraphTabs();
    setStatus("error", "Invalid graph draft", "Correct the JSON in Settings before applying changes.");
  }
});
moduleJson.addEventListener("change", () => {
  try {
    const payload = parseModuleEditor();
    setModuleJson(payload);
    renderModuleGraph(payload);
    const moduleId = (payload.module || payload || {}).id || activeModuleId;
    markModulePreflightDirty(moduleId, "raw module JSON changed");
    refreshOpenModuleGraphTab(moduleId);
  } catch (err) {
    log(`Module JSON parse failed: ${err}`, "error");
  }
});

eventFilterButtons.forEach((button) => {
  button.addEventListener("click", () => {
    eventLogFilter = button.getAttribute("data-event-filter") || "all";
    renderEventLog();
  });
});

if (openEquipmentAgentManagerBtn) openEquipmentAgentManagerBtn.addEventListener("click", () => {
  window.open(`/equipment/agent-manager?profile_id=${encodeURIComponent(runtimeEquipmentFlowProfileId)}`, "_blank", "noopener,noreferrer");
});

setInterval(() => renderRuntimeHeader(), 1000);
setInterval(() => {
  if (document.hidden || activeGraph?.metadata?.ide_tab_kind !== "equipment_skill_flow") return;
  loadRuntimeEquipmentSkillFlow(runtimeEquipmentFlowProfileId, {passive: true}).catch((err) => log(String(err), "error"));
}, 3000);

renderEventLog();
boot();
