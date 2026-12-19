"""Command-line interface: `spotlight-lab doctor` (T0) + `probe` (T1) + `benchmark` (T2) + `optimize` (T3)."""

from __future__ import annotations

import argparse
from functools import partial
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

from . import DEFAULT_VOLUME, __version__
from .doctor import collect_report, exit_code_for

CORPUS_DIRNAME = "corpus"
BENCHMARK_DIRNAME = "benchmark"


def default_corpus_root(volume: str = DEFAULT_VOLUME) -> str:
    return str(Path(volume) / CORPUS_DIRNAME)


def default_benchmark_root(volume: str = DEFAULT_VOLUME) -> str:
    return str(Path(volume) / BENCHMARK_DIRNAME)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotlight-lab",
        description="Spotlight Lab research harness (probe/benchmark/optimize).",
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
    bench = sub.add_parser(
        "benchmark",
        help="Phase 2 fallback benchmark (corpus/coverage/run/report).",
    )
    bench_sub = bench.add_subparsers(dest="benchmark_command", required=True)
    bmk = bench_sub.add_parser(
        "make-corpus",
        help="Generate the deterministic fallback corpus + qrels.",
    )
    bmk.add_argument("--root", default=default_benchmark_root(),
                     help="Benchmark root (default: <volume>/benchmark).")
    bmk.add_argument("--seed", type=int, default=None,
                     help="Corpus seed (default: BENCHMARK_SEED).")
    bmk.add_argument("--members",
                     default="datasets/benchmark_fallback_members.json")
    bmk.add_argument("--qrels-dev",
                     default="datasets/benchmark_fallback_qrels_dev.json")
    bmk.add_argument("--qrels-test",
                     default="datasets/benchmark_fallback_qrels_test.json")
    bcov = bench_sub.add_parser(
        "coverage",
        help="Poll mdfind until benchmark coverage converges or timeout.",
    )
    bcov.add_argument("--root", default=default_benchmark_root())
    bcov.add_argument("--members",
                      default="datasets/benchmark_fallback_members.json")
    bcov.add_argument("--interval", type=float, default=5.0)
    bcov.add_argument("--timeout", type=float, default=180.0)
    bcov.add_argument("--out", default=None)
    brun = bench_sub.add_parser(
        "run",
        help="Run baselines on one split and score them (test is sealed).",
    )
    brun.add_argument("--manifest",
                      default="experiments/benchmark-fallback-2026-12-16.json")
    brun.add_argument("--root", default=default_benchmark_root())
    brun.add_argument("--members",
                      default="datasets/benchmark_fallback_members.json")
    brun.add_argument("--qrels-dev",
                      default="datasets/benchmark_fallback_qrels_dev.json")
    brun.add_argument("--qrels-test",
                      default="datasets/benchmark_fallback_qrels_test.json")
    brun.add_argument("--strategy", default="strategies/baseline-a.json")
    brun.add_argument("--split", choices=("dev", "test"), default="dev")
    brun.add_argument("--out-dir", default="results/benchmark-2026-12-16")
    brun.add_argument("--engine", choices=("auto", "ir-measures", "stdlib"),
                      default="auto")
    brun.add_argument("--allow-repeat-test", action="store_true",
                      help="Allow sealed reuse only with --repeat-reason.")
    brun.add_argument("--repeat-reason", default="")
    brep = bench_sub.add_parser(
        "report",
        help="Regenerate report.md from a saved campaign directory.",
    )
    brep.add_argument("--in-dir", default="results/benchmark-2026-12-16")
    brep.add_argument("--out", default=None,
                      help="Report path (default: <in-dir>/report.md).")
    opt = sub.add_parser(
        "optimize",
        help="Phase 3 autonomous research loop on dev only (random/grid/stub).",
        description=(
            "Run propose→validate→execute→record→adopt on the dev split "
            "until the frozen budgets exhaust, then freeze the best. "
            "Sealed test is never executed here (use benchmark run --split test)."
        ),
    )
    opt.add_argument("--config",
                     default="configs/optimize-fallback-dev-2026-12-16.json",
                     help="Frozen optimize campaign config (default: %(default)s).")
    opt.add_argument("--manifest",
                     default=None,
                     help="Base benchmark manifest (default: from optimize config).")
    opt.add_argument("--root", default=None,
                     help="Benchmark corpus root (default: <volume>/benchmark).")
    opt.add_argument(
        "--workspace",
        default=None,
        help="Kaseifu-style workspace root (default: ~/Documents/kaseifu-benchmark).",
    )
    opt.add_argument("--members", default=None,
                     help="Member table (default: configured private input or fallback).")
    opt.add_argument("--qrels-dev", default=None,
                     help="Dev qrels (default: configured private input or fallback).")
    opt.add_argument("--strategy", default="strategies/baseline-a.json",
                     help="Baseline anchor strategy (default: frozen strategy A).")
    opt.add_argument("--proposer",
                     choices=("stub", "random", "grid", "remote"),
                     default=None,
                     help="Proposer (default: from optimize config).")
    opt.add_argument("--out-dir", default=None,
                     help="Output dir (default: results/<campaign>-<proposer>).")
    opt.add_argument(
        "--idf-cache",
        default=None,
        help=(
            "Optional private global-IDF cache outside the repository and "
            "corpus; reuse the same cache across proposer runs."
        ),
    )
    opt.add_argument("--trials", type=int, default=None,
                     help="Cap optimizer proposals (must be <= config max_trials; budgets can only shrink, never expand).")
    opt.add_argument("--engine", choices=("auto", "ir-measures", "stdlib"),
                     default="auto")
    opt.add_argument("--remote-enabled", action="store_true",
                     help="Allow the remote proposer path (still needs SPOTLIGHT_LAB_LLM_API_KEY; otherwise it degrades to no-cost stub-equivalent).")

    heldout = sub.add_parser(
        "robust04-heldout",
        help="Run the frozen Robust04 baseline and candidate once on held-out data.",
        description=(
            "Privacy-safe Robust04 one-shot scorer. The aggregate destination "
            "is fixed; test inputs are never written to the repository."
        ),
    )
    heldout.add_argument("--qrels", required=True,
                         help="Private held-out qrels file.")
    heldout.add_argument("--members", required=True,
                         help="Private held-out member table.")
    heldout.add_argument("--root", required=True,
                         help="Authorized corpus root.")
    heldout.add_argument("--manifest", required=True,
                         help="Frozen Robust04 campaign manifest.")
    heldout.add_argument("--baseline", required=True,
                         help="Frozen baseline strategy JSON.")
    heldout.add_argument("--best", required=True,
                         help="Dev-frozen best.json selected for this campaign.")
    heldout.add_argument(
        "--idf-cache",
        default=None,
        help="The matching dev global-IDF cache outside the repository and corpus.",
    )
    heldout.add_argument("--engine", choices=("auto", "ir-measures", "stdlib"),
                         default="auto")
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
    if args.command == "benchmark":
        return run_benchmark(args)
    if args.command == "optimize":
        return run_optimize(args)
    if args.command == "robust04-heldout":
        return run_robust04_heldout(args)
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


