(() => {
  'use strict';
  const config = JSON.parse(document.getElementById('command-config').textContent);
  const byId = id => document.getElementById(id);
  const profile = () => innerWidth >= 1200 ? 'desktop' : innerWidth >= 768 ? 'tablet' : 'phone';
  let preferences = config.preferences, state = null, timer = null, busy = false, period = '1D', actionPreview = null;
  let edited = null, lastHardwarePoll = 0;
  const selected = {positions: new Set(), orders: new Set()};
  const filters = {};
  const activityHosts = new Map();
  let liveActivity=null, activityBusy=false, activityPaused=false, activityError=null;
  const money = value => value !== null && value !== undefined && Number.isFinite(Number(value)) ? Number(value).toLocaleString(undefined, {style:'currency', currency:'USD', maximumFractionDigits:2}) : 'Unavailable';
  const number = (value, suffix='') => value !== null && value !== undefined && Number.isFinite(Number(value)) ? Number(value).toLocaleString(undefined, {maximumFractionDigits:1}) + suffix : 'Unavailable';
  const stamp = value => { const date = new Date(typeof value === 'number' ? value * 1000 : value); return value && Number.isFinite(date.getTime()) ? date.toLocaleString() : 'Unavailable'; };
  const text = value => value === null || value === undefined || value === '' ? 'Unavailable' : String(value);
  const el = (tag, content, className) => { const node = document.createElement(tag); if (content !== undefined) node.textContent = text(content); if (className) node.className = className; return node; };
  const note = message => { byId('page-notice').hidden = false; byId('page-notice').textContent = message; };
  const link = (label, path) => { const node = el('a', label); node.href = path; return node; };
  const button = (label, callback, disabled=false, danger=false) => { const node = el('button', label, 'button ' + (danger ? 'danger' : 'secondary')); node.type='button'; node.disabled=disabled; node.addEventListener('click', callback); return node; };
  const empty = (parent, label) => parent.append(el('p', label, 'empty'));
  const rows = (parent, values) => { const list = el('div', undefined, 'row-list'); for (const [label, value] of values) { const row=el('div', undefined, 'row-item'); row.append(el('span', label), el('strong', value)); list.append(row); } parent.append(list); };
  const metrics = (parent, values) => { const grid=el('div', undefined, 'metric-grid'); for (const [label, value, caption] of values) { const item=el('div'); item.append(el('span', label, 'metric-label'), el('strong', value, 'metric-value')); if(caption) item.append(el('span', caption, 'metric-note')); grid.append(item); } parent.append(grid); };

  async function api(path, options={}) {
    const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(), 20000);
    try {
      const response = await fetch(path, {...options, cache:'no-store', credentials:'same-origin', signal:controller.signal,
        headers:{'Content-Type':'application/json', 'X-CSRF-Token':config.csrf, ...(options.headers || {})}});
      if (!response.ok) { const payload=await response.json().catch(()=>({})); throw new Error(payload.error || 'Request failed. Refresh or sign in again.'); }
      return await response.json();
    } finally { clearTimeout(timeout); }
  }
  const currentLayout = () => preferences.settings.layouts[preferences.settings.active][profile()];
  function applyLayout() {
    document.body.classList.toggle('compact',currentLayout().density==='compact');
    if(window.PonderWorkspace?.apply({preferences,config,
      save:value=>api(config.base+'api/layouts',{method:'PUT',body:JSON.stringify(value)}),
      accept:value=>{preferences=value;}}))return;
    const layout=currentLayout(), page=layout.pages[config.section], grid=byId('panel-grid');
    document.body.classList.toggle('compact',layout.density==='compact');
    for(const id of page.order){const panel=grid.querySelector(`[data-panel="${id}"]`); if(panel){panel.hidden=page.hidden.includes(id);grid.append(panel);}}
  }
  function table(parent, id, columns, values, choice=null) {
    if(!values.length){empty(parent, 'No records available for this observation.');return;}
    const input=el('input', undefined, 'table-filter'); input.type='search';input.placeholder='Filter records';input.setAttribute('aria-label','Filter '+config.panels[id]);input.value=filters[id]||'';
    const wrap=el('div',undefined,'table-wrap'), element=el('table'), head=el('thead'), heading=el('tr'), body=el('tbody');
    if(choice)heading.append(el('th','Select'));
    columns.forEach(column=>heading.append(el('th',column[0])));head.append(heading);element.append(head,body);wrap.append(element);parent.append(input,wrap);
    const render=()=>{body.replaceChildren();const visible=values.filter(row=>JSON.stringify(row).toLowerCase().includes(input.value.toLowerCase()));
      for(const value of visible){const row=el('tr');if(choice){const cell=el('td'),check=el('input');check.type='checkbox';check.className='table-choice';check.setAttribute('aria-label','Select '+text(value.symbol||value.id));check.checked=selected[choice].has(String(value.id||value.symbol));check.addEventListener('change',()=>{const key=String(value.id||value.symbol);check.checked?selected[choice].add(key):selected[choice].delete(key);});cell.append(check);row.append(cell);}for(const [, getter]of columns)row.append(el('td',getter(value)));body.append(row);}
      if(!visible.length){const row=el('tr'),cell=el('td','No matching records.');cell.colSpan=columns.length+(choice?1:0);row.append(cell);body.append(row);}};
    input.addEventListener('input',()=>{filters[id]=input.value;render();});render();
  }
  function chart(parent, workspace) {
    const toolbar=el('div',undefined,'chart-toolbar'),segments=el('div',undefined,'segments');
    for(const [value,label]of [['1D','1D'],['1W','1W'],['1M','1M'],['1A','1Y']]){const item=button(label,()=>{period=value;refresh();});item.setAttribute('aria-pressed',String(period===value));segments.append(item);}toolbar.append(segments,el('span',period==='1D'?'USD · 5-minute broker history':'USD · daily broker history','field-note'));parent.append(toolbar);
    const account=workspace.account||{},market=workspace.market_open===true?'Open':workspace.market_open===false?'Closed':'Unknown';
    parent.append(el('p',(workspace.connected?'Latest account valuation: ':'Last-known account valuation: ')+money(account.equity)+' · observed '+stamp(workspace.observed_at),'field-note'));
    parent.append(el('p','Market: '+market+' · auto-refresh every '+number(currentLayout().interval/1000)+' seconds while this page is visible. History is sampled, not a tick-by-tick stream.','field-note'));
    const history=workspace.history||[], points=history.filter(row=>row.equity!==null&&Number.isFinite(Number(row.equity))&&Number.isFinite(Date.parse(row.date)));
    if(points.length<2){empty(parent,'Equity history unavailable or insufficient for this period.');return;}
    const namespace='http://www.w3.org/2000/svg',svg=document.createElementNS(namespace,'svg');svg.setAttribute('viewBox','0 0 700 200');svg.setAttribute('role','img');svg.setAttribute('aria-label','Paper account equity in USD over time');svg.classList.add('chart');
    const times=points.map(row=>Date.parse(row.date)), values=points.map(row=>Number(row.equity)), minimum=Math.min(...values),maximum=Math.max(...values),span=maximum-minimum||1;
    for(const y of [20,95,170]){const line=document.createElementNS(namespace,'line');for(const [key,value]of Object.entries({x1:0,y1:y,x2:700,y2:y}))line.setAttribute(key,value);svg.append(line);}
    const path=document.createElementNS(namespace,'path');let previous=null;const commands=[];
    const gapLimit=period==='1D'?300000:432000000;
    for(const row of history){const at=Date.parse(row.date),value=Number(row.equity);if(row.equity===null||!Number.isFinite(at)||!Number.isFinite(value)){previous=null;continue;}const x=(at-times[0])/(times[times.length-1]-times[0]||1)*700,y=170-(value-minimum)/span*150;commands.push(`${previous===null||at-previous>gapLimit?'M':'L'}${x.toFixed(2)},${y.toFixed(2)}`);previous=at;}path.setAttribute('d',commands.join(' '));svg.append(path);parent.append(svg);
    const axisLabel=value=>period==='1D'?new Date(value).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'}):new Date(value).toLocaleDateString(undefined,{timeZone:'UTC'});
    const caption=el('div',undefined,'chart-caption');caption.append(el('span',axisLabel(times[0])),el('span',money(minimum)+' – '+money(maximum)),el('span',axisLabel(times[times.length-1])));parent.append(caption);
    parent.append(el('p','Last chart observation: '+stamp(history.filter(row=>row.equity!==null&&Number.isFinite(Number(row.equity))).at(-1)?.date)+'. '+(period==='1D'?'Five-minute regular-session history; latest account valuation above is separate and can differ after hours.':'Daily history can remain flat even when today\'s intraday account value changes. Select 1D for intraday movement.'),'field-note'));
    if(minimum===maximum)parent.append(el('p','The broker returned unchanged values for this period; the flat line is not simulated movement.','field-note'));
    parent.append(el('p',workspace.history_note||'Valuations may include cash flows. Gaps are preserved.','field-note'));
  }
  function renderProfitScorecard(parent, report={}) {
    parent.append(el('h3','Paper trading · profit & loss'));
    parent.append(el('p','HISTORICAL REPORT ONLY · not today’s P/L or a live win/loss tally','warn'));
    rows(parent,[['First included fill',stamp(report.first_fill)],['Last included fill',stamp(report.last_fill)]]);
    metrics(parent,[['Realized net P/L',money(report.net_realized_pnl),'Stored gross P/L plus signed recorded fees'],['Gross realized P/L',money(report.gross_realized_pnl),'Before recorded fees'],['Recorded fees',money(report.recorded_fees_signed),'Signed broker fee entries'],['Closed trades',number(report.closed_trades),'Historical reconciliation count']]);
    rows(parent,[['Wins / losses / break-even','Unavailable · verified closed-trade ledger required'],['Win rate','Unavailable'],['Biggest completed win','Unavailable · no verified trade-level ranking'],['Biggest completed loss','Unavailable · no verified trade-level ranking'],['Cash reconciliation residual',money(report.cash_reconciliation_difference)]]);
    parent.append(el('p','Coverage ends at the last included fill above; newer trades are not included. Account equity, deposits, withdrawals and open-position gains are separate. Aggregate fees cannot identify individual net winning trades. Rankings stay unavailable until a reviewed closed-trade ledger is connected; simulated research results never count as paper trades.','field-note'));
  }
  async function paperAction(action, targets=[]) {
    try{actionPreview=await api(config.base+'api/paper/preview',{method:'POST',body:JSON.stringify({action,targets})});byId('action-summary').textContent=action.replaceAll('_',' ').toUpperCase()+' · preview expires in 30 seconds';byId('action-targets').textContent=actionPreview.targets.length?JSON.stringify(actionPreview.targets,null,2):'No positions or orders are changed by this action.';byId('action-notice').textContent=actionPreview.notice;byId('action-confirmation').value='';byId('action-confirmation').placeholder=action==='close_all'?'Type CLOSE PAPER':'Type CONFIRM';byId('action-status').textContent='';byId('action-dialog').showModal();}catch(error){note(error.message);}
  }
  async function computeAction(action) {try{const result=await api(config.base+'api/compute',{method:'POST',body:JSON.stringify({action})});note('Research request queued: '+result.id+'. Awaiting desktop acknowledgement.');}catch(error){note(error.message);}}
  function renderDiagnostics(parent,monitor) {
    parent.append(el('h3','Memory & security watch'));
    const data=monitor.sample?.diagnostics,now=Date.now()/1000;
    if(!data){parent.append(el('p','Waiting for desktop diagnostics. No security clearance is implied.','field-note'));return;}
    const fresh=monitor.online&&now-data.sampled_at>=0&&now-data.sampled_at<120;
    parent.append(el('p',(fresh?'Current desktop observation':'STALE · last reported observation')+' · '+stamp(data.sampled_at),fresh?'field-note':'warn'));
    const labels={warming_up:'Collecting baseline · 30 minutes required',growth_warning:'Sustained growth warning · investigate, not a confirmed leak',no_sustained_growth_observed:'No sustained growth observed · not a leak clearance'};
    rows(parent,[['Memory trend',labels[data.trend]||'Unknown'],['Ponder private commit',number(data.private_mib,' MiB')],['Ponder resident RAM',number(data.resident_mib,' MiB')],['Ponder handles',number(data.handles)],['Same-process observation',number(data.elapsed_minutes,' minutes')],['C: free / D: free',number(data.c_free_gib,' GiB')+' / '+number(data.d_free_gib,' GiB')]]);
    const points=data.history||[];
    if(points.length>1){
      const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');
      const values=points.map(point=>point[1]),low=Math.min(...values),high=Math.max(...values),range=Math.max(high-low,16),duration=Math.max(points.at(-1)[0]-points[0][0],1);
      svg.setAttribute('viewBox','0 0 600 120');svg.setAttribute('role','img');svg.setAttribute('aria-label','Ponder private committed memory history in MiB');svg.style.width='100%';svg.style.height='120px';
      path.setAttribute('d',points.map((point,index)=>(index?'L':'M')+(10+(point[0]-points[0][0])/duration*580).toFixed(2)+','+(105-(point[1]-low)/range*90).toFixed(2)).join(' '));path.setAttribute('fill','none');path.setAttribute('stroke','#8db8d4');path.setAttribute('stroke-width','2');svg.append(path);parent.append(svg,el('p','Private commit · '+number(low)+'–'+number(high)+' MiB · '+stamp(points[0][0])+' to '+stamp(points.at(-1)[0]),'field-note'));
    }
    if(data.c_free_gib!==null&&data.c_free_gib<5)parent.append(el('p','C: storage warning. Research data on D: does not remove Windows\' need for free system-drive space.','warn'));
    const security=data.security,currentSecurity=fresh&&security&&now-security.checked_at>=0&&now-security.checked_at<1200;
    if(!security)parent.append(el('p','Security checks unavailable. Do not interpret unknown as safe.','warn'));
    else {
      parent.append(el('h4',currentSecurity?'Desktop protection checks':'STALE · desktop protection checks'));
      rows(parent,[['Antivirus enabled',security.antivirus?'Reported enabled':'Reported disabled'],['Real-time protection',security.realtime?'Reported enabled':'Reported disabled'],['Tamper protection',security.tamper?'Reported enabled':'Reported disabled'],['All firewall profiles',security.firewall?'Reported enabled':'Needs investigation'],['Protection checked',stamp(security.checked_at)],['Last observed scan event',({1000:'Started',1001:'Completed',1002:'Stopped'})[security.last_scan_event]||'Unknown'],['Scan event time',stamp(security.last_scan_at)]]);
      if(!currentSecurity||!security.antivirus||!security.realtime||!security.tamper||!security.firewall)parent.append(el('p','Protection needs review: a check is stale, disabled or unavailable.','warn'));
    }
    parent.append(el('p','Memory sampled once a minute; protection checks every 15 minutes. Process changes restart the baseline. Growth is a heuristic, not proof of a leak; a flat idle history cannot clear load-dependent leaks. Desktop-reported checks do not detect every intrusion or certify malware-free status. No keys, command lines or personal file paths are sent.','field-note'));
  }
  function renderSessionControls(parent,monitor) {
    parent.append(el('h3','Large testing'));
    parent.append(el('p','Historical-proxy GPU studies only. Results require review; no orders or automatic bot changes.','field-note'));
    const session=monitor.sample?.session,job=monitor.sample?.gpu_job||{};
    const hardware=monitor.sample?.hardware||{},availableRam=typeof hardware.ram_total_mb==='number'&&Number.isFinite(hardware.ram_total_mb)&&typeof hardware.ram_used_mb==='number'&&Number.isFinite(hardware.ram_used_mb)&&hardware.ram_total_mb>0&&hardware.ram_used_mb>=0&&hardware.ram_used_mb<=hardware.ram_total_mb?hardware.ram_total_mb-hardware.ram_used_mb:null;
    const temperature=monitor.sample?.gpus?.[0]?.temperature_c,active=['running','paused'].includes(session?.state);
    const blocked=!monitor.online?'Desktop monitor is offline. Open Ponder on the desktop and keep it awake.':!session?'Desktop session agent is unavailable.':!session.dataset_ready?'A reviewed historical dataset is required.':!job.cuda_available?'CUDA is not currently available.':job.enabled?'Stop the legacy GPU queue before starting a testing session.':active?'A session is already active. Pause/resume it, or stop it before starting another.':availableRam===null?'A current RAM reading is required.':availableRam<4096?'Memory hold: at least 4 GiB available RAM is required before starting.':typeof temperature!=='number'||!Number.isFinite(temperature)?'A current GPU temperature reading is required.':temperature>65?'GPU must cool to 65°C or below before starting.':null;
    const actions=el('div',undefined,'action-row');
    const large=button('Start large test · 12 studies',()=>{if(confirm('Start Intensive: up to 12 historical-proxy GPU studies within two hours? Pauses and safety budgets may mean fewer finish. All thermal, cooldown and hourly limits remain active. No trading changes.'))computeAction('session_intensive');},Boolean(blocked));
    large.classList.remove('secondary');large.dataset.researchAction='session_intensive';
    const balanced=button('Start Balanced · 5 studies',()=>computeAction('session_balanced'),Boolean(blocked));balanced.dataset.researchAction='session_balanced';
    actions.append(large,balanced);
    for(const [action,label,enabled]of [['session_pause','Pause session',active],['session_resume','Resume session',session?.state==='paused'],['session_stop','Stop session',active]])actions.append(button(label,()=>computeAction(action),!monitor.online||!enabled,action==='session_stop'));
    parent.append(actions,el('p',blocked||'Ready to request a new session. Desktop safety checks may hold it while the GPU is busy, cooling or within a resource budget.','field-note'));
    if(availableRam!==null&&availableRam<4096)parent.append(el('p','Last reported available RAM: '+number(availableRam/1024,' GiB')+'. Close unused memory-heavy apps before a test. The desktop blocks new GPU jobs below 4 GiB RAM or commit headroom, and stops its own GPU child below 2 GiB or if memory readings fail. This is not a hard system-RAM quota.','warn'));
    if(session){
      rows(parent,[['Session state',session.state],['Preset',session.preset||'Not started'],['Studies completed',number(session.completed)+' / '+number(session.total)],['Status',session.reason],['Session expires',stamp(session.expires_at)],['Dataset',session.dataset_ready?'Reviewed historical proxy available':'Reviewed dataset required']]);
      if(session.state==='stopped'&&session.completed<session.total)parent.append(el('p','Previous session ended at '+session.completed+'/'+session.total+'. Completed results remain; the remaining studies did not finish. Start a new session above.','field-note'));
    }
    const details=el('details');details.append(el('summary','Limits, game protection and artifact cleanup'));
    details.append(el('p','Balanced: 30-minute maximum, two CPU threads, 25% PyTorch allocator budget. Large test (Intensive): two-hour maximum, four threads, 50% allocator budget. Shared guard: 75°C stop, at-or-below 65°C restart eligibility, two-minute cooldown, six GPU starts/hour and 60 seconds/job. Guard waits are intentional. Results remain research-only, not trading instructions.','field-note'));
    details.append(el('p','Game-aware GPU protection yields to common games, other busy GPU activity and fullscreen applications. Activity-paused sessions may resume after two quiet minutes, a cool GPU and safety checks, within the original deadline. Manual Pause/Stop, restart, network/sensor faults and overheating require explicit resume. Detection is conservative, not exhaustive; your games are never closed.','field-note'));
    details.append(el('p','After seven days, completed/stopped weak scenarios receive identity, completeness, parity and metric checks. Verified compressed inputs/logs replace bulky originals; results, notes and loss summaries remain. Invalid evidence is retained for investigation.','field-note'));
    parent.append(details,el('h3','CPU research and legacy GPU queue'));
  }
  function commandRows(parent) {
    const controls=state.paper_controls;
    table(parent,'commands',[['Action',row=>row.action],['State',row=>row.status],['Requested',row=>stamp(row.created)],['Detail',row=>row.detail||'—']],controls.commands||[]);
    const worker=state.worker.command, monitor=state.monitor.command;
    rows(parent,[['Latest CPU request',worker?worker.action+' · '+(worker.ack||'pending / expired'):'None'],['Latest GPU request',monitor?monitor.action+' · '+(monitor.ack||'pending / expired'):'None']]);
  }
  function paintActivity(id, host){
    host.replaceChildren();
    if(activityPaused)host.append(el('p','Display updates paused. The bot and research jobs continue independently.','warn'));
    if(activityError)host.append(el('p','Update unavailable. Displayed observations are last known.','warn'));
    if(!liveActivity){empty(host,'Waiting for the read-only activity feed.');return;}
    if(id==='decisions'){
      const bot=liveActivity.bot;
      rows(host,[['Observed bot state',bot.state],['Bot explanation',bot.reason],['Bot observation',stamp(bot.observed_at)],['Bot freshness',bot.freshness],['Dashboard collected',stamp(liveActivity.collected_at)]]);
      if(bot.error)host.append(el('p',bot.error,'warn'));
      host.append(el('h3','Recent observed events'));
      if(liveActivity.events_error)host.append(el('p',liveActivity.events_error,'warn'));
      if(!liveActivity.events.length)empty(host,'No matching bot events available; this is not proof of inactivity.');
      else{const list=el('div',undefined,'row-list');for(const event of [...liveActivity.events].reverse().slice(0,12)){const row=el('div',undefined,'row-item');row.append(el('span',stamp(event.observed_at)),el('strong',event.code+' · '+event.detail));list.append(row);}host.append(list);}
      host.append(el('h3','Scanner watchlist · not confirmed bot evaluations'));
      const scanner=liveActivity.scanner;
      host.append(el('p','Source: '+scanner.freshness+' · observed '+stamp(scanner.observed_at)+' · file modified '+stamp(scanner.file_modified_at),'field-note'));
      if(scanner.error)host.append(el('p',scanner.error,'warn'));
      if(scanner.candidates.length)rows(host,scanner.candidates.map(row=>[row.symbol,row.score===null?'Score unavailable':'Scanner score '+number(row.score)]));
      else empty(host,'Scanner candidates unavailable for this observation.');
      host.append(el('p','This is recorded program activity, not AI thoughts. Five-second display refresh does not make the bot trade faster. Watchlist ranks are not orders.','field-note'));
    }else{
      const shadow=liveActivity.shadow;
      host.append(el('p',shadow.assessment,'subtle'));
      if((shadow.audit_findings||[]).length){host.append(el('h3','Static audit findings'));for(const finding of shadow.audit_findings)host.append(el('p',finding.source+' · '+finding.finding,finding.source_matches_audit?'warn':'subtle'));}
      rows(host,[['Evidence report collected',stamp(shadow.collected_at)],['Reported learning confidence',shadow.confidence_label],['Validated trade outcomes',shadow.validated_trade_outcomes===null?'Not established by this collector':String(shadow.validated_trade_outcomes)],['Reported automatic setup changes',shadow.declared_auto_apply===true?'Allowed in report — review required':shadow.declared_auto_apply===false?'Disabled in report':'Unknown']]);
      for(const source of shadow.sources)rows(host,[[source.name,source.freshness+' · '+stamp(source.observed_at)+' · '+source.cadence]]);
      for(const summary of shadow.tables){host.append(el('h3',summary.source));if(summary.error)host.append(el('p',summary.error,'warn'));else{rows(host,[['Rows inspected',number(summary.rows_sampled)],['Pending older than seven calendar days',number(summary.pending_older_than_7_calendar_days)],...Object.entries(summary.counts).map(([status,count])=>[status,number(count)])]);if(summary.sample_limit_reached)host.append(el('p','Inspection capped at 50,000 rows; these are sampled counts.','warn'));}}
      host.append(el('p','Reports and pending observations are not validated trades. Recomputing a report is not proof of new learning. Learning schedules and trading rules are unchanged.','field-note'));
    }
  }
  function mountActivity(id,parent){
    const heading=el('div',undefined,'action-row'),toggle=button(activityPaused?'Resume display updates':'Pause display updates',()=>{activityPaused=!activityPaused;toggle.textContent=activityPaused?'Resume display updates':'Pause display updates';toggle.setAttribute('aria-pressed',String(activityPaused));for(const [key,host]of activityHosts)paintActivity(key,host);if(!activityPaused)refreshActivity();});
    toggle.setAttribute('aria-pressed',String(activityPaused));
    heading.append(el('h3',id==='decisions'?'Bot activity · 5-second display':'Shadow learning evidence'),toggle);
    const host=el('div');parent.append(heading,host);activityHosts.set(id,host);paintActivity(id,host);
  }
  async function refreshActivity(){
    if(document.hidden||activityPaused||activityBusy||!['overview','paper','research'].includes(config.section))return;
    activityBusy=true;
    try{const result=await api(config.base+'api/activity');if(document.hidden||activityPaused)return;liveActivity=result;activityError=null;for(const [id,host]of activityHosts)paintActivity(id,host);}
    catch(error){activityError=true;for(const [id,host]of activityHosts)paintActivity(id,host);}
    finally{activityBusy=false;}
  }
  function renderPanel(id, parent) {
    if(id==='equity'&&window.PonderCharts?.equity(parent,state.workspace,period,value=>{period=value;refresh();}))return;
    if(id==='account'&&config.section==='overview'&&window.PonderCharts?.portfolio(parent,state.workspace,period,value=>{period=value;refresh();},target=>renderProfitScorecard(target,state.performance||{})))return;
    window.PonderCharts?.disposeAnalytics(parent);
    parent.replaceChildren();const workspace=state.workspace,account=workspace.account||{},controls=state.paper_controls,worker=state.worker,monitor=state.monitor,sample=monitor.sample||{},gpu=(sample.gpus||[])[0]||{},hardware=sample.hardware||{},job=sample.gpu_job||{};
    if(id==='sensors')renderDiagnostics(parent,monitor);
    if(id==='compute_controls')renderSessionControls(parent,monitor);
    if(id==='account'){metrics(parent,[['Paper equity',money(account.equity),'Observed '+stamp(workspace.observed_at)],['Cash',money(account.cash),'Available account cash'],['Buying power',money(account.buying_power),'May include margin'],['Open positions',workspace.positions_known?String(workspace.positions.length):'Unavailable','Current holdings']]);if(!workspace.connected)parent.append(el('p',workspace.error||'Current broker connection unavailable. Displayed values may be archived or missing.','warn'));if(config.section==='overview'){const disclosure=el('details',undefined,'historical-fold');disclosure.append(el('summary','Historical reconciliation · separate from current account value'));renderProfitScorecard(disclosure,state.performance||{});parent.append(disclosure);}}
    else if(id==='equity')chart(parent,workspace);
    else if(id==='performance')renderProfitScorecard(parent,state.performance||{});
    else if(id==='operations'){rows(parent,[['Paper executor',controls.online?(controls.paused?'Entries paused':'Entries enabled'):'Awaiting executor rollout'],['Research supervisor',worker.online?'Connected':'Offline / expired'],['Desktop sensors',monitor.online?'Connected':'Offline / expired'],['GPU job',monitor.online?job.state||'Unknown':job.state?'Last reported: '+job.state:'Unknown']]);parent.append(link('Open Compute →',config.base+'compute'));}
    else if(id==='alerts'){
      const notifications=state.notifications||{},items=notifications.items||[];
      parent.append(el('p','Market alerts · '+text(notifications.status||'unavailable')+' · observed '+stamp(notifications.observed_at),'field-note'));
      if(notifications.error)parent.append(el('p',notifications.error,'warn'));
      if(items.length){const list=el('div',undefined,'row-list');for(const item of items){const row=el('div',undefined,'row-item'),detail=el('div');detail.append(el('strong',item.title),el('p',item.message,'subtle'));row.append(detail,el('span',item.level==='critical'?'CRITICAL':item.level==='warning'?'WARNING':'INFO',item.level==='critical'?'bad':item.level==='warning'?'warn':'subtle'));list.append(row);}parent.append(list);}
      else empty(parent,notifications.status==='fresh'?'No generated market alerts in this observation.':'No verified current market alerts available.');
      const messages=[];if(!workspace.connected)messages.push('Account connection unavailable.');if(state.bot&&state.bot.freshness!=='fresh')messages.push('Bot heartbeat: '+state.bot.freshness+'.');if(!controls.online)messages.push('Paper controls await the separate executor rollout.');for(const source of state.research_sources)if(['stale','overdue','unavailable','future-dated','unknown timezone'].includes(source.status))messages.push(source.name+': '+source.status+'.');if(controls.commands.some(row=>['failed','partially_completed'].includes(row.status)))messages.push('A paper action requires reconciliation and review.');if(messages.length){parent.append(el('h3','Operations'));const list=el('ul');messages.slice(0,6).forEach(message=>list.append(el('li',message)));parent.append(list);}
      const delivery=notifications.delivery||{},labels={server_accepted:'Accepted by notification server',rejected:'Rejected by notification server',unconfirmed:'Acceptance unconfirmed; not retried',not_configured:'Not configured',not_observed:'No checked attempt recorded'};
      rows(parent,[['External push',labels[delivery.status]||'No checked attempt recorded'],['Last push attempt',stamp(delivery.attempted_at)]]);
      parent.append(el('p','Push acceptance does not confirm delivery to your phone. Market alerts here are not automatically forwarded externally.','field-note'));
    }
    else if(id==='decisions'){const bot=state.bot||{};rows(parent,[['Bot cycle',bot.freshness==='fresh'?'Current · '+bot.state:'Heartbeat '+(bot.freshness||'unavailable')],['Current reason',bot.reason||'Unavailable'],['Bot heartbeat',stamp(bot.observed_at)],['Last filter evaluated',state.decision.selected],['Historical filter reason',state.decision.reason],['Filter evaluation time',stamp(state.decision.observed_at)],['Filter evaluation freshness',state.decision.freshness],['Currently reported eligible symbols',(state.decision.symbols||[]).join(', ')||'None reported'],['Research regime',state.market.condition]]);parent.append(el('p','A waiting bot can be healthy. Historical filter evaluations are not current entry instructions; the existing SPY, data-freshness and risk gates remain in force.','field-note'));}
    else if(id==='activity')table(parent,id,[['Symbol',row=>row.symbol],['Side',row=>row.side],['Status',row=>row.status],['Filled qty',row=>text(row.filled_qty)],['Fill price',row=>money(row.filled_avg_price)],['Time',row=>stamp(row.filled_at||row.submitted_at)]],workspace.orders||[]);
    else if(id==='positions'){const actions=el('div',undefined,'action-row');actions.append(button('Close selected paper positions',()=>paperAction('close',[...selected.positions]),!controls.online||workspace.market_open!==true,true));parent.append(actions);if(!workspace.positions_known)empty(parent,'Positions could not be verified.');else table(parent,id,[['Symbol',row=>row.symbol],['Quantity',row=>text(row.qty)],['Market value',row=>money(row.market_value)],['Unrealized P&L',row=>money(row.unrealized_pl)]],workspace.positions||[],'positions');}
    else if(id==='orders'){parent.append(el('p',state.open_orders.error||'Open paper orders · observed '+stamp(state.open_orders.observed_at),state.open_orders.error?'warn':'field-note'));const actions=el('div',undefined,'action-row');actions.append(button('Cancel selected orders',()=>paperAction('cancel',[...selected.orders]),!controls.online||Boolean(state.open_orders.error),true));parent.append(actions);table(parent,id,[['Symbol',row=>row.symbol],['Side',row=>row.side],['Status',row=>row.status],['Quantity',row=>text(row.qty)],['Filled',row=>text(row.filled_qty)],['Submitted',row=>stamp(row.submitted_at)]],state.open_orders.items||[],'orders');}
    else if(id==='controls'){rows(parent,[['Executor',controls.online?'Connected':'Not connected'],['New entries',controls.online?(controls.paused?'Paused':'Enabled'):'Unknown'],['Regular market session',workspace.market_open===true?'Open':workspace.market_open===false?'Closed':'Unknown'],['Last executor contact',stamp(controls.heartbeat)]]);const actions=el('div',undefined,'action-row');actions.append(button('Pause entries',()=>paperAction('pause'),!controls.online),button('Resume entries',()=>paperAction('resume'),!controls.online),button('Cancel all paper orders',()=>paperAction('cancel_all'),!controls.online,true),button('Close all paper positions',()=>paperAction('close_all'),!controls.online||workspace.market_open!==true,true));parent.append(actions,el('p','Pause keeps existing position management active. Cancelling or closing keeps entries paused.','field-note'));}
    else if(id==='commands')commandRows(parent);
    else if(id==='research_summary'){const scheduled=state.research_sources.filter(row=>!['baseline','optional'].includes(row.kind));metrics(parent,[['Awaiting review',number(state.research.review_count),'Desktop reported count'],['Reported studies',String(state.research.studies.length),'Up to 30 recent summaries'],['Dated notes',String(state.research.notes.length),'Available notebook entries'],['Sources on schedule',String(scheduled.filter(row=>['fresh','current report'].includes(row.status)).length)+' / '+scheduled.length,'Live feeds and scheduled reports use separate age limits']]);parent.append(el('p','Study outputs require review. Proxy results and synthetic tests do not establish tradable returns.','field-note'));}
    else if(id==='studies')table(parent,id,[['Symbol',row=>row.symbol],['Evidence',row=>row.kind],['Status',row=>row.status],['Net P&L',row=>money(row.net_pnl)],['Closed trades',row=>number(row.closed_trades)]],state.research.studies);
    else if(id==='learning')table(parent,id,[['Date',row=>stamp(row.recorded_at)],['Category',row=>row.category],['Evidence / note',row=>row.evidence]],state.research.notes);
    else if(id==='research_sources'||id==='sources'){const values=id==='sources'?[...(workspace.sources||[]),...state.research_sources]:state.research_sources;table(parent,id,[['Source',row=>row.name],['Observation',row=>stamp(row.observed_at||row.timestamp)],['State',row=>row.status],['Update policy',row=>row.cadence||'Current broker observation']],values);}
    else if(id==='services')table(parent,id,[['Service',row=>row.name],['State',row=>row.error?'Last known: '+row.state:row.state],['Start',row=>row.started_at||'Unavailable'],['Restarts',row=>text(row.restart_count)],['Collected',row=>stamp(row.collected_at)]],state.services);
    else if(id==='compute_status'){rows(parent,[['Research supervisor',worker.online?'Connected':'Offline / expired'],['Supervisor last contact',stamp(worker.seen)],['Hardware monitor',monitor.online?'Connected':'Offline / expired'],['Hardware last contact',stamp(monitor.seen)],['Previous RTX 3070 CUDA test','Passed, as reported from desktop'],['Current CUDA availability',monitor.online?(job.cuda_available?'Available':'Unavailable'):'Unknown'],['GPU job',monitor.online?job.state||'Unknown':'Current activity unknown']]);parent.append(link('Download desktop monitor + GPU research ↗','/research/pc/monitor-upgrade.zip'));}
    else if(id==='sensors'){if(!monitor.online)parent.append(el('p','Monitor offline. Values below, if present, are last reported.','warn'));metrics(parent,[['GPU temperature',number(gpu.temperature_c,' °C'),gpu.name||'GPU sensor unavailable'],['GPU utilization',number(gpu.utilization_pct,'%'),'Sampled device load'],['GPU power',number(gpu.power_w,' W'),'Limit '+number(gpu.power_limit_w,' W')],['GPU memory',number(gpu.memory_used_mb,' MB'),'Total '+number(gpu.memory_total_mb,' MB')]]);rows(parent,[['CPU load',number(hardware.cpu_percent,'%')],['RAM used / total',number(hardware.ram_used_mb,' MB')+' / '+number(hardware.ram_total_mb,' MB')],['CPU temperature',number(hardware.cpu_temp_c,' °C')],['Fan',number(gpu.fan_pct,'%')],['Power effort',typeof gpu.power_w==='number'&&gpu.power_limit_w>0?number(gpu.power_w/gpu.power_limit_w*100,'% of power limit'):'Unavailable'],['Sample time',stamp(sample.sampled_at)]]);if(sample.errors?.length)parent.append(el('p',sample.errors.join(' · '),'field-note'));}
    else if(id==='compute_controls'){const actions=el('div',undefined,'action-row');for(const action of ['start','pause','resume','stop'])actions.append(button(action[0].toUpperCase()+action.slice(1)+' research',()=>computeAction(action),!worker.online));for(const [action,label]of [['gpu_test','Run GPU verification'],['gpu_run_queue','Run GPU queue'],['gpu_stop','Stop GPU studies']])actions.append(button(label,()=>computeAction(action),!monitor.online||(action!=='gpu_stop'&&!job.cuda_available),action==='gpu_stop'));parent.append(actions);const result=job.last_result;rows(parent,[['GPU jobs completed this session',number(job.completed)],['Latest GPU request',monitor.command?monitor.command.action+' · '+(monitor.command.ack||'pending / expired'):'None'],['Latest CPU request',worker.command?worker.command.action+' · '+(worker.command.ack||'pending / expired'):'None']]);if(result)rows(parent,[['Last GPU backend',result.backend],['Paths completed',number(result.paths_completed)],['Elapsed',number(result.elapsed_seconds,' s')],['CPU parity paths',number(result.cpu_parity_paths)],['Evidence',result.evidence]]);parent.append(el('p','GPU verification is a synthetic mechanics study. Idle usage between studies is expected.','field-note'));}
    else if(id==='processes'){parent.append(el('p',(monitor.online?'Sampled':'Last reported')+' process names and PIDs. CPU seconds are cumulative. Windows may omit GPU process memory.','field-note'));table(parent,id,[['Name',row=>row.name],['PID',row=>row.pid],['CPU seconds',row=>number(row.cpu_seconds)],['RAM MB',row=>number(row.ram_mb)],['GPU MB',row=>number(row.gpu_memory_mb)]],sample.processes||[]);}
    else if(id==='context'){parent.append(el('p','A timestamped, allowlisted system snapshot for your AI assistant. Process details are excluded by default.','subtle'));const actions=el('div',undefined,'action-row');actions.append(button('Copy context',copyContext),link('Download JSON','/api/context?download=1'),link('Download Markdown','/api/context?format=markdown'),link('JSON with process details','/api/context?download=1&include_processes=1'));parent.append(actions,el('pre','Context includes account mode, observations, services, research, compute and command states. No credentials or raw environment data.','context-preview'));}
    else if(id==='preferences'){rows(parent,[['Active layout',preferences.settings.active],['Current device profile',profile()],['Density',currentLayout().density],['Operational refresh',number(currentLayout().interval/1000,' s')],['Sync revision',String(preferences.revision)]]);parent.append(button('Manage layouts',openCustomize),el('p','Desktop, tablet and phone arrangements sync independently under the same login.','field-note'));}
    else if(id==='connections'){rows(parent,[['Broker environment',workspace.mode||'Unknown'],['Paper broker',workspace.collection_skipped?'Open Paper account to verify':workspace.connected?'Connected':'Unavailable'],['Research transport','Restricted outbound SSH'],['Desktop supervisor',worker.online?'Connected':'Offline'],['Hardware monitor',monitor.online?'Connected':'Offline'],['AI context','Authenticated copy / download']]);}
    else if(id==='about'){parent.append(el('p','Ponder Invest AI','value-large'),el('p','Inspired by Ponder.','subtle'),el('p','A command center for paper trading, research and compute.','subtle'));rows(parent,[['Interface','Command Center v2'],['Workspace modules',String(config.modules.length)],['Brand mark','Simple dog silhouette; custom portrait reserved for a future update']]);}
    if(id==='operations'){const detail=el('details',undefined,'evaluation-details');detail.append(el('summary','Execution and desktop status'),...Array.from(parent.children));parent.replaceChildren();const bot=state.bot||{};rows(parent,[['Bot state',(bot.freshness==='fresh'?'Current · ':'Last reported · ')+text(bot.state)],['Latest reason',text(bot.reason)],['Observed',stamp(bot.observed_at)]]);parent.append(detail);}
    if(id==='research_sources')window.PonderCharts?.sourceCoverage(parent,state.research_sources||[]);
    if(id==='decisions'){const details=el('details',undefined,'evaluation-details');details.append(el('summary','Evaluation context and filter diagnostics'),...Array.from(parent.children));parent.replaceChildren(details);}
    if(id==='decisions'||id==='research_summary')mountActivity(id,parent);
  }
  function render() {
    const workspace=state.workspace,controls=state.paper_controls;
    byId('account-mode').textContent=workspace.collection_skipped?'RESEARCH WORKSPACE':workspace.mode==='paper'?'PAPER ACCOUNT':workspace.mode==='archive'?'ARCHIVE':'ACCOUNT UNVERIFIED';
    byId('account-mode').classList.toggle('warning',!workspace.connected);
    byId('connection-status').textContent=workspace.collection_skipped?'Local reports':workspace.connected?'● Account connected':'○ Account unavailable';
    byId('command-status').textContent='Commands: '+(controls.commands.filter(row=>['requested','acknowledged','executing'].includes(row.status)).length||'none pending');
    byId('updated').textContent='Updated '+new Date(state.collected_at).toLocaleTimeString();
    for(const parent of document.querySelectorAll('[data-content]'))renderPanel(parent.dataset.content,parent);
    applyLayout();
  }
  async function refresh() {
    if(busy||document.hidden)return;
    busy=true;clearTimeout(timer);
    try{state=await api(config.base+'api/state?period='+period+'&section='+encodeURIComponent(config.section));if(!byId('layout-dialog').open){const latest=await api(config.base+'api/layouts');if(latest.revision!==preferences.revision)preferences=latest;}render();}catch(error){byId('connection-status').textContent='○ Update unavailable';note(error.message+' Displayed values are last known.');document.querySelectorAll('[data-content] button').forEach(item=>item.disabled=true);}
    finally{busy=false;timer=setTimeout(refresh,currentLayout().interval);}
  }
  async function refreshHardware() {
    if(document.hidden||busy||!state||!['overview','compute'].includes(config.section)||Date.now()-lastHardwarePoll<9000)return;
    lastHardwarePoll=Date.now();
    try{const latest=await api('/api/research/pc');state.worker=latest;state.monitor=latest.monitor||{online:false,sample:null};for(const id of ['operations','compute_status','sensors','compute_controls','processes']){const parent=document.querySelector(`[data-content="${id}"]`);if(parent)renderPanel(id,parent);}}
    catch(error){state.monitor={...state.monitor,online:false};for(const id of ['sensors','compute_controls','processes']){const parent=document.querySelector(`[data-content="${id}"]`);if(parent)renderPanel(id,parent);}}
  }
  async function copyContext(){try{const result=await api('/api/context');await navigator.clipboard.writeText(JSON.stringify(result,null,2));note('Current context copied. Collected '+stamp(result.collected_at));}catch(error){note('Copy unavailable. Use the JSON or Markdown download in System.');}}
  function drawPanelSettings(){const device=byId('layout-device').value,name=byId('layout-name').value,layout=edited.settings.layouts[name][device],page=layout.pages[config.section];byId('layout-density').value=layout.density;byId('layout-interval').value=String(layout.interval);const container=byId('panel-settings');container.replaceChildren();page.order.forEach((id,index)=>{const row=el('div',undefined,'layout-item'),label=el('label'),checkbox=el('input');checkbox.type='checkbox';checkbox.checked=!page.hidden.includes(id);checkbox.addEventListener('change',()=>{page.hidden=checkbox.checked?page.hidden.filter(item=>item!==id):[...new Set([...page.hidden,id])];});label.append(checkbox,document.createTextNode(config.panels[id]));row.append(label,button('↑',()=>{[page.order[index-1],page.order[index]]=[page.order[index],page.order[index-1]];drawPanelSettings();},index===0),button('↓',()=>{[page.order[index+1],page.order[index]]=[page.order[index],page.order[index+1]];drawPanelSettings();},index===page.order.length-1));row.querySelectorAll('button')[0].setAttribute('aria-label','Move '+config.panels[id]+' up');row.querySelectorAll('button')[1].setAttribute('aria-label','Move '+config.panels[id]+' down');container.append(row);});}
  async function openCustomize(){if(window.PonderWorkspace?.hasUnsaved?.()){note('Save or reload the current arrangement before changing saved layout settings.');return;}try{preferences=await api(config.base+'api/layouts');edited=structuredClone(preferences);byId('layout-name').replaceChildren();for(const name of Object.keys(edited.settings.layouts)){const option=el('option',name);option.value=name;byId('layout-name').append(option);}byId('layout-name').value=edited.settings.active;byId('layout-device').value=profile();byId('new-layout-name').value='';byId('layout-status').textContent='';drawPanelSettings();byId('layout-dialog').showModal();}catch(error){note(error.message);}}
  byId('save-layout').addEventListener('click',async()=>{try{const name=byId('layout-name').value,device=byId('layout-device').value,layout=edited.settings.layouts[name][device];layout.density=byId('layout-density').value;layout.interval=Number(byId('layout-interval').value);const copy=byId('new-layout-name').value.trim();if(copy){edited.settings.layouts[copy]=structuredClone(edited.settings.layouts[name]);edited.settings.active=copy;}else edited.settings.active=name;preferences=await api(config.base+'api/layouts',{method:'PUT',body:JSON.stringify(edited)});byId('layout-dialog').close();applyLayout();if(state)render();note('Layout saved and synced.');}catch(error){byId('layout-status').textContent=error.message;}});
  byId('reset-layout').addEventListener('click',()=>{const layout=edited.settings.layouts[byId('layout-name').value][byId('layout-device').value];layout.density='comfortable';layout.interval=15000;layout.pages=Object.fromEntries(config.modules.map(module=>[module.id,{order:[...module.panels],hidden:[]}]));drawPanelSettings();});
  byId('layout-name').addEventListener('change',drawPanelSettings);byId('layout-device').addEventListener('change',drawPanelSettings);
  byId('confirm-action').addEventListener('click',async()=>{if(!actionPreview)return;const trigger=byId('confirm-action');trigger.disabled=true;try{const result=await api(config.base+'api/paper/confirm',{method:'POST',body:JSON.stringify({token:actionPreview.token,confirmation:byId('action-confirmation').value})});byId('action-dialog').close();note('Paper command '+result.id+' requested. Awaiting executor acknowledgement.');refresh();}catch(error){byId('action-status').textContent=error.message;}finally{trigger.disabled=false;}});
  document.querySelectorAll('[data-close]').forEach(item=>item.addEventListener('click',()=>byId(item.dataset.close).close()));
  byId('menu-toggle').addEventListener('click',()=>{const expanded=byId('navigation').classList.toggle('open');byId('menu-toggle').setAttribute('aria-expanded',String(expanded));});
  byId('nav-search').addEventListener('input',event=>document.querySelectorAll('[data-nav]').forEach(item=>item.hidden=!item.dataset.nav.includes(event.target.value.toLowerCase().trim())));
  byId('customize').addEventListener('click',openCustomize);byId('refresh').addEventListener('click',refresh);byId('copy-context').addEventListener('click',copyContext);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){refresh();refreshHardware();refreshActivity();}else clearTimeout(timer);});
  let previousProfile=profile();addEventListener('resize',()=>{if(profile()!==previousProfile){previousProfile=profile();applyLayout();}});
  async function migrate(){try{if(preferences.revision===0&&!localStorage.getItem('ponder.command.migrated')){const legacy=JSON.parse(localStorage.getItem('ponder.workspace.v1')||'null');if(legacy&&typeof legacy==='object'){const layout=currentLayout();if(legacy.density==='compact')layout.density='compact';if([15000,30000,60000].includes(legacy.interval))layout.interval=legacy.interval;for(const module of config.modules)for(const id of module.panels)if(legacy[id]===false)layout.pages[module.id].hidden.push(id);preferences=await api(config.base+'api/layouts',{method:'PUT',body:JSON.stringify(preferences)});}localStorage.setItem('ponder.command.migrated','1');}}catch(error){note('Browser preferences could not be migrated. Your saved server layout is unchanged.');}}
  migrate().finally(()=>{applyLayout();refresh();refreshActivity();});setInterval(refreshHardware,10000);setInterval(refreshActivity,5000);
})();
