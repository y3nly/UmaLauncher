import enum
import html as html_lib
import json
import re
import traceback

from loguru import logger
import constants
import grand_masters
import gui
import helper_table_renderers as renderers
import settings_elements as se
import util

TABLE_HEADERS = {
    "fac": "Facility",
    "speed": "Speed",
    "stamina": "Stamina",
    "power": "Power",
    "guts": "Guts",
    "wiz": "Wisdom",
    "ss_match": "SS Match",
    "ticket": "Ticket",
    "pr_activities": "PR Activities",
}

MODERN_FACILITY_ICON_FILES = {
    "speed": "speed.png",
    "stamina": "stamina.png",
    "power": "power.png",
    "guts": "guts.png",
    "wiz": "wisdom.png",
}
MODERN_UNITY_CHARGE_FILES = {
    1: "unity_charge_1.png",
    2: "unity_charge_2.png",
    3: "unity_charge_3.png",
    4: "unity_charge_4.png",
}
MODERN_MOOD_ICON_FILES = {
    "Awful": "mood_0.png",
    "Bad": "mood_1.png",
    "Normal": "mood_2.png",
    "Good": "mood_3.png",
    "Great": "mood_4.png",
}
TRAINING_HELPER_ASSET_URL = "/training-helper/assets"
LEGACY_CELL_STYLE = "text-overflow: clip;white-space: nowrap;overflow: hidden;"
_RICH_HTML_RE = re.compile(r"<(?:br|div|img|span)\b", re.IGNORECASE)
_MULTILINE_HTML_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_MODERN_MOTIVATION_LABELS = {
    "Very Low": "Awful",
    "Low": "Bad",
    "High": "Good",
    "Very High": "Great",
}


def get_bond_color(bond_value):
    color = ""
    for cutoff, candidate in constants.BOND_COLOR_DICT.items():
        if bond_value < cutoff:
            break
        color = candidate
    return color


def render_gm_fragment(fragment_id, kind="fragment", tooltip_prefix=""):
    name = grand_masters.fragment_label(fragment_id, kind)
    label = html_lib.escape(name, quote=True)
    tooltip = html_lib.escape(tooltip_prefix + name, quote=True)
    icon = util.get_gm_fragment_dict().get(fragment_id)
    if icon:
        return f'<img src="{icon}" alt="{label}" title="{tooltip}" width="28" height="30">'
    fallback = "?" if fragment_id else "–"
    return f'<span role="img" aria-label="{label}" title="{tooltip}">{fallback}</span>'


def render_modern_hint_marker():
    """Render GameTora's in-game hint badge attached to its source portrait."""
    size = 20
    source = f"{TRAINING_HELPER_ASSET_URL}/hint.png"
    return (
        f'<span class="hint-marker" aria-label="Hint available" title="Hint available" '
        f'style="position:absolute;right:-3px;top:-3px;width:{size}px;height:{size}px;'
        'filter:drop-shadow(0 1px 2px rgba(0,0,0,.55));z-index:10;pointer-events:none;">'
        f'<img src="{source}" alt="" width="{size}" height="{size}"></span>'
    )


def render_modern_scenario_marker(status):
    """Render only the active blue/purple Unity Cup burst badge."""
    marker_assets = {
        "spirit_burst": ("Spirit Burst", "spirit_burst.png"),
        "extreme_burst": ("Extreme Spirit Burst", "extreme_spirit_burst.png"),
    }
    marker = marker_assets.get(status)
    if not marker:
        return ""
    label, filename = marker
    source = f"{TRAINING_HELPER_ASSET_URL}/{filename}"
    css_status = status.replace("_", "-")
    escaped_label = html_lib.escape(label, quote=True)
    return (
        f'<span class="scenario-marker scenario-marker-{css_status}" '
        f'aria-label="{escaped_label}" title="{escaped_label}">'
        f'<img src="{source}" alt="" width="14" height="15"></span>'
    )


def render_modern_unity_charge(value):
    """Render the game's Unity Cup soul bubble at its current fill stage."""
    try:
        value = max(0, min(4, int(value)))
    except (TypeError, ValueError):
        return ""

    base = f"{TRAINING_HELPER_ASSET_URL}/unity_charge_base.png"
    label = html_lib.escape(f"Spirit gauge {value} of 4", quote=True)
    layers = [
        f'<img class="unity-charge-base" src="{html_lib.escape(base, quote=True)}" alt="">'
    ]
    fill_filename = MODERN_UNITY_CHARGE_FILES.get(value)
    if fill_filename:
        fill = f"{TRAINING_HELPER_ASSET_URL}/{fill_filename}"
        frame = f"{TRAINING_HELPER_ASSET_URL}/unity_charge_frame.png"
        layers.append(
            f'<img class="unity-charge-fill unity-charge-fill-{value}" '
            f'src="{fill}" alt="">'
        )
        layers.append(
            f'<img class="unity-charge-frame" src="{frame}" alt="">'
        )
    return (
        f'<span class="unity-charge unity-charge-{value}" role="img" '
        f'aria-label="{label}" title="{label}">{"".join(layers)}</span>'
    )


def render_modern_mood(motivation):
    """Render the matching in-game Global mood badge with a text fallback."""
    label = str(motivation or "Unknown")
    escaped_label = html_lib.escape(label)
    filename = MODERN_MOOD_ICON_FILES.get(label)
    source = f"{TRAINING_HELPER_ASSET_URL}/{filename}" if filename else ""
    if not source:
        return f'<strong class="modern-mood-fallback">{escaped_label}</strong>'
    source = html_lib.escape(source, quote=True)
    accessible_label = html_lib.escape(f"Mood: {label}", quote=True)
    return (
        f'<img class="modern-mood-icon" src="{source}" '
        f'alt="{accessible_label}" title="{accessible_label}">'
    )


