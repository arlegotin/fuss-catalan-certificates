from copy import deepcopy
from fractions import Fraction
import json
from time import monotonic
import unittest

from fuss_cert.certify import (
    canonical_json,
    decide,
    decide_forced_prefix,
    distance,
    finite_witness_control,
    prefix_sum,
)
from fuss_cert.law import Budget, coefficient
from fuss_cert.polynomial import dyadic_cutoff, ratio_polynomial, raw_ratio_polynomial, variations
from fuss_cert.verify import verify_certificate


PREFIX_CASE = (2, 9, 10, Fraction(1, 16), 1)
EQUALITY_CASE = (3, Fraction(11664, 54797), Fraction(78125, 109594), Fraction(1, 25), 1)
RARE_CASE = (2, 1, 9, Fraction(1, 8), 8)
ROUTE = "descartes_first"


def fresh_budget(**limits):
    return Budget(deadline=monotonic() + 10, **limits)


def direct_prefix(d, u, p, n):
    r = p * (1 - p) ** (d - 1)
    return sum((coefficient(d, u, j) * r ** j for j in range(n)), Fraction(0))


class PolynomialTests(unittest.TestCase):
    def test_exact_primitive_vectors(self):
        fixtures = (
            ((3, Fraction(1, 2), Fraction(3, 4), 1), (27075, 105985, 143128, 78472, 15024)),
            ((3, 16, Fraction(33, 2), 1), (-244647, -81830, -4891, 705, 63)),
            ((4, Fraction(7, 3), Fraction(19, 6), 2),
             (42249631840, 153115294658, 218532190113, 156195261360,
              58790479185, 11110856832, 830570112)),
        )
        for inputs, expected in fixtures:
            with self.subTest(inputs=inputs):
                self.assertEqual(ratio_polynomial(*inputs), expected)

    def test_binary_quadratic_before_primitive_normalization(self):
        for s, t, b in ((9, 10, 1), (Fraction(3, 2), Fraction(19, 10), 3),
                        (Fraction(3, 2), Fraction(19, 10), 0)):
            with self.subTest(s=s, t=t, b=b):
                delta = t - s
                expected = (
                    (s + 1) * ((4 - s) * b**2 + ((4 - s) * t + 2 - 2*s) * b + delta * (t + 1)),
                    6*b**2 + (6*t + 8 - 2*s**2) * b + delta * (s + 2) * (t + 2),
                    delta * (t + s + 3) + 6*b,
                )
                self.assertEqual(raw_ratio_polynomial(2, s, t, b), expected)

    def test_sign_variations_skip_origin_and_interior_zeros(self):
        self.assertEqual(variations((-244647, -81830, -4891, 705, 63)), 1)
        self.assertEqual(variations((0, -2, 0, 3, 0, -1, 0, 4, 0)), 3)
        self.assertEqual(variations((0, 0, 1, 0, 2, 0)), 0)

    def test_cutoff_is_first_dyadic_strict_inequality(self):
        self.assertEqual(dyadic_cutoff((-600, 44, 28), fresh_budget()), 8)
        self.assertEqual(dyadic_cutoff((-4, 0, 1), fresh_budget()), 4)
        self.assertEqual(dyadic_cutoff((0, 1, 1), fresh_budget()), 1)


