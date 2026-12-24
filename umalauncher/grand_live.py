"""Packet-driven Grand Live picker. Future shop pages are estimates, not predictions."""
import copy
import hashlib
import heapq
import json
import math
import os
import re
import time
from collections import Counter
from pathlib import Path

import constants


TOKENS = tuple(constants.GL_TOKEN_LIST)
SECTION_END_TURNS = (24, 36, 48, 60, 72)
SONG_GOALS = (4, 5, 5, 5, 5)
TRIALS = 512
CONTINUE_CHANCE = 0.90
HIGHEST_SONGS = frozenset((40000, 40004))
SONG_PHASES = (
    frozenset((40001, 40002, 40003, 40006, 40007, 40009, 40010, 40020)),
    frozenset((40000, 40011, 40013)),
    frozenset((40004, 40005, 40008, 40017)),
    frozenset((40012, 40014, 40015, 40016, 40018, 40019)),
)
_ALL_SONGS_SORTED = tuple(sorted(sid for phase in SONG_PHASES for sid in phase))
_CUMULATIVE_SONG_PHASES = tuple(
    frozenset().union(*SONG_PHASES[: i + 1]) for i in range(len(SONG_PHASES))
)
# LiveRoute live-model.ts: status, skillPt, hint, rest, dual, by offer slot.
# These are model weights, not measured Global probabilities.
CATEGORY_WEIGHTS = (
    ((80, 6, 12, 2, 0), (23, 2, 73, 2, 0), (55, 7, 27, 11, 0)),
    ((76, 9, 10, 5, 0), (28, 3, 63, 6, 0), (15, 3, 20, 12, 50)),
    ((76, 9, 10, 5, 0), (28, 3, 63, 6, 0), (15, 3, 20, 12, 50)),
)
LEVEL_WEIGHTS = ({15: 40, 25: 30, 30: 25}, {25: 55, 30: 40, 35: 5})
_SECTION0_GAPS = (1, 2, 3, 4, 4, 2, 3)
_LATE_GAPS_TERMINAL = (4, 3, 2, 2)
_LATE_GAPS_NORMAL = (4, 5, 2, 2)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MAX_RECOVERY_FILES = 200
_ASSUMPTIONS_TEXT = (
    "512 paired seeded trials; current PP only. LiveRoute slot/category weights; "
    "uniform song draws (assumed). MDB costs. Future choices follow SP/reserve, "
    "coverage and PP balance rules. C1 recovery frequencies differ in saved packets. "
    "Percentages describe model outcomes, not confidence that a choice is optimal. "
    "After the target and at Grand Live, gradients show expected purchase capacity "
    "relative to the best option, not a probability."
)


def section_for_turn(turn):
    if turn > SECTION_END_TURNS[-1]:
        return len(SECTION_END_TURNS) - 1
    for i, end in enumerate(SECTION_END_TURNS):
        if 5 <= turn <= end:
            return i
    return None


def can_afford(balance, cost):
    return all(balance[token] >= cost.get(token, 0) for token in TOKENS)


def subtract(balance, cost):
    return {token: balance[token] - cost.get(token, 0) for token in TOKENS}


def pattern_gap(section, cycle):
    if cycle is None:
        return None
    if section == 0:
        return _SECTION0_GAPS[cycle] if cycle < len(_SECTION0_GAPS) else None
    if cycle < 3:
        return 2
    gaps = _LATE_GAPS_TERMINAL if section == 4 else _LATE_GAPS_NORMAL
    return gaps[(cycle - 3) % 4]


_MASK64 = 0xFFFFFFFFFFFFFFFF
_INV_2_53 = 1.0 / (1 << 53)


class _StepRng:
    """Fast, deterministic SplitMix64 generator for paired Monte Carlo steps."""

    __slots__ = ("_state",)

    def __init__(self, seed: int):
        self._state = seed & _MASK64

    def next_u64(self) -> int:
        z = (self._state + 0x9E3779B97F4A7C15) & _MASK64
        self._state = z
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
        return z ^ (z >> 31)

    def random(self) -> float:
        return (self.next_u64() >> 11) * _INV_2_53

    def shuffled(self, items) -> list:
        out = list(items)
        for i in range(len(out) - 1, 0, -1):
            j = self.next_u64() % (i + 1)
            out[i], out[j] = out[j], out[i]
        return out


def _weighted_pick(items, cum_weights, total_weight, rng):
    target = rng.random() * total_weight
    for idx, cw in enumerate(cum_weights):
        if target < cw:
            return items[idx]
    return items[-1]


