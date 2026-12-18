"""Project the installed Global master into GlobalSim mechanics and Bashin display metadata."""

from __future__ import annotations

from contextlib import closing
import itertools
import json
import os
from pathlib import Path
import re
import sqlite3
import threading

NORMAL_SKILL_ID_MIN = 200000


NORMAL_SKILL_ID_MAX = 899999


UNIQUE_SKILL_ID_MIN = 100000


UNIQUE_SKILL_ID_MAX = 199999


INHERITED_SKILL_ID_MIN = 900000


INHERITED_SKILL_ID_MAX = 999999


UNIQUE_SKILL_CATEGORY = 5


SKILL_KIND_NORMAL = "normal"


SKILL_KIND_UNIQUE = "unique"


SKILL_KIND_INHERITED_UNIQUE = "inheritedUnique"


EFFECT_TYPES = {
    1: "passiveSpeed",
    2: "passiveStamina",
    3: "passivePower",
    4: "passiveGuts",
    5: "passiveWisdom",
    6: "oonige",
    8: "vision",
    13: "strategyDisruption",
    9: "heal",
    10: "startMultiply",
    14: "startAdd",
    21: "currentSpeed",
    22: "speedWithDecel",
    27: "targetSpeed",
    28: "laneChangeSpeed",
    29: "temptationRate",
    31: "acceleration",
    35: "fixLane",
    37: "invokeRare",
}


EFFECT_DISPLAY_NAMES = {
    "targetSpeed": "Target Speed",
    "speedWithDecel": "Speed With Decel",
    "currentSpeed": "Current Speed",
    "acceleration": "Acceleration",
    "heal": "Stamina",
    "laneChangeSpeed": "Lane Change Speed",
    "passiveSpeed": "Passive Speed",
    "passiveStamina": "Passive Stamina",
    "passivePower": "Passive Power",
    "passiveGuts": "Passive Guts",
    "passiveWisdom": "Passive Wisdom",
    "temptationRate": "Temptation Rate",
    "startMultiply": "Start Multiply",
    "startAdd": "Start Add",
    "fixLane": "Fix Lane",
    "oonige": "Runaway",
    "invokeRare": "Invoke Rare",
}


CONDITION_PATTERN = re.compile(
    r"([A-Za-z0-9_]+)(==|!=|>=|<=|>|<)(-?\d+(?:\.\d+)?)"
)


class PipelineError(RuntimeError):
    pass


def is_candidate_row(row: dict) -> bool:
    skill_id = int(row["id"])
    category = row.get("skill_category")
    return (
        NORMAL_SKILL_ID_MIN <= skill_id <= NORMAL_SKILL_ID_MAX
        or (
            UNIQUE_SKILL_ID_MIN <= skill_id <= UNIQUE_SKILL_ID_MAX
            and category == UNIQUE_SKILL_CATEGORY
        )
        or (
            INHERITED_SKILL_ID_MIN <= skill_id <= INHERITED_SKILL_ID_MAX
            and category == UNIQUE_SKILL_CATEGORY
        )
    )


def classify_skill_kind(row: dict) -> str:
    skill_id = int(row["id"])
    if row.get("unique_skill_id_1") or row.get("unique_skill_id_2"):
        return SKILL_KIND_INHERITED_UNIQUE
    if INHERITED_SKILL_ID_MIN <= skill_id <= INHERITED_SKILL_ID_MAX:
        return SKILL_KIND_INHERITED_UNIQUE
    if UNIQUE_SKILL_ID_MIN <= skill_id <= UNIQUE_SKILL_ID_MAX:
        return SKILL_KIND_UNIQUE
    if 300000 <= skill_id < 400000 and not row.get("is_general_skill", 1):
        return SKILL_KIND_UNIQUE
    return SKILL_KIND_NORMAL


def parse_condition_logic(value) -> list[list[dict]]:
    if not value:
        return []
    result = []
    for raw_or_block in str(value).split("@"):
        raw_or_block = raw_or_block.strip()
        if not raw_or_block:
            continue
        conditions = []
        for raw_condition in raw_or_block.split("&"):
            raw_condition = raw_condition.strip()
            if not raw_condition:
                continue
            match = CONDITION_PATTERN.fullmatch(raw_condition)
            if not match:
                raise PipelineError(f"Unsupported condition syntax: {raw_condition!r}")
            condition_type, operator, raw_number = match.groups()
            number = float(raw_number)
            if not number.is_integer():
                raise PipelineError(
                    f"Non-integer condition value is unsupported: {raw_condition!r}"
                )
            conditions.append(
                {"type": condition_type, "operator": operator, "value": int(number)}
            )
        if conditions:
            result.append(conditions)
    return result


