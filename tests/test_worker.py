from pathlib import Path
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from fuss_cert.worker import Limits, supervise


class WorkerTests(unittest.TestCase):
    def test_worker_times_out_and_retains_stderr(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stderr = root / "worker.stderr"
            outcome = supervise(
                [sys.executable, "-c", "import sys, time; print('started', file=sys.stderr); time.sleep(20)"],
                stderr=stderr, disk_root=root, limits=Limits(deadline=monotonic() + 0.6),
            )
            self.assertEqual(outcome.status, "timeout")
            self.assertGreaterEqual(outcome.elapsed_seconds, 0.5)
            self.assertLess(outcome.elapsed_seconds, 3)
            self.assertEqual(stderr.read_text(), "started\n")
            self.assertIsNone(outcome.peak_rss_bytes)
            self.assertGreater(outcome.child_max_rss_bytes, 0)

    def test_group_rss_sample_and_child_high_water_are_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # A brief child peak can be invisible to the group sampler.
            with patch("fuss_cert.worker._group_rss", return_value=4096):
                outcome = supervise(
                    [sys.executable, "-c", "import time; data = bytearray(16 * 2**20); time.sleep(0.15)"],
                    stderr=root / "worker.stderr", disk_root=root,
                    limits=Limits(deadline=monotonic() + 3, rss_bytes=8 * 2**20),
                )
            self.assertEqual(outcome.status, "rss_limit")
            self.assertEqual(outcome.peak_rss_bytes, 4096)
            self.assertGreater(outcome.child_max_rss_bytes, 8 * 2**20)

    def test_worker_declines_launch_when_disk_reserve_cannot_be_met(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            outcome = supervise(
                [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"],
                stderr=root / "worker.stderr", disk_root=root,
                limits=Limits(deadline=monotonic() + 5, min_free_bytes=10**30),
            )
            self.assertEqual(outcome.status, "disk_limit")
            self.assertFalse(marker.exists())

    def test_worker_terminates_process_when_observed_rss_exceeds_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outcome = supervise(
                [sys.executable, "-c", "import time; data = bytearray(32 * 2**20); time.sleep(20)"],
                stderr=root / "worker.stderr", disk_root=root,
                limits=Limits(deadline=monotonic() + 3, rss_bytes=16 * 2**20),
            )
            self.assertEqual(outcome.status, "rss_limit")
            self.assertGreater(outcome.peak_rss_bytes, 16 * 2**20)

    def test_worker_stops_when_new_disk_bytes_exceed_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outcome = supervise(
                [sys.executable, "-c", f"open({str(root / 'data')!r}, 'wb').write(bytes(4096)); "
                 "import time; time.sleep(20)"],
                stderr=root / "worker.stderr", disk_root=root,
                limits=Limits(deadline=monotonic() + 3, max_new_bytes=1024, disk_baseline_bytes=0),
            )
            self.assertEqual(outcome.status, "disk_limit")
            self.assertEqual(outcome.peak_new_disk_bytes, 4096)

    def test_worker_includes_descendants_in_process_group_rss(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            descendant = "import time; data = bytearray(48 * 2**20); time.sleep(20)"
            parent = (
                f"import subprocess, sys; "
                f"subprocess.run([sys.executable, '-c', {descendant!r}]);"
            )
            outcome = supervise(
                [sys.executable, "-c", parent],
                stderr=root / "worker.stderr", disk_root=root,
                limits=Limits(deadline=monotonic() + 3, rss_bytes=32 * 2**20),
            )
            self.assertEqual(outcome.status, "rss_limit")
            self.assertGreater(outcome.peak_rss_bytes, 32 * 2**20)
            self.assertLess(outcome.child_max_rss_bytes, 32 * 2**20)
