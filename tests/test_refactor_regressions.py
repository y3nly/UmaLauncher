"""Regression tests for public-branch bug fixes and performance refactors."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import carrot_protocol
import carrotjuicer
import event_rewards
import grand_live
import helper_table
import helper_table_defaults
import horsium
import mdb
import skill_activation
import skill_planner
import skill_purchase_optimizer as optimizer
import skill_simulator_data
import uma_rating


class EventRewardsRegressionTests(unittest.TestCase):
    def test_display_ids_12_17_18_are_not_discarded_as_unknown(self):
        formatter = event_rewards.RewardFormatter(SimpleNamespace())
        context = {
            "event_contents_info": {
                "choice_array": [{"gain_select_id_index": 1}]
            }
        }
        data = {
            "choice_reward_array": [
                {
                    "select_index": 1,
                    "gain_param_array": [
                        {"display_id": 12, "effect_value_0": 0, "effect_value_1": 0},
                        {"display_id": 17, "effect_value_0": 101, "effect_value_1": 0},
                        {"display_id": 18, "effect_value_0": 0, "effect_value_1": 0},
                    ],
                }
            ]
        }
        result = formatter.format_event(data, context)
        self.assertIsNotNone(result)
        texts = [line["text"] for line in result["outcomes"][0]["lines"]]
        self.assertEqual(
            texts,
            [
                "End this Support Card's chain event",
                "Restrict Speed training",
                "Restrict race entry",
            ],
        )

    def test_safe_int_rejects_booleans(self):
        self.assertIsNone(event_rewards._safe_int(True))
        self.assertIsNone(event_rewards._safe_int(False))
        self.assertEqual(event_rewards._safe_int("42"), 42)

    def test_display_id_6_and_7_distinguish_hint_from_gain_and_clean_text(self):
        formatter = event_rewards.RewardFormatter(
            SimpleNamespace(skill_name_dict={200011: "<color=#ff0>Corner Recovery</color>"})
        )
        context = {
            "event_contents_info": {
                "choice_array": [{"gain_select_id_index": 1}]
            }
        }
        data = {
            "choice_reward_array": [
                {
                    "select_index": 1,
                    "gain_param_array": [
                        {"display_id": 6, "effect_value_0": 200011, "effect_value_1": 0},
                        {"display_id": 7, "effect_value_0": 200011, "effect_value_1": 1},
                    ],
                }
            ]
        }
        result = formatter.format_event(data, context)
        texts = [line["text"] for line in result["outcomes"][0]["lines"]]
        self.assertEqual(
            texts,
            [
                "Corner Recovery hint level +0",
                "Gain Corner Recovery",
            ],
        )


class MdbRegressionTests(unittest.TestCase):
    def test_connection_context_manager_does_not_swallow_exceptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tiny #1.mdb"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE t (x INTEGER)")
            conn.commit()
            conn.close()

            with patch.object(mdb, "DB_PATH", str(db_path)):
                ctx = mdb.Connection()
                with self.assertRaises(RuntimeError):
                    with ctx as (opened_conn, _cursor):
                        self.assertIsNotNone(opened_conn)
                        raise RuntimeError("boom")
                # Connection must be closed after exiting on error.
                self.assertIsNone(ctx.conn)
                with self.assertRaises(sqlite3.ProgrammingError):
                    opened_conn.execute("SELECT 1")

    def test_get_event_titles_caches_and_resets_and_skill_group_does_not_mutate(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "events.mdb"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE text_data (category INTEGER, [index] INTEGER, text TEXT);
                CREATE TABLE single_mode_story_data (short_story_id INTEGER, story_id INTEGER);
                INSERT INTO text_data VALUES (181, 801001001, 'Line1\\nLine2');
                """
            )
            conn.commit()
            conn.close()

            with patch.object(mdb, "DB_PATH", str(db_path)):
                mdb._reset_lazy_caches()
                first = mdb.get_event_titles(801001001, 100101)
                self.assertEqual(first, ["Line1 Line2"])
                first.append("mutated")
                with patch.object(mdb, "Connection", side_effect=AssertionError("expected cache hit")):
                    second = mdb.get_event_titles(801001001, 100101)
                self.assertEqual(second, ["Line1 Line2"])
                mdb._reset_lazy_caches()
                self.assertEqual(mdb._EVENT_TITLES_CACHE, {})

        rows = [(1, 200011, 1), (2, 200012, 1)]
        owned = {200011}
        with (
            patch.object(mdb, "_refresh_query_catalogs", return_value=None),
            patch.dict(mdb._SKILLS_BY_GROUP_RARITY, {(20001, 1): rows}, clear=False),
        ):
            picked = mdb.determine_skill_id_from_group_id(20001, 1, owned)
        self.assertEqual(picked, 200012)
        self.assertEqual(owned, {200011})


