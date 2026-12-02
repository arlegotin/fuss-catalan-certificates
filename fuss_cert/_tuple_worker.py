"""Run one fresh exact route and replay its evidence within the same budget."""

from time import monotonic

_MODULE_STARTED = monotonic()

from dataclasses import asdict
from fractions import Fraction
import json
from pathlib import Path
import sys

from .artifacts import write_json
from .case import Case
from .certify import ROUTES, _measure, decide
from .law import Budget, ResourceLimit, find_tail_shift
from .polynomial import _add, _mul
from .shape import decide_shape, verify_shape
from .verify import verify_certificate


COMPONENTS = ("search", "tail", "polynomial", "shortcut", "root", "prefix", "verification")


class CheckpointBudget(Budget):
    def consume_prefix_terms(self, count=1):
        super().consume_prefix_terms(count)
        if monotonic() >= self.checkpoint_due:
            self.checkpoint()


def execute(request: dict, checkpoint_path: Path) -> dict:
    case = Case(**request["case"])
    binding = request["binding"]
    route, attempt = binding["route"], binding["attempt_id"]
    if route not in ROUTES:
        raise ValueError("unknown route")
    budget = CheckpointBudget(deadline=request["deadline"], **request["arithmetic_limits"])
    counts = {"decisions": 0}
    timings = {}
    result = {"schema_version": 1, "case": case.to_record(), "kind": case.kind,
              "binding": binding, "requests": []}
    started = monotonic()
    stage = "search" if case.kind == "probability" else "shape"

    def checkpoint():
        now = monotonic()
        write_json(checkpoint_path, {
            "attempt_id": attempt, "stage": stage, "worker_elapsed_seconds": now - started,
            "decisions": counts["decisions"], "prefix_terms": budget.prefix_terms,
        })
        budget.checkpoint_due = now + 1

    budget.checkpoint = checkpoint
    budget.checkpoint_due = started + 1
    status, reason = "complete", None
    try:
        budget.observe_integers(case.s.numerator, case.s.denominator,
                                case.gap.numerator, case.gap.denominator)
        coordinates = (case.d, case.s, _add(case.s, case.gap, budget))
        if case.kind == "probability":
            with _measure(timings, "search"):
                p = _mul(case.load, Fraction(1, case.d), budget)
                coordinates = (*coordinates, p)
                bracket = find_tail_shift(*coordinates, budget)
            shifts = (bracket.lo, bracket.hi)
        else:
            shifts = case.shifts
        result["shifts"] = list(shifts)
        for shift in shifts:
            stage = "decision"
            budget.check_time()
            start_terms = budget.prefix_terms
            counts["decisions"] += 1
            exact = (*coordinates, shift)
            if case.kind == "probability":
                certificate = decide(*exact, route, budget, attempt=attempt, timings=timings)
            else:
                certificate = decide_shape(exact, route, attempt, budget, timings)
            producer_terms = budget.prefix_terms - start_terms
            stage = "verification"
            checkpoint()
            before_replay = budget.prefix_terms
            with _measure(timings, "verification"):
                if case.kind == "probability":
                    verified = verify_certificate(certificate, exact, budget=budget,
                                                  expected_route=route, expected_attempt=attempt)
                    verification = dict(asdict(verified), verified=verified.verified)
                else:
                    verification = verify_shape(certificate, exact, route, attempt, budget)
            result["requests"].append({
                "shift": shift, "certificate": certificate, "verification": verification,
                "producer_prefix_terms": producer_terms,
                "verifier_prefix_terms": budget.prefix_terms - before_replay,
            })
            if not verification["verified"] and (status == "complete" or verification["status"] == "invalid"):
                status, reason = verification["status"], verification["reason"]
        if case.kind == "probability" and result["requests"][0]["verification"]["verified"]:
            if result["requests"][0]["verification"]["status"] != "certified_false_tail_limit":
                status, reason = "invalid", "verified adjacent shift contradicts the exact search bracket"
    except ResourceLimit as exc:
        if status != "invalid":
            status, reason = exc.status, exc.reason
    except (ArithmeticError, ValueError) as exc:
        status, reason = "invalid", str(exc)
    finished = monotonic()
    stage = "finished"
    checkpoint()
    usage = {**counts, "prefix_terms": budget.prefix_terms,
             "shift_search_comparisons": budget.shift_search_comparisons,
             "peak_integer_bits": budget.peak_integer_bits,
             "peak_polynomial_coefficient_bits": budget.peak_polynomial_coefficient_bits}
    measurements = {
        "module_started_monotonic": _MODULE_STARTED,
        "inner_started_monotonic": started, "inner_finished_monotonic": finished,
        "inner_seconds": finished - started, "inner_below_10ms": finished - started < 0.01,
        "components_seconds": {name: timings.get(name) for name in COMPONENTS},
        "unobserved_components": {name: "component not reached or not used"
                                  for name in COMPONENTS if name not in timings},
    }
    result.update(status=status, reason=reason, usage=usage, timing=measurements)
    return result


def main(argv: list[str] | None = None) -> int:
    request_path, response_path, checkpoint_path = map(Path, sys.argv[1:] if argv is None else argv)
    request = json.loads(request_path.read_text(encoding="utf-8"))
    result = execute(request, checkpoint_path)
    write_json(response_path, result, durable=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
