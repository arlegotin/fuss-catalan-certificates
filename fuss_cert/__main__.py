"""Command line entry point for the certificate study."""

import argparse
from pathlib import Path
import sys
from zipfile import BadZipFile

from .artifacts import require_distinct_paths, write_json
from .derivations import EVIDENCE_FILENAME, derive
from .report import report
from .run import inspect_target, supervise_stage
from .source import stage_inputs


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="python -m fuss_cert")
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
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

    report_cmd = commands.add_parser("report", help="write the study status from the ledger")
    report_cmd.add_argument("--results", type=Path, required=True)
    report_cmd.add_argument("--out", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        if not args._worker:
            if args.command == "stage":
                return supervise_stage(argv, results=args.provenance.parent, evidence=args.provenance)
            if args.command == "inspect":
                return supervise_stage(argv, results=args.out.parent, evidence=args.out)
            if args.command == "derive":
                return supervise_stage(argv, results=args.results, evidence=args.out / EVIDENCE_FILENAME)
            return supervise_stage(argv, results=args.results, evidence=args.out)

        if args.command == "stage":
            require_distinct_paths(args.provenance, args.provenance.parent / "ledger.jsonl")
            write_json(args.provenance, stage_inputs(args.docs, args.out))
        elif args.command == "inspect":
            inspect_target(args.out, host_record=args.host_record)
        elif args.command == "derive":
            require_distinct_paths(args.out / EVIDENCE_FILENAME, args.results / "ledger.jsonl")
            derive(args.out)
        else:
            report(args.results, args.out)
    except (OSError, ValueError, BadZipFile) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
