(() => {
  const host = document.getElementById('automatic-research-live');
  if (!host) return;
  const stylesheet = document.createElement('link');
  stylesheet.rel = 'stylesheet';
  stylesheet.href = new URL('research-live.css?v=20261020-1', document.currentScript.src).href;
  document.head.append(stylesheet);
  host.classList.add('research-live');
  let busy = false;
  let lastSuccessful = null;
  const expanded = new Set();
  const add = (parent, tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    parent.append(node);
    return node;
  };
  const number = value => Number.isFinite(value) ? value.toLocaleString() : '—';
  const percent = value => Number.isFinite(value) ? `${(value * 100).toFixed(2)}%` : '—';
  const time = value => value && Number.isFinite(value) ? new Date(value * 1000).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'}) : 'not reported';
  const badge = (parent, label, tone = '') => add(parent, 'span', label, `rl-badge ${tone}`);
  function disclosure(parent, key, title, note) {
    const details = add(parent, 'details', undefined, 'rl-detail');
    details.dataset.disclosure = key;
    details.open = expanded.has(key);
    const heading = add(details, 'summary');
    heading.dataset.focus = key;
    add(heading, 'span', title, 'rl-detail-title');
    add(heading, 'span', note, 'rl-detail-note');
    return add(details, 'div', undefined, 'rl-detail-body');
  }
  function table(parent, headings, rows, label) {
    const wrapper = add(parent, 'div', undefined, 'rl-table-wrap');
    wrapper.tabIndex = 0;
    wrapper.setAttribute('role', 'region');
    wrapper.setAttribute('aria-label', label);
    const grid = add(wrapper, 'table');
    const header = add(add(grid, 'thead'), 'tr');
    for (const title of headings) add(header, 'th', title).scope = 'col';
    const body = add(grid, 'tbody');
    for (const row of rows) {
      const entry = add(body, 'tr');
      for (const value of row) add(entry, 'td', value ?? '—');
    }
  }
  function metric(parent, label, value, note, tone = '') {
    const card = add(parent, 'div', undefined, 'rl-metric');
    add(card, 'span', label, 'rl-label');
    add(card, 'strong', value, `rl-value ${tone}`);
    add(card, 'span', note, 'rl-muted');
    return card;
  }
  function render(node) {
    const focused = host.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
    for (const details of host.querySelectorAll('details[data-disclosure]')) {
      if (details.open) expanded.add(details.dataset.disclosure);
      else expanded.delete(details.dataset.disclosure);
    }
    const research = node.telemetry?.research;
    const content = document.createDocumentFragment();
    const header = add(content, 'div', undefined, 'rl-header');
    const title = add(header, 'div');
    add(title, 'div', 'DESKTOP RESEARCH', 'rl-eyebrow');
    add(title, 'h2', 'Research at a glance');
    const actions = add(header, 'div', undefined, 'rl-header-actions');
    badge(actions, node.online ? '● Connected' : '○ Offline · last report', node.online ? 'rl-good' : 'rl-warning');
    const controls = add(actions, 'a', document.body.dataset.workspace === 'compute' ? 'Research controls ↓' : 'Workspace panels ↓', 'rl-controls');
    controls.href = '#panel-grid';
    controls.dataset.focus = 'controls';
    if (!research) {
      add(content, 'p', 'Waiting for desktop research status. Your controls remain below.', 'rl-empty');
      host.replaceChildren(content);
      return;
    }
    const counts = research.counts || {};
    const guard = research.guard || {};
    const data = research.data || {};
    const scan = research.scan || {};
    const builtin = scan.builtin_scanner || {};
    const program = research.edge_program;
    const completed = counts.review_required || 0;
    const total = research.total || 0;
    const cards = add(content, 'div', undefined, 'rl-metrics');
    const backtests = metric(cards, 'BACKTESTS', `${number(completed)} / ${number(total)}`, `${number(counts.queued || 0)} queued · ${number(counts.failed || 0)} failed`);
    const progress = add(backtests, 'progress');
    progress.max = Math.max(1, total);
    progress.value = Math.min(total, completed);
    progress.setAttribute('aria-label', `${completed} of ${total} backtests complete`);
    metric(cards, 'GPU RISK STUDIES', `${number(research.gpu_completed || 0)} / ${number(research.gpu_total || 0)}`, `${number(research.gpu_failed || 0)} failed / interrupted`);
    metric(cards, 'GPU TEMPERATURE', guard.temperature_c == null ? '—' : `${number(guard.temperature_c)}°C`, `${number(guard.jobs_this_hour || 0)} / ${number(guard.max_jobs_per_hour || 6)} hourly jobs`, guard.temperature_c >= 75 ? 'rl-warning' : 'rl-good');
    metric(cards, 'SCANNER COVERAGE', `${number(builtin.covered_symbols?.length || 0)} / ${number(builtin.universe_size || 31)}`, `${number(data.datasets_available || 0)} historical datasets`);
    const status = add(content, 'div', undefined, 'rl-status-strip');
    const state = add(status, 'div');
    badge(state, research.active ? 'Queue enabled' : 'Queue paused', research.active ? 'rl-good' : '');
    add(state, 'span', research.phase || 'Checking research state', 'rl-status-text');
    add(status, 'span', `Updated ${time(research.updated_at)}`, 'rl-muted');
    const guardLine = add(content, 'div', undefined, 'rl-guard-line');
    add(guardLine, 'span', 'GPU safeguard', 'rl-label');
    add(guardLine, 'span', guard.reason || 'Waiting for sensor readings');
    const gpu = research.gpu_progress || {};
    if (node.monitor?.sample?.gpu_job?.state === 'running' && gpu.paths_total) add(guardLine, 'span', `${number(gpu.paths_completed)} / ${number(gpu.paths_total)} paths`, 'rl-muted');
    if (research.notice) add(content, 'p', research.notice, 'rl-alert');
    const sections = add(content, 'div', undefined, 'rl-disclosures');
    const plan = disclosure(sections, 'plan', 'Setup edge research', 'Priorities & blockers');
    add(plan, 'p', program?.objective || 'Find reproducible edges in Ponder setups; all results require review.');
    if (program) {
      add(plan, 'p', `Target setups: ${(program.setups || []).join(', ')}`, 'rl-muted');
      for (const priority of program.priorities || []) {
        const row = add(plan, 'div', undefined, 'rl-priority');
        add(row, 'strong', priority.name);
        add(row, 'span', priority.state, priority.state.startsWith('blocked') ? 'rl-warning' : 'rl-muted');
        add(row, 'p', priority.requirement);
      }
      add(plan, 'p', program.claim, 'rl-muted');
    }
    const candidates = disclosure(sections, 'scanner', 'Ponder scanner', `${number(builtin.ranked?.length || 0)} watch candidates · not trade signals`);
    add(candidates, 'p', builtin.limitations || 'Waiting for validated scanner output.', 'rl-muted');
    if (builtin.ranked?.length) table(candidates, ['Symbol', 'Score', 'Entry score', 'Entry zone'], builtin.ranked.slice(0, 10).map(row => [row.symbol, row.final_score, row.entry_score, row.entry_zone]), 'Ponder scanner watch candidates');
    if (builtin.missing_symbols?.length) add(candidates, 'p', `Missing coverage: ${builtin.missing_symbols.join(', ')}`, 'rl-muted');
    const coverage = disclosure(sections, 'data', 'Data quality & coverage', `Daily ${(data.daily_feed || '—').toUpperCase()} · snapshots ${(data.snapshot_feed || '—').toUpperCase()}`);
    add(coverage, 'p', `${data.status || 'Data status unavailable'} · completed session ${data.daily_asof || 'unconfirmed'}`);
    add(coverage, 'p', data.snapshot_market_active ? 'Snapshot window active. Individual timestamps still determine freshness.' : 'Outside snapshot hours. Prices are last reported observations, not live quotes.', 'rl-muted');
    for (const gap of program?.coverage_gaps || data.coverage_gaps || []) add(coverage, 'p', gap, 'rl-muted');
    if (program?.data_policy) add(coverage, 'p', program.data_policy, 'rl-muted');
    const safety = disclosure(sections, 'safety', 'Schedule & GPU safety', research.schedule?.heavy ? 'Research window open' : 'Heavy work resting');
    add(safety, 'p', research.schedule?.phase || 'Schedule not reported');
    add(safety, 'p', 'Pause at 75°C; resume eligibility at 65°C or below. Two-minute cooldown, six jobs/hour and a 60-second job limit. Missing or stale temperature readings block GPU work.');
    add(safety, 'p', 'Pause/Stop research pauses automatic queueing. Stop GPU studies cancels its workload and blocks automatic GPU jobs until explicitly resumed. Software guards cannot guarantee physical hardware safety.', 'rl-muted');
    const findings = disclosure(sections, 'findings', 'Results & activity', `${number(completed)} completed · review required`);
    for (const finding of research.findings || []) add(findings, 'p', finding);
    const events = add(findings, 'ul', undefined, 'rl-events');
    for (const event of (research.events || []).slice(-4)) add(events, 'li', event);
    add(findings, 'p', research.limitations || 'Results are exploratory, not proof of an edge.', 'rl-muted');
    const observations = disclosure(sections, 'technical', 'Market observations', `${number(scan.ranked?.length || 0)} symbols · daily indicators`);
    add(observations, 'p', scan.scope || 'Waiting for research observations.', 'rl-muted');
    if (scan.ranked?.length) table(observations, ['Symbol', '20d momentum', 'Daily volatility', 'ATR / price', 'Volume ratio', 'Setup proxy', 'Price freshness'], scan.ranked.map(row => [row.symbol, percent(row.momentum_20d), percent(row.daily_volatility_20d), percent(row.atr_14d_fraction), Number.isFinite(row.volume_ratio_20d) ? row.volume_ratio_20d.toFixed(2) : '—', row.setup_proxy, row.snapshot_state || 'unconfirmed']), 'Daily research indicators');
    const footer = add(content, 'div', undefined, 'rl-footer');
    badge(footer, 'RESEARCH ONLY');
    add(footer, 'span', 'Daily proxies · no validated setup edge yet · no automatic bot changes', 'rl-muted');
    const error = add(content, 'p', '', 'rl-fetch-error');
    error.hidden = true;
    error.setAttribute('role', 'status');
    host.replaceChildren(content);
    if (focused) host.querySelector(`[data-focus="${focused}"]`)?.focus({preventScroll:true});
  }
  async function update() {
    if (busy || document.hidden) return;
    busy = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch('/api/research/pc', {cache:'no-store', credentials:'same-origin', signal:controller.signal});
      if (!response.ok) throw new Error('Research status unavailable');
      render(await response.json());
      lastSuccessful = Date.now();
    } catch (error) {
      let notice = host.querySelector('.rl-fetch-error');
      if (!notice) notice = add(host, 'p', '', 'rl-fetch-error');
      notice.hidden = false;
      notice.setAttribute('role', 'status');
      notice.textContent = lastSuccessful ? 'Updates interrupted · showing last received data. Retrying automatically.' : 'Research updates unavailable. Check your login or desktop connection. Controls remain below.';
    } finally {
      clearTimeout(timeout);
      busy = false;
    }
  }
  update();
  setInterval(update, 5000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) update(); });
})();
