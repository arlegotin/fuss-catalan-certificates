"""Freeze checked calibration and execute its predeclared confirmation schedules."""

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import monotonic

from .artifacts import require_distinct_paths, write_json
from .case import Case, order_bracket_error
from .ledger import append_event, read_events, reconcile_reservations
from .protocol import (
    CALIBRATION_CSV, CALIBRATION_EVIDENCE, CALIBRATION_PLAN, _pilot_plan, _row,
    budget_headroom, calibration_summary, canonical, cases, require_gate2, route_order,
    scheduled_decisions, select_repeats, select_tier, stress_groups, tuple_limits,
)
from .runner import (
    MEASURED_FILES, _attempts, _check_evidence, _worker_lock, invalidate_attempts,
    measured_code_sha256, run_tuple,
)


MANIFEST = "manifest.json"
PHASE_GATES = {"main": 5, "stress": 6}
STRESS_REQUESTS_PER_ROUTE = 24
_ROOT = Path(__file__).resolve().parents[1]
_RUNTIME_FILES = sorted(f"fuss_cert/{name}" for name in (
    *MEASURED_FILES, "confirmation.py", "runner.py", "protocol.py", "ledger.py", "worker.py",
))
_TRUE = {"certified_true_shape", "certified_true_prefix"}
_SHAPE = {"certified_true_shape", "certified_false_shape"}
_RETRY = {"missing", "running", "budget_limit", "interrupted", "invalidated"}
_UNRESOLVED = {"unresolved_time", "unresolved_size", "unresolved_memory"}


def expanded_schedules(config: dict, tier: str) -> dict[str, list[dict]]:
    """Expand originals, the three repeat rounds, and the separately labeled stress cases."""
    grid = cases(config, tier)
    selected = set(select_repeats(grid))
    groups = {case: group for group, members in stress_groups(config).items() for case in members}

    def entries(phase, indexed, execution):
        for index, case in indexed:
            ceilings = config["limits"]
            key = "stress_tuple_route_seconds" if phase == "stress" else "main_tuple_route_seconds"
            for route in route_order(config["routes"], index):
                yield {
                    "case_id": canonical(case), "case_index": index, "case": case.to_record(),
                    "route": route, "execution_id": execution, "kind": case.kind,
                    "decisions": 2, "tuple_ceiling_seconds": ceilings[key],
                    "group": groups[case] if phase == "stress" else None,
                    "analytic_control": phase == "main" and case.d == 3 and case.s <= 5,
                }

    main = list(entries("main", enumerate(grid), "original"))
    repeating = [(index, case) for index, case in enumerate(grid) if case in selected]
    for number in range(1, config["timing"]["additional_repeats_per_route"] + 1):
        main.extend(entries("main", repeating, f"repeat-{number}"))
    stress = list(entries("stress", enumerate(cases(config, "stress")), "original"))
    counts = scheduled_decisions(config, tier)
    if (len(main) * 2 != counts["main"] + counts["repeats"] or len(stress) * 2 != counts["stress"]
            or any(sum(row["decisions"] for row in stress if row["route"] == route) > STRESS_REQUESTS_PER_ROUTE
                   for route in config["routes"])):
        raise ValueError("expanded schedule violates the locked decision allowances")
    return {"main": main, "stress": stress}


def _reference(path: Path) -> dict:
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}


def _read_reference(record: dict) -> bytes:
    data = Path(record["path"]).read_bytes()
    if sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"frozen evidence digest differs for {record['path']}")
    return data


def _git(*arguments: str) -> str:
    try:
        return subprocess.check_output(
            ("git", *arguments), cwd=_ROOT, text=True, timeout=5, stderr=subprocess.STDOUT,
        ).strip()
    except subprocess.SubprocessError as error:
        raise ValueError(f"unable to establish Git binding ({arguments[0]})") from error


def _runtime() -> dict:
    return {"python": sys.version, "machine": platform.machine(), "platform": sys.platform,
            "macos_version": platform.mac_ver()[0],
            "dependencies": {project: version(project) for project in ("sympy", "mpmath")}}


def _gate(events, number):
    return next((entry for entry in reversed(events) if entry["event"] == "gate"
                 and entry["gate"] == number), None)


