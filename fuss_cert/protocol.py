"""Generate the declared experiment and gate confirmation on calibrated costs."""

import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
from itertools import product
import json
from math import isfinite
from pathlib import Path
import shutil

from .artifacts import require_distinct_paths, write_json, write_text
from .case import Case
from .certify import ROUTES
from .controls import SMOKE_EVIDENCE
from .ledger import read_events
from .runner import Attempt, TupleLimits, _baseline, _maximum_rss, measured_code_sha256, run_tuple
from .source import SOURCE_COMPARISON
from .worker import project_bytes


CALIBRATION_PLAN = "pilot-plan.json"
CALIBRATION_CSV = "calibration.csv"
CALIBRATION_EVIDENCE = "calibration.json"
_NEEDS_CEILING = {"unresolved_time", "unresolved_memory", "unresolved_size"}
_CERTIFIED_TRUE = {"certified_true_shape", "certified_true_prefix"}


def canonical(case: Case) -> str:
    fields = case.to_record()
    final = fields["load"] if case.kind == "probability" else "shifts=" + ",".join(map(str, case.shifts))
    return f"{case.d}|{fields['s']}|{fields['gap']}|{final}"


def _grid(grid: dict) -> list[Case]:
    shapes = product(grid["d"], grid["s"], grid["gap"])
    if "shifts" in grid:
        return [Case(*shape, shifts=grid["shifts"]) for shape in shapes]
    return [Case(*shape, load) for shape, load in product(shapes, grid["load"])]


def stress_groups(config: dict) -> dict[str, list[Case]]:
    return {group: sorted(_grid(grid), key=canonical) for group, grid in sorted(config["stress"].items())}


def cases(config: dict, tier: str) -> list[Case]:
    if tier == "calibration":
        ordinary = cases(config, "pilot")
        extra = Case(**config["calibration_stress"])
        if extra in ordinary:
            raise ValueError("the designated calibration stress case duplicates an ordinary pilot")
        return [*ordinary, extra]
    if tier == "stress":
        grid = [case for group in stress_groups(config).values() for case in group]
    elif tier in {"full", "main", "reduced", "pilot"}:
        grid = _grid(config["main" if tier == "full" else tier])
    else:
        raise ValueError(f"unknown case set {tier}")
    if len(set(grid)) != len(grid):
        raise ValueError(f"{tier} contains duplicate exact cases")
    return sorted(grid, key=canonical)


def select_repeats(cases: list[Case]) -> list[Case]:
    def score(case):
        key = canonical(case)
        return sha256(key.encode("ascii")).digest(), key

    strata = {}
    for case in cases:
        if case.kind != "probability":
            raise ValueError("timing strata require probability cases")
        stratum = (case.d, case.load)
        if stratum not in strata or score(case) < score(strata[stratum]):
            strata[stratum] = case
    return sorted(strata.values(), key=canonical)


def route_order(routes, case_index: int) -> tuple[str, str]:
    if len(routes) != 2 or set(routes) != set(ROUTES):
        raise ValueError("the schedule requires the two declared independent routes")
    return tuple(routes if case_index % 2 == 0 else reversed(routes))


def scheduled_decisions(config: dict, tier: str) -> dict:
    grid = cases(config, tier)
    repeats = select_repeats(grid)
    if len(repeats) != config["timing"]["repeated_base_cases"]:
        raise ValueError("the grid does not have the declared number of repeat strata")
    requests = 2 * len(route_order(config["routes"], 0))
    counts = {
        "main": len(grid) * requests,
        "repeats": len(repeats) * config["timing"]["additional_repeats_per_route"] * requests,
        "pilot": len(cases(config, "pilot")) * requests,
        "calibration_stress": requests,
        "stress": len(cases(config, "stress")) * requests,
    }
    return dict(counts, total=sum(counts.values()))


