(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.ATREquipmentBranchModules = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
    ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
  const terminals = {__stopped__: "Stop without result", __blocked__: "Keep stopped"};
  const title = block => block.agentic?.task || block.label || block.id;
  const available = (modules, blockId) => modules.filter(m => !m.targets || m.targets[blockId]?.length);
  function nextModule(block, modules) {
    return available(modules, block.id).find(m => !(block.branches || []).some(b => b.condition === m.condition));
  }
  function renderSlot(block, modules, targets) {
    const choices = available(modules, block.id);
    const branches = block.branches || [];
    if (!choices.length && !branches.length) return "";
    const options = targets[block.id] || [];
    return `<section class="equipment-branch-slot" data-block-id="${esc(block.id)}" aria-label="Conditional branches">
      <header><strong>Conditional branches</strong><button type="button" data-add-branch${nextModule(block, modules) ? "" : " disabled"}>+ Add module</button></header>
      <p>Otherwise, continue the normal flow.</p>
      ${branches.map((branch, index) => {
        const definition = choices.find(m => m.condition === branch.condition) || {};
        return `<div class="equipment-branch-assembly${branch.enabled === false ? " is-disabled" : ""}" data-branch-index="${index}">
          <section class="equipment-branch-node source"><small>SOURCE STEP</small><strong>${esc(title(block))}</strong></section>
          <span class="equipment-branch-arrow" aria-hidden="true">→</span>
          <section class="equipment-branch-node condition">
            <header><small>BRANCH MODULE · ${esc(definition.version || "1.0.0")}</small><label class="equipment-branch-toggle"><input type="checkbox" data-branch-field="enabled"${branch.enabled !== false ? " checked" : ""}>Enabled</label></header>
            <label>Branch name<input maxlength="160" data-branch-field="label" value="${esc(branch.label || "")}" placeholder="${esc(definition.label || "Conditional branch")}"></label>
            <label>Condition module<select data-branch-field="condition">${choices.map(m => `<option value="${esc(m.condition)}"${branch.condition === m.condition ? " selected" : ""}>${esc(m.label)}</option>`).join("")}</select></label>
            <small>${esc(definition.description || "Registered condition")}</small>
          </section>
          <span class="equipment-branch-arrow" aria-hidden="true">→</span>
          <section class="equipment-branch-node target"><small>WHEN TRUE</small>
            <label>Connect to<select data-branch-field="target">${options.map(t => `<option value="${esc(t.target)}"${branch.target === t.target ? " selected" : ""}>${esc(t.label)}</option>`).join("")}</select></label>
            <button type="button" data-remove-branch="${index}">Remove module</button>
          </section>
        </div>`;
      }).join("")}
      ${branches.length ? "" : '<p class="equipment-branch-empty">No branch module connected.</p>'}
    </section>`;
  }
  function renderEditor(flow, modules, targets) {
    return (flow.blocks || []).map(block => renderSlot(block, modules, targets)).join("")
      || '<p>No branch modules are available for this equipment.</p>';
  }
  function renderProgress(flow, modules, execution = {}) {
    const blocks = flow.blocks || [];
    const lanes = blocks.flatMap(block => (block.branches || []).map((branch, index) => {
      const definition = modules.find(m => m.condition === branch.condition) || {};
      const target = blocks.find(b => b.id === branch.target);
      const taken = (execution.transitions || []).some(t => t.node_id === `${block.id}.branch` && t.outcome === branch.condition);
      return `<div class="equipment-branch-lane${taken ? " is-taken" : ""}${branch.enabled === false ? " is-disabled" : ""}" data-branch-lane="${esc(block.id)}:${index}">
        <span class="equipment-flow-node"><strong title="${esc(title(block))}">${esc(title(block))}</strong><small>Source step</small></span>
        <button type="button" class="equipment-flow-node branch" data-open-branch-builder="${esc(block.id)}"><strong>${esc(branch.label || definition.label || branch.condition)}</strong><small>${branch.enabled === false ? "Disabled" : taken ? "Branch taken" : "Condition module"}</small></button>
        <span class="equipment-flow-node"><strong title="${esc(target ? title(target) : terminals[branch.target] || branch.target)}">${esc(target ? title(target) : terminals[branch.target] || branch.target)}</strong><small>${target ? "Connected step" : "Terminal"}</small></span>
      </div>`;
    }));
    if (!lanes.length && !modules.length) return "";
    return `<section class="equipment-branch-routes"><header><strong>Conditional routes</strong><button type="button" data-open-branch-builder="">Assemble branches</button></header>${lanes.join("") || '<p>No branch modules connected.</p>'}</section>`;
  }
  return {available, nextModule, renderSlot, renderEditor, renderProgress};
});
