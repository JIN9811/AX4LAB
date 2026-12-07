# Equipment Skill teaching and inverse reconstruction

The teaching path authors **draft Progress**, using demonstrations, published manual evidence, and chronological expert coaching. It does not operate equipment, deploy Skills, or modify an operational Flow. The Expert Teaching GUI at `/equipment/teaching` and API clients use the same service. Open it from Skill Recording or Agent Manager.

The GUI imports a source scenario JSON, lists saved sessions, shows evidence and active/superseded coaching, generates against an explicit model, and downloads drafts or disabled Flow previews. Import does not attach a private reference; benchmark references are supplied separately through the API. Existing executable action primitives must be available as declared operations; this is Progress composition rather than learning unknown click locators from scratch.

## Source and reference separation

`Scenario` contains source evidence, optional hashed images, coaching, available semantic operations, writable parameter IDs, policy definitions, and optional symbolic state contracts. The output is a typed `ProgressDraft`: ordered steps, branches, cited policies, editable parameters, and unresolved evidence gaps.

An optional private reference is stored separately. `build_prompt(Scenario)` cannot take a reference. Model requests receive source input and an output schema only. Reference checks happen after generation. Each attempt preserves the exact prompt, raw structured output, model identity, usage, source hash, and evaluation. Failed calls remain failed attempts and never fall back to a different model.

The prompt projects evidence IDs to short aliases and restores exact original IDs after generation. Unknown IDs remain unknown and fail validation; no fuzzy citation repair is performed. Evidence content, images, active coaching and superseded instructions are retained. Artifact hashes and duplicate copies of active coaching are kept in storage rather than repeated in the model text. The saved prompt includes the alias map for audit, outside the text sent to the model.

Before reference evaluation, a bounded source-contract review may request one correction from the same target. It uses only schema/contract errors and policies omitted without an evidence-gap explanation. The private reference and reference comparison results never enter this request. The first response and correction prompt are retained separately, and model metadata records both rounds. A remaining defect stays visible as a failed comparison; no output is silently replaced with the reference.

Both raw rounds are retained, and a target/model identity change between rounds fails the attempt. Native Ollama review sends the rejected JSON as an assistant turn and the source-only correction request as a new user turn; the original source/images stay in the first user turn. This avoids asking the model to copy a draft embedded inside one long request. Other backends retain the equivalent flattened source/review text through their existing client interface. Native Ollama also receives the same Pydantic output schema in the `format` field, following [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs). The prompt and decoder therefore share the allowed JSON fields; source-state validation still checks behavior after generation. Malformed model containers are passed through to schema validation and the bounded correction path. Operational primitives must describe their boundaries explicitly: for example, selecting a preset and clicking Return are separate operations. The capability catalog is input evidence, not an ordered reference Flow.

An operation can declare `requires` and `effects` maps, with literal JSON values or `{"$argument":"preset"}` bindings to a declared argument. `Scenario.initial_state` establishes abstract facts; `outcomes` declares the required terminal and facts for normal/no-contact completion. The source-only validator traces both paths before private comparison. It reports missing prerequisites, mismatched preset selection, and incorrect no-result terminals to the bounded review. The optional `condition_requirements` map declares which facts must be established before a branch can be evaluated. The latched `no_contact` condition cannot be changed by an operation. QM100T requires observed termination before this branch, invalidates START readiness after Return, and ends a single-cycle plan at next-trial preparation. State checks are symbolic planning checks, not device observations or proof that an action succeeds. The QM100T adapter exposes an unordered `authoring_contract()`; scenarios can edit these facts for other task requirements without changing a live Flow.

Expert coaching has stable IDs. New coaching may explicitly supersede earlier coaching. The authoring input distinguishes active instructions from history; validation rejects citations to superseded instructions. Updates require the expected revision. Historical results become stale when later coaching is saved.

## HTTP API