def globalsim_skill(row, level_modifiers):
    """Keep native fixed-point values, targets and alternative activation conditions."""
    alternatives = []
    for branch in (1, 2):
        condition = (row.get(f"condition_{branch}") or "").strip()
        if not condition or condition == "0":
            continue
        pre = (row.get(f"precondition_{branch}") or "").strip()
        effects = []
        for slot in (1, 2, 3):
            suffix = f"{branch}_{slot}"
            kind = row.get(f"ability_type_{suffix}")
            if not kind:
                continue
            effect = dict(
                type=kind, target=row[f"target_type_{suffix}"],
                targetValue=row[f"target_value_{suffix}"],
                additionalActivate=row[f"additional_activate_type_{suffix}"],
                valueUsage=row[f"ability_value_usage_{suffix}"],
                modifier=row[f"float_ability_value_{suffix}"],
            )
            if row.get(f"ability_value_level_usage_{suffix}") == 1 and kind in level_modifiers:
                effect["levelModifiers"] = level_modifiers[kind]
            effects.append(effect)
        if effects:
            alternatives.append(dict(
                condition=condition, precondition="" if pre == "0" else pre,
                baseDuration=row[f"float_ability_time_{branch}"],
                durationUsage=row[f"ability_time_usage_{branch}"],
                cooldown=row[f"float_cooldown_time_{branch}"], effects=effects,
            ))
    return dict(
        rarity=row["rarity"], wisdomCheck=row["activate_lot"], priority=0,
        tags=[int(t) for t in str(row.get("tag_id") or "").split("/") if t.strip().isdigit()],
        alternatives=alternatives, isGeneralSkill=bool(row.get("is_general_skill")),
    )


def display_activation(alternative):
    effects = [
        dict(type=EFFECT_TYPES[e["type"]], value=e["modifier"], additional=e["additionalActivate"])
        for e in alternative["effects"] if e["type"] in EFFECT_TYPES
    ]
    return dict(
        conditions=format_condition_blocks(parse_condition_logic(alternative["condition"])),
        preconditions=format_condition_blocks(parse_condition_logic(alternative["precondition"])),
        effects=format_effects(effects, alternative["baseDuration"] / 10000),
        effectTypes=structured_effect_types(effects),
    )


EFFECT_NAMES = {
    **{k: v for k, v in EFFECT_DISPLAY_NAMES.items() if k != "invokeRare"},
    "speedWithDecel": "Current Speed",
    "vision": "Vision",
    "strategyDisruption": "Strategy Disruption",
}


