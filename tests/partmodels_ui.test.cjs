const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function fixture(dies, rows) {
  const elements = {}, updates = [];
  const context = vm.createContext({S: {}, $: id => elements[id] ||= {addEventListener() {}}, $$: () => [],
    esc: String, fmt: String, fr: (label, value) => label + value});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../kitherm/web/partmodels.js'), 'utf8'), context);
  context.capture = (_s, placements) => updates.push(JSON.parse(JSON.stringify(placements)));
  vm.runInContext('pmSetDies = capture; pmMatOptions = () => "";', context);
  const source = {ref: 'Q2', body_model: {split: {dies}, solids: []}};
  context.pmRenderDie(source, {rows});
  return {context, elements, updates, source};
}
const host = {id: 's1', name: 'TDSON', volume: 20, bbox: [-2.95, -2.575, 0, 2.95, 2.575, 1]};
const die = {id: 'die1', added: 'die', die_id: 'die1', host: 's1', size: [2.065, 1, .25],
  placement: {origin: [-.66, 0], bounds: [-2.95, -2.575, 2.95, 2.575], center: [-.66, 0]},
  bbox: [-1.6925, -.5, .125, .3725, .5, .375]};

test('adding a second die respects an off-centre paddle and preserves the first die', () => {
  const first = {id: 'die1', w: 2.065, l: 1, regions: [{id: 'r1', x: 0, y: .5, z: 0, w: .25, l: .25, t: .25}]};
  const f = fixture([first], [host, die]);
  f.elements['#pmDieAdd'].onclick();
  const result = f.updates.at(-1);
  assert.deepEqual(result[0], first);
  const next = result[1], cx = -.66 + (next.dx || 0), cy = next.dy || 0;
  assert.ok(cx - next.w / 2 >= -2.95 && cx + next.w / 2 <= 2.95, 'die must stay inside the package');
  assert.ok(Math.abs(cx + .66) >= (2.065 + next.w) / 2 || Math.abs(cy) >= (1 + next.l) / 2, 'dies must not overlap');
});

test('adding a second heat region keeps both regions editable and highlights their overlap', () => {
  const first = {id: 'die1', regions: [{id: 'region1', x: 0, y: 0, z: 0, w: .5, l: .25, t: .25}]};
  const f = fixture([first], [host, die]);
  f.elements['#pmRegionAdd'].onclick();
  f.source.body_model.split.dies = f.updates.at(-1);
  f.context.pmRenderDie(f.source, {rows: [host, die]});
  assert.equal(f.source.body_model.split.dies[0].regions.length, 2);
  assert.match(f.elements['#pmDie'].innerHTML, /overlaps Region 1/);
  assert.match(f.elements['#pmDie'].innerHTML, /overlaps Region 2/);
  f.source.body_model.split.dies[0].regions[1].x = .5;
  f.context.pmRenderDie(f.source, {rows: [host, die]});
  assert.doesNotMatch(f.elements['#pmDie'].innerHTML, /⚠ overlaps/);
});

test('a full package still adds an editable die without changing the existing die', () => {
  const full = {...die, size: [5.9, 5.15, .25], placement: {...die.placement, origin: [0, 0], center: [0, 0]}};
  const f = fixture([{id: 'die1', w: 5.9, l: 5.15}], [host, full]);
  f.elements['#pmDieAdd'].onclick();
  assert.equal(f.updates.length, 1);
  assert.equal(f.updates[0].length, 2);
  assert.equal(f.updates[0][0].w, 5.9);
  assert.equal(f.updates[0][1].w, 5.9);
  assert.equal(f.updates[0][1].dx, 0);
});

