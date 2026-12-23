/* Server-projected Setup presentation only. This module never sends commands. */
(function (host, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else host.ExperimentalSetup = api;
})(typeof window === 'object' ? window : this, function () {
  'use strict';
  const views = new WeakMap();
  let cardSequence = 0;

  function beginEdit(block) {
    return { block_id: block.block_id, revision: block.revision };
  }

  function acceptSnapshot(current, incoming) {
    if (!incoming || !Number.isInteger(incoming.revision) || !Array.isArray(incoming.blocks)) return current;
    if (current && current.session_id && incoming.session_id !== current.session_id) return current;
    if (current && incoming.revision < current.revision) return current;
    // A projection hash is identity, not an ordering key. Transport ordering is
    // handled by planning.js; graph/status changes need not change value revision.
    return incoming;
  }

  function element(doc, tag, className, text) {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function setText(node, text) {
    const next = String(text);
    if (node.textContent !== next) node.textContent = next;
  }

  function valueText(value) {
    if (value === null || value === undefined) return 'Not set';
    return typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  }

  function fieldLabel(key) {
    const labels = {goal:'Goal', 'research.goal':'Goal', material:'Material',
      specimen_size_mm:'Specimen size', geometry_type:'Structure', experiment_domain:'Experiment type',
      objective_type:'Objective', objective_direction:'Direction', cell_size_mm:'Cell size',
      wall_thickness_mm:'Wall thickness', cell_size_bounds_mm:'Cell size range (mm)',
      wall_thickness_bounds_mm:'Wall thickness range (mm)', relative_density:'Relative density (derived)'};
    return labels[key] || String(key).replace(/^conversation\.input\./, '').replace(/[_.]+/g, ' ').replace(/^./, s=>s.toUpperCase());
  }

  function readableValue(value, key) {
    if (value === null || value === undefined || value === '') return 'Not set';
    if (typeof value === 'boolean') return value ? 'Enabled' : 'Disabled';
    if (Array.isArray(value)) {
      const dimensions = /size_mm$|limit_mm$/.test(key) && value.length === 3;
      return value.map(v=>readableValue(v, '')).join(dimensions ? ' × ' : ', ') + (dimensions ? ' mm' : '');
    }
    if (typeof value === 'object') return Object.entries(value).map(([k,v])=>`${fieldLabel(k)}: ${readableValue(v,k)}`).join('; ');
    const unit = typeof value === 'number' ? (/mm_s$/.test(key) ? ' mm/s' : /_mm$/.test(key) ? ' mm' : /_percent$/.test(key) ? '%' : /_c$/.test(key) ? ' °C' : '') : '';
    return String(value).replace(/_/g, ' ') + unit;
  }

  function currentValues(block) {
    for (const values of [block.draft_values, block.confirmed_values, block.effective_values]) {
      if (values && Object.keys(values).length) return values;
    }
    return {};
  }

  function reviewOnlySetting(block) {
    return Boolean(block.topic_key?.startsWith('settings.') &&
      block.fields?.some(field=>field.id === block.topic_key && field.review_only === true));
  }

  function groupedBlocks(snapshot) {
    const originals = (snapshot && snapshot.blocks || []).filter(b=>!b.internal_default_only);
    if (!originals.some(b=>String(b.topic_key).startsWith('conversation.input.'))) return originals;
    const definitions = [
      ['objective','Research objective',['goal','objective_type','objective_direction']],
      ['specimen','Specimen',['material','specimen_size_mm','geometry_type','experiment_domain']],
      ['range','Design range',['cell_size_bounds_mm','wall_thickness_bounds_mm']],
      ['constraints','Constraints',['min_wall_thickness_mm','fdm_min_wall_thickness_mm']],
      ['bo','BO settings',['bo.acquisition']]
    ];
    const groups = definitions.map(([id,title,keys])=>({block_id:`__setup_${id}__`,title,keys,
      grouped:true,revision:snapshot.revision,active:true,editable:false,owners:[],
      draft_values:{}, source_fields:{}, source_blocks:[], current_run_values:{}, overlapping:[]}));
    const remaining = [];
    // Conversation values supersede their legacy presentation aliases only.
    // The underlying versioned blocks remain intact for edits and audit.
    const sorted = [...originals].sort((a,b)=>Number(String(a.topic_key).startsWith('conversation.input.'))-Number(String(b.topic_key).startsWith('conversation.input.')));
    for (const block of sorted) {
      const values = currentValues(block);
      const space = values['bo.parameter_space'];
      const legacy = space && Object.keys(space).length && Object.keys(space).every(k=>['cell_size_mm','wall_thickness_mm'].includes(k));
      const entries = Object.entries(values).flatMap(([key,value]) =>
        key === 'bo.parameter_space' && legacy
          ? Object.entries(space).map(([k,v])=>[k==='cell_size_mm'?'cell_size_bounds_mm':'wall_thickness_bounds_mm',v])
          : [[key==='research.goal'?'goal':key,value]]);
      // Keep the original block intact for edits, including unknown fields in
      // a mixed owner contract. Only group when every field can be represented.
      if (!entries.length || entries.some(([key])=>!groups.some(g=>g.keys.includes(key)))) {
        remaining.push(block);
        continue;
      }
      for (const [key,value] of entries) {
        const group = groups.find(g=>g.keys.includes(key));
        const previous = group.source_fields[key];
        if (previous && !previous.conversation_input && !group.overlapping.includes(previous)) {
          group.overlapping.push(previous);
        }
        group.draft_values[key] = value;
        group.source_fields[key] = block;
        if (!group.source_blocks.includes(block)) group.source_blocks.push(block);
        if (Object.prototype.hasOwnProperty.call(snapshot.current_run_values || {},key)) group.current_run_values[key] = snapshot.current_run_values[key];
      }
    }
    return [...groups.filter(g=>g.source_blocks.length), ...remaining];
  }

  function shortStatus(block) {
    if (block.live_fields) return block.live_fields.some(f=>f.mismatch) ? 'Mismatch' : 'Read-only';
    if (block.grouped) {
      if (block.source_blocks.some(b=>shortStatus(b)==='Needs attention')) return 'Needs attention';
      if (Object.entries(block.current_run_values).some(([k,v])=>JSON.stringify(v)!==JSON.stringify(block.draft_values[k]))) return 'Differs from run';
      if (block.source_blocks.some(b=>!b.conversation_input && b.current_draft_proposal_id)) return 'Review draft';
      return 'Saved inputs';
    }
    if (block.package_summary) return block.active ? 'Bound' : block.selected ? 'Selected' : 'Not bound';
    if (block.active === false) return 'Inactive';
    if (['failed','invalid','blocked'].includes(block.validation_status) || ['failed','blocked','rejected','partial','unknown'].includes(block.application_status)) return 'Needs attention';
    if (block.application_status === 'applying') return 'Applying';
    if (block.conversation_input) return 'Saved';
    if (block.current_draft_proposal_id) return 'Unsaved changes';
    if (block.application_status === 'applied') return 'Applied';
    if (block.agreement_status === 'confirmed') return 'For next run';
    return block.editable ? 'Current' : 'Read-only';
  }

  function setExpanded(card, expanded) {
    card.body.hidden = !expanded;
    card.toggle.setAttribute('aria-expanded', String(expanded));
  }

  function toggleCard(view, id) {
    const at = view.expanded.indexOf(id);
    if (at >= 0) view.expanded.splice(at, 1);
    else { view.expanded.push(id); if (view.expanded.length > 3) view.expanded.shift(); }
    for (const [key, card] of view.cards) setExpanded(card, view.expanded.includes(key));
  }

  function makeCard(doc) {
    const card = element(doc, 'article', 'setup-block');
    const toggle = element(doc, 'button', 'setup-block-toggle');
    toggle.type = 'button';
    const title = element(doc, 'span', 'setup-block-title');
    const preview = element(doc, 'span', 'setup-block-preview');
    const badge = element(doc, 'span', 'setup-block-badge');
    toggle.append(title, preview, badge);
    const body = element(doc, 'div', 'setup-block-body');
    body.setAttribute('id', `setup-card-body-${++cardSequence}`);
    toggle.setAttribute('aria-controls', `setup-card-body-${cardSequence}`);
    const readable = element(doc, 'dl', 'setup-readable-values');
    const meta = element(doc, 'p', 'setup-block-meta');
    const status = element(doc, 'p', 'setup-block-status');
    const timing = element(doc, 'p', 'setup-block-timing');
    const reason = element(doc, 'p', 'setup-readonly-reason');
    const editing = element(doc, 'p', 'setup-editing');
    const details = element(doc, 'details', 'setup-block-details');
    const summary = element(doc, 'summary', '', 'Technical details');
    details.append(summary, meta, status, timing, reason);
    const values = {};
    for (const label of ['Draft', 'Confirmed', 'Effective', 'Change diff', 'Receipts']) {
      const section = element(doc, 'section', 'setup-value-section');
      const heading = element(doc, 'h4', '', label);
      const pre = element(doc, 'pre', 'setup-value');
      section.append(heading, pre); details.append(section); values[label] = pre;
    }
    const actions = element(doc, 'div', 'setup-block-actions');
    const buttons = {};
    for (const label of ['Edit', 'Confirm', 'Discard']) {
      const button = element(doc, 'button', 'btn', label);
      button.type = 'button'; button.dataset.setupAction = label.toLowerCase();
      actions.append(button); buttons[label] = button;
    }
    body.append(readable, editing, actions, details);
    card.append(toggle, body);
    const view = {card, toggle, body, title, preview, badge, readable, meta, status, timing, editing, reason, details, values, buttons};
    setExpanded(view, false);
    return view;
  }

  function fieldActions(cell, source, name, callbacks, editOnly = false) {
    const pending = callbacks.actionRequests?.get(source.block_id);
    const actions = [['Edit','onEdit']];
    if (!editOnly && !source.conversation_input && source.current_draft_proposal_id) {
      actions.push(['Confirm','onConfirm'],['Discard','onDiscard']);
    }
    for (const [label,handler] of actions) {
      const retry = pending && !pending.pending && pending.body?.action === label.toLowerCase()
        && pending.body.proposal_id === source.current_draft_proposal_id && pending.body.expected_revision === source.revision;
      const text = retry ? `Retry ${label.toLowerCase()}` : label;
      const button = element(cell.ownerDocument,'button','btn setup-field-edit',text);
      button.type = 'button';
      button.disabled = !(source.active && source.editable) || !!pending?.pending;
      button.setAttribute('aria-label', `${text} ${name}`);
      button.onclick = () => { if (!button.disabled && callbacks[handler]) callbacks[handler](source); };
      cell.append(button);
    }
  }

  function updateCard(view, block, callbacks) {
    const title = block.title || fieldLabel(block.topic_key || block.block_id);
    const reviewed = reviewOnlySetting(block);
    const writable = block.active === true && block.editable === true && !reviewed;
    const request = callbacks.actionRequests && callbacks.actionRequests.get(block.block_id);
    const busy = Boolean(request && request.pending);
    const draft = Boolean(block.current_draft_proposal_id);
    const context = callbacks.editContext;
    const editing = context && context.block_id === block.block_id;
    view.card.dataset.blockId = block.block_id;
    view.card.dataset.revision = String(block.revision);
    view.card.dataset.editable = String(writable);
    view.card.dataset.kind = block.package_summary ? 'package' : 'setting';
    view.details.hidden = Boolean(block.package_summary || block.live_fields);
    setText(view.title, title);
    const record = currentValues(block)[block.topic_key];
    const entries = Object.entries(reviewed ? {target:record?.target,...record?.values} : currentValues(block));
    const preview = block.live_fields ? block.live_fields.length + ' fields' : block.package_summary ? readableValue(currentValues(block).package, 'package')
      : entries.map(([key,value])=>readableValue(value,key)).join(' · ') || 'Not set';
    setText(view.preview, preview);
    view.toggle.setAttribute('aria-label', `${title}: ${preview}`);
    view.toggle.setAttribute('title', `${title}: ${preview}`);
    setText(view.badge, shortStatus(block));
    view.card.dataset.status = shortStatus(block).toLowerCase().replace(/ /g, '-');
    // Chat and the selected graph can each own a proposal for the same
    // parameter. Keep the Chat editor and one review per original proposal.
    const sources = block.source_blocks || [];
    const review = (block.overlapping || []).filter(s=>s.current_draft_proposal_id || s.confirmed_proposal_id);
    const requests = sources.map(s=>callbacks.actionRequests?.get(s.block_id));
    const signature = JSON.stringify([entries, block.current_run_values, sources, requests, callbacks.editContext]);
    if (view.readableSignature !== signature) {
      view.readable.textContent = '';
      entries.forEach(([key, value])=>{
        const doc = view.card.ownerDocument;
        const field = block.live_fields?.[Number(key)];
        const bounds = field?.role === 'variable' && Array.isArray(field.value) && field.value.length === 2;
        const text = field ? (bounds ? field.value.join(' – ') : readableValue(field.value,'')) : readableValue(value,key);
        const cell = element(doc, 'dd', '', text + (field?.unit ? ' '+field.unit : ''));
        if (field) cell.append(element(doc,'small','setup-run-value',
          [field.owner,field.role,field.source,field.mismatch ? 'Differs from requested value' : ''].filter(Boolean).join(' · ')));
        if (block.grouped) {
          const applied = block.current_run_values;
          if (Object.prototype.hasOwnProperty.call(applied,key) && JSON.stringify(applied[key])!==JSON.stringify(value)) {
            cell.append(element(doc,'small','setup-run-value',`Current run: ${readableValue(applied[key],key)}`));
          }
          const source = block.source_fields[key];
          fieldActions(cell,source,fieldLabel(key),callbacks,review.includes(source));
        }
        view.readable.append(element(doc, 'dt', '', fieldLabel(field?.key || key)),cell);
      });
      for (const source of review) {
        const doc = view.card.ownerDocument;
        const name = source.topic_key === 'bo.parameter_space' ? 'BO search space' : fieldLabel(source.topic_key);
        const title = name + (source.current_draft_proposal_id ? ' draft' : ' · next run');
        const cell = element(doc,'dd','',readableValue(currentValues(source)[source.topic_key],source.topic_key));
        fieldActions(cell,source,title,callbacks);
        view.readable.append(element(doc,'dt','',title),cell);
      }
      view.readableSignature = signature;
    }
    setText(view.meta, `Owner: ${(block.owners || []).join(', ') || 'Unknown'} · Revision ${block.revision}`);
    setText(view.status, `Agreement: ${block.agreement_status || 'unknown'} · Application: ${block.application_status || 'unknown'}${block.validation_status ? ` · Validation: ${block.validation_status}` : ''}`);
    setText(view.timing, block.conversation_input
      ? 'Research input saved from Chat. Review and approve execution in Chat.'
      : 'Apply time: next new run only. Confirming does not start a run.');
    setText(view.editing, editing ? (context.revision !== block.revision ? 'Updated since editing. Select Edit again.' : 'Editing in Chat') : '');
    view.editing.hidden = !editing;
    view.reason.hidden = writable;
    setText(view.reason, writable ? '' : `Read-only: ${block.readonly_reason || (block.active === false ? 'Inactive in the current graph.' : 'No supported writable setup contract.')}`);
    setText(view.values.Draft, valueText(block.draft_values));
    setText(view.values.Confirmed, valueText(block.confirmed_values));
    setText(view.values.Effective, valueText(block.effective_values));
    const baseline = block.confirmed_values || block.effective_values || {};
    const next = block.draft_values || {};
    const changed = [...new Set([...Object.keys(baseline), ...Object.keys(next)])]
      .filter(key => JSON.stringify(baseline[key]) !== JSON.stringify(next[key]));
    setText(view.values['Change diff'], changed.length
      ? changed.map(key => `${key}\n− ${valueText(baseline[key])}\n+ ${valueText(next[key])}`).join('\n\n')
      : 'No changes from the confirmed values (or effective values if not confirmed).');
    setText(view.values.Receipts, valueText(block.receipts || {}));
    if (block.grouped) {
      setText(view.values.Draft, valueText(block.source_blocks));
      setText(view.timing,'Saved inputs are edited in Chat. Differences from the current run are shown explicitly; editing does not apply or execute a run.');
      setText(view.values.Effective, valueText(block.current_run_values));
    }
    for (const [label, callback] of [['Edit', 'onEdit'], ['Confirm', 'onConfirm'], ['Discard', 'onDiscard']]) {
      const button = view.buttons[label];
      const retry = request && !request.pending && request.body.action === label.toLowerCase()
        && request.body.proposal_id === block.current_draft_proposal_id && request.body.expected_revision === block.revision;
      setText(button, retry ? `Retry ${label.toLowerCase()}` : label);
      const discardOnly = reviewed && label === 'Discard' && block.active === true;
      button.disabled = !(writable || discardOnly) || busy || (label !== 'Edit' && !draft);
      if (block.conversation_input && label !== 'Edit') button.disabled = true;
      button.hidden = Boolean(block.live_fields || block.package_summary || block.grouped ||
        (reviewed && !(discardOnly && draft)) || (block.conversation_input && label !== 'Edit'));
      button.setAttribute('aria-label', `${retry ? 'Retry ' : ''}${label} ${title}`);
      button.onclick = () => { if (!button.disabled && callbacks[callback]) callbacks[callback](block); };
    }
    view.card.setAttribute('aria-busy', String(busy));
  }

  function renderBlocks(root, snapshot, callbacks = {}) {
    if (!root) return;
    const doc = root.ownerDocument;
    let view = views.get(root);
    if (!view) {
      const intro = element(doc, 'p', 'setup-intro');
      const notice = element(doc, 'p', 'setup-notice'); notice.setAttribute('role', 'status');
      const blocks = element(doc, 'div', 'setup-block-list');
      const owners = element(doc, 'div', 'setup-owner-list');
      const technical = element(doc, 'details', 'setup-technical');
      technical.append(element(doc, 'summary', '', 'Technical details'), intro, owners);
      root.append(notice, blocks, technical);
      view = {intro, notice, blocks, owners, cards:new Map(), ownerCards:new Map(), expanded:[], sessionId:snapshot && snapshot.session_id}; views.set(root, view);
    }
    if (snapshot && view.sessionId !== snapshot.session_id) {
      view.expanded = []; view.sessionId = snapshot.session_id;
      for (const card of view.cards.values()) card.details.open = false;
    }
    setText(view.intro, snapshot ? `Setup revision ${snapshot.revision} · Availability is owner-reported; unknown is not ready.` : 'Waiting for the current session’s setup snapshot.');
    setText(view.notice, callbacks.notice || ''); view.notice.hidden = !callbacks.notice;
    const ids = new Set();
    const blocks = [...groupedBlocks(snapshot)];
    const step = snapshot?.workcell;
    if (step?.operation && step.status) {
      const values = {operation:step.operation, status:step.status};
      if (step.specimen_id) values.specimen = step.specimen_id;
      if (step.resources?.length) values.reserved = step.resources.join(", ");
      if (step.reason) values.reason = step.reason;
      if (step.released) values.fixture = "Released after verification";
      const fields = Object.entries(values).map(([key,value])=>({key,value,owner:"Workcell"}));
      blocks.unshift({block_id:"__workcell__", title:"Workcell · "+step.status, revision:0,
        active:true, editable:false, live_fields:fields, effective_values:fields,
        owners:["Workcell"], readonly_reason:"Last recorded step"});
    }
    const presentation = callbacks.presentation;
    if (presentation?.fields?.length) {
      const title = {run:'Current run',recorded:'Recorded setup',preview:'Setup preview'}[presentation.source];
      blocks.unshift({block_id:'__live_fields__', title, revision:presentation.setup_revision,
        active:true, editable:false, live_fields:presentation.fields, effective_values:presentation.fields,
        owners:[...new Set(presentation.fields.map(f=>f.owner))], readonly_reason:'Read-only'});
    }
    if (callbacks.graph !== undefined) {
      const graph = callbacks.graph || {};
      const pkg = graph.metadata && graph.metadata.experimental_package;
      const installed = !pkg && graph.id && graph.name && graph.version;
      const bound = Boolean(installed || (pkg && pkg.id && pkg.version));
      const selected = callbacks.selection;
      blocks.unshift({block_id:'__experimental_package__', title:selected?.name || 'Experimental Package', selected:!!selected,
        revision:0, package_summary:true, active:bound, editable:false,
        readonly_reason:'Composition follows the active orchestration plan. Configure packages in Runtime IDE.',
        draft_values:installed ? {package:graph.name, package_id:graph.id,version:graph.version,orchestration_plan:graph.id}
          : bound ? {package:pkg.display_name || pkg.id, package_id:pkg.id,
          version:pkg.version, orchestration_plan:graph.name || graph.id} : selected ? {
          package_id:selected.id, revision:selected.revision || 'Installed', orchestration_plan:selected.name
          } : {package:'Not bound',
          orchestration_plan:graph.name || graph.id || 'Not bound'},
        owners:[], agreement_status:'unknown', application_status:'not_applied'});
    }
    blocks.forEach((block, index) => {
      if (!block || !block.block_id || ids.has(block.block_id)) return;
      ids.add(block.block_id);
      let card = view.cards.get(block.block_id);
      if (!card) { card = makeCard(doc); view.cards.set(block.block_id, card); }
      updateCard(card, block, callbacks);
      card.toggle.onclick = () => toggleCard(view, block.block_id);
      setExpanded(card, view.expanded.includes(block.block_id));
      // Never detach an unchanged card: focus and details remain browser-owned.
      if (view.blocks.children[index] !== card.card) view.blocks.insertBefore(card.card, view.blocks.children[index] || null);
    });
    for (const [id, card] of view.cards) if (!ids.has(id)) { card.card.remove(); view.cards.delete(id); }
    view.expanded = view.expanded.filter(id=>ids.has(id));
    const ownerIds = new Set();
    (snapshot && snapshot.owners || []).forEach((owner, index) => {
      const id = JSON.stringify([owner.owner, owner.node_id, owner.step_id, owner.module_id, owner.handler]);
      if (ownerIds.has(id)) return;
      ownerIds.add(id);
      let card = view.ownerCards.get(id);
      if (!card) { card = element(doc, 'p', 'setup-owner'); view.ownerCards.set(id, card); }
      const writable = owner.setup && owner.setup.write_enabled;
      const reason = owner.setup && (owner.setup.reason || owner.setup.readonly_reason);
      setText(card, `Owner: ${owner.owner || 'Unknown'} · ${owner.node_id || owner.module_id || 'Unknown binding'} · Contract: ${owner.contract_status || 'unknown'} · Availability: ${owner.availability && owner.availability.status || 'unknown'}${writable ? '' : ` · Read-only: ${reason || 'No supported writable setup contract.'}`}`);
      if (view.owners.children[index] !== card) view.owners.insertBefore(card, view.owners.children[index] || null);
    });
    for (const [id, card] of view.ownerCards) if (!ownerIds.has(id)) { card.remove(); view.ownerCards.delete(id); }
  }

  function researchPreview(state) {
    const d = state.research_draft;
    if (!d || !state.run_id || d.run_id !== state.run_id || state.stage !== 'idle' || state.loop_count ||
        state.is_paused || Object.keys(state.current_experiment_spec || {}).length ||
        !d.session_id || d.session_id !== state.setup?.session_id || d.setup_revision !== state.setup.revision ||
        !['provide_inputs','run_review'].includes(d.stage) || !Array.isArray(d.missing)) return null;
    const missingRows = d.missing.map(key=>({
      key, label:key.startsWith('geometry_type or ') ? 'Specimen geometry' : fieldLabel(key), missing:true
    }));
    const driver = missingRows.length ? 'Complete draft inputs' : d.owner_drafts ? 'Review setup drafts' :
      d.stage === 'run_review' ? 'Review experiment plan' : 'Request plan review';
    const next = missingRows.length ? 'Provide '+missingRows.map(r=>r.label).join(', ')+' in Chat.' :
      d.owner_drafts ? 'Review the proposed values in Experimental Setup.' :
      d.stage === 'run_review' ? 'Check the plan in ORC before deciding whether to proceed.' : 'Ask ORC to review these inputs.';
    const kind = d.existing_specimen ? 'Supplied specimen' : d.series_length ? 'Specimen series' : d.geometry;
    const size = Array.isArray(d.size_mm) && d.size_mm.join(' × ')+' mm';
    const trial = d.trial || {};
    const count = d.specimen_count || d.series_length;
    const lhs = d.initial_design_size;
    const join = parts => parts.filter(Boolean).join(' · ');
    const rows = [
      ['Goal',d.goal], ['Specimen',join([kind,d.material,size])],
      ['Schedule',!d.existing_specimen && count && join([count+(count===1?' specimen':' specimens'),
        !d.series_length && lhs && 'LHS '+lhs, !d.series_length && lhs && count>lhs && 'BO '+(count-lhs)])],
      ['Printers',!d.existing_specimen && d.parallel_printers],
      ['UTM',join([trial.speed_mm_min && trial.speed_mm_min+' mm/min',
        trial.load_range_kgf && Number(trial.load_range_kgf).toLocaleString('en-US')+' kgf',
        trial.end_displacement_mm && trial.end_displacement_mm+' mm'])],
    ].filter(([,value])=>value);
    return {driver, next, rows, missingRows, proposals:d.owner_drafts || 0};
  }

  return {beginEdit, acceptSnapshot, renderBlocks, groupedBlocks, reviewOnlySetting, researchPreview};
});
