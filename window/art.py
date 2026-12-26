# SPDX-License-Identifier: GPL-3.0-or-later
"""Draws, once, the pictures of the window (art/). The window only shows them: it does not need Pillow. This does:

    python -m pip install pillow
    python window/art.py

A room with a skylight. Its light falls on the wall, and there go the words; its colour says whether the camera can be touched; and its blinds open from
16:9 to 3:2 as the work goes on."""
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 1040, 660
OUT = Path(__file__).with_name("art")
SKY = (590, 48, 990, 315)                                      # 400 x 267: 3:2
SCALES = {"100": 1, "150": 1.5, "200": 2}
INK, MID, LIT, HOLE = (18, 26, 36, 255), (44, 56, 70, 255), (92, 108, 124, 255), (10, 14, 22, 255)
#          sky above, sky below, wall, light on the wall, clouds
STATE = {"night": ("#0d1a33", "#35507d", "#26324a", "#3d4f70", 60), "day": ("#2673b8", "#b9def2", "#a9bfca", "#edf6f8", 215),
         "dusk": ("#c2391b", "#ffc56b", "#a4472a", "#ffb25c", 120), "red": ("#3d0510", "#b3142c", "#4d0b17", "#c81e36", 40)}


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def mix(a, b, k):
    return tuple(min(255, int(x * (1 - k) + y * k)) for x, y in zip(a, b))


def cloud(size, seed):
    rnd, base = random.Random(seed), Image.new("L", size, 0)
    for cell, w in ((5, .62), (10, .26), (22, .12)):
        n = Image.new("L", (cell * 2, cell))
        n.putdata([rnd.randrange(256) for _ in range(cell * cell * 2)])
        base = ImageChops.add(base, n.resize(size, Image.BICUBIC).point(lambda v, w=w: int(v * w)))
    return base.point(lambda v: max(0, min(255, int((v - 116) * 3.0)))).filter(ImageFilter.GaussianBlur(size[0] / 73))


