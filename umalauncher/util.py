import base64
import functools
import io
import os
import sys

from loguru import logger
from PIL import Image
from SteamPathFinder import get_game_path, get_steam_path

ignore_errors = False

relative_dir = os.path.abspath(os.getcwd())
unpack_dir = relative_dir
is_script = True
if hasattr(sys, "_MEIPASS"):
    unpack_dir = sys._MEIPASS
    is_script = False
    relative_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    os.chdir(relative_dir)
is_debug = is_script

appdata_dir = os.path.expandvars("%AppData%\\Uma-Launcher-Global\\")

if is_script:
    appdata_dir = os.path.join(relative_dir, "appdata")

os.makedirs(appdata_dir, exist_ok=True)


def get_appdata(relative_path):
    """Gets the absolute path of a file relative to the appdata directory."""
    return os.path.join(appdata_dir, relative_path)


def get_relative(relative_path):
    """Gets the absolute path of a file relative to the executable's directory."""
    return os.path.join(relative_dir, relative_path)


def get_asset(asset_path):
    """Gets the absolute path of an asset relative to the unpack directory."""
    path = os.path.join(unpack_dir, asset_path)
    if is_script and not os.path.exists(path):
        source_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            asset_path,
        )
        if os.path.exists(source_path):
            return source_path
    return path


SCENARIO_ASSET_FOLDERS = frozenset(("gm", "gl", "uaf", "gff", "rmu", "dreams", "mant"))
_SCENARIO_ASSET_URL_BASE = "http://127.0.0.1:3150/scenario-assets"


@functools.lru_cache(maxsize=None)
def get_helper_artwork_url(filename):
    """Use an absolute loopback URL so the Legacy helper can load it too."""
    if os.path.isfile(get_asset(f"_assets/training_helper/{filename}")):
        return f"http://127.0.0.1:3150/training-helper/assets/{filename}"
    return None


def _scenario_asset_url(asset_rel_path):
    """Return a cached loopback URL for allowlisted scenario PNG assets."""
    normalized = asset_rel_path.replace("\\", "/").lstrip("/")
    if normalized.startswith("_assets/"):
        normalized = normalized[len("_assets/"):]
    scenario = normalized.split("/", 1)[0]
    if scenario not in SCENARIO_ASSET_FOLDERS:
        return None
    return f"{_SCENARIO_ASSET_URL_BASE}/{normalized}"


def log_reset():
    logger.remove()
    if is_script:
        logger.add(sys.stderr, level="TRACE")


def log_set_info():
    log_reset()
    logger.add(
        get_appdata("log.log"),
        rotation="1 week",
        compression="zip",
        retention="1 month",
        encoding="utf-8",
        level="INFO",
    )


def log_set_trace():
    log_reset()
    logger.add(
        get_appdata("log.log"),
        rotation="1 week",
        compression="zip",
        retention="1 month",
        encoding="utf-8",
        level="TRACE",
    )


if is_script:
    log_set_trace()
    logger.debug("Running from script, enabling debug logging.")
else:
    log_set_info()


# Import the rest of the modules after logging is set up.
import traceback
import requests
import win32api
import win32gui
from pywintypes import error as pywinerror  # pylint: disable=no-name-in-module
import gui
import mdb

TRAINING_LOGS_FOLDER = get_appdata("training_logs")


def do_get_request(url, error_title=None, error_message=None, ignore_timeout=False):
    del ignore_timeout
    try:
        logger.debug(f"GET request to {url}")
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        return response
    except Exception:
        logger.warning(f"Failed to connect to {url}")
        logger.warning(traceback.format_exc())
        show_warning_box(
            "Failed to connect to server" if error_title is None else error_title,
            "The requested server could not be reached." if error_message is None else error_message,
        )
        return None


def get_game_folder():
    try:
        return get_game_path(get_steam_path(), "3224770", "UmamusumePrettyDerby")
    except (FileNotFoundError, OSError):
        logger.error("Could not locate the Global Steam game directory.")
        logger.error(traceback.format_exc())
        return None


def open_folder(path):
    try:
        os.startfile(path)
    except OSError:
        logger.error(f"Failed to open training logs folder: {path}")


def _show_alert_box(error, message, icon):
    gui.show_widget(gui.UmaInfoPopup, error, message, icon)


