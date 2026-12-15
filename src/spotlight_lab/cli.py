"""Command-line interface: `spotlight-lab doctor` (T0-02) + `probe` (T1)."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

from . import DEFAULT_VOLUME, __version__
from .doctor import collect_report, exit_code_for

CORPUS_DIRNAME = "corpus"


def default_corpus_root(volume: str = DEFAULT_VOLUME) -> str:
    return str(Path(volume) / CORPUS_DIRNAME)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotlight-lab",
        description="Spotlight Lab research harness (Phase 1 probe).",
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
    probe = sub.add_parser(
        "probe",
        help="Phase 1A black-box probes (fixtures/coverage/run).",
    )
    probe_sub = probe.add_subparsers(dest="probe_command", required=True)
    mk = probe_sub.add_parser(
        "make-fixtures",
        help="Generate deterministic fixtures under the corpus root.",
    )
    mk.add_argument("--root", default=default_corpus_root(),
                    help="Corpus root (default: <volume>/corpus).")
    mk.add_argument("--seed", type=int, default=None,
                    help="Fixture seed (default: FIXTURE_SEED).")
    mk.add_argument("--members", default="datasets/probe_corpus_members.json",
                    help="Where to write the member table (Spotlight-independent).")
    cov = probe_sub.add_parser(
        "coverage",
        help="Poll mdfind until coverage converges or timeout.",
    )
    cov.add_argument("--root", default=default_corpus_root())
    cov.add_argument("--members", default="datasets/probe_corpus_members.json")
    cov.add_argument("--interval", type=float, default=5.0)
    cov.add_argument("--timeout", type=float, default=180.0)
    cov.add_argument("--out", default=None,
                     help="Write coverage JSON here (default: stdout).")
    run = probe_sub.add_parser(
        "run",
        help="Run probe cases and save tables + ledger to --out-dir.",
    )
    run.add_argument("--root", default=default_corpus_root())
    run.add_argument("--members", default="datasets/probe_corpus_members.json")
    run.add_argument("--probe",
                     choices=("attrs", "match", "boolean", "text",
                              "stability", "all"),
                     default="all")
    run.add_argument("--repeats", type=int, default=10)
    run.add_argument("--interval", type=float, default=5.0)
    run.add_argument("--timeout", type=float, default=180.0)
    run.add_argument("--out-dir", default="results/probe-local")
    lst = probe_sub.add_parser(
        "list",
        help="List probe case IDs without executing them.",
    )
    lst.add_argument("--probe",
                     choices=("attrs", "match", "boolean", "text",
                              "stability", "all"),
                     default="all")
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
    if args.command == "probe":
        return run_probe(args)
    raise AssertionError(f"unhandled command: {args.command}")  # pragma: no cover


def _select_cases(name: str) -> list:
    from . import probe as probe_mod
    builders = {
        "attrs": probe_mod.build_attribute_cases,
        "match": probe_mod.build_match_cases,
        "boolean": probe_mod.build_boolean_cases,
        "text": probe_mod.build_text_cases,
        "stability": probe_mod.build_stability_queries,
    }
    if name == "all":
        return probe_mod.build_all_cases()
    return builders[name]()


def run_probe(args) -> int:
    from . import fixtures, probe as probe_mod
    if args.probe_command == "list":
        for case in _select_cases(args.probe):
            print(f"{case.id}\t{case.group}\t{case.description}")
        return 0
    if args.probe_command == "make-fixtures":
        seed = args.seed if args.seed is not None else fixtures.FIXTURE_SEED
        members = fixtures.write_corpus(args.root, seed)
        out = fixtures.write_members_table(members, args.members)
        print(json.dumps({
            "root": args.root,
            "seed": seed,
            "spec_digest": members["spec_digest"],
            "file_count": members["file_count"],
            "members": str(out),
        }, indent=2, ensure_ascii=False))
        return 0
    if args.probe_command == "coverage":
        members = fixtures.load_members_table(args.members)
        result = probe_mod.measure_coverage(
            args.root, members,
            interval_s=args.interval, timeout_s=args.timeout)
        text = json.dumps(result, indent=2, ensure_ascii=False)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0 if result["converged"] else 1
    if args.probe_command == "run":
        return run_probe_campaign(args)
    raise AssertionError(f"unhandled probe command: {args.probe_command}")


def run_probe_campaign(args) -> int:
    from . import fixtures, probe as probe_mod
    root = Path(args.root)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    members = fixtures.load_members_table(args.members)
    try:
        build = subprocess.run(
            ["sw_vers", "-buildVersion"],
            capture_output=True, text=True, timeout=10,
        )
        os_build = build.stdout.strip() if build.returncode == 0 else "unknown"
    except (OSError, subprocess.SubprocessError):
        os_build = "unknown"
    coverage = probe_mod.measure_coverage(
        root, members, interval_s=args.interval, timeout_s=args.timeout)
    (out_dir / "coverage.json").write_text(
        json.dumps(coverage, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    meta = {
        "spotlight_lab_version": __version__,
        "os_build": os_build,
        "mac_version": platform.mac_ver()[0] or "unknown",
        "python": platform.python_version(),
        "interface": "mdfind -onlyin CLI",
        "seed": members["seed"],
        "spec_digest": members["spec_digest"],
        "probe": args.probe,
        "repeats": args.repeats,
        "coverage": coverage["coverage"],
        "coverage_converged": coverage["converged"],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    name = args.probe
    groups = (["attrs", "match", "boolean", "text"]
              if name == "all" else [name] if name != "stability" else [])
    titles = {"attrs": "属性可用性 (T1-02)", "match": "一致意味 (T1-03)",
              "boolean": "boolean 合成 (T1-04)", "text": "テキスト・文脈 (T1-05)"}
    ledger: list[dict] = []
    md_parts = ["# Phase 1A probe 結果", "",
                f"coverage: {coverage['found']}/{coverage['total']} "
                f"({coverage['coverage']:.1%}, converged={coverage['converged']})",
                "", "順序は観測順序であり、"
                "Spotlight 内部のランキングを示すものではない。", ""]
    for group in groups:
        rows = probe_mod.run_cases(root, _select_cases(group))
        md_parts.append(probe_mod.rows_to_markdown(titles[group], rows))
        for row in rows:
            size = probe_mod.size_class(len(row.returned))
            note = row.description + (f" [{size}]" if size else "")
            ledger.append(probe_mod.ledger_row(
                probe_id=row.id, group=row.group, query=row.query,
                verdict=row.verdict, latency_s=row.latency_s,
                coverage=coverage["coverage"],
                exclusion_reason=("coverage-incomplete"
                                  if not coverage["converged"] else None),
                note=note))
        (out_dir / f"{group}.json").write_text(
            json.dumps([row.__dict__ for row in rows], indent=2,
                       ensure_ascii=False) + "\n", encoding="utf-8")
    if name in ("all", "stability"):
        stab_rows = []
        for case in probe_mod.build_stability_queries():
            stats = probe_mod.repeat_query(root, case.query, n=args.repeats)
            stats["id"] = case.id
            stats["description"] = case.description
            stab_rows.append(stats)
            ledger.append(probe_mod.ledger_row(
                probe_id=case.id, group="stability", query=case.query,
                verdict="recorded", latency_s=stats["mean_latency_s"],
                coverage=coverage["coverage"],
                exclusion_reason=("coverage-incomplete"
                                  if not coverage["converged"] else None),
                note=(f"set_agreement={stats['set_agreement']} "
                      f"order_agreement={stats['order_agreement']}")))
        (out_dir / "stability.json").write_text(
            json.dumps(stab_rows, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        md_parts.append("## 索引安定性 (T1-06)")
        md_parts.append("")
        md_parts.append("| probe | runs | set_agreement | order_agreement | "
                        "p50_s | p95_s | mean_s |")
        md_parts.append("|---|---|---|---|---|---|---|")
        for stats in stab_rows:
            md_parts.append(
                f"| {stats['id']} | {stats['runs']} | {stats['set_agreement']} | "
                f"{stats['order_agreement']} | {stats['p50_latency_s']} | "
                f"{stats['p95_latency_s']} | {stats['mean_latency_s']} |")
        md_parts.append("")
        md_parts.append("順序は観測順序であり、Spotlight 内部のランキングを示すものではない。")
        md_parts.append("")
    (out_dir / "results.md").write_text("\n".join(md_parts), encoding="utf-8")
    probe_mod.append_ledger(out_dir / "ledger.jsonl", ledger)
    print(f"wrote {out_dir} (coverage {coverage['coverage']:.1%})")
    return 0 if coverage["converged"] else 1


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))


if __name__ == "__main__":
    main()
