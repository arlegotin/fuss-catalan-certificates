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
