#!/usr/bin/env python3
"""News28 v2 - Sum up 28 November 2026 world news in one image.

Pure-stdlib renderer: parses DejaVu TTF fonts (cmap/glyf/hmtx),
rasterizes outlines with scanline fill, draws flat geometric scenes,
a dotted world map with numbered pins, and encodes PNG via zlib.
No network, no randomness, no time, no Pillow. Deterministic output.
"""
import os
import struct
import zlib

W, H = 1024, 1024
PAPER = (247, 243, 232)
INK = (20, 20, 20)
DARKRED = (139, 26, 26)
GREY = (93, 109, 126)

REGION = {
    "EUROPE": (31, 78, 121),
    "ASIA": (176, 58, 46),
    "AMERICAS": (106, 61, 154),
    "MIDDLE EAST": (17, 122, 101),
    "AFRICA": (30, 132, 73),
    "WORLD": (93, 109, 126),
    "OCEANIA": (154, 125, 10),
}

BADGE_COLOR = {
    "OFFICIAL": (30, 132, 73),
    "CONFIRMED": (31, 78, 121),
    "REPORTED": (154, 125, 10),
    "CLAIM": (176, 58, 46),
}


# ---------------------------------------------------------------- TTF font
def _u16(b, o):
    return struct.unpack_from(">H", b, o)[0]


def _i16(b, o):
    return struct.unpack_from(">h", b, o)[0]


def _u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


