from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .cabinet import Cabinet, load_canvas
from .errors import CabinetDomainError
from .planner import PlanRejected, plan_minimum
from .seal import make_delta, make_full
from .voucher import explain_grants, issue_voucher


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_init(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store, full_cost=args.full_cost)
    cabinet.init(args.cabinet_id)
    print(f"initialized {cabinet.cabinet_id} at {Path(args.store).resolve()}")
    return 0


def _load_pair(args: argparse.Namespace):
    return load_canvas(args.source), load_canvas(args.target)


def cmd_full(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    canvas = load_canvas(args.canvas)
    seal = make_full(canvas, cabinet.secret)
    path = cabinet.commit(seal)
    _print_json({"committed": seal.seal_id, "path": str(path), "slots": seal.slots(cabinet.full_cost)})
    return 0


def cmd_delta(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    source, target = _load_pair(args)
    seal = make_delta(source, target, cabinet.secret)
    path = cabinet.commit(seal)
    _print_json(
        {
            "committed": seal.seal_id,
            "path": str(path),
            "source": seal.source_version,
            "target": seal.target_version,
            "flips": [list(c) for c in seal.flips],
            "slots": seal.slots(cabinet.full_cost),
            "inspection": seal.inspection,
        }
    )
    return 0


def cmd_voucher(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    grants = [part.strip() for part in args.grants.split(",") if part.strip()]
    voucher = issue_voucher(cabinet.cabinet_id, args.role, grants, cabinet.secret)
    path = cabinet.save_voucher(voucher)
    _print_json({"voucher": voucher.to_dict(), "path": str(path)})
    return 0


def cmd_whoami(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    voucher = cabinet.load_voucher_file(args.voucher)
    versions = [part.strip() for part in args.versions.split(",") if part.strip()]
    _print_json(
        {"role_id": voucher.role_id, "grants": explain_grants(voucher, versions)}
    )
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    canvases = [load_canvas(p) for p in spec["canvases"]]
    try:
        plan = plan_minimum(
            canvases,
            spec["role_grants"],
            spec["role_needs"],
            full_cost=spec.get("full_cost", 3),
            budget=spec.get("budget"),
        )
    except PlanRejected as exc:
        _print_json({"rejected": exc.reason, "message": str(exc), "details": exc.details})
        return 2
    _print_json(plan.to_dict())
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    binding = json.loads(Path(args.binding).read_text(encoding="utf-8"))
    canvases = [load_canvas(p) for p in binding["canvases"]]
    path = cabinet.write_manifest(
        args.manifest_id,
        canvases,
        binding["seal_ids_by_version"],
        budget=binding.get("budget"),
    )
    _print_json({"manifest": args.manifest_id, "path": str(path)})
    return 0


def cmd_draw(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    voucher = cabinet.load_voucher_file(args.voucher)
    report = cabinet.draw(voucher, args.target, args.manifest, out_dir=args.out)
    _print_json(report.to_dict())
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    cabinet = Cabinet(args.store)
    _print_json(cabinet.verify_manifest(args.manifest))
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo.runner import run_all

    summary = run_all(args.out)
    for scenario in summary["scenarios"]:
        if scenario["outcome"] == "committed":
            plan = scenario["plan"]
            print(
                f"[{scenario['scenario']}] committed "
                f"total_slots={plan['total_slots']} budget={scenario['budget']} "
                f"full={plan['full_versions']}"
            )
        else:
            rejection = scenario["rejection"]
            print(
                f"[{scenario['scenario']}] rejected "
                f"reason={rejection['reason']} :: {rejection['message']}"
            )
    print("probes:")
    for name, payload in summary["probes"].items():
        print(f"  - {name}: {payload['reason']} :: {payload['message']}")
    print(f"full report: {Path(args.out).resolve() / 'summary.json'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seal_cabinet", description="离线藏柜：整封/差件、凭单与最小舱位规划"
    )
    parser.add_argument("--store", default=".seal_cabinet", help="藏柜目录")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="初始化离线藏柜")
    p.add_argument("cabinet_id")
    p.add_argument("--full-cost", type=int, default=3)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("full", help="把一块实际画布整封入柜")
    p.add_argument("canvas")
    p.set_defaults(func=cmd_full)

    p = sub.add_parser("delta", help="从源/目标实际画布导出一格一清的差件")
    p.add_argument("source")
    p.add_argument("target")
    p.set_defaults(func=cmd_delta)

    p = sub.add_parser("voucher", help="给角色开读图凭单（逗号分隔 grants）")
    p.add_argument("role")
    p.add_argument("grants")
    p.set_defaults(func=cmd_voucher)

    p = sub.add_parser("whoami", help="签收前查本凭单对各版的读权")
    p.add_argument("voucher")
    p.add_argument("versions")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("plan", help="按角色授权与舱额求最小舱位方案")
    p.add_argument("spec")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("manifest", help="把已入柜封件写成清单")
    p.add_argument("manifest_id")
    p.add_argument("binding")
    p.set_defaults(func=cmd_manifest)

    p = sub.add_parser("draw", help="只凭本角色凭单复画并验版")
    p.add_argument("voucher")
    p.add_argument("manifest")
    p.add_argument("target")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_draw)

    p = sub.add_parser("verify", help="全量核验清单上各版重放链")
    p.add_argument("manifest")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("demo", help="跑题面四组场景与拒收探针")
    p.add_argument("--out", default="/tmp/seal-cabinet-demo")
    p.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CabinetDomainError as exc:
        reason = getattr(exc, "reason", exc.__class__.__name__)
        print(f"{reason}: {exc}")
        return 2
