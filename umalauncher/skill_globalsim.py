"""GlobalSim v77 JSON-lines adapter for the Ace skill helper."""

from bisect import bisect_left
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import random
import re
import statistics
import threading
import time

from skill_simulation import GRADES, STYLES

_STRATEGY = dict(NIGE="Nige", SEN="Senkou", SASI="Sasi", OI="Oikomi")
_GROUND = {"GOOD": ("Good", "Firm", 1), "YAYAOMO": ("Yielding", "Good", 2),
           "OMO": ("Soft", "Soft", 3), "BAD": ("Heavy", "Heavy", 4)}
_WEATHER = {1: "Sunny", 2: "Cloudy", 3: "Rainy", 4: "Snowy"}
_SEASON = {1: "Spring", 2: "Summer", 3: "Autumn", 4: "Winter", 5: "Sakura"}
_TIME = {1: "morning", 2: "midday", 3: "evening", 4: "night"}
_APTITUDES = dict(distanceFit="distanceAptitude", surfaceFit="surfaceAptitude",
                  styleFit="strategyAptitude")


_JSON_CACHE_LOCK = threading.Lock()
_JSON_FILE_CACHE = {}
_PROGRESS_INTERVAL_SECONDS = 0.30


def _read(path):
    file_path = Path(path)
    try:
        st = file_path.stat()
        key = (str(file_path.resolve()), st.st_mtime_ns, st.st_size)
    except OSError:
        return json.loads(file_path.read_text(encoding="utf-8"))
    with _JSON_CACHE_LOCK:
        cached = _JSON_FILE_CACHE.get(key)
        if cached is not None:
            return cached
    parsed = json.loads(file_path.read_text(encoding="utf-8"))
    with _JSON_CACHE_LOCK:
        if len(_JSON_FILE_CACHE) >= 32:
            _JSON_FILE_CACHE.clear()
        _JSON_FILE_CACHE[key] = parsed
    return parsed


def _scenarios(payload, rng):
    """Allocate equal course quotas and sample joint weather/ground within each."""
    total = payload["iterations"]
    pool = payload.get("racePool")
    if not pool:
        yield payload["baseSetting"], total
        return
    entries = list(pool.get("scenarios") or pool["courses"])
    rng.shuffle(entries)
    quota, extra = divmod(total, len(entries))
    for index, entry in enumerate(entries):
        count = quota + (index < extra)
        if not count:
            continue
        if "scenarios" in pool:
            yield entry, count
            continue
        conditions = pool["conditions"]
        weights = [c["weight"] for c in conditions]
        weight_sum = sum(weights)
        if not math.isclose(weight_sum, 1, abs_tol=0.0001) or min(weights) <= 0:
            raise ValueError("Invalid weather/ground distribution")
        # Systematic sampling keeps each condition within one trial of its quota.
        offset = rng.random()
        cumulative = 0
        allocated = 0
        for condition in conditions:
            cumulative += count * condition["weight"] / weight_sum
            target = math.floor(cumulative + offset)
            n = target - allocated
            allocated = target
            if n:
                season = pool.get("fixedSeason")
                if not season:
                    seasons = pool["seasonWeights"]
                    season = int(rng.choices(list(seasons), weights=list(seasons.values()))[0])
                yield dict(track=dict(entry, condition=condition["condition"]),
                           weather=condition["weather"], season=season, time=pool["time"]), n


def _season_override(skills, candidates, weights):
    """TT evaluates seasonal greens in season, then discounts only their effective rate."""
    availability = {}
    if weights:
        for sid in candidates:
            alternatives = skills[sid]["alternatives"]
            if len(alternatives) != 1:
                continue
            condition = alternatives[0]["condition"]
            if re.fullmatch(r"season==[1-5](@season==[1-5])*", condition):
                seasons = set(re.findall("[1-5]", condition))
                availability[sid] = sum(weights[key] for key in seasons)
                skills[sid] = dict(skills[sid], alternatives=[dict(alternatives[0], condition="always==1")])
    return availability


