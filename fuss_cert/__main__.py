"""Command line entry point for the certificate study."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys
from time import monotonic
from zipfile import BadZipFile

from .artifacts import require_distinct_paths, write_json
from .confirmation import MANIFEST, freeze_protocol, run_phase
from .controls import SMOKE_EVIDENCE, smoke
from .derivations import EVIDENCE_FILENAME, derive
from .report import report
from .evidence import VERIFICATION, verify_all
from .ledger import append_event, read_events
from .protocol import CALIBRATION_EVIDENCE
from .run import calibrate, inspect_target, supervise_stage
from .source import SOURCE_COMPARISON, require_source_assertions, source_check, stage_inputs


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="python -m fuss_cert")
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_administrative-report", action="store_true", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)

    stage = commands.add_parser("stage", help="verify and copy the original inputs")
    stage.add_argument("--docs", type=Path, default=Path("docs"))
    stage.add_argument("--out", type=Path, default=Path("inputs"))
    stage.add_argument("--provenance", type=Path, default=Path("results/provenance.json"))

    inspect = commands.add_parser("inspect", help="capture the target environment")
    inspect.add_argument("--out", type=Path, required=True)
    inspect.add_argument("--host-record", type=Path)

    derive_cmd = commands.add_parser("derive", help="replay the Gate 1 polynomial identities")
    derive_cmd.add_argument("--out", type=Path, required=True)
    derive_cmd.add_argument("--results", type=Path, default=Path("results"))

    source_cmd = commands.add_parser("source-check", help="reproduce and compare the archived outputs")
    source_cmd.add_argument("--package", type=Path, required=True)
    source_cmd.add_argument("--out", type=Path, required=True)

    smoke_cmd = commands.add_parser("smoke", help="run the fixed correctness controls")
    smoke_cmd.add_argument("--config", type=Path, required=True)
    smoke_cmd.add_argument("--out", type=Path, required=True)

    calibration_cmd = commands.add_parser("calibrate", help="measure the fixed pilot and select the affordable tier")
    calibration_cmd.add_argument("--config", type=Path, required=True)
    calibration_cmd.add_argument("--out", type=Path, required=True)
    calibration_cmd.add_argument("--results", type=Path)

    freeze_cmd = commands.add_parser("freeze", help="freeze the checked calibration and confirmation schedule")
    freeze_cmd.add_argument("--config", type=Path, required=True)
    freeze_cmd.add_argument("--calibration", type=Path, required=True)
    freeze_cmd.add_argument("--out", type=Path, required=True)

    run_cmd = commands.add_parser("run", help="run or resume an exact frozen phase")
    run_cmd.add_argument("--protocol", type=Path, required=True)
    run_cmd.add_argument("--phase", choices=("main", "stress"), required=True)
    run_cmd.add_argument("--out", type=Path, required=True)

    verification_cmd = commands.add_parser("verify-all", help="independently replay retained certificate evidence")
    verification_cmd.add_argument("--results", type=Path, required=True)

    report_cmd = commands.add_parser("report", help="write the study status from the ledger")
    report_cmd.add_argument("--protocol", type=Path)
    report_cmd.add_argument("--results", type=Path, required=True)
    report_cmd.add_argument("--out", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "freeze":
            try:
                result = freeze_protocol(args.config, args.calibration, args.out)
            except (KeyError, RuntimeError, TypeError) as error:
                raise ValueError(f"unusable freeze evidence ({error})") from error
            print(f"Froze the {result['tier']} protocol at {args.out}")
            return 0
        if args.command == "run":
            try:
                result = run_phase(args.protocol, args.phase, args.out)
            except (KeyError, RuntimeError, TypeError) as error:
                raise ValueError(f"unable to run the locked phase ({error})") from error
            print(f"{args.phase}: {result['status']}. Manifest saved to {args.out / MANIFEST}")
            if result["reason"]:
                print(result["reason"])
            return 0 if result["status"] in {"complete", "counterexample"} else 1
        if args.command == "calibrate":
            ledger = args.results / "ledger.jsonl" if args.results is not None else None
            try:
                result = calibrate(args.config, args.out, ledger=ledger)
            except (KeyError, TypeError) as error:
                raise ValueError(f"unusable calibration configuration or evidence ({error})") from error
            decision = result["selection"]
            print(f"Calibration selected {decision['tier']} ({decision['status']}). "
                  f"Evidence saved to {args.out / CALIBRATION_EVIDENCE}")
            return 0
        if args.command == "source-check":
            require_source_assertions(sys.flags.optimize, os.environ.get("PYTHONOPTIMIZE", ""))
            evidence = args.out / SOURCE_COMPARISON
        elif args.command == "smoke":
            evidence = args.out / SMOKE_EVIDENCE
        if args.command in ("source-check", "smoke"):
            require_distinct_paths(evidence, args.out.parent / "ledger.jsonl")
            if evidence.exists() or evidence.is_symlink():
                raise ValueError(f"{evidence}: use a new output directory to preserve the preceding run")
            if not args._worker:
                return supervise_stage(argv, results=args.out.parent, evidence=evidence)

        if not args._worker:
            if args.command == "stage":
                return supervise_stage(argv, results=args.provenance.parent, evidence=args.provenance)
            if args.command == "inspect":
                return supervise_stage(argv, results=args.out.parent, evidence=args.out)
            if args.command == "derive":
                return supervise_stage(argv, results=args.results, evidence=args.out / EVIDENCE_FILENAME)
            evidence = args.results / VERIFICATION if args.command == "verify-all" else args.out
            status = supervise_stage(argv, results=args.results, evidence=evidence)
            if args.command == "verify-all" and status == 0:
                ledger = args.results / "ledger.jsonl"
                latest = next(row for row in reversed(read_events(ledger))
                              if row["event"] == "gate" and row["gate"] == 7)
                print(f"Evidence replay {latest['status']}. Receipt saved to {evidence}")
                return int(latest["status"] == "invalid")
            return status

        if args.command == "stage":
            require_distinct_paths(args.provenance, args.provenance.parent / "ledger.jsonl")
            write_json(args.provenance, stage_inputs(args.docs, args.out))
        elif args.command == "inspect":
            inspect_target(args.out, host_record=args.host_record)
        elif args.command == "derive":
            require_distinct_paths(args.out / EVIDENCE_FILENAME, args.results / "ledger.jsonl")
            derive(args.out)
        elif args.command == "source-check":
            source_report = source_check(args.package, args.out)
            if not source_report["exact_match"]:
                raise ValueError(f"source reproduction discrepancy recorded in {evidence}")
            print(f"Source comparison recorded in {evidence}")
        elif args.command == "smoke":
            smoke_report = smoke(args.config, args.out)
            if not smoke_report["verified"]:
                raise ValueError(f"correctness control failed, see {evidence}")
            print(f"Correctness controls recorded in {evidence}")
        elif args.command == "verify-all":
            ledger = args.results / "ledger.jsonl"
            attempt = next((row for row in reversed(read_events(ledger))
                            if row["event"] == "stage_start" and row.get("stage") == "verify-all"), {})
            deadline = max(monotonic(), attempt.get("deadline_monotonic", monotonic()) - 1)
            replay = verify_all(args.results, deadline=deadline)
            receipt = args.results / VERIFICATION
            append_event(ledger, event="gate", gate=7, phase="reporting", status=replay["status"],
                         reason={"passed": "Retained proofs independently replayed.",
                                 "invalid": "One or more evidence checks failed independent replay.",
                                 "inconclusive": "Some evidence could not be independently replayed."}[replay["status"]],
                         evidence=[{"path": str(receipt), "sha256": sha256(receipt.read_bytes()).hexdigest()}])
        else:
            report(args.results, args.out, protocol_path=args.protocol, administrative=args._administrative_report)
    except (OSError, ValueError, BadZipFile) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
