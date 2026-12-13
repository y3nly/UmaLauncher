"""Tests for iframe timeout isolation, recovery budget reset, and GameTora DOM degradation."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import carrotjuicer
import horsium
from urllib3.exceptions import ReadTimeoutError


class HorsiumRecoveryTests(unittest.TestCase):
    def test_iframe_read_timeout_does_not_retire_healthy_modern_helper(self):
        helper_url = "http://127.0.0.1:3150/training-helper"
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.url = helper_url
        bw.threader = SimpleNamespace(should_stop=False)
        bw._opening_tab = False
        bw._started_session = True
        bw._automatic_recovery_attempts = 0
        bw._recovery_stop_logged = False
        bw._session_started_at = 0.0
        bw._recovery_exhausted_at = None
        bw.gametora_frame_ready = True

        in_frame = {"active": False}

        class _SwitchTo:
            def default_content(self):
                in_frame["active"] = False

            def frame(self, _frame):
                in_frame["active"] = True

        driver = Mock()
        driver.switch_to = _SwitchTo()
        driver.find_element.return_value = object()

        def fake_execute_script(script, *args):
            if in_frame["active"]:
                raise ReadTimeoutError(None, "http://localhost/execute", "iframe stalled")
            if "window.from_script" in script:
                return {"ready": True, "url": helper_url}
            return {"ok": True}

        driver.execute_script.side_effect = fake_execute_script
        bw.driver = driver
        bw._retire_driver = Mock()
        bw.init_browser = Mock()

        cj = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        cj.browser = bw
        cj.helper_url = "https://gametora.com/umamusume/training-event-helper?deck=test"

        # Iframe timeout must degrade gracefully without killing the healthy Modern helper.
        self.assertFalse(cj.ensure_modern_event_frame())
        bw._retire_driver.assert_not_called()
        bw.init_browser.assert_not_called()
        self.assertIs(bw.driver, driver)
        self.assertFalse(bw.gametora_frame_ready)

        # During cooldown, subsequent events skip the stalled iframe immediately.
        call_count_before = driver.execute_script.call_count
        self.assertFalse(cj.ensure_modern_event_frame())
        self.assertEqual(driver.execute_script.call_count, call_count_before)

        # Normal Modern dashboard commands keep working on the exact same browser session.
        self.assertEqual(bw.execute_script("return {ok: true};"), {"ok": True})
        bw._retire_driver.assert_not_called()

    def test_iframe_read_timeout_recovers_when_top_level_is_also_frozen(self):
        helper_url = "http://127.0.0.1:3150/training-helper"
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.url = helper_url
        bw.threader = SimpleNamespace(should_stop=False)
        bw._opening_tab = False
        bw._started_session = True
        bw._automatic_recovery_attempts = 0
        bw._recovery_stop_logged = False
        bw._session_started_at = 0.0
        bw._recovery_exhausted_at = None

        calls = {"count": 0}

        class _SwitchTo:
            def default_content(self):
                pass

            def frame(self, _frame):
                pass

        driver = Mock()
        driver.switch_to = _SwitchTo()
        driver.find_element.return_value = object()

        def fake_execute_script(script, *args):
            calls["count"] += 1
            if calls["count"] == 1 and "window.from_script" in script:
                return {"ready": True, "url": helper_url}
            raise ReadTimeoutError(None, "http://localhost/execute", "browser frozen")

        driver.execute_script.side_effect = fake_execute_script
        bw.driver = driver
        bw._retire_driver = Mock(side_effect=lambda: setattr(bw, "driver", None))
        bw.ensure_tab_open = Mock(return_value=True)

        result = bw.execute_script_in_frame("gametora-event-frame", "return 1;", timeout=1)
        self.assertIsNone(result)
        bw._retire_driver.assert_called_once()
        bw.ensure_tab_open.assert_called_once()

    def test_automatic_recovery_budget_resets_after_healthy_run_and_after_cooldown(self):
        helper_url = "http://127.0.0.1:3150/training-helper"
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.url = helper_url
        bw.threader = SimpleNamespace(should_stop=False)
        bw._opening_tab = False
        bw._started_session = True
        bw._automatic_recovery_attempts = 1
        bw._recovery_stop_logged = False
        bw._session_started_at = 100.0
        bw._recovery_exhausted_at = None
        bw.driver = None
        bw.init_browser = Mock(return_value=None)

        # Rapid second failure within cooldown pauses recovery (prevents crash-loops).
        with patch.object(horsium.time, "monotonic", return_value=110.0):
            self.assertIs(bw.ensure_tab_open(), False)
            bw.init_browser.assert_not_called()
            self.assertEqual(bw._recovery_exhausted_at, 110.0)

        # Once the cooldown expires, recovery is allowed again instead of staying bricked.
        with patch.object(
            horsium.time,
            "monotonic",
            return_value=110.0 + horsium.AUTOMATIC_RECOVERY_COOLDOWN_SECONDS + 1.0,
        ):
            bw.ensure_tab_open()
            bw.init_browser.assert_called_once()

        # A healthy session that stays alive past AUTOMATIC_RECOVERY_RESET_SECONDS resets the counter.
        bw._automatic_recovery_attempts = 1
        bw._recovery_stop_logged = True
        bw._session_started_at = 500.0
        healthy_driver = Mock()
        healthy_driver.execute_script.side_effect = [
            {"ready": True, "url": helper_url},
            "ok",
        ]
        bw.driver = healthy_driver
        with patch.object(
            horsium.time,
            "monotonic",
            return_value=500.0 + horsium.AUTOMATIC_RECOVERY_RESET_SECONDS + 1.0,
        ):
            self.assertEqual(bw.execute_script("return 'ok';"), "ok")
        self.assertEqual(bw._automatic_recovery_attempts, 0)
        self.assertFalse(bw._recovery_stop_logged)

    def test_gametora_scripts_degrade_cleanly_when_site_dom_changes(self):
        if not shutil.which("node"):
            self.skipTest("Node.js is required for DOM tests")
        if subprocess.run(["node", "-e", "require('jsdom')"], capture_output=True).returncode:
            self.skipTest("jsdom is not available")

        gametora_url = "https://gametora.com/umamusume/training-event-helper?deck=test"
        captured = {}

        # Capture the exact health-check JS passed by ensure_modern_event_frame.
        bw_health = Mock()
        bw_health.gametora_frame_ready = True
        bw_health._gametora_frame_retry_after = 0.0

        def capture_health(_frame_id, script, *args, **kwargs):
            captured["health"] = script
            return True

        bw_health.execute_script_in_frame.side_effect = capture_health
        cj = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        cj.browser = bw_health
        cj.helper_url = gametora_url
        self.assertTrue(cj.ensure_modern_event_frame())

        # Capture the exact viewer-configuration JS passed by setup_gametora_event_frame.
        bw_setup = Mock()
        fake_driver = Mock()
        setup_scripts = []

        def capture_setup(script, *args):
            setup_scripts.append(script)
            return True

        fake_driver.execute_script.side_effect = capture_setup
        bw_setup.run_in_frame.side_effect = lambda _fid, op, timeout=10: op(fake_driver)
        with (
            patch.object(carrotjuicer, "gametora_dark_mode"),
            patch.object(carrotjuicer, "gametora_remove_cookies_banner"),
            patch.object(carrotjuicer, "gametora_close_ad_banner"),
        ):
            carrotjuicer.setup_gametora_event_frame(bw_setup, gametora_url, timeout=1)
        captured["configure"] = next(
            s for s in setup_scripts if "allAtOnceCheckbox" in s
        )

        payload = {
            "health": captured["health"],
            "configure": captured["configure"],
            "url": gametora_url,
        }
        script = r"""
        const assert = require('node:assert/strict');
        const { JSDOM } = require('jsdom');
        const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const brokenLayouts = [
            '<html><body><div id="__next"><main>Redesigned layout without expected IDs</main></div></body></html>',
            '<html><body><div id="__next"><input id="allAtOnceCheckbox" type="checkbox" checked><div id="viewer-box-main"></div></div></body></html>',
            '<html><body><div>Cloudflare / empty shell</div></body></html>',
        ];
        for (const html of brokenLayouts) {
            const dom = new JSDOM(html, {
                runScripts: 'outside-only',
                url: data.url,
            });
            const w = dom.window;
            Object.defineProperty(w.performance, 'getEntriesByType', {
                value: () => [{ name: data.url }],
                configurable: true,
            });
            const run = (body, ...args) => w.Function(body).apply(w, args);
            assert.equal(run(data.health, data.url), false);
            assert.equal(run(data.configure), false);
            w.close();
        }
        """
        result = subprocess.run(
            ["node", "-e", script],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
