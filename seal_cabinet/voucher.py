from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .canonical import sign, verify
from .errors import CabinetDomainError


class VoucherError(CabinetDomainError):
    """凭单缺失、签名不符或授权不足。"""


@dataclass(frozen=True)
class Voucher:
    """某查版人名下的读图凭单：只凭它进离线柜取件。

    grants 是该角色被明确授权可读的具名版（version_id）集合。
    未列入的版读不到；差件链上的每个基图都必须在 grants 内，
    不能因为“解差件需要”而绕过去读别人归档的图。
    """

    cabinet_id: str
    role_id: str
    grants: frozenset[str]
    issued_at: str
    nonce: str
    signature: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "cabinet_id": self.cabinet_id,
            "role_id": self.role_id,
            "grants": sorted(self.grants),
            "issued_at": self.issued_at,
            "nonce": self.nonce,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Voucher":
        return cls(
            cabinet_id=data["cabinet_id"],
            role_id=data["role_id"],
            grants=frozenset(data["grants"]),
            issued_at=str(data["issued_at"]),
            nonce=str(data["nonce"]),
            signature=data["signature"],
        )

    def unsigned_payload(self) -> dict[str, Any]:
        return {
            "cabinet_id": self.cabinet_id,
            "role_id": self.role_id,
            "grants": sorted(self.grants),
            "issued_at": self.issued_at,
            "nonce": self.nonce,
        }

    def may_read(self, version_id: str) -> bool:
        return version_id in self.grants


def issue_voucher(
    cabinet_id: str,
    role_id: str,
    grants: list[str] | frozenset[str] | set[str],
    secret: bytes,
    *,
    issued_at: str = "1970-01-01T00:00:00Z",
    nonce: str | None = None,
) -> Voucher:
    payload = {
        "cabinet_id": cabinet_id,
        "role_id": role_id,
        "grants": sorted(set(grants)),
        "issued_at": issued_at,
        "nonce": nonce or f"{cabinet_id}:{role_id}",
    }
    return Voucher.from_dict({**payload, "signature": sign(payload, secret)})


def load_voucher(data: dict[str, Any], secret: bytes, *, cabinet_id: str) -> Voucher:
    """离线验单：柜号不符或 HMAC 不符一律按凭据矛盾拒收。"""
    voucher = Voucher.from_dict(data)
    if voucher.cabinet_id != cabinet_id:
        raise VoucherError(
            f"凭单属于藏柜 {voucher.cabinet_id}，与本柜 {cabinet_id} 不符"
        )
    if not verify(voucher.unsigned_payload(), secret, voucher.signature):
        raise VoucherError(f"角色 {voucher.role_id} 的凭单签名不符（凭据矛盾）")
    return voucher


def explain_grants(voucher: Voucher, version_ids: list[str]) -> dict[str, bool]:
    """签收前自查：本角色对每个具名版到底有没有读权。"""
    return {vid: voucher.may_read(vid) for vid in version_ids}
