// Exercise the actual result-card handlers without requiring a browser install.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function fixture(stale = false, airflow = null) {
  const elements = {}, requests = [], charts = [], exports = [], timers = [], scenes = [], shown = [], focused = [], updates = [], bars = [], marks = [];
  const element = id => elements[id] ||= {
    value: '0', classList: {hidden: false, toggle(name, value) {this[name] = value;}}, textContent: '', isConnected: true,
    width: 900, height: 500, fills: 0, style: {},
    getBoundingClientRect() {return {left: 0, top: 0, width: 900, height: 500};},
    addEventListener() {},
    getContext() { return {clearRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, closePath() {}, stroke() {}, fillText() {}, fill: () => this.fills++}; },
  };
  const airRequests = [], sections = [];
  const context = vm.createContext({
    window: {},
    $: element, $$: selector => selector === '#trView button' ? ['top', 'bottom', 'slice', '3d'].map(view => {const e = element('#trView-' + view); e.dataset = {view}; return e;}) : [], S: {path: 'board.thermal.json'},
    fmt: (x, n) => Number(x).toFixed(n),
    esc: String,
    Charts: {line: (el, data) => charts.push(data), csv: (...args) => exports.push(args)},
    colorBar: (key, options, host) => bars.push({key, options, host}),
    colorBarMark: (key, value, host) => marks.push({key, value, host}),
    api: (route, args) => new Promise((resolve, reject) => requests.push({route, args, resolve, reject})),
    setTimeout: fn => timers.push(fn),
    URLSearchParams,
    fetch: url => new Promise(resolve => airRequests.push({url, resolve: buffer => resolve({ok: true, arrayBuffer: async () => buffer})})),
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../kitherm/web/analysis_ui.js'), 'utf8'), context);
  const V = {
    resultsScene: (buffer, opts) => ({index: buffer.index, userData: {lo: opts.range.lo, hi: opts.range.hi, palette: opts.palette}, scale: {y: 1}, children: [], add(c) {this.children.push(c);}, remove(c) {this.children = this.children.filter(x => x !== c);}}), temperatureColor: () => [0, 0, 255],
    parseAir: buffer => ({head: buffer.head}),
    airSliceGroup: (buffer, opts) => {const section = {userData: {}, traverse() {}, buffer, opts}; sections.push(section); return section;},
    hitAirValue: () => 26.5,
    updateResultsTemperatures: (g, values) => updates.push(values[0]),
    hitTemperature: () => 27,
    createViewer: (host, opts) => {context.hover = opts.onHover; return {show: (g, opts) => shown.push({index: g.index, refit: opts.refit}), render() {}, dispose() {}, top: () => focused.push('top'), bottom: () => focused.push('bottom'), focus: g => focused.push(g.index)};},
  };
  context.v3 = async () => V;
  context.testScene = (project, name, index, range, temperaturesOnly = false) =>
    new Promise((resolve, reject) => scenes.push({index, temperaturesOnly, reject,
      resolve: () => resolve({buffer: {index, byteLength: 4}, values: [25 + index], V})}));
  vm.runInContext(`anaShell = () => {}; wireStudyRow = () => {}; transientScene = testScene;
    AN.case = 'baseline'; AN.open = 'transient';
    AN.data = {results: {transient: {
      stale: ${stale}, seconds: 1, capacity_J_K: 2, final_reference_difference_K: 3,
      airflow_model: ${JSON.stringify(airflow)}, frames_file: 'transient_test.npy',
      frame_times_s: [0, 1, 2], temperature_range_C: [25, 30],
      rows: [0, 1, 2].map(t => ({time_s: t, power_W: t < 1 ? 2 : 0,
        T_min_C: 25, T_max_C: 25+t, T_mean_C: 25+t/2, energy_J: t,
        sources: {Q1: 25+t}}))
    }}}; cardTransient();`, context);
  const frame = i => ({xy: [0, 0, 1, 0, 0, 1], T: [25+i, 25+i, 25+i], time_s: i, T_min: 25+i, T_max: 25+i});
  return {element, requests, charts, exports, timers, frame, scenes, shown, focused, updates, bars, marks, context, airRequests, sections};
}
const flush = () => new Promise(resolve => setImmediate(resolve));

for (const model of ['fixed_velocity', 'fixed_h_transient_air']) {
test(`${model} air sections follow time and controls, share cached playback, and show air hover values`, async () => {
  const f = fixture(false, model); await flush(); f.scenes[0].resolve(); await flush();
  assert.match(f.element('#transientResults').innerHTML, /id="trAirPlane"/);
  const payload = index => ({byteLength: 128, head: {T_min: 25, T_max: 25 + index,
    air_temperature_range_C: [24, 29], label: 'along flow', unit: '°C'}});
  let q = new URL(f.airRequests[0].url, 'http://localhost').searchParams;
  assert.equal(q.get('transient_index'), '0'); assert.equal(q.get('plane'), 'along');
  f.airRequests[0].resolve(payload(0)); await flush();
  assert.equal(f.sections.length, 1);
  assert.deepEqual([f.sections[0].opts.lo, f.sections[0].opts.hi], [24, 29]);
  f.context.hover({object: {userData: {air: true, unit: '°C'}}});
  assert.equal(f.element('#tr3dHover').textContent, 'Air: 26.50 °C');
  assert.equal(f.bars.find(b => b.key === 'air' && b.options).host, f.element('#tr3d'));
  f.element('#trSlider').value = '1'; f.element('#trSlider').oninput(); await flush();
  f.scenes.find(s => s.index === 1).resolve();
  f.airRequests.find(a => new URL(a.url, 'http://localhost').searchParams.get('transient_index') === '1').resolve(payload(1));
  await flush();
  assert.match(f.element('#trAirNote').textContent, /Air at 1.000 s/);
  assert.deepEqual([f.sections.at(-1).opts.lo, f.sections.at(-1).opts.hi], [24, 29]);
  const before = f.airRequests.length;
  f.element('#trAirOwn').checked = false; f.element('#trAirOwn').onchange(); await flush();
  assert.equal(f.airRequests.length, before);
  assert.deepEqual([f.sections.at(-1).opts.lo, f.sections.at(-1).opts.hi], [25, 30]);
  f.element('#trAirPlane').value = 'level'; f.element('#trAirLevel').value = '2'; f.element('#trAirPlane').onchange(); await flush();
  q = new URL(f.airRequests.at(-1).url, 'http://localhost').searchParams;
  assert.equal(q.get('plane'), 'level'); assert.equal(q.get('pos'), '2');
  f.airRequests.at(-1).resolve(payload(1)); await flush();
  f.element('#trAirPlane').value = 'off'; f.element('#trAirPlane').onchange(); await flush();
  assert.equal(f.element('#trAirNote').textContent, 'Air section off.');
});
}

test('mesh transient air is labeled as a fixed reference and obsolete air responses are discarded', async () => {
  const f = fixture(false, 'fixed_h'); await flush(); f.scenes[0].resolve(); await flush();
  f.element('#trAirPlane').value = 'level'; f.element('#trAirPlane').onchange(); await flush();
  const payload = {byteLength: 128, head: {T_min: 25, T_max: 27, label: 'horizontal', unit: '°C'}};
  f.airRequests[1].resolve(payload); await flush();
  assert.match(f.element('#trAirNote').textContent, /Fixed reference air/);
  assert.equal(f.sections.length, 1);
  f.airRequests[0].resolve(payload); await flush();
  assert.equal(f.sections.length, 1);
  assert.equal(f.sections[0].buffer.head.label, 'horizontal');
});

test('transient 3D uses the shared inset legend and reserves the bottom legend for maps', async () => {
  const f = fixture(); await flush(); f.scenes[0].resolve(); await flush();
  assert.match(f.element('#transientResults').innerHTML, /id="trLegend" class="legend hidden"/);
  let bar = f.bars.at(-1);
  assert.equal(bar.host, f.element('#tr3d'));
  assert.deepEqual([bar.key, bar.options.title, bar.options.lo, bar.options.hi], ['main', '°C', 25, 30]);
  assert.equal(bar.options.paint(0.5), 'rgb(0,0,255)');
  f.context.hover({});
  assert.equal(f.marks.at(-1).value, 27);
  assert.equal(f.marks.at(-1).host, f.element('#tr3d'));
  f.context.hover(null);
  assert.equal(f.marks.at(-1).value, null);
  f.element('#trAuto').checked = false;
  f.element('#trLo').value = '26'; f.element('#trHi').value = '29';
  f.element('#trHi').onchange(); await flush();
  bar = f.bars.at(-1);
  assert.deepEqual([bar.options.lo, bar.options.hi, bar.options.clampLo, bar.options.clampHi], [26, 29, true, true]);
  f.element('#trView-top').onclick(); await flush();
  assert.equal(f.element('#trLegend').classList.hidden, false);
  f.requests[0].resolve(f.frame(0)); await flush();
  f.element('#trView-3d').onclick(); await flush();
  assert.equal(f.element('#trLegend').classList.hidden, true);
  f.element('#trSlider').value = '1'; f.element('#trSlider').oninput(); await flush();
  f.scenes[1].resolve(); await flush();
  assert.deepEqual([f.bars.at(-1).options.lo, f.bars.at(-1).options.hi], [26, 29]);
});

test('shared colour bar renders inside the supplied viewer and retains its steady-state default', () => {
  const node = () => ({children: [], dataset: {}, style: {}, classList: {add() {}, remove() {}},
    appendChild(child) {this.children.push(child);},
    querySelector(selector) {
      if (selector === '.cb-title') return {textContent: '', parentElement: this};
      if (selector === '.cb-mark') return this.mark ||= node();
      if (selector.includes(' .cb-title')) return null;
      return this.children.find(c => selector === '.v3d-cbars' ? c.className === 'v3d-cbars' : selector.includes(`data-k="${c.dataset.k}"`)) || null;
    },
    querySelectorAll() {return [];},
  });
  const steady = node(), transient = node();
  const context = vm.createContext({$: () => steady, document: {createElement: node}, esc: String, fmt: (v, n) => v.toFixed(n)});
  const app = fs.readFileSync(path.join(__dirname, '../kitherm/web/app.js'), 'utf8');
  vm.runInContext(app.slice(app.indexOf('function niceTicks('), app.indexOf('function mainBar3d(')), context);
  const options = {lo: 20, hi: 40, title: '°C', paint: t => `rgb(${t * 255},0,0)`};
  context.colorBar('main', options, transient);
  assert.equal(steady.children.length, 0);
  const bar = transient.children[0].children[0];
  assert.match(bar.innerHTML, /linear-gradient\(to top/);
  assert.match(bar.innerHTML, /40\.0/);
  context.colorBarMark('main', 30, transient);
  assert.equal(bar.mark.style.top, '50.00%');
  context.colorBar('main', options);
  assert.equal(steady.children[0].className, 'v3d-cbars');
});

test('power uses held steps, CSV includes every row and source temperature', () => {
  const f = fixture(true);
  assert.deepEqual(Array.from(f.charts[1][0].x), [0, 1, 1, 2, 2]);
  assert.deepEqual(Array.from(f.charts[1][0].y), [2, 2, 0, 0, 0]);
  f.element('#trCsv').onclick();
  const [name, columns, rows] = f.exports[0];
  assert.equal(name, 'transient_baseline.csv');
  assert.deepEqual(Array.from(columns), ['time_s', 'power_W', 'Tmin_C', 'Tmax_C', 'Tmean_C', 'stored_energy_J', 'Q1_Tmax_C']);
  assert.deepEqual(Array.from(rows[2]), [2, 0, 25, 27, 26, 2, 27]);
  assert.equal(f.requests.length, 0, 'stale results must not request maps');
  assert.deepEqual(Array.from(f.charts[0], s => s.name), ['Q1']);
});

test('power graph and CSV preserve independent ramps and step changes', () => {
  const f = fixture(true);
  vm.runInContext(`AN.data.results.transient.rows.forEach((v, i) => {
    v.source_power_W = {Q1: i, R1: i ? 0 : 2};
    v.source_power_before_W = {Q1: i, R1: i < 2 ? 2 : 0};
    v.power_W = v.source_power_W.Q1 + v.source_power_W.R1;
    v.power_before_W = v.source_power_before_W.Q1 + v.source_power_before_W.R1;
  }); cardTransient();`, f.context);
  const power = f.charts.at(-1);
  assert.deepEqual(Array.from(power, s => s.name), ['Total', 'Q1', 'R1']);
  assert.deepEqual(Array.from(power[1].y), [0, 1, 1, 2, 2]);
  assert.deepEqual(Array.from(power[2].y), [2, 2, 0, 0, 0]);
  assert.deepEqual(Array.from(power[0].y), [2, 3, 1, 2, 2]);
  f.element('#trCsv').onclick();
  assert.deepEqual(Array.from(f.exports[0][1]).slice(-2), ['Q1_power_W', 'R1_power_W']);
  assert.deepEqual(Array.from(f.exports[0][2][2]).slice(-2), [2, 0]);
});

test('3D playback reuses geometry, preloads values and skips the hidden 2D map', async () => {
  const f = fixture(); await flush();
  assert.equal(f.scenes[0].index, 0);
  assert.equal(f.scenes[0].temperaturesOnly, false);
  f.scenes[0].resolve(); await flush();
  assert.deepEqual(f.scenes.map(s => [s.index, s.temperaturesOnly]), [[0, false], [1, true], [2, true]]);
  assert.equal(f.requests.length, 0);
  assert.equal(f.element('#trMap').fills, 0);
  f.element('#trSlider').value = '2'; f.element('#trSlider').oninput();
  await flush(); assert.equal(f.scenes.length, 3, 'share the in-flight prefetch');
  f.scenes[2].resolve(); await flush();
  assert.deepEqual(f.updates, [25, 27]);
  assert.deepEqual(f.shown, [{index: 0, refit: true}], 'one geometry and camera fit');
  f.scenes[1].reject(new Error('prefetch failed')); await flush();
  assert.match(f.element('#trFrameInfo').textContent, /^2.000 s/);
  assert.doesNotMatch(f.element('#transientResults').innerHTML, /trFit|Surface temperature|Fit whole board/);
  assert.match(f.element('#transientResults').innerHTML, /Heat sources/);
  assert.match(f.element('#transientResults').innerHTML, /Temperature over time/);
  assert.match(f.element('#transientResults').innerHTML, /Power over time/);
  assert.match(f.element('#trSources').innerHTML, /27.000/);
  f.element('#trView-bottom').onclick(); await flush();
  assert.equal(f.requests[0].args.side, 'bottom');
  f.requests[0].resolve(f.frame(2)); await flush();
  assert.equal(f.element('#trMap').fills, 1);
  f.element('#trView-3d').onclick(); await flush();
  assert.equal(f.shown.length, 1, 'switching back preserves the scene and camera');
  assert.equal(f.element('#trMap').classList.hidden, true);
  assert.equal(f.element('#tr3dWrap').classList.hidden, false);
  assert.equal(f.scenes.filter(s => !s.temperaturesOnly).length, 1);
});

test('obsolete surface responses and errors cannot overwrite the selected step', async () => {
  const f = fixture(); await flush();
  f.element('#trView-top').onclick(); await flush();
  f.element('#trSlider').value = '2'; f.element('#trSlider').oninput(); await flush();
  f.requests[1].resolve(f.frame(2)); await flush();
  assert.match(f.element('#trTime').textContent, /2.000 s/);
  f.requests[0].reject(new Error('old request failed')); await flush();
  f.scenes[0].resolve(); await flush();
  assert.match(f.element('#trFrameInfo').textContent, /^2.000 s/);
  assert.equal(f.shown.length, 0);
  assert.equal(f.element('#trMap').fills, 1);
});

test('transient palettes, manual ranges and camera presets survive playback without rebuilding', async () => {
  const f = fixture(); await flush(); f.scenes[0].resolve(); await flush();
  const html = f.element('#transientResults').innerHTML;
  for (const control of ['Cross-section', 'trPalette', 'trAuto', 'trLo', 'trHi', 'trSliceSrc', 'trSliceAx', 'trSliceOffset', 'trSliceZ', 'tr3dZ', 'trTop', 'trBottom', 'trIso']) assert.ok(html.includes(control), control);
  f.element('#trPalette').value = 'viridis'; f.element('#trPalette').onchange(); await flush();
  assert.equal(f.context.S.tempPalette, 'viridis');
  f.element('#trAuto').checked = false; f.element('#trAuto').onchange();
  f.element('#trLo').value = '20'; f.element('#trHi').value = '40'; f.element('#trHi').onchange(); await flush();
  assert.equal(f.element('#trLo').disabled, false);
  assert.match(f.element('#trFrameInfo').textContent, /manual colour range: 20.00–40.00/);
  f.element('#trTop').onclick(); f.element('#trBottom').onclick(); f.element('#trIso').onclick();
  assert.deepEqual(f.focused, ['top', 'bottom', 0]);
  f.element('#tr3dZ').value = '5'; f.element('#tr3dZ').onchange(); await flush();
  f.element('#trSlider').value = '1'; f.element('#trSlider').oninput(); await flush();
  f.scenes[1].resolve(); await flush();
  assert.equal(f.shown.length, 1);
  assert.match(f.element('#trFrameInfo').textContent, /manual colour range: 20.00–40.00/);
  f.element('#trHi').value = '10'; f.element('#trHi').onchange(); await flush();
  assert.match(f.element('#trFrameInfo').textContent, /maximum greater/);
});

test('cross-section requests follow the selected component, axis, offset and time', async () => {
  const f = fixture();
  f.context.S.data = {board: {bbox: [0, 0, 40, 30], footprints: [{ref: 'Q1', box: [10, 12, 14, 12, 14, 16, 10, 16]}]}};
  await flush();
  f.element('#trSliceSrc').value = 'Q1'; f.element('#trSliceAx').value = 'x'; f.element('#trSliceOffset').value = '2';
  f.element('#trView-slice').onclick(); await flush();
  assert.deepEqual([f.requests[0].args.side, f.requests[0].args.axis, f.requests[0].args.pos], ['slice', 'x', 16]);
  const section = {axis: 'x', pos: 16, polys: [[0, 0, 1, 0, 1, 1, 0, 1]], T: [[25, 25, 25, 25]]};
  f.requests[0].resolve(section); await flush();
  assert.equal(f.element('#trSliceCtl').classList.hidden, false);
  assert.equal(f.element('#tr3dCtl').classList.hidden, true);
  assert.match(f.element('#trFrameInfo').textContent, /section x at 16.00/);
  assert.equal(f.element('#trMap').fills, 1);
  f.element('#trSlider').value = '1'; f.element('#trSlider').oninput(); await flush();
  assert.equal(f.requests.length, 3, 'share preloaded section at the selected plane');
  f.requests[1].resolve({...section, T: [[27, 27, 27, 27]]}); await flush();
  f.element('#trMap').onmousemove({clientX: 450, clientY: 250});
  assert.match(f.element('#trMapHover').textContent, /27.00 °C/);
  f.element('#trSliceAx').value = 'y'; f.element('#trSliceAx').onchange(); await flush();
  assert.deepEqual([f.requests[3].args.axis, f.requests[3].args.pos, f.requests[3].args.index], ['y', 14, 1]);
  f.requests[3].resolve({axis: 'y', pos: 14, polys: [], T: []}); await flush();
  f.element('#trMap').onmousemove({clientX: 450, clientY: 250});
  assert.equal(f.element('#trMapHover').textContent, '');
});

test('rapid pause and replay do not leave duplicate playback loops', async () => {
  const f = fixture(); await flush();
  f.scenes[0].resolve(); await flush();
  const play = f.element('#trPlay');
  play.onclick(); play.onclick(); play.onclick(); await flush();
  assert.equal(f.scenes.length, 3);
  f.scenes[1].resolve(); await flush();
  assert.equal(f.timers.length, 0);
  f.scenes[2].resolve(); await flush();
  assert.equal(f.timers.length, 1);
  assert.equal(play.textContent, 'Pause');
  play.onclick(); f.timers[0](); await flush();
  assert.equal(f.scenes.length, 3);
  assert.equal(play.textContent, 'Play');
});

test('frame cache shares requests, retries errors and evicts by memory and count', async () => {
  const calls = [];
  const context = vm.createContext({window: {}, $: () => ({addEventListener() {}})});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../kitherm/web/analysis_ui.js'), 'utf8'), context);
  context.fetchFrame = key => {calls.push(key); return key === 'fail' ? Promise.reject(new Error('failed')) : {buffer: new ArrayBuffer(4)};};
  const get = vm.runInContext('transientFrameCache(fetchFrame, 8)', context);
  const a = get('a'); assert.equal(get('a'), a); await a;
  await get('b'); await get('a'); await get('c'); await get('b');
  assert.deepEqual(calls, ['a', 'b', 'c', 'b']);
  await assert.rejects(get('fail')); await assert.rejects(get('fail'));
  assert.equal(calls.filter(k => k === 'fail').length, 2);
  const countGet = vm.runInContext('transientFrameCache(fetchFrame, 1024)', context);
  for (let i = 0; i < 13; i++) await countGet(i);
  const before = calls.length; await countGet(0);
  assert.equal(calls.length, before + 1);
});

function setupFixture(voxel = false) {
  const elements = {}, groups = {}, changes = [];
  const el = (dataset = {}) => ({dataset, value: '', validity: '', disabled: false,
    classList: {toggle() {}}, setCustomValidity(v) {this.validity = v;},
    reportValidity() {return !this.validity;}});
  groups['#timeMode button'] = ['steady', 'transient'].map(mode => el({mode}));
  groups['[data-cap]'] = [el({cap: '1', field: 'density'})];
  groups['[data-cap-preset]'] = [el({capPreset: '1'})];
  const context = vm.createContext({
    S: {proj: {ambient_C: 22, solver: {study: {type: 'coupling'}},
      materials: {copper_k: 400, dielectric_k: {core: 0.3}, via_fill_k: 0, pth_fill_k: 58},
      sources: [{ref: 'Q1', body_model: {solids: [{id: 'die', name: 'Die', material: 'Silicon', k: 148},
        {id: 'skip', role: 'ignore'}]}, attach: {k: 58}}, {ref: 'R1', body: {k: 1}, attach: {k: 58}}]},
      data: {board: {stackup: [{type: 'copper', name: 'top'}, {type: 'dielectric', name: 'core'}]},
        materials: {Copper: 400, FR4: 0.3, Silicon: 148, 'Air (still)': 0.026, 'SAC305 solder': 58},
        material_heat_capacity: {Copper: [8960,385], FR4: [1850,1200], Silicon: [2330,700],
          'Air (still)': [1.2,1005], 'SAC305 solder': [7400,230]},
        capacity_defaults: {copper: 'Copper', dielectric: 'FR4', source: 'FR4', attach: 'SAC305 solder',
          via_fill: 'Air (still)', pth_fill: 'SAC305 solder'}}},
    $: id => elements[id] ||= el(), $$: selector => groups[selector] || [],
    esc: String, fr: (label, html) => label + html,
    matOptionsHtml: fn => ['Copper','FR4','Silicon','Air (still)','SAC305 solder'].map(fn).join(''),
    changed: () => changes.push(true), renderStep3() {}, isVoxel: () => voxel,
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../kitherm/web/transient_setup.js'), 'utf8'), context);
  return {context, elements, groups, changes, run: s => vm.runInContext(s, context)};
}

test('boundary time mode preserves the steady analysis and transient inputs', () => {
  const f = setupFixture();
  f.run("setTimeMode('transient')");
  assert.equal(f.context.S.proj.solver.study.type, 'transient');
  assert.equal(f.elements['#trInitial'].value, 22);
  const duration = f.elements['#trDuration']; duration.value = '120'; duration.onchange({target: duration});
  const schedule = f.elements['#trSchedule'];
  schedule.value = '0, nope'; schedule.onchange({target: schedule});
  assert.match(schedule.validity, /two numbers/);
  assert.equal(f.context.S.proj.solver.study.transient.schedule.length, 1);
  schedule.value = '0, 1\n10, 0'; schedule.onchange({target: schedule});
  assert.equal(schedule.validity, '');
  assert.equal(f.context.S.proj.solver.study.transient.schedule[1].factor, 0);
  f.run("setTimeMode('steady'); setTimeMode('transient')");
  assert.equal(f.context.S.proj.solver.study.steady_type, 'coupling');
  assert.equal(f.elements['#trDuration'].value, 120);
  assert.equal(f.elements['#trSchedule'].value, '0, 1\n10, 0');
  f.run("setTimeMode('steady')");
  assert.equal(f.context.S.proj.solver.study.type, 'coupling');
  const vx = setupFixture(true); vx.run("setTimeMode('transient'); renderTimeConditions()");
  assert.equal(vx.context.S.proj.solver.study.type, 'transient');
  assert.equal(vx.groups['#timeMode button'][1].disabled, false);
});

test('independent source schedules support ramps, mixed transitions and shared fallback', () => {
  const f = setupFixture(); f.run("setTimeMode('transient')");
  const select = f.elements['#trScheduleSource'], override = f.elements['#trScheduleOverride'];
  const input = f.elements['#trSchedule'];
  assert.equal(f.elements['#trInterpolation'], undefined);
  const o = f.context.S.proj.solver.study.transient;
  input.value = '0, 1\n10, 0'; input.onchange({target: input});
  select.value = 'Q1'; select.onchange();
  assert.equal(input.disabled, true);
  override.checked = true; override.onchange({target: override});
  assert.equal(input.disabled, false);
  input.value = '0, 0, linear\n5, 1, step\n10, 0'; input.onchange({target: input});
  assert.equal(input.validity, '');
  assert.equal(o.source_schedules.Q1.interpolation, 'step');
  assert.equal(o.source_schedules.Q1.schedule[0].interpolation, 'linear');
  assert.equal(o.source_schedules.Q1.schedule[1].interpolation, 'step');
  assert.equal(o.schedule[0].factor, 1, 'source edit must not change shared schedule');
  select.value = 'R1'; select.onchange();
  assert.equal(input.disabled, true);
  assert.equal(input.value, '0, 1\n10, 0');
  select.value = 'Q1'; select.onchange();
  assert.equal(input.value, '0, 0, linear\n5, 1, step\n10, 0');
  for (const invalid of ['', '1, 0', '0, -1', '0, 1\n0, 0', '0, 1\n301, 0', '0, 0, cubic']) {
    input.value = invalid; input.onchange({target: input});
    assert.notEqual(input.validity, '', invalid);
    assert.equal(o.source_schedules.Q1.schedule.length, 3);
  }
  override.checked = false; override.onchange({target: override});
  assert.equal(o.source_schedules.Q1, undefined);
  assert.equal(input.disabled, true);
  assert.equal(input.value, '0, 1\n10, 0');
});

test('legacy ramp defaults are visible per event and survive editing and source overrides', () => {
  const f = setupFixture(); f.run("setTimeMode('transient')");
  const o = f.context.S.proj.solver.study.transient;
  o.interpolation = 'linear';
  o.schedule = [{time_s: 0, factor: 0}, {time_s: 5, factor: 1, interpolation: 'step'}, {time_s: 10, factor: 0}];
  f.run('renderPowerSchedule()');
  const input = f.elements['#trSchedule'];
  assert.equal(input.value, '0, 0, linear\n5, 1, step\n10, 0, linear');
  assert.equal(o.interpolation, 'linear', 'rendering must preserve saved behaviour');
  const select = f.elements['#trScheduleSource'], override = f.elements['#trScheduleOverride'];
  select.value = 'Q1'; select.onchange();
  override.checked = true; override.onchange({target: override});
  assert.equal(input.value, '0, 0, linear\n5, 1, step\n10, 0, linear');
  input.onchange({target: input});
  assert.equal(o.source_schedules.Q1.interpolation, 'step');
  assert.equal(o.source_schedules.Q1.schedule[0].interpolation, 'linear');
  assert.equal(o.interpolation, 'linear', 'editing an override must preserve the shared schedule');
  input.value = '0, 0\n10, 1'; input.onchange({target: input});
  assert.equal(o.source_schedules.Q1.schedule[0].interpolation, undefined);
  assert.equal(o.source_schedules.Q1.interpolation, 'step', 'omitted transitions now default to steps');
});

test('General solve follows boundary time dependence without changing it', async () => {
  const f = setupFixture();
  const buttons = ['general', 'coupling', 'network', 'sweep'].map(t => ({
    dataset: {t}, classList: {toggle(name, on) {this[name] = on;}}
  }));
  f.groups['#studySeg button'] = buttons;
  Object.assign(f.context, {
    feat: () => false, offNotice: () => '', wireOffFix() {}, airMethod: () => 'quick',
    airOn: () => false,
  });
  const source = fs.readFileSync(path.join(__dirname, '../kitherm/web/app.js'), 'utf8');
  vm.runInContext(source.slice(source.indexOf('const STUDY_HINT ='), source.indexOf('async function startJob(')), f.context);
  f.run("setTimeMode('transient')");
  await f.run('renderStudy()');
  assert.equal(buttons[0].classList.on, true);
  assert.equal(buttons[0].disabled, false);
  assert.ok(buttons.slice(1).every(b => b.disabled && !b.classList.on));
  buttons[0].onclick();
  assert.equal(f.context.S.proj.solver.study.type, 'transient');
  assert.match(f.elements['#runPlan'].textContent, /transient time steps/);
  f.run("setTimeMode('steady')");
  await f.run('renderStudy()');
  assert.ok(buttons.every(b => !b.disabled));
  assert.equal(buttons[1].classList.on, true);
  buttons[0].onclick();
  assert.equal(f.context.S.proj.solver.study.type, 'general');
});

test('airflow thermal transients remain available through General solve', async () => {
  for (const [method, airMethod] of [['mesh', 'simulation'], ['mesh', 'frozen'], ['voxel', 'simulation']]) {
    const f = setupFixture();
    const buttons = ['general', 'coupling', 'network', 'sweep'].map(t => ({
      dataset: {t}, classList: {toggle(name, on) {this[name] = on;}}
    }));
    f.groups['#studySeg button'] = buttons;
    f.context.S.proj.method = method;
    f.context.S.proj.airflow = {enabled: true, method: airMethod};
    Object.assign(f.context, {
      feat: () => false, offNotice: () => '', wireOffFix() {}, airMethod: () => airMethod,
      airOn: () => true, airMode: () => 'fan', voxNoGpu: () => false,
    });
    const source = fs.readFileSync(path.join(__dirname, '../kitherm/web/app.js'), 'utf8');
    vm.runInContext(source.slice(source.indexOf('const STUDY_HINT ='), source.indexOf('async function startJob(')), f.context);
    f.run("setTimeMode('transient')");
    await f.run('renderStudy()');
    assert.equal(buttons[0].disabled, false);
    assert.ok(buttons.slice(1).every(b => b.disabled));
    assert.equal(f.elements['#solveBtn'].disabled, false);
    const plan = f.elements['#runPlan'].innerHTML || f.elements['#runPlan'].textContent;
    assert.match(plan, /transient time steps/);
    assert.doesNotMatch(f.elements['#studyHint'].innerHTML || '', /warnc/);
    assert.match(f.elements['#timeModeHint'].textContent, /Mesh airflow.*reference cooling/);
    assert.match(f.elements['#timeModeHint'].textContent, /Voxel airflow.*reference velocity/);
  }
});

test('material controls persist per-assignment properties and volume overrides', () => {
  const f = setupFixture();
  const rows = f.run('capacityAssignments()');
  assert.deepEqual(Array.from(rows, r => r.key), ['copper','dielectric:core','via_fill','pth_fill',
    'solid:Q1:die','attach:Q1','source:R1','attach:R1']);
  assert.equal(f.run('capacityPreset(capacityAssignments()[2])'), 'Air (still)');
  assert.equal(f.run('capacityPreset(capacityAssignments()[4])'), 'Silicon');
  f.run('renderMaterialCapacity()');
  const preset = f.groups['[data-cap-preset]'][0]; preset.value = 'Silicon'; preset.onchange();
  const record = f.context.S.proj.materials.heat_capacity['dielectric:core'];
  assert.equal(record.specific_heat, 700);
  assert.equal(f.context.S.proj.materials.dielectric_k.core, 148);
  const density = f.groups['[data-cap]'][0]; density.value = '2500'; density.onchange();
  assert.equal(record.density, 2500);
  density.validity = 'invalid'; density.value = '-1'; density.onchange();
  assert.equal(record.density, 2500);
  const bodies = f.elements['#trBodies']; bodies.value = 'die, 2330, -1'; bodies.onchange({target: bodies});
  assert.match(bodies.validity, /positive/);
  bodies.value = 'die, 2330, 700'; bodies.onchange({target: bodies});
  assert.equal(bodies.validity, '');
  assert.deepEqual(Array.from(f.context.S.proj.solver.study.transient.bodies.die), [2330,700]);
});

function resultsFixture(type = 'general') {
  const elements = {}, requests = [], rendered = [];
  const element = id => elements[id] ||= {value: 'baseline', innerHTML: '', hidden: false, addEventListener() {},
    classList: {toggle(name, on) { elements[id].hidden = on; }}};
  const context = vm.createContext({window: {}, $: element, $$: () => [],
    S: {path: 'board.thermal.json', proj: {solver: {study: {type}}}},
    esc: String, api: (route, args) => new Promise(resolve => requests.push({args, resolve})),
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../kitherm/web/analysis_ui.js'), 'utf8'), context);
  context.rendered = rendered;
  vm.runInContext(`cardTransient = () => rendered.push('transient');
    renderAnaCard = () => rendered.push('analysis');`, context);
  return {context, element, requests, rendered};
}

test('transient results replace the steady results and never enter the study menu', async () => {
  const f = resultsFixture();
  const first = vm.runInContext('anaLoad()', f.context);
  f.requests[0].resolve({results: {transient: {created: 1}}});
  assert.equal(await first, true);
  assert.equal(f.element('#steadyResults').hidden, true);
  assert.equal(f.element('#transientResults').hidden, false);
  assert.equal(f.element('#resBlend').hidden, true);
  assert.deepEqual(f.rendered, ['transient']);

  const second = vm.runInContext('anaLoad()', f.context);
  f.requests[1].resolve({results: {coupling: {created: 1}}});
  assert.equal(await second, false);
  assert.equal(f.element('#steadyResults').hidden, false);
  assert.equal(f.element('#transientResults').hidden, true);
  assert.equal(f.element('#transientResults').innerHTML, '');
  assert.equal(f.element('#resBlend').hidden, false);
  assert.match(f.element('#anaBtns').innerHTML, /Coupling matrix/);
  assert.doesNotMatch(f.element('#anaBtns').innerHTML, /Transient|data-k="transient"/);
});

test('transient mode shows its empty state and ignores an obsolete case response', async () => {
  const f = resultsFixture('transient');
  const old = vm.runInContext('anaLoad()', f.context);
  f.element('#caseSel').value = 'new-case';
  const current = vm.runInContext('anaLoad()', f.context);
  f.requests[1].resolve({results: {}});
  assert.equal(await current, true);
  f.requests[0].resolve({results: {transient: {created: 1}}});
  await old;
  assert.equal(vm.runInContext('AN.case', f.context), 'new-case');
  assert.equal(vm.runInContext('AN.data.results.transient', f.context), undefined);
  assert.deepEqual(f.rendered, ['transient']);
  assert.equal(f.element('#steadyResults').hidden, true);
});

// Import the real Three.js scene code: no WebGL/browser is required to test geometry.
test('temperature updates preserve geometry, cached frames, normals and hover values', async () => {
  const {pathToFileURL} = require('node:url');
  const V = await import(pathToFileURL(path.join(__dirname, '../kitherm/web/view3d.js')).href);
  let header = JSON.stringify({nodes: 3, triangles: 1, T_min: 25, T_max: 30});
  header += ' '.repeat((4 - header.length % 4) % 4);
  const buffer = new ArrayBuffer(4 + header.length + 36 + 12 + 12);
  new DataView(buffer).setUint32(0, header.length, true);
  new Uint8Array(buffer, 4, header.length).set(Buffer.from(header));
  const offset = 4 + header.length;
  new Float32Array(buffer, offset, 9).set([0, 0, 0, 1, 0, 0, 0, 1, 0]);
  const saved = new Float32Array(buffer, offset + 36, 3); saved.set([25, 26, 27]);
  new Uint32Array(buffer, offset + 48, 3).set([0, 1, 2]);
  const group = V.resultsScene(buffer, {range: {lo: 25, hi: 50}});
  const mesh = group.children[0], geometry = mesh.geometry, material = mesh.material;
  const normals = geometry.attributes.normal, position = geometry.attributes.position;
  const colors = Array.from(geometry.attributes.color.array);
  V.updateResultsTemperatures(group, new Float32Array([37, 38, 39]));
  assert.equal(mesh.geometry, geometry); assert.equal(mesh.material, material);
  assert.equal(geometry.attributes.normal, normals); assert.equal(geometry.attributes.position, position);
  assert.notDeepEqual(Array.from(geometry.attributes.color.array), colors);
  assert.deepEqual(Array.from(saved), [25, 26, 27], 'returning to cached initial frame must retain its temperatures');
  const hit = {object: mesh, face: {a: 0, b: 1, c: 2}, point: new V.THREE.Vector3().fromBufferAttribute(position, 0)};
  assert.equal(V.hitTemperature(group, hit), 37);
  V.updateResultsTemperatures(group, saved);
  assert.equal(V.hitTemperature(group, hit), 25);
  assert.throws(() => V.updateResultsTemperatures(group, [1]), /surface differs/);
});
