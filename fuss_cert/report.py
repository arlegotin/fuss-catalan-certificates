"""Write a report from the ledger even when no protocol has been frozen."""

from pathlib import Path
import shlex

from .artifacts import require_distinct_paths, write_text
from .ledger import read_events


MAX_EARLY_REPORT_BYTES = 256 * 1024


def report(results: Path, out: Path) -> None:
    ledger = results / "ledger.jsonl"
    require_distinct_paths(out, ledger)
    events = read_events(ledger)
    last_gate = max((entry["gate"] for entry in events if "gate" in entry), default=None)
    gates = {entry["gate"]: index for index, entry in enumerate(events) if entry["event"] == "gate"}
    stages = {
        (entry.get("gate"), entry["stage"]): index for index, entry in enumerate(events)
        if entry["event"] == "stage_outcome" and entry["stage"] != "report"
    }
    starts = {
        entry["attempt_id"]: entry for entry in events if entry["event"] == "stage_start"
    }
    gate_index = gates.get(last_gate)
    gate_status = events[gate_index] if gate_index is not None else {}
    active_stops = [
        index for (gate, _), index in stages.items()
        if gate == last_gate and events[index]["status"] != "complete"
    ]
    if gate_index is not None:
        active_stops = [index for index in active_stops if index > gate_index]
        if gate_status.get("reason"):
            active_stops.append(gate_index)
    blocker = events[max(active_stops)] if active_stops else {}
    reporting_seconds = sum(entry["elapsed_seconds"] for entry in events if entry.get("phase") == "reporting")
    experimental_seconds = sum(entry["elapsed_seconds"] for entry in events) - reporting_seconds
    latest_evidence = set(gates.values()) | set(stages.values())
    evidence = list(dict.fromkeys(
        path for index, entry in enumerate(events)
        if entry["event"] not in ("gate", "stage_outcome") or index in latest_evidence
        for path in entry.get("evidence", [])
    ))
    lines = ["# Fuss–Catalan certificate study", ""]
    if last_gate is None:
        lines.append("The ledger contains no gate records.")
    else:
        lines.append(f"Last reached gate: **Gate {last_gate}**.")
    if gate_status:
        lines.append(f"Gate {gate_status['gate']} status: {gate_status['status']}.")
    if blocker.get("reason"):
        lines.append(f"Recorded reason: {blocker['reason']}")
    if blocker.get("stage"):
        start = starts.get(blocker.get("attempt_id"), {})
        command = start.get("argv", [blocker["stage"]])
        lines.append(f"Blocked command: `python -m fuss_cert {shlex.join(command)}`.")
    if blocker.get("stderr"):
        evidence.append(blocker["stderr"])

    lines.extend(["", "## Evidence", ""])
    if ledger.exists():
        lines.append(f"- Ledger: `{ledger}`")
    lines.extend(f"- `{path}`" for path in dict.fromkeys(evidence))
    if not ledger.exists():
        lines.append("No ledger was available.")

    lines.extend([
        "", "## Charges", "",
        "| Measure | Total |",
        "| --- | ---: |",
        f"| Experimental seconds charged | {experimental_seconds:.3f} |",
        f"| Reporting seconds charged | {reporting_seconds:.3f} |",
        f"| Route decisions charged | {sum(entry['decisions'] for entry in events)} |",
        f"| Prefix terms charged | {sum(entry['prefix_terms'] for entry in events)} |",
        "",
    ])
    content = "\n".join(lines)
    if len(content.encode("utf-8")) > MAX_EARLY_REPORT_BYTES:
        raise ValueError(f"early report exceeds its {MAX_EARLY_REPORT_BYTES}-byte output allowance")
    write_text(out, content)
