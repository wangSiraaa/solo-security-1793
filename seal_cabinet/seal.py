from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

from .canonical import canonical_bytes, sign, verify
from .errors import CabinetDomainError
from .grid import Canvas, Cell


class SealError(CabinetDomainError):
    """封存件制作或校验失败。"""


@dataclass(frozen=True)
class FullSeal:
    """整封：完整保存一版真图，固定占整封舱位。"""

    kind: str
    seal_id: str
    version_id: str
    edition: int
    rows: int
    cols: int
    bits: tuple[tuple[int, int], ...]
    content_hash: str
    signature: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "seal_id": self.seal_id,
            "version_id": self.version_id,
            "edition": self.edition,
            "rows": self.rows,
            "cols": self.cols,
            "bits": [list(row) for row in self.bits],
            "content_hash": self.content_hash,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FullSeal":
        return cls(
            kind=data["kind"],
            seal_id=data["seal_id"],
            version_id=data["version_id"],
            edition=int(data["edition"]),
            rows=int(data["rows"]),
            cols=int(data["cols"]),
            bits=tuple(tuple(int(v) for v in row) for row in data["bits"]),
            content_hash=data["content_hash"],
            signature=data["signature"],
        )

    def unsigned_payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "seal_id": self.seal_id,
            "version_id": self.version_id,
            "edition": self.edition,
            "rows": self.rows,
            "cols": self.cols,
            "bits": [list(row) for row in self.bits],
            "content_hash": self.content_hash,
        }

    def slots(self, full_cost: int) -> int:
        return full_cost
    def check(self, secret: bytes) -> None:
        if not verify(self.unsigned_payload(), secret, self.signature):
            raise SealError(f"整封 {self.seal_id} 签名不符，封存件被改动过")
        canvas = Canvas.from_rows(
            self.version_id, self.bits, edition=self.edition
        )
        if canvas.content_hash != self.content_hash:
            raise SealError(f"整封 {self.seal_id} 内容哈希与网格不一致")


@dataclass(frozen=True)
class DeltaSeal:
    """差件：只保存具名源版上的确切翻转格清单。

    必备四要素：源版 source、目标版 target、格清单 flips、制作时的本馆验图结果
    inspection（源/目标内容哈希逐格核对结论）。
    """

    kind: str
    seal_id: str
    source_version: str
    source_edition: int
    target_version: str
    target_edition: int
    flips: tuple[Cell, ...]
    source_hash: str
    target_hash: str
    inspection: dict[str, Any]
    signature: str

    @property
    def flip_count(self) -> int:
        return len(self.flips)

    def slots(self, full_cost: int) -> int:
        # 差件本身不占整封舱：每翻一格占 1 舱。
        return self.flip_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "seal_id": self.seal_id,
            "source_version": self.source_version,
            "source_edition": self.source_edition,
            "target_version": self.target_version,
            "target_edition": self.target_edition,
            "flips": [list(cell) for cell in self.flips],
            "source_hash": self.source_hash,
            "target_hash": self.target_hash,
            "inspection": self.inspection,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DeltaSeal":
        return cls(
            kind=data["kind"],
            seal_id=data["seal_id"],
            source_version=data["source_version"],
            source_edition=int(data["source_edition"]),
            target_version=data["target_version"],
            target_edition=int(data["target_edition"]),
            flips=tuple((int(r), int(c)) for r, c in data["flips"]),
            source_hash=data["source_hash"],
            target_hash=data["target_hash"],
            inspection=dict(data["inspection"]),
            signature=data["signature"],
        )

    def unsigned_payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "seal_id": self.seal_id,
            "source_version": self.source_version,
            "source_edition": self.source_edition,
            "target_version": self.target_version,
            "target_edition": self.target_edition,
            "flips": [list(cell) for cell in self.flips],
            "source_hash": self.source_hash,
            "target_hash": self.target_hash,
            "inspection": self.inspection,
        }

    def check(self, secret: bytes) -> None:
        if not verify(self.unsigned_payload(), secret, self.signature):
            raise SealError(f"差件 {self.seal_id} 签名不符，封存件被改动过")
        if not self.flips:
            raise SealError(f"差件 {self.seal_id} 不允许零格差：零头不能无中生有")
        if len(set(self.flips)) != len(self.flips):
            raise SealError(f"差件 {self.seal_id} 格清单重复")
        if self.inspection.get("verdict") != "pass":
            raise SealError(f"差件 {self.seal_id} 缺少通过的本馆验图结果")
        expected = {
            "source_version": self.source_version,
            "source_edition": self.source_edition,
            "target_version": self.target_version,
            "target_edition": self.target_edition,
            "flip_count": self.flip_count,
        }
        for key, value in expected.items():
            if self.inspection.get(key) != value:
                raise SealError(f"差件 {self.seal_id} 验图记录与封件字段矛盾: {key}")


def diff_grids(source: Canvas, target: Canvas) -> tuple[Cell, ...]:
    """导出两块实际固定画布之间的确切二值翻转格清单。"""
    if (source.rows, source.cols) != (target.rows, target.cols):
        raise SealError("源图与目标图尺寸不同，不能逐格翻转")
    flips = tuple(
        (r, c)
        for r in range(source.rows)
        for c in range(source.cols)
        if source.bits[r][c] != target.bits[r][c]
    )
    return flips


def make_full(canvas: Canvas, secret: bytes) -> FullSeal:
    payload = {
        "kind": "full",
        "seal_id": f"full-{canvas.version_id}-ed{canvas.edition}",
        "version_id": canvas.version_id,
        "edition": canvas.edition,
        "rows": canvas.rows,
        "cols": canvas.cols,
        "bits": [list(row) for row in canvas.bits],
        "content_hash": canvas.content_hash,
    }
    return FullSeal.from_dict({**payload, "signature": sign(payload, secret)})


def make_delta(source: Canvas, target: Canvas, secret: bytes) -> DeltaSeal:
    """从两份实际固定画布导出差件，并当场回放验图。"""
    flips = diff_grids(source, target)
    if not flips:
        raise SealError(
            f"{source.version_id} 与 {target.version_id} 外观无差异，"
            "不允许制作零格差件"
        )
    replayed = source.with_flips(flips)
    verdict = replayed.content_hash == target.content_hash
    inspection = {
        "verdict": "pass" if verdict else "fail",
        "source_version": source.version_id,
        "source_edition": source.edition,
        "target_version": target.version_id,
        "target_edition": target.edition,
        "flip_count": len(flips),
        "replayed_hash": replayed.content_hash,
        "target_hash": target.content_hash,
    }
    if not verdict:
        raise SealError("本馆验图失败：逐格翻转后与目标图不一致")
    payload = {
        "kind": "delta",
        "seal_id": (
            f"delta-{source.version_id}-ed{source.edition}"
            f"->-{target.version_id}-ed{target.edition}"
        ),
        "source_version": source.version_id,
        "source_edition": source.edition,
        "target_version": target.version_id,
        "target_edition": target.edition,
        "flips": [list(cell) for cell in flips],
        "source_hash": source.content_hash,
        "target_hash": target.content_hash,
        "inspection": inspection,
    }
    return DeltaSeal.from_dict({**payload, "signature": sign(payload, secret)})


def seal_fingerprint(seal: FullSeal | DeltaSeal) -> str:
    digest = hashlib.sha256(canonical_bytes(seal.unsigned_payload())).hexdigest()
    return f"seal:{digest}"
