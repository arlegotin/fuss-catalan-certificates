"""Write a report from the ledger even when no protocol has been frozen."""

from pathlib import Path

from .artifacts import write_text
from .ledger import read_events


def report(results: Path, out: Path) -> None:
    ledger = results / "ledger.jsonl"
    events = read_events(ledger)
    gate_events = [entry for entry in events if "gate" in entry]
    last_gate = gate_events[-1]["gate"] if gate_events else None
    status_events = [entry for entry in gate_events if entry["event"] == "gate"]
    gate_status = status_events[-1] if status_events else {}
    failed_stages = [
        entry for entry in gate_events
        if entry["event"] == "stage_outcome" and entry["status"] != "complete"
    ]
    latest_failure = failed_stages[-1] if failed_stages else {}
    reason = gate_status.get("reason") or latest_failure.get("reason")
    reporting_seconds = sum(entry["elapsed_seconds"] for entry in events if entry.get("phase") == "reporting")
    experimental_seconds = sum(entry["elapsed_seconds"] for entry in events) - reporting_seconds
    evidence = list(dict.fromkeys(
        path for entry in events for path in entry.get("evidence", [])
    ))
    lines = ["# Fuss–Catalan certificate study", ""]
    if last_gate is None:
        lines.append("The ledger contains no gate records.")
    else:
        lines.append(f"Last reached gate: **Gate {last_gate}**.")
    if gate_status:
        lines.append(f"Gate {gate_status['gate']} status: {gate_status['status']}.")
    if reason:
        lines.append(f"Recorded reason: {reason}")

    lines.extend(["", "## Evidence", ""])
    if ledger.exists():
        lines.append(f"- Ledger: `{ledger}`")
    lines.extend(f"- `{path}`" for path in evidence)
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
    write_text(out, "\n".join(lines))
