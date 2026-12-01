from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .canonical import no_duplicate_object_keys
from .errors import CabinetDomainError
from .grid import Canvas
from .replay import ReplayTrace, replay
from .seal import DeltaSeal, FullSeal, seal_fingerprint
from .voucher import Voucher, VoucherError, load_voucher


class CabinetError(CabinetDomainError):
    """藏柜落盘、清单或取件过程出错。"""


@dataclass
class DrawReport:
    role_id: str
    target_version: str
    target_edition: int
    ok: bool
    slots_used_by_chain: int
    chain: list[str]
    content_hash: str
    trace: ReplayTrace
    output_path: str = ""
    pbm_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "role_id": self.role_id,
            "target_version": self.target_version,
            "target_edition": self.target_edition,
            "ok": self.ok,
            "slots_used_by_chain": self.slots_used_by_chain,
            "chain": self.chain,
            "content_hash": self.content_hash,
            "output_path": self.output_path,
            "pbm_path": self.pbm_path,
            "trace": self.trace.to_dict(),
        }
        return payload


class Cabinet:
    """小型离线藏柜：封存件 JSON + 清单，全部可离线核验。"""

    FULL_COST_DEFAULT = 3

    def __init__(self, root: str | Path, *, full_cost: int = FULL_COST_DEFAULT):
        self.root = Path(root)
        self.seals_dir = self.root / "seals"
        self.vouchers_dir = self.root / "vouchers"
        self.manifests_dir = self.root / "manifests"
        self.full_cost = full_cost

    # ---------- 初始化与密钥 ----------

    def init(self, cabinet_id: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.seals_dir.mkdir(exist_ok=True)
        self.vouchers_dir.mkdir(exist_ok=True)
        self.manifests_dir.mkdir(exist_ok=True)
        meta_path = self.root / "cabinet.json"
        if meta_path.exists():
            raise CabinetError(f"藏柜已存在: {meta_path}")
        secret = os.urandom(32)
        meta = {
            "cabinet_id": cabinet_id,
            "full_cost": self.full_cost,
            "secret_hex": secret.hex(),
        }
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @property
    def meta_path(self) -> Path:
        return self.root / "cabinet.json"

    def _load_meta(self) -> dict[str, Any]:
        if not self.meta_path.exists():
            raise CabinetError("藏柜尚未初始化，请先 init")
        return json.loads(self.meta_path.read_text(encoding="utf-8"))

    @property
    def cabinet_id(self) -> str:
        return self._load_meta()["cabinet_id"]

    @property
    def secret(self) -> bytes:
        return bytes.fromhex(self._load_meta()["secret_hex"])

    # ---------- 封件落盘 ----------

    def commit(self, seal: FullSeal | DeltaSeal) -> Path:
        seal.check(self.secret)
        path = self.seals_dir / f"{seal.seal_id}.json"
        if path.exists():
            raise CabinetError(f"封件已存在: {seal.seal_id}")
        path.write_text(
            json.dumps(seal.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def load_seal(self, seal_id: str) -> FullSeal | DeltaSeal:
        path = self.seals_dir / f"{seal_id}.json"
        if not path.exists():
            raise CabinetError(f"封件不在柜中: {seal_id}")
        data = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=no_duplicate_object_keys,
        )
        seal: FullSeal | DeltaSeal
        if data["kind"] == "full":
            seal = FullSeal.from_dict(data)
        elif data["kind"] == "delta":
            seal = DeltaSeal.from_dict(data)
        else:
            raise CabinetError(f"未知封件种类: {data['kind']}")
        seal.check(self.secret)
        return seal

    def write_manifest(
        self,
        manifest_id: str,
        canvases: list[Canvas],
        seal_ids_by_version: dict[str, str],
        *,
        budget: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> Path:
        records: list[dict[str, Any]] = []
        total = 0
        for canvas in canvases:
            seal_id_value = seal_ids_by_version[canvas.version_id]
            seal = self.load_seal(seal_id_value)
            total += seal.slots(self.full_cost)
            records.append(
                {
                    "version_id": canvas.version_id,
                    "edition": canvas.edition,
                    "content_hash": canvas.content_hash,
                    "seal_id": seal_id_value,
                    "seal_kind": seal.kind,
                    "slots": seal.slots(self.full_cost),
                    "seal_fingerprint": seal_fingerprint(seal),
                }
            )
        manifest = {
            "manifest_id": manifest_id,
            "cabinet_id": self.cabinet_id,
            "full_cost": self.full_cost,
            "budget": budget,
            "total_slots": total,
            "within_budget": budget is None or total <= budget,
            "versions": records,
        }
        if extra:
            manifest["extra"] = extra
        path = self.manifests_dir / f"{manifest_id}.json"
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path

    def load_manifest(self, manifest_id: str) -> dict[str, Any]:
        path = self.manifests_dir / f"{manifest_id}.json"
        if not path.exists():
            raise CabinetError(f"清单不存在: {manifest_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    # ---------- 凭单 ----------

    def save_voucher(self, voucher: Voucher) -> Path:
        path = self.vouchers_dir / f"{voucher.role_id}.json"
        path.write_text(
            json.dumps(voucher.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def load_voucher_file(self, path: str | Path) -> Voucher:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return load_voucher(data, self.secret, cabinet_id=self.cabinet_id)

    # ---------- 只凭本角色凭单取件 ----------

    def _resolve_chain(
        self, target_version: str, manifest: dict[str, Any]
    ) -> list[str]:
        by_version = {r["version_id"]: r for r in manifest["versions"]}
        if target_version not in by_version:
            raise CabinetError(f"清单未收录目标版: {target_version}")
        seal_ids: list[str] = []
        current = target_version
        seen: set[str] = set()
        while True:
            if current in seen:
                raise CabinetError(f"{target_version} 的封件依赖回环，无法落锚")
            seen.add(current)
            record = by_version.get(current)
            if record is None:
                raise CabinetError(f"链上缺版: {current}")
            seal = self.load_seal(record["seal_id"])
            seal_ids.append(record["seal_id"])
            if isinstance(seal, FullSeal):
                break
            assert isinstance(seal, DeltaSeal)
            current = seal.source_version
        seal_ids.reverse()
        return seal_ids

    def _authorize_chain(
        self, voucher: Voucher, seal_ids: list[str], target_version: str
    ) -> list[str]:
        """先做纯授权判断：链上任一版不在凭单内，直接拒，不读网格内容。"""
        chain_versions: list[str] = []
        for seal_id_value in seal_ids:
            seal = self.load_seal(seal_id_value)
            version_id = (
                seal.version_id
                if isinstance(seal, FullSeal)
                else seal.target_version
            )
            chain_versions.append(version_id)
            if not voucher.may_read(version_id):
                raise VoucherError(
                    f"角色 {voucher.role_id} 凭单未授权 {version_id}"
                    f"（重放 {target_version} 的链 {chain_versions}）；"
                    "不能因解差件需要绕读别人的图"
                )
        return chain_versions

    def draw(
        self,
        voucher: Voucher,
        target_version: str,
        manifest_id: str,
        *,
        out_dir: str | Path | None = None,
    ) -> DrawReport:
        """从新柜只凭本角色凭单复画一版，并验版次/内容哈希。"""
        manifest = self.load_manifest(manifest_id)
        record = next(
            (r for r in manifest["versions"] if r["version_id"] == target_version),
            None,
        )
        if record is None:
            raise CabinetError(f"清单 {manifest_id} 未收录 {target_version}")

        seal_ids = self._resolve_chain(target_version, manifest)
        chain_versions = self._authorize_chain(voucher, seal_ids, target_version)
        seals = [self.load_seal(sid) for sid in seal_ids]
        canvas, trace = replay(
            target_version,
            int(record["edition"]),
            seals,
            expected_hash=record["content_hash"],
        )

        slots = sum(seal.slots(self.full_cost) for seal in seals)
        out_dir = Path(out_dir or self.root / "drawn")
        out_dir.mkdir(parents=True, exist_ok=True)
        base = f"{voucher.role_id}--{target_version}"
        json_path = out_dir / f"{base}.json"
        pbm_path = out_dir / f"{base}.pbm"
        json_path.write_text(
            json.dumps(
                {
                    "version_id": canvas.version_id,
                    "edition": canvas.edition,
                    "matrix": canvas.matrix,
                    "content_hash": canvas.content_hash,
                    "verified": True,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        pbm_path.write_bytes(canvas.render_pbm())
        return DrawReport(
            role_id=voucher.role_id,
            target_version=target_version,
            target_edition=canvas.edition,
            ok=True,
            slots_used_by_chain=slots,
            chain=chain_versions,
            content_hash=canvas.content_hash,
            trace=trace,
            output_path=str(json_path),
            pbm_path=str(pbm_path),
        )

    def verify_manifest(self, manifest_id: str) -> dict[str, Any]:
        """库管全量核验：封件签名、舱位、逐链回放与版次。"""
        manifest = self.load_manifest(manifest_id)
        total = 0
        results = []
        for record in manifest["versions"]:
            seal_ids = self._resolve_chain(record["version_id"], manifest)
            seals = [self.load_seal(sid) for sid in seal_ids]
            canvas, _ = replay(
                record["version_id"],
                int(record["edition"]),
                seals,
                expected_hash=record["content_hash"],
            )
            chain_slots = sum(seal.slots(self.full_cost) for seal in seals)
            total += record["slots"]
            results.append(
                {
                    "version_id": record["version_id"],
                    "edition": record["edition"],
                    "ok": True,
                    "own_seal_slots": record["slots"],
                    "replay_chain": [
                        s.version_id if isinstance(s, FullSeal) else s.target_version
                        for s in seals
                    ],
                    "replay_chain_slots": chain_slots,
                    "content_hash": canvas.content_hash,
                }
            )
        return {
            "manifest_id": manifest_id,
            "cabinet_id": self.cabinet_id,
            "all_ok": True,
            "sum_own_seal_slots": total,
            "manifest_total_slots": manifest["total_slots"],
            "results": results,
        }


def load_canvas(path: str | Path) -> Canvas:
    """读取锁版工台导出的实际固定画布 JSON。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Canvas.from_rows(
        data["version_id"],
        data["bits"],
        edition=int(data.get("edition", 1)),
        note=str(data.get("note", "")),
    )