def compact_value(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def format_condition_blocks(blocks):
    if not isinstance(blocks, list) or not blocks:
        return ""

    formatted_blocks = []
    for block in blocks:
        if not isinstance(block, list):
            continue
        parts = []
        for condition in block:
            if not isinstance(condition, dict):
                continue
            condition_type = condition.get("type")
            operator = condition.get("operator")
            value = condition.get("value")
            if condition_type and operator is not None and value is not None:
                parts.append(f"{condition_type}{operator}{compact_value(value)}")
        if parts:
            formatted_blocks.append(" & ".join(parts))

    return " OR ".join(formatted_blocks)


def format_effects(effects, duration):
    parts = []
    for effect in effects or []:
        if not isinstance(effect, dict):
            continue
        effect_type = effect.get("type")
        if not effect_type:
            continue
        name = EFFECT_NAMES.get(effect_type, effect_type)
        value = effect.get("value")
        text = name if value is None else f"{name} {compact_value(value)}"
        if effect.get("additional"):
            text += " +"
        parts.append(text)

    if duration is not None:
        try:
            duration_value = float(duration)
            parts.append(f"Duration {compact_value(duration_value)}" if duration_value > 0 else "Instant")
        except (TypeError, ValueError):
            pass

    return ", ".join(parts)


def structured_effect_types(effects):
    result = []
    seen = set()
    for effect in effects or []:
        if not isinstance(effect, dict):
            continue
        effect_type = effect.get("type")
        if not effect_type or effect_type in seen:
            continue
        seen.add(effect_type)
        result.append(effect_type)
    return result

_SNAPSHOT_CACHE_VERSION = 2


def _build_families(catalog: dict[int, dict]) -> dict[int, tuple[dict, tuple[tuple[int, tuple[dict, ...]], ...]]]:
    grouped: dict[int, list[dict]] = {}
    for record in catalog.values():
        if record["group_rate"] > 0 and record["skill_category"] != UNIQUE_SKILL_CATEGORY:
            grouped.setdefault(record["group_id"] or record["id"], []).append(record)
    families = {}
    for group, family in grouped.items():
        family.sort(key=lambda row: (row["group_rate"], row["id"]))
        tiers = tuple(
            (rate, tuple(ranks))
            for rate, ranks in itertools.groupby(family, key=lambda row: row["group_rate"])
        )
        families[group] = (family[0], tiers)
    return families


def _write_atomic_bytes(path: Path, content: bytes) -> None:
    temporary = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


class SkillDataSnapshot:
    """One derived local file, invalidated by the installed database fingerprint."""

    def __init__(self, cache_dir):
        self.cache_dir = Path(cache_dir)
        self.path = None
        self.metadata = {}
        self.catalog = {}
        self.families = None
        self._stamp = None

    def _try_load_cached(self, stamp: tuple[str, int, int]) -> bool:
        path = self.cache_dir / "globalsim-skills.json"
        cache_path = self.cache_dir / "master-skills.cache.json"
        if not path.is_file() or not cache_path.is_file():
            return False
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return False
        if (not isinstance(payload, dict)
                or payload.get("version") != _SNAPSHOT_CACHE_VERSION
                or tuple(payload.get("stamp") or ()) != stamp
                or not isinstance(payload.get("metadata"), dict)
                or not isinstance(payload.get("catalog"), dict)):
            return False
        try:
            metadata = {int(k): v for k, v in payload["metadata"].items()}
            catalog = {int(k): v for k, v in payload["catalog"].items()}
        except (TypeError, ValueError):
            return False
        self.path = path
        self.metadata = metadata
        self.catalog = catalog
        self.families = _build_families(catalog)
        self._stamp = stamp
        return True

    def refresh(self, db_path):
        db_path = Path(db_path).resolve()
        stat = db_path.stat()
        stamp = (str(db_path), stat.st_mtime_ns, stat.st_size)
        if stamp == self._stamp and self.path and self.path.is_file():
            return
        self.path = self._stamp = None
        self.metadata = {}
        self.catalog = {}
        self.families = None
        if self._try_load_cached(stamp):
            return
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            rows = [dict(row) for row in connection.execute("SELECT * FROM skill_data")]
            texts = {(row["category"], str(row["index"])): row["text"] for row in connection.execute(
                "SELECT category, [index], text FROM text_data WHERE category IN (47, 48)"
            )}
            costs = {str(row[0]): int(row[1]) for row in connection.execute(
                "SELECT id, need_skill_point FROM single_mode_skill_need_point"
            )}
            coefficients = {}
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name='skill_level_value'").fetchone():
                for kind, level, value in connection.execute(
                    "SELECT ability_type, level, float_ability_value_coef FROM skill_level_value"
                ):
                    coefficients.setdefault(kind, {})[level] = value / 10000
        level_modifiers = {
            kind: [values.get(level, 1.0) for level in range(1, max(values) + 1)]
            for kind, values in coefficients.items()
        }
        skills = {}
        metadata = {}
        for row in sorted(rows, key=lambda row: row["id"]):
            if not is_candidate_row(row):
                continue
            sid = str(row["id"])
            name = texts.get((47, sid)) or f"Skill {sid}"
            description = texts.get((48, sid)) or ""
            skills[sid] = globalsim_skill(row, level_modifiers)
            metadata[int(sid)] = {
                "id": sid, "name": name, "description": description,
                "rarity": int(row["rarity"]), "groupId": str(row["group_id"]),
                "baseCost": costs.get(sid, 0), "iconId": str(row["icon_id"]),
                "order": row["disp_order"], "skillKind": classify_skill_kind(row),
                "isFuture": False,
                "activations": [display_activation(a) for a in skills[sid]["alternatives"]],
            }
        if not skills:
            raise ValueError("The installed Global database contains no skill definitions")
        # Do not retain a snapshot produced across a game database replacement.
        after = db_path.stat()
        if (after.st_mtime_ns, after.st_size) != stamp[1:]:
            raise RuntimeError("The game database changed while loading skills; click Run again")
        catalog = {
            row["id"]: dict(row, name=texts.get((47, str(row["id"])), ""),
                            baseCost=costs.get(str(row["id"]), 0))
            for row in rows
        }
        content = json.dumps(skills, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        cache_content = json.dumps({
            "version": _SNAPSHOT_CACHE_VERSION,
            "stamp": list(stamp),
            "metadata": metadata,
            "catalog": catalog,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / "globalsim-skills.json"
        _write_atomic_bytes(path, content)
        _write_atomic_bytes(self.cache_dir / "master-skills.cache.json", cache_content)
        self.path = path
        self.metadata, self._stamp = metadata, stamp
        self.catalog = catalog
        self.families = _build_families(catalog)
