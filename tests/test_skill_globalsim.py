"""Contract tests for the Ace helper's GlobalSim worker and Bashin results."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))
import skill_globalsim as gs
import skill_simulation as sim

ASSETS = ROOT / "umalauncher" / "_assets" / "globalsim"


def evaluation(iterations=33):
    chara = dict(speed=1450, stamina=980, power=1020, guts=750, wiz=1111,
                 card_id=100601, proper_distance_middle=7, proper_ground_turf=8,
                 proper_running_style_senko=6, fans=12345, win_count=7,
                 skill_array=[dict(skill_id=100061, level=5), dict(skill_id=200172, level=1)])
    meta = {sid: dict(id=str(sid), order=sid, baseCost=100,
                      skillKind="unique" if sid == 100061 else "normal")
            for sid in (100061, 200172, 200171, 200331)}
    cm = dict(location=10005, course=10504, ground_condition="GOOD", season=1, weather=1)
    payload, _, _ = sim.build_evaluation(
        chara, {sid: dict(is_acquired=False) for sid in (200171, 200331)}, cm,
        dict(surface=1, distanceType=3), "SEN", meta,
        lambda sid: [200172] if sid == 200171 else [],
    )
    if iterations is not None:
        payload["iterations"] = iterations
    payload.update(streamProgress=True, seedBase=1234)
    return payload


class GlobalSimTests(unittest.TestCase):
    def test_paired_upgrades_benchmarks_progress_and_location_data(self):
        payload = evaluation()
        payload["evaluationComparisons"] = payload["evaluationComparisons"][:1]
        calls, progress = [], []

        def exchange_stream(process, request):
            calls.append(request)
            seeds = request["seeds"]
            first = request["firstChunkSize"]
            step = request["chunkSize"]
            offset = 0
            while offset < len(seeds):
                n = min(first if offset == 0 else step, len(seeds) - offset)
                offset += n
                cands = {
                    entry["skillId"]: dict(
                        finishTimeRaw=[99] * n, skillActivationT=[65] * n,
                        skillActivationDuration=[3] * n, actualLastSpurtStartTime=[67] * n,
                    )
                    for entry in request["candidates"]
                }
                comps = {item["id"]: dict(finishTimeRaw=[99.5] * n) for item in request["comparisons"]}
                yield dict(kind="chunk", completed=offset, total=len(seeds),
                           baseline=dict(finishTimeRaw=[100] * n),
                           candidates=cands, comparisons=comps)

        def exchange(process, request):
            calls.append(request)
            return {"frames": [{"t": t, "horses": [dict(pos=20*t, speed=20)] * 9}
                               for t in (0, 100)]}

        with patch.object(gs, "_exchange_stream", side_effect=exchange_stream), \
             patch.object(gs, "_exchange", side_effect=exchange):
            field = gs.Field(ASSETS, payload, {})
            ids = set(map(str, payload["acquiredSkillIds"] + payload["unacquiredSkillIds"]))
            for style in sim.STYLES:
                ids.update(gs._opponent_skills(field.arch, style, field.courses["10504"], 1,
                                               payload["baseSetting"]))
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "skills.json"
                path.write_text(json.dumps(dict.fromkeys(ids, {"rarity": 1})))
                with patch.object(gs.os, "process_cpu_count", return_value=8, create=True):
                    output = gs.evaluate(None, ASSETS, payload, path, progress.append)

        # Single unified evaluateLive call (+ 1 location telemetry replay)
        self.assertEqual(len(calls), 2)
        live = calls[0]
        self.assertEqual(live["batchMode"], "evaluateLive")
        self.assertEqual(live["threads"], 6)
        self.assertTrue(live["stream"])
        self.assertEqual(live["firstChunkSize"], 32)
        self.assertEqual(live["chunkSize"], 64)
        request = live["baseRequest"]
        self.assertEqual(len(request["horses"]), 9)
        self.assertTrue(request["experimentalRetailRuntime"])
        self.assertEqual(live["subjectIndex"], 2)
        subject = request["horses"][2]
        self.assertEqual(subject["strategy"], "Senkou")
        self.assertEqual(subject["strategyAptitude"], "B")
        self.assertEqual(subject["skills"][0], dict(skillId="100061", level=5, isUnique=True))
        self.assertNotIn("suppressedSkills", subject)
        cand_by_id = {c["skillId"]: c for c in live["candidates"]}
        self.assertEqual(cand_by_id["200171"]["suppressedSkills"], ["200172"])
        self.assertNotIn("suppressedSkills", cand_by_id["200331"])
        self.assertEqual(live["comparisons"][0]["id"], "speed_100")
        self.assertEqual(live["comparisons"][0]["horse"]["speed"], subject["speed"] + 100)
        self.assertEqual(len(live["seeds"]), 33)
        self.assertEqual(progress[0]["completed"], 32)
        self.assertEqual(progress[0]["candidates"]["200171"], 8)
        live_stats = progress[0]["stats"]
        self.assertEqual(live_stats["evaluations"]["speed_100"]["timeSavedStats"]["mean"], -.5)
        self.assertEqual(live_stats["candidates"]["200171"]["connectionRate"], 1)
        self.assertIsNone(live_stats["candidates"]["200171"]["bashinGainedStats"]["meanMargin95"])
        self.assertEqual(output["evaluations"]["speed_100"]["bashinGainedStats"]["mean"], 4)
        metric = output["candidates"]["200171"]
        self.assertEqual(metric["timeSavedStats"]["mean"], -1)
        self.assertEqual(sum(metric["bashinGainedStats"]["frequencies"]), 33)
        self.assertEqual(metric["avgConnectionTime"], 1)
        self.assertEqual(metric["locationAnalysis"]["averageBucket"], 1300)

    def test_adaptive_stopping_supports_variable_per_candidate_run_counts(self):
        payload = evaluation(None)
        self.assertEqual(payload["iterations"], 2000)
        payload.update(collectLocationTelemetry=False, evaluationComparisons=[])
        captured = []

        def exchange_stream(process, request):
            captured.append(request)
            # Chunk 1 (256 seeds): both candidates run; "200171" converges here
            yield dict(
                kind="chunk", completed=256, total=2000,
                baseline=dict(finishTimeRaw=[100.0] * 256),
                candidates={
                    "200171": dict(finishTimeRaw=[99.5] * 256, skillActivationT=[1.0] * 256,
                                   skillActivationDuration=[0.0] * 256, actualLastSpurtStartTime=[67.0] * 256),
                    "200331": dict(finishTimeRaw=[99.0 if i % 2 else 100.0 for i in range(256)],
                                   skillActivationT=[65.0 if i % 2 else None for i in range(256)],
                                   skillActivationDuration=[3.0] * 256, actualLastSpurtStartTime=[67.0] * 256),
                },
                comparisons={},
            )
            # Chunk 2 (256 more seeds): only "200331" still active, then all converge at 512!
            yield dict(
                kind="chunk", completed=512, total=2000,
                baseline=dict(finishTimeRaw=[100.0] * 256),
                candidates={
                    "200331": dict(finishTimeRaw=[99.0 if i % 2 else 100.0 for i in range(256)],
                                   skillActivationT=[65.0 if i % 2 else None for i in range(256)],
                                   skillActivationDuration=[3.0] * 256, actualLastSpurtStartTime=[67.0] * 256),
                },
                comparisons={},
            )

        with patch.object(gs, "_exchange_stream", side_effect=exchange_stream):
            field = gs.Field(ASSETS, payload, {})
            ids = set(map(str, payload["acquiredSkillIds"] + payload["unacquiredSkillIds"]))
            for style in sim.STYLES:
                ids.update(gs._opponent_skills(field.arch, style, field.courses["10504"], 1,
                                               payload["baseSetting"]))
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "skills.json"
                path.write_text(json.dumps(dict.fromkeys(ids, {"rarity": 1})))
                output = gs.evaluate(None, ASSETS, payload, path, lambda _: None)
                payload["streamProgress"] = False
                final_only = gs.evaluate(None, ASSETS, payload, path, self.fail)
                self.assertEqual(final_only, output)

        self.assertEqual(captured[0]["adaptive"],
                         dict(enabled=True, minRuns=256, targetMargin95=0.05, distanceMeters=2000.0))
        self.assertEqual(output["runs"], 512)
        self.assertEqual(sum(output["candidates"]["200171"]["bashinGainedStats"]["frequencies"]), 256)
        self.assertEqual(sum(output["candidates"]["200331"]["bashinGainedStats"]["frequencies"]), 512)
        self.assertAlmostEqual(output["candidates"]["200171"]["bashinGainedStats"]["mean"], 4.0)
        self.assertAlmostEqual(output["candidates"]["200331"]["bashinGainedStats"]["mean"], 4.0)

    @unittest.skipUnless(os.name == "nt" and Path(os.getenv("UMALAUNCHER_TEST_MASTER_DB", "")).is_file(),
                         "Requires Windows and an installed Global master")
    def test_bundled_engine_with_live_master(self):
        from carrotjuicer import CarrotJuicer
        with tempfile.TemporaryDirectory() as tmp:
            master = sim.SkillDataSnapshot(tmp)
            master.refresh(os.environ["UMALAUNCHER_TEST_MASTER_DB"])
            juicer = CarrotJuicer.__new__(CarrotJuicer)
            progress = []
            result = juicer.run_simulation(str(ASSETS / "race_engine_rs_v2.exe"), evaluation(),
                                           skill_data_path=master.path, on_progress=progress.append)
            self.assertEqual(progress[-1]["completed"], 32)
            self.assertEqual(result["seedBase"], 1234)
            self.assertTrue(result["baselineVelocity"])
            self.assertEqual(set(result["candidates"]), {"200171", "200331"})
            self.assertIn("speed_100", result["evaluations"])
            self.assertIn("locationAnalysis", result["candidates"]["200171"])
            payload = evaluation(96)
            payload.update(simulationMode="solo", unacquiredSkillIds=[201591, 201112, 200502, 200891])
            result = juicer.run_simulation(str(ASSETS / "race_engine_rs_v2.exe"), payload,
                                           skill_data_path=master.path, on_progress=progress.append)
            self.assertTrue(result["baselineVelocity"])
            rows = result["candidates"]
            self.assertEqual(rows["201591"]["soloEffect"], "assumed")
            self.assertGreater(rows["201591"]["activationRate"], 0)
            self.assertLess(rows["201591"]["activationRate"], 1)
            self.assertNotIn("soloEffect", rows["201112"])
            for sid in ("200502", "200891"):
                self.assertEqual(rows[sid], {"soloEffect": "fieldOnly"})

    def test_inactive_zero_fast_path_matches_full_summary_and_mixed_scenarios(self):
        times = [100.0] * 10
        scales = [8.0] * 10
        ratios = [1.0] * 10

        fast = gs.Samples()
        fast.add_zeros(10)
        full = gs.Samples()
        full.add(times, {"finishTimeRaw": times})

        for preview in (True, False):
            self.assertEqual(
                fast.summary(scales, 0.05, availability=0.5, preview=preview, baseline_ratios=ratios),
                full.summary(scales, 0.05, availability=0.5, preview=preview, baseline_ratios=ratios),
            )

        # Mixed scenario: inactive first, then active later.
        fast.add([100.0, 100.0], {"finishTimeRaw": [99.0, 100.0]})
        full.add([100.0, 100.0], {"finishTimeRaw": [99.0, 100.0]})
        self.assertEqual(
            fast.summary([8.0] * 12, 0.05, preview=False, baseline_ratios=[1.0] * 12),
            full.summary([8.0] * 12, 0.05, preview=False, baseline_ratios=[1.0] * 12),
        )

    def test_streaming_progress_throttles_rapid_intermediate_chunks(self):
        payload = evaluation(256)
        payload.update(collectLocationTelemetry=False, evaluationComparisons=[], adaptiveStopping=False)
        progress = []

        def exchange_stream(process, request):
            for offset in (32, 96, 160, 224, 256):
                n = 32 if offset == 32 else (32 if offset == 256 else 64)
                cands = {
                    entry["skillId"]: dict(finishTimeRaw=[99.5] * n)
                    for entry in request["candidates"]
                }
                yield dict(kind="chunk", completed=offset, total=256,
                           baseline=dict(finishTimeRaw=[100.0] * n),
                           candidates=cands, comparisons={})

        with patch.object(gs, "_exchange_stream", side_effect=exchange_stream):
            field = gs.Field(ASSETS, payload, {})
            ids = set(map(str, payload["acquiredSkillIds"] + payload["unacquiredSkillIds"]))
            for style in sim.STYLES:
                ids.update(gs._opponent_skills(field.arch, style, field.courses["10504"], 1,
                                               payload["baseSetting"]))
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "skills.json"
                path.write_text(json.dumps(dict.fromkeys(ids, {"rarity": 1})))
                output = gs.evaluate(None, ASSETS, payload, path, progress.append)

        # First chunk at 32 always publishes; rapid subsequent chunks within 300ms are throttled.
        self.assertEqual([p["completed"] for p in progress], [32])
        self.assertEqual(output["runs"], 256)


if __name__ == "__main__":
    unittest.main()
