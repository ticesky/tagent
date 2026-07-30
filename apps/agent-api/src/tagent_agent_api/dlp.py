from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DlpViolation:
    rule_id: str
    content_hash: str


PATTERNS = {
    "PRIVATE_KEY": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "BEARER_TOKEN": re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}", re.IGNORECASE),
    "COMMON_API_KEY": re.compile(r"\b(?:sk|api)[-_][A-Za-z0-9_-]{20,}\b", re.IGNORECASE),
    "DATABASE_URL": re.compile(r"\b(?:mysql|postgres(?:ql)?|mongodb)://[^\s]+", re.IGNORECASE),
}


def inspect_egress(text: str) -> DlpViolation | None:
    """只返回规则和哈希，API 不得把命中的敏感原文写入响应、日志或审计。"""

    for rule_id, pattern in PATTERNS.items():
        if pattern.search(text):
            return DlpViolation(rule_id, hashlib.sha256(text.encode()).hexdigest())
    return None