class Font:
    def __init__(self, path):
        self.data = open(path, "rb").read()
        d = self.data
        ntab = _u16(d, 4)
        tables = {}
        for i in range(ntab):
            o = 12 + 16 * i
            tag = d[o:o + 4].decode("latin-1")
            tables[tag] = (_u32(d, o + 8), _u32(d, o + 12))
        self.tables = tables
        head = tables["head"][0]
        self.upem = _u16(d, head + 18)
        self.loc_fmt = _i16(d, head + 50)
        self.nglyphs = _u16(d, tables["maxp"][0] + 4)
        self.nhmtx = _u16(d, tables["hhea"][0] + 34)
        self.ascent = _i16(d, tables["hhea"][0] + 4)
        self._cmap = self._parse_cmap()
        self._glyph_cache = {}

    def _parse_cmap(self):
        d = self.data
        base, _ = self.tables["cmap"]
        n = _u16(d, base + 2)
        best4 = None
        best12 = None
        for i in range(n):
            plat = _u16(d, base + 4 + 8 * i)
            enc = _u16(d, base + 6 + 8 * i)
            off = _u32(d, base + 8 + 8 * i)
            fmt = _u16(d, base + off)
            if fmt == 4 and (plat, enc) in ((3, 1), (0, 3), (0, 4)):
                best4 = base + off
            elif fmt == 12 and (plat, enc) in ((3, 10), (0, 4)):
                best12 = base + off
        if best12 is not None:
            return ("12", best12)
        return ("4", best4)

    def glyph_index(self, ch):
        d = self.data
        kind, base = self._cmap
        code = ord(ch)
        if kind == "12":
            ngroups = _u32(d, base + 12)
            lo, hi = 0, ngroups - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                o = base + 16 + 12 * mid
                s = _u32(d, o)
                e = _u32(d, o + 4)
                if code < s:
                    hi = mid - 1
                elif code > e:
                    lo = mid + 1
                else:
                    return _u32(d, o + 8) + (code - s)
            return 0
        seg = _u16(d, base + 6) // 2
        end_off = base + 14
        start_off = end_off + 2 * seg + 2
        delta_off = start_off + 2 * seg
        range_off = delta_off + 2 * seg
        for i in range(seg):
            end = _u16(d, end_off + 2 * i)
            if code <= end:
                start = _u16(d, start_off + 2 * i)
                if code < start:
                    return 0
                delta = _i16(d, delta_off + 2 * i)
                ro = _u16(d, range_off + 2 * i)
                if ro == 0:
                    return (code + delta) % 65536
                go = range_off + 2 * i + ro + 2 * (code - start)
                return (_u16(d, go) + delta) % 65536
        return 0

    def advance(self, ch, size):
        d = self.data
        base, _ = self.tables["hmtx"]
        g = self.glyph_index(ch)
        if g < self.nhmtx:
            adv = _u16(d, base + 4 * g)
        else:
            adv = _u16(d, base + 4 * (self.nhmtx - 1))
        return adv * size / self.upem

    def text_width(self, text, size):
        return sum(self.advance(c, size) for c in text)

    def _glyph_outline(self, gid):
        """Return list of contours; each contour is a list of (x, y, on)."""
        d = self.data
        gbase, _ = self.tables["glyf"]
        lbase, _ = self.tables["loca"]
        if self.loc_fmt == 1:
            o0 = _u32(d, lbase + 4 * gid)
            o1 = _u32(d, lbase + 4 * (gid + 1))
        else:
            o0 = 2 * _u16(d, lbase + 2 * gid)
            o1 = 2 * _u16(d, lbase + 2 * (gid + 1))
        if o0 == o1:
            return []
        p = gbase + o0
        ncont = _i16(d, p)
        if ncont < 0:
            return self._composite(p)
        if ncont == 0:
            return []
        ends = [_u16(d, p + 10 + 2 * i) for i in range(ncont)]
        npts = ends[-1] + 1
        ins_len = _u16(d, p + 10 + 2 * ncont)
        q = p + 12 + 2 * ncont + ins_len
        flags = []
        while len(flags) < npts:
            f = d[q]
            q += 1
            flags.append(f)
            if f & 0x08:
                rep = d[q]
                q += 1
                flags.extend([f] * rep)
        xs = []
        x = 0
        for f in flags:
            if f & 0x02:
                dx = d[q]
                q += 1
                x += dx if (f & 0x10) else -dx
            elif not (f & 0x10):
                x += _i16(d, q)
                q += 2
            xs.append(x)
        ys = []
        y = 0
        for f in flags:
            if f & 0x04:
                dy = d[q]
                q += 1
                y += dy if (f & 0x20) else -dy
            elif not (f & 0x20):
                y += _i16(d, q)
                q += 2
            ys.append(y)
        contours = []
        start = 0
        for end in ends:
            contours.append([(xs[i], ys[i], bool(flags[i] & 1))
                             for i in range(start, end + 1)])
            start = end + 1
        return contours

    def _composite(self, p):
        d = self.data
        q = p + 10
        contours = []
        while True:
            flags = _u16(d, q)
            comp = _u16(d, q + 2)
            q += 4
            if flags & 0x0001:
                ax = _i16(d, q)
                ay = _i16(d, q + 2)
                q += 4
            else:
                ax = _i16(d, q) if False else d[q]
                ay = d[q + 1]
                q += 2
                if ax >= 128:
                    ax -= 256
                if ay >= 128:
                    ay -= 256
            sx = sy = 1.0
            x01 = y01 = 0.0
            if flags & 0x0008:
                sx = sy = _i16(d, q) / 16384.0
                q += 2
            elif flags & 0x0040:
                sx = _i16(d, q) / 16384.0
                sy = _i16(d, q + 2) / 16384.0
                q += 4
            elif flags & 0x0080:
                sx = _i16(d, q) / 16384.0
                x01 = _i16(d, q + 2) / 16384.0
                y01 = _i16(d, q + 4) / 16384.0
                sy = _i16(d, q + 6) / 16384.0
                q += 8
            sub = self._glyph_outline(comp)
            for cont in sub:
                contours.append([
                    (ax + px * sx + py * x01, ay + px * y01 + py * sy, on)
                    for (px, py, on) in cont])
            if not (flags & 0x0020):
                break
        return contours

    def render_glyph(self, ch, size):
        """Return (alpha_rows, xoff, yoff, advance_px) at final size."""
        key = (ch, size)
        if key in self._glyph_cache:
            return self._glyph_cache[key]
        gid = self.glyph_index(ch)
        contours = self._glyph_outline(gid)
        adv = self.advance(ch, size)
        if not contours:
            res = ([], 0, 0, adv)
            self._glyph_cache[key] = res
            return res
        ss = 2  # supersample factor
        scale = size / self.upem * ss
        pts = []
        for cont in contours:
            pts.append([(px * scale, -py * scale, on) for (px, py, on) in cont])
        # flatten quadratics into polylines
        polys = []
        for cont in pts:
            polys.append(_flatten(cont))
        xs = [p[0] for poly in polys for p in poly]
        ys = [p[1] for poly in polys for p in poly]
        minx = int(min(xs))
        maxx = int(max(xs)) + 1
        miny = int(min(ys))
        maxy = int(max(ys)) + 1
        gw = maxx - minx + 1
        gh = maxy - miny + 1
        # scanline fill at supersampled resolution
        hi = [[0] * gw for _ in range(gh)]
        for y in range(gh):
            yc = miny + y + 0.5
            inter = []
            for poly in polys:
                n = len(poly)
                for i in range(n):
                    x0, y0 = poly[i]
                    x1, y1 = poly[(i + 1) % n]
                    if (y0 <= yc < y1) or (y1 <= yc < y0):
                        t = (yc - y0) / (y1 - y0)
                        inter.append(x0 + t * (x1 - x0))
            inter.sort()
            for k in range(0, len(inter) - 1, 2):
                a = max(int(inter[k] - minx), 0)
                b = min(int(inter[k + 1] - minx) + 1, gw)
                for xx in range(a, b):
                    hi[y][xx] = 255
        # downsample 2x2 -> final size alpha rows
        fw = (gw + 1) // 2
        fh = (gh + 1) // 2
        rows = []
        for y in range(fh):
            row = bytearray(fw)
            for x in range(fw):
                s = 0
                cnt = 0
                for dy in range(2):
                    for dx in range(2):
                        yy = 2 * y + dy
                        xx = 2 * x + dx
                        if yy < gh and xx < gw:
                            s += hi[yy][xx]
                            cnt += 1
                row[x] = (s // cnt) if cnt else 0
            rows.append(bytes(row))
        res = (rows, minx // 2, miny // 2, adv)
        self._glyph_cache[key] = res
        return res


def _flatten(cont):
    """Expand a contour of (x, y, oncurve) points into a polyline."""
    n = len(cont)
    if n == 0:
        return []
    if n == 1:
        return [(cont[0][0], cont[0][1])]
    # build expanded point list with implicit on-curve midpoints
    pts = []
    # find a starting on-curve point
    start = 0
    if not cont[0][2]:
        if cont[-1][2]:
            start = n - 1
        else:
            pts.append(((cont[-1][0] + cont[0][0]) / 2,
                        (cont[-1][1] + cont[0][1]) / 2, True))
    order = [(start + i) % n for i in range(n)]
    seq = []
    for i in order:
        seq.append(cont[i])
    if pts:
        seq = pts + seq
    out = []
    i = 0
    cur = seq[0]
    out.append((cur[0], cur[1]))
    i = 1
    while i < len(seq):
        p = seq[i]
        if p[2]:
            out.append((p[0], p[1]))
            i += 1
        else:
            nxt = seq[(i + 1) % len(seq)] if i + 1 < len(seq) else seq[0]
            if nxt[2]:
                cx, cy = p[0], p[1]
                ex, ey = nxt[0], nxt[1]
                steps = 10
                for s in range(1, steps + 1):
                    t = s / steps
                    mt = 1 - t
                    out.append((mt * mt * cur[0] + 2 * mt * t * cx + t * t * ex,
                                mt * mt * cur[1] + 2 * mt * t * cy + t * t * ey))
                cur = (ex, ey)
                i += 2
            else:
                mx, my = (p[0] + nxt[0]) / 2, (p[1] + nxt[1]) / 2
                cx, cy = p[0], p[1]
                steps = 10
                for s in range(1, steps + 1):
                    t = s / steps
                    mt = 1 - t
                    out.append((mt * mt * cur[0] + 2 * mt * t * cx + t * t * mx,
                                mt * mt * cur[1] + 2 * mt * t * cy + t * t * my))
                cur = (mx, my)
                i += 1
    return out


# ---------------------------------------------------------------- framebuffer
class Canvas:
    def __init__(self, w, h, bg):
        self.w = w
        self.h = h
        self.px = bytearray([bg[0], bg[1], bg[2]] * (w * h))

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i] = c[0]
            self.px[i + 1] = c[1]
            self.px[i + 2] = c[2]

    def blend(self, x, y, c, a):
        if a == 0 or not (0 <= x < self.w and 0 <= y < self.h):
            return
        i = (y * self.w + x) * 3
        if a >= 255:
            self.px[i] = c[0]
            self.px[i + 1] = c[1]
            self.px[i + 2] = c[2]
        else:
            self.px[i] = (c[0] * a + self.px[i] * (255 - a)) // 255
            self.px[i + 1] = (c[1] * a + self.px[i + 1] * (255 - a)) // 255
            self.px[i + 2] = (c[2] * a + self.px[i + 2] * (255 - a)) // 255

    def rect(self, x, y, w, h, c):
        x0 = max(int(x), 0)
        y0 = max(int(y), 0)
        x1 = min(int(x + w), self.w)
        y1 = min(int(y + h), self.h)
        for yy in range(y0, y1):
            base = (yy * self.w + x0) * 3
            for xx in range(x0, x1):
                j = base + (xx - x0) * 3
                self.px[j] = c[0]
                self.px[j + 1] = c[1]
                self.px[j + 2] = c[2]

    def hline(self, x0, x1, y, c):
        for x in range(int(x0), int(x1) + 1):
            self.set(x, int(y), c)

    def vline(self, x, y0, y1, c):
        for y in range(int(y0), int(y1) + 1):
            self.set(int(x), y, c)

    def line(self, x0, y0, x1, y1, c, th=1):
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        dx = x1 - x0
        dy = y1 - y0
        steps = max(abs(dx), abs(dy), 1)
        r = th // 2
        for s in range(steps + 1):
            t = s / steps
            cx = int(x0 + dx * t)
            cy = int(y0 + dy * t)
            for oy in range(-r, r + 1):
                for ox in range(-r, r + 1):
                    self.set(cx + ox, cy + oy, c)

    def circle(self, cx, cy, r, c, fill=True):
        cx = int(cx)
        cy = int(cy)
        r = int(r)
        for dy in range(-r, r + 1):
            dx = int((r * r - dy * dy) ** 0.5)
            if fill:
                for x in range(cx - dx, cx + dx + 1):
                    self.set(x, cy + dy, c)
            else:
                self.set(cx - dx, cy + dy, c)
                self.set(cx + dx, cy + dy, c)

    def ellipse(self, cx, cy, rx, ry, c):
        for dy in range(-int(ry), int(ry) + 1):
            t = 1 - (dy * dy) / (ry * ry) if ry else 0
            dx = int(rx * (t ** 0.5)) if t > 0 else 0
            for x in range(int(cx) - dx, int(cx) + dx + 1):
                self.set(x, int(cy) + dy, c)

    def polygon(self, pts, c):
        pts = [(int(x), int(y)) for (x, y) in pts]
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        for y in range(max(min(ys), 0), min(max(ys), self.h - 1) + 1):
            inter = []
            n = len(pts)
            for i in range(n):
                x0, y0 = pts[i]
                x1, y1 = pts[(i + 1) % n]
                if (y0 <= y < y1) or (y1 <= y < y0):
                    t = (y - y0) / (y1 - y0)
                    inter.append(x0 + t * (x1 - x0))
            inter.sort()
            for k in range(0, len(inter) - 1, 2):
                for x in range(max(int(inter[k]), 0),
                               min(int(inter[k + 1]) + 1, self.w)):
                    self.set(x, y, c)

    def text(self, x, y, s, font, size, color):
        """Draw text with top-left at (x, y). Returns width used."""
        cx = float(x)
        top = float(y)
        for ch in s:
            rows, xoff, yoff, adv = font.render_glyph(ch, size)
            base_y = top + size * font.ascent / font.upem
            gy = int(base_y + yoff)
            gx = int(cx + xoff)
            for ry, row in enumerate(rows):
                for rx, a in enumerate(row):
                    if a:
                        self.blend(gx + rx, gy + ry, color, a)
            cx += adv
        return cx - x


def png_bytes(cv):
    raw = bytearray()
    for y in range(cv.h):
        raw.append(0)
        raw.extend(cv.px[y * cv.w * 3:(y + 1) * cv.w * 3])
    comp = zlib.compress(bytes(raw), 9)

    def chunk(tag, data):
        out = struct.pack(">I", len(data)) + tag + data
        out += struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        return out

    ihdr = struct.pack(">IIBBBBB", cv.w, cv.h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", comp) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- text helpers
def wrap_text(text, font, size, max_w):
    """Greedy word wrap; returns list of lines fitting max_w."""
    words = text.split(" ")
    lines = []
    cur = ""
    for w in words:
        trial = w if not cur else cur + " " + w
        if font.text_width(trial, size) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def truncate_to(text, font, size, max_w):
    """Shorten with an ellipsis so the text fits max_w, at a word edge."""
    if font.text_width(text, size) <= max_w:
        return text
    ell = "..."
    while text and font.text_width(text + ell, size) > max_w:
        text = text[:-1]
    if " " in text:
        text = text[:text.rfind(" ") + 1].rstrip()
    return text + ell


def draw_badge(cv, x, y, label, font, size=9):
    """Small coloured badge; returns width used."""
    w = int(font.text_width(label, size)) + 10
    h = size + 7
    cv.rect(x, y, w, h, BADGE_COLOR.get(label, GREY))
    cv.text(x + 5, y + 2, label, font, size, (255, 255, 255))
    return w


def draw_source_line(cv, x, y, source, badge, font, size, max_w):
    """'Source: X' + badge, truncated to max_w. Returns width used."""
    label = "Source: " + source
    bw = int(font.text_width(badge, size)) + 10
    avail = max_w - bw - 4
    label = truncate_to(label, font, size, avail)
    w = cv.text(x, y, label, font, size, GREY)
    draw_badge(cv, x + w + 4, y - 1, badge, font, size)
    return w


# ---------------------------------------------------------------- flat scenes
SKY = (214, 228, 235)
SKY_DARK = (52, 58, 74)
GROUND = (196, 178, 140)
SEA = (96, 146, 180)


def draw_scene(cv, idx, x, y, w, h, fb=None):
    """Flat geometric illustration for story idx (1-13).

    Drawn in a virtual 100x60 box scaled to (w, h), so the same code
    works for large cards and small cards without spilling outside.
    fb is an optional bold serif Font for the two scenes with a number.
    """
    sx = w / 100.0
    sy = h / 60.0

    def R(nx, ny, nw, nh, c):
        cv.rect(x + nx * sx, y + ny * sy, max(1, nw * sx), max(1, nh * sy), c)

    def C(nx, ny, nr, c, fill=True):
        cv.circle(x + nx * sx, y + ny * sy, max(1, nr * sx), c, fill)

    def E(nx, ny, nrx, nry, c):
        cv.ellipse(x + nx * sx, y + ny * sy, max(1, nrx * sx),
                   max(1, nry * sy), c)

    def P(pts, c):
        cv.polygon([(x + px * sx, y + py * sy) for (px, py) in pts], c)

    def L(x0, y0, x1, y1, c, th=2):
        cv.line(x + x0 * sx, y + y0 * sy, x + x1 * sx, y + y1 * sy, c,
                max(1, int(th * sx)))

    def burst(cx, cy, r, color):
        C(cx, cy, r, color)
        for k in range(8):
            import math
            ang = k * math.pi / 4
            L(cx + r * 0.7 * math.cos(ang), cy + r * 0.7 * math.sin(ang),
              cx + r * 1.5 * math.cos(ang), cy + r * 1.5 * math.sin(ang),
              color, 3)

    def smoke(cx, cy, r, color=(150, 150, 150)):
        C(cx, cy, r, color)
        C(cx + r, cy - r // 2, int(r * 0.8), color)
        C(cx - r, cy - r // 2, int(r * 0.7), color)

    def word(txt, nx, ny, size, color):
        if fb is None:
            return
        tw = fb.text_width(txt, size)
        cv.text(x + nx * sx - tw / 2, y + ny * sy, txt, fb, size, color)

    R(0, 0, 100, 60, SKY)
    if idx == 1:  # Kunar school blast
        R(0, 48, 100, 12, GROUND)
        R(8, 26, 60, 22, (232, 224, 200))
        P([(5, 26), (71, 26), (66, 20), (10, 20)], (139, 26, 26))
        for i in range(4):
            R(14 + i * 14, 32, 8, 8, (90, 120, 140))
        burst(86, 36, 8, (230, 120, 30))
        smoke(86, 12, 6)
    elif idx == 2:  # Taipei ballot + jets
        R(0, 52, 100, 8, GROUND)
        R(36, 30, 28, 22, (70, 90, 120))
        R(42, 26, 16, 4, (50, 70, 95))
        L(42, 44, 50, 36, (30, 132, 73), 4)
        L(50, 36, 60, 26, (30, 132, 73), 4)
        P([(8, 10), (30, 7), (30, 11), (8, 14)], (60, 60, 60))
        P([(30, 7), (40, 9), (30, 11)], (60, 60, 60))
    elif idx == 3:  # Victoria parliament + down arrow
        R(0, 50, 100, 10, GROUND)
        R(12, 26, 76, 24, (210, 198, 170))
        P([(8, 26), (92, 26), (50, 12)], (139, 26, 26))
        for i in range(4):
            R(20 + i * 18, 30, 5, 20, (120, 110, 90))
        R(82, 4, 4, 8, (176, 58, 46))
        P([(78, 12), (90, 12), (84, 20)], (176, 58, 46))
    elif idx == 4:  # Gulf of Oman ship + strike
        R(0, 42, 100, 18, SEA)
        P([(8, 34), (92, 34), (84, 42), (16, 42)], (90, 60, 50))
        for i in range(3):
            R(18 + i * 20, 20, 16, 14, (176, 58 + i * 20, 46))
        P([(30, 8), (70, 6), (70, 10), (30, 12)], (60, 60, 60))
        burst(88, 38, 6, (230, 120, 30))
    elif idx == 5:  # Kyiv drones + radar + big number
        R(0, 0, 100, 60, SKY_DARK)
        for (dx, dy) in ((18, 12), (78, 18), (50, 8)):
            L(dx - 6, dy, dx + 6, dy, (220, 220, 220), 2)
            L(dx, dy - 4, dx, dy + 4, (220, 220, 220), 2)
            C(dx, dy, 2, (220, 220, 220))
        C(50, 56, 14, (230, 120, 30), fill=False)
        C(50, 56, 8, (230, 120, 30), fill=False)
        L(50, 56, 62, 44, (230, 120, 30), 2)
        word("1,246", 50, 26, max(11, int(h * 0.42)), (240, 180, 60))
    elif idx == 6:  # Gaza clinic + red cross
        R(0, 50, 100, 10, GROUND)
        R(10, 26, 70, 24, (240, 238, 230))
        R(47, 18, 6, 20, (176, 58, 46))
        R(39, 26, 22, 6, (176, 58, 46))
        for i in range(3):
            R(16 + i * 20, 36, 10, 8, (120, 150, 170))
        smoke(88, 12, 6)
    elif idx == 7:  # Riyadh missile + shield
        R(0, 52, 100, 8, GROUND)
        for i, bh in enumerate((20, 30, 24, 34, 22)):
            R(8 + i * 13, 52 - bh, 10, bh, (120, 120, 130))
        L(10, 8, 66, 26, (230, 120, 30), 3)
        P([(72, 16), (88, 16), (88, 34), (80, 44), (72, 34)], (31, 78, 121))
        L(75, 24, 85, 34, (255, 255, 255), 3)
        L(85, 24, 75, 34, (255, 255, 255), 3)
    elif idx == 8:  # Mombasa court + gavel + scales
        R(0, 50, 100, 10, GROUND)
        R(10, 26, 72, 24, (210, 198, 170))
        P([(6, 26), (86, 26), (46, 12)], (31, 78, 121))
        for i in range(3):
            R(20 + i * 20, 30, 5, 20, (120, 110, 90))
        R(80, 8, 14, 5, (90, 60, 50))
        L(87, 13, 80, 24, (90, 60, 50), 3)
    elif idx == 9:  # Myanmar wedding tent + blast
        R(0, 50, 100, 10, GROUND)
        P([(12, 50), (50, 14), (88, 50)], (200, 170, 120))
        P([(46, 14), (54, 14), (50, 6)], (176, 58, 46))
        burst(86, 40, 7, (230, 120, 30))
        smoke(88, 12, 5)
    elif idx == 10:  # Falklands oil rig + waves
        R(0, 44, 100, 16, SEA)
        R(32, 10, 36, 12, (90, 90, 100))
        L(36, 22, 28, 44, (70, 70, 80), 3)
        L(64, 22, 72, 44, (70, 70, 80), 3)
        R(47, 2, 6, 8, (70, 70, 80))
        for i in range(3):
            P([(i * 34, 50), (i * 34 + 17, 44), (i * 34 + 34, 50)],
              (60, 110, 160))
    elif idx == 11:  # New York storm
        R(0, 0, 100, 60, (90, 100, 120))
        C(20, 10, 9, (60, 65, 75))
        C(34, 7, 11, (60, 65, 75))
        C(48, 11, 8, (60, 65, 75))
        P([(70, 6), (80, 6), (74, 22), (80, 22), (64, 46), (70, 26),
           (64, 26)], (240, 200, 40))
        R(0, 50, 100, 10, GROUND)
        R(10, 38, 20, 12, (180, 160, 130))
        P([(8, 38), (32, 38), (20, 30)], (139, 26, 26))
        L(82, 34, 94, 50, (60, 60, 60), 3)
    elif idx == 12:  # Berlin Bundestag + euro + bars
        R(0, 50, 100, 10, GROUND)
        R(8, 30, 56, 20, (200, 190, 165))
        C(36, 30, 8, (120, 150, 170))
        for i in range(3):
            R(16 + i * 16, 34, 6, 16, (120, 110, 90))
        for i, bh in enumerate((8, 14, 20, 26)):
            R(70 + i * 7, 50 - bh, 5, bh, (30, 132, 73))
        word("€", 66, 4, max(10, int(h * 0.25)), (31, 78, 121))
    elif idx == 13:  # Ibiza capsized tanker
        R(0, 42, 100, 18, SEA)
        P([(8, 34), (92, 34), (82, 44), (18, 44)], (176, 58, 46))
        R(14, 28, 14, 6, (120, 40, 40))
        E(50, 50, 24, 4, (40, 40, 45))
        for i in range(3):
            P([(i * 34, 48), (i * 34 + 17, 44), (i * 34 + 34, 48)],
              (60, 110, 160))

# ---------------------------------------------------------------- data
CARDS = [
    ("ASIA", "KUNAR · BLAST", "Blast beside Afghan school kills 10",
     "A mining-explosives blast wounds about 110, mostly children.",
     "Most of the ~110 wounded are children.", "AP/BBC", "CONFIRMED"),
    ("ASIA", "TAIPEI · ELECTION", "Taiwan votes as China sends warplanes",
     "KMT holds Taipei; the DPP posts its best local result in a decade.",
     "Beijing's jets circled the island as voters chose.", "Reuters", "CONFIRMED"),
    ("OCEANIA", "VICTORIA · ELECTION", "Labor loses Victoria after 12 years",
     "The Coalition sweeps the vote; Jess Wilson to be the first woman to win the job.",
     "Twelve years of Labor rule ends in one night.", "Guardian", "CONFIRMED"),
    ("MIDDLE EAST", "GULF OF OMAN · BLOCKADE", "US disables ship breaching Iran blockade",
     "US aircraft hit the Pacific Archer; the crew is unharmed.",
     "", "Reuters/AP", "CONFIRMED"),
    ("EUROPE", "KYIV · WAR", "Russia claims 1,246 drones downed",
     "A record overnight claim; nine killed. Kyiv offers a Black Sea ceasefire.",
     "", "Reuters", "CLAIM"),
    ("MIDDLE EAST", "GAZA CITY · STRIKE", "Israeli strike kills two MSF guards",
     "Two staff die outside a Gaza clinic; MSF and the WHO condemn the strike.",
     "", "France 24/BBC", "CONFIRMED"),
    ("MIDDLE EAST", "RIYADH · MISSILE", "Saudis down Houthi missile over Riyadh",
     "The third weapon type in 72 hours; Saudi jets hit Sanaa, wounding at least 15.",
     "", "Reuters", "CONFIRMED"),
    ("AFRICA", "MOMBASA · TRIAL", "Cult leader guilty over 123 more deaths",
     "Kenya convicts Paul Mackenzie over the Shakahola starvation deaths.",
     "", "Al Jazeera/BBC", "CONFIRMED"),
    ("ASIA", "MYANMAR · STRIKE", "Myanmar strike hits wedding: about 20 dead",
     "Witnesses say children are among the dead; the military is blamed.",
     "", "Al Jazeera/SCMP", "REPORTED"),
    ("AMERICAS", "FALKLANDS · TRIBUNAL", "Tribunal rejects Falklands oil challenge",
     "The court votes 18-3 it has no jurisdiction; Argentina sought to halt drilling.",
     "", "BBC", "CONFIRMED"),
    ("AMERICAS", "NEW YORK · STORM", "US storms leave 700,000 without power",
     "Winds and floods hit the East Coast; the Macy's parade is postponed for the first time ever.",
     "", "BBC", "CONFIRMED"),
    ("EUROPE", "BERLIN · BUDGET", "Germany passes record EUR 556bn budget",
     "The Bundestag approves the largest defence spending since the Cold War, 317-260.",
     "", "El Pais/CNBC", "CONFIRMED"),
    ("EUROPE", "IBIZA · DISASTER", "Tanker capsizes off Ibiza; diesel aboard",
     "The ship carried up to 7,000 tonnes of diesel; rescue is under way.",
     "", "BBC", "REPORTED"),
]

ALSO_ON = [
    ("EUROPE", "MADRID", "Spain votes Sunday; right leads polls", "Guardian"),
    ("MIDDLE EAST", "JERUSALEM", "Netanyahu offers rotating premiership", "France 24"),
    ("EUROPE", "BRUSSELS", "EU budget talks fail; Ukraine loans stuck", "CNBC"),
    ("EUROPE", "LONDON", "UK energy bills up 26% from January", "BBC"),
    ("EUROPE", "OSLO", "Norse Atlantic bankrupt; fuel costs soar", "CNBC"),
    ("AMERICAS", "NEW YORK", "S&P 500 +1.6%; Black Friday $13.1bn", "Reuters"),
    ("WORLD", "—", "Brent crude holds near $91 a barrel", "OilPrice"),
    ("AFRICA", "KAMPALA", "Uganda starts first mRNA Ebola trial", "Africanews"),
    ("WORLD", "GENEVA", "WHO: measles progress has stalled", "France 24"),
    ("WORLD", "ROME", "Hunger to deepen in 16 countries: UN", "CBC"),
    ("EUROPE", "TIRANA", "Tirana student protests turn violent", "Al Jazeera"),
    ("AMERICAS", "QUEBEC", "Quebec religious-symbols ban upheld", "BBC"),
    ("ASIA", "CHINA", "Denisovan remains found in S. China", "Phys.org"),
    ("EUROPE", "LONDON", "UK pensions dept confirms cyber-attack", "Guardian"),
    ("ASIA", "PYONGYANG", "N. Korea hackers launder $6.3bn crypto", "Japan Times"),
    ("AMERICAS", "BRASILIA", "Lula picks banker Trabuco for finance", "La Nacion"),
    ("AMERICAS", "QUITO", "El Nino floods: 34 dead in Ecuador", "Al Jazeera"),
    ("AMERICAS", "WASHINGTON", "US Air Force cloud 'hacked'", "Reuters"),
    ("AMERICAS", "TORONTO", "Poison seller faces 25 years", "BBC"),
    ("AFRICA", "KAMPALA", "Uganda to pull troops from Lubero", "France 24"),
    ("EUROPE", "TALLINN", "Estonia to shut Russia border Dec 1", "Euronews"),
    ("EUROPE", "ANKARA", "Turkey detains 9 in Halk TV probe", "BBC"),
    ("ASIA", "NEW DELHI", "India revives seats and quota bill", "BBC"),
    ("AMERICAS", "CARACAS", "Venezuela to repeal opposition ban law", "Al Jazeera"),
    ("ASIA", "SHANGHAI", "Shanghai stocks jump 3.73%", "CNBC"),
    ("AMERICAS", "LIMA", "Peru helicopter crash kills 8", "BBC"),
    ("EUROPE", "CANARY ISLANDS", "Canary boat: at least 8 migrants dead", "NZZ"),
    ("EUROPE", "MOSCOW", "Putin unveils nuclear submarine", "Al Jazeera"),
    ("AMERICAS", "SAN FRANCISCO", "OpenAI countersues Apple", "BBC"),
    ("ASIA", "SEOUL", "S. Korea breaks ground on AI data centre", "Yonhap"),
    ("AMERICAS", "MEXICO CITY", "Mexico complains over DEA tip lines", "Euronews"),
    ("EUROPE", "LONDON", "UK net migration falls to 77,000", "Le Figaro"),
    ("EUROPE", "PARIS", "S&P cuts France outlook to negative", "France 24"),
]

STATS = [
    ("10", "killed, ~110 hurt in the Kunar school blast"),
    ("1,246", "drones Russia claims it downed overnight"),
    ("700,000", "US homes without power in the storms"),
    ("$13.1bn", "Black Friday online spending, up 11%"),
    ("77,000", "UK net migration, lowest in ~30 years"),
    ("123", "more deaths in the Shakahola cult case"),
]

CHIPS = [("EUROPE", 15), ("AMERICAS", 12), ("ASIA", 8), ("MIDDLE EAST", 4),
         ("AFRICA", 3), ("WORLD", 3), ("OCEANIA", 1)]

PINS = [
    (71.0, 35.0), (121.0, 25.0), (145.0, -38.0), (58.0, 24.0),
    (31.0, 51.0), (34.5, 31.5), (46.7, 24.6), (40.0, -3.2),
    (96.0, 21.0), (-58.0, -51.7), (-74.0, 40.7), (13.4, 52.5),
    (1.4, 38.98),
]

MASK = [
    "..........##...###......####....#..................................",
    "...##...######.####....#####...###....##############################",
    "..#######.##########...######.#.....###############################",
    "...#######.##########...##....##########.##########################",
    "....######.##########....#.##..#########.#########################.",
    "........###########....###..#########.##########################...",
    ".........##########....##..####.######.##################.##.......",
    ".........##########....############..###################..##.......",
    "..........##########...######.####################.###...#........",
    "...........########...#########.#######.#####.####..#.............",
    "..........####.......##########..#####..###...###..#..............",
    "...........###.......#######.....##....###....###..................",
    ".............##......########.....##...###...###...................",
    "................###...#########........##...########..............",
    ".................####..########........##....#######..............",
    ".................#####..#######.............########.............",
    ".................#####..#######..#..........########.............",
    ".................#####..#######.............########.............",
    "..................####...######.............#######..............",
    "..................###.....####..#............#####..#.............",
    "..................###.......................#......##............",
    "..................##............................................",
    "..................##............................................",
    "..................#.............................................",
]

DATE_CHECK = ("DATE CHECK — LEFT OUT, OTHER DAYS' NEWS: Argentina "
              "money-printing ban (voted 26 Nov) · Erdogan's Makkah pact "
              "ratified (27 Nov) · Myanmar '30 dead' school claim (conflicts "
              "with the wedding account) · Canary boat '14 dead' (unverified) · "
              "Trump GDP item (uncorroborated, dropped).")

FOOTER = ("Sources: AP, Reuters, BBC, Guardian, Al Jazeera, France 24, CBS, "
          "PBS, SCMP, The Hindu, El Pais, CNBC, ABC, NPR. Every story "
          "happened, or was first reported, on Saturday 28 November 2026. "
          "Scenes are drawn illustrations, not photos. HOW SURE: OFFICIAL = "
          "authority's own word · CONFIRMED = two or more major outlets · "
          "REPORTED = one outlet · CLAIM = one side's account.")


# ---------------------------------------------------------------- layout
def build():
    here = os.path.dirname(os.path.abspath(__file__))
    serif = Font(os.path.join(here, "fonts", "DejaVuSerif.ttf"))
    serif_b = Font(os.path.join(here, "fonts", "DejaVuSerif-Bold.ttf"))
    sans = Font(os.path.join(here, "fonts", "DejaVuSans.ttf"))
    sans_b = Font(os.path.join(here, "fonts", "DejaVuSans-Bold.ttf"))
    cv = Canvas(W, H, PAPER)

    # top strip
    cv.rect(0, 0, W, 22, (20, 20, 20))
    cv.text(10, 4, "THE WORLD IN ONE DAY", sans_b, 12, (255, 255, 255))
    right = "46 STORIES · 7 REGIONS · EVERY ONE FIRST REPORTED SAT 28 NOV 2026"
    rw = sans_b.text_width(right, 10)
    cv.text(W - 10 - rw, 5, right, sans_b, 10, (255, 255, 255))

    # giant date, "28" in dark red
    parts = [("Saturday ", INK), ("28", DARKRED), (" November 2026", INK)]
    total = sum(serif_b.text_width(t, 60) for t, _ in parts)
    x = (W - total) / 2
    for t, col in parts:
        x += cv.text(x, 26, t, serif_b, 60, col)

    # sub-headline
    sub = ("Kunar school blast kills 10 · Taiwan votes as China sends "
           "warplanes · Labor loses Victoria after 12 years")
    sw = serif.text_width(sub, 15)
    cv.text((W - sw) / 2, 108, sub, serif, 15, INK)

    # big-number strip
    cv.rect(0, 130, W, 54, (255, 255, 255))
    cv.hline(0, W - 1, 130, (180, 170, 150))
    cv.hline(0, W - 1, 183, (180, 170, 150))
    cell_w = W / 6
    for i, (num, cap) in enumerate(STATS):
        cx0 = i * cell_w
        if i:
            cv.vline(cx0, 134, 180, (200, 190, 170))
        nw = serif_b.text_width(num, 28)
        cv.text(cx0 + (cell_w - nw) / 2, 134, num, serif_b, 28, DARKRED)
        for j, ln in enumerate(wrap_text(cap, sans, 10, cell_w - 14)):
            cv.text(cx0 + 8, 162 + j * 12, ln, sans, 10, INK)

    # region chips
    cx = 10
    for name, n in CHIPS:
        label = "%s %d" % (name, n)
        w = int(sans_b.text_width(label, 11)) + 16
        cv.rect(cx, 188, w, 18, REGION[name])
        cv.text(cx + 8, 190, label, sans_b, 11, (255, 255, 255))
        cx += w + 6

    # UTC strip
    cv.rect(0, 210, W, 18, (20, 20, 20))
    utc = ("05:30 UTC  Kunar blast: 10 killed   |   08:00 UTC  Taiwan polls "
           "close   |   MIDDAY UTC  Riyadh missile downed   |   EVENING UTC  "
           "Victoria result called")
    uw = sans.text_width(utc, 10)
    cv.text((W - uw) / 2, 213, utc, sans, 10, (255, 255, 255))

    # ---- 3 big cards (1-3)
    card_w = 328
    gap = 8
    x0 = 8
    for i in range(3):
        region, kicker, head, summ, why, src, badge = CARDS[i]
        bx = x0 + i * (card_w + gap)
        by = 232
        bh = 192
        cv.rect(bx, by, card_w, bh, (255, 255, 255))
        cv.rect(bx, by, card_w, 1, REGION[region])
        cv.rect(bx, by + bh - 1, card_w, 1, (180, 170, 150))
        draw_scene(cv, i + 1, bx + 1, by + 1, card_w - 2, 78, serif_b)
        ty = by + 82
        cv.text(bx + 10, ty, kicker, sans_b, 10, REGION[region])
        ty += 14
        for ln in wrap_text(head, serif_b, 17, card_w - 20)[:2]:
            cv.text(bx + 10, ty, ln, serif_b, 17, INK)
            ty += 20
        for ln in wrap_text(summ, sans, 11, card_w - 20)[:2]:
            cv.text(bx + 10, ty, ln, sans, 11, INK)
            ty += 13
        cv.text(bx + 10, ty,
                truncate_to("WHY: " + why, sans_b, 9, card_w - 20),
                sans_b, 9, DARKRED)
        draw_source_line(cv, bx + 10, by + bh - 15, src, badge, sans, 9,
                         card_w - 20)

    # ---- 10 small cards (4-13), 2 rows x 5 cols
    sw_ = 195
    sh_ = 100
    for k in range(10):
        idx = k + 4
        region, kicker, head, summ, why, src, badge = CARDS[idx - 1]
        col = k % 5
        row = k // 5
        bx = 8 + col * (sw_ + 8)
        by = 430 + row * (sh_ + 6)
        cv.rect(bx, by, sw_, sh_, (255, 255, 255))
        cv.rect(bx, by, sw_, 1, REGION[region])
        draw_scene(cv, idx, bx + 1, by + 1, sw_ - 2, 30, serif_b)
        ty = by + 33
        cv.text(bx + 6, ty, truncate_to(kicker, sans_b, 9, sw_ - 12),
                sans_b, 9, REGION[region])
        ty += 12
        for ln in wrap_text(head, serif_b, 12, sw_ - 12)[:2]:
            cv.text(bx + 6, ty, ln, serif_b, 12, INK)
            ty += 14
        for ln in wrap_text(summ, sans, 10, sw_ - 12)[:1]:
            cv.text(bx + 6, ty, ln, sans, 10, INK)
            ty += 11
        draw_source_line(cv, bx + 6, by + sh_ - 14, src, badge, sans, 8,
                         sw_ - 12)

    # ---- map (left) + ALSO ON (right)
    map_x, map_y, map_w, map_h = 8, 662, 300, 158
    cv.text(map_x, 640, "WHERE IT HAPPENED — the 13 pictured stories",
            sans_b, 12, INK)
    cv.rect(map_x, map_y, map_w, map_h, (232, 240, 244))
    pitch_x = map_w / 64.0
    pitch_y = map_h / 24.0
    for r, row in enumerate(MASK):
        for c, ch in enumerate(row):
            if ch == "#":
                cv.rect(map_x + int(c * pitch_x) + 1,
                        map_y + int(r * pitch_y) + 1, 3, 3, (95, 105, 115))
    # small nudges so the clustered Middle East pins stay readable
    nudge = {3: (-10, 10), 5: (-4, -2), 6: (8, 2)}
    for i, (lon, lat) in enumerate(PINS):
        px = map_x + (lon + 180) / 360.0 * map_w
        py = map_y + (84 - lat) / 144.0 * map_h
        dx, dy = nudge.get(i, (0, 0))
        px += dx
        py += dy
        cv.circle(px, py, 7, DARKRED)
        cv.circle(px, py, 7, (255, 255, 255), fill=False)
        num = str(i + 1)
        nw = sans_b.text_width(num, 8)
        cv.text(px - nw / 2, py - 5, num, sans_b, 8, (255, 255, 255))
    # HOW SURE legend under the map
    ly = 828
    cv.text(map_x, ly, "HOW SURE", sans_b, 10, INK)
    legend = [("OFFICIAL", "authority's own word"),
              ("CONFIRMED", "two or more major outlets"),
              ("REPORTED", "one outlet"),
              ("CLAIM", "one side's account")]
    for j, (lab, desc) in enumerate(legend):
        yy = ly + 14 + j * 13
        cv.rect(map_x, yy + 1, 8, 8, BADGE_COLOR[lab])
        cv.text(map_x + 12, yy, "%s — %s" % (lab, desc), sans, 9, INK)

    # ALSO ON
    ax = 336
    aw = W - 8 - ax
    cv.text(ax, 640, "ALSO ON SATURDAY — 33 MORE STORIES, NUMBERED AND "
                     "COLOUR-MATCHED BY REGION", sans_b, 12, INK)
    col_w = (aw - 16) / 3
    for k, (region, place, head, src) in enumerate(ALSO_ON):
        col = k // 11
        row = k % 11
        bx = ax + col * (col_w + 8)
        by = 662 + row * 23
        num = str(14 + k)
        nw = sans_b.text_width(num, 10)
        cv.text(bx, by, num, sans_b, 10, REGION[region])
        rest = "%s: %s (%s)" % (place, head, src)
        cv.text(bx + nw + 4, by,
                truncate_to(rest, sans, 10, col_w - nw - 6), sans, 10, INK)

    # DATE CHECK bar
    cv.rect(0, 928, W, 2, DARKRED)
    cv.rect(0, 930, W, 54, (255, 245, 240))
    ty = 934
    for ln in wrap_text(DATE_CHECK, sans, 11, W - 20):
        cv.text(10, ty, ln, sans, 11, INK)
        ty += 14

    # footer
    ty = 988
    for ln in wrap_text(FOOTER, sans, 9, W - 20):
        cv.text(10, ty, ln, sans, 9, GREY)
        ty += 12
    return cv


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    cv = build()
    data = png_bytes(cv)
    with open(os.path.join(out_dir, "entry.png"), "wb") as f:
        f.write(data)


if __name__ == "__main__":
    main()
