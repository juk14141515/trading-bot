// Exercise disconnect/reconnect/pending states without a browser or real gateway.
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

async function check(payload, unavailable = false) {
  const elements = new Map();
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, { textContent: '', hidden: false });
    return elements.get(selector);
  };
  const workerButtons = [{disabled: false}, {disabled: false}];
  const gpuButtons = [{disabled: false}];
  const card = {querySelector: element, querySelectorAll: () => gpuButtons};
  const worker = {querySelector: element, querySelectorAll: () => workerButtons};
  vm.runInNewContext(fs.readFileSync(process.argv[2] || 'new_ponder_site/static/site/js/pc_monitor.js', 'utf8'), {
    document: {hidden: false, querySelector: selector => selector === '[data-pc-monitor]' ? card : worker,
               addEventListener() {}},
    AbortController: class {constructor() {this.signal = {};} abort() {}},
    setTimeout: () => 1, clearTimeout() {}, setInterval() {}, Date, Number,
    fetch: async () => {if (unavailable) throw new Error('offline'); return {ok: true, json: async () => payload};}
  });
  await new Promise(resolve => setImmediate(resolve));
  return {elements, workerButtons, gpuButtons};
}

(async () => {
  const base = {online: false, seen: 1792987473, telemetry: {state: 'running'}, monitor: {online: false, sample: null}};
  let result = await check(base);
  assert(result.workerButtons.every(button => button.disabled));
  assert(result.elements.get('[data-worker-status]').textContent.includes('offline'));
  assert(!result.elements.get('[data-worker-recovery]').hidden);
  result = await check({...base, online: true});
  assert(result.workerButtons.every(button => !button.disabled));
  assert(result.elements.get('[data-worker-recovery]').hidden);
  result = await check({...base, online: true, command: {action: 'start', issued: Date.now()/1000, ack: null}});
  assert(result.workerButtons.every(button => button.disabled));
  assert(result.elements.get('[data-worker-command]').textContent.includes('pending acknowledgement'));
  result = await check({...base, online: true, command: {action: 'start', issued: Date.now()/1000-121, ack: null}});
  assert(result.workerButtons.every(button => !button.disabled));
  assert(result.elements.get('[data-worker-command]').textContent.includes('expired without acknowledgement'));
  result = await check({...base, online: true, command: {action: 'start', issued: Date.now()/1000, ack: 'accepted'}});
  assert(result.workerButtons.every(button => !button.disabled));
  assert(result.elements.get('[data-worker-command]').textContent.includes('does not confirm completion'));
  result = await check(base, true);
  assert(result.workerButtons.every(button => button.disabled));
  assert(result.gpuButtons.every(button => button.disabled));
  assert(result.elements.get('[data-worker-status]').textContent.includes('unavailable'));
  console.log('PASS: six worker status/control scenarios; no commands or network calls');
})().catch(error => {console.error(error); process.exitCode = 1;});
