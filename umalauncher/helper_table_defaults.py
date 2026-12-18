from enum import Enum
import constants
import helper_table_elements as hte
import runtime_extensions
import settings_elements as se
import util


def _first_facility(game_state):
    return next(iter(game_state.values())) if game_state else None


def _make_highlight_max_settings(class_name, subject, verb="with the most", extra_settings=None):
    settings_map = {
        "highlight_max": se.Setting(
            "Highlight max",
            f"Highlights the facility {verb} {subject}.",
            True,
            se.SettingType.BOOL,
        ),
        "highlight_max_color": se.Setting(
            "Highlight max color",
            f"The color to use to highlight the facility {verb} {subject}.",
            "#90EE90",
            se.SettingType.COLOR,
        ),
    }
    if extra_settings:
        settings_map.update(extra_settings)
    return type(class_name, (se.NewSettings,), {"_settings": settings_map})


class _HighlightMaxRow(hte.Row):
    """Shared base for numeric facility rows that highlight the maximum value."""

    scenario_id = None
    settings_cls = None

    def __init__(self):
        super().__init__()
        if self.settings_cls is not None:
            self.settings = self.settings_cls()

    def _matches_scenario(self, game_state):
        first = _first_facility(game_state)
        if first is None:
            return False
        return self.scenario_id is None or first["scenario_id"] == self.scenario_id

    def _extract_value(self, command_key, command):
        raise NotImplementedError

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        if not self._matches_scenario(game_state):
            return []

        values = [self._extract_value(key, command) for key, command in game_state.items()]
        max_value = max(values)
        highlight_max = bool(self.settings and self.settings.highlight_max.value and max_value > 0)
        highlight_color = self.settings.highlight_max_color.value if highlight_max else None

        cells = [hte.Cell(self.short_name, title=self.description)]
        for value in values:
            if highlight_max and value == max_value:
                cells.append(hte.Cell(value, bold=True, color=highlight_color))
            else:
                cells.append(hte.Cell(value))
        return cells


def compensate_overcap(game_state, command):
    """Compensate for overcapped stats by doubling gains past 1200."""
    gained_stats = command["gained_stats"]
    result = dict(gained_stats)
    for stat, facility in game_state.items():
        if stat not in result:
            continue
        current = facility["current_stats"]
        gain = result[stat]
        if current + gain > 1200:
            stats_until_1200 = max(1200 - current, 0)
            result[stat] = stats_until_1200 + (gain - stats_until_1200) * 2
    return result


class CurrentStatsRow(hte.Row):
    long_name = "Current stats"
    short_name = "Current Stats"
    description = "Shows the current stats of each facility."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        cells.extend(hte.Cell(command["current_stats"]) for command in game_state.values())
        return cells


class GainedStatsSettings(se.NewSettings):
    _settings = {
        "enable_skillpts": se.Setting(
            "Include skill points",
            "Include skill points in the total.",
            False,
            se.SettingType.BOOL,
        ),
        "displayed_value": se.Setting(
            "Displayed value(s)",
            "Which value(s) to display.",
            0,
            se.SettingType.COMBOBOX,
            choices=["Raw gained stats", "Overcap-compensated gained stats", "Both"],
        ),
        "highlight_max": se.Setting(
            "Highlight max",
            "Highlights the facility with the most gained stats.",
            True,
            se.SettingType.BOOL,
        ),
        "highlight_max_overcapped": se.Setting(
            "Highlight max (compensated)",
            "(Only when 'highlight max' is enabled and both stats types are displayed.)\nHighlights the facility with the most gained stats, using the compensated values.",
            True,
            se.SettingType.BOOL,
        ),
        "highlight_color": se.Setting(
            "Highlight color",
            "The color to use for highlighting.",
            "#90EE90",
            se.SettingType.COLOR,
        ),
    }


def make_gained_stats_text(gained_stats, gained_stats_compensated, highlight_color="#90EE90", highlight=0):
    span_open = f'<span style="font-weight: bold; color: {highlight_color};">'
    span_close = "</span>"

    if gained_stats_compensated == gained_stats:
        if highlight < 1:
            return f"{gained_stats}"
        return f"{span_open}{gained_stats}{span_close}"
    if highlight == 1:
        return f"{span_open}{gained_stats}{span_close} ({gained_stats_compensated})"
    if highlight == 2:
        return f"{gained_stats} ({span_open}{gained_stats_compensated}{span_close})"
    return f"{gained_stats} ({gained_stats_compensated})"


