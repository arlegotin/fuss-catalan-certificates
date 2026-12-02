"""Produce exact input-bound order records and verify both distance endpoints."""

from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
import json
from time import monotonic

from . import polynomial
from .law import (
    Budget, ResourceLimit, TailEvidence, _nonnegative_integer, _validate_degree,
    find_tail_shift, parse_rational, recurrence, tail_evidence, validate_probability, validate_shape,
)
from .polynomial import _add, _mul, _power, _suffix_operands, dyadic_cutoff, ratio_polynomial, variations


Record = dict
ROUTES = frozenset({"descartes_first", "root_reference"})
PROVED_STATUSES = frozenset({
    "certified_true_shape", "certified_true_prefix", "certified_false_tail_limit",
    "certified_false_finite",
})
INCOMPLETE_STATUSES = frozenset({
    "unresolved_time", "unresolved_memory", "unresolved_size", "blocked_dependency", "invalid",
})
ROOT_FALLBACK_REASONS = frozenset({"unresolved_time", "blocked_dependency", "multiple_troughs"})


@dataclass(frozen=True)
class DistanceResult:
    distance: int | None
    status: str
    lower: Record | None = None
    upper: Record | None = None
    witness: dict | None = None


def canonical_json(record: Record) -> str:
    """Serialize a record with sorted keys, exact hex strings, and no non-JSON values."""
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _rational(value: Fraction) -> list[str]:
    return [hex(value.numerator), hex(value.denominator)]


def _case(d, s, t, p, b):
    _validate_degree(d)
    _nonnegative_integer(b, "shift")
    return d, parse_rational(s), parse_rational(t), parse_rational(p), b


def _record(case, route, attempt) -> Record:
    d, s, t, p, b = case
    if attempt is not None and (type(attempt) is not str or not attempt):
        raise ValueError("attempt must be a nonempty string")
    return {
        "schema_version": 1, "input": {"d": hex(d), "s": _rational(s), "t": _rational(t),
                                       "p": _rational(p), "b": hex(b)},
        "route": route, "attempt": attempt,
    }


def _tail(evidence: TailEvidence) -> dict:
    gap = evidence.gap
    return {
        "ratio": _rational(evidence.ratio), "h": _rational(evidence.h), "q": _rational(evidence.q),
        "gap": _rational(gap), "sign": evidence.sign,
        "exponents": [hex(gap.denominator), hex(gap.numerator), hex(evidence.shift * gap.denominator)],
    }


def _polynomial(coeffs: tuple[int, ...]) -> dict:
    return {"order": "ascending", "normalization": "positive_primitive",
            "coefficients": [hex(value) for value in coeffs]}


def _r(d: int, p: Fraction, budget: Budget) -> Fraction:
    alpha = _add(Fraction(1), -p, budget)
    return _mul(p, _power(alpha, d - 1, budget), budget)


class _Prefix:
    def __init__(self, d, shape, r, budget):
        self.d, self.shape, self.r, self.budget = d, shape, r, budget
        self.n = 0
        self.total = Fraction(0)
        self.term = Fraction(1)

    def advance(self, stop: int) -> Fraction:
        while self.n < stop:
            self.budget.consume_prefix_terms()
            if self.n:
                k = self.n - 1
                # Bound each rational factor before the scalar recurrence allocates its products.
                factor_bits = max(
                    self.shape.numerator.bit_length(),
                    (self.d * (k + 1)).bit_length() + self.shape.denominator.bit_length(),
                ) + 1
                self.budget.guard_bits(2 * self.d * factor_bits, operation="prefix recurrence")
                ratio = recurrence(self.d, self.shape, k)
                self.term = _mul(self.term, _mul(self.r, ratio, self.budget), self.budget)
            self.total = _add(self.total, self.term, self.budget)
            self.n += 1
        return self.total


def prefix_sum(d, u, p, n: int, budget: Budget) -> Fraction:
    """Calculate the unnormalized prefix U_u(n) by streaming positive masses."""
    p = validate_probability(d, parse_rational(p), budget=budget)
    u = validate_shape(parse_rational(u))
    budget.observe_integers(u.numerator, u.denominator)
    budget.check_prefix_endpoint(n)
    return _Prefix(d, u, _r(d, p, budget), budget).advance(n)


