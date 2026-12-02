"""Write a report from the ledger even when no protocol has been frozen."""

from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import shlex

from .artifacts import require_distinct_paths, write_text
from .ledger import read_events
from .evidence import Evidence, HASH_MANIFEST, VERIFICATION, snapshot_digest, stage_file, study_inputs
from .report_tables import ROUTES, analyze_phases
from .runner import MAX_SOLVER_DECISIONS, MAX_TOTAL_PREFIX_TERMS


MAX_EARLY_REPORT_BYTES = 256 * 1024
STDERR_TAIL_BYTES = 8192
STDERR_LINE_CHARS = 400
SUCCESSFUL_GATE_STATES = {"passed", "complete"}


def _last_stderr_line(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        with path.open("rb") as file:
            length = file.seek(0, os.SEEK_END)
            file.seek(max(0, length - STDERR_TAIL_BYTES))
            tail = file.read(STDERR_TAIL_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""
    for line in reversed(tail.splitlines()):
        line = "".join(character for character in line if character.isprintable()).strip()
        if line:
            suffix = "…" if len(line) > STDERR_LINE_CHARS else ""
            return line[:STDERR_LINE_CHARS].replace("`", "ˋ") + suffix
    return ""


def report(results: Path, out: Path, *, protocol_path: Path | None = None) -> None:
    ledger = results / "ledger.jsonl"
    require_distinct_paths(out, ledger)
    events = read_events(ledger)
    last_gate = max((entry["gate"] for entry in events if "gate" in entry), default=None)
    gates = {entry["gate"]: index for index, entry in enumerate(events) if entry["event"] == "gate"}
    stages = {
        (entry.get("gate"), entry["stage"]): index for index, entry in enumerate(events)
        if entry["event"] == "stage_outcome" and entry["stage"] not in {"report", "verify-all"}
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
        if gate_status.get("reason") and gate_status["status"] not in SUCCESSFUL_GATE_STATES:
            active_stops.append(gate_index)
    blocker = events[max(active_stops)] if active_stops else {}
    reporting = [entry for entry in events if entry.get("phase") == "reporting" or entry.get("gate") == 7]
    reporting_seconds = sum(entry["elapsed_seconds"] for entry in reporting if entry.get("stage") != "report")
    experimental_seconds = sum(entry["elapsed_seconds"] for entry in events
                               if entry.get("phase") != "reporting" and entry.get("gate") != 7)
    latest_evidence = set(gates.values()) | set(stages.values())
    evidence = list(dict.fromkeys(
        item["path"] if isinstance(item, dict) else item
        for index, entry in enumerate(events)
        if entry["event"] in {"gate", "stage_outcome"} and index in latest_evidence
        for item in entry.get("evidence", [])
    ))
    lines = ["# Fuss–Catalan certificate study", ""]
    if last_gate is None:
        lines.append("The ledger contains no gate records.")
    else:
        lines.append(f"Last reached gate: **Gate {last_gate}**.")
    if gate_status:
        lines.append(f"Gate {gate_status['gate']} status: {gate_status['status']}.")
        if gate_status["status"] in SUCCESSFUL_GATE_STATES and gate_status.get("reason"):
            lines.append(f"Gate note: {gate_status['reason']}")
    if blocker.get("reason"):
        lines.append(f"Recorded reason: {blocker['reason']}")
    if blocker.get("stage"):
        start = starts.get(blocker.get("attempt_id"), {})
        command = start.get("argv", [blocker["stage"]])
        lines.append(f"Blocked command: `python -m fuss_cert {shlex.join(command)}`.")
    if blocker.get("stderr"):
        evidence.append(blocker["stderr"])
        diagnostic = _last_stderr_line(Path(blocker["stderr"]))
        if diagnostic:
            lines.append(f"Last stderr line: `{diagnostic}`")

    reader = Evidence(results, events)
    protocol, digest, calibration, phases, _ = study_inputs(reader, protocol_path)
    replay = _load_replay(reader, digest)
    summary = analyze_phases(phases, replay)
    claims = claim_rows(reader.gates, summary, replay)
    tables = out.with_suffix(".tables")
    files = _file_rows(reader, replay)
    for row in summary["phases"]:
        overhead = reader.gates.get({"main": 5, "stress": 6}.get(row["phase"]), {}).get("elapsed_seconds")
        if overhead is not None:
            row["orchestration_seconds"] = overhead
    if phases or replay:
        _write_tables(tables, ledger, summary, claims, files)
    lines += _research_sections(reader, protocol, calibration, summary, replay, claims, files, out, tables)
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
        f"| Route decisions charged | {sum(entry['decisions'] for entry in events)} / {MAX_SOLVER_DECISIONS} |",
        f"| Prefix terms charged | {sum(entry['prefix_terms'] for entry in events)} / {MAX_TOTAL_PREFIX_TERMS} |",
        "",
    ])
    if phases:
        phase_count = sum(row["charged_decisions"] for row in summary["phases"])
        prefix_count = sum(row["charged_prefix_terms"] for row in summary["phases"])
        elapsed = sum(row["charged_seconds"] for row in summary["phases"])
        lines += [
            f"Tuple attempts charged {phase_count} decisions, {prefix_count} prefix terms and {elapsed:.3f} s.",
            "The remaining ledger charges include correctness controls, development, setup and scheduler work.",
        ]
    lines.extend([
        "", "## Reproduction", "",
        "Run the documented commands from the repository root with native Python and pinned dependencies. "
        "Use the fresh output directories in the README for new measurements.",
        f"[Fresh-run commands]({os.path.relpath('README.md', out.parent)}#reproduce-in-fresh-output-directories)", "",
        "To replay the retained study and regenerate the report without timing new cases, run",
        "", "```bash",
        f".venv/bin/python -m fuss_cert verify-all --results {shlex.quote(str(results))}",
        f".venv/bin/python -m fuss_cert report "
        f"{f'--protocol {shlex.quote(str(protocol_path or reader.gates[4]["protocol"]["path"]))} ' if protocol else ''}"
        f"--results {shlex.quote(str(results))} --out {shlex.quote(str(out.with_name(out.stem + '-replayed.md')))}",
        "```", "",
    ])
    content = "\n".join(lines)
    if len(content.encode("utf-8")) > MAX_EARLY_REPORT_BYTES:
        raise ValueError(f"early report exceeds its {MAX_EARLY_REPORT_BYTES}-byte output allowance")
    write_text(out, content)


def _load_replay(reader, digest):
    gate = reader.gates.get(7, {})
    if not gate:
        return {}
    try:
        receipt = gate["evidence"][0]
        record = json.loads(reader.checked(receipt))
        if (record["schema_version"] != 1 or record["status"] != gate["status"]
                or record["protocol_sha256"] != digest or record["ledger_evidence_sha256"] != snapshot_digest(reader.events)):
            raise ValueError("the Gate 7 receipt differs from the current lock or ledger history")
        manifest = reader.results / HASH_MANIFEST
        reader.checked({"path": str(manifest.resolve()), "sha256": record["hash_manifest_sha256"]})
        changed = []
        for row in record["files"]:
            if row["status"] != "verified":
                continue
            try:
                reader.checked({"path": row["path"], "sha256": row["sha256_expected"]})
            except (OSError, ValueError):
                changed.append(row["path"])
        if changed:
            raise ValueError(f"{len(changed)} files differ from their Gate 7 digests")
        return record
    except (KeyError, OSError, TypeError, ValueError) as error:
        reader.errors.append({"scope": "Gate 7 receipt", "reason": str(error)})
        return {"status": "invalid"}


def claim_rows(gates, summary, replay):
    coverage = summary["coverage"]
    main = next((row for row in coverage if row["phase"] == "main" and row["dimension"] == "all"), {})
    outside = next((row for row in coverage if row["phase"] == "main" and row["dimension"] == "domain"
                    and row["value"] == "outside"), {})
    stress = next((row for row in coverage if row["phase"] == "stress" and row["dimension"] == "all"), {})
    disagreement = sum(row["disagreements"] for row in summary["phases"])
    invalid = bool(disagreement or replay.get("status") == "invalid"
                   or any(row["status"] == "invalid" for row in summary["phases"]))
    witness = summary["witnesses"]
    replay_ok = replay.get("status") == "passed"
    stable = not disagreement and replay_ok
    proof = gates.get(1, {}).get("status") in SUCCESSFUL_GATE_STATES
    controls = gates.get(2, {}).get("status") in SUCCESSFUL_GATE_STATES
    complete_main = (stable and bool(main) and main["matched_verified"] == main["scheduled"])
    outside_text = f"{outside['matched_verified']}/{outside['scheduled']} outside-domain cases have matching verified routes." if outside else (
        "Outside-domain coverage requires active replayed original certificates.")
    result = [
        {"claim": "Degree-three real-shape theorem", "status": "supported" if proof else "inconclusive",
         "basis": ("For d=3, 0<s≤5, t>s, 0<p<1/3 and integer b≥0, the shifted order holds exactly "
                   "when L₃≤1. The least tail-admissible shift is the exact W∞ distance."
                   if proof else "Gate 1 proof acceptance was unavailable.")},
        {"claim": "Source reproduction and exact controls", "status": "supported" if controls else "inconclusive",
         "basis": ("The archived source supports binary real gaps and higher-degree integer gaps. The exact "
                   "controls check equality, the remote-tail obstruction, the root reference and forced prefix."
                   if controls else "Gate 2 acceptance was unavailable.")},
        {"claim": "Locked finite extension",
         "status": "falsified" if witness else "supported" if complete_main else "invalid" if invalid else "inconclusive",
         "basis": ("An independently reconstructed, tail-admissible finite reversal refutes sufficiency."
                   if witness else outside_text)},
        {"claim": "Bounded stress", "status": "supported" if stable and stress
         and stress["matched_verified"] == stress["scheduled"] else "inconclusive",
         "basis": (f"{stress['matched_verified']}/{stress['scheduled']} cases have matching verified routes. "
                   "Group C checks ratio shape at fixed shifts without a probability input."
                   if stress else "Separate stress coverage was unavailable.")},
        {"claim": "Paired route comparison", "status": "supported" if stable and summary["pairs"] else "invalid" if invalid else "inconclusive",
         "basis": "Timing estimates apply to the matched independently replayed case and execution pairs."},
        {"claim": "Universality and publication novelty", "status": "inconclusive",
         "basis": "The finite rational matrix leaves general degrees, all real shapes outside the proved subdomain, "
                  "and publication priority open."},
    ]
    return result


def _file_rows(reader, replay):
    files = {row["path"]: row for row in replay.get("files", [])}
    files.update({row["path"]: row for row in reader.files.values()})
    return [*sorted(files.values(), key=lambda row: row["path"]),
            *({"path": row["scope"], "status": "invalid", "reason": row["reason"]}
              for row in (*replay.get("binding_errors", []), *reader.errors))]


def _write_tables(directory, ledger, summary, claims, files):
    tables = {
        "coverage": summary["coverage"], "paired-timings": summary["paired_summary"], "pairs": summary["pairs"],
        "route-status": summary["routes"], "route-metrics": summary["route_metrics"],
        "attempts": summary["attempts"], "proof-branches": summary["proofs"],
        "phases": summary["phases"], "claims": claims, "files": files,
    }
    for name, rows in tables.items():
        out = directory / f"{name}.csv"
        require_distinct_paths(out, ledger)
        if not rows:
            continue
        columns = list(dict.fromkeys(key for row in rows for key in row))
        csv_file = StringIO()
        writer = csv.DictWriter(csv_file, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: json.dumps(val, sort_keys=True) if isinstance(val, (list, dict)) else val
                          for key, val in row.items()} for row in rows)
        write_text(out, csv_file.getvalue())


