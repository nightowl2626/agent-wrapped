"""Tile QA screenshots into contact sheets for quick visual review (needs Pillow: pip install pillow).

    python qa/contact_sheet.py                         # every group in qa/screens -> qa/screens/sheets/
    python qa/contact_sheet.py --prefix card-story     # only files starting with this prefix
    python qa/contact_sheet.py --cols 6 --width 300    # layout: columns, thumbnail width in px

Groups: desktop-*, mobile-*, card-story-*, card-portrait-*, card-square-*. One sheet per group (split every --per files).
Each tile is captioned with its file name so problems can be traced back to a slide.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(HERE / "screens"))
    ap.add_argument("--prefix", nargs="*", default=["desktop", "mobile", "card-story", "card-portrait", "card-square"])
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--width", type=int, default=260)
    ap.add_argument("--per", type=int, default=18, help="max tiles per sheet")
    a = ap.parse_args()
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("Pillow is not installed: pip install pillow (contact sheets are optional; open qa/screens/ directly instead)")
        return 0
    src = Path(a.dir)
    out = src / "sheets"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for prefix in a.prefix:
        files = sorted(f for f in src.glob(f"{prefix}-*.png"))
        for part in range(0, len(files), a.per):
            chunk = files[part:part + a.per]
            thumbs = []
            for f in chunk:
                im = Image.open(f).convert("RGB")
                h = round(im.height * a.width / im.width)
                thumbs.append((f.stem, im.resize((a.width, h))))
            cell_h = max(t.height for _, t in thumbs) + 18
            cols = min(a.cols, len(thumbs))
            rows = -(-len(thumbs) // cols)
            sheet = Image.new("RGB", (cols * (a.width + 8) + 8, rows * (cell_h + 8) + 8), (24, 24, 32))
            d = ImageDraw.Draw(sheet)
            for k, (name, t) in enumerate(thumbs):
                x = 8 + (k % cols) * (a.width + 8); y = 8 + (k // cols) * (cell_h + 8)
                sheet.paste(t, (x, y + 16))
                d.text((x + 2, y + 2), name[:44], fill=(230, 230, 240))
            p = out / f"{prefix}-{part // a.per + 1}.png"
            sheet.save(p)
            made.append(str(p))
    print("\n".join(made) if made else f"no screenshots found in {src}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
