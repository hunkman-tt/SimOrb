"""Generate crisp Frost Porcelain light-theme Windows ICO for shortcut and tray icon."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def build_icon_image(size: int = 256) -> Image.Image:
    """Render a sleek Frost Porcelain light ceramic orb icon with Cobalt ring & Emerald pulse."""
    ss = 2 if size < 128 else 1
    w = size * ss
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    pad = int(w * 0.06)
    d.ellipse(
        [pad, pad, w - pad, w - pad],
        fill=(248, 250, 252, 255),
        outline=(203, 213, 225, 255),
        width=max(2, int(w * 0.04)),
    )

    rpad = int(w * 0.16)
    ring_w = max(3, int(w * 0.09))
    d.ellipse(
        [rpad, rpad, w - rpad, w - rpad],
        outline=(226, 232, 240, 255),
        width=ring_w,
    )
    d.arc(
        [rpad, rpad, w - rpad, w - rpad],
        start=-90,
        end=165,
        fill=(37, 99, 235, 255),
        width=ring_w,
    )

    pts = [
        (0.28, 0.56),
        (0.39, 0.56),
        (0.46, 0.37),
        (0.54, 0.65),
        (0.62, 0.44),
        (0.72, 0.54),
    ]
    xy = [(int(px * w), int(py * w)) for px, py in pts]
    d.line(xy, fill=(5, 150, 105, 255), width=max(3, int(w * 0.068)), joint="curve")

    if ss > 1:
        img = img.resize((size, size), Image.Resampling.LANCZOS)
    return img


def ensure_app_icon(path: Path, force: bool = False) -> Path:
    """Create multi-size .ico file (regenerate when force=True)."""
    if force or not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        base = build_icon_image(256)
        base.save(
            path,
            format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
    return path
