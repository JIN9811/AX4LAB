/* Read-only detail for the original report card. All inputs come from the
   selected Live session or replay point. No new subscriptions or controls. */
(function install(root) {
  "use strict";
  const cards = root.AX4LABLiveCards || (typeof module === "object" && require("./live_cards.js"));
  const esc = cards.escape;
  const list = value => Array.isArray(value) ? value.filter(v=>v!=null) : [];
  const present = v => v != null && !/^(?:\s*|[-—]|-\s*(?:\/|->)\s*-|not[_ ](?:recorded|loaded)|none recorded)$/i.test(String(v).trim());
  const text = value => {
    if (Array.isArray(value)) return value.map(text).filter(Boolean).join(" · ");
    if (typeof value === "boolean") return value ? "Yes" : "No";
    if (typeof value === "number") return Number.isFinite(value) ?
      String(Number.isInteger(value) ? value : Number(value.toPrecision(6))) : "";
    return typeof value === "string" && present(value) ? value.trim() : "";
  };
  const label = key => String(key || "").replace(/_/g," ").replace(/\b(bo|utm|mtc|stl|cad|orc|cas|csv|id)\b/gi,
    s=>s.toUpperCase()).replace(/^./, s => s.toUpperCase());
  const time = (value,withDate=false) => {
    if (!value) return "";
    const date = new Date(value);
    if (!Number.isFinite(date.getTime())) return "";
    return withDate ? date.toLocaleString("en-GB") : date.toLocaleTimeString("en-GB");
  };
  function block(title, body, icon="contract") {
    return body ? '<section class="lc-group"><h5>'+cards.headingIcon(icon)+esc(title)+'</h5>'+body+'</section>' : "";
  }
  function facts(rows) {
    const pairs = rows.filter(([,v])=>text(v)).map(([k,v])=>
      '<div'+(text(v).length>64?' class="lc-wide"':'')+'><dt>'+esc(k)+'</dt><dd>'+esc(text(v))+'</dd></div>');
    return pairs.length ? '<dl class="lc-facts">'+pairs.join("")+'</dl>' : "";
  }
  function table(title, names, rows, icon) {
    const data=rows.filter(row=>row.some(text));
    if (!data.length) return "";
    const columns=names.map((_,i)=>i).filter(i=>data.some(row=>text(row[i])));
    const line=(row,tag)=>'<tr>'+columns.map(i=>'<'+tag+'>'+esc(text(row[i])||"—")+'</'+tag+'>').join("")+'</tr>';
    return block(title,'<div class="lc-scroll"><table><thead>'+line(names,"th")+'</thead><tbody>'+
      data.map(row=>line(row,"td")).join("")+'</tbody></table></div>',icon);
  }
  function setup(info) {
    if (!info) return "";
    const tasks=list(info.candidates);
    const printers=list(info.printers).filter(p=>p.enabled!==false);
    const task=t=>t?.id && t.id+(t.revision!=null?" · v"+t.revision:"");
    return table("Printer assignments",["Printer","Pickup","Camera","Transfer task"],
      printers.map(p=>[p.label||p.profile_id,label(p.station),p.camera_key,
        task(tasks.find(t=>p.station && t.pickup===p.station))]),"workcell_setup")+
      block("Shared equipment",facts([
        ["Robot",info.robot],["Task index",label(info.inventory)],["UTM",info.utm],
        ["Scale",info.scaleConnected==null?null:info.scaleConnected?"CAS connected":"Check CAS"],
        ["Table transfer",task(tasks.find(t=>t.pickup==="table"))],
        ["Removal",task({id:info.removal,revision:info.clearance})|| (info.clearance!=null?"v"+info.clearance:null)],
        ["Review",list(info.review).map(r=>label(String(r).toLowerCase()))]
      ]),"execution");
  }
  function transfer(state) {
    const rs=cards.scopedWorkcell(state);
    if (!rs) return "";
    return block("Transfer details",facts([
      ["Printer",rs.printer],["Station",label(rs.station)],["Camera",rs.camera],
      ["Task",rs.task_id],["Revision",rs.revision],["Phase",label(rs.phase)],
      ["Execution",rs.execution],["Mass (g)",rs.mass_g],["Placement recorded",rs.placed]
    ]),"execution")+table("Transfer stages",["Stage","Result"],list(rs.nodes).filter(Array.isArray),"stages");
  }
  function queueDetails(q) {
    if (!q) return "";
    const f=q.coordination?.forecast;
    return block("Schedule",facts([["Next pickup",f?.next_pickup!=null?"#"+f.next_pickup:null],
      ["Bottleneck",f?.bottleneck],["Scheduler",f?.engine],
      ["Estimated finish",time(f?.finish_s*1000,true)]]),"timeline")+
      table("Specimen history",["No.","Specimen","Station","Print start","Print end","Test start","Test order","Status"],
        list(q.items).map(r=>[r.ordinal,r.specimen_id||r.print_job_id,label(r.station)||r.printer,time(r.fabrication_started,true),
          time(r.fabrication_finished,true),time(r.testing_started,true),r.accepted_order,label(r.status)]),"specimens");
  }
  function geometry(spec) {
    return block("Specimen parameters",facts([
      ["Geometry",spec.geometry_type||spec.structure_type],["Material",spec.material],
      ["Size (mm)",spec.specimen_size_mm],["Cell size (mm)",spec.cell_size_mm],
      ["Wall thickness (mm)",spec.wall_thickness_mm],["Relative density",spec.relative_density],
      ["Porosity",spec.porosity],["Orientation (°)",spec.orientation_deg],
      ["Expected mass (g)",spec.expected_mass_g],["Expected print time (min)",spec.expected_print_time_min]
    ]),"specimens");
  }
  function trials(state) {
    const rows=list(state.experiment_evaluations).slice(-30).reverse();
    return table("Recent evaluations",["Candidate","Cell (mm)","Wall (mm)","Mass (g)","Score","Source"],
      rows.map(r=>[r.candidate_id,r.parameters?.cell_size_mm,r.parameters?.wall_thickness_mm,
        r.specimen_geometry?.mass_g,[r.objective_score??r.objective?.score,r.objective?.unit].map(text).filter(Boolean).join(" "),
        r.fidelity||r.source]),"metrics");
  }
  function orchestration(model,key) {
    if (!model) return "";
    const c=model.ctx||{};
    const missing=list(c.draft?.missingRows||c.missingRows).filter(r=>c.draft||r.missing);
    const readiness=table("Runtime readiness",["Component","State","Details"],
      list(model.runtimeRows).map(r=>[r.label,r.value,r.meta]),"runtime-signals");
    const audit=table("Decisions",["Stage","Selection","Decision","Reason"],
      list(model.decisionRows).map(r=>[r.stage,r.selected,r.decision,r.reason]),"decisions");
    const handoffs=table("Handoff records",["From","To","Packet","Outputs","Evidence","Warnings","Status"],
      list(model.handoffRows).map(r=>[r.from,r.to,r.packet,r.outputCount,r.evidenceCount,r.warningCount,r.status]),"route");
    const action=block("Next action",facts([["Reason",model.verdict?.driver],
      ["Next stage",model.routeStats?.nextStage],["Action",model.verdict?.nextAction]]),"next");
    if (key==="contract") return block("Required inputs",missing.length?'<ul class="lc-items">'+
      missing.map(r=>'<li>'+esc(r.label||r.key)+'</li>').join("")+'</ul>':"","verification")+action;
    if (key==="route") return table("Stage requirements",["Stage","Purpose","Required outputs","Status"],
      list(model.route).map(r=>[label(r.stage||r.to_stage),label(r.purpose),list(r.required_outputs).map(label),label(r.status)]),"route")+handoffs+readiness;
    if (key==="decisions") return (list(model.register).length
      ? table("Decision records",["Time","Cycle","Owner","Stage","Decision","Selection","Outcome","Reason","Record"],
        model.register.map(r=>[time(r.at,true),r.cycle,label(r.owner),label(r.stage),label(r.title),
          r.selected,label(r.outcome),r.reason,r.id]),"decisions")
      : audit)+action;
    if (key==="audit") return readiness+audit;
    if (key==="response" && list(c.metadata?.loop_reflections).length)
      return table("Loop reflections",["Loop","Decision","Summary"],list(model.loopRows)
        .map(r=>[r.loop,r.decision,r.summary]),"response");
    return audit+handoffs;
  }

  // An evidence panel must never mix assignments from another station or run.
  function content(ctx,key) {
    const {agent,report={},state={},profile={},orc}=ctx;
    const spec=report.spec||state.current_experiment_spec||{}, record=ctx.record||{};
    if (ctx.printer) return block("Selected printer",facts([["Printer",ctx.printer.label],
      ["Station",label(ctx.printer.station)],["Camera",ctx.printer.camera_key]]),"printer_status");
    if (key==="workcell_queue") return !state.specimen_pipeline?.run_id ||
      state.specimen_pipeline.run_id===state.run_id ? queueDetails(state.specimen_pipeline) : "";
    if (key==="workcell_transfer") return transfer(state);
    if (report.rsSelected && ["workcell_setup","execution","interlocks"].includes(key)) return setup(report.rsSelected);
    if (["vision","specimen"].includes(agent) && ["stages","handoff","progress","camera","printing"].includes(key)) {
      if (report.rsSelected) return setup(report.rsSelected);
    }
    if (ctx.counts) return block("Attention",facts([["Approvals",ctx.counts.approvals],
      ["Agent questions",ctx.counts.questions],["Unread alerts",ctx.counts.faults]]),"approvals");
    // Ordinary camera signals are independent of the two scoped UTM receipts.
    if (agent==="vision" && key==="verification")
      return table("UTM checkpoints",["Checkpoint","Status","Captured","Detector","Confidence"],
        list(ctx.verifications).map(v=>[v.title,label(v.status),time(v.capturedAt,true),
          v.artifact?.detector||v.evidence?.detector,v.evidence?.confidence]),"verification");
    if (!cards.currentRecord(state,record,spec)) return "";
    const rows=list(profile.rows).filter(Array.isArray).filter(([k,v])=>!["runtime_status","active_stage","evidence_events",
      "latest_tool","next_action","current_stage"].includes(k) &&
      !/^(?:Continue from current stage|- [·/]|0\/0 passed|blocked\/unknown|unknown$|not_run$)/i.test(String(v)));
    const readings=state.stage==="idle" && !Object.keys(record).length ? "" :
      block("Agent readings",facts(rows.map(([k,v])=>[label(k),v])),"metrics");
    if (key==="runtime_support") {
      const history=(name,items,icon)=>table(name,["Record"],list(items).slice(-8).reverse().map(item=>[item]),icon);
      return history("Tools",report.toolItems,"execution")+history("Handoffs",report.handoffs,"route")+readings;
    }
    if (agent==="orchestrator") return orchestration(orc,key)||readings;
    if (agent==="design") {
      const decisions=table("Design decisions",["Decision","Rationale"],list(record.decision_register)
        .map(r=>[label(r.decision),r.rationale]),"decisions");
      return geometry(spec)+(["constraints","handoff","candidate_comparison"].includes(key)?decisions:readings);
    }
    if (agent==="specimen") {
      const gates=table("Quality gates",["Gate","Status","Repair"],list(record.quality_gates)
        .map(g=>[label(g.gate),g.status,g.repair]),"verification");
      return (key==="printing"?geometry(spec):"")+(key==="stages"?transfer(state):"")+gates+readings;
    }
    if (agent==="vision") {
      const cam=record.camera_source||{};
      const signals=table("Vision signals",["Signal","Zone","Value","Confidence","Consumer","Reason"],
        list(record.signal_board||record.agent_signals)
          .filter(s=>cards.currentRecord(state,s,spec))
          .map(s=>[label(s.signal),label(s.zone_id),s.value??s.status,s.confidence,s.consumer_agents||s.target_agent,s.blocking_reason]),"verification");
      return (key==="stages"?transfer(state):"")+block("Frame source",facts([["Camera",cam.camera_key],["Source",cam.source],
        ["Capture",cam.timestamp],["Calibration",cam.calibration_id]]),"camera")+
        (["handoff","stages"].includes(key)?signals:"")+
        table("Observed zones",["Zone","State","Observed"],Object.entries(record.scene_map||record.zones||{})
          .map(([name,z])=>[label(name),z?.state,z?.observed]),"observation")+readings;
    }
    if (agent==="manipulation") {
      const pre=record.preflight||{};
      return block("Preflight",facts([["Robot ready",pre.robot_ready],["Camera ready",pre.camera_ready],
        ["Policy ready",pre.policy_ready],["Completed stages",list(record.stage_machine?.completed_stages).map(label)]]),"verification")+readings;
    }
    if (agent==="equipment") {
      return table("Program steps",["Step","Status","Detail"],list(record.step_trace)
        .map(r=>[r.step,r.status,r.detail]),"stages")+readings;
    }
    if (agent==="analysis" || agent==="bo") {
      if (key==="next"||key==="selection") {
        const ranked=list(record.candidate_ranking);
        const ranking=table(ranked.length?"Ranked candidates":"Candidate pool",["Candidate","Rank","Score","Acquisition","Preference","Risk"],
          (ranked.length?ranked:list(record.candidate_pool)).map((r,i)=>[r.candidate_id||r.id,r.rank??(ranked.length?i+1:null),
            r.combined_score??r.objective_score??r.score,r.numeric?.acquisition_value??r.acquisition_value??r.acquisition_score,
            r.llm?.preference_score??r.llm_preference,r.constraints?.risk_score??r.risk_score]),"optimization");
        return (ranking||trials(state))+readings;
      }
      return trials(state)+readings;
    }
    if (agent==="knowledge") {
      const ledger=ctx.ledger?.run_id===state.run_id && table("Cycle activity",["Cycle","Collected","Updated","Retrieved","Used"],
        list(ctx.ledger?.cycles).slice().reverse().map(r=>[r.cycle_id,r.collected,r.updated,r.retrieved,r.used]),"activity");
      const patterns=table("Recorded patterns",["Outcome","Pattern","Summary"],
        ["failure","success"].flatMap(outcome=>list(record[outcome+"_patterns"])
          .map(r=>[label(outcome),r.pattern_id||r.failure_code||r.name,r.summary||r.description])),"learned_patterns");
      return (key==="activity"?ledger||patterns:patterns||ledger||"")+readings;
    }
    if (agent==="guardian") return table("Risk by stage",["Stage","Phase","Risk","Score","Decision","Reason"],
      list(record.graph_wide_risk_map).map(r=>[label(r.stage),label(r.phase),label(r.risk_class),r.score,r.decision,r.reason_code]),"gates")+readings;
    return readings;
  }

  function render(ctx,key,related=[],waiting=false) {
    const {agentLabel,report={},state={},status,replay,archiveCycle}=ctx;
    const cycle = Number.isInteger(state.loop_count) && state.stage!=="idle"
      ? (root.ATRRuntimeCycle?.current(state,true) ?? state.loop_count + (state.stage==="complete"?0:1)) : null;
    const links=related.filter(r=>r.title && r.key).map(r=>
      '<button type="button" data-inspect-card="'+esc(r.key)+'">'+cards.headingIcon(r.key)+
      '<span>'+esc(r.title)+'</span><span aria-hidden="true">›</span></button>').join("");
    const context=block(agentLabel||"Report",facts([
      ["Status",label(status)],["Mode",replay?"Replay":label(state.mode)],["Stage",state.stage===status?null:label(state.stage)],
      [archiveCycle?"Archived cycle":"Cycle",archiveCycle||cycle],
      ["Specimen",!archiveCycle && !ctx.printer && report.spec?.specimen_id||null],["Run",state.stage==="idle"?null:state.run_id]
    ]),"runtime-signals");
    const events=list(report.events).filter(e=>cards.currentRecord(state,e,report.spec)).slice(-5).reverse();
    const activity=block("Recent activity",events.map(e=>'<p class="lc-event"><time>'+esc(time(e.ts||e.timestamp))+
      '</time>'+esc(text(e.message)||label(e.event_type||e.type))+'</p>').join(""),"activity");
    // The module checklist has its own card. Don't repeat generic instructions
    // in place of absent evidence, or mix a pinned curve with today's readings.
    const extra=waiting||archiveCycle ? "" : content(ctx,key);
    return (extra?'<div class="lc-inspect">'+extra+'</div>':"")+
      '<aside class="lc-rail">'+context+(waiting||archiveCycle?"":activity)+block("Related cards",links,"route")+'</aside>';
  }
  const api=Object.freeze({render});
  if (typeof module==="object" && module.exports) module.exports=api;
  else root.AX4LABCardInspector=api;
})(globalThis);