class GainedStatsRow(hte.Row):
    long_name = "Stats gained total"
    short_name = "Stat Gain"
    description = "Shows the total stats gained per facility. This includes stats gained outside the facility itself. \nExcludes skill points by default."

    def __init__(self):
        super().__init__()
        self.settings = GainedStatsSettings()

    def get_modern_column_width(self):
        return 68 if self.settings.displayed_value.value == 2 else 44

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        if not game_state:
            return []
        cells = [hte.Cell(self.short_name, title=self.description)]
        displayed_value = self.settings.displayed_value.value
        include_sp = self.settings.enable_skillpts.value
        need_compensated = displayed_value != 0

        all_gained_stats = []
        all_gained_stats_compensated = []
        for command in game_state.values():
            raw_total = sum(command["gained_stats"].values())
            comp_total = sum(compensate_overcap(game_state, command).values()) if need_compensated else raw_total
            if include_sp:
                raw_total += command["gained_skillpt"]
                comp_total += command["gained_skillpt"]
            all_gained_stats.append(raw_total)
            all_gained_stats_compensated.append(comp_total)

        use_compensated_max = (
            displayed_value == 1
            or (displayed_value == 2 and self.settings.highlight_max_overcapped.value)
        )
        max_gained = max(all_gained_stats_compensated if use_compensated_max else all_gained_stats)
        highlight_max = self.settings.highlight_max.value
        highlight_color = self.settings.highlight_color.value

        for raw_total, comp_total in zip(all_gained_stats, all_gained_stats_compensated):
            if displayed_value == 0:
                if highlight_max and raw_total == max_gained:
                    cells.append(hte.Cell(raw_total, bold=True, color=highlight_color))
                else:
                    cells.append(hte.Cell(raw_total))
            elif displayed_value == 1:
                if highlight_max and comp_total == max_gained:
                    cells.append(hte.Cell(comp_total, bold=True, color=highlight_color))
                else:
                    cells.append(hte.Cell(comp_total))
            else:
                highlight_mode = 0
                if highlight_max:
                    if use_compensated_max and comp_total == max_gained:
                        highlight_mode = 2
                    elif not use_compensated_max and raw_total == max_gained:
                        highlight_mode = 1
                cells.append(
                    hte.Cell(make_gained_stats_text(raw_total, comp_total, highlight_color, highlight=highlight_mode))
                )

        return cells


class GainedStatsDistributionSettings(se.NewSettings):
    _settings = {
        "include_skillpts": se.Setting(
            "Include skill points",
            "Include skill points in the row.",
            False,
            se.SettingType.BOOL,
        ),
        "displayed_value": se.Setting(
            "Displayed value(s)",
            "Which value(s) to display.",
            0,
            se.SettingType.COMBOBOX,
            choices=["Raw gained stats", "Overcap-compensated gained stats", "Both"],
        ),
    }


_STAT_DISTRIBUTION_FIELDS = (
    ("speed", "Spd"),
    ("stamina", "Sta"),
    ("power", "Pow"),
    ("guts", "Gut"),
    ("wiz", "Wis"),
)


class GainedStatsDistributionRow(hte.Row):
    modern_column_width = 72
    long_name = "Stats gained distribution"
    short_name = "Stat Gain <br>Distribution"
    description = "Shows the stats gained per facility per type. This includes stats gained outside the facility itself."

    def __init__(self):
        super().__init__()
        self.settings = GainedStatsDistributionSettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        displayed_value = self.settings.displayed_value.value
        include_sp = self.settings.include_skillpts.value

        for command in game_state.values():
            gained_stats = command["gained_stats"]
            gained_comp = compensate_overcap(game_state, command) if displayed_value != 0 else gained_stats

            out_lines = []
            for stat_key, label in _STAT_DISTRIBUTION_FIELDS:
                raw = gained_stats[stat_key]
                if raw <= 0:
                    continue
                if displayed_value == 0:
                    shown = raw
                elif displayed_value == 1:
                    shown = gained_comp[stat_key]
                else:
                    shown = make_gained_stats_text(raw, gained_comp[stat_key])
                out_lines.append(f"{label}: {shown}")

            if include_sp and command["gained_skillpt"] > 0:
                out_lines.append(f"Skl: {command['gained_skillpt']}")

            cells.append(hte.Cell("<br>".join(out_lines)))

        return cells


class GainedEnergySettings(se.NewSettings):
    _settings = {
        "enable_colors": se.Setting(
            "Enable colors",
            "Enables coloring of the energy gained or lost.",
            False,
            se.SettingType.BOOL,
        ),
        "gain_color": se.Setting(
            "Energy gain color",
            "The color to use for energy gained.",
            "#90EE90",
            se.SettingType.COLOR,
        ),
        "loss_color": se.Setting(
            "Energy loss color",
            "The color to use for energy lost.",
            "#FFA500",
            se.SettingType.COLOR,
        ),
    }


