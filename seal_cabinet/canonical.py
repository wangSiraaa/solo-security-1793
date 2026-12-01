from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def canonical_bytes(value: Any) -> bytes:
    """确定性语义编码：同值同字节，供哈希与 HMAC 使用。"""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_hash(value: Any, prefix: str = "") -> str:
    digest = hashlib.sha256(canonical_bytes(value)).hexdigest()
    return f"{prefix}{digest}" if prefix else digest


def sign(payload: Any, secret: bytes) -> str:
    return hmac.new(secret, canonical_bytes(payload), hashlib.sha256).hexdigest()


def verify(payload: Any, secret: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(payload, secret), signature)


def no_duplicate_object_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 出现重复键: {key}")
        result[key] = value
    return result
