import hashlib
import hmac
import posixpath
import re
import secrets
from ipaddress import ip_address
from urllib.parse import unquote, urlsplit

from argon2 import PasswordHasher
from fastapi import HTTPException, Request

password_hasher = PasswordHasher()


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def keyed(settings, value: str):
    return hmac.new(settings.app_secret.encode(), value.encode(), hashlib.sha256).hexdigest()


def client_ip(request: Request):
    peer = request.client.host if request.client else "unknown"
    try:
        settings = request.app.state.settings
        internal = settings.nginx_internal and peer == "127.0.0.1"
        if internal or any(ip_address(peer) in net for net in settings.proxies):
            # The edge overwrites this header; never consume arbitrary X-Forwarded-For.
            return str(ip_address(request.headers.get("x-real-ip", peer)))
    except ValueError:
        pass
    return peer


def check_origin(request: Request):
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != request.app.state.settings.public_base_url:
        raise HTTPException(403, "请求来源不匹配")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "不允许跨站请求")


def new_token():
    return secrets.token_urlsafe(32)


def validate_url(value: str, settings, *, reject_local=True):
    if any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value:
        raise HTTPException(422, "网址不能包含空白、控制字符或反斜线")
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ValueError()
        _ = parts.port
        hostname = parts.hostname.encode("idna").decode()
        if len(hostname) > 253:
            raise ValueError()
    except (ValueError, UnicodeError):
        raise HTTPException(422, "请输入完整的 HTTP/HTTPS 网址") from None
    normalized_path = posixpath.normpath(re.sub(r"/+", "/", unquote(parts.path)))
    if (
        reject_local
        and parts.hostname.lower() in settings.hosts
        and normalized_path.lower().startswith(("/s/", "/q/"))
    ):
        raise HTTPException(422, "目标不能指向本站短链接或二维码入口")
    return value
