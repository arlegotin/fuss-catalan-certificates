from fractions import Fraction
from time import monotonic
import unittest

from fuss_cert.law import (
    Budget,
    ResourceLimit,
    coefficient,
    find_tail_shift,
    parse_rational,
    recurrence,
    tail_compare,
)


class LawTests(unittest.TestCase):
    def fresh_budget(self, **limits):
        return Budget(deadline=monotonic() + 10, **limits)

    def test_degree_three_noninteger_shape_coefficients(self):
        u = Fraction(5, 2)
        self.assertEqual(coefficient(3, u, 1), u)
        self.assertEqual(coefficient(3, u, 2), Fraction(75, 8))
        self.assertEqual(recurrence(3, u, 1), Fraction(15, 4))

    def test_recurrence_matches_positive_direct_coefficients(self):
        for d in (2, 3, 4, 8):
            for u in (Fraction(1, 3), Fraction(1), Fraction(5, 2), Fraction(9)):
                running = Fraction(1)
                for k in range(13):
                    with self.subTest(d=d, u=u, k=k):
                        direct = coefficient(d, u, k)
                        self.assertIsInstance(direct, Fraction)
                        self.assertGreater(direct, 0)
                        self.assertEqual(direct, running)
                        if k < 12:
                            ratio = recurrence(d, u, k)
                            self.assertIsInstance(ratio, Fraction)
                            self.assertGreater(ratio, 0)
                            running *= ratio

    def test_coefficients_convolve_at_every_index(self):
        pairs = ((Fraction(1, 3), Fraction(2, 3)),
                 (Fraction(1), Fraction(5, 2)),
                 (Fraction(5, 2), Fraction(9)))
        for d in (2, 3, 4, 8):
            for s, t in pairs:
                for k in range(13):
                    with self.subTest(d=d, s=s, t=t, k=k):
                        convolved = sum(coefficient(d, s, j) * coefficient(d, t, k - j)
                                        for j in range(k + 1))
                        self.assertEqual(coefficient(d, s + t, k), convolved)

    def test_tail_sign_on_either_side_of_equality(self):
        s = Fraction(11664, 54797)
        t = Fraction(78125, 109594)
        p = Fraction(1, 25)
        step = Fraction(1, 10**12)
        signs = [tail_compare(3, s, t, p + j * step, 1, self.fresh_budget())
                 for j in (-1, 0, 1)]
        self.assertEqual(signs, [-1, 0, 1])

    def test_equality_bracket_contains_factored_evidence_at_both_endpoints(self):
        s = Fraction(11664, 54797)
        t = Fraction(78125, 109594)
        bracket = find_tail_shift(3, s, t, Fraction(1, 25), self.fresh_budget())
        self.assertEqual((bracket.lo, bracket.hi), (0, 1))
        self.assertEqual((bracket.lower.sign, bracket.upper.sign), (1, 0))
        for evidence in (bracket.lower, bracket.upper):
            self.assertEqual((evidence.h, evidence.q), (Fraction(36, 25), Fraction(3888, 15625)))
            self.assertEqual(evidence.gap, Fraction(1, 2))
            self.assertEqual(evidence.ratio, Fraction(78125, 23328))

    def test_shift_search_checks_cap_between_doublings(self):
        budget = self.fresh_budget(max_shift=3, max_shift_search_comparisons=4)
        bracket = find_tail_shift(2, Fraction(1, 10), Fraction(11, 10), Fraction(1, 10), budget)
        self.assertEqual((bracket.lo, bracket.hi), (2, 3))
        self.assertEqual((bracket.lower.sign, bracket.upper.sign), (1, -1))
        self.assertEqual(budget.shift_search_comparisons, 4)

    def test_shift_search_bisects_to_adjacent_endpoints(self):
        bracket = find_tail_shift(2, Fraction(1, 10), Fraction(31, 10), Fraction(1, 10),
                                  self.fresh_budget())
        self.assertEqual((bracket.lo, bracket.hi), (5, 6))
        self.assertEqual((bracket.lower.sign, bracket.upper.sign), (1, -1))

    def test_unreachable_shift_and_comparison_caps_are_resource_outcomes(self):
        for limits, reason in (({"max_shift": 2}, "max_shift"),
                               ({"max_shift_search_comparisons": 1}, "max_shift_search_comparisons")):
            with self.subTest(limits=limits):
                with self.assertRaises(ResourceLimit) as error:
                    find_tail_shift(2, Fraction(1, 10), Fraction(11, 10),
                                    Fraction(1, 10), self.fresh_budget(**limits))
                self.assertEqual(error.exception.status, "unresolved_size")
                self.assertIn(reason, error.exception.reason)

    def test_integer_cap_guards_both_cross_products(self):
        # The estimates are 24/21 bits and 12/15 bits, with only one side over each cap.
        cases = ((1, 11, 0, 22), (1, 2, 4, 13))
        for s, t, b, max_bits in cases:
            with self.subTest(s=s, t=t, b=b):
                with self.assertRaises(ResourceLimit) as error:
                    tail_compare(2, s, t, Fraction(1, 4), b,
                                 self.fresh_budget(max_integer_bits=max_bits))
                self.assertEqual(error.exception.status, "unresolved_size")
                self.assertIn("cross-product", error.exception.reason)

    def test_expired_budget_is_unresolved_time(self):
        with self.assertRaises(ResourceLimit) as error:
            tail_compare(2, 1, 2, Fraction(1, 4), 1, Budget(deadline=monotonic() - 1))
        self.assertEqual(error.exception.status, "unresolved_time")

    def test_prefix_and_polynomial_share_resource_status(self):
        budget = self.fresh_budget(max_prefix_endpoint=2, max_total_prefix_terms=3,
                                   max_polynomial_coefficient_bits=4)
        budget.check_prefix_endpoint(2)
        budget.consume_prefix_terms(2)
        budget.consume_prefix_terms()
        budget.guard_polynomial_bits(4)
        for action in (lambda: budget.check_prefix_endpoint(3), budget.consume_prefix_terms,
                       lambda: budget.guard_polynomial_bits(5)):
            with self.assertRaises(ResourceLimit) as error:
                action()
            self.assertEqual(error.exception.status, "unresolved_size")
        self.assertEqual(budget.prefix_terms, 3)
        self.assertEqual(budget.peak_polynomial_coefficient_bits, 5)

    def test_parse_rational_requires_an_exact_input(self):
        self.assertEqual(parse_rational("12/18"), Fraction(2, 3))
        self.assertEqual(parse_rational(2), Fraction(2))
        for value in (0.25, True):
            with self.subTest(value=value), self.assertRaises((ValueError, TypeError)):
                parse_rational(value)

    def test_invalid_tail_domains(self):
        p = Fraction(1, 4)
        cases = ((2.0, 1, 2, p, 1), (Fraction(5, 2), 1, 2, p, 1), (1, 1, 2, p, 1),
                 (2, 0, 2, p, 1), (2, -1, 2, p, 1), (2, 1, 1, p, 1), (2, 2, 1, p, 1),
                 (2, 1.0, 2, p, 1), (2, 1, 2.0, p, 1), (2, 1, 2, 0.25, 1),
                 (2, 1, 2, 0, 1), (2, 1, 2, Fraction(1, 2), 1),
                 (2, 1, 2, p, -1), (2, 1, 2, p, 1.0), (2, 1, 2, p, Fraction(3, 2)),
                 (2, 1, 2, p, True))
        for inputs in cases:
            with self.subTest(inputs=inputs), self.assertRaises((ValueError, TypeError)):
                tail_compare(*inputs, self.fresh_budget())

    def test_invalid_coefficient_and_recurrence_domains(self):
        for evaluate in (coefficient, recurrence):
            for inputs in ((2, 1, -1), (2, 1, True), (2, 1, 1.0), (2, 0, 1), (2, 0.5, 1),
                           (Fraction(5, 2), 1, 1)):
                with self.subTest(evaluate=evaluate, inputs=inputs), self.assertRaises((ValueError, TypeError)):
                    evaluate(*inputs)


if __name__ == "__main__":
    unittest.main()
