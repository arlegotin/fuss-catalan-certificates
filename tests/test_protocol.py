"""Pure checks on the declared Gate 3 schedule and calibration decision."""

from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase

from fuss_cert import run
from fuss_cert.case import Case


CONFIG = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())


class ProtocolTests(TestCase):
    def test_exact_schedule_and_call_counts(self):
        full, reduced = (run.cases(CONFIG, tier) for tier in ("full", "reduced"))
        self.assertEqual([len(set(grid)) for grid in (full, reduced)], [144, 48])
        self.assertEqual([sum(c.d == 3 and c.s <= 5 for c in grid) for grid in (full, reduced)], [24, 6])
        self.assertEqual([len(run.cases(CONFIG, tier)) for tier in ("pilot", "calibration")], [16, 17])
        stress = run.cases(CONFIG, "stress")
        self.assertEqual(len(set(stress)), 12)
        shape = [case for case in stress if case.kind == "shape_only"]
        self.assertEqual(len(shape), 4)
        for case in shape:
            self.assertEqual(case.shifts, (1, 65536))
            self.assertEqual(case.coordinates(), (case.d, Fraction(250), Fraction(1252, 5)))
            self.assertNotIn("load", case.to_record())
        self.assertEqual(run.scheduled_decisions(CONFIG, "full"), {
            "main": 576, "repeats": 144, "pilot": 64, "calibration_stress": 4,
            "stress": 48, "total": 836,
        })

    def test_canonical_sort_and_repeat_minima(self):
        self.assertEqual(run.canonical(Case(3, 25, "2/14", "1/10")), "3|25/1|1/7|1/10")
        for tier in ("full", "reduced"):
            grid = run.cases(CONFIG, tier)
            strings = [run.canonical(case) for case in grid]
            self.assertEqual(strings, sorted(strings))
            repeats = run.select_repeats(grid)
            strata = {(c.d, c.load) for c in grid}
            self.assertEqual({(c.d, c.load) for c in repeats}, strata)
            self.assertEqual(len(repeats), 12)
            for case in repeats:
                neighbors = [c for c in grid if (c.d, c.load) == (case.d, case.load)]
                def key(c):
                    canonical = run.canonical(c)
                    return sha256(canonical.encode("ascii")).digest(), canonical
                self.assertEqual(case, min(neighbors, key=key))


class ProjectionTests(TestCase):
    def rows(self, seconds):
        return [
            {
                "case_id": run.canonical(case),
                "route": route,
                "status": "complete",
                "cold_seconds": seconds,
                "verified": True,
                "shifts": [0, 1],
                "adjacent_status": "certified_false_tail_limit",
                "candidate_status": "certified_true_shape",
                "decisions": 2,
                "prefix_terms": 0,
                "evidence_bytes": 100,
            }
            for case in run.cases(CONFIG, "calibration")
            for route in CONFIG["routes"]
        ]

    def selection(self, rows, **overrides):
        headroom = {
            "experiment_seconds": 12000,
            "calendar_seconds": 12000,
            "decisions": 1200 - 344 - 68,
            "prefix_terms": 200000,
            "disk_growth_bytes": 1000000,
            "disk_free_bytes": 1000000,
        }
        return run.select_tier(CONFIG, run.calibration_summary(CONFIG, rows), dict(headroom, **overrides))

    def test_time_and_other_headroom_select_tier(self):
        for seconds, full, reduced, tier in [(5, 5400, 2520, "full"), (8, 8640, 4032, "reduced")]:
            summary = run.calibration_summary(CONFIG, self.rows(seconds))
            self.assertEqual(run.project(summary, 144), full)
            self.assertEqual(run.project(summary, 48), reduced)
            self.assertEqual(self.selection(self.rows(seconds))["tier"], tier)
        self.assertEqual(self.selection(self.rows(5), decisions=400)["tier"], "reduced")
        self.assertEqual(self.selection(self.rows(5), disk_growth_bytes=1)["tier"], "stop")

    def test_applicable_ceiling_and_last_calibration_case(self):
        rows = self.rows(5)
        rows[0].update(status="unresolved_time", verified=False, cold_seconds=0.1)
        rows[-1].update(cold_seconds=9)
        summary = run.calibration_summary(CONFIG, rows)
        self.assertEqual(summary["maxima"]["descartes_first"]["seconds"], 120)
        self.assertEqual(summary["maxima"]["root_reference"]["seconds"], 9)
        self.assertEqual(summary["maxima"]["root_reference"]["case_id"], rows[-1]["case_id"])
        self.assertEqual(self.selection(rows)["tier"], "stop")
        rows[-1].update(status="unresolved_time", verified=False, cold_seconds=0.1)
        summary = run.calibration_summary(CONFIG, rows)
        self.assertEqual(summary["maxima"]["root_reference"]["seconds"], 180)
        self.assertEqual(run.project(summary, 48), 3 * (120 + 180) * 84)

    def test_invalid_missing_and_disagreeing_pilots_block_both_tiers(self):
        rows = self.rows(5)
        rows[0].update(status="invalid", verified=False)
        self.assertEqual(self.selection(rows)["tier"], "stop")
        self.assertIsNone(run.project(run.calibration_summary(CONFIG, rows[1:]), 144))
        rows = self.rows(5)
        for row in rows:
            row.update(shifts=[0, 1], adjacent_status="certified_false_tail_limit",
                       candidate_status="certified_true_shape")
        rows[1]["candidate_status"] = "certified_true_prefix"
        self.assertEqual(self.selection(rows)["tier"], "full")
        rows[1]["candidate_status"] = "certified_false_finite"
        self.assertEqual(self.selection(rows)["tier"], "stop")


