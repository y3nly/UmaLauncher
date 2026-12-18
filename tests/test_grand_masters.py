from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import helper_table
from helper_table_defaults import DefaultPreset, RowTypes


def grandmasters_turn():
    return {
        "chara_info": {
            "card_id": 100101, "scenario_id": 5, "turn": 20,
            "vital": 70, "max_vital": 100, "fans": 1000, "skill_point": 100,
            "proper_ground_turf": 1, "proper_ground_dirt": 1,
            "proper_distance_short": 1, "proper_distance_mile": 1,
            "proper_distance_middle": 1, "proper_distance_long": 1,
            "support_card_array": [{"support_card_id": 10001}],
            "evaluation_info_array": [{"training_partner_id": 1, "evaluation": 20}],
        },
        "home_info": {"command_info_array": [
            {"command_id": 101, "training_partner_array": [1]},
            {"command_id": 105},
        ]},
        "venus_data_set": {
            "spirit_info_array": [
                {"spirit_num": 5, "spirit_id": 13},
                {"spirit_num": 1, "spirit_id": 1},
                {"spirit_num": 2, "spirit_id": 999},
                {"spirit_num": 0, "spirit_id": 4},
                {"spirit_num": 9, "spirit_id": 9},
                {"spirit_num": 15, "spirit_id": 9042},
            ],
            "venus_chara_info_array": [
                {"chara_id": 9040, "venus_level": 0},
                {"chara_id": 9042, "venus_level": 3},
            ],
            "venus_spirit_active_effect_info_array": [
                {"chara_id": 9042, "effect_group_id": 421, "begin_turn": 20, "end_turn": 20},
            ],
            "venus_chara_command_info_array": [
                {"command_type": 1, "command_id": 101, "spirit_id": 17, "is_boost": 1},
                {"command_type": 7, "command_id": 0, "spirit_id": 2, "is_boost": 0},
                {"command_type": 3, "command_id": 0, "spirit_id": 12, "is_boost": 0},
            ],
        },
    }


