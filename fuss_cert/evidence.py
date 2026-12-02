"""Bind and independently replay retained certificate evidence without running a solver."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from .artifacts import require_distinct_paths, write_json, write_text
from .case import Case, order_bracket_error
from .certify import PROVED_STATUSES
from .confirmation import load_protocol
from .law import Budget, ResourceLimit
from .ledger import read_events
from .protocol import canonical
from .runner import MAX_TOTAL_PREFIX_TERMS, _attempts, _request_summaries, _validate_response
from .shape import verify_shape
from .sturm import verify_chart
from .verify import verify_certificate


VERIFICATION = "verification.json"
HASH_MANIFEST = "evidence.sha256"
RESERVE_SECONDS = 40 * 60
PHASE_DIRS = {"calibration": "calibration", "main": "locked", "stress": "stress"}
PHASE_GATES = {"calibration": 3, "main": 5, "stress": 6}
SUCCESSFUL_GATES = {"passed", "complete"}
_BAD_RECORD = (ArithmeticError, KeyError, OSError, TypeError, ValueError)


class Evidence:
    def __init__(self, results, events):
        self.results = results
        self.events = events
        self.gates = {row["gate"]: row for row in events if row["event"] == "gate"}
        self.files = {}
        self.errors = []

    def path(self, declared):
        """Locate a project-relative reference even when the evidence tree was copied."""
        path = Path(declared)
        for directory in ("results", "inputs", "docs", "fuss_cert"):
            if directory in path.parts:
                index = len(path.parts) - 1 - path.parts[::-1].index(directory)
                root = self.results if directory == "results" else self.results.parent / directory
                located = root.joinpath(*path.parts[index + 1:])
                if directory == "results" or located.exists() or not path.is_file():
                    return located
                return path
        if path.is_absolute() or path.is_file():
            return path
        return self.results.parent / path.name

    def checked(self, reference):
        """Validate one independently supplied expected digest and return the checked bytes."""
        declared, expected = reference["path"], reference["sha256"]
        path = self.path(declared)
        key = str(path.resolve())
        row = {"path": declared, "sha256_expected": expected, "sha256_observed": None,
               "status": "invalid", "reason": None}
        previous = self.files.get(key)
        try:
            if previous and previous["sha256_expected"] != expected:
                raise ValueError(f"conflicting expected digests for {declared}")
            data = path.read_bytes()
            row["sha256_observed"] = sha256(data).hexdigest()
            if row["sha256_observed"] != expected:
                raise ValueError(f"evidence digest differs for {declared}")
            row["status"] = "verified"
            return data
        except (OSError, ValueError) as error:
            row["reason"] = str(error)
            raise
        finally:
            self.files[key] = row

    def optional_json(self, path):
        return json.loads(path.read_bytes()) if path.is_file() else None


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _identity(phase, row):
    return {"case": row["case"], "execution_id": row["execution_id"],
            "phase": phase, "route": row["route"]}


def _key(row):
    return row["case_id"], row["route"], row["execution_id"]


def _guarded(evidence, label, action):
    try:
        return action()
    except _BAD_RECORD as error:
        evidence.errors.append({"scope": label, "reason": str(error)})
        return None


def _pilot_plan(evidence, calibration):
    path = evidence.results / "calibration" / "pilot-plan.json"
    if calibration:
        data = evidence.checked({"path": str(path), "sha256": calibration["pilot_plan_sha256"]})
        evidence.checked({"path": str(path.with_name("calibration.csv")), "sha256": calibration["csv_sha256"]})
        plan = json.loads(data)
        _check(plan["config_sha256"] == calibration["config_sha256"], "pilot configuration differs")
        _check(plan["schedule"] ==
               [{key: row.get(key) for key in plan["schedule"][0]} for row in calibration["rows"]],
               "calibration rows differ from the ordered pilot plan")
    else:
        plan = evidence.optional_json(path)
    if not plan:
        return []
    _check(plan["schema_version"] == 1, "unsupported pilot schedule")
    rows = [dict(row, execution_id="original", kind="probability", analytic_control=None,
                 decisions=2, group=None) for row in plan["schedule"]]
    return rows


def _check_frozen_files(evidence, protocol):
    for ref in (*protocol["runtime_files"].values(), *protocol["calibration"]["files"].values(),
                protocol["config_file"], protocol["environment"]["file"], protocol["inputs"]["provenance"],
                protocol["requirements"], protocol["analysis"]["plan"], *protocol["inputs"]["files"].values()):
        _guarded(evidence, ref["path"], lambda: evidence.checked(ref))
    for ref in protocol["gate2"].values():
        _guarded(evidence, ref["path"], lambda: evidence.checked(ref))
        if archived := ref.get("controls_config"):
            _guarded(evidence, archived["path"], lambda: evidence.checked(archived))


def _protocol(evidence, protocol_path, *, check_files):
    receipt = evidence.gates.get(4, {})
    registered = receipt.get("protocol")
    if protocol_path is None:
        protocol_path = evidence.path(registered["path"]) if registered else None
    if protocol_path is None:
        return None, None
    record, digest = load_protocol(protocol_path)
    _check(receipt.get("status") in SUCCESSFUL_GATES and registered and digest == registered["sha256"],
           "protocol bytes differ from the passing Gate 4 ledger receipt")
    _check(evidence.path(record["ledger"]).resolve() == (evidence.results / "ledger.jsonl").resolve(),
           "protocol identifies a different results ledger")
    if check_files:
        evidence.checked({"path": str(protocol_path.resolve()), "sha256": digest})
        _check_frozen_files(evidence, record)
    return record, digest


def _phase_manifest(evidence, phase):
    for event in reversed(evidence.events):
        if event["event"] == "confirmation_start" and event.get("phase") == phase:
            return evidence.path(event["out"]) / "manifest.json"
    return evidence.results / PHASE_DIRS[phase] / "manifest.json"


def _bind_phase(evidence, phase, schedule, attempts, digest, config_digest, code_digest, manifest):
    expected = {_key(row): row for row in schedule}
    _check(len(expected) == len(schedule), f"{phase} schedule contains duplicate work")
    histories = defaultdict(list)
    prior_by_key = {}
    seen_invalidated = set()
    for start in evidence.events:
        if start["event"] == "tuple_invalidation":
            seen_invalidated.update(item["attempt_id"] for item in start.get("affected", [start]))
        if start["event"] != "tuple_start" or start.get("phase") != phase:
            continue
        identity = start["work_key"]
        identifier = start["attempt_id"]
        key = canonical(Case(**identity["case"])), identity["route"], identity["execution_id"]
        row = expected.get(key)
        attempt = attempts.get(identifier)
        history = {"attempt_id": identifier, "reservation": start,
                   "outcome": attempt.outcome if attempt else None,
                   "invalidation": attempt.invalidation if attempt else None}
        if (row is None or identity != _identity(phase, row) or start.get("protocol_sha256") != digest
                or (config_digest is not None and start.get("config_sha256") != config_digest)
                or start.get("tuple_ceiling_seconds") != row["tuple_ceiling_seconds"]):
            evidence.errors.append({"scope": identifier, "reason": f"attempt differs from its {phase} schedule"})
            if row is None:
                continue
            history["binding_error"] = True
        previous = prior_by_key.get(key)
        supersedes, resumes, repair_id = None, None, None
        problem = None
        if previous is not None:
            previous_id = previous["attempt_id"]
            previous_outcome = previous["outcome"] or {}
            authorized = previous["invalidation"] if previous_id in seen_invalidated else None
            if authorized:
                supersedes, repair_id = previous_id, authorized["repair_id"]
                if start.get("code_sha256") != authorized["replacement_code_sha256"]:
                    problem = "replacement code differs from the authorized invalidation"
            if previous_outcome.get("status") == "interrupted":
                resumes = previous_id
                if not authorized and start.get("code_sha256") != previous["reservation"].get("code_sha256"):
                    problem = "resume changed the measured code without an authorized invalidation"
            elif not authorized:
                problem = "the previous exact work attempt is neither interrupted nor invalidated"
        if (start.get("supersedes"), start.get("resumes"), start.get("repair_id")) != (supersedes, resumes, repair_id):
            problem = "replacement or resume does not identify the previous exact work attempt and repair"
        invalidation = history["invalidation"]
        if invalidation and (invalidation.get("phase") != phase
                             or invalidation.get("previous_code_sha256", start.get("code_sha256"))
                             != start.get("code_sha256")):
            problem = "invalidation does not bind to its historical phase and code"
        if problem:
            evidence.errors.append({"scope": identifier, "reason": problem})
            history["binding_error"] = True
        histories[key].append(history)
        if (history["outcome"] or {}).get("status") != "budget_limit":
            prior_by_key[key] = history
    gate = evidence.gates.get(PHASE_GATES[phase], {})
    rows = []
    for key, entry in expected.items():
        history = histories[key]
        active = history[-1] if history else {}
        outcome = active.get("outcome")
        status = "missing"
        if active:
            status = "running" if outcome is None else outcome["status"]
            if (code_digest is not None and not active["invalidation"]
                    and active["reservation"].get("code_sha256") != code_digest):
                evidence.errors.append({"scope": active["attempt_id"],
                                        "reason": "active attempt code differs from the applicable phase digest"})
                active["binding_error"] = True
            if active.get("binding_error"):
                status = "invalid"
            elif active["invalidation"]:
                status = "invalidated"
        rows.append(dict(entry, attempts=history, active_attempt_id=active.get("attempt_id"), status=status,
                         reason=(outcome or {}).get("reason")))
    status = gate.get("phase_status", gate.get("status", "pending"))
    reason = gate.get("reason")
    if manifest is not None:
        checks = (
            manifest["schema_version"] == 1 and manifest["phase"] == phase
            and manifest["protocol_sha256"] == digest
            and len(rows) == len(manifest["executions"])
        )
        _check(checks, f"{phase} manifest differs from the frozen schedule")
        for actual, retained in zip(rows, manifest["executions"], strict=True):
            fields = {*expected[_key(actual)], "attempts", "active_attempt_id"}
            declared = {k: v for k, v in actual.items() if k in fields}
            _check(declared == {k: retained[k] for k in fields},
                   f"{phase} manifest work or attempt history differs for {actual['case_id']}")
            if actual["status"] == "missing" and retained["status"] == "budget_limit":
                actual.update(status="budget_limit", reason=retained.get("reason"))
        status = manifest["status"]
        reason = manifest.get("reason")
    return {"status": status, "reason": reason, "executions": rows}


def study_inputs(evidence, protocol_path=None, *, check_files=False):
    """Join the expected schedule to append-only attempts, including unattempted rows."""
    protocol, digest = _guarded(evidence, "frozen protocol",
                                lambda: _protocol(evidence, protocol_path, check_files=check_files)) or (None, None)
    all_attempts = {attempt.attempt_id: attempt for attempt in _attempts(evidence.events)}
    calibration_path = evidence.results / "calibration" / "calibration.json"
    calibration = _guarded(evidence, "calibration summary", lambda: evidence.optional_json(calibration_path))
    pilot = _guarded(evidence, "pilot plan", lambda: _pilot_plan(evidence, calibration)) or []
    phases = {}
    if pilot:
        result = _guarded(evidence, "calibration phase", lambda: _bind_phase(
            evidence, "calibration", pilot, all_attempts, None,
            (protocol or calibration or {}).get("config_sha256"),
            (protocol or calibration or {}).get("measured_code_sha256", (calibration or {}).get("code_sha256")),
            None))
        if result is not None:
            phases["calibration"] = result
    if protocol:
        for phase in ("main", "stress"):
            manifest = _guarded(evidence, f"{phase} manifest",
                                lambda: evidence.optional_json(_phase_manifest(evidence, phase)))
            args = (evidence, phase, protocol["schedules"][phase], all_attempts, digest,
                    protocol["config_sha256"], protocol["measured_code_sha256"])
            result = _guarded(evidence, f"{phase} phase", lambda: _bind_phase(*args, manifest))
            if result is None:
                result = _bind_phase(*args, None)
            phases[phase] = result
        if check_files:
            for identifier, references in protocol["calibration"]["attempt_evidence"].items():
                attempt = all_attempts.get(identifier)
                if not attempt or attempt.invalidation or attempt.outcome.get("evidence") != references:
                    evidence.errors.append({"scope": identifier, "reason": "frozen calibration evidence differs"})
    return protocol, digest, calibration, phases, all_attempts


def replay_attempt(evidence, attempt, deadline, remaining_terms):
    start, outcome = attempt.reservation, attempt.outcome
    result = {"status": "retained", "reason": outcome.get("reason"), "requests": [],
              "decision": None, "witness": None, "prefix_terms": 0}
    budget = None
    try:
        references = outcome.get("evidence", [])
        if not references:
            _check(outcome["status"] != "complete", "complete attempt has no certificate evidence")
            return result
        case = Case(**start["work_key"]["case"])
        binding = dict(start["work_key"], attempt_id=attempt.attempt_id, **{
            name: start[name] for name in ("config_sha256", "protocol_sha256", "code_sha256")
        })
        _check(references[0]["kind"] == "tuple" and
               evidence.path(references[0]["path"]) == evidence.path(start["pending_certificate"]),
               "tuple file differs from its reserved path")
        bundle = json.loads(evidence.checked(references[0]))
        _validate_response(bundle, case, binding, start["reserved_prefix_terms"])
        requests = bundle["requests"]
        _check(len(references) == len(requests) + 1, "standalone decision evidence count differs")
        _check(bundle["status"] == outcome["status"] and bundle.get("shifts") == outcome.get("shifts")
               and bundle["usage"]["decisions"] == outcome["decisions"]
               and bundle["usage"]["prefix_terms"] == outcome["prefix_terms"]
               and _request_summaries(bundle) == outcome["requests"],
               "tuple evidence differs from the ledger outcome")
        for request, ref in zip(requests, references[1:], strict=True):
            shift = request["shift"]
            expected = Path(start["pending_certificate"])
            expected = expected.with_stem(f"{expected.stem}-b{shift}")
            _check(ref["kind"] == case.kind and ref["shift"] == shift and
                   evidence.path(ref["path"]) == evidence.path(expected),
                   "standalone file differs from its reserved shift and path")
            _check(json.loads(evidence.checked(ref)) == request["certificate"],
                   "standalone certificate differs from its tuple copy")

        limits = {name: value for name, value in start.get("arithmetic_limits", {}).items()
                  if name != "max_total_prefix_terms"}
        budget = Budget(deadline, max_total_prefix_terms=remaining_terms, **limits)
        route = binding["route"]
        for request in requests:
            cert, original = request["certificate"], request["verification"]
            supported = PROVED_STATUSES | {"certified_false_shape"} if case.kind == "shape_only" else PROVED_STATUSES
            if not original["verified"] and cert["status"] not in supported:
                continue
            exact = (*case.coordinates(), request["shift"])
            budget.check_time()
            if case.kind == "shape_only":
                replay = verify_shape(cert, exact, route, attempt.attempt_id, budget)
                actual, verified = replay["status"], replay["verified"]
                counterexample = False
            else:
                replay = verify_certificate(cert, exact, budget=budget, expected_route=route,
                                            expected_attempt=attempt.attempt_id)
                actual, verified = replay.status, replay.verified
                counterexample = replay.counterexample
            coefficients = cert.get("polynomial", {}).get("coefficients")
            constant = int(coefficients[0], 16) if coefficients else None
            result["requests"].append({"shift": request["shift"], "status": actual,
                                       "proof": cert["proof"], "verified": verified,
                                       "constant_sign": None if constant is None else (constant > 0) - (constant < 0)})
            if not verified:
                reason = replay["reason"] if case.kind == "shape_only" else replay.reason
                if actual != "invalid":
                    raise ResourceLimit(actual, reason)
                raise ValueError(reason)
            _check(actual == cert["status"] and (not original["verified"] or actual == original["status"]),
                   "certificate claim differs from independent replay")
            if counterexample:
                operands = cert["witness"]
                result["witness"] = {"witness_k": int(operands["k"], 16), "shift": request["shift"],
                                     "path": str(Path(start["pending_certificate"]).with_stem(
                                         f"{Path(start['pending_certificate']).stem}-b{request['shift']}")),
                                     "method": replay.witness_replay}
        if outcome["status"] == "complete":
            shifts = bundle["shifts"]
            labels = [request["status"] for request in result["requests"]]
            _check(len(labels) == 2, "complete attempt does not have two replayed decisions")
            if case.kind == "probability":
                _check(not order_bracket_error(requests) and labels == [outcome["adjacent_status"],
                       outcome["candidate_status"]] and outcome["counterexample"] == bool(result["witness"]),
                       "probability verdict differs from its adjacent tail bracket")
                decision = {"shifts": shifts, "truth": not bool(result["witness"])}
            else:
                _check(not outcome["counterexample"] and outcome.get("adjacent_status") is None
                       and outcome.get("candidate_status") is None, "shape-only result carries a probability verdict")
                decision = {"shifts": shifts, "shape": labels}
            result.update(status="verified", reason=None, decision=decision)
    except ResourceLimit as error:
        result.update(status="unreplayed", reason=error.reason, witness=None)
    except _BAD_RECORD as error:
        result.update(status="invalid", reason=str(error), witness=None)
    finally:
        if budget is not None:
            result["prefix_terms"] = budget.prefix_terms
    return result


def _latest_stage(evidence, stage):
    return next((row for row in reversed(evidence.events)
                 if row["event"] == "stage_outcome" and row.get("stage") == stage), {})


def stage_file(evidence, stage, fallback):
    outcome = _latest_stage(evidence, stage)
    files = outcome.get("evidence", [])
    return evidence.path(files[0]) if files else evidence.results / fallback


def _check_source_and_smoke(evidence, protocol, budget):
    from dataclasses import asdict
    from fractions import Fraction

    from .controls import EQUALITY_CASE, PREFIX_CASE, PRIMARY, RARE_CASE, REFERENCE, theorem_cases

    bindings = (protocol or {}).get("gate2", {})
    source_path = stage_file(evidence, "source-check", "source/comparison.json")
    smoke_path = stage_file(evidence, "smoke", "smoke/controls.json")

    def read_stage(name, path):
        if ref := bindings.get(name):
            _check(evidence.path(ref["path"]).resolve() == path.resolve(),
                   f"{name} evidence differs from the frozen stage path")
            return json.loads(evidence.checked(ref))
        return evidence.optional_json(path)

    def verify_source():
        stored = read_stage("source-check", source_path)
        if stored is None:
            _check(not gate2_passed, "passing Gate 2 lacks its source comparison")
            return None
        errors_before = len(evidence.errors)
        for filename, row in stored["files"].items():
            for kind in ("archived", "reproduced"):
                reference = {"path": row[f"{kind}_path"], "sha256": row[f"{kind}_sha256"]}
                _guarded(evidence, f"{kind} source {filename}", lambda: evidence.checked(reference))
        if len(evidence.errors) != errors_before:
            return {"status": "invalid", "reason": evidence.errors[errors_before]["reason"]}
        if not stored["exact_match"] or not all(row["exact_match"] for row in stored["files"].values()):
            reason = "a source comparison reported an exact discrepancy"
            evidence.errors.append({"scope": "source comparison", "reason": reason})
            return {"status": "invalid", "reason": reason}
        return {"status": "verified", "files": len(stored["files"])}

    def verify_smoke():
        stored = read_stage("smoke", smoke_path)
        if stored is None:
            _check(not gate2_passed, "passing Gate 2 lacks its smoke evidence")
            return None
        config_ref = bindings.get("smoke", {}).get("controls_config")
        if config_ref is None:
            config_path = smoke_path.with_name("controls-config.json")
            if not config_path.exists():
                config_path = evidence.results.parent / "config.json"
            config_ref = {"path": str(config_path.resolve()), "sha256": stored["config_sha256"]}
        config = json.loads(evidence.checked(config_ref))
        checks = stored["checks"]
        expected = theorem_cases(config)
        observed = checks["source_theorems"]["cases"]
        _check(stored["verified"] and len(observed) == len(expected), "smoke controls did not pass")
        pairs = []
        for (d, s, gap, load, shift), item in zip(expected, observed, strict=True):
            for name, b in (("b_tail", shift), ("b_tail_minus_one", shift - 1)):
                pairs.append((item[name], (d, s, s + gap, load / d, b), PRIMARY))
        equality = checks["equality"]
        d, s, t, p, b = EQUALITY_CASE
        pairs.extend((
            (equality["reference_at_equality"], EQUALITY_CASE, REFERENCE),
            (equality["above_equality"], (d, s, t, p + Fraction(1, 10**12), b), PRIMARY),
            (checks["remote_tail"]["all_threshold_decision"], RARE_CASE, PRIMARY),
            (checks["forced_prefix"]["binary"], PREFIX_CASE, PRIMARY),
            (checks["forced_prefix"]["equality"], EQUALITY_CASE, PRIMARY),
        ))
        for item, case, route in pairs:
            verification = verify_certificate(item["certificate"], case, budget=budget, expected_route=route)
            if not verification.verified and verification.status != "invalid":
                raise ResourceLimit(verification.status, verification.reason)
            _check(verification.verified and asdict(verification) == item["independent_replay"]
                   and verification.status == item["expected"]["status"], "smoke certificate replay disagrees")
        charts = checks["root_charts"]["cases"]
        for item in charts:
            _check(verify_chart(tuple(item["coefficients"]), item["chart"], budget=budget),
                   "smoke root chart replay disagrees")
        return {"status": "verified", "probability_certificates": len(pairs), "root_charts": len(charts)}

    gate2_passed = evidence.gates.get(2, {}).get("status") in SUCCESSFUL_GATES
    source = _guarded(evidence, "source comparison", verify_source)
    try:
        smoke = _guarded(evidence, "smoke evidence", verify_smoke)
    except ResourceLimit as error:
        smoke = {"status": "unreplayed", "reason": error.reason}
    return {"source": source, "smoke": smoke}


def snapshot_digest(events):
    bound = [row for row in events if row["event"].startswith("tuple_")
             or row["event"] == "confirmation_start"
             or (row["event"] == "gate" and row["gate"] < 7)
             or (row["event"] == "stage_outcome" and row.get("stage") in {"source-check", "smoke"})]
    return sha256(json.dumps(bound, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify_all(results: Path, *, deadline=None):
    """Persist replay receipts and expected hashes under the reporting reserve."""
    deadline = monotonic() + RESERVE_SECONDS if deadline is None else deadline
    ledger = results / "ledger.jsonl"
    output = results / VERIFICATION
    manifest_path = results / HASH_MANIFEST
    require_distinct_paths(output, ledger)
    require_distinct_paths(manifest_path, ledger)
    events = read_events(ledger)
    evidence = Evidence(results, events)
    protocol, digest, calibration, phases, attempts = study_inputs(evidence, check_files=True)
    by_attempt = {
        item["attempt_id"]: (phase, row, item)
        for phase, manifest in phases.items() for row in manifest["executions"] for item in row["attempts"]
    }
    remaining = max(0, MAX_TOTAL_PREFIX_TERMS - sum(row["prefix_terms"] for row in events))
    budget = Budget(deadline, max_total_prefix_terms=remaining)
    controls = _check_source_and_smoke(evidence, protocol, budget)
    prefix_terms = budget.prefix_terms
    replayed = {}
    for identifier, attempt in attempts.items():
        item = replay_attempt(evidence, attempt, deadline, remaining - prefix_terms)
        prefix_terms += item["prefix_terms"]
        binding = by_attempt.get(identifier)
        phase = attempt.reservation.get("phase")
        if binding:
            phase, row, history = binding
            if history.get("binding_error"):
                item.update(status="invalid", reason="attempt differs from its declared schedule")
            item.update(case_id=row["case_id"], execution_id=row["execution_id"], route=row["route"],
                        active=identifier == row["active_attempt_id"] and not attempt.invalidation)
        else:
            item["active"] = False
            if phase in PHASE_DIRS:
                item.update(status="invalid", reason="attempt has no bound schedule row")
        item["phase"] = phase
        item["historical_status"] = attempt.status
        item["invalidated"] = bool(attempt.invalidation)
        replayed[identifier] = item

    for identifier, (phase, row, item) in by_attempt.items():
        if identifier not in attempts:
            replayed[identifier] = {"status": "unreplayed", "reason": "no finalized attempt outcome",
                                    "active": True, "phase": phase, "case_id": row["case_id"],
                                    "execution_id": row["execution_id"], "route": row["route"]}

    failures = [identifier for identifier, item in replayed.items()
                if item["status"] == "invalid" and not item.get("invalidated")]
    unverified = [identifier for identifier, item in replayed.items() if item["status"] == "unreplayed"]
    if (controls.get("smoke") or {}).get("status") == "unreplayed":
        unverified.append("smoke")
    contradictions = {}
    decisions = defaultdict(list)
    for identifier, item in replayed.items():
        if item.get("active") and item["status"] == "verified":
            decisions[item["phase"], item["case_id"]].append((identifier, item["decision"]))
    for (phase, case_id), observed in decisions.items():
        if any(value != observed[0][1] for _, value in observed[1:]):
            contradictions[f"{phase} | {case_id}"] = [identifier for identifier, _ in observed]
    if failures or evidence.errors or contradictions:
        status = "invalid"
    elif unverified or (not attempts and not controls["smoke"]):
        status = "inconclusive"
    else:
        status = "passed"
    files = [evidence.files[key] for key in sorted(evidence.files)]
    def portable(declared):
        path = evidence.path(declared).resolve()
        return str(path.relative_to(results.resolve().parent)) if path.is_relative_to(results.resolve().parent) else str(path)

    manifest_text = "".join(f"{row['sha256_expected']}  {portable(row['path'])}\n"
                            for row in files)
    write_text(manifest_path, manifest_text, durable=True)
    record = {
        "schema_version": 1, "status": status, "protocol_sha256": digest,
        "ledger_evidence_sha256": snapshot_digest(events),
        "hash_manifest_sha256": sha256(manifest_text.encode()).hexdigest(),
        "decisions": 0, "prefix_terms": prefix_terms, "reserve_seconds": RESERVE_SECONDS,
        "attempts": replayed, "invalid_attempts": failures, "unreplayed": unverified,
        "contradictions": contradictions, "files": files, "binding_errors": evidence.errors,
        "controls": controls,
    }
    write_json(output, record, durable=True)
    return record
