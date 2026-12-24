# Will handle selenium browser automation
# Before every action, we need to check if the browser is open
# and, in the case of multiple windows, which one is the one we want to use
# Each open window will be an instance of a custom class.
# Interacting with the browser will be done through this class.
import json
import os
import socket
import traceback
import time
import threading
import queue
from concurrent.futures import Future, wait
from functools import wraps
from urllib.parse import urlparse
from subprocess import CREATE_NO_WINDOW

import psutil
import win32con
import win32gui
import win32process
from loguru import logger
from selenium.common.exceptions import (
    InvalidSessionIdException,
    NoSuchElementException,
    NoSuchFrameException,
    NoSuchWindowException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.options import ArgOptions
from selenium.webdriver.remote.webdriver import WebDriver as RemoteWebDriver
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.webdriver import WebDriver as ChromeWebDriver
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.edge.webdriver import WebDriver as EdgeWebDriver
from selenium.webdriver.firefox.firefox_profile import FirefoxProfile
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.firefox.webdriver import WebDriver as FirefoxWebDriver
from selenium.webdriver.firefox.service import Service as FirefoxService
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.chrome.service import Service as ChromeService
from urllib3.exceptions import ReadTimeoutError
import util

_DRIVER_REAPER_QUEUE = queue.Queue()
_DRIVER_REAPER_THREAD = None
_DRIVER_REAPER_LOCK = threading.Lock()
_DRIVER_REAPER_STOP = object()
_DRIVER_REAPER_STOPPING = False
_DRIVER_CLEANUP_THREADS = set()
_DRIVER_CLEANUP_LOCK = threading.Lock()
_PROFILE_LOCK = threading.Lock()
_RESERVED_PROFILES = set()
_CHROMIUM_PROCESS_NAMES = frozenset({"chrome.exe", "msedge.exe", "chromium.exe", "brave.exe"})
_DRIVER_EXIT_WAIT_SECONDS = 1.5
_DRIVER_TERMINATE_WAIT_SECONDS = 1.0
ADBLOCK_RULES_CACHE = None
ADBLOCK_MINIMUM_DOMAIN_COUNT = 1_000
WEBDRIVER_COMMAND_TIMEOUT = 10.0
WEBDRIVER_STARTUP_TIMEOUT = 25.0
CHROMIUM_NETWORK_SETUP_TIMEOUT = 3.0
MAX_AUTOMATIC_RECOVERY_ATTEMPTS = 1
AUTOMATIC_RECOVERY_RESET_SECONDS = 60.0
AUTOMATIC_RECOVERY_COOLDOWN_SECONDS = 120.0
PAGE_NAVIGATION_TIMEOUT = 5.0
PAGE_NAVIGATION_POLL_INTERVAL = 0.1


class FrameOperationTimeoutError(TimeoutError):
    """A frame timed out. Let the next top-level action assess the window."""


def set_browser_version(options: ArgOptions, settings):
    if not settings['browser_version'] or not settings['browser_version'].strip():
        return
    options.browser_version = settings['browser_version']

def _is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False

def firefox_setup(helper_url, settings):
    driver_path = None
    if settings['enable_browser_override']:
        new_path = settings['browser_custom_driver']
        if new_path:
            driver_path = new_path

    firefox_service = FirefoxService(executable_path=driver_path)
    firefox_service.creation_flags = CREATE_NO_WINDOW
    profile = FirefoxProfile(util.get_asset("ff_profile"))
    profile.set_preference("security.fileuri.strict_origin_policy", False) # Disable CORS protections
    options = FirefoxOptions()
    set_browser_version(options, settings)
    options.profile = profile

    binary_path = None

    if settings['enable_browser_override']:
        binary_path = settings['browser_custom_binary']
        if binary_path:
            options.binary_location = binary_path
    
    logger.debug(f"Firefox driver path: {driver_path}")
    logger.debug(f"Firefox binary path: {binary_path}")
    
    browser = FirefoxWebDriver(service=firefox_service, options=options)
    try:
        browser.command_executor.client_config.timeout = WEBDRIVER_COMMAND_TIMEOUT
        browser.get(helper_url)
    except Exception as exc:
        retire_driver(browser, force=isinstance(exc, (ReadTimeoutError, TimeoutError)))
        raise
    return browser

def get_bundled_blocklist():
    global ADBLOCK_RULES_CACHE

    if ADBLOCK_RULES_CACHE is not None:
        return ADBLOCK_RULES_CACHE

    if util.is_script:
        asset_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "_assets",
            "adblock_domains.dev.txt",
        )
    else:
        asset_path = util.get_asset("_assets/adblock_domains.txt")

    try:
        with open(asset_path, "r", encoding="utf-8") as blocklist_file:
            domains = [line.strip().lower() for line in blocklist_file if line.strip()]
        if len(domains) < ADBLOCK_MINIMUM_DOMAIN_COUNT:
            raise ValueError(
                f"expected at least {ADBLOCK_MINIMUM_DOMAIN_COUNT} domains, got {len(domains)}"
            )
        if len(domains) != len(set(domains)):
            raise ValueError("domain list contains duplicates")
        if any(
            domain.startswith("#")
            or "://" in domain
            or any(character.isspace() for character in domain)
            for domain in domains
        ):
            raise ValueError("domain list contains an invalid entry")
    except (OSError, UnicodeError, ValueError) as exc:
        logger.warning(
            f"Failed to load bundled ad blocklist from {asset_path}; "
            f"using static rules only: {exc}"
        )
        ADBLOCK_RULES_CACHE = []
        return ADBLOCK_RULES_CACHE

    ADBLOCK_RULES_CACHE = [f"*://*.{domain}/*" for domain in domains]
    logger.info(f"Loaded {len(ADBLOCK_RULES_CACHE)} bundled ad blocklist rules.")
    return ADBLOCK_RULES_CACHE

def _normalize_profile_path(profile_dir):
    return os.path.normcase(os.path.abspath(str(profile_dir).strip().strip('"')))


def _extract_user_data_dir(cmdline):
    if not cmdline:
        return None
    for index, arg in enumerate(cmdline):
        if not isinstance(arg, str):
            continue
        lower = arg.lower()
        if lower.startswith("--user-data-dir="):
            value = arg.split("=", 1)[1].strip().strip('"')
            return _normalize_profile_path(value) if value else None
        if lower == "--user-data-dir" and index + 1 < len(cmdline):
            value = str(cmdline[index + 1]).strip().strip('"')
            return _normalize_profile_path(value) if value else None
    return None


