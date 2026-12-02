from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import PropertyMock, patch

from fuss_cert import polynomial
from fuss_cert.certify import decide
from fuss_cert.law import Budget
from fuss_cert.verify import verify_certificate

from test_certify import EQUALITY_CASE, PREFIX_CASE, RARE_CASE


ROOT_ROUTE = "root_reference"


def budget(seconds=8, **limits):
    return Budget(monotonic() + seconds, **limits)


class ChartTests(unittest.TestCase):
    def chart(self, coeffs):
        from fuss_cert.sturm import verify_chart

        make_chart = getattr(polynomial, "root_chart", None)
        self.assertIsNotNone(make_chart, "exact chart producer is unavailable")
        chart = make_chart(coeffs, budget())
        self.assertTrue(verify_chart(coeffs, chart, budget=budget()))
        self.assertTrue(verify_chart(coeffs, chart.to_record(), budget=budget()))
        return chart

    def test_exact_origin_points_multiplicities_and_signs(self):
        for coeffs, origin, points, signs, one_trough in (
            ((0, -1, 1), 1, ((1, 1),), (-1, 1), True),
            ((4, -4, 1), 0, ((2, 2),), (1, 1), True),
            ((1, 0, 1), 0, (), (1,), True),
            ((-6, 11, -6, 1), 0, ((1, 1), (2, 1), (3, 1)), (-1, 1, -1, 1), False),
            ((-1, 3), 0, ((Fraction(1, 3), 1),), (-1, 1), True),
            ((Fraction(-1, 7), Fraction(3, 7)), 0, ((Fraction(1, 3), 1),), (-1, 1), True),
            ((0, 0, 1), 2, (), (1,), True),
        ):
            with self.subTest(coeffs=coeffs):
                chart = self.chart(coeffs)
                self.assertEqual(chart.origin_multiplicity, origin)
                self.assertEqual(tuple((r.lower, r.multiplicity) for r in chart.roots), points)
                self.assertTrue(all(r.lower == r.upper for r in chart.roots))
                self.assertEqual(tuple(sample.sign for sample in chart.samples), signs)
                self.assertIs(chart.one_trough, one_trough)

    def test_irrational_intervals_have_nonroot_endpoints_and_correct_multiplicity(self):
        for coeffs, multiplicity, signs in (((-2, 0, 1), 1, (-1, 1)),
                                             ((4, 0, -4, 0, 1), 2, (1, 1))):
            with self.subTest(coeffs=coeffs):
                chart = self.chart(coeffs)
                self.assertEqual(len(chart.roots), 1)
                root, = chart.roots
                self.assertGreater(root.lower, 0)
                self.assertLess(root.lower ** 2, 2)
                self.assertGreater(root.upper ** 2, 2)
                self.assertEqual(root.multiplicity, multiplicity)
                self.assertEqual(tuple(sample.sign for sample in chart.samples), signs)

    def test_touching_initial_intervals_and_rational_points_are_separated(self):
        # (4x²-1)(2x²-1)(x²-1) has positives 1/2, sqrt(1/2), and 1.
        chart = self.chart((-1, 0, 7, 0, -14, 0, 8))
        first, middle, last = chart.roots
        self.assertEqual(first.lower, Fraction(1, 2))
        self.assertEqual(last.upper, 1)
        self.assertLess(first.upper, middle.lower)
        self.assertLess(middle.lower ** 2, Fraction(1, 2))
        self.assertGreater(middle.upper ** 2, Fraction(1, 2))
        self.assertLess(middle.upper, last.lower)

    def test_checker_rejects_missing_root_bad_multiplicity_and_incorrect_sign(self):
        from fuss_cert.sturm import verify_chart

        coeffs = (-6, 11, -6, 1)
        chart = self.chart(coeffs)
        for changed in (
            replace(chart, roots=chart.roots[:-1], samples=chart.samples[:-2] + chart.samples[-1:]),
            replace(chart, roots=chart.roots[:-1] + (replace(chart.roots[-1], multiplicity=2),)),
            replace(chart, samples=(replace(chart.samples[0], sign=1),) + chart.samples[1:]),
            replace(chart, origin_multiplicity=1),
        ):
            self.assertFalse(verify_chart(coeffs, changed))

    def test_checker_rejects_interval_endpoint_relabeling(self):
        from fuss_cert.sturm import verify_chart

        chart = self.chart((-2, 0, 1))
        changed = chart.to_record()
        changed["roots"][0]["kind"] = "point"
        self.assertFalse(verify_chart((-2, 0, 1), changed))
        coeffs = (-1, 0, 1)
        chart = self.chart(coeffs)
        changed = chart.to_record()
        changed["roots"][0].update(kind="open", lower=["0x1", "0x2"])
        changed["samples"][0]["point"] = ["0x1", "0x4"]
        self.assertFalse(verify_chart(coeffs, changed))

    def test_root_cutoff_is_strictly_above_the_last_root_bound(self):
        from fuss_cert.sturm import verify_root_cutoff

        coeffs = (-6, 11, -6, 1)
        chart = self.chart(coeffs)
        self.assertEqual(chart.cutoff, 4)
        self.assertTrue(verify_root_cutoff(coeffs, chart, 4))
        self.assertFalse(verify_root_cutoff(coeffs, chart, 3))
        self.assertFalse(verify_root_cutoff((6, -11, 6, -1), chart, 4))


