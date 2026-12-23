(() => {
  const panel = document.getElementById('offline-airless');
  if (!panel) return;
  const output = panel.querySelector('pre');
  const buttons = Object.fromEntries(Array.from(panel.querySelectorAll('[data-step]'),
    button => [button.dataset.step, button]));
  let reference;
  panel.addEventListener('click', async event => {
    const step = event.target.dataset.step;
    if (!step) return;
    Object.values(buttons).forEach(button => { button.disabled = true; });
    try {
      const session = await fetch('/api/planning/session');
      if (!session.ok) throw Error('Unable to read the planning session');
      const body = {session_id:(await session.json()).planning_session_id};
      if (step === 'review') body.strategy = 'multi_fidelity_bo';
      else body.digest = reference;
      const response = await fetch('/api/planning/offline-cycle/' + step, {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
      });
      const result = await response.json();
      if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : JSON.stringify(result.detail));
      output.textContent = JSON.stringify(result, null, 2);
      if (step === 'review') {
        reference = result.digest;
        buttons.approve.disabled = false;
      }
      if (result.status === 'approved') buttons.run.disabled = false;
    } catch (error) {
      reference = undefined;
      output.textContent = error.message;
    } finally {
      buttons.review.disabled = false;
    }
  });
})();