def show_error_box(error, message, custom_traceback=None):
    logger.error(error)
    logger.error(message)
    traceback_str = traceback.format_exc() if custom_traceback is None else custom_traceback
    logger.error(traceback_str)

    if ignore_errors:
        return

    if not traceback_str or traceback_str.strip() == "NoneType: None":
        traceback_str = "Stacktrace: " + "".join(traceback.format_stack())
    gui.show_widget(
        gui.UmaErrorPopup,
        error,
        message,
        traceback_str,
        gui.THREADER.settings["unique_id"] if gui.THREADER is not None and gui.THREADER.settings is not None else None,
        gui.ICONS.Critical,
    )


def show_error_box_no_report(error, message):
    logger.error(error)
    logger.error(message)

    if ignore_errors:
        return

    _show_alert_box(error, message, gui.ICONS.Critical)


def show_warning_box(error, message):
    logger.warning(f"{error}")
    logger.warning(f"{message}")

    if ignore_errors:
        return
    _show_alert_box(error, message, gui.ICONS.Warning)


def show_info_box(error, message):
    logger.info(f"{error}")
    logger.info(f"{message}")
    _show_alert_box(error, message, gui.ICONS.Information)


def _get_window_exact(hwnd: int, context):
    query, result = context
    if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == query:
        logger.debug(f"Found window {query}!")
        result[0] = hwnd


def _get_window_lazy(hwnd: int, context):
    query, result = context
    if win32gui.IsWindowVisible(hwnd) and query in win32gui.GetWindowText(hwnd).lower():
        logger.debug(f"Found window {query}!")
        result[0] = hwnd


LAZY = _get_window_lazy
EXACT = _get_window_exact


def get_window_handle(query: str, type=LAZY):
    result = [None]
    effective_query = query.lower() if type is LAZY else query
    win32gui.EnumWindows(type, (effective_query, result))
    return result[0]


def get_game_handle():
    return get_window_handle("Umamusume", type=EXACT)


def get_window_rect(*args, **kwargs):
    try:
        return win32gui.GetWindowRect(*args, **kwargs)
    except pywinerror:
        return None


def monitor_from_window(*args, **kwargs):
    try:
        return win32api.MonitorFromWindow(*args, **kwargs)
    except pywinerror:
        return None


def get_monitor_info(*args, **kwargs):
    try:
        return win32api.GetMonitorInfo(*args, **kwargs)
    except pywinerror:
        return None


def get_character_name_dict(force=False):
    return mdb.get_chara_name_dict(force=force)


def get_outfit_name_dict(force=False):
    return mdb.get_outfit_name_dict(force=force)


def _base36(value):
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    value = int(value)
    if value == 0:
        return "0"
    digits = []
    while value:
        value, remainder = divmod(value, 36)
        digits.append(alphabet[remainder])
    return "".join(reversed(digits))


def create_gametora_helper_url(card_id, scenario_id, support_ids):
    support_ids = list(map(str, support_ids))
    if len(support_ids) < 6:
        logger.error("Support_ids list does not contain 6 items!")
        logger.error(support_ids)
        support_ids += ["0"] * (6 - len(support_ids))
    return (
        f"https://gametora.com/umamusume/training-event-helper"
        f"?deck={_base36(str(card_id) + str(scenario_id))}"
        f"-{_base36(support_ids[0] + support_ids[1] + support_ids[2])}"
        f"-{_base36(support_ids[3] + support_ids[4] + support_ids[5])}&server=en"
    ).lower()


def _encode_png_data_url(asset_path, size=None):
    if size is None:
        with open(asset_path, "rb") as image_file:
            raw_bytes = image_file.read()
    else:
        with Image.open(asset_path) as img:
            img.thumbnail(size)
            with io.BytesIO() as buffer:
                img.save(buffer, format="PNG")
                raw_bytes = buffer.getvalue()
    return "data:image/png;base64," + base64.b64encode(raw_bytes).decode("ascii")


gm_fragment_dict = {}


def get_gm_fragment_dict(force=False):
    if force or not gm_fragment_dict:
        logger.debug("Loading Grand Master fragment images...")
        tmp_gm_fragment_dict = {}
        for i in range(0, 23):
            rel_path = f"_assets/gm/frag_{i:02}.png"
            if not os.path.isfile(get_asset(rel_path)):
                continue
            tmp_gm_fragment_dict[i] = _scenario_asset_url(rel_path)
        if force:
            gm_fragment_dict.clear()
        gm_fragment_dict.update(tmp_gm_fragment_dict)
    return gm_fragment_dict


