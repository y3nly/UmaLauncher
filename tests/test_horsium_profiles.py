"""Regression tests for Chromium profile reservation and deterministic driver shutdown."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import horsium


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


if __name__ == "__main__":
    unittest.main()
