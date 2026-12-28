/* Analysis-owned measurement report; numerical results remain backend-owned. */
(function(global) {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = v => v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v);
  const fmt = v => num(v) === null ? '—' : Number(v).toLocaleString('en-US',
    Math.abs(Number(v))<1 ? {maximumSignificantDigits:6} : {maximumFractionDigits:4});
  function createHistory(refresh) {
    let run = '', rows = [], selected = null, indexRequest = null, fetchedAt = 0, disposed = false;
    const cache = new Map(), pending = new Map(), errors = new Map();
    async function read(url) {
      const controller = new AbortController();
      const timer = global.setTimeout(() => controller.abort(), 30000);
      try {
        const response = await global.fetch(url, {signal: controller.signal});
        if (!response.ok) throw new Error('Analysis archive unavailable');
        return await response.json();
      } finally { global.clearTimeout(timer); }
    }
    function accept(items) {
      const byCycle = new Map();
      for (const item of items || []) {
        if (item.run_id !== run || item.agent !== 'analysis_agent'
            || !/(?:^|_)analysis_report\.json$/.test(item.name || '')
            || !String(item.url || '').startsWith(`/api/runs/${encodeURIComponent(run)}/artifact-file/`)) continue;
        const cycle = Number(item.loop_number ?? (item.loop_index == null ? NaN : Number(item.loop_index) + 1));
        if (!Number.isInteger(cycle) || cycle < 1) continue;
        const previous = byCycle.get(cycle);
        if (!previous || Number(item.attempt_index || 0) > Number(previous.attempt_index || 0)) {
          byCycle.set(cycle, {...item, cycle});
        }
      }
      rows = [...byCycle.values()].sort((a,b) => a.cycle - b.cycle);
      if (selected !== null && !rows.some(item => item.cycle === selected)) selected = null;
    }
    function sync(nextRun) {
      if (run !== nextRun) {
        run = nextRun; rows = []; selected = null; fetchedAt = 0; indexRequest = null;
        cache.clear(); pending.clear(); errors.clear();
      }
      if (!run || !global.fetch || indexRequest || Date.now() - fetchedAt < 30000) return;
      const requestedRun = run;
      const request = read(`/api/runs/${encodeURIComponent(run)}/artifacts?agent=analysis_agent`);
      indexRequest = request;
      request.then(payload => {
        if (disposed || run !== requestedRun || indexRequest !== request) return;
        if (payload.run_id === run) {
          accept(payload.artifacts);
          refresh?.();
        }
      }).catch(() => {}).finally(() => {
        if (indexRequest === request) { indexRequest = null; fetchedAt = Date.now(); }
      });
    }
    function status() {
      const index = selected === null ? rows.length - 1 : rows.findIndex(item => item.cycle === selected);
      return {index, total: rows.length, item: rows[index] || null, pinned: selected !== null};
    }
    function move(direction) {
      if (![-1,1].includes(direction)) return false;
      const {index} = status(), next = index + direction;
      if (next < 0 || next >= rows.length) return false;
      selected = next === rows.length - 1 ? null : rows[next].cycle;
      return true;
    }
    function saved() {
      const {item, pinned} = status();
      if (!pinned || !item) return null;
      const key = item.url;
      if (cache.has(key)) return cache.get(key);
      if (!pending.has(key) && !errors.has(key) && global.fetch) {
        const requestedRun = run, request = read(key);
        pending.set(key, request);
        request.then(payload => {
          if (disposed || requestedRun !== run || pending.get(key) !== request) return;
          const identity = payload.bo_observation || payload.bo_handoff || {};
          if ((identity.run_id && identity.run_id !== run) || !payload.stress_strain_curve || !payload.utm_metrics) {
            throw new Error('Analysis archive identity is invalid');
          }
          cache.set(key, payload);
          while (cache.size > 3) cache.delete(cache.keys().next().value);
        }).catch(() => {
          if (!disposed && requestedRun === run && pending.get(key) === request) errors.set(key, true);
        }).finally(() => {
          if (pending.get(key) === request) pending.delete(key);
          if (!disposed && requestedRun === run) refresh?.();
        });
      }
      return {history_message: errors.has(key) ? 'Analysis archive could not be loaded.' : 'Loading saved analysis…'};
    }
    function action() {
      const {index,total,item,pinned} = status();
      return `<div class="bo-history-nav" aria-label="Analysis history"><span aria-live="polite">${item ? `Cycle ${item.cycle} · ${index+1}/${total}${pinned?' · Archived':''}` : 'Current analysis'}</span><button type="button" data-anl-history="-1" aria-label="Previous Analysis cycle" ${index<=0?'disabled':''}>&lt;</button><button type="button" data-anl-history="1" aria-label="Next Analysis cycle" ${index>=total-1?'disabled':''}>&gt;</button></div>`;
    }
    return {sync, accept, status, move, saved, action, dispose: () => {disposed=true;cache.clear();}};
  }
  function specimenPreview(s,report,a,h,archived) {
    const g=a.specimen_geometry||{}, identity=g.mass_evidence?.identity||{};
    const run=report.state?.run_id||report.run_id;
    const spec=report.spec?.run_id && report.spec.run_id!==run ? {} : report.spec||{};
    // A pinned cycle must never borrow the currently active print's geometry.
    const id=a.specimen_id||identity.specimen_id||h.specimen_id||a.bo_observation?.specimen_id;
    const candidate=a.candidate_id||a.bo_observation?.candidate_id||h.candidate_id;
    const sid=id||(!archived&&!candidate ? spec.specimen_id : '');
    const rows=(sid||candidate) && s.designActualSpecimenRows
      ? s.designActualSpecimenRows(s.latestDesignAgentReport?.(report)||{},s.latestDesignReport?.(report)||{},report) : [];
    const matching=rows.filter(row=>sid ? row.specimen_id===sid : row.candidate_id===candidate||row.specimen_id===candidate);
    const row=matching.length===1 ? matching[0] : {};
    const current=(sid||row.specimen_id) && (sid||row.specimen_id)===spec.specimen_id ? spec : {};
    const image=s.designImageUrlFromSource?.(row)||'';
    const preview=image && (s.designCaptureImageUrl?.(image)||image);
    const size=g.specimen_size_mm||current.specimen_size_mm;
    const dimensions=Array.isArray(size)&&size.length===3&&size.every(v=>num(v)>0) ? size.map(fmt).join(' × ')+' mm' : '';
    const kind=g.geometry_type||a.bo_observation?.parameters?.geometry_type||h.parameters?.geometry_type||current.geometry_type||current.geometry||row.geometry_type;
    const label=(typeof kind==='string'&&kind!=='specimen' ? kind.replaceAll('_',' ') : sid||row.specimen_id||candidate)||'Awaiting specimen';
    const empty='<svg aria-hidden="true" viewBox="0 0 40 44" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M20 2 38 12V32L20 42 2 32V12ZM2 12 20 22 38 12M20 22V42"/><path stroke-dasharray="3 3" d="M2 32 20 22V2M20 22 38 32"/></svg>';
    return `<aside class="anl-specimen"><header>Specimen${preview?`<a href="${esc(preview)}" target="_blank" rel="noopener" aria-label="Open specimen preview">↗</a>`:''}</header>
      <div class="anl-preview ${row.preview_render_kind==='specimen_preview_png'?'anl-rendered':''}">${preview?`<img src="${esc(preview)}" alt="Generated specimen ${esc(label)}" loading="lazy">`:empty}</div>
      <footer><strong title="${esc(sid||row.specimen_id||label)}">${esc(label)}</strong>
        <small>${esc(dimensions||(!preview&&sid?'Preview unavailable':'Design preview'))}</small></footer></aside>`;
  }
  function runRecord(a,quality,allowed) {
    const m=a.utm_metrics||{}, g=a.specimen_geometry||{}, mass=g.mass_evidence||{};
    const measurement=Array.isArray(mass.gross) ? mass.gross.at(-1) : null;
    const test=a.equipment_result||{};
    const metrics=Object.keys(m).length>0;
    const estimated=/slicer|estimate/.test(g.mass_source||'');
    const completed=/^(verified_complete|completed|success)$/.test(test.status||'');
    const failed=/failed|error|hold|block/.test(test.status||'');
    const rows=[
      [measurement?.received_at,estimated?'Estimate':'Scale',num(g.mass_g)===null?'Mass':fmt(g.mass_g)+' g',estimated?null:measurement?.valid],
      [test.completed_at,'Equipment',num(m.full_curve_peak_force_N)===null?'Compression test':fmt(m.full_curve_peak_force_N/1000)+' kN full peak',failed?false:completed?true:null],
      [a.completed_at,'Analysis',a.utm_curve?.point_count ? fmt(a.utm_curve.point_count)+' samples':'Curves and metrics',quality.ok_for_metrics??(metrics?true:null)],
      [a.bo_handoff?.created_at,'Optimization','BO handoff',allowed,'Ready'],
    ];
    return '<div class="anl-records">'+rows.map(([at,agent,detail,ok,success='Complete'])=>{
      const date=at ? new Date(typeof at==='number'&&at<1e12?at*1000:at) : null;
      const time=date&&Number.isFinite(date.getTime())?date.toLocaleTimeString('en-GB'):'—';
      const status=ok===true?success:ok===false?'Blocked':metrics?'Unverified':'Pending';
      return `<button type="button" data-live-slot-view="timeline" title="Open timeline"><span>${esc(time)}</span><b>${agent}</b><span>${esc(detail)}</span><span class="anl-status ${status.toLowerCase()}">${status}</span></button>`;
    }).join('')+'</div>';
  }
  function createFrontend(s) {
    let mode='fd';
    const expanded=new Set();
    const history = createHistory(() => s.refreshAnalysisReport?.());
    let curveCache = null, curveRequest = null, curveIdentity = '', retryAfter = 0, disposed = false;
    function measuredCurve(report, analysis) {
      const run = String(report.state?.run_id || report.run_id || '');
      const path = String(analysis.analysis_artifacts?.analysis_report || '').replaceAll('\\', '/');
      const marker = `runs/${run}/`, offset = run ? path.indexOf(marker) : -1;
      const relative = offset < 0 ? '' : path.slice(offset + marker.length);
      if (!/^analysis\/[^/]+\/analysis_report\.json$/.test(relative) || relative.split('/').includes('..')) return analysis;
      const sha = analysis.source?.fingerprint?.sha256 || analysis.source?.sha256 || '';
      const identity = `${run}:${relative}:${sha}`;
      if (identity !== curveIdentity) { curveIdentity = identity; retryAfter = 0; }
      if (curveCache?.identity === identity) return {...analysis, stress_strain_curve: curveCache.curve};
      const rows = analysis.stress_strain_curve?.preview || [];
      if (!rows.some(row => row._truncated_items) || !global.fetch || curveRequest || Date.now() < retryAfter) return analysis;
      const controller = new AbortController();
      const timer = global.setTimeout(() => controller.abort(), 30000);
      curveRequest = identity;
      global.fetch(`/api/runs/${encodeURIComponent(run)}/artifact-file/${relative.split('/').map(encodeURIComponent).join('/')}`, {signal: controller.signal})
        .then(response => response.ok ? response.json() : null)
        .then(saved => {
          if (disposed || curveIdentity !== identity) return;
          const savedSha = saved?.source?.fingerprint?.sha256 || saved?.source?.sha256;
          const curve = saved?.stress_strain_curve;
          if ((sha && savedSha !== sha) || !Array.isArray(curve?.preview) || curve.preview.length > 200
              || curve.preview.some(row => row._truncated_items)) return;
          curveCache = {identity, curve};
          s.refreshAnalysisReport?.();
        }).catch(() => {}).finally(() => {
          global.clearTimeout(timer);
          curveRequest = null;
          if (curveIdentity === identity) retryAfter = Date.now() + 15000;
        });
      return analysis;
    }
    const change = e => { if(e.target?.matches?.('[data-anl-curve-mode]')) mode=e.target.value; };
    const toggle = e => {
      if (!e.target?.matches?.('[data-anl-details]')) return;
      const key=e.target.dataset.anlDetails;
      if (e.target.open) expanded.add(key); else expanded.delete(key);
    };
    global.document?.addEventListener('change',change);
    global.document?.addEventListener('toggle',toggle,true);
    function renderDashboard(report={}) {
      history.sync(String(report.state?.run_id || report.run_id || ''));
      const archived = history.saved();
      const a=archived || measuredCurve(report,s.latestAnalysisPayload(report)||{}), m=a.utm_metrics||{}, source=a.source||{};
      const h=(archived ? a.bo_handoff : s.latestAnalysisBoHandoff(report)||a.bo_handoff)||{}, o=h.objective||{}, evaluation=a.objective_evaluation||{};
      const metric=o.metric_name||evaluation.metric_name||evaluation.objective_id;
      const metricLabel=o.name || (/energy_density/.test(metric||'')?'Energy density':/specific_energy|^sea/.test(metric||'')?'Specific energy absorption':metric?String(metric).replaceAll('_',' '):'Awaiting objective');
      const formula=o.expression || evaluation.expression || (/energy_density/.test(metric||'')?'f(x) = ∫ σ(ε) dε':/specific_energy|^sea/.test(metric||'')?'f(x) = (1/m) ∫ F(δ) dδ':'');
      const score=evaluation.score??o.score??h.objective_score??a.objective_score;
      const strain=num(m.evaluation_strain??m.energy_absorption_limit_strain);
      const interval=strain===null?'Evaluation interval not recorded':`0–${fmt(strain*100)}% strain`;
      const quality=a.quality_gate||a.data_quality_gate||{}, allowed=h.ok_for_bo??a.ok_for_bo??quality.ok_for_bo;
      const gate=allowed===true?'Ready for BO':allowed===false?'Blocked':'Awaiting data';
      const card=(cardId,title,body,eyebrow,className='',action='',displayTitle=title)=>
        s.renderDashboardCard(global.AX4LABLiveCards ? displayTitle : title,body,{
          cardId,sectionTitle:title,liveSlot:cardId==='measured_response'?'measured_response':null,
          span:12,tone:'analysis',eyebrow,className,action,
        });
      const objective=`<div class="anl-objective"><div><span class="anl-kicker">${esc(o.direction||'Configured objective')}</span><h3>${esc(metricLabel)}</h3><p>${esc(formula)}${formula?' · ':''}${esc(interval)}</p></div><div class="anl-objective-value"><strong>${fmt(score)}</strong><span>${esc(o.unit||evaluation.unit||'')}</span></div></div>`;
      const ssAvailable = !s.hasStressStrain || s.hasStressStrain(a);
      const fdAvailable=[a.stress_strain_curve,a.utm_curve].some(curve=>
        (curve?.preview||curve?.points||[]).filter(p=>num(p?.displacement_mm??p?.displacement)!==null&&num(p?.force_N??p?.force)!==null).length>=2);
      const stressOnly=ssAvailable&&s.hasStressStrain&&!fdAvailable;
      const selected=stressOnly?'ss':ssAvailable?mode:'fd';
      const selector=`<div class="anl-modes" role="radiogroup" aria-label="Measured quantity">
        <label><input data-anl-curve-mode type="radio" name="anl-curve-view" value="fd" ${stressOnly?'disabled':selected==='fd'?'checked':''}>Force</label>
        <label><input data-anl-curve-mode type="radio" name="anl-curve-view" value="ss" ${ssAvailable?(selected==='ss'?'checked':''):'disabled'}>Stress</label></div>`;
      const charts=a.history_message ? `<p>${esc(a.history_message)}</p>` :
        !a.utm_curve && !a.stress_strain_curve && !Object.keys(m).length
          ? '<div class="ar-viz-empty"><strong>Awaiting data</strong><span>Force and travel appear after measurement.</span></div>' : `
        ${ssAvailable ? '<div class="anl-ss">'+s.renderAnalysisCurveOverlay(a,'ss')+'</div>' : ''}
        <div class="anl-fd">${s.renderAnalysisCurveOverlay(a,'fd')}</div>
        ${strain===null?'':`<span class="anl-limit">${esc(interval)} · shaded evaluation region</span>`}`;
      const curve=`<div class="anl-curves" data-history-pinned="${Boolean(archived)}">
        ${history.action()}${charts}</div>${specimenPreview(s,report,a,h,archived)}`;
      const shortPeak=m.peak_force_limit_reached===false;
      const shortEnergy=m.energy_absorption_limit_reached===false;
      const peakWindow=num(m.peak_force_limit_mm)===null ? "recorded interval"
        : "0–"+fmt(m.peak_force_limit_mm)+" mm"+(shortPeak?" · not reached":"");
      const energyWindow=shortEnergy ? "target not reached" : "50% strain · baseline corrected";
      const measured=[
        ["Peak load",shortPeak?null:m.peak_force_N,"N · "+peakWindow],
        ["Full peak",m.full_curve_peak_force_N,"N · full travel"],
        ["Peak stress",shortPeak?null:m.compressive_strength_MPa,"MPa · "+peakWindow],
        ["Measured travel",m.measured_displacement_max_mm,"mm"],
        ["Absorbed energy",shortEnergy?null:m.energy_absorption_50pct_mJ,"mJ · "+energyWindow],
        ["Specific energy",shortEnergy?null:m.specific_energy_absorption_J_per_g,"J/g · "+energyWindow],
        ["Energy density",shortEnergy||m.energy_density_limit_reached===false?null:m.energy_density_50pct_MJ_per_m3,"MJ/m³ · "+energyWindow],
        ["Raw work",m.energy_absorption_mJ,"mJ · full travel"],
      ];
      const geometry=a.specimen_geometry||{};
      const peakN=shortPeak ? null : num(m.peak_force_N);
      const useN=peakN!==null && Math.abs(peakN)<1000;
      const peakLabel=num(m.peak_force_limit_mm)===null ? 'Peak load' : 'Peak · '+peakWindow;
      const headline=[
        [peakLabel,peakN===null||useN?peakN:peakN/1000,useN?'N':'kN',peakWindow],
        ['Travel',m.measured_displacement_max_mm,'mm','Measured travel'],
        [/estimate|slicer/.test(geometry.mass_source||'')?'Est. mass':'Mass',geometry.mass_g,'g',geometry.mass_source||'Mass'],
      ];
      const metrics=`<details data-anl-details="metrics" ${expanded.has('metrics')?'open':''}>
        <summary class="anl-strip" aria-label="Show all key metrics" title="Show all key metrics">${headline.map(([k,v,u,source])=>
          `<span title="${esc(source)}"><small>${esc(k)}</small><strong>${num(v)===null?'—':Number(v).toLocaleString('en-US',{maximumSignificantDigits:4})}</strong> ${u}</span>`).join('')}</summary>
        <div class="anl-metrics ar-report-metrics">${measured.map(
          ([k,v,u])=>s.renderDashboardMetric(k,fmt(v),u,"info")).join("")}</div></details>`;
      const decisions=Array.isArray(a.decisions)?a.decisions:[];
      const decision=phase=>{const d=decisions.find(x=>x.phase===phase);return !d?'Not recorded':d.ok===false||/hold|block|reject/i.test(d.action||d.option_id||'')?'Held':'Recorded';};
      const progress=`<div class="ar-spm-progress-steps"><div class="ar-spm-progress-node-rail" role="list" aria-label="Analysis processing stages">${[
        ['Measurement',a.utm_curve?.point_count?`${a.utm_curve.point_count} points`:'Awaiting data'],
        ['Processing decision',decision('data_processing')],['Curves & metrics',Object.keys(m).length?'Available':'Awaiting data'],
        ['Evidence review',decision('data_validation')],['BO handoff',gate],
      ].map(([k,v],i)=>{const tone=/Held|Blocked/.test(v)?'warn':/Awaiting|Not recorded/.test(v)?'muted':'ok';return `<div role="listitem" class="ar-spm-progress-node tone-${tone}"><i>${String(i+1).padStart(2,'0')}</i><span>${esc(k)}</span><b class="ar-spm-progress-action">${esc(v)}</b></div>${i<4?`<span class="ar-spm-progress-edge tone-${tone}" aria-hidden="true"></span>`:''}`;}).join('')}</div></div>`;
      const warnings=quality.warnings||a.failure_tags||[];
      const details=`<details data-anl-details="source" ${expanded.has('source')?'open':''}><summary>Source & processing details</summary>${s.renderDashboardRows([
        ['Source',source.path||'Not recorded'],['Parser',source.parser_id||source.format||'Not recorded'],
        ['SHA-256',source.fingerprint?.sha256||source.sha256||'Not recorded'],['Rows',source.row_count_probe??a.utm_curve?.point_count??'Not recorded'],
        ['Geometry',a.specimen_geometry||{}],['Metric values',m],['BO contract',h.schema_version||'Not recorded'],
        ['Canonical curve',a.analysis_artifacts?.canonical_curve||'Not recorded'],['Decision evidence',decisions],['Quality evidence',quality],
      ])}</details>`;
      const summary=`<div class="ar-design-handoff-layout"><div class="ar-design-handoff-main"><span class="tone-${allowed===true?'success':'warning'}">${esc(gate)}</span><strong>${esc(h.candidate_id||a.candidate_id||'Candidate not recorded')}</strong><em>${esc(h.specimen_id||a.specimen_id||'Specimen not recorded')}</em></div><div class="ar-design-metric-strip"><span><b>Next</b>${esc(h.next_agent||'BO')}</span><span><b>Data</b>${quality.ok_for_metrics===false?'Blocked':Object.keys(m).length?'Processed':'Awaiting data'}</span><span><b>Objective</b>${fmt(score)} ${esc(o.unit||evaluation.unit||'')}</span><span><b>Warnings</b>${Array.isArray(warnings)?warnings.length:0}</span></div>${Array.isArray(warnings)&&warnings.length?`<div class="ar-design-note-list">${warnings.map(w=>`<span>${esc(w)}</span>`).join('')}</div>`:''}</div>${details}`;
      const record=runRecord(a,quality,allowed)+`<details data-anl-details="progress" ${expanded.has('progress')?'open':''}><summary>Agentic progress</summary>${progress}</details>`;
      const metricsLabel=global.AX4LABLivePresentation?.current?.()?.canvas?.pages?.analysis?.find(item=>item.id==='metrics')?.label;
      const timeline='<button class="anl-timeline" type="button" data-live-slot-view="timeline">Timeline ↗</button>';
      return card('measured_response','Measured Response',curve,'experimental data','anl-overview anl-main',selector,'Measured response')
        +card('metrics','Key Metrics',metrics,'measured values','anl-overview anl-summary'+(metricsLabel?' anl-custom':''))
        +card('stages','Agentic Progress',record,'analysis workflow','anl-overview anl-record',timeline,'Run record')
        +card('objective','Objective',objective,'experiment objective')
        +s.renderDashboardCard('Data Quality & BO Handoff',summary,{span:12,cardId:'handoff',tone:allowed===true?'success':'warning',eyebrow:'anl → bo',className:'ar-design-reference-card ar-design-handoff-card'});
    }
    function dispose(){disposed=true;history.dispose();global.document?.removeEventListener('change',change);global.document?.removeEventListener('toggle',toggle,true);}
    function archiveCycle() {
      const {pinned,item}=history.status();
      return pinned ? item?.cycle : null;
    }
    return Object.freeze({renderReport:renderDashboard,renderDashboard,moveHistory:history.move,archiveCycle,dispose});
  }
  global.AX4LABAnalysisUI=Object.freeze({createFrontend,createHistory});
})(typeof window!=='undefined'?window:globalThis);
