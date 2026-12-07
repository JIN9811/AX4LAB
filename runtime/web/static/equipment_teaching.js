(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const base = '/api/equipment/teaching';
  let session = null, source = null, result = null, busy = false;
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function sourceLabel(id) {
    const coaching=source.coaching.find(c=>c.id===id);
    if (coaching) return 'Coaching: '+coaching.text.slice(0,100);
    const evidence=source.evidence.find(e=>e.id===id);
    if (!evidence) return id;
    if (evidence.provenance?.page) return `Manual · page ${evidence.provenance.page}`;
    if (evidence.provenance?.at_ms !== undefined) return `Demonstration · ${(evidence.provenance.at_ms/1000).toFixed(1)}s`;
    return evidence.kind.charAt(0).toUpperCase()+evidence.kind.slice(1)+': '+evidence.content.slice(0,90);
  }
  function status(text, error = false) { $('status').textContent = text; $('status').dataset.error = error; }
  function controls() {
    for (const id of ['refresh','session','import','target','attempt']) $(id).disabled = busy;
    for (const id of ['generate','add-coaching']) $(id).disabled = busy || !session;
    $('download').disabled = busy || !result;
    $('preview').disabled = busy || !result || result.stale || !result.evaluation.contract_valid;
  }
  async function api(path, body) {
    const response = await fetch(base + path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const value = await response.json();
    if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : value.detail?.message || value.detail?.code || `HTTP ${response.status}`);
    return value;
  }
  async function action(run) {
    if (busy) return;
    busy = true; controls();
    try { await run(); } catch (error) { status(error.message, true); }
    finally { busy = false; controls(); }
  }
  function download(value, name) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));
    const link = document.createElement('a'); link.href = url; link.download = name; link.click();
    setTimeout(() => URL.revokeObjectURL(url),1000);
  }
  function renderSource() {
    const title = session.title || source.title;
    $('title').textContent = title;
    const option=$('session').selectedOptions[0];
    if (option) option.textContent=`${title} · ${session.id.slice(0,8)} · r${session.revision}`;
    $('source-summary').textContent = `Revision ${session.revision} · ${source.evidence.length} evidence sources · ${source.images.length} images · ${source.coaching.length} coaching entries`;
    const superseded = new Set(source.coaching.flatMap(c => c.supersedes));
    $('evidence').innerHTML = source.evidence.map(e => {
      const image=source.images.find(i=>i.source_id===e.id);
      return `<article class="entry"><strong>${escape(sourceLabel(e.id))}</strong><p>${escape(e.content)}</p>${image?`<img loading="lazy" alt="Recorded demonstration frame" src="data:${escape(image.mime_type)};base64,${escape(image.data_base64)}">`:''}</article>`;
    }).join('');
    $('history').innerHTML = source.coaching.map(c => `<article class="entry ${superseded.has(c.id)?'superseded':''}"><small>${escape(c.id)} · ${superseded.has(c.id)?'Superseded':'Active'}</small><p>${escape(c.text)}</p></article>`).join('') || '<p>No coaching yet.</p>';
    $('supersedes').innerHTML = '<option value="">Add without replacing</option>' + source.coaching.filter(c => !superseded.has(c.id)).map(c => `<option value="${escape(c.id)}">${escape(c.text.slice(0,90))}</option>`).join('');
    $('attempt').innerHTML = '<option value="">Select an attempt</option>' + [...session.attempts].reverse().map(a => `<option value="${a.id}">${escape(a.status)} · revision ${a.revision} · ${a.id.slice(0,8)}</option>`).join('');
  }
  function clearResult() {
    result = null;
    for (const id of ['steps','branches','policies','unresolved']) $(id).replaceChildren();
    $('evaluation').textContent = 'Generate a draft or select a completed attempt.';
  }
  async function showAttempt(id) {
    clearResult();
    const attempt = session.attempts.find(a => a.id === id);
    if (!attempt || attempt.status !== 'completed') {
      status(attempt ? `Attempt ${attempt.status}${attempt.error_type ? ': '+attempt.error_type : ''}. Refresh to update.` : 'Select a completed attempt.');
      return;
    }
    result = await api(`/sessions/${session.id}/attempts/${id}`);
    const {draft,evaluation,model} = result;
    if (model.target && Array.from($('target').options || []).some(option=>option.value===model.target)) {
      $('target').value=model.target;
    }
    const verdict = evaluation.equivalence_verified ? 'Semantic reference matched' : evaluation.checks.length ? `${evaluation.checks.filter(c=>c.passed).length}/${evaluation.checks.length} reference checks passed` : 'Contract review only · no reference';
    $('evaluation').textContent = `${result.stale?'STALE · ':''}${model.model} · ${verdict}${evaluation.contract_valid?'':' · Contract errors'} · ${model.elapsed_s}s`;
    $('steps').innerHTML = draft.steps.map(s => `<li><strong>${escape(s.title)}</strong><details class="step-sources"><summary>Evidence · ${s.evidence_refs.length} sources</summary><ul>${s.evidence_refs.map(id=>`<li>${escape(sourceLabel(id))}</li>`).join('')}</ul></details></li>`).join('');
    const titles = Object.fromEntries(draft.steps.map(s => [s.id,s.title]));
    const conditionTitles={no_contact:'No specimen contact'};
    const terminalTitles={__stopped__:'Finish without result',__blocked__:'Blocked'};
    $('branches').innerHTML = draft.branches.map(b=>`<div class="branch">${escape(titles[b.after]||b.after)} → ${escape(conditionTitles[b.condition]||b.condition)} → ${escape(titles[b.target]||terminalTitles[b.target]||b.target)}</div>`).join('');
    $('policies').innerHTML = `<p>Editable: ${escape(draft.parameters.join(', '))}</p>` + Object.entries(draft.policies).map(([key,value])=>`<div class="entry"><strong>${escape(key.replaceAll('_',' '))}</strong>: ${escape(JSON.stringify(value.value))}<br><small>${escape(value.evidence_refs.map(sourceLabel).join(' · '))}</small></div>`).join('');
    $('unresolved').innerHTML = [...evaluation.contract_errors,...draft.unresolved].map(value=>`<li>${escape(value)}</li>`).join('') || '<li>No gaps reported by the model. Physical validation has not been performed.</li>';
    status(`Loaded draft ${id.slice(0,8)}. ${result.stale?'Coaching changed; generate a new draft.':'Review sources and evidence gaps before using the proposal.'}`);
  }
  async function loadSession(id) {
    clearResult();
    session = source = null;
    $('title').textContent=id?'Loading teaching session…':'Choose a teaching session';
    $('source-summary').textContent=id?'Loading evidence and coaching.':'Import a source scenario to begin.';
    for (const field of ['evidence','history']) $(field).replaceChildren();
    $('attempt').innerHTML='<option value="">No attempts yet</option>';
    $('supersedes').innerHTML='<option value="">Add without replacing</option>';
    if (!id) return;
    try {
      [session,source] = await Promise.all([api(`/sessions/${id}`),api(`/sessions/${id}/source`)]);
    } catch (error) {
      $('title').textContent='Session unavailable';
      $('source-summary').textContent='Refresh to load this session’s evidence and coaching.';
      throw error;
    }
    renderSource();
    const latest = [...session.attempts].reverse().find(a=>a.status==='completed');
    if (latest) { $('attempt').value=latest.id; await showAttempt(latest.id); }
    else status(`Session ready · revision ${session.revision}.`);
  }
  async function refresh(preferred) {
    const data = await api('/sessions');
    $('session').innerHTML = '<option value="">Select a session</option>' + data.sessions.map(s=>`<option value="${s.id}">${escape(s.title)} · ${s.id.slice(0,8)} · r${s.revision}</option>`).join('');
    const id = preferred || session?.id || data.sessions[0]?.id || '';
    $('session').value = id; await loadSession(id);
    if (!id) status('Import a scenario containing demonstrations and manual evidence to begin.');
  }
  $('refresh').onclick = () => action(()=>refresh());
  $('session').onchange = () => action(()=>loadSession($('session').value));
  $('attempt').onchange = () => action(()=>showAttempt($('attempt').value));
  $('import').onchange = () => action(async()=>{
    const file=$('import').files[0]; if (!file) return;
    const value=JSON.parse(await file.text());
    // Source-only import; evaluation answers are never inferred from an uploaded wrapper.
    const created=await api('/sessions',{scenario:value.scenario || value});
    await refresh(created.id); $('import').value='';
  });
  $('coach-form').onsubmit = event => { event.preventDefault(); action(async()=>{
    const text=$('coaching').value.trim(); if (!text) return;
    const previous=$('supersedes').value;
    await api(`/sessions/${session.id}/coach`,{expected_revision:session.revision,coaching:{id:'coach-'+crypto.randomUUID(),text,supersedes:previous?[previous]:[]}});
    $('coaching').value=''; await loadSession(session.id); status(`Coaching saved · revision ${session.revision}. Generate a new draft to apply it.`);
  }); };
  $('generate').onclick = () => action(async()=>{
    status('Generating from source evidence and active coaching. This can take several minutes.');
    const generated=await api(`/sessions/${session.id}/generate`,{expected_revision:session.revision,target:$('target').value});
    await loadSession(session.id); $('attempt').value=generated.id; await showAttempt(generated.id);
  });
  $('download').onclick = () => download(result,'progress-draft.json');
  $('preview').onclick = () => action(async()=>{
    const preview=await api(`/sessions/${session.id}/attempts/${result.id}/flow-preview`);
    download(preview,'progress-flow-preview.json'); status('Downloaded disabled Flow preview. Review the proposed policies separately.');
  });
  action(async()=>{
    const {targets}=await api('/targets');
    $('target').innerHTML=targets.map(t=>`<option value="${escape(t.id)}">${escape(t.label)} · ${escape(t.model)}</option>`).join('');
    await refresh(new URLSearchParams(location.search).get('session'));
  });
})();
