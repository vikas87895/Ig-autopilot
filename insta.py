"""insta.py - daily Instagram reel from goals.json.
Motion graphics drawn with Pillow (no stock footage), voice + music + captions reuse autopilot.py,
a UPI QR card, progress bars that read the numbers YOU write in goals.json. Optional auto-post via Instagram API."""
import os, io, re, sys, json, math, time, random, shutil, subprocess, datetime as dt
import numpy as np
import requests
import segno
from PIL import Image, ImageDraw, ImageFilter
import autopilot as ap

W, H, FPS = 1080, 1920, 30
IST = ap.IST
WORK = "work_insta"

THEMES = [
    dict(name="ocean", bg=((8, 22, 60), (16, 96, 150)), accent=(255, 214, 0), accent2=(0, 225, 205)),
    dict(name="sunset", bg=((58, 10, 70), (235, 95, 60)), accent=(255, 226, 110), accent2=(255, 255, 255)),
    dict(name="forest", bg=((6, 40, 30), (30, 140, 95)), accent=(255, 200, 60), accent2=(160, 255, 200)),
    dict(name="royal", bg=((28, 10, 84), (125, 55, 205)), accent=(255, 215, 0), accent2=(255, 140, 220)),
    dict(name="night", bg=((4, 5, 22), (32, 34, 84)), accent=(0, 255, 170), accent2=(120, 170, 255)),
    dict(name="warm", bg=((92, 30, 10), (242, 160, 60)), accent=(255, 255, 255), accent2=(255, 235, 150)),
]
WHITE = (255, 255, 255)


# ------------------------------------------------------------------ small helpers
def inr(n):
    s = str(int(n))
    if len(s) <= 3:
        return "₹" + s
    last3, rest, parts = s[-3:], s[:-3], []
    while len(rest) > 2:
        parts.insert(0, rest[-2:]); rest = rest[:-2]
    if rest:
        parts.insert(0, rest)
    return "₹" + ",".join(parts + [last3])


def ease_out(x):
    x = min(1, max(0, x)); return 1 - (1 - x) ** 3


def ease_io(x):
    x = min(1, max(0, x)); return x * x * (3 - 2 * x)


def back_out(x):
    x = min(1, max(0, x)); c = 1.70158; return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


_DUMMY = ImageDraw.Draw(Image.new("RGB", (8, 8)))
_TL = {}


def text_layer(text, size, fill=WHITE, stroke=0, sfill=(0, 0, 0)):
    """Text as an RGBA layer (constant colour, alpha = glyph mask) so edges stay clean."""
    key = (text, size, fill, stroke, sfill)
    if key in _TL:
        return _TL[key]
    w = int(ap._tlen(_DUMMY, text, size)) + 2 * stroke + 28
    h = int(size * 1.6) + 2 * stroke + 16

    def mask(sw):
        m = Image.new("L", (w, h), 0)
        ap._draw_runs(ImageDraw.Draw(m), 14 + stroke, 8 + stroke, text, size, 255, sw, 255)
        return m
    top = Image.new("RGBA", (w, h), fill + (0,))
    top.putalpha(mask(0))
    if stroke:
        base = Image.new("RGBA", (w, h), sfill + (0,))
        base.putalpha(mask(stroke))
        base.alpha_composite(top)
        top = base
    _TL[key] = top
    return top


def clean_text(t):
    """Keep only what Noto Sans / Noto Sans Devanagari can draw (emoji would show as empty boxes)."""
    t = re.sub(r"[^\u0900-\u097F\u20B9A-Za-z0-9 .,!?:;%&@()'\"/+\-]", "", str(t or ""))
    return re.sub(r"\s+", " ", t).strip()


def wrap(text, size, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if ap._tlen(_DUMMY, t, size) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    return lines


def put(f, layer, cx, cy, scale=1.0, alpha=1.0, angle=0):
    if alpha <= 0.01 or scale <= 0.01:
        return
    if abs(scale - 1) > 0.004:
        layer = layer.resize((max(1, int(layer.width * scale)), max(1, int(layer.height * scale))), Image.BILINEAR)
    if angle:
        layer = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    if alpha < 0.99:
        a = layer.getchannel("A").point(lambda v: int(v * alpha))
        layer = layer.copy(); layer.putalpha(a)
    f.paste(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)), layer)


def rr(w, h, r, fill, ss=3):
    im = Image.new("RGBA", (int(w * ss), int(h * ss)), fill[:3] + (0,))
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=r * ss, fill=fill[3] if len(fill) > 3 else 255)
    im.putalpha(m)
    return im.resize((int(w), int(h)), Image.LANCZOS)


