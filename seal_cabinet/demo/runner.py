from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..cabinet import Cabinet
from ..grid import Canvas
from ..planner import Plan, PlanRejected, plan_minimum
from ..replay import ReplayError, replay
from ..seal import SealError, make_delta, make_full
from ..voucher import VoucherError, issue_voucher
from .data import ALL_SCENARIOS


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def export_and_audit_deltas(canvases: list[Canvas], secret: bytes) -> list[dict[str, Any]]:
    """从每对实际固定画布导出差件，并用回放器从源逐格生成、核回目标图与版次。"""
    audit: list[dict[str, Any]] = []
    for source in canvases:
        for target in canvases:
            if source.version_id == target.version_id:
                continue
            try:
                delta = make_delta(source, target, secret)
            except SealError as exc:
                audit.append(
                    {
                        "source": source.version_id,
                        "target": target.version_id,
                        "ok": False,
                        "reason": str(exc),
                    }
                )
                continue
            seals = [make_full(source, secret), delta]
            canvas, trace = replay(
                target.version_id, target.edition, seals,
                expected_hash=target.content_hash,
            )
            audit.append(
                {
                    "source": source.version_id,
                    "target": target.version_id,
                    "ok": True,
                    "flips": [list(cell) for cell in delta.flips],
                    "flip_count": delta.flip_count,
                    "delta_slots": delta.slots(3),
                    "seal_id": delta.seal_id,
                    "replay_chain": trace.chain_version_ids,
                    "replayed_hash": canvas.content_hash,
                    "target_hash": target.content_hash,
                    "edition_verified": (
                        canvas.version_id == target.version_id
                        and canvas.edition == target.edition
                    ),
                }
            )
    return audit


def _build_seals(plan: Plan, canvases: list[Canvas], secret: bytes) -> dict[str, Any]:
    by_id = {c.version_id: c for c in canvases}
    seals: dict[str, Any] = {}
    for vid, choice in plan.choices.items():
        if choice.kind == "full":
            seals[vid] = make_full(by_id[vid], secret)
        else:
            assert choice.source_version is not None
            seals[vid] = make_delta(
                by_id[choice.source_version], by_id[vid], secret
            )
    return seals