def _pilot_plan(config: dict) -> list[dict]:
    extra = Case(**config["calibration_stress"])
    return [
        {
            "case_id": canonical(case), "case": case.to_record(), "route": route,
            "calibration_stress": case == extra,
            "tuple_ceiling_seconds": config["limits"][
                "stress_tuple_route_seconds" if case == extra else "main_tuple_route_seconds"
            ],
        }
        for index, case in enumerate(cases(config, "calibration"))
        for route in route_order(config["routes"], index)
    ]


def _verdict(row: dict) -> tuple | None:
    if row.get("status") != "complete" or row.get("verified") is not True:
        return None
    shifts = row.get("shifts")
    candidate = row.get("candidate_status")
    if (not shifts or len(shifts) != 2 or shifts[0] + 1 != shifts[1]
            or row.get("adjacent_status") != "certified_false_tail_limit"):
        return None
    if candidate not in _CERTIFIED_TRUE | {"certified_false_finite"}:
        return None
    return tuple(shifts), candidate in _CERTIFIED_TRUE


def calibration_summary(config: dict, rows: list[dict]) -> dict:
    """Summarize route-wise cold measurements and independently verified agreement."""
    plan = _pilot_plan(config)
    expected = {(entry["case_id"], entry["route"]): entry for entry in plan}
    observed = {}
    for row in rows:
        key = row["case_id"], row["route"]
        if key not in expected or key in observed:
            raise ValueError("unexpected or repeated calibration row")
        observed[key] = row

    maxima, priced = {}, 0
    missing, correctness, counterexamples = [], [], []
    verdicts = {entry["case_id"]: {} for entry in plan}
    for key, entry in expected.items():
        row = observed.get(key, {})
        status = row.get("status", "missing")
        seconds = row.get("cold_seconds")
        complete = (status == "complete" and type(seconds) in (int, float)
                    and isfinite(seconds) and seconds >= 0)
        if status in {"missing", "budget_limit", "interrupted"}:
            missing.append(entry)
        elif status not in _NEEDS_CEILING and (not complete or _verdict(row) is None):
            correctness.append(dict(entry, status=status, reason=row.get("reason")))
        if row.get("counterexample"):
            counterexamples.append(dict(entry, attempt_id=row.get("attempt_id")))
        if (verdict := _verdict(row)) is not None:
            verdicts[key[0]][key[1]] = verdict
        if complete or status in _NEEDS_CEILING:
            priced += 1
            route = key[1]
            cost = seconds if complete else entry["tuple_ceiling_seconds"]
            if route not in maxima or cost > maxima[route]["seconds"]:
                maxima[route] = {
                    "seconds": cost, "case_id": key[0], "status": status,
                    "calibration_stress": entry["calibration_stress"],
                    "used_tuple_ceiling": not complete, "attempt_id": row.get("attempt_id"),
                }

    agreement = []
    for case_id, by_route in verdicts.items():
        if len(by_route) != 2:
            status = "incomplete"
        elif len(set(by_route.values())) == 1:
            status = "agree"
        else:
            status = "disagree"
        agreement.append({"case_id": case_id, "status": status,
                          "routes": {route: {"shifts": list(shifts), "candidate_true": result}
                                     for route, (shifts, result) in by_route.items()}})
    for entry in agreement:
        if entry["status"] == "disagree":
            correctness.append(dict(entry, reason="independent routes disagree"))

    return {
        "maxima": maxima, "missing": missing, "correctness_failures": correctness,
        "counterexamples": counterexamples, "agreement": agreement,
        "projection_multiplier": config["timing"]["cold_projection_multiplier"],
        "additional_executions_per_route": (config["timing"]["additional_repeats_per_route"]
                                            * config["timing"]["repeated_base_cases"]),
        "projection_available": priced == len(expected),
        "resource_maxima": {
            name: {route: max((row.get(name, 0) for row in rows if row["route"] == route), default=0)
                   for route in config["routes"]}
            for name in ("prefix_terms", "evidence_bytes")
        },
    }


