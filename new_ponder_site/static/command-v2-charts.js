(() => {
  'use strict';
  const charts = new Map();
  const analytics = new WeakMap();
  const numeric = value => typeof value === 'number' || typeof value === 'string' && value.trim() !== '' ? Number(value) : NaN;
  const format = value => Number(value).toLocaleString(undefined, {style: 'currency', currency: 'USD'});
  function samples(history, period) {
    const rows = history.map(row => ({time: Math.floor(Date.parse(row.date) / 1000),
      value: Number.isFinite(numeric(row.equity)) ? numeric(row.equity) : null}))
      .filter(row => Number.isFinite(row.time)).sort((left, right) => left.time - right.time);
    const unique = [...new Map(rows.map(row => [row.time, row])).values()];
    const groups = []; let group = [], previous = null;
    for (const row of unique) {
      if (row.value === null || !Number.isFinite(row.value)) { if (group.length) groups.push(group); group = []; previous = null; continue; }
      if (previous !== null && row.time - previous > (period === '1D' ? 300 : 432000)) { if (group.length) groups.push(group); group = []; }
      group.push(row); previous = row.time;
    }
    if (group.length) groups.push(group);
    return groups;
  }
  window.PonderCharts = {
    samples,
    disposeAnalytics(parent) { analytics.get(parent)?.destroy(); analytics.delete(parent); },
    portfolio(parent, workspace, period, choosePeriod, historical) {
      if (!this.equity(parent, workspace, period, choosePeriod)) return false;
      const entry = charts.get(parent);
      if (!entry.summary) {
        entry.summary = document.createElement('div'); entry.summary.className = 'metric-grid portfolio-summary';
        parent.prepend(entry.summary);
        const disclosure = document.createElement('details'), summary = document.createElement('summary');
        disclosure.className = 'historical-fold'; summary.textContent = 'Historical reconciliation · separate from current account value';
        entry.historical = document.createElement('div'); disclosure.append(summary, entry.historical); parent.append(disclosure);
      }
      const account = workspace.account || {};
      entry.summary.replaceChildren();
      for (const [label, value, note] of [['Paper equity', account.equity, workspace.connected ? 'Observed account value' : 'Last-known account value'], ['Cash', account.cash, workspace.connected ? 'Available account cash' : 'Last-known cash'], ['Buying power', account.buying_power, workspace.connected ? 'May include margin' : 'Last-known; may include margin'], ['Open positions', workspace.positions_known ? workspace.positions.length : null, workspace.connected ? 'Current holdings' : 'Current holdings unverified']]) {
        const item = document.createElement('div');
        for (const [tag, text, style] of [['span', label, 'metric-label'], ['strong', !Number.isFinite(numeric(value)) ? 'Unavailable' : label === 'Open positions' ? String(value) : format(value), 'metric-value'], ['span', note, 'metric-note']]) {
          const node = document.createElement(tag); node.className = style; node.textContent = text; item.append(node);
        }
        entry.summary.append(item);
      }
      entry.historical.replaceChildren(); historical(entry.historical);
      return true;
    },
    equity(parent, workspace, period, choosePeriod) {
      if (!window.LightweightCharts) return false;
      let entry = charts.get(parent);
      if (!entry) {
        parent.replaceChildren();
        const toolbar = document.createElement('div'); toolbar.className = 'chart-toolbar';
        const segments = document.createElement('div'); segments.className = 'segments';
        for (const [value, label] of [['1D', '1D'], ['1W', '1W'], ['1M', '1M'], ['1A', '1Y']]) {
          const button = document.createElement('button'); button.type = 'button'; button.className = 'button secondary';
          button.textContent = label; button.dataset.period = value; button.addEventListener('click', () => choosePeriod(value)); segments.append(button);
        }
        toolbar.append(segments);
        const status = document.createElement('p'); status.className = 'field-note'; status.setAttribute('role', 'status');
        const plot = document.createElement('div'); plot.className = 'financial-chart'; plot.setAttribute('role', 'img'); plot.setAttribute('aria-label', 'Paper equity history in USD');
        const caption = document.createElement('p'); caption.className = 'chart-accessible';
        const detail = document.createElement('details'), summary = document.createElement('summary'), observations = document.createElement('div');
        summary.textContent = 'History details and accessible observations'; detail.append(summary, caption, observations);
        const meaning = document.createElement('p'); meaning.className = 'field-note'; meaning.textContent = 'Account valuations, not trading profit · chart times UTC.';
        parent.append(toolbar, status, plot, meaning, detail);
        const chart = window.LightweightCharts.createChart(plot, {autoSize: true,
          layout: {background: {color: '#000000'}, textColor: '#aeb8c5', fontFamily: 'PonderInter, system-ui, sans-serif', attributionLogo: true},
          grid: {vertLines: {color: '#171717'}, horzLines: {color: '#171717'}},
          rightPriceScale: {borderColor: '#292929'}, timeScale: {borderColor: '#292929', timeVisible: true, secondsVisible: false},
          localization: {priceFormatter: format}});
        entry = {chart, series: [], signature: '', period: null, status, caption, observations, segments, plot, meaning}; charts.set(parent, entry);
      }
      const groups = samples(workspace.history || [], period), points = groups.flat();
      const signature = JSON.stringify([period, groups]);
      if (signature !== entry.signature) {
        const range = entry.period === period ? entry.chart.timeScale().getVisibleRange() : null;
        for (const series of entry.series) entry.chart.removeSeries(series);
        entry.series = [];
        for (const group of groups) {
          const series = entry.chart.addSeries(window.LightweightCharts.AreaSeries, {lineColor: '#43a6ff', topColor: '#43a6ff22', bottomColor: '#00000000', lineWidth: 2, lastValueVisible: false, priceLineVisible: false});
          series.setData(group); entry.series.push(series);
        }
        if (range && points.length > 1) entry.chart.timeScale().setVisibleRange(range);
        else entry.chart.timeScale().fitContent();
        entry.observations.replaceChildren();
        const table = document.createElement('table'), head = document.createElement('thead'), headings = document.createElement('tr'), body = document.createElement('tbody');
        for (const text of ['Observed', 'Paper equity (USD)']) { const cell = document.createElement('th'); cell.scope = 'col'; cell.textContent = text; headings.append(cell); }
        head.append(headings);
        for (const point of points.slice(-500)) { const row = document.createElement('tr'); for (const text of [new Date(point.time * 1000).toLocaleString(), format(point.value)]) { const cell = document.createElement('td'); cell.textContent = text; row.append(cell); } body.append(row); }
        table.append(head, body); entry.observations.append(table); entry.signature = signature; entry.period = period;
      }
      entry.segments.querySelectorAll('button').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.period === period)));
      const observed = workspace.observed_at ? new Date(typeof workspace.observed_at === 'number' ? workspace.observed_at * 1000 : workspace.observed_at).toLocaleString() : 'unavailable';
      entry.status.textContent = (workspace.connected ? 'Account observation: ' : 'Last-known account observation: ') + observed + '. History is sampled, not tick-by-tick.';
      entry.caption.textContent = points.length > 1 ? 'History: ' + format(points[0].value) + ' to ' + format(points.at(-1).value) + '. Chart times: UTC. Gaps are not interpolated; valuations can include cash flows. Not reconciled trading profit.' : 'History unavailable or insufficient for this period. No simulated movement is displayed.';
      if (workspace.history_note) entry.caption.textContent += ' ' + workspace.history_note;
      entry.meaning.textContent = points.length < 2 ? 'History unavailable or insufficient. No simulated movement is displayed.' : 'Account valuations, not trading profit · chart times UTC.';
      entry.meaning.className = points.length < 2 ? 'field-note warn' : 'field-note';
      entry.plot.hidden = points.length < 2;
      return true;
    },
    sourceCoverage(parent, sources) {
      if (!window.Chart || !sources.length) return;
      const counts = new Map();
      for (const source of sources) { const label = String(source.status || source.freshness || 'Unreported'); counts.set(label, (counts.get(label) || 0) + 1); }
      const wrap = document.createElement('div'); wrap.className = 'analytics-chart';
      const canvas = document.createElement('canvas'); canvas.setAttribute('role', 'img');
      const description = [...counts].map(([label, count]) => label + ': ' + count).join('; ');
      canvas.setAttribute('aria-label', 'Research source status: ' + description); canvas.textContent = description; wrap.append(canvas); parent.prepend(wrap);
      const chart = new window.Chart(canvas, {type: 'bar', data: {labels: [...counts.keys()], datasets: [{label: 'Reported sources', data: [...counts.values()], backgroundColor: [...counts.keys()].map(label => ['fresh', 'current report'].includes(label) ? '#25d9b0' : ['stale', 'overdue'].includes(label) ? '#ffc247' : label === 'future-dated' ? '#ff6477' : '#8794a6')}]},
        options: {responsive: true, maintainAspectRatio: false, animation: false, indexAxis: 'y', plugins: {legend: {display: false}}, scales: {x: {beginAtZero: true, ticks: {precision: 0, color: '#aeb8c5'}, grid: {color: '#202020'}}, y: {ticks: {color: '#f5f7fa'}, grid: {display: false}}}}});
      analytics.set(parent, chart);
    },
  };
  addEventListener('pagehide', () => { for (const entry of charts.values()) entry.chart.remove(); charts.clear(); });
})();