class GrandmastersHelperTests(unittest.TestCase):
    def setUp(self):
        self.preset = DefaultPreset(RowTypes)
        settings = mock.MagicMock()
        settings.__getitem__.side_effect = {
            "training_helper_table_scenario_presets_enabled": False,
            "training_helper_table_preset": self.preset.name,
        }.__getitem__
        settings.get_helper_table_data.return_value = (
            {self.preset.name: self.preset}, self.preset,
        )
        juicer = mock.Mock(HELPER_UI_MODERN="modern")
        juicer.get_helper_ui_mode.return_value = "modern"
        juicer.threader.settings = settings
        self.helper = helper_table.HelperTable(juicer)
        self.enterContext(mock.patch.multiple(
            helper_table.mdb,
            get_support_hint_pool_dict=lambda: {},
            get_support_card_dict=lambda: {10001: (1, 105, 1, 1002)},
            get_single_mode_unique_chara_dict=lambda: {1: {}, 5: {109: 9040}},
            get_chara_name_dict=lambda: {
                9040: "Darley Arabian", 9041: "Godolphin Barb", 9042: "Byerley Turk",
            },
        ))

    def render(self, packet, previous=None):
        html = self.helper.create_helper_elements(packet, previous)
        # Keep failure messages readable when several slots embed the same image.
        return re.sub(r'data:image/png;base64,[A-Za-z0-9+/=]+', 'embedded-icon', html)

    def test_modern_displays_reported_slots_wisdom_and_action_rewards(self):
        html = self.render(grandmasters_turn())
        self.assertIn('aria-label="Insight Tree"', html)
        board = re.search(r'<ol[^>]*class="modern-gm-fragments"[^>]*>(.*?)</ol>', html)
        self.assertIsNotNone(board)
        slots = re.findall(r'<li\b[^>]*>(.*?)</li>', board[1])
        self.assertEqual(len(slots), 8)
        for slot, expected in zip(slots, (
            "Red Speed fragment", "999", "Empty slot", "Empty slot",
            "Blue Wit fragment", "Empty slot", "Empty slot", "Empty slot",
        )):
            self.assertIn(expected, slot)
        items = re.findall(r'<li\b[^>]*>(.*?)</li>', html)
        for labels in (
            ("Darley Arabian", "Insight Lv. 0"),
            ("Byerley Turk", "Insight Lv. 3", "Wisdom active"),
            ("Rest", "Red Stamina fragment"),
            ("Recreation", "Blue Guts fragment"),
        ):
            with self.subTest(labels=labels):
                self.assertTrue(any(all(label in item for label in labels) for item in items))
        self.assertIn("Blue Speed crystal", html)
        self.assertNotIn("Wisdom ready", html)
        self.assertIn('Rainbow training available', html)
        fragment_row = html.split('>Fragments</div>', 1)[1]
        speed_cell = fragment_row.split('data-facility="stamina"', 1)[0]
        self.assertIn('data-facility="speed"', speed_cell)
        self.assertIn('Yellow Speed fragment', speed_cell)
        self.assertRegex(speed_cell, '[x×]2')
        self.assertNotIn('id="gm-fragments"', html)

    def test_facility_fragment_offers_do_not_widen_modern_table(self):
        self.preset.initialized_rows = [RowTypes.GM_FRAGMENTS.value()]
        before = grandmasters_turn()
        before["chara_info"]["turn"] = 2
        before["home_info"]["command_info_array"].extend(
            {"command_id": command_id} for command_id in (102, 103, 106)
        )
        after = copy.deepcopy(before)
        after["chara_info"]["turn"] = 3
        key = "venus_chara_command_info_array"
        before["venus_data_set"][key] = [
            offer for offer in before["venus_data_set"][key] if offer["command_type"] != 1
        ]
        before_html = self.render(before)
        after_html = self.render(after, before)
        self.assertNotIn('>Fragments</div>', before_html)
        self.assertIn('>Fragments</div>', after_html)
        for html in (before_html, after_html):
            self.assertIn('--mth-column-count:5;--mth-facility-column:44px;--mth-grid-width:298px', html)

    def test_completed_tree_announces_ready_wisdom(self):
        packet = grandmasters_turn()
        venus = packet["venus_data_set"]
        venus["spirit_info_array"] = [
            {"spirit_num": slot, "spirit_id": spirit}
            for slot, spirit in enumerate(
                (9, 1, 4, 13, 22, 20, 18, 10, 9, 13, 20, 18, 9, 18, 9041), start=1
            )
        ]
        venus["venus_spirit_active_effect_info_array"] = []
        html = self.render(packet)
        self.assertNotIn('class="modern-gm-empty"', html)
        self.assertIn('aria-label="Crystal tier 2"', html)
        details = re.search(r'<details\b[^>]*>(.*?)</details>', html)
        self.assertIsNotNone(details)
        self.assertRegex(details[1], r'Wisdom ready</strong>\s*<span[^>]*data-color="blue">Godolphin Barb')
        self.assertNotIn("Wisdom active", html)

    def test_fragment_panel_disclosure_survives_turn_updates(self):
        node = shutil.which("node")
        if not node or subprocess.run([node, "-e", "require('jsdom')"], capture_output=True).returncode:
            self.skipTest("Install Node.js and set NODE_PATH to the jsdom node_modules directory")

        turn = grandmasters_turn()
        venus = turn["venus_data_set"]
        venus["venus_chara_info_array"].append({"chara_id": 9041, "venus_level": 2})
        venus["venus_chara_command_info_array"].append(
            {"command_type": 4, "command_id": 0, "spirit_id": 22, "is_boost": 1}
        )
        initial = self.render(turn)
        turn["chara_info"]["turn"] += 1
        venus["venus_chara_info_array"][1]["venus_level"] = 4
        updated = self.render(turn)
        turn["venus_data_set"] = {
            "spirit_info_array": [{"spirit_num": 1, "spirit_id": 1}],
            "venus_chara_command_info_array": venus["venus_chara_command_info_array"],
        }
        result = subprocess.run(
            [node, str(ROOT / "tests/grand_masters_dom.cjs"),
             str(ROOT / "umalauncher/_assets/training_helper/index.html")],
            input=json.dumps({"initial": initial, "next": updated, "fragmentsAndActions": self.render(turn)}),
            text=True, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_godolphin_wisdom_counts_each_hint_partner(self):
        packet = grandmasters_turn()
        chara = packet["chara_info"]
        chara["support_card_array"].append({"support_card_id": 10002})
        chara["evaluation_info_array"].append({"training_partner_id": 2, "evaluation": 10})
        speed = packet["home_info"]["command_info_array"][0]
        speed.update(training_partner_array=[1, 2], tips_event_partner_array=[1, 2])
        effects = [{"chara_id": 9041, "effect_group_id": 4101}]
        packet["venus_data_set"]["venus_spirit_active_effect_info_array"] = effects
        with mock.patch.object(helper_table.mdb, "get_support_card_dict", return_value={
            10001: (1, 105, 1, 1002), 10002: (1, 103, 1, 1003),
        }):
            for active, expected_bond in ((False, 19), (True, 24)):
                if active:
                    effects.append({"chara_id": 9041, "effect_group_id": 411})
                self.render(packet)
                enrich = self.helper.carrotjuicer.runtime_extensions.enrich_training_commands
                command = enrich.call_args.args[1]["speed"]
                self.assertEqual(command["total_bond"], expected_bond)
                self.assertEqual(command["useful_bond"], expected_bond)

    def test_wisdom_and_double_reward_clear_on_next_turn(self):
        previous = grandmasters_turn()
        self.render(previous)
        packet = copy.deepcopy(previous)
        packet["chara_info"]["turn"] += 1
        venus = packet["venus_data_set"]
        # The previous active effect has expired. Only the passive Insight
        # group for the same goddess applies on this turn.
        venus["venus_spirit_active_effect_info_array"].append(
            {"chara_id": 9042, "effect_group_id": 4203}
        )
        venus["venus_chara_command_info_array"][0]["is_boost"] = 0
        venus["spirit_info_array"] = []
        html = self.render(packet, previous)
        self.assertIn('aria-label="Insight Tree"', html)
        self.assertEqual(html.count('class="modern-gm-empty"'), 8)
        self.assertNotIn('Wisdom ready', html)
        self.assertNotIn('Wisdom active', html)
        self.assertNotIn('Rainbow training available', html)
        self.assertNotRegex(html, r'>[x×]2<')

    def test_unavailable_data_keeps_training_comparison_without_stale_tree(self):
        previous = grandmasters_turn()
        packet = copy.deepcopy(previous)
        del packet["venus_data_set"]
        absent = self.render(packet, previous)
        self.assertIn('aria-label="Training comparison"', absent)
        self.assertNotIn('aria-label="Insight Tree"', absent)
        for dataset in (None, {}, dict.fromkeys(previous["venus_data_set"])):
            with self.subTest(dataset=dataset):
                packet["venus_data_set"] = dataset
                html = self.render(packet, previous)
                self.assertIn('aria-label="Training comparison"', html)
                self.assertNotIn('aria-label="Insight Tree"', html)

    def test_tree_and_fragment_row_respect_their_own_preset_settings(self):
        packet = grandmasters_turn()
        self.preset.settings.scenario_specific_enabled.value = False
        html = self.render(packet)
        self.assertNotIn('aria-label="Insight Tree"', html)
        self.assertIn('>Fragments</div>', html)
        self.preset.settings.scenario_specific_enabled.value = True
        row = next(row for row in self.preset if isinstance(row, RowTypes.GM_FRAGMENTS.value))
        row.disabled = True
        html = self.render(packet)
        self.assertIn('aria-label="Insight Tree"', html)
        self.assertNotIn('>Fragments</div>', html)

    def facility_partners(self, packet, previous=None):
        self.render(packet, previous)
        enrich = self.helper.carrotjuicer.runtime_extensions.enrich_training_commands
        return {facility: command["partners"] for facility, command in enrich.call_args.args[1].items()}

    def test_goddess_portraits_follow_training_partners_between_turns(self):
        packet = grandmasters_turn()
        self.preset.settings.scenario_specific_enabled.value = False
        self.preset.initialized_rows = []
        packet["chara_info"]["evaluation_info_array"].append(
            {"target_id": 120, "training_partner_id": 109, "evaluation": 0}
        )
        packet["venus_data_set"]["evaluation_info_array"] = [
            {"target_id": 120, "chara_id": 9041},
            {"target_id": 121, "chara_id": 9040},  # Has no training assignment.
        ]
        speed, stamina = packet["home_info"]["command_info_array"]
        speed["training_partner_array"] = [109]
        stamina["training_partner_array"] = [9042]  # No generic bond entry.
        partners = self.facility_partners(packet)
        self.assertEqual([p["name"] for p in partners["speed"]], ["Godolphin Barb"])
        self.assertEqual([p["name"] for p in partners["stamina"]], ["Byerley Turk"])
        self.assertEqual(partners["speed"][0]["img"], "/training-helper/assets/chr_icon_training_9041.png")
        self.assertEqual(partners["stamina"][0]["img"], "/training-helper/assets/chr_icon_training_9042.png")

        following = copy.deepcopy(packet)
        following["chara_info"]["turn"] += 1
        speed, stamina = following["home_info"]["command_info_array"]
        speed["training_partner_array"], stamina["training_partner_array"] = [], [109]
        partners = self.facility_partners(following, packet)
        self.assertEqual(partners["speed"], [])
        self.assertEqual([p["name"] for p in partners["stamina"]], ["Godolphin Barb"])

        following["chara_info"]["scenario_id"] = 1
        stamina["training_partner_array"] = [9042]
        following["chara_info"]["evaluation_info_array"] = [
            {"target_id": 9042, "training_partner_id": 9042, "evaluation": 0}
        ]
        partners = self.facility_partners(following)
        self.assertEqual(partners["stamina"], [])

    def test_partial_turn_reuses_only_current_facility_assignments(self):
        previous = grandmasters_turn()
        previous["home_info"]["command_info_array"][1]["training_partner_array"] = [9042]
        partial = copy.deepcopy(previous)
        del partial["home_info"]
        next_turn = copy.deepcopy(partial)
        next_turn["chara_info"]["turn"] += 1
        partners = self.facility_partners(partial, previous)
        self.assertEqual([p["name"] for p in partners["stamina"]], ["Byerley Turk"])
        self.assertIsNone(self.helper.create_helper_elements(next_turn, previous))
        self.assertNotIn("home_info", next_turn)

    def test_scenario_npc_and_equipped_goddesses_card_are_distinct(self):
        packet = grandmasters_turn()
        packet["chara_info"]["support_card_array"][0]["support_card_id"] = 30137
        packet["chara_info"]["evaluation_info_array"].append(
            {"target_id": 109, "training_partner_id": 109, "evaluation": 0}
        )
        speed, stamina = packet["home_info"]["command_info_array"]
        speed["training_partner_array"], stamina["training_partner_array"] = [1], [109]
        with (
            mock.patch.object(helper_table.mdb, "get_support_card_dict", return_value={
                30137: (3, 0, 3, 9040),
            }),
            mock.patch.object(helper_table.util, "get_group_support_id_to_passion_zone_effect_id_dict",
                              return_value={30137: 102}),
        ):
            partners = self.facility_partners(packet)
        self.assertEqual([p["name"] for p in partners["speed"]], ["Progenitors and Guides"])
        self.assertEqual(partners["speed"][0]["img"], "/training-helper/assets/chr_icon_training_9040.png")
        self.assertTrue(partners["speed"][0]["show_bond"])
        self.assertEqual([p["name"] for p in partners["stamina"]], ["Darley Arabian"])

    def test_shared_npc_target_without_a_bond_row_appears_only_once(self):
        packet = grandmasters_turn()
        packet["home_info"]["command_info_array"][1]["training_partner_array"] = [109]
        packet["venus_data_set"]["evaluation_info_array"] = [
            {"target_id": 109, "chara_id": chara_id} for chara_id in (9040, 9041, 9042)
        ]
        portraits = self.facility_partners(packet)["stamina"]
        self.assertEqual([portrait["name"] for portrait in portraits], ["Three Goddesses"])
        self.assertFalse(portraits[0]["show_bond"])

    def test_other_scenario_ignores_grandmasters_data(self):
        packet = grandmasters_turn()
        packet["chara_info"]["scenario_id"] = 1
        html = self.render(packet)
        self.assertNotIn('aria-label="Insight Tree"', html)
        self.assertNotIn('Rainbow training available', html)
        self.assertNotRegex(html, r'>[x×]2<')

    def test_legacy_keeps_eight_slots_and_doubled_facility_reward(self):
        self.helper.carrotjuicer.get_helper_ui_mode.return_value = "legacy"
        html = self.render(grandmasters_turn())
        board = re.search(r'<table id="gm-fragments">(.*?)</table>', html)
        self.assertIsNotNone(board)
        self.assertEqual(len(re.findall(r'<td\b', board[1])), 8)
        self.assertRegex(html, r'>[x×]2<')
        self.assertNotIn('aria-label="Insight Tree"', html)

    def test_insight_tree_disclosure_preference_persists_through_server_and_configure(self):
        import types
        import carrotjuicer
        import settings as settings_mod
        import umaserver

        settings_store = {
            "browser_topmost": False,
            "browser_pair": True,
            "gm_insight_tree_open": True,
            "helper_theme": "dark",
            "custom_theme_accent": "#4da6ff",
        }
        self.assertIn("gm_insight_tree_open", settings_mod.DefaultSettings._settings)
        self.assertTrue(settings_mod.DefaultSettings._settings["gm_insight_tree_open"].hidden)
        self.assertTrue(settings_mod.DefaultSettings._settings["gm_insight_tree_open"].value)

        juicer = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        juicer.threader = types.SimpleNamespace(settings=settings_store)

        with mock.patch.object(umaserver, "_get_carrotjuicer", return_value=juicer):
            client = umaserver.app.test_client()
            resp = client.post("/gm-insight-tree", data="false", content_type="application/json")
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(settings_store["gm_insight_tree_open"])

            resp = client.post("/gm-insight-tree", data="true", content_type="application/json")
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(settings_store["gm_insight_tree_open"])

            resp = client.post("/gm-insight-tree", data="false", content_type="application/json")
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(settings_store["gm_insight_tree_open"])

        browser = mock.Mock()
        browser.threader = types.SimpleNamespace(settings=settings_store, carrotjuicer=None)
        with mock.patch.object(carrotjuicer.helper_theme, "build_theme", return_value={}):
            carrotjuicer.setup_modern_helper_page(browser, "https://gametora.com/umamusume/training-event-helper")
        call_args = browser.execute_script.call_args.args
        self.assertIn("gmDetailsOpen: arguments[4]", call_args[0])
        self.assertIs(call_args[5], False)


if __name__ == "__main__":
    unittest.main()
