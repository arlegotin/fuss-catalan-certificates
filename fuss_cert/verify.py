"""Independently replay exact certificate claims against immutable input bindings."""

from dataclasses import dataclass
from fractions import Fraction
from math import gcd, lcm, prod
import re
from time import monotonic

from .certify import INCOMPLETE_STATUSES, PROVED_STATUSES, ROOT_FALLBACK_REASONS, ROUTES
from .law import Budget, ResourceLimit, coefficient, parse_rational, validate_case
from .polynomial import RootChart, RootInterval, SignSample, _add, _mul, _power


@dataclass(frozen=True)
class Verification:
    status: str
    reason: str | None = None
    checked_through: int = 0
    witness_replay: str | None = None
    counterexample: bool = False

    @property
    def verified(self) -> bool:
        return self.status in PROVED_STATUSES


def _require(condition, reason: str):
    if not condition:
        raise ValueError(reason)


def _require_match(actual, expected, reason: str):
    """Match JSON types strictly, including boolean versus integer."""
    _require(type(actual) is type(expected), reason)
    if type(expected) is dict:
        _require(actual.keys() == expected.keys(), reason)
        for key in expected:
            _require_match(actual[key], expected[key], reason)
    elif type(expected) is list:
        _require(len(actual) == len(expected), reason)
        for value, reference in zip(actual, expected, strict=True):
            _require_match(value, reference, reason)
    else:
        _require(actual == expected, reason)


_HEX = re.compile(r"(?:0x0|-?0x[1-9a-f][0-9a-f]*)")


def _int(value, budget: Budget) -> int:
    _require(type(value) is str and _HEX.fullmatch(value), "invalid canonical hexadecimal integer")
    digits = value.lstrip("-")[2:]
    bits = 4 * (len(digits) - 1) + int(digits[0], 16).bit_length()
    budget.guard_bits(bits, operation="record integer")
    return int(value, 16)


def _fraction(value, budget: Budget) -> Fraction:
    _require(type(value) is list and len(value) == 2, "invalid rational encoding")
    numerator, denominator = (_int(part, budget) for part in value)
    _require(denominator > 0 and gcd(numerator, denominator) == 1, "invalid reduced rational")
    return Fraction(numerator, denominator)


def _encoded(value: Fraction) -> list[str]:
    return [hex(value.numerator), hex(value.denominator)]


def _decode_root_chart(record, budget) -> RootChart:
    _require(type(record) is dict and record.keys() == {"origin_multiplicity", "roots", "samples"},
             "malformed root chart")
    _require(type(record["roots"]) is list and type(record["samples"]) is list,
             "malformed chart roots or samples")
    roots, samples = [], []
    for root in record["roots"]:
        _require(type(root) is dict and root.keys() == {"kind", "lower", "upper", "multiplicity"},
                 "malformed root isolator")
        lower = _fraction(root["lower"], budget)
        upper = _fraction(root["upper"], budget)
        _require_match(root["kind"], "point" if lower == upper else "open",
                       "isolator kind disagrees with endpoints")
        roots.append(RootInterval(lower, upper, _int(root["multiplicity"], budget)))
    for sample in record["samples"]:
        _require(type(sample) is dict and sample.keys() == {"point", "sign"},
                 "malformed root gap sample")
        samples.append(SignSample(_fraction(sample["point"], budget), sample["sign"]))
    return RootChart(_int(record["origin_multiplicity"], budget), tuple(roots), tuple(samples))


