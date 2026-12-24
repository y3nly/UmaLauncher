const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('jsdom');
const html = fs.readFileSync(process.argv[2], 'utf8');
const dom = new JSDOM(html, {runScripts: 'dangerously', url: 'http://localhost/',
  beforeParse(w) {
    w.fetch = async () => ({ok: true, json: async () => ({})});
    w.ResizeObserver = class { observe() {} disconnect() {} };
  }});
const w = dom.window;
const catalog = {title: 'Event', outcomes: [1, 2].map(i => ({label: '', lines: [{text: `Catalog ${i}`}]}))};
const chain = {index: 0, packetIndex: 0, total: 2};
const text = () => w.document.getElementById('event-fallback').textContent;
w.UL_OPEN_EVENT_DRAWER({generation: 1, gametoraEvent: catalog, chain});
assert.match(text(), /Catalog 1/);
assert.equal(w.UL_SET_GAME_REWARDS({outcomes: [{lines: [{text: 'Game +20'}]}, null]}, 0), false);
assert.match(text(), /Catalog 1/);
w.UL_SET_GAME_REWARDS({outcomes: [{lines: [{text: 'Game +20'}]}, null]}, 1);
assert.match(text(), /Game \+20/);
assert.match(text(), /Catalog 2/);
assert.doesNotMatch(text(), /Catalog 1/);
w.UL_SET_GAMETORA_EVENT(catalog, {...chain, index: 1}, 1);
assert.doesNotMatch(text(), /Game \+20/);
w.UL_SET_GAMETORA_EVENT(catalog, chain, 1);
assert.match(text(), /Game \+20/);
w.UL_CLOSE_EVENT_DRAWER(1);
w.UL_OPEN_EVENT_DRAWER({generation: 2, gametoraEvent: catalog, chain});
assert.doesNotMatch(text(), /Game \+20/);
assert.equal(w.UL_SET_GAME_REWARDS({outcomes: []}, 2), false);
assert.match(text(), /Catalog 1/);
// Packet branches have separate headings and retain their own reward lines.
w.UL_SET_GAME_REWARDS({outcomes: [{lines: [
  {text: 'Branch 1', outcomeNumber: 1}, {text: 'Energy +20'},
  {text: 'Branch 2', outcomeNumber: 2}, {text: 'Energy -10'}
]}]}, 2);
const branches = w.document.querySelectorAll('.game-reward-outcome');
assert.equal(branches.length, 2);
assert.equal(branches[0].querySelector('.game-reward-heading').textContent, 'Branch 1');
assert.match(branches[0].textContent, /Energy \+20/);
assert.doesNotMatch(branches[0].textContent, /Energy -10/);
assert.equal(branches[1].querySelector('.game-reward-heading').textContent, 'Branch 2');
assert.match(branches[1].textContent, /Energy -10/);

const fragments = {outcomes: ['red', 'blue', 'yellow'].map((color, i) => ({
  label: ['Top', 'Mid', 'Bot'][i],
  lines: [{text: 'Skill points +4'}, {text: 'Gain a ' + color + ' fragment'},
    {text: '(random) Get Pure Passion: Progenitors and Guides status', owned: true}]
}))};
w.UL_CLOSE_EVENT_DRAWER(2);
w.UL_OPEN_EVENT_DRAWER({generation: 3, gametoraEvent: fragments});
assert.equal(w.document.querySelectorAll('.gametora-outcome').length, 3);
assert.doesNotMatch(text(), /Pure Passion/);
const fragmentIcons = () => Array.from(w.document.querySelectorAll('.event-fragment-icon'),
  img => img.getAttribute('src'));
const expectedSprites = [9040, 9041, 9042].map(id =>
  '/training-helper/assets/utx_ico_fragment_unknown_' + id + '.png');
assert.deepEqual(fragmentIcons(), expectedSprites);
w.UL_SET_GAME_REWARDS({outcomes: fragments.outcomes.map(outcome => ({
  label: 'In-game rewards',
  lines: outcome.lines.map(line => ({...line, text: line.text.replace('Gain a ', 'Gain a random ')}))
}))}, 3);
assert.deepEqual(fragmentIcons(), expectedSprites);
assert.match(text(), /Choice 2\/3 · Mid/);
assert.doesNotMatch(text(), /Pure Passion/);
// Losing the third-party frame must not discard the game's own event data.
const frameId = 'gametora-event-frame';
const frame = w.document.getElementById(frameId);
w.UL_GUARD_EVENT_FRAME(frameId, 1);
setTimeout(() => {
  assert.equal(frame.isConnected, false);
  assert.equal(w.UL_GUARD_EVENT_FRAME(frameId, 0), false);
  assert.deepEqual(fragmentIcons(), expectedSprites);
  assert.equal(w.UL_GUARD_EVENT_FRAME(frameId, 1000), true);
  assert.equal(w.document.getElementById(frameId), frame);
  assert.equal(w.UL_GUARD_EVENT_FRAME(frameId, 0), true);
  dom.window.close();
  console.log('Event source precedence and frame isolation passed');
}, 10);
