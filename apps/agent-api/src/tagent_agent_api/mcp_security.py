from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class McpSecurityError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}:{message}")
        self.code = code
        self.message = message


BLOCKED_HOSTS = {"localhost", "metadata.google.internal"}
BLOCKED_SINGLE_LABELS = {"mysql", "redis", "bff", "web", "agent-api", "agent-worker"}
METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
}


def validate_mcp_http_url(
    url: str,
    *,
    allow_http: bool,
    allow_private_hosts: bool,
    allowed_hosts: list[str] | None = None,
    resolve_dns: bool = False,
) -> None:
    """校验 streamable HTTP MCP 地址，防止 Worker 变成内网探测跳板。

    保存配置时做无网络的静态校验；实际调用前可打开 DNS 校验，解析后的每个 IP
    都必须通过同一套私网/metadata 规则，避免域名解析绕过。
    """

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise McpSecurityError("MCP_URL_INVALID", "MCP URL 必须是 http/https 完整地址")
    if parsed.username or parsed.password:
        raise McpSecurityError("MCP_URL_CREDENTIAL_FORBIDDEN", "MCP URL 不能内嵌凭据")
    if parsed.scheme == "http" and not allow_http:
        raise McpSecurityError("MCP_HTTP_FORBIDDEN", "MCP 默认要求 HTTPS")
    host = parsed.hostname.strip().lower().rstrip(".")
    normalized_allowed = {item.lower().rstrip(".") for item in allowed_hosts or []}
    if normalized_allowed and host not in normalized_allowed:
        raise McpSecurityError("MCP_HOST_NOT_ALLOWED", "MCP Host 不在白名单中")
    if allow_private_hosts:
        return
    _validate_host_text(host)
    if resolve_dns:
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            infos = socket.getaddrinfo(host, port)
        except socket.gaierror as exc:
            raise McpSecurityError("MCP_DNS_FAILED", "MCP Host 解析失败") from exc
        for info in infos:
            address = info[4][0]
            _validate_ip(ipaddress.ip_address(address))


def _validate_host_text(host: str) -> None:
    if host in BLOCKED_HOSTS or host in BLOCKED_SINGLE_LABELS:
        raise McpSecurityError("MCP_PRIVATE_HOST_BLOCKED", "MCP Host 指向受保护地址")
    if "." not in host:
        # Docker Compose 服务名和企业内网短名常是单标签；默认禁止，必须由管理员显式放行。
        raise McpSecurityError("MCP_PRIVATE_HOST_BLOCKED", "MCP Host 不能是单标签内网名")
    try:
        _validate_ip(ipaddress.ip_address(host))
    except ValueError:
        return


def _validate_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if address in METADATA_IPS:
        raise McpSecurityError("MCP_METADATA_BLOCKED", "MCP Host 指向云元数据地址")
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_multicast
        or address.is_reserved
    ):
        raise McpSecurityError("MCP_PRIVATE_HOST_BLOCKED", "MCP Host 指向内网或保留地址")