def _get_live_chromium_profile_pids(extra_browser_names=()):
    """Return ``{normalized_profile_dir: set(pids)}`` for running Chromium processes."""
    allowed_names = _CHROMIUM_PROCESS_NAMES
    if extra_browser_names:
        allowed_names = allowed_names | {
            str(name).lower() for name in extra_browser_names if name
        }
    profiles = {}
    try:
        iterator = psutil.process_iter(["pid", "name", "cmdline"])
    except Exception:
        return profiles
    for proc in iterator:
        try:
            name = (proc.info.get("name") or "").lower()
            if name not in allowed_names:
                continue
            profile_key = _extract_user_data_dir(proc.info.get("cmdline"))
            if profile_key:
                profiles.setdefault(profile_key, set()).add(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        except Exception:
            continue
    return profiles


def _collect_driver_browser_pids(driver, profile_dir=None, extra_browser_names=()):
    """Collect browser PIDs associated with a WebDriver session."""
    pids = set()
    if driver is None:
        return pids
    try:
        caps = getattr(driver, "capabilities", None)
        if isinstance(caps, dict) and caps.get("moz:processID"):
            pids.add(int(caps["moz:processID"]))
    except Exception:
        pass
    try:
        service_proc = getattr(getattr(driver, "service", None), "process", None)
        service_pid = getattr(service_proc, "pid", None)
        if service_pid:
            for child in psutil.Process(service_pid).children(recursive=False):
                if (child.name() or "").lower() != "conhost.exe":
                    pids.add(child.pid)
    except Exception:
        pass
    if profile_dir:
        norm_profile = _normalize_profile_path(profile_dir)
        live_profiles = _get_live_chromium_profile_pids(extra_browser_names)
        pids.update(live_profiles.get(norm_profile, ()))
    return pids


def _reserve_chromium_slot(profile, base_port, max_port, extra_browser_names=()):
    """Atomically reserve the first port/profile slot not owned, listening, or in use."""
    live_profiles = _get_live_chromium_profile_pids(extra_browser_names)
    with _PROFILE_LOCK:
        for port in range(base_port, max_port):
            per_port_profile = profile + f"_p{port}"
            norm_profile = _normalize_profile_path(per_port_profile)
            if norm_profile in _RESERVED_PROFILES:
                continue
            if norm_profile in live_profiles:
                continue
            if _is_port_open(port):
                continue
            _RESERVED_PROFILES.add(norm_profile)
            return port, per_port_profile, norm_profile
    raise RuntimeError(f"No free debug port available between {base_port} and {max_port}")


def _release_chromium_profile(profile_key):
    if not profile_key:
        return
    with _PROFILE_LOCK:
        _RESERVED_PROFILES.discard(profile_key)


def _clear_chromium_crash_flag(profile_dir):
    """Sanitize Chromium Preferences before launch so reopening stays clean."""
    prefs_path = os.path.join(profile_dir, "Default", "Preferences")
    if not os.path.isfile(prefs_path):
        return
    try:
        with open(prefs_path, "r", encoding="utf-8") as handle:
            prefs = json.load(handle)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        # A truncated/empty Preferences file (e.g. from an interrupted shutdown)
        # makes ChromeDriver fail with "cannot parse internal JSON template".
        try:
            os.remove(prefs_path)
            logger.warning(f"Removed corrupted Chromium Preferences file: {prefs_path}")
        except OSError:
            logger.debug(
                f"Could not remove corrupted Chromium Preferences {prefs_path}:\n"
                f"{traceback.format_exc()}"
            )
        return
    except Exception:
        logger.debug(
            f"Could not read Chromium Preferences {prefs_path}:\n"
            f"{traceback.format_exc()}"
        )
        return

    try:
        profile = prefs.get("profile") if isinstance(prefs, dict) else None
        if not isinstance(profile, dict):
            return
        changed = False
        if profile.get("exit_type") != "Normal":
            profile["exit_type"] = "Normal"
            changed = True
        if profile.get("exited_cleanly") is not True:
            profile["exited_cleanly"] = True
            changed = True
        image_exceptions = (
            profile.get("content_settings", {})
            .get("exceptions", {})
            .get("images")
        )
        if isinstance(image_exceptions, dict):
            for key in ("https://[*.]gametora.com,*", "http://[*.]gametora.com,*"):
                entry = image_exceptions.get(key)
                if isinstance(entry, dict) and entry.get("setting") == 2:
                    del image_exceptions[key]
                    changed = True
        if changed:
            tmp_path = f"{prefs_path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(prefs, handle)
            os.replace(tmp_path, prefs_path)
    except Exception:
        logger.debug(
            f"Could not clear Chromium crash flag in {prefs_path}:\n"
            f"{traceback.format_exc()}"
        )


def _reap_driver_processes(
    browser_pids=(),
    service_pid=None,
    profile_dir=None,
    extra_browser_names=(),
    wait_timeout=_DRIVER_EXIT_WAIT_SECONDS,
):
    """Ensure retired browser and driver processes exit instead of leaking hidden zombies."""
    target_pids = {int(pid) for pid in browser_pids if pid}
    if service_pid:
        target_pids.add(int(service_pid))
    if profile_dir:
        norm_profile = _normalize_profile_path(profile_dir)
        target_pids.update(
            _get_live_chromium_profile_pids(extra_browser_names).get(norm_profile, ())
        )
    if not target_pids:
        return

    def _collect_live(pids):
        live = []
        seen = set()
        for pid in pids:
            if pid in seen or pid == os.getpid():
                continue
            try:
                proc = psutil.Process(pid)
                if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                    continue
                seen.add(pid)
                live.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return live

    procs = _collect_live(target_pids)
    if not procs:
        return

    try:
        _, alive = psutil.wait_procs(procs, timeout=max(0.0, wait_timeout))
    except Exception:
        alive = _collect_live(target_pids)

    if not alive:
        return

    # Include any remaining child processes (e.g. renderers/network services)
    # before escalating to terminate -> kill.
    expanded = []
    seen_pids = set()
    for proc in alive:
        try:
            for child in proc.children(recursive=True):
                if child.pid not in seen_pids and child.pid != os.getpid():
                    seen_pids.add(child.pid)
                    expanded.append(child)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
        if proc.pid not in seen_pids and proc.pid != os.getpid():
            seen_pids.add(proc.pid)
            expanded.append(proc)

    for proc in expanded:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass

    try:
        _, still_alive = psutil.wait_procs(expanded, timeout=_DRIVER_TERMINATE_WAIT_SECONDS)
    except Exception:
        still_alive = [p for p in expanded if p.is_running()]

    for proc in still_alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
    if still_alive:
        try:
            psutil.wait_procs(still_alive, timeout=0.5)
        except Exception:
            pass


def chromium_setup(service, options_class, driver_class, profile, helper_url, settings, binary_path=None, base_port=9222, max_port=9229):
    service.creation_flags = CREATE_NO_WINDOW
    options = options_class()
    set_browser_version(options, settings)

    options.page_load_strategy = 'eager'

    extra_browser_names = ()
    if binary_path:
        options.binary_location = binary_path
        extra_browser_names = (os.path.basename(binary_path),)

    port, per_port_profile, profile_key = _reserve_chromium_slot(
        profile,
        base_port,
        max_port,
        extra_browser_names=extra_browser_names,
    )

    browser = None
    try:
        _clear_chromium_crash_flag(per_port_profile)

        options.add_argument(f"--user-data-dir={per_port_profile}")
        options.add_argument(f"--remote-debugging-port={port}")
        options.add_experimental_option("useAutomationExtension", False) # Disable browser being controlled warning
        options.add_experimental_option("excludeSwitches", ["enable-automation"]) # Disable browser being controlled warning
        options.add_argument("--disable-web-security") # Disable CORS protections
        options.add_argument("--hide-crash-restore-bubble")

        if not settings['enable_browser_override']:
            options.add_argument("--app=" + helper_url)

        browser = driver_class(service=service, options=options)
        browser._ul_profile_key = profile_key
        browser._ul_profile_dir = per_port_profile
        browser._ul_extra_browser_names = extra_browser_names
        service_pid = getattr(getattr(service, "process", None), "pid", None)
        browser._ul_service_pid = service_pid
        browser._ul_browser_pids = _collect_driver_browser_pids(
            browser,
            profile_dir=per_port_profile,
            extra_browser_names=extra_browser_names,
        )

        # List of patterns to block
        blocked_urls = [
        # Header bidding / prebid
        "*://*.presage.io/*",
        "*://presage.io/*",

        "*://*.prebid.media.net/*",
        "*://prebid.media.net/*",

        "*://*.a-mo.net/*",
        "*://a-mo.net/*",

        "*://*.onetag-sys.com/*",
        "*://onetag-sys.com/*",

        "*://*.33across.com/*",
        "*://33across.com/*",

        "*://*.rubiconproject.com/*",
        "*://rubiconproject.com/*",

        "*://*.openx.net/*",
        "*://openx.net/*",

        "*://*.adnxs.com/*",
        "*://adnxs.com/*",

        "*://*.gumgum.com/*",
        "*://gumgum.com/*",

        "*://*.media.net/*",
        "*://media.net/*",

        "*://*.richaudience.com/*",
        "*://richaudience.com/*",

        "*://*.connectad.io/*",
        "*://connectad.io/*",

        "*://*.kueezrtb.com/*",
        "*://kueezrtb.com/*",

        "*://*.cootlogix.com/*",
        "*://cootlogix.com/*",

        "*://*.ingage.tech/*",
        "*://ingage.tech/*",

        "*://*.marphezis.com/*",
        "*://marphezis.com/*",

        # Ad delivery / tracking
        "*://*.doubleclick.net/*",
        "*://doubleclick.net/*",

        "*://*.googlesyndication.com/*",
        "*://googlesyndication.com/*",

        "*://*.btloader.com/*",
        "*://btloader.com/*",

        "*://*.ad-delivery.net/*",
        "*://ad-delivery.net/*",

        "*://*.inmobi.com/*",
        "*://inmobi.com/*",

        "*://*.intentiq.com/*",
        "*://intentiq.com/*",

        "*://*.cloudflareinsights.com/*",
        "*://cloudflareinsights.com/*",

        "*://*.fuseplatform.net/*",
        "*://fuseplatform.net/*",

        "*://*.amazon-adsystem.com/*",
        "*://amazon-adsystem.com/*",

        "*://*.adsrvr.org/*",
        "*://adsrvr.org/*",

        "*://*.servenobid.com/*",
        "*://servenobid.com/*",

        "*://*.criteo.com/*",
        "*://criteo.com/*",

        "*://*.adtrafficquality.google/*",
        "*://adtrafficquality.google/*",

        "*://*.google-analytics.com/*",
        "*://google-analytics.com/*",

        "*://*.ay.delivery/*",
        "*://ay.delivery/*",

        "*://*.pubmatic.com/*",
        "*://*.casalemedia.com/*",
        "*://*.smartadserver.com/*",
        "*://*.tynt.com/*",
        "*://*.quantserve.com/*",
        "*://*.sharethrough.com/*",
        "*://*.outbrain.com/*",
    ]

        blocked_urls.extend(get_bundled_blocklist())
        blocked_urls = list(dict.fromkeys(blocked_urls))

        # Selenium defaults to 120s even for these local DevTools commands.
        browser.command_executor.client_config.timeout = CHROMIUM_NETWORK_SETUP_TIMEOUT
        browser.execute_cdp_cmd("Network.enable", {})
        browser.execute_cdp_cmd(
            "Network.setBlockedURLs",
            {"urls": blocked_urls}
        )

        browser.command_executor.client_config.timeout = WEBDRIVER_COMMAND_TIMEOUT
        if settings['enable_browser_override']:
            browser.get(helper_url)
    except Exception as exc:
        if browser is not None:
            # Don't send a retryable DELETE /session to an unresponsive driver.
            # The reaper keeps the profile reserved until cleanup completes.
            retire_driver(browser, force=isinstance(exc, (ReadTimeoutError, TimeoutError)))
        else:
            try:
                _reap_driver_processes(
                    service_pid=getattr(getattr(service, "process", None), "pid", None),
                    profile_dir=per_port_profile,
                    extra_browser_names=extra_browser_names,
                )
            finally:
                _release_chromium_profile(profile_key)
        raise

    logger.debug(f"Chromium started on debug port {port} using profile {per_port_profile}")
    return browser

def _get_custom_browser_paths(settings):
    if not settings["enable_browser_override"]:
        return None, None
    driver_path = settings["browser_custom_driver"] or None
    binary_path = settings["browser_custom_binary"] or None
    return driver_path, binary_path


def chrome_setup(helper_url, settings):
    driver_path, binary_path = _get_custom_browser_paths(settings)
    logger.debug(f"Chrome driver path: {driver_path}")
    logger.debug(f"Chrome binary path: {binary_path}")

    return chromium_setup(
        service=ChromeService(executable_path=driver_path) if driver_path else ChromeService(),
        options_class=ChromeOptions,
        driver_class=ChromeWebDriver,
        profile=util.get_appdata("chr_profile"),
        helper_url=helper_url,
        settings=settings,
        binary_path=binary_path,
    )


def edge_setup(helper_url, settings):
    driver_path, binary_path = _get_custom_browser_paths(settings)
    logger.debug(f"Edge driver path: {driver_path}")
    logger.debug(f"Edge binary path: {binary_path}")

    return chromium_setup(
        service=EdgeService(executable_path=driver_path) if driver_path else EdgeService(),
        options_class=EdgeOptions,
        driver_class=EdgeWebDriver,
        profile=util.get_appdata("edg_profile"),
        helper_url=helper_url,
        settings=settings,
        binary_path=binary_path,
    )

BROWSER_LIST = {
    'Chrome': chrome_setup,
    'Firefox': firefox_setup,
    'Edge': edge_setup,
}

def _start_browser(browser_setup, url, settings):
    """Bound the wait even when Selenium hangs before it returns a driver."""
    result = Future()

    def start():
        try:
            driver = browser_setup(url, settings)
        except Exception as exc:
            result.set_exception(exc)
        else:
            result.set_result(driver)

    def retire_late_driver(future):
        if future.exception() is None:
            late_driver = future.result()
            with _DRIVER_REAPER_LOCK:
                stopping = _DRIVER_REAPER_STOPPING
            if stopping:
                quit_one_driver(late_driver, force=True)
            else:
                retire_driver(late_driver, force=True)

    threading.Thread(target=start, name="webdriver-startup", daemon=True).start()
    done, _ = wait([result], timeout=WEBDRIVER_STARTUP_TIMEOUT)
    if not done:
        # add_done_callback also covers completion racing the deadline.
        result.add_done_callback(retire_late_driver)
        raise TimeoutError(f"{browser_setup.__name__} exceeded {WEBDRIVER_STARTUP_TIMEOUT:g}s")
    return result.result()


def urls_match(url1, url2):
    url1 = url1[:-1] if url1.endswith('/') else url1
    url2 = url2[:-1] if url2.endswith('/') else url2
    urlparse1 = urlparse(url1)
    urlparse2 = urlparse(url2)
    return (urlparse1.netloc, urlparse1.path) == (urlparse2.netloc, urlparse2.path)



class BrowserWindow:
    DEFAULT_HELPER_TITLE = "Training Event Helper | Uma Musume | GameTora"
    PAGE_SENTINEL_SCRIPT = """
        return {
            ready: window.from_script === true,
            url: location.href
        };
    """

    def __init__(
        self,
        url,
        threader,
        rect=None,
        run_at_launch=None,
        window_title=None,
        allow_auto_recovery=True,
    ):
        self.url = url
        self.threader = threader
        self.settings = threader.settings
        self.window_title = window_title
        self._allow_auto_recovery = bool(allow_auto_recovery)
        self._driver_lock = threading.RLock()
        self.driver: RemoteWebDriver = None
        self.active_tab_handle = None
        self.last_window_rect = {'x': rect[0], 'y': rect[1], 'width': rect[2], 'height': rect[3]} if rect else None
        self.run_at_launch = run_at_launch
        self.browser_name = "Auto"
        self.latest_error = ""
        self.last_foreground_hwnd = None
        self._last_context_active = False
        self._cached_hwnd = 0
        self._browser_pids = set()
        self._page_title = None
        self._opening_tab = False
        self._frame_restore_pending = False
        self._started_session = False
        self._ever_opened = False
        self._automatic_recovery_attempts = 0
        self._recovery_stop_logged = False
        self._session_started_at = None
        self._recovery_exhausted_at = None
        
        self.ensure_tab_open()

    def init_browser(self) -> RemoteWebDriver:
        driver = None

        if self.settings['enable_browser_override']:
            selection = self.settings['custom_browser_type']
        else:
            selection = self.settings['selected_browser']
        browser_name = [
                    browser
                    for browser, selected in selection.items()
                    if selected
                ][0]
        self.browser_name = browser_name

        # Hack to convert override Chromium to Chrome
        if browser_name == 'Other (Chromium)':
            browser_name = 'Chrome'

        browser_list = []
        if browser_name == "Auto":
            browser_list = BROWSER_LIST.items()
        else:
            browser_list = [(browser_name, BROWSER_LIST[browser_name])]

        for browser_data in browser_list:
            browser_name, browser_setup = browser_data
            try:
                logger.info("Attempting " + str(browser_setup.__name__))
                driver = _start_browser(browser_setup, self.url, self.settings)
                self.browser_name = browser_name
                break
            except Exception as e:
                logger.error(f"Failed to start {browser_name}")
                logger.error(traceback.format_exc())
                self.latest_error = traceback.format_exception_only(type(e), e)[-1]
        # if not driver:
        #     util.show_warning_box("Uma Launcher: Unable to start browser.", "Selected webbrowser cannot be started.")
        return driver

    def alive(self):
        with self._driver_lock:
            if self.driver is None:
                return False
            try:
                if self.active_tab_handle in self.driver.window_handles:
                    return True
            except Exception:
                pass
            return False

    def _is_stopping(self):
        return bool(getattr(self.threader, "should_stop", False))

    def should_preserve_recovery_state(self):
        with self._driver_lock:
            return self._started_session and self.driver is None


    def ensure_tab_open(self):
        with self._driver_lock:
            if self._is_stopping():
                return False

            if self.driver:
                try:
                    window_handles = self.driver.window_handles
                    if self.active_tab_handle not in window_handles:
                        raise NoSuchWindowException("Tracked browser tab is closed")
                    if self.driver.current_window_handle != self.active_tab_handle:
                        self.driver.switch_to.window(self.active_tab_handle)

                    # Only recovery needs to normalize the browsing context.
                    # Healthy commands use the lightweight page sentinel in
                    # ensure_focus and avoid this remote call.
                    self.driver.switch_to.default_content()
                    self._frame_restore_pending = False
                    page_state = self.driver.execute_script(
                        self.PAGE_SENTINEL_SCRIPT
                    )
                    if (
                        isinstance(page_state, dict)
                        and page_state.get("ready") is True
                        and urls_match(page_state.get("url", ""), self.url)
                    ):
                        return

                    self.driver.execute_script(
                        """
                        document.still_the_old_page_haha = true;
                        window.location.assign(arguments[0]);
                        """,
                        self.url,
                    )
                    deadline = time.monotonic() + PAGE_NAVIGATION_TIMEOUT
                    while time.monotonic() < deadline:
                        navigation_state = self.driver.execute_script(
                            """
                            return {
                                oldPage: Boolean(document.still_the_old_page_haha),
                                readyState: document.readyState
                            };
                            """
                        )
                        if (
                            isinstance(navigation_state, dict)
                            and not navigation_state.get("oldPage")
                            and navigation_state.get("readyState") == "complete"
                        ):
                            self.run_script_at_launch()
                            return
                        time.sleep(PAGE_NAVIGATION_POLL_INTERVAL)
                    raise TimeoutError(
                        "Browser page did not load within "
                        f"{PAGE_NAVIGATION_TIMEOUT:.0f}s"
                    )
                except Exception:
                    logger.warning(
                        "Browser tab recovery failed; starting a fresh session:\n"
                        f"{traceback.format_exc()}"
                    )
                    self._retire_driver()

            if self._started_session:
                if not getattr(self, "_allow_auto_recovery", True):
                    return False
                if (
                    self._automatic_recovery_attempts
                    >= MAX_AUTOMATIC_RECOVERY_ATTEMPTS
                ):
                    exhausted_at = getattr(self, "_recovery_exhausted_at", None)
                    now = time.monotonic()
                    if (
                        exhausted_at is not None
                        and (now - exhausted_at) >= AUTOMATIC_RECOVERY_COOLDOWN_SECONDS
                    ):
                        self._automatic_recovery_attempts = 0
                        self._recovery_stop_logged = False
                        self._recovery_exhausted_at = None
                    else:
                        if exhausted_at is None:
                            self._recovery_exhausted_at = now
                        if not self._recovery_stop_logged:
                            logger.error(
                                "Automatic browser recovery paused after exhausting "
                                "recovery attempts; will retry after cooldown"
                            )
                            self._recovery_stop_logged = True
                        return False
                self._automatic_recovery_attempts += 1
                self._recovery_exhausted_at = None
                logger.warning("Starting one automatic browser recovery session")

            self._started_session = True
            self.driver = self.init_browser()

            try:
                if self._is_stopping():
                    self._retire_driver()
                    return
                if not self.driver:
                    return
                handles = self.driver.window_handles
                if not handles:
                    self._retire_driver()
                    return
                self.active_tab_handle = handles[0]
                self.driver.switch_to.window(self.active_tab_handle)
                self._ever_opened = True
                self._opening_tab = True
                self.run_script_at_launch()
                self._capture_window_identity()
                self.last_window_rect = self.driver.get_window_rect()
                self._session_started_at = time.monotonic()
            except Exception:
                logger.error(
                    "Failed to initialize browser session:\n"
                    f"{traceback.format_exc()}"
                )
                self._retire_driver()
            finally:
                self._opening_tab = False

    def run_script_at_launch(self):
        with self._driver_lock:
            self.driver.execute_script("""window.from_script = true;""")
            saved_rect = dict(self.last_window_rect) if self.last_window_rect else None
            if saved_rect:
                # Selenium and window.screen* report the same logical-pixel
                # coordinate space. Passing those values to Win32 SetWindowPos
                # treats them as physical pixels and shrinks the helper on
                # scaled displays (318px became 213px at 150% DPI).
                self.driver.set_window_rect(
                    saved_rect['x'],
                    saved_rect['y'],
                    saved_rect['width'],
                    saved_rect['height'],
                )

            if self.run_at_launch is not None:
                self.run_at_launch(self)

            # only want to do this for the training-event-helper
            if 'training-event-helper' in self.url:
                self.set_topmost(self.settings["browser_topmost"])
                self.stop_taskbar_flash()

    def ensure_focus(func):
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            with self._driver_lock:
                if self._is_stopping():
                    return None

                # Startup callbacks use decorated browser methods. Let their
                # errors return to ensure_tab_open instead of recursively
                # starting another browser session.
                if self._opening_tab:
                    return func(self, *args, **kwargs)

                def run_action_once():
                    try:
                        return func(self, *args, **kwargs)
                    except ReadTimeoutError:
                        # The command may have reached the browser, so replace
                        # the stalled transport without replaying a potentially
                        # mutating action.
                        logger.warning(
                            "WebDriver action timed out; replacing the browser "
                            "session without replaying the action:\n"
                            f"{traceback.format_exc()}"
                        )
                        self._retire_driver()
                        self.ensure_tab_open()
                        return None

                for _attempt in range(3):
                    if self.driver:
                        try:
                            if getattr(self, "_frame_restore_pending", False):
                                self.driver.switch_to.default_content()
                                self._frame_restore_pending = False
                            page_state = self.driver.execute_script(
                                self.PAGE_SENTINEL_SCRIPT
                            )
                        except ReadTimeoutError:
                            # The sentinel is read-only, so it is safe to open a
                            # fresh session and then run the requested action.
                            logger.warning(
                                "WebDriver health check timed out; replacing "
                                "the browser session:\n"
                                f"{traceback.format_exc()}"
                            )
                            self._retire_driver()
                            page_state = None
                        except WebDriverException:
                            page_state = None
                        if (
                            isinstance(page_state, dict)
                            and page_state.get("ready") is True
                            and urls_match(page_state.get("url", ""), self.url)
                        ):
                            session_started_at = getattr(self, "_session_started_at", None)
                            if (
                                self._automatic_recovery_attempts > 0
                                and session_started_at is not None
                                and (time.monotonic() - session_started_at)
                                >= AUTOMATIC_RECOVERY_RESET_SECONDS
                            ):
                                self._automatic_recovery_attempts = 0
                                self._recovery_stop_logged = False
                                self._recovery_exhausted_at = None
                            # Do not replay func after an error: several browser
                            # actions click or mutate state and are not idempotent.
                            return run_action_once()

                    if self.ensure_tab_open() is False:
                        if not self._ever_opened:
                            break
                        return None
                    if self.driver:
                        return run_action_once()

            util.show_warning_box("Uma Launcher: Unable to reach browser.", f"Webbrowser is unable to open.<br><br>If this problem persists, try restarting your computer<br>or selecting a different browser in the preferences.<br><br>Extra info:<br>{self.latest_error}")
        return wrapper

    def _capture_window_identity(self):
        """Record this browser's OS process IDs and title for paired-window matching."""
        pids = set()
        page_title = None
        driver = self.driver
        if driver is not None:
            try:
                caps = getattr(driver, "capabilities", None)
                if isinstance(caps, dict) and caps.get("moz:processID"):
                    pids.add(int(caps["moz:processID"]))
            except Exception:
                pass
            try:
                service_proc = getattr(getattr(driver, "service", None), "process", None)
                service_pid = getattr(service_proc, "pid", None)
                if service_pid:
                    for child in psutil.Process(service_pid).children(recursive=False):
                        if (child.name() or "").lower() != "conhost.exe":
                            pids.add(child.pid)
            except Exception:
                pass
            if not getattr(self, "window_title", None):
                try:
                    title = driver.title
                    if isinstance(title, str) and title.strip():
                        page_title = title.strip()
                except Exception:
                    pass
        self._browser_pids = pids
        self._page_title = page_title

    def _get_any_window_hwnd(self):
        """Find this browser window's HWND by explicit title, cached PID, or page title."""
        if getattr(self, "window_title", None) or "training-event-helper" in getattr(self, "url", ""):
            hwnd = self.get_helper_hwnd()
            if hwnd:
                return hwnd

        cached_hwnd = getattr(self, "_cached_hwnd", 0)
        if cached_hwnd and win32gui.IsWindow(cached_hwnd) and win32gui.IsWindowVisible(cached_hwnd):
            return cached_hwnd

        pids = getattr(self, "_browser_pids", None) or set()
        page_title = getattr(self, "_page_title", None)
        matches = []

        def collect(candidate, _extra):
            if not win32gui.IsWindowVisible(candidate):
                return
            if pids:
                try:
                    _, pid = win32process.GetWindowThreadProcessId(candidate)
                    if pid in pids and win32gui.GetWindowText(candidate):
                        matches.append(candidate)
                        return
                except Exception:
                    pass
            if page_title and page_title in win32gui.GetWindowText(candidate):
                matches.append(candidate)

        if pids or page_title:
            win32gui.EnumWindows(collect, None)
        self._cached_hwnd = matches[0] if matches else 0
        return self._cached_hwnd

    def owns_hwnd(self, hwnd, foreground_pid=None):
        """Return True if ``hwnd`` belongs to this open UmaLauncher browser window."""
        if not hwnd or not self.driver:
            return False
        if getattr(self, "window_title", None) or "training-event-helper" in getattr(self, "url", ""):
            if hwnd == self.get_helper_hwnd():
                return True
        pids = getattr(self, "_browser_pids", None)
        if pids and foreground_pid and foreground_pid in pids:
            return True
        page_title = getattr(self, "_page_title", None)
        if page_title:
            try:
                if page_title in win32gui.GetWindowText(hwnd):
                    self._cached_hwnd = hwnd
                    if foreground_pid:
                        if pids is None:
                            self._browser_pids = {foreground_pid}
                        else:
                            pids.add(foreground_pid)
                    return True
            except Exception:
                pass
        return False

    def get_helper_hwnd(self):
        target_title = getattr(self, "window_title", None) or self.DEFAULT_HELPER_TITLE
        cached_hwnd = getattr(self, "_cached_hwnd", 0)
        if (
            cached_hwnd
            and win32gui.IsWindow(cached_hwnd)
            and win32gui.IsWindowVisible(cached_hwnd)
            and target_title in win32gui.GetWindowText(cached_hwnd)
        ):
            return cached_hwnd

        hwnd = win32gui.FindWindow(None, target_title)
        if hwnd and win32gui.IsWindowVisible(hwnd):
            self._cached_hwnd = hwnd
            return hwnd

        matches = []

        def collect(candidate, _extra):
            if (
                win32gui.IsWindowVisible(candidate)
                and target_title in win32gui.GetWindowText(candidate)
            ):
                matches.append(candidate)

        win32gui.EnumWindows(collect, None)
        self._cached_hwnd = matches[0] if matches else 0
        return self._cached_hwnd

    def focus(self):
        """Restore and activate this browser window without creating a new tab."""
        with self._driver_lock:
            if not self.driver or not self.alive():
                return False
            try:
                self.driver.switch_to.window(self.active_tab_handle)
                self.driver.execute_script("window.focus();")
            except Exception:
                logger.debug(
                    "Could not focus the browser through WebDriver:\n"
                    f"{traceback.format_exc()}"
                )

        try:
            hwnd = self._get_any_window_hwnd()
            if not hwnd:
                return False
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
            return True
        except Exception:
            # Windows can reject foreground activation when another process
            # owns the input queue. The WebDriver focus above is still useful,
            # so keep this best-effort and let the existing window be reused.
            logger.debug(
                "Could not activate the browser window through Win32:\n"
                f"{traceback.format_exc()}"
            )
            return False

    def get_game_hwnd(self):
        return win32gui.FindWindow("UnityWndClass", "Umamusume")

    def set_topmost(self, is_topmost):
        """Updates whether the helper should remain above other windows."""
        if self.settings["browser_topmost"] != is_topmost:
            self.settings["browser_topmost"] = is_topmost

    def set_pair(self, is_paired):
        """Updates whether the helper follows the game's focus state."""
        if self.settings["browser_pair"] != is_paired:
            self.settings["browser_pair"] = is_paired

    def enforce_z_order(self, companion_windows=()):
        """
        Keeps topmost and game-pairing behavior independent.

        Pairing minimizes the helper when focus leaves the game and UmaLauncher
        window context (including Event, Skill, and Schedule helper windows),
        and restores it when focus returns. Top keeps the helper above other
        windows regardless of pairing.
        """
        try:
            helper_hwnd = self.get_helper_hwnd()
            game_hwnd = self.get_game_hwnd()

            if not helper_hwnd or not game_hwnd:
                return

            foreground_hwnd = win32gui.GetForegroundWindow()
            is_minimized = win32gui.IsIconic(helper_hwnd)

            is_companion_active = False
            if foreground_hwnd and foreground_hwnd not in (game_hwnd, helper_hwnd):
                try:
                    _, foreground_pid = win32process.GetWindowThreadProcessId(foreground_hwnd)
                except Exception:
                    foreground_pid = 0
                if foreground_pid == os.getpid():
                    is_companion_active = True
                else:
                    for companion in companion_windows:
                        if companion is not None and companion.owns_hwnd(
                            foreground_hwnd, foreground_pid
                        ):
                            is_companion_active = True
                            break

            is_context_active = (
                foreground_hwnd == game_hwnd
                or foreground_hwnd == helper_hwnd
                or is_companion_active
            )

            # Transition Detection
            # Capture previous state locally before updating trackers.
            previous_hwnd = self.last_foreground_hwnd
            was_context_active = getattr(self, "_last_context_active", False)
            just_entered_context = is_context_active and not was_context_active
            focus_changed = (previous_hwnd != foreground_hwnd)

            # Update Global Trackers
            self.last_foreground_hwnd = foreground_hwnd
            self._last_context_active = is_context_active

            is_pair_mode = self.settings["browser_pair"]

            if is_pair_mode:
                if not is_context_active:
                    if not is_minimized:
                        win32gui.ShowWindow(helper_hwnd, win32con.SW_MINIMIZE)
                    return

                # Don't immediately undo a manual minimize performed from the helper.
                if (
                    just_entered_context
                    and is_minimized
                    and previous_hwnd != helper_hwnd
                ):
                    win32gui.ShowWindow(helper_hwnd, win32con.SW_RESTORE)
                    is_minimized = False

            if is_minimized:
                return

            flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE

            current_ex_style = win32gui.GetWindowLong(helper_hwnd, win32con.GWL_EXSTYLE)
            is_currently_topmost = (current_ex_style & win32con.WS_EX_TOPMOST) != 0

            if self.settings["browser_topmost"]:
                if focus_changed or not is_currently_topmost:
                    win32gui.SetWindowPos(helper_hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
            else:
                if is_currently_topmost:
                    win32gui.SetWindowPos(helper_hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)

                if is_pair_mode and foreground_hwnd == game_hwnd and (focus_changed or just_entered_context):
                    win32gui.SetWindowPos(helper_hwnd, game_hwnd, 0, 0, 0, 0, flags)

        except Exception:
            pass

    def stop_taskbar_flash(self):
        """
        Stops the taskbar entry from blinking/flashing (orange alert).
        """
        try:
            hwnd = self.get_helper_hwnd()
            if not hwnd:
                return

            # FLASHW_STOP = 0
            # Arguments: (hwnd, flags, count, timeout)
            win32gui.FlashWindowEx(hwnd, 0, 0, 0)
        except Exception:
            pass

    @ensure_focus
    def execute_script(self, *args, **kwargs):
        return self.driver.execute_script(*args, **kwargs)

    def run_frame_operation(self, frame_reference, operation, timeout):
        if not callable(operation):
            raise TypeError("Frame operation must be callable")

        driver = self.driver

        def switch_when_available(current_driver):
            try:
                current_driver.switch_to.default_content()
                if isinstance(frame_reference, str):
                    try:
                        frame = current_driver.find_element(By.ID, frame_reference)
                    except NoSuchElementException:
                        frame = current_driver.find_element(By.NAME, frame_reference)
                else:
                    frame = frame_reference
                current_driver.switch_to.frame(frame)
                return True
            except (
                NoSuchElementException,
                NoSuchFrameException,
                StaleElementReferenceException,
            ):
                return False

        # The caller holds _driver_lock. Give the local page a chance to
        # detach a stuck child just before the WebDriver HTTP timeout expires.
        config = driver.command_executor.client_config
        original_timeout = config.timeout
        guard = "return window.UL_GUARD_EVENT_FRAME?.(arguments[0], arguments[1]);"
        guarded = False
        timed_out = False
        failed = False
        try:
            config.timeout = timeout + 1.0
            if isinstance(frame_reference, str):
                guarded = driver.execute_script(
                    guard,
                    frame_reference,
                    int((timeout + 0.5) * 1000),
                ) is True
            WebDriverWait(driver, timeout, poll_frequency=0.1).until(
                switch_when_available
            )
            result = operation(driver)
        except (ReadTimeoutError, TimeoutException) as exc:
            timed_out = True
            failed = True
            raise FrameOperationTimeoutError(f"Timed out in frame {frame_reference!r}") from exc
        except Exception:
            failed = True
            raise
        finally:
            # Only use an aggressive 0.5s cleanup timeout when the operation
            # actually timed out; a healthy command shouldn't fail on a brief
            # browser pause during context restore.
            config.timeout = 0.5 if timed_out else min(original_timeout, 2.0)
            try:
                try:
                    driver.switch_to.default_content()
                except (NoSuchWindowException, InvalidSessionIdException):
                    if not failed:
                        raise
                except (WebDriverException, ReadTimeoutError) as exc:
                    self._frame_restore_pending = True
                    if not failed:
                        raise FrameOperationTimeoutError(
                            f"Could not leave frame {frame_reference!r}"
                        ) from exc
                else:
                    if guarded:
                        try:
                            still_attached = driver.execute_script(guard, frame_reference, 0)
                        except (NoSuchWindowException, InvalidSessionIdException):
                            if not failed:
                                raise
                        except (WebDriverException, ReadTimeoutError) as exc:
                            if not failed:
                                raise FrameOperationTimeoutError(
                                    f"Could not disarm frame guard for {frame_reference!r}"
                                ) from exc
                        else:
                            if still_attached is False and not failed:
                                raise FrameOperationTimeoutError(
                                    f"Detached stalled frame {frame_reference!r}"
                                )
            finally:
                config.timeout = original_timeout
        return result

    @ensure_focus
    def run_in_frame(self, frame_reference, operation, timeout=6):
        """Run ``operation(driver)`` in a frame, then restore top-level context."""
        return self.run_frame_operation(frame_reference, operation, timeout)

    @ensure_focus
    def execute_script_in_frame(
        self,
        frame_reference,
        script,
        *args,
        timeout=3,
    ):
        """Execute JavaScript in a frame selected by id/name or WebElement."""
        return self.run_frame_operation(
            frame_reference,
            lambda driver: driver.execute_script(script, *args),
            timeout,
        )

    @ensure_focus
    def set_window_rect(self, rect):
        return self.driver.set_window_rect(*rect)

    @ensure_focus
    def fit_modern_table_width(self, dashboard_metrics=None):
        """Fit the helper to the fixed Modern table without moving it."""
        # Do not call set_window_rect while minimized (e.g. hidden by Pair mode):
        # ChromeDriver unminimizes and pops the window to the front.
        hwnd = self.get_helper_hwnd()
        if hwnd and win32gui.IsIconic(hwnd):
            return False
        metrics = dashboard_metrics
        if not (
            isinstance(metrics, dict)
            and isinstance(metrics.get("contentWidth"), (int, float))
            and isinstance(metrics.get("scrollbarWidth"), (int, float))
            and isinstance(metrics.get("innerWidth"), (int, float))
        ):
            metrics = self.driver.execute_script(
                """
                const helper = document.getElementById("modern-training-helper");
                const dashboard = document.getElementById("dashboard-scroll");
                let contentWidth = 304;
                if (helper) {
                  const style = getComputedStyle(helper);
                  const gridWidth = Number.parseFloat(
                    style.getPropertyValue("--mth-grid-width")
                  );
                  if (Number.isFinite(gridWidth) && gridWidth > 0) {
                    contentWidth = gridWidth + 2
                      + (Number.parseFloat(style.paddingLeft) || 0)
                      + (Number.parseFloat(style.paddingRight) || 0);
                  }
                }
                return {
                  contentWidth,
                  scrollbarWidth: dashboard
                    ? Math.max(0, dashboard.offsetWidth - dashboard.clientWidth)
                    : 0,
                  innerWidth: window.innerWidth
                };
                """
            )
        rect = self.driver.get_window_rect()
        if rect.get("x", 0) <= -10666 and rect.get("y", 0) <= -10666:
            return False
        frame_width = max(
            0.0,
            float(rect["width"]) - float(metrics["innerWidth"]),
        )
        target_width = round(
            float(metrics["contentWidth"])
            + float(metrics["scrollbarWidth"])
            + frame_width
        )
        target_width = max(160, min(2000, target_width))
        if abs(float(rect["width"]) - target_width) <= 1:
            self.last_window_rect = dict(rect)
            return rect
        # Keep the fit in Selenium's logical-pixel coordinate space. Pass the
        # complete rectangle because ChromeDriver can ignore a width-only
        # update even though the equivalent full startup rectangle succeeds.
        applied = self.driver.set_window_rect(
            int(rect["x"]),
            int(rect["y"]),
            target_width,
            int(rect["height"]),
        )

        def width_was_applied(candidate):
            return (
                isinstance(candidate, dict)
                and isinstance(candidate.get("width"), (int, float))
                and abs(float(candidate["width"]) - target_width) <= 2
            )
        if not width_was_applied(applied):
            logger.warning(
                "The browser clamped the Modern helper width instead of "
                f"applying {target_width}px; started at {rect} and returned "
                f"{applied}. The fit will be retried."
            )
            return False
        self.last_window_rect = dict(applied)
        return applied
    
    @ensure_focus
    def get_window_rect(self):
        return self.driver.get_window_rect()

    def get_last_window_rect(self):
        return self.last_window_rect
    
    def current_url(self):
        return self.url

    def close(self, rect_callback=None):
        """Detach immediately and perform every Selenium close call off-thread."""
        with self._driver_lock:
            driver = self.driver
            active_tab_handle = self.active_tab_handle
            self._frame_restore_pending = False
            self.driver = None
            self.active_tab_handle = None
        if driver is None:
            self._cached_hwnd = 0
            return
        # A replacement helper may be created immediately after close()
        # returns. Modern has an explicit title and Legacy has a distinct
        # helper URL; untitled auxiliary windows must rely on the async reaper.
        can_identify_helper = bool(
            getattr(self, "window_title", None)
            or "training-event-helper" in getattr(self, "url", "")
        )
        if can_identify_helper:
            try:
                hwnd = self.get_helper_hwnd()
                if hwnd:
                    win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
            except Exception:
                logger.debug(
                    "Could not hide retiring browser window:\n"
                    f"{traceback.format_exc()}"
                )
        self._cached_hwnd = 0
        self._browser_pids = set()
        self._page_title = None
        retire_driver(
            driver,
            close_tab=True,
            active_tab_handle=active_tab_handle,
            window=self,
            rect_callback=rect_callback,
        )

    def quit(self, rect_callback=None):
        self.close(rect_callback=rect_callback)

    def _retire_driver(self):
        with self._driver_lock:
            driver = self.driver
            self._frame_restore_pending = False
            self.driver = None
            self.active_tab_handle = None
            self._cached_hwnd = 0
            self._browser_pids = set()
            self._page_title = None
        retire_driver(driver)


def quit_one_driver(
    driver,
    close_tab=False,
    active_tab_handle=None,
    window=None,
    rect_callback=None,
    force=False,
):
    logger.debug(f"Closing driver in thread {threading.get_ident()}")
    profile_key = getattr(driver, "_ul_profile_key", None) if driver else None
    profile_dir = getattr(driver, "_ul_profile_dir", None) if driver else None
    extra_browser_names = getattr(driver, "_ul_extra_browser_names", ()) if driver else ()
    service_pid = getattr(driver, "_ul_service_pid", None) if driver else None
    if driver and not service_pid:
        service_pid = getattr(getattr(getattr(driver, "service", None), "process", None), "pid", None)
    browser_pids = set(getattr(driver, "_ul_browser_pids", ())) if driver else set()
    if driver and not force:
        browser_pids.update(
            _collect_driver_browser_pids(
                driver,
                profile_dir=profile_dir,
                extra_browser_names=extra_browser_names,
            )
        )

    try:
        if driver and not force:
            if close_tab:
                try:
                    if active_tab_handle in driver.window_handles:
                        driver.switch_to.window(active_tab_handle)
                        last_window_rect = driver.get_window_rect()
                        if window is not None and last_window_rect:
                            window.last_window_rect = last_window_rect
                        if rect_callback is not None and last_window_rect:
                            try:
                                rect_callback(last_window_rect)
                            except Exception:
                                logger.debug(
                                    f"WebDriver rect callback failed:\n{traceback.format_exc()}"
                                )
                        driver.close()
                except Exception:
                    logger.debug(f"WebDriver tab cleanup failed:\n{traceback.format_exc()}")
            try:
                driver.quit()
            except Exception:
                logger.debug(f"WebDriver cleanup failed:\n{traceback.format_exc()}")
    finally:
        try:
            if driver:
                _reap_driver_processes(
                    browser_pids=browser_pids,
                    service_pid=service_pid,
                    profile_dir=profile_dir,
                    extra_browser_names=extra_browser_names,
                    wait_timeout=0 if force else _DRIVER_EXIT_WAIT_SECONDS,
                )
        finally:
            _release_chromium_profile(profile_key)
    logger.debug(f"Finished closing driver in thread {threading.get_ident()}")


def _run_driver_cleanup(job):
    try:
        quit_one_driver(*job)
    except Exception:
        # Keep a bad cleanup implementation or unusual driver exception from
        # terminating the dispatcher or affecting later sessions.
        logger.error(f"Unexpected WebDriver cleanup failure:\n{traceback.format_exc()}")
    finally:
        with _DRIVER_CLEANUP_LOCK:
            _DRIVER_CLEANUP_THREADS.discard(threading.current_thread())


def _start_driver_cleanup(job):
    cleanup_thread = threading.Thread(
        target=_run_driver_cleanup,
        args=(job,),
        name="webdriver-cleanup",
        daemon=True,
    )
    with _DRIVER_CLEANUP_LOCK:
        _DRIVER_CLEANUP_THREADS.add(cleanup_thread)
    try:
        cleanup_thread.start()
    except Exception:
        with _DRIVER_CLEANUP_LOCK:
            _DRIVER_CLEANUP_THREADS.discard(cleanup_thread)
        raise


def _driver_reaper():
    while True:
        job = _DRIVER_REAPER_QUEUE.get()
        try:
            if job is _DRIVER_REAPER_STOP:
                return
            # Each driver gets an independent daemon cleanup thread. A hung
            # Selenium IPC call therefore cannot hold up later retirements.
            _start_driver_cleanup(job)
        except Exception:
            logger.error(f"WebDriver reaper failed to dispatch cleanup:\n{traceback.format_exc()}")
        finally:
            _DRIVER_REAPER_QUEUE.task_done()


def _ensure_driver_reaper_locked():
    """Start the dispatcher while the caller holds _DRIVER_REAPER_LOCK."""
    global _DRIVER_REAPER_THREAD

    if _DRIVER_REAPER_THREAD and _DRIVER_REAPER_THREAD.is_alive():
        return
    _DRIVER_REAPER_THREAD = threading.Thread(
        target=_driver_reaper,
        name="webdriver-reaper",
        daemon=True,
    )
    _DRIVER_REAPER_THREAD.start()


def retire_driver(
    driver,
    close_tab=False,
    active_tab_handle=None,
    window=None,
    rect_callback=None,
    force=False,
):
    """Queue a dead/replaced WebDriver for prompt cleanup off the caller thread."""
    if driver is None:
        return
    job = (driver, close_tab, active_tab_handle, window, rect_callback, force)
    with _DRIVER_REAPER_LOCK:
        if _DRIVER_REAPER_STOPPING:
            # Register direct cleanup before shutdown can take its worker
            # snapshot. Lock order is reaper -> cleanup everywhere.
            _start_driver_cleanup(job)
        else:
            _ensure_driver_reaper_locked()
            # Keep enqueue atomic with the stopping check so the sentinel can
            # never overtake a driver accepted by the live dispatcher.
            _DRIVER_REAPER_QUEUE.put(job)


def quit_all_drivers(timeout=10.0):
    """Drain the reaper and join it without hanging application shutdown."""
    global _DRIVER_REAPER_THREAD, _DRIVER_REAPER_STOPPING

    deadline = time.monotonic() + max(0.0, timeout)

    with _DRIVER_REAPER_LOCK:
        reaper = _DRIVER_REAPER_THREAD
        _DRIVER_REAPER_STOPPING = True
        if reaper and reaper.is_alive():
            _DRIVER_REAPER_QUEUE.put(_DRIVER_REAPER_STOP)

    if reaper and reaper.is_alive():
        reaper.join(timeout=max(0.0, deadline - time.monotonic()))
    if reaper and reaper.is_alive():
        logger.warning("Timed out waiting for WebDriver reaper to stop")

    with _DRIVER_REAPER_LOCK:
        if reaper is None or not reaper.is_alive():
            _DRIVER_REAPER_THREAD = None

    # Cleanup workers are independent so one hung driver does not delay the
    # others. Join them only within the caller's shared shutdown budget. The
    # empty-snapshot and STOPPING reset share the reaper lock with retire_driver;
    # this is the shutdown linearization point.
    while True:
        with _DRIVER_REAPER_LOCK:
            if _DRIVER_REAPER_THREAD is not None:
                return
            with _DRIVER_CLEANUP_LOCK:
                cleanup_threads = [
                    thread for thread in _DRIVER_CLEANUP_THREADS
                    if thread.is_alive() and thread is not threading.current_thread()
                ]
                if not cleanup_threads:
                    _DRIVER_REAPER_STOPPING = False
                    return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            logger.warning(
                f"Timed out waiting for {len(cleanup_threads)} WebDriver cleanup thread(s)"
            )
            return
        # Small slices avoid giving one hung driver the entire remaining budget.
        for cleanup_thread in cleanup_threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            cleanup_thread.join(timeout=min(0.05, remaining))

# Chromium Webdriver is a poopyhead
