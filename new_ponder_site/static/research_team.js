(() => {
  const get = id => document.getElementById(id);
  const element = (tag, text) => { const node = document.createElement(tag); if (text != null) node.textContent = String(text); return node; };
  const date = value => value ? new Date(typeof value === 'number' ? value * 1000 : value).toLocaleString() : 'Not observed';
  let busy = false, etag = null;
  async function update() {
    if (busy || document.hidden) return;
    busy = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch('/api/research/team', {cache:'no-store', credentials:'same-origin', signal:controller.signal, headers:etag ? {'If-None-Match':etag} : {}});
      if (response.status === 304) return;
      if (!response.ok) throw new Error('Unavailable');
      etag = response.headers.get('ETag');
      const data = await response.json();
      const notice = data.notifications || {};
      get('team-message-policy').textContent = notice.policy || 'Notification monitor unavailable';
      get('team-message-summary').textContent = notice.summary || 'No team message available yet';
      const channels = notice.channels || {};
      get('team-message-delivery').textContent = `Last update: ${date(notice.event_at)} · ` + ['ntfy','discord'].map(channel => `${channel}: ${(channels[channel] || {}).status || 'unconfirmed'}`).join(' · ') + (notice.at && Date.now()/1000-notice.at > 300 ? ' · Delivery monitor stale' : '');
      get('team-status').textContent = !data.fresh ? 'Team report unavailable or stale' : data.current_role ? `Working: ${data.current_role.replace(/_/g,' ')}` : 'Team scheduled · waiting for the next assignments';
      get('team-freshness').textContent = `Last worker tick: ${date(data.last_tick)} · Report: ${date(data.generated_at)}`;
      get('team-evidence').textContent = `Completed daily data through ${data.daily_asof || 'unknown'} · ${data.task_total || 0} queued/completed assignments. Study counts are not independent trades.`;
      const container = get('team-roles');
      const opened = new Set(Array.from(container.querySelectorAll('[data-role]')).filter(node => node.querySelector('details').open).map(node => node.dataset.role));
      container.replaceChildren();
      for (const role of data.roles || []) {
        const card = element('article'); card.className = 'panel team-role'; card.dataset.role = role.id;
        card.append(element('h2',role.name), element('p',role.mission));
        const meta = element('p',`${role.state || 'waiting'} · Every ${Math.round(role.cadence/60)} min · ${role.cached ? 'Unchanged inputs; cached analysis' : 'Latest analysis'}`); meta.className = 'team-meta'; card.append(meta);
        card.append(element('p',role.headline || 'Awaiting first assignment'));
        const times = element('p',`Analyzed ${date(role.analysis_at)} · Checked ${date(role.checked_at)}`); times.className='team-meta'; card.append(times);
        const findings = element('ul'); for (const text of role.findings || []) findings.append(element('li',text)); card.append(findings);
        const details=element('details'); details.open=opened.has(role.id); details.append(element('summary','Evidence and results'),element('pre',JSON.stringify(role.metrics || {},null,2))); card.append(details); container.append(card);
      }
      const feed=get('team-activity');feed.replaceChildren();
      for(const event of data.activity || []) {const item=element('li');item.append(element('time',date(event.at)),element('div',`${event.role.replace(/_/g,' ')} · ${event.event}`),element('small',event.detail));feed.append(item);}
      const table=get('team-experiments');table.replaceChildren();
      for(const experiment of data.experiments || []) {const row=element('tr');for(const value of [experiment.spec.family + (experiment.spec.regime ? ' / '+experiment.spec.regime : ''),date(experiment.registered_at),experiment.new_matured_events,experiment.mean_modeled_net_pct == null ? 'Pending' : experiment.mean_modeled_net_pct.toFixed(3)+'%',experiment.status])row.append(element('td',value));table.append(row);}
      const notes=get('team-notes');notes.replaceChildren();
      for(const note of (data.notes || []).slice(0,15)) {const article=element('article');article.append(element('strong',note.role.replace(/_/g,' ')),element('p',note.payload.headline),element('small',`${date(note.at)} · Input revision ${(note.revision || '').slice(0,12)}`));notes.append(article);}
    } catch (error) {get('team-status').textContent='Team connection unavailable; displayed observations may be stale';}
    finally {clearTimeout(timeout);busy=false;}
  }
  get('team-refresh').addEventListener('click',update);
  get('team-menu').addEventListener('click',() => {const open=get('team-navigation').classList.toggle('team-open');get('team-menu').setAttribute('aria-expanded',String(open));});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)update();});
  update();setInterval(update,5000);
})();
