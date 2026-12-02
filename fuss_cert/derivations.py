"""Replay the recurrence identities used by the Gate 1 proof."""

from fractions import Fraction
from pathlib import Path

from .artifacts import write_json


EVIDENCE_FILENAME = "coefficients.json"
Polynomial = dict[tuple[int, int], int | Fraction]


def _product(*factors: Polynomial) -> Polynomial:
    result: Polynomial = {(0, 0): 1}
    for factor in factors:
        terms: Polynomial = {}
        for (i, j), left in result.items():
            for (k, m), right in factor.items():
                degree = i + k, j + m
                terms[degree] = terms.get(degree, 0) + left * right
        result = {degree: value for degree, value in terms.items() if value}
    return result


def _subtract(left: Polynomial, right: Polynomial) -> Polynomial:
    result = left.copy()
    for degree, value in right.items():
        result[degree] = result.get(degree, 0) - value
    return {degree: value for degree, value in result.items() if value}


def _linear(slope: int, shape: Polynomial, offset: int) -> Polynomial:
    return {(1, 0): slope, **shape, (0, 0): offset + shape.get((0, 0), 0)}


def _recurrence_products(d: int, shape: Polynomial, shift: int) -> tuple[Polynomial, Polynomial]:
    """Return P and the product in Q after removing x + shift + 1."""
    numerator = _product(*(_linear(d, shape, d * shift + j) for j in range(d)))
    denominator_tail = _product(
        *(_linear(d - 1, shape, (d - 1) * shift + j) for j in range(1, d))
    )
    return numerator, denominator_tail


def _recurrence(d: int, shape: Polynomial, shift: int) -> tuple[Polynomial, Polynomial]:
    numerator, denominator_tail = _recurrence_products(d, shape, shift)
    return numerator, _product(_linear(1, {}, shift + 1), denominator_tail)


def _differentiate_shape(poly: Polynomial) -> Polynomial:
    return {(i, j - 1): j * value for (i, j), value in poly.items() if j}


def _difference(d: int, s: Polynomial, t: Polynomial, b: int) -> Polynomial:
    p_s, q_s = _recurrence(d, s, 0)
    p_t, q_t = _recurrence(d, t, b)
    return _subtract(_product(p_t, q_s), _product(q_t, p_s))


def _from_rows(rows: list[list[int]]) -> Polynomial:
    return {(i, j): value for i, row in enumerate(rows) for j, value in enumerate(row) if value}


def _to_rows(poly: Polynomial) -> list[list[int | Fraction]]:
    rows = []
    for i in range(1 + max((i for i, _ in poly), default=-1)):
        last_power = max((j for k, j in poly if k == i), default=-1)
        rows.append([poly.get((i, j), 0) for j in range(last_power + 1)])
    return rows


def _check_identity(equation: int, actual: Polynomial, expected: Polynomial) -> dict:
    residual = _subtract(actual, expected)
    if residual:
        raise ValueError(f"equation ({equation}) coefficient mismatch: {residual}")
    return {"equation": equation, "coefficients": _to_rows(actual), "residual": _to_rows(residual)}


def _shifted_fixtures() -> list[dict]:
    fixtures = [(d, "7/3", "19/6", b) for d in (2, 3, 4, 8, 16) for b in (0, 2)]
    fixtures += [(3, "1/2", "3/4", 1), (3, "16", "33/2", 1)]
    records = []
    for d, s_text, t_text, b in fixtures:
        s, t = Fraction(s_text), Fraction(t_text)
        raw = _difference(d, {(0, 0): s}, {(0, 0): t}, b)
        coefficients = [raw.get((i, 0), 0) for i in range(2 * d + 1)]
        expected = d**d * (d - 1)**(d - 1) * (
            Fraction(3 * b, 2) + (t - s) * (t + s + 2 * d - 1) / (2 * d * (d - 1))
        )
        residual = coefficients[-3] - expected
        if any(coefficients[-2:]) or residual or expected <= 0:
            raise ValueError(f"equation (10) mismatch for d={d}, s={s}, t={t}, b={b}")
        records.append({
            "d": d, "s": s_text, "t": t_text, "b": b,
            "raw_coefficients": [str(value) for value in coefficients],
            "leading_expected": str(expected),
            "leading_residual": str(residual),
        })
    return records


def derive(out: Path) -> dict:
    """Expand the factor products exactly and publish their checked coefficients."""
    shape: Polynomial = {(0, 1): 1}
    p, bar_q = _recurrence_products(3, shape, 0)
    derivative = _subtract(
        _product(_differentiate_shape(p), bar_q), _product(p, _differentiate_shape(bar_q))
    )
    expected_derivative = _from_rows([
        [4, 12, 13, 6, 1], [30, 60, 39, 8], [65, 78, 21], [45, 18],
    ])
    consecutive = _difference(3, shape, shape, 1)
    expected_consecutive = _from_rows([
        [120, 226, 125, 15, -5, -1], [618, 767, 230, -11, -8],
        [1056, 771, 72, -21], [708, 234, -18], [162],
    ])
    shape_record = _check_identity(12, derivative, expected_derivative)
    index_record = _check_identity(13, consecutive, expected_consecutive)

    p_s, q_s = _recurrence(3, {(0, 0): 6}, 0)
    p_t, q_t = _recurrence(3, {(0, 0): Fraction(13, 2)}, 1)
    ratio_step = Fraction(p_t[0, 0] * q_s[0, 0], q_t[0, 0] * p_s[0, 0])
    if ratio_step != Fraction(23, 24):
        raise ValueError(f"equation (14) mismatch: {ratio_step}")

    record = {
        "schema_version": 1,
        "coefficient_order": {
            "symbolic": ["ascending index power", "ascending shape power"],
            "raw": "ascending index power through 2d, with exact rationals as strings",
            "zero_residual": [],
        },
        "shape_derivative": shape_record,
        "index_difference": index_record,
        "adverse_ratio_step": str(ratio_step),
        "shifted_difference_fixtures": _shifted_fixtures(),
    }
    write_json(out / EVIDENCE_FILENAME, record)
    return record
