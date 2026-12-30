(() => {
  const host = document.querySelector('.critical-status');
  if (!host || location.pathname === '/command/live' || document.querySelector('[data-ponder-shell]')) return;
  const a = document.createElement('a');
  a.href = '/command/live'; a.className = 'pill'; a.textContent = 'LIVE · checking'; a.style.textDecoration = 'none';
  host.prepend(a);
  async function tick() {
    try {
      const r = await fetch('/live/api/status', {credentials: 'same-origin'});
      if (!r.ok) throw 0;
      const s = await r.json();
      const eq = isNaN(+s.equity) ? '' : ' · ' + (+s.equity).toLocaleString('en-US', {style: 'currency', currency: 'USD'});
      a.textContent = 'LIVE · ' + s.state.replace('_', ' ') + eq;
      a.style.color = s.state === 'RUNNING' ? '#25d9b0' : s.state === 'PAUSED' ? '#ffc247' : '#ff6477';
    } catch (e) { a.textContent = 'LIVE · offline'; a.style.color = '#ff6477'; }
  }
  tick(); setInterval(tick, 15000);
})();
