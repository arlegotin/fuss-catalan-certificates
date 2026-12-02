"""Reserve, supervise, publish and resume a single tuple/route attempt."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import subprocess
import sys
from time import monotonic
from uuid import uuid4

from .artifacts import write_json, write_text
from .case import Case, order_bracket_error
from .certify import INCOMPLETE_STATUSES, PROVED_STATUSES, ROUTES, _record, canonical_json
from .ledger import append_event, read_events, reconcile_reservations
from .shape import shape_input
from .worker import GIB, POLL_SECONDS, Limits, Outcome, project_bytes, supervise


EXPERIMENT_SECONDS = 14_400
STOP_NEW_JOBS_SECONDS = 12_000
REPORTING_SECONDS = 3_600
CONSTRUCTIVE_SECONDS = 900
CORRECTNESS_SECONDS = 1_200
MAX_SOLVER_DECISIONS = 1_200
MAX_TOTAL_PREFIX_TERMS = 200_000
MAX_NEW_DISK_BYTES = 2 * GIB
MIN_FREE_DISK_BYTES = 4 * GIB
PLANNED_SOLVER_DECISIONS = 836
PHASE_SECONDS = {"calibration": 600, "mechanism": 900, "main": 6_000, "stress": 1_200, "repair": 1_200}
MEASURED_FILES = (
    "__init__.py", "_tuple_worker.py", "_root_worker.py", "artifacts.py", "case.py",
    "certify.py", "law.py", "polynomial.py", "shape.py", "sturm.py", "verify.py",
)
_REQUESTS_PER_TUPLE = 2
_PACKAGE = Path(__file__).resolve().parent


def _hash(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def measured_code_sha256() -> str:
    """Hash the actual source of the worker and its local dependencies."""
    manifest = "".join(f"{name} {_hash(_PACKAGE / name)}\n" for name in MEASURED_FILES)
    return sha256(manifest.encode("ascii")).hexdigest()


def _git_tree() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=_PACKAGE.parent, text=True,
            stderr=subprocess.DEVNULL, timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


@dataclass(frozen=True)
class TupleLimits:
    phase: str
    out: Path | None = None
    execution_id: str = "original"
    config_sha256: str | None = None
    protocol_sha256: str | None = None
    expected_code_sha256: str | None = None
    stress_ceiling: bool = False
    tuple_seconds: float | None = None
    phase_seconds: float | None = None
    experiment_seconds: float = EXPERIMENT_SECONDS
    stop_new_jobs_seconds: float = STOP_NEW_JOBS_SECONDS
    rss_bytes: int | None = None
    min_free_bytes: int = MIN_FREE_DISK_BYTES
    max_new_bytes: int = MAX_NEW_DISK_BYTES
    disk_root: Path = Path(".")
    max_decisions: int = MAX_SOLVER_DECISIONS
    planned_decisions: int = PLANNED_SOLVER_DECISIONS
    max_total_prefix_terms: int = MAX_TOTAL_PREFIX_TERMS
    prefix_terms_per_tuple: int = MAX_TOTAL_PREFIX_TERMS
    max_integer_bits: int = 20_000_000
    max_polynomial_coefficient_bits: int = 65_536
    max_shift: int = 1_000_000
    max_shift_search_comparisons: int = 64
    max_prefix_endpoint: int = 10_000
    root_phase_seconds: float = 45
    worker_command: tuple[str, ...] | None = None

    def __post_init__(self):
        if self.phase not in PHASE_SECONDS or not self.execution_id or type(self.execution_id) is not str:
            raise ValueError("a known tuple phase and a nonempty execution ID are required")
        upper_bounds = {
            "tuple_seconds": self.tuple_ceiling, "phase_seconds": PHASE_SECONDS[self.phase],
            "experiment_seconds": EXPERIMENT_SECONDS, "stop_new_jobs_seconds": STOP_NEW_JOBS_SECONDS,
            "root_phase_seconds": 45,
        }
        for name, maximum in upper_bounds.items():
            value = getattr(self, name)
            if value is None and name in ("tuple_seconds", "phase_seconds"):
                continue
            if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= maximum:
                raise ValueError(f"{name} must be a nonnegative number at most {maximum}")
        for name, maximum in {
            "rss_bytes": 4 * GIB, "min_free_bytes": MIN_FREE_DISK_BYTES, "max_new_bytes": MAX_NEW_DISK_BYTES,
            "max_decisions": MAX_SOLVER_DECISIONS, "planned_decisions": PLANNED_SOLVER_DECISIONS,
            "max_total_prefix_terms": MAX_TOTAL_PREFIX_TERMS, "prefix_terms_per_tuple": MAX_TOTAL_PREFIX_TERMS,
            "max_integer_bits": 20_000_000, "max_polynomial_coefficient_bits": 65_536,
            "max_shift": 1_000_000, "max_shift_search_comparisons": 64, "max_prefix_endpoint": 10_000,
        }.items():
            value = getattr(self, name)
            if value is None and name == "rss_bytes":
                continue
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError(f"{name} must be a nonnegative integer at most {maximum}")
        if self.stress_ceiling and self.phase != "calibration":
            raise ValueError("the calibration stress override is only available in calibration")

    @property
    def tuple_ceiling(self) -> int:
        return 180 if self.phase == "stress" or self.stress_ceiling else 120


@dataclass(frozen=True)
class Attempt:
    reservation: dict
    outcome: dict
    invalidation: dict | None = None

    @property
    def attempt_id(self) -> str:
        return self.reservation["attempt_id"]

    @property
    def status(self) -> str:
        return self.outcome["status"]


def _attempts(events: list[dict]) -> list[Attempt]:
    starts, outcomes, invalidations = {}, {}, {}
    groups = {"tuple_start": starts, "tuple_outcome": outcomes, "tuple_invalidation": invalidations}
    for event in events:
        name = event["event"]
        if name not in groups:
            continue
        group = groups[name]
        if name == "tuple_invalidation" and "affected" in event:
            common = {key: value for key, value in event.items() if key != "affected"}
            entries = [dict(common, **item) for item in event["affected"]]
        else:
            entries = [event]
        for entry in entries:
            key = entry["attempt_id"]
            if key in group:
                raise ValueError(f"duplicate {name} for tuple attempt {key}")
            group[key] = entry
    return [Attempt(record, outcomes[key], invalidations.get(key))
            for key, record in starts.items() if key in outcomes]


def read_attempts(ledger: Path) -> list[Attempt]:
    """Read finalized attempts in reservation order, including invalidated ones."""
    return _attempts(read_events(Path(ledger)))


@contextmanager
def _worker_lock(ledger: Path):
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with (ledger.parent / ".worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("another study worker holds the shared results lock") from error
        yield lock


def invalidate_attempts(ledger: Path, attempt_ids, *, reason: str, replacement_code_sha256: str) -> None:
    """Retain affected evidence and explicitly authorize its replacement at one code digest."""
    ledger = Path(ledger)
    with _worker_lock(ledger):
        attempts = {attempt.attempt_id: attempt for attempt in _attempts(reconcile_reservations(ledger))}
        affected = [attempts[identifier] for identifier in dict.fromkeys(attempt_ids)]
        if not reason or not replacement_code_sha256:
            raise ValueError("invalidation requires a reason and replacement code digest")
        existing_cycles = set()
        pending = []
        for attempt in affected:
            if attempt.invalidation is not None:
                if attempt.invalidation["replacement_code_sha256"] != replacement_code_sha256:
                    raise ValueError("attempt already invalidated for a different replacement code")
                existing_cycles.add(attempt.invalidation["repair_id"])
                continue
            pending.append({"attempt_id": attempt.attempt_id, "phase": attempt.reservation["phase"],
                            "previous_code_sha256": attempt.reservation.get("code_sha256")})
        if pending:
            if len(existing_cycles) > 1:
                raise ValueError("invalidation intersects multiple existing repair cycles")
            repair_id = next(iter(existing_cycles)) if existing_cycles else uuid4().hex
            append_event(ledger, event="tuple_invalidation", affected=pending, status="invalidated",
                         reason=reason, repair_id=repair_id, replacement_code_sha256=replacement_code_sha256)


def _history(attempts, key, identity):
    prior = None
    for attempt in attempts:
        start = attempt.reservation
        if start.get("work_key") is None or attempt.status == "budget_limit":
            continue
        same_phase = start["phase"] == key["phase"]
        if same_phase:
            for name in ("config_sha256", "protocol_sha256"):
                if start.get(name) != identity[name]:
                    raise ValueError(f"tuple phase {name} differs from existing study history")
        if attempt.invalidation is None and start.get("code_sha256") != identity["code_sha256"]:
            raise ValueError("measured code digest differs from active study history")
        if start["work_key"] == key:
            prior = attempt
    if prior and prior.invalidation is not None:
        if prior.invalidation["replacement_code_sha256"] != identity["code_sha256"]:
            raise ValueError("replacement code digest differs from the authorized invalidation")
    return prior


def _used(events):
    return {name: sum(event[name] for event in events) for name in ("decisions", "prefix_terms", "elapsed_seconds")}


def _allowances(limits, events, attempts, prior):
    used = _used(events)
    repair = prior.invalidation if prior is not None else None
    charge_phase = "repair" if repair else limits.phase
    phase_spent = sum(event["elapsed_seconds"] for event in events
                      if event.get("charge_phase", event.get("phase")) == charge_phase)
    experiment_spent = sum(event["elapsed_seconds"] for event in events if event.get("phase") != "reporting")
    tuple_seconds = limits.tuple_ceiling if limits.tuple_seconds is None else limits.tuple_seconds
    phase_seconds = PHASE_SECONDS[charge_phase] if limits.phase_seconds is None else limits.phase_seconds
    phase_seconds = min(PHASE_SECONDS[charge_phase], phase_seconds)
    clocks = {
        "tuple wall allowance exhausted": tuple_seconds,
        f"{charge_phase} stage wall allowance exhausted": phase_seconds - phase_spent,
        "experimental wall allowance exhausted": limits.experiment_seconds - experiment_spent,
        "experimental launch cap reached": limits.stop_new_jobs_seconds - experiment_spent,
    }
    # The calendar clock includes planning and engineering. It is separate from charged worker wall time.
    inception = next((event for event in events if event["event"] == "start" and event.get("utc")), None)
    effort_seconds = None
    if inception is not None:
        inception_at = datetime.fromisoformat(inception["utc"])
        effort_seconds = (datetime.now(timezone.utc) - inception_at).total_seconds()
        effort_seconds += inception.get("prior_planning_wall_seconds_estimate", 0)
        clocks["calendar effort reserve reached"] = 11 * 3600 - effort_seconds
    reason = min(clocks, key=clocks.get)
    seconds = clocks[reason]
    planned = (limits.phase in ("calibration", "main", "stress")
               and repair is None and (prior is None or prior.status == "interrupted"))
    fulfilled = len({json.dumps(item.reservation["work_key"], sort_keys=True) for item in attempts
                     if item.reservation.get("planned") and item.status not in ("interrupted", "budget_limit")})
    protected = max(0, limits.planned_decisions - (fulfilled + int(planned)) * _REQUESTS_PER_TUPLE)
    terms = max(0, min(limits.prefix_terms_per_tuple, limits.max_total_prefix_terms - used["prefix_terms"]))
    stop = None
    previous_cycles = {item.reservation["repair_id"] for item in attempts
                       if item.reservation.get("repair_id") and item.status != "budget_limit"}
    if prior and prior.reservation.get("supersedes") is not None:
        stop = "affected confirmation rerun was already charged"
    elif repair and repair["repair_id"] not in previous_cycles and len(previous_cycles) >= 2:
        stop = "two repair cycles were already charged"
    elif seconds <= 0:
        stop = reason
    elif used["decisions"] + _REQUESTS_PER_TUPLE + protected > limits.max_decisions:
        stop = "solver decision allowance exhausted after protecting scheduled requests"
    return used, max(0, seconds), terms, stop, planned, protected, effort_seconds, charge_phase


def _baseline(events, root):
    saved = next((item for item in events if item.get("disk_baseline_bytes") is not None), None)
    if saved is not None and saved.get("disk_venv_debit_bytes") is not None:
        return saved["disk_baseline_bytes"], saved["disk_venv_debit_bytes"]
    if saved is None:
        inherited = project_bytes(root)
    else:
        inherited = saved["disk_baseline_bytes"]
    prior_debit = next((item["disk_venv_debit_bytes"] for item in events
                        if item.get("disk_venv_debit_bytes") is not None), None)
    if prior_debit is None:
        debit = min(inherited, project_bytes(root / ".venv"))
    else:
        debit = prior_debit
    return inherited, debit


def _check_evidence(outcome):
    for entry in outcome["evidence"]:
        path = Path(entry["path"])
        if not path.is_file() or _hash(path) != entry["sha256"]:
            raise ValueError(f"evidence digest differs for {entry['path']}")


def _validate_response(response, case, binding, reserved_terms):
    if (response["schema_version"] != 1 or response["case"] != case.to_record()
            or response["kind"] != case.kind or response["binding"] != binding):
        raise ValueError("worker evidence differs from its reserved tuple binding")
    if response["status"] not in INCOMPLETE_STATUSES | {"complete"}:
        raise ValueError("unknown worker outcome")
    usage, requests = response["usage"], response["requests"]
    for name in ("decisions", "prefix_terms", "shift_search_comparisons", "peak_integer_bits",
                 "peak_polynomial_coefficient_bits"):
        if type(usage[name]) is not int or usage[name] < 0:
            raise ValueError(f"invalid worker usage: {name}")
    if not len(requests) <= usage["decisions"] <= _REQUESTS_PER_TUPLE or usage["prefix_terms"] > reserved_terms:
        raise ValueError("worker usage exceeds its reservation")
    shifts = response.get("shifts", [])
    if shifts:
        if len(shifts) != 2 or any(type(shift) is not int or shift < 0 for shift in shifts):
            raise ValueError("malformed shift pair")
        if case.kind == "probability" and shifts[0] + 1 != shifts[1]:
            raise ValueError("probability shifts are not adjacent")
        if case.kind == "shape_only" and shifts != list(case.shifts):
            raise ValueError("shape shifts differ from the declared case")
    if [item["shift"] for item in requests] != shifts[:len(requests)]:
        raise ValueError("worker requests differ from its shift pair")
    if response["status"] == "complete" and (len(requests) != 2 or usage["decisions"] != 2
                                               or not all(item["verification"]["verified"] for item in requests)):
        raise ValueError("complete worker result requires two independently verified requests")
    for item in requests:
        exact = (*case.coordinates(), item["shift"])
        cert, check = item["certificate"], item["verification"]
        route, attempt = binding["route"], binding["attempt_id"]
        expected = (_record(exact, route, attempt)["input"] if case.kind == "probability"
                    else shape_input(*exact))
        if cert["attempt"] != attempt or cert["route"] != route or cert["input"] != expected:
            raise ValueError("certificate differs from its reserved request binding")
        proved = PROVED_STATUSES if case.kind == "probability" else {"certified_true_shape", "certified_false_shape"}
        if (type(check["verified"]) is not bool or check["verified"] != (check["status"] in proved)
                or (check["verified"] and check["status"] != cert["status"])):
            raise ValueError("malformed independent verifier outcome")
        if case.kind == "probability" and check["counterexample"] is not (
            check["verified"] and check["status"] == "certified_false_finite" and cert["tail"]["sign"] <= 0
        ):
            raise ValueError("worker counterexample flag differs from the verified tail and finite reversal")
    if case.kind == "probability" and response["status"] == "complete":
        if reason := order_bracket_error(requests):
            raise ValueError(reason)


def _publish_response(response, final, payload, outcome, max_new_bytes):
    standalone = [canonical_json(item["certificate"]) + "\n" for item in payload["requests"]]
    new_bytes = sum(len(content.encode("utf-8")) for content in standalone)
    if outcome.peak_new_disk_bytes + new_bytes > max_new_bytes:
        raise OSError("publishing individual certificates would exceed the new disk allowance")
    final.parent.mkdir(parents=True, exist_ok=True)
    response.replace(final)
    evidence = [{"path": str(final), "sha256": _hash(final), "kind": "tuple"}]
    for item, content in zip(payload["requests"], standalone, strict=True):
        shift = item["shift"]
        path = final.with_stem(f"{final.stem}-b{shift}")
        write_text(path, content, durable=True)
        evidence.append({"path": str(path), "sha256": _hash(path), "kind": payload["kind"], "shift": shift})
    return evidence


def _save_checkpoint(ledger, phase, attempt, checkpoint, elapsed):
    try:
        observed = json.loads(checkpoint.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        observed = {}
    append_event(
        ledger, event="tuple_checkpoint", phase=phase, attempt_id=attempt,
        observed_elapsed_seconds=elapsed, observed_prefix_terms=observed.get("prefix_terms"),
        observed_decisions=observed.get("decisions"), observed_worker_stage=observed.get("stage"),
        unavailable=None if observed else "worker accounting checkpoint not yet available",
    )


def _request_summaries(response):
    summaries = []
    for item in response.get("requests", []):
        cert, verification = item["certificate"], item["verification"]
        coefficients = cert.get("polynomial", {}).get("coefficients")
        suffix = cert.get("suffix", {})
        chart = cert.get("chart") or suffix.get("chart")
        degree = None
        variations = None
        if coefficients is not None:
            signs = [coefficient.startswith("-") for coefficient in coefficients if coefficient != "0x0"]
            degree = len(coefficients) - 1
            variations = sum(left != right for left, right in zip(signs, signs[1:]))
        unavailable = {}
        if coefficients is None:
            unavailable["degree"] = unavailable["variations"] = "no polynomial was retained for this request"
        if chart is None:
            unavailable["positive_roots"] = "no completed root chart was retained for this request"
        if not suffix:
            unavailable["prefix_cutoff"] = "no finite prefix bound was retained for this request"
        summaries.append({
            "shift": item["shift"], "status": verification["status"], "proof": cert["proof"],
            "verification": verification, "degree": degree, "variations": variations,
            "positive_roots": len(chart["roots"]) if chart is not None else None,
            "root_fallback": cert.get("root_fallback"), "prefix_cutoff": suffix.get("cutoff"),
            "producer_prefix_terms": item["producer_prefix_terms"], "verifier_prefix_terms": item["verifier_prefix_terms"],
            "unavailable": unavailable,
        })
    return summaries


def _timing(response, launch):
    observations = response.get("timing", {}).copy()
    if not observations:
        return observations
    observations["startup_seconds"] = observations["inner_started_monotonic"] - launch
    observations["worker_import_seconds"] = (observations["inner_started_monotonic"]
                                              - observations["module_started_monotonic"])
    return observations


def _maximum_rss(requested):
    # Reuse the native target probe used by stage supervision.
    from .run import _memory_cap, _physical_ram

    try:
        native_limit = _memory_cap(_physical_ram())
    except (AttributeError, OSError, ValueError):
        native_limit = 256 * 2**20
    return native_limit if requested is None else min(native_limit, requested)


def run_tuple(case: Case, route: str, limits: TupleLimits, ledger: Path) -> Attempt:
    """Run or resume one exact tuple and return its preserved reservation and outcome."""
    if route not in ROUTES:
        raise ValueError("unknown decision route")
    if case.d > 16 or (case.kind == "shape_only" and limits.phase not in ("stress", "repair")):
        raise ValueError("tuple is outside this phase's degree or proof scope")
    ledger = Path(ledger)
    out = Path(limits.out) if limits.out is not None else ledger.parent / limits.phase
    key = {"case": case.to_record(), "route": route, "phase": limits.phase, "execution_id": limits.execution_id}
    with _worker_lock(ledger) as lock:
        start = monotonic()
        events = reconcile_reservations(ledger)
        attempts = _attempts(events)
        identity = {"config_sha256": limits.config_sha256, "protocol_sha256": limits.protocol_sha256,
                    "code_sha256": measured_code_sha256()}
        if limits.expected_code_sha256 is not None and identity["code_sha256"] != limits.expected_code_sha256:
            raise ValueError("measured code digest differs from the expected code")
        prior = _history(attempts, key, identity)
        if prior and prior.invalidation is None and prior.status != "interrupted":
            _check_evidence(prior.outcome)
            return prior
        used, seconds, terms, stop, planned, protected, effort_seconds, charge_phase = _allowances(
            limits, events, attempts, prior,
        )
        baseline, debit = _baseline(events, limits.disk_root)
        attempt = uuid4().hex
        work = out / "attempts" / attempt
        stderr, checkpoint = work / "stderr.log", work / "checkpoint.json"
        request, response = work / "request.json", work / "worker-result.json"
        final = out / "certificates" / f"{attempt}.json"
        binding = dict(key, **identity, attempt_id=attempt)
        arithmetic = {name: getattr(limits, name) for name in (
            "max_integer_bits", "max_polynomial_coefficient_bits", "max_shift",
            "max_shift_search_comparisons", "max_prefix_endpoint", "root_phase_seconds",
        )}
        arithmetic["max_total_prefix_terms"] = terms if not stop else 0
        deadline = start + seconds
        rss = _maximum_rss(limits.rss_bytes)
        tree = _git_tree()
        reservation = append_event(
            ledger, event="tuple_start", attempt_id=attempt, work_key=key, phase=limits.phase,
            charge_phase=charge_phase, repair_id=prior.invalidation["repair_id"] if prior and prior.invalidation else None,
            status="reserved" if not stop else "stopped", reservation_outcome_event="tuple_outcome",
            reserved_seconds=seconds if not stop else 0, reserved_decisions=_REQUESTS_PER_TUPLE if not stop else 0,
            reserved_prefix_terms=terms if not stop else 0, protected_scheduled_decisions=protected,
            planned=planned, effort_seconds=effort_seconds, tuple_ceiling_seconds=limits.tuple_ceiling,
            arithmetic_limits=arithmetic, deadline_monotonic=deadline, git_tree=tree,
            supersedes=prior.attempt_id if prior and prior.invalidation is not None else None,
            resumes=prior.attempt_id if prior and prior.status == "interrupted" else None,
            stderr=str(stderr), checkpoint=str(checkpoint), raw_response=str(response),
            pending_certificate=str(final),
            disk_baseline_bytes=baseline, disk_venv_debit_bytes=debit,
            effective_disk_baseline_bytes=baseline - debit, rss_limit_bytes=rss,
            min_free_disk_bytes=limits.min_free_bytes, max_new_disk_bytes=limits.max_new_bytes,
            **identity,
        )
        payload, evidence = {}, []
        launch = None
        if stop:
            outcome = Outcome("budget_limit", 0, reason=stop)
        else:
            write_json(request, {"case": case.to_record(), "binding": binding, "deadline": deadline,
                                 "arithmetic_limits": arithmetic})
            command = limits.worker_command or (sys.executable, "-m", "fuss_cert._tuple_worker")
            launch = monotonic()
            outcome = supervise(
                [*command, str(request), str(response), str(checkpoint)], stderr=stderr,
                disk_root=limits.disk_root, pass_fds=(lock.fileno(),),
                limits=Limits(deadline, rss, limits.min_free_bytes, limits.max_new_bytes, baseline - debit),
                checkpoint=lambda elapsed: _save_checkpoint(ledger, limits.phase, attempt, checkpoint, elapsed),
            )
        status = {"timeout": "unresolved_time", "rss_limit": "unresolved_memory",
                  "disk_limit": "unresolved_size"}.get(outcome.status, outcome.status)
        reason = outcome.reason
        if outcome.status == "complete":
            try:
                candidate = json.loads(response.read_text(encoding="utf-8"))
                _validate_response(candidate, case, binding, terms)
                summaries = _request_summaries(candidate)
                _timing(candidate, launch)
                payload = candidate
            except (OSError, IndexError, KeyError, TypeError, ValueError) as error:
                status, reason = "invalid", f"unusable tuple worker response: {error}"
            else:
                status, reason = payload["status"], payload["reason"]
                try:
                    evidence = _publish_response(response, final, payload, outcome, limits.max_new_bytes)
                except OSError as error:
                    status, reason = "unresolved_size", f"could not publish tuple evidence: {error}"
        if payload:
            decisions, prefix_terms = payload["usage"]["decisions"], payload["usage"]["prefix_terms"]
            accounting = "measured worker usage"
        elif outcome.returncode is not None:
            decisions, prefix_terms = reservation["reserved_decisions"], reservation["reserved_prefix_terms"]
            accounting = "conservative reservation because worker usage was unavailable"
        else:
            decisions, prefix_terms = 0, 0
            accounting = "worker never launched"
        diagnostics = asdict(outcome)
        diagnostics.pop("reason")
        diagnostics.pop("status")
        diagnostics.pop("elapsed_seconds")
        if not payload:
            summaries = []
        adjacent = summaries[0]["status"] if case.kind == "probability" and summaries else None
        candidate = summaries[1]["status"] if case.kind == "probability" and len(summaries) == 2 else None
        counterexample = bool(evidence and candidate == "certified_false_finite"
                              and summaries[1]["verification"]["counterexample"])
        elapsed = monotonic() - start
        final_event = append_event(
            ledger, event="tuple_outcome", phase=limits.phase, charge_phase=charge_phase,
            attempt_id=attempt, status=status, reason=reason,
            stderr=str(stderr) if stderr.exists() else None, checkpoint=str(checkpoint) if checkpoint.exists() else None,
            raw_response={"path": str(response), "sha256": _hash(response)} if response.exists() else None,
            elapsed_seconds=elapsed, cold_seconds=outcome.elapsed_seconds if launch is not None else None,
            timing=_timing(payload, launch), evidence=evidence, accounting=accounting,
            usage=payload.get("usage"), shifts=payload.get("shifts"), requests=summaries,
            adjacent_status=adjacent, candidate_status=candidate, counterexample=counterexample,
            decisions=decisions, prefix_terms=prefix_terms,
            cumulative={"decisions": used["decisions"] + decisions, "prefix_terms": used["prefix_terms"] + prefix_terms,
                        "elapsed_seconds": used["elapsed_seconds"] + elapsed},
            unavailable={name: "worker did not return this observation" for name, value in {
                "timing": payload.get("timing"), "usage": payload.get("usage"),
                "shifts": payload.get("shifts"), "peak_rss_bytes": outcome.peak_rss_bytes,
                "child_max_rss_bytes": outcome.child_max_rss_bytes, "git_tree": tree,
            }.items() if value is None},
            rss_units={"reported": "bytes", "ru_maxrss_native": "bytes" if sys.platform == "darwin" else "KiB",
                       "sample_scope": "worker process group", "sample_interval_seconds": POLL_SECONDS,
                       "ru_maxrss_scope": "primary worker as reported by wait4",
                       "overshoot": "group peaks and brief excess between polls can escape sampling",
                       "opaque_root_algebra": "internal integer sizes are not visible to bit guards"},
            **diagnostics, **identity,
        )
        return Attempt(reservation, final_event)