class GainedEnergyRow(hte.Row):
    long_name = "Energy gained/lost"
    short_name = "Energy"
    description = "Shows the total energy gained or lost per facility."

    def __init__(self):
        super().__init__()
        self.settings = GainedEnergySettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        enable_colors = self.settings.enable_colors.value
        gain_color = self.settings.gain_color.value
        loss_color = self.settings.loss_color.value

        for command in game_state.values():
            gained_energy = command["gained_energy"]
            if enable_colors and gained_energy > 0:
                cells.append(hte.Cell(gained_energy, bold=True, color=gain_color))
            elif enable_colors and gained_energy < 0:
                cells.append(hte.Cell(gained_energy, bold=True, color=loss_color))
            else:
                cells.append(hte.Cell(gained_energy))
        return cells


TotalBondSettings = _make_highlight_max_settings("TotalBondSettings", "total bond")


class TotalBondRow(_HighlightMaxRow):
    long_name = "Bond gained total"
    short_name = "Total Bond"
    description = "Shows the total bond gain for each facility. Total includes all bond gains of all supports and Akikawa, until the bar is filled."
    settings_cls = TotalBondSettings

    def _extract_value(self, command_key, command):
        return command["total_bond"]


UsefulBondSettings = _make_highlight_max_settings("UsefulBondSettings", "useful bond")


class UsefulBondRow(_HighlightMaxRow):
    long_name = "Useful bond gained total"
    short_name = "Useful Bond"
    description = "Shows the useful bond gain for each facility. Useful includes supports until orange bar, excluding friend/group cards and NPCs.<br>During Project L'Arc, Mei counts as useful until green bar. During UAF, Ryoka counts as useful until green bar."
    settings_cls = UsefulBondSettings

    def _extract_value(self, command_key, command):
        return command["useful_bond"]


GainedSkillptSettings = _make_highlight_max_settings("GainedSkillptSettings", "gained skill points")


class GainedSkillptRow(_HighlightMaxRow):
    long_name = "Skill points gained"
    short_name = "Skill Points"
    description = "Shows the total skill points gained per facility."
    settings_cls = GainedSkillptSettings

    def _extract_value(self, command_key, command):
        return command["gained_skillpt"]


class FailPercentageSettings(se.NewSettings):
    _settings = {
        "enable_colors": se.Setting(
            "Enable colors",
            "Enables coloring of the fail percentage.",
            True,
            se.SettingType.BOOL,
        ),
        "warning_color": se.Setting(
            "Warning color",
            "The color to use for the fail percentage when it is above the warning threshold.",
            "#FFA500",
            se.SettingType.COLOR,
        ),
        "warning_threshold": se.Setting(
            "Warning threshold",
            "The number from which the fail percentage uses the warning color.",
            1,
            se.SettingType.INT,
            min_value=0,
            max_value=100,
        ),
        "alert_color": se.Setting(
            "Alert color",
            "The color to use for the fail percentage when it is above the alert threshold.",
            "#FF0000",
            se.SettingType.COLOR,
        ),
        "alert_threshold": se.Setting(
            "Alert threshold",
            "The number from which the fail percentage uses the alert color.",
            30,
            se.SettingType.INT,
            min_value=0,
            max_value=100,
        ),
    }


class FailPercentageRow(hte.Row):
    long_name = "Fail percentage"
    short_name = "Fail %"
    description = "Shows the fail percentage per facility."

    def __init__(self):
        super().__init__()
        self.settings = FailPercentageSettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        enable_colors = self.settings.enable_colors.value
        alert_threshold = self.settings.alert_threshold.value
        warning_threshold = self.settings.warning_threshold.value

        for command in game_state.values():
            fail_percentage = command["failure_rate"]
            fail_string = f"{fail_percentage}%"
            if not enable_colors or fail_percentage == 0:
                cells.append(hte.Cell(fail_string))
            elif fail_percentage >= alert_threshold:
                cells.append(hte.Cell(fail_string, color=self.settings.alert_color.value, bold=True))
            elif fail_percentage >= warning_threshold:
                cells.append(hte.Cell(fail_string, color=self.settings.warning_color.value, bold=True))
            else:
                cells.append(hte.Cell(fail_string))
        return cells


class LevelRow(hte.Row):
    long_name = "Facility level"
    short_name = "Level"
    description = "Shows the level of each facility."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        cells.extend(hte.Cell(command["level"]) for command in game_state.values())
        return cells


class GrandMastersFragmentsSettings(se.NewSettings):
    _settings = {
        "double_color": se.Setting(
            "Double fragment color",
            "The color to use to indicate a double fragment.",
            "#90EE90",
            se.SettingType.COLOR,
        ),
    }