def run_scenario(spec: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    sid = spec["id"]
    out = base_dir / sid
    out.mkdir(parents=True, exist_ok=True)
    canvases: list[Canvas] = spec["canvases"]

    # 先开离线藏柜；所有封存件与凭单统一用柜内密钥签名，无第二套信任源。
    cabinet = Cabinet(out / "cabinet", full_cost=3)
    cabinet.init(f"offline-cab-{sid}")
    secret = cabinet.secret

    # 1) 实际固定画布先落盘，作为唯一输入真样。
    for canvas in canvases:
        _write_json(
            out / "canvases" / f"{canvas.version_id}.json",
            {
                "version_id": canvas.version_id,
                "edition": canvas.edition,
                "bits": canvas.matrix,
                "content_hash": canvas.content_hash,
                "note": canvas.note,
            },
        )

    # 2) 全量导出差件并逐格回放验图。
    delta_audit = export_and_audit_deltas(canvases, secret)
    _write_json(out / "delta_audit.json", delta_audit)

    role_grants = {rid: cfg["grants"] for rid, cfg in spec["roles"].items()}
    role_needs = {rid: cfg["needs"] for rid, cfg in spec["roles"].items()}

    report: dict[str, Any] = {
        "scenario": sid,
        "title": spec["title"],
        "budget": spec["budget"],
        "canvases": [
            {
                "version_id": c.version_id,
                "edition": c.edition,
                "matrix": c.matrix,
                "content_hash": c.content_hash,
            }
            for c in canvases
        ],
        "delta_audit": delta_audit,
    }

    # 3) 最小舱位规划；三类拒收分开记。
    try:
        plan = plan_minimum(
            canvases,
            role_grants,
            role_needs,
            full_cost=3,
            budget=spec["budget"],
        )
    except PlanRejected as exc:
        report["outcome"] = "rejected"
        report["rejection"] = {"reason": exc.reason, "message": str(exc), "details": exc.details}
        _write_json(out / "plan_report.json", report)
        return report

    report["outcome"] = "committed"
    report["plan"] = plan.to_dict()

    # 4) 真的写封件、发凭单、交割。
    seals = _build_seals(plan, canvases, secret)
    seal_ids: dict[str, str] = {}
    for vid, seal in seals.items():
        cabinet.commit(seal)
        seal_ids[vid] = seal.seal_id

    manifest_path = cabinet.write_manifest(
        f"manifest-{sid}", canvases, seal_ids, budget=spec["budget"],
        extra={"plan": plan.to_dict()},
    )
    manifest = cabinet.load_manifest(f"manifest-{sid}")

    vouchers = {}
    draw_reports = []
    for rid, cfg in spec["roles"].items():
        voucher = issue_voucher(
            cabinet.cabinet_id, rid, cfg["grants"], cabinet.secret
        )
        cabinet.save_voucher(voucher)
        vouchers[rid] = voucher
        for wanted in sorted(cfg["needs"]):
            draw = cabinet.draw(
                voucher, wanted, f"manifest-{sid}",
                out_dir=out / "drawn",
            )
            draw_reports.append(draw.to_dict())

    verify_report = cabinet.verify_manifest(f"manifest-{sid}")
    report["manifest"] = manifest
    report["verify"] = verify_report
    report["draws"] = draw_reports
    _write_json(out / "plan_report.json", report)
    return report


def run_probes(base_dir: Path) -> dict[str, Any]:
    """三类拒收与零头环、凭单篡改的独立探针。"""
    from .data import P, Q, R, T, U, V

    probes: dict[str, Any] = {}
    secret = b"demo-secret-probes"

    # 探针 1：缺授权——凭单只给 T，要领 V（连整封 V 都无权读）。
    try:
        plan_minimum(
            [T, U, V],
            {"outsider": ["T"]},
            {"outsider": ["V"]},
            full_cost=3,
        )
    except PlanRejected as exc:
        probes["missing_grant"] = {"reason": exc.reason, "message": str(exc)}

    # 探针 2：够证但舱不够——P、R 都授权，最小 6 舱，舱额 4。
    try:
        plan_minimum(
            [P, R],
            {"librarian": ["P", "R"]},
            {"librarian": ["P", "R"]},
            full_cost=3,
            budget=4,
        )
    except PlanRejected as exc:
        probes["insufficient_slots"] = {"reason": exc.reason, "message": str(exc)}

    # 探针 3：凭据矛盾——两份互相引用的差件，无整封落锚。
    delta_uv = make_delta(U, V, secret)
    delta_vu = make_delta(V, U, secret)
    try:
        replay(V.version_id, V.edition, [delta_uv, delta_vu])
    except ReplayError as exc:
        probes["mutual_delta_cycle"] = {"reason": "credential_conflict", "message": str(exc)}

    # 探针 4：凭单被改写（grants 加塞）后 HMAC 失效。
    cabinet = Cabinet(base_dir / "probe_cabinet", full_cost=3)
    cabinet.init("offline-cab-probe")
    voucher = issue_voucher(cabinet.cabinet_id, "keeper", ["P"], cabinet.secret)
    tampered = voucher.to_dict()
    tampered["grants"] = ["P", "Q", "R"]
    try:
        from ..voucher import load_voucher

        load_voucher(tampered, cabinet.secret, cabinet_id=cabinet.cabinet_id)
    except VoucherError as exc:
        probes["tampered_voucher"] = {"reason": "credential_conflict", "message": str(exc)}

    # 探针 5：外观重合的两版做不出零格差件。
    from .data import S

    try:
        make_delta(Q, S, secret)
    except SealError as exc:
        probes["zero_delta_lookalike"] = {"reason": "rejected_seal", "message": str(exc)}

    _write_json(base_dir / "probes" / "probe_report.json", probes)
    return probes


def run_all(base_dir: str | Path) -> dict[str, Any]:
    base = Path(base_dir)
    reports = [run_scenario(spec, base) for spec in ALL_SCENARIOS]
    probes = run_probes(base)
    summary = {"scenarios": reports, "probes": probes}
    _write_json(base / "summary.json", summary)
    return summary