def _prefixes(case, budget):
    d, s, t, p, _ = case
    r = _r(d, p, budget)
    return _Prefix(d, s, r, budget), _Prefix(d, t, r, budget)


def _mass_power(case, gap, budget):
    return _power(_add(Fraction(1), -case[3], budget), gap.numerator, budget)


def _cdf_operands(lower, upper, alpha_power, exponent, budget) -> tuple[int, int]:
    lhs = _mul(alpha_power, _power(upper, exponent, budget), budget)
    rhs = _power(lower, exponent, budget)
    budget.guard_bits(
        lhs.numerator.bit_length() + rhs.denominator.bit_length(),
        rhs.numerator.bit_length() + lhs.denominator.bit_length(),
        operation="finite CDF cross-products",
    )
    left = lhs.numerator * rhs.denominator
    right = rhs.numerator * lhs.denominator
    budget.observe_integers(left, right)
    return left, right


def _witness(k: int, left: int, right: int) -> dict:
    return {"k": hex(k), "left": hex(left), "right": hex(right)}


def _success(record: Record, status: str, proof: str, **data) -> Record:
    record.update(status=status, proof=proof, **data)
    return record


def _limited(record: Record, exc: ResourceLimit, budget: Budget, start_terms: int) -> Record:
    record.update(status=exc.status, proof="none", reason=exc.reason,
                  generated_prefix_terms=hex(budget.prefix_terms - start_terms))
    return record


@contextmanager
def _measure(timings: dict[str, float] | None, stage: str):
    if timings is None:
        yield
        return
    start = monotonic()
    try:
        yield
    finally:
        timings[stage] = timings.get(stage, 0.0) + monotonic() - start


def decide(d, s, t, p, b, route, budget: Budget, *, attempt=None, timings=None,
           _force_prefix=False) -> Record:
    """Produce evidence for one shift. The verifier independently checks the record."""
    if route not in ROUTES:
        raise ValueError("unknown decision route")
    case = _case(d, s, t, p, b)
    record = _record(case, route, attempt)
    start_terms = budget.prefix_terms
    try:
        with _measure(timings, "tail"):
            tail = tail_evidence(*case, budget)
            record["tail"] = _tail(tail)
        if tail.sign > 0:
            return _success(record, "certified_false_tail_limit", "tail_limit")

        with _measure(timings, "polynomial"):
            coeffs = ratio_polynomial(*case[:3], b, budget=budget)
            record["polynomial"] = _polynomial(coeffs)
        chart = None
        if not _force_prefix:
            if route == "descartes_first":
                with _measure(timings, "shortcut"):
                    count = variations(coeffs)
                if count <= 1:
                    return _success(record, "certified_true_shape", "descartes", variations=count)
            try:
                with _measure(timings, "root"):
                    chart = polynomial.root_chart(coeffs, budget)
            except ResourceLimit as exc:
                if (exc.status != "unresolved_time"
                        and not (exc.status == "blocked_dependency" and route == "descartes_first")):
                    raise
                record["root_fallback"] = exc.status
            else:
                if chart.one_trough:
                    return _success(record, "certified_true_shape", "root", chart=chart.to_record())
                record["root_fallback"] = "multiple_troughs"

        with _measure(timings, "prefix"):
            return _decide_prefix(record, case, coeffs, tail.gap, budget, chart)
    except ResourceLimit as exc:
        return _limited(record, exc, budget, start_terms)
    except ArithmeticError as exc:
        return _success(record, "invalid", "none", reason=str(exc))