class GrandMastersFragmentsRow(hte.Row):
    long_name = "Grand Masters fragments"
    short_name = "Fragments"
    description = "[Scenario-specific] Shows the Insight Fragment offered at each facility and marks double rewards."

    def __init__(self):
        super().__init__()
        self.settings = GrandMastersFragmentsSettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 5:
            return []
        if not any(command.get("gm_fragment") for command in game_state.values()):
            return []

        cells = [hte.Cell(self.short_name, title=self.description)]
        for command in game_state.values():
            fragment_id = command.get("gm_fragment")
            if not fragment_id:
                cells.append(hte.Cell())
                continue
            is_double = bool(command.get("gm_fragment_double"))
            icon = hte.render_gm_fragment(fragment_id)
            quantity = "<span>x2</span>" if is_double else ""
            cells.append(
                hte.Cell(
                    f'<div class="gm-facility-fragment" style="display:flex;align-items:center;justify-content:center">{icon}{quantity}</div>',
                    bold=is_double,
                    color=self.settings.double_color.value if is_double else None,
                )
            )
        return cells


GrandLiveTotalTokensSettings = _make_highlight_max_settings("GrandLiveTotalTokensSettings", "Grand Live tokens")


class GrandLiveTotalTokensRow(_HighlightMaxRow):
    scenario_id = 3
    long_name = "Grand Live tokens total"
    short_name = "Token Gain"
    description = "[Scenario-specific] Shows the total Grand Live tokens on each facility. Hidden in other scenarios."
    settings_cls = GrandLiveTotalTokensSettings

    def _extract_value(self, command_key, command):
        return sum(command["gl_tokens"].values())


class GrandLiveTokensDistributionRow(hte.Row):
    modern_column_width = 64
    long_name = "Grand Live tokens gained distribution"
    short_name = "Token Gain <br>Distribution"
    description = "[Scenario-specific] Shows the distribution of Grand Live tokens on each facility. Hidden in other scenarios."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 3:
            return []

        token_imgs = util.get_gl_token_dict()
        cells = [hte.Cell(self.short_name, title=self.description)]
        for command in game_state.values():
            parts = [
                f'<div style="display: flex; flex-direction: column; align-items: center; justify-content: center;">'
                f'<img src="{token_imgs[token_type]}" height="24" width="24" /><div>{value}</div></div>'
                for token_type, value in command["gl_tokens"].items()
                if value > 0
            ]
            cells.append(
                hte.Cell(
                    f'<div style="display: flex; align-items: center; justify-content: center; gap: 0.2rem;">{"".join(parts)}</div>'
                )
            )
        return cells


class RainbowCountRow(hte.Row):
    long_name = "Rainbow count"
    short_name = "Rainbows"
    description = "Shows the total number of rainbows on each facility."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        cells.extend(hte.Cell(command["rainbow_count"]) for command in game_state.values())
        return cells


PartnerCountSettings = _make_highlight_max_settings("PartnerCountSettings", "training partners")


class PartnerCountRow(_HighlightMaxRow):
    long_name = "Training partner count"
    short_name = "Partners"
    description = "Shows the total number of training partners on each facility. This includes partners that don't give extra stats when training together."
    settings_cls = PartnerCountSettings

    def _extract_value(self, command_key, command):
        return command["partner_count"]


UsefulPartnerCountSettings = _make_highlight_max_settings("UsefulPartnerCountSettings", "useful training partners")


class UsefulPartnerCountRow(_HighlightMaxRow):
    long_name = "Useful training partner count"
    short_name = "Useful<br>Partners"
    description = "Shows the number of useful training partners on each facility. Useful partners are any that give extra stats when training together."
    settings_cls = UsefulPartnerCountSettings

    def _extract_value(self, command_key, command):
        return command["useful_partner_count"]


HintCountSettings = _make_highlight_max_settings("HintCountSettings", "skill hints available")


class HintCountRow(_HighlightMaxRow):
    long_name = "Skill hint count"
    short_name = "Skill Hints"
    description = "Shows the total number of skill hints available at each facility."
    settings_cls = HintCountSettings

    def _extract_value(self, command_key, command):
        return command["num_hints"]


_UNITY_BURST_EXTRA_SETTINGS = {
    "highlight_burst_color": se.Setting(
        "Highlight burst color",
        "The color to use to highlight facilities with a Spirit Burst Unity Training partner(s).",
        "#1777E0",
        se.SettingType.COLOR,
    ),
    "highlight_max_burst_color": se.Setting(
        "Highlight max burst color",
        "The color to use to highlight the facility with the most Spirit Burst Unity Training partner(s).",
        "#0070FF",
        se.SettingType.COLOR,
    ),
    "highlight_extreme_burst_color": se.Setting(
        "Highlight extreme burst color",
        "The color to use to highlight facilities with an Extreme Spirit Burst Unity Training partner(s).",
        "#A020F0",
        se.SettingType.COLOR,
    ),
}

UnityTrainingCountSettings = _make_highlight_max_settings(
    "UnityTrainingCountSettings",
    "Unity Training partners",
    extra_settings=_UNITY_BURST_EXTRA_SETTINGS,
)
UsefulUnityTrainingCountSettings = _make_highlight_max_settings(
    "UsefulUnityTrainingCountSettings",
    "useful Unity Training partners",
    extra_settings=_UNITY_BURST_EXTRA_SETTINGS,
)
UnityScoreSettings = _make_highlight_max_settings("UnityScoreSettings", "Unity Score")


