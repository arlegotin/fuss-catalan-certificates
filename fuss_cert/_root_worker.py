"""SymPy arithmetic in the tuple worker's process group."""

from time import monotonic

_MODULE_STARTED = monotonic()

from fractions import Fraction
import json
import sys

from .law import Budget, ResourceLimit
from .polynomial import RootChart, RootInterval, SignSample, _add, _mul, _observe


def _fraction(value, budget):
    return _observe(Fraction(int(value.p), int(value.q)), budget)


def _isolate(coeffs, budget, timing):
    budget.check_time()
    timing["sympy_import_started_monotonic"] = monotonic()
    from sympy import Poly, QQ, Rational, Symbol, ZZ
    timing["sympy_import_finished_monotonic"] = monotonic()

    budget.check_time()
    origin = next(i for i, value in enumerate(coeffs) if value)
    domain = ZZ if all(value.denominator == 1 for value in coeffs) else QQ
    symbol = Symbol("x")
    poly = Poly.from_list(list(reversed(coeffs[origin:])), symbol, domain=domain)

    # Poly.intervals can enclose a rational root in a nonpoint interval.
    # Extract the exact rational factors before isolating the remaining positive roots.
    remainder = poly.to_field()
    points = []
    for root, multiplicity in poly.ground_roots().items():
        if root > 0:
            point = _fraction(root, budget)
            points.append(RootInterval(point, point, multiplicity))
            linear = Poly.from_list([1, -root], symbol, domain=QQ)
            remainder = remainder.exquo(linear ** multiplicity)

    epsilon = None
    while True:
        budget.check_time()
        intervals = [
            RootInterval(_fraction(left, budget), _fraction(right, budget), multiplicity)
            for (left, right), multiplicity in remainder.intervals(inf=0, eps=epsilon)
        ]
        roots = tuple(sorted(points + intervals, key=lambda root: root.lower))
        if (not roots or roots[0].lower > 0) and all(
            left.upper < right.lower for left, right in zip(roots, roots[1:])
        ):
            break
        epsilon = Rational(1, 2) if epsilon is None else epsilon / 2
        _fraction(epsilon, budget)

    samples = []
    left = Fraction(0)
    for root in roots:
        samples.append(_mul(_add(left, root.lower, budget), Fraction(1, 2), budget))
        left = root.upper
    samples.append(_add(left, Fraction(1), budget))
    signs = []
    for sample in samples:
        budget.check_time()
        value = _fraction(poly.eval(Rational(sample.numerator, sample.denominator)), budget)
        if not value:
            raise ArithmeticError("root chart gap sample evaluated to zero")
        signs.append(SignSample(sample, 1 if value > 0 else -1))
    return RootChart(origin, roots, tuple(signs))


def main():
    request = json.load(sys.stdin)
    coeffs = tuple(Fraction(int(n, 16), int(d, 16)) for n, d in request.pop("coefficients"))
    budget = Budget(**request)
    timing = {"module_started_monotonic": _MODULE_STARTED}
    try:
        chart = _isolate(coeffs, budget, timing)
        result = {"status": "complete", "chart": chart.to_record()}
    except ResourceLimit as exc:
        result = {"status": exc.status, "reason": exc.reason}
    except ImportError as exc:
        result = {"status": "blocked_dependency", "reason": f"SymPy import failed: {exc}"}
    except MemoryError:
        result = {"status": "unresolved_memory", "reason": "root worker exhausted memory"}
    result["peak_integer_bits"] = budget.peak_integer_bits
    result["timing"] = timing
    json.dump(result, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
