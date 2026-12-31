(() => {
  const $ = id => document.getElementById(id);
  const money = v => v == null || v === '?' || isNaN(+v) ? '—' : (+v).toLocaleString('en-US', {style: 'currency', currency: 'USD'});
  const signed = v => v == null || isNaN(+v) ? '—' : (+v >= 0 ? '+' : '−') + Math.abs(+v).toLocaleString('en-US', {style: 'currency', currency: 'USD'});
  const cls = v => (+v > 0 ? 'up' : +v < 0 ? 'down' : '');
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const empty = (n, t) => `<tr><td class="lv-empty" colspan="${n}">${t}</td></tr>`;
  let token = null, last = 0, S = null, loading = false;

  async function getToken() {
    const r = await fetch('/live/api/session', {credentials: 'same-origin'});
    if (!r.ok) throw new Error('session');
    token = (await r.json()).token;
  }

  function render(s) {
    S = s;
    const st = s.state;
    $('state').textContent = st.replace('_', ' ');
    $('state').className = 'lv-badge ' + st;
    $('reason').textContent = s.reason || '';
    const mk0 = s.extra && s.extra.market;
    const waiting = s.state === 'RUNNING' && mk0 && !mk0.open;
    $('action').textContent = waiting
      ? 'Waiting for market open' + (mk0.next_open ? ' (' + new Date(mk0.next_open).toLocaleString([], {weekday: 'short', hour: 'numeric', minute: '2-digit'}) + ')' : '') + '. Running; no entries until then.'
      : (s.action ? 'Last bot action: ' + s.action : '');
    const ex = s.extra, blockers = (s.checks || []).filter(c => !c.ok && c.blocking !== false);
    $('btn-start').disabled = st !== 'PAUSED' || blockers.length > 0 || s.broker_ok !== true;
    $('btn-start').hidden = st === 'RUNNING';
    $('btn-pause').disabled = st === 'PAUSED';
    $('btn-clear').hidden = st !== 'REVIEW_REQUIRED';
    const bl = $('start-blockers');
    if (st !== 'RUNNING' && blockers.length) {
      bl.hidden = false;
      bl.innerHTML = 'Start is unavailable until these pass:<ul>' + blockers.map(c => `<li><b>${esc(c.name)}</b> — ${esc(c.detail)}</li>`).join('') + '</ul>';
    } else bl.hidden = true;
    if (st === 'REVIEW_REQUIRED') { bl.hidden = false; bl.textContent = 'Review required: look at the reason above, then press Clear review. The bot stays paused afterwards until you press Start.'; }

    $('m-equity').textContent = money(s.equity);
    const day = ex && ex.last_equity ? +s.equity - +ex.last_equity : null;
    $('m-day').innerHTML = day == null ? `Day ${esc(s.day_loss)}%` : `Today <span class="${cls(day)}">${signed(day)}</span>`;
    $('m-cash').textContent = money(s.cash);
    $('m-bp').textContent = 'Buying power ' + money(ex && ex.buying_power);
    $('m-pos').textContent = (ex ? ex.positions : s.positions || []).length + ' / 3';
    $('m-dd').textContent = s.drawdown === '?' ? '—' : s.drawdown + '%';
    const mk = ex && ex.market;
    $('m-mkt').textContent = mk ? (mk.open ? 'Open' : 'Closed') : '—';
    const nx = mk && (mk.open ? mk.next_close : mk.next_open);
    $('m-next').textContent = nx ? (mk.open ? 'Closes ' : 'Opens ') + new Date(nx).toLocaleString([], {weekday: 'short', hour: 'numeric', minute: '2-digit'}) : '—';

    const pos = ex ? ex.positions : [];
    $('t-pos').innerHTML = pos.length ? pos.map(p => `<tr><td><b>${esc(p.symbol)}</b></td><td class="numeric">${esc(p.qty)}</td><td class="numeric">${money(p.entry)}</td><td class="numeric">${money(p.price)}</td><td class="numeric">${money(p.value)}</td><td class="numeric ${cls(p.pl)}">${signed(p.pl)}${p.plpc != null ? ' (' + (p.plpc * 100).toFixed(1) + '%)' : ''}</td></tr>`).join('') : empty(6, 'No open positions.');
    const ord = ex ? ex.orders : [];
    $('t-ord').innerHTML = ord.length ? ord.map(o => `<tr><td><b>${esc(o.symbol)}</b></td><td>${esc(o.side)}</td><td class="numeric">${esc(o.qty)}</td><td>${esc(o.type)}</td><td class="numeric">${o.stop ? money(o.stop) : o.limit ? money(o.limit) : 'market'}</td><td>${esc(o.status)}</td></tr>`).join('') : empty(6, 'No open orders.');

    const h = s.health;
    $('hs').textContent = `${h.score} ${h.level}`; $('hs').className = 'lv-badge sm ' + h.level;
    $('hs-bar').style.width = h.score + '%';
    $('hs-bar').style.background = h.level === 'GREEN' ? 'var(--teal)' : h.level === 'YELLOW' ? 'var(--amber)' : 'var(--red)';
    $('hs-rows').innerHTML = h.rows.map(r => {
      const c = r.score >= .8 ? 'var(--teal)' : r.score >= .5 ? 'var(--amber)' : 'var(--red)';
      return `<div class="lv-row"><div><b>${esc(r.name)}</b><div class="lv-mini"><i style="width:${Math.round(r.score * 100)}%;background:${c}"></i></div></div><div class="subtle">${esc(r.detail)}</div></div>`;
    }).join('');

    $('checks').innerHTML = (s.checks || []).map(c => {
      const waiting = !c.ok && c.name === 'Strategy feed readable' && ex?.market?.open === false;
      const detail = waiting ? 'Market closed; candidate feed is stale/missing. It must refresh before another entry.' : c.detail;
      return `<div class="lv-row"><div class="${waiting ? 'site-status-warn' : c.ok ? 'lv-pass' : 'lv-fail'}">${waiting ? 'WAIT' : c.ok ? 'PASS' : 'FAIL'} · ${esc(c.name)}</div><div class="subtle">${esc(detail)}</div></div>`;
    }).join('') || '<p class="subtle">No checks available.</p>';

    const r = s.research;
    $('rg').textContent = `Market regime: ${r.regime.label} (${r.regime.score})` + (r.block ? ' — entries blocked' : r.bump ? ` — thresholds +${r.bump}` : '');
    $('strategy').textContent = r.block ? r.block : r.strategy ? `Curated daily-proxy evidence: ${r.strategy.n} effective events, average modeled ${r.strategy.mean >= 0 ? '+' : ''}${r.strategy.mean}% per event after assumed costs (t=${r.strategy.t}). This is not live-account performance; the existing research gate can withhold entries.` : 'No validated strategy evidence yet.';
    $('t-ds').innerHTML = r.datasets.map(d => `<tr><td class="${d.status === 'used' ? 'lv-pass' : 'lv-fail'}">${esc(d.status)}</td><td><b>${esc(d.name)}</b><br><small>${esc(d.reason)}</small></td></tr>`).join('') || empty(2, 'No datasets.');
    $('t-rd').innerHTML = r.recent.length ? r.recent.map(x => `<tr><td><small>${esc((x.at || '').slice(11, 19))}</small></td><td><b>${esc(x.symbol || '')}</b></td><td><small>${esc(x.veto || x.why || (x.notes || []).join('; '))}</small></td></tr>`).join('') : empty(3, 'No candidate has been assessed yet.');
    $('t-lim').innerHTML = (s.limits || []).map(l => `<tr><td>${esc(l[0])}</td><td class="numeric"><b>${esc(l[1])}</b></td></tr>`).join('');
    $('t-int').innerHTML = (s.intents || []).length ? s.intents.map(i => `<tr><td><small>${esc(i.at.slice(5, 16).replace('T', ' '))}</small></td><td><b>${esc(i.symbol)}</b> ${esc(i.side)} ${esc(i.qty)}</td><td>${esc(i.status)}</td></tr>`).join('') : empty(3, 'No orders have been sent from this bot.');
    $('t-hist').innerHTML = (s.history || []).length ? s.history.map(x => `<tr><td><small>${esc(x.at.slice(5, 16).replace('T', ' '))}</small></td><td>${esc(x.to)}</td><td><small>${esc(x.reason)}</small></td></tr>`).join('') : empty(3, 'No changes yet.');
    const pr = s.promotion || {families: []};
    $('t-promo').innerHTML = pr.families.length ? pr.families.map(f => `<tr><td><b>${esc(f.name)}</b></td><td class="${f.status === 'CANDIDATE' || f.status === 'APPROVED' ? 'lv-pass' : f.status === 'REJECTED' || f.status === 'REVOKED' ? 'lv-fail' : ''}">${esc(f.status)}</td><td class="numeric">${esc(f.events)}</td><td class="numeric">${f.holdout_mean == null ? '—' : esc(f.holdout_mean) + '%'}</td><td class="numeric">${esc(f.t == null ? '—' : f.t)}</td><td><small>${esc((f.failed || []).join('; ') || 'passes all tests')}</small></td></tr>`).join('') : empty(6, 'Not computed yet. It refreshes hourly.');
    const rp = s.replay, names = {bot: 'Daily proxy with gates', veto_only: 'Symbol veto proxy', no_gates: 'Proxy without research gates', 'bot@1': 'Proxy, 1% risk scenario', 'bot@2': 'Proxy, 2% risk scenario'}, wn = {last_week: 'Last week', last_2_weeks: 'Last 2 weeks', last_90_days: 'Last 90 days', all_history: 'All history'};
    $('replay-note').textContent = rp ? `Retrospective daily-price scenarios from $500, through ${rp.data_through}. Evidence uses completed exchange sessions and an assumed publication buffer. Historical publication vintages, full entry fields and actual fills are unavailable; these are not exact live results or proof of an edge.` : 'The daily-proxy research report is not available yet.';
    $('t-replay').innerHTML = rp ? Object.entries(rp.windows).map(([k, w]) => Object.entries(w).map(([v, r], i) => `<tr><td>${i ? '' : '<b>' + esc(wn[k] || k) + '</b>'}</td><td>${esc(names[v] || v)}</td><td class="numeric">${r.trades}</td><td class="numeric ${r.ret >= 0 ? 'lv-pass' : 'lv-fail'}">${r.ret >= 0 ? '+' : ''}${r.ret}%</td><td class="numeric">${r.win == null ? '—' : Math.round(r.win * 100) + '%'}</td><td class="numeric">${r.mdd}%</td><td class="numeric">${r.seen} → ${r.ok} → ${r.aff}</td></tr>`).join('')).join('') : empty(7, 'No backtest yet.');
    const fl = s.fills;
    $('fills').innerHTML = !fl ? 'Fill logging is not active.' : !fl.fills ? 'No real fills yet. Every order the bot makes is recorded here with planned vs actual price, slippage and exit reason.' :
      `${fl.closed_trades} closed trades · P/L $${fl.pnl ?? 0} · win rate ${fl.win_rate != null ? Math.round(fl.win_rate * 100) + '%' : '—'} · avg entry slippage ${fl.avg_entry_slippage_bps ?? '—'} bps · exits ${esc(JSON.stringify(fl.by_exit || {}))}<br><small>${esc(fl.warning || fl.sample_note)}</small>`;
    const ban = $('banner');
    if (s.broker_ok === false) { ban.hidden = false; ban.textContent = 'The broker could not be read just now. Start stays disabled. Existing stop-loss orders at the broker are unaffected.'; } else ban.hidden = true;
  }

  async function load() {
    if (loading || document.hidden) return;
    loading = true;
    const controller = new AbortController(), deadline = setTimeout(() => controller.abort(), 14000);
    try {
      const r = await fetch('/live/api/status', {credentials: 'same-origin', signal: controller.signal});
      if (r.status === 401 || r.redirected) { location.href = '/login'; return; }
      if (!r.ok) throw new Error(r.status);
      render(await r.json()); last = Date.now();
    } catch (e) {
      $('btn-start').disabled = true;
      const b = $('banner'); b.hidden = false; b.textContent = 'Cannot reach the live service. The bot’s broker-side stops still protect open positions; the watchdog restarts the service automatically.';
    }
    finally { clearTimeout(deadline); loading = false; }
  }
  setInterval(() => { const a = Math.round((Date.now() - last) / 1000); $('fresh').textContent = last ? (a < 20 ? 'Live · updated just now' : 'Stale · updated ' + a + 's ago') : 'Connecting'; $('fresh').style.color = a > 40 ? 'var(--red)' : ''; }, 1000);

  const dlg = $('confirm'), info = {
    'start': ['Start live trading', 'The bot may place real orders with real money, within the risk limits shown on this page.', 'START'],
    'clear-review': ['Clear review', 'You have looked into the reason. The bot returns to Paused, not Running.', 'CLEAR'],
    'close-all': ['Close all positions', 'Cancels open orders, sells every position at market and pauses the bot.', 'CLOSE'],
  };
  async function send(act, word) {
    try {
      if (!token) await getToken();
      let r = await fetch('/live/api/' + act, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-Token': token}, body: JSON.stringify({confirm: word || ''})});
      if (r.status === 403) { await getToken(); r = await fetch('/live/api/' + act, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-Token': token}, body: JSON.stringify({confirm: word || ''})}); }
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { const b = $('banner'); b.hidden = false; b.textContent = 'Not done: ' + (j.error || r.status); }
    } catch (e) { const b = $('banner'); b.hidden = false; b.textContent = 'Request failed. Nothing was changed.'; }
    load();
  }
  document.querySelectorAll('[data-act]').forEach(b => b.addEventListener('click', () => {
    const act = b.dataset.act;
    if (!info[act]) return send(act);
    const [t, x, w] = info[act];
    $('c-title').textContent = t; $('c-text').textContent = x; $('c-word').textContent = w; $('c-input').value = ''; $('c-go').disabled = true;
    dlg.dataset.act = act; dlg.dataset.word = w; dlg.showModal(); $('c-input').focus();
  }));
  $('c-input').addEventListener('input', e => { $('c-go').disabled = e.target.value !== dlg.dataset.word; });
  dlg.addEventListener('close', () => { if (dlg.returnValue === 'ok' && $('c-input').value === dlg.dataset.word) send(dlg.dataset.act, dlg.dataset.word); dlg.returnValue = ''; });
  $('menu-toggle').addEventListener('click', () => { const o = $('navigation').classList.toggle('open'); $('menu-toggle').setAttribute('aria-expanded', o); });
  load(); setInterval(load, 15000);
})();
