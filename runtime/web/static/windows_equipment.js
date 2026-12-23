/*
File purpose:
- Frontend behavior for Windows PyAutoGUI bridge discovery/setup GUI.

Key classes/functions:
- refreshConfig
- scanNetwork
- connectCandidate
- testSelected
- runProgram1

Inputs/outputs:
- Input: /api/equipment/windows/* endpoints
- Output: saved candidate status, discovered candidates, setup test logs

Dependencies:
- Fetch API

Modification guide:
- Safe places to edit: rendering and labels.
- Risky places to edit: API paths and element IDs consumed by windows_equipment.html.
*/

const connectionDot = document.getElementById("equipment-connection-dot");
const currentProfileName = document.getElementById("equipment-current-profile");
const commandBanner = document.getElementById("equipment-command-banner");
const commandTitle = document.getElementById("equipment-command-title");
const commandDetail = document.getElementById("equipment-command-detail");
const commandPill = document.getElementById("equipment-command-pill");
const subnetInput = document.getElementById("equipment-subnet-input");
const portInput = document.getElementById("equipment-port-input");
const candidatesEl = document.getElementById("equipment-candidates");
const savedCandidatesEl = document.getElementById("equipment-saved-candidates");
const resultLog = document.getElementById("equipment-result-log");
const btnScan = document.getElementById("btn-equipment-scan");
const btnRefresh = document.getElementById("btn-equipment-refresh");
const btnTest = document.getElementById("btn-equipment-test");
const btnProgram1 = document.getElementById("btn-equipment-program1");
const btnUtm = document.getElementById("btn-equipment-utm");
const btnAbort = document.getElementById("btn-equipment-abort");
const btnScreenshot = document.getElementById("btn-equipment-screenshot");
const btnListLocators = document.getElementById("btn-equipment-list-locators");
const btnCaptureLocator = document.getElementById("btn-equipment-capture-locator");
const btnLoadUtmProfile = document.getElementById("btn-equipment-load-utm-profile");
const btnOpenBridgeGui = document.getElementById("btn-equipment-open-bridge-gui");
const localBridgeDot = document.getElementById("equipment-local-bridge-dot");
const localBridgeStatus = document.getElementById("equipment-local-bridge-status");
const btnLocalStart = document.getElementById("btn-equipment-local-start");
const btnLocalStop = document.getElementById("btn-equipment-local-stop");
const btnLocalHealth = document.getElementById("btn-equipment-local-health");
const btnLocalSelect = document.getElementById("btn-equipment-local-select");
const btnSaveUtmProfile = document.getElementById("btn-equipment-save-utm-profile");
const btnReadiness = document.getElementById("btn-equipment-readiness");
const btnLivePreflight = document.getElementById("btn-equipment-live-preflight");
const btnLiveValidation = document.getElementById("btn-equipment-live-validation");
const btnVisionProofDraft = document.getElementById("btn-equipment-vision-proof-draft");
const btnLivePhysicalValidation = document.getElementById("btn-equipment-live-physical-validation");
const btnEvidenceAudit = document.getElementById("btn-equipment-evidence-audit");
const btnProofPackage = document.getElementById("btn-equipment-proof-package");
const btnVerifyProofPackage = document.getElementById("btn-equipment-verify-proof-package");
const btnCompletionAudit = document.getElementById("btn-equipment-completion-audit");
const btnRequestLog = document.getElementById("btn-equipment-request-log");
const livePreflightScreenshotInput = document.getElementById("equipment-live-preflight-screenshot");
const livePhysicalSafeInput = document.getElementById("equipment-live-physical-safe");
const liveVisionProofInput = document.getElementById("equipment-live-vision-proof");
const utmProfileStatus = document.getElementById("equipment-utm-profile-status");
const utmReadinessCard = document.getElementById("equipment-utm-readiness-card");
const utmReadinessStatus = document.getElementById("equipment-utm-readiness-status");
const utmReadinessDetail = document.getElementById("equipment-utm-readiness-detail");
const utmLiveValidationCard = document.getElementById("equipment-utm-live-validation-card");
const utmLiveValidationStatus = document.getElementById("equipment-utm-live-validation-status");
const utmLiveValidationDetail = document.getElementById("equipment-utm-live-validation-detail");
const utmLiveValidationGates = document.getElementById("equipment-utm-live-validation-gates");
const utmEvidenceCard = document.getElementById("equipment-utm-evidence-card");
const utmEvidenceStatus = document.getElementById("equipment-utm-evidence-status");
const utmEvidenceDetail = document.getElementById("equipment-utm-evidence-detail");
const utmProofChecklist = document.getElementById("equipment-utm-proof-checklist");
const proofVerifyCard = document.getElementById("equipment-proof-verify-card");
const proofVerifyStatus = document.getElementById("equipment-proof-verify-status");
const proofVerifyDetail = document.getElementById("equipment-proof-verify-detail");
const completionAuditCard = document.getElementById("equipment-completion-audit-card");
const completionAuditStatus = document.getElementById("equipment-completion-audit-status");
const completionAuditDetail = document.getElementById("equipment-completion-audit-detail");
const requestAuditCard = document.getElementById("equipment-request-audit-card");
const profileItems = document.getElementById("equipment-profile-items");
const profileNameInput = document.getElementById("equipment-profile-name");
const profileManufacturerInput = document.getElementById("equipment-profile-manufacturer");
const profileModelInput = document.getElementById("equipment-profile-model");
const profileModuleInput = document.getElementById("equipment-profile-module");
let selectedEquipmentModule = "";
const btnNewProfile = document.getElementById("btn-equipment-new-profile");
const btnApplyProfile = document.getElementById("btn-equipment-apply-profile");
const btnDeleteProfile = document.getElementById("btn-equipment-delete-profile");
const profileApplyStatus = document.getElementById("equipment-profile-apply-status");
const profileEvidenceStatus = document.getElementById("equipment-profile-evidence-status");
const profileRuntimeStatus = document.getElementById("equipment-profile-runtime-status");
const computerUseProgressOutput = document.getElementById("equipment-computer-use-progress");
const computerUseModeInput = document.getElementById("equipment-execution-mode");
const computerUseMaxTurnsInput = document.getElementById("equipment-computer-use-max-turns");
const computerUseRequestTimeoutInput = document.getElementById("equipment-computer-use-request-timeout");
const computerUseFrameMaxAgeInput = document.getElementById("equipment-computer-use-frame-max-age");
const computerUseSettingsStatus = document.getElementById("equipment-computer-use-settings-status");
const computerUseReadinessOutput = document.getElementById("equipment-computer-use-readiness");
const btnSaveComputerUseSettings = document.getElementById("btn-equipment-save-computer-use-settings");
const btnProfilePreflight = document.getElementById("btn-equipment-profile-preflight");
const btnProfileTest = document.getElementById("btn-equipment-profile-test");
const runtimeExecutionId = document.getElementById("equipment-runtime-execution-id");
const runtimeReference = document.getElementById("equipment-runtime-reference");
const runtimeEvidenceCount = document.getElementById("equipment-runtime-evidence-count");
const agenticProgressStages = document.getElementById("equipment-agentic-progress-stages");
const skillIdInput = document.getElementById("equipment-skill-id");
const skillVersionInput = document.getElementById("equipment-skill-version");
const skillWorkerIdInput = document.getElementById("equipment-skill-worker-id");
const recordingStatus = document.getElementById("equipment-recording-status");
const skillList = document.getElementById("equipment-skill-list");
const selectedSkillEl = document.getElementById("equipment-selected-skill");
const skillStatus = document.getElementById("equipment-skill-status");
const recoveryStatus = document.getElementById("equipment-recovery-status");
const btnImportRecording = document.getElementById("btn-equipment-import-recording");
const btnRefreshRecordings = document.getElementById("btn-equipment-refresh-recordings");
const workerRecordingsEl = document.getElementById("equipment-worker-recordings");
const skillAuthoringProgress = document.getElementById("equipment-skill-authoring-progress");
const skillAuthoringProgressBar = document.getElementById("equipment-skill-authoring-progress-bar");
const skillAuthoringStatus = document.getElementById("equipment-skill-authoring-status");
const skillAuthoringDetail = document.getElementById("equipment-skill-authoring-detail");
const btnStopSkillAuthoring = document.getElementById("btn-equipment-stop-skill-authoring");
const skillStoryboardPreview = document.getElementById("equipment-skill-storyboard-preview");
const skillStoryboardImage = document.getElementById("equipment-skill-storyboard-image");
const skillStoryboardMeta = document.getElementById("equipment-skill-storyboard-meta");
const btnSkillStoryboardPrevious = document.getElementById("btn-equipment-skill-storyboard-previous");
const btnSkillStoryboardNext = document.getElementById("btn-equipment-skill-storyboard-next");
const btnSkillRefresh = document.getElementById("btn-equipment-skill-refresh");
const btnSkillWorkflowEditor = document.getElementById("btn-equipment-skill-workflow-editor");
const btnSkillDeploy = document.getElementById("btn-equipment-skill-deploy");
const skillDeploymentProgress = document.getElementById("equipment-skill-deployment-progress");
const skillDeploymentProgressBar = document.getElementById("equipment-skill-deployment-progress-bar");
const skillDeploymentStatus = document.getElementById("equipment-skill-deployment-status");
const skillDeploymentDetail = document.getElementById("equipment-skill-deployment-detail");
const btnStopSkillDeployment = document.getElementById("btn-equipment-stop-skill-deployment");
const equipmentSkillFlowProgress = document.getElementById("equipment-skill-flow-progress");
const equipmentFlowReadiness = document.getElementById("equipment-flow-readiness");
const btnOpenEquipmentAgentManager = document.getElementById("btn-open-equipment-agent-manager");
const btnAgenticRun = document.getElementById("btn-equipment-agentic-run");
const btnAgenticStop = document.getElementById("btn-equipment-agentic-stop");
const agenticRunStatus = document.getElementById("equipment-agentic-run-status");
const requestAuditStatus = document.getElementById("equipment-request-audit-status");
const requestAuditDetail = document.getElementById("equipment-request-audit-detail");
const utmExportGlobInput = document.getElementById("equipment-utm-export-glob");
const utmRobotEntryClearanceInput = document.getElementById("equipment-utm-robot-entry-clearance-mm");
const utmTimeoutInput = document.getElementById("equipment-utm-timeout");
const utmStableInput = document.getElementById("equipment-utm-stable-sec");
const utmExpectedExportPathInput = document.getElementById("equipment-utm-expected-export-path");
const utmTargetWindowInput = document.getElementById("equipment-utm-target-window");
const utmRequireFocusInput = document.getElementById("equipment-utm-require-focus");
const utmManualSaveInput = document.getElementById("equipment-utm-manual-save");
const utmRequireScreenInput = document.getElementById("equipment-utm-require-screen");
const utmSimulateInput = document.getElementById("equipment-utm-simulate");
const utmLocatorsInput = document.getElementById("equipment-utm-locators");
const locatorProgramInput = document.getElementById("equipment-locator-program");
const locatorNameInput = document.getElementById("equipment-locator-name");
const locatorConfidenceInput = document.getElementById("equipment-locator-confidence");
const locatorXInput = document.getElementById("equipment-locator-x");
const locatorYInput = document.getElementById("equipment-locator-y");
const locatorWidthInput = document.getElementById("equipment-locator-width");
const locatorHeightInput = document.getElementById("equipment-locator-height");
const {
  PROFILE_VIEW_KEY,
  agenticRunTerminalBadgeView,
  candidateSelectionView,
  confirmCandidateSelection,
  equipmentProfileView,
  selectedCandidatesFirst,
  skillIdFromRecordingName,
} = window.atrWindowsEquipmentSelection;
let latestProofPackagePath = "";
let selectedBridgeUrl = "";
let latestUtmReadiness = {};
let latestUtmEvidenceAudit = {};
let latestUtmLiveValidation = {};
let latestRequestAudit = {};
let latestProofVerification = {};
let latestCompletionAudit = {};
let latestVisionProofDraft = {};
let selectedEquipmentProfileId = new URLSearchParams(window.location.search).get("profile_id")
  || document.body.dataset.equipmentProfile || "utm_windows_v1";
function profileJobKey(key) {
  // Preserve legacy UTM job restoration; new devices cannot inherit its job IDs.
  return selectedEquipmentProfileId === "utm_windows_v1" ? key : `${key}.${selectedEquipmentProfileId}`;
}
let equipmentRuntime = { execution: null, projection: null };
let selectedBridgeId = "";
let selectedRecordingId = "";
let workerRecordings = [];
let recordingListLoading = false;
let selectedEquipmentSkill = null;
let activeSkillAuthoringJobId = window.localStorage.getItem(profileJobKey("atr.equipment.skillAuthoringJobId")) || "";
let skillAuthoringPollTimer = null;
let finalizedSkillAuthoringJobId = "";
let skillStoryboardJobId = window.localStorage.getItem(profileJobKey("atr.equipment.lastSkillAuthoringJobId")) || "";
let skillStoryboardCursor = 0;
let skillStoryboardNextCursor = null;
let activeSkillDeploymentJobId = window.localStorage.getItem(profileJobKey("atr.equipment.skillDeploymentJobId")) || "";
let skillDeploymentPollTimer = null;
let finalizedSkillDeploymentJobId = "";
let equipmentSkillFlow = null;
let equipmentSkillFlowCatalog = [];
let equipmentSkillFlowExecution = {};
let equipmentVisionTasks = [];
let equipmentSkillFlowReadiness = {};
let equipmentBranchModules = [];
let equipmentBranchTargets = {};
let equipmentFlowDigest = "";
let equipmentBranchDraft = null;
let equipmentBranchDraftDigest = "";
let agenticLiveRunActive = false;
let equipmentRunnerAvailable = false;
let agenticLiveResetRequested = false;

const EQUIPMENT_PROGRESS_ORDER = ["recording", "transfer", "annotation", "skill", "preflight", "execute", "verify", "handoff"];
const RECORDING_LIST_REFRESH_MS = 5000;
const SKILL_AUTHORING_POLL_MS = 750;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[character]);
}

function equipmentFlowAvailability(flow, readiness) {
  const blocks = Array.isArray(flow?.blocks) ? flow.blocks : [];
  const rows = Array.isArray(readiness?.blocks) ? readiness.blocks : [];
  const matched = blocks.length > 0 && rows.length === blocks.length &&
    blocks.every((block, i) => rows[i]?.block_id === block.id);
  if (!matched) return { ready: false, label: "Readiness unavailable", rows: [], detail: "Refresh the registered Skill Flow to check its steps." };
  const count = rows.filter(row => row.ready === true).length;
  const ready = readiness.ready === true && count === blocks.length && flow.enabled === true;
  const status = flow.enabled !== true ? "Flow disabled" : ready ? "Flow ready" : "Flow blocked";
  const label = `${status} · ${count}/${blocks.length} steps ready`;
  const first = rows.findIndex(row => row.ready !== true);
  const detail = first < 0 ? label :
    `${label}. Step ${first + 1} · ${rows[first].task || blocks[first].label || blocks[first].id} · ${rows[first].reason || "Unavailable"}`;
  return {ready, label, rows, detail};
}

function syncAgenticRunButton() {
  if (!btnAgenticRun) return;
  const flow = equipmentFlowAvailability(equipmentSkillFlow, equipmentSkillFlowReadiness);
  btnAgenticRun.disabled = agenticLiveRunActive || !equipmentRunnerAvailable || !flow.ready;
  btnAgenticRun.title = agenticLiveRunActive ? "Run in progress"
    : !equipmentRunnerAvailable ? "Runner not confirmed"
    : !flow.ready ? flow.detail : "Check the profile before confirming live execution";
}