def assets_folder_images_to_dict(folder, size=None):
    img_dict = {}
    assets_folder = get_asset(folder)
    if not os.path.exists(assets_folder):
        logger.error(f"Could not find folder {folder}")
        show_error_box_no_report(
            "Could not find assets folder",
            f"Could not find assets folder {folder}. Try restarting Uma Launcher if this is the first launch after an update. Otherwise, report this error to the developer.",
        )
        return img_dict

    normalized_folder = folder.replace("\\", "/").rstrip("/")
    for image_name in sorted(os.listdir(assets_folder)):
        if not image_name.endswith(".png"):
            continue
        url = _scenario_asset_url(f"{normalized_folder}/{image_name}")
        if url is not None:
            img_dict[image_name[:-4]] = url
        else:
            asset_path = os.path.join(assets_folder, image_name)
            img_dict[image_name[:-4]] = _encode_png_data_url(asset_path, size)
    return img_dict


uaf_sport_image_dict = {}


def get_uaf_sport_image_dict(force=False):
    if force or not uaf_sport_image_dict:
        logger.debug("Loading Uma Ability Fragment images...")
        if force:
            uaf_sport_image_dict.clear()
        uaf_sport_image_dict.update(assets_folder_images_to_dict("_assets/uaf/sports"))
    return uaf_sport_image_dict


uaf_genre_image_dict = {}


def get_uaf_genre_image_dict(force=False):
    if force or not uaf_genre_image_dict:
        logger.debug("Loading Uma Ability Fragment images...")
        if force:
            uaf_genre_image_dict.clear()
        uaf_genre_image_dict.update(assets_folder_images_to_dict("_assets/uaf/genres"))
    return uaf_genre_image_dict


gl_token_dict = {}


def get_gl_token_dict(force=False):
    if force or not gl_token_dict:
        logger.debug("Loading Grand Live token images...")
        token_folder = "_assets/gl/tokens"
        if not os.path.exists(get_asset(token_folder)):
            return gl_token_dict
        if force:
            gl_token_dict.clear()
        gl_token_dict.update(assets_folder_images_to_dict(token_folder))
    return gl_token_dict


gff_veg_image_dict = {}


def get_gff_veg_image_dict(force=False):
    if force or not gff_veg_image_dict:
        logger.debug("Loading Vegetable images...")
        if force:
            gff_veg_image_dict.clear()
        gff_veg_image_dict.update(assets_folder_images_to_dict("_assets/gff/vegetables"))
    return gff_veg_image_dict


rmu_image_dict = {}


def get_rmu_image_dict(force=False):
    if force or not rmu_image_dict:
        logger.debug("Loading RMU images...")
        if force:
            rmu_image_dict.clear()
        rmu_image_dict.update(assets_folder_images_to_dict("_assets/rmu"))
    return rmu_image_dict


dreams_image_dict = {}


def get_dreams_image_dict(force=False):
    if force or not dreams_image_dict:
        logger.debug("Loading Beyond Dreams images...")
        if force:
            dreams_image_dict.clear()
        dreams_image_dict.update(assets_folder_images_to_dict("_assets/dreams"))
    return dreams_image_dict


mant_image_dict = {}


def get_mant_image_dict(force=False):
    if force or not mant_image_dict:
        logger.debug("Loading MANT images...")
        if force:
            mant_image_dict.clear()
        mant_image_dict.update(assets_folder_images_to_dict("_assets/mant"))
    return mant_image_dict


GROUP_SUPPORT_ID_TO_PASSION_ZONE_EFFECT_ID_DICT = {}


def get_group_support_id_to_passion_zone_effect_id_dict(force=False):
    if force or not GROUP_SUPPORT_ID_TO_PASSION_ZONE_EFFECT_ID_DICT:
        cards = mdb.get_group_card_effect_ids()
        GROUP_SUPPORT_ID_TO_PASSION_ZONE_EFFECT_ID_DICT.update({card[0]: card[1] for card in cards})
    return GROUP_SUPPORT_ID_TO_PASSION_ZONE_EFFECT_ID_DICT


def get_game_variant_string():
    return "Global"


commit_hash = None
branch = None
build_date = None


def _read_asset_text(asset_path):
    file_path = get_asset(asset_path)
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as asset_file:
            return asset_file.read().strip()
    return None


def get_commit_hash(force=False):
    global commit_hash
    if force or commit_hash is None:
        commit_hash = _read_asset_text("_assets/commit_hash.txt")
    return "(Unknown)" if commit_hash is None else commit_hash


def get_branch(force=False):
    global branch
    if force or branch is None:
        branch = _read_asset_text("_assets/branch.txt")
    return "(Unknown)" if branch is None else branch


def get_build_date(force=False):
    global build_date
    if force or build_date is None:
        build_date = _read_asset_text("_assets/build_date.txt")
    return "(Unknown)" if build_date is None else build_date
