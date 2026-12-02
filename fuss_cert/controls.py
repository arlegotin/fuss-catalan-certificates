"""Fixed exact controls for the attachment-reproduction gate."""

from collections import Counter
from dataclasses import asdict
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from math import comb
from pathlib import Path
from time import monotonic

from .artifacts import write_json
from .certify import decide, decide_forced_prefix
from .law import Budget, ResourceLimit, coefficient, find_tail_shift, parse_rational, tail_compare
from .polynomial import ratio_polynomial, root_chart
from .sturm import verify_chart
from .verify import verify_certificate


SMOKE_EVIDENCE = "controls.json"
SMOKE_DECISION_LIMIT = 21
SMOKE_PREFIX_LIMIT = 1_478
SHAPE = "certified_true_shape"
PREFIX = "certified_true_prefix"
TAIL_LIMIT = "certified_false_tail_limit"
PRIMARY = "descartes_first"
REFERENCE = "root_reference"
EQUALITY_CASE = (3, Fraction(11664, 54797), Fraction(78125, 109594), Fraction(1, 25), 1)
PREFIX_CASE = (2, 9, 10, Fraction(1, 16), 1)
RARE_CASE = (2, 1, 9, Fraction(1, 8), 8)
_RARE_CERTIFICATES = {
    615: "28f8bd615e9d47b5c267ac4007f3d7e0bae2b53d15f598a53efa3f3f7398703b",
    616: "d10b3273297870d907cfb5cf322d3ab73d43e7817a853fcbef27e23312a6eee5",
}
_THEOREM_CASES = frozenset(
    (2, Fraction(3, 2), Fraction(2, 5), Fraction(load), shift)
    for load, shift in (("1/10", 1), ("1/3", 1), ("2/3", 3), ("9/10", 28))
) | frozenset(
    (d, Fraction(7, 3), Fraction(2), Fraction(1, 2), shift)
    for d, shift in ((3, 5), (4, 5), (8, 4), (16, 4))
)


def theorem_cases(config: dict):
    try:
        cases = tuple(
            (row["d"], parse_rational(row["s"]), parse_rational(row["gap"]),
             parse_rational(row["load"]), row["shift"])
            for row in config["controls"]["source_theorems"]
        )
    except (KeyError, TypeError) as error:
        raise ValueError("config must provide the fixed source theorem cases") from error
    if (len(cases) != len(_THEOREM_CASES)
            or any(type(d) is not int or type(shift) is not int for d, _, _, _, shift in cases)
            or set(cases) != _THEOREM_CASES):
        raise ValueError("config must specify the eight preregistered source theorem cases and shifts")
    return cases


def logic_controls() -> dict:
    _, s, t, _, b = PREFIX_CASE
    normalized = (Fraction(t, s) * 2 ** (t - s)) * 4 ** b
    binary = [str(coefficient(2, t, k + b) / coefficient(2, s, k) / normalized) for k in (0, 1)]
    s, t = 6, Fraction(13, 2)
    ternary = str(coefficient(3, t, 2) * coefficient(3, s, 0)
                  / (coefficient(3, t, 1) * coefficient(3, s, 1)))

    # C(1/4) = 2 and C(1/8) = 4 - 2*sqrt(2) > 41/35 since (99/70)^2 > 2.
    sqrt_upper = Fraction(99, 70)
    jump_bound = Fraction(9, 10) * 16 + Fraction(1, 10) / (4 - 2 * sqrt_upper - 1)
    # Strictly bound exp(x) by 1/(1-x) using the exponential series for 0 < x < 1.
    exponent = Fraction(14, 1000)
    ratio_bound = Fraction(1, 2) / (1 - exponent)
    big_jump_rate, small_total_rate = Fraction(18, 10000), Fraction(1, 1000)
    return {
        "binary_ratio": {
            "expected": ["9/8", "13/16"], "observed": binary,
            "verified": binary == ["9/8", "13/16"],
        },
        "ternary_ratio": {"expected": "23/24", "observed": ternary, "verified": ternary == "23/24"},
        "compound_poisson": {
            "classification": "out_of_family",
            "expected": ["J(2) < 15", "exp(0.014)/2 < 1", "P(V_t >= 4) > P(V_s >= 2)"],
            "sqrt_2_strict_upper_bound": str(sqrt_upper),
            "J_at_2_upper_bound": str(jump_bound),
            "limiting_ratio_upper_bound": str(ratio_bound),
            "finite_lower_event_rate": str(big_jump_rate),
            "finite_upper_event_rate": str(small_total_rate),
            "finite_comparison": "1-exp(-0.0018) > 1-exp(-0.001)",
            "verified": (sqrt_upper ** 2 > 2 and jump_bound < 15 and 0 < exponent < 1
                         and ratio_bound < 1 and big_jump_rate > small_total_rate),
        },
    }