function renderEquipmentSkillFlow() {
  syncAgenticRunButton();
  if (!equipmentSkillFlow) return;
  const qmTrial = document.getElementById("qm100t-trial-settings");
  if (qmTrial) qmTrial.hidden = selectedEquipmentModule !== "qm100t";
  const blocks = Array.isArray(equipmentSkillFlow.blocks) ? equipmentSkillFlow.blocks : [];
  const transitions = Array.isArray(equipmentSkillFlowExecution.transitions) ? equipmentSkillFlowExecution.transitions : [];
  const transitionByNode = new Map(transitions.map((item) => [String(item.node_id || ""), item]));
  const visionTaskById = new Map(equipmentVisionTasks.map((item) => [String(item.task_id || ""), item]));
  const completed = new Set(transitions.filter(item => item.outcome !== "skipped" && item.success !== false).map((item) => String(item.node_id || "")));
  const activeNode = String(equipmentSkillFlowExecution.active_node || "");
  const availability = equipmentFlowAvailability(equipmentSkillFlow, equipmentSkillFlowReadiness);
  if (equipmentSkillFlowProgress) {
    const progressNodes = [`<span class="equipment-flow-node ${blocks.length ? "done" : ""}"><strong>High</strong><small>Supervisor</small></span>`];
    blocks.forEach((block, index) => {
      const skillNode = `${block.id}.skill`;
      const visionNode = `${block.id}.vision`;
      const row = availability.rows[index];
      const detail = row && row.ready !== true ? row.reason || "Step unavailable" : "Middle · Agentic Task";
      progressNodes.push(`<span class="equipment-flow-node ${completed.has(skillNode) ? "done" : ""} ${activeNode === skillNode ? "active" : ""}"><strong>${escapeHtml(block.agentic?.task || block.label || block.id)}</strong><small>${escapeHtml(detail)}</small></span>`);
      if (block.vision?.enabled) {
        const transition = transitionByNode.get(visionNode) || {};
        const taskId = String(transition.vision_task_id || block.vision?.task_id || "");
        const catalogTask = visionTaskById.get(taskId) || {};
        const taskLabel = String(transition.vision_task_label || transition.task_label || catalogTask.label || taskId || "Unbound Vision Task");
        progressNodes.push(`<span class="equipment-flow-node vision ${completed.has(visionNode) ? "done" : ""} ${activeNode === visionNode ? "active" : ""}"><strong>${escapeHtml(taskLabel)}</strong><small>Middle · ${escapeHtml(transition.outcome || "Vision Gate")}</small></span>`);
      }
    });
    equipmentSkillFlowProgress.innerHTML = `<div class="equipment-flow-node-row">${progressNodes.join("")}</div>`
      + window.ATREquipmentBranchModules.renderProgress(equipmentSkillFlow, equipmentBranchModules, equipmentSkillFlowExecution);
  }
  if (equipmentFlowReadiness) {
    equipmentFlowReadiness.textContent = availability.label;
    equipmentFlowReadiness.title = availability.detail;
    equipmentFlowReadiness.className = `badge ${availability.ready ? "ready" : "idle"}`;
  }
  if (selectedEquipmentModule === "qm100t") updateProofDashboard();
}

async function loadEquipmentSkillFlow() {
  const payload = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/skill-flow`);
  equipmentBranchModules = payload.branch_modules || payload.branch_conditions || [];
  equipmentBranchTargets = payload.branch_targets || {};
  equipmentFlowDigest = payload.flow_digest;
  equipmentBranchDraft = null;
  equipmentSkillFlow = payload.flow || window.ATREquipmentSkillFlow.empty(selectedEquipmentProfileId);
  equipmentSkillFlowCatalog = Array.isArray(payload.skills) ? payload.skills : [];
  equipmentVisionTasks = Array.isArray(payload.vision_tasks) ? payload.vision_tasks : [];
  equipmentSkillFlowReadiness = payload.readiness && typeof payload.readiness === "object" ? payload.readiness : {};
  equipmentSkillFlowExecution = agenticLiveResetRequested
    ? {}
    : payload.execution && typeof payload.execution === "object"
      ? payload.execution
      : {};
  renderEquipmentSkillFlow();
  if (document.getElementById("equipment-branch-builder")?.open) renderEquipmentBranchBuilder(true);
  return payload;
}

async function refreshEquipmentSkillFlowRuntime() {
  const payload = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/skill-flow`);
  equipmentBranchModules = payload.branch_modules || payload.branch_conditions || [];
  equipmentBranchTargets = payload.branch_targets || {};
  equipmentFlowDigest = payload.flow_digest;
  equipmentSkillFlowCatalog = Array.isArray(payload.skills) ? payload.skills : equipmentSkillFlowCatalog;
  equipmentVisionTasks = Array.isArray(payload.vision_tasks) ? payload.vision_tasks : equipmentVisionTasks;
  equipmentSkillFlowReadiness = payload.readiness && typeof payload.readiness === "object" ? payload.readiness : {};
  equipmentSkillFlowExecution = agenticLiveResetRequested
    ? {}
    : payload.execution && typeof payload.execution === "object"
      ? payload.execution
      : {};
  equipmentSkillFlow = payload.flow;
  renderEquipmentSkillFlow();
  if (agenticLiveRunActive) {
    const transitions = Array.isArray(equipmentSkillFlowExecution.transitions) ? equipmentSkillFlowExecution.transitions : [];
    const completed = transitions.filter((item) => item?.phase === "skill" && item?.success === true).length;
    const total = Array.isArray(equipmentSkillFlow?.blocks) ? equipmentSkillFlow.blocks.length : 0;
    setAgenticLiveRunStatus("running", `${completed}/${total}`);
  }
  return payload;
}

function setAgenticLiveRunStatus(state, detail = "") {
  const normalized = ["running", "completed", "blocked", "cancelled", "stopped"].includes(state) ? state : "idle";
  if (agenticRunStatus) {
    agenticRunStatus.textContent = detail ? `${normalized} · ${detail}` : normalized;
    agenticRunStatus.className = `badge ${normalized === "completed" ? "ready" : normalized === "running" ? "running" : normalized === "blocked" ? "warning" : "idle"}`;
  }
}

const equipmentBranchBuilder = document.getElementById("equipment-branch-builder");
const equipmentBranchSlots = document.getElementById("equipment-branch-builder-slots");
const equipmentBranchStatus = document.getElementById("equipment-branch-builder-status");

function renderEquipmentBranchBuilder(reload = false) {
  if (!equipmentSkillFlow || !equipmentBranchSlots) return;
  if (reload || !equipmentBranchDraft || equipmentBranchDraft.profile_id !== selectedEquipmentProfileId) {
    equipmentBranchDraft = structuredClone(equipmentSkillFlow);
    equipmentBranchDraftDigest = equipmentFlowDigest;
    equipmentBranchStatus.textContent = "Changes apply to the next trial.";
  }
  equipmentBranchSlots.innerHTML = window.ATREquipmentBranchModules.renderEditor(
    equipmentBranchDraft, equipmentBranchModules, equipmentBranchTargets);
}
equipmentBranchBuilder?.addEventListener("toggle", () => {
  if (equipmentBranchBuilder.open) renderEquipmentBranchBuilder();
});
equipmentSkillFlowProgress?.addEventListener("click", event => {
  const button = event.target.closest("[data-open-branch-builder]");
  if (!button || !equipmentBranchBuilder) return;
  equipmentBranchBuilder.open = true;
  renderEquipmentBranchBuilder();
  const source = [...equipmentBranchSlots.querySelectorAll("[data-block-id]")]
    .find(item => item.dataset.blockId === button.dataset.openBranchBuilder);
  (source || equipmentBranchBuilder).scrollIntoView({block: "nearest", behavior: "smooth"});
});
equipmentBranchSlots?.addEventListener("click", event => {
  const source = event.target.closest("[data-block-id]");
  if (!source || !equipmentBranchDraft) return;
  const block = equipmentBranchDraft.blocks.find(b => b.id === source.dataset.blockId);
  if (event.target.closest("[data-add-branch]")) {
    const module = window.ATREquipmentBranchModules.nextModule(block, equipmentBranchModules);
    const target = module?.targets?.[block.id]?.[0] || equipmentBranchTargets[block.id]?.[0]?.target;
    if (!module || !target) return;
    equipmentBranchDraft = window.ATREquipmentSkillFlow.addBranch(equipmentBranchDraft, block.id, module.condition, target);
  } else {
    const remove = event.target.closest("[data-remove-branch]");
    if (!remove) return;
    equipmentBranchDraft = window.ATREquipmentSkillFlow.removeBranch(equipmentBranchDraft, block.id, Number(remove.dataset.removeBranch));
  }
  renderEquipmentBranchBuilder();
  equipmentBranchStatus.textContent = "Unsaved branch changes.";
});
equipmentBranchSlots?.addEventListener("change", event => {
  const source = event.target.closest("[data-block-id]");
  const row = event.target.closest("[data-branch-index]");
  if (!source || !row || !event.target.dataset.branchField || !equipmentBranchDraft) return;
  equipmentBranchDraft = window.ATREquipmentSkillFlow.updateBranch(equipmentBranchDraft,
    source.dataset.blockId, Number(row.dataset.branchIndex), event.target.dataset.branchField,
    event.target.type === "checkbox" ? event.target.checked : event.target.value);
  renderEquipmentBranchBuilder();
  equipmentBranchStatus.textContent = "Unsaved branch changes.";
});
document.getElementById("equipment-branch-builder-discard")?.addEventListener("click", async () => {
  await refreshEquipmentSkillFlowRuntime();
  renderEquipmentBranchBuilder(true);
});
document.getElementById("equipment-branch-builder-save")?.addEventListener("click", async event => {
  if (!equipmentBranchDraft) return;
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const profile = equipmentBranchDraft.profile_id;
    await apiJson(`/api/equipment/profiles/${encodeURIComponent(profile)}/skill-flow`, {
      method: "PUT", body: JSON.stringify({flow: equipmentBranchDraft, expected_flow_digest: equipmentBranchDraftDigest}),
    });
    if (profile !== selectedEquipmentProfileId) return;
    await refreshEquipmentSkillFlowRuntime();
    renderEquipmentBranchBuilder(true);
    equipmentBranchStatus.textContent = "Branches saved. Ready for the next trial.";
  } catch (error) {
    equipmentBranchStatus.textContent = `Save blocked: ${error.message}`;
  } finally { button.disabled = false; }
});

const equipmentAgenticBridgeApis = new Map();

async function refreshAgenticRunCapability() {
  if (!btnAgenticRun) return false;
  const profileId = selectedEquipmentProfileId;
  try {
    const capability = await apiJson(`/api/equipment/profiles/${encodeURIComponent(profileId)}/agentic-run`);
    equipmentAgenticBridgeApis.set(profileId, capability.bridge_api || "");
    if (profileId !== selectedEquipmentProfileId) return false;
    equipmentRunnerAvailable = capability.available === true;
    syncAgenticRunButton();
    if (!equipmentRunnerAvailable) setAgenticLiveRunStatus("blocked", "backend unavailable");
    return equipmentRunnerAvailable;
  } catch (_error) {
    if (profileId !== selectedEquipmentProfileId) return false;
    equipmentRunnerAvailable = false;
    syncAgenticRunButton();
    setAgenticLiveRunStatus("blocked", "runner unavailable · reload to retry");
    return false;
  }
}

function equipmentProgressStage(execution, projection) {
  const metadata = execution && typeof execution.metadata === "object" ? execution.metadata : {};
  const agentic = String(metadata.agentic_progress || "").toUpperCase();
  const lifecycle = String((projection && projection.lifecycle) || (execution && execution.lifecycle) || "").toUpperCase();
  if (agentic === "TRANSFERRING") return "transfer";
  if (agentic === "BUILDING_SKILL") return "skill";
  if (agentic === "ANNOTATING") return "annotation";
  if (["VALIDATING", "DEPLOYING", "READY"].includes(agentic)) return "skill";
  if (lifecycle === "RESOLVING") return "preflight";
  if (lifecycle === "PREFLIGHT") return "preflight";
  if (["EXECUTING", "RECOVERING"].includes(lifecycle)) return "execute";
  if (lifecycle === "VERIFYING") return "verify";
  if (lifecycle === "COMPLETED") return "handoff";
  return "recording";
}

function computerUseProgressView(execution) {
  const metadata = execution && typeof execution.metadata === "object" ? execution.metadata : {};
  const skillExecution = metadata.skill_execution && typeof metadata.skill_execution === "object" ? metadata.skill_execution : {};
  const progress = skillExecution.computer_use && typeof skillExecution.computer_use === "object" ? skillExecution.computer_use : {};
  const raw = execution && typeof execution.raw_result === "object" ? execution.raw_result : {};
  const final = raw.computer_use && typeof raw.computer_use === "object" ? raw.computer_use : {};
  const artifacts = Array.isArray(raw.output_artifacts) ? raw.output_artifacts : [];
  const turn = Number(progress.turn ?? final.turns ?? 0);
  const action = String(progress.kind || final.status || "");
  const observationId = String(progress.observation_id || "");
  const evidenceRef = String(raw.request_log_ref || final.request_log_ref || "");
  const publicArtifacts = artifacts.slice(0, 12).filter((item) => item && typeof item === "object").map((item) => ({
    kind: String(item.kind || "evidence"),
    localPath: String(item.local_path || ""),
    sha256: String(item.sha256 || ""),
  }));
  return {
    visible: Boolean(turn || action || observationId || evidenceRef || publicArtifacts.length),
    turn,
    action,
    observationId,
    evidenceRef,
    artifacts: publicArtifacts,
  };
}

function renderComputerUseProgress(output, view) {
  if (!output) return;
  output.hidden = !view.visible;
  if (!view.visible) {
    output.textContent = "No computer-use progress.";
    return;
  }
  const artifactRefs = view.artifacts.map((item) => `${item.kind}:${item.localPath || item.sha256 || "recorded"}`);
  output.textContent = [
    `Step ${view.turn || "-"}`,
    `observation ${view.observationId || "pending"}`,
    `action ${view.action || "pending"}`,
    `evidence ${view.evidenceRef || artifactRefs.join(", ") || "pending"}`,
  ].join(" → ");
}

function renderEquipmentAgenticProgress(execution, projection) {
  if (!agenticProgressStages) return;
  const activeStage = equipmentProgressStage(execution, projection);
  const activeIndex = EQUIPMENT_PROGRESS_ORDER.indexOf(activeStage);
  const terminal = ["COMPLETED", "BLOCKED", "ABORTED", "ESCALATED", "EFFECT_UNKNOWN"].includes(
    String((projection && projection.lifecycle) || "").toUpperCase()
  );
  agenticProgressStages.querySelectorAll("[data-equipment-stage]").forEach((card) => {
    const stage = card.getAttribute("data-equipment-stage") || "";
    const index = EQUIPMENT_PROGRESS_ORDER.indexOf(stage);
    card.classList.remove("done", "active", "blocked");
    if (index < activeIndex || (terminal && index === activeIndex && projection && projection.lifecycle === "COMPLETED")) card.classList.add("done");
    else if (index === activeIndex) card.classList.add(terminal && projection && projection.lifecycle !== "COMPLETED" ? "blocked" : "active");
  });
}

function renderEquipmentRuntimeOverview(payload) {
  const execution = payload && payload.execution && typeof payload.execution === "object" ? payload.execution : null;
  const projection = payload && payload.projection && typeof payload.projection === "object" ? payload.projection : null;
  if (runtimeExecutionId) runtimeExecutionId.textContent = projection ? projection.execution_id : "No active execution";
  if (profileRuntimeStatus) {
    profileRuntimeStatus.textContent = projection
      ? `${projection.lifecycle || "unknown"} · ${projection.status || "unknown"} · ${projection.mode || "-"}`
      : "No canonical Equipment execution yet.";
  }
  if (runtimeReference) {
    const ref = projection && projection.execution_ref && typeof projection.execution_ref === "object" ? projection.execution_ref : {};
    const worker = projection && projection.worker && typeof projection.worker === "object" ? projection.worker : {};
    runtimeReference.textContent = projection
      ? `profile=${projection.profile_id || "-"} · ${ref.type || "execution"}=${ref.skill_id || ref.program_id || "-"}${ref.version ? `@${ref.version}` : ""} · worker=${worker.worker_id || "-"}`
      : "Profile, Skill/program, worker, and mode are resolved at stage entry.";
  }
  if (runtimeEvidenceCount) runtimeEvidenceCount.textContent = `${Number((projection && projection.evidence_count) || 0)} evidence item(s)`;
  if (recoveryStatus) {
    const failureCode = String((projection && projection.failure_code) || "");
    recoveryStatus.textContent = failureCode
      ? `${failureCode} · bounded recovery or operator action required`
      : "Normal execution is deterministic. The selected Live GUI model is reserved for exception recovery.";
  }
  renderComputerUseProgress(computerUseProgressOutput, computerUseProgressView(execution));
  renderEquipmentAgenticProgress(execution, projection);
}

async function refreshEquipmentRuntime() {
  equipmentRuntime = await apiJson("/api/equipment/runtime/current");
  renderEquipmentRuntimeOverview(equipmentRuntime);
  return equipmentRuntime;
}

function skillIdentity(manifest) {
  return `${String(manifest.skill_id || "")}@${String(manifest.version || "")}`;
}

