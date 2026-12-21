(() => {
  const get = id => document.getElementById(id);
  const element = (tag, text) => { const node = document.createElement(tag); if (text != null) node.textContent = String(text); return node; };
  const date = value => value ? new Date(typeof value === 'number' ? value * 1000 : value).toLocaleString() : 'Not observed';
  let busy = false, etag = null, latest = null, lastAnswer = '', group = 'all';
  function answer(question, roleId) {
    const brief = latest && latest.brief;
    const log = get('team-conversation');
    const item = element('article');
    item.append(element('strong', question.slice(0,300)));
    let text = '';
    let evidence = '';
    if (!brief) text = 'The team report is unavailable. Refresh the page and check the live dashboard before relying on earlier observations.';
    else {
      const q = question.toLowerCase();
      const aliases = {bot_observer:['bot','engine','running'], financial_planning:['financial','planning','advisor'], portfolio_risk:['portfolio','exposure','holdings'], execution_quality:['execution','fill','trade record'], catalyst_analyst:['news','catalyst'], security_analyst:['security','ssh','safe'], validator:['validation','validator','evidence'], data_steward:['data','coverage'], qa_tester:['test','qa'], trader_intelligence:['trader','manager','sec filing'], optimizer:['optimiz'], setup_scout:['setup','scout'], market_analyst:['market','breadth'], engineering:['bug','repair','engineering'], research_lead:['lead','priorit'], edge_researcher:['edge','researcher']};
      let selected = roleId;
      if (!selected) for (const [id,words] of Object.entries(aliases)) if(words.some(word=>q.includes(word))){selected=id;break;}
      const role = (brief.roles || []).find(value=>value.id===selected);
      if (/(place|buy|sell|execute|disable|enable|change|apply|fix|restart)\b/.test(q) && !/(explain|why|how|what|need|should|suggest|propos)/.test(q)) {
        text = 'This report guide cannot execute commands, fix production code, place orders or change settings. It can explain a report and the suggested review steps. Ask “What should I do next?” or select a specialist.';
      } else if (selected==='bot_observer' && /bot|engine|running/.test(q)) {
        text = brief.engine_summary + '.\n' + (brief.engine_known ? 'This is the last observation published by the team, not a direct broker connectivity check.\n' : 'Fresh engine visibility needs verification.\n') + (role ? role.why + '\nNext: ' + role.next_step : 'Open the live dashboard for current checks.');
        evidence = role && role.evidence && role.evidence.checked_at;
      } else if (role) {
        text = `${role.name} · ${role.label}\n${role.why}\nNext: ${role.next_step}`;
        const original = (latest.roles || []).find(value=>value.id===role.id);
        if (original && original.findings && original.findings.length) text += '\nReport finding: ' + original.findings.slice(0,2).join(' ');
        evidence = role.evidence && role.evidence.checked_at;
      } else if (/wrong|block|review|attention|next|proceed|do|status|summar|help/.test(q)) {
        text = brief.engine_summary + '.\n' + brief.message_explanation;
        for (const action of (brief.actions || []).slice(0,4)) text += `\n\n${action.title}\n${action.next_step}`;
        if (!(brief.actions || []).length) text += '\nNo open actions are listed in this report. Continue reviewing forward evidence; completed work does not establish a profitable edge.';
      } else {
        text = 'I can explain current reports, blockers and next steps. Try “What’s wrong?”, “Is the bot running?”, “Explain security” or select a specialist. General financial advice, market predictions and open-ended AI conversation are not connected to this guide.';
      }
      if (!brief.fresh) text = 'STALE REPORT — confirm current conditions before acting.\n\n' + text;
    }
    item.append(element('p',text),element('small',`Report guide · Evidence checked ${date(evidence || (brief && brief.as_of))} · No actions applied`));
    log.append(item);
    while (log.children.length > 12) log.children[0].remove();
    log.scrollTop = log.scrollHeight;
    lastAnswer = text;
  }
  function renderRoles(data) {
    const container = get('team-roles');
    const opened = new Set(Array.from(container.querySelectorAll('[data-role]')).filter(node => node.querySelector('details').open).map(node => node.dataset.role));
    container.replaceChildren();
    const views = (data.brief || {}).roles || [];
    for (const role of data.roles || []) {
      const view = views.find(value=>value.id===role.id) || {};
      if (group==='attention' && !['blocked','needs_review','failed'].includes(view.state)) continue;
      if (group!=='all' && group!=='attention' && view.group!==group) continue;
      const card = element('article'); card.className = 'team-role'; card.dataset.role = role.id;
      card.dataset.state = data.current_role===role.id ? 'running' : (view.state || role.status || role.state);
      const initials = element('span',role.name.split(' ').slice(0,2).map(word=>word[0]).join(''));initials.className='role-initials';
      card.append(initials,element('h2',role.name), element('p',role.mission));
      const status=element('span',data.current_role===role.id ? 'Working on an assignment' : (view.label || role.state || 'Waiting'));status.className='team-status';card.append(status);
      card.append(element('p',view.why || role.headline || 'Awaiting first report'));
      const explain=element('button','Ask about this specialist');explain.type='button';explain.className='team-explain';explain.setAttribute('aria-label',`Ask about ${role.name}`);explain.addEventListener('click',()=>{answer(`Explain ${role.name}`,role.id);get('guide-heading').scrollIntoView({behavior:'smooth',block:'start'});get('team-question').focus({preventScroll:true});});card.append(explain);
      const details=element('details');details.open=opened.has(role.id);details.append(element('summary','Findings & evidence'));
      details.append(element('p',`Analyzed ${date(role.analysis_at)} · Checked ${date(role.checked_at)} · Every ${Math.round(role.cadence/60)} min`));
      if(view.next_step)details.append(element('p','Next: '+view.next_step));
      const findings=element('ul');for(const text of role.findings || [])findings.append(element('li',text));details.append(findings,element('pre',JSON.stringify(role.metrics || {},null,2)));card.append(details);container.append(card);
    }
  }
  function renderBrief(data) {
    const brief=data.brief || {};
    get('team-status').textContent=brief.headline || (!data.fresh ? 'Team report unavailable or stale' : 'Research team is scheduled');
    get('team-engine').textContent=brief.engine_summary || 'Engine observation unavailable';
    get('team-core').dataset.health=!brief.fresh ? 'stale' : brief.engine_critical ? 'critical' : (brief.actions || []).length ? 'review' : 'ready';
    const counts=get('team-counts');counts.replaceChildren();
    for(const [key,label] of [['completed','Reports ready'],['blocked','Missing inputs'],['needs_review','Need review'],['failed','Task failures']]){const block=element('div');block.append(element('strong',(brief.counts || {})[key] || 0),element('span',label));counts.append(block);}
    const actions=get('team-actions');actions.replaceChildren();
    for(const action of brief.actions || []){const item=element('li');item.append(element('h3',action.title),element('p',action.why),element('p','Next: '+action.next_step));const button=element('button','Explain this');button.type='button';button.setAttribute('aria-label',`Explain ${action.title}`);button.addEventListener('click',()=>{answer(`Explain ${action.name}`,action.evidence && action.evidence.role);get('guide-heading').scrollIntoView({behavior:'smooth',block:'start'});});item.append(button);actions.append(item);}
    if(!(brief.actions || []).length)actions.append(element('li',brief.fresh ? 'No open actions listed. Continue gathering forward evidence.' : 'Fresh team evidence is unavailable. Check the live dashboard and worker timer.'));
  }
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
      const data = await response.json();latest=data;
      renderBrief(data);
      const gate = data.gate_audit || {}, audit = gate.audit, forward = gate.forward;
      get('gate-audit-status').textContent = audit ? `Frozen audit: ${date(audit.as_of)} · Whole shares only${audit.deployment && audit.deployment.maturity_active ? " · Maturity correction deployed" : ""}` : 'Gate audit not yet available';
      if(audit){const compare=audit.comparisons || {}, original=compare.deployed || {}, complete=compare.completed_fixed_original_boundary || compare.completed_sessions_only || {};get('gate-audit-detail').textContent=`Original snapshot sample: ${original.holdout_mean_pct}% modeled review mean (${original.holdout_events} events). Completed-session sample at original split: ${complete.holdout_mean_pct}% (${complete.holdout_events} events). Snapshot recent-loss screen: ${original.negative_recent_screen_triggers ? 'blocked' : 'cleared'} with original rows; ${complete.negative_recent_screen_triggers ? 'blocked' : 'cleared'} with completed-session rows. These historical diagnostics do not establish the full strategy’s performance.`;
        const candidate=(audit.fractional_examples || [])[0], example=candidate && (candidate.examples || []).find(row=>row.hypothetical_ticket_dollars==='25');get('gate-audit-sizing').textContent=example ? `${candidate.symbol} snapshot reference $${example.reference_price}: whole-share size ${example.whole_share_quantity}. A hypothetical $25 fractional position is about ${Number(example.estimated_fractional_quantity).toFixed(6)} shares, with $${Number(example.estimated_planned_stop_loss_dollars).toFixed(2)} planned stop risk. Fractional bracket readiness: ${audit.deployment && audit.deployment.paper_bracket_rejected ? "paper broker rejected fractional brackets; execution disabled" : "unverified"}; the current order minimum stays $25.` : 'No supported sizing example in this snapshot.';
      }
      get('gate-forward-status').textContent=forward ? `Forward observer checked ${date(forward.at)}${Date.now()/1000-forward.at>180 ? ' · report stale' : ''} · ${forward.publications_observed} publications first observed after registration. ${forward.source_code_matches ? 'Frozen source unchanged' : 'Source changed: new samples withheld'}. ${forward.outcome_status}` : 'Prospective observation has not started yet.';
      const notice = data.notifications || {};
      get('team-message-policy').textContent = notice.policy || 'Notification monitor unavailable';
      get('team-message-summary').textContent = notice.summary || 'No team message available yet';
      const channels = notice.channels || {};
      get('team-message-delivery').textContent = `Last update: ${date(notice.event_at)} · ` + ['ntfy','discord'].map(channel => `${channel}: ${(channels[channel] || {}).status || 'unconfirmed'}`).join(' · ') + (notice.at && Date.now()/1000-notice.at > 300 ? ' · Delivery monitor stale' : '');
      get('team-freshness').textContent = `Last team check ${date(data.last_tick)} · ${data.current_role ? 'Working: '+data.current_role.replace(/_/g,' ') : 'Waiting for scheduled assignments'}`;
      get('team-evidence').textContent = `Completed daily data through ${data.daily_asof || 'unknown'} · Analytical workers · Research only`;
      renderRoles(data);
      const feed=get('team-activity');feed.replaceChildren();
      for(const event of data.activity || []) {const item=element('li');item.append(element('time',date(event.at)),element('div',`${event.role.replace(/_/g,' ')} · ${event.event}`),element('small',event.detail));feed.append(item);}
      const table=get('team-experiments');table.replaceChildren();
      for(const experiment of data.experiments || []) {const row=element('tr');for(const value of [experiment.spec.family + (experiment.spec.regime ? ' / '+experiment.spec.regime : ''),date(experiment.registered_at),experiment.new_matured_events,experiment.mean_modeled_net_pct == null ? 'Pending' : experiment.mean_modeled_net_pct.toFixed(3)+'%',experiment.status])row.append(element('td',value));table.append(row);}
      const notes=get('team-notes');notes.replaceChildren();
      for(const note of (data.notes || []).slice(0,15)) {const article=element('article');article.append(element('strong',note.role.replace(/_/g,' ')),element('p',note.payload.headline),element('small',`${date(note.at)} · Input revision ${(note.revision || '').slice(0,12)}`));notes.append(article);}
    } catch (error) {etag=null;get('team-status').textContent='Connection unavailable · displayed observations may be stale';get('team-core').dataset.health='stale';if(latest && latest.brief){latest.brief.fresh=false;latest.brief.engine_known=false;latest.brief.engine_summary='Engine observation unavailable: page connection failed';}}
    finally {clearTimeout(timeout);busy=false;}
  }
  get('team-question-form').addEventListener('submit',event=>{event.preventDefault();const input=get('team-question');const question=input.value.trim();if(question){answer(question.slice(0,300));input.value='';}});
  for(const button of document.querySelectorAll('[data-question]'))button.addEventListener('click',()=>answer(button.dataset.question));
  get('team-filter').addEventListener('change',event=>{group=event.target.value;if(latest)renderRoles(latest);});
  if(typeof window!=='undefined' && 'speechSynthesis' in window){get('team-read').hidden=false;get('team-read').addEventListener('click',()=>{if(!lastAnswer)return;window.speechSynthesis.cancel();window.speechSynthesis.speak(new SpeechSynthesisUtterance(lastAnswer));});}
  get('team-refresh').addEventListener('click',update);
  get('team-menu').addEventListener('click',() => {const open=get('team-navigation').classList.toggle('team-open');get('team-menu').setAttribute('aria-expanded',String(open));});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)update();});
  update();setInterval(update,5000);
})();
