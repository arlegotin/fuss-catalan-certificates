"""Exact Fuss–Catalan coefficients, tail comparisons, and worker arithmetic limits."""

from dataclasses import dataclass, field
from fractions import Fraction
from math import factorial, isfinite, prod
from time import monotonic


class ResourceLimit(RuntimeError):
    """A computation whose resource allowance prevented a mathematical decision."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass
class Budget:
    """Shared limits and usage for one tuple/route's absolute monotonic deadline."""

    deadline: float
    max_integer_bits: int = 20_000_000
    max_polynomial_coefficient_bits: int = 65_536
    max_shift: int = 1_000_000
    max_shift_search_comparisons: int = 64
    max_prefix_endpoint: int = 10_000
    max_total_prefix_terms: int = 200_000
    root_phase_seconds: float = 45
    shift_search_comparisons: int = field(default=0, init=False)
    prefix_terms: int = field(default=0, init=False)
    peak_integer_bits: int = field(default=0, init=False)
    peak_polynomial_coefficient_bits: int = field(default=0, init=False)
    root_child_timings: list[dict] = field(default_factory=list, init=False)

    def __post_init__(self):
        if type(self.deadline) not in (int, float) or not isfinite(self.deadline):
            raise ValueError("deadline must be a finite monotonic timestamp")
        for name in ("max_integer_bits", "max_polynomial_coefficient_bits", "max_shift",
                     "max_shift_search_comparisons", "max_prefix_endpoint", "max_total_prefix_terms"):
            _nonnegative_integer(getattr(self, name), name)
        if (type(self.root_phase_seconds) not in (int, float)
                or not isfinite(self.root_phase_seconds) or self.root_phase_seconds < 0):
            raise ValueError("root phase allowance must be finite and nonnegative")

    def check_time(self) -> None:
        if monotonic() >= self.deadline:
            raise ResourceLimit("unresolved_time", "tuple deadline reached")

    def guard_bits(self, *bit_counts: int, operation: str = "exact arithmetic") -> None:
        """Check conservative bounds before allocating the candidate integers."""
        self.check_time()
        if max(bit_counts, default=0) > self.max_integer_bits:
            raise ResourceLimit("unresolved_size", f"{operation} exceeds max_integer_bits")

    def observe_integers(self, *values: int) -> None:
        """Record actual bit sizes and enforce the integer limit."""
        bits = max((value.bit_length() for value in values), default=0)
        self.peak_integer_bits = max(self.peak_integer_bits, bits)
        self.guard_bits(bits)

    def guard_polynomial_bits(self, *bit_counts: int) -> None:
        """Check and record the actual sizes of normalized polynomial coefficients."""
        bits = max(bit_counts, default=0)
        self.peak_polynomial_coefficient_bits = max(self.peak_polynomial_coefficient_bits, bits)
        self.peak_integer_bits = max(self.peak_integer_bits, bits)
        self.guard_bits(bits, operation="polynomial coefficient")
        if bits > self.max_polynomial_coefficient_bits:
            raise ResourceLimit("unresolved_size", "polynomial coefficient exceeds max_polynomial_coefficient_bits")

    def check_prefix_endpoint(self, endpoint: int) -> None:
        self.check_time()
        if _nonnegative_integer(endpoint, "prefix endpoint") > self.max_prefix_endpoint:
            raise ResourceLimit("unresolved_size", "prefix endpoint exceeds max_prefix_endpoint")

    def consume_prefix_terms(self, count: int = 1) -> None:
        self.check_time()
        total = self.prefix_terms + _nonnegative_integer(count, "prefix term count")
        if total > self.max_total_prefix_terms:
            raise ResourceLimit("unresolved_size", "prefix term count exceeds max_total_prefix_terms")
        self.prefix_terms = total

    def _consume_shift_comparison(self) -> None:
        self.check_time()
        if self.shift_search_comparisons >= self.max_shift_search_comparisons:
            raise ResourceLimit("unresolved_size", "shift search reached max_shift_search_comparisons")
        self.shift_search_comparisons += 1


