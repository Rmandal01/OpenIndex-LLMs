"""Draws packaging/index.ico from the logo in apps/frontend/src/icon.svg (same shapes, viewBox 2048)."""

from pathlib import Path

from PIL import Image, ImageDraw

S = 1024  # drawn large, then scaled down per icon size
k = S / 2048
im = Image.new("RGBA", (S, S))
d = ImageDraw.Draw(im)
box = lambda x, y, w, h: [x * k, y * k, (x + w) * k, (y + h) * k]
d.rounded_rectangle(box(0, 0, 2048, 2048), 440 * k, fill="#101010")
d.rounded_rectangle(box(843, 219, 362, 361), 112 * k, fill="#f5f5f5")
d.rounded_rectangle(box(843, 729, 362, 1094), 150 * k, fill="#f5f5f5")
for cx in (941, 1106):
    d.ellipse(box(cx - 32, 392 - 48, 64, 96), fill="#101010")
im.save(Path(__file__).with_name("index.ico"), sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
