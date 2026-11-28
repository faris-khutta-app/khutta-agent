"""Allowlist enforcement for paths, commands and outbound URLs."""
import ipaddress
import os
import shlex
import socket
from urllib.parse import urlparse

from .config import settings


class PolicyError(Exception):
    """Raised when an action falls outside the allowlist."""


def resolve_allowed_path(path: str, must_exist: bool = False) -> str:
    """Resolve `path` (relative paths are inside WORKSPACE_DIR) and verify it lives
    inside an allowed root after resolving symlinks and `..`."""
    if not path or "\x00" in path:
        raise PolicyError("مسار غير صالح")
    base = settings.workspace_dir
    full = path if os.path.isabs(path) else os.path.join(base, path)
    real = os.path.realpath(full)
    for root in settings.allowed_paths:
        if real == root or real.startswith(root + os.sep):
            if must_exist and not os.path.exists(real):
                raise PolicyError(f"المسار غير موجود: {path}")
            return real
    raise PolicyError(f"المسار خارج المسارات المسموحة: {path}")


def parse_allowed_command(command: str) -> list[str]:
    """Split a command without a shell and check it against the allowlist."""
    try:
        argv = shlex.split(command)
    except ValueError as e:
        raise PolicyError(f"أمر غير صالح: {e}")
    if not argv:
        raise PolicyError("أمر فارغ")
    if argv[0] not in settings.allowed_commands:
        raise PolicyError(f"الأمر غير مسموح: {argv[0]}")
    for a in argv[1:]:
        if a.startswith("-"):
            continue
        if a.startswith(("/", ".", "~")) or ".." in a:
            resolve_allowed_path(a)
    return argv


def check_public_url(url: str) -> str:
    """Block non-http(s) URLs and hosts resolving to private/loopback addresses (SSRF)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise PolicyError("الرابط يجب أن يبدأ بـ http أو https")
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except socket.gaierror:
        raise PolicyError("تعذر تحليل اسم المضيف")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise PolicyError("الوصول إلى عناوين داخلية غير مسموح")
    return url
