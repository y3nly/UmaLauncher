import copy
import traceback

from loguru import logger
import constants
import grand_masters
import mdb
import util
from helper_table_defaults import RowTypes

MISSING_CHARACTER_IMAGE = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='64' height='64' "
    "viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='8' fill='%23343a40'/%3E"
    "%3Ctext x='32' y='44' text-anchor='middle' font-size='40' fill='%23ffffff'%3E?%3C/text%3E%3C/svg%3E"
)

UNIQUE_SKILL_EVENT_TURN = 55
UNIQUE_SKILL_WARNING_START_TURN = UNIQUE_SKILL_EVENT_TURN - 8
UNIQUE_SKILL_DIRECTOR_SCENARIOS = (1, 3, 5)
UNIQUE_SKILL_FAN_ONLY_SCENARIOS = (2,)
UNIQUE_SKILL_REDUCED_FAN_CHARAS = (1046, 1052, 1098)
UNIQUE_SKILL_DIRECTOR_BOND = 60

_STAT_KEYS = tuple(set(constants.COMMAND_ID_TO_KEY.values()))


def get_unique_skill_warning(chara_id, scenario_id, turn, fans, eval_dict):
    if scenario_id not in UNIQUE_SKILL_DIRECTOR_SCENARIOS + UNIQUE_SKILL_FAN_ONLY_SCENARIOS:
        return None
    if not UNIQUE_SKILL_WARNING_START_TURN <= turn < UNIQUE_SKILL_EVENT_TURN:
        return None

    fan_required = 60_000 if chara_id in UNIQUE_SKILL_REDUCED_FAN_CHARAS else 70_000
    fan_missing = max(0, fan_required - fans)
    director_required = scenario_id in UNIQUE_SKILL_DIRECTOR_SCENARIOS
    director_bond = eval_dict[102].starting_bond if 102 in eval_dict else 0

    if not fan_missing and (not director_required or director_bond >= UNIQUE_SKILL_DIRECTOR_BOND):
        return None

    return {
        "turns_left": UNIQUE_SKILL_EVENT_TURN - turn,
        "fan_missing": fan_missing,
        "director_bond": director_bond,
        "director_bond_required": UNIQUE_SKILL_DIRECTOR_BOND if director_required else 0,
    }


def get_modern_g1_races(races):
    """Return sanitized display data for the G1 races available this turn."""
    if not races:
        return []
    try:
        race_names = mdb.get_race_program_name_dict()
    except Exception:
        logger.error(f"Could not load race names for Modern helper:\n{traceback.format_exc()}")
        race_names = {}

    g1_races = []
    seen_programs = set()
    for race in races or ():
        if not isinstance(race, dict):
            continue
        program_id = race.get("program_id")
        if isinstance(program_id, bool) or not isinstance(program_id, int):
            continue
        try:
            program_data = mdb.get_program_id_data(program_id)
            if not program_data:
                continue
            base_program_id = program_data.get("base_program_id") or 0
            display_program_id = base_program_id or program_id
            display_data = (
                mdb.get_program_id_data(base_program_id)
                if base_program_id
                else program_data
            )
            if program_data.get("race_permission") == 5 or (
                display_data and display_data.get("race_permission") == 5
            ):
                # Finale packets contain one program for every supported
                # distance/track variant. None of them are useful as the
                # day's optional G1 recommendation, so hide the whole rail.
                return []
            if not display_data or display_data.get("race_grade") != 100:
                continue
            if display_program_id in seen_programs:
                continue
            thumbnail_id = display_data.get("race_thumbnail_id")
        except Exception:
            logger.error(
                f"Could not resolve Modern G1 race {program_id}:\n"
                f"{traceback.format_exc()}"
            )
            continue

        seen_programs.add(display_program_id)
        g1_races.append({
            "name": str(
                race_names.get(display_program_id)
                or race_names.get(program_id)
                or "G1 race"
            ),
            "thumb_url": util.get_helper_artwork_url(f"race_banners/{thumbnail_id}.webp"),
        })
    return g1_races


def get_modern_unity_partner_state(partner_id, command, team_eval_dict, unity_sets=None):
    """Return only the Unity Cup states that matter for Modern's portraits."""
    if unity_sets is None:
        unity_partners = set(command.get("guide_event_partner_array") or ())
        spirit_partners = set(command.get("soul_event_partner_array") or ())
        extreme_partners = set(command.get("sp_soul_event_partner_array") or ())
    else:
        unity_partners, spirit_partners, extreme_partners = unity_sets

    entry = team_eval_dict.get(partner_id) or {}
    soul_threshold_id = entry.get("soul_threshold_id")
    useful_unity = partner_id in unity_partners and entry.get("soul_event_state") == 0

    unity_charge = None
    if useful_unity and isinstance(soul_threshold_id, int):
        # Unity Cup reports gauge stages 1..5: empty through full.
        unity_charge = max(0, min(4, soul_threshold_id - 1))

    spirit_burst = partner_id in spirit_partners
    extreme_burst = partner_id in extreme_partners
    return {
        "unity": useful_unity,
        "near_ready": useful_unity and soul_threshold_id == 4,
        "unity_charge": unity_charge,
        "spirit_burst": spirit_burst,
        "extreme_burst": extreme_burst,
        "show_npc": useful_unity or spirit_burst or extreme_burst,
    }


def _character_icon_url(chara_id):
    return util.get_helper_artwork_url(f"portraits/{chara_id}.webp") or MISSING_CHARACTER_IMAGE