def run_benchmark(args) -> int:
    from . import benchmark as benchmark_mod
    if args.benchmark_command == "make-corpus":
        from .benchmark import (BENCHMARK_SEED, build_members, build_qrels,
                                build_spec, qrels_hash, write_corpus)
        seed = args.seed if args.seed is not None else BENCHMARK_SEED
        spec = build_spec(seed)
        write_corpus(args.root, spec["files"])
        members = build_members(seed, spec["files"], spec["order"],
                                spec["topics"])
        Path(args.members).parent.mkdir(parents=True, exist_ok=True)
        Path(args.members).write_text(
            json.dumps(members, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        qrels = build_qrels(spec["topics"],
                            {"dev": benchmark_mod.DEV_TOPICS,
                             "test": benchmark_mod.TEST_TOPICS})
        for split, path in (("dev", args.qrels_dev), ("test", args.qrels_test)):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(
                json.dumps(qrels[split], indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
        print(json.dumps({
            "root": args.root, "seed": seed,
            "spec_digest": members["spec_digest"],
            "file_count": members["file_count"],
            "qrels_dev_sha256": qrels_hash(qrels["dev"]),
            "qrels_test_sha256": qrels_hash(qrels["test"]),
        }, indent=2, ensure_ascii=False))
        return 0
    if args.benchmark_command == "coverage":
        from . import probe as probe_mod
        # Benchmark members share the probe member-table shape
        # ({files: [{relpath, coverage_token}]}), so the frozen T1 coverage
        # procedure applies unchanged.
        raw = json.loads(Path(args.members).read_text(encoding="utf-8"))
        members = {"files": raw["files"]}
        result = probe_mod.measure_coverage(
            args.root, members,
            interval_s=args.interval, timeout_s=args.timeout)
        text = json.dumps(result, indent=2, ensure_ascii=False)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0 if result["converged"] else 1
    if args.benchmark_command == "run":
        return run_benchmark_campaign(args)
    if args.benchmark_command == "report":
        return regenerate_report(args)
    raise AssertionError(
        f"unhandled benchmark command: {args.benchmark_command}")


def _os_build() -> str:
    try:
        build = subprocess.run(
            ["sw_vers", "-buildVersion"],
            capture_output=True, text=True, timeout=10,
        )
        if build.returncode == 0 and build.stdout.strip():
            return build.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def run_benchmark_campaign(args) -> int:
    from . import benchmark as benchmark_mod
    from . import report as report_mod
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    strategy = json.loads(Path(args.strategy).read_text(encoding="utf-8"))
    qrels_path = args.qrels_test if args.split == "test" else args.qrels_dev
    split_qrels = json.loads(Path(qrels_path).read_text(encoding="utf-8"))
    members = json.loads(Path(args.members).read_text(encoding="utf-8"))
    engine = {"auto": None, "ir-measures": True, "stdlib": False}[args.engine]
    try:
        result = benchmark_mod.run_campaign(
            campaign_manifest=manifest, corpus_root=args.root,
            split_qrels=split_qrels, split=args.split, strategy_a=strategy,
            out_dir=args.out_dir, members=members,
            allow_repeat_test=args.allow_repeat_test,
            repeat_reason=args.repeat_reason, use_ir_measures=engine)
    except benchmark_mod.SealedReuseError as exc:
        print(f"sealed-guard: {exc}")
        return 2
    except benchmark_mod.QrelsMismatchError as exc:
        print(f"qrels-mismatch: {exc}")
        return 2
    out_path = Path(args.out_dir)
    dev_result, test_result = None, None
    for name in ("dev", "test"):
        path = out_path / f"{name}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if name == "dev":
                dev_result = data
            else:
                test_result = data
    meta = benchmark_mod.build_report_meta(
        manifest, dev_result, test_result, os_build=_os_build(),
        sealed_runs=benchmark_mod.sealed_run_count(out_path))
    (out_path / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    report = report_mod.generate_report(
        dev_results=dev_result, test_results=test_result, meta=meta,
        k=int(manifest.get("k", 100)))
    (out_path / "report.md").write_text(report["markdown"], encoding="utf-8")
    print(json.dumps({
        "split": args.split,
        "out_dir": str(out_path),
        "snapshot_match": result["snapshot_match"],
        "coverage": result["coverage"],
        "scores": {name: score["aggregate"]
                    for name, score in result["scores"].items()},
        "warnings": report["warnings"],
    }, indent=2, ensure_ascii=False))
    if not result["snapshot_match"]:
        return 2
    return 0


def regenerate_report(args) -> int:
    from . import report as report_mod
    in_dir = Path(args.in_dir)
    dev_result, test_result, meta = None, None, {}
    dev_path, test_path = in_dir / "dev.json", in_dir / "test.json"
    if dev_path.exists():
        dev_result = json.loads(dev_path.read_text(encoding="utf-8"))
    if test_path.exists():
        test_result = json.loads(test_path.read_text(encoding="utf-8"))
    meta_path = in_dir / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    k = 100
    for res in (dev_result, test_result):
        if res and res.get("k"):
            k = int(res["k"])
    report = report_mod.generate_report(
        dev_results=dev_result, test_results=test_result, meta=meta, k=k)
    out = Path(args.out) if args.out else in_dir / "report.md"
    out.write_text(report["markdown"], encoding="utf-8")
    print(json.dumps({"out": str(out), "warnings": report["warnings"]},
                     indent=2, ensure_ascii=False))
    return 0


def run_optimize(args) -> int:
    """Phase 3 optimizer entry point (dev only; sealed never runs here)."""
    import copy

    from . import benchmark as benchmark_mod
    from . import features as features_mod
    from . import optimizer as optimizer_mod
    from . import probe as probe_mod

    try:
        optimize_config = optimizer_mod.load_campaign_config(args.config)
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"optimize-refused: {exc}")
        return 2
    if optimize_config.get("split") != "dev":
        print("optimize-refused: optimizer runs on dev only "
              "(sealed test is a separate command)")
        return 2
    manifest_path = args.manifest or optimize_config.get("base_manifest")
    try:
        base_manifest = json.loads(
            Path(manifest_path).read_text(encoding="utf-8")
        )
    except (OSError, UnicodeError, json.JSONDecodeError):
        print("optimize-refused: campaign manifest could not be read")
        return 2
    privacy_safe_outputs = (
        base_manifest.get("corpus_version") != benchmark_mod.CORPUS_VERSION)
    search_result_limit = base_manifest.get("max_search_paths")
    expected_search_limit = int(base_manifest.get("k", 100)) + 1
    if (search_result_limit is not None
            and (type(search_result_limit) is not int
                 or search_result_limit != expected_search_limit)):
        print("optimize-refused: search result limit must equal k+1")
        return 2
    if privacy_safe_outputs and search_result_limit != expected_search_limit:
        print("optimize-refused: private campaign requires a k+1 search result limit")
        return 2
    if privacy_safe_outputs and (
            optimize_config.get("max_search_paths")
            != search_result_limit):
        print("optimize-refused: config and manifest search result limits differ")
        return 2
    manifest_workers = base_manifest.get(
        "max_search_workers",
        (base_manifest.get("optimization") or {}).get("max_search_workers"),
    )
    if privacy_safe_outputs and (
            optimize_config.get("max_search_workers") != manifest_workers):
        print("optimize-refused: config and manifest search worker limits differ")
        return 2
    workspace_config = optimize_config.get("workspace") or {}
    workspace_value = (
        args.workspace
        or workspace_config.get("default")
        or str(Path.home() / "Documents" / "kaseifu-benchmark")
    )
    workspace_root = Path(workspace_value).expanduser()
    workspace_runs = workspace_root / "runs"
    members_path = (
        args.members
        or (
            workspace_runs / "spotlight-lab-private-dev-v1" / "members_dev.json"
            if privacy_safe_outputs else "datasets/benchmark_fallback_members.json"
        )
    )
    qrels_dev_path = (
        args.qrels_dev
        or (
            workspace_runs / "spotlight-lab-private-dev-v1" / "qrels_dev.json"
            if privacy_safe_outputs else "datasets/benchmark_fallback_qrels_dev.json"
        )
    )
    corpus_root = (
        args.root
        or (
            workspace_root / "corpus"
            if privacy_safe_outputs else (
                base_manifest.get("corpus_root") or default_benchmark_root()
            )
        )
    )
    if not members_path or not qrels_dev_path or not corpus_root:
        print("optimize-refused: private corpus, members, and dev qrels inputs "
              "must be supplied by config environment or explicit options")
        return 2
    idf_cache_option = (
        args.idf_cache
        or (
            workspace_runs / "robust04-full-cartesian-dev-v1" / "idf-cache.json"
            if privacy_safe_outputs else None
        )
    )
    if privacy_safe_outputs and not idf_cache_option:
        print("optimize-refused: private campaigns require a shared --idf-cache "
              "outside the repository and corpus")
        return 2
    idf_cache_path = None
    if idf_cache_option:
        try:
            idf_cache_path = features_mod.validate_idf_cache_path(
                idf_cache_option,
                repo_root=Path(__file__).resolve().parents[2],
                corpus_root=corpus_root,
            )
        except (OSError, ValueError):
            print("optimize-refused: IDF cache must be a private file outside "
                  "the repository and corpus")
            return 2
    try:
        members = json.loads(Path(members_path).read_text(encoding="utf-8"))
        dev_qrels = json.loads(Path(qrels_dev_path).read_text(encoding="utf-8"))
        baseline_strategy = json.loads(
            Path(args.strategy).read_text(encoding="utf-8")
        )
    except (OSError, UnicodeError, json.JSONDecodeError):
        print("optimize-refused: campaign inputs could not be read")
        return 2

    # Frozen qrels guard: dev qrels must match the base manifest hash.
    actual_dev = benchmark_mod.qrels_hash(dev_qrels)
    expected_dev = base_manifest.get("qrels_dev_sha256", "")
    if expected_dev and actual_dev != expected_dev:
        print(f"qrels-mismatch: dev {actual_dev!r} != manifest {expected_dev!r}")
        return 2

    # --trials may only shrink the frozen budget, never expand it.
    if args.trials is not None:
        if int(args.trials) <= 0:
            print("optimize-refused: --trials must be positive")
            return 2
        if int(args.trials) > int(optimize_config["budgets"]["max_trials"]):
            print("optimize-refused: --trials exceeds frozen max_trials "
                  f"({args.trials} > {optimize_config['budgets']['max_trials']}); "
                  "budgets can only shrink")
            return 2
        optimize_config = copy.deepcopy(optimize_config)
        optimize_config["budgets"]["max_trials"] = int(args.trials)

    proposer_name = args.proposer or optimize_config.get("proposer", "stub")
    optimize_config["proposer"] = proposer_name
    out_dir = args.out_dir or f"results/{optimize_config.get('campaign')}-{proposer_name}"
    out_path = Path(out_dir)
    display_out_dir = out_path.name if privacy_safe_outputs else str(out_path)
    if (privacy_safe_outputs and out_path.exists()
            and any(out_path.iterdir())):
        print("optimize-refused: privacy-safe output directory must be empty")
        return 2

    # Coverage gate: scored trials require full coverage (same rule as T2).
    coverage = probe_mod.measure_coverage(
        corpus_root, {"files": members["files"]},
        interval_s=float(base_manifest.get("coverage_interval_s", 5.0)),
        timeout_s=float(base_manifest.get("coverage_timeout_s", 180.0)),
        max_workers=int(base_manifest.get("coverage_workers", 1)),
        batch_size=int(base_manifest.get("coverage_batch_size", 1)))
    (out_path).mkdir(parents=True, exist_ok=True)
    coverage_output = dict(coverage)
    if privacy_safe_outputs:
        coverage_output = {
            key: coverage[key]
            for key in ("coverage", "found", "total", "converged",
                        "attempts", "elapsed_s")
            if key in coverage
        }
    (out_path / "coverage.json").write_text(
        json.dumps(coverage_output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not coverage.get("converged"):
        print(json.dumps({"out_dir": display_out_dir, "coverage": coverage_output},
                         indent=2, ensure_ascii=False))
        return 1
    snapshot = benchmark_mod.corpus_snapshot(corpus_root, include_files=False)
    if snapshot["digest"] != base_manifest.get("expected_snapshot"):
        print(f"snapshot-mismatch: on-disk {snapshot['digest']!r} != "
              f"manifest {base_manifest.get('expected_snapshot')!r}")
        return 2
    idf = None
    idf_cache_status = None
    idf_preparation_s = 0.0
    if idf_cache_path is not None:
        idf_started = time.monotonic()
        try:
            idf, idf_cache_status = features_mod.load_or_build_idf_cache(
                idf_cache_path,
                benchmark_mod.CorpusTextStore(corpus_root),
                corpus_snapshot=snapshot["digest"],
                repo_root=Path(__file__).resolve().parents[2],
                corpus_root=corpus_root,
            )
        except (OSError, ValueError):
            print("optimize-refused: IDF cache is invalid, inaccessible, or "
                  "not private for this corpus snapshot")
            return 2
        idf_preparation_s = time.monotonic() - idf_started
    corpus_texts = benchmark_mod.CorpusTextStore(corpus_root)
    engine = {"auto": None, "ir-measures": True, "stdlib": False}[args.engine]
    from . import spotlight as spotlight_mod
    search_fn = partial(
        spotlight_mod.search, max_paths=search_result_limit
    )

    summary = optimizer_mod.run_campaign(
        optimize_config=optimize_config, base_manifest=base_manifest,
        dev_qrels=dev_qrels, corpus_texts=corpus_texts, corpus_root=corpus_root,
        corpus_snapshot=snapshot["digest"], qrels_sha256=actual_dev,
        coverage=float(coverage.get("coverage", 0.0)), os_build=_os_build(),
        out_dir=out_path, search_fn=search_fn,
        baseline_strategy=baseline_strategy, proposer_name=proposer_name,
        seed=int(optimize_config.get("seed", 20261216)),
        use_ir_measures=engine, remote_enabled=bool(args.remote_enabled),
        privacy_safe_outputs=privacy_safe_outputs, idf=idf,
        idf_cache_status=idf_cache_status,
        initial_elapsed_s=idf_preparation_s)
    print(json.dumps({
        "campaign": summary.get("campaign"),
        "proposer": summary.get("proposer"),
        "out_dir": display_out_dir,
        "n_trials": summary.get("n_trials"),
        "accepted": summary.get("n_accepted"),
        "rejected": summary.get("n_rejected"),
        "discarded": summary.get("n_discarded"),
        "crashed": summary.get("n_crashed"),
        "stop_reason": summary.get("stop_reason"),
        "best_trial": summary.get("best_trial"),
        "best_hash": summary.get("best_strategy_hash"),
        "best_metrics": (summary.get("best_metrics") or {}).get("aggregate", {}),
        "budget_consumption": summary.get("budget_consumption"),
        "idf_cache": summary.get("idf_cache"),
        "max_search_paths": summary.get("max_search_paths"),
    }, indent=2, ensure_ascii=False))
    return 0


def run_robust04_heldout(args) -> int:
    from . import robust04_heldout as heldout_mod

    idf_cache_path = args.idf_cache
    if not idf_cache_path:
        print("robust04-heldout-refused: the dev IDF cache is required")
        return 2
    engine = {"auto": None, "ir-measures": True, "stdlib": False}[args.engine]
    try:
        result = heldout_mod.run_heldout(
            qrels_path=args.qrels,
            members_path=args.members,
            corpus_root=args.root,
            manifest_path=args.manifest,
            baseline_path=args.baseline,
            best_path=args.best,
            idf_cache_path=idf_cache_path,
            use_ir_measures=engine)
    except heldout_mod.HeldoutRefused as exc:
        print(f"robust04-heldout-refused: {exc}")
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))


if __name__ == "__main__":
    main()
