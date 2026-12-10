"""Grandmasters helper data for one training turn."""

DARLEY_ARABIAN = 9040
GODOLPHIN_BARB = 9041
BYERLEY_TURK = 9042
GODDESS_NAMES = {
    DARLEY_ARABIAN: "Darley Arabian",
    GODOLPHIN_BARB: "Godolphin Barb",
    BYERLEY_TURK: "Byerley Turk",
}
GODDESS_COLORS = {
    DARLEY_ARABIAN: "red",
    GODOLPHIN_BARB: "blue",
    BYERLEY_TURK: "yellow",
}
INSIGHT_TREE_GODDESS_ORDER = (BYERLEY_TURK, DARLEY_ARABIAN, GODOLPHIN_BARB)
# active_effect_group_id in single_mode_venus_crystal_group.
WISDOM_GROUPS = {DARLEY_ARABIAN: 401, GODOLPHIN_BARB: 411, BYERLEY_TURK: 421}
ACTION_NAMES = {7: "Rest", 3: "Recreation", 4: "Race"}
GODDESSES_SUPPORT_ID = 30137

# Each bank of bundled icons has six stat types and two unused IDs.
FRAGMENT_COLORS = ("Red", "Blue", "Yellow")
FRAGMENT_STATS = ("Speed", "Stamina", "Power", "Guts", "Wit", "Skill Pts")

_SUPPORT_CARD_SLOTS = 6
_TRAINING_COMMAND_TYPE = 1
_TREE_SLOT_COUNT = 15
_FRAGMENT_SLOT_COUNT = 8
_CRYSTAL_SLOT_END = 14
_READY_WISDOM_INDEX = 14


def fragment_label(fragment_id, kind):
    if fragment_id == 0:
        return "Empty slot"
    color, stat = divmod(fragment_id - 1, 8)
    if 0 <= color < len(FRAGMENT_COLORS) and stat < len(FRAGMENT_STATS):
        return f"{FRAGMENT_COLORS[color]} {FRAGMENT_STATS[stat]} {kind}"
    return f"{kind.title()} {fragment_id}"


def _packet_rows(data, key):
    return (row for row in data.get(key) or () if isinstance(row, dict))


def _training_icon(chara_id):
    return f"/training-helper/assets/chr_icon_training_{chara_id}.png"


def training_portraits(data, chara_info, unique_characters, chara_names):
    """Identify partners by the IDs used in a facility's training_partner_array."""
    partner_for_target = {
        row["target_id"]: row["training_partner_id"]
        for row in _packet_rows(chara_info, "evaluation_info_array")
        if "target_id" in row and "training_partner_id" in row
    }
    reported = {}
    for row in _packet_rows(data, "evaluation_info_array"):
        target = row.get("target_id")
        partner = partner_for_target.get(target, target)
        chara = row.get("chara_id")
        if type(partner) is int and partner > _SUPPORT_CARD_SLOTS and type(chara) is int:
            reported.setdefault(partner, set()).add(chara)

    # A command can also contain the raw character ID or a scenario NPC ID
    # from single_mode_unique_chara. A turn-specific identity takes precedence.
    identities = {chara: {chara} for chara in GODDESS_NAMES}
    identities.update({
        partner: {chara}
        for partner, chara in unique_characters.items()
        if chara in GODDESS_NAMES
    })
    identities.update(reported)
    portraits = {}
    for partner, members in identities.items():
        if not members.issubset(GODDESS_NAMES):
            continue
        if len(members) == 1:
            chara = next(iter(members))
            name = chara_names.get(chara) or GODDESS_NAMES[chara]
        else:
            name, chara = "Three Goddesses", DARLEY_ARABIAN
        portraits[partner] = {"name": name, "img": _training_icon(chara)}

    # The equipped group has one training assignment and one bond gauge.
    for index, card in enumerate(chara_info.get("support_card_array") or (), start=1):
        if isinstance(card, dict) and card.get("support_card_id") == GODDESSES_SUPPORT_ID:
            position = card.get("position")
            slot = position if type(position) is int else index
            portraits[slot] = {
                "name": "Progenitors and Guides",
                "img": _training_icon(DARLEY_ARABIAN),
            }
    return portraits


def active_wisdom_ids(data, turn):
    active = set()
    has_numeric_turn = type(turn) is int
    for row in _packet_rows(data, "venus_spirit_active_effect_info_array"):
        chara_id = row.get("chara_id")
        if chara_id not in WISDOM_GROUPS:
            continue
        # Older packets may identify the active effect only by its goddess.
        group = row.get("effect_group_id")
        if group is not None and group != WISDOM_GROUPS[chara_id]:
            continue
        begin, end = row.get("begin_turn"), row.get("end_turn")
        if has_numeric_turn:
            if type(begin) is int and begin and turn < begin:
                continue
            if type(end) is int and end and turn > end:
                continue
        active.add(chara_id)
    return active


def fragment_offers(data):
    training = {}
    actions = {}
    for row in _packet_rows(data, "venus_chara_command_info_array"):
        fragment_id = row.get("spirit_id")
        if type(fragment_id) is not int or fragment_id <= 0:
            continue
        double = row.get("is_boost") == 1
        # Legacy packets can identify training by command_id alone. Other
        # actions share command IDs and must be distinguished by command_type.
        command_type = row.get("command_type", _TRAINING_COMMAND_TYPE)
        if command_type == _TRAINING_COMMAND_TYPE:
            training[row.get("command_id")] = (fragment_id, double)
        elif command_type in ACTION_NAMES:
            actions[command_type] = {
                "action": ACTION_NAMES[command_type],
                "fragment_id": fragment_id,
                "double": double,
            }
    return training, [actions[key] for key in ACTION_NAMES if key in actions]


def insight_tree(data, chara_names, active):
    # An explicit empty array describes an empty tree. Missing data is common
    # on partial responses and should not be displayed as eight empty slots.
    slots = None
    if data.get("spirit_info_array") is not None:
        slots = [0] * _TREE_SLOT_COUNT
        for row in _packet_rows(data, "spirit_info_array"):
            slot, spirit = row.get("spirit_num"), row.get("spirit_id")
            if type(slot) is int and 1 <= slot <= _TREE_SLOT_COUNT and type(spirit) is int and spirit >= 0:
                slots[slot - 1] = spirit

    levels = {
        row["chara_id"]: row["venus_level"]
        for row in _packet_rows(data, "venus_chara_info_array")
        if row.get("chara_id") in GODDESS_NAMES and type(row.get("venus_level")) is int
    }
    goddesses = [
        {
            "name": chara_names.get(chara_id) or GODDESS_NAMES[chara_id],
            "color": GODDESS_COLORS[chara_id],
            "level": levels.get(chara_id),
            "active": chara_id in active,
        }
        for chara_id in INSIGHT_TREE_GODDESS_ORDER
        if chara_id in levels or chara_id in active
    ]
    # The final slot holds a goddess ID. It can linger in the packet on
    # the turn her wisdom is activated.
    ready_id = slots[_READY_WISDOM_INDEX] if slots else 0
    ready = None
    if ready_id in GODDESS_NAMES and not active:
        ready = {
            "name": chara_names.get(ready_id) or GODDESS_NAMES[ready_id],
            "color": GODDESS_COLORS[ready_id],
        }
    return {
        "gm_fragments": slots[:_FRAGMENT_SLOT_COUNT] if slots else None,
        "gm_crystals": slots[_FRAGMENT_SLOT_COUNT:_CRYSTAL_SLOT_END] if slots else None,
        "gm_wisdom_ready": ready,
        "gm_goddesses": goddesses,
    }
