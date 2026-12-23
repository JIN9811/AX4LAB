// Named input sets cross Live sessions. Reviewed decisions and run recovery do not.
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const modal = byId("research-setups");
  if (!modal) return;
  const api = "/api/planning/setups", library = byId("rs-library"), name = byId("rs-name");
  const feedback = byId("rs-feedback"), current = byId("rs-current"), form = byId("rs-form");
  const syntax = /^\/(?:setup|셋업)(?:\s+(save|load|저장|불러오기)(?:[ \t]+(.+))?)?$/i;
  let state, busy = false, bound, loadingNew = false;

  function element(tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function notify(message, error = false) {
    feedback.toggleAttribute("data-error", error);
    feedback.textContent = message;
  }
  const canSave = data => !!(data && (Object.keys(data.current).length ||
    data.details?.owner_inputs?.length || data.details?.pinned));
  function controls() {
    const hasFields = canSave(state);
    modal.setAttribute("aria-busy", String(busy));
    for (const btn of modal.querySelectorAll("button")) btn.disabled = busy;
    name.disabled = busy || !hasFields;
    byId("rs-save").disabled = name.disabled || !name.value.trim();
  }
  function checkSession(data) {
    if (data.planning_session_id !== (bound || window.ensurePlanningSessionId?.())) {
      throw new Error("The planning session changed. Reload Live to see the current draft.");
    }
  }
  async function request(path, body) {
    const options = {cache:"no-store"};
    if (body) Object.assign(options, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
    const response = await fetch(api + path, options);
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : "Check the name and inputs, then refresh.");
    }
    return data;
  }
  const label = field => field.replaceAll("_", " ").replace(/^[a-z]/, x=>x.toUpperCase());
  function display(value) {
    if (Array.isArray(value)) return value.map(display).join(" · ");
    if (value && typeof value === "object") {
      return Object.entries(value).map(([k,v]) => label(k) + "  " + display(v)).join("\n");
    }
    return String(value);
  }
  function preview(container, inputs, experiment, setup = {}) {
    const graph = setup.graph;
    const drafts = setup.owner_inputs || [];
    if (graph) {
      const version = String(graph.version).replace(/^v/i,"");
      const title = element("p",null,"rs-graph");
      title.append(element("strong","LangGraph"),element("span",graph.name + " · v" + version));
      container.append(title,element("p",graph.nodes+" nodes · "+graph.edges+" edges","rs-counts"));
    }
    const geometry = inputs.existing_specimen ? "Supplied specimen" :
      inputs.specimen_series ? "Specimen series" :
      inputs.geometry_type || inputs.geometry_request?.geometry_id || inputs.design_profile_id || inputs.experiment_domain;
    const size = inputs.specimen_size_mm || inputs.geometry_request?.specimen_size_mm;
    const count = inputs.specimen_count || inputs.specimen_series?.length;
    const printers = inputs.requested_printer;
    const trial = inputs.requested_trial || {};
    const lines = [
      ["rs-summary", [geometry && label(geometry), inputs.material, size && size.join(" × ") + " mm"]],
      ["rs-quantity", [count && count + (count === 1 ? " specimen" : " specimens"),
        inputs.initial_design_size && "LHS " + inputs.initial_design_size,
        count && inputs.initial_design_size && count > inputs.initial_design_size && "BO " + (count - inputs.initial_design_size),
        inputs.parallel_printers && inputs.parallel_printers + (inputs.parallel_printers === 1 ? " printer" : " printers")]],
      ["rs-trial", [printers?.profiles?.map(p=>p.label).join(" + ") || printers?.label ||
        (printers?.policy === "auto" && "Automatic assignment")]],
      ["rs-trial", [trial.speed_mm_min && trial.speed_mm_min+" mm/min",
        trial.load_range_kgf && trial.load_range_kgf.toLocaleString("en-US")+" kgf",
        trial.end_displacement_mm && trial.end_displacement_mm+" mm"]],
    ];
    for (const [cls,parts] of lines) {
      const text = parts.filter(Boolean).join(" · ");
      if (text) container.append(element("p",text,cls));
    }
    if (inputs.goal) container.append(element("p",inputs.goal,"rs-note"));
    if (drafts.length) {
      const panel = element("dl",null,"rs-drafts");
      const titles = new Map([["research.goal","Research goal"],["bo.acquisition","BO acquisition"],
        ["bo.parameter_space","BO search space"]]);
      for (const {topic,value} of drafts) {
        const text = display(value);
        const heading = element("dt",titles.get(topic) || label(topic));
        heading.title = topic;
        panel.append(heading,element("dd",text.length > 110 ? text.slice(0,107)+"…" : text));
      }
      container.append(element("p","Experimental Setup drafts","rs-draft-label"),panel);
    }
    if (setup.review_required?.length) container.append(element("p",
      "Review separately · "+setup.review_required.join(", "),"rs-note"));
    const details = element("details"), list = element("dl");
    details.append(element("summary","All inputs"), list);
    details.addEventListener("toggle", () => {
      if (list.childNodes.length || !details.open) return;
      for (const [k,v] of Object.entries(inputs)) list.append(element("dt",label(k)),element("dd",display(v)));
      for (const {topic,value} of drafts) list.append(element("dt",topic),element("dd",display(value)));
      if (experiment?.id) list.append(element("dt","Experiment"),element("dd",experiment.id));
      if (graph?.stages?.length) list.append(element("dt","Stages"),element("dd",graph.stages.join(" · ")));
      if (graph?.digest) list.append(element("dt","Graph SHA-256"),element("dd",graph.digest));
      if (experiment?.revision) list.append(element("dt","Revision"),element("dd",experiment.revision));
    });
    container.append(details);
  }
  function card(row) {
    const box = element("article"), meta = element("div",null,"rs-meta");
    const time = element("time",new Date(row.saved_at).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}));
    time.dateTime = row.saved_at;
    meta.append(element("h4",row.name),time);
    box.append(meta);
    preview(box,row.inputs,row.experiment,row);
    const actions = element("div",null,"rs-actions"), remove = element("button","Remove");
    const sameId = state.experiment?.id === row.experiment.id;
    const graphChanged = sameId && row.graph && state.details?.graph && state.details.graph.digest !== row.graph.digest;
    const changed = sameId && !graphChanged && state.experiment.revision !== row.experiment.revision;
    if (graphChanged) box.append(element("p","Restore the original graph version in Run Control to load this setup.","rs-note"));
    if (changed) box.append(element("p",
      "Equipment or experiment settings changed. Open these inputs with the current settings and review again.",
      "rs-note"));
    const load = element("button",changed ? "Use current settings" : "Load as draft","rs-primary");
    remove.dataset.remove = row.id;
    load.dataset.load = row.id;
    if (graphChanged) load.hidden = true;
    load.onclick = () => task(()=>apply(row,changed));
    remove.onclick = () => {
      const confirm = element("button","Remove setup"), cancel = element("button","Cancel");
      cancel.onclick = () => { actions.replaceChildren(remove,load); remove.focus(); };
      confirm.onclick = () => task(async () => {
        await request("/"+encodeURIComponent(row.id)+"/remove",ref(row));
        await refresh();
        notify("Setup removed. Runs and drafts are unchanged.");
        byId("rs-refresh").focus();
      });
      actions.replaceChildren(cancel,confirm);
      cancel.focus();
    };
    actions.append(remove,load);
    box.append(actions);
    return box;
  }
  async function refresh() {
    state = undefined;
    library.replaceChildren();
    current.replaceChildren();
    byId("rs-count").textContent = "";
    const data = await request("");
    checkSession(data);
    state = data;
    if (canSave(data) || data.details?.graph) preview(current,data.current,data.experiment,data.details);
    if (!canSave(data)) current.append(element("p",
      "Choose a saved graph or add inputs in Chat, ORC or Experimental Setup.","rs-note"));
    byId("rs-count").textContent = data.setups.length;
    library.replaceChildren(...data.setups.map(card));
    if (!data.setups.length) library.append(element("p","No saved setups yet.","rs-note"));
    if (data.unavailable) notify("Some saved setups could not be read. The original runs are unchanged.",true);
  }
  function ref(row) {
    checkSession(state);
    return {scope:state.scope,digest:row.digest};
  }
  async function apply(row, current = false) {
    const body = ref(row);
    if (current) body.current_revision = state.experiment.revision;
    const result = await request("/"+encodeURIComponent(row.id)+"/load",body);
    window.persistPlanningSessionId(result.planning_session_id);
    loadingNew = true;
    history.replaceState(null,"","/live#research-setup");
    location.reload();
  }
  async function save() {
    checkSession(state);
    const title = name.value.trim();
    await request("",{scope:state.scope,name:title});
    name.value = "";
    await refresh();
    notify("Saved “"+title+"”.");
  }
  async function task(fn) {
    if (busy) return false;
    busy = true;
    controls();
    notify("");
    try {
      await fn();
    } catch (e) {
      notify(e.message || "Refresh and check the saved setups.",true);
      feedback.scrollIntoView({block:"nearest"});
    } finally {
      if (!loadingNew) busy = false;
      controls();
    }
    return true;
  }
  function show(action, title) {
    if (!modal.open) { modal.showModal(); modal.scrollTop = 0; }
    return task(async()=>{
      await refresh();
      if (action === "save" || action === "저장") {
        name.value = title || "";
        if (title) await save();
      } else if (action && title) {
        const match = state.setups.find(row => row.name === title);
        if (!match) throw new Error("Use the exact name of a saved setup.");
        if (state.experiment?.id === match.experiment.id && state.experiment.revision !== match.experiment.revision) {
          throw new Error("Review the changed settings below before loading.");
        }
        await apply(match);
      }
    });
  }
  modal.addEventListener("cancel",event=>{ if (busy) event.preventDefault(); });
  byId("rs-close").onclick = () => modal.close();
  byId("rs-refresh").onclick = () => show();
  form.onsubmit = event => { event.preventDefault(); if (name.value.trim()) task(save); };
  name.addEventListener("input",controls);
  for (const button of document.querySelectorAll("[data-open-research-setups]")) button.onclick = () => show();
  window.ResearchSetups = {
    matches: message => syntax.test(message),
    command(message) {
      const parsed = syntax.exec(message);
      return parsed ? show(parsed[1]?.toLowerCase(), parsed[2]?.trim()) : false;
    },
    sync(session) {
      if (!session?.planning_session_id) return;
      bound = session.planning_session_id;
      if (!loadingNew && location.hash === "#research-setup" && bound === window.ensurePlanningSessionId?.()) {
        history.replaceState(null,"",location.pathname);
        window.LiveConversation?.openOrc();
      }
    },
  };
})();
