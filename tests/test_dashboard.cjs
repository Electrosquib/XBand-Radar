// Execute the real dashboard handlers against a small DOM/network test double.
// No browser, UI automation, external packages or running radio are required.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

(async () => {
  const elements = new Map();
  const context2d = new Proxy({}, {get: () => () => {}});
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      value: '', textContent: '', hidden: true, disabled: false, options: [], handlers: {},
      classList: {toggle() {}},
      addEventListener(type, handler) { this.handlers[type] = handler; },
      getBoundingClientRect: () => ({width: 400, height: 280}),
      getContext: () => context2d,
    });
    return elements.get(id);
  }
  let snapshot = {
    state: 'disconnected', error: null, config: {mode: 'hardware', lever_arm_m: [0, 0, 0]},
    chirps_per_second: 0, saved_chirps: null, free_bytes: 2**30, gnss_age_s: null,
    gnss: null, qualification: null, phase_test: null, maximum_chirp_gap_s: 0,
    conservative_speed_limit_m_s: 0, bridge: {running: false, exit_code: null},
    runtime: {python_bits: 32, recommended_image_pixels: 128, default_imaging_engine: 'numpy'},
    job: {status: 'idle'},
  };
  const requests = [];
  const context = vm.createContext({
    document: {body: {dataset: {page: 'collection'}}, getElementById: element},
    window: {devicePixelRatio: 1, addEventListener() {}},
    EventSource: class {}, setTimeout() {}, console,
    fetch: async (url, options) => {
      requests.push(url);
      if (url === '/api/device/configure') {
        snapshot = {...snapshot, config: JSON.parse(options.body)};
        // Reproduce the older backend: no job, runtime or bridge summaries.
        return {ok: true, json: async () => ({state: snapshot.state, config: snapshot.config})};
      }
      assert.equal(url, '/api/status');
      return {ok: true, json: async () => snapshot};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../Web App/static/dashboard.js'), 'utf8'), context);
  await new Promise(setImmediate);
  element('config-json').value = JSON.stringify({...snapshot.config, rx_gain_db: 35});
  await element('config-form').handlers.submit({preventDefault() {}});
  assert.equal(element('error').hidden, true, element('error').textContent);
  assert.equal(element('state').textContent, 'DISCONNECTED');
  assert.ok(requests.filter(url => url === '/api/status').length >= 2, 'Apply settings must refresh full status');
  assert.equal(element('connect').disabled, false);

  // A partial response must preserve known reconstruction/bridge activity.
  context.renderStatus({...snapshot, job: {status: 'running'}, bridge: {running: true, exit_code: null}});
  context.renderStatus({...snapshot, job: undefined, bridge: undefined});
  assert.equal(element('connect').disabled, true);
  assert.equal(element('bridge-state').textContent, 'Running');
  console.log('Dashboard regressions passed: Apply settings, partial snapshots, busy controls.');
})().catch(error => { console.error(error); process.exitCode = 1; });
