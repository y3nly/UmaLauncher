import os
import json
import tempfile
import threading
import uuid
import traceback
from loguru import logger
import util
import constants
import version
import gui
import settings_elements as se
import helper_table_defaults as htd
import helper_table_elements as hte
import helper_theme
import runtime_extensions


_SETTINGS_SAVE_LOCK = threading.RLock()


class DefaultSettings(se.NewSettings):
    _settings = {
        "version": se.Setting(
            "Version",
            "(Private) Version of the settings file.",
            version.VERSION,
            se.SettingType.STRING,
            hidden=True
        ),
        "skip_update": se.Setting(
            "Skip update",
            "(Private) Version to skip updating to.",
            None,
            se.SettingType.STRING,
            hidden=True
        ),
        "unique_id": se.Setting(
            "Unique ID",
            "(Private) Unique ID for this installation.",
            str(uuid.uuid4()),
            se.SettingType.STRING,
            hidden=True
        ),
        **runtime_extensions.get_extra_settings(),
        "save_packets": se.Setting(
            "Save packets.",
            "Save incoming/outgoing packets to json. (For debugging purposes)",
            False,
            se.SettingType.BOOL,
            hidden=False
        ),
        "save_race_packets": se.Setting(
            "Save race packets.",
            "Save incoming race packets to text. (For debugging purposes)",
            False,
            se.SettingType.BOOL,
            hidden=False
        ),
        "save_veteran_packets": se.Setting(
            "Save veteran packets.",
            "Save incoming veteran list to json.",
            False,
            se.SettingType.BOOL,
            hidden=False
        ),
        "save_friend_veteran_packets": se.Setting(
            "Save friend veteran packets.",
            "Save incoming friend veteran list to json.",
            False,
            se.SettingType.BOOL,
            hidden=False
        ),
        "save_race_schedule_packets": se.Setting(
            "Save race schedule packets.",
            "Save incoming race schedule list to json.",
            False,
            se.SettingType.BOOL,
            hidden=False
        ),
        "track_trainings": se.Setting(
            "Log trainings",
            "Log training events as gzip files.",
            False,
            se.SettingType.BOOL,
        ),
        "open_training_logs": se.Setting(
            "Open training logs folder",
            "Open the training logs folder in File Explorer.",
            'open_training_logs',
            se.SettingType.COMMANDBUTTON,
        ),

        "beta_optin": se.Setting(
            "Beta opt-in",
            "Opt-in to the beta version. (Pre-release versions)",
            False,
            se.SettingType.BOOL,
        ),
        "debug_mode": se.Setting(
            "Debug mode",
            "Enable debug mode. (Enables additional logging)",
            False,
            se.SettingType.BOOL,
        ),

        "browser_position": se.Setting(
            "Browser position",
            "Position of the browser window.",
            None,
            se.SettingType.XYWHSPINBOXES,
            tab="Position"
        ),
        "browser_topmost": se.Setting(
            "Browser always on top",
            "Whether the browser window should be always on top.",
            False,
            se.SettingType.BOOL,
            tab="Position"
        ),
        "browser_pair": se.Setting(
            "Pair helper with game",
            "Minimize and restore the helper window as focus leaves and returns to the game.",
            True,
            se.SettingType.BOOL,
            tab="Position"
        ),
        "gm_insight_tree_open": se.Setting(
            "Expand Insight Tree details",
            "Remember whether the Grand Masters Insight Tree dropdown is expanded.",
            True,
            se.SettingType.BOOL,
            hidden=True,
        ),
        "skills_position": se.Setting(
            "Skills browser position",
            "Position of the skills browser window.",
            None,
            se.SettingType.XYWHSPINBOXES,
            tab="Position"
        ),
        "events_position": se.Setting(
            "Events browser position",
            "Position of the events browser window.",
            None,
            se.SettingType.XYWHSPINBOXES,
            tab="Position"
        ),
        "schedule_position": se.Setting(
            "Schedule browser position",
            "Position of the schedule browser window.",
            None,
            se.SettingType.XYWHSPINBOXES,
            tab="Position"
        ),
        "selected_browser": se.Setting(
            "Browser type",
            "Browser to use for the Automatic Training Event Helper.",
            {
                "Auto": True,
                "Chrome": False,
                "Firefox": False,
                "Edge": False
            },
            se.SettingType.RADIOBUTTONS,
            tab="Event Helper"
        ),
        "training_helper_ui": se.Setting(
            "Training helper interface",
            "Choose the original helper or the modern training dashboard.",
            1,
            se.SettingType.COMBOBOX,
            choices=["Legacy", "Modern"],
            tab="Event Helper"
        ),
        "helper_theme": se.Setting(
            "Theme",
            "Use the built-in Dark theme or the custom colors below. Custom colors apply to the Modern helper only.",
            helper_theme.THEME_DARK,
            se.SettingType.COMBOBOX,
            choices=["Dark", "Custom"],
            tab="Helper Theme",
        ),
        "helper_theme_text_color": se.Setting(
            "Base text color",
            "Primary text color used by the Modern helper.",
            helper_theme.DARK_THEME["text"],
            se.SettingType.COLOR,
            tab="Helper Theme",
        ),
        "helper_theme_border_color": se.Setting(
            "Table border color",
            "Border and grid-line color used by the training table.",
            helper_theme.DARK_THEME["border"],
            se.SettingType.COLOR,
            tab="Helper Theme",
        ),
        "helper_theme_background_color": se.Setting(
            "Window background color",
            "Main background color used by the Modern helper window.",
            helper_theme.DARK_THEME["background"],
            se.SettingType.COLOR,
            tab="Helper Theme",
        ),
        "helper_theme_panel_color": se.Setting(
            "Window sub-background color",
            "Background color used by headers, controls, and secondary panels.",
            helper_theme.DARK_THEME["panel"],
            se.SettingType.COLOR,
            tab="Helper Theme",
        ),
        "custom_browser_divider": se.Setting(
            "Custom browser divider",
            None,
            None,
            se.SettingType.DIVIDER,
            tab="Event Helper"
        ),
        "custom_browser_message": se.Setting(
            "Custom browser",
            "<p>The following settings allow overriding of the browser binary and driver given to Selenium to control. You should only enable this if the browser fails to start, or you want to use a different Chromium-based browser.</p>",
            None,
            se.SettingType.MESSAGE,
            tab="Event Helper"
        ),
        "enable_browser_override": se.Setting(
            "Enable browser override",
            "Enable overriding of the browser binary and driver. This also disables app mode for Chromium-based browsers, so you can reach settings in case things don't work.",
            False,
            se.SettingType.BOOL,
            tab="Event Helper"
        ),
        "custom_browser_type": se.Setting(
            "Browser override type",
            "Browser to use for the Automatic Training Event Helper. If browser override is enabled, this <b>will</b> override the browser type setting above.",
            {
                "Firefox": True,
                "Other (Chromium)": False
            },
            se.SettingType.RADIOBUTTONS,
            tab="Event Helper"
        ),
        "browser_custom_binary": se.Setting(
            "Browser custom binary",
            "Path to a custom browser executable.<br>Leave empty to let Selenium decide.",
            None,
            se.SettingType.FILEDIALOG,
            tab="Event Helper"
        ),
        "browser_custom_driver": se.Setting(
            "Browser custom driver",
            "Path to a custom browser driver.<br>Leave empty to let Selenium decide.",
            None,
            se.SettingType.FILEDIALOG,
            tab="Event Helper"
        ),
        "browser_version": se.Setting(
          "Browser version",
            "Version of the browser to use for the Automatic Training Event Helper.<br>Leave empty to let Selenium use the latest available version.",
            None,
            se.SettingType.STRING,
            tab="Event Helper"
        ),
        "training_helper_table_preset": se.Setting(
            "Training helper table preset",
            "Preset to use for the Automatic Training Event Helper.",
            "Default",
            se.SettingType.STRING,
            hidden=True
        ),
        "training_helper_table_preset_list": se.Setting(
            "Training helper table preset list",
            "List of presets for the Automatic Training Event Helper.",
            [],
            se.SettingType.LIST,
            hidden=True
        ),
        "training_helper_table_scenario_presets_enabled": se.Setting(
            "Training helper table scenario presets enabled",
            "Enable scenario-specific presets for the Automatic Training Event Helper.",
            False,
            se.SettingType.BOOL,
            hidden=True
        ),
        "training_helper_table_scenario_presets": se.Setting(
            "Training helper table scenario presets",
            "Scenario-specific selected preset.",
            {str(key): "Default" for key in constants.SCENARIO_DICT},
            se.SettingType.DICT,
            hidden=True
        ),
        "carrotblender_port": se.Setting(
            "CarrotBlender Port",
            "Port to listen on for CarrotBlender.",
            17229,
            se.SettingType.INT,
            max_value=65535
        ),
        "carrotblender_host": se.Setting(
            "CarrotBlender Hostname",
            "Hostname/IP address to listen on for CarrotBlender. Don't change this unless you know what you're doing.",
            "127.0.0.1",
            se.SettingType.STRING,
            hidden=True
        ),
        "carrotblender_max_buffer_size": se.Setting(
            "CarrotBlender Max Buffer Size",
            "Buffer size for CarrotBlender (in bytes). Don't change this unless you really know what you're doing.",
            262144,
            se.SettingType.INT,
            hidden=True,
            max_value=1048576
        ),

    }