All paths below start with `/api/equipment/teaching`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/targets` | Explicit model targets, with no automatic fallback |
| GET | `/sessions` | Recent authoring sessions and attempt status |
| POST | `/sessions` | Create a separate authoring session (`scenario`, optional private `reference`) |
| GET | `/sessions/{id}` | Revision and attempt status |
| GET | `/sessions/{id}/source` | Source-only scenario |
| POST | `/sessions/{id}/coach` | Add coaching with `expected_revision` |
| POST | `/sessions/{id}/generate` | Generate and evaluate a draft with an explicit model target |
| GET | `/sessions/{id}/attempts/{attempt}` | Draft, comparison and provenance |
| GET | `/sessions/{id}/attempts/{attempt}/flow-preview` | Compose a disabled Flow using installed Skill bindings |

Create a session by POSTing:

```json
{
  "scenario": {
    "title": "Operator teaching session",
    "profile_id": "device-profile",
    "evidence": [{"id": "demo-1", "kind": "demonstration", "content": "Observed operator steps..."}],
    "coaching": [{"id": "coach-1", "text": "Expert instruction...", "supersedes": []}],
    "operations": [{"id": "observe", "description": "Observe screen state", "arguments": {}}],
    "parameter_definitions": [],
    "policy_definitions": [],
    "images": []
  }
}
```

Images contain `source_id`, `mime_type`, `data_base64`, and SHA-256. Their source ID must identify supplied evidence. Text and image payloads are separated before inference, and bytes are hash-checked. The caller owns source selection and provenance; API intake does not create provenance for missing observations.

Generate with `{"expected_revision":1,"target":"api-main"}`. The endpoint currently holds the HTTP request until generation completes; allow up to the configured model timeout. Session status can be read concurrently. There is no execute or deploy endpoint.

Coach with:

```json
{"expected_revision":1,"coaching":{"id":"coach-2","text":"Use the revised instruction.","supersedes":["coach-1"]}}
```

The revision increases to 2. Generate again against revision 2. Changing coaching does not modify existing Skills or a running test. Both Korean and English coaching are accepted; generated step labels use English.

## Existing Skill authoring integration

`POST /api/equipment/skills/{skill_id}/{version}/annotate` accepts optional `teaching_session_id` and `teaching_revision` together with `use_model:true`. The profile and current revision must match. Validated, deployed, or operationally bound Skills are rejected for this teaching path. The existing selected-model annotation process receives active coaching and source evidence; its provenance snapshot retains the teaching context. Before saving, the service rechecks the Skill and locks the expected teaching revision. Concurrent changes require regeneration. The original action-preservation rules still apply. Use a separate draft Skill version when reviewing executable changes.

The new semantic authoring service creates changed Progress proposals separately. Flow previews use the existing Flow normalizer and device-specific binding adapter. They are disabled, not written to the operational FlowStore, and do not apply proposed policy overrides. A passing offline comparison is not a deployment approval or a physical test.

## Evaluation semantics

The evaluator checks declared operations, exact argument types, source references, writable parameter IDs, branch destinations, and cycles. Private references can require exact order or declared functional dependencies. When dependencies are used, the full required operation multiset and all required precedence pairs must match, with repeated operations distinguished by occurrence. Exact order differences are still reported. Branches compare semantic source/destination operations and the executed normal/no-contact paths; moving a step across a branch cannot silently change which operations execute. The current branch contract supports a latched `no_contact` condition. Other condition types require an explicit contract extension.

`equivalence_verified` requires a complete semantic reference (operations, branches, every declared policy and parameter) and all checks passing. A partial reference reports `reference_scope:partial`; its supplied checks can pass without verifying complete equivalence. `physical_validation` and `deployable` remain false. Citation identity is checked; semantic entailment of each citation and the completeness of sampled demonstrations still require review. Missing evidence is preserved in `unresolved` even if all behavioral checks match.

## Model connections

Operational model selections are not changed. Registered endpoints are available as explicit targets. Optional authoring-only endpoints can be placed in `memory/equipment_runtime/skill_teaching_targets.json`, using the endpoint contract plus `protocol` (`openai` or `ollama`) and `context_tokens`. Tokens for API targets come from the existing matching endpoint/API settings and are not returned publicly.

The Ollama adapter sets a per-request context size explicitly and streams the native multimodal chat route, with `thinking:false` and `max_output_tokens:8000` by default for structured draft generation. These authoring-only fields are configurable in the target. The native read timeout is 1200 seconds; OpenAI-compatible calls use 600 seconds. It does not change Ollama server defaults. GPT uses the existing OpenAI backend; OpenAI-compatible targets use the existing vLLM backend. Requested model identity must match exactly or have a dated snapshot suffix; variants such as `-mini` do not pass as the requested model.

Session files live exclusively under `memory/equipment_runtime/skill_teaching`. Protected production Flow and Skill hashes should be verified before and after inverse-reconstruction experiments.