def draw_page(period, rng, lesson_pools, song_slots=0):
    """Draw costs, preserving slot weights and single-use non-status categories."""
    used_mask = 0
    page = []
    rand = rng.random
    for weights in CATEGORY_WEIGHTS[period][song_slots:]:
        total = 0
        for i in range(5):
            w = weights[i]
            if w and not (used_mask & (1 << i)) and lesson_pools[i][0]:
                total += w
        if total <= 0:
            continue
        target = rand() * total
        acc = 0
        cat_idx = -1
        for i in range(5):
            w = weights[i]
            if w and not (used_mask & (1 << i)) and lesson_pools[i][0]:
                acc += w
                if target < acc:
                    cat_idx = i
                    break
        if cat_idx < 0:
            continue
        if cat_idx:
            used_mask |= 1 << cat_idx
        ids, cum_weights, pool_total = lesson_pools[cat_idx]
        if len(ids) == 1:
            page.append(ids[0])
        else:
            page.append(_weighted_pick(ids, cum_weights, pool_total, rng))
    return page


def spend_score(balance, cost, songs, costs, reserves, protect, demand=None, skip_song=None, song_costs=None):
    """Cheap, non-clairvoyant follow-up policy; the rollouts evaluate its outcomes."""
    b0, b1, b2, b3, b4 = balance
    c0, c1, c2, c3, c4 = cost
    a0 = b0 - c0
    a1 = b1 - c1
    a2 = b2 - c2
    a3 = b3 - c3
    a4 = b4 - c4

    deficit = 0
    if protect and reserves:
        for rk, r in reserves.items():
            if rk == skip_song:
                continue
            d = r[0] - a0
            if d > 0:
                deficit += d
            d = r[1] - a1
            if d > 0:
                deficit += d
            d = r[2] - a2
            if d > 0:
                deficit += d
            d = r[3] - a3
            if d > 0:
                deficit += d
            d = r[4] - a4
            if d > 0:
                deficit += d

    coverage = 0
    if song_costs is not None:
        if skip_song is None:
            for sc in song_costs.values():
                if a0 >= sc[0] and a1 >= sc[1] and a2 >= sc[2] and a3 >= sc[3] and a4 >= sc[4]:
                    coverage += 1
        else:
            for s, sc in song_costs.items():
                if s != skip_song and a0 >= sc[0] and a1 >= sc[1] and a2 >= sc[2] and a3 >= sc[3] and a4 >= sc[4]:
                    coverage += 1
    else:
        for s in songs:
            if s == skip_song:
                continue
            sc = costs[s]
            if a0 >= sc[0] and a1 >= sc[1] and a2 >= sc[2] and a3 >= sc[3] and a4 >= sc[4]:
                coverage += 1

    if demand is None:
        d0 = d1 = d2 = d3 = d4 = 0
        for s in songs:
            if s == skip_song:
                continue
            sc = costs[s]
            d0 += sc[0]
            d1 += sc[1]
            d2 += sc[2]
            d3 += sc[3]
            d4 += sc[4]
    else:
        d0, d1, d2, d3, d4 = demand

    total_demand = d0 + d1 + d2 + d3 + d4
    inv_total = 1.0 / total_demand if total_demand > 0 else 1.0
    pressure = (
        c0 * (1.0 + d0 * inv_total) / (b0 if b0 > 1 else 1)
        + c1 * (1.0 + d1 * inv_total) / (b1 if b1 > 1 else 1)
        + c2 * (1.0 + d2 * inv_total) / (b2 if b2 > 1 else 1)
        + c3 * (1.0 + d3 * inv_total) / (b3 if b3 > 1 else 1)
        + c4 * (1.0 + d4 * inv_total) / (b4 if b4 > 1 else 1)
    )
    return (-deficit, coverage, -pressure, -(c0 + c1 + c2 + c3 + c4))


def _reserves_affordable(b0, b1, b2, b3, b4, reserves):
    for r in reserves.values():
        if b0 < r[0] or b1 < r[1] or b2 < r[2] or b3 < r[3] or b4 < r[4]:
            return False
    return True


def _reserve_deficit(b0, b1, b2, b3, b4, reserves):
    deficit = 0
    for r in reserves.values():
        d = r[0] - b0
        if d > 0:
            deficit += d
        d = r[1] - b1
        if d > 0:
            deficit += d
        d = r[2] - b2
        if d > 0:
            deficit += d
        d = r[3] - b3
        if d > 0:
            deficit += d
        d = r[4] - b4
        if d > 0:
            deficit += d
    return deficit


