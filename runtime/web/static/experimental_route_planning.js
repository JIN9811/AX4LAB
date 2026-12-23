/* Read-only projections of the planning review and one observed orchestrator invocation. */
(() => {
  'use strict';
  const host = document.getElementById('live-route-planning');
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const label = text => String(text).replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
  // The IDE and Live project the same compiled proposal without installing it in the editor.
  window.ExperimentalRoutePlanning = { mountAuthoredGraph };
  if (!host) return;
  const names = {mission: 'Mission contract', plan: 'Build route', decide: 'Decide handoff', report: 'Record decision'};
  const stepLabel = id => Object.hasOwn(names, id) ? names[id] : label(id);
  const heading = host.querySelector('[data-route-phase]');
  const panelTitle = host.querySelector('header h3');
  const originalTitle = panelTitle.textContent;
  const traceHost = host.querySelector('[data-route-trace]');
  const routeHost = host.querySelector('[data-route-map]');
  let traceKey = '', mapKey = '', selectedStage = '', selectionScope = '';

  function inspectTrace(state, events) {
    // Duplicate SSE/history records share the invocation, graph revision and node identity.
    const groups = new Map();
    for (const event of events) {
      const p = event.payload, type = event.event_type || event.type || '';
      if (p?.schema !== 'ax4lab.execution_trace.v1' || p.module_id !== 'orchestrator' ||
          !state.run_id || p.run_id !== state.run_id || p.loop_index !== state.loop_count ||
          (event.run_id && event.run_id !== p.run_id) || !p.invocation_id || !p.graph_revision ||
          !type.startsWith('execution.')) continue;
      const key = JSON.stringify([p.invocation_id, p.graph_revision]);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({p, type, time: event.ts || event.timestamp || ''});
    }
    // Prefer the most recently opened invocation, even if an older attempt reports late.
    const groupsByStart = [...groups.values()].map(rows => {
      rows.sort((a,b) => a.time.localeCompare(b.time));
      return {rows, start: (rows.find(row => row.type === 'execution.graph.started') || rows[0]).time};
    }).sort((a,b) => a.start.localeCompare(b.start));
    const rows = groupsByStart.at(-1)?.rows;
    if (!rows) return null;
    const nodes = new Map(), edges = new Map();
    let status = 'Partial trace';
    for (const {p, type} of rows) {
      if (type.startsWith('execution.graph.')) status = label(type.slice('execution.graph.'.length));
      if (type.startsWith('execution.node.') && p.node_id) {
        const previous = nodes.get(p.node_id);
        if (p.status !== 'started' || !previous) nodes.set(p.node_id, p.status);
      }
      if (type === 'execution.edge.traversed' && p.edge?.source && p.edge.target) {
        edges.set(p.edge.source, {target: p.edge.target, outcome: p.edge.on});
      }
    }
    return {revision: rows[0].p.graph_revision, invocation: rows[0].p.invocation_id,
      status, nodes: [...nodes], edges: [...edges]};
  }

  function paintTrace(trace) {
    const key = JSON.stringify(trace);
    if (key === traceKey) return;
    traceKey = key;
    traceHost.replaceChildren(el('h4', '', 'Orchestrator activity'));
    if (!trace) {
      traceHost.append(el('p', 'erp-note', 'No recent planner events for this cycle.'));
      return;
    }
    const chain = el('ol', 'erp-steps');
    const edges = new Map(trace.edges);
    trace.nodes.forEach(([id, status], i) => {
      const item = el('li', 'erp-step');
      const chip = el('div', 'erp-node');
      chip.dataset.status = status;
      chip.append(el('strong', '', stepLabel(id)), el('small', '', label(status || 'unknown')));
      item.append(chip);
      const edge = edges.get(id);
      if (edge && edge.target === trace.nodes[i + 1]?.[0]) {
        const link = el('span', 'erp-link', '→');
        link.setAttribute('aria-label', id + ' → ' + edge.target + ' · ' + edge.outcome);
        link.title = edge.outcome;
        if (edge.outcome && edge.outcome !== 'next') link.append(el('small', '', edge.outcome));
        item.append(link);
      }
      chain.append(item);
    });
    const meta = el('small', 'erp-note', 'Invocation ' + trace.status.toLowerCase() + ' · ' + String(trace.revision).slice(0, 10));
    meta.title = 'Invocation ' + trace.invocation + ' · graph revision ' + trace.revision;
    traceHost.append(chain, meta);
  }

  function planningView(state) {
    const pending = state.pending_request;
    const draft = pending?.purpose === 'route_design' && pending.request?.draft;
    if (draft) {
      const stale = state.route_design_stale;
      const reviewed = pending.request.reviewed_digest === draft.digest;
      let phase = reviewed ? 'reviewed' : 'review';
      if (draft.objective_holds?.length || draft.protocol_holds?.length) phase = 'hold';
      if (draft.kind === 'unmatched') phase = 'hold';
      if (draft.kind === 'clarify') phase = 'clarify';
      if (stale) phase = 'stale';
      return {phase,
        draft, session: state.planning_session_id, activity: state.route_design_activity};
    }
    if (state.route_design_activity) return {phase: 'designing', session: state.planning_session_id, activity: state.route_design_activity};
    const review = pending?.purpose === 'run_review' ? pending.request?.review : null;
    if (review) {
      const {graph, identity, measurement_plan: plan} = review;
      if (!identity?.graph_digest || !Array.isArray(graph?.transitions)) return {phase: 'Review unavailable'};
      const stale = identity.setup_revision !== state.setup?.revision;
      let phase = 'Awaiting route review';
      if (stale) phase = 'Setup changed · review again';
      else if (plan?.status === 'hold') phase = 'Measurement on hold';
      else if (plan?.sha256 && plan.sha256 === review.confirmed_measurement_sha256) phase = 'Measurement plan confirmed';
      return {phase, title: 'Route in review', id: graph.id, version: graph.version, entry: graph.entry,
        digest: identity.graph_digest, revision: identity.setup_revision, goal: pending.request.agreed_inputs?.goal,
        edges: graph.transitions, holds: plan?.holds || [], scope: [state.run_id, pending.pending_id, identity.graph_digest]};
    }
    const plan = state.run_metadata?.latest_orchestration_plan;
    const phase = state.module_approval ? 'Awaiting execution approval'
      : pending?.purpose === 'provide_inputs' ? 'Collecting setup inputs'
      : pending?.purpose === 'begin_planning' ? 'Awaiting planning inputs' : 'No route in review';
    if (!state.run_id || plan?.schema !== 'orchestration_plan.v1' || plan.run_id !== state.run_id ||
        plan.loop_id !== state.loop_count || plan.current_stage !== state.stage || !Array.isArray(plan.route)) return {phase};
    return {phase, title:'Configured stage order', id:plan.graph_id, steps:plan.route};
  }

  // A folded default route gives loops stable positions. Every distinct directed
  // pair remains visible; parallel conditions are listed individually on selection.
  function topology(stages, edges, selected, inspect, stageName = label, groupLabel = 'Reviewed route stages', width = host.clientWidth - 30, preserveOrder = false) {
    const section = el('div','erp-topology');
    section.setAttribute('role','group');
    section.setAttribute('aria-label',groupLabel);
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('aria-hidden','true');
    section.append(svg);
    const order = new Set();
    const defaults = new Map(edges.filter(e=>e.default).map(e=>[e.from_stage,e.to_stage]));
    for (const start of stages) {
      let id = start;
      while (id && !order.has(id)) { order.add(id); id = preserveOrder ? null : defaults.get(id); }
    }
    const buttons = new Map();
    for (const id of order) {
      const button = el('button','erp-map-node',stageName(id));
      button.type = 'button';
      button.title = stageName(id);
      button.setAttribute('aria-pressed', String(id === selected));
      button.onclick = () => {
        selected = id;
        for (const [stage, b] of buttons) b.setAttribute('aria-pressed', String(stage === id));
        drawLinks(); inspect(id);
      };
      buttons.set(id,button); section.append(button);
    }
    const pairs = new Map(edges.map(e=>[JSON.stringify([e.from_stage,e.to_stage]),e]));
    const coords = new Map();
    let columns = 0;
    function drawLinks() {
      if (!coords.size) return;
      svg.replaceChildren();
      // Draw the selected branches last so crossings cannot hide their direction.
      const sorted = [...pairs.values()].sort((a,b)=>Number(a.from_stage===selected)-Number(b.from_stage===selected));
      for (const edge of sorted) {
        const a = coords.get(edge.from_stage), b = coords.get(edge.to_stage);
        const active = edge.from_stage === selected;
        let path, x, y, dx, dy;
        if (a === b) {
          x=a.x+19; y=a.y-15; dx=0; dy=1;
          path='M '+(a.x-12)+' '+(a.y-15)+' C '+(a.x-20)+' '+(a.y-37)+' '+x+' '+(a.y-37)+' '+x+' '+y;
        } else if (a.y === b.y && Math.abs(a.x-b.x) === 120) {
          dx=Math.sign(b.x-a.x); dy=0; x=b.x-dx*45; y=b.y;
          path='M '+(a.x+dx*45)+' '+a.y+' L '+x+' '+y;
        } else {
          const dir=b.y>=a.y ? 1 : -1;
          const offset=a.x<b.x ? 9 : -9;
          const sy=a.y+15*dir;
          x=b.x-offset; y=b.y-15*(a.y===b.y?-dir:dir); dx=0; dy=a.y===b.y?-dir:dir;
          const lane=sy+dir*(16+(Math.abs(a.x-b.x)/120)%3*3);
          path='M '+(a.x+offset)+' '+sy+' C '+(a.x+offset)+' '+lane+' '+x+' '+(y-dy*20)+' '+x+' '+y;
        }
        const line=document.createElementNS(svg.namespaceURI,'path');
        line.setAttribute('d',path);
        line.setAttribute('class',active?'erp-map-edge selected':'erp-map-edge');
        const arrow=document.createElementNS(svg.namespaceURI,'path');
        arrow.setAttribute('class',active?'erp-map-arrow selected':'erp-map-arrow');
        arrow.setAttribute('d','M '+x+' '+y+' l '+(-dx*6+dy*3)+' '+(-dy*6-dx*3)+' l '+(-dy*6)+' '+(dx*6)+' Z');
        svg.append(line,arrow);
      }
    }
    function layout(width) {
      const count=Math.min(order.size,Math.max(2,Math.min(6,Math.floor(width/105))));
      if (count===columns) return;
      columns=count;
      const height=Math.ceil(order.size/columns)*68+12;
      const totalWidth=columns*120;
      section.style.height=height+'px';
      svg.setAttribute('viewBox','0 0 '+totalWidth+' '+height);
      svg.setAttribute('preserveAspectRatio','none');
      let i=0;
      for (const [id,button] of buttons) {
        const row=Math.floor(i/columns), col=row%2?columns-1-i%columns:i%columns;
        const x=col*120+60,y=row*68+40;
        coords.set(id,{x,y});
        button.style.left=100*x/totalWidth+'%';
        button.style.top=y+'px'; button.style.width=100*88/totalWidth+'%';
        ++i;
      }
      drawLinks();
    }
    layout(width);
    const observer = new ResizeObserver(entries=>layout(entries[0].contentRect.width));
    observer.observe(section);
    return {section, observer};
  }

  const reviewLabels = {
    designing: ['Designing', '설계 중'], review: ['Ready for review', '검토 대기'],
    reviewed: ['Plan reviewed', '계획 검토 완료'], stale: ['Replanning required', '재설계 필요'],
    clarify: ['Awaiting details', '추가 정보 필요'], hold: ['Review on hold', '검토 보류'],
  };
  const stageNamesKo = {
    idle: '시작', specimen: '시편 제작', equipment: '장비 시험', analysis: '분석',
    design: '설계', knowledge: '지식 관리', complete: '완료', manipulation: '로봇 조작',
    vision: '비전', guardian: '안전 검토', bo: 'BO', error: '오류',
  };
  function interfaceLanguage() {
    // A proposal may be written in a different language from the workspace.
    const lang = document.documentElement.lang || 'en';
    const ko = String(lang).toLowerCase().startsWith('ko');
    return (en, kr) => ko ? kr : en;
  }

  function disclosure(title) {
    const group = el('details', 'erp-disclosure');
    group.append(el('summary', '', title));
    return group;
  }
  function fact(list, term, value) {
    const row = el('div', 'erp-fact');
    row.append(el('dt', '', term), el('dd', '', value));
    list.append(row);
  }
  function knowledgeSources(facts, evidence, t) {
    if (!evidence || evidence.owner !== 'knowledge_agent' || !Array.isArray(evidence.sources)) return;
    fact(facts, t('Evidence retrieved by', '근거 검색 담당'), evidence.owner);
    if (!evidence.sources.length) {
      fact(facts, t('Retrieved sources', '검색한 자료'), t('No matching source', '일치하는 자료 없음'));
      return;
    }
    const cited = new Set(evidence.cited_source_ids || []);
    for (const source of evidence.sources) {
      const id = source.source_id;
      const status = cited.has(id) ? t('Cited in proposal', '제안에서 인용') : t('Retrieved source', '검색한 자료');
      fact(facts, status, [id, source.revision].filter(Boolean).join(' · '));
      const data = source.facts || {};
      if (data.metric) fact(facts, t('Measured quantity', '측정량'), [data.metric, data.unit].filter(Boolean).join(' · '));
      if (data.geometry) fact(facts, t('Geometry', '형상'), data.geometry);
      if (data.specimen_dimensions_mm) fact(facts, t('Specimen dimensions', '시편 치수'), data.specimen_dimensions_mm.join(' × ') + ' mm');
      for (const [name, bounds] of Object.entries(data.parameter_bounds_mm || {}))
        fact(facts, name, bounds.join('–') + ' mm');
      if (data.compression_window_mm) fact(facts, t('Compression interval', '압축 구간'), data.compression_window_mm.join('–') + ' mm');
      if (data.mass_source) fact(facts, t('Mass source', '질량 출처'), data.mass_source);
      if (data.method) fact(facts, t('Measurement method', '측정법'), data.method);
    }
  }
  function reviewProtocol(protocol, t, study, samplingEvidence) {
    const box = el('section','erp-protocol');
    box.append(el('h4','',t('Experiment protocol','실험 프로토콜')), el('p','erp-protocol-question',protocol.question));
    const metrics = el('ul', 'erp-metrics');
    for (const endpoint of protocol.endpoints) {
      const row = el('li','');
      const bindings = {
        registered_protocol: t('Registered protocol','등록된 프로토콜'),
        registered_study_protocol: t('Historical study protocol','이전 실험 측정법'),
        reported_operation: t('Reported operation','작업 보고 확인'),
        unverified: t('Unverified','연결 미확인'),
      };
      row.append(el('strong','',endpoint.metric + (endpoint.unit ? ' (' + endpoint.unit + ')' : '')),
        el('small','', [endpoint.stage, endpoint.operation, bindings[endpoint.binding]].filter(Boolean).join(' · ')));
      metrics.append(row);
    }
    if (metrics.childElementCount) box.append(el('span','erp-term',t('Planned measurements','측정할 항목')), metrics);
    const detail = disclosure(t('Conditions and sampling','조건 및 표본 설계'));
    const facts = el('dl', 'erp-facts');
    if (study?.history) {
      const history = study.history;
      fact(facts, t('Reference study','참조 실험'), study.title + ' · ' + study.study_id);
      fact(facts, t('Specimen dimensions','시편 치수'), history.specimen_dimensions_mm.join(' × ') + ' mm');
      for (const [name, [low, high]] of Object.entries(history.parameter_bounds_mm)) {
        fact(facts, {cell_size_mm:t('Cell size','셀 크기'), wall_thickness_mm:t('Wall thickness','벽 두께')}[name] || label(name),
          low + '–' + high + ' mm');
      }
      const measurement = history.historical_observation;
      fact(facts, t('Compression interval','압축 구간'), measurement.compression_window_mm.join('–') + ' mm');
      fact(facts, t('Mass source','질량 출처'), measurement.mass_source === 'slicer'
        ? t('Slicer estimate (g)','슬라이서 추정 질량 (g)') : measurement.mass_source);
    }
    if (protocol.factors.length) fact(facts,t('Factors','인자'),protocol.factors.join(' · '));
    fact(facts,t('Comparison','비교 조건'),protocol.comparison);
    fact(facts,samplingEvidence ? t('Proposed sampling','모델이 제안한 표본 설계') : t('Sampling','표본 설계'),protocol.sampling);
    fact(facts,t('Replicates per condition','조건별 반복 수'),protocol.replicates ?? t('Unspecified','미지정'));
    for (const endpoint of protocol.endpoints) {
      const source = [endpoint.method, endpoint.source, endpoint.receipt].filter(Boolean);
      if (source.length) fact(facts,endpoint.metric,source.join(' · '));
      for (const [name, value] of Object.entries(endpoint.parameters || {})) {
        if (name === 'method' && value === endpoint.method) continue;
        fact(facts,label(name),typeof value === 'object' ? JSON.stringify(value) : value);
      }
    }
    for (const limit of protocol.limitations) fact(facts,t('Limitation','한계'),limit);
    detail.append(facts); box.append(detail);
    return box;
  }

  function operatorRevisionEdit(draft) {
    const record = draft.inverse_design, edit = record?.operator_edit, actions = record?.program?.actions;
    if (draft.trigger !== 'operator_revision' || record?.response_composition !== 'operator_edit'
        || !edit || !Number.isInteger(edit.parent_revision) || edit.parent_revision + 1 !== draft.revision
        || edit.parent_digest !== draft.parent_digest || !/^[a-f0-9]{64}$/.test(edit.parent_digest)
        || !Array.isArray(actions) || !Array.isArray(edit.action_changes) || edit.action_changes.length !== actions.length
        || !edit.action_changes.every(value => ['added','revised','retained'].includes(value))) return null;
    return edit;
  }

  function designHistory(draft, stageName, t) {
    const detail = disclosure(draft.trigger === 'environment_changed' ? t('Environment change','환경 변경 내역')
      : t('Operator revision','계획 수정 내역'));
    const facts = el('dl', 'erp-facts');
    const edit = operatorRevisionEdit(draft);
    if (edit) {
      const record = draft.inverse_design;
      fact(facts,t('Operator request','사용자 수정 요청'),record.operator_request);
      fact(facts,t('Reviewed parent','수정 기준'),`r${edit.parent_revision} · ${edit.parent_digest}`);
      const states = [
        ['added',t('Connections added in this draft','이번에 추가된 연결')],
        ['revised',t('Connections revised in this draft','이번에 수정된 연결')],
        ['retained',t('Connections retained from the parent','이전 초안에서 유지된 연결')],
      ];
      for (const [status, term] of states) {
        const sources = new Set();
        let count = 0;
        record.program.actions.forEach((action, i) => {
          if (action.op === 'connect' && edit.action_changes[i] === status) { sources.add(action.source); count++; }
        });
        fact(facts,term, count ? count + t(' · from ', '개 · 출발 ') + [...sources].map(stageName).join(', ') : '0');
      }
      const removed = Object.entries(edit.removed_by_source || {});
      if (removed.length) fact(facts,t('Removed connections by source','삭제된 연결 · 출발 단계별'),
        removed.map(([source,count]) => `${stageName(source)} (${count})`).join(', '));
    }
    const change = draft.change;
    if (!change) { detail.append(facts); return detail; }
    if (change.previous_summary) fact(facts,t('Previous plan','이전 계획'),change.previous_summary);
    if (change.previous_graph && change.previous_graph !== draft.graph_id)
      fact(facts,t('Previous graph','이전 그래프'),change.previous_graph);
    for (const [ids, term] of [[change.added, t('Added stages','추가 단계')], [change.removed,t('Removed stages','제외 단계')],
        [change.revised_steps,t('Revised stages','수정 단계')]]) {
      if (ids.length) fact(facts,term,ids.map(stageName).join(', '));
    }
    if (change.order_changed && !change.added.length && !change.removed.length)
      fact(facts,t('Order','순서'),t('Stage order changed','단계 순서 변경'));
    detail.append(facts);
    return detail;
  }

  function authoredTopology(actions) {
    const nodes = new Map(), edges = [];
    for (const action of actions) {
      if (action.op === 'add_node') {
        nodes.set(action.stage, action.purpose);
      } else if (action.op === 'connect') {
        for (const id of [action.source, action.target]) if (!nodes.has(id)) nodes.set(id, '');
        edges.push({from_stage: action.source, to_stage: action.target, reason: action.reason,
          default: action.default_route ?? !action.when, condition: action.when});
      }
    }
    return {nodes, edges};
  }

  function mountAuthoredGraph(target, graph, {stageName = id => id === 'bo' ? 'BO' : label(id), actions, focus, runtime,
    build, resume, t = (en) => en} = {}) {
    const shown = actions && authoredTopology(actions);
    const nodes = graph.nodes.filter(n => !shown || shown.nodes.has(n.id));
    if (!nodes.length && !runtime) {
      target.replaceChildren();
      return;
    }
    const nodeById = new Map(nodes.map(n => [n.id,n]));
    const order = [...new Set([...graph.itinerary, ...nodeById.keys()])].filter(id => nodeById.has(id));
    const edges = graph.edges.filter(e => !shown || shown.edges.some(a =>
      a.from_stage === e.source && a.to_stage === e.target && (a.condition || null) === (e.when || null)
        && a.default === (e.default_route ?? !e.when)
    )).map(e => ({from_stage:e.source,to_stage:e.target,default:e.default_route ?? !e.when,condition:e.when,reason:e.reason}));
    const detail = el('section', 'erp-stage-detail');
    let player;
    const inspect = (id, module) => {
      player?.inspect(id);
      const node = nodeById.get(id);
      detail.replaceChildren(el('strong','',module?.label || stageName(id)));
      if (!node) {
        detail.append(el('p','erp-note',module?.handler || module?.metadata?.plane || id));
        return;
      }
      if (node.purpose) detail.append(el('p','',node.purpose));
      for (const edge of edges.filter(e => e.from_stage === id)) {
        const conditional = !edge.condition ? '' : edge.condition === 'requested' ?
          t(' (proposed branch)', ' (제안 분기)') : ' (' + edge.condition + ')';
        detail.append(el('p','erp-note','→ '+stageName(edge.to_stage)+conditional+(edge.reason ? ' · '+edge.reason : '')));
      }
    };
    const selected = nodeById.has(focus) ? focus : order[0];
    if (runtime) {
      const map = window.mountReviewRuntimeMap(target,runtime,edges,inspect);
      target.prepend(detail);
      const edits = build || [
        ...nodes.map(n=>({op:'add_node',stage:n.id,purpose:n.purpose})),
        ...graph.edges.map(e=>({...e,op:'connect'}))
      ];
      if (edits.length) {
        const route = edges.length && routePlayer(target,map,detail,edges,graph.itinerary,nodeById,stageName,t);
        player = buildPlayer(target,map,detail,edits,route,stageName,resume);
      }
      return {zoom:map.zoom, pause:()=>player?.pause(), position:()=>player?.position(),
        disconnect() {player?.pause();map.observer.disconnect();}};
    }
    const map = topology(order, edges, selected, inspect, stageName,
      t('Agent-designed graph', '에이전트가 설계한 그래프'),target.clientWidth || 480, true);
    inspect(selected);
    target.replaceChildren(map.section, detail);
    return map.observer;
  }

  // Graph-edit order is different from traversal order (and can include loops).
  // This is a presentation clock, never an estimate of model or execution time.
  function buildPlayer(target, map, detail, edits, route, stageName, resume) {
    const bar = el('div','orc-route-controls');
    const count = el('span','orc-route-count');
    const progress = el('progress','orc-build-progress');
    progress.setAttribute('aria-label','Map construction');
    progress.max = edits.length;
    let timer = null, index = 0;
    function control(name, text, click) {
      const b = el('button','orc-action',text);
      b.type = 'button';
      b.setAttribute('aria-label',name);
      b.title = name;
      b.onclick = click;
      return b;
    }
    const prev = control('Previous edit','‹',()=>{pause();show(index-1);});
    const play = control('Play build','Play',()=>timer === null ? run() : pause());
    const next = control('Next edit','›',()=>{pause();show(index+1);});
    const full = control('Show full map','Full map',()=>{
      pause();
      map.assemble(null);
      bar.hidden = progress.hidden = true;
      if (route) route.restore();
      else {detail.replaceChildren();map.highlight();}
      replay.hidden = false;
    });
    const replay = control('Replay build','Replay build',()=>start(0,true));
    bar.append(count,prev,play,next,full);
    if (route) route.bar.append(replay);
    else target.prepend(replay);
    target.prepend(bar);
    map.section.before(progress);
    function playing(on) {
      play.textContent = on ? 'Pause' : next.disabled ? 'Replay' : 'Play';
      play.title = on ? 'Pause build' : next.disabled ? 'Replay build' : 'Play build';
      play.setAttribute('aria-label',play.title);
    }
    function pause() {
      clearInterval(timer);
      timer = null;
      route?.pause?.();
      playing(false);
    }
    function show(i) {
      const action = edits[i];
      if (!action) return;
      index = i;
      prev.disabled = !i;
      next.disabled = i === edits.length-1;
      progress.value = i+1;
      count.textContent = 'Build · '+(i+1)+' / '+edits.length;
      const missing = map.assemble(edits.slice(0,i+1));
      const adding = action.op === 'add_node';
      map.highlight(adding ? action.stage : action.source, action.target);
      const title = adding ? 'Add node · '+stageName(action.stage)
        : (action.when ? 'Branch' : 'Connect')+' · '+stageName(action.source)+' → '+stageName(action.target);
      detail.replaceChildren(el('strong','',title));
      if (action.when) detail.append(el('code','',action.when));
      const note = action.purpose || action.reason;
      if (note) detail.append(el('p','',note));
      if (missing) detail.append(el('p','erp-note','Some stages are not bound to this runtime map.'));
      if (next.disabled) pause();
      else playing(timer !== null);
    }
    function run() {
      if (next.disabled) show(0);
      if (next.disabled) return;
      playing(true);
      timer = setInterval(()=>{
        if (!bar.getClientRects().length || document.hidden) return pause();
        show(index+1);
      }, Math.max(450,Math.min(1450,20000/edits.length)));
    }
    function start(i, auto) {
      pause();
      if (route) route.bar.hidden = true;
      replay.hidden = true;
      bar.hidden = progress.hidden = false;
      show(i);
      if (auto && !next.disabled) run();
    }
    if (resume?.live) {
      // The response is incomplete. Never run a playback clock, predict a total
      // or expose a route tour while the provider is still editing the graph.
      show(edits.length-1);
      const nodes = new Set(), connections = edits.filter(e=>e.op==='connect');
      for (const edit of edits) {
        if (edit.stage) nodes.add(edit.stage);
        if (edit.source) nodes.add(edit.source);
        if (edit.target) nodes.add(edit.target);
      }
      count.textContent = nodes.size+' nodes · '+connections.length+' links';
      bar.replaceChildren(count);
      progress.removeAttribute('value');
      replay.hidden = true;
      if (route) route.bar.hidden = true;
    } else if (resume?.latest) start(edits.length-1,false);
    else start(resume?.index || 0,resume?.playing ?? true);
    return {pause, inspect(id) {
      pause();
      if (bar.hidden && route) route.inspect(id);
    }, position:()=>({index,playing:timer !== null})};
  }

  // Walk the declared path first. Remaining edges are alternatives, not further
  // actions after a terminal node. No transition is inferred from node order.
  function routePlayer(target, map, detail, edges, itinerary, nodes, stageName, t) {
    const remaining = new Set(edges);
    const path = [];
    for (let i = 1; i < itinerary.length; i++) {
      const edge = edges.find(e=>e.from_stage === itinerary[i-1] && e.to_stage === itinerary[i]);
      if (edge) { path.push(edge); remaining.delete(edge); }
    }
    const sequence = [...path, ...remaining];
    const bar = el('div','orc-route-controls');
    const count = el('span','orc-route-count');
    const control = (name, text, click) => {
      const b = el('button','orc-action',text);
      b.type = 'button';
      b.setAttribute('aria-label',name);
      b.onclick = click;
      return b;
    };
    let index = 0, timer = null;
    const prev = control(t('Previous connection','이전 연결'),'‹',()=>{ pause(); show(index-1); });
    const next = control(t('Next connection','다음 연결'),'›',()=>{ pause(); show(index+1); });
    const play = control('','',()=>{
      if (timer !== null) return pause();
      show(index === sequence.length-1 ? 0 : index);
      play.textContent = t('Pause','일시 정지');
      play.setAttribute('aria-label',t('Pause route','재생 일시 정지'));
      timer = setInterval(()=>{
        if (!bar.getClientRects().length || document.hidden) return pause();
        show(index+1);
        if (index === sequence.length-1) pause();
      }, 2400);
    });
    function pause() {
      clearInterval(timer);
      timer = null;
      play.textContent = t('Play','재생');
      play.setAttribute('aria-label',t('Play route','경로 재생'));
    }
    function position(i) {
      index = i;
      prev.disabled = index <= 0;
      next.disabled = index === sequence.length-1;
      count.textContent = (index < path.length ? t('Path','경로') : t('Branch','분기'))+'  ·  '+(i+1)+' / '+sequence.length;
    }
    function show(i) {
      if (!sequence[i]) return;
      position(i);
      const edge = sequence[i];
      map.highlight(edge.from_stage, edge.to_stage);
      const caption = el('strong','',stageName(edge.from_stage)+' → '+stageName(edge.to_stage));
      detail.replaceChildren(caption);
      if (edge.condition) detail.append(el('code','',edge.condition));
      const reason = edge.reason || nodes.get(edge.from_stage)?.purpose;
      if (reason) detail.append(el('p','',reason));
    }
    bar.append(count,prev,play,next);
    play.hidden = sequence.length < 2;
    detail.setAttribute('aria-live','polite');
    target.prepend(bar);
    pause();
    show(0);
    return {
      bar, restore() {bar.hidden = false;show(index);},
      inspect(id) {
        pause();
        const i = sequence.findIndex(edge=>edge.from_stage === id);
        if (i >= 0) position(i);
        count.textContent = stageName(id);
      },
      pause
    };
  }

  function inverseComparison(review, stageName, t) {
    const detail = disclosure(t('Compare with registered routes', '등록된 경로와 대조'));
    const pair = ([source,target]) => stageName(source) + ' → ' + stageName(target);
    for (const row of review.comparisons) {
      detail.append(el('h4', '', row.graph_id + ' · ' + row.graph_version));
      const facts = el('dl', 'erp-facts');
      const totalDefaults = row.matched_default_count + row.missing_defaults.length;
      fact(facts, t('Matched / registered default connections','일치 / 등록 기본 연결'), row.matched_default_count + ' / ' + totalDefaults);
      for (const [nodes, name] of [[row.extra_nodes, t('Stages only in the proposal', '제안에만 있는 단계')],
        [row.missing_nodes, t('Stages only in the registered route', '등록 경로에만 있는 단계')]]) {
        if (nodes.length) fact(facts, name, nodes.map(stageName).join(', '));
      }
      for (const [edges, name] of [[row.extra_defaults,t('Default connections only in the proposal','제안에만 있는 기본 연결')],
        [row.missing_defaults,t('Default connections only in the registered route','등록 경로에만 있는 기본 연결')],
        [row.extra_requested,t('Additional requested branches','추가로 제안한 분기')]]) {
        if (edges.length) fact(facts, name, edges.map(pair).join(' · '));
      }
      if (row.retained_conditionals.length) {
        const guards = row.retained_conditionals.map(edge =>
          pair([edge.source,edge.target]) + ' (' + [edge.condition,edge.condition_key,edge.condition_value]
            .filter(value => value !== undefined && value !== null && value !== '').join(' · ') + ')');
        fact(facts, t('Conditions from this registered route','등록 경로의 분기 조건') + ' (' + guards.length + ')', guards.join(' / '));
      }
      for (const issue of row.issues) fact(facts,t('Review finding','검토 사항'),issue);
      detail.append(facts);
    }
    return detail;
  }

  function paintDesign(model) {
    const {draft, activity} = model;
    const t = interfaceLanguage();
    panelTitle.textContent = t('Experiment route design','실험 경로 설계');
    heading.textContent = t(...reviewLabels[activity ? 'designing' : model.phase]);
    const invalidGraph = draft?.inverse_design?.structured_review?.findings?.some(item => item.code === 'invalid_graph');
    const currentEditor = draft?.ide_edit || draft?.authored_graph
      || (draft?.kind === 'unmatched' && invalidGraph && draft.inverse_design.program?.actions?.length);
    if (model.session && (activity || (currentEditor && model.phase !== 'stale'))) {
      const link = el('a', 'btn tiny', t('View agent edits in Runtime IDE', 'Runtime IDE에서 편집 과정 보기'));
      link.href = '/ide?' + new URLSearchParams({session_id: model.session, route_review: activity ? 'pending' : draft.digest});
      link.target = '_blank';
      link.rel = 'noopener';
      routeHost.append(link);
    }
    if (activity) {
      const message = activity === 'awaiting_model'
        ? t('Waiting for the model to propose a route.','모델이 실험 경로를 제안하고 있습니다.')
        : activity === 'repairing_contract'
          ? t('Repairing route contracts', '경로 계약 수정 중')
        : ['authoring_graph','streaming_graph','revising_graph'].includes(activity)
          ? t('The agent is authoring nodes and connections.', '에이전트가 노드와 연결 액션을 작성하고 있습니다.')
          : t('Checking the proposed transitions against the registered graph.','제안된 연결을 등록된 그래프와 대조하고 있습니다.');
      const status = el('p', 'erp-note', message);
      status.setAttribute('role','status');
      routeHost.append(status);
    }
    if (!draft) return;
    const stageName = id => t(id === 'bo' ? 'BO' : label(id), stageNamesKo[id] || label(id));
    const review = draft.inverse_design;
    const meta = el('div','erp-design-meta');
    const comparison = Array.isArray(review?.comparisons);
    const operatorEdit = operatorRevisionEdit(draft);
    const initial = draft.trigger === 'initial_request' && draft.revision === 1 && !draft.parent_digest;
    meta.append(el('h4','', activity ? t('Previous draft','이전 초안') : operatorEdit
      ? t('Agent draft revised at your request','사용자 요청에 따라 에이전트가 수정한 초안') : draft.authored_graph
      ? t('Agent-designed LangGraph', '에이전트가 설계한 LangGraph') : comparison
      ? t('Original proposal from capabilities','가용 기능으로 작성한 제안 원안') : t('Proposed route','제안 경로')),
      el('small','erp-revision', [t('Revision ', '버전 ') + draft.revision,
        initial && t('First draft','첫 초안'), review && draft.model].filter(Boolean).join(' · ')));
    routeHost.append(meta, el('p', 'erp-summary', draft.summary));
    const sampling = review?.sampling_evidence;
    if (Number.isInteger(sampling?.supplied_observation_rows)) {
      const history = sampling.historical_summary;
      const parts = [t('Numerical rows supplied for initial fitting', '초기 학습에 제공된 수치 행') + ' · ' + sampling.supplied_observation_rows];
      if (history) parts.push(t('Historical study summary', '참조 연구 요약') + ' · ' + history.completed_observations + t(' observations', '건'));
      const modes = {none:t('No initial data declared','초기 데이터 사용 안 함'), new:t('Collect new observations','새 관측값 수집 예정'),
        available_rows:t('Proposal assumes existing rows','기존 수치 행 사용 제안')};
      if (modes[sampling.initial_observations]) parts.push(modes[sampling.initial_observations]);
      routeHost.append(el('p','erp-note',parts.join(' / ')));
      if (!draft.protocol && review.proposed_protocol?.sampling) {
        const detail = disclosure(t('Sampling proposed by the model', '모델이 제안한 표본 설계'));
        detail.append(el('p','',review.proposed_protocol.sampling));
        routeHost.append(detail);
      }
    }
    const actions = review && (review.program?.actions || draft.ide_edit?.actions);
    const authored = actions && authoredTopology(actions);
    if (draft.authored_graph) {
      routeHost.append(el('p','erp-note',t('Compiled for review only. Execution is disabled.',
        '검토 전용으로 컴파일했습니다. 실행은 비활성 상태입니다.')));
      const figure = el('div','erp-graph-inspector');
      routeHost.append(figure);
      mapObserver = mountAuthoredGraph(figure, draft.authored_graph, {stageName, t});
    } else if (comparison) {
      const result = {
        matched: t('The proposed connections match one registered route.', '제안한 연결과 일치하는 등록 경로가 하나 있습니다.'),
        divergent: t('The original proposal differs from the registered routes. Review the differences in chat.',
          '제안 원안과 등록 경로가 다릅니다. 차이를 확인하고 대화에서 수정할 수 있습니다.'),
        ambiguous: t('Multiple registered routes match. Route selection is on hold.',
          '제안과 일치하는 등록 경로가 여러 개여서 경로 선택이 보류됐습니다.'),
      };
      routeHost.append(el('p', 'erp-note', result[review.status] || t('Comparison unavailable.','대조 결과를 확인할 수 없습니다.')));
    }
    if (model.phase === 'stale')
      routeHost.append(el('p','erp-hold',t('Setup or availability changed after this review.','검토 이후 설정 또는 가용 상태가 변경되었습니다.')));
    for (const hold of [...(draft.objective_holds || []), ...(draft.protocol_holds || [])])
      routeHost.append(el('p','erp-hold',hold));
    if (!draft.authored_graph && (authored?.nodes.size || (!review && draft.kind === 'plan' && draft.stages.length))) {
      const stages = authored ? [...authored.nodes.keys()] : [...new Set(draft.stages.map(step => step.stage))];
      const stageScope = JSON.stringify([draft.digest, draft.revision]);
      if (selectionScope !== stageScope || !stages.includes(selectedStage)) selectedStage = stages[0];
      selectionScope = stageScope;
      const detail = el('section','erp-stage-detail');
      detail.setAttribute('aria-live','polite');
      const showReadiness = step => {
        if (!step || !(step.operation || step.owner)) return;
        const ready = step.reported_status;
        const status = ready === 'ready' ? t('Reported ready','준비됨 (담당 에이전트 보고)') :
          (!ready || ready === 'unknown') ? t('Readiness unknown','준비 상태 미확인') : ready;
        detail.append(el('small','erp-note',[step.owner,step.operation,status,step.report_source].filter(Boolean).join(' · ')));
      };
      const inspect = id => {
        selectedStage = id;
        detail.replaceChildren();
        if (authored) {
          detail.append(el('strong','',stageName(id)));
          if (authored.nodes.get(id)) detail.append(el('p','',authored.nodes.get(id)));
          for (const edge of authored.edges.filter(row => row.from_stage === id)) {
            const to = stageName(edge.to_stage) + (edge.condition ? ' (' + edge.condition + ')' : '');
            detail.append(el('small','erp-note','→ ' + to + ' · ' + edge.reason));
          }
          for (const step of draft.stages || []) if (step.stage === id) showReadiness(step);
          return;
        }
        for (const [i, step] of draft.stages.entries()) {
          if (step.stage !== id) continue;
          const stageHead = el('div', 'erp-detail-head');
          const stageTitle = el('strong', '', t(step.label, stageName(id)));
          stageTitle.title = step.label;
          stageHead.append(stageTitle, el('small', '', t('Step ', '단계 ') + (i + 1) + ' / ' + draft.stages.length));
          detail.append(stageHead, el('p','',step.purpose));
          const next = draft.transitions[i];
          if (next) detail.append(el('small', 'erp-note',
            t('Next · ', '다음 단계 · ') + stageName(next.to_stage) + (next.default ? '' : ' · ' + next.condition)));
          showReadiness(step);
        }
      };
      const map = topology(stages, authored?.edges || draft.transitions, selectedStage, inspect, stageName, t('Proposed stages','제안 단계'));
      mapObserver = map.observer;
      inspect(selectedStage);
      const figure = el('div','erp-graph-inspector');
      figure.append(map.section, detail);
      routeHost.append(figure);
    }
    if (comparison) routeHost.append(inverseComparison(review, stageName, t));
    if (draft.protocol) routeHost.append(reviewProtocol(draft.protocol, t, draft.study_reference, sampling));
    if (draft.change || operatorEdit) routeHost.append(designHistory(draft, stageName, t));
    const evidence = disclosure(t('Sources and review scope','설계 근거 및 검토 범위'));
    const facts = el('dl','erp-facts');
    if (draft.ide_edit && !review) fact(facts, t('Authoring method','경로 작성 방식'),
      t('Template editing · the model received the existing connections.', '템플릿 편집 · 모델에 기존 연결 제공'));
    if (draft.model && !review) fact(facts,t('Model','모델'),draft.model);
    knowledgeSources(facts, draft.knowledge_evidence, t);
    if (review?.author_agent) fact(facts,t('Authoring agent','작성 에이전트'),review.author_agent);
    if (draft.delivery?.provider) fact(facts,t('Provider','제공자'),draft.delivery.provider);
    if (draft.delivery?.endpoint) fact(facts,t('Configured endpoint','설정된 엔드포인트'),draft.delivery.endpoint);
    if (draft.graph_id) fact(facts,t('Graph template','그래프 템플릿'),[draft.graph_id, draft.graph_version].filter(Boolean).join(' · '));
    if (draft.digest) fact(facts,t('Plan fingerprint','계획 지문'),draft.digest);
    if (review?.input_digest) fact(facts,t('Planning input fingerprint','설계 입력 지문'),review.input_digest);
    if (review?.program_digest) fact(facts,review.structured_review
      ? t('Reviewed proposal fingerprint','검토 대상 제안 지문') : t('Original proposal fingerprint','제안 원안 지문'),review.program_digest);
    if (draft.authored_graph?.topology_digest) fact(facts,t('Compiled topology fingerprint','컴파일된 구조 지문'),draft.authored_graph.topology_digest);
    for (const [owner, ops] of Object.entries(draft.reports || {})) {
      const values = Object.entries(ops).map(([op,status]) => op + ' · ' + status);
      fact(facts,owner,values.length ? values.join(', ') : t('No scoped readiness report','이 계획의 준비 상태 보고 없음'));
    }
    evidence.append(facts);
    routeHost.append(evidence);
    if (draft.kind === 'plan' && !draft.authored_graph) {
      const note = model.phase === 'review' && !activity
        ? t('Review or revise this plan in the chat. Execution requires separate approval.',
            '대화에서 계획을 확인하거나 수정을 요청하세요. 실행하려면 별도 승인이 필요합니다.')
        : t('Execution requires separate approval.','실행하려면 별도 승인이 필요합니다.');
      routeHost.append(el('p','erp-approval-note',note));
    }
  }

  function paintDesignProgress(model, target = traceHost) {
    const t = interfaceLanguage();
    const operatorEdit = !model.activity && model.draft && operatorRevisionEdit(model.draft);
    target.replaceChildren(el('h4','',t('Design process','설계 과정')));
    const steps = el('ol', 'erp-build-steps');
    const items = [[t('Check capabilities','가용 기능 확인'), 'done']];
    items.push([operatorEdit ? t('Review the operator request and parent draft','수정 요청과 기준 초안 확인') : t('Model draft','모델 초안'),
      model.activity === 'awaiting_model' ? 'active' : 'done']);
    if (['authoring_graph','streaming_graph','checking_transitions','revising_graph','repairing_contract'].includes(model.activity) || model.draft?.ide_edit || model.draft?.inverse_design?.program)
      items.push([operatorEdit ? t('Model authored scoped edits','모델이 변경분 작성') : t('Author editor actions','편집 액션 작성'),
        ['authoring_graph','streaming_graph'].includes(model.activity) ? 'active' : 'done']);
    if (model.activity === 'revising_graph')
      items.push([t('Review proposed edits','제안된 편집 검토'), 'active']);
    if (model.activity === 'repairing_contract')
      items.push([t('Repairing route contracts','경로 계약 수정 중'), 'active']);
    if (!model.activity && model.draft?.authored_graph)
      items.push([t('Compile proposed graph for review','제안 그래프 검토용 컴파일'), 'done']);
    const checked = model.draft?.inverse_design?.structured_review;
    if (!model.activity && checked?.amendment_outcome === 'applied')
      items.push([t('Applied the model’s proposed edits', '모델이 제안한 변경분 반영'), 'done']);
    else if (!operatorEdit && !model.activity && checked?.status === 'revised')
      items.push([t('Model revised the draft after review', '검토 결과에 따라 모델이 초안 수정'), 'done']);
    if (!model.activity && Array.isArray(model.draft?.inverse_design?.comparisons))
      items.push([model.draft.inverse_design.structured_review
        ? t('Compare the reviewed proposal', '검토 대상 제안 대조') : t('Compare the original proposal','제안 원안 대조'), 'done']);
    if (model.activity === 'checking_transitions' || (!model.activity && model.draft?.kind === 'plan' && !model.draft.authored_graph))
      items.push([t('Validate LangGraph','LangGraph 검증'),model.activity ? 'active' : 'done']);
    for (const [name, status] of items) {
      const item = el('li','');
      item.dataset.state = status;
      const mark = el('span','erp-build-mark',status === 'done' ? '✓' : '…');
      mark.setAttribute('aria-hidden','true');
      item.append(mark, el('span','',name), el('span','erp-sr',status === 'done' ? t('Complete','완료') : t('In progress','진행 중')));
      steps.append(item);
    }
    target.append(steps);
  }

  let mapObserver;
  function paintRoute(model) {
    const key = JSON.stringify(model);
    if (mapKey === key) return;
    mapKey = key;
    mapObserver?.disconnect();
    routeHost.replaceChildren();
    const authored = Boolean(model.activity || model.draft);
    host.classList.toggle('erp-authored',authored);
    if (authored) {
      paintDesign(model);
      return;
    }
    panelTitle.textContent = originalTitle;
    heading.textContent = model.phase;
    if (!model.title) {
      routeHost.append(el('p','erp-note','No route snapshot is available.'));
      return;
    }
    const top = el('div','erp-section-head');
    top.append(el('h4','',model.title), el('small','erp-note',[model.id, model.version && 'v' + model.version].filter(Boolean).join(' · ')));
    routeHost.append(top);
    if (model.steps) {
      const list = el('ol','erp-sequence');
      for (const step of model.steps) {
        const item = el('li','');
        item.append(el('span', 'erp-stage', step.label || step.stage));
        item.title = [step.agent, ...(step.required_outputs || [])].filter(Boolean).join(' · ');
        list.append(item);
      }
      routeHost.append(list);
      return;
    }
    if (model.goal) routeHost.append(el('p','erp-goal',model.goal));
    const edges = model.edges.filter(e => typeof e?.from_stage === 'string' && typeof e?.to_stage === 'string');
    const stages = [...new Set(edges.flatMap(e => [e.from_stage, e.to_stage]))];
    const scope = JSON.stringify(model.scope);
    if (scope !== selectionScope || !stages.includes(selectedStage)) {
      selectionScope = scope;
      selectedStage = stages.includes(model.entry) ? model.entry : stages[0];
    }
    const meta = el('small','erp-note','Entry ' + model.entry + ' · ' + edges.length + ' transitions · setup r' + model.revision);
    meta.title = 'Reviewed graph SHA-256 ' + model.digest;
    routeHost.append(meta);
    if (stages.length) {
      const map = el('div','erp-neighbors'), left = el('div','erp-source');
      const stageName = el('strong','');
      left.append(el('small','','From stage'),stageName);
      const branches = el('ul','erp-branches');
      const draw = id => {
        selectedStage = id;
        stageName.textContent = label(id);
        branches.replaceChildren();
        for (const e of edges.filter(edge => edge.from_stage === selectedStage)) {
          const row = el('li','');
          row.append(el('span','erp-arrow',e.to_stage === selectedStage ? '↻' : '→'),
            el('strong','',label(e.to_stage)), el('small','',e.condition || (e.default ? 'default' : '')));
          branches.append(row);
        }
        if (!branches.childElementCount) branches.append(el('li','erp-note','No outgoing transition.'));
      };
      const diagram = topology(stages,edges,selectedStage,draw);
      mapObserver=diagram.observer;
      routeHost.append(diagram.section);
      draw(selectedStage);
      map.append(left, branches); routeHost.append(map);
    }
    for (const reason of model.holds) routeHost.append(el('p','erp-hold',reason));
  }

  window.ExperimentalRoutePlanning = {
    mountAuthoredGraph,
    paintDesignProgress,
    render(state, events) {
      const model = planningView(state);
      window.ORCReview?.render(state);
      paintRoute(model);
      if (model.activity || model.draft) {
        const key = JSON.stringify([model.draft?.digest, model.phase, model.activity]);
        if (traceKey === key) return;
        traceKey = key;
        paintDesignProgress(model);
        return;
      }
      paintTrace(inspectTrace(state, events));
    }
  };
})();
