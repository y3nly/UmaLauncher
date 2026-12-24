import json
import threading
from flask import Flask, request, send_file, send_from_directory
from loguru import logger
from werkzeug.serving import make_server
import util
import runtime_extensions

domain = "127.0.0.1"
port = 3150

app = Flask(__name__)
threader = None


def _get_carrotjuicer():
    return getattr(threader, "carrotjuicer", None) if threader is not None else None


def _parse_json_body():
    try:
        return json.loads(request.data.decode("utf-8")), None
    except (TypeError, ValueError, UnicodeError, json.JSONDecodeError):
        return None, ("Invalid JSON payload", 400)


def _record_window_rect(window_name):
    json_data, error = _parse_json_body()
    if error is not None:
        return error
    juicer = _get_carrotjuicer()
    if juicer:
        juicer.record_window_rect(window_name, json_data)
    return "", 200


@app.route("/")
def index():
    return "Hello World!"


@app.route("/training-helper")
def training_helper():
    asset_path = util.get_asset("_assets/training_helper/index.html")
    page = runtime_extensions.render_helper(asset_path)
    if page is not None:
        return page, 200, {"Cache-Control": "no-store"}
    return send_file(asset_path, mimetype="text/html", max_age=0)


@app.route("/training-helper/assets/<path:filename>")
def training_helper_asset(filename):
    return send_from_directory(
        util.get_asset("_assets/training_helper"),
        filename,
        mimetype="image/webp" if filename.lower().endswith(".webp") else None,
        max_age=86400,
    )


@app.route("/scenario-assets/<scenario>/<path:filename>")
def scenario_asset(scenario, filename):
    if scenario not in util.SCENARIO_ASSET_FOLDERS or not filename.lower().endswith(".png"):
        return "", 404
    return send_from_directory(
        util.get_asset(f"_assets/{scenario}"),
        filename,
        mimetype="image/png",
        max_age=86400,
    )


@app.route("/open-skill-window", methods=["POST"])
def open_skills_window():
    juicer = _get_carrotjuicer()
    if not juicer:
        return "UmaLauncher is not running", 503
    juicer.open_skill_window = True
    return "", 200


@app.route("/open-event-window", methods=["POST"])
def open_event_window():
    juicer = _get_carrotjuicer()
    if juicer:
        juicer.open_event_window = True
    return "", 200


@app.route("/rerun-skill-simulation", methods=["POST"])
def rerun_skill_simulation():
    juicer = _get_carrotjuicer()
    if not juicer or not juicer.request_skill_simulation_rerun(request.get_data(as_text=True)):
        return "", 409
    return "", 200


@app.route("/stop-skill-simulation", methods=["POST"])
def stop_skill_simulation():
    juicer = _get_carrotjuicer()
    if not juicer or not juicer.request_skill_simulation_stop(request.get_data(as_text=True)):
        return "", 409
    return "", 200


@app.route("/skill-window-plan", methods=["POST"])
def update_skill_window_plan():
    juicer = _get_carrotjuicer()
    if not juicer:
        return "UmaLauncher is not running", 503
    if not request.data:
        # CM/style/mode changes still read their inputs on the browser thread.
        juicer.request_skill_window_update()
        return "", 204
    try:
        selection = json.loads(request.data)
        if not isinstance(selection, dict):
            raise ValueError("Invalid planner selection")
        result = juicer.request_skill_plan(selection)
    except (ValueError, UnicodeError) as error:
        return str(error), 400
    return (result, 200) if result is not None else ("", 204)


@app.route("/open-schedule-window", methods=["POST"])
def open_schedule_window():
    juicer = _get_carrotjuicer()
    if juicer:
        juicer.open_schedule_window = True
    return "", 200


@app.route("/helper-window-rect", methods=["POST"])
def helper_window_rect():
    return _record_window_rect("helper")


@app.route("/skills-window-rect", methods=["POST"])
def skills_window_rect():
    return _record_window_rect("skill")


@app.route("/events-window-rect", methods=["POST"])
def events_window_rect():
    return _record_window_rect("events")


@app.route("/schedule-window-rect", methods=["POST"])
def schedule_window_rect():
    return _record_window_rect("schedule")


@app.route("/event-chain-nav", methods=["POST"])
def event_chain_nav():
    payload, error = _parse_json_body()
    if error is not None or not isinstance(payload, dict):
        return "Invalid event chain navigation", 400

    direction = payload.get("direction")
    generation = payload.get("generation")
    if (
        isinstance(direction, bool)
        or direction not in (-1, 1)
        or isinstance(generation, bool)
        or not isinstance(generation, int)
    ):
        return "Invalid event chain navigation", 400

    juicer = _get_carrotjuicer()
    if juicer:
        juicer.navigate_event_chain(direction, generation)
    return "", 200


@app.route("/topmost", methods=["POST"])
def topmost():
    json_data, error = _parse_json_body()
    if error is not None:
        return error
    juicer = _get_carrotjuicer()
    if juicer:
        juicer.set_browser_topmost(json_data)
    return "", 200


@app.route("/pair", methods=["POST"])
def pair():
    is_paired, error = _parse_json_body()
    if error is not None:
        return error
    juicer = _get_carrotjuicer()
    if juicer:
        juicer.set_browser_pair(is_paired)
    return "", 200


@app.route("/gm-insight-tree", methods=["POST"])
def gm_insight_tree():
    is_open, error = _parse_json_body()
    if error is not None:
        return error
    juicer = _get_carrotjuicer()
    if juicer:
        juicer.set_gm_insight_tree_open(bool(is_open))
    return "", 200


runtime_extensions.configure_server(app, lambda: _get_carrotjuicer(), _parse_json_body)


class UmaServer:
    def __init__(self, incoming_threader):
        global threader
        self.server = None
        self.ready = threading.Event()
        self.startup_error = None
        threader = incoming_threader

    def run_with_catch(self):
        try:
            self.run()
        except Exception as exc:
            failed_during_startup = not self.ready.is_set()
            if failed_during_startup:
                self.startup_error = exc
            self.ready.set()
            if not failed_during_startup:
                util.show_error_box(
                    "Critical Error",
                    "Uma Launcher has encountered a critical error and will now close.",
                )

    def run(self):
        logger.info("Starting server")
        self.server = make_server(domain, port, app, threaded=True)
        self.ready.set()
        self.server.serve_forever()

    def stop(self):
        logger.info("Stopping server")
        if self.server:
            self.server.shutdown()
        self.ready.set()
        logger.info("Server stopped")
