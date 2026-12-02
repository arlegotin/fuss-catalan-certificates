from fractions import Fraction
import json
from math import gcd, lcm
from pathlib import Path
import tempfile
import unittest

from fuss_cert.__main__ import main
from fuss_cert.derivations import derive
from fuss_cert.ledger import read_events


class DerivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.out = Path(directory.name) / "derivations"
        cls.record = derive(cls.out)

    def test_derivative_matches_every_coefficient_of_equation_12(self):
        expected = [[4, 12, 13, 6, 1], [30, 60, 39, 8], [65, 78, 21], [45, 18]]
        self.assertEqual(self.record["shape_derivative"]["coefficients"], expected)
        self.assertEqual(self.record["shape_derivative"]["residual"], [])

    def test_index_difference_matches_every_coefficient_of_equation_13(self):
        expected = [
            [120, 226, 125, 15, -5, -1],
            [618, 767, 230, -11, -8],
            [1056, 771, 72, -21],
            [708, 234, -18],
            [162],
        ]
        coefficients = self.record["index_difference"]["coefficients"]
        self.assertEqual(coefficients, expected)
        self.assertEqual(coefficients[4], [162])
        self.assertEqual(sum(value * 5**i for i, value in enumerate(coefficients[0])), 0)
        self.assertEqual(self.record["index_difference"]["residual"], [])

    def test_adverse_ratio_step_is_exact(self):
        self.assertEqual(Fraction(self.record["adverse_ratio_step"]), Fraction(23, 24))

    def test_raw_leading_coefficient_and_top_cancellations_include_zero_shift(self):
        rows = self.record["shifted_difference_fixtures"]
        covered = set()
        for row in rows:
            d, s, t, b = row["d"], Fraction(row["s"]), Fraction(row["t"]), row["b"]
            with self.subTest(d=d, s=s, t=t, b=b):
                raw = [Fraction(value) for value in row["raw_coefficients"]]
                expected = d**d * (d - 1)**(d - 1) * (
                    Fraction(3 * b, 2) + (t - s) * (t + s + 2 * d - 1) / (2 * d * (d - 1))
                )
                self.assertEqual(len(raw), 2 * d + 1)
                self.assertEqual(raw[-2:], [0, 0])
                self.assertGreater(raw[-3], 0)
                self.assertEqual(raw[-3], expected)
                self.assertEqual(row["leading_residual"], "0")
                covered.add((d, b == 0))
        self.assertTrue({(d, zero) for d in (2, 3, 4, 8, 16) for zero in (False, True)} <= covered)

    def test_shifted_difference_matches_fixed_primitives_from_the_blueprint(self):
        expected = {
            (3, "1/2", "3/4", 1): [27075, 105985, 143128, 78472, 15024],
            (3, "16", "33/2", 1): [-244647, -81830, -4891, 705, 63],
            (4, "7/3", "19/6", 2): [
                42249631840, 153115294658, 218532190113, 156195261360,
                58790479185, 11110856832, 830570112,
            ],
        }
        for row in self.record["shifted_difference_fixtures"]:
            key = row["d"], row["s"], row["t"], row["b"]
            if key in expected:
                raw = [Fraction(value) for value in row["raw_coefficients"][:-2]]
                denominator = lcm(*(value.denominator for value in raw))
                integers = [int(value * denominator) for value in raw]
                divisor = gcd(*integers)
                self.assertEqual([value // divisor for value in integers], expected.pop(key))
        self.assertFalse(expected)

    def test_replay_writes_the_record_it_returns(self):
        self.assertEqual(json.loads((self.out / "coefficients.json").read_text()), self.record)


class DerivationCommandTests(unittest.TestCase):
    def test_derive_charges_shared_constructive_ledger_and_records_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            out = Path(directory) / "other" / "derivations"
            self.assertEqual(main(["derive", "--out", str(out), "--results", str(results)]), 0)
            start, end = read_events(results / "ledger.jsonl")
            self.assertEqual(start["event"], "stage_start")
            self.assertEqual(end["event"], "stage_outcome")
            self.assertEqual(end["status"], "complete")
            self.assertEqual(end["gate"], 1)
            self.assertEqual(end["phase"], "constructive")
            evidence = out / "coefficients.json"
            self.assertEqual(end["evidence"], [str(evidence)])
            self.assertEqual(json.loads(evidence.read_text())["shape_derivative"]["residual"], [])
