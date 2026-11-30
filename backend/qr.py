"""Both exports use identical modules and a rasterized, local-only logo."""

import base64
from io import BytesIO
from pathlib import Path

import qrcode
from fastapi import HTTPException
from PIL import Image, ImageDraw, UnidentifiedImageError
from qrcode.exceptions import DataOverflowError


def luminance(color):
    rgb = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    rgb = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return sum(v * w for v, w in zip(rgb, (0.2126, 0.7152, 0.0722), strict=True))


def validate_style(foreground, background):
    fg, bg = luminance(foreground), luminance(background)
    if fg >= bg or (bg + 0.05) / (fg + 0.05) < 4.5:
        raise HTTPException(422, "请使用深色前景和浅色背景，对比度至少 4.5:1")


def matrix(content, has_logo):
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_H if has_logo else qrcode.constants.ERROR_CORRECT_M,
        border=4,
        box_size=1,
    )
    qr.add_data(content)
    try:
        qr.make(fit=True)
    except (DataOverflowError, ValueError):
        raise HTTPException(422, "内容超出二维码容量，请缩短内容或移除 Logo") from None
    return qr.get_matrix()


def save_logo(raw: bytes, destination: Path):
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(413, "Logo 不能超过 2 MiB")
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.format not in ("PNG", "JPEG") or max(source.size) > 4096 or min(source.size) < 1:
                raise ValueError()
            source.load()
            image = source.convert("RGBA")
            image.thumbnail((512, 512))
            image.save(destination, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "Logo 必须为有效的 PNG/JPEG，边长不超过 4096 像素") from None


def render(content, foreground, background, logo: Path | None, fmt="png", size=1024):
    validate_style(foreground, background)
    cells = matrix(content, logo is not None)
    n = len(cells)
    scale = max(1, round(size / n))
    pixels = n * scale
    # A small central logo including a white quiet border covers < 4% of the matrix.
    logo_width = max(3, int((n - 8) * 0.17))
    if logo_width % 2 == 0:
        logo_width += 1
    start = (n - logo_width) // 2
    if fmt == "svg":
        path = "".join(f"M{x},{y}h1v1h-1z" for y, row in enumerate(cells) for x, on in enumerate(row) if on)
        overlay = ""
        if logo:
            encoded = base64.b64encode(logo.read_bytes()).decode()
            overlay = (
                f'<rect x="{start}" y="{start}" width="{logo_width}" height="{logo_width}" fill="white"/>'
                f'<image x="{start + 0.5}" y="{start + 0.5}" width="{logo_width - 1}" height="{logo_width - 1}" '
                f'href="data:image/png;base64,{encoded}" preserveAspectRatio="xMidYMid meet"/>'
            )
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{pixels}" height="{pixels}" viewBox="0 0 {n} {n}">'
            f'<rect width="{n}" height="{n}" fill="{background}"/>'
            f'<path d="{path}" fill="{foreground}" shape-rendering="crispEdges"/>{overlay}</svg>'
        ).encode()
    image = Image.new("RGB", (pixels, pixels), background)
    draw = ImageDraw.Draw(image)
    for y, row in enumerate(cells):
        for x, on in enumerate(row):
            if on:
                draw.rectangle(
                    (x * scale, y * scale, (x + 1) * scale - 1, (y + 1) * scale - 1), fill=foreground
                )
    if logo:
        draw.rectangle(
            (
                start * scale,
                start * scale,
                (start + logo_width) * scale - 1,
                (start + logo_width) * scale - 1,
            ),
            fill="white",
        )
        with Image.open(logo) as icon:
            icon = icon.convert("RGBA")
            icon.thumbnail(((logo_width - 1) * scale, (logo_width - 1) * scale), Image.Resampling.LANCZOS)
            image.paste(icon, ((pixels - icon.width) // 2, (pixels - icon.height) // 2), icon)
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
