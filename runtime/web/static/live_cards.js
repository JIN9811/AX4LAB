/* Display-only shared shell. HTML arguments below come from installed renderers, never profiles. */
(function install(root) {
  "use strict";
  const escape = value => String(value ?? "").replace(/[&<>"']/g,
    c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

  function arrange(list, rows, identify = card => card.id) {
    const order = new Map(rows.map((row, index) => [row.id, index]));
    const peers = list.filter(item => order.has(identify(item)));
    peers.sort((a, b) => order.get(identify(a)) - order.get(identify(b)));
    let index = 0;
    return list.map(item => order.has(identify(item)) ? peers[index++] : item);
  }

  function applyPage(container, rows) {
    if (!rows?.length) return;
    const hidden = new Set(rows.filter(row => row.hidden).map(row => row.id));
    const groups = new Set(Array.from(container.querySelectorAll("[data-canvas-id]"), el => el.parentElement));
    const id = node => node.dataset?.canvasId;
    for (const parent of groups) {
      // This is the detached render tree, not the mounted graph/video elements.
      const sorted = arrange(Array.from(parent.childNodes), rows, id);
      parent.replaceChildren(...sorted.filter(item => !hidden.has(id(item))));
    }
  }

  function shell({id, title, span, density, body, attributes = "", className = "",
                  headingHtml, eyebrowHtml = "", metaHtml = "", actionHtml = ""}) {
    const width = Number.isInteger(span) && span > 0 && span <= 12 ? span : 4;
    const identity = id ? ` data-canvas-id="${escape(id)}" style="--canvas-width:${width};--canvas-narrow:${width <= 6 ? 3 : 6}"` : "";
    const compact = density === "compact" ? " density-compact" : "";
    return `<section class="ar-report-card live-report-section ar-span-${width}${compact} ${className}"${identity} ${attributes}>
      <div class="ar-report-card-head">
        <div>${eyebrowHtml}<h4>${headingHtml ?? escape(title)}</h4>${metaHtml}</div>
        ${actionHtml}
      </div>
      <div class="ar-report-card-body">${body}</div>
    </section>`;
  }

  function workcell(state, agent, render) {
    const rs = state.rs_workcell;
    const queue = state.specimen_pipeline;
    const lane = station => ({printer_left:"Left",printer_right:"Right"})[station] || station || "—";
    const item = (label, value, tone="") =>
      '<div class="wc-fact '+tone+'"><small>'+escape(label)+'</small><strong>'+escape(value ?? "—")+'</strong></div>';
    const strip = parts => '<div class="wc-facts">'+parts.join("")+'</div>';
    let html = "";
    if (queue && ["orchestrator","specimen","bo","guardian"].includes(agent)) {
      const entries = (queue.items || []).map(r => item("#"+r.ordinal+" · "+lane(r.station)+" · "+r.printer,
        String(r.status || "pending").replaceAll("_"," "), r.status === "accepted" ? "ok" : "")).join("");
      const count = queue.completed+" / "+queue.limit;
      html += render("Specimen queue", '<div class="wc-track"><strong>'+escape(count)+'</strong><progress max="'+
        Number(queue.limit)+'" value="'+Number(queue.completed)+'"></progress><span>'+Number(queue.width)+
        ' parallel</span></div><div class="wc-lanes">'+entries+'</div>'+
        (queue.hold ? '<p class="wc-hold">'+escape(queue.hold)+'</p>' : ""),
        {span:12, eyebrow:"Printer assignments", cardId:"workcell_queue"});
    }
    if (!rs) return html;
    const station = item("Pickup",lane(rs.station));
    const task = item("Transfer",rs.task_id ? rs.task_id+" v"+rs.revision : "Not bound");
    const mass = item("CAS · net mass",Number.isFinite(rs.mass_g) ? rs.mass_g+" g" : "Pending",rs.mass_g > 0 ? "ok":"");
    const observation = item("Task camera",({requested:"Requested",executed:"Step executed"})[rs.observation] || "Pending");
    const placement = item("Platen",rs.placed ? "Placement recorded" : "Pending");
    const outcome = item("MTC",rs.execution || "Pending");
    const phase = item("RS preparation",(rs.phase || "Pending").replaceAll("_"," "),rs.phase==="blocked"?"warn":"");
    const fields = {
      orchestrator:[station,phase,observation,outcome,mass,placement],
      specimen:[item("Printer",rs.printer),station,item("Camera",rs.camera),task],
      manipulation:[phase,task,station,observation,outcome,mass,placement],
      vision:[station,item("Camera",rs.camera),task,observation],
      equipment:[item("Specimen",rs.specimen),placement,mass],
      analysis:[item("Specimen",rs.specimen),mass,placement],
      bo:[item("Specimen",rs.specimen),mass],
    }[agent];
    if (!fields) return html;
    let body = strip(fields);
    if (agent === "manipulation") {
      body += strip(Object.entries(rs.connected || {}).map(([key,v]) => item("Preflight · "+key,
        v ? "Connected" : "Offline", v ? "ok":"warn")));
      body += strip((rs.nodes || []).map(([key,v]) => item(key,v,v === "SUCCESS"?"ok":"")));
    }
    return html + render("RS · "+(rs.specimen || "Workcell"),body,
      {span:12, eyebrow:"Reviewed transfer",cardId:"workcell_transfer"});
  }

  const api = Object.freeze({arrange, applyPage, shell, escape, workcell});
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.AX4LABLiveCards = api;
})(globalThis);
