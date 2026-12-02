from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

from fuss_cert import controls, source
from fuss_cert.certify import decide
from fuss_cert.law import Budget
from fuss_cert.verify import verify_certificate


class ControlTests(unittest.TestCase):
    def test_rejects_replaced_source_theorem_case(self):
        config = json.loads((Path(__file__).parent.parent / "config.json").read_text())
        config["controls"]["source_theorems"][0]["load"] = "1/12"
        with self.assertRaises(ValueError):
            controls.theorem_cases(config)

    def test_source_theorem_cases_and_both_adjacent_shifts(self):
        def parameters(d, s, gap, load, shift):
            return d, Fraction(s), Fraction(gap), Fraction(load), shift

        config = json.loads((Path(__file__).parent.parent / "config.json").read_text())
        cases = controls.theorem_cases(config)
        self.assertEqual(list(cases), [
            parameters(2, "3/2", "2/5", "1/10", 1),
            parameters(2, "3/2", "2/5", "1/3", 1),
            parameters(2, "3/2", "2/5", "2/3", 3),
            parameters(2, "3/2", "2/5", "9/10", 28),
            parameters(3, "7/3", "2", "1/2", 5),
            parameters(4, "7/3", "2", "1/2", 5),
            parameters(8, "7/3", "2", "1/2", 4),
            parameters(16, "7/3", "2", "1/2", 4),
        ])
        for d, s, gap, load, shift in cases:
            with self.subTest(d=d, load=load):
                h = (d - load) / (d - 1)
                q = load * h ** (d - 1)
                limit_power = ((s + gap) / s) ** gap.denominator * h ** gap.numerator
                self.assertGreater(limit_power * q ** ((shift - 1) * gap.denominator), 1)
                self.assertLessEqual(limit_power * q ** (shift * gap.denominator), 1)
                for b, status in (
                    (shift, "certified_true_shape"),
                    (shift - 1, "certified_false_tail_limit"),
                ):
                    case = (d, s, s + gap, load / d, b)
                    budget = Budget(monotonic() + 8)
                    result = decide(*case, "descartes_first", budget)
                    replay = verify_certificate(result, case, budget=budget, expected_route="descartes_first")
                    self.assertEqual(result["status"], status)
                    self.assertEqual(replay.status, status)
                    self.assertTrue(replay.verified)

    def test_exact_ratio_and_compound_poisson_controls(self):
        result = controls.logic_controls()
        self.assertEqual(result["binary_ratio"]["observed"], ["9/8", "13/16"])
        self.assertEqual(result["ternary_ratio"]["observed"], "23/24")
        compound = result["compound_poisson"]
        self.assertEqual(compound["classification"], "out_of_family")
        self.assertLess(Fraction(compound["J_at_2_upper_bound"]), 15)
        self.assertLess(Fraction(compound["limiting_ratio_upper_bound"]), 1)
        self.assertTrue(compound["verified"])

    def test_source_comparison_distinguishes_exact_and_display_changes(self):
        with TemporaryDirectory() as directory:
            archived = Path(directory) / "original" / "verification_results.json"
            observed = Path(directory) / "rerun" / "verification_results.json"
            for path, sign, logarithm in ((archived, -1, -225.4001877), (observed, 1, -225.4001878)):
                path.parent.mkdir()
                path.write_text(json.dumps({"rare_tail_scan": {"first_failure_for_m9": {
                    "log10_tail_S1": logarithm,
                    "previous_k_difference_certificate": {"sign": sign},
                }}}))
            result = source.compare_source_file(archived, observed)
            self.assertFalse(result["byte_equal"])
            self.assertFalse(result["exact_match"])
            self.assertEqual(
                [(item["field"][-1], item["classification"]) for item in result["differences"]],
                [("log10_tail_S1", "floating_display"), ("sign", "exact_field")],
            )

    def test_source_optimization_guard_rejects_nonempty_setting(self):
        self.assertIsNone(source.require_source_assertions(0, ""))
        for flag, environment in ((1, ""), (0, "0"), (0, "1")):
            with self.subTest(flag=flag, environment=environment), self.assertRaises(ValueError):
                source.require_source_assertions(flag, environment)