def project(calibration: dict, n: int) -> float | None:
    if not calibration["projection_available"]:
        return None
    maxima = calibration["maxima"]
    return (calibration["projection_multiplier"] * sum(route["seconds"] for route in maxima.values())
            * (n + calibration["additional_executions_per_route"]))


def select_tier(config: dict, calibration: dict, headroom: dict) -> dict:
    """Choose the largest tier supported by both the pilot and remaining allowances."""
    stages = config["stages_seconds"]
    main_seconds = min(stages["main"], config["limits"]["main_stage_seconds"])
    reserved_seconds = stages["mechanism"] + stages["stress"]
    blockers = []
    if calibration["counterexamples"]:
        blockers.append("verified finite reversal at a tail-admissible shift")
    if calibration["correctness_failures"]:
        blockers.append("independent calibration evidence is invalid, missing, or contradictory")
    if calibration["missing"]:
        blockers.append("calibration stopped before the declared schedule finished")

    selected, projections = "stop", {}
    for tier in ("full", "reduced"):
        counts = scheduled_decisions(config, tier)
        size = len(cases(config, tier))
        additional = calibration["additional_executions_per_route"]
        remaining_executions = size + additional + len(cases(config, "stress"))
        projected = project(calibration, size)
        required = {
            "main_seconds": projected,
            "experiment_seconds": None if projected is None else projected + reserved_seconds,
            "calendar_seconds": None if projected is None else projected + reserved_seconds,
            "decisions": counts["main"] + counts["repeats"] + counts["stress"],
            "prefix_terms": remaining_executions * sum(calibration["resource_maxima"]["prefix_terms"].values()),
            "disk_growth_bytes": remaining_executions * sum(calibration["resource_maxima"]["evidence_bytes"].values()),
        }
        required["disk_free_bytes"] = required["disk_growth_bytes"]
        available = dict(headroom, main_seconds=main_seconds)
        failures = [
            {"resource": name, "required": value, "available": available[name]}
            for name, value in required.items()
            if value is not None and available[name] is not None and value > available[name]
        ]
        if projected is None:
            failures.append({"resource": "cold_projection", "required": "all pilot route costs", "available": None})
        eligible = not blockers and not failures
        projections[tier] = {
            "cases": size, "executions_per_route": size + additional,
            "seconds": projected, "scheduled_decisions": counts, "required": required,
            "failures": failures, "eligible": eligible,
        }
        if selected == "stop" and eligible:
            selected = tier
    if selected != "stop":
        status = "eligible"
    elif calibration["counterexamples"]:
        status = "counterexample"
    elif calibration["correctness_failures"]:
        status = "invalid"
    elif calibration["missing"]:
        status = "incomplete_calibration"
    else:
        status = "projection_exceeds_budget"
    return {"tier": selected, "status": status, "blockers": blockers,
            "headroom": dict(headroom, main_seconds=main_seconds), "projections": projections}


def tuple_limits(
    config: dict, phase: str, *, stress_ceiling: bool = False, prior_phase_seconds: float = 0, **binding,
) -> TupleLimits:
    """Map the declared allowances to the existing tuple supervisor."""
    limits = config["limits"]
    is_stress = phase == "stress" or stress_ceiling
    phase_seconds = config["stages_seconds"][phase]
    if phase == "main":
        phase_seconds = min(phase_seconds, limits["main_stage_seconds"])
    return TupleLimits(
        phase, stress_ceiling=stress_ceiling, phase_seconds=max(0, phase_seconds - prior_phase_seconds),
        tuple_seconds=limits["stress_tuple_route_seconds" if is_stress else "main_tuple_route_seconds"],
        min_free_bytes=limits["min_free_disk_bytes"], max_new_bytes=limits["max_project_bytes"],
        rss_bytes=limits["rss_max_bytes"], max_decisions=limits["max_solver_decisions"],
        **{name: limits[name] for name in (
            "root_phase_seconds", "experiment_seconds", "stop_new_jobs_seconds", "max_integer_bits",
            "max_polynomial_coefficient_bits", "max_shift", "max_shift_search_comparisons",
            "max_prefix_endpoint", "max_total_prefix_terms",
        )},
        **binding,
    )