def _source_lines(reader):
    source = reader.optional_json(stage_file(reader, "source-check", "source/comparison.json"))
    if not source:
        return []
    lines = ["", "## Source reproduction", "",
             "| Archived output | Fields compared | Floating-display changes | Other differences | Bytes equal |",
             "| --- | ---: | ---: | ---: | --- |"]
    counts = Counter()
    for filename, record in source["files"].items():
        differences = Counter(item["classification"] for item in record["differences"])
        counts.update(differences)
        displayed = differences["floating_display"]
        lines.append(f"| {filename} | {record['fields_compared']} | {displayed} | "
                     f"{sum(differences.values()) - displayed} | {record['byte_equal']} |")
    lines += ["", f"The source wrapper recorded {counts['floating_display']:,} binary floating-point "
              f"display differences across both scripts. Exact field comparison "
              f"{'passed' if source['exact_match'] else 'failed'}."]
    return lines


def _hardware_lines(reader, protocol):
    lines = []
    for filename, title in (("environment.json", "Initial inspection"), ("environment-main.json", "Pre-main inspection")):
        path = reader.results / filename
        if filename == "environment.json" and protocol:
            path = reader.path(protocol["environment"]["file"]["path"])
        observation = reader.optional_json(path)
        if not observation:
            continue
        if not lines:
            lines = ["", "## Target and workload", ""]
        python = observation["python"]
        macos = ", ".join(" ".join(line.split()) for line in (observation.get("sw_vers") or "").splitlines())
        workload = observation.get("active_workload") or []
        load = observation.get("load_average")
        power = (observation.get("power") or "").splitlines()
        thermal = (observation.get("thermal") or "").splitlines()
        lines.append(f"- **{title}** at {observation['captured_utc']} measured {observation['chip']}, "
                     f"{python['machine']} Python {python['version'].split()[0]}, "
                     f"{observation['physical_ram_bytes'] / 2**30:.0f} GiB RAM. {macos}. "
                     f"Dependencies {', '.join(python.get('freeze') or [])}. "
                     f"Translation flag {observation.get('translated')}. Load averages {load}. "
                     f"{power[0] + '.' if power else ''} {thermal[0] + '.' if thermal else ''}")
        if workload:
            top = []
            for item in workload[:5]:
                columns = item.split(maxsplit=3)
                if len(columns) == 4:
                    top.append(f"{Path(columns[3]).name} ({columns[1]}%)")
            lines.append(f"  Largest listed CPU observations included {', '.join(top)}. Full process snapshot in `{path}`.")
    if lines:
        lines += ["", "The experiment used one fresh native worker at a time with exact Python integer and rational "
                  "arithmetic and SymPy rational root algebra. Other processes were active on the Mac. "
                  "These timing comparisons describe the observed loads and execution setup."]
    return lines


