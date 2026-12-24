"""Activation evidence from simulations and published race/course metadata.

No race time is supplied for individual CMs, so time-dependent skills remain
unknown rather than assumed active. Pools use observed simulation evidence only.
"""

from __future__ import annotations

import math
import operator
import re
from typing import Any, Mapping


_STYLES = {"front": 1, "pace": 2, "late": 3, "end": 4}
_STYLE_RATE_KEYS = {"front": "NIGE", "pace": "SEN", "late": "SASI", "end": "OI"}
_GROUND_CONDITION_IDS = {"GOOD": 1, "YAYAOMO": 2, "OMO": 3, "BAD": 4}
_DIRT_GRADE_TRACK_IDS = frozenset((10101, 10103, 10104, 10105))
_COMPARISONS = {
    "==": operator.eq,
    "!=": operator.ne,
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
}
_ATOM = re.compile(r"([a-z_]+)(==|!=|>=|<=|>|<)(-?\d+)")

_RANDOM_LOT_DOMAIN = frozenset(range(1, 101))
_SAME_RATE_DOMAIN = frozenset(range(0, 101))
_BOOL_DOMAIN = frozenset((0, 1))
_ALWAYS_DOMAIN = frozenset((1,))
_RUNNER_DOMAINS = {count: frozenset(range(1, count + 1)) for count in (9, 12, 18)}
_STAT_CONDITION_FIELDS = (
    ("base_speed", "speed"),
    ("base_stamina", "stamina"),
    ("base_power", "power"),
    ("base_guts", "guts"),
    ("base_wiz", "wiz"),
)


def race_conditions(
    cm: Mapping[str, Any] | None,
    course: Mapping[str, Any] | None,
) -> dict[str, int]:
    """Translate the loaded single-race profile into master condition values."""
    if not cm or cm.get("kind") in ("tt", "cm_pool") or not course:
        return {}
    track_id = course["raceTrackId"]
    conditions = {
        "track_id": track_id,
        "rotation": course["turn"],
        "ground_type": course["surface"],
        "distance_type": course["distanceType"],
        "is_basis_distance": int(course["distance"] % 400 == 0),
        "season": cm["season"],
        # Match the simulator's trackDetail.isDirtGrade venue rule.
        "is_dirtgrade": int(track_id in _DIRT_GRADE_TRACK_IDS),
    }
    if not cm.get("conditionDistribution"):
        if cm.get("weather") in (1, 2, 3, 4):
            conditions["weather"] = cm["weather"]
        ground = cm.get("meta", {}).get("groundCondition", cm.get("ground_condition"))
        ground_id = _GROUND_CONDITION_IDS.get(ground)
        if ground_id is not None:
            conditions["ground_condition"] = ground_id
    return conditions


def build_activation_domains(
    conditions: Mapping[str, int],
    style: str | None,
    chara: Mapping[str, Any],
    runner_count: int = 9,
) -> dict[str, frozenset[int]]:
    """Precompute loop-invariant condition domains for a race/trainee context."""
    if not conditions:
        return {}
    runner_domain = _RUNNER_DOMAINS.get(runner_count) or frozenset(range(1, max(1, int(runner_count)) + 1))
    domains: dict[str, frozenset[int]] = {key: frozenset((value,)) for key, value in conditions.items()}
    domains.update({
        "always": _ALWAYS_DOMAIN,
        "post_number": runner_domain,
        "popularity": runner_domain,
        "random_lot": _RANDOM_LOT_DOMAIN,
        "running_style_count_same": runner_domain,
        "running_style_count_same_rate": _SAME_RATE_DOMAIN,
        "running_style_equal_popularity_one": _BOOL_DOMAIN,
        "same_skill_horse_count": runner_domain,
    })
    if style in _STYLES:
        domains["running_style"] = frozenset((_STYLES[style],))
    for condition_key, stat_field in _STAT_CONDITION_FIELDS:
        stat_val = chara.get(stat_field)
        if type(stat_val) is int:
            domains[condition_key] = frozenset((stat_val,))
    return domains


def _possible(expression: str, domains: Mapping[str, frozenset[int] | set[int]]) -> bool:
    # Master syntax: @ separates alternatives; & joins requirements. Intersect
    # each variable's domain so contradictory bounds cannot qualify a skill.
    for branch in expression.split("@"):
        remaining = dict(domains)
        for atom in branch.split("&"):
            match = _ATOM.fullmatch(atom.strip())
            if match is None or match[1] not in remaining:
                break
            key, op, raw_value = match.groups()
            target = int(raw_value)
            cmp = _COMPARISONS[op]
            allowed = {v for v in remaining[key] if cmp(v, target)}
            if not allowed:
                break
            remaining[key] = allowed
        else:
            return True
    return False


def skill_can_activate(
    row: Mapping[str, Any],
    conditions: Mapping[str, int],
    style: str | None,
    chara: Mapping[str, Any],
    simulation: Mapping[str, Any] | None = None,
    domains: Mapping[str, frozenset[int] | set[int]] | None = None,
) -> bool:
    """Require observed activation or supported, satisfiable master conditions.

    A zero/missing simulation rate is not proof of impossibility. Unknown
    condition variables never qualify through the master-condition fallback.
    """
    style_key = _STYLE_RATE_KEYS.get(style)
    try:
        rate = float((simulation or {}).get(f"{style_key}_rate", 0) or 0)
    except (ValueError, TypeError):
        rate = 0.0
    if math.isfinite(rate) and rate > 0:
        return True
    if not conditions:
        return False

    active_domains = domains if domains is not None else build_activation_domains(conditions, style, chara)
    for index in (1, 2):
        condition = str(row.get(f"condition_{index}") or "")
        if not condition:
            continue
        precondition = str(row.get(f"precondition_{index}") or "")
        # Evaluate both expressions together so their requirements cannot
        # contradict one another while independently appearing possible.
        if precondition:
            combined = "@".join(
                f"{before}&{after}"
                for before in precondition.split("@")
                for after in condition.split("@")
            )
        else:
            combined = condition
        if _possible(combined, active_domains):
            return True
    return False