def line_text(f, text, cx, cy, size, fill, t, delay=0.0, kind="pop", stroke=0, maxw=940, gap=1.12):
    """Draw (wrapped) text with an entrance animation. Returns the y of the bottom of the block."""
    lines = wrap(text, size, maxw)
    y = cy - (len(lines) - 1) * size * gap / 2
    for i, ln in enumerate(lines):
        p = (t - delay - i * 0.12) / 0.45
        if p <= 0:
            y += size * gap; continue
        e = back_out(p) if kind == "pop" else ease_out(p)
        lay = text_layer(ln, size, fill, stroke)
        if kind == "pop":
            put(f, lay, cx, y, scale=0.55 + 0.45 * e, alpha=min(1, p * 2))
        else:
            put(f, lay, cx, y + (1 - e) * 70, alpha=min(1, p * 1.6))
        y += size * gap
    return y


# ------------------------------------------------------------------ drawings
_IC = {}


def icon_layer(kind, main, dark, S=420):
    key = (kind, main, dark, S)
    if key in _IC:
        return _IC[key]
    ss = 2
    s = S * ss
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    mc, dc = main + (255,), dark + (255,)
    if kind == "phone":
        d.rounded_rectangle([.27 * s, .04 * s, .73 * s, .96 * s], radius=.08 * s, fill=dc, outline=mc, width=int(.02 * s))
        d.rounded_rectangle([.305 * s, .11 * s, .695 * s, .87 * s], radius=.05 * s, fill=(236, 246, 255, 255))
        d.ellipse([.37 * s, .30 * s, .63 * s, .56 * s], fill=mc)
        d.rounded_rectangle([.40 * s, .64 * s, .60 * s, .68 * s], radius=.02 * s, fill=dc)
        d.rounded_rectangle([.43 * s, .72 * s, .57 * s, .75 * s], radius=.015 * s, fill=(170, 190, 210, 255))
        d.rounded_rectangle([.44 * s, .06 * s, .56 * s, .08 * s], radius=.01 * s, fill=mc)
    elif kind == "home":
        d.rectangle([.70 * s, .14 * s, .79 * s, .36 * s], fill=dc)
        d.polygon([(.5 * s, .07 * s), (.94 * s, .47 * s), (.06 * s, .47 * s)], fill=mc)
        d.rectangle([.15 * s, .47 * s, .85 * s, .93 * s], fill=(246, 246, 250, 255))
        d.rounded_rectangle([.43 * s, .60 * s, .58 * s, .93 * s], radius=.02 * s, fill=dc)
        d.rectangle([.22 * s, .56 * s, .36 * s, .70 * s], fill=(140, 200, 255, 255))
        d.rectangle([.65 * s, .56 * s, .79 * s, .70 * s], fill=(140, 200, 255, 255))
        d.ellipse([.52 * s, .75 * s, .55 * s, .78 * s], fill=mc)
    elif kind == "cycle":
        lw = int(.03 * s)
        for cx in (.24, .76):
            d.ellipse([(cx - .19) * s, (.68 - .19) * s, (cx + .19) * s, (.68 + .19) * s], outline=mc, width=lw)
            d.ellipse([(cx - .025) * s, (.68 - .025) * s, (cx + .025) * s, (.68 + .025) * s], fill=mc)
        A, B, C, D, E = (.24, .68), (.48, .68), (.42, .40), (.68, .40), (.76, .68)
        for p, q in ((A, B), (B, C), (C, D), (D, B), (D, E), (A, C)):
            d.line([(p[0] * s, p[1] * s), (q[0] * s, q[1] * s)], fill=mc, width=lw)
        d.line([(C[0] * s, C[1] * s), (.40 * s, .33 * s)], fill=mc, width=lw)
        d.rounded_rectangle([.33 * s, .30 * s, .47 * s, .33 * s], radius=.012 * s, fill=dc, outline=mc, width=int(.008 * s))
        d.line([(D[0] * s, D[1] * s), (.66 * s, .30 * s), (.78 * s, .30 * s)], fill=mc, width=lw)
        d.ellipse([(B[0] - .04) * s, (B[1] - .04) * s, (B[0] + .04) * s, (B[1] + .04) * s], fill=dc, outline=mc, width=int(.012 * s))
    else:  # star
        pts = []
        for i in range(10):
            r = .46 if i % 2 == 0 else .2
            a = -math.pi / 2 + i * math.pi / 5
            pts.append((s / 2 + r * s * math.cos(a), s / 2 + r * s * math.sin(a)))
        d.polygon(pts, fill=mc)
    out = im.resize((S, S), Image.LANCZOS)
    _IC[key] = out
    return out


def heart_layer(color, S=360):
    ss = 2
    s = S * ss
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = color + (255,)
    d.ellipse([.08 * s, .12 * s, .54 * s, .58 * s], fill=c)
    d.ellipse([.46 * s, .12 * s, .92 * s, .58 * s], fill=c)
    d.polygon([(.10 * s, .44 * s), (.90 * s, .44 * s), (.5 * s, .9 * s)], fill=c)
    return im.resize((S, S), Image.LANCZOS)