def require_gate2(config: dict, config_hash: str, events: list[dict]) -> dict:
    """Check the supervised source and smoke evidence before any paired measurement."""
    checked = {}
    for stage, filename, flag in (
        ("source-check", SOURCE_COMPARISON, "exact_match"),
        ("smoke", SMOKE_EVIDENCE, "verified"),
    ):
        outcome = next((entry for entry in reversed(events)
                        if entry["event"] == "stage_outcome" and entry.get("gate") == 2
                        and entry.get("stage") == stage), None)
        if outcome is None or outcome.get("status") != "complete" or outcome.get("returncode") != 0:
            raise ValueError(f"Gate 2 requires successful supervised {stage} evidence")
        paths = [Path(path) for path in outcome.get("evidence", []) if Path(path).name == filename]
        if len(paths) != 1 or not paths[0].is_file():
            raise ValueError(f"Gate 2 is missing the retained {stage} evidence")
        content = paths[0].read_bytes()
        record = json.loads(content)
        if record.get(flag) is not True:
            raise ValueError(f"Gate 2 {stage} evidence did not pass")
        reference = {"attempt_id": outcome["attempt_id"], "path": str(paths[0]),
                     "sha256": sha256(content).hexdigest()}
        if stage == "smoke":
            checks = record.get("checks", {})
            if (checks.get("root_charts", {}).get("verified") is not True
                    or checks.get("equality", {}).get("verified") is not True
                    or not record.get("branches_reached", {}).get("root")):
                raise ValueError("Gate 2 smoke evidence lacks verified root and equality controls")
            if record.get("config_sha256") != config_hash:
                archived_path = paths[0].with_name("controls-config.json")
                if not archived_path.is_file():
                    raise ValueError("Gate 2 smoke evidence differs from the active controls config")
                archived = archived_path.read_bytes()
                archive_hash = sha256(archived).hexdigest()
                archived_config = json.loads(archived)
                if (record.get("config_sha256") != archive_hash
                        or archived_config.get("study_id") != config["study_id"]
                        or archived_config.get("controls") != config["controls"]):
                    raise ValueError("Gate 2 archived smoke evidence differs from the active controls")
                reference["controls_config"] = {"path": str(archived_path), "sha256": archive_hash}
        checked[stage] = reference
    return checked


def _gate3_command_seconds(events: list[dict]) -> float:
    return sum(event["elapsed_seconds"] for event in events
               if event.get("phase") is None and event.get("gate") == 3)


def budget_headroom(config: dict, ledger: Path, disk_root: Path = Path(".")) -> dict:
    limits = config["limits"]
    events = read_events(ledger)
    elapsed = sum(event["elapsed_seconds"] for event in events if event.get("phase") != "reporting")
    inception = next((entry for entry in events if entry["event"] == "start" and entry.get("utc")), None)
    calendar = None
    if inception:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(inception["utc"])).total_seconds()
        effort = age + inception.get("prior_planning_wall_seconds_estimate", 0)
        calendar = limits["calendar_effort_seconds"] - limits["reporting_seconds"] - effort
    baseline, debit = _baseline(events, disk_root)
    growth = max(0, project_bytes(disk_root) - (baseline - debit))
    return {
        "experiment_seconds": min(limits["experiment_seconds"], limits["stop_new_jobs_seconds"]) - elapsed,
        "calendar_seconds": calendar,
        "calibration_seconds": config["stages_seconds"]["calibration"] - _gate3_command_seconds(events) - sum(
            event["elapsed_seconds"] for event in events
            if event.get("charge_phase", event.get("phase")) == "calibration"
        ),
        "decisions": limits["max_solver_decisions"] - sum(entry["decisions"] for entry in events),
        "prefix_terms": limits["max_total_prefix_terms"] - sum(entry["prefix_terms"] for entry in events),
        "disk_growth_bytes": limits["max_project_bytes"] - growth,
        "disk_free_bytes": shutil.disk_usage(disk_root).free - limits["min_free_disk_bytes"],
        "rss_limit_bytes": _maximum_rss(limits["rss_max_bytes"]),
    }