class HelperRowRegressionTests(unittest.TestCase):
    def test_energy_ratio_respects_highlight_max_and_skips_zero(self):
        row = helper_table_defaults.EnergyRatio()
        zero_commands = {
            "speed": {"gained_stats": {"speed": 0}, "gained_energy": -10},
            "stamina": {"gained_stats": {"speed": 0}, "gained_energy": -10},
        }
        cells = row.get_cells(zero_commands)
        self.assertTrue(all(not cell.bold for cell in cells[1:]))

        positive_commands = {
            "speed": {"gained_stats": {"speed": 20}, "gained_energy": -10},
            "stamina": {"gained_stats": {"speed": 10}, "gained_energy": -10},
        }
        row.settings.highlight_max.value = False
        cells_no_hl = row.get_cells(positive_commands)
        self.assertTrue(all(not cell.bold for cell in cells_no_hl[1:]))

        row.settings.highlight_max.value = True
        cells_hl = row.get_cells(positive_commands)
        self.assertTrue(cells_hl[1].bold)
        self.assertFalse(cells_hl[2].bold)

    def test_gm_fragments_row_only_highlights_doubled_fragments(self):
        row = helper_table_defaults.GrandMastersFragmentsRow()
        commands = {
            "speed": {"scenario_id": 5, "gm_fragment": 1, "gm_fragment_double": False},
            "stamina": {"scenario_id": 5, "gm_fragment": 2, "gm_fragment_double": True},
            "power": {"scenario_id": 5, "gm_fragment": None, "gm_fragment_double": False},
        }
        with patch.object(helper_table_defaults.hte, "render_gm_fragment", side_effect=lambda fid: f"<img>{fid}</img>"):
            cells = row.get_cells(commands)
        self.assertFalse(cells[1].bold)
        self.assertIsNone(cells[1].color)
        self.assertTrue(cells[2].bold)
        self.assertEqual(cells[2].color, row.settings.double_color.value)
        self.assertEqual(cells[3].value, "")

    def test_uaf_sport_point_gain_row_handles_empty_and_valid_commands(self):
        row = helper_table_defaults.UAFSportPointGainRow()
        self.assertEqual(row.get_cells({}), [])
        self.assertEqual(row.get_cells({"speed": {"scenario_id": 7, "uaf_sport_gain": {}}}), [])
        commands = {
            "speed": {"scenario_id": 7, "uaf_sport_gain": {2101: 4, 2102: 3, 2201: 5}},
        }
        cells = row.get_cells(commands)
        # Group 1 total = 4 + 3 = 7 > Group 2 total = 5 -> first two cells bold, third not bold.
        self.assertEqual([c.value for c in cells[1:]], [4, 3, 5])
        self.assertTrue(cells[1].bold)
        self.assertTrue(cells[2].bold)
        self.assertFalse(cells[3].bold)

    def test_training_partner_missing_support_and_ryoka_scenario_check(self):
        chara_info = {
            "scenario_id": 7,
            "support_card_array": [{"support_card_id": 30188}],
        }
        with patch.object(helper_table.mdb, "get_support_card_dict", return_value={}):
            partner = helper_table.TrainingPartner(1, 55, chara_info)
            self.assertIsNone(partner.support_card_type)
            # In UAF (scenario 7), Ryoka's usefulness cutoff is 60, so bond from 55 -> 60 gives 5 useful bond.
            self.assertEqual(partner.useful_bond, 5)