def check_layer(color, S=420):
    ss = 2
    s = S * ss
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([.04 * s, .04 * s, .96 * s, .96 * s], fill=color + (255,))
    d.line([(.27 * s, .52 * s), (.44 * s, .69 * s), (.74 * s, .34 * s)], fill=(255, 255, 255, 255), width=int(.09 * s), joint="curve")
    return im.resize((S, S), Image.LANCZOS)


def make_qr_card(upi_url, size=660):
    card = rr(size, size, 56, (255, 255, 255, 255))
    inner = int(size * 0.84)
    if os.path.exists("qr.png"):  # your own bank/UPI QR image (preferred if you added it)
        q = Image.open("qr.png").convert("RGB")
        r = min(inner / q.width, inner / q.height)
        q = q.resize((int(q.width * r), int(q.height * r)), Image.LANCZOS)
    else:
        mat = [list(r) for r in segno.make(upi_url, error="m").matrix]
        n = len(mat)
        cell = max(1, inner // (n + 2))  # +2: small quiet zone built in
        q = Image.new("RGB", (cell * (n + 2), cell * (n + 2)), "white")
        d = ImageDraw.Draw(q)
        for y, row in enumerate(mat):
            for x, v in enumerate(row):
                if v:
                    d.rectangle([(x + 1) * cell, (y + 1) * cell, (x + 2) * cell - 1, (y + 2) * cell - 1], fill=(8, 8, 8))
    card.paste(q, ((size - q.width) // 2, (size - q.height) // 2))
    return card


def make_bg(theme, seed):
    rng = np.random.RandomState(seed)
    Hh = H + 640
    top, bot = np.array(theme["bg"][0], float), np.array(theme["bg"][1], float)
    t = np.linspace(0, 1, Hh)[:, None, None]
    img = Image.fromarray((((top * (1 - t) + bot * t)) * np.ones((1, W, 1))).astype(np.uint8))
    bok = Image.new("RGBA", (W, Hh), (0, 0, 0, 0))
    d = ImageDraw.Draw(bok)
    cols = [theme["accent"], theme["accent2"], WHITE]
    for _ in range(20):
        r = int(rng.randint(60, 260)); x = int(rng.randint(-50, W + 50)); y = int(rng.randint(0, Hh))
        d.ellipse([x - r, y - r, x + r, y + r], fill=cols[rng.randint(0, 3)] + (int(rng.randint(16, 42)),))
    bok = bok.filter(ImageFilter.GaussianBlur(28))
    img.paste(bok, (0, 0), bok)
    return img


class Confetti:
    def __init__(self, seed, theme, n=150):
        r = np.random.RandomState(seed)
        cols = [theme["accent"], theme["accent2"], (255, 90, 120), (120, 220, 255), (255, 255, 255), (150, 255, 150)]
        self.p = [(r.uniform(0, W), r.uniform(-300, -20), r.uniform(-120, 120), r.uniform(120, 420), r.uniform(10, 24),
                   cols[r.randint(0, len(cols))], r.uniform(0, 6.28), r.uniform(-6, 6)) for _ in range(n)]

    def draw(self, f, tc):
        if tc < 0:
            return
        d = ImageDraw.Draw(f, "RGBA")
        for x0, y0, vx, vy, sz, col, a0, w in self.p:
            x = x0 + vx * tc + 30 * math.sin(tc * 3 + a0)
            y = y0 + vy * tc + 0.5 * 380 * tc * tc
            if y > H + 40:
                continue
            a = a0 + w * tc
            ca, sa = math.cos(a), math.sin(a)
            pts = [(x + (dx * ca - dy * sa), y + (dx * sa + dy * ca)) for dx, dy in ((-sz, -sz / 2), (sz, -sz / 2), (sz, sz / 2), (-sz, sz / 2))]
            d.polygon(pts, fill=col + (235,))


# ------------------------------------------------------------------ scenes
class Ctx:
    pass


def head(f, ts, c, i, y=285):
    sc = c.scr[i]
    bottom = line_text(f, sc["headline"], W / 2, y, 96, WHITE, ts, 0.05, "pop", stroke=6, maxw=900)
    if sc.get("sub"):
        line_text(f, sc["sub"], W / 2, bottom + 40, 48, c.th["accent2"], ts, 0.35, "slide", stroke=4, maxw=880)


def draw_icon_block(f, ts, c, cy, S, big=True):
    glow = 0.5 + 0.5 * math.sin(ts * 3)
    d = ImageDraw.Draw(f, "RGBA")
    r = int(S * 0.62 + 12 * glow)
    d.ellipse([W / 2 - r, cy - r, W / 2 + r, cy + r], fill=c.th["accent"] + (int(34 + 22 * glow),))
    e = back_out(ts / 0.6)
    bob = math.sin(ts * 3.2) * 14
    put(f, c.icon(S), W / 2, cy + bob, scale=0.4 + 0.6 * e + 0.03 * math.sin(ts * 5), alpha=min(1, ts * 3))


def bar(f, x, y, w, h, frac, th, show_pct=True):
    f.paste(rr(w, h, h / 2, (255, 255, 255, 60)), (x, y), rr(w, h, h / 2, (255, 255, 255, 60)))
    fw = int(w * min(1, max(0, frac)))
    if fw >= h * 0.6:
        fill = rr(fw, h, h / 2, th["accent"] + (255,))
        f.paste(fill, (x, y), fill)
        sh = rr(fw, h // 3, h / 6, (255, 255, 255, 70))
        f.paste(sh, (x, y + 6), sh)
    if show_pct:
        put(f, text_layer(f"{round(frac * 100)}%", int(h * 0.7), (20, 20, 40)), x + max(h, fw - h * 0.9), y + h / 2, alpha=1 if fw > h * 2 else 0)


def sc_hook(f, ts, c, i):
    head(f, ts, c, i)
    draw_icon_block(f, ts, c, 1020, 520)


def sc_goal(f, ts, c, i):
    head(f, ts, c, i, y=260)
    draw_icon_block(f, ts, c, 800, 380)
    g = c.goal
    n = ease_out((ts - 0.5) / 1.4) * g["price"]
    put(f, text_layer(g["title_hi"], 84, WHITE, 5), W / 2, 1090, scale=0.7 + 0.3 * ease_out((ts - 0.3) / 0.5), alpha=min(1, ts * 2))
    put(f, text_layer(inr(n), 170, c.th["accent"], 8), W / 2, 1255, scale=1 + 0.02 * math.sin(ts * 6), alpha=min(1, (ts - 0.3) * 3))


def sc_remain(f, ts, c, i):
    head(f, ts, c, i, y=260)
    g = c.goal
    frac = g["raised"] / g["price"]
    e = ease_out((ts - 0.4) / 1.6)
    bar(f, 90, 760, 900, 84, frac * e, c.th)
    put(f, text_layer(f"{inr(g['raised'] * e)} / {inr(g['price'])}", 58, WHITE, 5), W / 2, 920, alpha=min(1, ts * 2))
    rem = g["price"] - g["raised"]
    put(f, text_layer("बाकी", 62, c.th["accent2"], 5), W / 2, 1080, alpha=min(1, (ts - 0.8) * 2.5))
    put(f, text_layer(inr(rem), 190, c.th["accent"], 8), W / 2, 1245, scale=0.6 + 0.4 * back_out((ts - 0.9) / 0.6), alpha=min(1, (ts - 0.9) * 3))


def sc_scan(f, ts, c, i):
    head(f, ts, c, i, y=250)
    cy, size = 880, c.qr.width
    e = back_out(ts / 0.7)
    pulse = 0.5 + 0.5 * math.sin(ts * 4)
    d = ImageDraw.Draw(f, "RGBA")
    for k, grow in enumerate((26, 54)):
        r = size / 2 + grow + 10 * pulse
        d.rounded_rectangle([W / 2 - r, cy - r, W / 2 + r, cy + r], radius=70 + grow, outline=c.th["accent"] + (int(150 - k * 60),), width=7)
    put(f, c.qr, W / 2, cy, scale=0.5 + 0.5 * e, alpha=min(1, ts * 3))
    x0, x1 = W / 2 - size / 2 + 36, W / 2 + size / 2 - 36
    y0, y1 = cy - size / 2 + 36, cy + size / 2 - 36
    sy = y0 + (y1 - y0) * (0.5 + 0.5 * math.sin(ts * 2.4))
    d.rounded_rectangle([x0, sy - 5, x1, sy + 5], radius=5, fill=(0, 255, 150, 120))
    put(f, text_layer(c.upi_text, 54, WHITE, 5), W / 2, 1275, alpha=min(1, (ts - 0.6) * 2.5))
    put(f, text_layer("किसी भी UPI ऐप से स्कैन करें", 44, c.th["accent2"], 4), W / 2, 1350, alpha=min(1, (ts - 0.9) * 2.5))


def sc_outro(f, ts, c, i):
    head(f, ts, c, i, y=300)
    beat = 1 + 0.12 * abs(math.sin(ts * 3.6))
    put(f, c.heart, W / 2, 960, scale=(0.4 + 0.6 * back_out(ts / 0.7)) * beat, alpha=min(1, ts * 3))
    if ts > 0.3:
        c.confetti_small.draw(f, ts - 0.3)


def sc_bars(f, ts, c, i):
    if c.total > 0 and ts > 0.8:
        c.confetti_small.draw(f, ts - 0.8)  # drawn first, so text stays readable on top
    head(f, ts, c, i, y=240)
    tot = ease_out((ts - 0.3) / 1.6) * c.total
    put(f, text_layer("अब तक जमा", 56, c.th["accent2"], 4), W / 2, 520, alpha=min(1, ts * 2))
    put(f, text_layer(inr(tot), 150, c.th["accent"], 8), W / 2, 650, scale=1 + 0.02 * math.sin(ts * 6), alpha=min(1, ts * 3))
    y = 800
    for k, g in enumerate(c.goals[:4]):
        p = (ts - 0.6 - k * 0.25) / 0.5
        if p <= 0:
            y += 230; continue
        a = min(1, p * 1.5)
        put(f, c.icon_for(g, 150), 150, y + 40, alpha=a)
        put(f, text_layer(g["title_hi"], 56, WHITE, 4), 300 + (ap._tlen(_DUMMY, g["title_hi"], 56) / 2), y - 10, alpha=a)
        frac = min(1, g["raised"] / g["price"]) * ease_out((ts - 0.9 - k * 0.25) / 1.4)
        bar(f, 250, y + 30, 720, 54, frac, c.th)
        put(f, text_layer(f"{inr(g['raised'])} / {inr(g['price'])}", 40, WHITE, 3), 610, y + 125, alpha=a)
        y += 230


def sc_celebrate(f, ts, c, i):
    head(f, ts, c, i, y=280)
    put(f, check_layer(c.th["accent"]), W / 2, 880, scale=(0.3 + 0.7 * back_out(ts / 0.8)) * (1 + 0.03 * math.sin(ts * 5)), alpha=min(1, ts * 3))
    put(f, text_layer(c.goal["title_hi"], 96, WHITE, 6), W / 2, 1160, alpha=min(1, (ts - 0.5) * 2.5))
    n = ease_out((ts - 0.6) / 1.2) * c.goal["price"]
    put(f, text_layer(inr(n), 150, c.th["accent"], 8), W / 2, 1320, alpha=min(1, (ts - 0.5) * 3))
    c.confetti.draw(f, ts - 0.1)


def sc_total(f, ts, c, i):
    head(f, ts, c, i, y=280)
    n = ease_out((ts - 0.3) / 1.4) * c.total
    put(f, text_layer("अब तक कुल", 58, c.th["accent2"], 4), W / 2, 760, alpha=min(1, ts * 2))
    put(f, text_layer(inr(n), 180, c.th["accent"], 8), W / 2, 930, alpha=min(1, ts * 3))
    put(f, c.heart, W / 2, 1220, scale=(0.5 + 0.5 * back_out(ts / 0.7)) * (1 + 0.1 * abs(math.sin(ts * 3.6))), alpha=min(1, ts * 3))
    c.confetti.draw(f, ts - 0.2)


SCENES = dict(hook=sc_hook, goal=sc_goal, remain=sc_remain, scan=sc_scan, outro=sc_outro, bars=sc_bars,
              celebrate=sc_celebrate, total=sc_total, thanks=sc_hook)


# ------------------------------------------------------------------ plan, facts, script
def load_goals():
    g = json.load(open("goals.json", encoding="utf-8"))
    for x in g["goals"]:
        x["price"] = max(1, int(x["price"]))
        x["raised"] = max(0, int(x.get("raised", 0)))
        x.setdefault("title_hi", x.get("title", x["id"]))
        x.setdefault("icon", x["id"])
    return g


def load_state():
    st = json.load(open("insta_state.json")) if os.path.exists("insta_state.json") else {}
    st.setdefault("asked", {}); st.setdefault("announced_done", []); st.setdefault("last_type", "")
    st.setdefault("last_progress_total", -1); st.setdefault("last_theme", "")
    return st


def plan(goals, st):
    gl = goals["goals"]
    new_done = [g for g in gl if g["raised"] >= g["price"] and g["id"] not in st["announced_done"]]
    active = [g for g in gl if g["raised"] < g["price"]]
    total = sum(min(g["raised"], g["price"]) for g in gl)
    if new_done:
        return "done", new_done[0], total
    if not active:
        return None, None, total
    if st["last_type"] != "progress" and total > 0 and total != st["last_progress_total"]:
        return "progress", None, total  # money came in since the last progress video
    g = min(active, key=lambda x: st["asked"].get(x["id"], "0000"))
    return "ask", g, total


SCENE_PLAN = {"ask": ["hook", "goal", "remain", "scan", "outro"],
              "progress": ["thanks", "bars", "scan", "outro"],
              "done": ["celebrate", "total", "outro"]}
SFX = {"hook": "impact", "goal": "ding", "remain": "none", "scan": "ding", "outro": "none", "thanks": "impact",
       "bars": "ding", "celebrate": "impact", "total": "ding"}


def fallback_script(kind, goal, f):
    t = goal["title_hi"] if goal else ""
    if kind == "ask":
        return [
            dict(narration=f"नमस्ते दोस्तों! मुझे {t} चाहिए, और इसके लिए आपकी छोटी सी मदद चाहिए।", headline=f"{t} चाहिए", sub="आपकी छोटी मदद, मेरा बड़ा सहारा"),
            dict(narration=f"{t} की कीमत है {inr(goal['price'])}।", headline=f"लक्ष्य {inr(goal['price'])}", sub=""),
            dict(narration=f"अब तक {inr(goal['raised'])} जमा हुए हैं, और बाकी हैं {inr(goal['price'] - goal['raised'])}।", headline="अब तक का सफ़र", sub="हर रुपया मायने रखता है"),
            dict(narration="अगर आप चाहें, तो स्क्रीन पर दिए QR को स्कैन करके मदद कर सकते हैं।", headline="स्कैन करें", sub="UPI से सीधी मदद"),
            dict(narration="आपका बहुत-बहुत शुक्रिया। वीडियो शेयर ज़रूर कीजिए।", headline="शुक्रिया ❤", sub="शेयर करें")]
    if kind == "progress":
        return [
            dict(narration=f"आप सबके साथ से अब तक {inr(f['total'])} जमा हो चुके हैं। दिल से शुक्रिया!", headline="शुक्रिया दोस्तों", sub="आपके साथ से यहाँ तक पहुँचे"),
            dict(narration="ये रहा हर लक्ष्य का हाल।", headline="अब तक का हाल", sub=""),
            dict(narration="अगर आप भी मदद करना चाहें, तो QR स्कैन कर सकते हैं।", headline="स्कैन करें", sub="UPI से सीधी मदद"),
            dict(narration="आपका साथ ही मेरी ताकत है। शेयर ज़रूर कीजिए।", headline="साथ बने रहिए ❤", sub="")]
    return [
        dict(narration=f"खुशखबरी! {t} का लक्ष्य पूरा हो गया। {inr(goal['price'])} जमा हुए।", headline="लक्ष्य पूरा!", sub=""),
        dict(narration=f"अब तक कुल {inr(f['total'])} जमा हुए हैं। आप सबका दिल से शुक्रिया।", headline="आप सबका शुक्रिया", sub=""),
        dict(narration="आपके साथ के बिना ये मुमकिन नहीं था। साथ बने रहिए।", headline="❤", sub="")]


def write_script(kind, goal, goals, total):
    plan_names = SCENE_PLAN[kind]
    facts = dict(name=goals.get("name", ""), total=total, kind=kind)
    if goal:
        facts.update(goal=goal["title_hi"], price=goal["price"], raised=goal["raised"], remaining=goal["price"] - goal["raised"])
    fb = fallback_script(kind, goal, facts)
    all_goals = [dict(goal=g["title_hi"], price=g["price"], raised=g["raised"]) for g in goals["goals"]]
    prompt = f"""Write narration + on-screen text for a {len(plan_names)}-scene Instagram Reel (about 25-35 seconds) in simple, warm, spoken Hindi (Devanagari).
Video type: {kind}  ("ask" = humbly asking for help towards ONE goal, "progress" = thanking everyone and showing progress, "done" = a goal is completed).
Scene order: {plan_names}.
The ONLY facts you may use: {json.dumps(dict(facts, all_goals=all_goals), ensure_ascii=False)}
STRICT RULES: do not invent any story, reason, hardship, deadline, urgency, donor name, testimonial, promise or number that is not in the facts above.
No guilt-tripping. Sincere, humble, positive tone. Money amounts as digits with the rupee word or sign. Never promise anything in return.
For each scene give: "narration" (1-2 short sentences that will be spoken), "headline" (max 5 words, shown big), "sub" (max 9 words, optional).
Also "caption" (2-3 short lines for the post, honest and polite) and "hashtags" (5 relevant Hindi/English hashtags).
Return JSON: {{"scenes":[{{"narration":"","headline":"","sub":""}}],"caption":"","hashtags":[]}} with exactly {len(plan_names)} scenes."""
    try:
        out = ap.gemini_json(prompt, temperature=0.9)
        scenes = out["scenes"]
        assert len(scenes) == len(plan_names) and all(s.get("narration") and s.get("headline") for s in scenes)
    except Exception as e:
        print("script via fallback text:", e)
        out, scenes = {}, fb
    try:  # spelling pass
        strs = [x for s in scenes for x in (s["narration"], s["headline"], s.get("sub", ""))]
        fixed = ap.gemini_json("Fix ONLY spelling, matra and grammar mistakes in these Hindi strings; keep meaning, numbers, length, emojis. "
                               'Return JSON {"strings": [...]} with exactly the same count/order.\n' + json.dumps(strs, ensure_ascii=False),
                               temperature=0.1)["strings"]
        if len(fixed) == len(strs):
            it = iter(fixed)
            for s in scenes:
                s["narration"], s["headline"], s["sub"] = next(it), next(it), next(it)
    except Exception as e:
        print("proofread skipped:", e)
    for sc_ in scenes:
        sc_["headline"] = clean_text(sc_.get("headline")) or "शुक्रिया"
        sc_["sub"] = clean_text(sc_.get("sub"))
    caption = str(out.get("caption", "")).strip() or "आपकी छोटी सी मदद मेरे लिए बहुत मायने रखती है।"
    tags = " ".join("#" + str(h).strip().lstrip("#").replace(" ", "") for h in (out.get("hashtags") or [])[:6])
    return scenes, caption, tags


# ------------------------------------------------------------------ render
def render(kind, goal, goals, scenes, times, caps, th, seed, work):
    c = Ctx()
    c.th, c.goal, c.goals, c.scr = th, goal, goals["goals"], scenes
    c.total = sum(min(g["raised"], g["price"]) for g in goals["goals"])
    upi = goals.get("upi_id", "")
    pn = requests.utils.quote(goals.get("name", ""))
    c.qr = make_qr_card(f"upi://pay?pa={upi}&pn={pn}&cu=INR")
    c.upi_text = ("UPI: " + upi) if upi else ""
    c.heart = heart_layer((255, 80, 110))
    c.icon = (lambda S: icon_layer(goal["icon"], th["accent"], (30, 30, 60), S)) if goal else (lambda S: heart_layer((255, 80, 110), S))
    c.icon_for = lambda g, S: icon_layer(g["icon"], th["accent"], (30, 30, 60), S)
    c.confetti = Confetti(seed, th, 170)
    c.confetti_small = Confetti(seed + 1, th, 70)
    names = SCENE_PLAN[kind]
    bg = make_bg(th, seed)
    rng = np.random.RandomState(seed + 7)
    parts = [(rng.uniform(0, W), rng.uniform(0, H + 100), rng.uniform(25, 70), rng.uniform(3, 9)) for _ in range(46)]
    A, B = [a for a, _ in times], [b for _, b in times]
    total_t = B[-1] + 0.8
    B[-1] = total_t
    h = 0.14

    def scene_frame(i, gt):
        oy = int(320 + 320 * math.sin(gt * 0.22))
        f = bg.crop((0, oy, W, oy + H))
        d = ImageDraw.Draw(f, "RGBA")
        for x, y0, sp, r in parts:
            y = (y0 - sp * gt) % (H + 100) - 50
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 55))
        dur = max(0.5, B[i] - A[i])
        t = max(0.0, gt - A[i])
        ts = t / min(1.0, dur / 3.6)
        SCENES[names[i]](f, ts, c, i)
        return f

    def frame_at(gt):
        i = 0
        while i < len(A) - 1 and gt >= B[i] - h:
            i += 1
        if i > 0 and gt < A[i] + h:
            al = min(1.0, max(0.0, (gt - (A[i] - h)) / (2 * h)))
            return Image.blend(scene_frame(i - 1, gt), scene_frame(i, gt), al)
        return scene_frame(i, gt)

    n = int(math.ceil(total_t * FPS))
    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "joined.mp4"]
    log = open(os.path.join(work, "ff_frames.log"), "w")
    p = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE, stderr=log)
    for k in range(n):
        p.stdin.write(frame_at(k / FPS).tobytes())
        if k % 300 == 0:
            print(f"render {k}/{n} frames", flush=True)
    p.stdin.close()
    if p.wait():
        raise RuntimeError("frame encode failed: " + open(os.path.join(work, "ff_frames.log")).read()[-600:])
    vf = "null"
    if caps:
        ap.make_ass(os.path.join(work, "caps.ass"), caps, W, H, True, "")
        vf = "ass=caps.ass"
    ap.run(["ffmpeg", "-y", "-i", "joined.mp4", "-i", "mix.wav", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", "-ac", "2", "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-shortest", "final.mp4"], work)
    return os.path.join(work, "final.mp4")


# ------------------------------------------------------------------ Instagram (optional)
def publish_instagram(video, caption):
    uid, tok = (os.getenv("IG_USER_ID") or "").strip(), (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not (uid and tok):
        print("Instagram secrets (IG_USER_ID, IG_ACCESS_TOKEN) nahi hain -> video ban gaya, post nahi kiya. Artifacts se download karo.")
        return None
    host = (os.getenv("IG_HOST") or "graph.instagram.com").strip()
    owner, name = os.environ["GITHUB_REPOSITORY"].split("/")
    fname = f"reels/{dt.datetime.now(IST):%Y%m%d-%H%M}.mp4"
    os.makedirs("reels", exist_ok=True)
    shutil.copy(video, fname)
    for cmd in (["git", "config", "user.name", "autopilot"], ["git", "config", "user.email", "autopilot@users.noreply.github.com"],
                ["git", "add", fname], ["git", "commit", "-m", "reel"], ["git", "pull", "--rebase"], ["git", "push"]):
        subprocess.run(cmd, capture_output=True)
    urls = [f"https://{owner}.github.io/{name}/{fname}", f"https://raw.githubusercontent.com/{owner}/{name}/main/{fname}"]
    url = None
    for _ in range(36):  # wait up to 6 min for GitHub Pages to serve the file
        for u in urls:
            try:
                r = requests.head(u, timeout=20, allow_redirects=True)
                if r.status_code == 200:
                    url = u; break
            except Exception:
                pass
        if url:
            break
        time.sleep(10)
    if not url:
        raise RuntimeError("Video ka public link nahi mila (GitHub Pages ready nahi hua).")
    print("video url:", url)
    r = requests.post(f"https://{host}/v21.0/{uid}/media", data=dict(media_type="REELS", video_url=url, caption=caption[:2100],
                                                                    share_to_feed="true", access_token=tok), timeout=60)
    print("container:", r.status_code, r.text[:200])
    r.raise_for_status()
    cid = r.json()["id"]
    for _ in range(60):
        s = requests.get(f"https://{host}/v21.0/{cid}", params=dict(fields="status_code,status", access_token=tok), timeout=30).json()
        print("status:", s)
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram ne video reject kiya: {s}")
        time.sleep(10)
    r = requests.post(f"https://{host}/v21.0/{uid}/media_publish", data=dict(creation_id=cid, access_token=tok), timeout=60)
    print("publish:", r.status_code, r.text[:200])
    r.raise_for_status()
    old = sorted(f for f in os.listdir("reels") if f.endswith(".mp4"))[:-3]  # keep repo small
    for f in old:
        subprocess.run(["git", "rm", "-q", f"reels/{f}"], capture_output=True)
    subprocess.run(["git", "commit", "-m", "cleanup reels"], capture_output=True)
    subprocess.run(["git", "push"], capture_output=True)
    return r.json().get("id")


# ------------------------------------------------------------------ main
def build_voice(s_ap, work):
    voice, style = ("Achird", "sincere, warm and humble, natural conversational Hindi like a young person talking to friends, "
                              "small natural pauses, not salesy, not dramatic")
    if (os.getenv("INSTA_VOICE") or "").lower() == "female":
        voice = "Sulafat"
    ap.GVOICE["narrator"] = (voice, style)
    ap.HOOK_STYLE = style
    return ap.make_voice(s_ap, work, 3)


def main():
    goals, st = load_goals(), load_state()
    upi = goals.get("upi_id", "")
    if (not upi or "yourname" in upi or "@" not in upi) and not os.path.exists("qr.png"):
        print("goals.json mein apna asli upi_id likho (ya repo mein qr.png daalo). Abhi placeholder hai.")
        sys.exit(1)
    today = dt.datetime.now(IST).date().isoformat()
    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and st.get("last_date") == today:
        print("Aaj ka reel ban chuka hai, skip.")
        return
    kind, goal, total = plan(goals, st)
    if not kind:
        print("Saare goals poore ho chuke hain (ya koi goal nahi). Koi video nahi banega.")
        return
    print(f"Video type: {kind} | goal: {goal['title_hi'] if goal else '-'} | total raised: {total}")
    scenes, caption, tags = write_script(kind, goal, goals, total)
    os.makedirs(WORK, exist_ok=True)
    names = SCENE_PLAN[kind]
    s_ap = dict(characters=[], music_mood=random.choice(["calm", "happy", "epic"]),
                scenes=[dict(lines=[dict(speaker="narrator", text=sc["narration"])], sfx=SFX[names[i]]) for i, sc in enumerate(scenes)])
    times, caps = build_voice(s_ap, WORK)
    ap.mix_audio(s_ap, times, WORK)
    themes = [t for t in THEMES if t["name"] != st["last_theme"]]
    th = random.choice(themes)
    video = render(kind, goal, goals, scenes, times, caps, th, random.randint(1, 10 ** 6), WORK)
    full_caption = "\n\n".join(x for x in [caption, ("UPI ID: " + upi) if upi else "", tags] if x)
    open(os.path.join(WORK, "caption.txt"), "w", encoding="utf-8").write(full_caption)
    print("video ready:", video)
    posted = publish_instagram(video, full_caption)
    st.update(last_type=kind, last_theme=th["name"], last_date=today)
    if kind == "ask":
        st["asked"][goal["id"]] = today
    elif kind == "progress":
        st["last_progress_total"] = total
    elif kind == "done":
        st["announced_done"].append(goal["id"])
    json.dump(st, open("insta_state.json", "w"), indent=1)


if __name__ == "__main__":
    main()
