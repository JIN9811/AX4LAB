/* Endpoint-only controls inside the existing Manipulation Bridge workspace. */
(() => {
  const panel = document.getElementById('manipulation-operations-tab');
  if (!panel) return;
  const output = panel.querySelector('[data-manipulation-status]');
  let capabilities;
  async function request(url, options = {}) {
    const response = await fetch(url, {cache: 'no-store', ...options});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || data.error || `Request failed (${response.status})`);
    return data;
  }
  async function refresh() {
    if (!capabilities) return;
    try {
      const data = await request(capabilities.endpoints.services);
      output.textContent = Object.entries(data.services).map(([name, state]) =>
        `${name}: ${state.connected ? 'Connected' : state.error || state.state || 'Disconnected'}`).join('\n');
    } catch (error) { output.textContent = error.message; }
  }
  async function initialize() {
    try {
      capabilities = await request(panel.dataset.capabilitiesEndpoint);
      const links = panel.querySelector('[data-manipulation-workspaces]');
      for (const item of capabilities.workspaces) {
        const link = document.createElement('a');
        link.className = 'btn'; link.textContent = item.label; link.href = item.url;
        link.target = '_blank'; link.rel = 'noopener'; links.append(link);
      }
      const services = panel.querySelector('[data-manipulation-services]');
      for (const service of capabilities.services) {
        const row = document.createElement('div'); row.className = 'panel-title-row';
        const label = document.createElement('strong'); label.textContent = service.label; row.append(label);
        for (const action of service.actions) {
          const button = document.createElement('button'); button.type = 'button'; button.className = 'btn'; button.textContent = action;
          button.addEventListener('click', async () => {
            button.disabled = true; output.textContent = `${service.label}: ${action} requested`;
            try {
              const url = capabilities.endpoints.service_action.replace('{id}', encodeURIComponent(service.id)).replace('{action}', encodeURIComponent(action));
              const result = await request(url, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:panel.querySelector('[data-manipulation-mode]').value})});
              output.textContent = result.output || result.message || (result.success ? 'Completed' : 'Failed');
            } catch (error) { output.textContent = error.message; }
            finally { button.disabled = false; }
          });
          row.append(button);
        }
        services.append(row);
      }
      output.textContent = 'Ready. Open a workspace or refresh service status.';
    } catch (error) { output.textContent = error.message; }
  }
  panel.querySelector('[data-manipulation-refresh]').addEventListener('click', refresh);
  initialize();
})();