class _UnityPartnerCountRow(hte.Row):
    count_key = None
    settings_cls = None

    def __init__(self):
        super().__init__()
        self.settings = self.settings_cls()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 2:
            return []

        cells = [hte.Cell(self.short_name, title=self.description)]
        highest_unity = max(command[self.count_key] for command in game_state.values())
        highest_burst = max(command["spirit_burst_partner_count"] for command in game_state.values())
        highlight_max = self.settings.highlight_max.value

        for command in game_state.values():
            bold = False
            color = None
            count = command[self.count_key]
            burst_count = command["spirit_burst_partner_count"]

            if highlight_max and highest_unity > 0 and count == highest_unity:
                bold, color = True, self.settings.highlight_max_color.value
            if burst_count > 0:
                bold, color = True, self.settings.highlight_burst_color.value
            if highlight_max and highest_burst > 0 and burst_count == highest_burst:
                bold, color = True, self.settings.highlight_max_burst_color.value
            if command.get("extreme_spirit_burst_partner_count", 0) > 0:
                bold, color = True, self.settings.highlight_extreme_burst_color.value
            cells.append(hte.Cell(count, bold=bold, color=color))

        return cells


class UnityTrainingCountRow(_UnityPartnerCountRow):
    long_name = "Unity Training partner count"
    short_name = "Unity"
    description = "[Scenario-specific] Shows the number of Unity Training partners on each facility."
    count_key = "unity_partner_count"
    settings_cls = UnityTrainingCountSettings


class UsefulUnityTrainingCountRow(_UnityPartnerCountRow):
    long_name = "Useful Unity Training partner count"
    short_name = "Useful Unity"
    description = "[Scenario-specific] Shows the number of useful Unity Training partners on each facility. Useful Unity Training partners are any that haven't already had a Spirit Burst."
    count_key = "useful_unity_partner_count"
    settings_cls = UsefulUnityTrainingCountSettings


class UnityScoreRow(_HighlightMaxRow):
    scenario_id = 2
    long_name = "Unity Score"
    short_name = "Unity Score"
    description = "[Scenario-specific] Shows calculated Unity training score on each facility."
    settings_cls = UnityScoreSettings

    def _extract_value(self, command_key, command):
        current_turn = command["turn"]
        wiz_count = 1 if command_key == "wiz" else 0
        base = (
            2.0 * command["useful_unity_partner_count"]
            + command["riko_count"]
            + command["unity_near_explode_partner_count"]
        )
        if current_turn < 36:
            score = base + command["useful_bond"] / 7.0 + wiz_count + command["rainbow_count"] + 8.0 * command["spirit_burst_partner_count"]
        elif current_turn < 48:
            score = base + 2.0 * command["useful_bond"] / 7.0 + wiz_count + command["rainbow_count"] + 8.0 * command["spirit_burst_partner_count"]
        elif current_turn < 60:
            score = base + 2.0 * command["useful_bond"] / 7.0 + 2.0 * command["rainbow_count"] + 2.0 * command["spirit_burst_partner_count"]
        else:
            score = base + 2.0 * command["useful_bond"] / 7.0 + 2.0 * command["rainbow_count"] + command["spirit_burst_partner_count"]
        return round(score, 2)


LArcStarGaugeGainSettings = _make_highlight_max_settings("LArcStarGaugeGainSettings", "star gauge gain")


class LArcStarGaugeGainRow(_HighlightMaxRow):
    scenario_id = 6
    long_name = "L'Arc star gauge gain"
    short_name = "Star Gauge"
    description = "[Scenario-specific] Shows the total L'Arc star gauge gain per facility. Hidden in other scenarios."
    settings_cls = LArcStarGaugeGainSettings

    def _extract_value(self, command_key, command):
        return command["arc_gauge_gain"]


LArcAptitudePointsSettings = _make_highlight_max_settings("LArcAptitudePointsSettings", "aptitude points gained")


class LArcAptitudePointsRow(_HighlightMaxRow):
    scenario_id = 6
    long_name = "L'Arc aptitude points gained"
    short_name = "Aptitude<br>Points"
    description = "[Scenario-specific] Shows the total L'Arc aptitude points gained per facility. Hidden in other scenarios."
    settings_cls = LArcAptitudePointsSettings

    def _extract_value(self, command_key, command):
        return command["arc_aptitude_gain"]


UAFSportPointGainSettings = _make_highlight_max_settings("UAFSportPointGainSettings", "sport points gained")