function renderEquipmentSkills(payload) {
  const skills = (Array.isArray(payload && payload.skills) ? payload.skills : [])
    .filter((skill) => skill.target_profile === selectedEquipmentProfileId);
  if (!skillList) return;
  skillList.innerHTML = "";
  if (!skills.length) {
    skillList.textContent = "No Equipment Skills registered.";
    selectedEquipmentSkill = null;
    if (btnSkillWorkflowEditor) btnSkillWorkflowEditor.disabled = true;
    if (selectedSkillEl) selectedSkillEl.textContent = "Select an exact Skill version.";
    return;
  }
  skills.forEach((manifest) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `equipment-skill-row${selectedEquipmentSkill && skillIdentity(selectedEquipmentSkill) === skillIdentity(manifest) ? " selected" : ""}`;
    const title = document.createElement("strong");
    title.textContent = manifest.name || manifest.skill_id || "Unnamed Skill";
    const meta = document.createElement("span");
    meta.textContent = `${skillIdentity(manifest)} · ${manifest.target_profile || "generic"} · ${manifest.lifecycle || "draft"}`;
    button.append(title, meta);
    button.addEventListener("click", () => {
      selectedEquipmentSkill = manifest;
      renderEquipmentSkills({ skills });
      if (selectedSkillEl) selectedSkillEl.textContent = `${skillIdentity(manifest)} · ${manifest.lifecycle || "draft"} · ${manifest.enabled === false ? "disabled" : "enabled"}`;
      if (skillIdInput) skillIdInput.value = String(manifest.skill_id || "");
      if (skillVersionInput) skillVersionInput.value = String(manifest.version || "1.0.0");
      if (skillStatus) skillStatus.textContent = "Exact Skill version selected.";
      if (btnSkillWorkflowEditor) btnSkillWorkflowEditor.disabled = false;
      refreshComputerUseReadiness().catch((error) => {
        renderComputerUseReadiness({ready: false, blockers: [{message: error.message}]});
      });
    });
    skillList.appendChild(button);
  });
}

async function refreshEquipmentSkills() {
  const data = await apiJson("/api/equipment/skills");
  renderEquipmentSkills(data);
  equipmentSkillFlowCatalog = Array.isArray(data.skills) ? data.skills : equipmentSkillFlowCatalog;
  renderEquipmentSkillFlow();
  return data;
}

function renderWorkerRecordings(items) {
  workerRecordings = Array.isArray(items) ? items : [];
  if (!workerRecordingsEl) return;
  if (!workerRecordings.length) {
    selectedRecordingId = "";
    if (btnImportRecording) btnImportRecording.disabled = true;
    workerRecordingsEl.textContent = "No recordings.";
    return;
  }
  if (selectedRecordingId && !workerRecordings.some((recording) => String(recording.recording_id || "") === selectedRecordingId)) {
    selectedRecordingId = "";
  }
  if (btnImportRecording) btnImportRecording.disabled = !selectedRecordingId || Boolean(activeSkillAuthoringJobId);
  workerRecordingsEl.innerHTML = "";
  workerRecordings.forEach((recording) => {
    const recordingId = String(recording.recording_id || "");
    const events = Number(recording.event_count || 0);
    const duration = Number(recording.duration_ms || 0) / 1000;
    const button = document.createElement("button");
    button.type = "button";
    button.className = `equipment-skill-row equipment-skill-item${selectedRecordingId === recordingId ? " selected" : ""}`;
    button.setAttribute("aria-pressed", selectedRecordingId === recordingId ? "true" : "false");
    button.title = recordingId;
    button.innerHTML = `<strong>${escapeHtml(recording.name || recordingId)}</strong><span>${escapeHtml(recording.status || "recorded")} · ${events} events · ${duration.toFixed(1)}s</span>`;
    button.addEventListener("click", () => {
      selectedRecordingId = recordingId;
      if (skillWorkerIdInput) skillWorkerIdInput.value = selectedBridgeId;
      if (skillIdInput) skillIdInput.value = skillIdFromRecordingName(recording.name, recordingId);
      renderWorkerRecordings(workerRecordings);
      if (recordingStatus) recordingStatus.textContent = "";
    });
    workerRecordingsEl.appendChild(button);
  });
}

async function refreshWorkerRecordings(options = {}) {
  const silent = options && options.silent === true;
  const bridgeId = String(selectedBridgeId || "").trim();
  if (!bridgeId) {
    renderWorkerRecordings([]);
    if (!silent && recordingStatus) recordingStatus.textContent = "Connect a device to load recordings.";
    return { ok: false, status: "worker_required" };
  }
  if (recordingListLoading) return { ok: false, status: "refresh_in_progress" };
  recordingListLoading = true;
  if (!silent) setBusy(btnRefreshRecordings, true);
  try {
    const data = await apiJson(`/api/equipment/workers/${encodeURIComponent(bridgeId)}/recordings`);
    renderWorkerRecordings(data.recordings || []);
    if (!silent && recordingStatus) recordingStatus.textContent = "";
    return data;
  } catch (err) {
    if (!silent) {
      renderWorkerRecordings([]);
      if (recordingStatus) recordingStatus.textContent = `Recording list failed: ${err.message}`;
    }
    throw err;
  } finally {
    recordingListLoading = false;
    if (!silent) setBusy(btnRefreshRecordings, false);
  }
}

function selectedSkillPath(suffix) {
  if (!selectedEquipmentSkill) throw new Error("Select an exact Skill version first.");
  const skillId = encodeURIComponent(String(selectedEquipmentSkill.skill_id || ""));
  const version = encodeURIComponent(String(selectedEquipmentSkill.version || ""));
  return `/api/equipment/skills/${skillId}/${version}/${suffix}`;
}

function openSelectedSkillWorkflowEditor() {
  if (!selectedEquipmentSkill) throw new Error("Select an exact Skill version first.");
  const skillId = String(selectedEquipmentSkill.skill_id || "");
  const version = String(selectedEquipmentSkill.version || "");
  const worker = String(skillWorkerIdInput && skillWorkerIdInput.value || selectedBridgeId || "").trim();
  const url = `/equipment/skills/${encodeURIComponent(skillId)}/${encodeURIComponent(version)}/workflow-editor?worker=${encodeURIComponent(worker)}&profile_id=${encodeURIComponent(selectedEquipmentProfileId)}`;
  window.open(url, `atr-skill-${skillId}-${version}`, "popup=yes,width=1440,height=920,resizable=yes,scrollbars=yes");
}

async function importEquipmentRecording() {
  const recordingId = String(selectedRecordingId || "").trim();
  const skillId = String(skillIdInput && skillIdInput.value || "").trim();
  const version = String(skillVersionInput && skillVersionInput.value || "1.0.0").trim();
  const bridgeId = String(skillWorkerIdInput && skillWorkerIdInput.value || selectedBridgeId).trim();
  if (!recordingId || !skillId || !version || !bridgeId) {
    throw new Error("Select a recording and provide Skill ID, version, and Worker.");
  }
  setBusy(btnImportRecording, true);
  try {
    const data = await apiJson(`/api/equipment/recordings/${encodeURIComponent(recordingId)}/import-skill/start`, {
      method: "POST",
      body: JSON.stringify({ skill_id: skillId, version, target_profile: selectedEquipmentProfileId, bridge_id: bridgeId }),
    });
    activeSkillAuthoringJobId = String(data.job && data.job.job_id || "");
    if (!activeSkillAuthoringJobId) throw new Error("Skill authoring start did not return a job ID.");
    window.localStorage.setItem(profileJobKey("atr.equipment.skillAuthoringJobId"), activeSkillAuthoringJobId);
    window.localStorage.setItem(profileJobKey("atr.equipment.lastSkillAuthoringJobId"), activeSkillAuthoringJobId);
    skillStoryboardJobId = activeSkillAuthoringJobId;
    skillStoryboardCursor = 0;
    if (skillStoryboardPreview) skillStoryboardPreview.hidden = true;
    renderSkillAuthoringJob(data.job);
    scheduleSkillAuthoringPoll();
  } catch (err) {
    setBusy(btnImportRecording, false);
    throw err;
  }
}

function renderSkillStoryboardPage(payload) {
  const items = Array.isArray(payload && payload.items) ? payload.items : [];
  const item = items[0] || null;
  const total = Number(payload && payload.total_count || 0);
  skillStoryboardCursor = Number(payload && payload.cursor || 0);
  skillStoryboardNextCursor = payload && payload.next_cursor !== null ? Number(payload.next_cursor) : null;
  if (skillStoryboardPreview) skillStoryboardPreview.hidden = !item;
  if (skillStoryboardImage) {
    skillStoryboardImage.src = item ? `data:${item.media_type || "image/jpeg"};base64,${item.data_base64}` : "";
  }
  if (skillStoryboardMeta) {
    skillStoryboardMeta.textContent = item ? `${item.name} · ${skillStoryboardCursor + 1}/${total}` : "No timeline storyboard.";
  }
  if (btnSkillStoryboardPrevious) btnSkillStoryboardPrevious.disabled = !item || skillStoryboardCursor <= 0;
  if (btnSkillStoryboardNext) btnSkillStoryboardNext.disabled = !item || skillStoryboardNextCursor === null;
}

async function loadSkillStoryboardPage(jobId = skillStoryboardJobId, cursor = 0) {
  const normalizedJobId = String(jobId || "").trim();
  if (!normalizedJobId) return null;
  const data = await apiJson(`/api/equipment/skill-authoring/jobs/${encodeURIComponent(normalizedJobId)}/storyboards?cursor=${Math.max(0, Number(cursor || 0))}&limit=1`);
  skillStoryboardJobId = normalizedJobId;
  renderSkillStoryboardPage(data);
  return data;
}

function skillAuthoringIsActive(job) {
  return ["QUEUED", "RUNNING", "STOPPING"].includes(String(job && job.status || "").toUpperCase());
}

function skillAuthoringReviewSummary(job) {
  const result = job.result || {};
  const annotations = result.annotations || {};
  const snapshot = annotations.model_snapshot || result.model_snapshot || {};
  const pending = (annotations.steps || []).filter((step) => step.review_required).length;
  const reviewRequired = pending > 0 || annotations.status === "review_required" || result.manifest?.lifecycle === "review_required";
  const reviewed = !reviewRequired && annotations.status === "reviewed";
  const selected = snapshot.timeline_selected_frame_count;
  const source = snapshot.timeline_source_frame_count ?? snapshot.source_frame_count;
  const complete = snapshot.timeline_event_coverage_complete ?? snapshot.event_coverage_complete;
  const omitted = snapshot.timeline_omitted_event_numbers || snapshot.omitted_event_numbers || [];
  const details = [];
  if (Number.isFinite(selected) && Number.isFinite(source)) details.push(`Sampled ${selected} / ${source} source frames`);
  if (complete === true) details.push("Event evidence coverage complete");
  if (complete === false) details.push(`Event evidence coverage incomplete${omitted.length ? `; omitted events: ${omitted.join(", ")}` : ""}`);
  if (reviewRequired) details.push(`${pending || "Some"} step(s) require human review in the Workflow Editor`);
  return { reviewRequired, reviewed, details };
}

function renderSkillAuthoringJob(job) {
  const payload = job && typeof job === "object" ? job : {};
  const status = String(payload.status || "IDLE").toUpperCase();
  const stage = String(payload.stage || "IDLE").replaceAll("_", " ");
  const progress = Math.max(0, Math.min(100, Number(payload.progress || 0)));
  const review = skillAuthoringReviewSummary(payload);
  if (skillAuthoringProgress) skillAuthoringProgress.dataset.status = status;
  if (skillAuthoringProgressBar) {
    skillAuthoringProgressBar.value = progress;
    skillAuthoringProgressBar.textContent = `${progress}%`;
  }
  if (skillAuthoringStatus) {
    skillAuthoringStatus.textContent = status === "COMPLETED" && review.reviewRequired ? "COMPLETED · REVIEW REQUIRED" : status === "RUNNING" ? `Working · ${stage}` : `${status} · ${stage}`;
  }
  if (skillAuthoringDetail) {
    const detail = status === "COMPLETED" ? "Draft ready. Review in Workflow Editor." : String(payload.status_text || payload.error || "");
    skillAuthoringDetail.textContent = [detail, ...review.details].filter(Boolean).join(" · ");
  }
  if (btnStopSkillAuthoring) btnStopSkillAuthoring.disabled = !skillAuthoringIsActive(payload) || status === "STOPPING";
  if (skillAuthoringIsActive(payload)) {
    setBusy(btnImportRecording, true);
    return;
  }
  setBusy(btnImportRecording, false);
  if (btnImportRecording) btnImportRecording.disabled = !selectedRecordingId;
}

function scheduleSkillAuthoringPoll(delay = SKILL_AUTHORING_POLL_MS) {
  if (skillAuthoringPollTimer) window.clearTimeout(skillAuthoringPollTimer);
  if (!activeSkillAuthoringJobId) return;
  skillAuthoringPollTimer = window.setTimeout(() => {
    pollSkillAuthoringJob().catch((err) => {
      if (skillAuthoringDetail) skillAuthoringDetail.textContent = `Progress update failed: ${err.message}`;
      scheduleSkillAuthoringPoll(1500);
    });
  }, delay);
}

async function pollSkillAuthoringJob() {
  if (!activeSkillAuthoringJobId) return null;
  const jobId = activeSkillAuthoringJobId;
  const data = await apiJson(`/api/equipment/skill-authoring/jobs/${encodeURIComponent(jobId)}`);
  const job = data.job || {};
  renderSkillAuthoringJob(job);
  if (skillAuthoringIsActive(job)) {
    scheduleSkillAuthoringPoll();
    return job;
  }
  activeSkillAuthoringJobId = "";
  window.localStorage.removeItem(profileJobKey("atr.equipment.skillAuthoringJobId"));
  if (String(job.status || "").toUpperCase() === "COMPLETED" && finalizedSkillAuthoringJobId !== jobId) {
    finalizedSkillAuthoringJobId = jobId;
    if (recordingStatus) {
      const review = skillAuthoringReviewSummary(job);
      recordingStatus.textContent = review.reviewed
        ? `Reviewed Skill ${job.skill_id}@${job.version} can proceed to compile validation.`
        : `Skill ${job.skill_id}@${job.version} draft created. Open Workflow Editor for semantic and locator review before compiling.`;
    }
    writeLog(job.result || data);
    await Promise.all([refreshEquipmentSkills(), refreshEquipmentRuntime()]);
  }
  if (["COMPLETED", "STOPPED"].includes(String(job.status || "").toUpperCase())) {
    await loadSkillStoryboardPage(jobId, 0).catch(() => renderSkillStoryboardPage({ items: [], total_count: 0 }));
  }
  return job;
}

async function restoreSkillStoryboard() {
  if (!skillStoryboardJobId) return null;
  return loadSkillStoryboardPage(skillStoryboardJobId, 0).catch(() => null);
}

async function restoreSkillAuthoringJob() {
  if (!activeSkillAuthoringJobId) return null;
  try {
    return await pollSkillAuthoringJob();
  } catch (err) {
    activeSkillAuthoringJobId = "";
    window.localStorage.removeItem(profileJobKey("atr.equipment.skillAuthoringJobId"));
    renderSkillAuthoringJob({ status: "FAILED", stage: "RESTORE", progress: 0, status_text: err.message });
    return null;
  }
}

async function stopSkillAuthoring() {
  if (!activeSkillAuthoringJobId) return;
  setBusy(btnStopSkillAuthoring, true);
  try {
    const data = await apiJson(`/api/equipment/skill-authoring/jobs/${encodeURIComponent(activeSkillAuthoringJobId)}/stop`, {
      method: "POST",
      body: "{}",
    });
    renderSkillAuthoringJob(data.job);
    scheduleSkillAuthoringPoll(100);
  } catch (err) {
    setBusy(btnStopSkillAuthoring, false);
    throw err;
  }
}

function skillDeploymentIsActive(job) {
  return ["QUEUED", "RUNNING", "STOPPING"].includes(String(job && job.status || "").toUpperCase());
}

function renderSkillDeploymentJob(job) {
  const payload = job && typeof job === "object" ? job : {};
  const status = String(payload.status || "IDLE").toUpperCase();
  const stage = String(payload.stage || "IDLE").replaceAll("_", " ");
  const progress = Math.max(0, Math.min(100, Number(payload.progress || 0)));
  if (skillDeploymentProgress) skillDeploymentProgress.dataset.status = status;
  if (skillDeploymentProgressBar) {
    skillDeploymentProgressBar.value = progress;
    skillDeploymentProgressBar.textContent = `${progress}%`;
  }
  if (skillDeploymentStatus) skillDeploymentStatus.textContent = `${status} · ${stage}`;
  if (skillDeploymentDetail) skillDeploymentDetail.textContent = String(payload.status_text || "Waiting for Skill deployment.");
  if (btnStopSkillDeployment) btnStopSkillDeployment.disabled = !skillDeploymentIsActive(payload) || status === "STOPPING";
  setBusy(btnSkillDeploy, skillDeploymentIsActive(payload));
}

function scheduleSkillDeploymentPoll(delay = SKILL_AUTHORING_POLL_MS) {
  if (skillDeploymentPollTimer) window.clearTimeout(skillDeploymentPollTimer);
  if (!activeSkillDeploymentJobId) return;
  skillDeploymentPollTimer = window.setTimeout(() => {
    pollSkillDeploymentJob().catch((err) => {
      if (skillDeploymentDetail) skillDeploymentDetail.textContent = `Progress update failed: ${err.message}`;
      scheduleSkillDeploymentPoll(1500);
    });
  }, delay);
}

