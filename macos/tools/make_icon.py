#!/usr/bin/env python3
"""Generate assets/AppIcon.icns (vermilion tile + half-filled disc). Needs Pillow; output is committed,
so you only need to re-run this if you change the design:  python3 tools/make_icon.py"""
import io
import os
import struct

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "assets", "AppIcon.icns")
VERMILION = (217, 72, 47, 255)
WHITE = (255, 255, 255, 255)


def render(size: int) -> Image.Image:
    s = 4  # supersample for smooth edges
    big = size * s
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = big / 1024.0
    inset, radius = 100 * u, 190 * u  # standard macOS icon margin
    d.rounded_rectangle([inset, inset, big - inset, big - inset], radius=radius, fill=VERMILION)
    c, r, ring = big / 2, 264 * u, 52 * u
    d.ellipse([c - r, c - r, c + r, c + r], outline=WHITE, width=int(ring))
    d.pieslice([c - r, c - r, c + r, c + r], start=90, end=270, fill=WHITE)  # left half filled
    return img.resize((size, size), Image.LANCZOS)


ENTRIES = [  # (icns type, pixel size)
    ("icp4", 16), ("icp5", 32), ("icp6", 64), ("ic07", 128), ("ic08", 256), ("ic09", 512), ("ic10", 1024),
    ("ic11", 32), ("ic12", 64), ("ic13", 256), ("ic14", 512),
]

chunks = []
for code, px in ENTRIES:
    buf = io.BytesIO()
    render(px).save(buf, "PNG")
    data = buf.getvalue()
    chunks.append(code.encode() + struct.pack(">I", len(data) + 8) + data)
body = b"".join(chunks)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "wb") as fh:
    fh.write(b"icns" + struct.pack(">I", len(body) + 8) + body)
print("wrote", os.path.normpath(OUT), len(body) + 8, "bytes")