class SettingsHandler():
    settings_file = "umasettings.json"

    def __init__(self, threader):
        self.threader = threader
        self.loaded_settings = DefaultSettings()

        # Load settings on import
        if not os.path.exists(util.get_appdata(self.settings_file)) and not os.path.exists(util.get_relative(self.settings_file)):
            self.save_settings()

        self.load_settings(first_load=True)
        logger.info(self.loaded_settings)
    
    def regenerate_unique_id(self):
        self['unique_id'] = str(uuid.uuid4())

    def save_settings(self):
        settings_path = util.get_appdata(self.settings_file)
        settings_directory = os.path.dirname(settings_path)
        with _SETTINGS_SAVE_LOCK:
            descriptor, temporary_path = tempfile.mkstemp(
                dir=settings_directory or ".",
                prefix=f".{self.settings_file}.",
                suffix=".tmp",
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as settings_file:
                    json.dump(
                        self.loaded_settings.to_dict(),
                        settings_file,
                        ensure_ascii=False,
                        indent=4,
                    )
                    settings_file.flush()
                    os.fsync(settings_file.fileno())
                os.replace(temporary_path, settings_path)
            except BaseException:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass
                raise
    
    def load_settings(self, first_load=False):
        with _SETTINGS_SAVE_LOCK:
            self._load_settings(first_load=first_load)

    def _load_settings(self, first_load=False):
        raw_settings = ""

        settings_path = util.get_appdata(self.settings_file)
        if not os.path.exists(settings_path):
            settings_path = util.get_relative(self.settings_file)

        with open(settings_path, 'r', encoding='utf-8') as f:
            try:
                raw_settings = json.load(f)
            except (json.JSONDecodeError, TypeError) as _:
                logger.error(traceback.format_exc())
                util.show_warning_box("Error", "Failed to load settings file. Loading default settings instead.")
                self.loaded_settings = DefaultSettings()
                return
        # if "s_version" in raw_settings:
        #     logger.info("Converting old settings to new settings.")
        #     new_settings = {}
        #     # Convert old settings to new settings
        #     for key in raw_settings:
        #         if key.startswith("s_"):
        #             new_key = key[2:]
        #             new_settings[new_key] = raw_settings[key]
        #     raw_settings = new_settings
        raw_settings.pop("training_helper_scale", None)
        self.loaded_settings.from_dict(raw_settings, keep_undefined=True)

        # Normalize development-era aliases before the value reaches the GUI's
        # integer-backed combo box. Both-mode now retains the Modern opt-in.
        helper_mode = self.loaded_settings.training_helper_ui.value
        if isinstance(helper_mode, str):
            helper_mode = {
                "legacy": 0,
                "compact": 1,
                "modern": 1,
                "both": 1,
            }.get(helper_mode.strip().lower(), helper_mode)
        try:
            helper_mode = int(helper_mode)
        except (TypeError, ValueError):
            helper_mode = 0
        self.loaded_settings.training_helper_ui.value = (
            1 if helper_mode in (1, 2) else 0
        )

        self.loaded_settings.helper_theme.value = helper_theme.normalize_theme_mode(
            self.loaded_settings.helper_theme.value
        )
        for theme_key, setting_key in helper_theme.THEME_SETTING_KEYS.items():
            setting = getattr(self.loaded_settings, setting_key)
            setting.value = helper_theme.normalize_color(
                setting.value,
                helper_theme.DARK_THEME[theme_key],
            )

        if first_load:
            success = version.auto_update(self)
            if not success:
                self.threader.stop()

        version.upgrade(self, raw_settings)

        # Source runs are always diagnostic builds. Packaged builds keep the
        # persisted (hidden) override, which defaults to disabled.
        if util.is_script or self['debug_mode']:
            util.is_debug = True
            util.log_set_trace()
            logger.debug("Debug mode enabled. Logging more.")
        else:
            util.is_debug = False
            util.log_set_info()
            logger.debug("Debug mode disabled. Logging less.")

        # # Check if the game install path is correct.
        # for folder_tuple in [
        #     ('s_game_install_path', "umamusume.exe", "Please choose the game's installation folder.\n(Where umamusume.exe is located.)", "Selected folder does not include umamusume.exe.\nPlease try again.")
        # ]:
        #     self.make_user_choose_folder(*folder_tuple)

        self.save_settings()

    def __contains__(self, key):
        with _SETTINGS_SAVE_LOCK:
            return key in self.loaded_settings
    
    def __getitem__(self, key):
        with _SETTINGS_SAVE_LOCK:
            value = getattr(self.loaded_settings, key).value
        if isinstance(value, str):
            value = os.path.expandvars(value)
        return value
    
    def __setitem__(self, key, value):
        with _SETTINGS_SAVE_LOCK:
            logger.info(f"Setting {key} to {value}")
            getattr(self.loaded_settings, key).value = value
            self.save_settings()
    
    def __repr__(self):
        return repr(self.loaded_settings)
    

    def get_preset_list(self):
        preset_list = []
        for preset in self["training_helper_table_preset_list"]:
            preset_object = hte.Preset(htd.RowTypes)
            preset_object.from_dict(preset)
            preset_list.append(preset_object)
        return preset_list
    

    def get_preset_with_name(self, name):
        found_preset = None
        for preset in self.get_preset_list():
            if preset.name == name:
                found_preset = preset
                break
        
        if found_preset:
            return found_preset
        
        return htd.DefaultPreset(htd.RowTypes)


    def get_helper_table_data(self):
        preset_dict = {preset.name: preset for preset in self.get_preset_list()}
        selected_preset_name = self["training_helper_table_preset"]
        if selected_preset_name in preset_dict:
            selected_preset = preset_dict[selected_preset_name]
        else:
            selected_preset = htd.DefaultPreset(htd.RowTypes)
        return preset_dict, selected_preset

    def update_helper_table(self):
        logger.debug("Showing helper table preset menu.")
        preset_dict, selected_preset = self.get_helper_table_data()
        new_preset_list = []
        gui.show_widget(gui.UmaPresetMenu,
            selected_preset=selected_preset,
            default_preset=htd.DefaultPreset(htd.RowTypes),
            new_preset_class=hte.Preset,
            preset_list=list(preset_dict.values()),
            row_types_enum=htd.RowTypes,
            output_list=new_preset_list
        )
        if new_preset_list:
            logger.debug("Saving new helper table preset list.")
            selected_preset = new_preset_list.pop(0)
            with _SETTINGS_SAVE_LOCK:
                getattr(self.loaded_settings, "training_helper_table_preset").value = selected_preset.name
                getattr(self.loaded_settings, "training_helper_table_preset_list").value = [
                    preset.to_dict() for preset in new_preset_list
                ]
                self.save_settings()
            if self.threader.carrotjuicer.helper_table:
                self.threader.carrotjuicer.helper_table.update_presets(*self.get_helper_table_data())

    def display_preferences(self):
        with _SETTINGS_SAVE_LOCK:
            general_var = [self.loaded_settings]
        
        preset_dict, selected_preset = self.get_helper_table_data()
        new_preset_list = []
        new_scenario_preset_dict = [self['training_helper_table_scenario_presets_enabled']]

        gui.show_widget(gui.UmaPreferences,
            umasettings=self,
            general_var=general_var,
            preset_dict=preset_dict,
            selected_preset=selected_preset,
            new_preset_list=new_preset_list,
            default_preset=htd.DefaultPreset(htd.RowTypes),
            new_preset_class=hte.Preset,
            new_scenario_preset_dict=new_scenario_preset_dict,
            row_types_enum=htd.RowTypes
        )

        # Update settings atomically in a single save pass
        with _SETTINGS_SAVE_LOCK:
            self.loaded_settings = general_var[0]

            if new_preset_list:
                logger.debug("Saving new helper table preset list.")
                selected_preset = new_preset_list.pop(0)
                getattr(self.loaded_settings, "training_helper_table_preset").value = selected_preset.name
                getattr(self.loaded_settings, "training_helper_table_preset_list").value = [
                    preset.to_dict() for preset in new_preset_list
                ]

            if len(new_scenario_preset_dict) > 1:
                logger.debug("Saving new helper table scenario preset list.")
                getattr(self.loaded_settings, "training_helper_table_scenario_presets_enabled").value = (
                    new_scenario_preset_dict[0]
                )
                getattr(self.loaded_settings, "training_helper_table_scenario_presets").value = (
                    new_scenario_preset_dict[1]
                )

            self.save_settings()

        if self.threader.carrotjuicer.helper_table:
            self.threader.carrotjuicer.helper_table.update_presets(*self.get_helper_table_data())

        self.load_settings()
        carrotjuicer = getattr(self.threader, "carrotjuicer", None)
        if carrotjuicer:
            carrotjuicer.apply_modern_helper_theme()
        self.threader.tray.icon_thread.update_menu()
