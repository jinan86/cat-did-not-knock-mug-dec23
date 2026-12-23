#!/usr/bin/env python3
"""It Was Already Like That.

A procedurally rendered square picture: an orange tabby sits bolt
upright beside a freshly toppled coffee mug, one paw still hovering
over the spill, staring straight at the viewer with total innocence.

Standard library only. The scene is drawn at twice the final size and
box-downscaled for anti-aliasing, then encoded as a PNG with zlib.
Every run produces byte-identical output.
"""

import math
import os
import struct
import zlib

SIZE = 1024          # final image is SIZE x SIZE
SS = 2               # supersampling factor
W = SIZE * SS
MAX_BYTES = 1024 * 1024


def rgb(hex_color):
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


class Canvas:
    """Tiny RGB rasteriser. Coordinates are in final-image pixels."""

    def __init__(self):
        self.px = bytearray(W * W * 3)

    # -- low level -----------------------------------------------------
    def _span(self, y, x0, x1, color, alpha=255):
        """Fill one horizontal span at supersampled row y."""
        if y < 0 or y >= W:
            return
        x0 = max(0, x0)
        x1 = min(W, x1)
        if x1 <= x0:
            return
        row = y * W * 3
        if alpha >= 255:
            self.px[row + x0 * 3:row + x1 * 3] = bytes(color) * (x1 - x0)
        else:
            inv = 255 - alpha
            for x in range(x0, x1):
                i = row + x * 3
                self.px[i] = (color[0] * alpha + self.px[i] * inv) // 255
                self.px[i + 1] = (color[1] * alpha + self.px[i + 1] * inv) // 255
                self.px[i + 2] = (color[2] * alpha + self.px[i + 2] * inv) // 255

    def rect(self, x, y, w, h, color, alpha=255):
        for yy in range(round(y * SS), round((y + h) * SS)):
            self._span(yy, round(x * SS), round((x + w) * SS), color, alpha)

    def vgradient(self, x, y, w, h, top, bottom):
        steps = round(h * SS)
        for i in range(steps):
            color = mix(top, bottom, i / max(1, steps - 1))
            self._span(round(y * SS) + i, round(x * SS),
                       round((x + w) * SS), color)

    def ellipse(self, cx, cy, rx, ry, color, alpha=255):
        y0 = math.ceil((cy - ry) * SS)
        y1 = math.floor((cy + ry) * SS)
        for yy in range(y0, y1 + 1):
            dy = (yy / SS - cy) / ry
            if abs(dy) >= 1:
                continue
            dx = rx * math.sqrt(1 - dy * dy)
            self._span(yy, round((cx - dx) * SS), round((cx + dx) * SS),
                       color, alpha)

    def ellipse_rot(self, cx, cy, rx, ry, deg, color, alpha=255):
        th = math.radians(deg)
        cos_t, sin_t = math.cos(th), math.sin(th)
        reach = math.hypot(rx, ry)
        y0 = math.ceil((cy - reach) * SS)
        y1 = math.floor((cy + reach) * SS)
        for yy in range(y0, y1 + 1):
            fy = yy / SS - cy
            # Solve the rotated-ellipse quadratic for this row.
            # u = dx*cos + fy*sin ; v = -dx*sin + fy*cos
            a = (cos_t / rx) ** 2 + (sin_t / ry) ** 2
            b = 2 * fy * sin_t * cos_t * (1 / rx ** 2 - 1 / ry ** 2)
            c = (fy * sin_t / rx) ** 2 + (fy * cos_t / ry) ** 2 - 1
            disc = b * b - 4 * a * c
            if disc < 0:
                continue
            root = math.sqrt(disc)
            dx0 = (-b - root) / (2 * a)
            dx1 = (-b + root) / (2 * a)
            self._span(yy, round((cx + dx0) * SS), round((cx + dx1) * SS),
                       color, alpha)

    def polygon(self, points, color, alpha=255):
        ys = [p[1] for p in points]
        y0 = math.ceil(min(ys) * SS)
        y1 = math.floor(max(ys) * SS)
        n = len(points)
        for yy in range(y0, y1 + 1):
            fy = yy / SS
            nodes = []
            for i in range(n):
                x1, y1p = points[i]
                x2, y2p = points[(i + 1) % n]
                if (y1p <= fy < y2p) or (y2p <= fy < y1p):
                    nodes.append(x1 + (fy - y1p) / (y2p - y1p) * (x2 - x1))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                self._span(yy, round(nodes[i] * SS),
                           round(nodes[i + 1] * SS), color, alpha)

    def stroke(self, points, width, color, alpha=255):
        """Thick polyline, stamped with discs."""
        r = width / 2
        for i in range(len(points) - 1):
            x1, y1 = points[i]
            x2, y2 = points[i + 1]
            dist = math.hypot(x2 - x1, y2 - y1)
            steps = max(1, int(dist / max(1.0, r * 0.45)))
            for s in range(steps + 1):
                t = s / steps
                self.ellipse(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t,
                             r, r, color, alpha)

    def curve(self, p0, p1, p2, width, color, alpha=255):
        pts = []
        for i in range(33):
            t = i / 32
            u = 1 - t
            pts.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                        u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
        self.stroke(pts, width, color, alpha)

    def arc(self, cx, cy, r, start_deg, end_deg, width, color, alpha=255):
        pts = []
        steps = max(8, int(abs(end_deg - start_deg) / 4))
        for i in range(steps + 1):
            a = math.radians(start_deg + (end_deg - start_deg) * i / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        self.stroke(pts, width, color, alpha)


# Palette -----------------------------------------------------------------
WALL_TOP = rgb("#f9ecd4")
WALL_BOT = rgb("#f0d9ae")
TABLE_TOP = rgb("#c98d55")
TABLE_BOT = rgb("#9a6535")
FUR = rgb("#f29a3c")
FUR_LIGHT = rgb("#ffb45e")
FUR_DARK = rgb("#d97c26")
STRIPE = rgb("#b95f16")
CREAM = rgb("#fff3df")
PINK = rgb("#f28ba0")
NOSE = rgb("#e56b84")
EYE_GREEN = rgb("#4d9e57")
INK = rgb("#2b1c10")
MUG = rgb("#177e82")
MUG_DARK = rgb("#0f5d63")
MUG_LIGHT = rgb("#2ea3a8")
COFFEE = rgb("#4a2812")
COFFEE_LIGHT = rgb("#7a4520")
SHADOW = rgb("#6e4520")


def draw_background(c):
    c.vgradient(0, 0, SIZE, 640, WALL_TOP, WALL_BOT)
    # A quiet picture frame on the wall, far from the joke.
    c.rect(742, 92, 196, 240, rgb("#a9713d"))
    c.rect(758, 108, 164, 208, rgb("#fdeed0"))
    c.ellipse(840, 196, 52, 52, rgb("#f4c95d"))
    c.polygon([(758, 316), (826, 238), (878, 284), (922, 244),
               (922, 316)], rgb("#8fbf7a"))
    # Table.
    c.vgradient(0, 640, SIZE, SIZE - 640, TABLE_TOP, TABLE_BOT)
    c.rect(0, 634, SIZE, 10, rgb("#e0aa6e"))
    c.rect(0, 644, SIZE, 5, rgb("#8a5a2e"), alpha=120)
    # Plank seams and grain.
    for y in (742, 852, 958):
        c.rect(0, y, SIZE, 4, rgb("#7e5027"), alpha=90)
    rng = 1234567

    def rnd():
        nonlocal rng
        rng = (rng * 1103515245 + 12345) % (2 ** 31)
        return rng / 2 ** 31

    for _ in range(46):
        y = 660 + rnd() * 340
        x = rnd() * 900
        length = 60 + rnd() * 170
        c.curve((x, y), (x + length / 2, y + (rnd() - 0.5) * 10),
                (x + length, y), 2.4, rgb("#7e5027"), alpha=42)


def draw_shadow(c):
    c.ellipse(430, 938, 330, 52, SHADOW, alpha=95)
    c.ellipse(430, 934, 268, 40, SHADOW, alpha=70)
    c.ellipse(790, 902, 210, 42, SHADOW, alpha=85)


def draw_spill(c):
    # Glossy coffee puddle in the foreground, mug to cat: a wobbled
    # ellipse so the edge reads as liquid, not as a mat.
    def blob(cx, cy, rx, ry, seed):
        pts = []
        for i in range(48):
            a = 2 * math.pi * i / 48
            wobble = 1 + 0.07 * math.sin(3 * a + seed) \
                + 0.045 * math.sin(7 * a + seed * 2)
            pts.append((cx + rx * wobble * math.cos(a),
                        cy + ry * wobble * math.sin(a)))
        return pts

    c.polygon(blob(728, 928, 198, 54, 1.3), COFFEE)
    c.polygon(blob(736, 926, 162, 40, 2.1), mix(COFFEE, COFFEE_LIGHT, 0.45))
    # A thin tongue of coffee creeping toward the planted paw.
    c.stroke([(556, 944), (486, 950), (428, 946)], 16, COFFEE)
    c.ellipse(420, 946, 16, 9, COFFEE)
    # Droplets flung by the fall.
    for x, y, r in ((500, 900, 9), (532, 868, 7), (952, 946, 10),
                    (962, 892, 7), (600, 994, 7), (892, 990, 8),
                    (736, 1000, 6)):
        c.ellipse(x, y, r, r * 0.68, COFFEE)
    # Wet highlights.
    c.curve((772, 910), (828, 902), (878, 908), 9, rgb("#c98d55"))
    c.curve((786, 952), (836, 946), (876, 942), 7, rgb("#e8bd85"))
    c.ellipse(862, 922, 24, 7, rgb("#f7e3bd"))
    # One clear coffee paw print: the evidence.
    px, py = 716, 934
    c.ellipse_rot(px, py + 16, 17, 13, -18, rgb("#2e1808"), alpha=210)
    for dx, dy in ((-22, -4), (-8, -14), (8, -15), (21, -6)):
        c.ellipse(px + dx, py + dy, 7.5, 9.5, rgb("#2e1808"), alpha=210)


def draw_mug(c):
    # Handle first: a loop standing proud above the fallen body,
    # its ends tucked behind the capsule.
    handle = []
    for i in range(25):
        a = math.radians(180 + 180 * i / 24)
        handle.append((838 + 72 * math.cos(a), 692 + 82 * math.sin(a)))
    c.stroke(handle, 34, MUG_DARK)
    c.stroke(handle, 23, MUG)
    c.stroke(handle[4:14], 9, MUG_LIGHT)
    # Body: a fat capsule lying on its side, mouth toward the cat.
    c.stroke([(726, 786), (884, 716)], 186, MUG_DARK)
    c.stroke([(724, 782), (880, 714)], 172, MUG)
    # Shading: lit top edge, darker belly.
    c.stroke([(742, 726), (866, 662)], 44, mix(MUG, MUG_LIGHT, 0.65))
    c.stroke([(748, 842), (862, 786)], 40, mix(MUG, MUG_DARK, 0.6))
    # Paw emblem on the side facing us.
    ex, ey = 818, 744
    c.ellipse_rot(ex, ey + 20, 21, 16, -24, CREAM, alpha=235)
    for dx, dy in ((-27, -2), (-10, -14), (9, -15), (25, -5)):
        c.ellipse(ex + dx, ey + dy, 9, 11, CREAM, alpha=235)
    # Mouth: cream rim, dark coffee still inside.
    c.ellipse_rot(716, 790, 58, 96, 24, CREAM)
    c.ellipse_rot(714, 792, 46, 82, 24, rgb("#d9c9a8"))
    c.ellipse_rot(712, 796, 38, 70, 24, COFFEE)
    c.ellipse_rot(700, 756, 13, 30, 24, COFFEE_LIGHT, alpha=170)
    # A last drip escaping the lip.
    c.stroke([(676, 852), (668, 884)], 11, COFFEE)
    c.ellipse(667, 892, 9, 12, COFFEE)
    # Faint steam curls: it only just happened.
    for x, y in ((700, 640), (770, 612)):
        c.curve((x, y + 64), (x - 26, y + 30), (x + 4, y),
                9, rgb("#ffffff"), alpha=95)
        c.curve((x + 4, y), (x + 30, y - 28), (x + 8, y - 56),
                8, rgb("#ffffff"), alpha=70)


def draw_tail(c):
    # Tail curled neatly across the front, tip pointing at the spill.
    # Drawn over the body so the polite curl actually reads.
    pts = []
    for i in range(41):
        t = i / 40
        ang = math.radians(155 - 128 * t)
        pts.append((408 + 252 * math.cos(ang), 788 + 150 * math.sin(ang)))
    c.stroke(pts, 60, FUR_DARK)
    c.stroke(pts, 48, FUR)
    for t in (0.16, 0.34, 0.52, 0.70, 0.86):
        ang = math.radians(155 - 128 * t)
        x = 408 + 252 * math.cos(ang)
        y = 788 + 150 * math.sin(ang)
        c.stroke([(x - 5, y - 22), (x + 5, y + 22)], 14,
                 mix(FUR, STRIPE, 0.8))
    tip_x, tip_y = pts[-1]
    c.ellipse(tip_x, tip_y, 27, 22, CREAM)


def draw_cat(c):
    # Haunches and upright body.
    c.ellipse(408, 742, 224, 238, FUR_DARK)
    c.ellipse(408, 734, 212, 230, FUR)
    c.ellipse(300, 800, 104, 138, FUR)
    c.ellipse(516, 800, 104, 138, FUR)
    # Lit left flank, shaded right flank.
    c.ellipse(300, 700, 96, 180, mix(FUR, FUR_LIGHT, 0.45))
    c.ellipse(528, 716, 82, 176, mix(FUR, FUR_DARK, 0.45))
    # Cream chest bib.
    c.ellipse(408, 742, 118, 178, CREAM)
    c.ellipse(408, 700, 96, 140, rgb("#fffaf0"))
    # Short body stripes on the flanks.
    for side in (-1, 1):
        for i, y in enumerate((656, 714, 772)):
            x = 408 + side * (182 - i * 16)
            c.curve((x, y), (x - side * 26, y + 12),
                    (x - side * 44, y + 34), 14, mix(FUR, STRIPE, 0.75))
    draw_tail(c)

    # Planted front leg (viewer left), paw neat and prim.
    c.stroke([(338, 760), (332, 902)], 76, FUR_DARK)
    c.stroke([(338, 756), (333, 898)], 64, FUR)
    c.ellipse(332, 916, 52, 30, CREAM)
    for dx in (-18, 0, 18):
        c.stroke([(332 + dx, 900), (332 + dx, 922)], 5,
                 rgb("#d8b48c"), alpha=220)

    # The guilty leg: still hovering over the spill, mid-retreat.
    c.stroke([(486, 742), (566, 800)], 78, FUR_DARK)
    c.stroke([(486, 738), (564, 796)], 66, FUR)
    c.curve((520, 756), (540, 780), (556, 800), 14, STRIPE, alpha=190)
    c.ellipse_rot(596, 818, 56, 42, 28, FUR)
    c.ellipse_rot(606, 832, 44, 30, 28, CREAM)
    for dx, dy in ((-24, 8), (-4, 18), (17, 16)):
        c.stroke([(606 + dx, 822 + dy), (612 + dx, 842 + dy)], 5,
                 rgb("#d8b48c"), alpha=220)
    # Coffee on the hovering paw.
    c.ellipse(628, 852, 11, 14, COFFEE)
    c.stroke([(628, 852), (630, 876)], 7, COFFEE)
    c.ellipse(631, 884, 7, 10, COFFEE)

    # Ears.
    for side in (-1, 1):
        base_x = 408 + side * 128
        tip_x = 408 + side * 168
        c.polygon([(base_x - side * 66, 252), (tip_x, 96),
                   (base_x + side * 74, 226)], FUR_DARK)
        c.polygon([(base_x - side * 50, 240), (tip_x - side * 4, 122),
                   (base_x + side * 52, 222)], FUR)
        c.polygon([(base_x - side * 22, 226), (tip_x - side * 10, 158),
                   (base_x + side * 26, 212)], PINK)

    # Head: big, round, facing the viewer dead-on.
    c.ellipse(408, 368, 202, 178, FUR_DARK)
    c.ellipse(408, 360, 194, 170, FUR)
    c.ellipse(330, 318, 110, 108, mix(FUR, FUR_LIGHT, 0.4))
    c.ellipse(510, 380, 84, 118, mix(FUR, FUR_DARK, 0.4))
    # Cheek fluff, kept soft.
    for side in (-1, 1):
        for i, y in enumerate((428, 468)):
            x = 408 + side * (188 - i * 18)
            c.polygon([(x, y - 18), (x + side * 34, y + 4),
                       (x - side * 12, y + 24)], FUR)
    # Cream muzzle.
    c.ellipse(408, 462, 104, 72, CREAM)
    c.ellipse(408, 448, 84, 56, rgb("#fffaf0"))
    # Forehead stripes.
    for dx, lean in ((-72, -14), (-26, -5), (24, 5), (70, 14)):
        c.curve((408 + dx, 206), (408 + dx + lean, 244),
                (408 + dx + lean * 1.4, 282), 15, STRIPE, alpha=205)
    # Cheek stripes.
    for side in (-1, 1):
        for i, y in enumerate((398, 438)):
            x = 408 + side * 176
            c.curve((x, y), (x - side * 40, y + 8),
                    (x - side * 74, y + 22), 13, STRIPE, alpha=185)

    # Eyes: enormous, wide, locked on the viewer. Total innocence.
    for side in (-1, 1):
        ex = 408 + side * 82
        ey = 356
        c.ellipse(ex, ey, 57, 66, rgb("#ffffff"))
        c.ellipse(ex, ey + 2, 44, 55, EYE_GREEN)
        c.ellipse(ex, ey + 4, 34, 46, rgb("#63b96e"))
        c.ellipse(ex, ey + 4, 21, 34, INK)
        c.ellipse(ex - 13, ey - 20, 13, 17, rgb("#ffffff"))
        c.ellipse(ex + 14, ey + 22, 7, 9, rgb("#ffffff"), alpha=220)
        # Upper lid line only: unbothered, no worried brows.
        c.arc(ex, ey - 6, 60, 200, 340, 8, mix(FUR, STRIPE, 0.85))

    # Nose and the flattest little mouth.
    c.polygon([(388, 438), (428, 438), (408, 460)], NOSE)
    c.ellipse(408, 441, 20, 9, rgb("#f08aa0"))
    c.stroke([(408, 460), (408, 474)], 6, rgb("#b96a72"))
    c.stroke([(382, 482), (434, 482)], 7, rgb("#8a4b3a"))
    # Whiskers, perfectly still.
    for side in (-1, 1):
        for i, dy in enumerate((-16, 2, 20)):
            c.curve((408 + side * 66, 452 + dy),
                    (408 + side * 150, 442 + dy * 1.5),
                    (408 + side * 238, 436 + dy * 2.1),
                    4.5, rgb("#ffffff"), alpha=235)
    # A single coffee freckle on the cheek.
    c.ellipse(528, 486, 7, 9, COFFEE, alpha=230)


def downscale(c):
    """Box-downscale the supersampled canvas to SIZE x SIZE."""
    out = bytearray(SIZE * SIZE * 3)
    src = c.px
    row_bytes = W * 3
    for y in range(SIZE):
        r0 = (2 * y) * row_bytes
        r1 = r0 + row_bytes
        o = y * SIZE * 3
        for x in range(SIZE):
            i = x * 6
            j = o + x * 3
            out[j] = (src[r0 + i] + src[r0 + i + 3] +
                      src[r1 + i] + src[r1 + i + 3] + 2) // 4
            out[j + 1] = (src[r0 + i + 1] + src[r0 + i + 4] +
                          src[r1 + i + 1] + src[r1 + i + 4] + 2) // 4
            out[j + 2] = (src[r0 + i + 2] + src[r0 + i + 5] +
                          src[r1 + i + 2] + src[r1 + i + 5] + 2) // 4
    return bytes(out)


def encode_png(pixels):
    raw = bytearray()
    stride = SIZE * 3
    for y in range(SIZE):
        raw.append(0)
        raw += pixels[y * stride:(y + 1) * stride]

    def chunk(kind, data):
        body = kind + data
        return (struct.pack(">I", len(data)) + body +
                struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            chunk(b"IEND", b""))


def validate(data):
    """Check the encoded PNG against the competition gate."""
    if len(data) > MAX_BYTES:
        raise SystemExit(f"entry is {len(data)} bytes, over the 1 MiB gate")
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise SystemExit("entry is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    if (width, height) != (SIZE, SIZE):
        raise SystemExit(f"entry is {width}x{height}, gate wants 1024x1024")
    return True


def render():
    c = Canvas()
    draw_background(c)
    draw_shadow(c)
    draw_spill(c)
    draw_mug(c)
    draw_cat(c)
    return encode_png(downscale(c))


def main():
    data = render()
    validate(data)
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "entry.png"), "wb") as fh:
        fh.write(data)


if __name__ == "__main__":
    main()