async function pollSkillDeploymentJob() {
  if (!activeSkillDeploymentJobId) return null;
  const jobId = activeSkillDeploymentJobId;
  const data = await apiJson(`/api/equipment/skill-deployment/jobs/${encodeURIComponent(jobId)}`);
  const job = data.job || {};
  renderSkillDeploymentJob(job);
  if (skillDeploymentIsActive(job)) {
    scheduleSkillDeploymentPoll();
    return job;
  }
  activeSkillDeploymentJobId = "";
  window.localStorage.removeItem(profileJobKey("atr.equipment.skillDeploymentJobId"));
  if (String(job.status || "").toUpperCase() === "COMPLETED" && finalizedSkillDeploymentJobId !== jobId) {
    finalizedSkillDeploymentJobId = jobId;
    writeLog(job.result || data);
    await Promise.all([refreshEquipmentSkills(), refreshEquipmentRuntime()]);
  }
  return job;
}

async function restoreSkillDeploymentJob() {
  if (!activeSkillDeploymentJobId) return null;
  try {
    return await pollSkillDeploymentJob();
  } catch (err) {
    activeSkillDeploymentJobId = "";
    window.localStorage.removeItem(profileJobKey("atr.equipment.skillDeploymentJobId"));
    renderSkillDeploymentJob({ status: "FAILED", stage: "RESTORE", progress: 0, status_text: err.message });
    return null;
  }
}

async function startSkillDeployment() {
  if (!selectedEquipmentSkill) throw new Error("Select an exact Skill version first.");
  const bridgeId = String(skillWorkerIdInput && skillWorkerIdInput.value || selectedBridgeId).trim();
  if (!bridgeId) throw new Error("Select a Worker before deploying a Skill.");
  setBusy(btnSkillDeploy, true);
  try {
    const data = await apiJson(selectedSkillPath("deploy/start"), {
      method: "POST",
      body: JSON.stringify({ bridge_id: bridgeId }),
    });
    activeSkillDeploymentJobId = String(data.job && data.job.job_id || "");
    if (!activeSkillDeploymentJobId) throw new Error("Skill deployment start did not return a job ID.");
    window.localStorage.setItem(profileJobKey("atr.equipment.skillDeploymentJobId"), activeSkillDeploymentJobId);
    renderSkillDeploymentJob(data.job);
    scheduleSkillDeploymentPoll();
  } catch (err) {
    setBusy(btnSkillDeploy, false);
    throw err;
  }
}

async function stopSkillDeployment() {
  if (!activeSkillDeploymentJobId) return;
  setBusy(btnStopSkillDeployment, true);
  try {
    const data = await apiJson(`/api/equipment/skill-deployment/jobs/${encodeURIComponent(activeSkillDeploymentJobId)}/stop`, {
      method: "POST",
      body: "{}",
    });
    renderSkillDeploymentJob(data.job);
    scheduleSkillDeploymentPoll(100);
  } finally {
    setBusy(btnStopSkillDeployment, false);
  }
}

let profileSelectionRevision = null;
function renderEquipmentProfiles(payload) {
  const revision = payload?.selection_revision;
  if (!Number.isSafeInteger(revision) || revision < 0) throw new Error("Refresh the equipment list.");
  if (profileSelectionRevision !== null && revision < profileSelectionRevision) return;
  profileSelectionRevision = revision;
  const profiles = Array.isArray(payload && payload.profiles) ? payload.profiles : [];
  if (!profiles.some((profile) => profile.profile_id === selectedEquipmentProfileId)) {
    throw new Error("Selected equipment profile is unavailable. Select a registered profile.");
  }
  const appliedProfile = profiles.find(profile => profile.profile_id === payload.selected_profile_id);
  const appliedText = document.getElementById("equipment-profile-active");
  if (appliedText) {
    appliedText.textContent = payload.experiment_utm_off
      ? "UTM is off for experiments. Select a UTM in Live to use it."
      : (payload.selection_applied ? "Applied profile · " : "Default profile · ") +
        (appliedProfile?.label || payload.selected_profile_id);
  }
  const view = equipmentProfileView(payload, selectedEquipmentProfileId);
  selectedEquipmentModule = profiles.find(p => p.profile_id === selectedEquipmentProfileId).equipment_module || "";
  const qmTrial = document.getElementById("qm100t-trial-settings");
  if (qmTrial) qmTrial.hidden = selectedEquipmentModule !== "qm100t";
  if (currentProfileName) currentProfileName.textContent = view.label;
  // Remember the viewed workspace, never change the profile applied to experiments.
  try { localStorage.setItem(PROFILE_VIEW_KEY, view.profileId); } catch (_) { /* Storage may be disabled. */ }
  if (!profileItems) return;
  profileItems.innerHTML = profiles.map((profile) => {
    const selected = profile.profile_id === selectedEquipmentProfileId ? " selected" : "";
    return `<option value="${escapeHtml(profile.profile_id)}"${selected}>${escapeHtml(profile.label)}</option>`;
  }).join("") || '<option value="utm_windows_v1" selected>UTM</option>';
  profileItems.onchange = () => {
    openEquipmentProfile(profileItems.value);
  };
  if (btnDeleteProfile) {
    const builtIn = ["utm_windows_v1", "windows_desktop_v1"].includes(selectedEquipmentProfileId);
    const applied = payload.selected_profile_id === selectedEquipmentProfileId;
    btnDeleteProfile.disabled = builtIn || applied;
    btnDeleteProfile.title = builtIn ? "Built-in profiles cannot be deleted"
      : applied ? "Apply another profile before deleting this one" : "Delete this profile from the list";
  }
}

function openEquipmentProfile(profileId) {
  const url = new URL(window.location.href);
  url.searchParams.set("profile_id", profileId);
  window.location.assign(url.href);
}

async function createEquipmentProfile() {
  if (btnNewProfile && btnNewProfile.disabled) return;
  const label = profileNameInput ? profileNameInput.value.trim() : "";
  if (!label) {
    if (profileApplyStatus) profileApplyStatus.textContent = "Enter a profile name.";
    if (profileNameInput) profileNameInput.focus();
    return;
  }
  setBusy(btnNewProfile, true);
  if (profileApplyStatus) profileApplyStatus.textContent = "Creating profile…";
  try {
    const manufacturer = profileManufacturerInput.value.trim();
    const model = profileModelInput.value.trim();
    const body = {label};
    if (manufacturer) body.manufacturer = manufacturer;
    if (model) body.model = model;
    if (profileModuleInput?.value) body.equipment_module = profileModuleInput.value;
    const result = await apiJson("/api/equipment/profiles", {method: "POST", body: JSON.stringify(body)});
    openEquipmentProfile(result.profile.profile_id);
  } catch (err) {
    if (profileApplyStatus) profileApplyStatus.textContent = err.message;
    setBusy(btnNewProfile, false);
  }
}

async function applyEquipmentProfile() {
  if (btnApplyProfile?.disabled) return;
  const label = profileItems?.selectedOptions[0]?.textContent || selectedEquipmentProfileId;
  if (!selectedBridgeId || !Number.isSafeInteger(profileSelectionRevision)) {
    if (profileApplyStatus) profileApplyStatus.textContent = selectedBridgeId
      ? "Refresh the equipment list before applying." : "Pair and select a worker before applying.";
    return;
  }
  if (!window.confirm("Apply " + label + " with worker " + selectedBridgeId + "?")) return;
  const reviewed = {worker_id: selectedBridgeId, revision: profileSelectionRevision, confirmed: true};
  setBusy(btnApplyProfile, true);
  try {
    const applied = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/apply`, {
      method: "POST", body: JSON.stringify(reviewed),
    });
    // The write committed. A failed readback must not cause a second Apply.
    if (btnDeleteProfile) btnDeleteProfile.disabled = true;
    try {
      await Promise.all([refreshConfig({logResult: false}), loadEquipmentProfileState()]);
      if (profileApplyStatus) {
        profileApplyStatus.textContent = profileSelectionRevision !== (applied.selection_revision ?? reviewed.revision + 1)
          ? "The selection changed again. Review the current profile."
          : applied.experiment_utm_off ? "Profile saved. UTM remains off in Live." : "Profile applied.";
      }
    } catch (_) {
      if (profileApplyStatus) profileApplyStatus.textContent = "Profile applied. Reload to refresh the current selection.";
    }
  } catch (err) {
    if (err.status === 409) {
      // Refresh the operator's view only. A new selection requires a new decision.
      await Promise.allSettled([refreshConfig({logResult: false}), loadEquipmentProfileState()]);
    }
    if (profileApplyStatus) profileApplyStatus.textContent = err.message;
  } finally {
    setBusy(btnApplyProfile, false);
  }
}

async function deleteEquipmentProfile() {
  if (!btnDeleteProfile || btnDeleteProfile.disabled) return;
  const label = profileItems?.selectedOptions[0]?.textContent || selectedEquipmentProfileId;
  if (!window.confirm(`Delete profile "${label}"?\n\nIt will be removed from the profile list. Saved settings and past experiment data will be preserved.`)) return;
  setBusy(btnDeleteProfile, true);
  if (profileApplyStatus) profileApplyStatus.textContent = "Deleting profile…";
  try {
    const result = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}`, {
      method: "DELETE", body: JSON.stringify({confirmed: true}),
    });
    openEquipmentProfile(result.selected_profile_id);
  } catch (err) {
    if (profileApplyStatus) profileApplyStatus.textContent = err.message;
    setBusy(btnDeleteProfile, false);
  }
}

function renderComputerUseSettings(settings) {
  const value = settings && typeof settings === "object" ? settings : {};
  const limits = value.computer_use && typeof value.computer_use === "object" ? value.computer_use : {};
  if (computerUseModeInput) computerUseModeInput.value = value.execution_mode || "skill_flow";
  if (computerUseMaxTurnsInput) computerUseMaxTurnsInput.value = String(limits.max_turns ?? 64);
  if (computerUseRequestTimeoutInput) computerUseRequestTimeoutInput.value = String(limits.request_timeout_s ?? 120);
  if (computerUseFrameMaxAgeInput) computerUseFrameMaxAgeInput.value = String(limits.frame_max_age_s ?? 150);
}

function renderComputerUseReadiness(readiness) {
  if (!computerUseReadinessOutput) return;
  const value = readiness && typeof readiness === "object" ? readiness : {};
  const blockers = Array.isArray(value.blockers) ? value.blockers : [];
  const worker = value.worker && typeof value.worker === "object" ? value.worker : {};
  const endpoint = value.endpoint && typeof value.endpoint === "object" ? value.endpoint : {};
  const skill = value.skill && typeof value.skill === "object" ? value.skill : {};
  computerUseReadinessOutput.dataset.tone = value.ready ? "ok" : "error";
  computerUseReadinessOutput.textContent = value.ready
    ? `Ready · worker=${worker.worker_id || "selected"} · endpoint=${endpoint.model || "vision"} · policy=${skill.skill_id || "declared"}@${skill.version || "-"}`
    : `Unavailable · ${blockers.map((item) => String(item.message || item.code || "unknown blocker")).join(" · ") || "readiness is not available"}`;
}

async function refreshComputerUseReadiness() {
  const skill = selectedEquipmentSkill && typeof selectedEquipmentSkill === "object" ? selectedEquipmentSkill : {};
  const query = new URLSearchParams();
  if (skill.skill_id) query.set("skill_id", String(skill.skill_id));
  if (skill.version) query.set("version", String(skill.version));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const readiness = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/computer-use-readiness${suffix}`);
  renderComputerUseReadiness(readiness);
  return readiness;
}

async function saveComputerUseSettings() {
  if (btnSaveComputerUseSettings?.disabled) return;
  setBusy(btnSaveComputerUseSettings, true);
  try {
    const payload = window.AX4LABEquipmentComputerUseSettings.payload({
      mode: computerUseModeInput?.value,
      maxTurns: computerUseMaxTurnsInput?.value,
      requestTimeout: computerUseRequestTimeoutInput?.value,
      frameMaxAge: computerUseFrameMaxAgeInput?.value,
    });
    const result = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/settings`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    renderComputerUseSettings(result.workspace_settings);
    if (computerUseSettingsStatus) {
      computerUseSettingsStatus.textContent = "Saved for the next execution. Any active execution keeps its frozen settings, endpoint, and worker transport.";
      computerUseSettingsStatus.dataset.tone = "ok";
    }
    await refreshComputerUseReadiness();
  } catch (error) {
    if (computerUseSettingsStatus) {
      computerUseSettingsStatus.textContent = error.message;
      computerUseSettingsStatus.dataset.tone = "error";
    }
  } finally {
    setBusy(btnSaveComputerUseSettings, false);
  }
}

