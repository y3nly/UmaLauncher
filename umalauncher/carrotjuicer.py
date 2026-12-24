import copy
import functools
import json
import math
import os
import secrets
import select
import socket
import subprocess
import tempfile
import threading
import time
import traceback
from contextlib import nullcontext
from datetime import datetime

from loguru import logger
from selenium.common.exceptions import NoSuchWindowException
from selenium.webdriver.support.ui import WebDriverWait

import carrot_protocol
import constants
import gametora_scripts as gt_scripts
import grand_live
import helper_table
import helper_theme
import horsium
import mdb
import runtime_extensions
import skill_globalsim
import skill_planner
import skill_simulation
import training_tracker
import util

unpack = carrot_protocol.unpack

_TRACKBLAZER_RACE_NAME_ALIASES = {
    "Tokyo Yushun (Japanese Derby)": "Japanese Derby (Tokyo Yushun)",
    "Milers Cup": "Milers Cup (Yomiuri)",
    "JBC Ladies’ Classic": "JBC Ladies' Classic",
}
_APTITUDE_RANK_MAP = {1: "G", 2: "F", 3: "E", 4: "D", 5: "C", 6: "B", 7: "A", 8: "S"}
_GRANDMASTERS_UPDATE_KEYS = (
    "spirit_info_array",
    "venus_chara_info_array",
    "venus_chara_command_info_array",
    "venus_spirit_active_effect_info_array",
    "command_info_array",
    "evaluation_info_array",
)
_MAX_DATAGRAMS_PER_DRAIN = 64


def is_valid_window_rect(rect):
    if not rect:
        return False
    try:
        if isinstance(rect, dict):
            values = (rect["x"], rect["y"], rect["width"], rect["height"])
        else:
            values = rect[:4]
        x, y, width, height = (float(value) for value in values)
    except (KeyError, TypeError, ValueError):
        return False
    return (
        all(math.isfinite(value) for value in (x, y, width, height))
        and width > 0
        and height > 0
    )


def normalize_choice_array(value):
    """Return well-formed choice dictionaries from a packet value."""
    if isinstance(value, dict):
        value = value.get("choice_array") or value.get("choices") or []
    if not isinstance(value, list):
        return []
    return [choice for choice in value if isinstance(choice, dict)]


