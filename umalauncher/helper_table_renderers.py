"""Scenario-specific HTML panel renderers for helper table presets."""

from loguru import logger
import constants
import mdb
import util


_MANT_TILE_STYLE = (
    "position:relative;flex:0 0 auto;width:36px;height:36px;cursor:default;"
)
_MANT_ICON_STYLE = "position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);"
_MANT_HAMMER_GLOW = "box-shadow: 0px 0px 10px 7px rgba(255,0,0,0.65); border-radius:4px;"
_MANT_RIBBON_CODES = {
    300: (3, "G3"),
    200: (4, "G2"),
    100: (5, "G1"),
}
_UAF_REQUIRED_RANK_TO_EFFECT = {
    -1: 17,  # Janky hack for UAF end
    0: 0,
    10: 0,
    20: 3,
    30: 7,
    40: 12,
    50: 17,
}


def generate_arc(main_info):
    if main_info["scenario_id"] != 6 or main_info["turn"] < 3:
        return ""

    gauge_str = str(main_info["arc_expectation_gauge"] // 10)
    gauge_str2 = str(main_info["arc_expectation_gauge"] % 10)
    return (
        f'<div id="arc"><b>Aptitude Points:</b> {main_info["arc_aptitude_points"]:,} - '
        f'<b>Supporter Points:</b> {main_info["arc_supporter_points"]:,} - '
        f'<b>Expectation Gauge:</b> {gauge_str}.{gauge_str2}%</div>'
    )


def generate_uaf(main_info, table_headers, colors):
    if main_info["scenario_id"] != 7:
        return ""

    uaf_sport_rank = main_info["uaf_sport_ranks"]
    uaf_sport_rank_total = main_info["uaf_sport_rank_total"]
    uaf_current_required_rank = main_info["uaf_current_required_rank"]
    uaf_current_active_effects = main_info["uaf_current_active_effects"]
    uaf_current_active_bonus = main_info["uaf_current_active_bonus"]
    uaf_sport_competition = main_info["uaf_sport_competition"]
    uaf_consultations_left = main_info["uaf_consultations_left"]

    flex_divs = []
    if uaf_current_required_rank >= 0:
        flex_divs.append(f"<b>Training Target:</b> {uaf_current_required_rank}")
    flex_divs.append(f"<b>Total Bonus:</b> {uaf_current_active_bonus}%")
    flex_divs.append(f"<b>Wins:</b> {uaf_sport_competition}")
    flex_divs.append(f"<b>Calls left:</b> {uaf_consultations_left}")

    parts = [
        "<div id='uaf'><div style='display:flex; flex-flow: row; justify-content:center; gap: 0.5rem;'>",
        "".join(f'<p style="margin: 0 0 0.1rem 0">{div}</p>' for div in flex_divs),
        "</div>",
        "<table style='margin-left: 52px;'><thead><tr>"
        "<th style='position: relative; text-overflow: clip;white-space: nowrap;overflow: hidden; z-index: 0; font-size: 0.8rem; min-width:101px'>Genres</th>",
    ]

    all_commands = main_info["all_commands"]
    facility_command_ids = [
        cmd_id for cmd_id in all_commands if cmd_id in constants.COMMAND_ID_TO_KEY
    ][:5]
    for command_id in facility_command_ids:
        text_part = table_headers[constants.COMMAND_ID_TO_KEY[command_id]]
        parts.append(
            f'<th style="position: relative; text-overflow: clip;white-space: nowrap;overflow: hidden; z-index: 0; font-size: 0.8rem; min-width:50px">{text_part}</th>'
        )
    parts.append(
        "<th style='position: relative; text-overflow: clip;white-space: nowrap;overflow: hidden; z-index: 0; font-size: 0.8rem;'>Bonus</th>"
        "</tr></thead><tbody>"
    )

    uaf_genre_imgs = util.get_uaf_genre_image_dict()
    for base in (2100, 2200, 2300):
        row_parts = [
            f'<tr><td><div style="display: flex; align-items: center; justify-content: center; flex-direction: row; gap: 5px">'
            f'<img src="{uaf_genre_imgs[str(base)]}" width="32" height="32" style="display:inline-block; width: auto; height: 1.5rem; margin-top: 1px;"/>'
            f"<div>{uaf_sport_rank_total[base]}</div></div></td>"
        ]
        for i in range(1, 6):
            sport_id = base + i
            if sport_id in uaf_sport_rank:
                rank = uaf_sport_rank.get(sport_id, 0)
                if rank >= uaf_current_required_rank + 10:
                    style = f"color:{colors.GREAT.value}; font-weight:600;"
                elif rank >= uaf_current_required_rank:
                    style = f"color:{colors.GOOD.value}; font-weight:600;"
                elif abs(uaf_current_required_rank - rank) <= 2:
                    style = f"color:{colors.WARNING.value}; font-weight:600;"
                else:
                    style = f"color:{colors.ALERT.value}; font-weight:600;"

                if sport_id in all_commands:
                    bg_parts = constants.UAF_COLOR_DICT[str(sport_id)[1]].split(",")
                    bg_parts[-1] = "0.2)"
                    style += f"background-color: {','.join(bg_parts)};"

                row_parts.append(f"<td style='{style}'>{rank}</td>")

        current_effect_value = uaf_current_active_effects.get(str(base)[1], 0)
        expected_effect_value = _UAF_REQUIRED_RANK_TO_EFFECT.get(uaf_current_required_rank, 0)
        if current_effect_value == expected_effect_value:
            effect_style = f"color:{colors.GOOD.value}; font-weight:600;"
        else:
            effect_style = f"color:{colors.WARNING.value};"

        row_parts.append(f"<td style='{effect_style}'>{current_effect_value}%</td></tr>")
        parts.append("".join(row_parts))

    parts.append("</tbody></table></div>")
    return "".join(parts)


def generate_gff(main_info):
    if main_info["scenario_id"] != 8:
        return ""

    parts = []
    if main_info["gff_great_success"] is not None:
        style_text = ' style="color:lightgreen"' if main_info["gff_great_success"] == 100 else ' style="color:orange"'
        parts.append(
            f"<div><b>Great Success chance: <span{style_text}>{main_info['gff_great_success']}%</span></b> "
            f"({main_info['gff_success_point']}/1500)</div>"
        )

    cooking_point = main_info["gff_cooking_point"]
    tasting_thres = main_info["gff_tasting_thres"]
    tasting_great_thres = main_info["gff_tasting_great_thres"]

    def pts_left_text(pts, thres):
        pts_left = thres - pts
        if pts_left <= 0:
            return '<span style="color:lightgreen">Reached!</span>'
        return f'<span style="color:orange">{pts_left} left</span>'

    tasting_text = "Great Satisfaction: " + pts_left_text(cooking_point, tasting_thres)
    if tasting_great_thres:
        tasting_text += " — Super: " + pts_left_text(cooking_point, tasting_great_thres)
    parts.append(f"<div><b>{tasting_text}</b></div>")

    veg_imgs = util.get_gff_veg_image_dict()
    header_lines = []
    data_lines = []
    for veg_dict in main_info["gff_vegetables"].values():
        veg_img = (
            f'<img src="{veg_imgs[veg_dict["img"]]}" width="32" height="32" '
            'style="display:inline-block; width: auto; height: 1.25rem; margin: 0;"/>'
        )
        header_lines.append(
            f'<th style="position:relative;">{veg_img}'
            f'<div style="font-size:0.75rem;font-weight:normal;position:absolute;top:-2px;right:2px;">Lv{veg_dict["level"]}</div></th>'
        )
        data_lines.append(
            f'<td><p style="margin:0;"><b>{veg_dict["count"]}</b>/{veg_dict["max"]}</p>'
            f'<p style="margin:0;color:lightgreen;">+{veg_dict["harvest"]}</p></td>'
        )

    fp_cur, fp_gain = main_info["gff_field_point"]
    header_lines.append(
        f'<th><img src="{veg_imgs["pt"]}" width="32" height="32" '
        'style="display:inline-block; width: auto; height: 1.25rem; margin: 0;"/></th>'
    )
    data_lines.append(
        f'<td><p style="margin:0;"><b>{fp_cur}</b></p><p style="margin:0;color:lightgreen;">+{fp_gain}</p></td>'
    )

    parts.append(
        f"<table id='gff-veg'><thead><tr>{''.join(header_lines)}</tr></thead>"
        f"<tbody><tr>{''.join(data_lines)}</tr></tbody></table>"
    )
    return (
        "<div id='gff' style='display:flex; flex-flow: column; justify-content:center; align-items:center; gap: 0.5rem;'>"
        f"{''.join(parts)}</div>"
    )


def get_mant_turns_left(item, turn):
    if item["limit_turn"] == 0:
        # Normal shop item, refreshes every six turns
        return 6 - ((turn - 13) % 6)
    return item["limit_turn"] - turn + 1  # limit_turn is the last turn it can be bought


def _render_mant_modifier_label(modifier):
    if not modifier:
        return ""
    return (
        '<div style="position:absolute;bottom:10px;left:50%;transform:translateX(-50%);'
        'background:rgba(0,0,0,0.75);color:#ffd700;font-size:0.5rem;font-weight:700;'
        'padding:0 2px;border-radius:3px;white-space:nowrap;z-index:2;line-height:1.2;">'
        f"{modifier}</div>"
    )


def _render_mant_tile(description, icon_src, extra_img_style, badges_html):
    return (
        f'<div title="{description}" style="{_MANT_TILE_STYLE}">'
        f'<img src="{icon_src}" width="32" height="32" style="{_MANT_ICON_STYLE}{extra_img_style}"/>'
        f"{badges_html}</div>"
    )


def generate_mant_shop_div(main_info):
    if main_info["turn"] <= 12 or not main_info["pick_up_item_info_array"]:
        return ""

    mant_imgs = util.get_mant_image_dict()
    user_items = main_info.get("user_item_info_array", [])
    inventory = {inv["item_id"]: inv["num"] for inv in user_items}
    num_hammers = inventory.get(11001, 0) + inventory.get(11002, 0)
    for item in main_info["pick_up_item_info_array"]:
        if item["item_buy_num"] != item["limit_buy_count"] and item["item_id"] in (11001, 11002):
            num_hammers += 1

    turn = main_info["turn"]
    races_left = 1 if turn >= 77 else 2 if turn >= 75 else 3 if turn >= 73 else 999
    highlight_hammers = num_hammers >= races_left

    inv_tiles = []
    for item in user_items:
        item_id = item["item_id"]
        icon_src = mant_imgs.get(f"scenario_free_item_icon_{item_id:05}", "")
        description = constants.MANT_ITEM_ID_TO_DESCRIPTION.get(item_id, "")
        modifier_label = _render_mant_modifier_label(constants.MANT_ITEM_ID_TO_MODIFIER.get(item_id, ""))
        hammer_style = _MANT_HAMMER_GLOW if highlight_hammers and item_id in (11001, 11002) else ""
        owned_badge = (
            '<div style="position:absolute;bottom:-2px;left:50%;transform:translateX(-50%);'
            'background:rgba(0,0,0,0.7);color:#7bed9f;font-size:0.55rem;font-weight:700;'
            'padding:0 3px;border-radius:4px;white-space:nowrap;z-index:2;line-height:1.2;">'
            f"x{inventory.get(item_id, 0)}</div>"
        )
        inv_tiles.append(_render_mant_tile(description, icon_src, hammer_style, modifier_label + owned_badge))

    shop_tiles = []
    coin_num = main_info["coin_num"]
    for item in reversed(main_info["pick_up_item_info_array"]):
        if item["item_buy_num"] == item["limit_buy_count"]:
            continue
        item_id = item["item_id"]
        icon_src = mant_imgs.get(f"scenario_free_item_icon_{item_id:05}", "")
        description = constants.MANT_ITEM_ID_TO_DESCRIPTION.get(item_id, "")
        modifier_label = _render_mant_modifier_label(constants.MANT_ITEM_ID_TO_MODIFIER.get(item_id, ""))
        hammer_style = _MANT_HAMMER_GLOW if highlight_hammers and item_id in (11001, 11002) else ""

        turns_left = get_mant_turns_left(item, turn)
        turn_color = "#e74c3c" if turns_left == 1 else "#e67e22" if turns_left <= 2 else "#888"
        turns_badge = (
            f'<div style="position:absolute;top:-2px;right:-2px;background:{turn_color};'
            'color:#fff;font-size:0.6rem;font-weight:700;min-width:14px;height:14px;'
            f'line-height:14px;text-align:center;border-radius:7px;padding:0 2px;z-index:2;">{turns_left}</div>'
        )
        cost_color = "#ccc" if coin_num >= item["coin_num"] else "#e74c3c"
        coin_badge = (
            f'<div style="position:absolute;bottom:-2px;left:50%;transform:translateX(-50%);'
            f'background:rgba(0,0,0,0.7);color:{cost_color};font-size:0.55rem;font-weight:700;'
            f'padding:0 3px;border-radius:4px;white-space:nowrap;z-index:2;line-height:1.2;">{item["coin_num"]}</div>'
        )
        owned_count = inventory.get(item_id, 0)
        owned_badge = (
            '<div style="position:absolute;top:-2px;left:-2px;'
            'background:rgba(0,0,0,0.7);color:#7bed9f;font-size:0.55rem;font-weight:700;'
            f'padding:0 3px;border-radius:4px;white-space:nowrap;z-index:2;line-height:1.2;">+{owned_count}</div>'
            if owned_count > 0
            else ""
        )
        shop_tiles.append(
            _render_mant_tile(description, icon_src, hammer_style, turns_badge + coin_badge + modifier_label + owned_badge)
        )

    coin_src = mant_imgs.get("coin", "")
    sale_val = main_info.get("sale_value", 0)
    sale_indicator = (
        '<div style="position:absolute;top:-4px;right:-6px;'
        'background:linear-gradient(135deg,#ff6b8f,#ff3b6f);'
        'color:#fff;font-weight:700;font-size:0.5rem;line-height:1;'
        'padding:2px 3px;border-radius:4px;'
        'box-shadow:0 1px 3px rgba(0,0,0,.3);z-index:10;'
        f'pointer-events:none;white-space:nowrap;">{sale_val}%</div>'
        if sale_val > 0
        else ""
    )
    coin_badge_html = (
        f'<div style="{_MANT_TILE_STYLE}">'
        f'<img src="{coin_src}" width="32" height="32" style="{_MANT_ICON_STYLE}"/>'
        '<div style="position:absolute;bottom:-2px;left:50%;transform:translateX(-50%);'
        'background:rgba(0,0,0,0.7);color:#ffd700;font-size:0.6rem;font-weight:700;'
        f'padding:0 3px;border-radius:4px;white-space:nowrap;z-index:2;line-height:1.2;">{coin_num}</div>'
        f"{sale_indicator}</div>"
    )

    return (
        '<div style="display:flex;flex-wrap:wrap;justify-content:center;gap:0.4rem;width:100%;padding:0.2rem 0;">'
        f"{''.join(inv_tiles)}</div>"
        '<div style="display:flex;flex-wrap:wrap;justify-content:center;gap:0.4rem;width:100%;padding:0.2rem 0;">'
        f"{''.join(shop_tiles)}{coin_badge_html}</div>"
    )


def get_race_aptitudes(surface, distance, uma_aptitudes):
    # C or higher is "good" (1=G, 2=F, ..., 5=C)
    good_surface = (
        uma_aptitudes["proper_ground_turf"] >= 5
        if surface == 1
        else uma_aptitudes["proper_ground_dirt"] >= 5
    )
    if distance <= 1400:
        good_distance = uma_aptitudes["proper_distance_short"] >= 5
    elif distance <= 1800:
        good_distance = uma_aptitudes["proper_distance_mile"] >= 5
    elif distance <= 2400:
        good_distance = uma_aptitudes["proper_distance_middle"] >= 5
    else:
        good_distance = uma_aptitudes["proper_distance_long"] >= 5
    return good_surface, good_distance


def format_race_details_text(surface, distance, good_surface, good_distance):
    surface_label = "Turf" if surface == 1 else "Dirt"
    surface_color = "lightgreen" if good_surface else "orange"
    distance_color = "lightgreen" if good_distance else "orange"
    bold_style = "font-weight:bold;" if good_distance and good_surface else ""
    return (
        f'<div style="display:flex; justify-content:space-around;{bold_style}">'
        f'<div style="color:{surface_color};">{surface_label}</div>'
        f'<div>-</div><div style="color:{distance_color};">{distance}m</div></div>'
    )


def generate_mant_races_div(main_info, ribbon_renderer=None):
    if main_info["turn"] <= 12 or main_info["turn"] >= 73:
        return ""

    mant_imgs = util.get_mant_image_dict()
    race_surfaces = mdb.get_race_surface_dict()
    race_distances = mdb.get_race_distance_dict()
    race_names = mdb.get_race_name_dict()
    rival_program_ids = {race["program_id"] for race in main_info["rival_race_info_array"]}
    uma_aptitudes = main_info["uma_aptitudes"]

    row_parts = [
        '<div style="width:100%;"><div><table style="width:100%;white-space:nowrap;">'
        "<thead><tr><th>Grade</th><th>Name</th><th>Surface/Dist</th><th>Rival</th></tr></thead><tbody>"
    ]
    for race in main_info["races"]:
        program_id = race["program_id"]
        race_grade = mdb.get_program_id_grade(program_id)
        if not race_grade:
            logger.error(f"Race grade not found for program id {program_id}")
            continue
        if race_grade in (800, 700, 400):
            continue
        if (
            program_id not in race_surfaces
            or program_id not in race_distances
            or program_id not in race_names
        ):
            logger.error(f"Race details not found for program id {program_id}")
            continue

        if ribbon_renderer is not None:
            ribbon_html = ribbon_renderer(race_grade)
        else:
            ribbon, grade_name = _MANT_RIBBON_CODES.get(race_grade, (7, "EX"))
            race_img_url = util.get_helper_artwork_url(f"race_ribbons/utx_txt_grade_ribbon_{ribbon:02}.webp")
            ribbon_html = (
                f'<img src="{race_img_url}" width="51" height="18.5" style="vertical-align:middle" alt="{grade_name}">'
                if race_img_url
                else grade_name
            )

        surface = race_surfaces[program_id]
        distance = race_distances[program_id]
        good_surface, good_distance = get_race_aptitudes(surface, distance, uma_aptitudes)
        name_style = ' style="font-weight:bold;"' if good_surface and good_distance else ""
        details_html = format_race_details_text(surface, distance, good_surface, good_distance)
        rival_html = (
            f'<img src="{mant_imgs["rival"]}" width="24" height="24" style="vertical-align:middle;"/>'
            if program_id in rival_program_ids
            else ""
        )
        row_parts.append(
            f"<tr><td>{ribbon_html}</td><td{name_style}>{race_names[program_id]}</td>"
            f"<td>{details_html}</td><td>{rival_html}</td></tr>"
        )

    row_parts.append("</tbody></table></div></div>")
    return "".join(row_parts)


def generate_mant(main_info, ribbon_renderer=None):
    if main_info["scenario_id"] != 4:
        return ""
    shop_div = generate_mant_shop_div(main_info)
    races_div = generate_mant_races_div(main_info, ribbon_renderer=ribbon_renderer)
    return (
        '<div style="display:flex;flex-direction:column;align-items:center;gap:0.5rem;width:100%;">'
        f"{shop_div}{races_div}</div>"
    )