class CertificateTests(unittest.TestCase):
    def test_tail_equality_and_neighboring_exact_signs(self):
        d, s, t, p, b = EQUALITY_CASE
        for sign, status in ((-1, "certified_true_shape"), (0, "certified_true_shape"),
                             (1, "certified_false_tail_limit")):
            with self.subTest(sign=sign):
                case = (d, s, t, p + sign * Fraction(1, 10**12), b)
                budget = fresh_budget()
                record = decide(*case, ROUTE, budget)
                self.assertEqual(record["status"], status)
                self.assertEqual(record["tail"]["sign"], sign)
                self.assertEqual(verify_certificate(record, case, budget=budget).status, status)

    def test_normal_routes_share_tail_precheck_before_root_dependency(self):
        d, s, t, p, _ = EQUALITY_CASE
        absent_root = decide(d, s, t, p, 1, "root_reference", fresh_budget())
        self.assertIn(absent_root["status"], ("blocked_dependency", "certified_true_shape"))
        self.assertEqual(decide(d, s, t, p, 0, "root_reference", fresh_budget())["status"],
                         "certified_false_tail_limit")

    def test_one_sign_variation_proves_the_nonmonotone_ratio_case(self):
        budget = fresh_budget()
        record = decide(*PREFIX_CASE, ROUTE, budget)
        self.assertEqual(record["variations"], 1)
        self.assertEqual(verify_certificate(record, PREFIX_CASE, budget=budget).status,
                         "certified_true_shape")
        self.assertEqual(budget.prefix_terms, 0)

    def test_prefix_spends_through_k_minus_one_and_proves_k_by_suffix(self):
        d, s, t, p, b = PREFIX_CASE
        budget = fresh_budget()
        record = decide_forced_prefix(*PREFIX_CASE, budget)
        self.assertEqual(record["status"], "certified_true_prefix")
        self.assertEqual(record["suffix"]["cutoff"], "0x8")
        self.assertEqual(budget.prefix_terms, 15)
        verification = verify_certificate(record, PREFIX_CASE, budget=budget)
        self.assertEqual(verification.status, "certified_true_prefix")
        self.assertEqual(verification.checked_through, 7)
        self.assertEqual(budget.prefix_terms, 30)
        for k in (7, 8):
            lower = direct_prefix(d, s, p, k)
            upper = direct_prefix(d, t, p, k + b)
            self.assertGreaterEqual((1 - p) * upper, lower)
            self.assertEqual(prefix_sum(d, s, p, k, fresh_budget()), lower)
            self.assertEqual(prefix_sum(d, t, p, k + b, fresh_budget()), upper)

    def test_prefix_base_cases_and_empty_equality_prefix(self):
        self.assertEqual(prefix_sum(2, 9, Fraction(1, 16), 0, fresh_budget()), 0)
        self.assertEqual(prefix_sum(2, 9, Fraction(1, 16), 1, fresh_budget()), 1)
        budget = fresh_budget()
        record = decide_forced_prefix(*EQUALITY_CASE, budget)
        self.assertEqual(record["tail"]["sign"], 0)
        self.assertEqual(record["suffix"]["cutoff"], "0x1")
        verification = verify_certificate(record, EQUALITY_CASE, budget=budget)
        self.assertEqual(verification.status, "certified_true_prefix")
        self.assertEqual(verification.checked_through, 0)
        self.assertEqual(budget.prefix_terms, 0)

    def test_verifier_uses_remaining_allowance_and_does_not_invalidate_on_limit(self):
        budget = fresh_budget(max_total_prefix_terms=15)
        record = decide_forced_prefix(*PREFIX_CASE, budget)
        self.assertEqual(record["status"], "certified_true_prefix")
        replay = verify_certificate(record, PREFIX_CASE, budget=budget)
        self.assertEqual(replay.status, "unresolved_size")
        self.assertFalse(replay.verified)
        self.assertEqual(budget.prefix_terms, 15)

    def test_tight_limits_leave_explicit_unresolved_status(self):
        for budget, status in (
            (fresh_budget(max_prefix_endpoint=8), "unresolved_size"),
            (fresh_budget(max_total_prefix_terms=14), "unresolved_size"),
            (fresh_budget(max_polynomial_coefficient_bits=1), "unresolved_size"),
            (Budget(deadline=monotonic() - 1), "unresolved_time"),
        ):
            with self.subTest(status=status, budget=budget):
                record = decide_forced_prefix(*PREFIX_CASE, budget)
                self.assertEqual(record["status"], status)
                self.assertEqual(verify_certificate(record, PREFIX_CASE).status, status)

    def test_expected_input_and_polynomial_and_cutoff_are_checked(self):
        record = decide_forced_prefix(*PREFIX_CASE, fresh_budget())
        for path, replacement in (
            (("input", "p"), ["0x1", "0x20"]),
            (("polynomial", "coefficients", 0), "-0x1"),
            (("suffix", "cutoff"), "0x10"),
            (("status",), "certified_true_shape"),
            (("tail", "sign"), True),
            (("polynomial", "coefficients", 0), "-0x096"),
        ):
            with self.subTest(path=path, replacement=replacement):
                altered = deepcopy(record)
                branch = altered
                for index in path[:-1]:
                    branch = branch[index]
                branch[path[-1]] = replacement
                self.assertEqual(verify_certificate(altered, PREFIX_CASE).status, "invalid")
        self.assertEqual(verify_certificate(record, PREFIX_CASE).status, "certified_true_prefix")

    def test_authentic_proof_for_a_different_case_cannot_satisfy_the_binding(self):
        record = decide(*PREFIX_CASE, ROUTE, fresh_budget())
        self.assertTrue(verify_certificate(record).verified)
        self.assertEqual(verify_certificate(record, EQUALITY_CASE).status, "invalid")

    def test_serialized_record_is_canonical_and_bound_to_route_and_attempt(self):
        record = decide(*EQUALITY_CASE, ROUTE, fresh_budget(), attempt="a")
        saved = canonical_json(record)
        restored = json.loads(saved)
        self.assertEqual(canonical_json(restored), saved)
        self.assertEqual(verify_certificate(restored, EQUALITY_CASE, expected_route=ROUTE,
                                            expected_attempt="a").status, "certified_true_shape")
        for bindings in ({"expected_route": "root_reference"}, {"expected_attempt": "b"}):
            self.assertEqual(verify_certificate(restored, EQUALITY_CASE, **bindings).status, "invalid")
        value = -(1 << 20_000)
        self.assertEqual(json.loads(canonical_json({"a": hex(value)})), {"a": hex(value)})

    def test_archived_finite_witness_is_checked_without_conjecture_counterexample(self):
        budget = fresh_budget()
        self.assertEqual(finite_witness_control(*RARE_CASE, 615, budget)["status"], "invalid")
        record = finite_witness_control(*RARE_CASE, 616, budget)
        self.assertEqual(record["status"], "certified_false_finite")
        self.assertEqual(record["tail"]["sign"], 1)
        verification = verify_certificate(record, RARE_CASE, budget=budget)
        self.assertTrue(verification.verified)
        self.assertEqual(verification.status, "certified_false_finite")
        self.assertFalse(verification.counterexample)
        self.assertEqual(verification.witness_replay, "recurrence")
        mutated = deepcopy(record)
        mutated["witness"]["left"] = "0x0"
        self.assertEqual(verify_certificate(mutated, RARE_CASE).status, "invalid")

    def test_tiny_finite_witness_is_replayed_with_the_product_oracle(self):
        case = (2, 1, 2, Fraction(1, 16), 0)
        record = finite_witness_control(*case, 1, fresh_budget())
        replay = verify_certificate(record, case)
        self.assertTrue(replay.verified)
        self.assertEqual(replay.witness_replay, "direct_product")
        self.assertFalse(replay.counterexample)

    def test_distance_is_symmetric_and_contains_two_verified_endpoints(self):
        d, s, t, p, _ = EQUALITY_CASE
        for u, v in ((s, t), (t, s)):
            with self.subTest(u=u, v=v):
                result = distance(d, u, v, p, ROUTE, fresh_budget())
                self.assertEqual(result.distance, 1)
                self.assertEqual(result.lower["status"], "certified_false_tail_limit")
                self.assertEqual(result.upper["status"], "certified_true_shape")
        equal = distance(d, s, s, p, ROUTE, fresh_budget())
        self.assertEqual(equal.distance, 0)
        for invalid_p in (0, Fraction(1, d), 0.1, True):
            with self.subTest(p=invalid_p), self.assertRaises((ValueError, TypeError)):
                distance(d, s, s, invalid_p, ROUTE, fresh_budget())


if __name__ == "__main__":
    unittest.main()
