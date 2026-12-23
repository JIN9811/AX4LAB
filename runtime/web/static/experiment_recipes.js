// Separate from the ORC brief: imports can only populate this non-actuating form.
(() => {
  const panel = document.querySelector('#experiment-recipe');
  if (!panel) return;
  const find = sel => panel.querySelector(sel);
  const form = find('form'), fields = form.elements, message = find('[role=status]');
  const result = find('[data-result]'), save = find('[data-export]'), file = find('[data-document]');
  const submit = find('[type=submit]');
  const toBrief = find('[data-to-brief]');
  let catalog, loading, stages, revision = 0, exported, edited = false;

  async function request(path = '', data) {
    const response = await fetch('/api/planning/recipes' + path, {
      method: data ? 'POST' : 'GET', cache: 'no-store',
      ...(data && {headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)})
    });
    const body = await response.json();
    if (!response.ok) throw Error(typeof body.detail === 'string' ? body.detail :
      'Check the recipe format, measurement, units and loading points.');
    return body;
  }

  function text(tag, label) {
    const el = document.createElement(tag);
    el.textContent = label;
    return el;
  }

  function protocol() {
    return catalog.protocols.find(p => p.metric === fields.metric.value);
  }

  function invalidate() {
    ++revision;
    exported = null;
    save.disabled = toBrief.disabled = true;
    submit.disabled = false;
    result.hidden = true;
    result.replaceChildren();
    message.textContent = '';
    const needsMass = protocol().requires.includes('specimen_mass');
    fields.mass_g.disabled = fields.mass_g.parentElement.hidden = !needsMass;
    const ownCurve = fields.route.value === 'analysis';
    find('[data-curve]').hidden = !ownCurve;
    if (!ownCurve) fields.points.value = '';
    find('[data-clear]').hidden = !fields.points.files.length;
    showPath();
  }

  function showPath() {
    const template = catalog.examples[fields.route.value];
    find('[data-path]').textContent = template.operations.map(name =>
      stages[name] || 'Missing: ' + name).join(' → ');
  }

  function populate(recipe) {
    for (const name of ['route','metric','height_mm','mass_g','axis','direction'])
      fields[name].value = recipe[name] ?? '';
    fields.points.value = '';
    invalidate();
  }

  async function ready() {
    if (catalog) return true;
    if (loading) return loading;
    message.textContent = 'Checking installed modules…';
    loading = request().then(data => {
      fields.metric.replaceChildren(...data.protocols.map(p => new Option(p.label + ' (' + p.unit + ')', p.metric)));
      catalog = data;
      stages = Object.fromEntries(Object.entries(data.bindings).map(([name, b]) => [name, b.stage]));
      populate(data.examples.compression);
      form.hidden = false;
      return true;
    }).catch(() => {
      loading = null;
      message.textContent = 'Could not read the installed graph. Check Runtime IDE and reopen this section.';
      return false;
    });
    return loading;
  }

  function show(report) {
    stages = report.stages;
    showPath();
    const ok = report.status === 'rehearsed';
    const line = text('div', '');
    if (ok) {
      const m = report.measurement;
      line.append(text('strong', Number(m.value.toPrecision(7)) + ' ' + m.unit),
        text('span', report.source === 'synthetic' ? 'Synthetic curve' : 'Unverified input'));
    } else line.append(text('strong', 'Blocked'));
    line.append(text('small', 'No device commands'));
    result.append(line);
    const trace = text('ol', '');
    trace.dataset.trace = '';
    for (const step of report.trace) {
      const item = text('li', step.operation.replaceAll('_',' '));
      item.title = step.owner + ' · ' + step.node + ' · ' + step.kind;
      trace.append(item);
    }
    result.append(trace);
    const checks = text('details', '');
    checks.open = !ok;
    checks.append(text('summary', ok ? 'Before a physical run' : 'Resolve before rehearsal'));
    for (const row of ok ? report.physical_checks : report.issues) {
      const label = ok ? row.status : row.operation.replaceAll('_', ' ');
      const item = text(row.href ? 'a' : 'span', label + ' · ' + row.action);
      if (row.href) {
        item.href = row.href;
        item.target = '_blank';
        item.rel = 'noopener noreferrer';
      }
      checks.append(item);
    }
    result.append(checks);
    if (ok) {
      const proof = text('details', '');
      proof.append(text('summary','Reproduction details'), text('code',report.export.recipe.method),
        text('code','Result SHA-256: ' + report.result_digest));
      result.append(proof);
      exported = report.export;
      save.disabled = toBrief.disabled = false;
    }
    result.hidden = false;
    result.scrollIntoView({block:'nearest'});
  }

  async function read(file, limit) {
    if (!file || file.size > limit) throw Error('Choose a smaller JSON file.');
    try { return JSON.parse(await file.text()); }
    catch { throw Error('Choose a valid JSON file.'); }
  }

  async function rehearse() {
    invalidate();
    const ticket = revision;
    submit.disabled = true;
    message.textContent = 'Checking handoffs and calculating…';
    try {
      const p = protocol();
      const recipe = {...catalog.examples[fields.route.value], metric:p.metric, method:p.method, unit:p.unit,
        height_mm:fields.height_mm.valueAsNumber, mass_g:fields.mass_g.disabled ? null : fields.mass_g.valueAsNumber,
        axis:fields.axis.value, direction:fields.direction.value};
      const points = fields.points.files[0];
      const body = {recipe};
      if (points) {
        body.points = await read(points, 4000000);
        if (!Array.isArray(body.points)) throw Error('Use an array of displacement_mm and force_N points.');
      }
      if (revision !== ticket) return;
      const report = await request('/rehearse', body);
      if (revision !== ticket) return;
      message.textContent = '';
      show(report);
    } catch (err) {
      if (revision === ticket) message.textContent = err.message;
    } finally {
      if (revision === ticket) submit.disabled = false;
    }
  }

  const replace = () => !edited || window.confirm('Replace this rehearsal and clear any loaded points?');
  panel.addEventListener('toggle', () => { if (panel.open) ready(); });
  form.addEventListener('input', event => {
    if (event.target !== file) { edited = true; invalidate(); }
  });
  form.addEventListener('submit', event => { event.preventDefault(); rehearse(); });
  find('[data-clear]').onclick = () => { fields.points.value = ''; invalidate(); };
  find('[data-load]').onclick = () => file.click();
  file.onchange = async () => {
    const selected = file.files[0];
    file.value = '';
    if (!selected || !replace()) return;
    const ticket = ++revision;
    message.textContent = 'Checking recipe…';
    try {
      const doc = await read(selected, 64000);
      const response = await request('/import', doc);
      if (revision !== ticket) return;
      populate(response.recipe);
      edited = true;
      if (response.recipe.route === 'analysis') {
        message.textContent = 'Recipe loaded. Select the original points or rehearse with a synthetic curve.';
      } else await rehearse();
    } catch (err) {
      if (revision === ticket) message.textContent = err.message;
    } finally {
      if (revision === ticket) submit.disabled = false;
    }
  };
  save.onclick = () => {
    if (!exported) return;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([JSON.stringify(exported,null,2)],{type:'application/json'}));
    link.download = 'recipe-' + exported.sha256.slice(0,12) + '.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  toBrief.onclick = () => {
    if (!exported) return;
    const brief = document.querySelector('#orc-brief');
    const goal = brief.querySelector('[name=goal]'), conditions = brief.querySelector('[name=conditions]');
    if (brief.hidden || goal.readOnly || conditions.readOnly) {
      message.textContent = 'Finish the current review before editing the brief.';
      return;
    }
    if ((goal.value || conditions.value) && !confirm('Replace the question and conditions?')) return;
    const r = exported.recipe;
    goal.value = r.direction + ' ' + r.metric + ' (' + r.unit + ') in compression.';
    conditions.value = [r.operations.join(' → '), 'Method: ' + r.method,
      'Gauge height: ' + r.height_mm + ' mm; loading axis: ' + r.axis + '; strain: 0–50%.',
      ...(r.mass_g === null ? [] : ['Example mass: ' + r.mass_g + ' g. Confirm specimen mass source.']),
      'Plan only. Verify inputs before execution.'].join('\n');
    conditions.dispatchEvent(new Event('input',{bubbles:true}));
    goal.focus();
    message.textContent = 'Copied settings to brief. Nothing sent.';
  };
  window.ExperimentRecipes = {
    reset() {
      ++revision;
      panel.open = false;
      edited = false;
      if (catalog) populate(catalog.examples.compression);
    },
    async open({route,metric}) {
      panel.open = true;
      if (!await ready() || !Object.hasOwn(catalog.examples, route)
          || !catalog.protocols.some(p => p.metric === metric) || !replace()) return;
      populate({...catalog.examples[route], metric});
      edited = true;
      message.textContent = 'Route and measurement only. Check the example dimensions and objective.';
      panel.scrollIntoView({block:'nearest'});
    }
  };
})();