class CarrotJuicer:
    HELPER_UI_LEGACY = 0
    HELPER_UI_MODERN = 1
    MODERN_HELPER_TITLE = "Training Helper | UmaLauncher"
    MODERN_HELPER_URL = "http://127.0.0.1:3150/training-helper"
    EVENTS_WINDOW_TITLE = "Events | UmaLauncher"
    GAMETORA_EVENT_FRAME_ID = "gametora-event-frame"
    GAMETORA_FRAME_RETRY_COOLDOWN = 30.0
    EVENT_FOCUS_VERIFY_TIMEOUT = 2.0
    WINDOW_MAINTENANCE_INTERVAL = 0.5
    SELENIUM_HEALTH_INTERVAL = 2.0
    WINDOW_RECT_FIELDS = {
        "helper": ("last_browser_rect", "browser_position"),
        "skill": ("last_skills_rect", "skills_position"),
        "events": ("last_events_rect", "events_position"),
        "schedule": ("last_schedule_rect", "schedule_position"),
    }
    EVENT_ID_TO_POS_STRING_GLB = {
        7005: "Victory!",
        7006: "Solid Showing",
        7007: "Defeat",
    }
    MAX_BUFFER_SIZE = 65535

    browser: horsium.BrowserWindow = None
    threader = None
    helper_table = None
    should_stop = False
    last_browser_rect = None
    browser_topmost = False
    browser_pair = True
    reset_browser = False
    helper_url = None
    training_tracker = None
    previous_request = None
    last_helper_data = None
    active_helper_mode = None
    previous_race_program_id = None
    last_data = None
    open_skill_window = False
    _refresh_skill_window = False
    skill_browser = None
    last_skills_rect = None
    open_event_window = False
    event_browser = None
    last_events_rect = None
    open_schedule_window = False
    schedule_browser = None
    last_schedule_rect = None
    sock: socket.socket = None
    key = None
    iv = None
    encrypted_data = None

    def __init__(self, threader):
        self.threader = threader
        self.should_stop = False
        self.browser = None
        self.skill_browser = None
        self.event_browser = None
        self.schedule_browser = None
        self.open_skill_window = False
        self._refresh_skill_window = False
        self.open_event_window = False
        self.open_schedule_window = False
        self.last_browser_rect = None
        self.last_skills_rect = None
        self.last_events_rect = None
        self.last_schedule_rect = None
        self.browser_topmost = False
        self.browser_pair = True
        self.reset_browser = False
        self.helper_url = None
        self.training_tracker = None
        self.previous_request = None
        self.last_helper_data = None
        self.active_helper_mode = None
        self.previous_race_program_id = None
        self.last_data = None
        self.completed_races = []
        self.extra_race_info = []
        self.sock = None
        self.key = None
        self.iv = None
        self.encrypted_data = None
        self._multipart_chunks = None
        self._rect_lock = threading.Lock()
        self._rect_versions = {name: 0 for name in self.WINDOW_RECT_FIELDS}
        self._event_lock = threading.RLock()
        self._helper_render_lock = threading.RLock()
        self._pending_helper_refresh = False
        self._close_transients_requested = False
        self._synced_race_history_count = 0

        self._initialize_skill_simulation()

        # Establish the master.mdb fingerprint before binding the cached dict
        # references below. Later attestation/training refreshes can then use
        # the cheap unchanged-database fast path instead of rebuilding twice.
        mdb.update_mdb_cache()
        self._bind_mdb_caches()

        self.skill_data = {}
        self.style = ""

        self.runtime_extensions = runtime_extensions.create(self)
        self.grand_live_suggester = grand_live.GrandLiveSuggester()
        self.helper_table = helper_table.HelperTable(self)
        self._event_generation = 0
        self._active_event_generation = None
        self._active_event_id = None
        self._active_event_source_available = False
        self._modern_event_chain = None
        self._modern_gametora_event = None
        self._pending_event_selection = None
        self._event_drawer_close_pending = None
        self._skill_sim_thread.start()

    def _bind_mdb_caches(self):
        self.skill_id_dict = mdb.get_skill_id_dict()
        self.status_name_dict = mdb.get_status_name_dict()
        self.skill_costs_dict = mdb.get_skill_costs_dict()

    def _refresh_mdb_caches(self):
        if mdb.update_mdb_cache():
            self._bind_mdb_caches()
            extensions = getattr(self, "runtime_extensions", None)
            if extensions is not None:
                extensions.on_mdb_refreshed()

    def _initialize_skill_simulation(self):
        # Only the browser thread submits work. HTTP can cancel it directly
        # while the single simulation worker waits on the engine's stdout.
        self._skill_sim_condition = threading.Condition()
        self._skill_window_token = None
        self._force_next_skill_simulation = False
        self._skill_sim_pending = None
        self._skill_sim_update = None
        self._skill_window_selection_key = None
        self._skill_window_first_ace = True
        self._skill_window_data_key = None
        self._skill_window_prepared = None
        self._skill_window_data_revision = None
        self._skill_window_requested_key = None
        self._skill_window_requested_snapshot = None
        self._skill_window_rerun_requested = False
        self._skill_sim_data = skill_simulation.SkillDataSnapshot(
            util.get_appdata("skill-simulator"),
        )
        self._skill_window_data = skill_planner.SkillWindowData(self._skill_sim_data)
        self._skill_data_worker = skill_planner.PreparationWorker(
            self._skill_window_data.prepare, self._skill_window_data.replan
        )
        self._skill_sim_active_generation = None
        self._skill_window_last_state_key = None
        self._skill_sim_generation = 0
        self._skill_sim_stop = False
        self._skill_sim_cancel_requested = False
        self._skill_sim_process = None
        self._skill_sim_thread = threading.Thread(
            target=self._skill_simulation_worker,
            name="skill-simulation-worker",
            daemon=True,
        )

    @staticmethod
    def _skill_simulation_key(payload):
        return skill_simulation.fingerprint(payload)

    def _invalidate_skill_simulation_locked(self):
        self._skill_sim_generation += 1
        self._skill_sim_pending = None
        self._skill_sim_update = None
        process = self._skill_sim_process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        return self._skill_sim_generation

    def _take_skill_data_completion(self):
        return self._skill_data_worker.take()

    def _skill_sim_busy_locked(self):
        return (
            self._skill_sim_pending is not None
            or self._skill_sim_update is not None
            or self._skill_sim_active_generation == self._skill_sim_generation
        )

    def _queue_skill_simulation(self, payload, skill_data_path):
        """Admit one run, including when Stop arrives during a browser command."""
        request_key = self._skill_simulation_key(payload)
        with self._skill_sim_condition:
            if self._skill_sim_stop or self._skill_sim_cancel_requested or self._skill_sim_busy_locked():
                return None
            self._skill_sim_generation += 1
            generation = self._skill_sim_generation
            self._skill_sim_pending = (generation, request_key, payload, skill_data_path)
            self._skill_sim_condition.notify()
        return request_key

    def _publish_skill_progress(self, generation, request_key, progress):
        # The browser-owning thread takes the latest update on its next tick.
        with self._skill_sim_condition:
            if (
                generation == self._skill_sim_generation
                and not self._skill_sim_stop
                and not self._skill_sim_cancel_requested
            ):
                self._skill_sim_update = (generation, request_key, progress)

    def _skill_simulation_worker(self):
        while True:
            with self._skill_sim_condition:
                self._skill_sim_condition.wait_for(
                    lambda: self._skill_sim_stop or self._skill_sim_pending is not None
                )
                if self._skill_sim_stop:
                    return
                generation, request_key, payload, snapshot_path = self._skill_sim_pending
                self._skill_sim_pending = None
                self._skill_sim_active_generation = generation

            result = {}
            try:
                with self._skill_sim_condition:
                    if self._skill_sim_stop or generation != self._skill_sim_generation:
                        continue

                start = time.monotonic()
                logger.debug(
                    f"Starting skill simulation {generation}: {len(payload['unacquiredSkillIds'])} "
                    f"candidates, {payload['iterations']} runs, {payload.get('simulationMode', 'full')}"
                )
                result = self.run_simulation(
                    util.get_asset("_assets/globalsim/race_engine_rs_v2.exe"),
                    payload,
                    expected_generation=generation,
                    skill_data_path=snapshot_path,
                    on_progress=functools.partial(
                        self._publish_skill_progress, generation, request_key
                    ),
                )
                outcome = "finished computing" if result else "failed"
                if self._skill_sim_stop or generation != self._skill_sim_generation:
                    outcome = "cancelled"
                seed = f", seed {result['seedBase']}" if "seedBase" in result else ""
                logger.debug(f"Skill simulation {generation} {outcome} in {time.monotonic() - start:.3f}s{seed}")
            except Exception:
                logger.error(f"Unexpected skill simulation failure:\n{traceback.format_exc()}")
                result = {}
            finally:
                with self._skill_sim_condition:
                    self._skill_sim_active_generation = None
                    if not self._skill_sim_stop and generation == self._skill_sim_generation:
                        self._skill_sim_update = (generation, request_key, result)

    def _skill_window_state_key(self):
        chara_info = (self.last_helper_data or {}).get("chara_info")
        # Refresh offers, costs and ratings independently of the Ace simulation.
        return skill_planner.trainee_key(chara_info, self.skill_data) if chara_info else None

    def _take_skill_simulation_update(self):
        with self._skill_sim_condition:
            update = self._skill_sim_update
            self._skill_sim_update = None
            return update

    def _show_skill_simulation_update(self, update, selection):
        """Deliver on the browser thread. Return true if a final result was imported."""
        generation, key, results = update
        if generation != self._skill_sim_generation or key != self._skill_window_requested_key:
            return False
        submitted = self._skill_window_requested_snapshot
        if results.get("type") == "progress":
            if (
                selection["mode"] == "ace"
                and submitted["pageId"] == selection["pageId"]
                and submitted["selectionVersion"] == selection["version"]
            ):
                self.skill_browser.execute_script(
                    "if (window.loadLauncherProgress) return window.loadLauncherProgress(arguments[0]);",
                    dict(submitted, progress=results, runGeneration=generation),
                )
        elif results:
            snapshot = dict(submitted, results=results, runGeneration=generation)
            imported = self.skill_browser.execute_script(
                "return window.loadLauncherData(arguments[0]);", snapshot
            )
            if imported:
                logger.debug(
                    f"Visualizer accepted skill simulation {generation} "
                    f"({len(results.get('candidates', {}))} candidates, {selection['style']})"
                )
            else:
                logger.warning(
                    f"Visualizer did not accept skill simulation {generation}. "
                    f"Submitted {submitted['meta']['cmId']}/{submitted['baseSetting']['umaStatus']['style']} "
                    f"v{submitted['selectionVersion']}, current {selection['mode']} "
                    f"{selection['cmId']}/{selection['style']} v{selection['version']}, "
                    f"same page={submitted['pageId'] == selection['pageId']}"
                )
            return imported
        elif not self._skill_window_rerun_requested:
            self.set_skill_window_sim_status("error", "Simulation failed; click Run to retry")
        return False

    def request_skill_simulation_rerun(self, token):
        """Ignore duplicate Run clicks and requests from a previous window."""
        with self._skill_sim_condition:
            if not token or token != self._skill_window_token or self._skill_sim_stop:
                return False
            if self._skill_sim_cancel_requested:
                return False
            self._refresh_skill_window = True
            if (self._force_next_skill_simulation or self._skill_window_rerun_requested
                    or self._skill_sim_busy_locked()):
                return True
            self._force_next_skill_simulation = True
            return True

    def request_skill_simulation_stop(self, token):
        """Stop from the HTTP thread even if WebDriver is blocked on another window."""
        with self._skill_sim_condition:
            if not token or token != self._skill_window_token:
                return False
            if self._skill_sim_cancel_requested:
                return True
            self._skill_sim_cancel_requested = True
            self._invalidate_skill_simulation_locked()
            self._force_next_skill_simulation = False
            self._skill_window_rerun_requested = False
            self._skill_data_worker.cancel()
            return True

    def _reset_skill_window(self):
        """Retire the window's work before any potentially blocking browser cleanup."""
        with self._skill_sim_condition:
            self._skill_window_token = None
            self._invalidate_skill_simulation_locked()
            self._clear_skill_requests_locked()
            self._skill_window_selection_key = None
            self._skill_window_first_ace = True
            self._skill_window_last_state_key = None

    def _clear_skill_requests_locked(self):
        self._skill_data_worker.cancel()
        self._skill_window_requested_key = None
        self._skill_window_requested_snapshot = None
        self._skill_window_data_key = None
        self._skill_window_data_revision = None
        self._skill_window_prepared = None
        self._skill_window_rerun_requested = False
        self._force_next_skill_simulation = False
        self._skill_sim_cancel_requested = False
        self._refresh_skill_window = False

    def request_skill_window_update(self):
        """Read the new mode/selection/planner choices on the browser thread."""
        self._refresh_skill_window = True

    def request_skill_plan(self, request):
        # HTTP waits on the worker, without entering the browser/packet cadence.
        return self._skill_data_worker.submit_plan(request).result()

    def _cancel_requested_skill_simulation(self):
        """Finish Stop on the browser thread, discarding any racing preparation."""
        with self._skill_sim_condition:
            if not self._skill_sim_cancel_requested:
                return False
            self._clear_skill_requests_locked()
        if self.skill_browser and not self.skill_browser.alive():
            self._retire_auxiliary_window("skill", "skill_browser")
            return True
        self._skill_window_last_state_key = self._skill_window_state_key()
        self.set_skill_window_sim_status("stopped", "Stopped")
        return True

    def _stop_skill_simulation_worker(self):
        self._skill_data_worker.stop()
        thread = getattr(self, "_skill_sim_thread", None)
        if not thread:
            return

        with self._skill_sim_condition:
            self._skill_sim_stop = True
            self._skill_sim_pending = None
            process = self._skill_sim_process
            self._skill_sim_condition.notify_all()

        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()
            except OSError:
                pass

        if thread is not threading.current_thread():
            thread.join(timeout=5.0)
        if thread.is_alive():
            logger.warning("Timed out waiting for the skill simulation worker to stop")

    def set_skill_window_sim_status(self, status, message=None):
        if not self.skill_browser or not self.skill_browser.alive():
            return
        self.skill_browser.execute_script(gt_scripts.SKILL_WINDOW_STATUS_JS, status, message or "")

    def load_request(self, message, is_json=False):
        """Decode a request received from CarrotBlender."""
        del is_json
        return carrot_protocol.load_request_payload(message)

    def create_gametora_helper_url_from_start(self, packet_data):
        if "start_chara" not in packet_data:
            return None
        d = packet_data["start_chara"]
        supports = d["support_card_ids"] + [d["friend_support_card_info"]["support_card_id"]]
        return util.create_gametora_helper_url(d["card_id"], d["scenario_id"], supports)

    def to_json(self, packet, out_name="packet.json"):
        packets_dir = os.path.join(util.get_relative(""), "packets")
        os.makedirs(packets_dir, exist_ok=True)
        out_path = os.path.join(packets_dir, out_name)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(packet, indent=4, ensure_ascii=False))

    def to_txt(self, data, out_name="packet.txt"):
        packets_dir = os.path.join(util.get_relative(""), "races")
        os.makedirs(packets_dir, exist_ok=True)
        out_path = os.path.join(packets_dir, out_name)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(data)

    def _is_stopping(self):
        return self.should_stop or getattr(self.threader, "should_stop", False)

    def open_helper(self):
        if self._is_stopping():
            return
        self.close_browser()

        helper_mode = self.get_helper_ui_mode()
        event_browser = getattr(self, "event_browser", None)
        if event_browser and (
            helper_mode != self.HELPER_UI_MODERN
            or getattr(event_browser, "url", None) != self.helper_url
        ):
            try:
                reopen_events = (
                    helper_mode == self.HELPER_UI_MODERN
                    and event_browser.alive()
                )
            except Exception:
                reopen_events = False
            self.close_event_window()
            # A new training can arrive without the previous finish packet.
            # Do not leave the visible catalog on the old deck in that case.
            self.open_event_window = reopen_events

        start_pos = self.threader.settings["browser_position"]
        topmost = self.threader.settings["browser_topmost"]
        paired = self.threader.settings["browser_pair"]
        if not is_valid_window_rect(start_pos):
            start_pos = self.get_browser_reset_position()

        if helper_mode == self.HELPER_UI_MODERN:
            browser_url = self.MODERN_HELPER_URL
            window_title = self.MODERN_HELPER_TITLE
            page_setup = functools.partial(
                setup_modern_helper_page,
                gametora_url=self.helper_url,
            )
        else:
            browser_url = self.helper_url
            window_title = None
            page_setup = setup_helper_page

        self.browser = horsium.BrowserWindow(
            browser_url,
            self.threader,
            rect=start_pos,
            run_at_launch=page_setup,
            window_title=window_title,
        )

        self.active_helper_mode = helper_mode
        self.set_browser_topmost(topmost)
        self.set_browser_pair(paired)

    def get_helper_ui_mode(self):
        try:
            selected_mode = int(self.threader.settings["training_helper_ui"])
        except (AttributeError, KeyError, TypeError, ValueError):
            return self.HELPER_UI_LEGACY
        if selected_mode in (self.HELPER_UI_LEGACY, self.HELPER_UI_MODERN):
            return selected_mode
        return self.HELPER_UI_LEGACY

    def apply_modern_helper_theme(self):
        if (
            not self.browser
            or getattr(self, "active_helper_mode", None) != self.HELPER_UI_MODERN
        ):
            return False
        try:
            return bool(self.browser.execute_script(
                "return window.UL_SET_THEME?.(arguments[0]) || false;",
                helper_theme.build_theme(self.threader.settings),
            ))
        except Exception:
            logger.warning(
                f"Could not apply the Modern helper theme:\n{traceback.format_exc()}"
            )
            return False

    def _notify_event_window_open_result(self, opened):
        browser = getattr(self, "browser", None)
        if getattr(self, "active_helper_mode", None) != self.HELPER_UI_MODERN or not browser:
            return
        try:
            if not browser.alive():
                return
            browser.execute_script(
                "window.UL_EVENT_WINDOW_OPEN_RESULT?.(Boolean(arguments[0]));",
                bool(opened),
            )
        except Exception:
            logger.debug(
                f"Could not acknowledge the Events window request:\n{traceback.format_exc()}"
            )

    def close_event_window(self):
        event_browser = getattr(self, "event_browser", None)
        self.event_browser = None
        self.open_event_window = False
        if not event_browser:
            return

        rect_callback = self._prepare_async_rect_capture("events", event_browser)
        self._flush_window_rect("events")
        event_browser.close(rect_callback=rect_callback)

    def update_event_window(self):
        """Create, refresh, or focus the isolated current-run Events window."""
        if (
            self.should_stop
            or self.get_helper_ui_mode() != self.HELPER_UI_MODERN
            or not self.helper_url
        ):
            self._notify_event_window_open_result(False)
            return False

        event_browser = getattr(self, "event_browser", None)
        if event_browser:
            try:
                is_current_run = event_browser.url == self.helper_url
                is_alive = event_browser.alive()
            except Exception:
                is_current_run = False
                is_alive = False

            if is_current_run and is_alive:
                event_browser.focus()
                self._notify_event_window_open_result(True)
                return True

            # A stale URL must never remain visible after the configured run
            # changes. Retiring it also captures its independent geometry.
            self.close_event_window()

        try:
            start_pos = self.threader.settings["events_position"]
        except (AttributeError, KeyError, TypeError):
            start_pos = None
        if not is_valid_window_rect(start_pos):
            start_pos = None

        try:
            event_browser = horsium.BrowserWindow(
                self.helper_url,
                self.threader,
                rect=start_pos,
                run_at_launch=setup_event_window,
                window_title=self.EVENTS_WINDOW_TITLE,
                allow_auto_recovery=False,
            )
        except Exception:
            logger.error(f"Could not open the Events window:\n{traceback.format_exc()}")
            self._notify_event_window_open_result(False)
            return False

        self.event_browser = event_browser
        if event_browser.alive():
            event_browser.focus()
            self._notify_event_window_open_result(True)
            return True
        self._notify_event_window_open_result(False)
        return False

    def get_browser_reset_position(self):
        game_handle = getattr(self.threader, "game_handle", None) or util.get_game_handle()
        if not game_handle:
            return None

        game_rect = util.get_window_rect(game_handle)
        monitor = util.monitor_from_window(game_handle, 2)
        monitor_info = util.get_monitor_info(monitor) if monitor else None
        workspace_rect = monitor_info.get("Work") if monitor_info else None
        if not game_rect or not workspace_rect:
            return None

        left_side = abs(workspace_rect[0] - game_rect[0])
        right_side = abs(game_rect[2] - workspace_rect[2])
        if left_side > right_side:
            left_x = workspace_rect[0] - 5
            width = left_side
        else:
            left_x = game_rect[2] + 5
            width = right_side
        if width <= 0:
            return None
        return [left_x, workspace_rect[1], width, workspace_rect[3] - workspace_rect[1] + 6]

    def close_browser(self):
        browser = self.browser
        rect_callback = self._prepare_async_rect_capture("helper", browser) if browser else None
        self.browser = None
        self.active_helper_mode = None
        self.clear_event_drawer_state()
        if browser:
            self.save_last_browser_rect()
            browser.close(rect_callback=rect_callback)

    def _ensure_rect_tracking(self):
        """Lazily initialize tracking for lightweight test/deserialization paths."""
        if not hasattr(self, "_rect_lock"):
            self._rect_lock = threading.Lock()
        if not hasattr(self, "_rect_versions"):
            self._rect_versions = {name: 0 for name in self.WINDOW_RECT_FIELDS}

    def _ensure_event_lock(self):
        if not hasattr(self, "_event_lock"):
            self._event_lock = threading.RLock()
        return self._event_lock

    def record_window_rect(self, window_name, rect):
        """Record a browser HTTP rect and invalidate older async captures."""
        self._ensure_rect_tracking()
        rect_attr, setting = self.WINDOW_RECT_FIELDS[window_name]
        recorded_rect = dict(rect) if rect is not None else None
        if recorded_rect and not is_valid_window_rect(recorded_rect):
            logger.debug(
                f"Ignoring transient invalid {window_name} window rect: {recorded_rect}"
            )
            return
        with self._rect_lock:
            setattr(self, rect_attr, recorded_rect)
            self._rect_versions[window_name] += 1
            # Persist state and its generation in one ordered critical section
            # so an older async callback cannot write after this newer rect.
            if self.save_rect(recorded_rect, setting):
                setattr(self, rect_attr, None)

    def _prepare_async_rect_capture(self, window_name, browser):
        """Create a final-rect callback guarded by the HTTP rect generation."""
        self._ensure_rect_tracking()
        rect_attr, setting = self.WINDOW_RECT_FIELDS[window_name]
        with self._rect_lock:
            if getattr(self, rect_attr, None) is None and browser.get_last_window_rect():
                setattr(self, rect_attr, browser.get_last_window_rect())
            expected_version = self._rect_versions[window_name]

        def apply_captured_rect(rect):
            if not is_valid_window_rect(rect):
                return
            with self._rect_lock:
                if self._rect_versions[window_name] != expected_version:
                    return
                captured_rect = dict(rect)
                setattr(self, rect_attr, captured_rect)
                self._rect_versions[window_name] += 1
                if self.save_rect(captured_rect, setting):
                    setattr(self, rect_attr, None)

        return apply_captured_rect

    def save_rect(self, rect_var, setting):
        """Persist a window rect if valid; return True when the rect was handled/cleared."""
        if not rect_var:
            return False
        if not is_valid_window_rect(rect_var):
            logger.warning(f"Browser size is invalid for {setting}: {rect_var}")
            return False
        if rect_var["x"] <= -10666 and rect_var["y"] <= -10666:
            logger.warning(f"Browser minimized, cannot save position for {setting}: {rect_var}")
            return True
        rect_list = [rect_var["x"], rect_var["y"], rect_var["width"], rect_var["height"]]
        try:
            saved_rect = self.threader.settings[setting]
        except KeyError:
            saved_rect = None
        if saved_rect != rect_list:
            self.threader.settings[setting] = rect_list
        return True

    def _flush_window_rect(self, window_name):
        self._ensure_rect_tracking()
        rect_attr, setting = self.WINDOW_RECT_FIELDS[window_name]
        with self._rect_lock:
            rect_val = getattr(self, rect_attr, None)
            if self.save_rect(rect_val, setting):
                setattr(self, rect_attr, None)

    def save_last_browser_rect(self):
        self._flush_window_rect("helper")

    def end_training(self):
        self.open_skill_window = False
        self._reset_skill_window()
        if self.training_tracker:
            self.training_tracker = None
        suggester = getattr(self, "grand_live_suggester", None)
        if suggester:
            suggester.reset()
        self.open_event_window = False
        self.close_active_event_drawer()
        self._close_transients_requested = False
        with getattr(self, "_helper_render_lock", nullcontext()):
            self._pending_helper_refresh = False
            self.last_helper_data = None
            self.last_data = None
            self.completed_races = []
            self.extra_race_info = []
            if hasattr(self, "skill_data"):
                self.skill_data = None

        skill_browser = self.skill_browser
        self.skill_browser = None
        if skill_browser:
            rect_callback = self._prepare_async_rect_capture("skill", skill_browser)
            self._flush_window_rect("skill")
            skill_browser.close(rect_callback=rect_callback)

        schedule_browser = self.schedule_browser
        self.schedule_browser = None
        if schedule_browser:
            rect_callback = self._prepare_async_rect_capture("schedule", schedule_browser)
            self._flush_window_rect("schedule")
            schedule_browser.close(rect_callback=rect_callback)

        self.close_event_window()
        self.close_browser()

    def add_response_to_tracker(self, data):
        should_track = self.threader.settings["track_trainings"]
        if self.previous_request:
            if should_track:
                self.training_tracker.add_request(self.previous_request)
            self.previous_request = None
        if should_track:
            self.training_tracker.add_response(data)

    def get_after_race_event_title(self, event_id):
        if not self.previous_race_program_id:
            return ["PREVIOUS RACE UNKNOWN"]

        race_grade = mdb.get_program_id_grade(self.previous_race_program_id)
        if not race_grade:
            logger.error(f"Race grade not found for program id {self.previous_race_program_id}")
            return ["RACE GRADE NOT FOUND"]

        # These aren't on Gametora anymore, but keep them around in case they update the page again.
        grade_text = "Pre/OP" if race_grade > 300 else "G2/G3" if race_grade > 100 else "G1"
        base_title = self.EVENT_ID_TO_POS_STRING_GLB[event_id]
        return [f"{base_title} ({grade_text})", base_title]

    def clear_event_drawer_state(self):
        with self._ensure_event_lock():
            active_generation = getattr(self, "_active_event_generation", None)
            if active_generation is not None:
                self.runtime_extensions.on_event_closed(active_generation)
            self._active_event_generation = None
            self._active_event_id = None
            self._active_event_source_available = False
            self._modern_event_chain = None
            self._modern_gametora_event = None
            self._pending_event_selection = None
            self._event_drawer_close_pending = None

    @staticmethod
    def sanitize_modern_event_chain(chain, fallback_title="Event"):
        if not isinstance(chain, dict):
            return None

        title = str(chain.get("title") or fallback_title or "Event")[:240]
        total = chain.get("total", 1)
        index = chain.get("index", 0)
        packet_index = chain.get("packetIndex", chain.get("packet_index", index))
        if isinstance(total, bool) or isinstance(index, bool) or isinstance(packet_index, bool):
            return None
        try:
            total = max(1, min(20, int(total)))
            index = max(0, min(total - 1, int(index)))
            packet_index = max(0, min(total - 1, int(packet_index)))
        except (TypeError, ValueError):
            return None
        return {
            "title": title,
            "index": index,
            "total": total,
            "packetIndex": packet_index,
        }

    @staticmethod
    def sanitize_gametora_event(event, fallback_title="Event"):
        if not isinstance(event, dict):
            return None

        def clean_text(value, limit):
            return str(value or "").replace("\x00", "")[:limit].strip()

        outcomes = []
        for raw_outcome in (event.get("outcomes") or [])[:8]:
            if not isinstance(raw_outcome, dict):
                continue
            lines = []
            for raw_line in (raw_outcome.get("lines") or [])[:32]:
                if isinstance(raw_line, dict):
                    text = clean_text(raw_line.get("text"), 500)
                    owned = bool(raw_line.get("owned"))
                else:
                    text = clean_text(raw_line, 500)
                    owned = False
                if text:
                    line = {"text": text, "owned": owned}
                    if isinstance(raw_line, dict) and isinstance(raw_line.get("highlights"), list):
                        line["highlights"] = [clean_text(value, 120) for value in raw_line["highlights"][:8]]
                    lines.append(line)
            if lines:
                outcomes.append({
                    "label": clean_text(raw_outcome.get("label"), 80),
                    "lines": lines,
                })

        if not outcomes:
            return None
        return {
            "title": clean_text(event.get("title") or fallback_title, 240),
            "outcomes": outcomes,
        }

    def close_active_event_drawer(self, generation=None):
        with self._ensure_event_lock():
            active_generation = getattr(self, "_active_event_generation", None)
            if active_generation is None:
                return True
            if generation is not None and generation != active_generation:
                return False
            browser = self.browser

        page_closed = True
        if self.get_helper_ui_mode() == self.HELPER_UI_MODERN and browser and browser.alive():
            try:
                if getattr(browser, "gametora_frame_ready", False):
                    browser.execute_script_in_frame(
                        self.GAMETORA_EVENT_FRAME_ID,
                        gt_scripts.CLEAR_FOCUSED_EVENT_JS,
                        timeout=1,
                    )
            except horsium.FrameOperationTimeoutError:
                self._pause_gametora_frame(browser)
            except Exception:
                # Force the next event through full frame setup, which also
                # clears any stale focus CSS before opening support selectors.
                browser.gametora_frame_ready = False
                logger.debug(
                    f"Could not clear modern GameTora event focus:\n{traceback.format_exc()}"
                )
            try:
                page_closed = browser.execute_script(
                    "if (window.UL_CLOSE_EVENT_DRAWER) "
                    "return window.UL_CLOSE_EVENT_DRAWER(arguments[0]);",
                    active_generation,
                )
                page_closed = page_closed is not False
            except Exception:
                logger.debug(f"Could not close modern event drawer:\n{traceback.format_exc()}")
                page_closed = False

        with self._ensure_event_lock():
            if getattr(self, "_active_event_generation", None) != active_generation:
                return True
            if not page_closed:
                self._event_drawer_close_pending = active_generation
                return False
            self.clear_event_drawer_state()
            return True

    def finish_event_selection_response(self, selection):
        """Resolve the drawer associated with the response to a choice request."""
        if not selection or getattr(self, "_pending_event_selection", None) is not selection:
            return
        generation = selection.get("generation")
        self._pending_event_selection = None
        if getattr(self, "_active_event_generation", None) == generation:
            self.close_active_event_drawer(generation)

    def open_modern_event_drawer(self, generation, event_titles):
        fallback_title = str((event_titles or ["Event"])[0])[:240]
        with self._ensure_event_lock():
            chain = self.sanitize_modern_event_chain(
                getattr(self, "_modern_event_chain", None),
                fallback_title,
            )
            title = chain["title"] if chain else fallback_title
            gametora_event = self.sanitize_gametora_event(
                getattr(self, "_modern_gametora_event", None),
                title,
            )
        payload = {
            "generation": generation,
            "title": title,
            "eventSourceAvailable": True,
        }
        if gametora_event:
            payload["gametoraEvent"] = gametora_event
        if chain:
            payload["chain"] = chain
        self.runtime_extensions.enrich_event_payload(payload)
        self.browser.execute_script(
            "return window.UL_OPEN_EVENT_DRAWER(arguments[0]);", payload
        )
        with self._ensure_event_lock():
            if getattr(self, "_active_event_generation", None) == generation:
                self._active_event_source_available = True

    def open_modern_event_error(self, generation, event_titles, event_data, reason):
        title = str((event_titles or ["Event"])[0])[:240]
        story_id = event_data.get("story_id") if isinstance(event_data, dict) else None
        event_id = event_data.get("event_id") if isinstance(event_data, dict) else None
        payload = {
            "generation": generation,
            "title": title,
            "fallbackTitle": "GameTora event unavailable",
            "fallbackMessage": (
                f"Could not display {title!r} in GameTora.\n"
                f"Story ID: {story_id or 'Unknown'}\n"
                f"Event ID: {event_id or 'Unknown'}\n"
                f"Reason: {reason}"
            ),
            "eventSourceAvailable": False,
        }
        self.runtime_extensions.enrich_event_payload(payload)
        self.browser.execute_script(
            "return window.UL_OPEN_EVENT_DRAWER(arguments[0]);", payload
        )
        with self._ensure_event_lock():
            if getattr(self, "_active_event_generation", None) == generation:
                self._active_event_source_available = False

    def navigate_event_chain(self, direction, generation):
        """Show an adjacent GameTora chain card without changing game-event state."""
        with self._ensure_event_lock():
            browser = self.browser
            if (
                direction not in (-1, 1)
                or self.get_helper_ui_mode() != self.HELPER_UI_MODERN
                or generation != getattr(self, "_active_event_generation", None)
                or not getattr(self, "_active_event_source_available", False)
                or not browser
            ):
                return False

        if not browser.alive() or not getattr(browser, "gametora_frame_ready", False):
            return False

        def navigate_with_driver(driver):
            chain = driver.execute_script(gt_scripts.NAVIGATE_EVENT_CHAIN_JS, direction)
            deadline = time.monotonic() + self.EVENT_FOCUS_VERIFY_TIMEOUT
            latest = {"chain": chain, "event": None}
            while True:
                latest = driver.execute_script(gt_scripts.POLL_EVENT_CHAIN_JS) or latest
                event = latest.get("event") if isinstance(latest, dict) else None
                if self.sanitize_gametora_event(event) or time.monotonic() >= deadline:
                    return latest
                time.sleep(0.05)

        try:
            result = browser.run_in_frame(self.GAMETORA_EVENT_FRAME_ID, navigate_with_driver)
        except horsium.FrameOperationTimeoutError:
            self._pause_gametora_frame(browser)
            return False
        except Exception:
            logger.warning(
                f"Could not navigate the GameTora event chain.\n{traceback.format_exc()}"
            )
            return False

        if not isinstance(result, dict):
            return False
        chain = self.sanitize_modern_event_chain(result.get("chain"))
        gametora_event = self.sanitize_gametora_event(
            result.get("event"),
            chain.get("title") if chain else "Event",
        )
        if not chain or not gametora_event:
            return False

        with self._ensure_event_lock():
            if generation != getattr(self, "_active_event_generation", None) or self.browser is not browser:
                return False
            self._modern_event_chain = chain
            self._modern_gametora_event = gametora_event

        browser.execute_script(
            "return window.UL_SET_GAMETORA_EVENT(arguments[0], arguments[1], arguments[2]);",
            gametora_event,
            chain,
            generation,
        )
        self.runtime_extensions.on_event_chain_changed(chain, generation)
        return True

    def _pause_gametora_frame(self, browser):
        if not browser:
            return
        browser.gametora_frame_ready = False
        browser._gametora_frame_retry_after = time.monotonic() + self.GAMETORA_FRAME_RETRY_COOLDOWN
        logger.warning(
            "GameTora event frame unavailable. Skipping lookups for "
            f"{self.GAMETORA_FRAME_RETRY_COOLDOWN:.0f}s while the Modern helper stays open."
        )

    def ensure_modern_event_frame(self):
        if not self.browser:
            return False
        now = time.monotonic()
        if now < getattr(self.browser, "_gametora_frame_retry_after", 0.0):
            return False
        if getattr(self.browser, "gametora_frame_ready", False):
            try:
                healthy = self.browser.execute_script_in_frame(
                    self.GAMETORA_EVENT_FRAME_ID,
                    gt_scripts.FRAME_HEALTH_CHECK_JS,
                    self.helper_url,
                    timeout=2,
                )
                if healthy:
                    return True
                if healthy is None:
                    self._pause_gametora_frame(self.browser)
                    return False
            except horsium.FrameOperationTimeoutError:
                self._pause_gametora_frame(self.browser)
                return False
            except Exception:
                pass
            self.browser.gametora_frame_ready = False
        try:
            setup_gametora_event_frame(self.browser, self.helper_url)
            self.browser._gametora_frame_retry_after = 0.0
            return True
        except Exception:
            self._pause_gametora_frame(self.browser)
            logger.debug(f"GameTora frame setup failed:\n{traceback.format_exc()}")
            return False

    def select_random_support_event(self, event_data, supports):
        support_card_id = (event_data.get("event_contents_info") or {}).get("support_card_id")
        if not support_card_id or support_card_id in supports:
            return True
        logger.info("Random support card detected")

        if self.get_helper_ui_mode() == self.HELPER_UI_MODERN:
            def select_with_driver(driver):
                deadline = time.monotonic() + self.EVENT_FOCUS_VERIFY_TIMEOUT
                last_state = None
                while time.monotonic() < deadline:
                    last_state = driver.execute_script(
                        gt_scripts.SELECT_RANDOM_SUPPORT_MODERN_JS,
                        support_card_id,
                    )
                    if last_state == "ready":
                        return True
                    time.sleep(0.05)

                driver.execute_script(gt_scripts.CLOSE_SUPPORT_DIALOG_JS)
                logger.warning(
                    "GameTora did not finish selecting random support card "
                    f"{support_card_id} (last state: {last_state})."
                )
                return False

            self.browser.execute_script(
                "return window.UL_SET_GAMETORA_LAYOUT_ACTIVE?.(arguments[0]);",
                True,
            )
            try:
                return self.browser.run_in_frame(self.GAMETORA_EVENT_FRAME_ID, select_with_driver)
            finally:
                try:
                    self.browser.execute_script(
                        "return window.UL_SET_GAMETORA_LAYOUT_ACTIVE?.(arguments[0]);",
                        False,
                    )
                except Exception:
                    logger.debug(
                        f"Could not restore the hidden GameTora support selector:\n{traceback.format_exc()}"
                    )

        self.browser.execute_script(gt_scripts.SELECT_RANDOM_SUPPORT_LEGACY_JS, support_card_id)
        return True

    @staticmethod
    def determine_event_element_with_executor(execute_script, event_titles):
        ranked_elements = []
        for event_title in event_titles:
            possible_elements = execute_script(gt_scripts.FIND_EVENT_ELEMENTS_JS, event_title)
            if possible_elements:
                possible_elements.sort(key=lambda item: item[0])
                ranked_elements.append(possible_elements[0])
        if not ranked_elements:
            return None
        ranked_elements.sort(key=lambda item: item[0])
        logger.info(f"Event element: {ranked_elements[0][2]}")
        return ranked_elements[0][1]

    @staticmethod
    def event_choices_are_visible(execute_script, event_element):
        """Verify that GameTora opened the title-matched event popup."""
        return bool(execute_script(gt_scripts.EVENT_CHOICES_VISIBLE_JS, event_element))

    def focus_event_in_gametora(self, event_titles, status_names):
        self._modern_gametora_event = None
        self._last_event_focus_failure = None

        def focus_with_driver(driver):
            event_element = None
            deadline = time.monotonic() + 1.5
            while event_element is None and time.monotonic() < deadline:
                event_element = self.determine_event_element_with_executor(
                    driver.execute_script, event_titles
                )
                if event_element is None:
                    time.sleep(0.1)
            if not event_element:
                self._last_event_focus_failure = (
                    "No title-matched event card was found on the configured GameTora page."
                )
                return False

            chain_info = driver.execute_script(
                gt_scripts.FOCUS_EVENT_MODERN_JS,
                event_element,
                status_names,
            )
            self._modern_event_chain = self.sanitize_modern_event_chain(
                chain_info,
                str((event_titles or ["Event"])[0]),
            )
            verification_deadline = time.monotonic() + self.EVENT_FOCUS_VERIFY_TIMEOUT
            popup_seen = False
            while True:
                if self.event_choices_are_visible(driver.execute_script, event_element):
                    popup_seen = True
                    extracted_event = driver.execute_script(
                        gt_scripts.EXTRACT_FOCUSED_EVENT_JS,
                        event_element,
                    )
                    gametora_event = self.sanitize_gametora_event(
                        extracted_event,
                        str((event_titles or ["Event"])[0]),
                    )
                    if gametora_event:
                        self._modern_gametora_event = gametora_event
                        self._last_event_focus_failure = None
                        return True
                if time.monotonic() >= verification_deadline:
                    break
                time.sleep(0.1)

            # Do not show a partial or unrelated GameTora page when the event
            # popup never became usable. Undo the iframe-only focus changes so
            # a later event starts from a clean page.
            try:
                driver.execute_script(gt_scripts.CLEAR_FOCUSED_EVENT_JS, event_element)
            except Exception:
                pass
            self._last_event_focus_failure = (
                "The title-matched GameTora popup could not be isolated for display."
                if popup_seen
                else "The title-matched GameTora card did not open a visible popup."
            )
            return False

        if self.get_helper_ui_mode() == self.HELPER_UI_MODERN:
            return self.browser.run_in_frame(self.GAMETORA_EVENT_FRAME_ID, focus_with_driver)

        event_element = self.determine_event_element_with_executor(
            self.browser.execute_script, event_titles
        )
        if not event_element:
            return False
        self.browser.execute_script(
            gt_scripts.FOCUS_EVENT_LEGACY_JS,
            event_element,
            status_names,
        )
        return True

    def show_multi_choice_event(self, data, event_data, event_titles, supports):
        modern = self.get_helper_ui_mode() == self.HELPER_UI_MODERN
        chara_info = (
            data.get("chara_info")
            if isinstance(data, dict) and isinstance(data.get("chara_info"), dict)
            else {}
        )
        generation = None
        if modern:
            previous_generation = getattr(self, "_active_event_generation", None)
            if previous_generation is not None:
                self.close_active_event_drawer(previous_generation)
            with self._ensure_event_lock():
                self._event_generation += 1
                generation = self._event_generation
                self._active_event_generation = generation
                self._active_event_id = event_data.get("event_id")
                self._modern_event_chain = None
                self._modern_gametora_event = None
                self._pending_event_selection = None
                self._event_drawer_close_pending = None
            self.runtime_extensions.on_event_opened(generation, data)
            if not self.ensure_modern_event_frame():
                if self._active_event_generation == generation:
                    self.open_modern_event_error(
                        generation,
                        event_titles,
                        event_data,
                        "The configured GameTora frame did not become ready.",
                    )
                return

        source_available = False
        try:
            random_support_ready = self.select_random_support_event(event_data, supports)
            if random_support_ready is False:
                support_card_id = (event_data.get("event_contents_info") or {}).get("support_card_id")
                self._last_event_focus_failure = (
                    f"GameTora could not load random support card {support_card_id} in Quick Lookup."
                )
            else:
                status_names = [
                    self.status_name_dict[status_id]
                    for status_id in chara_info.get("chara_effect_id_array", [])
                    if status_id in self.status_name_dict
                ]
                source_available = self.focus_event_in_gametora(event_titles, status_names)
        except horsium.FrameOperationTimeoutError:
            self._pause_gametora_frame(self.browser)
            self._last_event_focus_failure = "GameTora timed out."
        except Exception:
            logger.warning(
                "Could not focus the GameTora event; leaving the event drawer hidden.\n"
                f"{traceback.format_exc()}"
            )

        if modern and self._active_event_generation == generation:
            if source_available:
                self.open_modern_event_drawer(generation, event_titles)
            else:
                self.browser.gametora_frame_ready = False
                self.open_modern_event_error(
                    generation,
                    event_titles,
                    event_data,
                    getattr(self, "_last_event_focus_failure", None)
                    or "No usable title-matched event card was found.",
                )
        if not source_available:
            logger.info(
                f"Could not find event on GT page: {event_data.get('story_id')} - "
                f"{event_data.get('event_id')} : {event_titles}"
            )

    def _save_debug_response_packets(self, data):
        settings = self.threader.settings
        if settings["save_veteran_packets"] and "trained_chara_array" in data:
            self.to_json(data["trained_chara_array"], "veteran.json")

        if (
            settings["save_friend_veteran_packets"]
            and "succession_trained_chara_data" in data
            and "friend_support_card_data" in data
        ):
            trained_chara_array = data["succession_trained_chara_data"].get(
                "succession_trained_chara_array", []
            )
            summary_user_info_array = data["friend_support_card_data"].get(
                "summary_user_info_array", []
            )
            if summary_user_info_array:
                viewer_id_to_name = {
                    user.get("viewer_id"): user.get("name")
                    for user in summary_user_info_array
                }
                for chara in trained_chara_array:
                    viewer_id = chara.get("viewer_id")
                    if viewer_id in viewer_id_to_name:
                        chara["name"] = viewer_id_to_name[viewer_id]
            self.to_json(trained_chara_array, "friend.json")

        if settings["save_race_schedule_packets"] and "reserved_race_array" in data:
            self.to_json(data["reserved_race_array"], "race_schedule.json")

        if settings["save_race_packets"] and (
            data.get("race_scenario") or data.get("room_info") or data.get("race_result_info")
        ):
            race_array = (
                data.get("race_horse_data_array")
                or data.get("race_start_info", {}).get("race_horse_data")
                or data.get("race_result_info", {}).get("race_horse_data_array")
            )
            scenario = (
                data.get("race_scenario")
                or data.get("room_info", {}).get("race_scenario")
                or data.get("race_result_info", {}).get("race_scenario")
            )
            if race_array and scenario:
                content = json.dumps(race_array) + "\n" + scenario
                filename = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_race_in.txt")
                self.to_txt(content, filename)

    def _update_available_skills(self, chara_info):
        skill_data = {}
        skill_costs = self.skill_costs_dict
        self.style = chara_info["race_running_style"]

        def make_entry(skill_id, is_acquired, hint_level=0, rarity=None):
            return {
                "is_acquired": is_acquired,
                "hint_level": hint_level,
                "rarity": mdb.get_skill_rarity(skill_id) if rarity is None else rarity,
                "base_cost": skill_costs.get(str(skill_id), 0),
            }

        for item in chara_info["skill_array"]:
            skill_id = item["skill_id"]
            skill_data[skill_id] = make_entry(skill_id, True)
            # Higher ranks imply every lower positive-rate rank in the
            # same master-data chain. Negative/X rows stay excluded by
            # get_prerequisite_skill_ids().
            for pid in mdb.get_prerequisite_skill_ids(skill_id):
                skill_data[pid] = make_entry(pid, True)

        inherent_skills = mdb.get_card_inherent_skills(
            chara_info["card_id"], chara_info["talent_level"]
        )
        for skill_id in inherent_skills:
            if skill_id not in skill_data:
                skill_data[skill_id] = make_entry(skill_id, False)
            if skill_data[skill_id]["is_acquired"]:
                next_rank_id = mdb.get_next_skill_id_in_chain(skill_id)
                if (
                    next_rank_id is not None
                    and str(next_rank_id) in skill_costs
                    and next_rank_id not in skill_data
                ):
                    next_rarity = mdb.get_skill_rarity(next_rank_id)
                    if next_rarity == 1:
                        skill_data[next_rank_id] = make_entry(next_rank_id, False, rarity=next_rarity)

        known_ids = set(skill_data)
        for skill_tip in chara_info["skill_tips_array"]:
            tip_rarity = skill_tip["rarity"]
            tip_level = skill_tip.get("level", 0)

            if tip_rarity > 1:
                skill_id = self.skill_id_dict.get((skill_tip["group_id"], tip_rarity))
                if skill_id is None:
                    logger.warning(
                        f"Unknown skill tip key {(skill_tip['group_id'], tip_rarity)}"
                    )
                    continue
                for pid in mdb.get_prerequisite_skill_ids(skill_id):
                    if pid not in skill_data:
                        skill_data[pid] = make_entry(pid, False)
                        known_ids.add(pid)
            else:
                skill_id = mdb.determine_skill_id_from_group_id(
                    skill_tip["group_id"], tip_rarity, known_ids.copy()
                )
                if skill_id is None:
                    continue

            if skill_id not in skill_data:
                skill_data[skill_id] = make_entry(skill_id, False, hint_level=tip_level, rarity=tip_rarity)
                known_ids.add(skill_id)
            else:
                skill_data[skill_id]["hint_level"] = tip_level
                skill_data[skill_id]["rarity"] = tip_rarity

        self.skill_data = skill_data
        logger.debug(f"Available skill IDs: {list(self.skill_data)}")

    def _sync_trackblazer_history(self, data, is_new_training):
        schedule_optimizer_enabled = self.helper_table.show_schedule_optimizer_button
        if not schedule_optimizer_enabled:
            return

        if is_new_training and self.schedule_browser and self.schedule_browser.alive():
            self.schedule_browser.execute_script("window.clearCompletedRaces();")

        history = data["chara_info"].get("race_history") or data.get("race_history")
        if history:
            start_index = 0 if is_new_training else getattr(self, "_synced_race_history_count", 0)
            if start_index > len(history):
                start_index = 0
            race_names = mdb.get_race_program_name_dict()
            race_distances = mdb.get_race_distance_dict()
            race_surfaces = mdb.get_race_surface_dict()

            for race in history[start_index:]:
                if race.get("result_rank", 0) != 1:
                    continue
                turn = race.get("turn", 1) - 1
                program_id = race.get("program_id")
                grade = mdb.get_program_id_grade(program_id)
                if grade not in (100, 200, 300, 900):
                    continue
                race_name = race_names.get(program_id, "")
                if not race_name:
                    continue
                race_name = _TRACKBLAZER_RACE_NAME_ALIASES.get(race_name, race_name)
                self.completed_races[str(turn)] = race_name

                if grade == 900:
                    length = race_distances.get(program_id)
                    surface_id = race_surfaces.get(program_id)
                    surface = "Turf" if surface_id == 1 else "Dirt"
                    if length is None:
                        dist_str = "Long"
                    elif length <= 1400:
                        dist_str = "Sprint"
                    elif length <= 1800:
                        dist_str = "Mile"
                    elif length <= 2400:
                        dist_str = "Medium"
                    else:
                        dist_str = "Long"
                    self.extra_race_info[race_name] = {
                        "name": race_name,
                        "length": length,
                        "distance": dist_str,
                        "surface": surface,
                        "grade": "Pre-OP",
                    }
                logger.debug(f"Trackblazer Sync: Locked race '{race_name}' at turn index {turn}")
            self._synced_race_history_count = len(history)

        current_turn = data["chara_info"].get("turn", 1) - 1
        if getattr(self, "last_synced_turn", -1) != current_turn:
            self.sync_schedule_window(current_turn)
            self.last_synced_turn = current_turn

    def _handle_unchecked_event(self, data):
        logger.debug("Training event detected")
        event_data = data["unchecked_event_array"][0]
        event_chara_info = data.get("chara_info")
        if not isinstance(event_chara_info, dict):
            cached_data = self.last_helper_data if isinstance(self.last_helper_data, dict) else {}
            event_chara_info = cached_data.get("chara_info") or {}

        event_titles = mdb.get_event_titles(
            event_data.get("story_id"), event_chara_info.get("card_id")
        )
        if event_data.get("event_id") in (7005, 7006, 7007):
            logger.debug("After-race event detected.")
            event_titles = self.get_after_race_event_title(event_data["event_id"])
        logger.debug(f"Event titles: {event_titles}")
        self.runtime_extensions.on_event_detected(event_data, event_titles)

        choice_array = normalize_choice_array(
            (event_data.get("event_contents_info") or {}).get("choice_array")
        )
        if len(choice_array) > 1:
            current_supports = [
                card.get("support_card_id")
                for card in event_chara_info.get("support_card_array", [])
            ]
            event_packet_data = data
            if not isinstance(data.get("chara_info"), dict):
                event_packet_data = dict(data)
                event_packet_data["chara_info"] = event_chara_info
            self.show_multi_choice_event(
                event_packet_data,
                event_data,
                event_titles,
                current_supports,
            )
            return getattr(self, "_active_event_generation", None)

        if (
            self.get_helper_ui_mode() == self.HELPER_UI_MODERN
            and getattr(self, "_active_event_generation", None) is not None
        ):
            # Automatic and one-choice events never open the drawer,
            # but they do resolve any previous multi-choice event.
            self.close_active_event_drawer()
        return None

    def _apply_partial_helper_update(self, data, purchase_confirmed=False):
        helper_updates = {
            key: data[key]
            for key in ("reserved_race_array", "live_data_set")
            if key in data
        }
        venus = data.get("venus_data_set")
        if (
            isinstance(venus, dict)
            and self.training_tracker
            and (self.last_helper_data.get("chara_info") or {}).get("scenario_id") == 5
            and any(isinstance(venus.get(key), list) for key in _GRANDMASTERS_UPDATE_KEYS)
        ):
            # This packet has no turn number. Replace the scenario snapshot
            # so old offers or active Wisdom cannot bleed into the new one.
            helper_updates["venus_data_set"] = venus
            home = data.get("home_info")
            if isinstance(home, dict) and isinstance(home.get("command_info_array"), list):
                helper_updates["home_info"] = home
        if not helper_updates:
            return data
        merged = dict(self.last_helper_data)
        merged.update(helper_updates)
        self.update_helper_table(merged, purchase_confirmed)
        return merged

    def observe_packet(self, direction, packet):
        extensions = getattr(self, "runtime_extensions", None)
        if extensions is not None:
            extensions.on_packet(direction, packet)

    def handle_response(self, message, is_json=False):
        del is_json
        if self._is_stopping():
            return

        data = message
        pending_selection = getattr(self, "_pending_event_selection", None)
        response_has_data = False
        if not data:
            return

        self.observe_packet("response", data)
        packet_name = str(datetime.now()).replace(":", "-") + "_packet_in.json"
        if self.threader.settings["save_packets"]:
            self.to_json(data, packet_name)

        try:
            if "data" not in data:
                return

            data = data["data"]
            response_has_data = True
            self._save_debug_response_packets(data)

            if "single_mode_load_common" in data:
                data.update(data["single_mode_load_common"])

            gl = self.grand_live_suggester
            chara = data.get("chara_info") or {}
            first_live = not gl.live or (chara.get("start_time") and chara["start_time"] != gl.training_id)
            catalog = mdb.get_gl_square_dict() if data.get("live_data_set") is not None else {}
            purchase_confirmed = gl.record_response(data, catalog)
            if first_live and gl.chara.get("scenario_id") == 3 and data.get("live_data_set"):
                gl.recover_progress(util.get_relative("packets"), packet_name, catalog)
            if (
                not purchase_confirmed
                and gl.live
                and self.active_helper_mode == self.HELPER_UI_MODERN
                and self.browser
            ):
                try:
                    self.browser.execute_script("window.UL_CLOSE_GL_DRAWER?.();")
                except Exception:
                    logger.opt(exception=True).debug("Could not dismiss the Lessons drawer")
            if "live_data_set" in data and gl.live:
                # Purchase responses may contain only the changed Live fields.
                data["live_data_set"] = dict(gl.live)

            self._prepare_transient_cleanup(data)

            # Run ended
            if "single_mode_factor_select_common" in data or "single_mode_finish_common" in data:
                self.end_training()
                return

            # Race starts
            if (
                self.training_tracker
                and "race_scenario" in data
                and "race_start_info" in data
                and data["race_scenario"]
            ):
                self.previous_race_program_id = data["race_start_info"]["program_id"]
                logger.debug("Race packet received.")
                self.add_response_to_tracker(data)
                return

            if data.get("race_history"):
                self.previous_race_program_id = data["race_history"][-1]["program_id"]

            # limited_shop_info check is for edge case where chara_info is present when returning to home after training
            if "chara_info" in data and "limited_shop_info" not in data:
                chara_info = data["chara_info"]
                if "start_time" in chara_info:
                    training_id = chara_info["start_time"]
                else:
                    logger.warning("No start_time, using strftime")
                    training_id = time.strftime("%Y-%m-%d %H:%M:%S")

                if not self.training_tracker or not self.training_tracker.training_id_matches(training_id):
                    self._refresh_mdb_caches()
                    self.training_tracker = training_tracker.TrainingTracker(
                        training_id, chara_info["card_id"]
                    )

                is_new_training = getattr(self, "current_training_id", None) != training_id
                if is_new_training:
                    self.current_training_id = training_id
                    self.completed_races = {}
                    self.extra_race_info = {}
                    self._synced_race_history_count = 0
                    self.current_race_bonus = 0
                    self.last_synced_turn = -1
                    deck = chara_info.get("support_card_array", [])
                    if deck:
                        self.current_race_bonus = mdb.get_deck_race_bonus(deck)

                self._update_available_skills(chara_info)
                if self.training_tracker:
                    self.add_response_to_tracker(data)

                if not self.browser:
                    logger.info("GT tab not open, opening tab")
                    supports = [card["support_card_id"] for card in chara_info["support_card_array"]]
                    self.helper_url = util.create_gametora_helper_url(
                        chara_info["card_id"], chara_info["scenario_id"], supports
                    )
                    logger.debug(f"Helper URL: {self.helper_url}")
                    self.open_helper()

                self.update_helper_table(data, purchase_confirmed)
                self._sync_trackblazer_history(data, is_new_training)

            response_event_generation = None
            if data.get("unchecked_event_array"):
                response_event_generation = self._handle_unchecked_event(data)

            self.runtime_extensions.on_response(
                data,
                response_event_generation or getattr(self, "_active_event_generation", None),
            )

            if "chara_info" not in data and self.last_helper_data:
                data = self._apply_partial_helper_update(data, purchase_confirmed)

            self.last_data = data
        except Exception:
            logger.error("ERROR IN HANDLING RESPONSE MSGPACK")
            logger.error(data)
            logger.error(traceback.format_exc())
            util.show_error_box(
                "Uma Launcher: Error in response msgpack.",
                "This should not happen. You may contact the developer about this issue.",
            )
        finally:
            if response_has_data:
                # Race/end fast paths and parser errors still belong to the
                # response that followed the outgoing choice. A chained event
                # replaces this pending record and is therefore left open.
                self.finish_event_selection_response(pending_selection)

    def handle_request(self, message, is_json=False):
        if self._is_stopping():
            return

        data = self.load_request(message, is_json=is_json)
        self.observe_packet("request", data)
        if not data:
            return

        if self.threader.settings["save_packets"]:
            self.to_json(data, str(datetime.now()).replace(":", "-") + "_packet_out.json")

        self.previous_request = data
        if self.grand_live_suggester.live:
            self.grand_live_suggester.record_request(data, mdb.get_gl_square_dict())

        choice_number = None
        if isinstance(data, dict) and "choice_number" in data:
            try:
                choice_number = int(data.get("choice_number"))
            except (TypeError, ValueError):
                choice_number = None
        if choice_number is not None and choice_number > 0:
            active_generation = getattr(self, "_active_event_generation", None)
            active_event_id = getattr(self, "_active_event_id", None)
            request_event_id = data.get("event_id")
            if active_generation is not None and (
                request_event_id is None or request_event_id == active_event_id
            ):
                self._pending_event_selection = {"generation": active_generation}

        try:
            if "attestation_type" in data:
                self._refresh_mdb_caches()

            if "single_mode_finish_request_common" in data:
                if "is_force_delete" in data["single_mode_finish_request_common"]:
                    self.end_training()
                    return
            if "is_force_delete" in data:
                self.end_training()
                return

            if "start_chara" in data:
                logger.debug("Start of training detected")
                if "exec_count" in data["start_chara"]:
                    logger.debug("Auto-training detected, not starting training")
                    return
                self.helper_url = self.create_gametora_helper_url_from_start(data)
                logger.debug(f"Helper URL: {self.helper_url}")
                self.open_helper()
                return
        except Exception:
            logger.error("ERROR IN HANDLING REQUEST MSGPACK")
            logger.error(data)
            logger.error(traceback.format_exc())
            util.show_error_box(
                "Uma Launcher: Error in request msgpack.",
                "This should not happen. You may contact the developer about this issue.",
            )

    def request_helper_refresh(self):
        """Schedule a coalesced helper redraw on the CarrotJuicer thread."""
        if not self._is_stopping():
            self._pending_helper_refresh = True

    def refresh_helper_table(self):
        """Re-render the latest helper packet safely without allowing stale overwrites."""
        if self._is_stopping():
            return
        with getattr(self, "_helper_render_lock", nullcontext()):
            self._pending_helper_refresh = False
            latest = self.last_helper_data
            if latest and self.browser and self.browser.alive():
                self.update_helper_table(latest)

    def update_helper_table(self, data, purchase_confirmed=False):
        if self._is_stopping():
            return

        with getattr(self, "_helper_render_lock", nullcontext()):
            self._pending_helper_refresh = False
            overlay_html = self.helper_table.create_helper_elements(data, self.last_helper_data)
            self.last_helper_data = data
            if not overlay_html:
                return

            helper_mode = self.get_helper_ui_mode()
            mode_changed = helper_mode != self.active_helper_mode
            if mode_changed or not self.browser:
                self.open_helper()

            if helper_mode == self.HELPER_UI_MODERN:
                self.update_modern_dashboard(self.browser, overlay_html, purchase_confirmed)
            elif self.browser:
                self.browser.execute_script(
                    """
                    window.UL_DATA.overlay_html = arguments[0];
                    if (window.set_schedule_button_enabled) {
                        window.set_schedule_button_enabled(arguments[1]);
                    }
                    window.update_overlay();
                    """,
                    overlay_html,
                    self.helper_table.show_schedule_optimizer_button,
                )

    def update_modern_dashboard(self, browser, dashboard_html, purchase_confirmed=False):
        if not (browser and dashboard_html):
            return
        dashboard_metrics = browser.execute_script(
            """
            const metrics = window.UL_UPDATE_DASHBOARD(arguments[0], arguments[1]);
            if (window.UL_SET_GL_SUGGESTIONS) {
                window.UL_SET_GL_SUGGESTIONS(arguments[2], arguments[3]);
            }
            return metrics;
            """,
            dashboard_html,
            self.helper_table.show_schedule_optimizer_button,
            self.helper_table.grand_live_suggestion,
            purchase_confirmed,
        )
        fit_signature = None
        if isinstance(dashboard_metrics, dict):
            grid_width = dashboard_metrics.get("gridWidth")
            scrollbar_width = dashboard_metrics.get("scrollbarWidth")
            if (
                isinstance(grid_width, (int, float))
                and not isinstance(grid_width, bool)
                and isinstance(scrollbar_width, (int, float))
                and not isinstance(scrollbar_width, bool)
            ):
                fit_signature = (grid_width, scrollbar_width)
        if fit_signature is not None and fit_signature != getattr(
            browser, "modern_dashboard_fit_signature", None
        ):
            try:
                applied_rect = browser.fit_modern_table_width(dashboard_metrics)
                if is_valid_window_rect(applied_rect):
                    self.record_window_rect("helper", applied_rect)
                    browser.modern_dashboard_fit_signature = fit_signature
            except Exception:
                logger.warning(
                    f"Could not fit the Modern helper to its first dashboard:\n{traceback.format_exc()}"
                )

    def update_skill_window(self, simulation_update=None, data_completion=None, allow_reopen=True):
        try:
            self._update_bashin_skill_window(
                simulation_update, data_completion, allow_reopen=allow_reopen
            )
        except Exception:
            logger.error(f"Could not update the Bashin skill window:\n{traceback.format_exc()}")
            self._skill_window_rerun_requested = False
            if self.skill_browser and not self.skill_browser.alive():
                self._retire_auxiliary_window("skill", "skill_browser")
            elif self.skill_browser:
                self.set_skill_window_sim_status(
                    "error", "Skill data or Bashin visualizer unavailable; click Run to retry"
                )
        finally:
            if allow_reopen:
                self.open_skill_window = False
                try:
                    if self.browser and self.browser.alive():
                        self.browser.execute_script("window.skill_window_opened?.();")
                except Exception:
                    logger.debug("Could not acknowledge the Skills window request")

    def _update_bashin_skill_window(self, simulation_update, data_completion, allow_reopen=True):
        if self.should_stop:
            return
        chara = (self.last_helper_data or {}).get("chara_info")
        if self.skill_browser is not None and not self.skill_browser.alive():
            self._retire_auxiliary_window("skill", "skill_browser")
            if not allow_reopen:
                return
        opened = self.skill_browser is None
        if opened:
            if not allow_reopen:
                return
            self._skill_window_token = secrets.token_hex(16)
            self.skill_browser = horsium.BrowserWindow(
                os.environ.get(
                    "UMALAUNCHER_SKILL_VISUALIZER_URL",
                    "https://bashin.app/visualizer/?launcher=1",
                ),
                self.threader,
                rect=self.threader.settings["skills_position"],
                run_at_launch=functools.partial(setup_skill_window, token=self._skill_window_token),
                allow_auto_recovery=False,
            )
        elif allow_reopen:
            self.skill_browser.focus()

        if not chara:
            with self._skill_sim_condition:
                self._force_next_skill_simulation = False
                self._skill_window_rerun_requested = False
            self.set_skill_window_sim_status("waiting", "Waiting for trainee data")
            return

        # Check readiness and read the selection in the same page context:
        # a refresh between separate commands can discard the initialized bridge.
        career_id = skill_simulation.career_id(chara)

        def _read_selection(browser):
            if not browser.alive():
                return {"_closed": True}
            return browser.execute_script(
                gt_scripts.SKILL_WINDOW_SELECTION_JS,
                career_id,
                skill_simulation.STYLES[chara["race_running_style"] - 1],
            )

        selection = WebDriverWait(self.skill_browser, 5).until(_read_selection)
        if not isinstance(selection, dict) or selection.get("_closed"):
            self._retire_auxiliary_window("skill", "skill_browser")
            return
        mode = selection["mode"]
        if mode not in ("ace", "rating") or selection["style"] not in skill_simulation.STYLES:
            raise ValueError("Invalid skill window selection")

        # Consume the one automatic start when Ace first opens in this window.
        # Stop, selection changes and preparation failures must not rearm it.
        selection_key = (career_id, selection["pageId"], selection["version"],
                         mode, selection["cmId"], selection["style"], selection.get("simulationMode"))
        with self._skill_sim_condition:
            if self._skill_sim_cancel_requested:
                return
            force = self._force_next_skill_simulation
            self._force_next_skill_simulation = False
            if force or selection_key != self._skill_window_selection_key:
                self._skill_window_rerun_requested = mode == "ace" and (
                    force or (self._skill_window_first_ace and not selection.get("pending"))
                )
                if mode == "ace":
                    self._skill_window_first_ace = False
            self._skill_window_selection_key = selection_key

        state_key = self._skill_window_state_key()
        self._skill_window_last_state_key = state_key

        imported_result = simulation_update is not None and self._show_skill_simulation_update(
            simulation_update, selection
        )

        # Costs/rating preparation can proceed while the independent race worker runs.
        data_selection = {
            key: selection[key] for key in ("cmId", "style", "mode", "pageId", "version", "choices")
        }
        if mode == "ace":
            data_selection["simulationMode"] = selection.get("simulationMode", "full")
        data_identity = {
            k: v
            for k, v in data_selection.items()
            if mode != "rating" or not selection.get("directPlanner") or k not in ("version", "choices")
        }
        data_key = skill_simulation.fingerprint([state_key, data_identity])
        if force or data_key != self._skill_window_data_key:
            self._skill_window_data_key = data_key
            self._skill_window_prepared = None
            self._skill_window_data_revision = self._skill_data_worker.submit(
                dict(
                    chara=copy.deepcopy(chara),
                    available=copy.deepcopy(self.skill_data),
                    selection=selection,
                )
            )
            if mode == "rating":
                self.skill_browser.execute_script("if (window.setLauncherPlanning) window.setLauncherPlanning(true);")

        if data_completion is not None and data_completion[0] == self._skill_window_data_revision:
            self.skill_browser.execute_script("if (window.setLauncherPlanning) window.setLauncherPlanning(false);")
            _, prepared, error = data_completion
            if error:
                self._skill_window_rerun_requested = False
                self.skill_browser.execute_script("window.setLauncherDataError(arguments[0]);", error)
                self.set_skill_window_sim_status("error", error)
            else:
                self._skill_window_prepared = prepared
                snapshot = prepared["snapshot"]
                if mode != "ace":
                    self.skill_browser.execute_script("return window.loadLauncherData(arguments[0]);", snapshot)
                else:
                    # Progress and final results redraw the entire table. Keep the
                    # live offers and costs, but never change the running race inputs.
                    submitted = self._skill_window_requested_snapshot
                    if (submitted and submitted["pageId"] == selection["pageId"]
                            and submitted["selectionVersion"] == snapshot["selectionVersion"]
                            and submitted["careerId"] == snapshot["careerId"]
                            and submitted["meta"]["cmId"] == snapshot["meta"]["cmId"]
                            and submitted["baseSetting"]["umaStatus"]["style"] == selection["style"]):
                        submitted["skills"] = snapshot["skills"]
                    with self._skill_sim_condition:
                        show_offers = not (selection.get("hasData") or imported_result
                                           or self._skill_sim_busy_locked())
                    self.skill_browser.execute_script(gt_scripts.SKILL_WINDOW_OFFERS_JS, snapshot, show_offers)
        elif imported_result and self._skill_window_prepared and mode == "ace":
            self.skill_browser.execute_script(
                "window.updateLauncherRating(arguments[0]);",
                self._skill_window_prepared["snapshot"],
            )

        with self._skill_sim_condition:
            if self._skill_sim_cancel_requested:
                return
            running = self._skill_sim_busy_locked()
        if not running and self._skill_window_rerun_requested and self._skill_window_prepared:
            prepared = self._skill_window_prepared
            self._skill_window_requested_snapshot = dict(prepared["snapshot"], pageId=selection["pageId"])
            payload = prepared["payload"]
            if selection.get("streamProgress"):
                payload = dict(payload, streamProgress=True)
            self._skill_window_requested_key = self._queue_skill_simulation(
                payload, prepared["skillDataPath"]
            )
            if self._skill_window_requested_key is None:
                return
            self._skill_window_rerun_requested = False
            running = True
        if running or self._skill_window_rerun_requested:
            self.set_skill_window_sim_status("running")
        elif not (data_completion and data_completion[2]) and (simulation_update is None or simulation_update[2]):
            self.set_skill_window_sim_status("done")

    def run_simulation(self, exe_path, payload, expected_generation=None, skill_data_path=None, on_progress=None):
        condition = getattr(self, "_skill_sim_condition", None)
        process = None
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as diagnostics:
            try:
                if condition:
                    with condition:
                        if (
                            self._skill_sim_stop
                            or (expected_generation is not None and expected_generation != self._skill_sim_generation)
                        ):
                            return {}
                process = subprocess.Popen(
                    [exe_path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostics,
                    text=True, encoding="utf-8", env=dict(os.environ, GLOBALSIM_OUTPUT="json"),
                    # A below-normal worker can starve for minutes under load.
                    # Limit CPU use with the batch thread cap instead.
                    creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                   | getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0)),
                )
                if condition:
                    with condition:
                        if (
                            self._skill_sim_stop
                            or (expected_generation is not None and expected_generation != self._skill_sim_generation)
                        ):
                            return {}
                        self._skill_sim_process = process

                with process.stdin, process.stdout:
                    result = skill_globalsim.evaluate(
                        process, os.path.dirname(exe_path), payload, skill_data_path, on_progress
                    )
                if process.wait(timeout=15):
                    raise ValueError(f"GlobalSim exited with code {process.returncode}")
                return result
            except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
                if expected_generation is None or (
                    not self._skill_sim_stop and expected_generation == self._skill_sim_generation
                ):
                    diagnostics.seek(0)
                    logger.error(f"GlobalSim evaluation failed: {exc} {diagnostics.read(2000)}")
                return {}
            finally:
                if process is not None and process.poll() is None:
                    process.kill()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                if condition:
                    with condition:
                        if self._skill_sim_process is process:
                            self._skill_sim_process = None

    def determine_event_element(self, event_titles):
        return self.determine_event_element_with_executor(
            self.browser.execute_script, event_titles
        )

    def sync_schedule_window(self, current_turn=None):
        if not self.helper_table.show_schedule_optimizer_button:
            return
        if not (self.schedule_browser and self.schedule_browser.alive()):
            return
        try:
            if current_turn is None and self.last_data and "chara_info" in self.last_data:
                current_turn = self.last_data["chara_info"].get("turn", 1) - 1
            logger.debug(f"Syncing schedule window. Current turn index: {current_turn}")

            race_bonus = getattr(self, "current_race_bonus", None)
            aptitudes = None
            if self.last_data and "chara_info" in self.last_data:
                cinfo = self.last_data["chara_info"]
                if "proper_distance_short" in cinfo:
                    aptitudes = {
                        "Sprint": _APTITUDE_RANK_MAP.get(cinfo.get("proper_distance_short", 1), "G"),
                        "Mile": _APTITUDE_RANK_MAP.get(cinfo.get("proper_distance_mile", 1), "G"),
                        "Medium": _APTITUDE_RANK_MAP.get(cinfo.get("proper_distance_middle", 1), "G"),
                        "Long": _APTITUDE_RANK_MAP.get(cinfo.get("proper_distance_long", 1), "G"),
                        "Turf": _APTITUDE_RANK_MAP.get(cinfo.get("proper_ground_turf", 1), "G"),
                        "Dirt": _APTITUDE_RANK_MAP.get(cinfo.get("proper_ground_dirt", 1), "G"),
                    }
                    logger.debug(f"Trackblazer API payload: RB {race_bonus}% | Aptitudes {aptitudes}")

            self.schedule_browser.execute_script(
                "window.setAutoSchedulerSettings(arguments[0], arguments[1]); "
                "window.syncCompletedRaces(arguments[2], arguments[3], arguments[4]);",
                race_bonus,
                aptitudes,
                self.completed_races,
                current_turn,
                self.extra_race_info,
            )
        except Exception as exc:
            logger.error(f"Failed to sync trackblazer schedule: {exc}")

    def update_schedule_window(self):
        if self.should_stop or not self.helper_table.show_schedule_optimizer_button:
            return

        if self.schedule_browser and not self.schedule_browser.alive():
            self._retire_auxiliary_window("schedule", "schedule_browser")

        if not self.schedule_browser:
            url = f"file:///{util.get_asset('_assets/trackblazer_scheduler/index.html').replace(chr(92), '/')}"
            self.schedule_browser = horsium.BrowserWindow(
                url,
                self.threader,
                rect=self.threader.settings["schedule_position"],
                run_at_launch=setup_schedule_window,
                window_title="Uma Musume Trackblazer Scheduler",
                allow_auto_recovery=False,
            )
        else:
            self.schedule_browser.focus()

        if (
            self.active_helper_mode == self.HELPER_UI_LEGACY
            and self.browser
            and self.browser.alive()
        ):
            self.browser.execute_script("window.schedule_window_opened();")

        self.sync_schedule_window()

    def set_browser_topmost(self, is_topmost):
        enabled = bool(is_topmost)
        self.browser_topmost = enabled
        logger.debug(f"Setting browser topmost to {enabled}")
        if self.browser:
            self.browser.set_topmost(enabled)
        elif self.threader.settings["browser_topmost"] != enabled:
            self.threader.settings["browser_topmost"] = enabled

    def set_browser_pair(self, is_paired):
        enabled = bool(is_paired)
        self.browser_pair = enabled
        logger.debug(f"Setting browser pairing to {enabled}")
        if self.browser:
            self.browser.set_pair(enabled)
        elif self.threader.settings["browser_pair"] != enabled:
            self.threader.settings["browser_pair"] = enabled

    def set_gm_insight_tree_open(self, is_open):
        enabled = bool(is_open)
        if self.threader.settings["gm_insight_tree_open"] != enabled:
            self.threader.settings["gm_insight_tree_open"] = enabled

    def run_with_catch(self):
        try:
            self.run()
        except Exception:
            util.show_error_box(
                "Critical Error",
                "Uma Launcher has encountered a critical error and will now close.",
            )
            self.threader.stop()

    def process_carrotblender_datagram(self, datagram, chunks_left=0):
        """Process one framed CarrotBlender UDP datagram and return multipart chunks remaining."""
        return carrot_protocol.process_datagram(self, datagram, chunks_left)

    def _prepare_transient_cleanup(self, data):
        """Close stale event UI before a new event can open its replacement."""
        if self.get_helper_ui_mode() == self.HELPER_UI_MODERN:
            # Modern owns drawer lifetime explicitly through event generations.
            self._close_transients_requested = False
            return
        if "choice_reward_array" in data:
            self._close_transients_requested = False
            return

        if data.get("unchecked_event_array"):
            self._close_transients_requested = False
            if self.browser and self.browser.alive():
                try:
                    self.browser.execute_script(
                        "if (window.UL_CLOSE_TRANSIENTS) window.UL_CLOSE_TRANSIENTS(true);"
                    )
                except Exception:
                    logger.debug(
                        f"Stale event cleanup failed before opening replacement:\n{traceback.format_exc()}"
                    )
            return

        self._close_transients_requested = True

    def _retire_auxiliary_window(self, name, attr):
        win = getattr(self, attr, None)
        if not win:
            return
        setattr(self, attr, None)
        if name == "events":
            self.open_event_window = False
        elif name == "skill":
            self._reset_skill_window()
        rect_callback = self._prepare_async_rect_capture(name, win)
        self._flush_window_rect(name)
        win.quit(rect_callback=rect_callback)

    def _poll_browser_health(self):
        """Retire Selenium sessions whose tracked browser tab disappeared."""
        windows = {
            "helper": self.browser,
            "skill": self.skill_browser,
            "events": getattr(self, "event_browser", None),
            "schedule": self.schedule_browser,
        }
        alive = {name: bool(window and window.alive()) for name, window in windows.items()}

        browser = windows["helper"]
        if browser and alive["helper"] and self.browser is browser:
            close_generation = getattr(self, "_event_drawer_close_pending", None)
            if close_generation is not None:
                self.close_active_event_drawer(close_generation)
            if getattr(self, "_close_transients_requested", False):
                try:
                    browser.execute_script(
                        "if (window.UL_CLOSE_TRANSIENTS) window.UL_CLOSE_TRANSIENTS(true);"
                    )
                except Exception:
                    logger.debug(
                        f"Transient popup cleanup failed; will retry:\n{traceback.format_exc()}"
                    )
                else:
                    self._close_transients_requested = False
        elif (
            browser
            and not alive["helper"]
            and self.browser is browser
            and not browser.should_preserve_recovery_state()
        ):
            rect_callback = self._prepare_async_rect_capture("helper", browser)
            self.browser = None
            self.active_helper_mode = None
            self.clear_event_drawer_state()
            self._close_transients_requested = False
            self.save_last_browser_rect()
            browser.quit(rect_callback=rect_callback)

        for name, attr in (
            ("skill", "skill_browser"),
            ("events", "event_browser"),
            ("schedule", "schedule_browser"),
        ):
            win = windows[name]
            if win and not alive[name] and getattr(self, attr, None) is win:
                self._retire_auxiliary_window(name, attr)

    def _maintain_windows(self):
        """Run lightweight browser/window maintenance once per cadence tick."""
        if self.browser:
            companion_windows = tuple(
                win
                for win in (
                    self.skill_browser,
                    getattr(self, "event_browser", None),
                    self.schedule_browser,
                )
                if win is not None
            )
            self.browser.enforce_z_order(companion_windows=companion_windows)
            if self.reset_browser:
                reset_position = self.get_browser_reset_position()
                if reset_position:
                    self.browser.set_window_rect(reset_position)
        elif self.last_browser_rect:
            self.save_last_browser_rect()

        self.reset_browser = False

        if getattr(self, "_pending_helper_refresh", False):
            self.refresh_helper_table()

        if getattr(self, "open_event_window", False):
            self.open_event_window = False
            self.update_event_window()

        simulation_update = self._take_skill_simulation_update()
        data_completion = self._take_skill_data_completion()
        if self._cancel_requested_skill_simulation():
            pass
        else:
            explicit_open = bool(self.open_skill_window)
            refresh_requested = bool(getattr(self, "_refresh_skill_window", False))
            if explicit_open or (
                self.skill_browser
                and (
                    refresh_requested
                    or simulation_update is not None
                    or data_completion is not None
                    or self._skill_window_last_state_key != self._skill_window_state_key()
                )
            ):
                self._refresh_skill_window = False
                self.update_skill_window(
                    simulation_update=simulation_update,
                    data_completion=data_completion,
                    allow_reopen=explicit_open,
                )
            elif refresh_requested:
                self._refresh_skill_window = False

        if self.open_schedule_window:
            self.open_schedule_window = False
            self.update_schedule_window()

        if util.is_debug:
            debug_path = util.get_relative("debug.in")
            if os.path.exists(debug_path):
                try:
                    with open(debug_path, "r", encoding="utf-8") as debug_file:
                        data = json.load(debug_file)
                    self.handle_response(data, is_json=True)
                    os.remove(debug_path)
                except Exception:
                    logger.error(traceback.format_exc())

    def _bind_udp_socket(self):
        port = self.threader.settings["carrotblender_port"]
        ip_address = self.threader.settings["carrotblender_host"]
        warned = False
        while not self.should_stop:
            try:
                self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.sock.setsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_RCVBUF,
                    self.threader.settings["carrotblender_max_buffer_size"],
                )
                self.sock.bind((ip_address, port))
                logger.info(
                    f"Listening for CarrotBlender on {ip_address}:{port}; "
                    f"receive buffer {self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)}"
                )
                return True
            except OSError as exc:
                if self.sock is not None:
                    self.sock.close()
                    self.sock = None
                logger.error(f"Could not bind CarrotBlender to {ip_address}:{port}: {exc}")
                if not warned:
                    warned = True
                    util.show_warning_box(
                        "Uma Launcher: CarrotBlender unavailable",
                        f"Could not bind to {ip_address}:{port}. Uma Launcher will keep retrying.",
                    )
                for _ in range(50):
                    if self.should_stop:
                        return False
                    time.sleep(0.1)
        return False

    def run(self):
        try:
            if not self._bind_udp_socket():
                return

            chunks_left = 0
            maintenance_interval = self.WINDOW_MAINTENANCE_INTERVAL
            health_interval = self.SELENIUM_HEALTH_INTERVAL
            next_maintenance = time.monotonic()
            next_health_check = next_maintenance

            while not self.should_stop:
                try:
                    now = time.monotonic()
                    if now >= next_health_check:
                        self._poll_browser_health()
                        next_health_check += health_interval
                        if next_health_check <= now:
                            next_health_check = now + health_interval

                    if now >= next_maintenance:
                        self._maintain_windows()
                        next_maintenance += maintenance_interval
                        if next_maintenance <= now:
                            next_maintenance = now + maintenance_interval

                    select_timeout = max(
                        0.0,
                        min(next_maintenance, next_health_check) - time.monotonic(),
                    )
                    ready = select.select([self.sock], [], [], select_timeout)
                    if not ready[0]:
                        continue
                    # Drain queued datagrams (e.g. multipart chunks) before returning
                    # to periodic health/maintenance work.
                    for _ in range(_MAX_DATAGRAMS_PER_DRAIN):
                        datagram = self.sock.recv(self.MAX_BUFFER_SIZE)
                        chunks_left = self.process_carrotblender_datagram(datagram, chunks_left)
                        if self.should_stop:
                            break
                        if not select.select([self.sock], [], [], 0)[0]:
                            break
                except NoSuchWindowException:
                    logger.debug("Ignored stale browser window in CarrotBlender loop")
                except OSError as exc:
                    if not self.should_stop:
                        logger.error(
                            f"CarrotBlender socket interrupted: {exc}\n{traceback.format_exc()}"
                        )
        except NoSuchWindowException:
            logger.debug("CarrotBlender loop interrupted by closed browser window")

        self.end_training()
        self._stop_skill_simulation_worker()

    def stop(self):
        self.should_stop = True
        self._stop_skill_simulation_worker()
        self.runtime_extensions.close()
        if self.sock is not None:
            logger.info("Stopping CarrotBlender socket")
            try:
                self.sock.close()
            except OSError:
                logger.debug("CarrotBlender socket was already closed")


