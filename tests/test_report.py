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
