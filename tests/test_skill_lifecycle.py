"""Regression coverage for commands arriving independently of Selenium."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "umalauncher"))
import carrotjuicer
import umaserver


class SkillLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.cj = cj = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        cj._initialize_skill_simulation()
        cj._skill_window_token = "current"
        cj.last_helper_data = None
        cj.skill_browser = Mock()
        cj.skill_browser.alive.return_value = True
        self.enterContext(patch.object(umaserver, "threader", SimpleNamespace(carrotjuicer=cj)))
        self.client = umaserver.app.test_client()

    def test_first_ace_runs_once_and_training_only_updates_offers(self):
        cj = self.cj
        cj.should_stop = False
        chara = dict(start_time=10, card_id=20, race_running_style=1, skill_array=[], skill_tips_array=[])
        cj.last_helper_data = {"chara_info": chara}
        cj.skill_data = {}
        selection = dict(cmId=1, style="NIGE", mode="ace", pageId="page", version=1, choices={}, pending=False)
        cj.skill_browser.execute_script.return_value = selection
        cj._skill_data_worker = Mock()
        cj._skill_data_worker.submit.side_effect = range(1, 9)

        def tick(update=None, completion=None):
            cj._update_bashin_skill_window(update, completion, allow_reopen=False)

        def prepared(revision, ids):
            snapshot = dict(careerId="10:20", selectionVersion=selection["version"], meta={"cmId": 1},
                            baseSetting={"umaStatus": {"style": "NIGE"}},
                            skills=[{"id": str(sid)} for sid in ids])
            return revision, dict(payload={"unacquiredSkillIds": ids},
                                  snapshot=snapshot, skillDataPath="skills"), None

        tick()
        tick(completion=prepared(1, [1]))
        self.assertFalse(cj._skill_window_rerun_requested)
        cj.skill_browser.execute_script.assert_any_call(
            carrotjuicer.gt_scripts.SKILL_WINDOW_OFFERS_JS, prepared(1, [1])[1]["snapshot"], True)
        generation, key, payload, _ = cj._skill_sim_pending
        cj._skill_sim_pending = None
        cj._skill_sim_active_generation = generation
        chara["skill_tips_array"].append(dict(group_id=2, rarity=1))
        tick()
        tick(completion=prepared(2, [1, 2]))
        self.assertEqual(payload["unacquiredSkillIds"], [1])
        self.assertFalse(cj._skill_window_rerun_requested)
        tick(update=(generation, key, {"type": "progress", "completed": 32}))
        preview = next(call.args[1] for call in cj.skill_browser.execute_script.call_args_list
                       if "window.loadLauncherProgress(arguments[0])" in call.args[0])
        self.assertEqual(preview["skills"], [{"id": "1"}, {"id": "2"}])
        cj._skill_sim_active_generation = None
        tick(update=(generation, key, {"runs": 1000}))
        self.assertIsNone(cj._skill_sim_pending)
        chara["skill_array"].append(dict(skill_id=1, level=1))
        chara["speed"] = 900
        tick()
        tick(completion=prepared(3, [2]))
        self.assertIsNone(cj._skill_sim_pending)
        self.assertFalse(cj._skill_window_rerun_requested)
        selection.update(mode="rating", version=2)
        tick()
        selection.update(mode="ace", version=3)
        tick()
        tick(completion=prepared(5, [2]))
        self.assertIsNone(cj._skill_sim_pending)
        self.assertTrue(cj.request_skill_simulation_rerun("current"))
        tick()
        tick(completion=prepared(6, [2]))
        self.assertEqual(cj._skill_sim_pending[2]["unacquiredSkillIds"], [2])

    def test_parent_first_and_stop_do_not_rearm_ace_until_window_reopens(self):
        cj = self.cj
        cj.should_stop = False
        chara = dict(start_time=10, card_id=20, race_running_style=1, skill_array=[], skill_tips_array=[])
        cj.last_helper_data = {"chara_info": chara}
        cj.skill_data = {}
        selection = dict(cmId=1, style="NIGE", mode="rating", pageId="page", version=1, choices={})
        cj.skill_browser.execute_script.return_value = selection
        cj._skill_data_worker = Mock()

        def tick():
            cj._update_bashin_skill_window(None, None, allow_reopen=False)

        tick()
        self.assertFalse(cj._skill_window_rerun_requested)
        selection.update(mode="ace", version=2)
        tick()
        self.assertTrue(cj._skill_window_rerun_requested)
        self.assertTrue(cj.request_skill_simulation_stop("current"))
        self.assertTrue(cj._cancel_requested_skill_simulation())
        selection.update(version=3)
        chara["speed"] = 900
        tick()
        self.assertFalse(cj._skill_window_rerun_requested)
        self.assertIsNone(cj._skill_sim_pending)
        cj._reset_skill_window()
        selection.update(pageId="reopened", version=1)
        tick()
        self.assertTrue(cj._skill_window_rerun_requested)

    def test_clicks_do_not_queue_a_second_evaluation(self):
        cj = self.cj
        for _ in range(3):
            response = self.client.post("/rerun-skill-simulation", data="current")
            self.assertEqual(response.status_code, 200)
        self.assertTrue(cj._force_next_skill_simulation)
        cj._force_next_skill_simulation = False
        cj._skill_window_rerun_requested = True
        self.assertTrue(cj.request_skill_simulation_rerun("current"))
        self.assertFalse(cj._force_next_skill_simulation)
        cj._skill_window_rerun_requested = False
        key = cj._queue_skill_simulation({}, "snapshot")
        generation = cj._skill_sim_generation
        self.assertIsNone(cj._queue_skill_simulation({}, "snapshot"))
        self.assertEqual(cj._skill_sim_generation, generation)
        cj._skill_sim_pending = None
        cj._skill_sim_active_generation = generation
        self.assertTrue(cj.request_skill_simulation_rerun("current"))
        self.assertFalse(cj._force_next_skill_simulation)
        cj._skill_sim_active_generation = None
        cj._skill_sim_update = (generation, key, {"runs": 1000})
        self.assertTrue(cj.request_skill_simulation_rerun("current"))
        self.assertFalse(cj._force_next_skill_simulation)
        self.assertEqual(cj._take_skill_simulation_update()[2]["runs"], 1000)

    def test_stop_interrupts_engine_before_any_browser_tick_and_rejects_late_output(self):
        cj = self.cj
        engine = cj._skill_sim_process = Mock()
        engine.poll.return_value = None
        cj._skill_sim_active_generation = generation = cj._skill_sim_generation
        cj._skill_window_rerun_requested = True
        cj._publish_skill_progress(generation, "key", {"completed": 32})
        for _ in range(2):
            self.assertEqual(self.client.post("/stop-skill-simulation", data="current").status_code, 200)
        engine.terminate.assert_called_once()
        self.assertEqual(cj.skill_browser.mock_calls, [])
        self.assertFalse(cj._skill_window_rerun_requested)
        self.assertFalse(cj.request_skill_simulation_rerun("current"))
        self.assertIsNone(cj._queue_skill_simulation({}, "snapshot"))
        cj._publish_skill_progress(generation, "key", {"completed": 96})
        self.assertIsNone(cj._take_skill_simulation_update())
        self.assertTrue(cj._cancel_requested_skill_simulation())
        self.assertFalse(cj._cancel_requested_skill_simulation())
        self.assertTrue(cj.request_skill_simulation_rerun("current"))
        self.assertTrue(cj._force_next_skill_simulation)

    def test_late_close_from_old_window_does_not_cancel_new_run(self):
        cj = self.cj
        cj._reset_skill_window()
        cj._skill_window_token = "reopened"
        engine = cj._skill_sim_process = Mock()
        engine.poll.return_value = None
        for route in ("/stop-skill-simulation", "/rerun-skill-simulation"):
            self.assertEqual(self.client.post(route, data="current").status_code, 409)
        engine.terminate.assert_not_called()
        self.assertFalse(cj._force_next_skill_simulation)
        self.assertFalse(cj._skill_sim_cancel_requested)

    def test_end_training_cancels_before_browser_cleanup(self):
        cj = self.cj
        cj.training_tracker = cj.skill_browser = cj.schedule_browser = None
        cj.close_event_window = cj.close_browser = Mock()
        cj.close_active_event_drawer = Mock()
        engine = cj._skill_sim_process = Mock()
        engine.poll.return_value = None
        cj.close_active_event_drawer.side_effect = engine.terminate.assert_called_once
        cj._force_next_skill_simulation = cj.open_skill_window = True
        cj.end_training()
        self.assertFalse(cj.open_skill_window)
        self.assertFalse(cj._force_next_skill_simulation)
        self.assertIsNone(cj._skill_window_token)