def setup_gametora_event_frame(browser, gametora_url, timeout=6):
    def configure_driver(driver):
        # Start polling once inside the frame. The helper's independent timer
        # also covers switching frames and can interrupt a blocked script.
        deadline = time.monotonic() + max(0.1, timeout - 0.5)
        document_ready = False
        while time.monotonic() < deadline:
            try:
                document_ready = driver.execute_script(
                    gt_scripts.FRAME_DOCUMENT_READY_JS,
                    gametora_url,
                )
                if document_ready:
                    break
            except (horsium.ReadTimeoutError, horsium.TimeoutException):
                raise
            except Exception:
                pass
            time.sleep(0.1)
        if not document_ready:
            raise TimeoutError("GameTora event frame did not finish loading")

        # Batch setup so a slow driver doesn't need six separate round trips.
        configured = driver.execute_script(
            gt_scripts.CLEAR_FOCUSED_EVENT_JS
            + gt_scripts.DARK_MODE_JS
            + gt_scripts.COOKIE_BANNER_HIDER_JS
            + gt_scripts.AD_BANNER_HIDER_JS
            + gt_scripts.FRAME_CONFIGURE_VIEWER_JS,
            True,  # isTrainingHelper for AD_BANNER_HIDER_JS
        )
        while not configured:
            if time.monotonic() >= deadline:
                raise TimeoutError("GameTora event viewer options did not become ready")
            time.sleep(0.1)
            configured = driver.execute_script(gt_scripts.FRAME_CONFIGURE_VIEWER_JS)
        return True

    browser.gametora_frame_ready = False
    configured = browser.run_in_frame(
        CarrotJuicer.GAMETORA_EVENT_FRAME_ID,
        configure_driver,
        timeout=max(1, timeout),
    )
    if not configured:
        raise horsium.FrameOperationTimeoutError("GameTora configuration interrupted by browser recovery")
    browser.gametora_frame_ready = True