class TrainingPartner:
    def __init__(self, partner_id, starting_bond, chara_info):
        self.partner_id = partner_id
        self.starting_bond = starting_bond
        self.chara_info = chara_info
        self.chara_id = None
        self.support_card_id = None
        self.support_card_type = None
        self.img = MISSING_CHARACTER_IMAGE

        support_cards = chara_info.get("support_card_array") or ()
        if 1 <= partner_id <= len(support_cards):
            support_id = support_cards[partner_id - 1]["support_card_id"]
            self.support_card_id = support_id
            support_card_dict = mdb.get_support_card_dict()
            if support_id not in support_card_dict:
                logger.warning(f"Could not find support_id {support_id}, attempting to force an update")
                support_card_dict = mdb.get_support_card_dict(force=True)
                if support_id not in support_card_dict:
                    logger.error(f"Could not find support_id {support_id} after forced update")
                else:
                    logger.info(f"Successfully found support_id {support_id}")

            support_data = support_card_dict.get(support_id)
            if support_data is not None:
                self.chara_id = support_data[3]
                self.support_card_type = constants.SUPPORT_CARD_TYPE_DICT.get(
                    (support_data[1], support_data[2])
                )
                self.img = _character_icon_url(self.chara_id)
        elif partner_id > 1000:
            self.chara_id = partner_id
            self.img = _character_icon_url(partner_id)
        else:
            scenario_id = chara_info["scenario_id"]
            chara_id = mdb.get_single_mode_unique_chara_dict().get(scenario_id, {}).get(partner_id)
            if chara_id is not None:
                self.chara_id = chara_id
                self.img = _character_icon_url(chara_id)
            else:
                logger.error(f"Could not find unique chara_id for partner_id {partner_id} in scenario {scenario_id}")

        self.bond, self.useful_bond, self.hint_bond, self.hint_useful_bond = self.calc_bonds()

    def add_effect_bonus_bond(self, bond):
        effects = self.chara_info.get("chara_effect_id_array") or ()
        # Add 2 extra bond when charming is active and the partner is a support card
        if self.partner_id <= 6 and 8 in effects:
            bond += 2
        # Add 2 extra bond when rising star is active and the partner is Akikawa
        elif self.partner_id == 102 and 9 in effects:
            bond += 2
        return bond

    def calc_bonds(self):
        bond = 0
        max_possible = min(100, 100 - self.starting_bond)
        if self.partner_id < 1000:
            add = 4 if self.partner_id <= 6 and self.support_card_type in ("group", "friend") else 7
            bond = self.add_effect_bonus_bond(bond + add)

        bond = min(bond, max_possible)

        hint_bond = bond + (5 if self.partner_id <= 6 else 0)
        hint_bond = min(self.add_effect_bonus_bond(hint_bond), max_possible) - bond

        return (
            max(bond, 0),
            max(self.calc_useful_bond(bond, self.starting_bond), 0),
            max(hint_bond, 0),
            max(self.calc_useful_bond(hint_bond, self.starting_bond + bond), 0),
        )

    def calc_useful_bond(self, amount, starting_bond):
        usefulness_cutoff = 80
        if self.partner_id <= 6:
            scenario_id = self.chara_info["scenario_id"]
            if self.support_card_id in (10094, 30160) and scenario_id == 6:
                usefulness_cutoff = 60  # Mei in Project L'Arc
            elif self.support_card_id in (10104, 30188) and scenario_id == 7:
                usefulness_cutoff = 60  # Ryoka in UAF
            elif self.support_card_type in ("group", "friend"):
                return 0
        elif self.partner_id <= 1000:
            # NPC bond never contributes to the Useful Bond comparison.
            return 0

        new_bond = min(amount + starting_bond, usefulness_cutoff)
        return max(new_bond - starting_bond, 0)


def _get_dataset_commands(data, dataset_key):
    dataset = data.get(dataset_key)
    if not isinstance(dataset, dict):
        return ()
    return dataset.get("command_info_array") or ()


def _carry_over_last_packet(data, last_data, modern):
    """Fill missing fields from the previous packet when safe to reuse."""
    if not last_data:
        return True

    if "reserved_race_array" not in data and "reserved_race_array" in last_data:
        data["reserved_race_array"] = last_data["reserved_race_array"]

    current_chara = data.get("chara_info") or {}
    previous_chara = last_data.get("chara_info") or {}
    if (
        "race_condition_array" not in data
        and "race_condition_array" in last_data
        and current_chara.get("turn") == previous_chara.get("turn")
    ):
        data["race_condition_array"] = last_data["race_condition_array"]

    if "home_info" not in data and "home_info" in last_data:
        # Wait for the new facility assignments before displaying
        # Grandmasters partners under a different turn or trainee.
        if modern and current_chara.get("scenario_id") == 5 and any(
            current_chara.get(key) != previous_chara.get(key)
            for key in ("scenario_id", "card_id", "turn", "start_time")
        ):
            return False
        data["home_info"] = last_data["home_info"]
    return True


