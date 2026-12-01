from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable

from .canonical import canonical_bytes, canonical_hash

# 格坐标统一用 (行, 列)，从 0 开始；对外展示为 r{行}c{列}。
Cell = tuple[int, int]


@dataclass(frozen=True)
class Canvas:
    """一块实际固定的二值画布，即一版“真图”。

    版的身份是 ``version_id``（具名真图 + 版次），不是外观：
    两个版即使矩阵完全相同、内容哈希相同，也是各自独立的版，各有来由。
    """

    version_id: str
    edition: int
    rows: int
    cols: int
    bits: tuple[tuple[int, int], ...]
    note: str = ""

    @classmethod
    def from_rows(
        cls,
        version_id: str,
        rows: Iterable[Iterable[int]],
        *,
        edition: int = 1,
        note: str = "",
    ) -> "Canvas":
        matrix = tuple(tuple(int(v) for v in row) for row in rows)
        if not matrix or not matrix[0]:
            raise ValueError("画布至少要有一行一列")
        cols = len(matrix[0])
        if any(len(row) != cols for row in matrix):
            raise ValueError("画布各行长度必须一致")
        for row in matrix:
            if any(v not in (0, 1) for v in row):
                raise ValueError("画布只能含二值 0/1")
        return cls(
            version_id=version_id,
            edition=edition,
            rows=len(matrix),
            cols=cols,
            bits=matrix,
            note=note,
        )

    @property
    def matrix(self) -> list[list[int]]:
        return [list(row) for row in self.bits]

    @property
    def content_hash(self) -> str:
        """只对网格外观取哈希，不含版次：外观重合的两版该值相同。"""
        return canonical_hash([list(row) for row in self.bits], prefix="content:")

    def identity(self) -> dict[str, object]:
        """版次凭据：身份与外观分开验。"""
        return {
            "version_id": self.version_id,
            "edition": self.edition,
            "content_hash": self.content_hash,
        }

    def cell(self, at: Cell) -> int:
        r, c = at
        self._check_bounds(at)
        return self.bits[r][c]

    def with_flips(self, flips: Iterable[Cell]) -> "Canvas":
        """逐格翻转后返回新矩阵（不改变版身份字段，仅作回放中间态）。"""
        matrix = self.matrix
        for at in flips:
            r, c = at
            self._check_bounds(at)
            matrix[r][c] ^= 1
        return Canvas.from_rows(
            self.version_id,
            matrix,
            edition=self.edition,
            note=self.note,
        )

    def render_pbm(self) -> bytes:
        """导出纯标准库可写的 P1 PBM 位图（黑=1 墨格）。"""
        lines = [
            "P1",
            f"# {self.version_id} edition={self.edition} {self.content_hash[:12]}",
            f"{self.cols} {self.rows}",
        ]
        for row in self.bits:
            lines.append(" ".join(str(v) for v in row))
        return ("\n".join(lines) + "\n").encode("ascii")

    def unicode_art(self) -> str:
        return "\n".join(
            "".join("█" if v else "·" for v in row) for row in self.bits
        )

    def _check_bounds(self, at: Cell) -> None:
        r, c = at
        if not (0 <= r < self.rows and 0 <= c < self.cols):
            raise ValueError(f"格坐标越界: {at} 不在 {self.rows}x{self.cols} 内")

    def digest_payload(self) -> bytes:
        """封存件签名覆盖的规范字节。"""
        return canonical_bytes(
            {
                "version_id": self.version_id,
                "edition": self.edition,
                "rows": self.rows,
                "cols": self.cols,
                "bits": [list(row) for row in self.bits],
            }
        )

    def fingerprint_line(self) -> str:
        return f"{self.version_id}#ed{self.edition} {self.content_hash[:16]}"

    def __hash__(self) -> int:
        return int(hashlib.sha256(self.digest_payload()).hexdigest(), 16)
