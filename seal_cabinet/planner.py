from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from typing import Any

from .errors import CabinetDomainError
from .grid import Canvas
from .seal import diff_grids


class PlanError(CabinetDomainError):
    """规划输入本身有问题。"""


class PlanRejected(CabinetDomainError):
    """三类拒收，reason 取下面三个常量，便于分开答。"""

    MISSING_GRANT = "missing_grant"          # 缺授权
    CREDENTIAL_CONFLICT = "credential_conflict"  # 凭据矛盾/链无法落锚
    INSUFFICIENT_SLOTS = "insufficient_slots"    # 够证但舱不够

    def __init__(self, reason: str, message: str, details: dict[str, Any]):
        super().__init__(message)
        self.reason = reason
        self.details = details


@dataclass(frozen=True)
class Choice:
    """一张版选定的唯一保存办法。"""

    version_id: str
    kind: str  # "full" | "delta"
    source_version: str | None = None
    flips: tuple[tuple[int, int], ...] = ()
    slots: int = 0


@dataclass
class Plan:
    choices: dict[str, Choice]
    total_slots: int
    chains: dict[str, list[str]]
    full_versions: list[str]
    rejected_chains: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_slots": self.total_slots,
            "full_versions": self.full_versions,
            "choices": [
                {
                    "version_id": choice.version_id,
                    "kind": choice.kind,
                    "source_version": choice.source_version,
                    "flips": [list(cell) for cell in choice.flips],
                    "slots": choice.slots,
                }
                for choice in sorted(self.choices.values(), key=lambda c: c.version_id)
            ],
            "chains": {
                vid: chain for vid, chain in sorted(self.chains.items())
            },
            "rejected_chains": self.rejected_chains,
        }


@dataclass
class _RoleNeed:
    role_id: str
    grants: frozenset[str]
    needs: frozenset[str]


def _chain_for(version_id: str, choices: dict[str, Choice]) -> list[str] | None:
    """沿差件依赖有限次走到一个实存整封；回环或断链返回 None。"""
    chain: list[str] = []
    current = version_id
    seen: set[str] = set()
    while True:
        if current in seen:
            return None  # 互相引用的零头：无整封可锚
        seen.add(current)
        chain.append(current)
        choice = choices.get(current)
        if choice is None:
            return None
        if choice.kind == "full":
            return chain
        assert choice.source_version is not None
        current = choice.source_version


def _evaluate(
    choices: dict[str, Choice],
    roles: list[_RoleNeed],
    canvases: dict[str, Canvas],
) -> tuple[dict[str, list[str]] | None, dict[str, Any] | None]:
    """返回 (各版重放链, 首个结构性拒收原因)。"""
    chains: dict[str, list[str]] = {}
    for vid in choices:
        chain = _chain_for(vid, choices)
        if chain is None:
            return None, {
                "code": PlanRejected.CREDENTIAL_CONFLICT,
                "blocked_version": vid,
                "message": f"{vid} 的依赖回环或断链，无法有限次到达实存整封",
            }
        chains[vid] = chain

    # 凭据/授权检查：每名馆员凭自己的 grants 必须能读全链上每一具名版。
    for role in roles:
        for wanted in sorted(role.needs):
            if wanted not in role.grants:
                return None, {
                    "code": PlanRejected.MISSING_GRANT,
                    "role_id": role.role_id,
                    "blocked_version": wanted,
                    "message": (
                        f"角色 {role.role_id} 凭单未授权 {wanted}，"
                        "未签授权不能推作可供合用"
                    ),
                }
            for base in chains[wanted]:
                if base not in role.grants:
                    return None, {
                        "code": PlanRejected.MISSING_GRANT,
                        "role_id": role.role_id,
                        "blocked_version": base,
                        "needed_by": wanted,
                        "message": (
                            f"角色 {role.role_id} 重放 {wanted} 时需要基图 {base}，"
                            f"但凭单 grants={sorted(role.grants)} 内无此版，"
                            "不能绕过去读别人归档的图"
                        ),
                    }
    return chains, None


