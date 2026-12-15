(() => {
  const card = document.querySelector('[data-research-lab]');
  if (!card) return;
  const buttons = [...card.querySelectorAll('button[name="action"]')];
  const set = (selector, value) => { card.querySelector(selector).textContent = value; };
  let inFlight = false;
  const update = async () => {
    if (inFlight || document.hidden) return;
    inFlight = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch('/api/research/pc', { credentials: 'same-origin', cache: 'no-store', signal: controller.signal });
      if (!response.ok) throw new Error('Status unavailable');
      const node = await response.json();
      const online = node.online === true;
      const telemetry = node.telemetry || {};
      const monitor = node.monitor || {};
      const gpu = monitor.sample?.gpu_job;
      set('[data-lab-status]', online ? '● PC connected' : monitor.online === true ? '● Hardware monitor connected · research supervisor offline' : '○ PC offline or last report expired');
      set('[data-lab-worker]', `${online ? '' : 'Last reported: '}${telemetry.state || 'Unknown'}`);
      set('[data-lab-gpu]', gpu
        ? `${monitor.online === true ? '' : 'Last reported: '}${gpu.state || 'idle'} · CUDA ${gpu.cuda_available ? 'available' : 'unavailable'}`
        : 'Previous test passed; live monitor pending');
      const reviews = telemetry.queue?.review_required;
      set('[data-lab-reviews]', Number.isInteger(reviews) && reviews >= 0 ? String(reviews) : 'Unknown');
      const date = new Date(Number(node.seen) * 1000);
      set('[data-lab-contact]', node.seen && Number.isFinite(date.getTime())
        ? `Last PC contact: ${date.toLocaleString()} (your local time).${online ? '' : ' Displayed values are last reported.'}`
        : 'No PC contact recorded yet.');
      const command = node.command;
      const pending = command && command.ack === null && Date.now() / 1000 - command.issued >= 0 && Date.now() / 1000 - command.issued < 120;
      set('[data-lab-command]', command ? `Latest request: ${command.action} · ${command.ack || (pending ? 'pending acknowledgement' : 'expired without acknowledgement')}`
        : 'Start, pause, resume or stop your research worker.');
      buttons.forEach(button => { button.disabled = !online || Boolean(pending); });
    } catch (error) {
      set('[data-lab-status]', 'Status unavailable — connection could not be verified');
      set('[data-lab-contact]', 'Any displayed worker values are last known. Refresh or sign in again if this continues.');
      buttons.forEach(button => { button.disabled = true; });
    } finally {
      clearTimeout(timeout);
      inFlight = false;
    }
  };
  card.querySelector('form').addEventListener('submit', () => {
    set('[data-lab-command]', 'Sending research request…');
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) update(); });
  update();
  setInterval(update, 15000);
})();