class CarrotProtocolAndJuicerRegressionTests(unittest.TestCase):
    def test_multipart_final_packet_rejected_when_chunks_missing(self):
        owner = SimpleNamespace(
            key=b"\x00" * 32,
            iv=None,
            encrypted_data=None,
            _multipart_chunks=None,
            handle_response=Mock(),
            handle_request=Mock(),
        )
        # Header (type 4) claims 2 chunks, send only 1 chunk (type 5), then IV/final (type 2).
        chunks_left = carrot_protocol.process_datagram(owner, b"\x04\x02", 0)
        self.assertEqual(chunks_left, 2)
        chunk = b"chunk1"
        chunks_left = carrot_protocol.process_datagram(
            owner, b"\x05" + len(chunk).to_bytes(2, "big") + chunk, chunks_left
        )
        self.assertEqual(chunks_left, 1)
        iv = b"\x01" * 16
        chunks_left = carrot_protocol.process_datagram(
            owner, b"\x02" + len(iv).to_bytes(2, "big") + iv, chunks_left
        )
        self.assertEqual(chunks_left, 0)
        owner.handle_response.assert_not_called()
        self.assertIsNone(owner.encrypted_data)
        self.assertIsNone(owner._multipart_chunks)

    def test_flush_window_rect_clears_stored_rect(self):
        cj = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        cj.threader = SimpleNamespace(settings={})
        cj.last_browser_rect = {"x": 10, "y": 20, "width": 300, "height": 400}
        cj._flush_window_rect("helper")
        self.assertEqual(cj.threader.settings["browser_position"], [10, 20, 300, 400])
        self.assertIsNone(cj.last_browser_rect)


