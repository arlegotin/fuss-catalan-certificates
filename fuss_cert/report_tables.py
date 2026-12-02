"""Aggregate exact work, comparable timings and retained failures."""

from collections import Counter, defaultdict
from statistics import median


ROUTES = ("descartes_first", "root_reference")
TIMES = ("cold_seconds", "startup_seconds", "worker_import_seconds", "root_launch_to_import_seconds",
         "inner_seconds", "core_seconds", "search_seconds", "tail_seconds", "polynomial_seconds",
         "shortcut_seconds", "root_seconds", "prefix_seconds", "verification_seconds")
MEASURES = (*TIMES, "peak_rss_bytes", "child_max_rss_bytes",
            "peak_integer_bits", "peak_polynomial_coefficient_bits")
_EQUAL = {"certified_true_shape", "certified_true_prefix"}


def _attempt_row(phase, row, item, checked):
    outcome = item.get("outcome") or {}
    start = item.get("reservation") or {}
    invalidation = item.get("invalidation") or {}
    timing = outcome.get("timing") or {}
    usage = outcome.get("usage") or {}
    components = {f"{name}_seconds": value for name, value in (timing.get("components_seconds") or {}).items()}
    children = timing.get("root_children")
    root_startup = [child.get("sympy_import_finished_monotonic", 0) - child.get("launch_monotonic", 0)
                    for child in children or [] if child.get("sympy_import_finished_monotonic") is not None
                    and child.get("launch_monotonic") is not None]
    status = row["status"]
    if item:
        status = "invalidated" if invalidation else outcome.get("status", "running")
        if item.get("binding_error") or (not invalidation and checked.get("status") == "invalid"):
            status = "invalid"
        if status == "complete" and checked.get("status") == "unreplayed":
            status = "unreplayed"
    return {
        "phase": phase, "case_id": row["case_id"], "route": row["route"], "execution_id": row["execution_id"],
        "d": row["case"]["d"], "s": row["case"]["s"], "gap": row["case"]["gap"], "load": row["case"].get("load"),
        "group": row.get("group"), "analytic_control": row.get("analytic_control"), "kind": row["kind"],
        "attempt_id": item.get("attempt_id"),
        "active": bool(item) and item.get("attempt_id") == row.get("active_attempt_id"),
        "attempt_status": status, "original_status": outcome.get("status"), "replay_status": checked.get("status"),
        "reason": invalidation.get("reason") or checked.get("reason") or outcome.get("reason") or row.get("reason"),
        "supersedes": start.get("supersedes"), "resumes": start.get("resumes"), "accounting": outcome.get("accounting"),
        "charged_seconds": outcome.get("elapsed_seconds", 0), "charged_decisions": outcome.get("decisions", 0),
        "charged_prefix_terms": outcome.get("prefix_terms", 0), "rss_limit_bytes": start.get("rss_limit_bytes"),
        "tuple_ceiling_seconds": start.get("tuple_ceiling_seconds", row.get("tuple_ceiling_seconds")),
        "cold_seconds": outcome.get("cold_seconds"), "peak_rss_bytes": outcome.get("peak_rss_bytes"),
        "child_max_rss_bytes": outcome.get("child_max_rss_bytes"),
        "peak_integer_bits": usage.get("peak_integer_bits"),
        "peak_polynomial_coefficient_bits": usage.get("peak_polynomial_coefficient_bits"),
        "shift_search_comparisons": usage.get("shift_search_comparisons"),
        "startup_seconds": timing.get("startup_seconds"), "worker_import_seconds": timing.get("worker_import_seconds"),
        "root_launch_to_import_seconds": sum(root_startup) if children is not None and len(root_startup) == len(children) else None,
        "inner_seconds": timing.get("inner_seconds"), "core_seconds": timing.get("core_seconds"),
        "inner_below_10ms": timing.get("inner_below_10ms"),
        "core_unavailable": timing.get("core_unavailable"),
        "unobserved_components": timing.get("unobserved_components"),
        "shifts": outcome.get("shifts"), "adjacent_status": outcome.get("adjacent_status"),
        "candidate_status": outcome.get("candidate_status"), "stderr": outcome.get("stderr") or start.get("stderr"),
        "checkpoint": outcome.get("checkpoint") or start.get("checkpoint"), "evidence": outcome.get("evidence"),
        **components,
    }


