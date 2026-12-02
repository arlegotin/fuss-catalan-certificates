from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from fuss_cert.ledger import append_event, read_events


class EarlyReportTests(unittest.TestCase):
    def test_report_names_last_gate_reason_and_evidence_without_a_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            ledger = results / "ledger.jsonl"
            out = Path(directory) / "REPORT.md"
            append_event(ledger, event="gate", gate=1, status="stopped",
                         reason="Target hardware inaccessible", evidence=["results/environment.json"])
            append_event(ledger, event="manual", command=["python", "-m", "unittest"],
                         elapsed_seconds=1.5, decisions=2, prefix_terms=11)
            completed = subprocess.run(
                [sys.executable, "-m", "fuss_cert", "report", "--results", str(results), "--out", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            report = out.read_text()
            self.assertIn("Gate 1", report)
            self.assertIn("Target hardware inaccessible", report)
            self.assertIn("results/environment.json", report)
            self.assertIn("Prefix terms charged | 11", report)

    def test_report_remains_available_after_experimental_budget_is_spent(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            ledger = results / "ledger.jsonl"
            out = Path(directory) / "REPORT.md"
            append_event(ledger, event="gate", gate=3, status="stopped",
                         reason="Experimental budget exhausted", elapsed_seconds=14_400)
            completed = subprocess.run(
                [sys.executable, "-m", "fuss_cert", "report", "--results", str(results), "--out", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("Last reached gate: **Gate 3**", out.read_text())
            self.assertIn("Experimental budget exhausted", out.read_text())

    def test_ledger_preserves_previous_event_bytes_and_charge_units(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "ledger.jsonl"
            append_event(ledger, event="first", elapsed_seconds=2.5, decisions=2, prefix_terms=7)
            previous = ledger.read_bytes()
            append_event(ledger, event="second")
            self.assertTrue(ledger.read_bytes().startswith(previous))
            first, second = read_events(ledger)
            self.assertEqual(first["schema_version"], 1)
            self.assertEqual((first["elapsed_seconds"], first["decisions"], first["prefix_terms"]), (2.5, 2, 7))
            self.assertEqual((second["elapsed_seconds"], second["decisions"], second["prefix_terms"]), (0, 0, 0))

    def test_report_remains_available_after_project_disk_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            out = Path(directory) / "REPORT.md"
            append_event(
                results / "ledger.jsonl", event="gate", gate=1,
                status="stopped", reason="Project disk budget exhausted", disk_baseline_bytes=-(2**31),
            )
            completed = subprocess.run(
                [sys.executable, "-m", "fuss_cert", "report", "--results", str(results), "--out", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("Project disk budget exhausted", out.read_text())

    def test_report_uses_current_blocker_and_omits_resolved_stage_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            ledger = results / "ledger.jsonl"
            out = Path(directory) / "REPORT.md"
            append_event(ledger, event="gate", gate=1, status="stopped", reason="Old gate reason")
            append_event(ledger, event="stage_outcome", stage="inspect", gate=1,
                         status="failed", reason="Probe failed", evidence=["old-inspection.json"])
            append_event(ledger, event="stage_outcome", stage="inspect", gate=1,
                         status="complete", evidence=["new-inspection.json"])
            append_event(ledger, event="stage_outcome", stage="derive", gate=1,
                         status="failed", reason="Replay failed")
            completed = subprocess.run(
                [sys.executable, "-m", "fuss_cert", "report", "--results", str(results), "--out", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            content = out.read_text()
            self.assertIn("Replay failed", content)
            self.assertIn("new-inspection.json", content)
            self.assertNotIn("Old gate reason", content)
            self.assertNotIn("Probe failed", content)
            self.assertNotIn("old-inspection.json", content)

    def test_report_links_stderr_and_names_failed_stage_command(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            out = root / "REPORT.md"
            command = [sys.executable, "-m", "fuss_cert"]
            failure = subprocess.run(
                [*command, "stage", "--docs", str(root / "empty-docs"), "--out", str(root / "inputs"),
                 "--provenance", str(results / "provenance.json")],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(failure.returncode, 0)
            subprocess.run(
                [*command, "report", "--results", str(results), "--out", str(out)],
                capture_output=True, text=True, check=True,
            )
            content = out.read_text()
            self.assertIn("Blocked command: `python -m fuss_cert stage --docs", content)
            failure_log = next(path for path in (results / "stage-stderr").glob("*.log")
                               if path.stat().st_size)
            self.assertIn(str(failure_log), content)
            self.assertIn("catalan_transport_note.pdf", failure_log.read_text())
            self.assertIn("No such file or directory", content)
            self.assertIn("catalan_transport_note.pdf", content)

    def test_passed_gate_reason_is_informational(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            out = Path(directory) / "REPORT.md"
            append_event(results / "ledger.jsonl", event="gate", gate=1, status="passed",
                         reason="Verified originals and environment")
            subprocess.run(
                [sys.executable, "-m", "fuss_cert", "report", "--results", str(results), "--out", str(out)],
                capture_output=True, text=True, check=True,
            )
            content = out.read_text()
            self.assertIn("Gate 1 status: passed.", content)
            self.assertIn("Verified originals and environment", content)
            self.assertNotIn("Recorded reason:", content)


def execution(case_id, route, status, *, round_id="original", attempts=()):
    return {
        "case_id": case_id, "route": route, "status": status, "execution_id": round_id,
        "attempts": list(attempts), "case": {"d": 3, "s": "1/10", "gap": "1/7", "load": "1/2"},
        "analytic_control": True, "kind": "probability", "group": None,
        "active_attempt_id": attempts[-1]["attempt_id"] if attempts else None,
    }


def attempted(identifier, status="complete", elapsed=0.25, *, invalidated=False, supersedes=None):
    return {
        "attempt_id": identifier,
        "reservation": {"tuple_ceiling_seconds": 120, "supersedes": supersedes},
        "outcome": {"status": status, "elapsed_seconds": elapsed, "cold_seconds": elapsed,
                    "decisions": 2, "prefix_terms": 3, "requests": []},
        "invalidation": {"reason": "incorrect implementation"} if invalidated else None,
    }


class FinalReportTests(unittest.TestCase):
    def test_partial_plan_counts_base_cases_once_and_excludes_invalid_pairs(self):
        from fuss_cert.report import analyze_phases

        shortcut, reference = "descartes_first", "root_reference"
        rows = [
            execution("first", shortcut, "complete", attempts=[attempted("a")]),
            execution("first", reference, "unresolved_time", attempts=[attempted("b", "unresolved_time", 120)]),
            execution("first", shortcut, "complete", round_id="repeat-1", attempts=[attempted("c")]),
            execution("first", reference, "complete", round_id="repeat-1", attempts=[attempted("d")]),
            execution("second", shortcut, "complete", attempts=[
                attempted("e", invalidated=True), attempted("f", supersedes="e"),
            ]),
            execution("second", reference, "missing"),
        ]
        replay = {"attempts": {name: {"status": "verified", "decision": {"shifts": [0, 1], "truth": True}}
                               for name in "acdf"}}
        summary = analyze_phases({"main": {"executions": rows, "status": "pending"}}, replay)
        coverage = [row for row in summary["coverage"] if row["dimension"] == "all"]
        self.assertEqual(len(coverage), 1)
        self.assertEqual((coverage[0]["scheduled"], coverage[0]["any_verified"],
                          coverage[0]["matched_verified"]), (2, 2, 0))
        self.assertEqual(summary["phases"][0]["charged_decisions"], 12)
        self.assertEqual(summary["phases"][0]["charged_prefix_terms"], 18)
        self.assertEqual(summary["phases"][0]["charged_seconds"], 121.25)
        self.assertEqual(summary["phases"][0]["replacements"], 1)
        self.assertEqual({row["attempt_status"] for row in summary["attempts"]},
                         {"complete", "unresolved_time", "missing", "invalidated"})
        self.assertEqual({row["execution_id"] for row in summary["pairs"]}, {"repeat-1"})

    def test_projection_stop_names_unfunded_tier_and_observed_driver(self):
        from fuss_cert.artifacts import write_json
        from fuss_cert.report import report

        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            append_event(results / "ledger.jsonl", event="gate", gate=3,
                         status="stopped", reason="projection cap")
            write_json(results / "calibration" / "calibration.json", {
                "selection": {"status": "projection_stop", "tier": "stop",
                              "projections": {"reduced": {"seconds": 9000, "failures": ["main_seconds"]}}},
                "rows": [{"case_id": "high-load-probe", "route": "root_reference", "status": "complete",
                          "cold_seconds": 105, "calibration_stress": True}],
            })
            out = Path(directory) / "report.md"
            report(results, out)
            self.assertIn("high-load-probe", out.read_text())
            self.assertIn("scheduling estimate", out.read_text())
            self.assertIn("main_seconds", out.read_text())

    def test_witness_and_complete_tier_have_distinct_verdicts(self):
        from fuss_cert.report import claim_rows

        complete = {
            "coverage": [{"phase": "main", "dimension": "all", "value": "all",
                          "scheduled": 1, "matched_verified": 1}, {
                          "phase": "main", "dimension": "domain", "value": "outside",
                          "scheduled": 1, "matched_verified": 1}],
            "phases": [{"phase": "main", "status": "complete", "disagreements": 0}],
            "pairs": [{"phase": "main"}], "witnesses": [], "shape_failures": [],
        }
        gates = {1: {"status": "passed"}, 2: {"status": "passed"}}
        claims = {r["claim"]: r["status"] for r in claim_rows(gates, complete, {"status": "passed"})}
        self.assertEqual(claims["Locked finite extension"], "supported")
        complete["witnesses"].append({"case_id": "x", "witness_k": 12})
        claims = {r["claim"]: r["status"] for r in claim_rows(gates, complete, {"status": "passed"})}
        self.assertEqual(claims["Locked finite extension"], "falsified")

    def test_gate_two_stop_is_reported_without_any_benchmark_tables(self):
        from fuss_cert.report import report

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            ledger = results / "ledger.jsonl"
            append_event(ledger, event="gate", gate=1, status="passed")
            append_event(ledger, event="gate", gate=2, status="failed", reason="exact source discrepancy")
            out = root / "REPORT.md"
            report(results, out)
            self.assertIn("Last reached gate: **Gate 2**", out.read_text())
            self.assertIn("exact source discrepancy", out.read_text())
            self.assertNotIn("## Paired timing", out.read_text())
            self.assertFalse(out.with_suffix(".tables").exists())

    def test_gate_two_history_does_not_override_invalid_or_unreplayed_controls(self):
        from hashlib import sha256
        from fuss_cert.artifacts import write_json
        from fuss_cert.evidence import HASH_MANIFEST, VERIFICATION, snapshot_digest
        from fuss_cert.report import report

        cases = (
            ("invalid", {"source": {"status": "verified"}, "smoke": {"status": "verified"}},
             [{"scope": "reproduced source scan.csv", "reason": "digest differs"}], "invalid"),
            ("inconclusive", {"source": {"status": "verified"},
                              "smoke": {"status": "unreplayed", "reason": "reporting reserve exhausted"}},
             [], "inconclusive"),
            ("passed", {"source": {"status": "verified"}, "smoke": {"status": "verified"}}, [], "supported"),
        )
        for status, controls, errors, expected in cases:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                results = root / "results"
                ledger = results / "ledger.jsonl"
                append_event(ledger, event="gate", gate=2, status="passed",
                             reason="Source reproduction and exact controls passed on the original run")
                write_json(results / "source/comparison.json", {
                    "exact_match": True, "files": {"scan.csv": {
                        "fields_compared": 2, "differences": [], "byte_equal": True,
                    }},
                })
                write_json(results / "smoke/controls.json", {
                    "verified": True, "checks": {"remote_tail": {
                        "short_scan": {"checked_through": 100}, "witness_scan": {"first_violation": 616},
                    }, "forced_prefix": {"verified": True}},
                })
                receipt = results / VERIFICATION
                (results / HASH_MANIFEST).write_text("")
                write_json(receipt, {
                    "schema_version": 1, "status": status, "controls": controls, "protocol_sha256": None,
                    "files": [], "binding_errors": errors,
                    "ledger_evidence_sha256": snapshot_digest(read_events(ledger)),
                    "hash_manifest_sha256": sha256(b"").hexdigest(),
                })
                append_event(ledger, event="gate", gate=7, status=status,
                             evidence=[{"path": str(receipt), "sha256": sha256(receipt.read_bytes()).hexdigest()}])
                output = root / "REPORT.md"
                report(results, output)
                content = output.read_text()
                self.assertIn(f"| Source reproduction and exact controls | {expected} |", content)
                self.assertIn("The retained source comparison recorded a pass for exact fields.", content)
                self.assertIn("The retained smoke record reports", content)
                if errors:
                    self.assertIn("Source reproduction replay is invalid", content)
                if controls["smoke"]["status"] == "unreplayed":
                    self.assertIn("Smoke control replay is unreplayed", content)
                    self.assertIn("reporting reserve exhausted", content)

    def test_report_links_only_tables_emitted_for_the_current_receipt(self):
        from pathlib import Path
        from unittest.mock import patch
        from fuss_cert.report import report

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            append_event(results / "ledger.jsonl", event="gate", gate=2, status="passed")
            output = root / "REPORT.md"
            table_dir = output.with_suffix(".tables")
            table_dir.mkdir()
            stale = table_dir / "pairs.csv"
            stale.write_text("stale timing result\n")
            with patch("fuss_cert.report._load_replay", return_value={"status": "invalid"}):
                report(results, output)
            content = output.read_text()
            self.assertNotIn("REPORT.tables/pairs.csv", content)
            self.assertIn("REPORT.tables/claims.csv", content)
            self.assertEqual(stale.read_text(), "stale timing result\n")

    def test_paired_timing_claim_requires_a_valid_main_measured_pair(self):
        from fuss_cert.report import claim_rows

        gates = {4: {"status": "passed"}, 5: {"status": "passed"}}
        summary = {"coverage": [], "witnesses": [], "shape_failures": [],
                   "phases": [{"phase": "main", "status": "complete", "disagreements": 0}]}
        replay = {"status": "passed"}
        paired = {"descartes_first_cold_seconds": 0.1, "root_reference_cold_seconds": 0.2}

        def verdict():
            claims = {r["claim"]: r["status"] for r in claim_rows(gates, summary, replay)}
            return claims["Paired route comparison"]

        for phase in ["calibration", "stress", "main"]:
            summary["pairs"] = [{"phase": phase, **(paired if phase != "main" else {})}]
            self.assertEqual(verdict(), "inconclusive")
        summary["pairs"] = [{"phase": "main", **paired}]
        self.assertEqual(verdict(), "supported")
        gates[4]["status"] = "failed"
        self.assertEqual(verdict(), "inconclusive")
        gates[4]["status"] = "passed"
        summary["phases"][0]["status"] = "invalid"
        self.assertEqual(verdict(), "invalid")

    def test_report_remains_available_after_the_shared_reporting_reserve(self):
        from fuss_cert.evidence import RESERVE_SECONDS

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            ledger = results / "ledger.jsonl"
            out = root / "REPORT.md"
            append_event(ledger, event="gate", gate=3, status="stopped", reason="projection cap")
            append_event(ledger, event="manual", phase="reporting", elapsed_seconds=RESERVE_SECONDS)
            command = [sys.executable, "-m", "fuss_cert"]
            verified = subprocess.run([*command, "verify-all", "--results", str(results)],
                                      capture_output=True, text=True, check=False)
            self.assertNotEqual(verified.returncode, 0)
            subprocess.run([*command, "report", "--results", str(results), "--out", str(out)],
                           capture_output=True, text=True, check=True)
            self.assertIn("projection cap", out.read_text())
            report_start = next(event for event in read_events(ledger)
                                if event["event"] == "stage_start" and event["stage"] == "report")
            self.assertLessEqual(report_start["reserved_seconds"], 30)

    def test_report_leads_with_replayed_brackets_and_unique_witness_cases(self):
        from unittest.mock import patch
        from fuss_cert.report import report

        shortcut, reference = "descartes_first", "root_reference"
        for state in ("complete", "missing", "witness"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                results = root / "results"
                append_event(results / "ledger.jsonl", event="gate", gate=4, status="passed")
                rows = [execution("positive", shortcut, "complete", attempts=[attempted("p1")]),
                        execution("positive", reference, "complete", attempts=[attempted("p2")])]
                checked = {name: {"status": "verified", "decision": {"shifts": [0, 1], "truth": True}}
                           for name in ("p1", "p2")}
                if state == "missing":
                    rows.append(execution("unrun", shortcut, "missing"))
                if state == "witness":
                    witness = {"witness_k": 8, "shift": 1, "path": "witness.json", "method": "exact"}
                    for name, route in (("w1", shortcut), ("w2", reference)):
                        rows.append(execution("reversal", route, "complete", attempts=[attempted(name)]))
                        checked[name] = {"status": "verified", "decision": {"shifts": [0, 1], "truth": False},
                                         "witness": witness}
                phases = {"main": {"status": "complete", "executions": rows}}
                receipt = {"status": "passed", "attempts": checked}
                out = root / "REPORT.md"
                with patch("fuss_cert.report.study_inputs", return_value=(None, None, None, phases, {})), patch(
                    "fuss_cert.report._load_replay", return_value=receipt,
                ):
                    report(results, out)
                lead = out.read_text().split("## Claim verdicts")[0]
                self.assertIn("1 of " + ("1" if state == "complete" else "2") + " scheduled original main cases", lead)
                self.assertIn("exact rejection at the adjacent lower shift", lead)
                if state == "complete":
                    self.assertIn("0 verified finite counterexamples", lead)
                elif state == "witness":
                    self.assertIn("1 distinct exact case with a verified finite reversal", lead)
                else:
                    self.assertNotIn("0 verified finite counterexamples", lead)

    def test_emergency_reporting_grace_is_cumulative_and_ledger_only(self):
        from fuss_cert.evidence import RESERVE_SECONDS

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            ledger = results / "ledger.jsonl"
            out = root / "REPORT.md"
            append_event(ledger, event="gate", gate=3, status="stopped", reason="projection cap")
            append_event(ledger, event="manual", phase="reporting", elapsed_seconds=RESERVE_SECONDS + 27)
            command = [sys.executable, "-m", "fuss_cert", "report", "--results", str(results)]
            subprocess.run([*command, "--out", str(out)], capture_output=True, text=True, check=True)
            content = out.read_text()
            self.assertIn("Ledger-only report", content)
            self.assertIn("projection cap", content)
            self.assertNotIn("## Claim verdicts", content)
            report_starts = [event for event in read_events(ledger)
                             if event["event"] == "stage_start" and event["stage"] == "report"]
            self.assertLessEqual(report_starts[-1]["reserved_seconds"], 3)
            append_event(ledger, event="manual", phase="reporting", elapsed_seconds=3)
            second = root / "retry.md"
            completed = subprocess.run([*command, "--out", str(second)], capture_output=True, text=True, check=False)
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("administrative reporting grace is exhausted", completed.stderr)
            self.assertFalse(second.exists())

    def test_preflight_statement_requires_recorded_full_suite_before_freeze(self):
        from unittest.mock import patch
        from fuss_cert.report import report

        full = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
        protocol = {"tier": "full", "git": {"commit": "test"}, "measured_code_sha256": "test",
                    "environment": {"file": {"path": "results/environment.json"}}}
        for preflight in (False, True):
            with self.subTest(preflight=preflight), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                results = root / "results"
                ledger = results / "ledger.jsonl"
                append_event(ledger, event="gate", gate=2, status="passed")
                append_event(ledger, event="manual_command", argv=full, status="failed", exit_code=1)
                append_event(ledger, event="manual_command", argv=[*full, "-p", "test_report.py"],
                             status="complete", exit_code=0)
                if preflight:
                    append_event(ledger, event="manual_command", argv=full, status="complete", exit_code=0,
                                 utc="2026-12-01T10:00:00+00:00")
                append_event(ledger, event="gate", gate=4, status="passed",
                             protocol={"path": "protocol.lock.json"})
                append_event(ledger, event="manual_command", argv=full, status="complete", exit_code=0,
                             utc="2026-12-02T10:00:00+00:00")
                output = root / "REPORT.md"
                with patch("fuss_cert.report.study_inputs", return_value=(protocol, None, None, {}, {})):
                    report(results, output)
                content = output.read_text()
                self.assertNotIn("passed 89 tests", content)
                self.assertNotIn("2026-12-02T10:00:00", content)
                if preflight:
                    self.assertIn("successful full unit-test discovery before freeze", content)
                    self.assertIn("2026-12-01T10:00:00", content)
                else:
                    self.assertNotIn("successful full unit-test discovery before freeze", content)

    def test_reporting_charge_includes_previous_reports_before_current_outcome(self):
        from fuss_cert.report import report

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = root / "results"
            ledger = results / "ledger.jsonl"
            append_event(ledger, event="stage_outcome", stage="report", phase="reporting",
                         status="complete", elapsed_seconds=2.25)
            append_event(ledger, event="stage_outcome", stage="verify-all", phase="reporting",
                         status="complete", elapsed_seconds=1.5)
            append_event(ledger, event="stage_start", stage="report", phase="reporting",
                         status="running", attempt_id="current")
            output = root / "REPORT.md"
            report(results, output)
            content = output.read_text()
            self.assertIn("| Reporting seconds charged | 3.750 |", content)
            self.assertIn("before the current report render and its outcome", content)