def _calibration_lines(calibration):
    if not calibration:
        return []
    selection = calibration.get("selection", {})
    lines = ["", "## Calibration and scheduling", "",
             f"The selection was **{selection.get('tier', 'unknown')}** ({selection.get('status', 'unknown')}). "
             "The scheduling estimate used three times each route's worst pilot cost per planned execution. "
             "The 16 ordinary pilots had 120 s ceilings and the separate load-0.99 probe had a 180 s ceiling."]
    maxima = calibration.get("maxima") or {}
    for route in ROUTES:
        observed = maxima.get(route)
        if observed is None:
            rows = [r for r in calibration.get("rows", []) if r["route"] == route and r.get("cold_seconds") is not None]
            if rows:
                chosen = max(rows, key=lambda row: row["cold_seconds"])
                observed = dict(chosen, seconds=chosen["cold_seconds"])
        if observed:
            label = " The load-0.99 pilot drove this route's maximum." if observed.get("calibration_stress") else ""
            lines.append(f"- `{route}` used {observed['case_id']} at {observed['seconds']:.3f} s for projection.{label}")
    for tier, value in selection.get("projections", {}).items():
        seconds = value.get("seconds")
        figures = f"{seconds:.3f} s" if seconds is not None else "unavailable"
        blockers = ", ".join(value.get("failures", [])) or "none"
        lines.append(f"- The {tier} projection was {figures}. Failing limits were {blockers}.")
    if selection.get("tier") == "stop" and not calibration.get("correctness_failures") and not calibration.get("counterexamples"):
        lines += ["", "Confirmation was withheld under the predeclared scheduling rule. "
                  "The projection alone leaves practical feasibility of unrun matrix cases undetermined."]
    return lines


