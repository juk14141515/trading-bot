(() => {
  const panel = document.querySelector('[data-paper-switching]');
  if (!panel) return;
  const status = panel.querySelector('[data-switch-refresh]');
  let refreshing = false;
  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch('/api/paper-switching', {cache: 'no-store', signal: controller.signal});
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('unavailable');
      const data = await response.json();
      const values = {...data, symbols: (data.allowed_symbols || []).join(', ') || 'None'};
      panel.querySelectorAll('[data-switch-field]').forEach(element => {
        element.textContent = values[element.dataset.switchField] ?? 'Unavailable';
      });
      status.textContent = 'Last display refresh: ' + new Date().toLocaleTimeString() + '. Logged decision and scanner times are shown separately.';
    } catch {
      status.textContent = 'Display refresh unavailable. Values above are the last loaded snapshot; sign in again if needed.';
    } finally {
      clearTimeout(timer);
      refreshing = false;
    }
  }
  refresh();
  setInterval(refresh, 30000);
})();
