import json
from pathlib import Path
import tempfile
import unittest

from fuss_cert.run import inspect_target


class EnvironmentTests(unittest.TestCase):
    def test_inspection_writes_constraints_and_marks_missing_probes(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "environment.json"
            record = inspect_target(out)
            self.assertEqual(record, json.loads(out.read_text()))
            self.assertGreater(record["clock"]["resolution_seconds"], 0)
            self.assertGreater(record["disk"]["free_bytes"], 0)
            self.assertEqual(record["limits"]["minimum_free_disk_bytes"], 4 * 2**30)
            self.assertEqual(record["limits"]["max_new_disk_bytes"], 2 * 2**30)
            self.assertIn("freeze", record["python"])
            memory = record["physical_ram_bytes"]
            if memory is not None:
                self.assertEqual(record["limits"]["max_rss_bytes"], min(4 * 2**30, memory // 5))
            else:
                self.assertIn("physical_ram_bytes", record["unavailable"])
                self.assertFalse(record["target_timing_available"])