def _research_sections(reader, protocol, calibration, summary, replay, claims, files, out, tables):
    lines = ["", "## Claim verdicts", "", "| Claim | Verdict | Basis |", "| --- | --- | --- |"]
    lines.extend(f"| {row['claim']} | {row['status']} | {row['basis']} |" for row in claims)
    if len(reader.gates) > 1:
        lines += ["", "## Gate outcomes", "", "| Gate | Status | Phase outcome |", "| --- | --- | --- |"]
        lines.extend(f"| {number} | {gate['status']} | {gate.get('phase_status') or ''} |"
                     for number, gate in sorted(reader.gates.items()))
    try:
        lines += _source_lines(reader)
        lines += _hardware_lines(reader, protocol)
    except (KeyError, OSError, TypeError, ValueError) as error:
        lines += ["", f"Source or environment metadata could not be read. {error}"]
    if reader.gates.get(1, {}).get("status") in SUCCESSFUL_GATE_STATES:
        lines.extend(["", "The continuum derivation uses the degree-three recurrence sign and mass normalization. "
                      "Prior-art scope and the finite-instance construction are recorded with the proof.",
                      f"[Proof]({os.path.relpath('derivation.md', out.parent)}) · "
                      f"[Prior-art scope]({os.path.relpath('docs/blueprint.md', out.parent)}"
                      "#24-closest-prior-art-and-contribution-boundary)"])
    if reader.gates.get(2, {}).get("status") in SUCCESSFUL_GATE_STATES:
        lines.extend(["", "The remote-tail control found its first reversal at nonnegative-count threshold 616. "
                      "A scan through 100 passed earlier thresholds. The separate forced-fallback controls exercised exact finite prefix certification. "
                      "The last full unit preflight passed 89 tests for the retained experiment. Subsequent synthetic checks "
                      "and the offline replay used zero new order decisions."])

    lines += _calibration_lines(calibration)
    if protocol:
        lines += ["", "## Locked scope", "",
                  f"The {protocol['tier']} tier was frozen at commit `{protocol['git']['commit']}`. "
                  f"The measured core stayed at SHA-256 `{protocol['measured_code_sha256']}`. "
                  "The two routes started from the same exact cases with fresh independent workers."]
    if summary["phases"]:
        lines += ["", "## Coverage and outcomes", "",
                  "| Phase | Base cases | Scheduled | Attempted executions | Repeats scheduled | Verified active | Exact disagreements | Decisions | Tuple s |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in summary["phases"]:
            lines.append(f"| {row['phase']} ({row['status']}) | {row['scheduled_cases']} | "
                         f"{row['scheduled_executions']} | {row['attempted_executions']} | {row['repeat_executions']} | "
                         f"{row['verified_active']} | {row['disagreements']} | {row['charged_decisions']} | "
                         f"{row['charged_seconds']:.3f} |")
        lines += ["", "Each base case enters coverage once through its original executions. Repeated executions "
                  "add timing observations. All attempts and their charges stay in the tables, including replacements "
                  "and their superseded attempts."]
        for row in summary["coverage"]:
            if ((row["phase"] == "main" and row["dimension"] in {"domain"})
                    or row["phase"] == "stress" and row["dimension"] == "stress_group"):
                lines.append(f"- {row['phase']} {row['value']} had {row['matched_verified']}/{row['scheduled']} "
                             f"matched independently verified base cases.")
        adjusted = [row for row in summary["phases"] if "orchestration_seconds" in row]
        if adjusted:
            overhead = ", ".join(f"{row['phase']} {row['orchestration_seconds']:.3f} s" for row in adjusted)
            lines.append(f"- Recorded phase orchestration in addition to the tuple totals was {overhead}.")
    lines += _stress_lines(summary)
    issues = [row for row in summary["attempts"] if row["attempt_status"] != "complete"]
    if issues:
        breakdown = Counter(row["attempt_status"] for row in issues)
        lines.append(f"- Attempt and missing-work statuses include {', '.join(f'{k} {v}' for k, v in sorted(breakdown.items()))}.")
    if summary["witnesses"]:
        witness = summary["witnesses"][0]
        lines += ["", "## Independently replayed finite witness", "",
                  f"The smallest observed threshold was k={witness['witness_k']} at shift {witness['shift']} "
                  f"for exact case `{witness['case_id']}` on `{witness['route']}`. "
                  f"The replay method was `{witness['method']}`. [Witness certificate]({witness['path']})"]
    if summary["shape_failures"]:
        lines += ["", f"An independently replayed failure of the one-trough mechanism occurred on "
                  f"{len(summary['shape_failures'])} original route executions. See the shape branch rows."]
    timing = [row for row in summary["paired_summary"] if row["case_id"] == "all" and row["metric"] == "cold_seconds"
              and row[f"{ROUTES[0]}_n"]]
    if timing:
        lines += ["", "## Paired timing", "",
                  "| Sample | Pairs | Descartes cold s median [range] | Root cold s median [range] | Root / Descartes median |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for row in timing:
            values = [f"{row[f'{r}_median']:.4f} [{row[f'{r}_min']:.4f}, {row[f'{r}_max']:.4f}]" for r in ROUTES]
            ratio = row["root_over_descartes_median"]
            lines.append(f"| {row['sample']} | {row['matched_pairs']} | {values[0]} | {values[1]} | "
                         f"{f'{ratio:.3f}' if ratio is not None else 'unavailable'} |")
        lines += [
            "", "Cold time includes worker launch, imports, computation, replay and teardown. Raw inner time includes "
            "the root child startup and import. Adjusted core subtracts observed root-child launch-to-SymPy-import time "
            "and retains subsequent isolation, communication and verification. Component totals and both RSS "
            "observations are in the tables. Group RSS was sampled every 100 ms and may miss brief peaks. "
            "Native wait4 RSS is the primary worker high-water observation in bytes on macOS.", "",
            "Timed pairs require matching independently replayed results. Failed, invalidated and unmatched attempts "
            "retain their costs. Timings below 10 ms are flagged because the measurement protocol cannot support a "
            "precise speedup at that scale.",
        ]
        for row in timing:
            lines.append(f"- {row['sample'].capitalize()} had {row[f'{ROUTES[0]}_inner_below_10ms']} Descartes and "
                         f"{row[f'{ROUTES[1]}_inner_below_10ms']} root raw inner times below 10 ms. "
                         f"Attempt failures were {row[f'{ROUTES[0]}_failures']} and {row[f'{ROUTES[1]}_failures']}, "
                         f"with {row[f'{ROUTES[0]}_unattempted']} and {row[f'{ROUTES[1]}_unattempted']} unattempted.")
    lines += _timing_components(summary)
    if replay:
        verified = sum(item["status"] == "verified" for item in replay.get("attempts", {}).values())
        lines += ["", "## Offline verification", "",
                  f"Gate 7 status is **{replay['status']}**. Independent replay checked all certificates in "
                  f"{verified} complete tuple attempts. The replay charged {replay.get('decisions', 0)} "
                  f"new order decisions and {replay.get('prefix_terms', 0)} prefix terms. "
                  "The verification watchdog had a 40-minute reserve."]
        if replay.get("unreplayed"):
            lines.append(f"The receipt lists {len(replay['unreplayed'])} attempts or control sets without a finished replay.")
        if files:
            lines.append(f"The file table records {sum(r['status'] == 'verified' for r in files)} verified digests "
                         f"and {sum(r['status'] == 'invalid' for r in files)} file or binding errors.")
    if (replay.get("status") == "passed" and any(row["claim"] == "Locked finite extension"
        and row["status"] == "supported" for row in claims) and not summary["witnesses"]):
        lines += ["", "The measured full-tier and stress coverage fit the observed budgets. "
                  "The two near-boundary workloads above support exact-power cost as a local bottleneck. "
                  "The study leaves wider or critical-limit cases open.", "",
                  "The next scientific step is to seek a parameter-uniform sign argument beyond the degree-three "
                  "subdomain using the recorded one-trough certificates as finite guides."]
    if summary["phases"] or replay:
        prefix = os.path.relpath(tables, out.parent)
        labels = (("coverage", "Coverage by degree, shape, load and domain"),
                  ("attempts", "Every attempt and unattempted execution"),
                  ("phases", "Phase outcomes and charges"), ("route-status", "Route status counts"),
                  ("proof-branches", "Exact decision branches, roots and cutoffs"),
                  ("route-metrics", "Route time components, bit growth and RSS"),
                  ("paired-timings", "Paired medians and ranges by repeat stratum"),
                  ("pairs", "Exact matched timing pairs"), ("claims", "Claim verdicts"),
                  ("files", "File hashes and binding outcomes"))
        lines += ["", "## Tables", ""]
        lines.extend(f"- [{label}]({prefix}/{name}.csv)" for name, label in labels
                     if (tables / f"{name}.csv").is_file())
    return lines


def _stress_lines(summary):
    probability = [row for row in summary["attempts"] if row["active"] and row["replay_status"] == "verified"
                   and row["kind"] == "probability" and row["d"] == 16]
    probe = [row for row in probability if row["phase"] == "calibration" and row["load"] == "99/100"]
    adverse = [row for row in probability if row["phase"] == "stress" and row["group"] == "B"]
    lines = []
    if probe or adverse:
        lines = ["", "### Exact-power workloads", ""]
        for group, rows in (("The degree-16 load-0.99 calibration probe", probe),
                            ("The degree-16 small-gap Group B stress case", adverse)):
            if not rows:
                continue
            first = rows[0]
            lines.append(f"- {group} used s={first['s']}, gap={first['gap']}, load={first['load']} "
                         f"and reached b={first['shifts'][1]}.")
            for row in rows:
                lines.append(f"  `{row['route']}` took {row['cold_seconds']:.3f} s cold, including "
                             f"{row['search_seconds']:.3f} s in shift search and {row['verification_seconds']:.3f} s "
                             f"in verification. Peak visible integer size was {row['peak_integer_bits']:,} bits.")
        if probe and adverse:
            lines.append("The high-load pilot drove the projection. The later small-gap case had a larger rational "
                         "exponent denominator and lower load, and exact powering made its observed search materially slower.")
    shape = [row for row in summary["proofs"] if row["phase"] == "stress" and row["active"]
             and row["kind"] == "shape_only" and row["replay_status"] == "certified_true_shape"]
    if shape:
        lines += ["", f"Group C replayed {len(shape)} true one-trough decisions at the two fixed shifts. "
                  f"{sum(row['constant_sign'] == -1 for row in shape)} had D(0)<0. "
                  f"{sum(row['proof'] == 'descartes' and row['variations'] == 1 for row in shape)} "
                  "Descartes proofs had exactly one variation. These are ratio-shape evaluations without a probability."]
    return lines


def _timing_components(summary):
    selected = [row for row in summary["paired_summary"] if row["case_id"] == "all"
                and row["metric"] in {"startup_seconds", "inner_seconds", "core_seconds", "verification_seconds"}
                and row[f"{ROUTES[0]}_n"]]
    if not selected:
        return []
    lines = ["", "| Sample | Metric | Pairs with metric | Descartes median s | Root median s |",
             "| --- | --- | ---: | ---: | ---: |"]
    for row in selected:
        lines.append(f"| {row['sample']} | {row['metric']} | {row[f'{ROUTES[0]}_n']} | "
                     f"{row[f'{ROUTES[0]}_median']:.4f} | {row[f'{ROUTES[1]}_median']:.4f} |")
    return lines
