from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import CabinetDomainError
from .grid import Canvas, Cell
from .seal import DeltaSeal, FullSeal


class ReplayError(CabinetDomainError):
    """逐格回放无法闭合到目标版。"""


@dataclass
class ReplayStep:
    order: int
    seal_id: str
    kind: str
    version_id: str
    edition: int
    flips: tuple[Cell, ...] = ()
    content_hash: str = ""


@dataclass
class ReplayTrace:
    """从整封出发、逐差件逐格翻转的完整重放轨迹。"""

    target_version: str
    steps: list[ReplayStep] = field(default_factory=list)
    chain_version_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_version": self.target_version,
            "chain": self.chain_version_ids,
            "steps": [
                {
                    "order": step.order,
                    "seal_id": step.seal_id,
                    "kind": step.kind,
                    "version_id": step.version_id,
                    "edition": step.edition,
                    "flips": [list(cell) for cell in step.flips],
                    "content_hash": step.content_hash,
                }
                for step in self.steps
            ],
        }


def _require_identity(canvas: Canvas, version_id: str, edition: int) -> None:
    if canvas.version_id != version_id or canvas.edition != edition:
        raise ReplayError(
            f"版次不符：链上要求 {version_id}#ed{edition}，"
            f"实际为 {canvas.version_id}#ed{canvas.edition}"
        )


def replay(
    target_version: str,
    target_edition: int,
    ordered_seals: list[FullSeal | DeltaSeal],
    *,
    expected_hash: str | None = None,
) -> tuple[Canvas, ReplayTrace]:
    """从源（整封）逐格生成目标图。

    ``ordered_seals`` 必须以一个整封开头，后面接 0..N 个差件；
    每一步都核对具名版与版次，最后核回目标内容哈希与版次。
    不同版即使外观重合，也因 version_id/edition 不同而不能互相顶替。
    """
    if not ordered_seals:
        raise ReplayError("重放链为空")
    anchor = ordered_seals[0]
    if not isinstance(anchor, FullSeal):
        raise ReplayError("重放链必须以一个实存整封开头，纯差件环无法落锚")

    canvas = Canvas.from_rows(
        anchor.version_id, anchor.bits, edition=anchor.edition
    )
    _require_identity(canvas, anchor.version_id, anchor.edition)
    trace = ReplayTrace(target_version=target_version)
    trace.steps.append(
        ReplayStep(
            order=0,
            seal_id=anchor.seal_id,
            kind="full",
            version_id=anchor.version_id,
            edition=anchor.edition,
            content_hash=canvas.content_hash,
        )
    )
    trace.chain_version_ids.append(anchor.version_id)
    seen = {anchor.seal_id}

    for order, seal in enumerate(ordered_seals[1:], start=1):
        if not isinstance(seal, DeltaSeal):
            raise ReplayError("整封之后只允许接差件，每张版只选一个保存办法")
        if seal.seal_id in seen:
            raise ReplayError("重放链出现重复封件，依赖不是有限链")
        seen.add(seal.seal_id)
        _require_identity(canvas, seal.source_version, seal.source_edition)
        before = canvas.content_hash
        if before != seal.source_hash:
            raise ReplayError(
                f"差件 {seal.seal_id} 的源哈希与当前画布不符：链断裂"
            )
        canvas = canvas.with_flips(seal.flips)
        if canvas.content_hash != seal.target_hash:
            raise ReplayError(
                f"差件 {seal.seal_id} 逐格翻转后未得到登记的目标哈希"
            )
        # 差件把画布从源版切换为具名目标版：外观之外，版身份也随之切换。
        canvas = Canvas.from_rows(
            seal.target_version,
            canvas.bits,
            edition=seal.target_edition,
        )
        trace.steps.append(
            ReplayStep(
                order=order,
                seal_id=seal.seal_id,
                kind="delta",
                version_id=seal.target_version,
                edition=seal.target_edition,
                flips=seal.flips,
                content_hash=canvas.content_hash,
            )
        )
        trace.chain_version_ids.append(seal.target_version)

    _require_identity(canvas, target_version, target_edition)
    if expected_hash is not None and canvas.content_hash != expected_hash:
        raise ReplayError("目标内容哈希核验失败")
    return canvas, trace