def _require_passed_gate(events, number):
    entry = _gate(events, number)
    if entry is None or entry["status"] != "passed":
        raise ValueError(f"Gate {number} lacks a passing ledger decision")


def _calibration_binding(config, config_hash, code_hash, gate2, calibration, events):
    files = {name: _reference(calibration / name)
             for name in (CALIBRATION_EVIDENCE, CALIBRATION_PLAN, CALIBRATION_CSV)}
    record = json.loads(_read_reference(files[CALIBRATION_EVIDENCE]))
    if (record.get("schema_version") != 1 or record.get("config_sha256") != config_hash
            or record.get("code_sha256") != code_hash or record.get("gate2") != gate2
            or record.get("stop_reason") is not None):
        raise ValueError("calibration does not bind to the active config, worker and Gate 2")
    plan = _pilot_plan(config)
    expected_plan = {"schema_version": 1, "config_sha256": config_hash, "schedule": plan,
                     "protected_scheduled_decisions": scheduled_decisions(config, "full")["total"]}
    if (json.loads(_read_reference(files[CALIBRATION_PLAN])) != expected_plan
            or record["pilot_plan_sha256"] != files[CALIBRATION_PLAN]["sha256"]
            or record["csv_sha256"] != files[CALIBRATION_CSV]["sha256"]):
        raise ValueError("calibration plan or CSV differs from its expected digest or schedule")
    attempts = {item.attempt_id: item for item in _attempts(events)}
    rows = record["rows"]
    if len(rows) != len(plan) or len({row.get("attempt_id") for row in rows}) != len(rows):
        raise ValueError("calibration has missing or repeated attempts")
    for entry, row in zip(plan, rows):
        item = attempts.get(row["attempt_id"])
        key = {"phase": "calibration", "route": entry["route"], "case": entry["case"],
               "execution_id": "original"}
        if (item is None or item.invalidation or item.reservation.get("work_key") != key
                or item.reservation.get("config_sha256") != config_hash
                or item.reservation.get("code_sha256") != code_hash
                or item.reservation.get("protocol_sha256") is not None
                or item.reservation.get("tuple_ceiling_seconds") != entry["tuple_ceiling_seconds"]):
            raise ValueError(f"calibration attempt {row['attempt_id']} is missing, invalidated, or differently bound")
        _check_evidence(item.outcome)
        if _row(entry, item) != row:
            raise ValueError(f"calibration measurements differ from ledger attempt {item.attempt_id}")
    summary = calibration_summary(config, rows)
    selection = record["selection"]
    if (any(record.get(key) != value for key, value in summary.items())
            or any(pair["status"] != "agree" for pair in summary["agreement"])
            or selection != select_tier(config, summary, selection["headroom"])
            or selection["status"] != "eligible"):
        raise ValueError("Gate 3/4 requires independently agreeing calibration evidence and an eligible tier")
    return {"files": files, "attempt_ids": [row["attempt_id"] for row in rows],
            "attempt_evidence": {row["attempt_id"]: row["evidence"] for row in rows},
            "selection": selection}, summary


def _input_binding(ledger):
    provenance = _reference(ledger.parent / "provenance.json")
    metadata = json.loads(_read_reference(provenance))
    paths = {}
    for kind in ("attachments", "members"):
        for record in metadata[kind].values():
            for field in ("path", "original") if kind == "attachments" else ("path",):
                path = Path(record[field])
                reference = {"path": str(path), "sha256": record["sha256"]}
                _read_reference(reference)
                paths[str(path)] = reference
    return {"provenance": provenance, "files": paths}


@contextmanager
def _phase_lock(ledger):
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with (ledger.parent / ".confirmation.lock").open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("another freeze or confirmation scheduler holds the results lock") from error
        yield


