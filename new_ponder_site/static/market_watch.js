'use strict';
(() => {
  const byId = id => document.getElementById(id);
  let report = null;
  const pct = value => typeof value === 'number' ? `${value.toFixed(2)}%` : 'Unavailable';
  async function get(path) {
    const response = await fetch(path, {credentials:'same-origin',cache:'no-store'});
    if (!response.ok) throw new Error('Report unavailable; collection may still be in progress.');
    return response.json();
  }
  function rankings() {
    byId('rankings').replaceChildren();
    const horizon=byId('horizon').value,band=byId('price-band').value;
    const rows=band==='all'?(report?.tops?.[horizon]||[]):(report?.price_bands?.[band]?.[horizon]||[]);
    for (const row of rows) {
      const tr = document.createElement('tr');
      const symbol = document.createElement('button');symbol.className='symbol';symbol.textContent=row.symbol;
      symbol.addEventListener('click',()=>inspect(row.symbol));
      const first = document.createElement('td');first.append(symbol);tr.append(first);
      const fields=[`$${row.price.toFixed(2)}`,row.scores[horizon],row.trend,
        pct(row.returns_pct['21']),pct(row.returns_pct['63']),pct(row.atr14_simple_pct)];
      for (const value of fields) {const td=document.createElement('td');td.textContent=value;tr.append(td);}
      byId('rankings').append(tr);
    }
  }
  async function inspect(symbol) {
    if (!/^[A-Z][A-Z.]{0,9}$/.test(symbol)) return;
    byId('chart').replaceChildren();byId('details').replaceChildren();byId('chart-dates').textContent='';
    byId('symbol-title').textContent=`${symbol} · historical evidence`;
    try {
      const row=await get(`/api/research/watch/${encodeURIComponent(symbol)}`);
      byId('symbol-status').textContent=`${row.status} · ${row.bars || 0} bars · ${row.asof || 'no completed session'} · ${row.fresh?'recent collection':'stale collection'}`;
      const graph=(row.graph||[]).filter(point=>Number.isFinite(point.close)&&point.close>0);
      if (graph.length>1) {
        const values=graph.map(point=>point.close),lo=Math.min(...values),hi=Math.max(...values);
        const line=document.createElementNS('http://www.w3.org/2000/svg','polyline');
        line.setAttribute('points',values.map((value,i)=>`${10+780*i/(values.length-1)},${220-200*(value-lo)/(hi-lo||1)}`).join(' '));
        line.setAttribute('fill','none');line.setAttribute('stroke','#62dfbd');line.setAttribute('stroke-width','2');byId('chart').append(line);
        byId('chart-dates').textContent=`${graph[0].date} through ${graph.at(-1).date} · range $${lo.toFixed(2)}–$${hi.toFixed(2)} · ${row.source}`;
      }
      for (const [label,value] of Object.entries({
        'Basic trend':row.trend||'Insufficient history','20 / 50 / 200 session averages':
          row.sma200?[row.sma20,row.sma50,row.sma200].map(x=>`$${x.toFixed(2)}`).join(' / '):'Unavailable',
        'RSI (14 simple)':row.rsi14_simple??'Unavailable','Relative strength vs SPY (63 sessions)':pct(row.relative_strength_63d_vs_spy_pct),
        'Maximum drawdown in available history':pct(row.max_drawdown_available_history_pct),
        'Valuation evidence':row.valuation?.status||'Not yet collected',
        'Company / industry':[row.valuation?.company_name,row.valuation?.industry].filter(Boolean).join(' · ')||'Unavailable',
        'P/E TTM':row.valuation?.metrics?.pe_ttm??'Unavailable or not meaningful',
        'Price / book (quarterly)':row.valuation?.metrics?.price_to_book_quarterly??'Unavailable',
        'Operating margin TTM (provider units)':row.valuation?.metrics?.operating_margin_ttm??'Unavailable',
        'Long-term debt / equity (quarterly, provider units)':row.valuation?.metrics?.long_term_debt_to_equity_quarterly??'Unavailable',
        'Intrinsic valuation':row.valuation?.valuation_label||'Unknown; chart strength does not establish value',
        'Valuation freshness':row.valuation?.fresh?'Recent vendor snapshot; not historical publication-time evidence':'Missing or stale'
      })) {const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;byId('details').append(dt,dd);}
      for (const article of row.valuation?.news||[]) {
        const link=document.createElement('a');
        try {const url=new URL(article.url);if(url.protocol!=='https:'||url.username||url.password)continue;} catch {continue;}
        link.href=article.url;link.textContent=`${article.headline} · ${article.source} · ${new Date(article.published_at*1000).toLocaleString()}`;
        link.target='_blank';link.rel='noopener noreferrer';const paragraph=document.createElement('p');paragraph.append(link);byId('details').append(paragraph);
      }
    } catch(error) {byId('symbol-status').textContent=error.message;}
  }
  async function refresh() {
    try {
      report=await get('/api/research/watch');const c=report.coverage;
      byId('coverage').textContent=`${c.scored_current} scored for this session / ${c.eligible_listed_us_symbols} eligible listings · ${c.seen} seen · ${c.unscanned} not yet scanned`;
      byId('asof').textContent=`Completed daily session: ${report.asof}. ${report.coverage_note} ${report.fresh?'':'Collection is stale.'}`;
      rankings();
    } catch(error) {byId('coverage').textContent=error.message;}
  }
  byId('horizon').addEventListener('change',rankings);byId('price-band').addEventListener('change',rankings);
  byId('lookup').addEventListener('submit',event=>{event.preventDefault();inspect(byId('symbol').value.trim().toUpperCase());});
  refresh();setInterval(refresh,60000);
})();
