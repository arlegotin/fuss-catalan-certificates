"""Replay a root chart with rational square-free factorization and Sturm variation."""

from fractions import Fraction
from math import gcd
from time import monotonic

from .law import Budget
from .polynomial import RootChart, RootInterval, SignSample, _add, _mul, _root_coefficients


def _trim(values):
    while values and not values[-1]:
        values.pop()
    return tuple(values)


def _primitive(poly, budget):
    """Scale by a positive constant to keep Sturm signs and limit fraction growth."""
    if not poly:
        return poly
    denominator = 1
    for value in poly:
        multiplier = value.denominator // gcd(denominator, value.denominator)
        budget.guard_bits(denominator.bit_length() + multiplier.bit_length(),
                          operation="Sturm coefficient denominator")
        denominator *= multiplier
    values = tuple(_mul(value, Fraction(denominator), budget).numerator for value in poly)
    content = gcd(*values)
    return tuple(Fraction(value // content) for value in values)


def _divrem(dividend, divisor, budget):
    remainder = list(dividend)
    quotient = [Fraction(0)] * max(0, len(dividend) - len(divisor) + 1)
    inverse_leading = 1 / divisor[-1]
    while len(remainder) >= len(divisor):
        offset = len(remainder) - len(divisor)
        scale = _mul(remainder.pop(), inverse_leading, budget)
        quotient[offset] = scale
        for i, value in enumerate(divisor[:-1], start=offset):
            remainder[i] = _add(remainder[i], -_mul(scale, value, budget), budget)
        while remainder and not remainder[-1]:
            remainder.pop()
    return _trim(quotient), tuple(remainder)


def _quotient(poly, divisor, budget):
    quotient, remainder = _divrem(poly, divisor, budget)
    if remainder:
        raise ArithmeticError("nonzero remainder in square-free factorization")
    return _primitive(quotient, budget)


def _derivative(poly, budget):
    return tuple(_mul(value, Fraction(i), budget) for i, value in enumerate(poly[1:], 1))


def _gcd(left, right, budget):
    while len(right) > 1:
        _, remainder = _divrem(left, right, budget)
        left, right = right, _primitive(remainder, budget)
    return (Fraction(1),) if right else _primitive(left, budget)


def _square_free_factors(poly, budget):
    repeated = _gcd(poly, _derivative(poly, budget), budget)
    distinct = _quotient(poly, repeated, budget)
    multiplicity = 1
    while len(distinct) > 1:
        overlap = _gcd(distinct, repeated, budget)
        factor = _quotient(distinct, overlap, budget)
        if len(factor) > 1:
            yield factor, multiplicity
        distinct = overlap
        repeated = _quotient(repeated, overlap, budget)
        multiplicity += 1


def _sturm_chain(poly, budget):
    chain = [poly, _primitive(_derivative(poly, budget), budget)]
    while len(chain[-1]) > 1:
        _, remainder = _divrem(*chain[-2:], budget)
        chain.append(_primitive(tuple(-value for value in remainder), budget))
    return chain


def _evaluate(poly, point, budget):
    value = Fraction(0)
    for coefficient in reversed(poly):
        value = _add(_mul(value, point, budget), coefficient, budget)
    return value


def _variation(chain, point, budget):
    values = (poly[-1] if point is None else _evaluate(poly, point, budget) for poly in chain)
    signs = [value > 0 for value in values if value]
    return sum(left != right for left, right in zip(signs, signs[1:]))


def _point_multiplicity(poly, point, budget):
    multiplicity = 0
    linear = (-point, Fraction(1))
    while len(poly) > 1:
        poly, remainder = _divrem(poly, linear, budget)
        if remainder:
            break
        multiplicity += 1
    return multiplicity


def _coordinates_are_exact(left, right, budget):
    if type(left) is not Fraction or type(right) is not Fraction:
        return False
    budget.observe_integers(left.numerator, left.denominator, right.numerator, right.denominator)
    budget.guard_bits(left.numerator.bit_length() + right.denominator.bit_length(),
                      right.numerator.bit_length() + left.denominator.bit_length(),
                      operation="root coordinate comparison")
    return True


def _check_chart(coeffs, chart, budget):
    if (type(chart.origin_multiplicity) is not int or type(chart.roots) is not tuple
            or type(chart.samples) is not tuple or len(chart.samples) != len(chart.roots) + 1):
        return False
    origin = next(i for i, value in enumerate(coeffs) if value)
    if chart.origin_multiplicity != origin:
        return False
    # x**origin is strictly positive on the replay domain (0, +infinity).
    poly = coeffs[origin:]
    chains = [(multiplicity, _sturm_chain(factor, budget))
              for factor, multiplicity in _square_free_factors(poly, budget)]
    zero = Fraction(0)
    total = sum(_variation(chain, zero, budget) - _variation(chain, None, budget)
                for _, chain in chains)
    if total != len(chart.roots):
        return False

    left = zero
    for root, sample in zip(chart.roots, chart.samples):
        if (type(root) is not RootInterval or type(root.multiplicity) is not int
                or not 1 <= root.multiplicity < len(poly)
                or not _coordinates_are_exact(root.lower, root.upper, budget)
                or not _coordinates_are_exact(left, root.lower, budget)
                or not left < root.lower <= root.upper
                or not _check_sample(poly, sample, left, root.lower, budget)):
            return False
        if root.lower == root.upper:
            if _point_multiplicity(poly, root.lower, budget) != root.multiplicity:
                return False
        else:
            if not _evaluate(poly, root.lower, budget) or not _evaluate(poly, root.upper, budget):
                return False
            counts = [(multiplicity, _variation(chain, root.lower, budget)
                       - _variation(chain, root.upper, budget)) for multiplicity, chain in chains]
            if sum(count for _, count in counts) != 1 or any(
                count and multiplicity != root.multiplicity for multiplicity, count in counts
            ):
                return False
        left = root.upper
    return _check_sample(poly, chart.samples[-1], left, None, budget)


def _check_sample(poly, sample, left, right, budget):
    if (type(sample) is not SignSample or type(sample.sign) is not int
            or sample.sign not in (-1, 1)
            or not _coordinates_are_exact(left, sample.point, budget)
            or sample.point <= left):
        return False
    if right is not None and (not _coordinates_are_exact(sample.point, right, budget)
                              or sample.point >= right):
        return False
    value = _evaluate(poly, sample.point, budget)
    return (value > 0) - (value < 0) == sample.sign


def _typed_chart(chart, budget):
    if type(chart) is RootChart:
        return chart
    from .verify import _decode_root_chart

    return _decode_root_chart(chart, budget)


def verify_chart(coeffs, chart, *, budget: Budget | None = None) -> bool:
    """Check all positive roots, their multiplicities, the origin, and every gap sign."""
    if budget is None:
        budget = Budget(monotonic() + 120)
    try:
        return _check_chart(_root_coefficients(coeffs, budget), _typed_chart(chart, budget), budget)
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return False


def verify_root_cutoff(coeffs, chart, cutoff, *, budget: Budget | None = None) -> bool:
    """Check a cutoff strictly past the final isolator in a positive last ray."""
    if budget is None:
        budget = Budget(monotonic() + 120)
    try:
        chart = _typed_chart(chart, budget)
        return (type(cutoff) is int and cutoff >= 1 and verify_chart(coeffs, chart, budget=budget)
                and cutoff >= chart.cutoff and chart.samples[-1].sign == 1)
    except (KeyError, TypeError, ValueError):
        return False