test('new dies inherit tab placement and respect the tab face bounds', () => {
  const tab = {...die, on: 'tab', size: [1, 1, .2], placement: {origin: [3, 5], center: [3, 5], bounds: [1, 3, 5, 7]}};
  const f = fixture([{id: 'die1', on: 'tab', attach_t: .05}], [host, tab]);
  f.elements['#pmDieAdd'].onclick();
  const next = f.updates[0][1];
  assert.equal(next.on, 'tab');
  assert.equal(next.attach_t, .05);
  assert.ok(next.dx || next.dy);
  assert.ok(Math.abs(next.dx) + next.w / 2 <= 2 && Math.abs(next.dy) + next.l / 2 <= 2);
});

test('adding a third die finds remaining space instead of overlapping the first', () => {
  const first = {id: 'die1', w: 2.065, l: 1};
  const f = fixture([first], [host, die]);
  const second = f.context.pmNewDie([first], {rows: [host, die]}, 'die2', 'Die 2');
  const resolvedSecond = {...die, id: 'die2', die_id: 'die2', on: 'pad',
    placement: {...die.placement, center: [-.66 + second.dx, second.dy]}};
  const third = f.context.pmNewDie([first, second], {rows: [host, die, resolvedSecond]}, 'die3', 'Die 3');
  assert.ok(third);
  for (const other of [die, resolvedSecond]) {
    assert.ok(Math.abs(-.66 + third.dx - other.placement.center[0]) >= (third.w + other.size[0]) / 2 ||
      Math.abs(third.dy - other.placement.center[1]) >= (third.l + other.size[1]) / 2);
  }
});

test('substrate placement is restricted to the substrate rather than the package outline', () => {
  const sub = {...die, on: 'substrate', size: [1, 1, .2],
    placement: {origin: [0, 0], center: [0, 0], bounds: [-1, -1, 1, 1]}};
  const f = fixture([{id: 'die1', on: 'substrate'}], [host, sub]);
  f.elements['#pmDieAdd'].onclick();
  assert.equal(f.updates.length, 1);
  assert.equal(f.updates[0][1].on, 'substrate');
});

test('die conflicts are named in the selector and editor and clear after moving', () => {
  const first = {id: 'die1', name: 'Controller'}, second = {id: 'die2', name: 'Power die'};
  const rows = [host, {...die, overlaps: ['die2']}, {...die, id: 'die2', die_id: 'die2', overlaps: ['die1']}];
  const f = fixture([first, second], rows);
  assert.match(f.elements['#pmDie'].innerHTML, /pm-region-conflict/);
  assert.match(f.elements['#pmDie'].innerHTML, /overlaps Power die/);
  assert.match(f.elements['#pmDie'].innerHTML, /⚠ Controller/);
  f.context.pmRenderDie(f.source, {rows: rows.map(r => ({...r, overlaps: []}))});
  assert.doesNotMatch(f.elements['#pmDie'].innerHTML, /pm-region-conflict|⚠/);
});

test('shared substrate follows the die and heat region editor', () => {
  const html = fs.readFileSync(path.join(__dirname, '../kitherm/web/index.html'), 'utf8');
  assert.ok(html.indexOf('id="pmSubstrate"') > html.indexOf('id="pmDie"'));
});

test('conflicting heat regions are red in the solid swatches and viewer colours', () => {
  const f = fixture([], []);
  f.context.S.pmRef = 'Q2';
  f.context.S.pmInfo.Q2 = {rows: [{id: 'a', overlaps: ['b']}, {id: 'b', overlaps: ['a']}]};
  f.context.groups = rows => rows.map(r => ({members: [r]}));
  vm.runInContext('pmGroups = groups;', f.context);
  const colours = f.context.pmSolidColours([{id: 'a'}, {id: 'b'}, {id: 'c'}]);
  assert.equal(colours.a, '#ef4444');
  assert.equal(colours.b, '#ef4444');
  assert.notEqual(colours.c, '#ef4444');
  const otherRows = [{id: 'a'}];
  f.context.S.proj = {sources: [{ref: 'Q3', body_model: {solids: otherRows}}]};
  f.context.S.pmInfo.Q3 = {rows: [{id: 'a'}]};
  assert.notEqual(f.context.pmSolidColours(otherRows).a, '#ef4444', 'conflicts belong to one part only');
});
