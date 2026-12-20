"""Rebuild the logo files in src/atc_flash_tool/assets from the original logo picture.

    python packaging/make_icons.py path/to/logo.jpg

Needs Pillow (only for this script, not a dependency of the tool). The white background around the logo
becomes transparent; the round emblem alone is used for the window and exe icon (the text would be
unreadable at 16-48 px).
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "src" / "atc_flash_tool" / "assets"
EMBLEM_BOX = (285, 25, 965, 716)  # circle + leaves, in the 1254 x 1254 original
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def transparent(img: Image.Image) -> Image.Image:
    """White that touches the border (the background) becomes transparent; the edge is softened."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    marker = (255, 0, 255, 0)
    for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(rgba, xy, marker, thresh=40)
    px = rgba.load()
    for y in range(h):
        for x in range(w):
            if px[x, y] == marker:
                px[x, y] = (255, 255, 255, 0)
    # soften: pixels next to the transparent area that are almost white get partial alpha
    soft = rgba.copy()
    sp, rp = soft.load(), rgba.load()
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            r, g, b, a = rp[x, y]
            near = any(rp[x + dx, y + dy][3] == 0 for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
            if a and min(r, g, b) > 215 and near:
                sp[x, y] = (r, g, b, int(255 * (255 - min(r, g, b)) / 40))
    return soft


def square(img: Image.Image) -> Image.Image:
    s = max(img.size)
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.paste(img, ((s - img.width) // 2, (s - img.height) // 2))
    return out


def main(src: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    full = transparent(Image.open(src))
    bbox = full.getbbox()
    logo = full.crop(bbox)
    logo.thumbnail((700, 700), Image.LANCZOS)
    logo.save(OUT / "logo.png")
    emblem = square(full.crop(EMBLEM_BOX))
    # the inside of the ring is empty after the background removal: put a white disc under it so the icon
    # also reads well on a dark taskbar
    disc = Image.new("RGBA", emblem.size, (0, 0, 0, 0))
    c, r = emblem.width / 2, emblem.width * 0.42
    ImageDraw.Draw(disc).ellipse((c - r, c - r - 4, c + r, c + r - 4), fill=(255, 255, 255, 255))
    emblem = Image.alpha_composite(disc, emblem)
    emblem.resize((256, 256), Image.LANCZOS).save(OUT / "emblem.png")
    emblem.resize((256, 256), Image.LANCZOS).save(OUT / "app.ico", sizes=ICO_SIZES)
    print("wrote", [p.name for p in sorted(OUT.iterdir())])


if __name__ == "__main__":
    main(sys.argv[1])