def _build_merged_commands(data, turn, selected_preset):
    """Build merged command dicts from home_info and all scenario *_data_set blocks."""
    all_commands = {
        command["command_id"]: copy.deepcopy(command)
        for command in _get_dataset_commands(data, "home_info")
    }

    for key, value in data.items():
        if not (key.endswith("_data_set") and isinstance(value, dict)):
            continue
        for command in _get_dataset_commands(data, key):
            inc_dec = command.get("params_inc_dec_info_array")
            if inc_dec is None:
                continue
            target = all_commands.get(command["command_id"])
            if target is None or target.get("params_inc_dec_info_array") is None:
                continue
            target["params_inc_dec_info_array"] += inc_dec

    if "live_data_set" in data:
        for command in _get_dataset_commands(data, "live_data_set"):
            target = all_commands.get(command["command_id"])
            if target is not None:
                target["performance_inc_dec_info_array"] = command["performance_inc_dec_info_array"]

    arc_charas = {}
    if "arc_data_set" in data:
        arc_data = data["arc_data_set"]
        arc_charas = {chara["chara_id"]: chara for chara in arc_data.get("arc_rival_array", ())}
        for command in _get_dataset_commands(data, "arc_data_set"):
            target = all_commands.get(command["command_id"])
            if target is not None:
                target["add_global_exp"] = command["add_global_exp"]

        arc_beginning_or_overseas = not (3 <= turn < 37 or 44 <= turn < 61)
        if not arc_beginning_or_overseas:
            selection_info = arc_data.get("selection_info") or {}
            all_commands["ss_match"] = {
                "command_id": "ss_match",
                "params_inc_dec_info_array": (
                    list(selection_info.get("params_inc_dec_info_array") or ())
                    + list(selection_info.get("bonus_params_inc_dec_info_array") or ())
                ),
            }

        if selected_preset is not None:
            for row in selected_preset:
                if isinstance(row, RowTypes.LARC_STAR_GAUGE_GAIN.value):
                    row.disabled = arc_beginning_or_overseas
                    break

    if "onsen_data_set" in data:
        onsen_data = data["onsen_data_set"]
        for command in _get_dataset_commands(data, "onsen_data_set"):
            target = all_commands.get(command["command_id"])
            if target is not None:
                target["dig_info_array"] = command["dig_info_array"]

        assistant = onsen_data.get("assistant_command_info") or {}
        if assistant.get("is_enable") == 1:
            all_commands["pr_activities"] = {
                "command_id": "pr_activities",
                "params_inc_dec_info_array": (
                    list(assistant.get("params_inc_dec_info_array") or ())
                    + list(assistant.get("bonus_params_inc_dec_info_array") or ())
                ),
                "dig_info_array": list(assistant.get("dig_info_array") or ()),
            }

    if "breeders_data_set" in data:
        breeders = data["breeders_data_set"]
        team_by_chara = {
            member["chara_id"]: member
            for member in (breeders.get("team_member_info_array") or ())
        }
        for command in _get_dataset_commands(data, "breeders_data_set"):
            target = all_commands.get(command["command_id"])
            if target is None:
                continue
            target["turn"] = turn
            enriched_members = []
            for member in command.get("team_member_info_array") or ():
                member_copy = dict(member)
                roster_entry = team_by_chara.get(member["chara_id"])
                if roster_entry is not None:
                    member_copy["rank"] = roster_entry["rank"]
                    member_copy["exp"] = roster_entry["exp"]
                enriched_members.append(member_copy)
            target["team_member_info_array"] = enriched_members

    if "team_data_set" in data:
        for command in _get_dataset_commands(data, "team_data_set"):
            target = all_commands.get(command["command_id"])
            if target is None:
                continue
            target["guide_event_partner_array"] = command["guide_event_partner_array"]
            target["soul_event_partner_array"] = command["soul_event_partner_array"]
            target["sp_soul_event_partner_array"] = command.get("sp_soul_event_partner_array") or []

    return all_commands, arc_charas


def _extract_uaf_data(data, turn):
    """Extract UAF scenario state once per packet instead of per facility."""
    if "sport_data_set" not in data:
        return {
            "uaf_sport_ranks": {},
            "uaf_sport_gain": {},
            "uaf_sport_rank_total": {},
            "uaf_current_required_rank": {},
            "uaf_current_active_effects": {},
            "uaf_current_active_bonus": {},
            "uaf_sport_competition": {},
            "uaf_consultations_left": {},
        }

    sport_data = data["sport_data_set"]
    sport_levels = sport_data.get("training_array") or ()
    uaf_sport_rank = {item["command_id"]: item["sport_rank"] for item in sport_levels}

    uaf_effects = mdb.get_uaf_training_effects() or {}
    uaf_current_active_effects = {}
    uaf_current_active_bonus = 0
    for effect_id in sport_data.get("compe_effect_id_array") or ():
        value = uaf_effects.get(effect_id)
        if value is not None:
            uaf_current_active_effects[str(effect_id)[0]] = value
            uaf_current_active_bonus += value

    group_counts = {"1": 0, "2": 0, "3": 0}
    for competition in sport_data.get("competition_result_array") or ():
        if competition.get("result_state") == 1:
            for win_command_id in competition.get("win_command_id_array") or ():
                group = str(win_command_id)[1]
                if group in group_counts:
                    group_counts[group] += 1

    uaf_current_required_rank = -1
    required_ranks = mdb.get_uaf_required_rank_for_turn() or []
    required_ranks.sort(key=lambda row: row[0], reverse=True)
    for req_turn, req_rank in required_ranks:
        if turn <= req_turn:
            uaf_current_required_rank = req_rank

    uaf_sport_rank_total = {2100: 0, 2200: 0, 2300: 0}
    for command_id, rank in uaf_sport_rank.items():
        base = command_id - (command_id % 100)
        uaf_sport_rank_total[base] += rank

    gain_info_list = [
        (gain_info["command_id"], gain_info["gain_rank"])
        for sport_cmd in sport_data.get("command_info_array") or ()
        for gain_info in sport_cmd.get("gain_sport_rank_array") or ()
    ]
    gain_info_list.sort(key=lambda pair: pair[0] % 10)
    uaf_sport_gain = dict(gain_info_list)

    return {
        "uaf_sport_ranks": uaf_sport_rank,
        "uaf_sport_gain": uaf_sport_gain,
        "uaf_sport_rank_total": uaf_sport_rank_total,
        "uaf_current_required_rank": uaf_current_required_rank,
        "uaf_current_active_effects": uaf_current_active_effects,
        "uaf_current_active_bonus": uaf_current_active_bonus,
        "uaf_sport_competition": f"{group_counts['1']}/{group_counts['2']}/{group_counts['3']}",
        "uaf_consultations_left": len(sport_data.get("item_id_array") or ()),
    }