def _coverage(phase, case_rows, decisions):
    by_dimension = defaultdict(Counter)
    for case_id, rows in case_rows.items():
        first = rows[0]
        if first["execution_id"] != "original":
            continue
        case = first["case"]
        domain = ("analytic_control" if first["analytic_control"] else "outside"
                  if first.get("analytic_control") is False else "pilot")
        known = decisions.get(case_id, {})
        agreement = len(known) == len(ROUTES) and all(value == next(iter(known.values())) for value in known.values())
        conflict = len(known) == len(ROUTES) and not agreement
        dimensions = {"all": "all", "degree": case["d"], "smaller_shape": case["s"],
                      "load": case.get("load", "shape_only"), "domain": domain}
        if first.get("group") is not None:
            dimensions["stress_group"] = first["group"]
        for field, value in dimensions.items():
            bucket = by_dimension[field, value]
            statuses = [row["effective_status"] for row in rows]
            verdict = next(iter(known.values()), {})
            bucket.update(scheduled=1, attempted=any(row.get("active_attempt_id") for row in rows),
                          any_verified=bool(known), matched_verified=agreement,
                          matched_positive=int(agreement and verdict.get("truth") is True), disagreements=conflict,
                          both_complete=sum(status == "complete" for status in statuses) == len(ROUTES),
                          missing_routes=sum(not row.get("active_attempt_id") for row in rows),
                          exact_order_supported=(not conflict and verdict.get("truth") is True),
                          finite_reversals=(not conflict and verdict.get("truth") is False),
                          shape_only=(first["kind"] == "shape_only"))
    return [{"phase": phase, "dimension": dimension, "value": value, **values}
            for (dimension, value), values in by_dimension.items()]


def _timing_range(values):
    return {"n": len(values), "median": median(values) if values else None,
            "min": min(values) if values else None, "max": max(values) if values else None}


def _paired_summary(pairs, attempts):
    main_attempts = [row for row in attempts if row["phase"] == "main"]
    selected = {row["case_id"] for row in main_attempts if row["execution_id"] != "original"}
    groups = {("all originals", "all"): [r for r in pairs if r["execution_id"] == "original"]}
    groups[("selected repeats", "all")] = [r for r in pairs if r["execution_id"] != "original"]
    for case_id in sorted(selected):
        groups["selected repeats", case_id] = [r for r in groups["selected repeats", "all"] if r["case_id"] == case_id]
    result = []
    for (sample, case_id), matches in groups.items():
        relevant = [row for row in main_attempts if (row["execution_id"] == "original") == (sample == "all originals")
                    and (case_id == "all" or case_id == row["case_id"])]
        if not relevant:
            continue
        for metric in TIMES:
            values = [(r.get(f"{ROUTES[0]}_{metric}"), r.get(f"{ROUTES[1]}_{metric}")) for r in matches]
            observed = [(a, b) for a, b in values if a is not None and b is not None]
            item = {"sample": sample, "case_id": case_id, "metric": metric, "matched_pairs": len(matches)}
            for index, route in enumerate(ROUTES):
                item.update({f"{route}_{name}": val for name, val in
                             _timing_range([v[index] for v in observed]).items()})
                item[f"{route}_failures"] = sum(r["attempt_status"] not in {"complete", "missing"}
                                                for r in relevant if r["route"] == route and r["attempt_id"])
                item[f"{route}_unattempted"] = sum(not r["attempt_id"] for r in relevant if r["route"] == route)
                item[f"{route}_inner_below_10ms"] = sum(
                    bool(r[f"{route}_inner_below_10ms"]) for r in matches)
            if metric == "cold_seconds":
                item.update({f"root_over_descartes_{key}": value for key, value in
                             _timing_range([right / left for left, right in observed if left > 0]).items()})
            if observed or metric in {"cold_seconds", "inner_seconds", "core_seconds"}:
                result.append(item)
    return result