class SkillAndRatingRegressionTests(unittest.TestCase):
    def test_skill_activation_negative_constants_and_precomputed_domains(self):
        conditions = {
            "track_id": 10006,
            "rotation": 1,
            "ground_type": 1,
            "distance_type": 3,
            "is_basis_distance": 1,
            "season": 1,
            "is_dirtgrade": 0,
        }
        chara = {"speed": 1200, "stamina": 800, "power": 1000, "guts": 600, "wiz": 900}
        row = {"condition_1": "base_speed>=-1&distance_type==3", "precondition_1": ""}
        domains = skill_activation.build_activation_domains(conditions, "pace", chara)
        self.assertTrue(skill_activation.skill_can_activate(row, conditions, "pace", chara))
        self.assertTrue(
            skill_activation.skill_can_activate(row, conditions, "pace", chara, domains=domains)
        )

    def test_race_conditions_omits_weather_and_ground_for_condition_distribution(self):
        base_cm = {
            "season": 1,
            "weather": 1,
            "meta": {"groundCondition": "GOOD"},
        }
        course = {
            "raceTrackId": 10006,
            "turn": 1,
            "surface": 1,
            "distanceType": 3,
            "distance": 2400,
        }
        fixed = skill_activation.race_conditions(base_cm, course)
        self.assertEqual(fixed["weather"], 1)
        self.assertEqual(fixed["ground_condition"], 1)

        variable = skill_activation.race_conditions(
            dict(base_cm, conditionDistribution=[{"weather": 1, "groundCondition": "GOOD", "weight": 0.5}]),
            course,
        )
        self.assertNotIn("weather", variable)
        self.assertNotIn("ground_condition", variable)

    def test_optimizer_cons_cell_history_and_ss_pruning(self):
        groups = {
            20001: [
                {"skill_id": 200011, "group_id": 20001, "cost": 100, "gain": 120, "rate": 1, "cm_value": 2.0, "tier": "high"},
                {"skill_id": 200012, "group_id": 20001, "cost": 220, "gain": 250, "rate": 2, "cm_value": 3.0, "tier": "high"},
            ],
            20002: [
                {"skill_id": 200021, "group_id": 20002, "cost": 110, "gain": 260, "rate": 1, "cm_value": 0.4, "tier": "rating fallback"},
            ],
        }
        no_ss = optimizer.optimize_purchases(groups, budget=250, required={}, needed_gain=0)
        self.assertEqual([c["skill_id"] for c in no_ss.choices], [200012])

        with_ss = optimizer.optimize_purchases(groups, budget=250, required={}, needed_gain=350)
        self.assertEqual([c["skill_id"] for c in with_ss.choices], [200011, 200021])
        self.assertEqual(with_ss.rating_gain, 380)

    def test_grand_live_rollout_does_not_mutate_shared_costs_or_reserves(self):
        costs = {
            40001: (10, 0, 0, 0, 0),
            40002: (10, 0, 0, 0, 0),
            11001: (5, 0, 0, 0, 0),
        }
        kinds = {40001: 4, 40002: 4, 11001: 1}
        lessons = [((), (), 0) for _ in range(5)]
        base_song_costs = {40001: costs[40001], 40002: costs[40002]}
        reserves = {40001: costs[40001]}
        grand_live.rollout(
            40001,
            (25, 0, 0, 0, 0),
            (40001, 40002),
            reserves,
            0,
            0,
            False,
            True,
            1,
            0,
            costs,
            kinds,
            lessons,
            {},
            None,
            1,
            0,
            base_song_costs=base_song_costs,
            base_demand=(20, 0, 0, 0, 0),
        )
        self.assertEqual(set(base_song_costs), {40001, 40002})
        self.assertEqual(set(reserves), {40001})

    def test_optimizer_handles_infeasible_required_floor_and_zero_cost_order(self):
        opt = {
            "skill_id": 200011,
            "group_id": 20001,
            "cost": 500,
            "gain": 200,
            "rate": 1,
            "cm_value": 1.0,
            "tier": "rating fallback",
        }
        # Required floor requires rate 2, which no option satisfies -> must not crash max().
        plan = optimizer.optimize_purchases(
            {20001: [opt]},
            budget=300,
            required={20001: {"rate": 2}},
            needed_gain=100,
        )
        self.assertEqual(plan.choices, ())
        self.assertEqual(plan.cost, 0)

        zero_cost_opt = dict(opt, cost=0)
        order_key = optimizer.purchase_order(zero_cost_opt, {})
        self.assertEqual(order_key[-1], 200011)

    def test_rank_name_and_stat_rating_reject_invalid_inputs(self):
        self.assertEqual(uma_rating.stat_rating(True), 0)
        self.assertEqual(uma_rating.stat_rating(False), 0)
        with self.assertRaises(ValueError):
            skill_planner.rank_name(float("nan"))
        self.assertEqual(skill_planner.rank_name(float("inf")), "UA9")

    def test_skill_data_snapshot_reuses_disk_cache_across_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "master.mdb"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE skill_data (
                    id INTEGER PRIMARY KEY,
                    rarity INTEGER,
                    group_id INTEGER,
                    group_rate INTEGER,
                    skill_category INTEGER,
                    grade_value INTEGER,
                    icon_id INTEGER,
                    disp_order INTEGER,
                    activate_lot INTEGER,
                    condition_1 TEXT,
                    precondition_1 TEXT,
                    condition_2 TEXT,
                    precondition_2 TEXT,
                    float_ability_time_1 INTEGER,
                    float_cooldown_time_1 INTEGER,
                    ability_time_usage_1 INTEGER,
                    ability_type_1_1 INTEGER,
                    float_ability_value_1_1 INTEGER,
                    ability_value_usage_1_1 INTEGER,
                    target_type_1_1 INTEGER,
                    target_value_1_1 INTEGER,
                    additional_activate_type_1_1 INTEGER
                );
                CREATE TABLE text_data (category INTEGER, [index] INTEGER, text TEXT);
                CREATE TABLE single_mode_skill_need_point (id INTEGER, need_skill_point INTEGER);
                INSERT INTO skill_data VALUES (
                    200011, 1, 20001, 1, 1, 217, 20001, 10, 1,
                    'distance_type==3', '', '', '',
                    30000, 0, 1, 27, 1500, 1, 1, 0, 0
                );
                INSERT INTO text_data VALUES (47, 200011, 'Test Skill');
                INSERT INTO text_data VALUES (48, 200011, 'Test Description');
                INSERT INTO single_mode_skill_need_point VALUES (200011, 160);
                """
            )
            conn.commit()
            conn.close()

            cache_dir = Path(tmp) / "cache"
            snap1 = skill_simulator_data.SkillDataSnapshot(cache_dir)
            snap1.refresh(db_path)
            self.assertIn(200011, snap1.metadata)
            self.assertIn(20001, snap1.families)

            snap2 = skill_simulator_data.SkillDataSnapshot(cache_dir)
            with patch.object(skill_simulator_data.sqlite3, "connect", side_effect=AssertionError("should use cache")):
                snap2.refresh(db_path)
            self.assertEqual(snap2.metadata, snap1.metadata)
            self.assertEqual(snap2.catalog, snap1.catalog)
            self.assertIn(20001, snap2.families)


class FrontendStatusToneRegressionTests(unittest.TestCase):
    def test_duplicate_status_name_uses_local_action_verb(self):
        if not shutil.which("node"):
            self.skipTest("Node.js is required for DOM tests")
        available = subprocess.run(["node", "-e", "require('jsdom')"], capture_output=True)
        if available.returncode:
            self.skipTest("jsdom is not available")
        helper = (ROOT / "umalauncher/_assets/training_helper/index.html").read_text(encoding="utf-8")
        tokenizer = helper.split("function appendSemanticTokens", 1)[1].split("function appendSemanticText", 1)[0]
        formatter = helper.split("function appendSemanticText", 1)[1].split("window.UL_APPEND_REWARD_TEXT", 1)[0]
        script = """
        const assert = require('node:assert/strict');
        const {JSDOM} = require('jsdom');
        const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const dom = new JSDOM('<html><body></body></html>', {runScripts: 'outside-only'});
        const w = dom.window;
        w.eval(`function appendTextElement(parent, tag, cls, text) {
            const el = document.createElement(tag); el.className = cls;
            el.textContent = text; parent.appendChild(el); return el;
        }
        function safeText(v) { return String(v ?? ''); }
        function appendSemanticTokens${data.tokenizer}
        function appendSemanticText${data.formatter}`);
        const el = w.document.createElement('div');
        w.appendSemanticText(el, 'Get Slow Metabolism or Cure Slow Metabolism');
        const statuses = Array.from(el.querySelectorAll('.semantic-status'), n => n.className);
        assert.deepEqual(statuses, ['semantic-status is-negative', 'semantic-status is-positive']);
        w.close();
        """
        result = subprocess.run(
            ["node", "-e", script],
            input=json.dumps({"tokenizer": tokenizer, "formatter": formatter}),
            text=True,
            capture_output=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class HorsiumWindowRegressionTests(unittest.TestCase):
    def test_clear_chromium_crash_flag_resets_crashed_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs_path = Path(tmp) / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True)
            prefs_path.write_text(
                json.dumps(
                    {
                        "profile": {
                            "exit_type": "Crashed",
                            "exited_cleanly": False,
                            "content_settings": {
                                "exceptions": {
                                    "images": {
                                        "https://[*.]gametora.com,*": {"setting": 2},
                                        "http://[*.]gametora.com,*": {"setting": 2},
                                    }
                                }
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            horsium._clear_chromium_crash_flag(tmp)
            updated = json.loads(prefs_path.read_text(encoding="utf-8"))
            self.assertEqual(updated["profile"]["exit_type"], "Normal")
            self.assertIs(updated["profile"]["exited_cleanly"], True)
            self.assertEqual(
                updated["profile"]["content_settings"]["exceptions"]["images"],
                {},
            )

    def test_chromium_setup_uses_app_url_and_hides_crash_restore_bubble(self):
        captured = {}

        class FakeOptions:
            def __init__(self):
                self.args = []
                self.experimental = {}
                self.page_load_strategy = None
                self.enable_bidi = False
                self.enable_webextensions = False

            def add_argument(self, arg):
                self.args.append(arg)

            def add_experimental_option(self, name, value):
                self.experimental[name] = value

        class FakeDriver:
            def __init__(self, service, options):
                captured["options"] = options
                self.cdp_calls = []
                self.get_calls = []
                self.command_executor = SimpleNamespace(
                    client_config=SimpleNamespace(timeout=None)
                )

            def execute_cdp_cmd(self, cmd, params):
                self.cdp_calls.append((cmd, params))

            def get(self, url):
                self.get_calls.append(url)

            def quit(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            settings = {
                "browser_version": "",
                "enable_browser_override": False,
            }
            with (
                patch.object(horsium, "_is_port_open", return_value=False),
                patch.object(horsium, "get_bundled_blocklist", return_value=[]),
            ):
                driver = horsium.chromium_setup(
                    service=SimpleNamespace(creation_flags=0),
                    options_class=FakeOptions,
                    driver_class=FakeDriver,
                    profile=os.path.join(tmp, "chr_profile"),
                    helper_url="http://127.0.0.1:3150/training-helper",
                    settings=settings,
                )

        opts = captured["options"]
        self.assertIn("--app=http://127.0.0.1:3150/training-helper", opts.args)
        self.assertNotIn("--app=about:blank", opts.args)
        self.assertIn("--hide-crash-restore-bubble", opts.args)
        self.assertFalse(opts.enable_bidi)
        self.assertFalse(opts.enable_webextensions)
        self.assertEqual(driver.get_calls, [])

    def test_fit_modern_table_width_skips_resize_when_minimized(self):
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.threader = SimpleNamespace(should_stop=False)
        bw._opening_tab = True
        bw.driver = Mock()
        bw.get_helper_hwnd = Mock(return_value=12345)

        with patch.object(horsium.win32gui, "IsIconic", return_value=True):
            result = bw.fit_modern_table_width(
                {"contentWidth": 304, "scrollbarWidth": 0, "innerWidth": 304}
            )
        self.assertFalse(result)
        bw.driver.set_window_rect.assert_not_called()

        # Also guard against Windows iconic coordinates if hwnd wasn't found yet.
        bw.get_helper_hwnd = Mock(return_value=0)
        bw.driver.get_window_rect.return_value = {
            "x": -21333,
            "y": -21333,
            "width": 159,
            "height": 27,
        }
        result = bw.fit_modern_table_width(
            {"contentWidth": 304, "scrollbarWidth": 0, "innerWidth": 304}
        )
        self.assertFalse(result)
        bw.driver.set_window_rect.assert_not_called()

    def test_enforce_z_order_keeps_helper_open_for_companion_windows(self):
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw.settings = {"browser_pair": True, "browser_topmost": False}
        bw.last_foreground_hwnd = 100  # game
        bw._last_context_active = True
        bw.get_helper_hwnd = Mock(return_value=200)
        bw.get_game_hwnd = Mock(return_value=100)

        skill_win = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        skill_win.driver = object()
        skill_win.window_title = None
        skill_win.url = "https://bashin.app/visualizer/?launcher=1"
        skill_win._browser_pids = {4321}
        skill_win._page_title = None

        event_win = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        event_win.driver = object()
        event_win.window_title = "Training Events | UmaLauncher"
        event_win.url = "https://gametora.com/umamusume/training-event-helper"
        event_win.get_helper_hwnd = Mock(return_value=300)
        event_win._browser_pids = set()
        event_win._page_title = None

        companions = (skill_win, event_win)

        # Focusing the Skill Helper (matched by PID) must NOT minimize the main helper.
        with (
            patch.object(horsium.win32gui, "GetForegroundWindow", return_value=400),
            patch.object(horsium.win32gui, "IsIconic", return_value=False),
            patch.object(horsium.win32gui, "GetWindowLong", return_value=0),
            patch.object(horsium.win32gui, "ShowWindow") as show_window,
            patch.object(horsium.win32gui, "SetWindowPos"),
            patch.object(horsium.win32process, "GetWindowThreadProcessId", return_value=(1, 4321)),
        ):
            bw.enforce_z_order(companion_windows=companions)
            show_window.assert_not_called()

        # Focusing the Events Helper (matched by HWND) must NOT minimize the main helper.
        with (
            patch.object(horsium.win32gui, "GetForegroundWindow", return_value=300),
            patch.object(horsium.win32gui, "IsIconic", return_value=False),
            patch.object(horsium.win32gui, "GetWindowLong", return_value=0),
            patch.object(horsium.win32gui, "ShowWindow") as show_window,
            patch.object(horsium.win32gui, "SetWindowPos"),
            patch.object(horsium.win32process, "GetWindowThreadProcessId", return_value=(1, 9999)),
        ):
            bw.enforce_z_order(companion_windows=companions)
            show_window.assert_not_called()

        # Focusing an unrelated external app MUST minimize the main helper.
        with (
            patch.object(horsium.win32gui, "GetForegroundWindow", return_value=999),
            patch.object(horsium.win32gui, "IsIconic", return_value=False),
            patch.object(horsium.win32gui, "ShowWindow") as show_window,
            patch.object(horsium.win32process, "GetWindowThreadProcessId", return_value=(1, 8888)),
        ):
            bw.enforce_z_order(companion_windows=companions)
            show_window.assert_called_once_with(200, horsium.win32con.SW_MINIMIZE)

        # Returning from the external app to the Skill Helper restores the main helper.
        with (
            patch.object(horsium.win32gui, "GetForegroundWindow", return_value=400),
            patch.object(horsium.win32gui, "IsIconic", return_value=True),
            patch.object(horsium.win32gui, "GetWindowLong", return_value=0),
            patch.object(horsium.win32gui, "ShowWindow") as show_window,
            patch.object(horsium.win32gui, "SetWindowPos"),
            patch.object(horsium.win32process, "GetWindowThreadProcessId", return_value=(1, 4321)),
        ):
            bw.enforce_z_order(companion_windows=companions)
            show_window.assert_called_once_with(200, horsium.win32con.SW_RESTORE)

    def test_auxiliary_window_does_not_auto_reopen_after_user_closes_it(self):
        bw = horsium.BrowserWindow.__new__(horsium.BrowserWindow)
        bw._driver_lock = horsium.threading.RLock()
        bw.threader = SimpleNamespace(should_stop=False)
        bw.driver = None
        bw._started_session = True
        bw._allow_auto_recovery = False
        bw.init_browser = Mock()

        self.assertIs(bw.ensure_tab_open(), False)
        bw.init_browser.assert_not_called()

        # Background skill updates after the Skill Helper closes must retire it instead of reopening.
        cj = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        cj.should_stop = False
        cj.last_helper_data = {"chara_info": {"race_running_style": 1}}
        cj.threader = SimpleNamespace(settings={"skills_position": [0, 0, 800, 600]})
        cj._initialize_skill_simulation()
        cj.active_helper_mode = cj.HELPER_UI_MODERN
        cj.browser = None
        cj.open_skill_window = False
        cj._refresh_skill_window = False
        cj._skill_window_rerun_requested = True
        cj._skill_sim_process = Mock()
        cj._skill_sim_process.poll.return_value = None
        cj._skill_sim_pending = (1, "key", {}, "path")
        cj._skill_sim_update = (1, "key", {})
        closed_skill = Mock()
        closed_skill.alive.return_value = False
        closed_skill.get_last_window_rect.return_value = None
        cj.skill_browser = closed_skill

        cj.request_skill_window_update()
        self.assertFalse(cj.open_skill_window)
        self.assertTrue(cj._refresh_skill_window)

        with patch.object(carrotjuicer.horsium, "BrowserWindow") as ctor:
            cj.update_skill_window(allow_reopen=False)
        ctor.assert_not_called()
        self.assertIsNone(cj.skill_browser)
        self.assertIsNone(cj._skill_sim_pending)
        self.assertIsNone(cj._skill_sim_update)
        self.assertFalse(cj._skill_window_rerun_requested)
        cj._skill_sim_process.terminate.assert_called_once()
        closed_skill.quit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