def _decide_prefix(record: Record, case, coeffs, gap, budget: Budget,
                   chart: polynomial.RootChart | None) -> Record:
    b = case[-1]
    try:
        cutoff = dyadic_cutoff(coeffs, budget)
        budget.check_prefix_endpoint(cutoff + b)
    except ResourceLimit as exc:
        if chart is None or exc.status != "unresolved_size":
            raise
        cutoff = None
    if chart is not None and (cutoff is None or chart.cutoff < cutoff):
        from .verify import _check_root_cutoff

        cutoff = chart.cutoff
        budget.check_prefix_endpoint(cutoff + b)
        _check_root_cutoff(coeffs, chart, cutoff, budget)
        record["suffix"] = {"kind": "root", "cutoff": hex(cutoff), "chart": chart.to_record()}
    else:
        left, right = _suffix_operands(coeffs, cutoff, budget)
        record["suffix"] = {"kind": "dyadic", "cutoff": hex(cutoff),
                            "leading": hex(left), "negative": hex(right)}
    if cutoff > 1:
        lower, upper = _prefixes(case, budget)
        alpha_power = _mass_power(case, gap, budget)
        for k in range(1, cutoff):
            left, right = _cdf_operands(lower.advance(k), upper.advance(k + b),
                                        alpha_power, gap.denominator, budget)
            if left < right:
                record.pop("checked_through", None)
                return _success(record, "certified_false_finite", "prefix_witness",
                                witness=_witness(k, left, right))
            record["checked_through"] = hex(k)
    record["checked_through"] = hex(cutoff - 1)
    return _success(record, "certified_true_prefix", "prefix")


def decide_forced_prefix(d, s, t, p, b, budget: Budget) -> Record:
    """Exercise the fallback for development controls while retaining the tail precheck."""
    return decide(d, s, t, p, b, "descartes_first", budget, _force_prefix=True)


def finite_witness_control(d, s, t, p, b, k: int, budget: Budget) -> Record:
    """Build standalone evidence for an archived finite-threshold control."""
    if type(k) is not int or k < 1:
        raise ValueError("finite witness threshold must be a positive integer")
    case = _case(d, s, t, p, b)
    record = _record(case, "finite_witness_control", None)
    start_terms = budget.prefix_terms
    try:
        tail = tail_evidence(*case, budget)
        record["tail"] = _tail(tail)
        record["polynomial"] = _polynomial(ratio_polynomial(*case[:3], b, budget=budget))
        budget.check_prefix_endpoint(k + b)
        lower, upper = _prefixes(case, budget)
        left, right = _cdf_operands(lower.advance(k), upper.advance(k + b),
                                    _mass_power(case, tail.gap, budget), tail.gap.denominator, budget)
        if left >= right:
            return _success(record, "invalid", "none", reason="threshold has no finite violation")
        return _success(record, "certified_false_finite", "finite_witness",
                        witness=_witness(k, left, right))
    except ResourceLimit as exc:
        return _limited(record, exc, budget, start_terms)


def distance(d, u, v, p, route, budget: Budget) -> DistanceResult:
    """Return a distance only after independently checking the adjacent endpoints."""
    from .verify import verify_certificate

    if route not in ROUTES:
        raise ValueError("unknown decision route")
    lower = upper = None
    try:
        p = validate_probability(d, parse_rational(p), budget=budget)
        u, v = validate_shape(parse_rational(u)), validate_shape(parse_rational(v))
        budget.observe_integers(u.numerator, u.denominator, v.numerator, v.denominator)
        if u == v:
            return DistanceResult(0, "certified_true_shape")
        budget.guard_bits(
            u.numerator.bit_length() + v.denominator.bit_length(),
            v.numerator.bit_length() + u.denominator.bit_length(),
            operation="distance shape comparison",
        )
        s, t = sorted((u, v))
        bracket = find_tail_shift(d, s, t, p, budget)
        case = (d, s, t, p, bracket.lo)
        lower = decide(*case, route, budget)
        negative = verify_certificate(lower, case, budget=budget, expected_route=route)
        if negative.status != "certified_false_tail_limit":
            return DistanceResult(None, negative.status, lower)
        case = (d, s, t, p, bracket.hi)
        upper = decide(*case, route, budget)
        positive = verify_certificate(upper, case, budget=budget, expected_route=route)
        if positive.status in ("certified_true_shape", "certified_true_prefix"):
            return DistanceResult(bracket.hi, positive.status, lower, upper)
        witness = upper.get("witness") if positive.status == "certified_false_finite" else None
        return DistanceResult(None, positive.status, lower, upper, witness)
    except ResourceLimit as exc:
        return DistanceResult(None, exc.status, lower, upper)
