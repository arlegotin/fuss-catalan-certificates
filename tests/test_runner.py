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


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        from fuss_cert import confirmation

        self.confirmation = confirmation
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = self.root / "ledger.jsonl"
        self.path = self.root / "protocol.lock.json"
        self.out = self.root / "locked"
        self.config = json.loads(Path("config.json").read_text())
        self.plan = confirmation.expanded_schedules(self.config, "full")
        self.config["main"] = {"d": [3], "s": ["1/10", "25"], "gap": ["1/7"], "load": ["1/10"]}
        self.config["timing"]["repeated_base_cases"] = 1
        self.lock = {
            "schema_version": 1, "tier": "full", "config": self.config, "config_sha256": "config",
            "measured_code_sha256": runner.measured_code_sha256(),
            "scheduled_decisions": runner.scheduled_decisions(self.config, "full"),
            "schedules": confirmation.expanded_schedules(self.config, "full"),
        }
        self.path.write_text(json.dumps(self.lock))
        self.launches = []
        self.evidence = {}
        self.headroom = {"experiment_seconds": 5000, "calendar_seconds": 5000, "decisions": 1200,
                         "disk_growth_bytes": 1000000, "disk_free_bytes": 1000000}
        self.start_patches(
            patch.object(confirmation, "_verify_binding"),
            patch.object(confirmation, "_gate2_unchanged"),
            patch.object(confirmation, "budget_headroom", return_value=self.headroom),
            patch.object(confirmation, "run_tuple", side_effect=self.fake_tuple),
        )

    def start_patches(self, *patches):
        for active in patches:
            active.start()
            self.addCleanup(active.stop)

    def fake_tuple(self, case, route, limits, ledger):
        from hashlib import sha256

        self.launches.append((case, route, limits.execution_id))
        count = len(self.launches)
        identifier = f"synthetic-{count}"
        key = {"phase": limits.phase, "case": case.to_record(), "route": route,
               "execution_id": limits.execution_id}
        self.assertEqual(ledger, self.ledger)
        self.assertEqual(limits.expected_code_sha256, self.lock["measured_code_sha256"])
        self.assertEqual(limits.worker_command, None)
        self.assertEqual(limits.protocol_sha256, sha256(self.path.read_bytes()).hexdigest())
        hashes = {"code_sha256": limits.expected_code_sha256, "protocol_sha256": limits.protocol_sha256,
                  "config_sha256": limits.config_sha256}
        reservation = append_event(ledger, event="tuple_start", status="reserved", work_key=key,
                                   phase=limits.phase, attempt_id=identifier, **hashes)
        modifiers = self.evidence.get(count, {})
        status = modifiers.get("status", "complete")
        shifts = list(case.shifts or (1, 2))
        if case.kind == "shape_only":
            labels = ("certified_true_shape", "certified_false_shape")
        else:
            labels = ("certified_false_tail_limit", modifiers.get("candidate", "certified_true_shape"))
        negative = labels[1] == "certified_false_finite"
        requests = []
        for index, (shift, label) in enumerate(zip(shifts, labels)):
            finite = negative and index == 1
            verification = {"status": label, "verified": modifiers.get("verified", True),
                            "counterexample": finite, "witness_replay": "exact direct sum" if finite else None}
            certificate = {"status": label, "tail": {"sign": 1 if index == 0 else modifiers.get("tail", -1)}}
            if finite:
                certificate["witness"] = {"k": "0x3", "left": "0x1", "right": "0x2"}
            requests.append({"shift": shift, "certificate": certificate, "verification": verification})

        artifact = self.root / f"{identifier}.json"
        retained = []
        if status == "complete":
            artifact.write_text(json.dumps({"binding": dict(key, **hashes, attempt_id=identifier),
                                            "case": case.to_record(), "kind": case.kind, "status": status,
                                            "shifts": shifts, "requests": requests}))
            retained = [{"kind": "tuple", "path": str(artifact), "sha256": sha256(artifact.read_bytes()).hexdigest()}]
        else:
            requests = []
        timing = {"inner_seconds": 0.1, "components_seconds": {"search": 0.05}, "core_seconds": 0.1}
        outcome = append_event(
            ledger, event="tuple_outcome", attempt_id=identifier, phase=limits.phase, status=status,
            reason=modifiers.get("reason"), decisions=0 if status == "budget_limit" else 2,
            cold_seconds=0.2, timing=timing, evidence=retained, shifts=shifts, counterexample=negative,
            adjacent_status=labels[0], candidate_status=labels[1],
            requests=[{"shift": request["shift"], "status": request["verification"]["status"],
                       "verification": request["verification"]} for request in requests], **hashes,
        )
        return runner.Attempt(reservation, outcome)

    def phase(self, phase="main"):
        out = self.out if phase == "main" else self.root / phase
        return self.confirmation.run_phase(self.path, phase, out, ledger=self.ledger)

    def test_locked_order_and_repeat_strata(self):
        main = self.plan["main"]
        original = [row for row in main if row["execution_id"] == "original"]
        self.assertEqual(len(original), 288)
        for index in range(144):
            first, second = original[2 * index:2 * index + 2]
            self.assertEqual(first["case_id"], second["case_id"])
            self.assertEqual((first["route"], second["route"]),
                             (DESCARTES, ROOT) if index % 2 == 0 else (ROOT, DESCARTES))
        repeats = [row for row in main if row["execution_id"] != "original"]
        self.assertEqual(len(repeats), 72)
        selected = {(row["case"]["d"], row["case"]["load"]) for row in repeats}
        self.assertEqual(len(selected), 12)
        for case_id in {row["case_id"] for row in repeats}:
            for route in (DESCARTES, ROOT):
                self.assertEqual([row["execution_id"] for row in main
                                  if row["case_id"] == case_id and row["route"] == route],
                                 ["original", "repeat-1", "repeat-2", "repeat-3"])

    def test_stopped_manifest_retains_missing_work_and_resumes_once(self):
        self.evidence[3] = {"status": "budget_limit", "reason": "temporary stop"}
        stopped = self.phase()
        self.assertEqual(stopped["status"], "budget_limit")
        self.assertEqual([row["status"] for row in stopped["executions"][:4]],
                         ["complete", "complete", "budget_limit", "missing"])
        resumed = self.phase()
        self.assertEqual(resumed["status"], "complete")
        self.assertEqual(len(self.launches), 11)
        self.assertEqual(self.launches[2], self.launches[3])
        self.assertEqual(len({(case, route, execution) for case, route, execution in self.launches}), 10)
        self.assertEqual(sum(event["decisions"] for event in read_events(self.ledger)), 20)
        self.assertEqual(resumed["executions"][0]["attempts"][0]["outcome"]["timing"]["inner_seconds"], 0.1)
        self.assertEqual(len(resumed["executions"][2]["attempts"]), 2)
        self.assertEqual(json.loads((self.out / "manifest.json").read_text()), resumed)
        self.phase()
        self.assertEqual(len(self.launches), 11)

    def test_verified_admissible_witness_stops_immediately(self):
        self.evidence[1] = {"candidate": "certified_false_finite"}
        result = self.phase()
        self.assertEqual(result["status"], "counterexample")
        self.assertEqual(result["counterexample"]["witness_k"], 3)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(result["executions"][1]["status"], "missing")
        stress = self.phase("stress")
        self.assertEqual(stress["status"], "blocked")
        self.assertEqual(len(self.launches), 1)

    def test_unverified_or_tail_inadmissible_witness_invalidates_correctness(self):
        self.evidence[1] = {"candidate": "certified_false_finite", "tail": 1}
        result = self.phase()
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["counterexample"])
        self.assertEqual(self.phase("stress")["status"], "blocked")
        self.assertEqual(len(self.launches), 1)

    def test_unverified_finite_claim_never_discharges_counterexample(self):
        self.evidence[1] = {"candidate": "certified_false_finite", "verified": False}
        result = self.phase()
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["counterexample"])
        self.assertEqual(len(self.launches), 1)

    def test_independent_contradiction_invalidates_both_without_retry(self):
        self.evidence[2] = {"candidate": "certified_false_finite"}
        result = self.phase()
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["counterexample"])
        self.assertEqual([item.status for item in runner.read_attempts(self.ledger)], ["complete", "complete"])
        self.assertTrue(all(item.invalidation for item in runner.read_attempts(self.ledger)))
        self.assertEqual(self.phase()["status"], "invalid")
        self.assertEqual(len(self.launches), 2)

    def test_stress_requires_finished_main_and_preserved_reserve(self):
        self.assertEqual(self.phase("stress")["status"], "blocked")
        self.assertFalse(self.launches)
        self.evidence[1] = {"status": "unresolved_time"}
        self.assertEqual(self.phase()["status"], "complete")
        self.assertEqual(self.phase()["executions"][0]["status"], "unresolved_time")
        self.headroom["calendar_seconds"] = 0
        self.assertEqual(self.phase("stress")["status"], "budget_limit")
        self.assertEqual(len(self.launches), 10)
        self.headroom["calendar_seconds"] = 5000
        stress = self.phase("stress")
        self.assertEqual(stress["status"], "complete")
        self.assertEqual(len(self.launches), 34)
        for route in (DESCARTES, ROOT):
            executions = [row for row in stress["executions"] if row["route"] == route]
            self.assertEqual(sum(row["attempts"][0]["outcome"]["decisions"] for row in executions), 24)
            shape = [row["case"] for row in executions if row["group"] == "C"]
            self.assertEqual(len(shape), 4)
            self.assertTrue(all(row["shifts"] == [1, 65536] and "load" not in row for row in shape))

    def test_later_failed_correctness_gate_blocks_stress_after_main_completion(self):
        self.assertEqual(self.phase()["status"], "complete")
        with patch.object(self.confirmation, "_gate2_unchanged", side_effect=ValueError("Gate 2 failed")):
            stress = self.phase("stress")
        self.assertEqual(stress["status"], "blocked")
        self.assertEqual(stress["reason"], "Gate 2 failed")
        self.assertTrue(all(row["status"] == "missing" for row in stress["executions"]))
        self.assertEqual(len(self.launches), 10)

    def test_corrupted_retained_attempt_stops_before_new_work(self):
        self.evidence[2] = {"status": "budget_limit", "reason": "temporary stop"}
        self.assertEqual(self.phase()["status"], "budget_limit")
        (self.root / "synthetic-1.json").write_text("{}")
        failed = self.phase()
        self.assertEqual(failed["status"], "invalid")
        self.assertEqual(failed["executions"][0]["status"], "invalid")
        self.assertEqual(failed["executions"][2]["status"], "missing")
        self.assertEqual(len(self.launches), 2)

    def test_conflicting_freeze_is_exclusive(self):
        before = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            self.confirmation.freeze_protocol(self.root / "missing-config.json", self.root / "absent", self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def interrupt_freeze_after_publication(self):
        config, calibration = self.root / "config.json", self.root / "calibration"
        self.path.unlink()
        for gate in (2, 3):
            append_event(self.ledger, event="gate", gate=gate, status="passed")
        with patch.object(self.confirmation, "_register_freeze", side_effect=KeyboardInterrupt, create=True):
            with self.assertRaises(KeyboardInterrupt):
                self.confirmation._seal_freeze(self.path, self.lock, config, calibration, self.ledger, monotonic())
        self.assertTrue(self.path.is_file())
        self.assertFalse(any(event.get("gate") == 4 and event["event"] == "gate"
                             for event in read_events(self.ledger)))
        return config, calibration

    def test_interrupted_freeze_registers_the_same_immutable_bytes(self):
        config, calibration = self.interrupt_freeze_after_publication()
        before, inode = self.path.read_bytes(), self.path.stat().st_ino
        with self.assertRaises(FileExistsError):
            self.confirmation.freeze_protocol(config, self.root / "different-calibration", self.path)
        with patch.object(self.confirmation, "_verify_frozen_files", create=True):
            recovered = self.confirmation.freeze_protocol(config, calibration, self.path)
        self.assertEqual(recovered, self.lock)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.stat().st_ino, inode)
        receipt = read_events(self.ledger)[-1]
        self.assertEqual((receipt["event"], receipt["gate"], receipt["status"]), ("gate", 4, "passed"))
        with self.assertRaises(FileExistsError):
            self.confirmation.freeze_protocol(config, calibration, self.path)

    def test_interrupted_freeze_rejects_tampered_pending_bytes(self):
        config, calibration = self.interrupt_freeze_after_publication()
        self.path.chmod(0o644)
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "digest"):
            self.confirmation.freeze_protocol(config, calibration, self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(any(event.get("gate") == 4 and event["status"] == "passed"
                             for event in read_events(self.ledger)))

    def test_interrupted_stress_reservation_consumes_its_routes_actual_cap(self):
        from hashlib import sha256

        self.assertEqual(self.phase()["status"], "complete")
        entry = self.lock["schedules"]["stress"][0]
        work = {name: entry[name] for name in ("case", "route", "execution_id")}
        append_event(
            self.ledger, event="tuple_start", phase="stress", attempt_id="lost-stress", status="reserved",
            work_key=dict(work, phase="stress"), reservation_outcome_event="tuple_outcome",
            reserved_seconds=1, reserved_prefix_terms=0, reserved_decisions=2,
            code_sha256=self.lock["measured_code_sha256"], config_sha256=self.lock["config_sha256"],
            protocol_sha256=sha256(self.path.read_bytes()).hexdigest(),
        )
        stress = self.phase("stress")
        self.assertEqual(stress["status"], "budget_limit")
        self.assertEqual(len(self.launches), 33)
        blocked = [row for row in stress["executions"] if row["status"] == "budget_limit"]
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0]["route"], entry["route"])
        self.assertFalse(blocked[0]["attempts"])
        self.assertEqual(stress["executions"][0]["attempts"][0]["outcome"]["status"], "interrupted")
        for route in (DESCARTES, ROOT):
            rows = [row for row in stress["executions"] if row["route"] == route]
            self.assertEqual(sum(attempt["outcome"]["decisions"] for row in rows
                                 for attempt in row["attempts"]), 24)
        self.assertEqual(stress["charged_decisions_by_route"], {DESCARTES: 24, ROOT: 24})
        self.assertEqual(self.phase("stress")["status"], "budget_limit")
        self.assertEqual(len(self.launches), 33)
