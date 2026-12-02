"""Inspect the target and supervise the initial study stages."""

import ctypes
from dataclasses import asdict
import errno
import fcntl
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
from uuid import uuid4

from .artifacts import require_distinct_paths, write_json
from .case import Case
from .controls import SMOKE_DECISION_LIMIT, SMOKE_PREFIX_LIMIT
from .ledger import append_event, reconcile_reservations
from .protocol import (
    calibrate, calibration_summary, canonical, cases, project, scheduled_decisions,
    select_repeats, select_tier,
)
from .runner import (
    CONSTRUCTIVE_SECONDS, CORRECTNESS_SECONDS, EXPERIMENT_SECONDS, MAX_NEW_DISK_BYTES,
    MAX_SOLVER_DECISIONS, MAX_TOTAL_PREFIX_TERMS, MIN_FREE_DISK_BYTES, REPORTING_SECONDS,
    STOP_NEW_JOBS_SECONDS, Attempt, TupleLimits, invalidate_attempts, measured_code_sha256,
    read_attempts, run_tuple,
)
from .worker import GIB, POLL_SECONDS, Limits, Outcome, project_bytes, supervise


def _sysctl(name: str, *, integer: bool = False):
    libc = ctypes.CDLL(None, use_errno=True)
    sysctlbyname = libc.sysctlbyname
    sysctlbyname.argtypes = (
        ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p, ctypes.c_size_t,
    )
    buffer = ctypes.create_string_buffer(1024)
    size = ctypes.c_size_t(ctypes.sizeof(buffer))
    if sysctlbyname(name.encode(), buffer, ctypes.byref(size), None, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, f"{name}: {os.strerror(error)}")
    if integer:
        return int.from_bytes(buffer.raw[:size.value], sys.byteorder)
    return buffer.value.decode()


def _physical_ram() -> int:
    if sys.platform == "darwin":
        return _sysctl("hw.memsize", integer=True)
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")


def _memory_cap(physical_ram: int) -> int:
    return min(4 * GIB, physical_ram // 5)


def _translation() -> bool:
    try:
        return bool(_sysctl("sysctl.proc_translated", integer=True))
    except OSError as error:
        if error.errno == errno.ENOENT:
            # Apple documents ENOENT as a native, untranslated process.
            return False
        raise


def _probe_command(*command: str) -> str:
    completed = subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)
    if completed.returncode:
        raise OSError(f"{' '.join(command)}: {completed.stderr.strip() or completed.returncode}")
    return completed.stdout.strip()


def inspect_target(out: Path, *, host_record: Path | None = None) -> dict:
    """Write observed hardware, software, power and resource limits to disk."""
    require_distinct_paths(out, out.parent / "ledger.jsonl")
    unavailable = {}

    def probe(name, function):
        try:
            return function()
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError) as error:
            unavailable[name] = str(error)
            return None

    darwin = sys.platform == "darwin"
    if darwin:
        sw_vers = probe("sw_vers", lambda: _probe_command("/usr/bin/sw_vers"))
        chip = probe("chip", lambda: _sysctl("machdep.cpu.brand_string"))
        translated = probe("translated", _translation)
        power = probe("power", lambda: _probe_command("/usr/bin/pmset", "-g", "batt"))
        thermal = probe("thermal", lambda: _probe_command("/usr/bin/pmset", "-g", "therm"))
    else:
        for field in ("sw_vers", "chip", "translated", "power", "thermal"):
            unavailable[field] = "Mac-specific probe requires Darwin"
        sw_vers = chip = translated = power = thermal = None

    uname_m = probe("uname_m", lambda: _probe_command("uname", "-m"))
    ram = probe("physical_ram_bytes", _physical_ram)
    workload = probe("active_workload", lambda: _probe_command(
        "/bin/ps", "-A", "-r", "-o", "pid=,%cpu=,rss=,comm="
    ).splitlines()[:12])
    free = shutil.disk_usage(Path.cwd())
    clock = time.get_clock_info("monotonic")
    build = platform.python_build()
    freeze = probe("pip_freeze", lambda: _probe_command(sys.executable, "-m", "pip", "freeze").splitlines())
    record = {
        "schema_version": 1,
        "captured_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sw_vers": sw_vers,
        "uname_m": uname_m,
        "chip": chip,
        "physical_ram_bytes": ram,
        "translated": translated,
        "power": power,
        "thermal": thermal,
        "active_workload": workload,
        "load_average": list(os.getloadavg()),
        "disk": {"path": str(Path.cwd()), "free_bytes": free.free, "total_bytes": free.total},
        "python": {
            "executable": sys.executable,
            "version": sys.version,
            "build": list(build),
            "machine": platform.machine(),
            "compiler": platform.python_compiler(),
            "freeze": freeze,
        },
        "clock": {"implementation": clock.implementation, "resolution_seconds": clock.resolution},
        "rss": {
            "sample_interval_seconds": POLL_SECONDS,
            "sample_scope": "process group",
            "sample_unit": "bytes",
            "ru_maxrss_native_unit": "bytes" if darwin else "KiB",
            "sampling_limitation": "Short group peaks may occur between polls.",
        },
        "limits": {
            "max_rss_bytes": _memory_cap(ram) if ram is not None else None,
            "max_new_disk_bytes": MAX_NEW_DISK_BYTES,
            "minimum_free_disk_bytes": MIN_FREE_DISK_BYTES,
            "experiment_seconds": EXPERIMENT_SECONDS,
            "stop_new_jobs_seconds": STOP_NEW_JOBS_SECONDS,
            "reporting_seconds": REPORTING_SECONDS,
            "constructive_seconds": CONSTRUCTIVE_SECONDS,
        },
        "unavailable": unavailable,
    }
    # Keep an external inspection as corroborating evidence, separate from the live probes.
    if host_record is not None:
        external = json.loads(host_record.read_text(encoding="utf-8"))
        record["external_host_inspection"] = {"path": str(host_record), "observation": external}
    record["target_timing_available"] = (
        darwin and chip == "Apple M3 Max" and uname_m == "arm64" and platform.machine() == "arm64"
        and translated is False and not unavailable
    )
    write_json(out, record)
    return record


