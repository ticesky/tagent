from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet


def _fernet(secret: str) -> Fernet:
    """把任意部署密钥稳定派生为 Fernet key。

    生产环境应使用 KMS 或 Secret Manager 注入强随机值；这里不要求用户手工生成
    Fernet 格式，降低本机开发出错概率。
    """

    digest = hashlib.sha256(secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value: str, secret: str) -> bytes:
    return _fernet(secret).encrypt(value.encode())


def decrypt_secret(value: bytes, secret: str) -> str:
    return _fernet(secret).decrypt(value).decode()


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