def _build_scheduled_races(data):
    reserved_races = data.get("reserved_race_array") or ()
    if not reserved_races:
        return []

    scheduled_races = []
    race_names = mdb.get_race_program_name_dict()
    for race_data in reserved_races[0].get("race_array") or ():
        program_data = mdb.get_program_id_data(race_data["program_id"])
        if not program_data:
            util.show_warning_box(
                "Unknown scheduled race",
                f"Could not get program data for program_id {race_data['program_id']}",
            )
            continue

        if program_data["base_program_id"] != 0:
            program_data = mdb.get_program_id_data(program_data["base_program_id"])
        if not program_data:
            util.show_warning_box(
                "Unknown scheduled race",
                f"Could not get program data for program_id {race_data['program_id']}",
            )
            continue

        s_turn = (
            24 * (race_data["year"] - 1)
            + 2 * (program_data["month"] - 1)
            + (program_data["half"] - 1)
            + 1
        )
        thumbnail_id = program_data.get("race_thumbnail_id")
        thumb_url = util.get_helper_artwork_url(f"race_banners/{thumbnail_id}.webp")
        scheduled_races.append({
            "turn": s_turn,
            "fans": program_data["need_fan_count"],
            "thumb_url": thumb_url,
            "name": race_names.get(program_data["id"], "Scheduled race"),
        })

    scheduled_races.sort(key=lambda race: race["turn"])
    return scheduled_races


def _extract_gff_data(data, command_info):
    if "cook_data_set" not in data:
        return {
            "gff_great_success": 0,
            "gff_success_point": 0,
            "gff_cooking_point": 0,
            "gff_tasting_thres": 0,
            "gff_tasting_great_thres": 0,
            "gff_vegetables": {},
            "gff_field_point": [0, 0],
        }

    cook_data = data["cook_data_set"]
    cook_info = cook_data["cook_info"]
    gff_cooking_point = cook_info["cooking_friends_power"]
    gff_success_point = cook_info["cooking_success_point"]
    gff_great_success = 100 if gff_success_point >= 1500 else mdb.get_cooking_success_rate(gff_cooking_point)
    gff_tasting_thres, gff_tasting_great_thres = mdb.get_cooking_tasting_success_thresholds(
        data["chara_info"]["turn"]
    )
    gff_field_point = [cook_info["care_point"], cook_data["care_point_gain_num"]]

    gff_vegetables = {
        veg_data["material_id"]: {
            "id": veg_data["material_id"],
            "count": veg_data["num"],
            "max": 0,
            "level": 0,
            "harvest": 0,
            "img": constants.GFF_VEG_ID_TO_IMG_ID[veg_data["material_id"]],
            "commands": {},
        }
        for veg_data in cook_data["material_info_array"]
    }

    for fac_data in cook_data["facility_info_array"]:
        veg_dict = gff_vegetables[fac_data["facility_id"]]
        veg_dict["level"] = fac_data["facility_level"]
        veg_dict["max"] = mdb.get_cooking_vegetable_max_count(veg_dict["id"], veg_dict["level"])

    for harvest_data in cook_data["material_harvest_info_array"]:
        gff_vegetables[harvest_data["material_id"]]["harvest"] = harvest_data["harvest_num"]

    for command_data in cook_data.get("command_material_care_info_array") or ():
        if command_data["command_type"] != 1:
            continue
        command_key = constants.COMMAND_ID_TO_KEY.get(command_data["command_id"])
        if command_key not in command_info:
            continue
        cur_harvest_info = []
        for harvest_info in command_data["material_harvest_info_array"]:
            veg_dict = gff_vegetables[harvest_info["material_id"]]
            entry = dict(harvest_info)
            entry["harvest_num"] -= veg_dict["harvest"]
            entry["img"] = veg_dict["img"]
            cur_harvest_info.append(entry)
        command_info[command_key]["material_harvest_info_array"] = cur_harvest_info

    return {
        "gff_great_success": gff_great_success,
        "gff_success_point": gff_success_point,
        "gff_cooking_point": gff_cooking_point,
        "gff_tasting_thres": gff_tasting_thres,
        "gff_tasting_great_thres": gff_tasting_great_thres,
        "gff_vegetables": gff_vegetables,
        "gff_field_point": gff_field_point,
    }


def _apply_post_scenario_command_updates(data, command_info):
    if "mecha_data_set" in data:
        for command_data in data["mecha_data_set"].get("command_info_array") or ():
            command_key = constants.COMMAND_ID_TO_KEY.get(command_data["command_id"])
            if command_key in command_info and "point_up_info_array" in command_data:
                command_info[command_key]["point_up_info_array"] = command_data["point_up_info_array"]

    if "pioneer_data_set" in data:
        dyi_data = data["pioneer_data_set"]
        for command_data in dyi_data.get("command_info_array") or ():
            command_key = constants.COMMAND_ID_TO_KEY.get(command_data["command_id"])
            if command_key in command_info and command_data.get("params_inc_dec_info_array") is not None:
                command_info[command_key]["params_inc_dec_info_array"] = command_data["params_inc_dec_info_array"]

        for point_gain_data in dyi_data.get("pioneer_point_gain_info_array") or ():
            command_key = constants.COMMAND_ID_TO_KEY.get(point_gain_data["command_id"])
            if command_key in command_info:
                command_info[command_key]["pioneer_point_gain_info_array"] = point_gain_data["gain_num"]

        ticket_key = constants.COMMAND_ID_TO_KEY[3101]
        home_commands = _get_dataset_commands(data, "home_info")
        if ticket_key in command_info and (
            not any(cmd["command_id"] == 3101 for cmd in home_commands)
            or any(cmd["command_id"] == 3101 and cmd["is_enable"] == 0 for cmd in home_commands)
        ):
            del command_info[ticket_key]


