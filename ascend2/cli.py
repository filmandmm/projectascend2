"""Command-line interface for Project ASCEND 2."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn

from ascend2.config import get_settings
from ascend2.coverage import evaluate_all_postings, run_collection_session
from ascend2.measure import (
    build_weekly_stratified_sample,
    compute_measurement_metrics,
    policy_diff,
    run_extraction_accuracy_benchmark,
)
from ascend2.outcomes import compute_north_star_kpis, generate_full_application_package
from ascend2.policy import load_policy
from ascend2.storage import backup_and_verify, db_session
from ascend2.visibility import export_status_snapshot
from ascend2.web.app import create_app


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ascend2", description="Project ASCEND 2 Career Intelligence CLI")
    sub = p.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="Run the interactive web dashboard")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)

    # collect
    p_col = sub.add_parser("collect", help="Run a polite budgeted discovery + resolution + evaluation session")
    p_col.add_argument("--max-employers", type=int, default=20)
    p_col.add_argument("--budget-seconds", type=int, default=180)
    p_col.add_argument("--include-workday", action="store_true")
    p_col.add_argument("--no-feeds", action="store_true")

    # evaluate
    p_ev = sub.add_parser("evaluate", help="Re-evaluate all stored postings through policy + EV ranker")
    p_ev.add_argument("--reextract", action="store_true")

    # policy diff
    p_pol = sub.add_parser("policy", help="Declarative policy tools")
    pol_sub = p_pol.add_subparsers(dest="policy_cmd", required=True)
    p_diff = pol_sub.add_parser("diff", help="Preview verdict flips for a candidate policy YAML")
    p_diff.add_argument("--candidate", type=str, default=None, help="Path to candidate policy YAML")
    p_diff.add_argument("--labeled-only", action="store_true")

    # shadow compare
    p_sh = sub.add_parser("shadow", help="Shadow-mode policy comparison")
    sh_sub = p_sh.add_subparsers(dest="shadow_cmd", required=True)
    p_sc = sh_sub.add_parser("compare", help="Compare candidate policy against baseline in shadow mode")
    p_sc.add_argument("--candidate", type=str, default=None)

    # measure
    p_ms = sub.add_parser("measure", help="Weekly measurement & extraction benchmark")
    ms_sub = p_ms.add_subparsers(dest="measure_cmd", required=True)
    ms_sub.add_parser("sample", help="Generate weekly stratified sample")
    ms_sub.add_parser("metrics", help="Show precision and false-negative metrics")
    p_eb = ms_sub.add_parser("extraction-benchmark", help="Run decoupled extraction accuracy benchmark")
    p_eb.add_argument("--corpus", type=str, default="tests/calibration_corpus.json")

    # prep
    p_prep = sub.add_parser("prep", help="Generate ATS-safe single-column application package")
    p_prep.add_argument("posting_id")

    # backup
    p_bk = sub.add_parser("backup", help="Take an online SQLite backup and verify isolated restore")
    p_bk.add_argument("--verify", action="store_true")

    # snapshot & health
    sub.add_parser("snapshot", help="Export sanitized logs/status_snapshot.json & research_health.json")
    sub.add_parser("health", help="Print operational & north-star KPI health JSON")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()

    if args.command == "serve":
        app = create_app(settings)
        uvicorn.run(app, host=args.host or settings.host, port=args.port or settings.port)
        return 0

    if args.command == "collect":
        with db_session(settings.db_path) as conn:
            res = run_collection_session(
                conn,
                settings=settings,
                max_employers=args.max_employers,
                include_feeds=not args.no_feeds,
                include_workday=args.include_workday,
                budget_seconds=args.budget_seconds,
            )
            export_status_snapshot(conn, settings)
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "evaluate":
        with db_session(settings.db_path) as conn:
            res = evaluate_all_postings(
                conn, policy=load_policy(settings.policy_path), reextract=args.reextract
            )
            export_status_snapshot(conn, settings)
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "policy" and args.policy_cmd == "diff":
        cand_path = Path(args.candidate) if args.candidate else settings.policy_path
        cand_pol = load_policy(cand_path)
        base_pol = load_policy(settings.policy_path)
        with db_session(settings.db_path) as conn:
            res = policy_diff(conn, cand_pol, baseline_policy=base_pol, labeled_only=args.labeled_only)
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "shadow" and args.shadow_cmd == "compare":
        cand_path = Path(args.candidate) if args.candidate else settings.policy_path
        cand_pol = load_policy(cand_path)
        base_pol = load_policy(settings.policy_path)
        with db_session(settings.db_path) as conn:
            res = policy_diff(conn, cand_pol, baseline_policy=base_pol, labeled_only=False)
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "measure":
        if args.measure_cmd == "extraction-benchmark":
            res = run_extraction_accuracy_benchmark(Path(args.corpus))
            print(json.dumps(res, indent=2))
            return 0
        with db_session(settings.db_path) as conn:
            if args.measure_cmd == "sample":
                print(json.dumps(build_weekly_stratified_sample(conn), indent=2))
            elif args.measure_cmd == "metrics":
                print(json.dumps(compute_measurement_metrics(conn), indent=2))
        return 0

    if args.command == "prep":
        with db_session(settings.db_path) as conn:
            res = generate_full_application_package(conn, args.posting_id, settings)
        print(json.dumps({k: v for k, v in res.items() if k != "ats_resume_text"}, indent=2))
        return 0

    if args.command == "backup":
        res = backup_and_verify(settings.db_path, settings.backups_dir)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.command == "snapshot":
        with db_session(settings.db_path) as conn:
            snap_path, health_path, snap = export_status_snapshot(conn, settings)
        print(json.dumps({"snapshot_path": str(snap_path), "health_path": str(health_path), "funnel": snap["funnel"]}, indent=2))
        return 0

    if args.command == "health":
        with db_session(settings.db_path) as conn:
            _, _, snap = export_status_snapshot(conn, settings)
            kpis = compute_north_star_kpis(conn)
        print(json.dumps({"research_health": snap["research_health"], "funnel": snap["funnel"], "kpis": kpis}, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