def _row(entry: dict, attempt: Attempt) -> dict:
    outcome = attempt.outcome
    timing, usage = outcome.get("timing") or {}, outcome.get("usage") or {}
    requests, evidence = outcome.get("requests", []), outcome.get("evidence", [])
    work = Path(attempt.reservation["stderr"]).parent
    evidence_bytes = project_bytes(work)
    for artifact in evidence:
        path = Path(artifact["path"])
        if not path.is_relative_to(work):
            evidence_bytes += path.stat().st_size
    return dict(
        entry, attempt_id=attempt.attempt_id, status=attempt.status, reason=outcome.get("reason"),
        elapsed_seconds=outcome.get("elapsed_seconds"), cold_seconds=outcome.get("cold_seconds"),
        startup_seconds=timing.get("startup_seconds"), inner_seconds=timing.get("inner_seconds"),
        core_seconds=timing.get("core_seconds"), inner_below_10ms=timing.get("inner_below_10ms"),
        components_seconds=timing.get("components_seconds"), timing=timing,
        peak_rss_bytes=outcome.get("peak_rss_bytes"), child_max_rss_bytes=outcome.get("child_max_rss_bytes"),
        peak_integer_bits=usage.get("peak_integer_bits"),
        peak_polynomial_coefficient_bits=usage.get("peak_polynomial_coefficient_bits"),
        shift_search_comparisons=usage.get("shift_search_comparisons"),
        shifts=outcome.get("shifts"), adjacent_status=outcome.get("adjacent_status"),
        candidate_status=outcome.get("candidate_status"), requests=requests,
        verified=bool(evidence and len(requests) == 2 and all(r["verification"]["verified"] for r in requests)),
        counterexample=bool(outcome.get("counterexample") and evidence and len(requests) == 2
                            and requests[1]["verification"]["verified"]
                            and requests[1]["verification"].get("counterexample")),
        decisions=outcome["decisions"], prefix_terms=outcome["prefix_terms"],
        evidence=evidence, evidence_bytes=evidence_bytes, stderr=outcome.get("stderr"),
        checkpoint=outcome.get("checkpoint"), unavailable=outcome.get("unavailable"),
    )


def _calibration_csv(rows: list[dict]) -> str:
    fields = (
        "case_id", "route", "calibration_stress", "tuple_ceiling_seconds", "attempt_id", "status", "reason",
        "elapsed_seconds", "cold_seconds", "startup_seconds", "inner_seconds", "core_seconds", "inner_below_10ms",
        "search_seconds", "tail_seconds", "polynomial_seconds", "shortcut_seconds", "root_seconds",
        "prefix_seconds", "verification_seconds", "peak_rss_bytes", "child_max_rss_bytes",
        "peak_integer_bits", "peak_polynomial_coefficient_bits", "shift_search_comparisons", "decisions",
        "prefix_terms", "evidence_bytes", "adjacent_shift", "candidate_shift", "adjacent_status", "candidate_status",
        "candidate_proof", "candidate_degree", "candidate_variations", "candidate_positive_roots",
        "candidate_root_fallback", "candidate_prefix_cutoff", "verified", "counterexample", "evidence",
    )
    out = StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        components = {f"{name}_seconds": seconds for name, seconds in (row.get("components_seconds") or {}).items()}
        requests = row.get("requests", [])
        candidate = requests[1] if len(requests) == 2 else {}
        candidate_fields = {
            f"candidate_{name}": candidate.get(name)
            for name in ("proof", "degree", "variations", "positive_roots", "root_fallback", "prefix_cutoff")
        }
        shifts = row.get("shifts") or [None, None]
        writer.writerow(dict(row, **components, **candidate_fields, adjacent_shift=shifts[0], candidate_shift=shifts[1],
                             evidence=json.dumps(row.get("evidence", []), sort_keys=True)))
    return out.getvalue()


