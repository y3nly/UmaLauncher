"""Regression tests for Chromium profile reservation and deterministic driver shutdown."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import carrotjuicer
import gametora_scripts as gt_scripts
import horsium
from urllib3.exceptions import ReadTimeoutError


class _FakeOptions:
    def __init__(self):
        self.args = []
        self.experimental = {}
        self.page_load_strategy = None
        self.binary_location = None

    def add_argument(self, arg):
        self.args.append(arg)

    def add_experimental_option(self, name, value):
        self.experimental[name] = value


class _FakeDriver:
    def __init__(self, service, options, fail_cdp=False):
        self.service = service
        self.options = options
        self.fail_cdp = fail_cdp
        self.cdp_calls = []
        self.get_calls = []
        self.quit_calls = 0
        self.command_executor = SimpleNamespace(
            client_config=SimpleNamespace(timeout=None)
        )

    def execute_cdp_cmd(self, cmd, params):
        if self.fail_cdp:
            raise RuntimeError("cdp failed")
        self.cdp_calls.append((cmd, params))

    def get(self, url):
        self.get_calls.append(url)

    def quit(self):
        self.quit_calls += 1


class HorsiumProfileLifecycleTests(unittest.TestCase):
    def setUp(self):
        with horsium._PROFILE_LOCK:
            horsium._RESERVED_PROFILES.clear()

    def tearDown(self):
        with horsium._PROFILE_LOCK:
            horsium._RESERVED_PROFILES.clear()

    def test_reserve_skips_reserved_and_live_process_profiles_even_when_port_is_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_profile = os.path.join(tmp, "chr_profile")
            p9222 = horsium._normalize_profile_path(base_profile + "_p9222")
            p9223 = horsium._normalize_profile_path(base_profile + "_p9223")

            with horsium._PROFILE_LOCK:
                horsium._RESERVED_PROFILES.add(p9222)

            with (
                patch.object(horsium, "_is_port_open", return_value=False),
                patch.object(
                    horsium,
                    "_get_live_chromium_profile_pids",
                    return_value={p9223: {4242}},
                ),
            ):
                port, profile_dir, profile_key = horsium._reserve_chromium_slot(
                    base_profile, 9222, 9229
                )

            self.assertEqual(port, 9224)
            self.assertEqual(profile_dir, base_profile + "_p9224")
            self.assertIn(profile_key, horsium._RESERVED_PROFILES)

    def test_chromium_setup_reserves_profile_and_releases_on_quit_or_startup_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_profile = os.path.join(tmp, "chr_profile")
            settings = {"browser_version": "", "enable_browser_override": False}
            created = []

            def make_driver(service, options):
                drv = _FakeDriver(service, options)
                created.append(drv)
                return drv

            with (
                patch.object(horsium, "_is_port_open", return_value=False),
                patch.object(horsium, "_get_live_chromium_profile_pids", return_value={}),
                patch.object(horsium, "get_bundled_blocklist", return_value=[]),
            ):
                first = horsium.chromium_setup(
                    service=SimpleNamespace(creation_flags=0, process=None),
                    options_class=_FakeOptions,
                    driver_class=make_driver,
                    profile=base_profile,
                    helper_url="http://127.0.0.1:3150/training-helper",
                    settings=settings,
                )
                second = horsium.chromium_setup(
                    service=SimpleNamespace(creation_flags=0, process=None),
                    options_class=_FakeOptions,
                    driver_class=make_driver,
                    profile=base_profile,
                    helper_url="http://127.0.0.1:3150/training-helper",
                    settings=settings,
                )

            # Second launch must not reuse p9222 while first owns it, even if port isn't open.
            self.assertIn(f"--user-data-dir={base_profile}_p9222", first.options.args)
            self.assertIn(f"--user-data-dir={base_profile}_p9223", second.options.args)

            # Quitting first releases p9222 after reaping its processes.
            with patch.object(horsium, "_reap_driver_processes") as reap:
                horsium.quit_one_driver(first)
            reap.assert_called_once()
            self.assertNotIn(first._ul_profile_key, horsium._RESERVED_PROFILES)
            self.assertIn(second._ul_profile_key, horsium._RESERVED_PROFILES)

            # Failed startup must release its reserved slot and reap any spawned process.
            def failing_driver(service, options):
                return _FakeDriver(service, options, fail_cdp=True)

            with (
                patch.object(horsium, "_is_port_open", return_value=False),
                patch.object(horsium, "_get_live_chromium_profile_pids", return_value={}),
                patch.object(horsium, "get_bundled_blocklist", return_value=[]),
                patch.object(horsium, "_reap_driver_processes") as fail_reap,
            ):
                with self.assertRaises(RuntimeError):
                    horsium.chromium_setup(
                        service=SimpleNamespace(creation_flags=0, process=None),
                        options_class=_FakeOptions,
                        driver_class=failing_driver,
                        profile=base_profile,
                        helper_url="http://127.0.0.1:3150/training-helper",
                        settings=settings,
                    )
            fail_reap.assert_called_once()
            # p9222 should be free again after failed startup.
            self.assertNotIn(
                horsium._normalize_profile_path(base_profile + "_p9222"),
                horsium._RESERVED_PROFILES,
            )

    def test_clear_chromium_crash_flag_removes_corrupted_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs_path = Path(tmp) / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True)
            prefs_path.write_text("", encoding="utf-8")

            horsium._clear_chromium_crash_flag(tmp)
            self.assertFalse(prefs_path.exists())

    def test_reap_driver_processes_terminates_then_kills_hung_browser_tree(self):
        child = Mock()
        child.pid = 7002
        child.is_running.return_value = True

        parent = Mock()
        parent.pid = 7001
        parent.is_running.return_value = True
        parent.status.return_value = "running"
        parent.children.return_value = [child]

        with (
            patch.object(horsium.psutil, "Process", return_value=parent),
            patch.object(
                horsium.psutil,
                "wait_procs",
                side_effect=[
                    ([], [parent]),
                    ([child], [parent]),
                    ([parent], []),
                ],
            ),
        ):
            horsium._reap_driver_processes(browser_pids={7001}, wait_timeout=0.01)

        child.terminate.assert_called_once()
        parent.terminate.assert_called_once()
        child.kill.assert_not_called()
        parent.kill.assert_called_once()

    def test_iframe_read_timeout_does_not_retire_healthy_modern_helper(self):
        helper_url = "http://127.0.0.1:3150/training-helper"
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.url = helper_url
        bw.threader = SimpleNamespace(should_stop=False)
        bw._opening_tab = False
        bw._started_session = True
        bw._ever_opened = True
        bw._allow_auto_recovery = True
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
        bw._ever_opened = True
        bw._allow_auto_recovery = True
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

    def test_frame_recovery_does_not_immediately_retry_a_stalled_frame(self):
        cj = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        cj.browser = Mock(gametora_frame_ready=True, _gametora_frame_retry_after=0)
        cj.helper_url = "https://gametora.com/umamusume/training-event-helper"
        cj.browser.execute_script_in_frame.return_value = None
        self.assertFalse(cj.ensure_modern_event_frame())
        self.assertFalse(cj.ensure_modern_event_frame())
        cj.browser.execute_script_in_frame.assert_called_once()
        cj.browser.run_in_frame.assert_not_called()
        cj.browser._gametora_frame_retry_after = 0
        cj.browser.run_in_frame.return_value = None
        self.assertFalse(cj.ensure_modern_event_frame())
        self.assertFalse(cj.browser.gametora_frame_ready)

    def test_frame_restore_is_not_repeated_if_the_transport_is_frozen(self):
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        driver = bw.driver = Mock()
        driver.command_executor.client_config.timeout = 10
        frozen = ReadTimeoutError(None, "http://localhost/execute", "driver frozen")
        driver.switch_to.default_content.side_effect = [None, frozen]
        with self.assertRaises(ReadTimeoutError):
            bw.run_frame_operation("gametora-event-frame", Mock(side_effect=frozen), timeout=1)
        self.assertEqual(driver.switch_to.default_content.call_count, 2)
        self.assertEqual(driver.command_executor.client_config.timeout, 10)

    def test_automatic_recovery_budget_resets_after_healthy_run_and_after_cooldown(self):
        helper_url = "http://127.0.0.1:3150/training-helper"
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.url = helper_url
        bw.threader = SimpleNamespace(should_stop=False)
        bw._opening_tab = False
        bw._started_session = True
        bw._ever_opened = True
        bw._allow_auto_recovery = True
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

        payload = {
            "health": gt_scripts.FRAME_HEALTH_CHECK_JS,
            "configure": gt_scripts.FRAME_CONFIGURE_VIEWER_JS,
            "randomSupport": gt_scripts.SELECT_RANDOM_SUPPORT_MODERN_JS,
            "url": "https://gametora.com/umamusume/training-event-helper?deck=test",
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
            const dom = new JSDOM(html, { url: data.url });
            const w = dom.window;
            w.performance.getEntriesByType = () => [{ name: data.url }];
            const run = (body, ...args) =>
                new w.Function('window', 'document', 'location', 'performance', 'arguments', body)(
                    w, w.document, w.location, w.performance, args
                );
            assert.equal(run(data.health, data.url), false);
            assert.equal(run(data.configure), false);
            assert.equal(run(data.randomSupport, '30018'), 'waiting-page');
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
