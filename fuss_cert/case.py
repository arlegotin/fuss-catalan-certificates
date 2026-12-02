"""Exact declared inputs shared by the tuple worker and study schedule."""

from dataclasses import dataclass
from fractions import Fraction

from .law import parse_rational


def _ratio(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}"


def order_bracket_error(requests: list[dict]) -> str | None:
    """Check that the independently verified decisions have the declared shift roles."""
    for index, request in enumerate(requests):
        verifier = request["verification"]
        if not verifier["verified"]:
            continue
        sign = request["certificate"]["tail"]["sign"]
        if index == 0:
            if verifier["status"] != "certified_false_tail_limit" or sign != 1:
                return "verified adjacent shift contradicts the exact search bracket"
        elif verifier["status"] not in (
            "certified_true_shape", "certified_true_prefix", "certified_false_finite",
        ) or sign not in (-1, 0):
            return "verified candidate shift fails the limiting tail precheck"
    return None


@dataclass(frozen=True)
class Case:
    d: int
    s: Fraction | str | int
    gap: Fraction | str | int
    load: Fraction | str | int | None = None
    shifts: tuple[int, ...] = ()

    def __post_init__(self):
        if type(self.d) is not int or self.d < 2:
            raise ValueError("degree must be an integer at least two")
        for name in ("s", "gap"):
            value = parse_rational(getattr(self, name))
            if value <= 0:
                raise ValueError(f"{name} must be positive")
            object.__setattr__(self, name, value)
        shifts = tuple(self.shifts)
        object.__setattr__(self, "shifts", shifts)
        if self.load is None:
            if len(shifts) != 2 or any(type(shift) is not int or shift < 0 for shift in shifts):
                raise ValueError("shape-only case requires two nonnegative integer shifts")
            if shifts[0] >= shifts[1]:
                raise ValueError("shape-only shifts must be in increasing order")
        else:
            load = parse_rational(self.load)
            if not 0 < load < 1 or shifts:
                raise ValueError("probability case requires a load between zero and one and no fixed shifts")
            object.__setattr__(self, "load", load)

    @property
    def kind(self) -> str:
        return "shape_only" if self.load is None else "probability"

    def coordinates(self) -> tuple:
        """Return d, s, t and, for an order case, p."""
        shape = (self.d, self.s, self.s + self.gap)
        return shape if self.load is None else (*shape, self.load / self.d)

    def to_record(self) -> dict:
        record = {"d": self.d, "s": _ratio(self.s), "gap": _ratio(self.gap)}
        if self.load is None:
            return {**record, "shifts": list(self.shifts)}
        return {**record, "load": _ratio(self.load)}
