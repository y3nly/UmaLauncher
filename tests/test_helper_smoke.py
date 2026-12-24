from __future__ import annotations

from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import helper_table
import grand_live
import helper_table_elements
import umaserver


class HelperAndServerFunctionalTests(unittest.TestCase):
    def test_grand_live_lesson_purchase_updates_remaining_points(self):
        shop = grand_live.GrandLiveSuggester()
        catalog = {40001: dict(name="Song", effect="Perf +1", type=4, song_id=40001,
                               cost={key: 10 if key == "dance" else 0 for key in grand_live.TOKENS})}
        packet = dict(chara_info=dict(scenario_id=3, turn=5, start_time="test"),
                      live_data_set=dict(live_performance_info=dict.fromkeys(grand_live.TOKENS, 20),
                                         next_square_info_array=[dict(square_id=40001, square_num=1)]))
        self.assertFalse(shop.record_response(packet, catalog))
        self.assertTrue(shop.rank(packet, catalog)["choices"][0]["affordable"])
        shop.record_request({"square_id": 40001}, catalog)
        self.assertTrue(shop.record_response({"live_data_set": {"live_performance_info": {"dance": 10}}}, catalog))
        self.assertEqual(shop.live["live_performance_info"]["dance"], 10)
        self.assertEqual(shop.live["live_performance_info"]["vocal"], 20)

    def test_modern_grand_live_gauges_stack_below_races(self):
        setting = lambda value: types.SimpleNamespace(value=value)
        preset = helper_table_elements.Preset.__new__(
            helper_table_elements.Preset
        )
        preset.initialized_rows = []
        preset.settings = types.SimpleNamespace(
            support_bonds=setting(0),
            hide_support_bonds=setting(False),
            energy_enabled=setting(True),
            progress_bar=setting(False),
            schedule_enabled=setting(False),
            scenario_specific_enabled=setting(True),
        )
        facilities = ("speed", "stamina", "power", "guts", "wiz")
        main_info = {
            "scenario_id": 3,
            "scenario_name": "Grand Live",
            "trainee_name": "Fixture",
            "motivation": "Normal",
            "stats": {facility: 100 for facility in facilities},
            "turn": 20,
            "skillpt": 100,
            "fans": 1_000,
            "energy": 50,
            "max_energy": 100,
            "gl_stats": {
                "dance": 1,
                "passion": 2,
                "vocal": 3,
                "visual": 4,
                "mental": 5,
            },
            "g1_races": [{
                "name": "Fixture Stakes",
                "thumb_url": helper_table.util.get_helper_artwork_url("race_banners/9020.webp"),
            }, {"name": "Race without artwork", "thumb_url": None}],
        }
        command_info = {
            facility: {"partners": []}
            for facility in facilities
        }

        rendered = preset.generate_modern_overlay(main_info, command_info)

        self.assertNotIn('id="gl-tokens"', rendered)
        self.assertIn('class="modern-lower-side"', rendered)
        self.assertIn('class="modern-gl-panel"', rendered)
        self.assertNotIn('class="modern-gl-label"', rendered)
        self.assertLess(
            rendered.index('class="modern-g1-panel"'),
            rendered.index('class="modern-gl-panel"'),
        )
        self.assertIn('src="http://127.0.0.1:3150/training-helper/assets/race_banners/9020.webp"', rendered)
        self.assertIn('src="http://127.0.0.1:3150/scenario-assets/gl/tokens/dance.png"', rendered)
        self.assertNotIn("data:image/png;base64,", rendered)
        self.assertIn('title="Race without artwork">Race without artwork</span>', rendered)
        token_positions = [
            rendered.index(f'aria-label="{label} {value}"')
            for label, value in (
                ("Dance", 1),
                ("Passion", 2),
                ("Vocal", 3),
                ("Visual", 4),
                ("Mental", 5),
            )
        ]
        self.assertEqual(token_positions, sorted(token_positions))
        for token_type, value in main_info["gl_stats"].items():
            self.assertIn(
                f'data-stat-key="gl-{token_type}" data-stat-value="{value}"',
                rendered,
            )

    def test_modern_helper_assets_and_events_route_are_served(self):
        juicer = types.SimpleNamespace(open_event_window=False)
        previous_threader = umaserver.threader
        self.addCleanup(setattr, umaserver, "threader", previous_threader)
        umaserver.threader = types.SimpleNamespace(carrotjuicer=juicer)
        client = umaserver.app.test_client()

        dashboard = client.get("/training-helper")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Training Helper | UmaLauncher", dashboard.data)
        self.assertIn(b'id="open-events"', dashboard.data)
        self.assertIn(b'img-src', dashboard.data)
        dashboard.close()

        icon = client.get("/training-helper/assets/guts.png")
        self.assertEqual(icon.status_code, 200)
        self.assertTrue(icon.data.startswith(b"\x89PNG"))
        icon.close()

        for path in ("race_banners/9020.webp", "portraits/1001.webp", "race_ribbons/utx_txt_grade_ribbon_05.webp"):
            with self.subTest(path=path), client.get(f"/training-helper/assets/{path}") as image:
                self.assertEqual(image.status_code, 200)
                self.assertEqual(image.mimetype, "image/webp")

        for path in (
            "gm/frag_01.png",
            "gl/tokens/dance.png",
            "mant/coin.png",
            "uaf/sports/2101.png",
            "uaf/genres/2100.png",
            "gff/vegetables/pt.png",
            "rmu/101.png",
            "dreams/0.png",
        ):
            with self.subTest(scenario_path=path), client.get(f"/scenario-assets/{path}") as image:
                self.assertEqual(image.status_code, 200)
                self.assertEqual(image.mimetype, "image/png")
                self.assertTrue(image.data.startswith(b"\x89PNG"))
                self.assertIn("max-age=86400", image.headers.get("Cache-Control", ""))

        for blocked in (
            "/scenario-assets/globalsim/race_engine_rs_v2.exe",
            "/scenario-assets/training_helper/guts.png",
            "/scenario-assets/icon/global/default.ico",
            "/scenario-assets/gm/../training_helper/guts.png",
            "/scenario-assets/gm/not_a_png.txt",
        ):
            with self.subTest(blocked=blocked), client.get(blocked) as response:
                self.assertEqual(response.status_code, 404)

        for loader in (
            helper_table.util.get_gm_fragment_dict,
            helper_table.util.get_gl_token_dict,
            helper_table.util.get_uaf_sport_image_dict,
            helper_table.util.get_uaf_genre_image_dict,
            helper_table.util.get_gff_veg_image_dict,
            helper_table.util.get_rmu_image_dict,
            helper_table.util.get_dreams_image_dict,
            helper_table.util.get_mant_image_dict,
        ):
            mapping = loader(force=True)
            self.assertTrue(mapping)
            for url in mapping.values():
                self.assertTrue(url.startswith("http://127.0.0.1:3150/scenario-assets/"), url)
                self.assertTrue(url.endswith(".png"), url)

        self.assertEqual(client.post("/open-event-window").status_code, 200)
        self.assertTrue(juicer.open_event_window)

    def test_g1_banner_uses_master_thumbnail_id_for_alternate_program(self):
        programs = {
            1: {"base_program_id": 2, "race_instance_id": 123456},
            2: {"base_program_id": 0, "race_grade": 100, "race_thumbnail_id": 9020},
        }
        with (
            patch.object(helper_table.mdb, "get_program_id_data", programs.get),
            patch.object(helper_table.mdb, "get_race_program_name_dict", return_value={2: "Fixture Stakes"}),
        ):
            races = helper_table.get_modern_g1_races([{"program_id": 1}, {"program_id": 2}])
        self.assertEqual(races, [{
            "name": "Fixture Stakes",
            "thumb_url": "http://127.0.0.1:3150/training-helper/assets/race_banners/9020.webp",
        }])


if __name__ == "__main__":
    unittest.main()
