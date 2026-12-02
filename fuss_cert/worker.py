"""Supervise one local subprocess group with sampled resource limits."""

from contextlib import nullcontext
import ctypes
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from time import monotonic, sleep
from typing import Callable


GIB = 2**30
POLL_SECONDS = 0.1


@dataclass(frozen=True)
class Limits:
    deadline: float
    rss_bytes: int | None = None
    min_free_bytes: int = 0
    max_new_bytes: int | None = None
    disk_baseline_bytes: int | None = None


@dataclass(frozen=True)
class Outcome:
    status: str
    elapsed_seconds: float
    returncode: int | None = None
    peak_rss_bytes: int | None = None
    child_max_rss_bytes: int | None = None
    peak_new_disk_bytes: int | None = None
    reason: str | None = None


def project_bytes(root: Path) -> int:
    """Count regular file bytes without following symlinks."""
    total = 0
    for directory, _, filenames in os.walk(root):
        for name in filenames:
            path = Path(directory) / name
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except FileNotFoundError:
                continue
    return total


def _darwin_group_rss(group: int) -> int:
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    libproc.proc_listpids.argtypes = (
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int,
    )
    libproc.proc_pidinfo.argtypes = (
        ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int,
    )
    proc_pgrp_only = 2
    proc_pidtaskinfo = 4
    pids = (ctypes.c_int * 256)()
    while True:
        size = ctypes.sizeof(pids)
        ctypes.set_errno(0)
        count = libproc.proc_listpids(proc_pgrp_only, group, pids, size)
        if count <= 0 and ctypes.get_errno():
            raise OSError(ctypes.get_errno(), "proc_listpids")
        if count < size:
            break
        pids = (ctypes.c_int * (len(pids) * 2))()

    rss = 0
    for pid in pids[:count // ctypes.sizeof(ctypes.c_int)]:
        # The first two uint64_t fields of proc_taskinfo hold virtual and resident bytes.
        task = (ctypes.c_uint64 * 32)()
        ctypes.set_errno(0)
        size = libproc.proc_pidinfo(pid, proc_pidtaskinfo, 0, task, ctypes.sizeof(task))
        if size >= 2 * ctypes.sizeof(ctypes.c_uint64):
            rss += task[1]
        elif ctypes.get_errno() not in (0, errno.ESRCH):
            raise OSError(ctypes.get_errno(), f"proc_pidinfo({pid})")
    return rss


def _linux_group_rss(group: int) -> int:
    pages = 0
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            process = stat.read_bytes().rsplit(b")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if int(process[2]) == group:
            pages += int(process[21])
    return pages * os.sysconf("SC_PAGE_SIZE")


def _group_rss(group: int) -> int:
    if sys.platform == "darwin":
        return _darwin_group_rss(group)
    if sys.platform.startswith("linux") and Path("/proc/self/stat").is_file():
        return _linux_group_rss(group)
    raise OSError("no process-group RSS sampler for this platform")


def _stop_group(group: int) -> None:
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        pass


def supervise(command: list[str], *, stderr: Path, disk_root: Path, limits: Limits,
              stdout: Path | None = None, pass_fds: tuple[int, ...] = (),
              checkpoint: Callable[[float], None] | None = None) -> Outcome:
    """Sample group RSS and disk every 100 ms and reap the primary worker."""
    start = monotonic()
    if start >= limits.deadline:
        return Outcome("timeout", monotonic() - start, reason="deadline reached before launch")
    if shutil.disk_usage(disk_root).free < limits.min_free_bytes:
        return Outcome("disk_limit", monotonic() - start, reason="free disk below launch minimum")

    baseline = limits.disk_baseline_bytes
    if baseline is None and limits.max_new_bytes is not None:
        baseline = project_bytes(disk_root)
    peak_disk = max(0, project_bytes(disk_root) - baseline) if baseline is not None else None
    if limits.max_new_bytes is not None and peak_disk > limits.max_new_bytes:
        return Outcome("disk_limit", monotonic() - start, reason="project disk growth already exceeds limit",
                       peak_new_disk_bytes=peak_disk)
    if limits.rss_bytes is not None:
        try:
            _group_rss(os.getpgrp())
        except OSError as error:
            return Outcome("monitor_error", monotonic() - start, reason=str(error))

    stderr.parent.mkdir(parents=True, exist_ok=True)
    if stdout is not None:
        stdout.parent.mkdir(parents=True, exist_ok=True)
    with stderr.open("wb") as file, (stdout.open("wb") if stdout else nullcontext()) as output:
        try:
            process = subprocess.Popen(command, stdout=output, stderr=file, start_new_session=True,
                                       pass_fds=pass_fds)
        except OSError as error:
            return Outcome("launch_error", monotonic() - start, reason=str(error))

        peak_rss = None
        child_peak = None
        status = "complete"
        reason = None
        checkpoint_due = start + 1
        try:
            while True:
                pid, wait_status, usage = os.wait4(process.pid, os.WNOHANG)
                if pid:
                    process.returncode = os.waitstatus_to_exitcode(wait_status)
                    child_peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
                    peak_rss = max(peak_rss or 0, child_peak)
                elif limits.rss_bytes is not None:
                    peak_rss = max(peak_rss or 0, _group_rss(process.pid))
                if baseline is not None:
                    peak_disk = max(peak_disk, project_bytes(disk_root) - baseline)

                if monotonic() >= limits.deadline:
                    status, reason = "timeout", "worker deadline reached"
                elif limits.rss_bytes is not None and peak_rss > limits.rss_bytes:
                    status, reason = "rss_limit", "worker RSS exceeds limit"
                elif limits.max_new_bytes is not None and peak_disk > limits.max_new_bytes:
                    status, reason = "disk_limit", "project disk growth exceeds limit"
                elif pid and process.returncode:
                    status, reason = "failed", f"worker exited with status {process.returncode}"
                if pid or reason:
                    break
                if checkpoint is not None and (now := monotonic()) >= checkpoint_due:
                    checkpoint(now - start)
                    checkpoint_due = now + 1
                sleep(min(POLL_SECONDS, max(0, limits.deadline - monotonic())))
        except OSError as error:
            status, reason = "monitor_error", str(error)
        finally:
            _stop_group(process.pid)
            if process.returncode is None:
                _, wait_status, usage = os.wait4(process.pid, 0)
                process.returncode = os.waitstatus_to_exitcode(wait_status)
                child_peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
                peak_rss = max(peak_rss or 0, child_peak)

    return Outcome(status, monotonic() - start, process.returncode, peak_rss, child_peak, peak_disk, reason)
