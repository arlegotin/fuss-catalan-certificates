"""Linear-factor construction and exact coefficient-sign certificates."""

from fractions import Fraction
from itertools import chain
from math import gcd
from time import monotonic

from .law import Budget, ResourceLimit, _nonnegative_integer, _validate_degree, validate_shape


def _observe(value: Fraction, budget: Budget) -> Fraction:
    budget.observe_integers(value.numerator, value.denominator)
    return value


def _mul(a: Fraction, b: Fraction, budget: Budget) -> Fraction:
    if a and b:
        left = gcd(a.numerator, b.denominator)
        right = gcd(b.numerator, a.denominator)
        budget.guard_bits(
            (a.numerator // left).bit_length() + (b.numerator // right).bit_length(),
            (a.denominator // right).bit_length() + (b.denominator // left).bit_length(),
            operation="rational product",
        )
    return _observe(a * b, budget)


def _add(a: Fraction, b: Fraction, budget: Budget) -> Fraction:
    if a and b:
        common = gcd(a.denominator, b.denominator)
        a_scale = (b.denominator // common).bit_length()
        b_scale = (a.denominator // common).bit_length()
        budget.guard_bits(
            max(a.numerator.bit_length() + a_scale, b.numerator.bit_length() + b_scale) + 1,
            a.denominator.bit_length() + a_scale,
            operation="rational sum",
        )
    return _observe(a + b, budget)


def _power(value: Fraction, exponent: int, budget: Budget) -> Fraction:
    budget.guard_bits(
        max(1, abs(value.numerator).bit_length() * exponent) if abs(value.numerator) > 1 else 1,
        value.denominator.bit_length() * exponent if value.denominator > 1 else 1,
        operation="rational power",
    )
    return _observe(value ** exponent, budget)


def _linear_product(factors, budget: Budget) -> list[Fraction]:
    coeffs = [Fraction(1)]
    for constant, slope in factors:
        expanded = [Fraction(0)] * (len(coeffs) + 1)
        for i, value in enumerate(coeffs):
            expanded[i] = _add(expanded[i], _mul(value, constant, budget), budget)
            expanded[i + 1] = _mul(value, Fraction(slope), budget)
        coeffs = expanded
    return coeffs


def raw_ratio_polynomial(d, s, t, b, *, budget: Budget | None = None) -> tuple[Fraction, ...]:
    """Expand (9), checking the two cancellations and the leading term of (10)."""
    if budget is None:
        budget = Budget(monotonic() + 120)
    _validate_degree(d)
    s, t = validate_shape(s), validate_shape(t)
    _nonnegative_integer(b, "shift")
    budget.observe_integers(d, b, s.numerator, s.denominator, t.numerator, t.denominator)
    budget.guard_bits(
        s.numerator.bit_length() + t.denominator.bit_length(),
        t.numerator.bit_length() + s.denominator.bit_length(),
        operation="polynomial shape comparison",
    )
    if s >= t:
        raise ValueError("shapes must satisfy s < t")

    def p_factors(u, shift):
        start = _add(u, _mul(Fraction(d), Fraction(shift), budget), budget)
        for j in range(d):
            yield _add(start, Fraction(j), budget), d

    def q_factors(u, shift):
        yield _add(Fraction(shift), Fraction(1), budget), 1
        start = _add(u, _mul(Fraction(d - 1), Fraction(shift), budget), budget)
        for j in range(1, d):
            yield _add(start, Fraction(j), budget), d - 1

    left = _linear_product(chain(p_factors(t, b), q_factors(s, 0)), budget)
    right = _linear_product(chain(q_factors(t, b), p_factors(s, 0)), budget)
    raw = tuple(_add(a, -c, budget) for a, c in zip(left, right, strict=True))
    scale = _mul(_power(Fraction(d), d, budget), _power(Fraction(d - 1), d - 1, budget), budget)
    gap = _add(t, -s, budget)
    shapes = _add(_add(t, s, budget), Fraction(2*d - 1), budget)
    offset = _mul(_mul(gap, shapes, budget), Fraction(1, 2*d*(d - 1)), budget)
    leading = _mul(scale, _add(_mul(Fraction(3, 2), Fraction(b), budget), offset, budget), budget)
    if raw[-2:] != (0, 0) or raw[-3] != leading or leading <= 0:
        raise ArithmeticError("ratio polynomial failed degree or leading-term check")
    return raw[:-2]


def ratio_polynomial(d, s, t, b, *, budget: Budget | None = None) -> tuple[int, ...]:
    """Return primitive integer coefficients in ascending powers."""
    if budget is None:
        budget = Budget(monotonic() + 120)
    raw = raw_ratio_polynomial(d, s, t, b, budget=budget)
    denominator = 1
    for value in raw:
        factor = value.denominator // gcd(denominator, value.denominator)
        budget.guard_bits(denominator.bit_length() + factor.bit_length(), operation="polynomial denominator")
        denominator *= factor
        budget.observe_integers(denominator)
    scaled = tuple(_mul(value, Fraction(denominator), budget).numerator for value in raw)
    divisor = gcd(*scaled)
    primitive = tuple(value // divisor for value in scaled)
    budget.guard_polynomial_bits(*(value.bit_length() for value in primitive))
    return primitive


def variations(coeffs) -> int:
    """Count sign changes after discarding all zero coefficients."""
    signs = [value > 0 for value in coeffs if value]
    return sum(a != b for a, b in zip(signs, signs[1:]))


def _suffix_operands(coeffs: tuple[int, ...], cutoff: int, budget: Budget) -> tuple[int, int]:
    point = Fraction(cutoff)
    leading = _mul(Fraction(coeffs[-1]), _power(point, len(coeffs) - 1, budget), budget)
    negative = Fraction(0)
    for i, value in enumerate(coeffs[:-1]):
        if value < 0:
            negative = _add(negative, _mul(Fraction(-value), _power(point, i, budget), budget), budget)
    return leading.numerator, negative.numerator


def dyadic_cutoff(coeffs: tuple[int, ...], budget: Budget) -> int:
    """Find the smallest dyadic positive cutoff satisfying (16)."""
    if not coeffs or coeffs[-1] <= 0 or any(type(value) is not int for value in coeffs):
        raise ValueError("expected integer coefficients with a positive leading term")
    budget.guard_polynomial_bits(*(value.bit_length() for value in coeffs))
    cutoff = 1
    while True:
        budget.check_prefix_endpoint(cutoff)
        leading, negative = _suffix_operands(coeffs, cutoff, budget)
        if leading > negative:
            return cutoff
        cutoff *= 2


def _root_proof(coeffs: tuple[int, ...], budget: Budget):
    """Task 5 supplies an exact root chart, with None requesting dyadic fallback."""
    raise ResourceLimit("blocked_dependency", "root chart production and replay are unavailable")
