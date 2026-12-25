"""Generate a crisp multi-size Windows icon (`assets/kairo.ico` & `assets/kairo.png`).

Draws a 4x supersampled obsidian glass rounded-square tile with glowing
electric sky-blue concentric arc rings and a luminous central orb.
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

OUT_DIR = Path(__file__).resolve().parent / "assets"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def build_icon(size: int = 1024) -> Image.Image:
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)

    # Outer rounded glass tile
    pad = int(size * 0.08)
    rad = int(size * 0.22)
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=rad,
        fill=(7, 13, 25, 255),
        outline=(56, 189, 248, 120),
        width=max(4, size // 96),
    )

    # Subtle inner radial backlight glow
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx = cy = size // 2
    for i in range(18, 0, -1):
        r = int(size * (0.06 + i * 0.02))
        alpha = int(12 * (1 - i / 20))
        gd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(14, 165, 233, alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(size // 40))
    base = Image.alpha_composite(base, glow)

    # Concentric glowing electric sky-blue arc rings
    ring_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring_layer)
    rings = [
        (0.30, 0.026, [(200, 340), (20, 160)]),
        (0.23, 0.024, [(290, 70), (110, 250)]),
        (0.16, 0.020, [(0, 360)]),
    ]
    for frac, w_frac, arcs in rings:
        r = int(size * frac)
        w = max(4, int(size * w_frac))
        bbox = (cx - r, cy - r, cx + r, cy + r)
        for start, end in arcs:
            rd.arc(bbox, start=start, end=end, fill=(56, 189, 248, 255), width=w)
            rd.arc(bbox, start=start, end=end, fill=(186, 230, 253, 180), width=max(2, w // 3))

    ring_glow = ring_layer.filter(ImageFilter.GaussianBlur(size // 55))
    base = Image.alpha_composite(base, ring_glow)
    base = Image.alpha_composite(base, ring_layer)

    # Central luminous orb
    orb_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    od = ImageDraw.Draw(orb_layer)
    core_r = int(size * 0.095)
    od.ellipse((cx - core_r, cy - core_r, cx + core_r, cy + core_r), fill=(2, 132, 199, 255))
    inner_r = int(size * 0.070)
    od.ellipse((cx - inner_r, cy - inner_r - int(size * 0.008), cx + inner_r, cy + inner_r - int(size * 0.008)), fill=(56, 189, 248, 255))
    spec_r = int(size * 0.032)
    od.ellipse(
        (cx - spec_r - int(size * 0.018), cy - spec_r - int(size * 0.026), cx + spec_r - int(size * 0.018), cy + spec_r - int(size * 0.026)),
        fill=(224, 242, 254, 235),
    )
    orb_glow = orb_layer.filter(ImageFilter.GaussianBlur(size // 45))
    base = Image.alpha_composite(base, orb_glow)
    base = Image.alpha_composite(base, orb_layer)

    return base


def main() -> None:
    img = build_icon(1024)
    png_path = OUT_DIR / "kairo.png"
    ico_path = OUT_DIR / "kairo.ico"
    img.resize((512, 512), Image.Resampling.LANCZOS).save(png_path)
    img.save(
        ico_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"ICON_CREATED={ico_path}")


if __name__ == "__main__":
    main()