def _opponent_skills(arch, style, course, ground, scenario):
    config = arch["styles"][style]
    kit = []
    if config.get("needsGroundworkGreens"):
        greens = arch["greenSkills"]
        options = [greens["rotation"].get(str(course["turn"])),
                   greens["groundCondition"][str(ground)],
                   greens["season"][str(scenario["season"])],
                   greens["weather"][str(scenario["weather"])], greens["frontSavvy"]]
        kit.extend([sid for sid in options if sid][:3])
    kit.extend(arch["universalCore"])
    kit.extend(arch["distanceSkills"][str(course["distanceType"])])
    kit.extend(config["styleSkills"])
    spurt = course["distance"] * 2 / 3
    accel = "straightSpurt"
    for corner in course["corners"]:
        if corner["start"] - 15 <= spurt < corner["start"] + corner["length"] - 5:
            accel = "finalCornerSpurt" if corner == course["corners"][-1] else "cornerSpurt"
            break
    kit.extend(config["accel"][accel])
    return list(map(str, dict.fromkeys(kit)))


def _unique(sid, skills):
    return 100000 <= int(sid) < 200000 or skills[sid]["rarity"] in (3, 4, 5)


# Conditions supplied by a field of runners. Keep the course, timing, runner's
# own skill counts, HP, random rolls and wisdom check in the engine.
_FIELD_CONDITION = re.compile(
    r"(?:order(?:_rate\w*)?|change_order_\w+|bashin_diff_\w+|distance_diff_\w+|"
    r"blocked_\w+|near_\w+|(?:behind|infront)_near_lane_\w+|overtake_target_\w+|"
    r"is_(?:behind_in|overtake|surrounded|move_lane|exist_chara_id|other_character_activate_advantage_skill)|"
    r"compete_fight_count|lane_type|post_number|running_style_(?:count_\w+|equal_popularity_one)|"
    r"(?:running_style_)?temptation_opponent_count_\w+|same_skill_horse_count|remain_distance_viewer_id)"
    r"(?=[<>=!])"
)


def _solo_condition(expression, *, assume_popularity=False):
    """Assume field predicates are true in each OR branch of the master rule."""
    branches = []
    for branch in expression.split("@"):
        terms = [term for term in branch.split("&") if not _FIELD_CONDITION.match(term)
                 and not (assume_popularity and term.startswith("popularity"))]
        if not terms:
            return ""  # One entire branch is satisfied.
        branches.append("&".join(terms))
    return "@".join(dict.fromkeys(branches))


def _prepare_solo(skills, payload):
    """Apply the same assumptions to the learned kit and each paired alternative."""
    notes = {}
    for sid in map(str, payload["acquiredSkillIds"] + payload["unacquiredSkillIds"]):
        skill = skills[sid]
        alternatives = []
        direct = False
        partial = False
        # A lone runner always starts as the favorite. Keep mutually exclusive
        # popularity branches (e.g. Risk-Taker) from both firing.
        single = len(skill["alternatives"]) == 1
        for alt in skill["alternatives"]:
            pre = alt.get("precondition") or ""
            condition = _solo_condition(alt["condition"], assume_popularity=single) or "always==1"
            precondition = _solo_condition(pre, assume_popularity=single)
            if condition != alt["condition"] or precondition != pre:
                notes[sid] = "assumed"
            elif not single and "popularity" in alt["condition"]:
                notes.setdefault(sid, "favorite")
            alternatives.append(dict(alt, condition=condition, precondition=precondition))
            for effect in alt["effects"]:
                # Vision, lane changes, lane locks and effects on other runners
                # have no meaningful standalone finish-time comparison.
                if effect["target"] == 1 and effect["type"] not in (8, 28, 35):
                    direct = True
                else:
                    partial = True
        skills[sid] = dict(skill, alternatives=alternatives)
        if not direct:
            notes[sid] = "fieldOnly"
        elif partial:
            notes.setdefault(sid, "selfOnly")
    return notes


_STATIC_TERM_RE = re.compile(
    r"^(track_id|distance_type|running_style|ground_type|season|weather|ground_condition|rotation|is_basis_distance)"
    r"(==|!=|<=|>=|<|>)(\d+)$"
)