def _rare_scan(last: int, budget: Budget) -> dict:
    """Compare exact CDFs using the direct integer-shape binomial formula."""
    _, s, t, p, shift = RARE_CASE
    budget.check_prefix_endpoint(last + shift)
    r = p * (1 - p)

    def pmf(shape, k):
        budget.consume_prefix_terms()
        # The binomial coefficient is bounded by 2**(2*k+shape).
        budget.guard_bits((2 * k + shape) + 2 * k * r.denominator.bit_length()
                          + 2 * shape * p.denominator.bit_length(), operation="direct binary mass")
        return Fraction(shape * comb(2 * k + shape, k), 2 * k + shape) * r ** k * (1 - p) ** shape

    base, shifted = Fraction(0), sum((pmf(t, j) for j in range(shift)), Fraction(0))
    signs, differences = [], {}
    for k in range(last + 1):
        difference = base - shifted
        budget.observe_integers(difference.numerator, difference.denominator)
        sign = (difference > 0) - (difference < 0)
        signs.append(sign)
        if k in _RARE_CERTIFICATES:
            differences[str(k)] = {
                "sign": sign,
                "rational": [hex(difference.numerator), hex(difference.denominator)],
                "sha256_of_exact_numerator_slash_denominator": sha256(
                    f"{difference.numerator}/{difference.denominator}".encode("ascii")
                ).hexdigest(),
            }
        if sign > 0 or k == last:
            break
        base += pmf(s, k)
        shifted += pmf(t, k + shift)

    result = {
        "first_violation": k if signs[-1] > 0 else None,
        "checked_through": k, "exact_signs": signs, "boundary_differences": differences,
        "scope": "finite_prefix",
    }
    if signs[-1] > 0:
        tail1, tail9 = 1 - base, 1 - shifted
        with localcontext() as context:
            context.prec = 22

            def display(value):
                return str(Decimal(value.numerator) / Decimal(value.denominator))

            result["reference_tail_display"] = display(tail1)
            result["shifted_tail_display"] = display(tail9)
            result["tail_ratio_display"] = display(tail9 / tail1)
        result["centered_threshold"] = k - 1
    return result


def _polynomial_controls() -> dict:
    controls = []
    for case, expected in (
        ((3, Fraction(1, 2), Fraction(3, 4), 1), (27075, 105985, 143128, 78472, 15024)),
        ((3, 16, Fraction(33, 2), 1), (-244647, -81830, -4891, 705, 63)),
        ((4, Fraction(7, 3), Fraction(19, 6), 2),
         (42249631840, 153115294658, 218532190113, 156195261360, 58790479185, 11110856832, 830570112)),
    ):
        observed = ratio_polynomial(*case)
        controls.append({
            "case": [str(value) for value in case], "expected": list(expected),
            "observed": list(observed), "verified": expected == observed,
        })
    return {"cases": controls, "verified": all(case["verified"] for case in controls)}


def _root_controls(budget: Budget) -> dict:
    controls = []
    for coeffs, expected in (
        ((0, -1, 1), (1, [1], [-1, 1], True)),
        ((4, -4, 1), (0, [2], [1, 1], True)),
        ((1, 0, 1), (0, [], [1], True)),
        ((-6, 11, -6, 1), (0, [1, 1, 1], [-1, 1, -1, 1], False)),
    ):
        chart = root_chart(coeffs, budget)
        observed = (chart.origin_multiplicity, [root.multiplicity for root in chart.roots],
                    [sample.sign for sample in chart.samples], chart.one_trough)
        replay = verify_chart(coeffs, chart, budget=budget)
        controls.append({
            "coefficients": list(coeffs), "expected": expected, "observed": observed,
            "chart": chart.to_record(), "independent_replay": replay,
            "verified": observed == expected and replay,
        })
    return {"cases": controls, "verified": all(case["verified"] for case in controls)}


