/* A read-only projection. No HTML, asset, fetch or command supplied by Setup. */
(function install(root) {
  "use strict";
  const providers = {"printer.monitor":"printer.available", "robot.telemetry":"motion.available", "vision.camera":"vision.available"};
  let installed = null;
  let active = null;
  let session = null;

  function matches(layout, context) {
    if (layout?.schema !== "live.presentation.v1" || !Array.isArray(layout.owners)) return false;
    const state = context?.state || {};
    const meta = state.run_metadata || {};
    const graph = meta.runtime_graph || {};
    if (layout.source === "recorded") return layout.run_id === state.run_id &&
      layout.layout_digest === meta.live_presentation_id && Boolean(layout.layout_digest);
    if (layout.session_id && context?.planning_session_id && layout.session_id !== context.planning_session_id) return false;
    if (graph.graph_id && layout.graph_id && graph.graph_id !== layout.graph_id) return false;
    if (graph.graph_hash && layout.graph_hash && graph.graph_hash !== layout.graph_hash) return false;
    if (layout.source === "preview") return !meta.live_presentation_id && layout.run_id === state.run_id;
    return layout.source === "run" && layout.run_id === state.run_id &&
      Boolean(layout.layout_digest) && meta.live_presentation_id === layout.layout_digest;
  }

  function sync(context, layout = installed) {
    session = context;
    installed = layout;
    active = matches(installed, session) ? installed : null;
    return active;
  }
  function owner(layout, id) {
    return layout?.owners?.find(item => item.id === id && item.live_version === 1);
  }
  function fact(layout, context, name) {
    if (!name.endsWith(".available") && layout?.facts?.[name] != null) return layout.facts[name];
    return context?.state?.run_metadata?.live_presentation_facts?.[name];
  }
  function slot(layout, context, id, key) {
    const module = owner(layout, id);
    if (!module) return null;
    const item = module.slots?.find(entry => entry.id === key);
    if (!item) return {status:"omitted"};
    const when = item.when;
    const ready = !when || fact(layout, context, when.fact) === when.equals;
    return {...item, status: ready ? "ready" : "waiting"};
  }
  function demand(layout, context, id, name, visible) {
    if (!visible || !matches(layout,context) || layout.source !== "run") return false;
    const provider = providers[name];
    if (!provider || fact(layout,context,provider) !== true) return false;
    const page = layout.canvas?.pages?.[id];
    return Boolean(owner(layout,id)?.slots?.some(entry => !page?.some(row => row.id === entry.id && row.hidden)
      && entry.subscriptions?.includes(name)
      && slot(layout,context,id,entry.id)?.status === "ready"));
  }
  function attention(layout, id, checkpoint) {
    const module = owner(layout,id);
    return module ? module.attention?.find(a => a.checkpoint === checkpoint)?.view || null : undefined;
  }
  function visible(layout,id,status) {
    return !layout || ["orchestrator","knowledge","guardian"].includes(id)
      || Boolean(status.selected || status.running || status.alert || status.pending
        || layout.owners.some(item => item.id === id && item.bindings?.length));
  }
  // A finished run advances loop_count after its last specimen. Display only
  // that completed clearance, never a previous loop during an active run.
  function verificationLoop(state) {
    const count = state.loop_count;
    const records = state.run_metadata?.utm_verifications;
    const clear = state.run_metadata?.utm_clear_execution;
    const specimen = state.current_experiment_spec?.specimen_id;
    const final = records?.verification_2;
    if (state.stage !== "complete" || !Number.isInteger(count) || count < 1 || !state.run_id || !specimen
        || clear?.state !== "done" || clear.success !== true || final?.confirmed !== true || final.status !== "clear"
        || ![records,clear].every(item => item.run_id === state.run_id && item.specimen_id === specimen
            && item.loop_id === count - 1)) return count;
    for (const record of [records.verification_1, final]) {
      for (const source of [record, record?.artifact, record?.evidence]) {
        if ((source?.run_id && source.run_id !== state.run_id) || (source?.specimen_id && source.specimen_id !== specimen)
            || (source?.loop_id != null && source.loop_id !== records.loop_id)) return count;
      }
    }
    return records.loop_id;
  }
  function evidenceLoop(state,id,checkpoint) {
    return id === "vision" && ["verification_1","verification_2"].includes(checkpoint)
      ? verificationLoop(state) : state.loop_count;
  }
  function evidenceKey(context,binding,checkpoint,key) {
    const state = context?.state || {};
    return JSON.stringify([state.run_id, evidenceLoop(state, "vision", checkpoint), state.current_experiment_spec?.specimen_id,
      binding?.owner, binding?.node_id, binding?.role, binding?.step_id, checkpoint, key]);
  }
  function bindingFor(layout,id,checkpoint,record={}) {
    const keys = ["owner","node_id","role","step_id"].filter(key=>record[key]!=null && record[key]!=="");
    let choices = (owner(layout,id)?.bindings || []).filter(b=>keys.every(key=>b[key]===record[key]));
    if (choices.length > 1 && keys.every(key=>key==="owner")) {
      const verification = ["verification_1","verification_2"].includes(checkpoint);
      choices = choices.filter(b=>b.role === (verification ? "overlay" : "stage_dispatch"));
    }
    return choices.length === 1 ? choices[0] : null;
  }
  function evidenceMatches(layout,context,id,checkpoint,record) {
    if (!record || !owner(layout,id)) return true;
    const state = context?.state || {};
    const expected = bindingFor(layout,id,checkpoint);
    if (!expected || bindingFor(layout,id,checkpoint,record) !== expected) return false;
    return (!record.run_id || record.run_id === state.run_id)
      && (!record.specimen_id || record.specimen_id === state.current_experiment_spec?.specimen_id)
      && (record.loop_id == null || record.loop_id === evidenceLoop(state,id,checkpoint))
      && (!record.checkpoint || record.checkpoint === checkpoint);
  }
  function nativePlot(layout, visualization) {
    if (!layout?.coordinates?.length) return true;
    if (visualization?.run_id && layout.run_id !== visualization.run_id) return false;
    const surface = visualization?.gp_surface;
    const keys = layout.coordinates.map(axis => axis.key);
    if (keys.length !== 2) return false;
    return surface?.x_parameter && surface?.y_parameter
      ? [surface.x_parameter, surface.y_parameter].every(k => keys.includes(k)) && surface.x_parameter !== surface.y_parameter
      : keys.includes("cell_size_mm") && keys.includes("wall_thickness_mm");
  }
  function values(axes,row) {
    const params = row.geometry_request?.parameters || row.parameters || {};
    return axes.map(({key}) => params[key] ?? row[key] ?? row.metrics?.[key]);
  }
  function rows(layout,items) {
    const result = [];
    for (const row of Array.isArray(items) ? items : []) {
      if (!row || (row.run_id && row.run_id !== layout.run_id)) continue;
      const coordinates = values(layout.coordinates,row);
      if (coordinates.every(v => v == null || v === "")) continue;
      result.push({values:coordinates, row});
    }
    if (layout.coordinates.length === 1) result.sort((a,b) =>
      Number(a.values[0]) - Number(b.values[0]) || String(a.values[0]).localeCompare(String(b.values[0])));
    return result;
  }
  const label = axis => axis.key.replaceAll("_"," ") + (axis.unit ? " (" + axis.unit + ")" : "");
  const esc = v => String(v ?? "—").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  function series(layout,items) {
    const axes = layout.coordinates;
    const data = rows(layout,items);
    const headings = ["Candidate",...axes.map(label),"Objective"];
    const body = data.map(({row,values}) => {
      const score = row.objective_score ?? row.objective?.score ?? row.score;
      const result = score == null ? "—" : [score,row.objective?.unit].filter(v=>v!=null).join(" ");
      return "<tr>" + [row.candidate_id || row.specimen_id,...values,result].map(v=>"<td>"+esc(v)+"</td>").join("") + "</tr>";
    }).join("");
    const ranges = axes.filter(a=>Array.isArray(a.bounds)).map(a=>esc(label(a))+": "+a.bounds.map(esc).join(" – ")).join(" · ");
    return '<div class="dsn-comparison-scroll" tabindex="0">' + ranges +
      (body ? '<table class="ar-design-evidence-table"><thead><tr>'+headings.map(h=>"<th>"+esc(h)+"</th>").join("")+
        '</tr></thead><tbody>'+body+'</tbody></table>' : '<p>Waiting for recorded coordinates.</p>') + '</div>';
  }
  function permits(id,name,selected,view,page) {
    if (!session || root.AX4LABReplay || root.document?.hidden || root.LiveConversation?.active
        || selected !== id || view !== "report" || page === "attention") return false;
    if (!active) return Boolean(!session.state?.run_metadata?.live_presentation_id && session.state?.run_id);
    if (id === "specimen" && name === "printer.connection_test") {
      return active.source === "run" && matches(active,session)
        && fact(active,session,"printer.physical") === true
        && fact(active,session,"printer.available") === true
        && slot(active,session,id,"print_connection")?.status === "ready";
    }
    return demand(active,session,id,name,true);
  }
  const api = Object.freeze({sync,matches,slot,demand,attention,visible,verificationLoop,evidenceKey,bindingFor,evidenceMatches,nativePlot,values,label,rows,series,permits,
    accepts:(id,key,data)=>evidenceMatches(active,session,id,key,data),
    current:()=>active, currentSlot:(id,key)=>slot(active,session,id,key),
    currentFact:name=>fact(active,session,name),
    subscribed:(id,name,isVisible)=>demand(active,session,id,name,isVisible)});
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.AX4LABLivePresentation = api;
})(globalThis);