def _compare_int(actual, op, expected):
    if op == "==":
        return actual == expected
    if op == "!=":
        return actual != expected
    if op == "<=":
        return actual <= expected
    if op == ">=":
        return actual >= expected
    if op == "<":
        return actual < expected
    if op == ">":
        return actual > expected
    return True


def _has_skill_count_or_random_invoker(field):
    """Even a dormant purchase can scale an equipped skill, or be invoked by it."""
    for sid in field.payload["acquiredSkillIds"]:
        skill = field.skills.get(str(sid))
        if not skill:
            continue
        for alt in skill.get("alternatives") or ():
            if any(e.get("valueUsage") == 2 or e["type"] in (6, 36, 37) for e in alt.get("effects") or ()):
                return True
    return False


def _inactive_scenario_candidates(field, scenario, candidates):
    """Reuse the unchanged baseline for provably impossible purchases on this scenario."""
    if _has_skill_count_or_random_invoker(field):
        return set()
    track = scenario.get("track")
    if not isinstance(track, dict) or "course" not in track:
        return set()
    course = field.courses.get(str(track["course"]))
    if not course:
        return set()
    style = field.payload["baseSetting"]["umaStatus"]["style"]
    fixed = {
        "track_id": course.get("raceTrackId"),
        "distance_type": course.get("distanceType"),
        "ground_type": course.get("surface"),
        "rotation": course.get("turn"),
        "running_style": STYLES.index(style) + 1 if style in STYLES else None,
        "is_basis_distance": 1 if (course.get("distance") or 0) % 400 == 0 else 0,
    }
    season = scenario.get("season")
    if season in (1, 2, 3, 4, 5):
        fixed["season"] = int(season)
    weather = scenario.get("weather")
    if weather in (1, 2, 3, 4):
        fixed["weather"] = int(weather)
    cond = track.get("condition")
    if cond in _GROUND:
        fixed["ground_condition"] = _GROUND[cond][2]

    def impossible(expression):
        if not expression:
            return False
        for branch in expression.split("@"):
            for term in branch.split("&"):
                match = _STATIC_TERM_RE.match(term)
                if not match:
                    continue
                key, op, raw_val = match.groups()
                if key == "running_style" and raw_val not in ("1", "2", "3", "4"):
                    continue
                actual = fixed.get(key)
                if actual is None:
                    continue
                if not _compare_int(actual, op, int(raw_val)):
                    break
            else:
                return False
        return True

    replaced = field.payload.get("replacedSkillIds") or {}
    inactive = set()
    for sid in candidates:
        if replaced.get(sid):
            continue
        skill = field.skills.get(sid)
        if not skill:
            continue
        alts = skill.get("alternatives") or ()
        if alts and all(impossible(a.get("condition") or "") or impossible(a.get("precondition") or "")
                        for a in alts):
            inactive.add(sid)
    return inactive


def _inactive_solo_candidates(field, candidates):
    """Backward-compatible wrapper for solo non-pooled static pruning checks."""
    payload = field.payload
    if not field.solo or payload.get("racePool"):
        return set()
    return _inactive_scenario_candidates(field, payload["baseSetting"], candidates)