def smoke(config_path: Path, out: Path) -> dict:
    """Run the preregistered controls and retain certificates and independent replays."""
    config_bytes = config_path.read_bytes()
    config = json.loads(config_bytes)
    cases = theorem_cases(config)
    report = {
        "schema_version": 1, "config_sha256": sha256(config_bytes).hexdigest(),
        "decisions": 0, "prefix_terms": 0, "checks": logic_controls(), "branches_reached": {},
    }
    checks = report["checks"]
    branches = Counter()
    budget = Budget(monotonic() + 1200, max_total_prefix_terms=SMOKE_PREFIX_LIMIT)

    def decision(case, status, proof, sign, *, route=PRIMARY, force=False, checked_through=None):
        report["decisions"] += 1
        if report["decisions"] > SMOKE_DECISION_LIMIT:
            raise ValueError("smoke decision allowance exceeded")
        record = decide_forced_prefix(*case, budget) if force else decide(*case, route, budget)
        replay = verify_certificate(record, case, budget=budget, expected_route=route)
        observed = {key: record.get(key) for key in ("status", "proof", "checked_through")}
        observed["tail_sign"] = record.get("tail", {}).get("sign")
        expected = {"status": status, "proof": proof, "tail_sign": sign,
                    "checked_through": hex(checked_through) if checked_through is not None else None}
        branches[observed["proof"] or "unresolved"] += 1
        return {
            "expected": expected, "observed": observed, "certificate": record,
            "independent_replay": asdict(replay),
            "verified": observed == expected and replay.verified and replay.status == status,
        }

    try:
        theorem_results = []
        checks["source_theorems"] = {"cases": theorem_results, "verified": False}
        for d, s, gap, load, shift in cases:
            t, p = s + gap, load / d
            # Reconstruct the source theorem's necessary tail bound directly, then use its sufficiency
            # for d=2 or an integer shape gap.
            h = (d - load) / (d - 1)
            q = load * h ** (d - 1)
            power = (t / s) ** gap.denominator * h ** gap.numerator
            lower = power * q ** ((shift - 1) * gap.denominator)
            upper = power * q ** (shift * gap.denominator)
            upper_sign = (upper > 1) - (upper < 1)
            found = find_tail_shift(d, s, t, p, Budget(budget.deadline))
            accepted = decision((d, s, t, p, shift), SHAPE, "descartes", upper_sign)
            rejected = decision((d, s, t, p, shift - 1), TAIL_LIMIT, "tail_limit", 1)
            theorem_results.append({
                "d": d, "s": str(s), "gap": str(gap), "load": str(load),
                "theorem": "binary_real_shapes" if d == 2 else "integer_shape_gap",
                "expected_shift": shift, "observed_shift": found.hi,
                "exact_source_tail_power": {"b_tail": str(upper), "b_tail_minus_one": str(lower)},
                "b_tail": accepted, "b_tail_minus_one": rejected,
                "verified": (d == 2 or gap.denominator == 1) and lower > 1 >= upper
                and (found.lo, found.hi) == (shift - 1, shift)
                and accepted["verified"] and rejected["verified"],
            })
        checks["source_theorems"]["verified"] = all(item["verified"] for item in theorem_results)

        d, s, t, p, b = EQUALITY_CASE
        delta = Fraction(1, 10**12)
        signs = [tail_compare(d, s, t, probability, b, budget)
                 for probability in (p - delta, p, p + delta)]
        found = find_tail_shift(d, s, t, p, Budget(budget.deadline))
        equality = decision(EQUALITY_CASE, SHAPE, "root", 0, route=REFERENCE)
        upward = decision((d, s, t, p + delta, b), TAIL_LIMIT, "tail_limit", 1)
        checks["equality"] = {
            "expected_signs": [-1, 0, 1], "observed_signs": signs, "probability_step": str(delta),
            "expected_shift": 1, "observed_shift": found.hi,
            "h": str(found.upper.h), "q": str(found.upper.q),
            "reference_at_equality": equality, "above_equality": upward,
            "verified": signs == [-1, 0, 1] and found.hi == 1
            and found.upper.h == Fraction(36, 25) and found.upper.q == Fraction(3888, 15625)
            and equality["verified"] and upward["verified"],
        }

        short = _rare_scan(100, budget)
        complete = _rare_scan(616, budget)
        rejection = decision(RARE_CASE, TAIL_LIMIT, "tail_limit", 1)
        checks["remote_tail"] = {
            "expected_first_violation": 616, "expected_centered_threshold": 615,
            "expected_earlier_sign": -1, "expected_boundary_hashes": {str(k): value for k, value in _RARE_CERTIFICATES.items()},
            "short_scan": short, "witness_scan": complete, "all_threshold_decision": rejection,
            "verified": short["checked_through"] == 100 and short["first_violation"] is None
            and short["exact_signs"] == [-1] * 101 and complete["first_violation"] == 616
            and complete["exact_signs"] == [-1] * 616 + [1]
            and all(complete["boundary_differences"][str(k)]["sha256_of_exact_numerator_slash_denominator"]
                    == expected for k, expected in _RARE_CERTIFICATES.items())
            and rejection["verified"],
        }

        binary_prefix = decision(PREFIX_CASE, PREFIX, "prefix", -1, force=True, checked_through=7)
        equality_prefix = decision(EQUALITY_CASE, PREFIX, "prefix", 0, force=True, checked_through=0)
        checks["forced_prefix"] = {
            "binary": binary_prefix, "equality": equality_prefix,
            "verified": binary_prefix["verified"] and equality_prefix["verified"],
        }
        checks["polynomial_coefficients"] = _polynomial_controls()
        checks["root_charts"] = _root_controls(budget)
    except (ResourceLimit, ValueError) as error:
        report["error"] = str(error)

    report["prefix_terms"] = budget.prefix_terms
    report["branches_reached"] = dict(branches)
    report["verified"] = "error" not in report and all(check["verified"] for check in checks.values())
    write_json(out / SMOKE_EVIDENCE, report)
    return report
