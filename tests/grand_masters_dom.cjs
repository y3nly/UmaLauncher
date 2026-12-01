const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('jsdom');

const turns = JSON.parse(fs.readFileSync(0, 'utf8'));
const dom = new JSDOM(fs.readFileSync(process.argv[2], 'utf8'), {
  runScripts: 'dangerously', url: 'http://localhost/',
  beforeParse(window) {
    window.fetch = async () => ({ok: true});
    window.ResizeObserver = class { observe() {} disconnect() {} };
  },
});
const {window} = dom;
function render(turn) {
  window.UL_UPDATE_DASHBOARD(turn, false);
  return window.document.querySelector('.modern-gm-panel');
}

function assertVisibleActionRewards(panel) {
  const actions = panel.querySelector('.modern-gm-actions');
  assert.ok(actions);
  assert.equal(actions.closest('details, [hidden]'), null);
  assert.deepEqual(Array.from(actions.children, item => item.textContent), ['Rest', 'Recreation', 'Race×2']);
  assert.equal(actions.lastElementChild.querySelector('img').alt, 'Yellow Skill Pts fragment');
}

try {
  const panel = render(turns.initial);
  let details = panel.querySelector('details.modern-gm-details');
  const summary = details.querySelector('summary');
  assert.equal(details.open, false);
  const board = panel.querySelector('.modern-gm-fragments');
  assert.equal(board.children.length, 8);
  assert.ok(!details.contains(board) || summary.contains(board));
  const count = Array.from(panel.querySelectorAll('span')).find(item => item.textContent === '3/8');
  assert.ok(count && (!details.contains(count) || summary.contains(count)));
  assertVisibleActionRewards(panel);
  for (const selector of ['.modern-gm-crystals', '.modern-gm-goddesses']) {
    const section = details.querySelector(selector);
    assert.ok(section && !summary.contains(section), selector);
  }

  summary.click();
  assert.equal(details.open, true);
  const next = render(turns.next);
  details = next.querySelector('details.modern-gm-details');
  assert.equal(details.open, true);
  assertVisibleActionRewards(next);
  assert.match(details.textContent, /Insight Lv\. 4/);
  details.querySelector('summary').click();
  assert.equal(details.open, false);
  assert.equal(render(turns.initial).querySelector('details').open, false);

  const fragmentsAndActions = render(turns.fragmentsAndActions);
  assert.equal(fragmentsAndActions.querySelector('.modern-gm-fragments').children.length, 8);
  assertVisibleActionRewards(fragmentsAndActions);
  assert.equal(fragmentsAndActions.querySelector('details'), null);
} finally {
  window.close();
}