def analyze_phases(phases, replay):
    checked = replay.get("attempts", {})
    attempts, coverage, pairs, summaries, proofs, route_metrics, routes = [], [], [], [], [], [], []
    witnesses, shape_failures = [], []
    for phase, manifest in phases.items():
        rows = manifest["executions"]
        groups, originals, agreement = defaultdict(dict), defaultdict(list), defaultdict(dict)
        phase_attempts, all_decisions = [], defaultdict(list)
        for row in rows:
            case_id, route, execution_id = row["case_id"], row["route"], row["execution_id"]
            active_id = row.get("active_attempt_id")
            result = checked.get(active_id, {})
            for item in row["attempts"] or [{}]:
                attempt_id = item.get("attempt_id")
                attempt_replay = checked.get(attempt_id, {})
                raw = _attempt_row(phase, row, item, attempt_replay)
                phase_attempts.append(raw)
                for request in (item.get("outcome") or {}).get("requests", []):
                    replay_shift = next((r for r in attempt_replay.get("requests", [])
                                         if r["shift"] == request["shift"]), {})
                    proofs.append({
                        "phase": phase, "case_id": case_id, "execution_id": execution_id, "route": route,
                        "attempt_id": attempt_id, "active": raw["active"], "attempt_status": raw["attempt_status"],
                        "shift": request["shift"], "proof": request["proof"], "outcome_status": request["status"],
                        "replay_status": replay_shift.get("status"), "variations": request.get("variations"),
                        "constant_sign": replay_shift.get("constant_sign"), "kind": row["kind"],
                        "polynomial_degree": request.get("degree"), "positive_roots": request.get("positive_roots"),
                        "prefix_cutoff": request.get("prefix_cutoff"), "root_fallback": request.get("root_fallback"),
                    })
            active = phase_attempts[-1]
            row = dict(row, effective_status=active["attempt_status"])
            if execution_id == "original":
                originals[case_id].append(row)
            valid = active["attempt_status"] == "complete" and result.get("status") == "verified"
            if valid:
                decision = result["decision"]
                all_decisions[case_id].append(decision)
                groups[case_id, execution_id][route] = (active, decision)
                if execution_id == "original":
                    agreement[case_id][route] = decision
                    if "certified_false_shape" in decision.get("shape", []):
                        shape_failures.append({"phase": phase, "case_id": case_id, "route": route})
            if active["attempt_status"] not in {"invalid", "invalidated"} and result.get("witness"):
                witnesses.append({"phase": phase, "case_id": case_id, "route": route,
                                  "attempt_id": active_id, **result["witness"]})
        for (case_id, execution_id), observed in groups.items():
            if set(observed) != set(ROUTES):
                continue
            left, right = (observed[route] for route in ROUTES)
            if left[1] != right[1] or any(value != left[1] for value in all_decisions[case_id]):
                continue
            pair = {"phase": phase, "case_id": case_id, "execution_id": execution_id}
            for route, (attempt, _) in observed.items():
                pair.update({f"{route}_{field}": attempt.get(field) for field in
                             (*MEASURES, "inner_below_10ms", "attempt_id")})
            pairs.append(pair)
        coverage.extend(_coverage(phase, originals, agreement))
        attempts.extend(phase_attempts)
        summaries.append({
            "phase": phase, "status": manifest["status"], "reason": manifest.get("reason"),
            "scheduled_cases": len(originals), "scheduled_executions": len(rows),
            "attempted_executions": sum(bool(r.get("active_attempt_id")) for r in rows),
            "original_executions": sum(r["execution_id"] == "original" for r in rows),
            "repeat_executions": sum(r["execution_id"] != "original" for r in rows),
            "attempts": sum(bool(r["attempt_id"]) for r in phase_attempts),
            "replacements": sum(bool(r["supersedes"]) for r in phase_attempts),
            "invalidated": sum(r["attempt_status"] == "invalidated" for r in phase_attempts),
            "verified_active": sum(r["active"] and r["attempt_status"] == "complete"
                                   and r["replay_status"] == "verified" for r in phase_attempts),
            "disagreements": sum(any(value != values[0] for value in values[1:])
                                 for values in all_decisions.values()),
            **{name: sum(r[name] for r in phase_attempts) for name in
               ("charged_seconds", "charged_decisions", "charged_prefix_terms")},
        })
        for route in ROUTES:
            subset = [r for r in phase_attempts if r["route"] == route]
            statuses = Counter(r["attempt_status"] for r in subset)
            for status, count in sorted(statuses.items()):
                routes.append({"phase": phase, "route": route, "status": status, "count": count})
            valid_rows = [r for r in subset if r["active"] and r["replay_status"] == "verified"
                          and r["attempt_status"] == "complete"]
            for name in MEASURES:
                values = [r[name] for r in valid_rows if r.get(name) is not None]
                if values:
                    route_metrics.append({"phase": phase, "route": route, "metric": name, **_timing_range(values)})
    return {"coverage": coverage, "attempts": attempts, "phases": summaries, "pairs": pairs, "proofs": proofs,
            "routes": routes, "route_metrics": route_metrics,
            "paired_summary": _paired_summary([row for row in pairs if row["phase"] == "main"], attempts),
            "witnesses": sorted(witnesses, key=lambda row: (row["witness_k"], row["case_id"], row["route"])),
            "shape_failures": shape_failures}