async function loadEquipmentProfileState() {
  const [profiles, state] = await Promise.all([
    apiJson("/api/equipment/profiles"),
    apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/state`),
  ]);
  renderEquipmentProfiles(profiles);
  const evidence = state.evidence && typeof state.evidence === "object" ? state.evidence : {};
  if (profileEvidenceStatus) {
    profileEvidenceStatus.textContent = evidence.analysis_handoff?.status || evidence.status || "No profile test result yet.";
  }
  renderComputerUseSettings(state.workspace_settings);
  await refreshComputerUseReadiness().catch((error) => {
    renderComputerUseReadiness({ready: false, blockers: [{message: error.message}]});
  });
  return state;
}

async function runEquipmentProfileAction(action, button) {
  if (action === "agentic-live" && (agenticLiveRunActive || button.disabled)) return;
  setBusy(button, true);
  try {
    if (action === "agentic-live") {
      agenticLiveRunActive = true;
      agenticLiveResetRequested = false;
      setAgenticLiveRunStatus("running", "preflight");
      const flowPayload = await loadEquipmentSkillFlow();
      const flow = flowPayload.flow || equipmentSkillFlow;
      const readiness = flowPayload.readiness || {};
      const availability = equipmentFlowAvailability(flow, readiness);
      if (!availability.ready) throw new Error(availability.detail);
      const blocks = Array.isArray(flow?.blocks) ? flow.blocks : [];
      if (!blocks.length) throw new Error("Agentic Skill Flow has no executable blocks.");

      const profilePreflight = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/preflight`, {
        method: "POST",
        body: JSON.stringify({ vision_link_enabled: blocks.some((block) => block?.vision?.enabled) }),
      });
      const blockers = Array.isArray(profilePreflight?.readiness?.blockers) ? profilePreflight.readiness.blockers : [];
      if (blockers.length) throw new Error(`Profile preflight blocked: ${blockers.join(", ")}`);

      setAgenticLiveRunStatus("idle", "confirming");
      const qmParameters = selectedEquipmentModule === "qm100t"
        ? Object.fromEntries(["x_mm", "y_mm", "z_mm", "end_displacement_mm", "speed_mm_min", "load_range_kgf"]
            .map(key => [key, Number(document.getElementById("qm-trial-" + key).value)])) : null;
      const warning = [
        ...(qmParameters ? [
          `QM100T · ${qmParameters.x_mm} × ${qmParameters.y_mm} × ${qmParameters.z_mm} mm`,
          `Compression ${qmParameters.end_displacement_mm} mm · ${qmParameters.speed_mm_min} mm/min · ${qmParameters.load_range_kgf} kgf range · Sample 0`
        ] : []),
        "Warning · Lab Equipment Agentic Progress will run in Live mode.",
        `The Lab Equipment Agent and Windows Worker will run ${blocks.length} registered skill${blocks.length === 1 ? "" : "s"}. Equipment may move.`,
        `Profile: ${selectedEquipmentProfileId}`,
        "Select OK to confirm you have checked the emergency stop and work area.",
      ].join("\n\n");
      if (!window.confirm(warning)) {
        setAgenticLiveRunStatus("cancelled", "operator cancelled");
        return;
      }

      setAgenticLiveRunStatus("running", `0/${blocks.length}`);
      const bridgeApi = equipmentAgenticBridgeApis.get(selectedEquipmentProfileId);
      const result = await apiJson(bridgeApi ? `${bridgeApi}/run`
        : `/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/agentic-run`, {
        method: "POST",
        body: JSON.stringify(bridgeApi
          ? {confirm_execute: true, parameters: qmParameters || {}, flow_digest: flowPayload.flow_digest}
          : {runtime_mode: "live", confirm_execute: true,
              ...(qmParameters ? {qm100t_trial: qmParameters, flow_digest: flowPayload.flow_digest} : {})}),
      });
      if (agenticLiveResetRequested) return;
      await refreshEquipmentSkillFlowRuntime();
      if (result.data?.equipment_handoff?.status === "stopped") {
        setAgenticLiveRunStatus("stopped", result.summary);
        setActionStatus("Stopped before contact", result.summary, "warning");
        writeLog(result);
        return;
      }
      if (!result.ok) throw new Error(result.summary || result.message || "Registered Agentic Skill Flow blocked.");
      const terminalBadge = agenticRunTerminalBadgeView(result);
      setAgenticLiveRunStatus(terminalBadge.state, terminalBadge.detail);
      setActionStatus("Agentic Progress completed", result.summary || "Registered Lab Equipment process completed.", "ok");
      writeLog(result);
      return;
    }
    const data = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/${action}`, {
      method: "POST",
      body: JSON.stringify({
        ...(action === "test" ? { confirm_execute: true } : {}),
      }),
    });
    if (profileEvidenceStatus && action === "test") {
      profileEvidenceStatus.textContent = data.analysis_handoff?.status || data.status || "test completed";
    }
    writeLog(data);
    await loadEquipmentProfileState();
  } catch (err) {
    if (action === "agentic-live") {
      if (agenticLiveResetRequested) return;
      await refreshEquipmentSkillFlowRuntime().catch(() => {});
      const terminalBadge = agenticRunTerminalBadgeView({ ok: false, message: err.message });
      setAgenticLiveRunStatus(terminalBadge.state, terminalBadge.detail);
      setActionStatus("Agentic Progress blocked", err.message, "blocked");
    }
    writeLog({ ok: false, error: err.message });
  } finally {
    if (action === "agentic-live") agenticLiveRunActive = false;
    setBusy(button, false);
    if (action === "agentic-live") syncAgenticRunButton();
  }
}

async function stopAgenticProgress() {
  if (!btnAgenticStop) return;
  agenticLiveResetRequested = true;
  setBusy(btnAgenticStop, true);
  try {
    const bridgeApi = equipmentAgenticBridgeApis.get(selectedEquipmentProfileId);
    const result = await apiJson(bridgeApi ? `${bridgeApi}/stop`
      : `/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/agentic-run/cancel`, {
      method: "POST",
      body: JSON.stringify({confirm_execute: true}),
    });
    if (result?.ok !== true) {
      const physicalStop = result?.physical_stop || {};
      throw new Error(physicalStop.message || physicalStop.failure_code || "UTM stop command failed.");
    }
    agenticLiveRunActive = false;
    equipmentSkillFlowExecution = {};
    renderEquipmentSkillFlow();
    setAgenticLiveRunStatus("idle", "reset");
    writeLog(result);
  } catch (err) {
    setAgenticLiveRunStatus("blocked", err.message);
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnAgenticStop, false);
  }
}

function proofGateRef(baseId) {
  return {
    card: document.getElementById(baseId),
    status: document.getElementById(`${baseId}-status`),
    detail: document.getElementById(`${baseId}-detail`),
  };
}

const proofGates = {
  windowsBridge: proofGateRef("equipment-gate-windows-bridge"),
  utmProgram: proofGateRef("equipment-gate-utm-program"),
  visionPreconditions: proofGateRef("equipment-gate-vision-preconditions"),
  screenState: proofGateRef("equipment-gate-screen-state"),
  physicalCrosscheck: proofGateRef("equipment-gate-physical-crosscheck"),
  dataArtifact: proofGateRef("equipment-gate-data-artifact"),
  analysisHandoff: proofGateRef("equipment-gate-analysis-handoff"),
};

function setProofGate(key, status, detail, kind = "idle") {
  const gate = proofGates[key];
  if (!gate || !gate.card) return;
  const normalized = ["ready", "warning", "blocked", "idle"].includes(kind) ? kind : "idle";
  gate.card.classList.remove("ready", "warning", "blocked", "idle");
  gate.card.classList.add(normalized);
  if (gate.status) gate.status.textContent = status || "not checked";
  if (gate.detail) gate.detail.textContent = detail || "No evidence loaded yet.";
}

function checklistOk(audit, id) {
  const checklist = audit && Array.isArray(audit.proof_checklist) ? audit.proof_checklist : [];
  return checklist.some((item) => item && item.id === id && item.ok === true);
}

function hasAnyGateValues(gates) {
  return gates && typeof gates === "object" && Object.keys(gates).length > 0;
}

function updateProofDashboard() {
  const readiness = latestUtmReadiness && typeof latestUtmReadiness === "object" ? latestUtmReadiness : {};
  const readinessGates = readiness.gates && typeof readiness.gates === "object" ? readiness.gates : {};
  const evidence = latestUtmEvidenceAudit && typeof latestUtmEvidenceAudit === "object" ? latestUtmEvidenceAudit : {};
  const evidenceGates = evidence.gates && typeof evidence.gates === "object" ? evidence.gates : {};
  const requestAudit = Object.keys(latestRequestAudit || {}).length
    ? latestRequestAudit
    : evidence.request_audit_log && typeof evidence.request_audit_log === "object"
      ? evidence.request_audit_log
      : {};
  const blockers = Array.isArray(evidence.blockers) ? evidence.blockers.filter(Boolean) : [];
  const warnings = Array.isArray(evidence.warnings) ? evidence.warnings.filter(Boolean) : [];
  const readinessKnown = hasAnyGateValues(readinessGates);
  const evidenceKnown = hasAnyGateValues(evidenceGates);

  const bridgeOk = Boolean(readinessGates.connection_saved && readinessGates.token_configured);
  const requestSeen = Boolean(requestAudit.execute_event_seen);
  const requestIdentity = requestAudit.execute_identity_match === false ? "identity mismatch" : requestSeen ? "execute logged" : "execute not seen";
  setProofGate(
    "windowsBridge",
    bridgeOk ? "ready" : readinessKnown || selectedBridgeUrl ? "blocked" : "not checked",
    `candidate=${readinessGates.connection_saved ? "saved" : selectedBridgeUrl ? "selected" : "missing"} · pairing=${readinessGates.token_configured ? "ready" : "required"} · request=${requestIdentity}`,
    bridgeOk ? "ready" : readinessKnown || selectedBridgeUrl ? "blocked" : "idle"
  );

  const programOk = Boolean(readinessGates.utm_program_registered && readinessGates.export_glob_configured);
  const locatorOk = readinessGates.require_screen_assertions ? Boolean(readinessGates.required_locators_complete) : Boolean(readinessGates.locator_count || !readinessGates.require_screen_assertions);
  const setupOk = Boolean(programOk && locatorOk);
  const missingLocators = Array.isArray(readinessGates.missing_required_locators) ? readinessGates.missing_required_locators.filter(Boolean) : [];
  if (selectedEquipmentModule === "qm100t") {
    const availability = equipmentFlowAvailability(equipmentSkillFlow, equipmentSkillFlowReadiness);
    setProofGate("utmProgram", availability.ready ? "registered" : "blocked",
      `${availability.detail} · QM automatic CSV · live Run preflight required`,
      availability.ready ? "ready" : "blocked");
  } else {
  setProofGate(
    "utmProgram",
    setupOk ? "ready" : readinessKnown ? "blocked" : "not checked",
    `program=${readinessGates.utm_program_registered ? "registered" : "missing"} · export_glob=${readinessGates.export_glob_configured ? "set" : "missing"} · locators=${missingLocators.length ? missingLocators.join(", ") : "ready/optional"}`,
    setupOk ? "ready" : readinessKnown ? "blocked" : "idle"
  );
  }

  const visionOk = Boolean(evidenceGates.vision_evidence_complete || checklistOk(evidence, "vision_evidence_frames"));
  setProofGate(
    "visionPreconditions",
    visionOk ? "ready" : evidenceKnown ? "blocked" : "waiting",
    visionOk ? "Fixture, robot-clear, and frame evidence are attached." : "Need Vision frame evidence for fixture, motion, and completion states.",
    visionOk ? "ready" : evidenceKnown ? "blocked" : "idle"
  );

  const screenOk = Boolean(evidenceGates.screen_evidence_complete || checklistOk(evidence, "screen_evidence"));
  const screenRefs = Array.isArray(evidence.screen_evidence_refs) ? evidence.screen_evidence_refs.length : 0;
  setProofGate(
    "screenState",
    screenOk ? "ready" : evidenceKnown ? "blocked" : "waiting",
    `screen_refs=${screenRefs} · required=before_start/after_start/after_complete`,
    screenOk ? "ready" : evidenceKnown ? "blocked" : "idle"
  );

  const physicalOk = Boolean(evidenceGates.physical_motion_started || checklistOk(evidence, "physical_motion"));
  setProofGate(
    "physicalCrosscheck",
    physicalOk ? "ready" : evidenceKnown ? "blocked" : "waiting",
    physicalOk ? "UTM motion is confirmed beyond the click event." : "Start-click success is insufficient; motion or force/displacement change must be confirmed.",
    physicalOk ? "ready" : evidenceKnown ? "blocked" : "idle"
  );

  const linuxPulled = Boolean(evidenceGates.linux_artifact_pulled || checklistOk(evidence, "linux_artifact_pull"));
  const saveOk = Boolean(evidenceGates.save_export_responsibility_ok || checklistOk(evidence, "save_export_responsibility"));
  const parseOk = Boolean(evidenceGates.data_parse_probe_ok || checklistOk(evidence, "data_parse_probe"));
  const dataOk = Boolean(linuxPulled && saveOk && parseOk);
  const dataRefs = Array.isArray(evidence.data_evidence_refs) ? evidence.data_evidence_refs.length : 0;
  setProofGate(
    "dataArtifact",
    dataOk ? "ready" : evidenceKnown ? "blocked" : "waiting",
    `linux_pull=${linuxPulled ? "ok" : "missing"} · save_export=${saveOk ? "ok" : "missing"} · parse=${parseOk ? "ok" : "missing"} · data_refs=${dataRefs}`,
    dataOk ? "ready" : evidenceKnown ? "blocked" : "idle"
  );

  const proofReady = Boolean(evidence.proof_ready);
  const readyForAnalysis = proofReady && String(evidence.status || "") === "ready_for_analysis";
  const verifyStatus = String(latestProofVerification.status || "");
  const completionStatus = String(latestCompletionAudit.status || "");
  const detail = completionStatus === "complete_evidence_verified"
    ? "Completion audit verified the real UTM proof package."
    : completionStatus === "incomplete"
      ? `completion_audit=incomplete: ${(Array.isArray(latestCompletionAudit.blockers) ? latestCompletionAudit.blockers : []).slice(0, 3).join(", ") || "proof missing"}`
      : readyForAnalysis
    ? "All required proof gates are closed. Analysis handoff can proceed."
    : blockers.length
      ? `blocked=${blockers.slice(0, 3).join(", ")}`
      : warnings.length
        ? `warnings=${warnings.slice(0, 3).join(", ")}`
        : verifyStatus
          ? `proof_verification=${verifyStatus}`
          : "Proof package is not ready for Analysis.";
  setProofGate(
    "analysisHandoff",
    readyForAnalysis ? "ready_for_analysis" : evidenceKnown ? "blocked" : "waiting",
    detail,
    readyForAnalysis ? "ready" : evidenceKnown ? "blocked" : "idle"
  );
}

function setActionStatus(label, detail = "", kind = "idle") {
  const normalizedKind = kind === "ok" ? "ok" : kind === "blocked" || kind === "error" ? "blocked" : kind === "working" ? "working" : "idle";
  if (commandBanner) {
    commandBanner.className = `equipment-command-banner ${normalizedKind === "ok" ? "ok" : normalizedKind === "blocked" ? "blocked" : normalizedKind === "working" ? "working" : ""}`.trim();
  }
  if (commandTitle) commandTitle.textContent = label || "Ready for Windows bridge setup";
  if (commandDetail) commandDetail.textContent = detail || "Scan, pair, and save a Windows worker, then run readiness, preflight, simulation, and evidence checks.";
  if (commandPill) {
    commandPill.className = `badge ${normalizedKind === "ok" ? "running" : normalizedKind === "blocked" ? "warning" : "idle"}`;
    commandPill.textContent = normalizedKind === "working" ? "Request pending"
      : normalizedKind === "ok" ? "Last request: OK"
      : normalizedKind === "blocked" ? "Last request: blocked" : "Request: idle";
    commandPill.title = [label, detail].filter(Boolean).join(" · ");
  }
}

function setBusy(button, busy) {
  if (!button) return;
  button.disabled = busy;
  button.textContent = busy ? "Working..." : button.dataset.originalText || button.textContent;
  document.querySelectorAll(`[data-equipment-proxy="${button.id}"]`).forEach((proxy) => {
    proxy.disabled = busy;
    proxy.classList.toggle("is-working", busy);
  });
}

function rememberButtonLabels() {
  [btnNewProfile, btnApplyProfile, btnDeleteProfile, btnScan, btnRefresh, btnTest, btnProgram1, btnUtm, btnAbort, btnScreenshot, btnListLocators, btnCaptureLocator, btnLoadUtmProfile, btnSaveUtmProfile, btnOpenBridgeGui, btnLocalStart, btnLocalStop, btnLocalHealth, btnLocalSelect, btnReadiness, btnLivePreflight, btnLiveValidation, btnVisionProofDraft, btnLivePhysicalValidation, btnEvidenceAudit, btnProofPackage, btnVerifyProofPackage, btnCompletionAudit, btnRequestLog, btnAgenticRun, btnAgenticStop, btnSaveComputerUseSettings].forEach((button) => {
    if (button && !button.dataset.originalText) {
      button.dataset.originalText = button.textContent;
    }
  });
}

function writeLog(data) {
  if (resultLog) {
    resultLog.textContent = JSON.stringify(data, null, 2);
  }
  const payload = data && typeof data === "object" ? data : {};
  const ok = payload.ok === true;
  const status = String(payload.status || (ok ? "ok" : payload.error ? "failed" : "updated"));
  const tool = String(payload.tool || payload.failure_code || payload.error || "Windows bridge action");
  setActionStatus(status, tool, ok ? "ok" : status === "blocked" || status === "failed" ? "blocked" : "idle");
}

function renderRequestAudit(audit) {
  if (!requestAuditStatus || !requestAuditDetail) return;
  const data = audit && typeof audit === "object" ? audit : {};
  latestRequestAudit = data;
  const ok = data.ok === true;
  const status = String(data.status || (ok ? "ready" : "missing"));
  const path = String(data.request_log || data.path || "");
  const events = Array.isArray(data.events) ? data.events : [];
  const explicitRecentPaths = Array.isArray(data.recent_paths) ? data.recent_paths.map((item) => String(item || "")).filter(Boolean) : [];
  const recentPaths = (explicitRecentPaths.length ? explicitRecentPaths : events
    .map((event) => event && typeof event === "object" ? String(event.path || "") : "")
    .filter(Boolean))
    .slice(-5);
  const executeEventSeen = data.execute_event_seen === true || recentPaths.some((path) => path === "/execute" || path.endsWith("/execute"));
  if (requestAuditCard) {
    requestAuditCard.classList.remove("ready", "warning", "blocked");
    requestAuditCard.classList.add(ok ? "ready" : status === "blocked" || data.failure_code ? "blocked" : "warning");
  }
  requestAuditStatus.textContent = `Bridge request audit: ${status} · events=${data.event_count || events.length || 0} · execute=${executeEventSeen ? "seen" : "missing"}`;
  const pathText = path ? `log=${path}` : "log path unavailable";
  const recentText = recentPaths.length ? `recent=${recentPaths.join(" -> ")}` : "recent requests not loaded";
  requestAuditDetail.textContent = `${pathText} · ${recentText}`;
  updateProofDashboard();
}

function renderUtmEvidenceAudit(audit) {
  if (!utmEvidenceStatus || !utmEvidenceDetail) return;
  const data = audit && typeof audit === "object" ? audit : {};
  latestUtmEvidenceAudit = data;
  const status = String(data.status || "missing");
  const blockers = Array.isArray(data.blockers) ? data.blockers.filter(Boolean) : [];
  const warnings = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
  const gates = data.gates && typeof data.gates === "object" ? data.gates : {};
  if (utmEvidenceCard) {
    utmEvidenceCard.classList.remove("ready", "warning", "blocked");
    utmEvidenceCard.classList.add(status === "ready_for_analysis" ? "ready" : warnings.length && !blockers.length ? "warning" : "blocked");
  }
  utmEvidenceStatus.textContent = `UTM evidence audit: ${status}`;
  const requestLog = data.request_audit_log && typeof data.request_audit_log === "object" ? data.request_audit_log : {};
  const requestLogLabel = gates.request_audit_log_available
    ? requestLog.execute_event_seen === true ? "execute-ok" : "attached"
    : "missing";
  const gateText = [
    `screen=${gates.screen_evidence_complete ? "complete" : "missing"}`,
    `linux_pull=${gates.linux_artifact_pulled ? "ok" : "missing"}`,
    `save_export=${gates.save_export_responsibility_ok ? "ok" : "missing"}`,
    `vision_frames=${gates.vision_evidence_complete ? "ok" : "missing"}`,
    `request_log=${requestLogLabel}`,
    `parse=${gates.data_parse_probe_ok ? "ok" : "missing"}`,
  ].join(" · ");
  const issueText = blockers.length ? `Blockers: ${blockers.join(", ")}` : warnings.length ? `Warnings: ${warnings.join(", ")}` : "Ready for Analysis handoff.";
  const checklist = Array.isArray(data.proof_checklist) ? data.proof_checklist : [];
  const requiredOpen = checklist.filter((item) => item && item.required !== false && item.ok !== true);
  const proofText = checklist.length
    ? `proof=${data.proof_ready === true ? "ready" : `open:${requiredOpen.map((item) => item.id || item.label || "proof").join("|") || "unknown"}`}`
    : "proof=not-loaded";
  utmEvidenceDetail.textContent = `${gateText} · ${proofText} · ${issueText}`;
  if (utmProofChecklist) {
    if (!checklist.length) {
      utmProofChecklist.textContent = "Proof checklist not loaded.";
    } else {
      utmProofChecklist.textContent = checklist
        .map((item) => `${item.ok === true ? "OK" : item.required === false ? "WARN" : "OPEN"} ${item.label || item.id}: ${item.detail || ""}`)
        .join(" · ");
    }
  }
  if (data.request_audit_log && typeof data.request_audit_log === "object") {
    latestRequestAudit = data.request_audit_log;
  }
  updateProofDashboard();
}


function renderUtmLiveValidation(report) {
  if (!utmLiveValidationStatus || !utmLiveValidationDetail) return;
  const data = report && typeof report === "object" ? report : {};
  latestUtmLiveValidation = data;
  const status = String(data.status || "not_built");
  const blockers = Array.isArray(data.blockers) ? data.blockers.filter(Boolean) : [];
  const gates = Array.isArray(data.gates) ? data.gates : [];
  const summary = data.summary && typeof data.summary === "object" ? data.summary : {};
  const artifact = data.report_artifact && typeof data.report_artifact === "object" ? data.report_artifact : data.artifact && typeof data.artifact === "object" ? data.artifact : {};
  if (utmLiveValidationCard) {
    utmLiveValidationCard.classList.remove("ready", "warning", "blocked");
    utmLiveValidationCard.classList.add(data.ok === true ? "ready" : blockers.length ? "blocked" : "warning");
  }
  const passed = Number(summary.passed_required_gate_count || gates.filter((item) => item && item.required !== false && item.ok === true).length || 0);
  const required = Number(summary.required_gate_count || gates.filter((item) => item && item.required !== false).length || 0);
  utmLiveValidationStatus.textContent = `UTM live validation: ${status} · gates=${passed}/${required}`;
  const blockerText = blockers.length
    ? `Blockers: ${blockers.map((item) => item.name || item.failure_code || item.detail || "gate").join(", ")}`
    : data.execute_sent
      ? "Physical validation sent to the Windows bridge."
      : data.ok === true
        ? "Live bridge is ready for a physical run decision. /execute was not sent."
        : "Build the non-actuating report before physical UTM execution.";
  const artifactText = artifact.path ? `report=${artifact.path}` : "report artifact not saved yet";
  const scope = data.runtime_promotion?.evidence_scope === "standalone" ? "Standalone validation · " : "";
  utmLiveValidationDetail.textContent = `${scope}${blockerText} · ${artifactText}`;
  if (artifact.url?.startsWith("/api/equipment/windows/live-validation/")) {
    const link = document.createElement("a");
    link.href = artifact.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Open saved report";
    utmLiveValidationDetail.append(" · ", link);
  }
  if (utmLiveValidationGates) {
    utmLiveValidationGates.textContent = gates.length
      ? gates.map((item) => `${item.ok === true ? "OK" : item.required === false ? "INFO" : "OPEN"} ${item.name || "gate"}: ${item.detail || ""}`).join(" · ")
      : "Validation gates not loaded.";
  }
  if (data.request_audit_log && typeof data.request_audit_log === "object") {
    renderRequestAudit(data.request_audit_log);
  }
}


function renderProofPackageVerification(verification) {
  if (!proofVerifyStatus || !proofVerifyDetail) return;
  const data = verification && typeof verification === "object" ? verification : {};
  latestProofVerification = data;
  const status = String(data.status || "not_run");
  const blockers = Array.isArray(data.blockers) ? data.blockers.filter(Boolean) : [];
  const warnings = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
  const checks = Array.isArray(data.checks) ? data.checks : [];
  if (proofVerifyCard) {
    proofVerifyCard.classList.remove("ready", "warning", "blocked");
    proofVerifyCard.classList.add(status === "verified" ? "ready" : blockers.length ? "blocked" : warnings.length ? "warning" : "warning");
  }
  proofVerifyStatus.textContent = `Proof package verification: ${status}`;
  const checkText = checks.length ? `checks=${checks.filter((item) => item && item.status === "ok").length}/${checks.length}` : "checks=not-run";
  const issueText = blockers.length ? `Blockers: ${blockers.join(", ")}` : warnings.length ? `Warnings: ${warnings.join(", ")}` : "Persisted proof package is file-checkable.";
  const csvProbe = data.csv_probe && typeof data.csv_probe === "object" ? data.csv_probe : {};
  const csvText = csvProbe.path ? `csv=${csvProbe.path} rows=${csvProbe.row_count || 0}` : "csv=not-probed";
  proofVerifyDetail.textContent = `${checkText} · ${csvText} · ${issueText}`;
  updateProofDashboard();
}

function renderCompletionAudit(audit) {
  if (!completionAuditStatus || !completionAuditDetail) return;
  const data = audit && typeof audit === "object" ? audit : {};
  latestCompletionAudit = data;
  const status = String(data.status || "not_run");
  const blockers = Array.isArray(data.blockers) ? data.blockers.filter(Boolean) : [];
  const verification = data.verification && typeof data.verification === "object" ? data.verification : {};
  const artifact = data.audit_artifact && typeof data.audit_artifact === "object" ? data.audit_artifact : {};
  const proofPath = String(data.proof_package_path || (verification.load_info && verification.load_info.path) || "");
  if (completionAuditCard) {
    completionAuditCard.classList.remove("ready", "warning", "blocked");
    completionAuditCard.classList.add(status === "complete_evidence_verified" ? "ready" : blockers.length ? "blocked" : "warning");
  }
  completionAuditStatus.textContent = `Improvement 05 completion audit: ${status}`;
  const verificationText = verification.status ? `proof_verify=${verification.status}` : "proof_verify=not-run";
  const blockerText = blockers.length ? `Blockers: ${blockers.join(", ")}` : status === "complete_evidence_verified" ? "Real UTM proof package satisfies every required gate." : "Run after a real physical UTM proof package is built.";
  const artifactText = artifact.path ? `audit=${artifact.path}` : "audit=not-saved";
  completionAuditDetail.textContent = `${verificationText} · ${proofPath ? `proof_package=${proofPath}` : "proof_package=runtime/latest"} · ${artifactText} · ${blockerText}`;
  if (verification && Object.keys(verification).length) {
    latestProofVerification = verification;
  }
  updateProofDashboard();
}

function renderUtmReadiness(readiness) {
  if (!utmReadinessStatus || !utmReadinessDetail) return;
  const data = readiness && typeof readiness === "object" ? readiness : {};
  latestUtmReadiness = data;
  const status = String(data.status || "unknown");
  const blockers = Array.isArray(data.blockers) ? data.blockers.filter(Boolean) : [];
  const warnings = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
  const gates = data.gates && typeof data.gates === "object" ? data.gates : {};
  if (utmReadinessCard) {
    utmReadinessCard.classList.remove("ready", "warning", "blocked");
    utmReadinessCard.classList.add(status === "ready" ? "ready" : status === "warning" ? "warning" : "blocked");
  }
  utmReadinessStatus.textContent = `UTM readiness: ${status}`;
  const missingLocators = Array.isArray(gates.missing_required_locators) ? gates.missing_required_locators.filter(Boolean) : [];
  const requiredLocators = Array.isArray(gates.required_locator_names) ? gates.required_locator_names.filter(Boolean) : [];
  const gateText = [
    `bridge=${gates.connection_saved ? "saved" : "missing"}`,
    `pairing=${gates.token_configured ? "ready" : "required"}`,
    `program=${gates.utm_program_registered ? "registered" : "missing"}`,
    `locators=${Number(gates.locator_count || 0)}/${requiredLocators.length || "?"}`,
    `required=${gates.required_locators_complete ? "complete" : missingLocators.length ? missingLocators.join("|") : "unknown"}`,
    `screen=${gates.require_screen_assertions ? "required" : "not-required"}`,
    `simulate=${gates.simulate_utm_protocol ? "on" : "off"}`,
  ].join(" · ");
  const locatorText = missingLocators.length ? `Missing locators: ${missingLocators.join(", ")}` : "Required locators complete.";
  const issueText = blockers.length ? `Blockers: ${blockers.join(", ")}` : warnings.length ? `Warnings: ${warnings.join(", ")}` : "Ready for screen-asserted autonomous UTM profile.";
  utmReadinessDetail.textContent = `${gateText} · ${locatorText} · ${issueText}`;
  updateProofDashboard();
}

function setConnectionStatus(connection) {
  const selected = Boolean(connection && connection.selected);
  const previousBridgeId = selectedBridgeId;
  selectedBridgeUrl = selected && connection && connection.bridge_url ? String(connection.bridge_url) : "";
  selectedBridgeId = selected && connection && connection.selected_candidate
    ? String(connection.selected_candidate)
    : "";
  if (selectedBridgeId !== previousBridgeId) {
    selectedRecordingId = "";
    renderWorkerRecordings([]);
  }
  if (skillWorkerIdInput) {
    skillWorkerIdInput.value = selectedBridgeId;
  }
  if (connectionDot) {
    connectionDot.className = `status-dot ${selected ? "running" : "idle"}`;
    connectionDot.setAttribute("aria-label", selected ? "Saved worker selected" : "No worker selected");
  }
  if (btnRefresh) {
    btnRefresh.title = selected ? `Refresh saved connection · ${selectedBridgeId}` : "Refresh saved connection · no worker selected";
  }
  renderSavedCandidates(connection && Array.isArray(connection.candidates) ? connection.candidates : []);
  updateProofDashboard();
}

async function apiJson(url, options = {}) {
  const scoped = new URL(url, window.location.origin);
  scoped.searchParams.set("profile_id", selectedEquipmentProfileId);
  const response = await fetch(scoped.pathname + scoped.search, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = data && data.detail;
    const message = (detail && typeof detail === "object" ? detail.message || detail.failure_code : detail)
      || data.message || `HTTP ${response.status}`;
    throw Object.assign(new Error(message), {status: response.status});
  }
  return data;
}

function renderLocalBridgeStatus(payload) {
  const data = payload && typeof payload === "object" ? payload : {};
  const running = data.running === true;
  const healthy = data.healthy === true;
  const connection = data.connection && typeof data.connection === "object" ? data.connection : {};
  const selected = connection.selected_candidate === "local_development";
  if (localBridgeDot) localBridgeDot.className = `status-dot ${healthy ? "running" : running ? "warning" : "idle"}`;
  if (localBridgeStatus) localBridgeStatus.textContent = healthy ? "Ready" : running ? "Not ready" : "Stopped";
  if (btnLocalStart) btnLocalStart.disabled = running;
  if (btnLocalStop) btnLocalStop.disabled = !running;
  if (btnLocalSelect) btnLocalSelect.disabled = !healthy || selected;
}

function setLocalBridgeBusy(busy) {
  [btnLocalStart, btnLocalStop, btnLocalHealth, btnLocalSelect].forEach((button) => setBusy(button, busy));
}

async function refreshLocalBridgeStatus() {
  const data = await apiJson("/api/equipment/windows/local-bridge/status");
  renderLocalBridgeStatus(data);
  return data;
}

async function runLocalBridgeAction(action) {
  setLocalBridgeBusy(true);
  try {
    const data = action === "health"
      ? await apiJson("/api/equipment/windows/local-bridge/status")
      : await apiJson(`/api/equipment/windows/local-bridge/${action}`, { method: "POST", body: "{}" });
    writeLog(data);
    await refreshConfig();
    await refreshLocalBridgeStatus();
  } catch (err) {
    writeLog({ ok: false, status: "blocked", error: err.message });
    await refreshLocalBridgeStatus().catch(() => {});
  } finally {
    setLocalBridgeBusy(false);
    await refreshLocalBridgeStatus().catch(() => {});
  }
}

async function refreshConfig(options = {}) {
  const logResult = !(options && options.logResult === false);
  const data = await apiJson("/api/equipment/windows/config");
  setConnectionStatus(data.connection || {});
  hydrateUtmProfile(data.utm_profile || {});
  renderUtmReadiness(data.utm_readiness || {});
  renderUtmEvidenceAudit(data.utm_evidence_audit || {});
  renderUtmLiveValidation(data.utm_live_validation || {});
  renderCompletionAudit(data.utm_completion_audit || {});
  latestVisionProofDraft = data.utm_vision_proof_draft && typeof data.utm_vision_proof_draft === "object" ? data.utm_vision_proof_draft : {};
  renderRequestAudit(data.request_audit || {});
  if (logResult) writeLog(data);
  return data;
}

function renderCandidates(candidates) {
  if (!candidatesEl) return;
  if (!Array.isArray(candidates) || candidates.length === 0) {
    candidatesEl.textContent = "No Windows bridge candidates found.";
    return;
  }
  candidatesEl.innerHTML = "";
  candidates.forEach((candidate) => {
    const card = document.createElement("div");
    card.className = "equipment-candidate-card";
    card.innerHTML = `
      <div class="equipment-candidate-save">
        <input class="text-input equipment-alias-input" aria-label="Worker name" placeholder="Worker name" />
        <input class="text-input equipment-pairing-code-input" aria-label="Pairing code" inputmode="numeric" maxlength="4" pattern="[0-9]{4}" placeholder="4-digit pairing code" />
        <button class="btn mini primary">Pair &amp; Save</button>
      </div>
    `;
    const button = card.querySelector("button");
    button.dataset.originalText = button.textContent;
    const aliasInput = card.querySelector(".equipment-alias-input");
    const pairingInput = card.querySelector(".equipment-pairing-code-input");
    if (aliasInput && candidate.host) {
      aliasInput.value = `windows_${String(candidate.host).replace(/[^a-zA-Z0-9_.-]/g, "_")}`;
    }
    button.addEventListener("click", async () => {
      setBusy(button, true);
      try {
        await saveCandidate(
          candidate,
          aliasInput ? aliasInput.value : "",
          pairingInput ? pairingInput.value : "",
        );
      } catch (err) {
        writeLog({ ok: false, status: "pairing_failed", message: err.message });
      } finally {
        setBusy(button, false);
      }
    });
    candidatesEl.appendChild(card);
  });
}

function renderSavedCandidates(candidates) {
  if (!savedCandidatesEl) return;
  if (!Array.isArray(candidates) || candidates.length === 0) {
    savedCandidatesEl.textContent = "No saved PyAutoGUI bridge candidate.";
    return;
  }
  savedCandidatesEl.innerHTML = "";
  selectedCandidatesFirst(candidates).forEach((candidate) => {
    const card = document.createElement("div");
    const view = candidateSelectionView(candidate);
    card.className = view.cardClass;
    if (view.ariaCurrent) card.setAttribute("aria-current", view.ariaCurrent);
    card.innerHTML = `
      <div class="equipment-candidate-identity">
        <strong>${escapeHtml(candidate.candidate_alias)}</strong>
      </div>
      <div class="equipment-worker-actions">
        <div class="button-row compact">
          <button class="${view.buttonClass}" data-action="select" aria-pressed="${view.ariaPressed}">${view.buttonText}</button>
          <button class="btn mini danger" data-action="delete">Delete</button>
        </div>
        <div class="button-row compact equipment-worker-maintenance">
          <button class="btn mini" data-action="check-update">Check Update</button>
          <button class="btn mini" data-action="apply-update">Update</button>
          <button class="btn mini" data-action="rollback-update">Rollback</button>
        </div>
      </div>
      <p class="equipment-worker-update-state" data-update-state role="status" aria-live="polite"></p>
    `;
    const selectButton = card.querySelector('[data-action="select"]');
    const deleteButton = card.querySelector('[data-action="delete"]');
    selectButton.disabled = view.buttonDisabled;
    selectButton.addEventListener("click", () => selectSavedCandidate(candidate.candidate_alias, selectButton));
    deleteButton.addEventListener("click", () => deleteSavedCandidate(candidate.candidate_alias));
    card.querySelector('[data-action="check-update"]').addEventListener("click", () => checkWorkerUpdate(candidate.candidate_alias, card));
    card.querySelector('[data-action="apply-update"]').addEventListener("click", () => applyWorkerUpdate(candidate.candidate_alias, card));
    card.querySelector('[data-action="rollback-update"]').addEventListener("click", () => rollbackWorkerUpdate(candidate.candidate_alias, card));
    savedCandidatesEl.appendChild(card);
  });
}

function setWorkerUpdateBusy(card, busy, activeAction = "") {
  if (!card) return;
  card.querySelectorAll('[data-action="check-update"], [data-action="apply-update"], [data-action="rollback-update"]').forEach((button) => {
    if (!button.dataset.originalText) button.dataset.originalText = button.textContent;
    button.disabled = busy;
    button.textContent = busy && button.dataset.action === activeAction ? "Working..." : button.dataset.originalText;
  });
}

function renderWorkerUpdateState(card, data) {
  const state = card ? card.querySelector("[data-update-state]") : null;
  if (!state) return;
  const current = String(data.current_version || data.version || "unknown");
  const latest = String(data.latest_version || data.target_version || "unknown");
  const status = String(data.status || "ready");
  state.className = `equipment-worker-update-state ${data.ok === false ? "blocked" : data.update_available ? "available" : "ready"}`;
  state.textContent = data.ok === false
    ? `${status} · ${data.failure_code || data.message || "update unavailable"}`
    : `Current ${current} · Latest ${latest} · ${data.update_available ? "update available" : status}`;
}

async function checkWorkerUpdate(candidateAlias, card, options = {}) {
  const quiet = options.quiet === true;
  if (!quiet) setWorkerUpdateBusy(card, true, "check-update");
  try {
    const data = await apiJson(`/api/equipment/windows/workers/${encodeURIComponent(candidateAlias)}/update`);
    renderWorkerUpdateState(card, data);
    if (!quiet) writeLog(data);
    return data;
  } catch (err) {
    const failure = { ok: false, status: "unreachable", message: err.message };
    renderWorkerUpdateState(card, failure);
    if (!quiet) writeLog(failure);
    return failure;
  } finally {
    if (!quiet) setWorkerUpdateBusy(card, false);
  }
}

async function pollWorkerUpdate(candidateAlias, card, expectedVersion = "") {
  for (let attempt = 0; attempt < 20; attempt += 1) {
    await new Promise((resolve) => window.setTimeout(resolve, 2000));
    const status = await checkWorkerUpdate(candidateAlias, card, { quiet: true });
    if (status.ok && (!expectedVersion || status.current_version === expectedVersion || status.status === "rolled_back")) {
      setWorkerUpdateBusy(card, false);
      writeLog(status);
      return;
    }
  }
  setWorkerUpdateBusy(card, false);
  writeLog({ ok: false, status: "waiting", message: `Worker ${candidateAlias} has not returned yet. Use Check Update to retry.` });
}

async function applyWorkerUpdate(candidateAlias, card) {
  if (!window.confirm(`Update Saved Worker "${candidateAlias}"? Active recordings must be stopped first.`)) return;
  setWorkerUpdateBusy(card, true, "apply-update");
  try {
    const data = await apiJson(`/api/equipment/windows/workers/${encodeURIComponent(candidateAlias)}/update`, { method: "POST", body: "{}" });
    renderWorkerUpdateState(card, data);
    writeLog(data);
    if (!data.ok) {
      setWorkerUpdateBusy(card, false);
      return;
    }
    pollWorkerUpdate(candidateAlias, card, String(data.target_version || ""));
  } catch (err) {
    renderWorkerUpdateState(card, { ok: false, status: "failed", message: err.message });
    writeLog({ ok: false, status: "failed", message: err.message });
    setWorkerUpdateBusy(card, false);
  }
}

async function rollbackWorkerUpdate(candidateAlias, card) {
  if (!window.confirm(`Roll back Saved Worker "${candidateAlias}" to its latest verified backup?`)) return;
  setWorkerUpdateBusy(card, true, "rollback-update");
  try {
    const data = await apiJson(`/api/equipment/windows/workers/${encodeURIComponent(candidateAlias)}/rollback`, { method: "POST", body: "{}" });
    renderWorkerUpdateState(card, data);
    writeLog(data);
    if (!data.ok) {
      setWorkerUpdateBusy(card, false);
      return;
    }
    pollWorkerUpdate(candidateAlias, card);
  } catch (err) {
    renderWorkerUpdateState(card, { ok: false, status: "failed", message: err.message });
    writeLog({ ok: false, status: "failed", message: err.message });
    setWorkerUpdateBusy(card, false);
  }
}

async function scanNetwork() {
  setBusy(btnScan, true);
  try {
    const data = await apiJson("/api/equipment/windows/discover", {
      method: "POST",
      body: JSON.stringify({
        subnet: subnetInput ? subnetInput.value.trim() : "",
        port: Number(portInput ? portInput.value : 8765) || 8765,
      }),
    });
    renderCandidates(data.candidates || []);
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnScan, false);
  }
}

async function saveCandidate(candidate, aliasValue, pairingCodeValue) {
  const pairingCode = String(pairingCodeValue || "").trim();
  if (!/^\d{4}$/.test(pairingCode)) {
    writeLog({ ok: false, failure_code: "PYAUTOGUI_PAIRING_CODE_INVALID", message: "Enter the four-digit code shown on the Windows bridge." });
    return;
  }
  let candidateAlias = String(aliasValue || "").trim();
  if (!candidateAlias) {
    const host = String(candidate.host || "windows").replace(/[^a-zA-Z0-9_.-]/g, "_");
    candidateAlias = window.prompt("Save this bridge candidate as:", `windows_${host}`) || "";
  }
  candidateAlias = candidateAlias.trim();
  if (!candidateAlias) {
    writeLog({ ok: false, failure_code: "PYAUTOGUI_CANDIDATE_ALIAS_REQUIRED", message: "Candidate alias is required." });
    return;
  }
  const data = await apiJson("/api/equipment/windows/pair", {
    method: "POST",
    body: JSON.stringify({
      candidate_alias: candidateAlias,
      host: candidate.host || "",
      bridge_url: candidate.bridge_url,
      port: candidate.port || Number(portInput ? portInput.value : 8765) || 8765,
      pairing_code: pairingCode,
      allow_live_execute: true,
    }),
  });
  if (!data.ok) {
    writeLog(data);
    return data;
  }
  setConnectionStatus(data);
  writeLog(data);
  renderCandidates([]);
  return data;
}

async function selectSavedCandidate(candidateAlias, button = null) {
  if (button) {
    button.disabled = true;
    button.textContent = "Selecting...";
  }
  try {
    const data = await apiJson("/api/equipment/windows/select", {
      method: "POST",
      body: JSON.stringify({ candidate_alias: candidateAlias }),
    });
    confirmCandidateSelection(data, candidateAlias);
    setConnectionStatus(data);
    writeLog(data);
    setActionStatus("Bridge selected", `${candidateAlias} · ${data.bridge_url || "saved candidate"}`, "ok");
    await Promise.all([
      refreshConfig({ logResult: false }),
      loadEquipmentProfileState(),
    ]);
    await refreshWorkerRecordings().catch((err) => {
      writeLog({
        ok: false,
        status: "recording_list_unavailable",
        failure_code: "PYAUTOGUI_RECORDING_LIST_FAILED",
        message: err.message,
      });
    });
  } catch (err) {
    writeLog({
      ok: false,
      status: "failed",
      failure_code: "PYAUTOGUI_CANDIDATE_SELECTION_FAILED",
      message: err.message,
    });
  } finally {
    if (button && button.isConnected && !button.closest(".equipment-candidate-card.selected")) {
      button.disabled = false;
      button.textContent = "Select";
    }
  }
}

async function deleteSavedCandidate(candidateAlias) {
  const confirmed = window.confirm(`Delete saved PyAutoGUI bridge candidate "${candidateAlias}"?`);
  if (!confirmed) return;
  const data = await apiJson("/api/equipment/windows/delete", {
    method: "POST",
    body: JSON.stringify({ candidate_alias: candidateAlias }),
  });
  setConnectionStatus(data);
  writeLog(data);
}

async function testSelected() {
  setBusy(btnTest, true);
  try {
    const data = await apiJson("/api/equipment/windows/test", { method: "POST", body: "{}" });
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnTest, false);
  }
}

async function runProgram1() {
  const confirmed = window.confirm("program1 demo will briefly move the mouse on the selected Windows PC. Continue?");
  if (!confirmed) return;
  setBusy(btnProgram1, true);
  try {
    const data = await apiJson("/api/equipment/windows/run-program", {
      method: "POST",
      body: JSON.stringify({ program_id: "program1", command: "program1 실행", confirm_execute: true }),
    });
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnProgram1, false);
  }
}

function parseOptionalJson(text, label) {
  const raw = String(text || "").trim();
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error(`${label} must be a JSON object.`);
    }
    return parsed;
  } catch (err) {
    throw new Error(`${label} JSON parse failed: ${err.message}`);
  }
}

function mergeLocatorOverride(locatorName, locator) {
  if (!utmLocatorsInput || !locatorName || !locator || typeof locator !== "object") return;
  const current = parseOptionalJson(utmLocatorsInput.value, "Locator override");
  current[locatorName] = locator;
  utmLocatorsInput.value = JSON.stringify(current, null, 2);
}

function collectUtmProfilePayload() {
  const locators = parseOptionalJson(utmLocatorsInput ? utmLocatorsInput.value : "", "Locator override");
  const targetWindow = utmTargetWindowInput ? utmTargetWindowInput.value.trim() : "";
  const payload = {
    program_id: locatorProgramInput ? locatorProgramInput.value.trim() || "utm_compression_start_v1" : "utm_compression_start_v1",
    require_window_focus: Boolean(utmRequireFocusInput && utmRequireFocusInput.checked),
    manual_save_required_if_no_artifact: !utmManualSaveInput || utmManualSaveInput.checked,
    require_screen_assertions: Boolean(utmRequireScreenInput && utmRequireScreenInput.checked),
    simulate_utm_protocol: Boolean(utmSimulateInput && utmSimulateInput.checked),
    export_glob: utmExportGlobInput ? utmExportGlobInput.value.trim() || "*.csv" : "*.csv",
    robot_entry_clearance_mm: Number(utmRobotEntryClearanceInput ? utmRobotEntryClearanceInput.value : 150) || 150,
    artifact_timeout_s: Number(utmTimeoutInput ? utmTimeoutInput.value : 60) || 60,
    stable_for_sec: Number(utmStableInput ? utmStableInput.value : 2.0) || 2.0,
    expected_export_path: utmExpectedExportPathInput ? utmExpectedExportPathInput.value.trim() : "",
    locators,
  };
  if (targetWindow) {
    if (targetWindow.startsWith("regex:")) payload.target_window_regex = targetWindow.slice(6).trim();
    else payload.target_window = targetWindow;
  }
  return payload;
}

function hydrateUtmProfile(data) {
  const profile = data && data.profile && typeof data.profile === "object" ? data.profile : data;
  if (!profile || typeof profile !== "object") return;
  if (locatorProgramInput && profile.program_id) locatorProgramInput.value = profile.program_id;
  if (utmExportGlobInput && profile.export_glob) utmExportGlobInput.value = profile.export_glob;
  if (utmRobotEntryClearanceInput && profile.robot_entry_clearance_mm) {
    utmRobotEntryClearanceInput.value = profile.robot_entry_clearance_mm;
  }
  if (utmTimeoutInput && profile.artifact_timeout_s) utmTimeoutInput.value = profile.artifact_timeout_s;
  if (utmStableInput && profile.stable_for_sec) utmStableInput.value = profile.stable_for_sec;
  if (utmExpectedExportPathInput && profile.expected_export_path) utmExpectedExportPathInput.value = profile.expected_export_path;
  if (utmTargetWindowInput) {
    utmTargetWindowInput.value = "";
    if (profile.target_window_regex) utmTargetWindowInput.value = `regex:${profile.target_window_regex}`;
    else if (profile.target_window) utmTargetWindowInput.value = profile.target_window;
  }
  if (utmRequireFocusInput && Object.prototype.hasOwnProperty.call(profile, "require_window_focus")) {
    utmRequireFocusInput.checked = Boolean(profile.require_window_focus);
  }
  if (utmManualSaveInput && Object.prototype.hasOwnProperty.call(profile, "manual_save_required_if_no_artifact")) {
    utmManualSaveInput.checked = Boolean(profile.manual_save_required_if_no_artifact);
  }
  if (utmRequireScreenInput && Object.prototype.hasOwnProperty.call(profile, "require_screen_assertions")) {
    utmRequireScreenInput.checked = Boolean(profile.require_screen_assertions);
  }
  if (utmSimulateInput && Object.prototype.hasOwnProperty.call(profile, "simulate_utm_protocol")) {
    utmSimulateInput.checked = Boolean(profile.simulate_utm_protocol);
  }
  if (utmLocatorsInput) {
    utmLocatorsInput.value = JSON.stringify(profile.locators || {}, null, 2);
  }
  if (utmProfileStatus) {
    const source = data && data.source ? data.source : "active";
    const path = data && data.profile_memory_path ? data.profile_memory_path : "memory/equipment_utm_profile.json";
    utmProfileStatus.textContent = `UTM profile ${source} · ${path}`;
  }
}

function openSelectedBridgeGui() {
  window.open(`/equipment/windows/console?profile_id=${encodeURIComponent(selectedEquipmentProfileId)}`, "_blank", "noopener,noreferrer");
  setActionStatus("Remote GUI opened", "Opened locally; bridge connectivity is checked only when a console action is requested.", "ok");
}

async function checkReadiness() {
  setBusy(btnReadiness, true);
  try {
    const data = await apiJson("/api/equipment/windows/readiness");
    renderUtmReadiness(data);
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnReadiness, false);
  }
}

function validationEvidenceQuery() {
  const promotion = latestUtmLiveValidation.runtime_promotion;
  if (promotion?.evidence_scope !== "standalone") return "";
  if (!promotion.evidence_id) throw new Error("The experiment changed. Open the saved validation report.");
  return "?run_id=" + encodeURIComponent(promotion.evidence_id);
}

async function checkEvidenceAudit() {
  setBusy(btnEvidenceAudit, true);
  try {
    const data = await apiJson("/api/equipment/windows/evidence-audit" + validationEvidenceQuery());
    renderUtmEvidenceAudit(data);
    if (data.request_audit_log) renderRequestAudit(data.request_audit_log);
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnEvidenceAudit, false);
  }
}

async function buildProofPackage() {
  setBusy(btnProofPackage, true);
  try {
    const data = await apiJson("/api/equipment/windows/proof-package" + validationEvidenceQuery());
    if (data.evidence_audit) renderUtmEvidenceAudit(data.evidence_audit);
    if (data.evidence_audit && data.evidence_audit.request_audit_log) renderRequestAudit(data.evidence_audit.request_audit_log);
    const artifact = data.package_artifact && typeof data.package_artifact === "object" ? data.package_artifact : {};
    if (artifact.path) {
      latestProofPackagePath = String(artifact.path);
      if (utmEvidenceDetail) utmEvidenceDetail.textContent = `${utmEvidenceDetail.textContent} · proof_package=${artifact.path}`;
      renderProofPackageVerification({ status: "ready_to_verify", warnings: ["PROOF_PACKAGE_VERIFY_NOT_RUN"], package_artifact: artifact });
    }
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnProofPackage, false);
  }
}

async function verifyProofPackage() {
  setBusy(btnVerifyProofPackage, true);
  try {
    const data = await apiJson("/api/equipment/windows/proof-package/verify", {
      method: "POST",
      body: JSON.stringify({ path: latestProofPackagePath, use_current: !latestProofPackagePath }),
    });
    renderProofPackageVerification(data);
    writeLog(data);
  } catch (err) {
    const data = { ok: false, status: "failed", failure_code: "PROOF_PACKAGE_VERIFY_REQUEST_FAILED", error: err.message };
    renderProofPackageVerification(data);
    writeLog(data);
  } finally {
    setBusy(btnVerifyProofPackage, false);
  }
}

async function runCompletionAudit() {
  setBusy(btnCompletionAudit, true);
  try {
    const data = await apiJson("/api/equipment/windows/completion-audit", {
      method: "POST",
      body: JSON.stringify({ path: latestProofPackagePath, use_current: !latestProofPackagePath, latest: !latestProofPackagePath }),
    });
    renderCompletionAudit(data);
    writeLog(data);
  } catch (err) {
    const data = { ok: false, status: "failed", failure_code: "COMPLETION_AUDIT_REQUEST_FAILED", error: err.message };
    renderCompletionAudit(data);
    writeLog(data);
  } finally {
    setBusy(btnCompletionAudit, false);
  }
}

async function checkRequestLog() {
  const confirmed = window.confirm("Load the live Windows bridge request log? This is non-actuating and does not start UTM motion.");
  if (!confirmed) return;
  setBusy(btnRequestLog, true);
  try {
    const data = await apiJson("/api/equipment/windows/request-log", {
      method: "POST",
      body: JSON.stringify({ runtime_mode: "live", confirm_live: true }),
    });
    renderRequestAudit(data);
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnRequestLog, false);
  }
}


async function runLivePreflight() {
  const includeScreenshot = Boolean(livePreflightScreenshotInput && livePreflightScreenshotInput.checked);
  const confirmed = window.confirm(
    includeScreenshot
      ? "Run live preflight without equipment motion and capture one Windows screenshot?"
      : "Run live preflight without equipment motion? This calls health, programs, and locator listing only."
  );
  if (!confirmed) return;
  setBusy(btnLivePreflight, true);
  try {
    const data = await apiJson("/api/equipment/windows/live-preflight", {
      method: "POST",
      body: JSON.stringify({ confirm_preflight: true, include_locators: true, include_screenshot: includeScreenshot, include_request_log: true }),
    });
    renderUtmReadiness({ ...(data.passive_readiness || {}), status: data.status, blockers: data.blockers || [], warnings: data.warnings || [] });
    renderRequestAudit(data.request_log || data.request_audit_log || {});
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnLivePreflight, false);
  }
}

function renderVisionProofDraft(data, { fillInput = false } = {}) {
  const draft = data && typeof data === "object" ? data : {};
  latestVisionProofDraft = draft;
  const proof = draft.vision_proof && typeof draft.vision_proof === "object" ? draft.vision_proof : {};
  if (fillInput && liveVisionProofInput && Object.keys(proof).length) {
    liveVisionProofInput.value = JSON.stringify(proof, null, 2);
  }
  if (utmLiveValidationGates && draft.status) {
    const blockers = Array.isArray(draft.blockers) ? draft.blockers.filter(Boolean) : [];
    const frames = proof.evidence && Array.isArray(proof.evidence.frame_ids) ? proof.evidence.frame_ids.length : 0;
    utmLiveValidationGates.textContent = `Vision proof draft: ${draft.status} · frames=${frames} · ${blockers.length ? `blockers=${blockers.join(", ")}` : "ready for operator review"}`;
  }
}

async function loadVisionProofDraft() {
  setBusy(btnVisionProofDraft, true);
  try {
    const data = await apiJson("/api/equipment/windows/vision-proof-draft", {
      method: "POST",
      body: "{}",
    });
    renderVisionProofDraft(data, { fillInput: true });
    writeLog(data);
  } catch (err) {
    const data = { ok: false, status: "failed", failure_code: "VISION_PROOF_DRAFT_REQUEST_FAILED", error: err.message };
    renderVisionProofDraft(data);
    writeLog(data);
  } finally {
    setBusy(btnVisionProofDraft, false);
  }
}

async function buildLiveValidationReport() {
  const includeScreenshot = Boolean(livePreflightScreenshotInput && livePreflightScreenshotInput.checked);
  const confirmed = window.confirm(
    includeScreenshot
      ? "Build a non-actuating live validation report and capture one Windows screenshot? /execute will not be sent."
      : "Build a non-actuating live validation report? This checks live health, programs, and request audit only."
  );
  if (!confirmed) return;
  setBusy(btnLiveValidation, true);
  try {
    const data = await apiJson("/api/equipment/windows/live-validation", {
      method: "POST",
      body: JSON.stringify(collectLiveValidationPayload({ physical: false })),
    });
    renderUtmLiveValidation(data);
    writeLog(data);
  } catch (err) {
    const data = { ok: false, status: "failed", failure_code: "LIVE_VALIDATION_REQUEST_FAILED", error: err.message };
    renderUtmLiveValidation(data);
    writeLog(data);
  } finally {
    setBusy(btnLiveValidation, false);
  }
}

function collectLiveValidationPayload({ physical = false } = {}) {
  const profile = collectUtmProfilePayload();
  const payload = {
    ...profile,
    program_id: profile.program_id || (locatorProgramInput ? locatorProgramInput.value.trim() || "utm_compression_start_v1" : "utm_compression_start_v1"),
    include_screenshot: Boolean(livePreflightScreenshotInput && livePreflightScreenshotInput.checked),
  };
  if (physical) {
    payload.confirm_live_execute = true;
    payload.confirm_physical_setup_safe = Boolean(livePhysicalSafeInput && livePhysicalSafeInput.checked);
    payload.command = "Run physical UTM validation protocol and export CSV";
    payload.vision_proof = parseOptionalJson(liveVisionProofInput ? liveVisionProofInput.value : "", "Vision proof");
  } else {
    payload.confirm_non_actuating = true;
  }
  return payload;
}

async function runPhysicalLiveValidation() {
  if (!livePhysicalSafeInput || !livePhysicalSafeInput.checked) {
    writeLog({ ok: false, status: "blocked", failure_code: "PHYSICAL_UTM_SETUP_CONFIRMATION_REQUIRED", message: "Check Physical UTM setup safe before running physical validation." });
    return;
  }
  const confirmed = window.confirm("This will send /execute to the selected Windows UTM bridge. Continue only if the real UTM fixture, specimen, Vision path, and operator safety state are ready.");
  if (!confirmed) return;
  setBusy(btnLivePhysicalValidation, true);
  try {
    const data = await apiJson("/api/equipment/windows/live-validation", {
      method: "POST",
      body: JSON.stringify(collectLiveValidationPayload({ physical: true })),
    });
    latestProofPackagePath = "";
    renderUtmLiveValidation(data);
    if (data.request_audit_log) renderRequestAudit(data.request_audit_log);
    writeLog(data);
  } catch (err) {
    const data = { ok: false, status: "failed", failure_code: "PHYSICAL_LIVE_VALIDATION_REQUEST_FAILED", error: err.message };
    renderUtmLiveValidation(data);
    writeLog(data);
  } finally {
    setBusy(btnLivePhysicalValidation, false);
  }
}

async function loadUtmProfile() {
  setBusy(btnLoadUtmProfile, true);
  try {
    const data = await apiJson("/api/equipment/windows/utm-profile");
    hydrateUtmProfile(data);
    await checkReadiness();
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnLoadUtmProfile, false);
  }
}

async function saveUtmProfile() {
  setBusy(btnSaveUtmProfile, true);
  try {
    const payload = collectUtmProfilePayload();
    const data = await apiJson("/api/equipment/windows/utm-profile", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    hydrateUtmProfile(data);
    await checkReadiness();
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnSaveUtmProfile, false);
  }
}

function locatorRegion() {
  return [
    Number(locatorXInput ? locatorXInput.value : 0),
    Number(locatorYInput ? locatorYInput.value : 0),
    Number(locatorWidthInput ? locatorWidthInput.value : 0),
    Number(locatorHeightInput ? locatorHeightInput.value : 0),
  ];
}

async function captureScreenshot() {
  const confirmed = window.confirm("Capture the current Windows bridge screen for UTM locator calibration?");
  if (!confirmed) return;
  setBusy(btnScreenshot, true);
  try {
    const data = await apiJson("/api/equipment/windows/screenshot", {
      method: "POST",
      body: JSON.stringify({ checkpoint: "manual_locator_calibration", run_id: "locator-calibration", confirm_capture: true }),
    });
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnScreenshot, false);
  }
}

async function listLocators() {
  setBusy(btnListLocators, true);
  try {
    const data = await apiJson("/api/equipment/windows/locators");
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnListLocators, false);
  }
}

async function captureLocator() {
  const name = locatorNameInput ? locatorNameInput.value.trim() : "";
  const programId = locatorProgramInput ? locatorProgramInput.value.trim() : "utm_compression_start_v1";
  const region = locatorRegion();
  if (!name) {
    writeLog({ ok: false, failure_code: "PYAUTOGUI_LOCATOR_NAME_REQUIRED", message: "Enter locator name." });
    return;
  }
  if (region.some((value) => !Number.isFinite(value)) || region[2] <= 0 || region[3] <= 0) {
    writeLog({ ok: false, failure_code: "PYAUTOGUI_LOCATOR_REGION_INVALID", message: "Enter numeric x/y/width/height values. Width and height must be positive." });
    return;
  }
  const confirmed = window.confirm(`Capture ${name} locator from region [${region.join(", ")}] on the selected Windows PC?`);
  if (!confirmed) return;
  setBusy(btnCaptureLocator, true);
  try {
    const data = await apiJson("/api/equipment/windows/capture-locator", {
      method: "POST",
      body: JSON.stringify({
        program_id: programId || "utm_compression_start_v1",
        name,
        region,
        confidence: Number(locatorConfidenceInput ? locatorConfidenceInput.value : 0.9) || 0.9,
        confirm_capture: true,
      }),
    });
    if (data && data.ok && data.locator_name && data.locator) {
      mergeLocatorOverride(data.locator_name, data.locator);
    }
    writeLog(data);
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnCaptureLocator, false);
  }
}

async function runUtmProtocol() {
  const confirmed = window.confirm("Run the registered UTM protocol on the selected Windows PC. Continue only when the UTM software is ready.");
  if (!confirmed) return;
  setBusy(btnUtm, true);
  try {
    const payload = {
      ...collectUtmProfilePayload(),
      command: "Run UTM compression protocol and export CSV",
      confirm_execute: true,
    };
    if (!Object.keys(payload.locators || {}).length) delete payload.locators;
    const data = await apiJson("/api/equipment/windows/run-program", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const evidenceAudit = await apiJson("/api/equipment/windows/evidence-audit");
    renderUtmEvidenceAudit(evidenceAudit);
    writeLog({ run_result: data, evidence_audit: evidenceAudit });
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnUtm, false);
  }
}

async function runUtmAbort() {
  const confirmed = window.confirm("Dispatch the registered UTM stop/abort recovery macro on the selected Windows PC? Use this only when the UTM setup must be stopped or reset safely.");
  if (!confirmed) return;
  setBusy(btnAbort, true);
  try {
    let cancellation = null;
    try {
      cancellation = await apiJson(`/api/equipment/profiles/${encodeURIComponent(selectedEquipmentProfileId)}/agentic-run/cancel`, {
        method: "POST",
        body: "{}",
      });
    } catch (cancelError) {
      cancellation = { ok: false, error: cancelError.message };
    }
    const targetWindow = utmTargetWindowInput ? utmTargetWindowInput.value.trim() : "";
    const payload = {
      program_id: "utm_stop_or_abort_v1",
      command: "Dispatch UTM stop/abort recovery macro",
      confirm_execute: true,
      require_screen_assertions: false,
      simulate_utm_protocol: false,
    };
    if (targetWindow) {
      if (targetWindow.startsWith("regex:")) payload.target_window_regex = targetWindow.slice(6).trim();
      else payload.target_window = targetWindow;
    }
    const data = await apiJson("/api/equipment/windows/run-program", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const requestAudit = await apiJson("/api/equipment/windows/request-log", {
      method: "POST",
      body: JSON.stringify({ runtime_mode: "live", confirm_live: true }),
    });
    renderRequestAudit(requestAudit);
    if (cancellation?.ok === false) {
      setActionStatus("Recovery dispatched; Agentic cancellation unconfirmed", cancellation.error, "blocked");
    }
    writeLog({ agentic_cancellation: cancellation, abort_result: data, request_audit: requestAudit });
  } catch (err) {
    writeLog({ ok: false, error: err.message });
  } finally {
    setBusy(btnAbort, false);
  }
}

rememberButtonLabels();
if (btnNewProfile) btnNewProfile.addEventListener("click", createEquipmentProfile);
if (profileNameInput) profileNameInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.isComposing) {
    event.preventDefault();
    createEquipmentProfile();
  }
});
if (btnApplyProfile) btnApplyProfile.addEventListener("click", applyEquipmentProfile);
if (btnDeleteProfile) btnDeleteProfile.addEventListener("click", deleteEquipmentProfile);
if (btnSaveComputerUseSettings) btnSaveComputerUseSettings.addEventListener("click", saveComputerUseSettings);
document.querySelectorAll("[data-equipment-proxy]").forEach((proxy) => {
  proxy.addEventListener("click", () => {
    const targetId = proxy.getAttribute("data-equipment-proxy");
    const target = targetId ? document.getElementById(targetId) : null;
    if (!target || target.disabled) return;
    target.click();
  });
});
if (btnScan) btnScan.addEventListener("click", scanNetwork);
if (btnRefresh) btnRefresh.addEventListener("click", refreshConfig);
if (btnTest) btnTest.addEventListener("click", testSelected);
if (btnProgram1) btnProgram1.addEventListener("click", runProgram1);
if (btnScreenshot) btnScreenshot.addEventListener("click", captureScreenshot);
if (btnListLocators) btnListLocators.addEventListener("click", listLocators);
if (btnCaptureLocator) btnCaptureLocator.addEventListener("click", captureLocator);
if (btnLoadUtmProfile) btnLoadUtmProfile.addEventListener("click", loadUtmProfile);
if (btnSaveUtmProfile) btnSaveUtmProfile.addEventListener("click", saveUtmProfile);
if (btnOpenBridgeGui) btnOpenBridgeGui.addEventListener("click", openSelectedBridgeGui);
if (btnLocalStart) btnLocalStart.addEventListener("click", () => runLocalBridgeAction("start"));
if (btnLocalStop) btnLocalStop.addEventListener("click", () => runLocalBridgeAction("stop"));
if (btnLocalHealth) btnLocalHealth.addEventListener("click", () => runLocalBridgeAction("health"));
if (btnLocalSelect) btnLocalSelect.addEventListener("click", () => runLocalBridgeAction("select"));
if (btnReadiness) btnReadiness.addEventListener("click", checkReadiness);
if (btnLivePreflight) btnLivePreflight.addEventListener("click", runLivePreflight);
if (btnLiveValidation) btnLiveValidation.addEventListener("click", buildLiveValidationReport);
if (btnVisionProofDraft) btnVisionProofDraft.addEventListener("click", loadVisionProofDraft);
if (btnLivePhysicalValidation) btnLivePhysicalValidation.addEventListener("click", runPhysicalLiveValidation);
if (btnEvidenceAudit) btnEvidenceAudit.addEventListener("click", checkEvidenceAudit);
if (btnProofPackage) btnProofPackage.addEventListener("click", buildProofPackage);
if (btnVerifyProofPackage) btnVerifyProofPackage.addEventListener("click", verifyProofPackage);
if (btnCompletionAudit) btnCompletionAudit.addEventListener("click", runCompletionAudit);
if (btnRequestLog) btnRequestLog.addEventListener("click", checkRequestLog);
if (btnUtm) btnUtm.addEventListener("click", runUtmProtocol);
if (btnAbort) btnAbort.addEventListener("click", runUtmAbort);
if (btnProfilePreflight) btnProfilePreflight.addEventListener("click", () => runEquipmentProfileAction("preflight", btnProfilePreflight));
if (btnProfileTest) btnProfileTest.addEventListener("click", () => runEquipmentProfileAction("test", btnProfileTest));
if (btnAgenticRun) btnAgenticRun.addEventListener("click", () => runEquipmentProfileAction("agentic-live", btnAgenticRun));
if (btnAgenticStop) btnAgenticStop.addEventListener("click", stopAgenticProgress);
if (btnImportRecording) btnImportRecording.addEventListener("click", importEquipmentRecording);
if (btnRefreshRecordings) btnRefreshRecordings.addEventListener("click", refreshWorkerRecordings);
if (btnStopSkillAuthoring) btnStopSkillAuthoring.addEventListener("click", stopSkillAuthoring);
if (btnSkillStoryboardPrevious) btnSkillStoryboardPrevious.addEventListener("click", () => loadSkillStoryboardPage(skillStoryboardJobId, Math.max(0, skillStoryboardCursor - 1)));
if (btnSkillStoryboardNext) btnSkillStoryboardNext.addEventListener("click", () => loadSkillStoryboardPage(skillStoryboardJobId, skillStoryboardNextCursor));
if (btnSkillRefresh) btnSkillRefresh.addEventListener("click", refreshEquipmentSkills);
if (btnSkillWorkflowEditor) btnSkillWorkflowEditor.addEventListener("click", openSelectedSkillWorkflowEditor);
if (btnSkillDeploy) btnSkillDeploy.addEventListener("click", startSkillDeployment);
if (btnStopSkillDeployment) btnStopSkillDeployment.addEventListener("click", stopSkillDeployment);
if (btnOpenEquipmentAgentManager) btnOpenEquipmentAgentManager.addEventListener("click", () => {
  window.open(`/equipment/agent-manager?profile_id=${encodeURIComponent(selectedEquipmentProfileId)}`, "_blank", "noopener,noreferrer");
});

Promise.all([
  refreshConfig().then(() => selectedBridgeId ? refreshWorkerRecordings().catch(() => null) : null),
  refreshLocalBridgeStatus(),
  loadEquipmentProfileState(),
  loadEquipmentSkillFlow(),
  refreshAgenticRunCapability(),
  refreshEquipmentRuntime(),
  refreshEquipmentSkills(),
  restoreSkillAuthoringJob(),
  restoreSkillStoryboard(),
  restoreSkillDeploymentJob(),
]).catch((err) => writeLog({ ok: false, error: err.message }));

window.setInterval(() => {
  if (document.hidden) return;
  refreshEquipmentRuntime().catch(() => {});
  refreshEquipmentSkillFlowRuntime().catch(() => {
    equipmentSkillFlowReadiness = {};
    renderEquipmentSkillFlow();
  });
}, 3000);

window.setInterval(() => {
  if (document.hidden || !selectedBridgeId) return;
  refreshWorkerRecordings({ silent: true }).catch(() => {});
}, RECORDING_LIST_REFRESH_MS);