def _independent_tail(case, budget):
    d, s, t, p, shift = case
    if shift > budget.max_shift:
        raise ResourceLimit("unresolved_size", "shift exceeds max_shift")
    alpha = _add(Fraction(1), -p, budget)
    h = _mul(Fraction(d, d - 1), alpha, budget)
    r = _mul(p, _power(alpha, d - 1, budget), budget)
    rho = _mul(_power(Fraction(d - 1), d - 1, budget),
               _power(Fraction(1, d), d, budget), budget)
    q = _mul(r, 1 / rho, budget)
    gap = _add(t, -s, budget)
    ratio = _mul(t, 1 / s, budget)
    a, m = gap.numerator, gap.denominator
    budget.guard_bits(shift.bit_length() + m.bit_length(), operation="tail exponent")
    exponents = (m, a, shift * m)
    factors = tuple(zip((ratio, h, q), exponents, strict=True))
    numerators = [(base.numerator, exponent) for base, exponent in factors]
    denominators = [(base.denominator, exponent) for base, exponent in factors]
    budget.guard_bits(
        sum(base.bit_length() * exponent for base, exponent in numerators),
        sum(base.bit_length() * exponent for base, exponent in denominators),
        operation="tail replay cross-products",
    )
    left = prod(base ** exponent for base, exponent in numerators)
    budget.observe_integers(left)
    right = prod(base ** exponent for base, exponent in denominators)
    budget.observe_integers(right)
    sign = (left > right) - (left < right)
    return {
        "ratio": _encoded(ratio), "h": _encoded(h), "q": _encoded(q), "gap": _encoded(gap),
        "sign": sign, "exponents": [hex(value) for value in exponents],
    }, gap, r, alpha


def _scalar_products(d, shape, index, budget):
    d_index = _mul(Fraction(d), Fraction(index), budget)
    lower_index = _mul(Fraction(d - 1), Fraction(index), budget)
    numerator, denominator = Fraction(1), Fraction(index + 1)
    for j in range(d):
        offset = _add(shape, Fraction(j), budget)
        numerator = _mul(numerator, _add(d_index, offset, budget), budget)
        if j:
            denominator = _mul(denominator, _add(lower_index, offset, budget), budget)
    return numerator, denominator