def render_modern_bond_indicator(value, display_type):
    """Render the configured Off/Number/Bar/Both bond representation."""
    if display_type not in (1, 2, 3):
        return ""

    try:
        value = max(0, min(100, int(value)))
    except (TypeError, ValueError):
        return ""

    color = get_bond_color(value)
    number = f'<span class="bond-number" style="color:{color};">{value}</span>'
    if display_type == 1:
        return (
            '<span class="bond-indicator bond-indicator-number">'
            f"{number}</span>"
        )

    segments = "".join(
        f'<i class="bond-bar-segment" style="left:{cutoff}%"></i>'
        for cutoff in (20, 40, 60, 80)
    )
    overlay = (
        f'<span class="bond-number bond-number-overlay" aria-hidden="true">'
        f"{value}</span>"
        if display_type == 3
        else ""
    )
    bar = (
        '<span class="bond-bar" '
        f'role="meter" aria-label="Bond {value}" aria-valuemin="0" '
        f'aria-valuemax="100" aria-valuenow="{value}" '
        f'style="--bond-value:{value}%;--bond-color:{color};">'
        '<span class="bond-bar-fill" aria-hidden="true"></span>'
        f"{segments}</span>"
    )
    mode = "both" if display_type == 3 else "bar"
    return (
        f'<span class="bond-indicator bond-indicator-{mode}">'
        f"{bar}{overlay}</span>"
    )


class Colors(enum.Enum):
    """Defines the colors used in the helper table."""

    ALERT = "red"
    WARNING = "orange"
    GOOD = "lightgreen"
    GREAT = "aqua"


class Cell:
    def __init__(self, value="", bold=False, color=None, background=None, percent=False, title="", style=LEGACY_CELL_STYLE):
        self.value = value
        self.bold = bold
        self.color = color
        self.percent = percent
        self.background = background
        self.style = style
        self.title = title

    def to_td(self):
        style = self.style or ""
        if self.bold:
            style += "font-weight:bold;"
        if self.color:
            style += f"color:{self.color};"
        if self.background:
            style += f"background:{self.background};"
        style_attr = f' style="{html_lib.escape(style, quote=True)}"' if style else ""

        title_attr = ""
        if self.title:
            escaped_title = html_lib.escape(str(self.title).replace("\n", ""), quote=True)
            title_attr = f' title="{escaped_title}"'
        return f"<td{style_attr}{title_attr}>{self.value}{'%' if self.percent else ''}</td>"


class Row:
    """Defines a row in the helper table."""

    long_name = None
    short_name = None
    description = None
    settings = None
    cells = None

    dialog = None
    style = None
    modern_column_width = 44

    def __init__(self):
        self.dialog = None
        self.style = None
        self.disabled = False

    def _generate_cells(self, command_info) -> list[Cell]:
        """Returns a list of cells for this row."""
        cells = [Cell(self.short_name)]
        for _ in command_info:
            cells.append(Cell())
        return cells

    def get_cells(self, command_info) -> list[Cell]:
        """Returns the value of the row at the given column index."""
        return self._generate_cells(command_info)

    def get_modern_column_width(self):
        """Return the stable facility-column width needed by this row."""
        return self.modern_column_width

    def display_settings_dialog(self, parent):
        """Displays the settings dialog for this row."""
        settings_var = [self.settings]
        self.dialog = gui.UmaPresetSettingsDialog(parent, settings_var, window_title="Change row options")
        self.dialog.exec()
        self.dialog = None
        self.settings = settings_var[0]

    def to_tr(self, command_info):
        cells = self.get_cells(command_info)
        if not cells:
            return ""
        td = "".join(cell.to_td() for cell in cells)
        return f"<tr{self.get_style()}>{td}</tr>"

    def get_style(self):
        if self.style:
            return f' style="{self.style}"'
        return ""

    def to_dict(self, row_types):
        return {
            "type": row_types(type(self)).name,
            "settings": self.settings.to_dict() if self.settings else {},
        }


class PresetSettings(se.NewSettings):
    _settings = {
        "progress_bar": se.Setting(
            "Show progress bar",
            "Displays the training run progress.",
            False,
            se.SettingType.BOOL,
        ),
        "energy_enabled": se.Setting(
            "Show energy",
            "Displays energy in the event helper.",
            True,
            se.SettingType.BOOL,
        ),
        "support_bonds": se.Setting(
            "Show support bonds",
            "Choose how to display support bonds.",
            3,
            se.SettingType.COMBOBOX,
            choices=["Off", "Number", "Bar", "Both"],
        ),
        "hide_support_bonds": se.Setting(
            "Auto-hide maxed supports",
            "When support bonds are enabled, automatically hide characters when they reach 100.",
            False,
            se.SettingType.BOOL,
        ),
        "displayed_value": se.Setting(
            "Displayed value(s) for stats",
            "Which value(s) to display for stats rows.",
            0,
            se.SettingType.COMBOBOX,
            choices=["Raw gained stats", "Overcap-compensated gained stats", "Both"],
        ),
        "skillpt_enabled": se.Setting(
            "Show skill points",
            "Displays skill points in the event helper.",
            False,
            se.SettingType.BOOL,
        ),
        "fans_enabled": se.Setting(
            "Show fans",
            "Displays fans in the event helper.",
            False,
            se.SettingType.BOOL,
        ),
        "schedule_enabled": se.Setting(
            "Show schedule countdown",
            "Displays the amount of turns until your next scheduled race. (If there is one.)",
            True,
            se.SettingType.BOOL,
        ),
        "scenario_specific_enabled": se.Setting(
            "Show scenario specific elements",
            "Show scenario specific elements in the event helper.",
            True,
            se.SettingType.BOOL,
        ),
    }