def calibrate(config_path: Path, out: Path, *, ledger: Path | None = None) -> dict:
    """Run the fixed pilot serially and use the same verified completions for agreement."""
    ledger = ledger if ledger is not None else out.parent / "ledger.jsonl"
    evidence_path = out / CALIBRATION_EVIDENCE
    csv_path = out / CALIBRATION_CSV
    plan_path = out / CALIBRATION_PLAN
    for path in (evidence_path, csv_path, plan_path):
        require_distinct_paths(path, ledger)
        require_distinct_paths(path, config_path)

    config_bytes = config_path.read_bytes()
    config = json.loads(config_bytes)
    config_hash = sha256(config_bytes).hexdigest()
    events = read_events(ledger)
    gate2 = require_gate2(config, config_hash, events)
    code_hash = measured_code_sha256()
    plan = _pilot_plan(config)
    planned_decisions = scheduled_decisions(config, "full")["total"]
    pilot_record = {"schema_version": 1, "config_sha256": config_hash,
                    "protected_scheduled_decisions": planned_decisions, "schedule": plan}
    if plan_path.exists():
        if json.loads(plan_path.read_text(encoding="utf-8")) != pilot_record:
            raise ValueError("calibration plan differs from the predeclared schedule or config")
    else:
        write_json(plan_path, pilot_record, durable=True)

    prior_phase_seconds = _gate3_command_seconds(events)
    rows = []
    stop_reason = None
    for entry in plan:
        if stop_reason:
            rows.append(dict(entry, status="missing", reason=stop_reason))
            continue
        limits = tuple_limits(
            config, "calibration", stress_ceiling=entry["calibration_stress"], out=out,
            prior_phase_seconds=prior_phase_seconds, config_sha256=config_hash, expected_code_sha256=code_hash, planned_decisions=planned_decisions,
        )
        attempt = run_tuple(Case(**entry["case"]), entry["route"], limits, ledger)
        row = _row(entry, attempt)
        rows.append(row)
        if row["counterexample"]:
            stop_reason = "verified finite reversal at a tail-admissible shift"
        elif attempt.status in {"budget_limit", "invalid", "blocked_dependency"}:
            stop_reason = row["reason"] or f"calibration attempt recorded {attempt.status}"
        elif len(rows) >= 2 and row["case_id"] == rows[-2]["case_id"]:
            left, right = _verdict(rows[-2]), _verdict(row)
            if left is not None and right is not None and left != right:
                stop_reason = "independent calibration routes disagree"

    summary = calibration_summary(config, rows)
    csv_text = _calibration_csv(rows)
    record = dict(
        summary, schema_version=1, config_sha256=config_hash, code_sha256=code_hash, gate2=gate2, rows=rows,
        stop_reason=stop_reason, pilot_plan_sha256=sha256(plan_path.read_bytes()).hexdigest(),
        csv_sha256=sha256(csv_text.encode("utf-8")).hexdigest(),
    )
    if evidence_path.exists() and csv_path.is_file():
        previous = json.loads(evidence_path.read_text(encoding="utf-8"))
        if (all(previous.get(name) == value for name, value in record.items())
                and sha256(csv_path.read_bytes()).hexdigest() == record["csv_sha256"]):
            if previous["selection"] == select_tier(config, summary, previous["selection"]["headroom"]):
                return previous
    record["selection"] = select_tier(config, summary, budget_headroom(config, ledger))
    write_text(csv_path, csv_text, durable=True)
    write_json(evidence_path, record, durable=True)
    return record
