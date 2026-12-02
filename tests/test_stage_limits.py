from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from fuss_cert.ledger import append_event


class StageLimitsTests(unittest.TestCase):
    def test_constructive_cap_prevents_inspection(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            append_event(results / "ledger.jsonl", event="manual_command", gate=1, elapsed_seconds=900)
            out = results / "environment.json"
            result = subprocess.run(
                [sys.executable, "-m", "fuss_cert", "inspect", "--out", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("constructive", result.stderr)
            self.assertFalse(out.exists())

    def test_no_new_experiments_at_global_launch_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            append_event(results / "ledger.jsonl", event="manual_command", gate=4, elapsed_seconds=12_000)
            out = results / "environment.json"
            result = subprocess.run(
                [sys.executable, "-m", "fuss_cert", "inspect", "--out", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("launch", result.stderr)
            self.assertFalse(out.exists())

    def test_all_stage_commands_reject_ledger_alias_without_mutating_it(self):
        for command, output_option in (("stage", "--provenance"), ("inspect", "--out"), ("report", "--out")):
            for alias_style in ("same", "symbolic", "hard"):
                with self.subTest(command=command, alias=alias_style), tempfile.TemporaryDirectory() as directory:
                    results = Path(directory)
                    ledger = results / "ledger.jsonl"
                    append_event(ledger, event="gate", gate=1, status="stopped")
                    before = ledger.read_bytes()
                    alias = results / "alias"
                    if alias_style == "same":
                        alias = ledger
                    elif alias_style == "symbolic":
                        alias.symlink_to(ledger)
                    else:
                        alias.hardlink_to(ledger)
                    options = {
                        "report": ["--results", str(results)],
                        "stage": ["--out", str(results / "inputs")],
                        "inspect": [],
                    }
                    result = subprocess.run(
                        [sys.executable, "-m", "fuss_cert", command, output_option, str(alias), *options[command]],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("aliases the ledger", result.stderr)
                    self.assertEqual(ledger.read_bytes(), before)
