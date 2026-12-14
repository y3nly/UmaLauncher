const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('jsdom');

const turns = JSON.parse(fs.readFileSync(0, 'utf8'));
const fetched = [];
const dom = new JSDOM(fs.readFileSync(process.argv[2], 'utf8'), {
  runScripts: 'dangerously', url: 'http://localhost/',
  beforeParse(window) {
    window.fetch = async (url, init) => {
      fetched.push({url: String(url), body: init?.body});
      return {ok: true};
    };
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
  assert.ok(panel.querySelector('.modern-gm-tree-row').contains(actions));
  const details = panel.querySelector('.modern-gm-details');
  if (details) assert.equal(actions.previousElementSibling, details);
  assert.equal(actions.closest('details, [hidden]'), null);
  assert.deepEqual(Array.from(actions.children, item => item.dataset.action), ['Rest', 'Recreation', 'Race']);
  assert.equal(actions.lastElementChild.querySelector('strong').textContent, '×2');
  assert.equal(actions.lastElementChild.querySelector('img').alt, 'Yellow Skill Pts fragment');
}

try {
  const panel = render(turns.initial);
  let details = panel.querySelector('details.modern-gm-details');
  const summary = details.querySelector('summary');
  assert.equal(details.open, true);
  const board = panel.querySelector('.modern-gm-fragments');
  assert.equal(board.children.length, 8);
  assert.equal(board.querySelectorAll('.modern-gm-empty').length, 5);
  assert.ok(!details.contains(board) || summary.contains(board));
  assert.equal(board.previousElementSibling.textContent, 'Insight Fragments');
  assert.equal(board.nextElementSibling.className, 'modern-gm-tree-row');
  assertVisibleActionRewards(panel);
  for (const selector of ['.modern-gm-crystals', '.modern-gm-goddesses']) {
    const section = details.querySelector(selector);
    assert.ok(section && !summary.contains(section), selector);
  }

  const goddessNames = details.querySelectorAll('.modern-gm-goddesses .modern-gm-goddess-name');
  assert.deepEqual(Array.from(goddessNames, name => [name.textContent, name.dataset.color]), [
    ['Byerley Turk', 'yellow'],
    ['Darley Arabian', 'red'],
    ['Godolphin Barb', 'blue'],
  ]);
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
  assert.equal(render(turns.initial).querySelector('details').open, false);
  const gmPosts = fetched.filter(item => item.url.endsWith('/gm-insight-tree'));
  assert.deepEqual(gmPosts.map(item => item.body), ['false']);

  window.UL_CONFIGURE({gmDetailsOpen: true});
  assert.equal(render(turns.initial).querySelector('details').open, true);
  window.UL_CONFIGURE({gmDetailsOpen: false});
  assert.equal(render(turns.initial).querySelector('details').open, false);
} finally {
  window.close();
}