class Preset:
    name = None
    rows = None
    initialized_rows: list[Row] = None
    row_types = None

    def __init__(self, row_types):
        self.settings = PresetSettings()
        self.row_types = row_types
        if self.rows:
            self.initialized_rows = [row.value() for row in self.rows]
        else:
            self.initialized_rows = []

    @property
    def gl_token_dict(self):
        return util.get_gl_token_dict()

    def __iter__(self):
        return iter(self.initialized_rows)

    def __gt__(self, other):
        if not isinstance(other, Preset):
            return NotImplemented
        return self.name > other.name

    def __lt__(self, other):
        if not isinstance(other, Preset):
            return NotImplemented
        return self.name < other.name

    def __eq__(self, other):
        if not isinstance(other, Preset):
            return NotImplemented
        return self.name == other.name

    def display_settings_dialog(self, parent):
        settings_var = [self.settings]
        self.dialog = gui.UmaPresetSettingsDialog(parent, settings_var, window_title="Toggle elements")
        self.dialog.exec()
        self.dialog = None
        self.settings = settings_var[0]

    def generate_overlay(self, main_info, command_info):
        html_elements = []

        if self.settings.progress_bar.value:
            html_elements.append(self.generate_progress_bar(main_info))
        if self.settings.energy_enabled.value:
            html_elements.append(self.generate_energy(main_info))
        if self.settings.skillpt_enabled.value:
            html_elements.append(self.generate_skillpt(main_info))
        if self.settings.fans_enabled.value:
            html_elements.append(self.generate_fans(main_info))

        html_elements.append(self.generate_unique_skill_warning(main_info))

        if self.settings.schedule_enabled.value:
            html_elements.append(self.generate_schedule(main_info))
        if self.settings.support_bonds.value:
            html_elements.append(self.generate_bonds(main_info, display_type=self.settings.support_bonds.value))

        if self.settings.scenario_specific_enabled.value:
            html_elements.append(self.generate_gm_table(main_info))
            html_elements.append(self.generate_gl_table(main_info))
            html_elements.append(self.generate_arc(main_info))
            html_elements.append(self.generate_uaf(main_info))
            html_elements.append(self.generate_gff(main_info))

        html_elements.append(self.generate_table(command_info, main_info))

        if self.settings.scenario_specific_enabled.value:
            html_elements.append(self.generate_mant(main_info))

        return "".join(html_elements)

    def show_schedule_optimizer_button(self, main_info):
        return self.settings.scenario_specific_enabled.value and main_info["scenario_id"] == 4

    def generate_progress_bar(self, main_info):
        sections = constants.DEFAULT_TRAINING_SECTIONS
        if main_info["scenario_id"] == 6:
            sections = constants.DEFAULT_ARC_SECTIONS
        elif main_info["scenario_id"] == 13:
            sections = constants.DEFAULT_DREAMS_SECTIONS

        tot_turns = sections[-1][0] - 1
        turn_len = 100.0 / tot_turns
        start_dist = 0.0
        rects = []

        for i in range(len(sections)):
            if sections[i][2] == "END":
                break
            end_dist = (sections[i + 1][0] - 1) * turn_len
            rects.append(
                f'<rect x="{start_dist}" y="0" width="{end_dist - start_dist}" height="2" '
                f'fill="{sections[i][1]}" mask="url(#mask)"/>'
            )
            start_dist = end_dist

        dark_start = main_info["turn"] * turn_len
        dark_rect = (
            f'<rect x="{dark_start}" y="0" width="{100 - dark_start}" height="2" '
            'fill="rgba(0, 0, 0, 0.6)" mask="url(#mask)" />'
        )
        bar_svg = (
            '<svg width="100" height="2" viewBox="0 0 100 2" style="width: 100%; max-width: 700px; height: auto;">'
            '<mask id="mask" x="0" y="0" width="100" height="2">'
            '<rect x="0" y="0" width="100" height="2" fill="black" />'
            '<rect x="0" y="0" width="100" height="2" fill="white" rx="1" ry="1" />'
            f"</mask>{''.join(rects)}{dark_rect}</svg>"
        )
        return (
            '<div id="progress-bar-container" style="width: 100%; padding: 0 1rem; display:flex; '
            'align-items: center; justify-content: center; gap: 0.5rem;">'
            f'<p style="white-space: nowrap; margin: 0;">Progress: </p>{bar_svg}</div>'
        )

    def generate_energy(self, main_info):
        return f'<div id="energy"><b>Energy:</b> {main_info["energy"]}/{main_info["max_energy"]}</div>'

    def generate_skillpt(self, main_info):
        return f'<div id="skill-pt"><b>Skill Points:</b> {main_info["skillpt"]:,}</div>'

    def generate_fans(self, main_info):
        return f'<div id="fans"><b>Fans:</b> {main_info["fans"]:,}</div>'

    def generate_table(self, command_info, main_info):
        if not command_info:
            return ""

        headers = [f'<th style="{LEGACY_CELL_STYLE}">{TABLE_HEADERS["fac"]}</th>']
        if main_info["scenario_id"] == 7:
            sport_imgs = util.get_uaf_sport_image_dict()
            facility_ids = [
                cmd_id for cmd_id in main_info["all_commands"] if cmd_id in constants.COMMAND_ID_TO_KEY
            ][:5]
            for command_id in facility_ids:
                color_block_part = (
                    f'<div style="width: 100%;height: 100%;background-color: {constants.UAF_COLOR_DICT[str(command_id)[1]]};'
                    'position: absolute;top: 0;left: 0;z-index: -1"></div>'
                )
                img_part = (
                    f'<img src="{sport_imgs[str(command_id)]}" width="32" height="32" '
                    'style="display:inline-block; width: auto; height: 1.5rem; margin-top: 1px;"/>'
                )
                text_part = f"<br>{TABLE_HEADERS[constants.COMMAND_ID_TO_KEY[command_id]]}"
                headers.append(
                    f'<th style="position: relative; {LEGACY_CELL_STYLE} z-index: 0; font-size: 0.8rem; min-width:50px">'
                    f"{color_block_part}{img_part}{text_part}</th>"
                )
        else:
            headers.extend(
                f'<th style="{LEGACY_CELL_STYLE}">{TABLE_HEADERS[command]}</th>'
                for command in command_info
            )

        body_rows = []
        for row in self.initialized_rows:
            if not row.disabled:
                try:
                    body_rows.append(row.to_tr(command_info))
                except KeyError as e:
                    logger.error(f"Error generating table row: {e}\n{traceback.format_exc()}")

        return (
            f'<table id="training-table"><thead><tr>{"".join(headers)}</tr></thead>'
            f'<tbody>{"".join(body_rows)}</tbody></table>'
        )

    def generate_bonds(self, main_info, display_type):
        eval_dict = main_info["eval_dict"]
        ids = sorted(
            key
            for key, partner in eval_dict.items()
            if not (self.settings.hide_support_bonds.value and partner.starting_bond == 100)
            and (key < 100 or (key == 102 and main_info["scenario_id"] not in (6,)))
        )
        if not ids:
            return ""

        hint_partners = set(main_info["hint_partners"])
        hint_icon = (
            '<div style="position:absolute;right:0px;width:20px;height:20px;border-radius:50%;'
            'background:linear-gradient(135deg,#ff6b8f,#ff3b6f);color:#fff;font-weight:700;'
            'font-size:14px;line-height:20px;text-align:center;box-shadow:0 1px 3px rgba(0,0,0,.3);'
            'z-index:10;pointer-events:none;transform: rotate(20deg);">!</div>'
        )

        partners = []
        for partner_id in ids:
            partner = eval_dict[partner_id]
            bond_color = get_bond_color(partner.starting_bond)
            img = f'<img src="{partner.img}" width="56" height="56" style="display:inline-block;"/>'
            bond_parts = []
            if display_type in (2, 3):
                bond_parts.append(
                    '<div style="width: 100%;height: 0.75rem;position: relative;background-color: #4A494B;border-radius: 0.5rem;">'
                    '<div style="position: absolute;width:calc(100% - 4px);height:calc(100% - 4px);top:2px;left:50%;transform: translateX(-50%);">'
                    '<div style="position: absolute;width:100%;height:100%;background-color:#6E6B79;border-radius: 1rem;"></div>'
                    f'<div style="position: absolute;width:{partner.starting_bond}%;height:100%;background-color:{bond_color};"></div>'
                    '<div style="position: absolute;width:2px;height:100%;background-color:#4A494B;top:0px;left:20%;transform: translateX(-50%);"></div>'
                    '<div style="position: absolute;width:2px;height:100%;background-color:#4A494B;top:0px;left:40%;transform: translateX(-50%);"></div>'
                    '<div style="position: absolute;width:2px;height:100%;background-color:#4A494B;top:0px;left:60%;transform: translateX(-50%);"></div>'
                    '<div style="position: absolute;width:2px;height:100%;background-color:#4A494B;top:0px;left:80%;transform: translateX(-50%);"></div>'
                    '<div style="position: absolute;width:100%;height:100%;border: 2px solid #4A494B;box-sizing: content-box;left: -2px;top: -2px;border-radius: 1rem;"></div>'
                    "</div></div>"
                )
            if display_type in (1, 3):
                bond_parts.append(
                    f'<p style="margin:0;padding:0;color:{bond_color};font-weight:bold;">{partner.starting_bond}</p>'
                )
            partners.append(
                '<div style="position:relative;display:flex;flex-direction:column;align-items:center;gap:0.2rem;">'
                f"{img}{hint_icon if partner_id in hint_partners else ''}{''.join(bond_parts)}</div>"
            )

        return (
            '<div id="support-bonds" style="max-width: 100vw; display: flex; flex-direction: row; '
            f'flex-wrap: nowrap; overflow-x: auto; gap:0.3rem; scrollbar-width: none;">{"".join(partners)}</div>'
        )

    def _collect_modern_rows(self, facility_info):
        modern_column_width = Row.modern_column_width
        facility_count = len(facility_info)
        row_cells = []

        for row in self.initialized_rows:
            if row.disabled or type(row).__name__ == "CurrentStatsRow":
                continue
            try:
                cells = row.get_cells(facility_info)
            except Exception as exc:
                logger.error(f"Error generating modern helper row {type(row).__name__}: {exc}")
                continue
            if not cells:
                continue

            width_getter = getattr(row, "get_modern_column_width", None)
            width_hint = (
                width_getter()
                if callable(width_getter)
                else getattr(row, "modern_column_width", Row.modern_column_width)
            )
            if isinstance(width_hint, (int, float)) and not isinstance(width_hint, bool):
                modern_column_width = max(
                    modern_column_width,
                    max(Row.modern_column_width, min(120, int(width_hint))),
                )

            label = str(cells[0].value or row.short_name or "")
            values = list(cells[1:])
            if len(values) < facility_count:
                values.extend(Cell() for _ in range(facility_count - len(values)))
            row_cells.append((label, cells[0].title or row.description or "", values))

        return row_cells, modern_column_width

    def _render_modern_partner(self, partner, display_type, rainbow_glow_source):
        statuses = [
            label
            for key, label in (
                ("rainbow", "Rainbow"),
                ("unity", "Unity"),
                ("near_ready", "Near Ready"),
                ("spirit_burst", "Spirit Burst"),
                ("extreme_burst", "Extreme Burst"),
            )
            if partner.get(key)
        ]
        scenario_status = (
            "extreme_burst" if partner.get("extreme_burst")
            else "spirit_burst" if partner.get("spirit_burst")
            else None
        )

        raw_name = str(partner.get("name") or "Unknown")
        image = html_lib.escape(str(partner.get("img") or ""), quote=True)
        bond = partner.get("bond")
        hide_maxed_bond = (
            self.settings.hide_support_bonds.value
            and bond is not None
            and int(bond) >= 100
        )
        details = [raw_name]
        if partner.get("show_bond") and bond is not None and not hide_maxed_bond:
            details.append(f"Bond {int(bond)}")
        details.extend(statuses)
        accessible_details = html_lib.escape(", ".join(details), quote=True)

        rainbow_glow = (
            '<span class="rainbow-portrait-glow" aria-hidden="true">'
            f'<img class="rainbow-portrait-glow-outer" src="{rainbow_glow_source}" alt="">'
            f'<img class="rainbow-portrait-glow-inner" src="{rainbow_glow_source}" alt="">'
            "</span>"
            if partner.get("rainbow") and rainbow_glow_source
            else ""
        )
        has_hint = bool(partner.get("hint"))
        hint_html = render_modern_hint_marker() if has_hint else ""
        scenario_marker = render_modern_scenario_marker(scenario_status)
        unity_charge_html = render_modern_unity_charge(partner.get("unity_charge"))
        bond_html = (
            render_modern_bond_indicator(bond, display_type)
            if partner.get("show_bond") and not hide_maxed_bond
            else ""
        )
        bond_overlay_html = f'<span class="modern-partner-bond">{bond_html}</span>' if bond_html else ""

        if has_hint:
            hint_details = partner.get("hint_details") or {
                "title": raw_name,
                "message": "Hint details are unavailable.",
                "skills": [],
            }
            hint_details_attr = html_lib.escape(
                json.dumps(hint_details, ensure_ascii=False, separators=(",", ":")),
                quote=True,
            )
            opening_tag = (
                '<button type="button" class="modern-partner modern-hint-partner" '
                f'data-hint-details="{hint_details_attr}" '
                f'aria-label="{accessible_details}. Show possible skill hints" '
                f'title="{accessible_details}" aria-haspopup="dialog">'
            )
            closing_tag = "</button>"
        else:
            opening_tag = (
                '<div class="modern-partner" '
                f'aria-label="{accessible_details}" title="{accessible_details}">'
            )
            closing_tag = "</div>"

        return (
            f"{opening_tag}<span class=\"portrait-frame\">"
            f'{rainbow_glow}<img src="{image}" alt="" loading="lazy">{hint_html}{scenario_marker}'
            f"{unity_charge_html}{bond_overlay_html}</span>{closing_tag}"
        )

    def _render_modern_facilities_and_partners(self, main_info, facility_info):
        display_type = self.settings.support_bonds.value
        rainbow_glow_source = f"{TRAINING_HELPER_ASSET_URL}/rainbow_training_ring.png"
        rainbow_facility_glow_source = f"{TRAINING_HELPER_ASSET_URL}/rainbow_facility_glow.svg"
        current_stats = main_info.get("stats", {})

        facility_headers = []
        facility_partner_cells = []
        has_visible_partners = False

        for facility, info in facility_info.items():
            partners = info.get("partners", [])
            has_extreme = bool(info.get("extreme_spirit_burst_partner_count")) or any(
                partner.get("extreme_burst") for partner in partners
            )
            has_spirit = bool(info.get("spirit_burst_partner_count")) or any(
                partner.get("spirit_burst") for partner in partners
            )
            has_rainbow = any(partner.get("rainbow") for partner in partners)
            if has_extreme:
                state, state_description = "extreme", "Extreme Burst available"
            elif has_spirit:
                state, state_description = "spirit", "Spirit Burst available"
            elif has_rainbow:
                state, state_description = "rainbow", "Rainbow training available"
            else:
                state, state_description = "normal", "No special training state"

            state_classes = [f"state-{state}"]
            if has_rainbow and state != "rainbow":
                state_classes.append("state-rainbow")
            if facility == main_info.get("highlighted_facility"):
                state_classes.append("is-recommended")

            partner_html = [
                self._render_modern_partner(partner, display_type, rainbow_glow_source)
                for partner in partners
            ]
            has_visible_partners = has_visible_partners or bool(partner_html)

            facility_name = TABLE_HEADERS.get(facility, facility.title())
            facility_label = html_lib.escape(f"{facility_name} training. {state_description}.", quote=True)
            icon_filename = MODERN_FACILITY_ICON_FILES.get(facility)
            icon_html = (
                f'<img class="facility-icon" src="{TRAINING_HELPER_ASSET_URL}/{icon_filename}" alt="">'
                if icon_filename
                else f'<span class="modern-facility-name" aria-hidden="true">{html_lib.escape(facility_name)}</span>'
            )
            facility_rainbow_glow = (
                '<span class="rainbow-facility-glow" aria-hidden="true">'
                f'<img src="{rainbow_facility_glow_source}" alt=""></span>'
                if has_rainbow
                else ""
            )
            current_stat_html = ""
            if facility in current_stats:
                raw_stat = str(current_stats[facility])
                current_stat = html_lib.escape(raw_stat)
                stat_value = html_lib.escape(raw_stat, quote=True)
                current_stat_html = (
                    f'<span class="modern-facility-stat" aria-label="Current stat {current_stat}">'
                    f'<span class="modern-stat-value" data-stat-key="{facility}" '
                    f'data-stat-value="{stat_value}">{current_stat}</span></span>'
                )

            facility_headers.append(
                f'<section class="modern-facility {" ".join(state_classes)}" data-facility="{facility}" '
                f'role="columnheader" aria-label="{facility_label}" title="{facility_label}">'
                f'<div class="facility-icon-shell">{facility_rainbow_glow}{icon_html}</div>'
                f"{current_stat_html}</section>"
            )
            partner_label = html_lib.escape(f"{facility_name} partners", quote=True)
            facility_partner_cells.append(
                f'<div class="modern-partners" data-facility="{facility}" role="cell" '
                f'aria-label="{partner_label}">{"".join(partner_html)}</div>'
            )

        return facility_headers, facility_partner_cells, has_visible_partners

    def _render_modern_metric_rows(self, facility_info, row_cells):
        metric_rows = []
        for label, description, values in row_cells:
            row_label = label.replace("<br>", " ").replace("<br/>", " ")
            title_attr = html_lib.escape(str(description or row_label).replace("\n", " "), quote=True)
            value_cells = []
            rich_row = False
            multiline_row = False
            for facility_index, facility in enumerate(facility_info):
                cell = values[facility_index] if facility_index < len(values) else Cell()
                style = "" if cell.style == LEGACY_CELL_STYLE else cell.style or ""
                if cell.bold:
                    style += "font-weight:bold;"
                if cell.color:
                    style += f"color:{cell.color};"
                if cell.background:
                    style += f"background:{cell.background};"
                style_attr = f' style="{html_lib.escape(style, quote=True)}"' if style else ""
                value = "" if cell.value is None else str(cell.value)
                suffix = "%" if cell.percent else ""
                if not rich_row and _RICH_HTML_RE.search(value):
                    rich_row = True
                if not multiline_row and _MULTILINE_HTML_RE.search(value):
                    multiline_row = True
                value_cells.append(
                    f'<div class="modern-row-value" data-facility="{facility}" '
                    f'role="cell"{style_attr}>{value}{suffix}</div>'
                )

            row_classes = []
            if rich_row:
                row_classes.append("modern-rich-row")
            if multiline_row:
                row_classes.append("modern-multiline-row")
            rich_class = (" " + " ".join(row_classes)) if row_classes else ""
            metric_rows.append(
                f'<div class="modern-training-row{rich_class}" role="row">'
                f'<div class="modern-row-label" role="rowheader" title="{title_attr}">{label}</div>'
                f'{"".join(value_cells)}</div>'
            )
        return metric_rows

    def _render_modern_g1_panel(self, main_info):
        g1_race_items = []
        g1_race_names = []
        for race in main_info.get("g1_races") or ():
            if not isinstance(race, dict):
                continue
            name = str(race.get("name") or "G1 race")
            thumb_url = str(race.get("thumb_url") or "")
            escaped_name = html_lib.escape(name, quote=True)
            artwork = escaped_name
            if thumb_url:
                escaped_url = html_lib.escape(thumb_url, quote=True)
                artwork = (
                    f'<img src="{escaped_url}" alt="{escaped_name}" '
                    'width="68" height="34" loading="lazy" decoding="async">'
                )
            g1_race_names.append(name)
            g1_race_items.append(
                f'<span class="modern-g1-race" title="{escaped_name}">{artwork}</span>'
            )
        if not g1_race_items:
            return ""
        panel_label = html_lib.escape("Races: " + ", ".join(g1_race_names), quote=True)
        return (
            f'<section class="modern-g1-panel" aria-label="{panel_label}">'
            '<span class="modern-g1-label" aria-hidden="true">Races</span>'
            f'<div class="modern-g1-races">{"".join(g1_race_items)}</div></section>'
        )

    def generate_modern_overlay(self, main_info, command_info):
        """Render the packet-derived sidecar without exposing raw packet data."""
        facility_info = {
            key: value
            for key, value in command_info.items()
            if key in TABLE_HEADERS and key != "fac"
        }
        if not facility_info:
            return ""

        facility_count = len(facility_info)
        row_cells, modern_column_width = self._collect_modern_rows(facility_info)
        modern_grid_width = 78 + (modern_column_width * facility_count)

        facility_headers, facility_partner_cells, has_visible_partners = (
            self._render_modern_facilities_and_partners(main_info, facility_info)
        )
        partner_strip_html = (
            '<section class="modern-partner-strip" aria-label="Training partners">'
            '<div class="modern-partner-spacer" aria-hidden="true"></div>'
            f'{"".join(facility_partner_cells)}</section>'
            if has_visible_partners
            else ""
        )

        g1_panel_html = self._render_modern_g1_panel(main_info)
        unique_skill_warning_html = self.generate_unique_skill_warning(main_info, modern=True)
        gl_panel_html = (
            self.generate_modern_gl_panel(main_info)
            if self.settings.scenario_specific_enabled.value
            else ""
        )
        lower_side_html = (
            '<aside class="modern-lower-side" aria-label="Current training context">'
            f"{unique_skill_warning_html}{g1_panel_html}{gl_panel_html}</aside>"
            if (unique_skill_warning_html or g1_panel_html or gl_panel_html)
            else ""
        )
        lower_stage_html = (
            f'<div class="modern-lower-stage">{lower_side_html}{partner_strip_html}</div>'
            if (lower_side_html or partner_strip_html)
            else ""
        )

        metric_rows = self._render_modern_metric_rows(facility_info, row_cells)

        raw_scenario_name = str(main_info.get("scenario_name") or "")
        if main_info.get("scenario_id") == 2 or raw_scenario_name == "Aoharu Cup":
            raw_scenario_name = "Unity Cup"
        scenario_name = html_lib.escape(raw_scenario_name)

        raw_motivation = str(main_info.get("motivation") or "-")
        raw_motivation = _MODERN_MOTIVATION_LABELS.get(raw_motivation, raw_motivation)
        mood_html = render_modern_mood(raw_motivation)

        energy = main_info.get("energy", 0)
        max_energy = main_info.get("max_energy", 0)
        energy_value = html_lib.escape(str(energy), quote=True)
        try:
            energy_percent = max(0, min(100, float(energy) / float(max_energy) * 100))
        except (TypeError, ValueError, ZeroDivisionError):
            energy_percent = 0
        energy_text = html_lib.escape(f"{energy}/{max_energy}")

        # SP and Fans are core trainee context in Modern. The shared preset
        # switches continue to control Legacy's optional standalone blocks.
        skillpt = main_info.get("skillpt", 0)
        skillpt_value = html_lib.escape(str(skillpt), quote=True)
        fans = main_info.get("fans", 0)
        fans_value = html_lib.escape(str(fans), quote=True)
        vitals_html = (
            '<div class="modern-vitals">'
            '<span class="modern-vital"><small>SP</small>'
            '<strong class="modern-stat-value" data-stat-key="skillpt" '
            f'data-stat-value="{skillpt_value}">{skillpt:,}</strong></span>'
            '<span class="modern-vital"><small>Fans</small>'
            '<strong class="modern-stat-value" data-stat-key="fans" '
            f'data-stat-value="{fans_value}">{fans:,}</strong></span>'
            "</div>"
        )

        energy_bar_html = ""
        energy_row_class = "modern-energy-row modern-energy-row-mood-only"
        if self.settings.energy_enabled.value:
            energy_row_class = "modern-energy-row"
            energy_bar_html = (
                '<span class="modern-vital-energy">'
                '<span class="modern-energy-bar" role="progressbar" '
                'aria-label="Energy" aria-valuemin="0" '
                f'aria-valuemax="{html_lib.escape(str(max_energy), quote=True)}" '
                f'aria-valuenow="{energy_value}">'
                f'<span class="modern-energy-fill" style="width:{energy_percent:.2f}%"></span>'
                '<span class="modern-energy-text">'
                '<span class="modern-energy-value" data-stat-key="energy" '
                f'data-stat-value="{energy_value}">{energy_text}</span></span>'
                "</span></span>"
            )
        energy_row_html = (
            f'<div class="{energy_row_class}">{energy_bar_html}'
            f'<span class="modern-vital-mood">{mood_html}</span></div>'
        )

        context_panels = []
        if self.settings.progress_bar.value:
            context_panels.append(self.generate_progress_bar(main_info))
        if self.settings.schedule_enabled.value:
            context_panels.append(self.generate_schedule(main_info))
        mant_panel = ""
        if self.settings.scenario_specific_enabled.value:
            context_panels.extend((
                self.generate_modern_gm_panel(main_info),
                self.generate_arc(main_info),
                self.generate_uaf(main_info),
                self.generate_gff(main_info),
            ))
            mant_panel = self.generate_mant(main_info)
        context_html = "".join(panel for panel in context_panels if panel)
        context_panel_html = (
            f'<section class="modern-context-panels" aria-label="Training context">{context_html}</section>'
            if context_html
            else ""
        )
        mant_panel_html = (
            f'<section class="modern-context-panels modern-context-after" aria-label="Scenario details">{mant_panel}</section>'
            if mant_panel
            else ""
        )

        stat_context = html_lib.escape(
            f'{main_info.get("scenario_id", "")}:{main_info.get("trainee_name", "")}',
            quote=True,
        )
        turn_value = html_lib.escape(str(main_info.get("turn", 0)), quote=True)
        running_style = str(main_info.get("running_style") or "").strip().lower()
        running_style_attr = (
            f' data-running-style="{html_lib.escape(running_style, quote=True)}"'
            if running_style in ("front", "pace", "late", "end")
            else ""
        )


        return (
            f'<div id="modern-training-helper" style="--mth-column-count:{facility_count};'
            f"--mth-facility-column:{modern_column_width}px;"
            f'--mth-grid-width:{modern_grid_width}px" data-stat-context="{stat_context}" '
            f'data-turn="{turn_value}"{running_style_attr}>'
            '<header class="modern-header">'
            '<div class="modern-header-main">'
            '<div class="modern-run-meta">'
            f'<strong class="modern-run-scenario" title="{html_lib.escape(raw_scenario_name, quote=True)}">'
            f"{scenario_name}</strong>"
            f'<span class="modern-run-turn">&middot; Turn {main_info.get("turn", 0)}</span>'
            "</div>"
            f"{vitals_html}"
            "</div>"
            f"{energy_row_html}"
            "</header>"
            f"{context_panel_html}"
            '<main class="modern-facilities" role="table" aria-label="Training comparison">'
            '<div class="modern-grid-header" role="row">'
            '<div class="modern-grid-corner" role="columnheader" aria-label="Metric"></div>'
            f'{"".join(facility_headers)}</div>'
            '<div class="modern-table-shell" role="rowgroup">'
            f'{"".join(metric_rows)}</div>'
            "</main>"
            f"{lower_stage_html}"
            f"{mant_panel_html}"
            f'{main_info.get("extra_panel_html", "")}'
            "</div>"
        )

    def generate_gm_table(self, main_info):
        fragments = main_info.get("gm_fragments")
        if main_info["scenario_id"] != 5 or fragments is None:
            return ""

        header = '<tr><th colspan="8">Fragments</th></tr>'
        frag_tds = [
            f'<td{(" style=\"outline: 1px solid red; outline-offset: -1px;\"" if index in (0, 4) else "")}>'
            f"{render_gm_fragment(fragment_id)}</td>"
            for index, fragment_id in enumerate(fragments)
        ]
        return f'<table id="gm-fragments"><thead>{header}</thead><tbody><tr>{"".join(frag_tds)}</tr></tbody></table>'

    def generate_modern_gm_panel(self, main_info):
        if main_info.get("scenario_id") != 5:
            return ""

        board = ""
        fragments = main_info.get("gm_fragments")
        if fragments is not None:
            slots = "".join(
                ("<li>" if fragment_id else '<li class="modern-gm-empty">')
                + render_gm_fragment(fragment_id)
                + "</li>"
                for fragment_id in fragments
            )
            board = (
                "<strong>Insight Fragments</strong>"
                f'<ol class="modern-gm-fragments" aria-label="Fragment slots">{slots}</ol>'
            )

        action_items = []
        for offer in main_info.get("gm_action_fragments") or ():
            action = html_lib.escape(offer["action"])
            label = '<abbr title="Recreation">Rec</abbr>' if action == "Recreation" else action
            icon = render_gm_fragment(offer["fragment_id"], tooltip_prefix=f'{offer["action"]} · ')
            quantity = "<strong>×2</strong>" if offer["double"] else ""
            action_items.append(
                f'<li data-action="{action}" title="{action}">'
                f'<span class="modern-gm-action-label">{label}</span><span>{icon}{quantity}</span></li>'
            )
        actions = (
            f'<ul class="modern-gm-actions" aria-label="Action fragment rewards">{"".join(action_items)}</ul>'
            if action_items
            else ""
        )

        details = []
        crystals = main_info.get("gm_crystals") or ()
        crystal_tiers = []
        for tier, crystal_slots in enumerate((crystals[:4], crystals[4:]), start=1):
            if not any(crystal_slots):
                continue
            slots = "".join(
                f'<li>{render_gm_fragment(crystal_id, kind="crystal")}</li>'
                for crystal_id in crystal_slots
            )
            crystal_tiers.append(
                f'<ol aria-label="Crystal tier {tier}" title="Crystal tier {tier}">{slots}</ol>'
            )
        if crystal_tiers:
            details.append(
                f'<div class="modern-gm-crystals"><strong>Insight Crystals</strong>{"".join(crystal_tiers)}</div>'
            )

        wisdom_ready = main_info.get("gm_wisdom_ready")
        if wisdom_ready:
            details.append(
                '<div class="modern-gm-ready"><strong>Wisdom ready</strong>'
                f'<span class="modern-gm-goddess-name" data-color="{wisdom_ready["color"]}">'
                f'{html_lib.escape(wisdom_ready["name"])}</span></div>'
            )

        goddess_items = []
        for goddess in main_info.get("gm_goddesses") or ():
            name = html_lib.escape(goddess["name"])
            level = goddess["level"]
            level_html = f"<span>Insight Lv. {level}</span>" if level is not None else ""
            active_html = '<strong class="modern-gm-active">Wisdom active</strong>' if goddess["active"] else ""
            goddess_items.append(
                f'<li><strong class="modern-gm-goddess-name" data-color="{goddess["color"]}">'
                f"{name}</strong>{level_html}{active_html}</li>"
            )
        if goddess_items:
            details.append(
                f'<ul class="modern-gm-goddesses" aria-label="Goddess wisdom and insight">{"".join(goddess_items)}</ul>'
            )

        disclosure = (
            '<details class="modern-gm-details"><summary>Insight Tree</summary>'
            f'<div class="modern-gm-detail-content">{"".join(details)}</div></details>'
            if details
            else ""
        )
        tree = f'<div class="modern-gm-tree-row">{disclosure}{actions}</div>' if disclosure or actions else ""
        if not board and not tree:
            return ""
        return f'<section class="modern-gm-panel" aria-label="Insight Tree">{board}{tree}</section>'

    def generate_gl_table(self, main_info):
        if main_info["scenario_id"] != 3:
            return ""

        token_dict = self.gl_token_dict
        top_row = "".join(
            f'<th><img src="{token_dict[token_type]}" height="32" width="31" '
            'style="display:block; margin: auto; width: auto; height: 32px;" /></th>'
            for token_type in constants.GL_TOKEN_LIST
        )
        bottom_row = "".join(
            f"<td>{main_info['gl_stats'][token_type]}</td>"
            for token_type in constants.GL_TOKEN_LIST
        )
        return f'<table id="gl-tokens"><thead><tr>{top_row}</tr></thead><tbody><tr>{bottom_row}</tr></tbody></table>'

    def generate_modern_gl_panel(self, main_info):
        if main_info.get("scenario_id") != 3:
            return ""

        gl_stats = main_info.get("gl_stats") or {}
        token_dict = self.gl_token_dict
        token_rows = []
        for token_type in constants.GL_TOKEN_LIST:
            label = token_type.title()
            raw_value = gl_stats.get(token_type, 0)
            try:
                numeric_value = int(raw_value)
                value = f"{numeric_value:,}"
                stat_attributes = (
                    f' data-stat-key="gl-{html_lib.escape(token_type, quote=True)}"'
                    f' data-stat-value="{numeric_value}"'
                )
            except (TypeError, ValueError):
                value = str(raw_value)
                stat_attributes = ""
            escaped_label = html_lib.escape(label, quote=True)
            escaped_value = html_lib.escape(value)
            icon_source = html_lib.escape(str(token_dict.get(token_type) or ""), quote=True)
            icon_html = (
                f'<img src="{icon_source}" alt="" width="22" height="22">'
                if icon_source
                else f'<span class="modern-gl-token-fallback" aria-hidden="true">{html_lib.escape(label[:1])}</span>'
            )
            token_rows.append(
                f'<span class="modern-gl-token" aria-label="{escaped_label} {escaped_value}">'
                f'{icon_html}<strong class="modern-stat-value"{stat_attributes}>{escaped_value}</strong></span>'
            )

        return (
            '<section class="modern-gl-panel" aria-label="Grand Live performance">'
            f'<div class="modern-gl-tokens">{"".join(token_rows)}</div></section>'
        )

    def generate_unique_skill_warning(self, main_info, modern=False):
        warning = main_info.get("unique_skill_warning")
        if not warning:
            return ""

        turns_left = warning["turns_left"]
        fan_missing = warning["fan_missing"]
        bond_required = warning["director_bond_required"]
        bond_text = (
            f'Bond {warning["director_bond"]}/{bond_required}'
            if bond_required and warning["director_bond"] < bond_required
            else ""
        )

        if modern:
            label = ". ".join(filter(None, (
                f"Unique skill warning in {turns_left} turns",
                bond_text,
                f"{fan_missing:,} more fans needed" if fan_missing else "",
            )))
            bond_html = f"<span>{bond_text}</span>" if bond_text else ""
            fans_html = f"<span>Fans +{fan_missing:,}</span>" if fan_missing else ""
            return (
                f'<section class="modern-unique-skill-warning" aria-label="{label}">'
                "<strong>Unique Skill</strong>"
                f'<span>{turns_left} turn{"" if turns_left == 1 else "s"}</span>'
                f"{bond_html}{fans_html}</section>"
            )

        details = []
        if bond_text:
            details.append(f"Director {bond_text.lower()}")
        if fan_missing:
            details.append(f"{fan_missing:,} more fans needed")
        return (
            '<div id="unique-skill-warning" style="color:orange;text-align:center;">'
            f'<b>Unique Skill in {turns_left} turn{"" if turns_left == 1 else "s"}</b>'
            f'<div>{"; ".join(details)}</div></div>'
        )

    def generate_schedule(self, main_info):
        cur_turn = main_info["turn"]
        next_race = next(
            (race for race in main_info["scheduled_races"] if race["turn"] >= cur_turn),
            None,
        )
        if not next_race:
            return ""

        turns_left = next_race["turn"] - cur_turn
        text = f"<p><b>{turns_left} turn{'' if turns_left == 1 else 's'}</b> until</p>"
        race_name = html_lib.escape(next_race.get("name") or "Scheduled race", quote=True)
        artwork = f"<strong>{race_name}</strong>"
        if next_race.get("thumb_url"):
            thumb_url = html_lib.escape(next_race["thumb_url"], quote=True)
            artwork = f'<img width="100" height="50" src="{thumb_url}" alt="{race_name}">'

        fan_warning = ""
        if main_info["fans"] < next_race["fans"]:
            fans_needed = next_race["fans"] - main_info["fans"]
            fan_warning = f'<p style="color: orange; margin: 0;"><b>{fans_needed} more</b> fans needed!</p>'

        return (
            '<div id="schedule" style="display: flex; flex-direction: column; justify-content: center; align-items: center;">'
            f'<div id="schedule-race-container" style="display: flex; align-items: center; gap: 0.5rem;">{text}{artwork}</div>'
            f"{fan_warning}</div>"
        )

    def generate_arc(self, main_info):
        return renderers.generate_arc(main_info)

    def generate_uaf(self, main_info):
        return renderers.generate_uaf(main_info, TABLE_HEADERS, Colors)

    def generate_gff(self, main_info):
        return renderers.generate_gff(main_info)

    def generate_mant(self, main_info):
        return renderers.generate_mant(main_info)

    def generate_mant_shop_div(self, main_info):
        return renderers.generate_mant_shop_div(main_info)

    def generate_mant_races_div(self, main_info):
        return renderers.generate_mant_races_div(main_info)

    def _get_mant_turns_left(self, item, turn):
        return renderers.get_mant_turns_left(item, turn)

    def _get_race_aptitudes(self, surface, distance, uma_aptitudes):
        return renderers.get_race_aptitudes(surface, distance, uma_aptitudes)

    def get_race_details_text(self, surface, distance, uma_aptitudes):
        good_surface, good_distance = renderers.get_race_aptitudes(surface, distance, uma_aptitudes)
        return renderers.format_race_details_text(surface, distance, good_surface, good_distance)

    def to_dict(self):
        return {
            "name": self.name,
            "settings": self.settings.to_dict(),
            "rows": [row.to_dict(self.row_types) for row in self.initialized_rows] if self.initialized_rows else [],
        }

    def from_dict(self, preset_dict):
        if "name" in preset_dict:
            self.name = preset_dict["name"]
        if "settings" in preset_dict:
            self.settings.from_dict(preset_dict["settings"])
        if "rows" in preset_dict:
            self.initialized_rows = []
            for row_dict in preset_dict["rows"]:
                try:
                    row_object = self.row_types[row_dict["type"]].value()
                except KeyError:
                    logger.error(f"Unknown row type: {row_dict['type']}")
                    continue
                if row_object.settings:
                    row_object.settings.from_dict(row_dict["settings"])
                self.initialized_rows.append(row_object)
