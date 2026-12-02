"""Linear-factor construction, coefficient signs, and exact root isolation."""

from dataclasses import dataclass
from fractions import Fraction
from importlib.util import find_spec
from itertools import chain
import json
from math import gcd
import subprocess
import sys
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


@dataclass(frozen=True)
class RootInterval:
    lower: Fraction
    upper: Fraction
    multiplicity: int


@dataclass(frozen=True)
class SignSample:
    point: Fraction
    sign: int


def _encoded(value: Fraction) -> list[str]:
    return [hex(value.numerator), hex(value.denominator)]


@dataclass(frozen=True)
class RootChart:
    """A separate origin, positive isolators, and one sample in each complementary gap."""

    origin_multiplicity: int
    roots: tuple[RootInterval, ...]
    samples: tuple[SignSample, ...]

    @property
    def one_trough(self) -> bool:
        return self.samples[-1].sign == 1 and all(
            left.sign <= right.sign for left, right in zip(self.samples, self.samples[1:])
        )

    @property
    def cutoff(self) -> int:
        """Return the first positive integer strictly above the final isolator."""
        return int(self.roots[-1].upper) + 1 if self.roots else 1

    def to_record(self) -> dict:
        return {
            "origin_multiplicity": hex(self.origin_multiplicity),
            "roots": [
                {"kind": "point" if r.lower == r.upper else "open",
                 "lower": _encoded(r.lower), "upper": _encoded(r.upper),
                 "multiplicity": hex(r.multiplicity)}
                for r in self.roots
            ],
            "samples": [{"point": _encoded(s.point), "sign": s.sign} for s in self.samples],
        }


def _root_coefficients(coeffs, budget: Budget) -> tuple[Fraction, ...]:
    values = tuple(coeffs)
    if any(type(value) not in (int, Fraction) for value in values):
        raise ValueError("root coefficients must be exact integers or rationals")
    values = tuple(Fraction(value) for value in values)
    if not values or not values[-1]:
        raise ValueError("expected a nonzero polynomial without trailing zeros")
    budget.guard_polynomial_bits(*(
        max(value.numerator.bit_length(), value.denominator.bit_length()) for value in values
    ))
    return values


_ROOT_COMMAND = (sys.executable, "-m", "fuss_cert._root_worker")


def root_chart(coeffs, budget: Budget) -> RootChart:
    """Isolate roots in one killable child under the remaining tuple and root allowances."""
    from .verify import _decode_root_chart

    deadline = min(budget.deadline, monotonic() + budget.root_phase_seconds)
    coeffs = _root_coefficients(coeffs, budget)
    if find_spec("sympy") is None:
        raise ResourceLimit("blocked_dependency", "SymPy is unavailable for exact root isolation")
    request = json.dumps({
        "coefficients": [_encoded(value) for value in coeffs],
        "deadline": deadline,
        "max_integer_bits": budget.max_integer_bits,
        "max_polynomial_coefficient_bits": budget.max_polynomial_coefficient_bits,
    })
    if monotonic() >= deadline:
        raise ResourceLimit("unresolved_time", "root isolation deadline reached before launch")

    # Inherit the tuple worker's process group so its supervisor can stop both together.
    launched = monotonic()
    timing = {"launch_monotonic": launched, "setup_seconds": None,
              "unavailable": "the root child did not return a complete startup measurement"}
    budget.root_child_timings.append(timing)
    with subprocess.Popen(_ROOT_COMMAND, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as process:
        try:
            response, _ = process.communicate(request, timeout=max(0, deadline - monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise ResourceLimit("unresolved_time", "root isolation deadline reached") from exc
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    received = monotonic()
    timing["exit_observed_monotonic"] = received
    if monotonic() >= deadline:
        raise ResourceLimit("unresolved_time", "root isolation deadline reached")
    if process.returncode:
        raise ArithmeticError(f"root worker exited with status {process.returncode}")

    result = json.loads(response)
    observed = result.get("timing", {})
    stamps = [observed.get(key) for key in ("module_started_monotonic", "sympy_import_started_monotonic",
                                            "sympy_import_finished_monotonic")]
    if all(type(stamp) in (float, int) for stamp in stamps):
        module, import_start, import_end = stamps
        if launched <= module <= import_start <= import_end <= received:
            timing.update(observed, setup_seconds=import_end - launched,
                          sympy_import_seconds=import_end - import_start, unavailable=None)
    observed_bits = result["peak_integer_bits"]
    budget.guard_bits(observed_bits, operation="root isolation")
    budget.peak_integer_bits = max(budget.peak_integer_bits, observed_bits)
    if result["status"] != "complete":
        raise ResourceLimit(result["status"], result["reason"])
    chart = _decode_root_chart(result["chart"], budget)
    if monotonic() >= deadline:
        raise ResourceLimit("unresolved_time", "root isolation deadline reached while reading chart")
    return chart