def rollout(selected, balance, pool, reserves, cycle, done, carried, song_page,
            section, acquired, costs, kinds, lessons, tape, demands, seed, trial,
            base_song_costs=None, base_demand=None):
    """One paid trajectory. Endpoints are buy, exposed carry, or stranded chain.

    Future choices see only their current page. Shared random tapes pair the
    candidates; no future draw is used to choose the current purchase.
    """
    del demands  # Incremental song-demand tracking eliminates dict lookups.
    terminal = section == 4
    goal = SONG_GOALS[section]
    period = 0 if section == 0 else 1 if section < 3 else 2
    check_highest = section <= 2
    if base_song_costs is not None:
        song_costs = base_song_costs
        song_costs_shared = True
    else:
        song_costs = {sid: costs[sid] for sid in pool}
        song_costs_shared = False
    reserves_shared = bool(reserves)
    reserves = reserves or {}

    # Track total PP demand across remaining songs incrementally in O(1).
    if base_demand is not None:
        dem0, dem1, dem2, dem3, dem4 = base_demand
    else:
        dem0 = dem1 = dem2 = dem3 = dem4 = 0
        for sc in song_costs.values():
            dem0 += sc[0]
            dem1 += sc[1]
            dem2 += sc[2]
            dem3 += sc[3]
            dem4 += sc[4]

    b0, b1, b2, b3, b4 = balance
    bought = purchases = 0
    checkpoint = None
    followup = False
    reserve_ok = False
    censored = False
    choice = selected
    step = 0

    while True:
        cc = costs[choice]
        b0 -= cc[0]
        b1 -= cc[1]
        b2 -= cc[2]
        b3 -= cc[3]
        b4 -= cc[4]
        purchases += 1
        if kinds[choice] == 4:
            bought += 1
            if choice in song_costs:
                if song_costs_shared:
                    song_costs = dict(song_costs)
                    song_costs_shared = False
                del song_costs[choice]
                dem0 -= cc[0]
                dem1 -= cc[1]
                dem2 -= cc[2]
                dem3 -= cc[3]
                dem4 -= cc[4]
            if choice in reserves:
                if reserves_shared:
                    reserves = dict(reserves)
                    reserves_shared = False
                del reserves[choice]
            if carried:
                cycle, done, carried = 0, 1, False
            else:
                cycle = cycle + 1 if cycle is not None else None
                done = 0
            song_page = False
            if checkpoint is None:
                checkpoint = "buy"
                reserve_ok = _reserves_affordable(b0, b1, b2, b3, b4, reserves)
        else:
            done = done + 1 if done is not None else None

        gap = pattern_gap(section, cycle)
        if song_costs and (gap is None or done is None):
            censored = True
            break
        # No song pool means only terminal lesson conversion remains useful.
        if not song_costs and not terminal:
            break

        song_page = bool(song_costs and (song_page or done >= gap))
        song_slots = (3 if len(song_costs) >= 3 else len(song_costs)) if song_page else 0
        key = (trial, step, song_slots)
        tape_entry = tape.get(key)
        if tape_entry is None:
            rng = _StepRng(seed + trial * 100003 + step * 1000003)
            order = rng.shuffled(_ALL_SONGS_SORTED) if song_slots else None
            lesson_page = draw_page(period, rng, lessons, song_slots)
            tape_entry = (lesson_page, order)
            tape[key] = tape_entry
        lesson_page, song_order = tape_entry

        if song_page:
            page = []
            for s in song_order:
                if s in song_costs:
                    page.append(s)
                    if len(page) == 3:
                        break
            if lesson_page:
                page.extend(lesson_page)
            if checkpoint is not None:
                followup = True
            else:
                reserve_ok = _reserves_affordable(b0, b1, b2, b3, b4, reserves)
        else:
            page = lesson_page

        protect = acquired + bought >= goal and not terminal
        old_deficit = _reserve_deficit(b0, b1, b2, b3, b4, reserves) if (protect and reserves) else 0
        cur_balance = (b0, b1, b2, b3, b4)
        cur_demand = (dem0, dem1, dem2, dem3, dem4)

        best_key = None
        best_choice = None
        has_song_candidate = False
        for s in page:
            sc = costs[s]
            if b0 < sc[0] or b1 < sc[1] or b2 < sc[2] or b3 < sc[3] or b4 < sc[4]:
                continue
            in_songs = s in song_costs
            if in_songs:
                rem_demand = (dem0 - sc[0], dem1 - sc[1], dem2 - sc[2], dem3 - sc[3], dem4 - sc[4])
            else:
                rem_demand = cur_demand
            highest = check_highest and s in HIGHEST_SONGS
            score = spend_score(
                cur_balance, sc, song_costs, costs, reserves, protect,
                demand=rem_demand, skip_song=s if (in_songs or s in reserves) else None,
                song_costs=song_costs,
            )
            if protect and not highest and -score[0] > old_deficit:
                continue
            is_song = kinds[s] == 4
            if is_song:
                has_song_candidate = True
            cand_key = (highest, is_song, score[0], score[1], score[2], score[3], -s)
            if best_key is None or cand_key > best_key:
                best_key = cand_key
                best_choice = s

        if song_page and not has_song_candidate:
            # Prefer carrying over paying a filler technique on an exposed page.
            if checkpoint is None:
                checkpoint = "carry" if not terminal else "blocked"
            if not terminal:
                break
        if best_choice is None:
            break
        choice = best_choice
        step += 1
    return bought, purchases, checkpoint or "blocked", followup, reserve_ok, censored


def _catalog_fingerprint(catalog):
    """Compute a content fingerprint so in-place catalog mutations invalidate caches."""
    return tuple(
        (
            square_id,
            entry.get("type"),
            entry.get("song_id"),
            tuple(entry["cost"].get(token, 0) for token in TOKENS),
        )
        for square_id, entry in sorted(catalog.items())
    )


