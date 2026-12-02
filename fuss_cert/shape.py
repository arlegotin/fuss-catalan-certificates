"""Shape-only certificates for the fixed-shift stress requests."""

from . import polynomial
from .certify import INCOMPLETE_STATUSES, _measure, _polynomial, _rational
from .law import Budget, ResourceLimit, _check_shift_cap
from .sturm import verify_chart
from .verify import _interpolated_polynomial, _require_match


def shape_input(d, s, t, shift) -> dict:
    return {"d": hex(d), "s": _rational(s), "t": _rational(t), "b": hex(shift)}


def decide_shape(case: tuple, route: str, attempt: str, budget: Budget, timings: dict) -> dict:
    record = {"schema_version": 1, "kind": "shape_only", "input": shape_input(*case),
              "route": route, "attempt": attempt}
    try:
        _check_shift_cap(case[-1], budget)
        with _measure(timings, "polynomial"):
            coeffs = polynomial.ratio_polynomial(*case, budget=budget)
        record["polynomial"] = _polynomial(coeffs)
        if route == "descartes_first":
            with _measure(timings, "shortcut"):
                count = polynomial.variations(coeffs)
            if count <= 1:
                return dict(record, status="certified_true_shape", proof="descartes", variations=count)
        with _measure(timings, "root"):
            chart = polynomial.root_chart(coeffs, budget)
        status = "certified_true_shape" if chart.one_trough else "certified_false_shape"
        return dict(record, status=status, proof="root", chart=chart.to_record())
    except ResourceLimit as exc:
        return dict(record, status=exc.status, proof="none", reason=exc.reason)
    except ArithmeticError as exc:
        return dict(record, status="invalid", proof="none", reason=str(exc))


def verify_shape(record: dict, case: tuple, route: str, attempt: str, budget: Budget) -> dict:
    try:
        d, s, t, shift = case
        _require_match(record["schema_version"], 1, "invalid shape schema")
        _require_match(record["kind"], "shape_only", "invalid shape proof scope")
        _require_match(record["input"], shape_input(*case), "shape input differs from binding")
        _require_match(record["route"], route, "shape route differs from binding")
        _require_match(record["attempt"], attempt, "shape attempt differs from binding")
        status = record["status"]
        if status in INCOMPLETE_STATUSES:
            return {"status": status, "verified": False, "reason": record["reason"]}
        _check_shift_cap(shift, budget)
        coeffs = _interpolated_polynomial((d, s, t, None, shift), budget)
        _require_match(record["polynomial"], _polynomial(coeffs), "shape polynomial disagrees")
        proof = record["proof"]
        if proof == "descartes" and route == "descartes_first":
            nonzero = [coefficient for coefficient in coeffs if coefficient]
            count = sum((left < 0) != (right < 0) for left, right in zip(nonzero, nonzero[1:]))
            _require_match(record["variations"], count, "shape variations disagree")
            if count > 1:
                raise ValueError("Descartes evidence does not settle shape")
            expected = "certified_true_shape"
        elif proof == "root" and verify_chart(coeffs, record["chart"], budget=budget):
            signs = [sample["sign"] for sample in record["chart"]["samples"]]
            one_trough = signs[-1] > 0 and not any(
                left > right for left, right in zip(signs, signs[1:])
            )
            expected = "certified_true_shape" if one_trough else "certified_false_shape"
        else:
            raise ValueError("invalid shape proof")
        _require_match(status, expected, "shape claim disagrees with replay")
        return {"status": expected, "verified": True, "reason": None}
    except ResourceLimit as exc:
        return {"status": exc.status, "verified": False, "reason": exc.reason}
    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
        return {"status": "invalid", "verified": False, "reason": str(exc)}
