const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('jsdom');
const scripts = JSON.parse(fs.readFileSync(0, 'utf8'));
const requests = [];
const dom = new JSDOM(fs.readFileSync(process.argv[2], 'utf8'), {
    runScripts: 'dangerously', url: 'http://localhost/',
    beforeParse(w) {
        w.fetch = async (url, options) => {
            requests.push([new URL(url).pathname, options.body]);
            return {ok: true};
        };
        w.ResizeObserver = class { observe() {} disconnect() {} };
    }
});
const w = dom.window;
try {
    const open = w.document.getElementById('open-skills');
    open.click();
    open.click();
    assert.equal(open.disabled, true);
    assert.equal(requests.filter(([url]) => url === '/open-skill-window').length, 1);
    w.skill_window_opened();
    assert.equal(open.disabled, false);

    const lesson = {section: 1, action: 'Buy', points: {dance: 20}, choices: []};
    w.UL_SET_GL_SUGGESTIONS(lesson, false);
    const drawer = w.document.getElementById('lesson-drawer');
    assert.equal(drawer.hidden, true);
    w.UL_SET_GL_SUGGESTIONS(lesson, true);
    assert.equal(drawer.hidden, false);
    w.UL_SET_GL_SUGGESTIONS(null, false);
    assert.equal(drawer.hidden, true);
    assert.equal(w.document.getElementById('open-grand-live').hidden, true);

    const button = w.document.createElement('button');
    button.id = 'launcherRun';
    w.document.body.append(button);
    w.navigator.sendBeacon = (url, body) => {
        requests.push([new URL(url).pathname, body]);
        return true;
    };
    w.setLauncherStatus = () => {};
    new w.Function(scripts.bridge)('this-window');
    const readSelection = new w.Function(scripts.selection);
    w.updateLauncherRating = w.loadLauncherData = () => true;
    let selectedStyle;
    w.getLauncherSelection = (career, fallback, entries, capabilities) => {
        assert.equal(capabilities.soloSimulation, true);
        return {style: selectedStyle || fallback, simulationMode: 'solo'};
    };
    assert.equal(readSelection('first', 'NIGE').simulationMode, 'solo');
    assert.equal(readSelection('first', 'NIGE').style, 'NIGE');
    assert.equal(readSelection('first', 'SEN').style, 'NIGE');
    selectedStyle = 'OI';
    assert.equal(readSelection('first', 'SEN').style, 'OI');
    selectedStyle = null;
    assert.equal(readSelection('second', 'SASI').style, 'SASI');
    const status = new w.Function(scripts.status);
    requests.length = 0;
    w.ulSkillWindowRun();
    w.ulSkillWindowRun();
    assert.equal(button.disabled, true);
    status('running');
    assert.equal(button.disabled, false);
    w.ulSkillWindowStop();
    w.ulSkillWindowStop();
    status('running');
    assert.equal(button.disabled, true);
    status('stopped');
    assert.equal(button.disabled, false);
    w.dispatchEvent(new w.Event('pagehide'));
    assert.deepEqual(requests, [
        ['/rerun-skill-simulation', 'this-window'],
        ['/stop-skill-simulation', 'this-window'],
        ['/stop-skill-simulation', 'this-window'],
    ]);
} finally {
    w.close();
}
