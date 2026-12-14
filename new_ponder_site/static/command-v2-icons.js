(() => {
  'use strict';
  if (!window.lucide) return;
  const icons = {overview: 'layout-dashboard', paper: 'chart-no-axes-combined', research: 'flask-conical', compute: 'cpu', system: 'server', settings: 'settings'};
  for (const link of document.querySelectorAll('[data-nav]')) {
    const key = link.getAttribute('href')?.split('/').at(-1), slot = link.querySelector('.nav-number');
    if (!slot || !icons[key]) continue;
    slot.replaceChildren(); const icon = document.createElement('i'); icon.dataset.lucide = icons[key]; icon.setAttribute('aria-hidden', 'true'); slot.append(icon);
  }
  window.lucide.createIcons();
})();
