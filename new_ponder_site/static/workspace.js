(() => {
  'use strict';
  const get = id => document.getElementById(id);
  const text = (id, value) => { get(id).textContent = value; };
  const money = value => value == null || !Number.isFinite(Number(value)) ? '—' : new Intl.NumberFormat('en-US', {style:'currency', currency:'USD'}).format(value);
  const date = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString() : 'Timestamp unavailable';
  let preferences = {};
  try { preferences = JSON.parse(localStorage.getItem('ponder.workspace.v1')) || {}; } catch (_) { /* Storage is optional. */ }
  if (!preferences || typeof preferences !== 'object' || Array.isArray(preferences)) preferences = {};
  let state = null;
  let points = [];
  let period = '1M';
  let timer;
  let pending = false;
  let disconnected = false;
  function save() { try { localStorage.setItem('ponder.workspace.v1', JSON.stringify(preferences)); } catch (_) { /* Keep session controls usable. */ } }
  function applyPreferences() {
    document.body.classList.toggle('compact', preferences.density === 'compact');
    document.querySelectorAll('[data-panel]').forEach(panel => { panel.hidden = preferences[panel.dataset.panel] === false; });
    save();
  }
  function row(values) {
    const element = document.createElement('tr');
    values.forEach(value => { const cell = document.createElement('td'); cell.textContent = value ?? '—'; element.append(cell); });
    return element;
  }
  function activity() {
    if (!state) return;
    const query = get('symbol-search').value.trim().toUpperCase();
    const orders = state.orders.filter(order => String(order.symbol || '').toUpperCase().includes(query));
    get('orders').replaceChildren(...orders.map(order => row([order.symbol, order.side, order.status, order.filled_qty, money(order.filled_avg_price), date(order.filled_at || order.submitted_at)])));
    get('orders-empty').hidden = orders.length > 0;
  }
  function svgElement(name, attributes) {
    const element = document.createElementNS('http://www.w3.org/2000/svg', name);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, value));
    return element;
  }
  function drawChart() {
    const chart = get('chart');
    chart.replaceChildren();
    points = state.history.filter(point => Number.isFinite(Date.parse(point.date)) && Number.isFinite(point.equity));
    points.sort((first, second) => Date.parse(first.date) - Date.parse(second.date));
    if (state.mode === 'archive' && points.length) {
      const end = Date.parse(points[points.length - 1].date);
      const days = {'1D':1, '1W':7, '1M':30, '1A':365}[period];
      points = points.filter(point => Date.parse(point.date) > end - days * 86400000);
    }
    get('chart-empty').hidden = points.length > 1;
    text('chart-start', points.length ? points[0].date.slice(0, 10) : '—');
    text('chart-end', points.length ? points[points.length - 1].date.slice(0, 10) : '—');
    text('history-note', state.history_note + (state.mode === 'archive' ? ' Ranges end at the last archived observation, not today.' : ''));
    get('export').disabled = !points.length;
    if (points.length < 2) { text('chart-empty', points.length ? 'Only one observation in this range—no trend to plot.' : 'No verified equity history available'); return; }
    const minimum = Math.min(...points.map(point => point.equity));
    const maximum = Math.max(...points.map(point => point.equity));
    const spread = Math.max(maximum - minimum, 1);
    const start = Date.parse(points[0].date), end = Date.parse(points[points.length - 1].date);
    const horizontal = point => 12 + (Date.parse(point.date) - start) / Math.max(end - start, 1) * 700;
    const vertical = point => 205 - (point.equity - minimum) / spread * 175;
    [0, 1, 2, 3].forEach(index => {
      const height = 30 + index * 175 / 3;
      chart.append(svgElement('line', {x1:12, x2:715, y1:height, y2:height, stroke:'#252a33', 'stroke-dasharray':'3 6'}));
      const label = svgElement('text', {x:726, y:height + 4, fill:'#8992a5', 'font-size':10});
      label.textContent = money(maximum - index * spread / 3); chart.append(label);
    });
    let path = '';
    points.forEach((point, index) => {
      const gap = index && Date.parse(point.date) - Date.parse(points[index - 1].date) > (period === '1D' && state.mode !== 'archive' ? 900000 : 4 * 86400000);
      path += `${index === 0 || gap ? 'M' : 'L'}${horizontal(point).toFixed(2)},${vertical(point).toFixed(2)} `;
      const dot = svgElement('circle', {cx:horizontal(point), cy:vertical(point), r:3, fill:'#bc9bff'});
      const tooltip = svgElement('title', {}); tooltip.textContent = `${point.date}: ${money(point.equity)}`; dot.append(tooltip); chart.append(dot);
    });
    chart.append(svgElement('path', {d:path, fill:'none', stroke:'#b28aff', 'stroke-width':2.5, 'stroke-linejoin':'round'}));
    chart.setAttribute('aria-label', `Equity, ${points.length} observations, ${points[0].date} through ${points[points.length - 1].date}. From ${money(points[0].equity)} to ${money(points[points.length - 1].equity)}. Gaps are not interpolated.`);
  }
  function alerts() {
    const items = [];
    const age = state?.observed_at ? Date.now() - Date.parse(state.observed_at) : Infinity;
    if (preferences.stale !== false && (!state?.connected || disconnected || age > 120000 || age < -30000)) items.push('Account data is archived, stale, or unavailable. Do not treat displayed values as current.');
    const threshold = Number(preferences.threshold);
    if (threshold > 0 && state?.account.equity != null && state.account.equity < threshold) items.push(`Last observed equity is below your ${money(threshold)} display alert threshold. This does not trigger an order.`);
    text('alert-count', items.length);
    get('alert-list').replaceChildren(...(items.length ? items : ['No configured alerts triggered.']).map(message => { const item = document.createElement('p'); item.className = 'alert-item'; item.textContent = message; return item; }));
  }
  function render() {
    text('equity', money(state.account.equity)); text('cash', money(state.account.cash)); text('buying-power', money(state.account.buying_power));
    const change = state.account.equity != null && state.account.last_equity != null ? state.account.equity - state.account.last_equity : null;
    text('change', change == null ? 'Prior-close comparison unavailable' : `${change >= 0 ? '↑' : '↓'} ${money(Math.abs(change))} versus broker prior close · as observed, not net trading profit`);
    text('connection', state.mode === 'archive' ? 'ARCHIVED PREVIEW · Not connected to the trading server' : state.connected ? 'PAPER BROKER · Read-only polling · see source health' : 'DISCONNECTED · Paper broker account unavailable');
    text('observed', `Account observed: ${date(state.observed_at)}`);
    text('position-count', state.positions_known ? state.positions.length : '—');
    text('decision', state.switching.selected || 'Unknown'); text('decision-reason', state.switching.reason || 'No selector observation available.');
    text('market', state.market_open === true ? 'Open' : state.market_open === false ? 'Closed' : 'Unknown');
    text('symbols', Array.isArray(state.switching.allowed_symbols) ? state.switching.allowed_symbols.join(', ') || 'None reported' : '—');
    get('positions').replaceChildren(...state.positions.map(position => row([position.symbol, position.qty, money(position.market_value), money(position.unrealized_pl)])));
    get('positions-empty').hidden = state.positions.length > 0;
    text('positions-empty', state.positions_known ? 'No open positions in this observation. Capital can stay on the sidelines.' : 'Positions unavailable—not confirmed empty.');
    get('sources').replaceChildren(...state.sources.map(source => {
      const item = document.createElement('div'); item.className = 'source-row';
      const label = document.createElement('div'); label.textContent = source.name;
      const stamp = document.createElement('small'); stamp.textContent = source.timestamp || 'No source timestamp'; label.append(stamp);
      const status = document.createElement('span'); status.className = `source-state ${source.status === 'fresh' ? 'fresh' : ''}`; status.textContent = `${source.status === 'fresh' ? '✓' : '—'} ${source.status}`;
      item.append(label, status); return item;
    }));
    drawChart(); activity(); alerts();
  }
  async function refresh() {
    if (pending) return;
    pending = true; get('refresh').disabled = true;
    const controller = new AbortController(); const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(`/api/workspace?period=${period}`, {signal:controller.signal, cache:'no-store', credentials:'same-origin'});
      if (response.redirected || response.status === 401) throw new Error('Session expired. Sign in again.');
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Data service unavailable.');
      const result = await response.json();
      if (!result.account || !Array.isArray(result.history) || !Array.isArray(result.sources)) throw new Error('Unexpected data format.');
      state = result; disconnected = false; render();
    } catch (error) {
      disconnected = true; text('connection', `DISCONNECTED · ${error.name === 'AbortError' ? 'Refresh timed out.' : error.message} Last observations are not current.`);
      document.querySelectorAll('.source-state').forEach(element => { element.textContent = '— Connection lost'; element.classList.remove('fresh'); });
      alerts();
    } finally {
      clearTimeout(timeout); pending = false; get('refresh').disabled = false;
      clearTimeout(timer); timer = setTimeout(refresh, [15000,30000,60000].includes(Number(preferences.interval)) ? Number(preferences.interval) : 30000);
    }
  }
  get('customize').onclick = () => get('preferences').showModal();
  get('alerts-button').onclick = () => { alerts(); get('alerts-dialog').showModal(); };
  get('refresh').onclick = refresh;
  get('symbol-search').oninput = activity;
  document.querySelectorAll('[data-period]').forEach(button => button.onclick = () => {
    if (pending) return;
    period = button.dataset.period;
    document.querySelectorAll('[data-period]').forEach(other => { other.classList.toggle('selected', other === button); other.setAttribute('aria-pressed', String(other === button)); });
    refresh();
  });
  ['equity','selector','positions','sources','activity'].forEach(name => {
    const label = document.createElement('label'), checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.checked = preferences[name] !== false;
    checkbox.onchange = () => { preferences[name] = checkbox.checked; applyPreferences(); };
    label.append(checkbox, name[0].toUpperCase() + name.slice(1)); get('panel-options').append(label);
  });
  get('refresh-rate').value = String(preferences.interval || 30000);
  get('refresh-rate').onchange = event => { preferences.interval = Number(event.target.value); save(); clearTimeout(timer); timer = setTimeout(refresh, preferences.interval); };
  get('density').value = preferences.density || 'comfortable';
  get('density').onchange = event => { preferences.density = event.target.value; applyPreferences(); };
  get('stale-alert').checked = preferences.stale !== false;
  get('stale-alert').onchange = event => { preferences.stale = event.target.checked; save(); alerts(); };
  get('equity-threshold').value = preferences.threshold || '';
  get('equity-threshold').oninput = event => { preferences.threshold = event.target.value; save(); alerts(); };
  get('export').onclick = () => {
    const content = 'timestamp,equity,source\r\n' + points.map(point => `${point.date},${point.equity},${state.mode}`).join('\r\n');
    const link = document.createElement('a'); link.href = URL.createObjectURL(new Blob([content], {type:'text/csv'})); link.download = `ponder-${state.mode}-equity-${period}.csv`; link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  setInterval(() => {
    alerts();
    if (state?.connected && Date.now() - Date.parse(state.observed_at) > 120000) text('connection', 'STALE · Account observation is more than two minutes old.');
  }, 10000);
  applyPreferences(); refresh();
})();