def supervise_stage(command: list[str], *, results: Path, evidence: Path) -> int:
    """Run a setup or reporting command with the study envelope."""
    ledger = results / "ledger.jsonl"
    require_distinct_paths(evidence, ledger)
    results.mkdir(parents=True, exist_ok=True)
    with (results / ".worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another study stage is running", file=sys.stderr)
            return 1
        start = time.monotonic()
        events = reconcile_reservations(ledger)
        stage_name = command[0]
        is_report = stage_name in {"report", "verify-all"}
        correctness = stage_name in ("source-check", "smoke")
        study_phase = "correctness" if correctness else "constructive"
        stage_context = {"stage": stage_name, "phase": "reporting" if is_report else study_phase}
        stopped = None
        baseline = None
        administrative_report = False
        if is_report:
            spent = sum(entry["elapsed_seconds"] for entry in events
                        if entry.get("phase") == "reporting" or entry.get("gate") == 7)
            from .evidence import RESERVE_SECONDS
            ordinary_limit = min(REPORTING_SECONDS, RESERVE_SECONDS)
            remaining = ordinary_limit - spent
            if remaining <= 0:
                if stage_name == "verify-all":
                    stopped = "the 40-minute evidence replay and reporting reserve is exhausted"
                else:
                    remaining = min(REPORTING_SECONDS, ordinary_limit + 30) - spent
                    if remaining <= 0:
                        stopped = "the administrative reporting grace is exhausted"
                    else:
                        administrative_report = True
        else:
            gate = 2 if correctness else 1
            gate_seconds = CORRECTNESS_SECONDS if correctness else CONSTRUCTIVE_SECONDS
            stage_context["gate"] = gate
            spent = sum(entry["elapsed_seconds"] for entry in events if entry.get("phase") != "reporting")
            gate_spent = sum(entry["elapsed_seconds"] for entry in events if
                             entry.get("phase") == study_phase
                             or (entry.get("phase") is None and entry.get("gate") == gate))
            remaining = min(EXPERIMENT_SECONDS - spent, gate_seconds - gate_spent)
            if spent >= STOP_NEW_JOBS_SECONDS:
                stopped = "experimental launch cap reached"
            elif gate_spent >= gate_seconds:
                stopped = f"{study_phase} stage budget exhausted"
            elif stage_name == "smoke" and (
                sum(entry["decisions"] for entry in events) + SMOKE_DECISION_LIMIT > MAX_SOLVER_DECISIONS
                or sum(entry["prefix_terms"] for entry in events) + SMOKE_PREFIX_LIMIT > MAX_TOTAL_PREFIX_TERMS
            ):
                stopped = "correctness controls exceed remaining decision or prefix allowance"
            else:
                baseline = next(
                    (entry["disk_baseline_bytes"] for entry in events
                     if entry.get("disk_baseline_bytes") is not None),
                    None,
                )
                if baseline is None:
                    baseline = project_bytes(Path.cwd())
        attempt = uuid4().hex
        stderr = results / "stage-stderr" / f"{attempt}.log"
        stdout = results / "stage-stdout" / f"{attempt}.log" if correctness else None
        try:
            maximum_rss = _memory_cap(_physical_ram())
        except (AttributeError, OSError, ValueError):
            # Keep lightweight exact commands usable with a conservative cap.
            maximum_rss = 256 * 2**20
        reserved_seconds = max(0, remaining) if stopped is None else 0
        reserve_smoke = stopped is None and stage_name == "smoke"
        replay_prefix = (max(0, MAX_TOTAL_PREFIX_TERMS - sum(entry["prefix_terms"] for entry in events))
                         if stopped is None and stage_name == "verify-all" else 0)
        append_event(
            ledger, event="stage_start", attempt_id=attempt, status="running", argv=command,
            reservation_outcome_event="stage_outcome",
            reserved_seconds=reserved_seconds, deadline_monotonic=start + reserved_seconds,
            reserved_decisions=SMOKE_DECISION_LIMIT if reserve_smoke else 0,
            reserved_prefix_terms=SMOKE_PREFIX_LIMIT if reserve_smoke else replay_prefix,
            stderr=str(stderr), stdout=str(stdout) if stdout is not None else None,
            disk_baseline_bytes=baseline, rss_limit_bytes=maximum_rss, **stage_context,
        )
        if stopped:
            outcome = Outcome("budget_limit", time.monotonic() - start, reason=stopped)
        else:
            worker_options = ["--_worker"]
            if administrative_report:
                worker_options.append("--_administrative-report")
            outcome = supervise(
                [sys.executable, "-m", "fuss_cert", *worker_options, *command],
                stderr=stderr, stdout=stdout, disk_root=Path.cwd(), pass_fds=(lock.fileno(),),
                limits=Limits(
                    deadline=start + reserved_seconds,
                    rss_bytes=maximum_rss,
                    min_free_bytes=0 if is_report else MIN_FREE_DISK_BYTES,
                    max_new_bytes=None if is_report else MAX_NEW_DISK_BYTES,
                    disk_baseline_bytes=baseline,
                ),
            )
        charges = asdict(outcome)
        charges["elapsed_seconds"] = time.monotonic() - start
        if stage_name == "smoke" and stopped is None and outcome.returncode is not None:
            try:
                smoke_record = json.loads(evidence.read_text(encoding="utf-8"))
                for key, limit in (("decisions", SMOKE_DECISION_LIMIT), ("prefix_terms", SMOKE_PREFIX_LIMIT)):
                    count = smoke_record[key]
                    if type(count) is not int or not 0 <= count <= limit:
                        raise ValueError(f"invalid smoke charge {key}")
                    charges[key] = count
            except (OSError, KeyError, ValueError):
                charges.update(decisions=SMOKE_DECISION_LIMIT, prefix_terms=SMOKE_PREFIX_LIMIT,
                               accounting="conservative smoke charge because exact usage was unavailable")
        if stage_name == "verify-all" and stopped is None:
            try:
                if outcome.returncode != 0:
                    raise ValueError("verification exited before recording charges")
                replay_charge = json.loads(evidence.read_text(encoding="utf-8"))["prefix_terms"]
                if type(replay_charge) is not int or not 0 <= replay_charge <= replay_prefix:
                    raise ValueError("invalid verification prefix charge")
                charges["prefix_terms"] = replay_charge
            except (OSError, KeyError, ValueError):
                charges["prefix_terms"] = replay_prefix
                charges["accounting"] = "conservative replay prefix charge because exact usage was unavailable"
        append_event(
            ledger, event="stage_outcome", attempt_id=attempt,
            stderr=str(stderr) if stderr.exists() else None,
            stdout=str(stdout) if stdout is not None and stdout.exists() else None,
            evidence=[str(evidence)] if evidence.is_file() else [],
            **stage_context, **charges,
        )
        if outcome.status != "complete":
            if stderr.exists():
                print(stderr.read_text(encoding="utf-8", errors="replace"), file=sys.stderr, end="")
            print(f"{command[0]}: {outcome.reason}", file=sys.stderr)
            return 1
        if stdout is not None and stdout.exists():
            print(stdout.read_text(encoding="utf-8", errors="replace"), end="")
    return 0
