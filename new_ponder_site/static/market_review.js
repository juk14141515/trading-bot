'use strict';
(() => {
  const el=id=>document.getElementById(id),ns='http://www.w3.org/2000/svg';
  let selected=null,visible=[],cursor=0,inspectGeneration=0,scannerDecisions=[];
  const money=x=>typeof x==='number'?`$${x.toFixed(2)}`:'Unavailable';
  const date=x=>typeof x==='number'?new Date(x*1000).toLocaleString():'Time unavailable';
  const pretty=x=>String(x||'unavailable').replaceAll('_',' ');
  async function get(path) {const r=await fetch(path,{credentials:'same-origin',cache:'no-store'});if(!r.ok)throw new Error('Completed candle history or review evidence is not available yet.');return r.json();}
  function node(tag,text,className) {const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(className)n.className=className;return n;}
  function svg(tag,attrs,text) {const n=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));if(text!==undefined)n.textContent=text;return n;}
  function symbolButton(symbol) {const b=node('button',symbol,'symbol');b.type='button';b.addEventListener('click',()=>inspect(symbol));return b;}
  function tableRow(target,symbol,values) {const tr=node('tr'),td=node('td');td.append(symbolButton(symbol));tr.append(td);for(const value of values)tr.append(node('td',value));el(target).append(tr);}
  function note(target,text) {el(target).append(node('p',text,'review-note'));}
  function decisions() {
    el('review-decisions').replaceChildren();const filter=el('review-decision-filter').value;
    for(const row of scannerDecisions)if(filter==='all'||row.decision===filter)tableRow('review-decisions',row.symbol,[pretty(row.decision),`${row.score??'—'} / ${row.entry_score??'—'}`,row.reason]);
  }
  function observations(rows) {
    el('review-observations').replaceChildren();
    if(!rows.length){note('review-observations','No passive observations recorded yet. New observations are collected by scanner refreshes.');return;}
    for(const row of rows.slice(0,30)) {
      const wrap=node('article',undefined,'review-note');wrap.append(symbolButton(row.symbol));
      const kind=row.decision==='candidate'?'Shortlisted for engine checks':row.score>=65&&row.entry_score>=70?'Near scanner thresholds; final live gates separate':'Watch / sideline';
      wrap.append(node('p',`${kind} · observed ${date(row.observed_at)} · reference ${row.reference_session||'unavailable'} · ${row.reason}`));
      const outcome=row.outcome;
      wrap.append(node('p',outcome?`${pretty(outcome.status)}${typeof outcome.proxy_return_pct==='number'?` · daily proxy ${outcome.proxy_return_pct.toFixed(2)}%`:''}${outcome.horizon_end?` · full horizon through ${outcome.horizon_end}`:''}`:'Select the symbol to evaluate its future-horizon status.'));
      el('review-observations').append(wrap);
    }
  }
  async function refreshSummary() {
    try {
      const value=await get('/api/research/review');const actual=value.actual;
      el('review-status').textContent=`Review collected ${date(value.generated_at)}. ${value.note}`;
      el('review-counts').replaceChildren();
      const cards=[['Recorded live fills',actual.status==='available'?actual.recorded_fill_count:'Unavailable'],
        ['Closed matched lots',actual.status==='available'?(actual.outcome_status==='recorded_fifo_reconstruction'?actual.matched_lot_count:'Withheld'):'Unavailable'],
        ['Recent scanner observations',value.observation_count_returned],
        ['Matured historical proxies',value.historical_shadow.status==='available'?value.historical_shadow.matured:'Withheld']];
      for(const [label,n] of cards){const card=node('article');card.append(node('strong',n),node('span',label));el('review-counts').append(card);}
      scannerDecisions=value.scanner.decisions||[];decisions();
      el('review-actual-note').textContent=actual.coverage+(actual.status==='available'&&actual.outcome_status==='recorded_fifo_reconstruction'?` Positive matched lots: ${actual.worked_lots}; negative: ${actual.failed_lots}. These are matched fill fragments, not a strategy win rate.`:' Results withheld.');
      el('review-exits').replaceChildren();
      for(const row of actual.matches)tableRow('review-exits',row.symbol,[`${row.entry_session} / ${row.exit_session}`,row.qty,`${money(row.gross_pnl)} · ${pretty(row.result)}`]);
      if(!actual.matches.length)el('review-actual-note').append(document.createTextNode(' No recorded closed lots to classify as live wins or losses.'));
      const shadow=value.historical_shadow;el('review-shadow').replaceChildren();
      el('review-shadow-note').textContent=shadow.status==='available'?`${shadow.matured} fully attested historical shadow examples; ${shadow.pending_or_unattested} pending or unattested. Daily price proxies are not actual orders or proof of profitability.`:`Historical examples withheld because maturity or data could not be verified. ${shadow.missing_attestation??'Unknown number of'} rows lack the required maturity attestation; no win/loss label is assigned to them.`;
      for(const row of shadow.examples||[])tableRow('review-shadow',row.symbol,[`${row.session} / ${row.horizon_end}`,`${row.proxy_return_pct.toFixed(2)}% · historical proxy`]);
      if(!selected)observations(value.observations);
    } catch(error){el('review-status').textContent=error.message;}
  }
  function readout(index) {
    if(!visible.length)return;cursor=Math.max(0,Math.min(visible.length-1,index));const b=visible[cursor];
    el('review-candle-readout').textContent=`${b.d} · O ${money(b.o)} · H ${money(b.h)} · L ${money(b.l)} · C ${money(b.c)} · volume ${b.v===null?'unavailable':Math.round(b.v).toLocaleString()} · SMA20 ${money(b.sma20)} · SMA50 ${money(b.sma50)}`;
  }
  function chart() {
    const plot=el('review-chart');plot.replaceChildren();if(!selected)return;
    visible=selected.candles.slice(-Number(el('review-window').value));
    if(!visible.length)return;
    const fills=(selected.actual.fills||[]).filter(f=>['buy','sell'].includes(f.side)&&Number.isFinite(f.price)&&visible.some(b=>b.d===f.session));
    const values=visible.flatMap(b=>[b.l,b.h,b.sma20,b.sma50,b.sma200].filter(Number.isFinite)).concat(fills.map(f=>f.price));
    let low=Math.min(...values),high=Math.max(...values);const padding=(high-low||high*.02)*.08;low-=padding;high+=padding;
    const left=70,right=980,top=20,bottom=360,step=(right-left)/visible.length;
    const x=i=>left+step*(i+.5),y=p=>bottom-(p-low)/(high-low)*(bottom-top);
    for(let i=0;i<=5;i++){const price=low+(high-low)*i/5;plot.append(svg('line',{x1:left,x2:right,y1:y(price),y2:y(price),stroke:'#263f53'}),svg('text',{x:left-6,y:y(price)+4,fill:'#9bb2c9','font-size':12,'text-anchor':'end'},money(price)));}
    for(let i=0;i<visible.length;i++){
      const b=visible[i],color=b.c>=b.o?'#52d9b2':'#ee8792';
      const group=svg('g',{});group.append(svg('title',{},`${b.d}: open ${b.o}, high ${b.h}, low ${b.l}, close ${b.c}`),
        svg('line',{x1:x(i),x2:x(i),y1:y(b.h),y2:y(b.l),stroke:color,'stroke-width':1}),
        svg('rect',{x:x(i)-step*.3,y:Math.min(y(b.o),y(b.c)),width:Math.max(1,step*.6),height:Math.max(1,Math.abs(y(b.c)-y(b.o))),fill:color}));plot.append(group);
      if(i%Math.max(1,Math.floor(visible.length/5))===0)plot.append(svg('text',{x:x(i),y:389,fill:'#9bb2c9','font-size':12,'text-anchor':'middle'},b.d));
    }
    for(const [key,color] of [['sma20','#51d7c0'],['sma50','#6aacf5'],['sma200','#bd96ef']]){
      const points=visible.map((b,i)=>Number.isFinite(b[key])?`${x(i)},${y(b[key])}`:null).filter(Boolean);
      if(points.length>1)plot.append(svg('polyline',{points:points.join(' '),fill:'none',stroke:color,'stroke-width':1.6}));
    }
    for(const fit of Object.values(selected.trend.fits||{})){
      const first=selected.candles.findIndex(b=>b.d===fit.first),last=selected.candles.findIndex(b=>b.d===fit.last);
      if(first<0||last<=first)continue;const offset=selected.candles.length-visible.length;
      const points=visible.map((b,i)=>{const j=i+offset;return j>=first&&j<=last?`${x(i)},${y(fit.start+(fit.end-fit.start)*(j-first)/(last-first))}`:null;}).filter(Boolean);
      if(points.length>1)plot.append(svg('polyline',{points:points.join(' '),fill:'none',stroke:'#e4eaf2','stroke-width':1,'stroke-dasharray':'5 5'}));
    }
    for(const fill of fills){const i=visible.findIndex(b=>b.d===fill.session),buy=fill.side==='buy';
      const text=svg('text',{class:'actual-fill-marker','data-fill-side':fill.side,x:x(i),y:y(fill.price)+(buy?18:-10),fill:buy?'#80f4ce':'#ffc37b','text-anchor':'middle','font-size':14,'font-weight':'bold'},buy?'B':'S');
      text.append(svg('title',{},`Recorded ${fill.side}: ${fill.qty} at ${money(fill.price)} · ${date(fill.timestamp)}`));plot.append(svg('circle',{cx:x(i),cy:y(fill.price),r:3,fill:buy?'#80f4ce':'#ffc37b'}),text);
    }
    for(const row of selected.observations.slice(0,20)){const i=visible.findIndex(b=>b.d===row.reference_session);if(i<0||!Number.isFinite(row.reference_price))continue;
      const px=x(i),py=y(row.reference_price);const mark=svg('polygon',{points:`${px},${py-4} ${px+4},${py} ${px},${py+4} ${px-4},${py}`,fill:'#a4aebc'});
      mark.append(svg('title',{},`Scanner ${row.decision}, observed ${date(row.observed_at)}; daily reference, not a fill`));plot.append(mark);
    }
    readout(visible.length-1);
  }
  async function inspect(symbol) {
    if(!/^[A-Z][A-Z.]{0,9}$/.test(symbol))return;const generation=++inspectGeneration;selected=null;visible=[];el('review-chart').replaceChildren();el('review-rationale').replaceChildren();el('review-articles').replaceChildren();
    el('review-candle-readout').textContent='Loading completed candles…';
    el('review-heading').textContent=`${symbol} · completed daily candles`;el('review-source').textContent='Loading sources…';el('review-trend').textContent='';el('review-extremes').textContent='';
    try{
      const detail=await get(`/api/research/review/${encodeURIComponent(symbol)}`);if(generation!==inspectGeneration)return;selected=detail;el('review-symbol').value=symbol;
      history.replaceState(null,'',`?symbol=${encodeURIComponent(symbol)}`);
      el('review-source').textContent=`${selected.source.source} · last bar ${selected.source.completed_through} · calendar completed through ${selected.source.calendar_completed_through} · ${selected.source.missing_sessions} missing sessions · fetched ${date(selected.source.fetched_at)}. Not a streaming intraday chart. Adjusted bars and actual fill prices can differ.`;
      el('review-trend').textContent=`${pretty(selected.trend.direction)} · SMA20 ${money(selected.trend.sma20)} · SMA50 ${money(selected.trend.sma50)} · SMA200 ${money(selected.trend.sma200)}`;
      el('review-extremes').textContent=`Observed last-${selected.trend.extreme_window_sessions}-bar low ${money(selected.trend.observed_support20)} / high ${money(selected.trend.observed_resistance20)}. Historical fitted lines and observed extremes are not guaranteed future support, resistance or price targets.`;
      chart();observations(selected.observations);
      note('review-rationale',selected.trend.note);
      const expanded=selected.expanded_research;
      if(expanded?.observed_at){
        note('review-rationale',`Expanded research context observed ${date(expanded.observed_at)} · ${pretty(expanded.price_band)} · recorded regime ${expanded.market_regime?.label??'unknown'}. This current context is separate from the original trade rationale.`);
        if(expanded.data_gaps?.length)note('review-rationale',`Research inputs needing attention: ${expanded.data_gaps.map(pretty).join('; ')}.`);
      }
      if(selected.actual.status!=='available')note('review-rationale','The live fill ledger is unavailable; buy/sell markers are withheld.');
      else if(!selected.actual.fills.length)note('review-rationale','No recorded live fills for this symbol. No synthetic buy or sell markers are drawn.');
      for(const fill of selected.actual.fills.slice(-12)){
        const p=fill.recorded_plan;
        note('review-rationale',`Recorded ${fill.side} ${fill.qty} at ${money(fill.price)} · ${date(fill.timestamp)}. ${p?`Plan: final score ${p.score??'unavailable'}, entry score ${p.entry_score??'unavailable'}, expected entry ${money(p.expected)}, stop ${money(p.stop)}, target ${money(p.take)}.`:fill.reason_status}`);
        if(fill.matching_pretrade_scanner_observation){const o=fill.matching_pretrade_scanner_observation;note('review-rationale',`Matching pre-trade scanner observation (${date(o.observed_at)}, reference ${o.reference_session}): ${o.reason}. This documents a matching scanner state, not every live-gate check.`);}
        if(fill.reconstructed_daily_context)note('review-rationale',`Reconstructed prior-session price context: ${pretty(fill.reconstructed_daily_context.direction)}. This uses only sessions preceding the fill, but adjusted histories can contain later revisions; it is not the original recorded rationale.`);
      }
      try{
        const background=await get(`/api/research/watch/${encodeURIComponent(symbol)}`);
        if(generation!==inspectGeneration)return;
        note('review-articles','Current background sources — these are not proof the engine consumed them at an earlier trade. Intrinsic valuation remains unknown unless supported by a separate valuation model.');
        for(const article of background.valuation?.news||[]){
          try{const url=new URL(article.url);if(url.protocol!=='https:'||url.username||url.password)continue;}catch{continue;}
          const link=node('a',`${article.headline} · ${article.source} · ${date(article.published_at)}`);link.href=article.url;link.target='_blank';link.rel='noopener noreferrer';const p=node('p');p.append(link);el('review-articles').append(p);
        }
      }catch{if(generation===inspectGeneration)note('review-articles','No current company-news background available for this symbol yet.');}
    }catch(error){if(generation!==inspectGeneration)return;el('review-source').textContent=error.message;el('review-candle-readout').textContent='No completed candles to inspect.';selected=null;}
  }
  el('review-lookup').addEventListener('submit',event=>{event.preventDefault();inspect(el('review-symbol').value.trim().toUpperCase());});
  el('review-symbol').addEventListener('input',()=>{el('review-symbol').value=el('review-symbol').value.toUpperCase();});
  el('review-window').addEventListener('change',chart);
  el('review-decision-filter').addEventListener('change',decisions);
  el('review-chart').addEventListener('pointermove',event=>{const bounds=event.currentTarget.getBoundingClientRect();const px=(event.clientX-bounds.left)/bounds.width*1000;readout(Math.round((px-70)/(910/Math.max(1,visible.length))-.5));});
  el('review-chart').addEventListener('keydown',event=>{if(event.key==='ArrowLeft'||event.key==='ArrowRight'){event.preventDefault();readout(cursor+(event.key==='ArrowLeft'?-1:1));}});
  refreshSummary();setInterval(()=>{refreshSummary();if(selected)inspect(selected.symbol);},60000);const initial=new URLSearchParams(location.search).get('symbol');if(initial)inspect(initial.toUpperCase());
})();
