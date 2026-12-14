(() => {
  'use strict';
  const host = document.getElementById('panel-grid');
  if (!host) return;
  let grid = null, key = '', editing = false, busy = false, dirty = false, bridge = null, preferences = null;
  const panels = new Map([...host.querySelectorAll('[data-panel]')].map(panel => [panel.dataset.panel, panel]));
  const profile = () => innerWidth >= 1200 ? 'desktop' : innerWidth >= 768 ? 'tablet' : 'phone';
  const tools = document.createElement('div');
  tools.className = 'workspace-tools'; tools.setAttribute('aria-label', 'Workspace layout');
  const label = document.createElement('label'), layouts = document.createElement('select');
  label.textContent = 'Layout '; layouts.setAttribute('aria-label', 'Saved workspace layout'); label.append(layouts);
  const message = document.createElement('span'); message.className = 'layout-feedback'; message.setAttribute('role', 'status');
  const control = (text, handler) => { const node = document.createElement('button'); node.type = 'button'; node.className = 'button secondary'; node.textContent = text; node.addEventListener('click', handler); return node; };
  const announce = (text, error = false) => { message.textContent = text; message.dataset.error = String(error); };
  const add = control('Add / show panels', () => { if (dirty) announce('Save or reload your arrangement before editing saved panel visibility.', true); else document.getElementById('customize').click(); });
  const edit = control('Edit layout', () => { editing = !editing; updateEdit(); });
  const save = control('Save layout', () => persist());
  const reset = control('Reset workspace', () => {
    if (!bridge || busy) return;
    const page = current(); page.order = [...bridge.config.modules.find(module => module.id === bridge.config.section).panels];
    page.hidden = []; delete page.geometry; dirty = true; editing = false; rebuild(); announce('Default arrangement restored locally. Save to sync.');
  });
  edit.setAttribute('aria-pressed', 'false');
  const reload = control('Reload saved', () => { if (busy || !bridge) return; dirty = false; preferences = structuredClone(bridge.preferences); key = ''; layouts.value = preferences.settings.active; rebuild(); announce('Saved layout restored; local changes discarded.'); });
  tools.append(label, add, edit, save, reset, reload, message); host.before(tools);
  const current = () => preferences.settings.layouts[preferences.settings.active][profile()].pages[bridge.config.section];
  function measure() {
    if (!grid || editing || busy) return;
    const updates = [];
    for (const wrapper of host.children) {
      const id = wrapper.getAttribute('gs-id');
      if (current().geometry?.[id]) continue;
      const panel = panels.get(id), heading = panel?.querySelector('.panel-heading'), content = panel?.querySelector('[data-content]');
      if (!heading || !content) continue;
      const required = heading.offsetHeight + content.scrollHeight + 2;
      if (!Number.isFinite(required)) continue;
      const height = Math.max(3, Math.min(40, Math.ceil((required + 14) / 48)));
      if (wrapper.gridStackNode?.h !== height) updates.push([wrapper, height]);
    }
    if (updates.length) { grid.batchUpdate(); for (const [wrapper, height] of updates) grid.update(wrapper, {h: height}); grid.batchUpdate(false); }
  }
  const scheduleMeasure = () => { if (typeof requestAnimationFrame === 'function') requestAnimationFrame(measure); };
  host.addEventListener('click', event => { if (event.target.closest('summary')) scheduleMeasure(); });
  function updateEdit() {
    edit.setAttribute('aria-pressed', String(editing)); document.body.classList.toggle('layout-editing', editing);
    if (grid) { grid.enableMove(editing && profile() !== 'phone'); grid.enableResize(editing && profile() !== 'phone'); }
    save.hidden = !editing && !dirty; reset.hidden = !editing; reload.hidden = !editing && !dirty;
    announce(editing ? 'Move or resize panels; keyboard alternatives are in each panel menu. Save to sync.' : 'Layout locked. Hiding a panel does not stop its jobs or data collection.');
  }
  function capture() {
    if (!grid) return;
    const page = current(), geometry = {};
    const items = grid.save(false).sort((left, right) => left.y - right.y || left.x - right.x);
    for (const item of items) geometry[item.id] = {x: item.x, y: item.y, w: item.w, h: item.h};
    page.geometry = geometry;
    page.order = [...items.map(item => item.id), ...page.order.filter(id => page.hidden.includes(id))];
  }
  async function persist() {
    if (!bridge || busy) return;
    capture(); busy = true; save.disabled = true; layouts.disabled = true;
    try {
      const result = await bridge.save(structuredClone(preferences));
      preferences = structuredClone(result); dirty = false; bridge.accept(result); key = ''; rebuild();
      announce('Layout saved to your account for ' + profile() + '.');
    } catch (error) { announce(error.message + ' Arrangement is not synced; reload before retrying a conflict.', true); }
    finally { busy = false; save.disabled = false; layouts.disabled = false; }
  }
  function menu(panel, id) {
    const heading = panel.querySelector('.panel-heading');
    if (!heading || heading.querySelector('.panel-menu')) return;
    const grip = document.createElement('span'); grip.className = 'panel-grip'; grip.setAttribute('aria-hidden', 'true');
    const gripIcon = document.createElement('i'); gripIcon.dataset.lucide = 'grip-vertical'; grip.append(gripIcon); heading.prepend(grip);
    const details = document.createElement('details'); details.className = 'panel-menu';
    const summary = document.createElement('summary'); summary.setAttribute('aria-label', bridge.config.panels[id] + ' panel options');
    const icon = document.createElement('i'); icon.dataset.lucide = 'ellipsis'; summary.append(icon);
    const actions = document.createElement('div'); actions.className = 'menu-items';
    const modify = callback => { if (busy) return; capture(); callback(current()); dirty = true; details.open = false; rebuild(); (panels.get(id)?.isConnected ? panels.get(id).querySelector('.panel-menu>summary') : add)?.focus(); announce('Arrangement changed locally. Save to sync.'); };
    actions.append(control('Move earlier', () => modify(page => { const index = page.order.indexOf(id); if (index > 0) [page.order[index - 1], page.order[index]] = [page.order[index], page.order[index - 1]]; delete page.geometry; })),
      control('Move later', () => modify(page => { const index = page.order.indexOf(id); if (index < page.order.length - 1) [page.order[index + 1], page.order[index]] = [page.order[index], page.order[index + 1]]; delete page.geometry; })),
      control('Full width', () => modify(page => { page.geometry ||= {}; page.geometry[id] = {...(page.geometry[id] || {x: 0, y: 0, h: 7}), x: 0, w: 12}; })),
      control('Half width', () => modify(page => { page.geometry ||= {}; page.geometry[id] = {...(page.geometry[id] || {x: 0, y: 0, h: 7}), x: 0, w: 6}; })),
      control('Taller', () => modify(page => { page.geometry ||= {}; const box = page.geometry[id] || {x: 0, y: 0, w: 12, h: 7}; box.h = Math.min(40, box.h + 2); page.geometry[id] = box; })),
      control('Shorter', () => modify(page => { page.geometry ||= {}; const box = page.geometry[id] || {x: 0, y: 0, w: 12, h: 7}; box.h = Math.max(3, box.h - 2); page.geometry[id] = box; })),
      control('Hide panel', () => modify(page => { page.hidden = [...new Set([...page.hidden, id])]; })));
    details.append(summary, actions); heading.append(details);
  }
  function rebuild() {
    if (!bridge || !window.GridStack) return;
    if (grid) { grid.destroy(false); grid = null; }
    host.replaceChildren(); host.classList.add('grid-stack');
    const page = current();
    for (const id of page.order) {
      const panel = panels.get(id); if (!panel) continue;
      panel.hidden = page.hidden.includes(id); if (panel.hidden) continue;
      menu(panel, id);
      const wrapper = document.createElement('div'), content = document.createElement('div');
      wrapper.className = 'grid-stack-item'; content.className = 'grid-stack-item-content';
      const wide = ['account', 'activity', 'positions', 'orders', 'commands', 'processes', 'studies', 'preferences', 'context'].includes(id);
      const portfolio = id === 'account' && bridge.config.section === 'overview';
      const overview = bridge.config.section === 'overview';
      const box = page.geometry?.[id] || {w: portfolio || overview && id === 'decisions' ? 8 : overview && ['operations', 'alerts', 'activity'].includes(id) ? 4 : wide ? 12 : 6,
        h: portfolio ? 15 : id === 'equity' ? 12 : overview && id === 'decisions' ? 14 : id === 'account' ? 6 : id === 'activity' ? 5 : wide || id === 'operations' ? 7 : 6};
      wrapper.setAttribute('gs-id', id);
      for (const name of ['x', 'y', 'w', 'h']) if (box[name] !== undefined) wrapper.setAttribute('gs-' + name, box[name]);
      wrapper.setAttribute('gs-min-w', '3'); wrapper.setAttribute('gs-min-h', '3');
      wrapper.setAttribute('gs-max-w', '12'); wrapper.setAttribute('gs-max-h', '40');
      content.append(panel); wrapper.append(content); host.append(wrapper);
    }
    grid = window.GridStack.init({column: 12, cellHeight: 48, margin: 7, animate: false, float: false,
      handle: '.panel-grip', disableDrag: !editing, disableResize: !editing,
      columnOpts: {breakpointForWindow: true, breakpoints: [{w: 767, c: 1}, {w: 1199, c: 6}]}}, host);
    grid.on('dragstop resizestop', () => { capture(); dirty = true; announce('Arrangement changed locally. Save to sync.'); });
    updateEdit(); window.lucide?.createIcons(); scheduleMeasure();
  }
  layouts.addEventListener('change', () => { if (busy) return; preferences.settings.active = layouts.value; dirty = true; rebuild(); announce('Layout selected locally. Save to make it active on your account.'); });
  addEventListener('beforeunload', event => { if (dirty) { event.preventDefault(); event.returnValue = ''; } });
  window.PonderWorkspace = {
    hasUnsaved: () => dirty,
    apply(next) {
      if (!window.GridStack) { tools.hidden = true; return false; }
      bridge = next;
      const nextKey = next.preferences.revision + ':' + profile();
      if (key !== nextKey && !busy) {
        if (!preferences || !dirty) preferences = structuredClone(next.preferences);
        key = nextKey;
        layouts.replaceChildren(...Object.keys(preferences.settings.layouts).map(name => { const option = document.createElement('option'); option.value = name; option.textContent = name; return option; }));
        layouts.value = preferences.settings.active; rebuild();
      }
      scheduleMeasure();
      return true;
    },
  };
})();