def scene(state, opening, k):
    s = int(2 * k)                                             # drawn at twice the size
    above, below, wall, light, clouds = STATE[state]
    wall, light, z = rgb(wall), rgb(light), (W * s, H * s)
    im = Image.new("RGB", z, wall)
    shade = Image.linear_gradient("L").resize(z).point(lambda v: int((255 - v) * .28))
    im = Image.composite(Image.new("RGB", z, mix(wall, (0, 0, 0), .45)), im, shade)
    drop = 22 * (1 - opening)
    m = Image.new("L", z, 0)
    ImageDraw.Draw(m).polygon([(x * s, y * s) for x, y in ((34, 74 + drop), (548, 34 + drop), (604, 520 - drop), (84, 600 - drop))], fill=255)
    im = Image.composite(Image.new("RGB", z, light), im, m.filter(ImageFilter.GaussianBlur(5 * s)))
    x0, y0, x1, y1 = (v * s for v in SKY)
    w, h, d = x1 - x0, y1 - y0, ImageDraw.Draw(im)
    left, right, top, foot = x0 - 26 * s, x1 + 22 * s, y0 - 20 * s, y1 + 18 * s
    d.polygon([(left, top), (right, top), (x1, y0), (x0, y0)], fill=mix(wall, (0, 0, 0), .55))
    d.polygon([(left, top), (x0, y0), (x0, y1), (left, foot)], fill=mix(wall, (0, 0, 0), .38))
    d.polygon([(right, top), (x1, y0), (x1, y1), (right, foot)], fill=mix(wall, light, .42))
    d.polygon([(left, foot), (x0, y1), (x1, y1), (right, foot)], fill=mix(wall, light, .75))
    sky = Image.composite(Image.new("RGB", (w, h), rgb(below)), Image.new("RGB", (w, h), rgb(above)), Image.linear_gradient("L").resize((w, h)))
    sky = Image.composite(Image.new("RGB", (w, h), "white" if state == "day" else rgb(below)), sky, cloud((w, h), 7).point(lambda v: v * clouds // 255))
    im.paste(sky, (x0, y0))
    bar = 21 * s * (1 - opening)                               # what 16:9 lacks to be 3:2
    for i in range(3) if bar >= 3 else ():
        e = bar / 3
        for ya in (y0 + i * e, y1 - (i + 1) * e):
            d.rectangle([x0, ya, x1, ya + e - s], fill=mix((0, 0, 0), wall, .34 + .07 * i))
    return im.resize((int(W * k), int(H * k)), Image.LANCZOS).quantize(255, Image.MEDIANCUT, dither=Image.FLOYDSTEINBERG)


class Pen:
    """Shapes on a clear picture, four times as big as it ends."""

    def __init__(self, w, h, k):
        self.size, self.s = (round(w * k), round(h * k)), 4 * k
        self.im = Image.new("RGBA", (round(w * self.s), round(h * self.s)), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def box(self, x0, y0, x1, y1, fill, r=0):
        self.d.rounded_rectangle([v * self.s for v in (x0, y0, x1, y1)], r * self.s, fill=fill)

    def disc(self, x, y, r, fill):
        self.d.ellipse([v * self.s for v in (x - r, y - r, x + r, y + r)], fill=fill)

    def shape(self, points, fill):
        self.d.polygon([(x * self.s, y * self.s) for x, y in points], fill=fill)

    def done(self):
        return self.im.resize(self.size, Image.LANCZOS)


def camera(k):
    p = Pen(300, 200, k)
    for b, r, f in (((62, 40, 262, 172), 15, INK), ((62, 40, 104, 176), 15, INK), ((118, 27, 176, 48), 6, INK), ((124, 31, 170, 40), 3, MID), ((74, 32, 98, 44), 4, MID),
                    ((204, 33, 236, 44), 4, MID), ((70, 58, 90, 160), 9, MID)):
        p.box(*b, f, r)
    for r, f in ((57, MID), (52, INK), (43, MID), (37, HOLE), (25, (28, 52, 84, 255)), (13, HOLE)):
        p.disc(178, 110, r, f)
    p.disc(165, 96, 6, (190, 220, 240, 255))
    p.box(248, 92, 264, 112, LIT, 3)
    p.box(251, 97, 264, 107, HOLE, 2)
    return p.done()


def cable(k):
    p = Pen(260, 30, k)
    p.box(0, 11, 13, 19, (214, 222, 228, 255), 2)
    p.box(11, 5, 44, 25, INK, 5)
    p.box(42, 12, 260, 18, INK)
    return p.done()


def battery(k):
    p = Pen(104, 58, k)
    p.box(0, 0, 95, 57, INK, 7)
    p.box(93, 16, 103, 42, INK)
    for i in range(4):
        p.box(12 + 18 * i, 13, 24 + 18 * i, 45, (104, 196, 120, 255))
    return p.done()


def card(k):
    p = Pen(92, 118, k)
    p.shape(((6, 0), (68, 0), (91, 24), (91, 112), (86, 117), (6, 117), (0, 112), (0, 6)), INK)
    for i in range(5):
        p.box(12 + 12 * i, 8, 19 + 12 * i, 26, (222, 180, 90, 255), 1)
    p.box(11, 44, 80, 104, (214, 222, 228, 255), 3)
    p.box(18, 54, 62, 60, LIT, 1)
    p.box(18, 68, 72, 74, LIT, 1)
    return p.done()


def icon():
    p = Pen(64, 64, 1)
    p.box(2, 10, 62, 54, INK, 6)
    p.box(9, 17, 55, 47, (38, 115, 184, 255))
    p.shape(((9, 47), (55, 26), (55, 47)), (185, 222, 242, 255))
    return p.done()


def main():
    for name, k in SCALES.items():
        there = OUT / name
        there.mkdir(parents=True, exist_ok=True)
        for state in STATE:
            for n in range(7) if state == "day" else (0, 3, 6):
                scene(state, n / 6, k).save(there / f"{state}{n}.png", optimize=True)
        for f in (camera, cable, battery, card):
            f(k).save(there / f"{f.__name__}.png", optimize=True)
    icon().save(OUT / "icon.png", optimize=True)
    icon().save(OUT / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])


if __name__ == "__main__":
    main()