def plan_minimum(
    canvases: list[Canvas],
    role_grants: dict[str, list[str] | frozenset[str] | set[str]],
    role_needs: dict[str, list[str] | frozenset[str] | set[str]],
    *,
    full_cost: int = 3,
    budget: int | None = None,
) -> Plan:
    """在所有馆员都能凭本角色凭单完整重放所领原画的方案中，选舱位最少者。

    枚举每张版的全部合法保存办法（整封，或指向任一其他具名版的非零差件），
    过滤掉回环/断链与授权不足，再按总舱位取最小；同舱位时整封更多、链更短者优先，
    保证结论确定。输入规模小（题面为 2~3 张版），暴力枚举即可穷举证明最优。
    """
    if not canvases:
        raise PlanError("至少需要一版画布")
    versions = [c.version_id for c in canvases]
    if len(set(versions)) != len(versions):
        raise PlanError("同批版的 version_id 必须唯一（版次用 edition 区分）")
    canvas_by_id = {c.version_id: c for c in canvases}

    roles: list[_RoleNeed] = []
    for role_id, needs in role_needs.items():
        grants = frozenset(role_grants.get(role_id, ()))
        unknown_grants = grants.difference(versions)
        if unknown_grants:
            raise PlanError(f"角色 {role_id} 凭单引用了批内不存在的版: {sorted(unknown_grants)}")
        unknown_needs = frozenset(needs).difference(versions)
        if unknown_needs:
            raise PlanError(f"角色 {role_id} 需要批内不存在的版: {sorted(unknown_needs)}")
        roles.append(_RoleNeed(role_id, grants, frozenset(needs)))

    # 每张版的候选办法。外观完全相同的两版之间差为 0 格，禁止差件：
    # 它们即使外观重合也各有来由，必须各自整封。
    options_by_version: dict[str, list[Choice]] = {}
    for canvas in canvases:
        options = [
            Choice(
                version_id=canvas.version_id,
                kind="full",
                slots=full_cost,
            )
        ]
        for other in canvases:
            if other.version_id == canvas.version_id:
                continue
            flips = diff_grids(other, canvas)
            if not flips:
                continue
            options.append(
                Choice(
                    version_id=canvas.version_id,
                    kind="delta",
                    source_version=other.version_id,
                    flips=flips,
                    slots=len(flips),
                )
            )
        options_by_version[canvas.version_id] = options

    best: Plan | None = None
    structural_rejections: dict[str, dict[str, Any]] = {}
    feasible_costs: list[int] = []

    for combo in product(*(options_by_version[v] for v in versions)):
        choices = {choice.version_id: choice for choice in combo}
        total = sum(choice.slots for choice in combo)
        chains, rejection = _evaluate(choices, roles, canvas_by_id)
        if rejection is None:
            assert chains is not None
            feasible_costs.append(total)
            full_versions = sorted(
                vid for vid, choice in choices.items() if choice.kind == "full"
            )
            candidate = Plan(
                choices=choices,
                total_slots=total,
                chains=chains,
                full_versions=full_versions,
            )
            if best is None or _cheaper(candidate, best):
                best = candidate
        else:
            key = rejection["message"]
            structural_rejections.setdefault(key, rejection)

    if best is None:
        # 没有任何可行方案：按题面三类分开答。
        reasons = list(structural_rejections.values())
        if any(r["code"] == PlanRejected.MISSING_GRANT for r in reasons):
            missing = next(r for r in reasons if r["code"] == PlanRejected.MISSING_GRANT)
            raise PlanRejected(PlanRejected.MISSING_GRANT, missing["message"], missing)
        conflict = next(
            (r for r in reasons if r["code"] == PlanRejected.CREDENTIAL_CONFLICT),
            reasons[0],
        )
        raise PlanRejected(
            PlanRejected.CREDENTIAL_CONFLICT, conflict["message"], conflict
        )

    if budget is not None and best.total_slots > budget:
        raise PlanRejected(
            PlanRejected.INSUFFICIENT_SLOTS,
            (
                f"最小可行舱位 {best.total_slots} 超过舱额 {budget}；"
                "授权与凭据均成立，纯粹是舱不够"
            ),
            {
                "budget": budget,
                "minimum_required": best.total_slots,
                "plan": best.to_dict(),
            },
        )

    best.rejected_chains = _collect_rejected_chain_notes(
        options_by_version, roles, canvas_by_id, best
    )
    return best


def _cheaper(candidate: Plan, best: Plan) -> bool:
    if candidate.total_slots != best.total_slots:
        return candidate.total_slots < best.total_slots
    if len(candidate.full_versions) != len(best.full_versions):
        return len(candidate.full_versions) > len(best.full_versions)
    return sum(len(c) for c in candidate.chains.values()) < sum(
        len(c) for c in best.chains.values()
    )


def _collect_rejected_chain_notes(
    options_by_version: dict[str, list[Choice]],
    roles: list[_RoleNeed],
    canvases: dict[str, Canvas],
    best: Plan,
) -> list[dict[str, Any]]:
    """记录“看起来更省但走不通”的链，供查验者核清原因。"""
    notes: list[dict[str, Any]] = []
    cheapest = min(
        (choice for options in options_by_version.values() for choice in options),
        key=lambda c: c.slots,
    )
    for role in roles:
        for wanted in sorted(role.needs):
            for choice in options_by_version[wanted]:
                if choice.kind != "delta":
                    continue
                assert choice.source_version is not None
                blocked = [
                    base
                    for base in {wanted, choice.source_version}
                    if base not in role.grants
                ]
                if blocked:
                    notes.append(
                        {
                            "role_id": role.role_id,
                            "chain": f"{wanted} <-delta({choice.slots}舱)- {choice.source_version}",
                            "would_cost_slots": choice.slots,
                            "blocked_versions": sorted(blocked),
                            "reason": PlanRejected.MISSING_GRANT,
                            "message": (
                                f"{role.role_id} 凭单不含 {sorted(blocked)}，"
                                "这条最省链授权走不通"
                            ),
                        }
                    )
    return notes