def _interpolated_polynomial(case, budget) -> tuple[int, ...]:
    d, s, t, _, shift = case
    differences = []
    for x in range(2*d + 1):
        ps, qs = _scalar_products(d, s, x, budget)
        pt, qt = _scalar_products(d, t, x + shift, budget)
        differences.append(_add(_mul(pt, qs, budget), -_mul(qt, ps, budget), budget))

    # Newton forward interpolation: D(x) = sum Δ^j D(0) * binom(x,j).
    basis = [Fraction(1)]
    raw = [Fraction(0)] * len(differences)
    for j in range(len(raw)):
        for i, value in enumerate(basis):
            raw[i] = _add(raw[i], _mul(differences[0], value, budget), budget)
        differences = [_add(right, -left, budget)
                       for left, right in zip(differences, differences[1:])]
        if differences:
            scalar = Fraction(1, j + 1)
            offset = Fraction(-j, j + 1)
            left = [Fraction(0)] + basis
            right = basis + [Fraction(0)]
            basis = [_add(_mul(a, scalar, budget), _mul(b, offset, budget), budget)
                     for a, b in zip(left, right, strict=True)]

    # Distribute (10) so its check takes a different rational path from the producer.
    scale = _mul(_power(Fraction(d), d, budget), _power(Fraction(d - 1), d - 1, budget), budget)
    reduced_scale = _mul(_power(Fraction(d), d - 1, budget),
                         _power(Fraction(d - 1), d - 2, budget), budget)
    square_gap = _add(_power(_add(t, Fraction(d), budget), 2, budget),
                      -_power(_add(s, Fraction(d), budget), 2, budget), budget)
    square_gap = _add(square_gap, _add(s, -t, budget), budget)
    leading = _add(_mul(scale, Fraction(3 * shift, 2), budget),
                   _mul(reduced_scale, _mul(Fraction(1, 2), square_gap, budget), budget), budget)
    _require(raw[-2:] == [0, 0] and raw[-3] == leading and leading > 0,
             "interpolated polynomial failed degree or leading-term check")

    denominator = 1
    for value in raw[:-2]:
        budget.guard_bits(
            denominator.bit_length() + (value.denominator // gcd(denominator, value.denominator)).bit_length(),
            operation="interpolation denominator",
        )
        denominator = lcm(denominator, value.denominator)
        budget.observe_integers(denominator)
    integers = []
    for value in raw[:-2]:
        multiplier = denominator // value.denominator
        budget.guard_bits(multiplier.bit_length() + value.numerator.bit_length(),
                          operation="interpolation scaling")
        integers.append(multiplier * value.numerator)
    budget.observe_integers(*integers)
    divisor = gcd(*integers)
    coeffs = tuple(value // divisor for value in integers)
    budget.guard_polynomial_bits(*(value.bit_length() for value in coeffs))
    return coeffs


def _horner(coeffs, point, budget):
    value = Fraction(0)
    for coefficient in reversed(coeffs):
        value = _add(_mul(value, Fraction(point), budget), Fraction(coefficient), budget)
    return value.numerator


def _check_suffix(suffix, coeffs, shift, budget) -> int:
    _require(type(suffix) is dict, "malformed suffix evidence")
    cutoff = _int(suffix["cutoff"], budget)
    if suffix["kind"] == "root":
        _require(suffix.keys() == {"kind", "cutoff", "chart"}, "malformed root suffix")
        _require(cutoff >= 1, "cutoff must be positive")
        budget.check_prefix_endpoint(cutoff + shift)
        _check_root_cutoff(coeffs, suffix["chart"], cutoff, budget)
        return cutoff
    _require(cutoff >= 1 and not cutoff & (cutoff - 1), "cutoff must be a positive power of two")
    budget.check_prefix_endpoint(cutoff + shift)
    positive = (0,) * (len(coeffs) - 1) + (coeffs[-1],)
    negative = tuple(max(-value, 0) for value in coeffs)
    left = _horner(positive, cutoff, budget)
    right = _horner(negative, cutoff, budget)
    _require_match(suffix, {"kind": "dyadic", "cutoff": hex(cutoff),
                            "leading": hex(left), "negative": hex(right)}, "suffix operands disagree")
    _require(left > right, "suffix inequality fails")
    if cutoff > 1:
        _require(_horner(positive, cutoff // 2, budget) <= _horner(negative, cutoff // 2, budget),
                 "cutoff is not the first dyadic success")
    return cutoff


def _cdf_stream(d, shape, r, budget):
    """Replay with recurrence products in denominator-cleared integer factors."""
    term, total = Fraction(1), Fraction(0)
    u, v = shape.numerator, shape.denominator
    j = 0
    while True:
        budget.consume_prefix_terms()
        if j:
            k = j - 1
            d_index = _mul(Fraction(d), Fraction(k), budget)
            p0 = _add(Fraction(u), _mul(d_index, Fraction(v), budget), budget)
            q0 = _add(p0, -_mul(Fraction(k), Fraction(v), budget), budget)
            multiplier = _mul(r, Fraction(1, j), budget)
            multiplier = _mul(multiplier, _mul(p0, Fraction(1, v), budget), budget)
            for i in range(1, d):
                offset = _mul(Fraction(i), Fraction(v), budget)
                numerator = _add(p0, offset, budget)
                denominator = _add(q0, offset, budget)
                multiplier = _mul(multiplier, _mul(numerator, 1 / denominator, budget), budget)
            term = _mul(multiplier, term, budget)
        total = _add(term, total, budget)
        j += 1
        yield total


def _direct_cdf(d, shape, r, stop, budget):
    total = Fraction(0)
    for k in range(stop):
        budget.consume_prefix_terms()
        factor_bits = max(shape.numerator.bit_length(),
                          (d * (k + 1)).bit_length() + shape.denominator.bit_length()) + 1
        budget.guard_bits((factor_bits + (k + 1).bit_length()) * (k + 1),
                          operation="direct CDF coefficient")
        term = _mul(coefficient(d, shape, k), _power(r, k, budget), budget)
        total = _add(total, term, budget)
    return total


def _cdf_pair(lower, upper, alpha_power, exponent, budget) -> tuple[int, int]:
    upper_power = _power(upper, exponent, budget)
    lower_power = _power(lower, exponent, budget)
    left_side = _mul(upper_power, alpha_power, budget)
    budget.guard_bits(
        left_side.numerator.bit_length() + lower_power.denominator.bit_length(),
        lower_power.numerator.bit_length() + left_side.denominator.bit_length(),
        operation="finite CDF replay cross-products",
    )
    left = lower_power.denominator * left_side.numerator
    right = left_side.denominator * lower_power.numerator
    budget.observe_integers(left, right)
    return left, right


def _verify_witness(witness, case, gap, r, alpha, budget, cutoff=None) -> str:
    _require(type(witness) is dict, "malformed finite witness")
    d, s, t, _, shift = case
    k = _int(witness["k"], budget)
    _require(k >= 1 and (cutoff is None or k < cutoff), "witness outside finite prefix")
    budget.check_prefix_endpoint(k + shift)
    if k + shift <= 64:
        lower = _direct_cdf(d, s, r, k, budget)
        upper = _direct_cdf(d, t, r, k + shift, budget)
        method = "direct_product"
    else:
        lower_stream = _cdf_stream(d, s, r, budget)
        upper_stream = _cdf_stream(d, t, r, budget)
        for _ in range(k):
            lower = next(lower_stream)
        for _ in range(k + shift):
            upper = next(upper_stream)
        method = "recurrence"
    left, right = _cdf_pair(lower, upper, _power(alpha, gap.numerator, budget), gap.denominator, budget)
    _require_match(witness, {"k": hex(k), "left": hex(left), "right": hex(right)},
                   "finite witness operands disagree")
    _require(left < right, "finite witness does not violate order")
    return method


def _verify_prefix(case, cutoff, gap, r, alpha, budget):
    d, s, t, _, shift = case
    if cutoff == 1:
        return
    lower = _cdf_stream(d, s, r, budget)
    upper = _cdf_stream(d, t, r, budget)
    alpha_power = _power(alpha, gap.numerator, budget)
    for _ in range(shift):
        next(upper)
    for _ in range(1, cutoff):
        left, right = _cdf_pair(next(lower), next(upper), alpha_power, gap.denominator, budget)
        _require(left >= right, "prefix contains a finite violation")


def _verify_root_proof(coeffs, chart, budget) -> bool:
    try:
        from .sturm import verify_chart
    except ImportError as exc:
        raise ResourceLimit("blocked_dependency", "independent root chart replay is unavailable") from exc
    chart = _decode_root_chart(chart, budget)
    return verify_chart(coeffs, chart, budget=budget) and chart.one_trough


def _check_root_cutoff(coeffs, chart, cutoff, budget):
    try:
        from .sturm import verify_root_cutoff
    except ImportError as exc:
        raise ResourceLimit("blocked_dependency", "independent root chart replay is unavailable") from exc
    _require(verify_root_cutoff(coeffs, chart, cutoff, budget=budget),
             "root cutoff lacks a complete chart and a positive last ray")


def verify_certificate(record, expected_case=None, *, budget: Budget | None = None,
                       expected_route=None, expected_attempt=None) -> Verification:
    """Bind the saved record and derive its status from independently checked evidence."""
    if budget is None:
        budget = Budget(monotonic() + 120)
    try:
        _require(type(record) is dict and type(record["schema_version"]) is int
                 and record["schema_version"] == 1, "unsupported record schema")
        record_input = record["input"]
        _require(type(record_input) is dict and record_input.keys() == {"d", "s", "t", "p", "b"},
                 "malformed exact input")
        case = (
            _int(record_input["d"], budget), _fraction(record_input["s"], budget),
            _fraction(record_input["t"], budget), _fraction(record_input["p"], budget),
            _int(record_input["b"], budget),
        )
        case = validate_case(*case, budget=budget)
        if expected_case is not None:
            d, s, t, p, shift = expected_case
            expected_case = validate_case(
                d, parse_rational(s), parse_rational(t), parse_rational(p), shift, budget=budget,
            )
            _require(case == expected_case, "record input differs from expected case and shift")
        route, attempt = record["route"], record["attempt"]
        _require(type(route) is str and (route in ROUTES or route == "finite_witness_control"),
                 "invalid route")
        _require(attempt is None or (type(attempt) is str and attempt), "invalid attempt identifier")
        _require(expected_route is None or route == expected_route, "record route differs from binding")
        _require(expected_attempt is None or attempt == expected_attempt,
                 "record attempt differs from binding")
        return _verify_claim(record, case, route, budget)
    except ResourceLimit as exc:
        return Verification(exc.status, exc.reason)
    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
        return Verification("invalid", str(exc))


def _verify_claim(record, case, route, budget):
    status, proof = record["status"], record["proof"]
    _require(type(status) is str and type(proof) is str, "malformed proof or status")
    if status in INCOMPLETE_STATUSES:
        _require(proof == "none" and type(record["reason"]) is str, "malformed incomplete record")
        return Verification(status, record["reason"])
    _require(status in PROVED_STATUSES, "unknown status")

    tail, gap, r, alpha = _independent_tail(case, budget)
    _require_match(record["tail"], tail, "tail evidence disagrees")
    base_keys = {"schema_version", "input", "route", "attempt", "status", "proof", "tail"}
    if proof == "tail_limit":
        _require(route in ROUTES and tail["sign"] > 0 and record.keys() == base_keys,
                 "invalid tail-limit proof")
        return _conclusion(status, "certified_false_tail_limit")

    control = route == "finite_witness_control"
    _require(control == (proof == "finite_witness"), "finite control cannot stand in for a route")
    _require(control or tail["sign"] <= 0, "route must reject a failing tail test at the precheck")
    coeffs = _interpolated_polynomial(case, budget)
    _require_match(record["polynomial"],
                   {"order": "ascending", "normalization": "positive_primitive",
                    "coefficients": [hex(value) for value in coeffs]}, "polynomial evidence disagrees")
    base_keys.add("polynomial")
    if proof == "descartes":
        _require(route == "descartes_first" and record.keys() == base_keys | {"variations"},
                 "invalid Descartes route or fields")
        nonzero = [value for value in coeffs if value]
        count = sum((x < 0) != (y < 0) for x, y in zip(nonzero, nonzero[1:]))
        _require_match(record["variations"], count, "sign variations disagree")
        _require(count <= 1, "Descartes evidence does not prove a single trough")
        return _conclusion(status, "certified_true_shape")
    if proof == "root":
        _require(record.keys() == base_keys | {"chart"}, "malformed root evidence")
        _require(_verify_root_proof(coeffs, record["chart"], budget), "root chart does not prove shape")
        return _conclusion(status, "certified_true_shape")
    if control:
        _require(record.keys() == base_keys | {"witness"}, "malformed finite control evidence")
        method = _verify_witness(record["witness"], case, gap, r, alpha, budget)
        return _conclusion(status, "certified_false_finite", witness_replay=method)
    if "root_fallback" in record:
        reason = record["root_fallback"]
        _require(type(reason) is str and reason in ROOT_FALLBACK_REASONS,
                 "invalid root fallback reason")
        _require(reason != "blocked_dependency" or route == "descartes_first",
                 "unavailable root dependency blocks the paired reference")
        base_keys.add("root_fallback")
    cutoff = _check_suffix(record["suffix"], coeffs, case[-1], budget)
    if proof == "prefix_witness":
        _require(record.keys() == base_keys | {"suffix", "witness"}, "malformed prefix witness")
        method = _verify_witness(record["witness"], case, gap, r, alpha, budget, cutoff)
        return _conclusion(status, "certified_false_finite", witness_replay=method, counterexample=True)
    _require(proof == "prefix" and record.keys() == base_keys | {"suffix", "checked_through"},
             "unknown or malformed prefix proof")
    _require_match(record["checked_through"], hex(cutoff - 1), "prefix extent disagrees")
    _verify_prefix(case, cutoff, gap, r, alpha, budget)
    return _conclusion(status, "certified_true_prefix", checked_through=cutoff - 1)


def _conclusion(claim, computed, **evidence) -> Verification:
    _require(claim == computed, "claimed status disagrees with replay")
    return Verification(computed, **evidence)