class Field:
    def __init__(self, directory, payload, skills):
        self.settings = _read(directory / "v77-settings.json")
        self.solo = payload.get("simulationMode") == "solo"
        if not self.solo:
            self.arch = _read(directory / "opponent_archetypes.json")
            self.stamina = _read(directory / "stamina_requirements.json")
        self.courses = _read(directory / "course_data.json")
        self.payload = payload
        self.skills = skills

    def request(self, scenario, seed):
        track = scenario["track"]
        course_id = str(track["course"])
        course = self.courses[course_id]
        ground, stamina_key, ground_id = _GROUND[track["condition"]]
        status = self.payload["baseSetting"]["umaStatus"]
        style = status["style"]
        if self.solo:
            roster, subject = [style], 0
        else:
            # CM adds the trainee to two opponents per strategy. In a 12-runner
            # field they take one of the three slots for their strategy.
            roster = [s for s in STYLES for _ in range(track["gateCount"] // 4)]
            subject = roster.index(style)
            if track["gateCount"] == 9:
                roster.insert(subject, style)
        horses = []
        levels = self.payload["skillLevels"]
        for i, strategy in enumerate(roster):
            if i == subject:
                runner = {k: status[k] for k in ("speed", "stamina", "power", "guts", "wisdom")}
                runner.update({key: scenario.get(fit, status[fit]) for fit, key in _APTITUDES.items()})
                runner.update({k: self.payload[k] for k in ("fans", "careerWins", "charaId")})
                ids = list(map(str, self.payload["acquiredSkillIds"]))
            else:
                apt = self.arch["defaultAptitudes"]
                runner = dict(self.arch["defaultStats"], distanceAptitude=apt["distance"],
                              surfaceAptitude=apt["surface"], strategyAptitude=apt["strategy"],
                              stamina=self.stamina[course_id][strategy][stamina_key],
                              fans=160000, careerWins=10)
                ids = _opponent_skills(self.arch, strategy, course, ground_id, scenario)
            kit = [dict(skillId=sid, isUnique=_unique(sid, self.skills),
                        level=levels[sid] if i == subject else 1) for sid in ids]
            horses.append(dict(runner, strategy=_STRATEGY[strategy], skills=kit,
                               mood=2, gateIndex=i, popularity=i + 1, teamId=i // 3 + 1))
        active = {s["skillId"] for horse in horses for s in horse["skills"]}
        active.update(map(str, self.payload["unacquiredSkillIds"]))
        settings = self.settings
        # Retail event timing also needs captured geometry. For the two CM All
        # courses without captures, retain v77 initialization and section logic.
        if course_id in {"11703", "11709"}:
            settings = dict(settings, experimentalRetailGeometry=False, experimentalRetailRuntime=False)
        return dict(settings, seed=seed, retainAllFrames=False, courseId=int(course_id),
                    groundCondition=ground, season=_SEASON[scenario["season"]],
                    weather=_WEATHER[scenario["weather"]], time=_TIME[scenario.get("time", 2)],
                    grade="g1", isDirtGrade=course["surface"] == 2, playerHorseIndex=subject,
                    horses=horses, skillData={sid: self.skills[sid] for sid in sorted(active)})


def _modify(request, changes):
    index = request["playerHorseIndex"]
    horses = request["horses"].copy()
    horse = horses[index] = horses[index].copy()
    for key, value in changes.items():
        if key.endswith("Delta"):
            horse[key[:-5]] += value
        elif key.endswith("Steps"):
            field = _APTITUDES[key[:-5]]
            horse[field] = GRADES[min(len(GRADES) - 1, GRADES.index(horse[field]) + value)]
        else:
            horse[_APTITUDES.get(key, key)] = value
    return dict(request, horses=horses)


def _exchange(process, request):
    process.stdin.write(json.dumps(request, separators=(",", ":"), allow_nan=False) + "\n")
    process.stdin.flush()
    line = process.stdout.readline()
    if not line:
        raise ValueError("GlobalSim stopped before replying")
    reply = json.loads(line)
    if not isinstance(reply, dict) or "error" in reply:
        raise ValueError(f"GlobalSim request failed: {reply}")
    return reply


def _worker_threads():
    # Leave room for the game, the helper and WebDriver throughout the batch.
    cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    return max(1, min(256, cpus - (2 if cpus >= 8 else 1)))


def _exchange_stream(process, request):
    """Send a streaming JSON-lines request and yield reply dicts until kind=='done'."""
    process.stdin.write(json.dumps(request, separators=(",", ":"), allow_nan=False) + "\n")
    process.stdin.flush()
    while True:
        line = process.stdout.readline()
        if not line:
            raise ValueError("GlobalSim stopped before completing stream")
        reply = json.loads(line)
        if not isinstance(reply, dict) or "error" in reply:
            raise ValueError(f"GlobalSim stream request failed: {reply}")
        if reply.get("kind") == "done":
            return
        yield reply


def _batch_live(process, request, seeds, live_candidates, comparisons, *,
                stream=True, first_chunk=32, chunk_size=64, adaptive=None):
    """Run baseline + all candidates (including upgrades) + comparisons in ONE Rust worker pool."""
    threads = _worker_threads()
    subject_idx = request["playerHorseIndex"]
    comp_specs = [
        dict(id=item["id"], horse=_modify(request, item["candidate"])["horses"][subject_idx])
        for item in comparisons
    ]
    wire = dict(
        batchMode="evaluateLive",
        baseRequest=request,
        seeds=seeds,
        threads=threads,
        subjectIndex=subject_idx,
        stream=bool(stream),
        firstChunkSize=first_chunk,
        chunkSize=chunk_size,
        candidates=live_candidates,
        comparisons=comp_specs,
    )
    if adaptive:
        wire["adaptive"] = adaptive
    if stream:
        for chunk in _exchange_stream(process, wire):
            yield chunk["baseline"], chunk["candidates"], chunk["comparisons"]
    else:
        reply = _exchange(process, wire)
        yield reply["baseline"], reply["candidates"], reply["comparisons"]


def _stats(values, histogram=False):
    ordered = sorted(values)
    n = len(values)
    mean = math.fsum(values) / n
    q1, median, q3 = (statistics.quantiles(ordered, method="inclusive") if n > 1
                      else [mean] * 3)
    variance = math.fsum((x - mean) ** 2 for x in values) / (n - 1) if n > 1 else 0
    stats = dict(mean=mean, min=ordered[0], max=ordered[-1], stdev=math.sqrt(variance),
                 q1=q1, median=median, q3=q3)
    if histogram:
        low, high = math.floor(ordered[0] * 100), math.ceil(ordered[-1] * 100)
        frequencies = [0] * (high - low + 1)
        for value in values:
            frequencies[math.floor(value * 100 + 0.5) - low] += 1
        stats.update(binMin=(low - 0.5) / 100, binWidth=0.01, frequencies=frequencies)
    return stats


def _location_analysis(events, gains, reference):
    # Compact results contain activation times. As in Bashin, estimate positions
    # by interpolation on a representative median-time baseline replay.
    times, positions = reference
    buckets = defaultdict(list)
    total = 0
    for t, trial in events:
        i = bisect_left(times, t)
        if i == 0 or i == len(times):
            position = positions[0 if i == 0 else -1]
        else:
            fraction = (t - times[i - 1]) / (times[i] - times[i - 1])
            position = positions[i - 1] + fraction * (positions[i] - positions[i - 1])
        total += position
        buckets[int(position // 10) * 10].append(gains[trial])
    rows = [dict(distance=d, count=len(values), meanBashin=statistics.fmean(values),
                 velocityDelta=[]) for d, values in sorted(buckets.items())]
    average = total / len(events)
    return dict(activationCount=len(events), meanActivationPosition=average, buckets=rows,
                averageBucket=min(buckets, key=lambda d: abs(d - average)),
                bestBucket=max(rows, key=lambda row: row["meanBashin"])["distance"])


class Samples:
    def __init__(self):
        self.deltas = []
        self.zero_count = 0
        self.events = []
        self.connections = []

    def add_zeros(self, count):
        if count <= 0:
            return
        if self.deltas:
            self.deltas.extend([0.0] * count)
        else:
            self.zero_count += count

    def add(self, baseline, result):
        if self.zero_count:
            self.deltas.extend([0.0] * self.zero_count)
            self.zero_count = 0
        start = len(self.deltas)
        for base, actual in zip(baseline, result["finishTimeRaw"], strict=True):
            self.deltas.append(actual - base)
        if "skillActivationT" in result:
            events = zip(result["skillActivationT"], result["skillActivationDuration"],
                         result["actualLastSpurtStartTime"], strict=True)
            for index, (t, duration, spurt) in enumerate(events, start):
                if t is not None:
                    self.events.append((t, index))
                    if duration and spurt is not None and t < spurt < t + duration:
                        self.connections.append(t + duration - spurt)

    def summary(self, scales, threshold, reference=None, availability=None, *, preview=False,
                baseline_ratios=None):
        if not self.deltas and self.zero_count:
            n = self.zero_count
            stats = dict(mean=0.0, min=0.0, max=0.0, stdev=0.0,
                         q1=0.0, median=0.0, q3=0.0, meanMargin95=None)
            if not preview:
                stats.update(binMin=-0.005, binWidth=0.01, frequencies=[n])
            time_stats = (dict(mean=0.0) if preview else
                          dict(mean=0.0, min=0.0, max=0.0, stdev=0.0, q1=0.0, median=0.0, q3=0.0))
            result = dict(bashinGainedStats=stats, timeSavedStats=time_stats, effectiveRate=0.0,
                          activationRate=0.0, connectionRate=0.0, avgConnectionTime=0)
            if availability is not None:
                result.update(simulatedEffectiveRate=0.0, seasonalAvailability=availability,
                              effectiveRate=0.0)
            return result
        n = len(self.deltas)
        gains = [-dt * scale for dt, scale in zip(self.deltas, scales[:n], strict=True)]
        stats = _stats(gains, histogram=not preview)
        # Approximate per-skill margin on the paired mean. On a fixed course,
        # include sampling error in the baseline speed used to convert to lengths.
        # Mixed courses use the observed spread across all sampled conditions.
        spread = stats["stdev"]
        if n > 1 and baseline_ratios is not None:
            residuals = (gain - stats["mean"] * ratio
                         for gain, ratio in zip(gains, baseline_ratios[:n], strict=True))
            spread = math.sqrt(math.fsum(x * x for x in residuals) / (n - 1))
        stats["meanMargin95"] = 1.96 * spread / math.sqrt(n) if spread else None
        effective = sum(abs(dt) >= threshold for dt in self.deltas) / n
        time_stats = dict(mean=statistics.fmean(self.deltas)) if preview else _stats(self.deltas)
        result = dict(bashinGainedStats=stats, timeSavedStats=time_stats, effectiveRate=effective,
                      activationRate=len(self.events) / n, connectionRate=len(self.connections) / n,
                      avgConnectionTime=statistics.fmean(self.connections) if self.connections else 0)
        if availability is not None:
            result.update(simulatedEffectiveRate=effective, seasonalAvailability=availability,
                          effectiveRate=effective * availability)
        if reference and self.events:
            result["locationAnalysis"] = _location_analysis(self.events, gains, reference)
        return result


def _adaptive_config(payload, distance, scenario_count):
    """Build Rust adaptive-stopping config for fixed-course runs (disabled on race pools)."""
    if payload.get("racePool"):
        return None
    raw = payload.get("adaptiveStopping")
    if raw is False:
        return None
    cfg = raw if isinstance(raw, dict) else {}
    if cfg.get("enabled") is False:
        return None
    min_runs = int(cfg.get("minRuns", 256))
    target_margin95 = float(cfg.get("targetMargin95", 0.05))
    if scenario_count <= min_runs:
        return None
    return dict(enabled=True, minRuns=min_runs, targetMargin95=target_margin95,
                distanceMeters=float(distance))


def evaluate(process, directory, payload, skill_data_path, on_progress=None):
    skills = dict(_read(skill_data_path))
    field = Field(Path(directory), payload, skills)
    solo_notes = _prepare_solo(skills, payload) if field.solo else {}
    candidates = {str(sid): Samples() for sid in payload["unacquiredSkillIds"]
                  if solo_notes.get(str(sid)) != "fieldOnly"}
    comparisons = payload["evaluationComparisons"]
    evaluations = {item["id"]: Samples() for item in comparisons}
    availability = _season_override(skills, candidates, payload.get("racePool", {}).get("seasonWeights"))

    total = payload["iterations"]
    seed = payload.get("seedBase", random.randrange(1, 2**30))
    seeds = [seed + i * 7919 for i in range(total)]
    baseline, scales = [], []
    threshold = payload["effectivenessThresholdSeconds"]
    streaming = bool(on_progress and payload.get("streamProgress"))
    next_update = 32
    last_progress_at = None
    used_adaptive = False

    def summarize(preview, reference=None):
        ratios = None
        if not payload.get("racePool"):
            mean_time = statistics.fmean(baseline)
            ratios = [t / mean_time for t in baseline]
        stats = {k: v.summary(scales, threshold, reference, availability.get(k),
                              preview=preview, baseline_ratios=ratios)
                 for k, v in candidates.items()}
        for sid in map(str, payload["unacquiredSkillIds"]):
            if sid in solo_notes:
                stats.setdefault(sid, {})["soloEffect"] = solo_notes[sid]
        return dict(
            candidates=stats,
            evaluations={k: v.summary(scales, threshold, preview=preview, baseline_ratios=ratios)
                         for k, v in evaluations.items()},
        )

    for scenario, count in _scenarios(payload, random.Random(seed)):
        first = len(baseline)
        request = field.request(scenario, seeds[first])
        distance = field.courses[str(request["courseId"])]["distance"]
        inactive = _inactive_scenario_candidates(field, scenario, candidates)

        live_candidates = []
        for sid in candidates:
            if sid in inactive:
                continue
            entry = dict(skillId=sid, mode="candidate", isUnique=_unique(sid, skills))
            suppressed = payload["replacedSkillIds"].get(sid)
            if suppressed:
                entry["suppressedSkills"] = list(suppressed)
            live_candidates.append(entry)
        scenario_seeds = seeds[first:first + count]
        adaptive = _adaptive_config(payload, distance, count)
        if adaptive:
            used_adaptive = True
        # Adaptive candidates stop on different chunks. Keep their paired baselines
        # aligned even when the visualizer only wants the final result.
        stream_worker = streaming or adaptive is not None
        first_c = max(1, next_update - first) if stream_worker else min(count, 64)
        for base, results, benchmarks in _batch_live(
            process, request, scenario_seeds, live_candidates, comparisons,
            stream=stream_worker, first_chunk=first_c, chunk_size=64, adaptive=adaptive,
        ):
            times = base["finishTimeRaw"]
            if not times or any(t <= 0 or not math.isfinite(t) for t in times):
                raise ValueError("Invalid GlobalSim baseline")
            baseline.extend(times)
            for key, samples in candidates.items():
                if key in inactive:
                    samples.add_zeros(len(times))
                elif key in results:
                    samples.add(times, results[key])
            for key, samples in evaluations.items():
                if key in benchmarks:
                    samples.add(times, benchmarks[key])
            completed = len(baseline)
            now = time.monotonic()
            publish = (
                streaming
                and next_update <= completed < total
                and (last_progress_at is None or (now - last_progress_at) >= _PROGRESS_INTERVAL_SECONDS)
            )
            if publish:
                sc_times = baseline[first:]
                scales[first:] = [distance / statistics.fmean(sc_times) / 2.5] * len(sc_times)
                stats = summarize(preview=True)
                means = {group: {k: v["bashinGainedStats"]["mean"] for k, v in rows.items()
                                 if "bashinGainedStats" in v}
                         for group, rows in stats.items()}
                on_progress(dict(type="progress", completed=completed, total=total,
                                 stats=stats, **means))
                last_progress_at = now
                next_update = completed + 64
        sc_times = baseline[first:]
        if not sc_times or (not adaptive and len(sc_times) != count):
            raise ValueError("Invalid GlobalSim baseline")
        scales[first:] = [distance / statistics.fmean(sc_times) / 2.5] * len(sc_times)

    completed_runs = len(baseline)
    if not completed_runs or (not used_adaptive and completed_runs != total):
        raise ValueError("Incomplete GlobalSim evaluation")
    reference = None
    output = dict(seedBase=seed, runs=completed_runs, baselineStats=_stats(baseline))
    if payload["collectLocationTelemetry"]:
        median = output["baselineStats"]["median"]
        index = min(range(completed_runs), key=lambda i: abs(baseline[i] - median))
        replay = _exchange(process, dict(request, seed=seeds[index], retainAllFrames=True))
        times, positions, velocity = [], [], []
        for frame in replay["frames"]:
            horse = frame["horses"][request["playerHorseIndex"]]
            times.append(frame["t"])
            positions.append(horse["pos"])
            velocity.append(dict(position=horse["pos"], speed=horse["speed"]))
        if times:
            reference = times, positions
            output["baselineVelocity"] = velocity
    output.update(summarize(preview=False, reference=reference))
    return output
