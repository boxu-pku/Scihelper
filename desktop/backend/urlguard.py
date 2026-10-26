"""backend/urlguard.py — 出网统一防护（SSRF，P0）。

服务端任何对外 URL 请求（P1 的 Crossref 客户端及此后一切外呼）必须先过
check(url)：仅允许 http/https；解析全部地址后拒绝 localhost、环回、
私有、链路本地与保留地址。校验通过返回原 URL，不通过抛 ValueError。
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


_CGNAT = ipaddress.ip_network("100.64.0.0/10")   # RFC 6598 运营商级 NAT，Python is_private 不含此段


def _bad_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return (
        a.is_private or a.is_loopback or a.is_link_local
        or a.is_reserved or a.is_multicast or a.is_unspecified
        or a in _CGNAT
    )


def check(url: str) -> str:
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("仅允许 http/https 协议: %s" % url)
    host = (u.hostname or "").strip()
    if not host:
        raise ValueError("URL 缺少主机名: %s" % url)
    if host.lower() in ("localhost",) or host.endswith(".localhost"):
        raise ValueError("拒绝 localhost 主机: %s" % url)
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ValueError("主机名解析失败 %s: %s" % (host, e))
    ips = {info[4][0] for info in infos}
    for ip in ips:
        if _bad_ip(ip):
            raise ValueError("拒绝内网/环回/保留地址 %s (%s)" % (host, ip))
    return url
