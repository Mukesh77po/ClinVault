from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from .pipeline import InputError, run_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m clinvault")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="normalize the four clinical CSV files")
    run.add_argument("--data", required=True, type=Path, help="folder containing the four CSV files")
    run.add_argument("--out", required=True, type=Path, help="new or empty output folder")
    run.add_argument(
        "--as-of",
        type=dt.date.fromisoformat,
        default=dt.date.today(),
        help="reject future dates relative to YYYY-MM-DD (default: today)",
    )
    run.add_argument(
        "--no-date-shift",
        action="store_true",
        help="disable the default patient-specific date shift",
    )
    serve = commands.add_parser("serve", help="serve aggregate queries over a normalized database")
    serve.add_argument("--db", required=True, type=Path, help="path to clinvault.duckdb")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    canary = commands.add_parser("canary", help="run the synthetic privacy leak check")
    canary.add_argument("--data", required=True, type=Path, help="folder containing the four CSV files")
    canary.add_argument(
        "--as-of",
        type=dt.date.fromisoformat,
        default=dt.date.today(),
        help="reject future dates relative to YYYY-MM-DD (default: today)",
    )
    verify = commands.add_parser(
        "verify",
        help="compare plain-Python raw-data computation with both engine modes",
    )
    verify.add_argument("--data", required=True, type=Path, help="folder containing the four CSV files")
    verify.add_argument("--out", required=True, type=Path, help="directory for verification.json")
    verify.add_argument(
        "--as-of",
        type=dt.date.fromisoformat,
        default=dt.date.today(),
        help="reject future dates relative to YYYY-MM-DD (default: today)",
    )
    args = parser.parse_args()

    if args.command == "verify":
        from .verify import VerificationError, verify_research_result

        try:
            report = verify_research_result(args.data, args.out, args.as_of)
        except VerificationError as exc:
            print(f"ClinVault verification failed: {exc}", file=sys.stderr)
            return 1
        if report["answer_suppressed"]:
            print("Independent Python matches both engine modes; answer is suppressed.")
        else:
            print(
                "Independent Python matches both engine modes. "
                f"Research answer: {report['research_answer']}."
            )
        print(f"Verification report: {args.out / 'verification.json'}")
        return 0

    if args.command == "canary":
        from .canary import CanaryError, run_privacy_canary

        try:
            report = run_privacy_canary(args.data, args.as_of)
        except CanaryError as exc:
            print(f"ClinVault canary failed: {exc}", file=sys.stderr)
            return 1
        print(
            "ClinVault canary passed: "
            f"{report['canaries_scanned']} markers scanned across "
            f"{report['files_scanned']} output files and "
            f"{report['database_text_columns_scanned']} database text columns."
        )
        return 0

    if args.command == "serve":
        try:
            import uvicorn

            from .api import create_app

            uvicorn.run(
                create_app(args.db),
                host=args.host,
                port=args.port,
                access_log=False,
            )
        except (OSError, RuntimeError):
            print("ClinVault API could not start.", file=sys.stderr)
            return 2
        return 0

    try:
        summary = run_pipeline(
            args.data,
            args.out,
            args.as_of,
            shift_dates=not args.no_date_shift,
        )
    except (InputError, OSError, RuntimeError) as exc:
        # Errors are deliberately kept free of source values and patient identifiers.
        print(f"ClinVault stopped: {exc}", file=sys.stderr)
        return 2
    except Exception:
        # Third-party/parser exceptions can contain input fragments; do not print them.
        print(
            "ClinVault stopped because of an internal processing error; "
            "source values were not written to the error message.",
            file=sys.stderr,
        )
        return 2

    print(
        "ClinVault completed: "
        f"{summary['totals']['accepted']} accepted, "
        f"{summary['totals']['rejected']} rejected, "
        f"{summary['totals']['removed']} removed."
    )
    print(f"Aggregate report: {args.out / 'run_summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