class RootRouteTests(unittest.TestCase):
    def test_reference_agrees_on_task_four_fixtures_and_rejects_chart_tampering(self):
        for case in (EQUALITY_CASE, PREFIX_CASE, RARE_CASE):
            with self.subTest(case=case):
                allowance = budget()
                record = decide(*case, ROOT_ROUTE, allowance)
                alternative = decide(*case, "descartes_first", budget())
                replay = verify_certificate(record, case, budget=allowance, expected_route=ROOT_ROUTE)
                self.assertTrue(replay.verified)
                self.assertEqual(replay.status, alternative["status"])
                if record["tail"]["sign"] <= 0:
                    self.assertEqual(record["proof"], "root")
                    altered = deepcopy(record)
                    altered["chart"]["samples"][0]["sign"] *= -1
                    self.assertEqual(verify_certificate(altered, case).status, "invalid")

    def test_precheck_rejects_before_any_root_execution(self):
        timings = {}
        with patch.object(polynomial, "root_chart", side_effect=AssertionError, create=True):
            record = decide(*RARE_CASE, ROOT_ROUTE, budget(), timings=timings)
        self.assertEqual(record["status"], "certified_false_tail_limit")
        self.assertNotIn("root", timings)

    def test_prefix_replays_a_root_cutoff_when_the_dyadic_bound_exceeds_the_endpoint(self):
        allowance = budget(max_prefix_endpoint=6)
        with patch.object(polynomial.RootChart, "one_trough", new_callable=PropertyMock,
                          return_value=False):
            record = decide(*PREFIX_CASE, ROOT_ROUTE, allowance)
        self.assertEqual(record["status"], "certified_true_prefix")
        self.assertEqual(record["suffix"]["kind"], "root")
        self.assertEqual(record["suffix"]["cutoff"], "0x5")
        self.assertEqual(record["checked_through"], "0x4")
        self.assertTrue(verify_certificate(record, PREFIX_CASE, budget=allowance).verified)
        record["suffix"]["cutoff"] = "0x4"
        self.assertEqual(verify_certificate(record, PREFIX_CASE).status, "invalid")

    def test_root_subcap_kills_and_reaps_child_before_dyadic_fallback(self):
        with TemporaryDirectory() as directory:
            pid_path = Path(directory) / "child"
            command = (
                sys.executable, "-c",
                "import os, sys, time; from pathlib import Path; "
                "Path(sys.argv[1]).write_text(f'{os.getpid()} {os.getpgrp()}'); time.sleep(10)",
                str(pid_path),
            )
            timings = {}
            allowance = budget(root_phase_seconds=0.25)
            with patch.object(polynomial, "_ROOT_COMMAND", command, create=True):
                record = decide(*PREFIX_CASE, ROOT_ROUTE, allowance, timings=timings)
            self.assertEqual(record["status"], "certified_true_prefix")
            self.assertEqual(record["root_fallback"], "unresolved_time")
            self.assertEqual(record["suffix"]["cutoff"], "0x8")
            self.assertGreater(timings["root"], 0)
            self.assertGreater(timings["prefix"], 0)
            self.assertEqual(allowance.prefix_terms, 15)
            child, group = map(int, pid_path.read_text().split())
            self.assertEqual(group, os.getpgrp())
            with self.assertRaises(ProcessLookupError):
                os.kill(child, 0)
            self.assertTrue(verify_certificate(record, PREFIX_CASE, budget=allowance).verified)

    def test_fallback_cannot_restart_the_tuple_deadline(self):
        timings = {}
        allowance = budget(0.25, root_phase_seconds=5)
        command = (sys.executable, "-c", "import time; time.sleep(10)")
        with patch.object(polynomial, "_ROOT_COMMAND", command, create=True):
            record = decide(*PREFIX_CASE, ROOT_ROUTE, allowance, timings=timings)
        self.assertEqual(record["status"], "unresolved_time")
        self.assertEqual(record["root_fallback"], "unresolved_time")
        self.assertEqual(allowance.prefix_terms, 0)
        self.assertGreater(timings["root"], 0)

    def test_unavailable_root_dependency_leaves_pure_python_evidence_usable(self):
        with patch.object(polynomial, "find_spec", return_value=None, create=True):
            reference = decide(*PREFIX_CASE, ROOT_ROUTE, budget())
            standalone = decide(*PREFIX_CASE, "descartes_first", budget())
        self.assertEqual(reference["status"], "blocked_dependency")
        self.assertEqual(verify_certificate(reference, PREFIX_CASE).status, "blocked_dependency")
        self.assertEqual(verify_certificate(standalone, PREFIX_CASE).status, "certified_true_shape")

    def test_unavailable_checker_blocks_root_replay_but_not_descartes(self):
        reference = decide(*PREFIX_CASE, ROOT_ROUTE, budget())
        standalone = decide(*PREFIX_CASE, "descartes_first", budget())
        with patch.dict(sys.modules, {"fuss_cert.sturm": None}):
            self.assertEqual(verify_certificate(reference, PREFIX_CASE).status, "blocked_dependency")
            self.assertTrue(verify_certificate(standalone, PREFIX_CASE).verified)


if __name__ == "__main__":
    unittest.main()