class UAFSportPointGainRow(hte.Row):
    long_name = "UAF Sports point gain"
    short_name = "Sport Gain"
    description = "[Scenario-specific] Displays the points that each genre will gain."

    def __init__(self):
        super().__init__()
        self.settings = UAFSportPointGainSettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 7:
            return []

        uaf_sport_gain = first.get("uaf_sport_gain") or {}
        if not uaf_sport_gain:
            return []

        cells = [hte.Cell(self.short_name, title=self.description)]
        uaf_sport_gains = {}
        for command_id, gain in uaf_sport_gain.items():
            group = (command_id // 100) % 10
            uaf_sport_gains[group] = uaf_sport_gains.get(group, 0) + gain

        max_gain = max(uaf_sport_gains.values())
        max_gain_groups = {group for group, gain in uaf_sport_gains.items() if gain == max_gain}

        for command_id, gain in uaf_sport_gain.items():
            group = (command_id // 100) % 10
            bg = constants.UAF_COLOR_DICT[str(command_id)[1]]
            if self.settings.highlight_max.value and group in max_gain_groups and uaf_sport_gains[group] > 0:
                cells.append(hte.Cell(gain, bold=True, color=self.settings.highlight_max_color.value, background=bg))
            else:
                cells.append(hte.Cell(gain, background=bg))
        return cells


class EnergyRatioSettings(se.NewSettings):
    _settings = {
        "comparison_choice": se.Setting(
            "Comparison",
            "Value to calculate the Ratio for.",
            0,
            se.SettingType.COMBOBOX,
            choices=["Stats Gained", "Useful Bond", "Total Bond", "Gained Skillpt"],
        ),
        "highlight_max": se.Setting(
            "Highlight max",
            "Highlights the facility with the highest Ratio.",
            True,
            se.SettingType.BOOL,
        ),
        "highlight_max_color": se.Setting(
            "Highlight max color",
            "The color to use to highlight the facility with the highest Ratio.",
            "#90EE90",
            se.SettingType.COLOR,
        ),
    }


class EnergyRatio(hte.Row):
    long_name = "Energy to Stat Ratio"
    short_name = "Energy Ratio"
    description = "Displays the ratio of Energy Spend compared to a specific stat."

    def __init__(self):
        super().__init__()
        self.settings = EnergyRatioSettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        cells = [hte.Cell(self.short_name, title=self.description)]
        choice = self.settings.comparison_choice.value

        max_gain = 0.0
        ratio_list = []
        for command in game_state.values():
            energy = command["gained_energy"]
            if energy >= 0:
                ratio_list.append(None)
                continue

            if choice == 0:
                chosen = sum(command["gained_stats"].values())
            elif choice == 1:
                chosen = command["useful_bond"]
            elif choice == 2:
                chosen = command["total_bond"]
            elif choice == 3:
                chosen = command["gained_skillpt"]
            else:
                chosen = sum(command["gained_stats"].values())

            current_ratio = round(chosen / abs(energy), 2)
            ratio_list.append(current_ratio)
            if current_ratio > max_gain:
                max_gain = current_ratio

        highlight_max = self.settings.highlight_max.value and max_gain > 0
        highlight_color = self.settings.highlight_max_color.value
        for ratio in ratio_list:
            display_text = "" if ratio is None else ratio
            if highlight_max and ratio == max_gain:
                cells.append(hte.Cell(display_text, bold=True, color=highlight_color))
            else:
                cells.append(hte.Cell(display_text))
        return cells


GFFVegetablesSettings = _make_highlight_max_settings("GFFVegetablesSettings", "vegetables planted")
DYISettings = _make_highlight_max_settings("DYISettings", "point gain", verb="with the greatest")
OnsenSettings = _make_highlight_max_settings("OnsenSettings", "point gain", verb="with the greatest")
DreamPointsSettings = _make_highlight_max_settings(
    "DreamPointsSettings",
    "DP gain",
    verb="with the greatest",
    extra_settings={
        "hide_row_if_no_gain": se.Setting(
            "Hide row if no DP gain",
            "Hide this row if no DP can be gained from any training facilities.",
            False,
            se.SettingType.BOOL,
        ),
    },
)
RMUTotalResearchLevelSettings = _make_highlight_max_settings(
    "RMUTotalResearchLevelSettings",
    "research level gain",
    verb="with the highest",
)


class GFFVegetablesRow(_HighlightMaxRow):
    scenario_id = 8
    long_name = "GFF Vegetable Gain"
    short_name = "Veggies"
    description = "[Scenario-specific] Displays the number of vegetables planted for each training facility."
    settings_cls = GFFVegetablesSettings

    def _extract_value(self, command_key, command):
        return sum(item["harvest_num"] for item in command.get("material_harvest_info_array", ()))


class GFFVegetablesDistributionRow(hte.Row):
    modern_column_width = 52
    long_name = "GFF Vegetables Distribution"
    short_name = "Veggies <br>Distribution"
    description = "[Scenario-specific] Displays the distribution of vegetables planted for each training facility."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 8:
            return []

        veg_imgs = util.get_gff_veg_image_dict()
        cells = [hte.Cell(self.short_name, title=self.description)]
        for command in game_state.values():
            parts = [
                f'<div style="display: flex; align-items: center; justify-content: center; gap: 0.2rem;">'
                f'<img src="{veg_imgs[veg_data["img"]]}" height="16" width="16" style="height:16px;width:auto;" />'
                f'{veg_data["harvest_num"]}</div>'
                for veg_data in command.get("material_harvest_info_array", ())
                if veg_data["harvest_num"] > 0
            ]
            cells.append(hte.Cell("".join(parts)))
        return cells


class RMUTotalResearchLevelRow(_HighlightMaxRow):
    scenario_id = 9
    long_name = "Run! Mecha Umamusume research level total"
    short_name = "Research Gain"
    description = "[Scenario-specific] Shows the total research level gained on each facility. Hidden in other scenarios."
    settings_cls = RMUTotalResearchLevelSettings

    def _extract_value(self, command_key, command):
        return sum(data["value"] for data in command["point_up_info_array"])


class RMUResearchDistributionRow(hte.Row):
    modern_column_width = 64
    long_name = "Run! Mecha Umamusume research level distribution"
    short_name = "Research Lvl <br>Distribution"
    description = "[Scenario-specific] Shows the distribution of research level gained on each facility. Hidden in other scenarios."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 9:
            return []

        rmu_imgs = util.get_rmu_image_dict()
        cells = [hte.Cell(self.short_name, title=self.description)]
        for command in game_state.values():
            research_list = sorted(
                command["point_up_info_array"],
                key=lambda x: constants.RMU_KEY_TO_ORDER[x["status_type"]],
            )
            parts = [
                f'<div style="display: flex; flex-direction: column; align-items: center; justify-content: center;">'
                f'<img src="{rmu_imgs[str(item["status_type"])]}" height="29" width="24" style="margin-bottom: -2px" />'
                f'<div>{item["value"]}</div></div>'
                for item in research_list
                if item["value"] > 0
            ]
            cells.append(
                hte.Cell(
                    f'<div style="display: flex; align-items: center; justify-content: center; gap: 0.2rem;">{"".join(parts)}</div>'
                )
            )
        return cells


class DYIPointsDistributionRow(_HighlightMaxRow):
    scenario_id = 11
    long_name = "Design Your Island points distribution"
    short_name = "Points <br>Distribution"
    description = "[Scenario-specific] Shows the distribution of points gained on each facility. Hidden in other scenarios."
    settings_cls = DYISettings

    def _extract_value(self, command_key, command):
        return command.get("pioneer_point_gain_info_array", 0)


class OnsenPointsDistributionRow(_HighlightMaxRow):
    scenario_id = 12
    long_name = "Yukoma Hot Springs points distribution"
    short_name = "Points <br>Distribution"
    description = "[Scenario-specific] Shows the distribution of points gained on each facility. Hidden in other scenarios."
    settings_cls = OnsenSettings

    def _extract_value(self, command_key, command):
        return command.get("onsen_points_gain", 0)


class DreamPointsRow(hte.Row):
    long_name = "Beyond Dreams DP gain"
    short_name = "DP Gain"
    description = "[Scenario-specific] Displays the number of Dream Points gained for each training facility."

    def __init__(self):
        super().__init__()
        self.settings = DreamPointsSettings()

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 13 or first["turn"] > 60:
            return []

        dp_per_member = 2 if first["has_ssr_casino_drive"] else 1
        dp_sums = [
            sum(dp_per_member for member in command["team_member_info_array"] if member["gain_exp"] == 0)
            for command in game_state.values()
        ]
        max_points = max(dp_sums)
        if max_points == 0 and self.settings.hide_row_if_no_gain.value:
            return []

        highlight_max = self.settings.highlight_max.value and max_points > 0
        highlight_color = self.settings.highlight_max_color.value
        cells = [hte.Cell(self.short_name, title=self.description)]
        for points in dp_sums:
            if highlight_max and points == max_points:
                cells.append(hte.Cell(f"{points}", bold=True, color=highlight_color))
            else:
                cells.append(hte.Cell(f"{points}"))
        return cells


def generate_div(member):
    chara_id = member["chara_id"]
    gain_xp = member["gain_exp"]
    chara_img = util.get_helper_artwork_url(f"portraits/{chara_id}.webp")
    gain_img = util.get_dreams_image_dict()[str(gain_xp)]
    chara_tag = f'<img src="{chara_img}" height="36" width="36" style="margin-bottom:-2px">' if chara_img else ""
    return (
        '<div style="display: flex; flex-direction: column; align-items: center; justify-content: center;">'
        '<div style="display:flex;flex-direction:column;align-items:center;justify-content:center">'
        f"{chara_tag}"
        f'<img src="{gain_img}" height="19" width="19" style="position: relative; top: -12px; right: -12px; margin-bottom: -10px" />'
        "</div></div>"
    )


class DreamsPartnersRow(hte.Row):
    modern_column_width = 72
    long_name = "Beyond Dreams team member Dream Gauge gain"
    short_name = "Dream Gauge"
    description = "[Scenario-specific] Shows the Dream Gauge gain for each team member. Hidden in other scenarios."

    def _generate_cells(self, game_state) -> list[hte.Cell]:
        first = _first_facility(game_state)
        if not first or first["scenario_id"] != 13:
            return []

        cells = [hte.Cell(self.short_name, title=self.description)]
        for command in game_state.values():
            members = command["team_member_info_array"]
            divs = [generate_div(member) for member in members]
            if len(divs) == 3:
                inner = (
                    f'<div>{divs[0]}'
                    f'<div style="display: flex; position: relative; top: -16px; margin-bottom:-16px; z-index:-1;">'
                    f"{divs[1]}{divs[2]}</div></div>"
                )
            else:
                inner = "".join(divs)
            cells.append(
                hte.Cell(
                    f'<div style="display: flex; align-items: center; justify-content: center; gap: 0.2rem;">{inner}</div>'
                )
            )
        return cells


_BASE_ROW_TYPES = [
    ("CURRENT_STATS", CurrentStatsRow),
    ("GAINED_STATS", GainedStatsRow),
    ("GAINED_STATS_DISTR", GainedStatsDistributionRow),
    ("GAINED_ENERGY", GainedEnergyRow),
    ("USEFUL_BOND", UsefulBondRow),
    ("TOTAL_BOND", TotalBondRow),
    ("GAINED_SKILLPT", GainedSkillptRow),
    ("FAIL_PERCENTAGE", FailPercentageRow),
    ("LEVEL", LevelRow),
    ("PARTNER_COUNT", PartnerCountRow),
    ("USEFUL_PARTNER_COUNT", UsefulPartnerCountRow),
    ("SKILL_HINT_COUNT", HintCountRow),
    ("RAINBOW_COUNT", RainbowCountRow),
    ("AOHARU_USEFUL_UNITY_PARTNER_COUNT", UsefulUnityTrainingCountRow),
    ("AOHARU_UNITY_PARTNER_COUNT", UnityTrainingCountRow),
    ("AOHARU_UNITY_SCORE", UnityScoreRow),
    ("GL_TOKENS", GrandLiveTokensDistributionRow),
    ("GL_TOKENS_TOTAL", GrandLiveTotalTokensRow),
    ("GM_FRAGMENTS", GrandMastersFragmentsRow),
    ("LARC_STAR_GAUGE_GAIN", LArcStarGaugeGainRow),
    ("LARC_APTITUDE_POINTS", LArcAptitudePointsRow),
    ("UAF_SPORT_POINT_GAIN", UAFSportPointGainRow),
    ("ENERGY_RATIO", EnergyRatio),
    ("GFF_VEGETABLES", GFFVegetablesRow),
    ("GFF_VEGETABLES_DIST", GFFVegetablesDistributionRow),
    ("RMU_RESEARCH", RMUTotalResearchLevelRow),
    ("RMU_RESEARCH_DIST", RMUResearchDistributionRow),
    ("DYI_POINTS_DIST", DYIPointsDistributionRow),
    ("ONSEN_POINTS_DIST", OnsenPointsDistributionRow),
    ("DREAM_PARTNERS", DreamsPartnersRow),
    ("DP_GAIN", DreamPointsRow),
]

_EXTRA_ROW_SPECS = tuple(runtime_extensions.get_extra_row_types())
RowTypes = Enum(
    "RowTypes",
    _BASE_ROW_TYPES + [(name, row_cls) for name, row_cls, _include in _EXTRA_ROW_SPECS],
)


class DefaultPreset(hte.Preset):
    name = "Default"
    rows = [
        RowTypes.GL_TOKENS,
        RowTypes.GM_FRAGMENTS,
        RowTypes.LARC_APTITUDE_POINTS,
        RowTypes.LARC_STAR_GAUGE_GAIN,
        RowTypes.UAF_SPORT_POINT_GAIN,
        RowTypes.GFF_VEGETABLES,
        RowTypes.RMU_RESEARCH,
        RowTypes.DYI_POINTS_DIST,
        RowTypes.ONSEN_POINTS_DIST,
        RowTypes.DREAM_PARTNERS,
        RowTypes.DP_GAIN,
        RowTypes.CURRENT_STATS,
        RowTypes.GAINED_STATS,
        RowTypes.USEFUL_BOND,
        RowTypes.GAINED_SKILLPT,
        RowTypes.GAINED_ENERGY,
        RowTypes.FAIL_PERCENTAGE,
        *(RowTypes[name] for name, _row_cls, include_in_default in _EXTRA_ROW_SPECS if include_in_default),
    ]