def _extract_mant_data(data):
    free_data = data.get("free_data_set") or {}
    chara_info = data.get("chara_info")
    uma_aptitudes = {}
    if chara_info:
        for key in (
            "proper_ground_turf",
            "proper_ground_dirt",
            "proper_distance_short",
            "proper_distance_mile",
            "proper_distance_middle",
            "proper_distance_long",
        ):
            uma_aptitudes[key] = chara_info[key]

    return {
        "races": data.get("race_condition_array", []),
        "uma_aptitudes": uma_aptitudes,
        "pick_up_item_info_array": free_data.get("pick_up_item_info_array") or [],
        "user_item_info_array": free_data.get("user_item_info_array") or [],
        "rival_race_info_array": free_data.get("rival_race_info_array") or [],
        "coin_num": free_data.get("coin_num", -1),
        "sale_value": free_data.get("sale_value", 0),
    }


def _build_modern_hint_details(portrait_name, support_card_id, support_hint_pools, hinted_skill_levels, acquired_skill_ids):
    hint_skills = []
    if support_card_id is not None:
        for pool_entry in support_hint_pools.get(support_card_id, ()):
            hinted_level = hinted_skill_levels.get(
                (pool_entry.get("group_id"), pool_entry.get("rarity")),
                0,
            )
            hint_skills.append({
                "name": pool_entry.get("name") or "Unknown skill",
                "granted_level": pool_entry.get("granted_level", 0),
                "hinted": hinted_level > 0,
                "hint_level": hinted_level,
                "acquired": pool_entry.get("skill_id") in acquired_skill_ids,
            })
        unavailable_message = "" if hint_skills else "No skill hint pool is available for this support."
    else:
        unavailable_message = "Skill hint pools are unavailable for NPCs."

    return {
        "title": portrait_name,
        "message": unavailable_message,
        "skills": hint_skills,
    }


