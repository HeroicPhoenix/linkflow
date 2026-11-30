"""Allowlisted public footer settings; never serialize the deployment environment."""

import os
from html import escape

from pydantic import HttpUrl, TypeAdapter, ValidationError


def registration_config(prefix: str, default_url: str) -> dict:
    visible = os.getenv(f"{prefix}_FOOTER_VISIBLE", "true").strip().lower()
    if visible not in {"true", "false", "1", "0"}:
        raise ValueError(f"{prefix}_FOOTER_VISIBLE 必须为 true 或 false")
    text = os.getenv(f"{prefix}_TEXT", "").strip()
    if len(text) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError(f"{prefix}_TEXT 必须为不超过 200 字的单行文字")
    raw_url = os.getenv(f"{prefix}_URL", default_url).strip()
    if len(raw_url) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in raw_url):
        raise ValueError(f"{prefix}_URL 必须为有效的 HTTPS 地址")
    try:
        url = TypeAdapter(HttpUrl).validate_python(raw_url)
    except ValidationError:
        raise ValueError(f"{prefix}_URL 必须为有效的 HTTPS 地址") from None
    if url.scheme != "https" or url.username is not None or url.password is not None:
        raise ValueError(f"{prefix}_URL 必须使用 HTTPS，且不能包含用户名或密码")
    return {"visible": visible in {"true", "1"} and bool(text), "text": text, "url": str(url)}


def public_site_config() -> dict:
    return {
        "icp": registration_config("ICP", "https://beian.miit.gov.cn/"),
        "psb": registration_config("PSB", "https://beian.mps.gov.cn/#/query/webSearch"),
    }


def footer_html(config: dict | None) -> str:
    items = []
    for kind in ("icp", "psb"):
        item = (config or {}).get(kind)
        if item and item["visible"] and item["text"]:
            badge = (
                '<img src="/psb-badge.png" alt="" width="16" height="16" aria-hidden="true">'
                if kind == "psb"
                else ""
            )
            items.append(
                f'<a href="{escape(item["url"], quote=True)}" target="_blank" rel="noopener noreferrer">'
                f"{badge}<span>{escape(item['text'])}</span></a>"
            )
    if not items:
        return ""
    return '<footer class="registration" aria-label="网站备案信息">' + "".join(items) + "</footer>"