class GrandLiveSuggester:
    """Confirmed purchase state plus a cached, bounded shop simulation."""

    def __init__(self):
        self.catalog_key = None
        self.costs = {}
        self.kinds = {}
        self.song_ids = set()
        self.pools = []
        self.reset()

    def reset(self):
        self.training_id = None
        self.section = None
        self.cycle = None
        self.lesson_count = None
        self.carried_song_page = False
        self.carried_purchase = False
        self.chara = {}
        self.live = {}
        self.pending = None
        self.cache_key = None
        self.cached = None

    def _ensure_catalog(self, catalog):
        key = _catalog_fingerprint(catalog)
        if key == self.catalog_key:
            return key
        costs = {s: tuple(v["cost"].get(t, 0) for t in TOKENS) for s, v in catalog.items()}
        kinds = {s: v["type"] for s, v in catalog.items()}
        song_ids = {v["song_id"] for v in catalog.values() if v.get("song_id")}
        pools = []
        for age in range(3):
            groups = [{} for _ in range(5)]
            for s, v in catalog.items():
                family = s // 100
                category = None
                if family == 110 + age:
                    category = 0 if s % 100 <= 5 else 1
                elif v["type"] in (2, 3):
                    category = v["type"]
                elif age and family == 129 + age:
                    category = 4
                if category is not None:
                    # Hint aptitude variants must not inflate a cost's weight.
                    groups[category].setdefault(costs[s], s)
            age_pools = []
            for i, g in enumerate(groups):
                ids = tuple(g.values())
                cum = []
                running = 0
                for c in g:
                    w = LEVEL_WEIGHTS[i - 2].get(sum(c), 1) if i in (2, 3) else 1
                    running += w
                    cum.append(running)
                age_pools.append((ids, tuple(cum), running))
            pools.append(age_pools)
        self.costs = costs
        self.kinds = kinds
        self.song_ids = song_ids
        self.pools = pools
        self.catalog_key = key
        return key

    def record_request(self, data, catalog):
        if not isinstance(data, dict):
            return
        self.pending = None  # A different request cannot confirm an old buy.
        square_id = data.get("square_id")
        if square_id in catalog and self.live:
            self.pending = (square_id, copy.deepcopy(self.live))

    def recover_progress(self, directory, before, catalog):
        """Replay already-captured shop activity up to this resume response."""
        if not self.training_id or self.section is None or not self.live:
            return
        if self.cycle is not None and self.lesson_count is not None:
            return

        # Work backwards to the preceding concert (or the start of this run).
        # A snapshot from the previous section identifies a carried page.
        history = []
        try:
            with os.scandir(directory) as entries:
                recent = heapq.nlargest(
                    _MAX_RECOVERY_FILES,
                    (
                        (entry.name, entry.path)
                        for entry in entries
                        if entry.name < before
                        and entry.name.endswith(".json")
                        and "_packet_" in entry.name
                    ),
                )
            for name, path_str in recent:
                path = Path(path_str)
                packet = json.loads(path.read_bytes())
                if not isinstance(packet, dict):
                    return
                data = packet.get("data", packet)
                if not isinstance(data, dict):
                    continue
                if name.endswith("_out.json"):
                    history.append((True, {"square_id": data.get("square_id")}))
                    continue
                data.update(data.get("single_mode_load_common") or {})
                chara = data.get("chara_info") or {}
                if chara.get("start_time") and chara["start_time"] != self.training_id:
                    break
                live = data.get("live_data_set")
                if not chara and not live:
                    continue
                history.append((False, {"chara_info": chara, "live_data_set": live}))
                if chara.get("start_time") == self.training_id and live:
                    turn = chara.get("turn", 0)
                    if turn <= 5 or (self.section and turn <= SECTION_END_TURNS[self.section - 1]):
                        break
        except (OSError, ValueError):
            return

        replay = GrandLiveSuggester()
        for outgoing, data in reversed(history):
            if outgoing:
                replay.record_request(data, catalog)
            else:
                old_section, old_page = replay.section, replay.live.get("next_square_info_array")
                replay.record_response(data, catalog)
                if old_section is not None and replay.section != old_section:
                    if replay.live.get("next_square_info_array") != old_page:
                        return  # No witnessed carry across this concert boundary.
        if replay.training_id != self.training_id:
            return
        # The first incoming packet can itself confirm an archived purchase.
        # Otherwise require the same offers and ownership on both sides of the gap.
        same_page = replay.live.get("next_square_info_array") == self.live.get("next_square_info_array")
        same_ownership = all(
            set(replay.live.get(k, ())) == set(self.live.get(k, ()))
            for k in ("next_live_id_array", "master_live_id_array")
        )
        if replay.section != self.section:
            if replay.section != self.section - 1 or not same_page or self.live.get("next_live_id_array"):
                return
            same_ownership = True  # The concert just cleared next_live_id_array.
        confirmed = replay.record_response({"chara_info": self.chara, "live_data_set": self.live}, catalog)
        if ((same_page and same_ownership) or confirmed) and replay.cycle is not None and replay.lesson_count is not None:
            self.cycle, self.lesson_count = replay.cycle, replay.lesson_count
            self.carried_song_page, self.carried_purchase = replay.carried_song_page, replay.carried_purchase

    def record_response(self, data, catalog):
        if not isinstance(data, dict):
            return
        chara = data.get("chara_info") or {}
        if chara.get("start_time") and chara["start_time"] != self.training_id:
            self.reset()
            self.training_id = chara["start_time"]
        self.chara.update(chara)
        section = section_for_turn(int(self.chara.get("turn", 0)))
        live = data.get("live_data_set")
        if not isinstance(live, dict) or section is None:
            return
        old = self.live
        merged = {**old, **live}
        if "live_performance_info" in live:
            merged["live_performance_info"] = {
                **old.get("live_performance_info", {}),
                **live["live_performance_info"],
            }
        page = tuple(x["square_id"] for x in merged.get("next_square_info_array", []))
        old_page = tuple(x["square_id"] for x in old.get("next_square_info_array", []))
        boundary = section != self.section
        confirmed = False
        if boundary:
            observed_boundary = self.section is not None and section == self.section + 1
            self.carried_song_page = bool(
                observed_boundary
                and page == old_page
                and any(catalog.get(s, {}).get("type") == 4 for s in page)
            )
            self.carried_purchase = False
            self.cycle = 0 if observed_boundary or (section == 0 and not merged.get("next_live_id_array")) else None
            self.lesson_count = 0 if observed_boundary or (self.chara.get("turn", 0) <= 5) else None
            self.section = section
        if self.pending:
            square_id, before = self.pending
            square = catalog[square_id]
            before_pp = before.get("live_performance_info", {})
            after_pp = merged.get("live_performance_info", {})
            paid = all(
                t in before_pp and t in after_pp and before_pp[t] - square["cost"].get(t, 0) == after_pp[t]
                for t in TOKENS
            )
            added_song = square.get("song_id") in (
                set(merged.get("master_live_id_array", [])) - set(before.get("master_live_id_array", []))
            )
            if paid or added_song:
                confirmed = True
                if square["type"] == 4:
                    if self.carried_song_page:
                        self.cycle, self.lesson_count = 0, 1
                        self.carried_purchase = True
                    else:
                        self.cycle = self.cycle + 1 if self.cycle is not None else None
                        self.lesson_count = 0
                    self.carried_song_page = False
                elif self.lesson_count is not None:
                    self.lesson_count += 1
                self.pending = None
        if not confirmed and old_page and page != old_page and not boundary:
            # A refresh without its outgoing selection is a gap in the history.
            if not (old.get("next_live_id_array") and not merged.get("next_live_id_array")):
                self.lesson_count = None
                self.cycle = None
                self.pending = None
        self.live = merged
        # In C1 there can be no inherited song; packet ownership fixes the cycle.
        if section == 0:
            self._ensure_catalog(catalog)
            self.cycle = sum(s in self.song_ids for s in merged.get("next_live_id_array", []))
        if any(catalog.get(s, {}).get("type") == 4 for s in page) and self.cycle is not None:
            self.lesson_count = pattern_gap(section, self.cycle)
        elif pattern_gap(section, self.cycle) == 1:
            self.lesson_count = 0
        return confirmed

    def _score_page_choices(
        self, page, catalog, balance, balance_tuple, pool, reserves,
        section, acquired, song_page, period, terminal, known, seed,
    ):
        costs, kinds = self.costs, self.kinds
        tape = {}
        choices = []
        base_song_costs = {sid: costs[sid] for sid in pool}
        dem0 = dem1 = dem2 = dem3 = dem4 = 0
        for sc in base_song_costs.values():
            dem0 += sc[0]
            dem1 += sc[1]
            dem2 += sc[2]
            dem3 += sc[3]
            dem4 += sc[4]
        base_demand = (dem0, dem1, dem2, dem3, dem4)
        old_deficit = _reserve_deficit(*balance_tuple, reserves) if reserves else 0
        for item in page:
            s = item["square_id"]
            if s not in catalog:
                continue
            square = catalog[s]
            affordable = can_afford(balance, square["cost"])
            after = subtract(balance, square["cost"]) if affordable else dict(balance)
            active = {k: v for k, v in reserves.items() if k != s}
            reserve_deficits = {
                str(k): {t: max(0, c - after[t]) for t, c in zip(TOKENS, r)}
                for k, r in active.items()
            }
            deficit = sum(sum(v.values()) for v in reserve_deficits.values())
            highest = section <= 2 and s in HIGHEST_SONGS
            results = []
            if affordable and (known or square["type"] == 4 or not pool):
                results = [
                    rollout(
                        s, balance_tuple, pool, reserves, self.cycle, self.lesson_count,
                        self.carried_song_page, song_page, section, acquired, costs, kinds,
                        self.pools[period], tape, None, seed, trial,
                        base_song_costs=base_song_costs, base_demand=base_demand,
                    )
                    for trial in range(TRIALS)
                ]
            n = len(results)
            counts = Counter(acquired + r[0] for r in results)
            buy = sum(r[2] == "buy" for r in results) / n if n else 0
            carry = sum(r[2] == "carry" for r in results) / n if n else 0
            completion = buy + carry
            goal_chance = sum(v for k, v in counts.items() if k >= SONG_GOALS[section]) / n if n else 0
            expected = sum(r[0] for r in results) / n if n else int(affordable and square["type"] == 4)
            purchases = sum(r[1] for r in results) / n if n else int(affordable)
            follow = sum(r[3] for r in results) / n if n else 0
            additional = sum(r[0] > int(square["type"] == 4) for r in results) / n if n else 0
            reserved = sum(r[4] for r in results) / n if n else 0
            censored = any(r[5] for r in results)
            admissible = affordable and (terminal or highest or (square["type"] == 4 or completion >= CONTINUE_CHANCE))
            if acquired >= SONG_GOALS[section] and deficit > old_deficit and not highest and not terminal:
                admissible = False
            pressure = spend_score(balance_tuple, costs[s], pool, costs, active, False, skip_song=s)[2]
            if terminal:
                score = (affordable, expected, purchases, pressure, -sum(costs[s]), -item["square_num"])
            else:
                score = (
                    affordable, highest, admissible,
                    int(goal_chance * 20 + 0.5) if acquired < SONG_GOALS[section] else 0,
                    reserved, expected, buy, pressure, -sum(costs[s]), -item["square_num"],
                )
            if n:
                p = completion
                centre = p + 3.8416 / (2 * n)
                radius = 1.96 * math.sqrt(p * (1 - p) / n + 3.8416 / (4 * n * n))
                interval = [(centre - radius) / (1 + 3.8416 / n), (centre + radius) / (1 + 3.8416 / n)]
            else:
                interval = None
            choices.append({
                "slot": item["square_num"], "square_id": s, "name": square["name"],
                "kind": "Song" if square["type"] == 4 else "Lesson",
                "cost": {t: c for t, c in square["cost"].items() if c},
                "effect": _HTML_TAG_RE.sub("", square.get("effect") or "").replace("\\n", " · "),
                "affordable": affordable, "highest": highest, "admissible": admissible,
                "after": after, "reserve_deficits": reserve_deficits, "baseline_probability": goal_chance,
                "expected_songs": acquired + expected, "expected_purchases": purchases,
                "song_distribution": dict(sorted(counts.items())),
                "purchase_probability": buy, "carry_probability": carry,
                "stranded_probability": 1 - completion if n else None,
                "completion_probability": completion, "followup_probability": follow,
                "reserve_probability": reserved, "additional_probability": additional,
                "color_pressure": -pressure,
                "samples": n, "completion_interval": interval, "forecast_limited": censored,
                "score": score,
            })
        return choices

    @staticmethod
    def _build_advice_and_notices(
        choices, ranked, best, section, turn, acquired, pool,
        song_page, terminal, known, post_live,
    ):
        action, reason = "Stop for now", "You don’t have the PP for any of these choices."
        if best["admissible"]:
            action = "Buy"
            advantage = ranked[1]["rank_reason"] if len(ranked) > 1 else "Affordability"
            reason = {
                "Affordability": "It’s the only choice you can afford.",
                "90% purchase-or-carry safety": "It keeps the next song page within reach.",
                "Baseline chance (5-point band)": f"It gives you a better chance of reaching {SONG_GOALS[section]} songs.",
                "Reserve preservation": "It gives you a better chance of keeping enough PP for an SP song.",
                "Expected song purchases": "The forecast favors this choice for buying more songs.",
                "Expected total purchases": "The forecast favors this choice for making more purchases with your PP.",
                "Song purchase chance": "It gives you a better chance of buying the next song.",
                "PP balance": "It leaves your PP better balanced for the remaining choices.",
                "Total cost": "It costs less PP for the same forecast.",
                "Choice number": "The top choices are tied.",
            }.get(advantage, "It’s the best available choice.")
            if len(ranked) > 1 and best["samples"] and ranked[1]["samples"]:
                other = ranked[1]
                pair = f"Choices {best['slot']} and {other['slot']}"
                if advantage in ("Expected song purchases", "Expected total purchases"):
                    songs = advantage == "Expected song purchases"
                    key = "expected_songs" if songs else "expected_purchases"
                    offset = acquired if songs else 0
                    a, b = (f"{c[key] - offset:.1f}" for c in (best, other))
                    unit = "songs" if songs else "purchases"
                    reason = (
                        f"{pair} are effectively tied: both average {a} more {unit} with your current PP."
                        if a == b
                        else f"Choice {best['slot']} averages {a} more {unit} with your current PP, versus {b} for choice {other['slot']}."
                    )
                elif advantage == "Total cost":
                    reason = (
                        f"{pair} have the same modeled outcome. Choice {best['slot']} costs "
                        f"{sum(best['cost'].values())} PP instead of {sum(other['cost'].values())}."
                    )
                elif advantage == "Song purchase chance":
                    reason = (
                        f"Choice {best['slot']} buys the next song in {best['purchase_probability']:.0%} of trials, "
                        f"versus {other['purchase_probability']:.0%} for choice {other['slot']}."
                    )
            if best["highest"]:
                reason = f"Choice {best['slot']} gives the priority SP training bonus."
            elif not terminal and best["kind"] == "Song" and best["followup_probability"] < CONTINUE_CHANCE:
                action = "Buy, then stop"
                reason += " It’s the last song in the pool." if len(pool) == 1 else " You may run out of PP before the next song page."
            elif not terminal and best["kind"] == "Lesson" and best["purchase_probability"] < CONTINUE_CHANCE:
                action = "Expose and carry"
                reason += f" With this lesson, {best['carry_probability']:.0%} of trials expose the next song page without buying a song."
        elif song_page and not terminal:
            action, reason = "Carry Over", "Leave this song page open for the next concert."
        elif best["affordable"]:
            if not known and not best["samples"]:
                action = "Lesson step unknown"
                reason = "The purchase history is incomplete, so I can’t tell how many lessons remain before a song."
            elif not pool:
                reason = "You’ve bought every song available this concert."
            elif best["completion_probability"] >= CONTINUE_CHANCE:
                reason = "Buying now would spend PP reserved for an SP song."
            else:
                reason = (
                    f"Even choice {best['slot']} leaves you partway through the chain in "
                    f"{best['stranded_probability']:.0%} of trials."
                    if best["samples"]
                    else "You may run out of PP before reaching another song page."
                )

        notices = []
        if not known and not post_live:
            notices.append("Missing purchase history: lesson-cycle progress is unknown; no unseen progress is invented.")
        if post_live:
            notices.append("After Grand Live, only songs on the current page can be bought.")
        elif acquired + len(pool) < SONG_GOALS[section]:
            notices.append("Baseline cannot be reached from the remaining song pool.")
        elif all(c["samples"] and c["baseline_probability"] == 0 for c in choices if c["affordable"]):
            notices.append("No sampled route reaches the baseline with current PP; this is not proof of impossibility.")
        if not pool and not post_live:
            notices.append("Song pool exhausted.")
        if turn < SECTION_END_TURNS[section] and action in ("Stop for now", "Carry Over"):
            notices.append("Return to training and reevaluate when PP changes.")
        if any(c["forecast_limited"] for c in choices):
            notices.append("Forecast ends where the verified lesson pattern or tracked progress ends.")
        if not terminal and any(
            c["completion_interval"] and c["completion_interval"][0] < CONTINUE_CHANCE < c["completion_interval"][1]
            for c in choices
        ):
            notices.append("Sampling uncertainty overlaps the 90% continuation threshold; inspect the completion intervals below.")
        return action, reason, notices

    def rank(self, data, catalog):
        chara = data.get("chara_info") or self.chara
        turn = int(chara.get("turn", 0))
        section = section_for_turn(turn)
        if chara.get("scenario_id") != 3 or section is None:
            return None
        incoming_live = data.get("live_data_set") or {}
        live = {**self.live, **incoming_live}
        if "live_performance_info" in incoming_live:
            live["live_performance_info"] = {
                **self.live.get("live_performance_info", {}),
                **incoming_live["live_performance_info"],
            }
        page = live.get("next_square_info_array") or []
        if not page:
            return None
        balance = {t: int(live.get("live_performance_info", {}).get(t, 0)) for t in TOKENS}
        balance_tuple = tuple(balance[t] for t in TOKENS)
        owned_ids = set(live.get("master_live_id_array") or []) | set(live.get("next_live_id_array") or [])
        owned = {s for s, v in catalog.items() if v.get("song_id") in owned_ids}
        post_live = turn > SECTION_END_TURNS[-1]
        # Pay the visible choice first (including a carried song). Future pages are techniques.
        pool = () if post_live else tuple(sorted((_CUMULATIVE_SONG_PHASES[min(section, 3)] & catalog.keys()) - owned))
        acquired = len(live.get("next_live_id_array") or [])
        manual_ids = {catalog[s]["song_id"] for s in owned}
        manual = sum(s in manual_ids for s in live.get("next_live_id_array", []))
        song_page = any(catalog.get(p["square_id"], {}).get("type") == 4 for p in page)
        period = 0 if section == 0 else 1 if section < 3 else 2
        terminal = turn >= SECTION_END_TURNS[-1]

        catalog_key = self._ensure_catalog(catalog)
        seed_sig = (
            chara.get("start_time"), section, turn == SECTION_END_TURNS[section],
            balance_tuple, tuple(sorted(owned)), acquired,
            tuple((p["square_num"], p["square_id"]) for p in page),
            self.cycle, self.lesson_count, self.carried_song_page,
        )
        if post_live:
            seed_sig = ("post-live", *seed_sig)
        signature = (*seed_sig, catalog_key)
        if signature == self.cache_key and self.cached is not None:
            cached = dict(self.cached)
            cached.update(turn=turn, auto_open=chara.get("playing_state") == 10, simulation_cached=True)
            return cached

        started = time.perf_counter()
        costs = self.costs
        reserves = {}
        if section <= 2:
            for s in sorted(HIGHEST_SONGS - owned):
                if s == 40004 and section == 0:
                    continue
                if s not in costs:
                    continue
                future = (s == 40000 and section == 0) or (s == 40004 and section == 1)
                reserves[s] = tuple(max(0, c - (10 if future else 0)) for c in costs[s])

        seed = int.from_bytes(hashlib.blake2s(repr(seed_sig).encode(), digest_size=4).digest(), "little")
        gap = pattern_gap(section, self.cycle)
        known = gap is not None and self.lesson_count is not None
        criteria = (
            ["Affordability", "Expected song purchases", "Expected total purchases", "PP balance", "Total cost", "Choice number"]
            if terminal
            else [
                "Affordability", "Visible highest-tier song", "90% purchase-or-carry safety",
                "Baseline chance (5-point band)", "Reserve preservation", "Expected song purchases",
                "Song purchase chance", "PP balance", "Total cost", "Choice number",
            ]
        )

        choices = self._score_page_choices(
            page, catalog, balance, balance_tuple, pool, reserves,
            section, acquired, song_page, period, terminal, known, seed,
        )
        if not choices:
            return None

        # Use one color meaning for the whole page, never three rank-based shades.
        # When pursuing a carry, color by safe chain completion. Otherwise
        # compare purchase capacity, not the absolute odds of the concert goal.
        for choice in choices:
            choice["strength"] = choice["completion_probability"] if choice["affordable"] else 0
            choice["strength_label"] = "Purchase or carry chance"
        if terminal or song_page or acquired >= SONG_GOALS[section] or any(c["baseline_probability"] for c in choices):
            capacity_key = "expected_purchases" if terminal and not any(c["purchase_probability"] for c in choices) else "expected_songs"
            capacities = [max(0, c[capacity_key] - (acquired if capacity_key == "expected_songs" else 0)) for c in choices]
            maximum = max((n for c, n in zip(choices, capacities) if c["admissible"]), default=0)
            for choice, capacity in zip(choices, capacities):
                choice["strength"] = capacity / maximum if maximum and choice["admissible"] else 0
                choice["strength_label"] = "Relative song capacity" if capacity_key == "expected_songs" else "Relative purchase capacity"
        for choice in choices:
            if choice["highest"] and choice["affordable"]:
                choice["strength"], choice["strength_label"] = 1, "Highest-tier priority"
            elif not choice["samples"]:
                choice["strength_label"] = "Forecast unavailable"

        ranked = sorted(choices, key=lambda c: c["score"], reverse=True)
        best = ranked[0]
        for rank, choice in enumerate(ranked, 1):
            choice["rank"] = rank
            difference = next((i for i, (a, b) in enumerate(zip(best["score"], choice["score"])) if a != b), None)
            choice["rank_reason"] = (
                "Best available option"
                if rank == 1
                else criteria[difference] if difference is not None else "Equivalent outcome"
            )
        for choice in choices:
            choice.pop("score")

        action, reason, notices = self._build_advice_and_notices(
            choices, ranked, best, section, turn, acquired, pool,
            song_page, terminal, known, post_live,
        )
        after_live = {t: min(250 + section * 50, v + 10) for t, v in balance.items()} if not terminal else None
        carry_gaps = [
            {
                "name": catalog[p["square_id"]]["name"],
                "deficit": {t: max(0, c - after_live[t]) for t, c in catalog[p["square_id"]]["cost"].items()},
            }
            for p in page
            if after_live and catalog.get(p["square_id"], {}).get("type") == 4
        ]
        result = {
            "post_live": post_live,
            "turn": turn, "section": section, "auto_open": chara.get("playing_state") == 10,
            "status": "pick" if best["admissible"] else "unknown" if action == "Lesson step unknown" else "stop",
            "action": action, "message": reason,
            "points": balance,
            "lesson_step": (gap if song_page else min(gap, self.lesson_count + 1)) if known else None,
            "lesson_total": gap, "songs_acquired": acquired, "manual_songs": manual,
            "automatic_songs": acquired - manual,
            "song_goal": SONG_GOALS[section], "remaining_songs": len(pool),
            "carried_page": self.carried_song_page, "carried_purchase": self.carried_purchase,
            "reserves": [{"name": catalog[s]["name"], "cost": dict(zip(TOKENS, c))} for s, c in reserves.items()],
            "carry_gaps": carry_gaps, "notices": notices,
            "recommended_slot": best["slot"] if best["admissible"] else None,
            "choices": sorted(choices, key=lambda c: c["slot"]),
            "simulation_ms": round((time.perf_counter() - started) * 1000, 1),
            "simulation_cached": False,
            "assumptions": _ASSUMPTIONS_TEXT,
        }
        self.cache_key, self.cached = signature, dict(result)
        return result