class HelperTable:
    carrotjuicer = None
    selected_preset = None
    preset_dict = None

    def __init__(self, carrotjuicer):
        self.carrotjuicer = carrotjuicer
        self.preset_dict = {}
        self.selected_preset = None
        self.show_schedule_optimizer_button = False
        self.grand_live_suggestion = None
        self.preset_dict, self.selected_preset = self.carrotjuicer.threader.settings.get_helper_table_data()

    def update_presets(self, preset_dict, selected_preset):
        lock = getattr(self.carrotjuicer, "_helper_render_lock", None)
        if lock is not None:
            with lock:
                self.preset_dict = preset_dict
                self.selected_preset = selected_preset
                self._missing_preset_names = set()
        else:
            self.preset_dict = preset_dict
            self.selected_preset = selected_preset
            self._missing_preset_names = set()
        if hasattr(self.carrotjuicer, "request_helper_refresh"):
            self.carrotjuicer.request_helper_refresh()
        elif self.carrotjuicer.last_helper_data and self.carrotjuicer.browser and self.carrotjuicer.browser.alive():
            self.carrotjuicer.update_helper_table(self.carrotjuicer.last_helper_data)

    def _resolve_preset(self, preset_name, settings):
        preset_dict = getattr(self, "preset_dict", None) or {}
        if preset_name in preset_dict:
            return preset_dict[preset_name]
        missing = getattr(self, "_missing_preset_names", None)
        if missing is not None and preset_name in missing:
            return self.selected_preset
        resolved = settings.get_preset_with_name(preset_name)
        if resolved.name != preset_name:
            if missing is None:
                self._missing_preset_names = {preset_name}
            else:
                missing.add(preset_name)
        return resolved

    def _select_preset_for_scenario(self, scenario_id):
        settings = self.carrotjuicer.threader.settings
        if settings["training_helper_table_scenario_presets_enabled"]:
            scenario_preset = settings["training_helper_table_scenario_presets"].get(str(scenario_id))
            if scenario_preset and self.selected_preset.name != scenario_preset:
                self.selected_preset = self._resolve_preset(scenario_preset, settings)
        else:
            general_preset = settings["training_helper_table_preset"]
            if self.selected_preset.name != general_preset:
                self.selected_preset = self._resolve_preset(general_preset, settings)

    def create_helper_elements(self, data, last_data) -> str:
        """Creates the helper elements for the given response packet."""
        self.show_schedule_optimizer_button = False
        self.grand_live_suggestion = None
        modern = self.carrotjuicer.get_helper_ui_mode() == self.carrotjuicer.HELPER_UI_MODERN

        if not _carry_over_last_packet(data, last_data, modern):
            return None
        if "home_info" not in data:
            return None

        chara_info = data["chara_info"]
        card_id = chara_info["card_id"]
        chara_id = int(str(card_id)[:4])
        turn = chara_info["turn"]
        scenario_id = chara_info["scenario_id"]
        energy = chara_info["vital"]
        max_energy = chara_info["max_vital"]
        fans = chara_info["fans"]
        skillpt = chara_info["skill_point"]

        if modern and scenario_id == 3:
            self.grand_live_suggestion = self.carrotjuicer.grand_live_suggester.rank(
                data, mdb.get_gl_square_dict()
            )
            if self.grand_live_suggestion:
                self.grand_live_suggestion["point_icons"] = util.get_gl_token_dict()

        # Select the active scenario preset before scenario command hooks or
        # extension enrichment inspect self.selected_preset.
        self._select_preset_for_scenario(scenario_id)

        all_commands, arc_charas = _build_merged_commands(data, turn, self.selected_preset)

        venus_data = data.get("venus_data_set")
        if scenario_id != 5 or not isinstance(venus_data, dict):
            venus_data = {}
        gm_training_offers, gm_action_fragments = grand_masters.fragment_offers(venus_data)
        active_wisdom = grand_masters.active_wisdom_ids(venus_data, turn)

        eval_dict = {}
        for eval_data in chara_info.get("evaluation_info_array") or ():
            try:
                partner_id = eval_data.get("training_partner_id", eval_data.get("target_id"))
                if type(partner_id) is int and partner_id > 0:
                    eval_dict[partner_id] = TrainingPartner(partner_id, eval_data["evaluation"], chara_info)
            except Exception as exc:
                logger.error(f"Error while creating TrainingPartner: {exc}")

        unique_skill_warning = get_unique_skill_warning(chara_id, scenario_id, turn, fans, eval_dict)

        chara_name_dict = {}
        if modern:
            try:
                chara_name_dict = mdb.get_chara_name_dict()
            except Exception as exc:
                logger.error(f"Could not load character names for modern helper: {exc}")

        gm_portraits = {}
        if modern and scenario_id == 5:
            gm_portraits = grand_masters.training_portraits(
                venus_data,
                chara_info,
                mdb.get_single_mode_unique_chara_dict().get(5, {}),
                chara_name_dict,
            )

        team_eval_dict = {}
        if "team_data_set" in data:
            team_eval_dict = {
                entry["target_id"]: entry
                for entry in (data["team_data_set"].get("evaluation_info_array") or ())
                if "target_id" in entry
            }

        acquired_skill_ids = set()
        hinted_skill_levels = {}
        support_hint_pools = {}
        if modern:
            for skill in chara_info.get("skill_array") or ():
                skill_id = skill.get("skill_id")
                if skill_id is None:
                    continue
                acquired_skill_ids.add(skill_id)
                acquired_skill_ids.update(mdb.get_prerequisite_skill_ids(skill_id))

            hinted_skill_levels = {
                (tip.get("group_id"), tip.get("rarity")): tip.get("level", 0)
                for tip in (chara_info.get("skill_tips_array") or ())
                if tip.get("group_id") is not None and tip.get("rarity") is not None
            }
            try:
                support_hint_pools = mdb.get_support_hint_pool_dict()
            except Exception as exc:
                logger.error(f"Could not load support hint pools for modern helper: {exc}")

        # Hoist loop-invariant scenario lookups outside the per-facility loop.
        uaf_data = _extract_uaf_data(data, turn)
        support_cards = chara_info.get("support_card_array") or ()
        support_card_dict = mdb.get_support_card_dict()
        chara_effects = set(chara_info.get("chara_effect_id_array") or ())
        passion_zone_dict = None
        has_ssr_casino_drive = (
            "breeders_data_set" in data
            and any(card.get("support_card_id") == 30290 for card in support_cards)
        )
        arc_eval_by_target = {}
        arc_eval_by_chara = {}
        if "arc_data_set" in data:
            for partner_data in data["arc_data_set"].get("evaluation_info_array") or ():
                arc_eval_by_target[partner_data["target_id"]] = partner_data["chara_id"]
                arc_eval_by_chara[partner_data["chara_id"]] = partner_data["target_id"]

        hint_partners = []
        command_info = {}
        for command in all_commands.values():
            command_id = command["command_id"]
            if command_id not in constants.COMMAND_ID_TO_KEY:
                continue

            gained_stats = {stat_type: 0 for stat_type in _STAT_KEYS}
            gained_skillpt = 0
            gained_energy = 0
            for param in command.get("params_inc_dec_info_array") or ():
                target_type = param["target_type"]
                if target_type < 6:
                    gained_stats[constants.TARGET_TYPE_TO_KEY[target_type]] += param["value"]
                elif target_type == 30:
                    gained_skillpt += param["value"]
                elif target_type == 10:
                    gained_energy += param["value"]

            if command_id == "ss_match":
                command["training_partner_array"] = [
                    arc_eval_by_chara[chara["chara_id"]]
                    for chara in data["arc_data_set"]["selection_info"]["selection_rival_info_array"]
                ]

            tips_partner_list = command.get("tips_event_partner_array") or ()
            tips_partner_set = set(tips_partner_list)
            num_hints = len(tips_partner_list)
            if num_hints:
                hint_partners.extend(tips_partner_list)

            unity_sets = None
            if modern and "team_data_set" in data:
                unity_sets = (
                    set(command.get("guide_event_partner_array") or ()),
                    set(command.get("soul_event_partner_array") or ()),
                    set(command.get("sp_soul_event_partner_array") or ()),
                )

            tip_gains_total = [0]
            tip_gains_useful = [0]
            bond_gains_total = [0]
            bond_gains_useful = [0]
            partner_count = 0
            useful_partner_count = 0
            rainbow_count = 0
            riko_count = 0
            partner_views = []

            for training_partner_id in command.get("training_partner_array") or ():
                partner_count += 1
                training_partner = eval_dict.get(training_partner_id)
                gm_portrait = gm_portraits.get(training_partner_id)
                if training_partner is None:
                    if gm_portrait:
                        partner_views.append({**gm_portrait, "show_bond": False})
                    continue

                partner_is_rainbow = False
                if 1 <= training_partner_id <= len(support_cards):
                    support_id = support_cards[training_partner_id - 1]["support_card_id"]
                    support_data = support_card_dict.get(support_id)
                    if support_data is not None:
                        support_card_type = mdb.get_support_card_type(support_data)

                        # Count friend cards as useful only for scenario-linked friends.
                        if (
                            support_card_type != "friend"
                            or (support_id == 30160 and scenario_id == 6)
                            or (support_id == 30052 and scenario_id == 3)
                            or (support_id == 30188 and scenario_id == 7)
                        ):
                            useful_partner_count += 1

                        if (
                            support_card_type not in ("group", "friend")
                            and training_partner.starting_bond >= 80
                            and command_id in constants.SUPPORT_TYPE_TO_COMMAND_IDS[support_card_type]
                        ):
                            partner_is_rainbow = True
                        elif support_card_type == "group":
                            if passion_zone_dict is None:
                                passion_zone_dict = util.get_group_support_id_to_passion_zone_effect_id_dict()
                            if passion_zone_dict.get(support_id) in chara_effects:
                                partner_is_rainbow = True
                        elif support_card_type != "friend" and grand_masters.BYERLEY_TURK in active_wisdom:
                            partner_is_rainbow = True

                        if partner_is_rainbow:
                            rainbow_count += 1

                    if support_id in (30036, 10060):
                        riko_count = 1
                elif training_partner_id > 1000:
                    useful_partner_count += 1

                is_hint_source = training_partner_id in tips_partner_set
                if is_hint_source:
                    tip_gains_total.append(training_partner.hint_bond)
                    tip_gains_useful.append(training_partner.hint_useful_bond)

                bond_gains_total.append(training_partner.bond)
                bond_gains_useful.append(training_partner.useful_bond)

                if not modern:
                    continue

                unity_display = get_modern_unity_partner_state(
                    training_partner_id, command, team_eval_dict, unity_sets=unity_sets
                )
                partner_is_support = (
                    isinstance(training_partner_id, int)
                    and 1 <= training_partner_id <= 6
                    and training_partner.support_card_id is not None
                )
                show_director = (
                    training_partner_id == 102
                    and unique_skill_warning
                    and unique_skill_warning["director_bond"] < unique_skill_warning["director_bond_required"]
                )
                if not (partner_is_support or unity_display["show_npc"] or show_director or gm_portrait):
                    continue

                portrait = gm_portrait or {
                    "name": chara_name_dict.get(training_partner.chara_id) or f"Partner {training_partner_id}",
                    "img": training_partner.img,
                }
                hint_details = (
                    _build_modern_hint_details(
                        portrait["name"],
                        training_partner.support_card_id,
                        support_hint_pools,
                        hinted_skill_levels,
                        acquired_skill_ids,
                    )
                    if is_hint_source
                    else None
                )
                partner_views.append({
                    **portrait,
                    "bond": training_partner.starting_bond,
                    "show_bond": training_partner_id < 100 or (training_partner_id == 102 and scenario_id != 6),
                    "hint": is_hint_source,
                    "hint_details": hint_details,
                    "rainbow": partner_is_rainbow,
                    "unity": unity_display["unity"],
                    "near_ready": unity_display["near_ready"],
                    "unity_charge": unity_display["unity_charge"],
                    "spirit_burst": unity_display["spirit_burst"],
                    "extreme_burst": unity_display["extreme_burst"],
                })

            unity_partner_count = 0
            useful_unity_partner_count = 0
            spirit_burst_partner_count = 0
            extreme_spirit_burst_partner_count = 0
            unity_near_explode_partner_count = 0
            if "team_data_set" in data:
                for partner_id in command.get("guide_event_partner_array") or ():
                    entry = team_eval_dict.get(partner_id)
                    if entry and entry.get("soul_event_state") == 0:
                        useful_unity_partner_count += 1
                    if entry and entry.get("soul_threshold_id") == 4:
                        unity_near_explode_partner_count += 1
                    unity_partner_count += 1
                spirit_burst_partner_count = len(command.get("soul_event_partner_array") or ())
                extreme_spirit_burst_partner_count = len(command.get("sp_soul_event_partner_array") or ())
                unity_partner_count += spirit_burst_partner_count + extreme_spirit_burst_partner_count

            total_bond = sum(bond_gains_total)
            useful_bond = sum(bond_gains_useful)
            if grand_masters.GODOLPHIN_BARB in active_wisdom:
                total_bond += sum(tip_gains_total)
                useful_bond += sum(tip_gains_useful)
            else:
                total_bond += max(tip_gains_total)
                useful_bond += max(tip_gains_useful)

            gl_tokens = {token_type: 0 for token_type in constants.GL_TOKEN_LIST}
            if "live_data_set" in data:
                for token_data in command.get("performance_inc_dec_info_array") or ():
                    gl_tokens[constants.GL_TOKEN_LIST[token_data["performance_type"] - 1]] += token_data["value"]

            arc_gauge_gain = 0
            arc_aptitude_gain = 0
            if "arc_data_set" in data:
                arc_aptitude_gain += command.get("add_global_exp", 0)
                for partner_id in command.get("training_partner_array") or ():
                    arc_chara_id = arc_eval_by_target.get(partner_id)
                    if arc_chara_id in arc_charas:
                        arc_gauge_gain += min(1 + rainbow_count, 3 - arc_charas[arc_chara_id]["rival_boost"])

                if command_id == "ss_match":
                    selection_list = data["arc_data_set"]["selection_info"]["selection_rival_info_array"]
                    partner_count = len(selection_list)
                    useful_partner_count = partner_count
                    for rival in selection_list:
                        effect_type = arc_charas[rival["chara_id"]]["selection_peff_array"][0]["effect_group_id"]
                        if effect_type in (3, 4, 5):
                            gained_energy += 20
                        elif effect_type == 6:
                            arc_gauge_gain += 3
                        elif effect_type == 7:
                            arc_aptitude_gain += 50

            gained_energy = min(gained_energy, max_energy - energy)

            onsen_points_gain = (
                sum(dig_info["dig_value"] for dig_info in (command.get("dig_info_array") or ()))
                if "onsen_data_set" in data and "dig_info_array" in command
                else 0
            )
            team_member_info_array = (
                command.get("team_member_info_array", []) if "breeders_data_set" in data else {}
            )
            spirit_id, spirit_boost = gm_training_offers.get(command_id, (None, False))

            entry = {
                "scenario_id": scenario_id,
                "current_stats": chara_info.get(constants.COMMAND_ID_TO_KEY[command_id], 0),
                "level": command.get("level", 0),
                "partner_count": partner_count,
                "useful_partner_count": useful_partner_count,
                "failure_rate": command.get("failure_rate", 0),
                "gained_stats": gained_stats,
                "gained_skillpt": gained_skillpt,
                "num_hints": num_hints,
                "total_bond": total_bond,
                "useful_bond": useful_bond,
                "gained_energy": gained_energy,
                "rainbow_count": rainbow_count,
                "gm_fragment": spirit_id,
                "gm_fragment_double": spirit_boost,
                "gl_tokens": gl_tokens,
                "arc_gauge_gain": arc_gauge_gain,
                "arc_aptitude_gain": arc_aptitude_gain,
                "uaf_sport_gain": uaf_data["uaf_sport_gain"],
                "onsen_points_gain": onsen_points_gain,
                "unity_partner_count": unity_partner_count,
                "useful_unity_partner_count": useful_unity_partner_count,
                "spirit_burst_partner_count": spirit_burst_partner_count,
                "extreme_spirit_burst_partner_count": extreme_spirit_burst_partner_count,
                "team_member_info_array": team_member_info_array,
                "has_ssr_casino_drive": has_ssr_casino_drive,
                "turn": turn,
                "unity_near_explode_partner_count": unity_near_explode_partner_count,
                "riko_count": riko_count,
            }
            if modern:
                entry["partners"] = partner_views
            command_info[constants.COMMAND_ID_TO_KEY[command_id]] = entry

        scheduled_races = _build_scheduled_races(data)
        gl_stats = data["live_data_set"]["live_performance_info"] if "live_data_set" in data else {}

        arc_aptitude_points = 0
        arc_expectation_gauge = 0
        arc_supporter_points = 0
        if "arc_data_set" in data:
            arc_info = data["arc_data_set"]["arc_info"]
            arc_aptitude_points = arc_info["global_exp"]
            arc_expectation_gauge = arc_info["approval_rate"]
            arc_supporter_points = arc_charas[chara_id]["approval_point"]

        gff_data = _extract_gff_data(data, command_info)
        _apply_post_scenario_command_updates(data, command_info)
        mant_data = _extract_mant_data(data)

        self.carrotjuicer.runtime_extensions.enrich_training_commands(data, command_info)

        main_info = {
            "turn": turn,
            "scenario_id": scenario_id,
            "energy": energy,
            "max_energy": max_energy,
            "fans": fans,
            "unique_skill_warning": unique_skill_warning,
            "skillpt": skillpt,
            "scheduled_races": scheduled_races,
            "gl_stats": gl_stats,
            "hint_partners": hint_partners,
            "arc_aptitude_points": arc_aptitude_points,
            "arc_expectation_gauge": arc_expectation_gauge,
            "arc_supporter_points": arc_supporter_points,
            "uaf_sport_ranks": uaf_data["uaf_sport_ranks"],
            "uaf_sport_rank_total": uaf_data["uaf_sport_rank_total"],
            "uaf_current_required_rank": uaf_data["uaf_current_required_rank"],
            "uaf_current_active_effects": uaf_data["uaf_current_active_effects"],
            "uaf_current_active_bonus": uaf_data["uaf_current_active_bonus"],
            "uaf_sport_competition": uaf_data["uaf_sport_competition"],
            "uaf_consultations_left": uaf_data["uaf_consultations_left"],
            **gff_data,
            "eval_dict": eval_dict,
            "all_commands": all_commands,
            **mant_data,
        }
        if scenario_id == 5:
            main_info.update(grand_masters.insight_tree(venus_data, chara_name_dict, active_wisdom))
            main_info["gm_action_fragments"] = gm_action_fragments
        if modern:
            main_info.update({
                "scenario_name": constants.SCENARIO_DICT.get(scenario_id, f"Scenario {scenario_id}"),
                "trainee_name": chara_name_dict.get(chara_id, f"Character {chara_id}"),
                "motivation": constants.MOTIVATION_DICT.get(chara_info.get("motivation"), "Unknown"),
                "stats": {
                    stat: chara_info.get(stat, 0)
                    for stat in ("speed", "stamina", "power", "guts", "wiz")
                },
                "g1_races": get_modern_g1_races(mant_data["races"]),
            })

        self.show_schedule_optimizer_button = self.selected_preset.show_schedule_optimizer_button(main_info)
        if modern:
            self.carrotjuicer.runtime_extensions.enrich_dashboard(data, main_info)
            return self.selected_preset.generate_modern_overlay(main_info, command_info)
        return self.selected_preset.generate_overlay(main_info, command_info)
