"""Command-line interface: `spotlight-lab doctor` (T0-02)."""

from __future__ import annotations

import argparse
import json
import sys

from . import DEFAULT_VOLUME
from .doctor import collect_report, exit_code_for


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotlight-lab",
        description="Spotlight Lab research harness (Phase 0 baseline).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser(
        "doctor",
        help="Diagnose the research environment (OS/Python/CLIs/volume).",
    )
    doctor.add_argument(
        "--volume",
        default=DEFAULT_VOLUME,
        help=f"Research volume path (default: {DEFAULT_VOLUME}).",
    )
    doctor.add_argument(
        "--format",
        choices=("json", "text"),
        default="json",
        help="Output format (default: json).",
    )
    return parser


def format_text(report: dict) -> str:
    lines = [f"ok: {report['ok']}"]
    lines.append(
        f"python: {report['python']['version']} "
        f"({'OK' if report['python']['meets_requirement'] else 'NG'})"
    )
    lines.append(
        f"os: {report['os']['system']} {report['os']['mac_version']} "
        f"(build {report['os']['build']})"
    )
    for name, info in report["cli"].items():
        state = info.get("path") or "missing"
        lines.append(f"{name}: {state}")
    vol = report["volume"]
    lines.append(
        f"volume {vol['path']}: "
        f"mounted={vol['mounted']} readable={vol['readable']}"
    )
    for name, info in report["optional"].items():
        lines.append(f"{name} (optional): {info.get('status')}")
    for issue in report["issues"]:
        lines.append(f"[{issue['code']}] {issue['reason']}")
        lines.append(f"  -> {issue['hint']}")
    return "\n".join(lines) + "\n"


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "doctor":
        report = collect_report(volume=args.volume)
        if args.format == "json":
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            sys.stdout.write(format_text(report))
        return exit_code_for(report)
    raise AssertionError(f"unhandled command: {args.command}")  # pragma: no cover


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))


if __name__ == "__main__":
    main()