def _publish_lock(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fchmod(file.fileno(), 0o444)
            os.fsync(file.fileno())
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _register_freeze(ledger, protocol, started):
    append_event(ledger, event="gate", gate=4, phase="mechanism", status="passed",
                 elapsed_seconds=monotonic() - started, protocol=protocol, evidence=[protocol["path"]],
                 reason="Verified calibration, measured code and expanded confirmatory schedules frozen.")


def _seal_freeze(out, record, config_path, calibration, ledger, started):
    data = (json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    protocol = {"path": str(out), "sha256": sha256(data).hexdigest()}
    append_event(ledger, event="freeze_intent", phase="mechanism", status="pending", protocol=protocol,
                 config_path=str(config_path.resolve()), calibration_path=str(calibration.resolve()))
    _publish_lock(out, data)
    _register_freeze(ledger, protocol, started)


def _recover_freeze(out, config_path, calibration, ledger, events, started):
    intent = next((event for event in reversed(events) if event["event"] == "freeze_intent"
                   and Path(event["protocol"]["path"]).resolve() == out.resolve()), None)
    if (intent is None or intent["config_path"] != str(config_path.resolve())
            or intent["calibration_path"] != str(calibration.resolve())):
        raise FileExistsError(f"{out}: a conflicting frozen protocol already exists")
    expected = intent["protocol"]["sha256"]
    _read_reference({"path": str(out), "sha256": expected})
    record, digest = load_protocol(out)
    if digest != expected:
        raise ValueError("published protocol digest differs from its freeze intent")
    _require_passed_gate(events, 3)
    _gate2_unchanged(record, events)
    _verify_frozen_files(record, events)
    _register_freeze(ledger, intent["protocol"], started)
    return record


def freeze_protocol(config_path: Path, calibration: Path, out: Path, *, ledger: Path | None = None) -> dict:
    """Bind the committed protocol and independently checked pilot without rerunning it."""
    ledger = ledger if ledger is not None else calibration.parent / "ledger.jsonl"
    if out.is_symlink() or (out.exists() and not ledger.is_file()):
        raise FileExistsError(f"{out}: a frozen protocol already exists")
    require_distinct_paths(out, ledger)
    started = monotonic()
    try:
        return _freeze(config_path, calibration, out, ledger, started)
    except FileExistsError:
        raise
    except (OSError, KeyError, TypeError, ValueError) as error:
        if ledger.is_file():
            try:
                with _phase_lock(ledger):
                    prior = _gate(read_events(ledger), 4)
                    if prior is None or prior["status"] != "passed":
                        append_event(ledger, event="gate", gate=4, phase="mechanism", status="failed",
                                     elapsed_seconds=monotonic() - started, reason=str(error))
            except (OSError, ValueError):
                pass  # Preserve the original failure if the ledger is unavailable or locked.
        raise


def _freeze(config_path, calibration, out, ledger, started):
    with _phase_lock(ledger), _worker_lock(ledger):
        events = read_events(ledger)
        registered = any(event["event"] == "gate" and event["gate"] == 4 and event["status"] == "passed"
                         for event in events)
        if out.exists() or out.is_symlink():
            if registered or out.is_symlink():
                raise FileExistsError(f"{out}: a frozen protocol already exists")
            return _recover_freeze(out, config_path, calibration, ledger, events, started)
        if registered:
            raise ValueError("Gate 4 already froze a protocol for this ledger")
        events = reconcile_reservations(ledger)
        for gate in (2, 3):
            _require_passed_gate(events, gate)
        config_ref = _reference(config_path)
        config = json.loads(_read_reference(config_ref))
        code_hash = measured_code_sha256()
        gate2 = require_gate2(config, config_ref["sha256"], events)
        smoke = json.loads(_read_reference(gate2["smoke"]))
        if (not smoke["branches_reached"].get("prefix")
                or smoke["checks"].get("forced_prefix", {}).get("verified") is not True):
            raise ValueError("Gate 4 requires the verified forced prefix control")
        binding, summary = _calibration_binding(
            config, config_ref["sha256"], code_hash, gate2, calibration, events,
        )
        tier = binding["selection"]["tier"]
        current = select_tier(config, summary, budget_headroom(config, ledger))
        if not current["projections"][tier]["eligible"]:
            raise ValueError("the calibrated tier no longer fits the remaining launch and reporting reserves")
        spent = sum(event["elapsed_seconds"] for event in events
                    if event.get("phase") == "mechanism" or event.get("gate") == 4)
        if spent + monotonic() - started >= config["stages_seconds"]["mechanism"]:
            raise ValueError("Gate 4 mechanism and freeze stage allowance exhausted")

        environment = _reference(ledger.parent / "environment.json")
        observed = json.loads(_read_reference(environment))
        runtime = _runtime()
        if (not observed["target_timing_available"] or observed["python"]["version"] != runtime["python"]
                or observed["python"]["machine"] != runtime["machine"]
                or any(f"{name}=={number}" not in observed["python"]["freeze"]
                       for name, number in runtime["dependencies"].items())):
            raise ValueError("native target inspection differs from the active timing runtime")
        if _git("status", "--porcelain", "--untracked-files=all", "--", "fuss_cert",
                str(config_path.resolve()), "requirements.txt"):
            raise ValueError("commit the scheduler, runtime code and config before freezing")
        inputs = _input_binding(ledger)
        route_records = {
            "descartes_first": {"shortcut": "exact Descartes coefficient signs", "fallback": "exact root chart, then finite prefix"},
            "root_reference": {"shortcut": None, "fallback": "exact root chart, then finite prefix"},
        }
        record = {
            "schema_version": 1, "frozen_utc": datetime.now(timezone.utc).isoformat(),
            "tier": tier, "ledger": str(ledger), "config": config, "config_sha256": config_ref["sha256"],
            "config_file": config_ref, "measured_code_sha256": code_hash, "gate2": gate2,
            "calibration": binding, "freeze_headroom": current["headroom"], "inputs": inputs,
            "environment": {"file": environment, "observation": observed, "runtime": runtime,
                            "backend": "exact Python integers/rationals with SymPy rational root isolation"},
            "git": {"commit": _git("rev-parse", "HEAD"), "tree": _git("rev-parse", "HEAD^{tree}")},
            "runtime_files": {name: _reference(Path(name)) for name in _RUNTIME_FILES},
            "requirements": _reference(Path("requirements.txt")),
            "routes": {"shared": "fresh workers receive exact inputs; independently search adjacent shifts, "
                                  "produce decisions and verify both; no cross-route or cross-repeat reuse",
                       "definitions": route_records},
            "ceilings": {"limits": config["limits"], "stages_seconds": config["stages_seconds"],
                         "effective_rss_bytes": current["headroom"]["rss_limit_bytes"]},
            "analysis": {
                "plan": _reference(Path("docs/blueprint.md")),
                "sections": ["7.2", "7.3", "7.4", "7.5", "8.2", "9", "10.4"],
                "matching": "exact case ID and execution ID across routes; original only for scientific coverage",
                "timing": "cold total and inner/component measurements; pair only independently valid completions; "
                          "retain failure counts and flag inner durations below 10 ms",
                "repeats": "three additional rounds in original canonical case-index order; alternation uses the original index",
                "counterexample": "stop immediately after a verified finite reversal at a tail-admissible shift; "
                                  "retain the smallest observed threshold and reconstruct independently in diagnosis",
                "invalidation": "contradictions invalidate affected attempts pending diagnosis; retain all charges and evidence; "
                                "at most two repair cycles and one replacement per affected work key; shared measured code "
                                "changes invalidate dependent confirmation and require verified calibration and an active-matrix rerun",
                "interpretation": "report analytic controls separately; retain all unresolved and missing work, exact finite "
                                  "coverage only, and separate shape mechanism failures from order failures",
            },
            "scheduled_decisions": scheduled_decisions(config, tier),
            "schedules": expanded_schedules(config, tier),
        }
        _seal_freeze(out, record, config_path, calibration, ledger, started)
    return record


def load_protocol(path: Path) -> tuple[dict, str]:
    """Read the exact bytes that identify the locked experiment and validate its expansion."""
    data = path.read_bytes()
    record = json.loads(data)
    if record.get("schema_version") != 1 or record.get("tier") not in {"full", "reduced"}:
        raise ValueError("unsupported confirmation protocol")
    config, tier = record["config"], record["tier"]
    if (record["schedules"] != expanded_schedules(config, tier)
            or record["scheduled_decisions"] != scheduled_decisions(config, tier)):
        raise ValueError("frozen schedule differs from the exact declared expansion")
    return record, sha256(data).hexdigest()


def _verify_binding(record, path, digest, events):
    _require_passed_gate(events, 4)
    receipt = _gate(events, 4)["protocol"]
    if digest != receipt["sha256"] or path.resolve() != Path(receipt["path"]).resolve():
        raise ValueError("protocol differs from the lock registered at Gate 4")
    _verify_frozen_files(record, events)


def _verify_frozen_files(record, events):
    if measured_code_sha256() != record["measured_code_sha256"]:
        raise ValueError("measured code differs from calibration and freeze; dependent confirmation needs invalidation")
    if _runtime() != record["environment"]["runtime"]:
        raise ValueError("current timing runtime differs from the frozen environment")
    if _git("rev-parse", f"{record['git']['commit']}^{{tree}}") != record["git"]["tree"]:
        raise ValueError("frozen Git tree cannot be reproduced")
    if json.loads(_read_reference(record["config_file"])) != record["config"]:
        raise ValueError("current configuration differs from the frozen configuration")
    for ref in (*record["runtime_files"].values(), *record["calibration"]["files"].values(),
                record["environment"]["file"], record["inputs"]["provenance"], record["requirements"],
                record["analysis"]["plan"], *record["inputs"]["files"].values()):
        _read_reference(ref)
    attempts = {item.attempt_id: item for item in _attempts(events)}
    for identifier, evidence in record["calibration"]["attempt_evidence"].items():
        attempt = attempts.get(identifier)
        if attempt is None or attempt.invalidation or attempt.outcome.get("evidence") != evidence:
            raise ValueError(f"frozen calibration attempt {identifier} is missing, invalidated, or altered")
        _check_evidence(attempt.outcome)


def _key(entry):
    return entry["case_id"], entry["route"], entry["execution_id"]


def _checked_decision(entry, attempt):
    outcome = attempt.outcome
    if outcome.get("evidence"):
        _check_evidence(outcome)
    if attempt.status != "complete":
        if attempt.status not in _RETRY | _UNRESOLVED:
            raise ValueError(outcome.get("reason") or f"tuple worker reported {attempt.status}")
        return None, None
    references = [ref for ref in outcome.get("evidence", []) if ref["kind"] == "tuple"]
    if len(references) != 1 or outcome["decisions"] != 2:
        raise ValueError("complete attempt requires two charged decisions and a retained tuple bundle")
    bundle = json.loads(_read_reference(references[0]))
    start = attempt.reservation
    binding = dict(start["work_key"], attempt_id=attempt.attempt_id, **{
        name: start[name] for name in ("config_sha256", "protocol_sha256", "code_sha256")
    })
    requests = bundle["requests"]
    shifts = bundle["shifts"]
    if (bundle["binding"] != binding or bundle["case"] != entry["case"] or bundle["kind"] != entry["kind"]
            or bundle["status"] != "complete" or shifts != outcome["shifts"] or len(requests) != 2
            or [request["shift"] for request in requests] != shifts or len(outcome["requests"]) != 2):
        raise ValueError("tuple bundle differs from its reservation or outcome")
    labels = [request["verification"]["status"] for request in requests]
    for request, summary in zip(requests, outcome["requests"]):
        check = request["verification"]
        if (check["verified"] is not True or request["certificate"]["status"] != check["status"]
                or summary["status"] != check["status"] or summary["shift"] != request["shift"]
                or summary["verification"] != check):
            raise ValueError("tuple request lacks consistent independent verification")
    if entry["kind"] == "shape_only":
        if (shifts != entry["case"]["shifts"] or not set(labels) <= _SHAPE or outcome.get("counterexample")):
            raise ValueError("shape decision differs from the predeclared shifts or shape-only scope")
        return (tuple(shifts), tuple(labels)), None
    if (any(type(shift) is not int or shift < 0 for shift in shifts) or shifts[0] + 1 != shifts[1]
            or order_bracket_error(requests) or outcome["adjacent_status"] != labels[0]
            or outcome["candidate_status"] != labels[1]):
        raise ValueError("verified order decisions do not certify the adjacent tail bracket")

    finite = labels[1] == "certified_false_finite"
    candidate = requests[1]
    verification = candidate["verification"]
    if verification["counterexample"] is not finite or outcome["counterexample"] is not finite:
        raise ValueError("counterexample flag lacks a verified tail-admissible finite reversal")
    witness = None
    if finite:
        operands = candidate["certificate"]["witness"]
        k, left, right = (int(operands[field], 16) for field in ("k", "left", "right"))
        if k < 1 or left >= right or not verification["witness_replay"]:
            raise ValueError("finite reversal is missing independently replayed witness operands")
        witness = {"case_id": entry["case_id"], "route": entry["route"], "shift": shifts[1],
                   "attempt_id": attempt.attempt_id, "witness_k": k, "tuple_evidence": references[0],
                   "verification": verification["witness_replay"]}
    return (tuple(shifts), labels[1] in _TRUE), witness


class _Phase:
    def __init__(self, record, digest, phase, events):
        self.phase = phase
        self.digest = digest
        self.config_hash = record["config_sha256"]
        self.code_hash = record["measured_code_sha256"]
        self.entries = {_key(row): row for row in record["schedules"][phase]}
        self.attempts = defaultdict(list)
        self.decisions = {}
        self.witnesses = {}
        self.invalid = {}
        self.charged_by_route = {row["route"]: 0 for row in self.entries.values()}
        completed = {item.attempt_id: item for item in _attempts(events)}
        for event in events:
            if event["event"] == "tuple_start" and event.get("phase") == phase:
                identifier = event["attempt_id"]
                self.add(event, completed.get(identifier))

    def add(self, start, attempt):
        identity = start["work_key"]
        key = canonical(Case(**identity["case"])), identity["route"], identity["execution_id"]
        if (key not in self.entries or identity["case"] != self.entries[key]["case"]
                or identity["phase"] != self.phase or start.get("protocol_sha256") != self.digest
                or start.get("config_sha256") != self.config_hash or start.get("code_sha256") != self.code_hash):
            raise ValueError(f"{self.phase} ledger attempt differs from the frozen work identity")
        history = self.attempts[key]
        previous = history[-1][1] if history else None
        if previous is not None and previous.invalidation is None and previous.status not in _RETRY:
            raise ValueError(f"{self.phase} has multiple active attempts for the same locked work")
        history.append((start, attempt))
        self.charged_by_route[key[1]] += (attempt.outcome["decisions"] if attempt is not None
                                          else start["reserved_decisions"])
        if attempt is not None and attempt.invalidation is None:
            try:
                decision, witness = _checked_decision(self.entries[key], attempt)
            except (OSError, KeyError, TypeError, ValueError) as error:
                self.invalid[key] = str(error)
            else:
                if decision is not None:
                    self.decisions[key] = decision
                if witness:
                    self.witnesses[key] = witness

    def status(self, key):
        if key in self.invalid:
            return "invalid"
        if not self.attempts[key]:
            return "missing"
        _, latest = self.attempts[key][-1]
        if latest is None:
            return "running"
        return "invalidated" if latest.invalidation else latest.status

    def route_limit(self, key):
        return (self.phase == "stress"
                and self.charged_by_route[key[1]] + self.entries[key]["decisions"] > STRESS_REQUESTS_PER_ROUTE)

    def assess(self):
        decisions_by_case = defaultdict(dict)
        for key, decision in self.decisions.items():
            decisions_by_case[key[0]][key] = decision
        contradictions = {}
        for case_id, results in decisions_by_case.items():
            if len(set(results.values())) > 1:
                contradictions[case_id] = [self.attempts[key][-1][1].attempt_id for key in results]
        if contradictions:
            return "invalid", "independently verified decisions disagree", None, contradictions
        if self.invalid:
            key, reason = next(iter(self.invalid.items()))
            return "invalid", f"{key[0]} ({key[1]}, {key[2]}): {reason}", None, {}
        if self.witnesses:
            witness = min(self.witnesses.values(),
                          key=lambda item: (item["witness_k"], item["case_id"], item["route"]))
            return "counterexample", "verified finite reversal at a tail-admissible shift", witness, {}
        pending = [key for key in self.entries if self.status(key) in _RETRY]
        if not pending:
            return "complete", None, None, {}
        if all(self.route_limit(key) for key in pending):
            routes = ", ".join(sorted({key[1] for key in pending}))
            return "budget_limit", f"actual stress request cap prevents another two-request launch for {routes}", None, {}
        return "pending", None, None, {}

    def snapshot(self, status, reason, witness, contradictions):
        rows = []
        for key, row in self.entries.items():
            history = self.attempts[key]
            row_status, row_reason = self.status(key), self.invalid.get(key)
            if row_status in _RETRY and self.route_limit(key):
                row_reason = f"{key[1]} has insufficient headroom under its {STRESS_REQUESTS_PER_ROUTE}-request stress cap"
                if row_status == "missing":
                    row_status = "budget_limit"
            attempts = [
                {"attempt_id": start["attempt_id"], "reservation": start,
                 "outcome": attempt.outcome if attempt else None,
                 "invalidation": attempt.invalidation if attempt else None}
                for start, attempt in history
            ]
            rows.append(dict(row, status=row_status, reason=row_reason,
                             active_attempt_id=history[-1][0]["attempt_id"] if history else None,
                             attempts=attempts))
        return {"schema_version": 1, "phase": self.phase, "protocol_sha256": self.digest,
                "status": status, "reason": reason, "counterexample": witness,
                "contradictions": contradictions, "charged_decisions_by_route": dict(self.charged_by_route),
                "executions": rows}


def _contradiction(events, phase, digest):
    return next((entry for entry in reversed(events) if entry["event"] == "confirmation_contradiction"
                 and entry["phase"] == phase and entry["protocol_sha256"] == digest), None)


def phase_snapshot(protocol: Path, phase: str, *, ledger: Path | None = None) -> dict:
    """Reconstruct all scheduled work and retained attempts for reporting, without launching a worker."""
    record, digest = load_protocol(protocol)
    ledger = ledger if ledger is not None else Path(record["ledger"])
    events = read_events(ledger)
    state = _Phase(record, digest, phase, events)
    status, reason, witness, contradictions = state.assess()
    if found := _contradiction(events, phase, digest):
        status, reason, witness, contradictions = "invalid", found["reason"], None, found["contradictions"]
    elif (gate := _gate(events, PHASE_GATES[phase])) and gate.get("protocol_sha256") == digest:
        recorded = gate.get("phase_status")
        if recorded and (status == "pending" or recorded in {"blocked", "invalid"}):
            status, reason = recorded, gate.get("reason")
    return state.snapshot(status, reason, witness, contradictions)


def _gate2_unchanged(record, events):
    _require_passed_gate(events, 2)
    if require_gate2(record["config"], record["config_sha256"], events) != record["gate2"]:
        raise ValueError("Gate 2 evidence differs from the verified frozen controls")


def _reserve(config, ledger, remaining, protected_stress, uncharged_seconds):
    available = budget_headroom(config, ledger)
    reserved = config["stages_seconds"]["stress"] if protected_stress else 0
    seconds, name = min(
        (available[key] - reserved - uncharged_seconds, key)
        for key in ("experiment_seconds", "calendar_seconds") if available[key] is not None
    )
    if seconds <= 0:
        return 0, f"{name} reserve reached"
    if available["decisions"] < 2 * (remaining + protected_stress):
        return 0, "decision headroom would consume protected scheduled requests"
    if min(available["disk_growth_bytes"], available["disk_free_bytes"]) <= 0:
        return 0, "disk reserve reached"
    return seconds, None


def _phase_output(events, phase, digest, out):
    start = next((entry for entry in events if entry["event"] == "confirmation_start"
                  and entry["phase"] == phase and entry["protocol_sha256"] == digest), None)
    if start and Path(start["out"]).resolve() != out.resolve():
        raise ValueError(f"{phase} already uses {start['out']} as its immutable output directory")
    return start is not None


def _finish(state, manifest_path, ledger, assessment, *, elapsed=0):
    record = state.snapshot(*assessment)
    write_json(manifest_path, record, durable=True)
    gate_status = "passed" if record["status"] == "complete" else record["status"]
    previous = _gate(read_events(ledger), PHASE_GATES[state.phase])
    if elapsed or not previous or previous.get("phase_status") != record["status"]:
        append_event(ledger, event="gate", gate=PHASE_GATES[state.phase], phase=state.phase,
                     status=gate_status, phase_status=record["status"], reason=record["reason"],
                     elapsed_seconds=elapsed, protocol_sha256=state.digest, evidence=[str(manifest_path)])
    return record


def run_phase(protocol: Path, phase: str, out: Path, *, ledger: Path | None = None) -> dict:
    """Drive the worker serially from the immutable schedule and existing ledger state."""
    if phase not in PHASE_GATES:
        raise ValueError(f"unknown confirmation phase {phase}")
    started = monotonic()
    record, digest = load_protocol(protocol)
    ledger = ledger if ledger is not None else Path(record["ledger"])
    config = record["config"]
    manifest = out / MANIFEST
    require_distinct_paths(manifest, ledger)
    require_distinct_paths(manifest, protocol)
    with _phase_lock(ledger):
        with _worker_lock(ledger):
            events = reconcile_reservations(ledger)
        _verify_binding(record, protocol, digest, events)
        already_started = _phase_output(events, phase, digest, out)
        if manifest.exists():
            existing = json.loads(manifest.read_text())
            if existing.get("protocol_sha256") != digest or existing.get("phase") != phase:
                raise ValueError(f"{manifest} belongs to a different locked phase")
        state = _Phase(record, digest, phase, events)
        try:
            _gate2_unchanged(record, events)
        except (OSError, KeyError, ValueError) as error:
            status = "blocked" if phase == "stress" else "invalid"
            return _finish(state, manifest, ledger, (status, str(error), None, {}))
        if phase == "stress":
            main = _Phase(record, digest, "main", events)
            gate5 = _gate(events, 5)
            if (not gate5 or gate5["status"] != "passed" or main.assess()[0] != "complete"
                    or _contradiction(events, "main", digest)):
                return _finish(state, manifest, ledger, ("blocked", "stress requires completed, valid main work "
                                                        "without a decisive counterexample", None, {}))
        if not already_started:
            append_event(ledger, event="confirmation_start", phase=phase, gate=PHASE_GATES[phase],
                         protocol_sha256=digest, out=str(out), status="running")
            write_json(manifest, state.snapshot("running", None, None, {}), durable=True)

        charged = 0.0
        assessment = state.assess()
        contradiction = _contradiction(events, phase, digest)
        if contradiction:
            assessment = "invalid", contradiction["reason"], None, contradiction["contradictions"]
        reserved = len(record["schedules"]["stress"]) if phase == "main" else 0
        remaining = sum(state.status(key) in _RETRY for key in state.entries)
        try:
            for key, entry in state.entries.items():
                if assessment[0] != "pending":
                    break
                if state.status(key) not in _RETRY or state.route_limit(key):
                    continue
                if phase == "stress":
                    remaining = sum(state.status(other) in _RETRY and not state.route_limit(other)
                                    for other in state.entries)
                uncharged = max(0, monotonic() - started - charged)
                seconds, reason = _reserve(config, ledger, remaining, reserved, uncharged)
                if reason:
                    assessment = "budget_limit", reason, None, {}
                    break
                limits = tuple_limits(
                    config, phase, out=out, config_sha256=record["config_sha256"],
                    protocol_sha256=digest, expected_code_sha256=record["measured_code_sha256"],
                    execution_id=entry["execution_id"], planned_decisions=record["scheduled_decisions"]["total"],
                )
                limits = replace(limits, tuple_seconds=min(limits.tuple_seconds, seconds),
                                 phase_seconds=max(0, limits.phase_seconds - uncharged))
                attempt = run_tuple(Case(**entry["case"]), entry["route"], limits, ledger)
                charged += attempt.outcome["elapsed_seconds"]
                state.add(attempt.reservation, attempt)
                remaining -= 1
                if attempt.status in {"budget_limit", "interrupted"}:
                    assessment = attempt.status, attempt.outcome["reason"], None, {}
                    break
                assessment = state.assess()
        except KeyboardInterrupt:
            assessment = "interrupted", "confirmation interrupted by operator", None, {}
            with _worker_lock(ledger):
                interrupted_events = reconcile_reservations(ledger)
            state = _Phase(record, digest, phase, interrupted_events)
            charged = sum(event["elapsed_seconds"] for event in interrupted_events[len(events):]
                          if event["event"] == "tuple_outcome" and event.get("phase") == phase)

        status, reason, witness, affected = assessment
        if affected:
            if contradiction is None:
                append_event(ledger, event="confirmation_contradiction", phase=phase, status="invalid",
                             protocol_sha256=digest, reason=reason, contradictions=affected)
            invalidate_attempts(ledger, [identifier for ids in affected.values() for identifier in ids],
                                reason=reason, replacement_code_sha256=record["measured_code_sha256"])
            state = _Phase(record, digest, phase, read_events(ledger))
        elapsed = max(0, monotonic() - started - charged)
        return _finish(state, manifest, ledger, (status, reason, witness, affected), elapsed=elapsed)
