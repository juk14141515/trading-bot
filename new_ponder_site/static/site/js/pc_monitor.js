(() => {
  const card = document.querySelector('[data-pc-monitor]');
  if (!card) return;
  const set = (name, value) => { card.querySelector(`[data-monitor-${name}]`).textContent = value; };
  const number = (value, unit = '') => typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(1)}${unit}` : 'Unavailable';
  const buttons = [...card.querySelectorAll('button[name="action"]')];
  const worker = document.querySelector('[data-pc-worker]');
  const workerButtons = worker ? [...worker.querySelectorAll('button[name="action"]')] : [];
  const updateWorker = (payload) => {
    if (!worker) return;
    const online = payload.online === true;
    const telemetry = payload.telemetry || {};
    const command = payload.command;
    const age = command ? Date.now() / 1000 - command.issued : Infinity;
    const pending = command && command.ack === null && age >= 0 && age < 120;
    worker.querySelector('[data-worker-status]').textContent = online ? 'PC connected' : 'PC offline or status stale';
    worker.querySelector('[data-worker-contact]').textContent = typeof payload.seen === 'number' && Number.isFinite(payload.seen) ? new Date(payload.seen * 1000).toLocaleString() : 'never';
    worker.querySelector('[data-worker-state]').textContent = `Last reported worker: ${telemetry.state || 'unknown'} · Mode: ${telemetry.mode || 'unknown'}`;
    worker.querySelector('[data-worker-recovery]').hidden = online;
    worker.querySelector('[data-worker-command]').textContent = command ? `Latest research request: ${command.action} · ${command.ack || (pending ? 'pending acknowledgement' : 'expired without acknowledgement')}. Accepted means the supervisor accepted the request; it does not confirm completion.` : 'No research command requested.';
    workerButtons.forEach(button => { button.disabled = !online || Boolean(pending); });
  };
  let busy = false;
  const update = async () => {
    if (busy || document.hidden) return;
    busy = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch('/api/research/pc', { credentials: 'same-origin', cache: 'no-store', signal: controller.signal });
      if (!response.ok) throw new Error('Unavailable');
      const payload = await response.json();
      updateWorker(payload);
      const monitor = payload.monitor || {};
      const sample = monitor.sample;
      const online = monitor.online === true;
      set('status', online ? '● Hardware monitor connected' : '○ Hardware monitor offline or sample expired');
      if (!sample) {
        set('contact', 'Install and start the desktop monitor to begin reporting. Previous CUDA test passed as reported; live GPU activity remains unknown.');
        buttons.forEach(button => { button.disabled = true; });
        return;
      }
      const gpu = sample.gpus?.[0] || {};
      const hardware = sample.hardware || {};
      const job = sample.gpu_job || {};
      set('contact', `${online ? 'Sample' : 'Last known sample'}: ${new Date(sample.sampled_at).toLocaleString()} · ${gpu.name || 'GPU sensor unavailable'}`);
      set('temperature', number(gpu.temperature_c, ' °C'));
      set('utilization', number(gpu.utilization_pct, '%'));
      set('power', `${number(gpu.power_w, ' W')} / ${number(gpu.power_limit_w, ' W limit')}`);
      set('vram', `${number(gpu.memory_used_mb, ' MB')} / ${number(gpu.memory_total_mb, ' MB')}`);
      set('cpu', number(hardware.cpu_percent, '%'));
      set('ram', `${number(hardware.ram_used_mb, ' MB')} / ${number(hardware.ram_total_mb, ' MB')}`);
      const effort = typeof gpu.power_w === 'number' && gpu.power_limit_w > 0 ? number(gpu.power_w / gpu.power_limit_w * 100, '% of configured power limit') : 'Power effort unavailable';
      set('effort', `${online ? '' : 'Last known: '}${effort} · Fan: ${number(gpu.fan_pct, '%')}. Power effort is a load indicator, not study progress.`);
      set('job', `GPU study ${online ? 'state' : 'last state'}: ${job.state || 'unknown'} · Queue permission: ${job.enabled ? 'enabled' : 'disabled'} · Completed this monitor session: ${job.completed ?? 0}`);
      const result = job.last_result;
      set('result', result ? `Last CUDA completion: ${result.paths_completed} paths · ${number(result.elapsed_seconds, ' seconds')} · ${result.cpu_parity_paths} CPU comparison paths · ${number(result.peak_allocated_bytes / 1048576, ' MB peak tensors')} · ${result.evidence}. Results require review.` : 'No completed GPU study reported by this monitor session yet.');
      const command = monitor.command;
      const age = command ? Date.now() / 1000 - command.issued : Infinity;
      const pending = command && command.ack === null && age >= 0 && age < 120;
      set('command', command ? `Latest GPU request: ${command.action} · ${command.ack || (pending ? 'pending acknowledgement' : 'expired without acknowledgement')}` : 'GPU controls are ready when CUDA is available on the connected desktop.');
      buttons.forEach(button => { button.disabled = !online || (button.value !== 'gpu_stop' && (job.cuda_available !== true || Boolean(pending))); });
      const body = card.querySelector('[data-monitor-processes]');
      body.replaceChildren();
      for (const process of (sample.processes || [])) {
        const row = document.createElement('tr');
        for (const value of [process.name, process.pid, number(process.cpu_seconds), number(process.ram_mb), number(process.gpu_memory_mb)]) {
          const cell = document.createElement('td');
          cell.textContent = String(value);
          row.append(cell);
        }
        body.append(row);
      }
      if (!body.children.length) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 5;
        cell.textContent = 'Process readings unavailable.';
        row.append(cell);
        body.append(row);
      }
      set('notices', ['CPU temperature: ' + number(hardware.cpu_temp_c, ' °C'), ...(sample.errors || [])].join(' · '));
    } catch (error) {
      set('status', 'Hardware status unavailable; displayed readings may be stale');
      workerButtons.forEach(button => { button.disabled = true; });
      if (worker) worker.querySelector('[data-worker-status]').textContent = 'Worker connection unavailable; displayed observations may be stale';
      buttons.forEach(button => { button.disabled = true; });
    } finally {
      clearTimeout(timeout);
      busy = false;
    }
  };
  update();
  setInterval(update, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) update(); });
})();