def setup_modern_helper_page(browser, gametora_url):
    browser.modern_dashboard_fit_signature = None
    browser.execute_script(
        """
        return window.UL_CONFIGURE({
            gametoraUrl: arguments[0],
            topmost: arguments[1],
            paired: arguments[2],
            theme: arguments[3],
            gmDetailsOpen: arguments[4]
        });
        """,
        gametora_url,
        browser.threader.settings["browser_topmost"],
        browser.threader.settings["browser_pair"],
        helper_theme.build_theme(browser.threader.settings),
        bool(browser.threader.settings["gm_insight_tree_open"]),
    )
    carrotjuicer = getattr(browser.threader, "carrotjuicer", None)
    extensions = getattr(carrotjuicer, "runtime_extensions", None)
    if extensions:
        extensions.configure_modern_page(browser)
    browser.gametora_frame_ready = False
    browser._gametora_frame_retry_after = 0.0


def setup_event_window(browser: horsium.BrowserWindow, timeout=8):
    """Configure the isolated GameTora catalog used by the Modern Events window."""
    try:
        browser.execute_script(gt_scripts.EVENTS_WINDOW_RECT_JS)
        gametora_dark_mode(browser)

        deadline = time.monotonic() + timeout
        options_ready = False
        while time.monotonic() < deadline:
            state = browser.execute_script(gt_scripts.EVENTS_WINDOW_OPTIONS_JS)
            options_ready = bool(isinstance(state, dict) and state.get("ready"))
            if options_ready and state.get("sourceCount", 0) > 0:
                break
            time.sleep(0.1)
        if not options_ready:
            logger.warning(
                "The Events window could not confirm GameTora's event viewer options."
            )

        gametora_remove_cookies_banner(browser)
        gametora_close_ad_banner(browser, is_training_helper=True)
        browser.execute_script(gt_scripts.EVENTS_WINDOW_SEARCH_JS)
    except Exception:
        # The Events window is auxiliary. A GameTora layout/network problem
        # must not interrupt packet handling or the automatic event drawer.
        logger.error(
            f"Could not finish configuring the Events window:\n{traceback.format_exc()}"
        )