class CalibrationWorkflowTests(TestCase):
    def test_gate2_requires_supervised_source_and_independently_verified_root_controls(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fuss_cert.ledger import append_event

        with TemporaryDirectory() as directory:
            results = Path(directory)
            config_path = results / "config.json"
            config_path.write_text(json.dumps(CONFIG))
            with patch("fuss_cert.protocol.run_tuple", side_effect=AssertionError("pilot launched")):
                with self.assertRaisesRegex(ValueError, "Gate 2.*source-check"):
                    run.calibrate(config_path, results / "calibration")
                source = results / "comparison.json"
                source.write_text(json.dumps({"exact_match": True}))
                smoke = results / "controls.json"
                smoke.write_text(json.dumps({
                    "verified": True, "config_sha256": sha256(config_path.read_bytes()).hexdigest(),
                    "checks": {"root_charts": {"verified": False}},
                }))
                for stage, evidence in [("source-check", source), ("smoke", smoke)]:
                    append_event(results / "ledger.jsonl", event="stage_outcome", stage=stage, phase="correctness",
                                 gate=2, status="complete", returncode=0, attempt_id=stage, evidence=[str(evidence)])
                with self.assertRaisesRegex(ValueError, "Gate 2.*root"):
                    run.calibrate(config_path, results / "calibration")

    def test_partial_run_persists_missing_plan_and_only_charges_missing_pairs_on_resume(self):
        from csv import DictReader
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fuss_cert.protocol import CALIBRATION_CSV, CALIBRATION_EVIDENCE, CALIBRATION_PLAN
        from fuss_cert.runner import Attempt

        completed = {}
        attempts = []
        requested = []
        available = {
            "experiment_seconds": 12000, "calendar_seconds": 12000, "decisions": 788,
            "prefix_terms": 200000, "disk_growth_bytes": 1000000, "disk_free_bytes": 1000000,
        }

        def fake_runner(case, route, limits, ledger):
            key = (case, route)
            requested.append(key)
            self.assertTrue((out / CALIBRATION_PLAN).exists())
            self.assertEqual(limits.phase, "calibration")
            self.assertLess(limits.phase_seconds, 600)
            self.assertEqual(limits.planned_decisions, 836)
            expected_ceiling = 180 if case == Case(**CONFIG["calibration_stress"]) else 120
            self.assertEqual(limits.tuple_ceiling, expected_ceiling)
            if key in completed:
                return completed[key]
            attempts.append(key)
            attempt_id = f"synthetic-{len(attempts)}"
            reservation = {"attempt_id": attempt_id, "stderr": str(out / "attempts" / attempt_id / "stderr.log")}
            outcome = {"status": "budget_limit", "elapsed_seconds": 0, "decisions": 0,
                       "prefix_terms": 0, "reason": "temporary stage stop"}
            if len(attempts) != 3:
                artifact = out / f"{attempt_id}.json"
                artifact.write_text("{}\n")
                outcome.update(
                    reason=None, status="complete", elapsed_seconds=5, cold_seconds=5, decisions=2,
                    requests=[{"verification": {"verified": True}}, {"verification": {"verified": True}}],
                    evidence=[{"path": str(artifact), "sha256": sha256(artifact.read_bytes()).hexdigest()}],
                    shifts=[0, 1], adjacent_status="certified_false_tail_limit",
                    candidate_status="certified_true_shape",
                )
            attempt = Attempt(reservation, outcome)
            if attempt.status == "complete":
                completed[key] = attempt
            return attempt

        with TemporaryDirectory() as directory:
            results = Path(directory)
            out = results / "calibration"
            config_path = results / "config.json"
            config_path.write_text(json.dumps(CONFIG))
            from fuss_cert.ledger import append_event
            append_event(results / "ledger.jsonl", event="manual_command", gate=3, elapsed_seconds=10)
            source = results / "comparison.json"
            source.write_text(json.dumps({"exact_match": True}))
            smoke = results / "controls.json"
            archived = results / "controls-config.json"
            archived.write_text(json.dumps({"study_id": CONFIG["study_id"], "controls": CONFIG["controls"]}))
            smoke.write_text(json.dumps({
                "verified": True, "config_sha256": sha256(archived.read_bytes()).hexdigest(),
                "checks": {"root_charts": {"verified": True}, "equality": {"verified": True}},
                "branches_reached": {"root": 1},
            }))
            for stage, evidence in [("source-check", source), ("smoke", smoke)]:
                append_event(results / "ledger.jsonl", event="stage_outcome", stage=stage, phase="correctness",
                             gate=2, status="complete", returncode=0, attempt_id=stage, evidence=[str(evidence)])
            with (patch("fuss_cert.protocol.run_tuple", side_effect=fake_runner),
                  patch("fuss_cert.protocol.budget_headroom", return_value=available)):
                partial = run.calibrate(config_path, out)
                self.assertEqual(partial["selection"]["status"], "incomplete_calibration")
                self.assertEqual(len(partial["missing"]), 32)
                self.assertIsNone(partial["selection"]["projections"]["full"]["seconds"])
                self.assertEqual([row["status"] for row in partial["rows"][:4]],
                                 ["complete", "complete", "budget_limit", "missing"])
                resumed = run.calibrate(config_path, out)
                self.assertEqual(resumed["selection"]["tier"], "full")
                self.assertEqual(len(completed), 34)
                self.assertEqual(len(attempts), 35)
                self.assertEqual([route for _, route in requested[3:7]],
                                 ["descartes_first", "root_reference", "root_reference", "descartes_first"])
                self.assertEqual(len(list(DictReader((out / CALIBRATION_CSV).read_text().splitlines()))), 34)
                self.assertEqual(json.loads((out / CALIBRATION_EVIDENCE).read_text()), resumed)
