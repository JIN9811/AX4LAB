/* Read-only projections of the planning review and one observed orchestrator invocation. */
(() => {
  'use strict';
  const host = document.getElementById('live-route-planning');
  if (!host) return;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const label = text => String(text).replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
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
  function topology(stages, edges, selected, inspect, stageName = label, groupLabel = 'Reviewed route stages') {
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
      while (id && !order.has(id)) { order.add(id); id = defaults.get(id); }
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
    layout(host.clientWidth-30);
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
    vision: '비전', guardian: '안전 검토',
  };
  function languageFor(draft) {
    const lang = draft?.language || document.documentElement.lang;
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
  function reviewProtocol(protocol, t, study) {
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
    fact(facts,t('Sampling','표본 설계'),protocol.sampling);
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

  function designHistory(draft, stageName, t) {
    const detail = disclosure(draft.trigger === 'environment_changed' ? t('Environment change','환경 변경 내역')
      : t('Operator revision','계획 수정 내역'));
    const facts = el('dl', 'erp-facts');
    const change = draft.change;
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

  function paintDesign(model) {
    const {draft, activity} = model;
    const t = languageFor(draft);
    panelTitle.textContent = t('Experiment route design','실험 경로 설계');
    heading.textContent = t(...reviewLabels[activity ? 'designing' : model.phase]);
    if (model.session && (activity || (draft?.ide_edit && model.phase !== 'stale'))) {
      const link = el('a', 'btn tiny', t('View agent edits in Runtime IDE', 'Runtime IDE에서 편집 과정 보기'));
      link.href = '/ide?' + new URLSearchParams({session_id: model.session, route_review: activity ? 'pending' : draft.digest});
      link.target = '_blank';
      link.rel = 'noopener';
      routeHost.append(link);
    }
    if (activity) {
      const message = activity === 'awaiting_model'
        ? t('Waiting for the model to propose a route.','모델이 실험 경로를 제안하고 있습니다.')
        : activity === 'authoring_graph'
          ? t('The agent is authoring nodes and connections.', '에이전트가 노드와 연결 액션을 작성하고 있습니다.')
          : t('Checking the proposed transitions against the registered graph.','제안된 연결을 등록된 그래프와 대조하고 있습니다.');
      const status = el('p', 'erp-note', message);
      status.setAttribute('role','status');
      routeHost.append(status);
    }
    if (!draft) return;
    const stageName = id => t(label(id), stageNamesKo[id] || label(id));
    const meta = el('div','erp-design-meta');
    meta.append(el('h4','', activity ? t('Previous draft','이전 초안') : t('Proposed route','제안 경로')),
      el('small','erp-revision', t('Revision ', '버전 ') + draft.revision));
    routeHost.append(meta, el('p', 'erp-summary', draft.summary));
    if (model.phase === 'stale')
      routeHost.append(el('p','erp-hold',t('Setup or availability changed after this review.','검토 이후 설정 또는 가용 상태가 변경되었습니다.')));
    for (const hold of [...(draft.objective_holds || []), ...(draft.protocol_holds || [])])
      routeHost.append(el('p','erp-hold',hold));
    if (draft.kind === 'plan' && draft.stages.length) {
      const stages = [...new Set(draft.stages.map(step => step.stage))];
      const stageScope = JSON.stringify([draft.digest, draft.revision]);
      if (selectionScope !== stageScope || !stages.includes(selectedStage)) selectedStage = stages[0];
      selectionScope = stageScope;
      const detail = el('section','erp-stage-detail');
      detail.setAttribute('aria-live','polite');
      const inspect = id => {
        selectedStage = id;
        detail.replaceChildren();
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
          if (step.operation || step.owner) {
            const ready = step.reported_status;
            const status = ready === 'ready' ? t('Reported ready','준비됨 (담당 에이전트 보고)') :
              (!ready || ready === 'unknown') ? t('Readiness unknown','준비 상태 미확인') : ready;
            detail.append(el('small','erp-note',[step.owner, step.operation, status, step.report_source].filter(Boolean).join(' · ')));
          }
        }
      };
      const map = topology(stages, draft.transitions, selectedStage, inspect, stageName, t('Proposed stages','제안 단계'));
      mapObserver = map.observer;
      inspect(selectedStage);
      const figure = el('div','erp-graph-inspector');
      figure.append(map.section, detail);
      routeHost.append(figure);
    }
    if (draft.protocol) routeHost.append(reviewProtocol(draft.protocol, t, draft.study_reference));
    if (draft.change) routeHost.append(designHistory(draft, stageName, t));
    const evidence = disclosure(t('Sources and review scope','설계 근거 및 검토 범위'));
    const facts = el('dl','erp-facts');
    if (draft.model) fact(facts,t('Model','모델'),draft.model);
    if (draft.delivery?.provider) fact(facts,t('Provider','제공자'),draft.delivery.provider);
    if (draft.delivery?.endpoint) fact(facts,t('Configured endpoint','설정된 엔드포인트'),draft.delivery.endpoint);
    if (draft.graph_id) fact(facts,t('Graph template','그래프 템플릿'),[draft.graph_id, draft.graph_version].filter(Boolean).join(' · '));
    if (draft.digest) fact(facts,t('Plan fingerprint','계획 지문'),draft.digest);
    for (const [owner, ops] of Object.entries(draft.reports || {})) {
      const values = Object.entries(ops).map(([op,status]) => op + ' · ' + status);
      fact(facts,owner,values.length ? values.join(', ') : t('No scoped readiness report','이 계획의 준비 상태 보고 없음'));
    }
    evidence.append(facts);
    routeHost.append(evidence);
    if (draft.kind === 'plan') {
      const note = model.phase === 'review' && !activity
        ? t('Review or revise this plan in the chat. Execution requires separate approval.',
            '대화에서 계획을 확인하거나 수정을 요청하세요. 실행하려면 별도 승인이 필요합니다.')
        : t('Execution requires separate approval.','실행하려면 별도 승인이 필요합니다.');
      routeHost.append(el('p','erp-approval-note',note));
    }
  }

  function paintDesignProgress(model) {
    const t = languageFor(model.draft);
    traceHost.replaceChildren(el('h4','',t('Design process','설계 과정')));
    const steps = el('ol', 'erp-build-steps');
    const items = [[t('Check capabilities','가용 기능 확인'), 'done']];
    items.push([t('Model draft','모델 초안'), model.activity === 'awaiting_model' ? 'active' : 'done']);
    if (model.activity === 'authoring_graph' || model.draft?.ide_edit)
      items.push([t('Author editor actions','편집 액션 작성'),model.activity === 'authoring_graph' ? 'active' : 'done']);
    if (model.activity === 'checking_transitions' || (!model.activity && model.draft?.kind === 'plan'))
      items.push([t('Validate LangGraph','LangGraph 검증'),model.activity ? 'active' : 'done']);
    for (const [name, status] of items) {
      const item = el('li','');
      item.dataset.state = status;
      const mark = el('span','erp-build-mark',status === 'done' ? '✓' : '…');
      mark.setAttribute('aria-hidden','true');
      item.append(mark, el('span','',name), el('span','erp-sr',status === 'done' ? t('Complete','완료') : t('In progress','진행 중')));
      steps.append(item);
    }
    traceHost.append(steps);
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
    render(state, events) {
      const model = planningView(state);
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