def setup_helper_page(browser: horsium.BrowserWindow):
    browser.execute_script(
        gt_scripts.LEGACY_HELPER_OVERLAY_JS,
        False,
        bool(browser.threader.settings["browser_topmost"]),
        bool(browser.threader.settings["browser_pair"]),
    )
    gametora_dark_mode(browser)
    browser.execute_script(gt_scripts.ENABLE_ALL_AT_ONCE_JS)
    gametora_remove_cookies_banner(browser)
    gametora_close_ad_banner(browser)


def setup_skill_window(browser: horsium.BrowserWindow, token):
    browser.execute_script(gt_scripts.SKILL_WINDOW_BRIDGE_JS, token)


def setup_schedule_window(browser: horsium.BrowserWindow):
    browser.execute_script(gt_scripts.SCHEDULE_WINDOW_INIT_JS)


def gametora_dark_mode(browser):
    browser.execute_script(gt_scripts.DARK_MODE_JS)


def gametora_remove_cookies_banner(browser: horsium.BrowserWindow):
    browser.execute_script(gt_scripts.COOKIE_BANNER_HIDER_JS)


def gametora_close_ad_banner(browser, is_training_helper=None):
    # Install permanent CSS and a lightweight observer once. Dynamic ads are
    # hidden locally as they appear instead of requiring a WebDriver round trip
    # for every CarrotBlender packet.
    if is_training_helper is None:
        is_training_helper = "training-event-helper" in browser.url
    browser.execute_script(gt_scripts.AD_BANNER_HIDER_JS, is_training_helper)
