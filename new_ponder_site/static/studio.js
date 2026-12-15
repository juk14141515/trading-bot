(() => {
  'use strict';
  if (window.lucide) window.lucide.createIcons();
  const page = document.querySelector('.studio-page');
  if (!page) return;
  const jump = document.querySelector('[data-section-jump]');
  const headings = [...page.querySelectorAll('h2')];
  headings.forEach((heading, index) => {
    if (!heading.id) heading.id = `studio-section-${index + 1}`;
    const option = document.createElement('option');
    option.value = heading.id; option.textContent = heading.textContent.trim();
    jump.append(option);
  });
  jump.addEventListener('change', () => {
    const heading = document.getElementById(jump.value);
    if (!heading) return;
    let parent = heading.parentElement;
    while (parent && parent !== page) {
      if (parent.tagName === 'DETAILS') parent.open = true;
      parent = parent.parentElement;
    }
    if (!heading.getClientRects().length) {
      const notice = document.querySelector('.studio-tools-note');
      notice.textContent = 'This section is hidden by your research layout. Choose Deep Dive or another layout to view it.';
      return;
    }
    heading.scrollIntoView({behavior:'auto', block:'start'});
    heading.setAttribute('tabindex', '-1'); heading.focus({preventScroll:true});
  });
  const density = document.querySelector('[data-studio-density]');
  let compact = false;
  try { compact = localStorage.getItem('ponder.studio.compact') === 'true'; } catch (_) {}
  function applyDensity() {
    document.body.classList.toggle('studio-compact', compact);
    density.setAttribute('aria-pressed', String(compact));
    density.textContent = compact ? 'Comfortable view' : 'Compact view';
  }
  density.addEventListener('click', () => {
    compact = !compact; applyDensity();
    try { localStorage.setItem('ponder.studio.compact', String(compact)); } catch (_) {}
  });
  applyDensity();
  page.querySelectorAll('table').forEach((table, index) => {
    const rows = [...table.querySelectorAll('tbody > tr')];
    if (rows.length < 6) return;
    const container = document.createElement('div'); container.className = 'studio-table-tools';
    const label = document.createElement('label'); label.textContent = 'Filter table';
    const input = document.createElement('input'); input.type = 'search'; input.placeholder = 'Symbol, action, or keyword';
    input.setAttribute('aria-label', `Filter table ${index + 1}`); label.append(input);
    const count = document.createElement('span'); count.className = 'studio-table-count'; count.setAttribute('role', 'status');
    const empty = document.createElement('p'); empty.className = 'studio-table-empty'; empty.textContent = 'No matching rows.'; empty.hidden = true;
    const originalHidden = new Map(rows.map(row => [row, row.hidden]));
    function filter() {
      const query = input.value.toLowerCase().trim(); let visible = 0;
      rows.forEach(row => { row.hidden = originalHidden.get(row) || !row.textContent.toLowerCase().includes(query); if (!row.hidden) visible++; });
      count.textContent = `${visible} / ${rows.length} rows`; empty.hidden = visible !== 0;
    }
    input.addEventListener('input', filter);
    container.append(label, count); table.before(container); table.after(empty); filter();
  });
})();
