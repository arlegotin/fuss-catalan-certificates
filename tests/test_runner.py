from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fuss_cert.ledger import append_event, read_events
import fuss_cert.run as runner


DESCARTES = "descartes_first"
ROOT = "root_reference"


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = self.root / "results" / "ledger.jsonl"
        self.assertTrue(hasattr(runner, "run_tuple"), "tuple runner is unavailable")
        self.case = runner.Case(2, 9, 1, "1/8")
        self.limits = runner.TupleLimits(
            phase="calibration", out=self.ledger.parent / "calibration", disk_root=self.root,
            tuple_seconds=3, min_free_bytes=0,
        )

    def run_tuple(self, route=DESCARTES, **overrides):
        return runner.run_tuple(self.case, route, replace(self.limits, **overrides), self.ledger)

    def evidence(self, attempt):
        return json.loads(Path(attempt.outcome["evidence"][0]["path"]).read_text())

    def slow_root_command(self):
        return (sys.executable, "-c", "import sys; from fuss_cert import polynomial; "
                "from fuss_cert._tuple_worker import main; polynomial._ROOT_COMMAND = "
                "(sys.executable, '-c', 'import time; time.sleep(10)'); sys.exit(main(sys.argv[1:]))")

    def test_root_timeout_falls_back_and_replay_uses_the_same_term_allowance(self):
        attempt = self.run_tuple(ROOT, root_phase_seconds=0.15, worker_command=self.slow_root_command(),
                                 prefix_terms_per_tuple=30)
        self.assertEqual(attempt.status, "complete")
        self.assertEqual(attempt.outcome["prefix_terms"], 30)
        self.assertEqual(attempt.outcome["decisions"], 2)
        self.assertEqual(attempt.outcome["adjacent_status"], "certified_false_tail_limit")
        self.assertEqual(attempt.outcome["candidate_status"], "certified_true_prefix")
        self.assertFalse(attempt.outcome["counterexample"])
        evidence = self.evidence(attempt)
        self.assertEqual([item["shift"] for item in evidence["requests"]], [0, 1])
        self.assertEqual(evidence["requests"][1]["certificate"]["root_fallback"], "unresolved_time")
        self.assertTrue(all(item["verification"]["verified"] for item in evidence["requests"]))
        self.assertGreater(attempt.outcome["cold_seconds"], evidence["timing"]["inner_seconds"])

    def test_replay_can_exhaust_remaining_prefix_allowance(self):
        attempt = self.run_tuple(ROOT, root_phase_seconds=0, prefix_terms_per_tuple=29)
        self.assertEqual(attempt.status, "unresolved_size")
        self.assertEqual(attempt.outcome["prefix_terms"], 29)
        candidate = self.evidence(attempt)["requests"][1]
        self.assertEqual(candidate["certificate"]["status"], "certified_true_prefix")
        self.assertFalse(candidate["verification"]["verified"])
        self.assertEqual(candidate["verification"]["status"], "unresolved_size")

    def test_dead_worker_keeps_stderr_and_conservatively_charges_reservation(self):
        command = (sys.executable, "-c", "import os,sys; print('lost worker', file=sys.stderr, "
                   "flush=True); os._exit(17)")
        attempt = self.run_tuple(worker_command=command, max_total_prefix_terms=7)
        self.assertEqual(attempt.status, "failed")
        self.assertEqual(attempt.outcome["decisions"], 2)
        self.assertEqual(attempt.outcome["prefix_terms"], 7)
        self.assertEqual(Path(attempt.outcome["stderr"]).read_text(), "lost worker\n")
        self.assertEqual([item.attempt_id for item in runner.read_attempts(self.ledger)], [attempt.attempt_id])

    def test_restart_reconciles_pending_reservation_once_before_enforcing_request_cap(self):
        append_event(
            self.ledger, event="tuple_start", attempt_id="lost", phase="calibration",
            reservation_outcome_event="tuple_outcome", reserved_seconds=8,
            reserved_decisions=2, reserved_prefix_terms=5,
        )
        for _ in range(2):
            attempt = self.run_tuple(max_decisions=3, planned_decisions=0)
            self.assertEqual(attempt.status, "budget_limit")
        events = read_events(self.ledger)
        self.assertEqual(sum(event["decisions"] for event in events), 2)
        self.assertEqual(sum(event["prefix_terms"] for event in events), 5)
        outcomes = [event for event in events if event["event"] == "tuple_outcome"]
        self.assertEqual([event["status"] for event in outcomes], ["interrupted", "budget_limit", "budget_limit"])

    def test_completed_attempt_can_be_reused_then_invalidated_and_rerun_explicitly_once(self):
        first = self.run_tuple(config_sha256="config", protocol_sha256="original-lock")
        self.assertEqual(first.status, "complete")
        again = self.run_tuple(config_sha256="config", protocol_sha256="original-lock")
        self.assertEqual(first.attempt_id, again.attempt_id)
        with self.assertRaisesRegex(ValueError, "protocol"):
            self.run_tuple(config_sha256="config", protocol_sha256="different-lock")
        with self.assertRaisesRegex(ValueError, "code"):
            self.run_tuple(config_sha256="config", protocol_sha256="original-lock", expected_code_sha256="stale")
        for _ in range(2):
            runner.invalidate_attempts(self.ledger, [first.attempt_id], reason="shared solver defect",
                                       replacement_code_sha256=runner.measured_code_sha256())
        second = self.run_tuple(config_sha256="config", protocol_sha256="original-lock")
        self.assertNotEqual(first.attempt_id, second.attempt_id)
        self.assertEqual(second.reservation["supersedes"], first.attempt_id)
        self.assertEqual(self.run_tuple(config_sha256="config", protocol_sha256="original-lock").attempt_id,
                         second.attempt_id)
        self.assertTrue(Path(first.outcome["evidence"][0]["path"]).is_file())
        self.assertEqual(sum(event["decisions"] for event in read_events(self.ledger)), 4)

    def test_shape_only_records_include_both_fixed_shifts_and_omit_probability(self):
        self.case = runner.Case(3, 250, "2/5", shifts=(1, 65536))
        attempt = self.run_tuple(phase="stress")
        self.assertEqual(attempt.status, "complete")
        evidence = self.evidence(attempt)
        self.assertEqual(evidence["kind"], "shape_only")
        self.assertNotIn("load", evidence["case"])
        self.assertEqual([item["shift"] for item in evidence["requests"]], [1, 65536])
        for item in evidence["requests"]:
            self.assertNotIn("p", item["certificate"]["input"])
            self.assertTrue(item["verification"]["verified"])
        self.assertEqual(attempt.outcome["decisions"], 2)
        self.assertFalse(attempt.outcome["counterexample"])

    def test_attempt_cannot_spend_calls_protected_for_the_frozen_schedule(self):
        append_event(self.ledger, event="manual_command", decisions=3)
        attempt = self.run_tuple(phase="repair", max_decisions=8, planned_decisions=4)
        self.assertEqual(attempt.status, "budget_limit")
        self.assertEqual(attempt.outcome["decisions"], 0)
        self.assertIsNone(attempt.outcome["returncode"])

    def test_watchdog_retains_elapsed_checkpoint_and_kills_a_stalled_worker(self):
        command = (sys.executable, "-c", "import sys,time; print('started', file=sys.stderr, "
                   "flush=True); time.sleep(10)")
        attempt = self.run_tuple(worker_command=command, tuple_seconds=1.35, prefix_terms_per_tuple=7)
        self.assertEqual(attempt.status, "unresolved_time")
        self.assertLess(attempt.outcome["returncode"], 0)
        checkpoints = [event for event in read_events(self.ledger) if event["event"] == "tuple_checkpoint"]
        self.assertTrue(checkpoints)
        self.assertGreater(checkpoints[0]["observed_elapsed_seconds"], 0)
        self.assertIsNone(checkpoints[0]["observed_prefix_terms"])
        self.assertEqual(attempt.outcome["prefix_terms"], 7)

    def test_shape_shift_cap_applies_even_without_a_tail_search(self):
        self.case = runner.Case(3, 250, "2/5", shifts=(1, 65536))
        attempt = self.run_tuple(phase="stress", max_shift=1)
        self.assertEqual(attempt.status, "unresolved_size")
        self.assertEqual(attempt.outcome["requests"][1]["status"], "unresolved_size")
        self.assertFalse(attempt.outcome["requests"][1]["verification"]["verified"])

    def test_each_published_request_has_an_independently_addressable_hash(self):
        attempt = self.run_tuple()
        for entry, shift in zip(attempt.outcome["evidence"][1:], (0, 1), strict=True):
            record = json.loads(Path(entry["path"]).read_text())
            self.assertEqual(record["input"]["b"], hex(shift))
            self.assertEqual(record["attempt"], attempt.attempt_id)
        last = Path(attempt.outcome["evidence"][-1]["path"])
        last.write_text("{}\n")
        with self.assertRaisesRegex(ValueError, "digest differs"):
            self.run_tuple()
        self.assertEqual(len(runner.read_attempts(self.ledger)), 1)

    def test_repair_never_launches_the_same_affected_confirmation_twice(self):
        first = self.run_tuple(phase="main")
        digest = runner.measured_code_sha256()
        runner.invalidate_attempts(self.ledger, [first.attempt_id], reason="first defect",
                                   replacement_code_sha256=digest)
        repair = self.run_tuple(phase="main")
        self.assertEqual(repair.status, "complete")
        runner.invalidate_attempts(self.ledger, [repair.attempt_id], reason="second defect",
                                   replacement_code_sha256=digest)
        stopped = self.run_tuple(phase="main")
        self.assertEqual(stopped.status, "budget_limit")
        self.assertIn("confirmation rerun", stopped.outcome["reason"])
        self.assertEqual(sum(event["decisions"] for event in read_events(self.ledger)), 4)

    def test_existing_report_accepts_tuple_evidence_hash_entries(self):
        from fuss_cert.report import report

        path = self.root / "cert.json"
        append_event(self.ledger, event="tuple_outcome", attempt_id="retained", phase="calibration",
                     status="complete", evidence=[{"path": str(path), "sha256": "digest"}])
        output = self.root / "report.md"
        report(self.ledger.parent, output)
        self.assertIn(str(path), output.read_text())

    def test_invalidation_rejects_a_conflicting_member_before_writing_any_member(self):
        for attempt_id in ("first", "second"):
            append_event(self.ledger, event="tuple_start", attempt_id=attempt_id, phase="main")
            append_event(self.ledger, event="tuple_outcome", attempt_id=attempt_id, status="complete")
        runner.invalidate_attempts(self.ledger, ["second"], reason="previous defect",
                                   replacement_code_sha256="earlier")
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "different replacement code"):
            runner.invalidate_attempts(self.ledger, ["first", "second"], reason="shared defect",
                                       replacement_code_sha256="new")
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_grouped_invalidation_retry_uses_the_legacy_cycle_and_one_event(self):
        for attempt_id in ("first", "second", "third"):
            append_event(self.ledger, event="tuple_start", attempt_id=attempt_id, phase="main")
            append_event(self.ledger, event="tuple_outcome", attempt_id=attempt_id, status="complete")
        append_event(self.ledger, event="tuple_invalidation", attempt_id="first", repair_id="original-cycle",
                     phase="main", reason="shared defect", replacement_code_sha256="replacement")
        for _ in range(2):
            runner.invalidate_attempts(self.ledger, ["first", "second", "third"], reason="shared defect",
                                       replacement_code_sha256="replacement")
        self.assertEqual([attempt.invalidation["repair_id"] for attempt in runner.read_attempts(self.ledger)],
                         ["original-cycle"] * 3)
        invalidations = [entry for entry in read_events(self.ledger) if entry["event"] == "tuple_invalidation"]
        self.assertEqual(len(invalidations), 2)

    def test_worker_and_parent_reject_a_verified_candidate_with_failing_tail(self):
        from fuss_cert import _tuple_worker
        from fuss_cert.certify import _record
        from fuss_cert.runner import _validate_response
        from fuss_cert.verify import Verification

        binding = {"route": DESCARTES, "attempt_id": "wrong-bracket"}
        request = {"case": self.case.to_record(), "binding": binding,
                   "deadline": monotonic() + 3, "arithmetic_limits": {}}
        status = "certified_false_tail_limit"

        def fake_decision(d, s, t, p, shift, route, budget, *, attempt, timings):
            return dict(_record((d, s, t, p, shift), route, attempt), status=status,
                        proof="tail_limit", tail={"sign": 1})

        with (patch.object(_tuple_worker, "find_tail_shift", return_value=SimpleNamespace(lo=0, hi=1)),
              patch.object(_tuple_worker, "decide", side_effect=fake_decision),
              patch.object(_tuple_worker, "verify_certificate", return_value=Verification(status))):
            result = _tuple_worker.execute(request, self.root / "checkpoint.json")
        with self.subTest("worker"):
            self.assertEqual(result["status"], "invalid")
            self.assertIn("candidate", result["reason"])
        with self.subTest("parent"):
            result["status"] = "complete"
            with self.assertRaisesRegex(ValueError, "candidate"):
                _validate_response(result, self.case, binding, reserved_terms=0)

    def test_root_child_setup_is_subtracted_only_from_the_core_metric(self):
        from fuss_cert import _tuple_worker, polynomial
        from fuss_cert.certify import _record
        from fuss_cert.verify import Verification

        child = (
            "from time import monotonic, sleep; module = monotonic(); import json, sys; json.load(sys.stdin); "
            "before = monotonic(); sleep(.03); after = monotonic(); "
            "print(json.dumps(dict(status='complete', peak_integer_bits=1, "
            "timing=dict(module_started_monotonic=module, sympy_import_started_monotonic=before, "
            "sympy_import_finished_monotonic=after), "
            "chart=dict(origin_multiplicity='0x0', roots=[], samples=[dict(point=['0x1','0x1'],sign=1)]))))"
        )
        request = {"case": self.case.to_record(), "binding": {"route": ROOT, "attempt_id": "timed-root"},
                   "deadline": monotonic() + 3, "arithmetic_limits": {}}

        def fake_decision(d, s, t, p, shift, route, budget, *, attempt, timings):
            record = _record((d, s, t, p, shift), route, attempt)
            if shift == 1:
                self.assertTrue(polynomial.root_chart((1,), budget).one_trough)
                return dict(record, status="certified_true_shape", tail={"sign": -1})
            return dict(record, status="certified_false_tail_limit", tail={"sign": 1})

        with (patch.object(_tuple_worker, "find_tail_shift", return_value=SimpleNamespace(lo=0, hi=1)),
              patch.object(_tuple_worker, "decide", side_effect=fake_decision),
              patch.object(_tuple_worker, "verify_certificate",
                           side_effect=lambda record, *args, **kwargs: Verification(record["status"])),
              patch.object(polynomial, "_ROOT_COMMAND", (sys.executable, "-c", child))):
            result = _tuple_worker.execute(request, self.root / "checkpoint.json")
        timing = result["timing"]
        root_measurement, = timing["root_children"]
        self.assertGreaterEqual(root_measurement["sympy_import_seconds"], 0.02)
        self.assertGreaterEqual(root_measurement["setup_seconds"], root_measurement["sympy_import_seconds"])
        self.assertAlmostEqual(timing["inner_seconds"] - timing["core_seconds"],
                               root_measurement["setup_seconds"])