@dataclass(frozen=True)
class TailEvidence:
    """A factored comparison E = ratio^B * h^A * q^(shift*B), where gap=A/B."""

    shift: int
    sign: int
    ratio: Fraction
    h: Fraction
    q: Fraction
    gap: Fraction


@dataclass(frozen=True)
class ShiftBracket:
    """Adjacent shifts with E(lower) > 1 and E(upper) <= 1."""

    lower: TailEvidence
    upper: TailEvidence

    @property
    def lo(self) -> int:
        return self.lower.shift

    @property
    def hi(self) -> int:
        return self.upper.shift


def parse_rational(value: int | str | Fraction) -> Fraction:
    """Convert exact input to a reduced rational."""
    if type(value) is int or isinstance(value, (str, Fraction)):
        return Fraction(value)
    raise TypeError("expected an integer, rational string, or Fraction")


def _exact_rational(value: int | Fraction) -> Fraction:
    if type(value) is int or isinstance(value, Fraction):
        return Fraction(value)
    raise TypeError("expected an integer or Fraction")


def _validate_degree(d: int) -> None:
    if type(d) is not int or d < 2:
        raise ValueError("degree must be an integer at least two")


def _nonnegative_integer(value: int, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def validate_shape(u: int | Fraction) -> Fraction:
    shape = _exact_rational(u)
    if shape <= 0:
        raise ValueError("shape must be positive")
    return shape


def validate_probability(d: int, p: int | Fraction, *, budget: Budget | None = None) -> Fraction:
    _validate_degree(d)
    p = _exact_rational(p)
    if budget is not None:
        budget.observe_integers(d, p.numerator, p.denominator)
        budget.guard_bits(d.bit_length() + p.numerator.bit_length(), operation="probability bound")
    if not 0 < p < Fraction(1, d):
        raise ValueError("probability must satisfy 0 < p < 1/d")
    return p


def validate_case(
    d: int, s: int | Fraction, t: int | Fraction, p: int | Fraction, b: int,
    *, budget: Budget | None = None,
) -> tuple[int, Fraction, Fraction, Fraction, int]:
    p = validate_probability(d, p, budget=budget)
    _nonnegative_integer(b, "shift")
    s, t = validate_shape(s), validate_shape(t)
    if budget is not None:
        budget.observe_integers(s.numerator, s.denominator, t.numerator, t.denominator)
        budget.guard_bits(
            s.numerator.bit_length() + t.denominator.bit_length(),
            t.numerator.bit_length() + s.denominator.bit_length(),
            operation="shape comparison",
        )
    if s >= t:
        raise ValueError("shapes must satisfy s < t")
    return d, s, t, p, b


def coefficient(d: int, u: int | Fraction, k: int) -> Fraction:
    """Evaluate the direct product for a single coefficient."""
    _validate_degree(d)
    _nonnegative_integer(k, "index")
    u = validate_shape(u)
    if k == 0:
        return Fraction(1)
    start = (d - 1) * k + u
    return u * prod(start + j for j in range(1, k)) / factorial(k)


def recurrence(d: int, u: int | Fraction, k: int) -> Fraction:
    """Evaluate P_u(k)/Q_u(k) using the positive product factors."""
    _validate_degree(d)
    _nonnegative_integer(k, "index")
    u = validate_shape(u)
    numerator_start = d * k + u
    denominator_start = (d - 1) * k + u
    numerator = prod(numerator_start + j for j in range(d))
    denominator = (k + 1) * prod(denominator_start + j for j in range(1, d))
    return numerator / denominator


@dataclass(frozen=True)
class _TailBases:
    ratio: Fraction
    h: Fraction
    q: Fraction
    gap: Fraction

    def evidence(self, shift: int, budget: Budget) -> TailEvidence:
        factors = [(self.ratio, self.gap.denominator), (self.h, self.gap.numerator)]
        if shift:
            budget.guard_bits(shift.bit_length() + self.gap.denominator.bit_length(),
                              operation="tail exponent")
            q_exponent = shift * self.gap.denominator
            budget.observe_integers(q_exponent)
            factors.append((self.q, q_exponent))
        numerator_bits = sum(exponent * base.numerator.bit_length() for base, exponent in factors)
        denominator_bits = sum(exponent * base.denominator.bit_length() for base, exponent in factors)
        budget.guard_bits(numerator_bits, denominator_bits, operation="tail cross-product")
        numerator = prod(base.numerator ** exponent for base, exponent in factors)
        budget.check_time()
        denominator = prod(base.denominator ** exponent for base, exponent in factors)
        budget.observe_integers(numerator, denominator)
        sign = (numerator > denominator) - (numerator < denominator)
        return TailEvidence(shift, sign, self.ratio, self.h, self.q, self.gap)


def _tail_bases(d: int, s: Fraction, t: Fraction, p: Fraction, budget: Budget) -> _TailBases:
    # Form the gap and ratio with the same cross-products as the guarded shape comparison.
    budget.guard_bits(
        s.denominator.bit_length() + t.denominator.bit_length(),
        operation="shape gap",
    )
    s_scaled = s.numerator * t.denominator
    t_scaled = t.numerator * s.denominator
    shape_denominator = s.denominator * t.denominator
    budget.observe_integers(s_scaled, t_scaled, shape_denominator)
    ratio = Fraction(t_scaled, s_scaled)
    gap = Fraction(t_scaled - s_scaled, shape_denominator)

    # q = d*p*H^(d-1); cancel rational factors when constructing the small bases.
    d_bits = d.bit_length()
    budget.guard_bits(d_bits + p.denominator.bit_length(), operation="tail bases")
    h_numerator = d * (p.denominator - p.numerator)
    h_denominator = (d - 1) * p.denominator
    load_numerator = d * p.numerator
    budget.observe_integers(h_numerator, h_denominator, load_numerator)
    h = Fraction(h_numerator, h_denominator)
    load = Fraction(load_numerator, p.denominator)
    budget.guard_bits(
        load.numerator.bit_length() + (d - 1) * h.numerator.bit_length(),
        load.denominator.bit_length() + (d - 1) * h.denominator.bit_length(),
        operation="tail base q",
    )
    q_numerator = load.numerator * h.numerator ** (d - 1)
    budget.check_time()
    q_denominator = load.denominator * h.denominator ** (d - 1)
    budget.observe_integers(q_numerator, q_denominator)
    return _TailBases(ratio, h, Fraction(q_numerator, q_denominator), gap)


def _check_shift_cap(b: int, budget: Budget) -> None:
    if b > budget.max_shift:
        raise ResourceLimit("unresolved_size", "shift exceeds max_shift")


def tail_evidence(
    d: int, s: int | Fraction, t: int | Fraction, p: int | Fraction, b: int, budget: Budget,
) -> TailEvidence:
    """Compare E with one, retaining the exact bases and exponents."""
    d, s, t, p, b = validate_case(d, s, t, p, b, budget=budget)
    _check_shift_cap(b, budget)
    return _tail_bases(d, s, t, p, budget).evidence(b, budget)


def tail_compare(
    d: int, s: int | Fraction, t: int | Fraction, p: int | Fraction, b: int, budget: Budget,
) -> int:
    """Return −1, 0, or +1 for the sign of E−1."""
    return tail_evidence(d, s, t, p, b, budget).sign


def find_tail_shift(
    d: int, s: int | Fraction, t: int | Fraction, p: int | Fraction, budget: Budget,
) -> ShiftBracket:
    """Find the smallest admissible shift by exact doubling and bisection."""
    d, s, t, p, _ = validate_case(d, s, t, p, 0, budget=budget)
    _check_shift_cap(1, budget)
    bases = _tail_bases(d, s, t, p, budget)

    def probe(shift: int) -> TailEvidence:
        budget._consume_shift_comparison()
        return bases.evidence(shift, budget)

    lower, upper = probe(0), probe(1)
    while upper.sign > 0:
        lower = upper
        _check_shift_cap(lower.shift + 1, budget)
        upper = probe(min(lower.shift * 2, budget.max_shift))

    while upper.shift > lower.shift + 1:
        middle = probe((lower.shift + upper.shift) // 2)
        if middle.sign > 0:
            lower = middle
        else:
            upper = middle
    return ShiftBracket(lower, upper)
