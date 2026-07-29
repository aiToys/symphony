"""通用工具与共享常量：消除跨模块重复的时间/ID 生成、命名规范化、类型别名。

作为最底层工具模块，core 与 api 均可依赖，不引入业务概念，避免循环依赖。
"""

import hashlib
import ipaddress
import re
import socket
from datetime import UTC, datetime
from typing import Literal, overload
from urllib.parse import urlparse
from uuid import uuid4

# 业务标识符格式：字母/数字/下划线/连字符，1-64 字符（tenant_id、agent 稳定 id 共用）
ID_RE = r"^[A-Za-z0-9_\-]{1,64}$"

# 内置 skill 的虚拟租户标识：所有租户可见，但禁止被覆盖。统一常量避免 "_builtin" 散落
BUILTIN_TENANT = "_builtin"

# 执行模式：sync 阻塞返回 / async 入队轮询
RunMode = Literal["sync", "async"]


def utc_now() -> datetime:
    """当前 UTC 时间（带 tzinfo）。"""
    return datetime.now(UTC)


@overload
def aware_utc(dt: None) -> None: ...
@overload
def aware_utc(dt: datetime) -> datetime: ...
def aware_utc(dt: datetime | None) -> datetime | None:
    """规范化 datetime 为 tz-aware UTC。

    SQLite 不原生支持时区，SQLAlchemy 读回 naive datetime（即便列声明
    ``timezone=True``）。此 helper 在 store 转换层把关：naive 视作 UTC 并
    附加 tzinfo，aware 原样返回，None 透传——确保模型层始终拿到 aware UTC，
    与 ``utc_now()`` 比较时不会 naive/aware 混比抛 TypeError。
    """
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def empty_usage() -> dict[str, int]:
    """零 token 用量字典（input/output/total 三键）。

    单一来源，供 agent 递归兜底、编排累计初值等共享，避免零值字面量散落多模块。
    """
    return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def uuid_hex() -> str:
    """生成 32 位无连字符的 UUID（适合作为业务主键）。"""
    return uuid4().hex


def slugify(name: str) -> str:
    """规范化名称为合法标识符：小写 + 空格/连字符转下划线，并移除非 ASCII 字符。

    用于 skill namespace 与 team worker tool 名生成（langchain tool name 要求
    ``^[a-zA-Z0-9_-]+$``）。纯非 ASCII 名（如中文）无法保留语义时回退为确定性 hash，
    保证合法且稳定，避免真实 LLM 下 tool name 校验失败。
    """
    s = name.lower().replace(" ", "_").replace("-", "_")
    s = re.sub(r"[^a-z0-9_]", "", s)
    if s:
        return s
    # 全非 ASCII（如纯中文）：确定性 hash 保证合法且稳定（非安全用途）
    return "ns_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


def _ip_is_internal(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """IP 是否属于内网/保留/环回等不可达地址段。"""
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _host_is_internal_ip(host: str) -> bool:
    """host 是否解析为内网/保留 IP。

    覆盖标准点分 IPv4、IPv6，以及非标准 IPv4 表示（十进制整数 2130706433、
    十六进制 0x7f000001、八进制 0177.0.0.1）--socket.inet_aton 统一规范化。
    域名返回 False（字面检查通过，DNS rebinding 由生产 egress 防火墙兜底）。
    """
    try:
        return _ip_is_internal(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        return _ip_is_internal(ipaddress.ip_address(socket.inet_ntoa(socket.inet_aton(host))))
    except OSError:
        return False


def validate_safe_url(url: str) -> str:
    """校验 URL 防 SSRF：仅允许 http/https，拒绝 localhost 与内网/保留 IP。

    覆盖租户直接配置内网地址的攻击面（如 169.254.169.254 云元数据、
    127.0.0.1、10/8、172.16/12、192.168/16、::1，及其十进制/十六进制/八进制变体）。
    域名指向内网（DNS rebinding）需生产出口防火墙兜底。
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"URL scheme 仅支持 http/https: {parsed.scheme or '(空)'}")
    host = parsed.hostname
    if not host:
        raise ValueError("URL 缺少 host")
    if host.lower() in ("localhost", "localhost."):
        raise ValueError("禁止访问 localhost")
    if _host_is_internal_ip(host):
        raise ValueError(f"禁止访问内网/保留地址: {host}")
    return url
