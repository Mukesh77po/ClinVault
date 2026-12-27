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
    args = parser.parse_args()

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
