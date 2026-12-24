from loguru import logger
from event_rewards import RewardFormatter


class RuntimeExtensions:
    """Display current game-provided reward possibilities when available."""

    def __init__(self, owner):
        self.owner = owner
        self.reward_formatter = RewardFormatter(owner)
        self.refresh_name_dicts()
        self.event_context = None
        self.next_event_context = None
        self.event_generation = None

    def refresh_name_dicts(self):
        if not hasattr(self.owner, "status_name_dict"):
            return
        try:
            import mdb

            self.reward_formatter.character_name_dict = mdb.get_chara_name_dict()
            self.reward_formatter.skill_name_dict = mdb.get_skill_name_dict()
            self.reward_formatter.support_name_dict = mdb.get_support_name_dict()
            self.reward_formatter.status_name_dict = mdb.get_status_name_dict()
        except Exception:
            # Missing name data must not prevent the catalog fallback.
            logger.opt(exception=True).debug("Could not refresh reward formatter name dictionaries")

    def on_mdb_refreshed(self):
        self.refresh_name_dicts()

    def on_packet(self, direction, packet):
        pass

    def on_event_detected(self, event_data, event_titles):
        self.next_event_context = event_data

    def on_event_opened(self, generation, packet=None):
        self.event_generation = generation
        self.event_context = self.next_event_context
        self.next_event_context = None

    def on_event_chain_changed(self, chain, generation):
        pass

    def on_event_closed(self, generation):
        if generation == self.event_generation:
            self.event_generation = None
            self.event_context = None

    def on_response(self, data, generation):
        if (
            generation is None
            or generation != self.event_generation
            or not self.event_context
            or "choice_reward_array" not in data
        ):
            return
        if self.owner.get_helper_ui_mode() != self.owner.HELPER_UI_MODERN:
            return
        last_helper_data = getattr(self.owner, "last_helper_data", None) or {}
        chara = data.get("chara_info") or last_helper_data.get("chara_info") or {}
        event = self.reward_formatter.format_event(
            data, self.event_context, chara.get("chara_effect_id_array") or ()
        )
        browser = getattr(self.owner, "browser", None)
        if event and browser and browser.alive():
            try:
                browser.execute_script(
                    "return window.UL_SET_GAME_REWARDS(arguments[0], arguments[1]);",
                    event,
                    generation,
                )
            except Exception:
                logger.opt(exception=True).debug("Could not push game rewards to helper browser")

    def enrich_training_commands(self, packet, command_info):
        pass

    def enrich_dashboard(self, packet, main_info):
        pass

    def enrich_event_payload(self, payload):
        pass

    def configure_modern_page(self, browser):
        pass

    def close(self):
        self.event_generation = None
        self.event_context = None
        self.next_event_context = None


def configure_server(app, get_owner, parse_body):
    """Register optional routes before the first request."""
    pass


def render_helper(asset_path):
    """Return customized HTML or None to serve the bundled page directly."""
    return None


def get_extra_row_types():
    """Return optional (enum_name, row_class, include_in_default) tuples."""
    return ()


def get_extra_settings():
    """Return optional Setting definitions merged into DefaultSettings."""
    return {}


def get_release_config():
    """Return build-specific updater policy without branching version.py."""
    return True, ("UmaLauncher-Global.exe",)


def create(owner):
    return RuntimeExtensions(owner)
