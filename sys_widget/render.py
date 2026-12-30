"""Physical-size previews and premultiplied BGRA frames for Win32."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .metrics import HISTORY_LEN, clamp
from .themes import DEFAULT_THEME, THEMES, resolve_theme

FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"

# ---------------------------------------------------------------------------
# logical layout (px at 96 dpi)
# ---------------------------------------------------------------------------
PANEL_W = 352
PANEL_H = 320
PAD_L = 24
PAD_T = 20
PAD_R = 24
PAD_B = 30
WIN_W = PANEL_W + PAD_L + PAD_R  # 400
WIN_H = PANEL_H + PAD_T + PAD_B  # 370
CORNER_R = 22
INNER_PAD = 28
IX = PAD_L + INNER_PAD  # inner content left
IR = IX + PANEL_W - INNER_PAD * 2  # inner content right
CHART_H = 38
BAR_H = 3
SS = 2  # supersampling factor

# vertical rhythm, relative to the panel top-left
Y_CLOCK = PAD_T + 70
Y_DATE = PAD_T + 95
Y_DIV1 = PAD_T + 108
Y_CPU = PAD_T + 132
Y_CHART = PAD_T + 143
Y_RAM = PAD_T + 204
Y_RAM_BAR = PAD_T + 213
Y_GPU = PAD_T + 236
Y_GPU_BAR = PAD_T + 245
Y_NET = PAD_T + 269
Y_DIV2 = PAD_T + 283
Y_FOOT = PAD_T + 300

WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]


def fmt_rate(bps: float) -> str:
    v = max(0.0, float(bps or 0.0))
    if v >= 1024 * 1024:
        m = v / (1024 * 1024)
        return (f"{m:.1f}" if m >= 10 else f"{m:.2f}") + " MB/s"
    if v >= 1024:
        return f"{v / 1024:.0f} KB/s"
    return f"{v:.0f} B/s"


def fmt_uptime(seconds: float) -> str:
    s = max(0, int(seconds or 0))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}d {h:02d}:{m:02d}" if d > 0 else f"{h:02d}:{m:02d}"


def _smooth(points: list[tuple[float, float]], steps: int = 6) -> list[tuple[float, float]]:
    """Catmull-Rom interpolation for a smooth sparkline."""
    if len(points) < 3:
        return list(points)
    pts = [points[0]] + list(points) + [points[-1]]
    out: list[tuple[float, float]] = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for j in range(steps):
            t = j / steps
            t2, t3 = t * t, t * t * t
            x = 0.5 * (
                (2 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    out.append(points[-1])
    return out


class Renderer:
    def __init__(self, dpi_scale: float = 1.0, theme_id: str = DEFAULT_THEME) -> None:
        self.s = float(dpi_scale)
        self.k = SS * self.s
        self.w_px = int(round(WIN_W * self.s))
        self.h_px = int(round(WIN_H * self.s))
        self.hw = int(round(WIN_W * self.k))
        self.hh = int(round(WIN_H * self.k))

        def font(name: str, size: float):
            return ImageFont.truetype(str(FONT_DIR / name), max(6, int(round(size * self.k))))

        self.f_clock = font("JetBrainsMono-Medium.ttf", 60)
        self.f_sec = font("JetBrainsMono-Medium.ttf", 20)
        self.f_date = font("JetBrainsMono-Regular.ttf", 12)
        self.f_label = font("JetBrainsMono-Medium.ttf", 10.5)
        self.f_value = font("JetBrainsMono-Medium.ttf", 13.5)
        self.f_detail = font("JetBrainsMono-Regular.ttf", 10.5)
        self.f_rate = font("JetBrainsMono-Medium.ttf", 11.5)
        self.f_foot = font("JetBrainsMono-Regular.ttf", 9.5)
        self.theme_id = DEFAULT_THEME
        self.palette = THEMES[DEFAULT_THEME]
        self.set_theme(theme_id)

    def set_theme(self, theme_id: str) -> str:
        """Select a palette (invalid ids fall back to the default) and rebuild the static layer."""
        theme_id = resolve_theme(theme_id)
        self.theme_id = theme_id
        self.palette = THEMES[theme_id]
        # Shadow, panel, hairlines and bar tracks depend on the theme: render once per switch.
        self._base = self._build_base()
        # The gradient only changes with theme or scale. The graph mask is dynamic.
        width = round((IR - IX) * self.k)
        height = round(CHART_H * self.k)
        self._gradient = Image.new("L", (1, height))
        self._gradient.putdata(
            [
                round(self.palette["area_alpha"] * (1 - y / max(1, height - 1)) ** 1.25)
                for y in range(height)
            ]
        )
        self._gradient = self._gradient.resize((width, height), Image.Resampling.NEAREST)
        return theme_id

    # -- helpers -----------------------------------------------------------
    def _px(self, v: float) -> float:
        return v * self.k

    def _tracked(
        self,
        draw: ImageDraw.ImageDraw,
        x: float,
        baseline: float,
        text: str,
        font,
        fill,
        tracking: float = 1.1,
    ) -> float:
        lead = tracking * self.k
        for ch in text:
            draw.text((x, baseline), ch, font=font, fill=fill, anchor="ls")
            x += draw.textlength(ch, font=font) + lead
        return x - lead

    def _tracked_width(self, draw: ImageDraw.ImageDraw, text: str, font, tracking: float = 1.1) -> float:
        if not text:
            return 0.0
        return sum(draw.textlength(ch, font=font) for ch in text) + (len(text) - 1) * tracking * self.k

    def _load_color(self, percent: float) -> tuple[int, int, int, int]:
        palette = self.palette
        if percent >= 90:
            return palette["crit"]
        if percent >= 80:
            return palette["warn"]
        return palette["accent"]

    def _bar(self, elements: ImageDraw.ImageDraw, y: float, percent: float) -> None:
        k = self.k
        p = clamp(percent)
        fill_w = (IR - IX) * k * p / 100.0
        if fill_w <= 0.6 * k:
            return
        x0 = IX * k
        top = y * k
        bottom = (y + BAR_H) * k
        fill_w = max(fill_w, BAR_H * k)
        elements.rounded_rectangle(
            [x0, top, x0 + fill_w, bottom], radius=(BAR_H * k) / 2.0, fill=self._load_color(p)
        )

    # -- main frame --------------------------------------------------------
    def _build_base(self) -> Image.Image:
        """Static backdrop: soft shadow + translucent panel + hairlines + bar tracks."""
        p = self.palette
        k = self.k
        size = (self.hw, self.hh)
        px0, py0 = PAD_L * k, PAD_T * k
        px1, py1 = (PAD_L + PANEL_W) * k, (PAD_T + PANEL_H) * k
        radius = CORNER_R * k

        # 1. soft drop shadow + translucent panel, no outline
        base = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle([px0, py0 + 7 * k, px1, py1 + 7 * k], radius=radius, fill=p["shadow"])
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=10.5 * k))
        base = Image.alpha_composite(base, shadow)

        grad = Image.new("RGBA", (1, self.hh))
        top_c, bot_c = p["panel_top"], p["panel_bottom"]
        span = max(1, py1 - py0)
        for yy in range(self.hh):
            t = min(1.0, max(0.0, (yy - py0) / span))
            grad.putpixel(
                (0, yy), tuple(int(round(top_c[i] + (bot_c[i] - top_c[i]) * t)) for i in range(4))
            )
        grad = grad.resize(size, Image.Resampling.NEAREST)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([px0, py0, px1, py1], radius=radius, fill=255)
        panel = grad.copy()
        panel.putalpha(ImageChops.multiply(panel.getchannel("A"), mask))
        base = Image.alpha_composite(base, panel)

        # 2. quiet translucent layer: hairlines + bar tracks
        quiet = Image.new("RGBA", size, (0, 0, 0, 0))
        qd = ImageDraw.Draw(quiet)
        line_h = max(1, int(round(k * 0.8)))
        for y_div in (Y_DIV1, Y_DIV2):
            yy = int(round(y_div * k - line_h / 2))
            qd.rectangle([IX * k, yy, IR * k, yy + line_h - 1], fill=p["hairline"])
        for y_bar in (Y_RAM_BAR, Y_GPU_BAR):
            qd.rounded_rectangle(
                [IX * k, y_bar * k, IR * k, (y_bar + BAR_H) * k], radius=(BAR_H * k) / 2.0, fill=p["track"]
            )
        return Image.alpha_composite(base, quiet)

    def _high(self, snap: dict, now: datetime) -> Image.Image:
        p = self.palette
        k = self.k
        size = (self.hw, self.hh)
        base = self._base.copy()

        # 3. CPU sparkline area fill with a soft vertical fade
        x0, x1 = IX * k, IR * k
        cw, ch = self._gradient.size
        cy0 = Y_CHART * k
        cy1 = cy0 + ch
        hist = list(snap.get("cpu", {}).get("history") or [])
        if len(hist) < HISTORY_LEN:
            hist = [0.0] * (HISTORY_LEN - len(hist)) + hist
        hist = hist[-HISTORY_LEN:]
        usable = (CHART_H - 3) * k
        points = []
        for i, v in enumerate(hist):
            x = x0 + cw * i / (HISTORY_LEN - 1)
            y = cy1 - 1.5 * k - clamp(float(v)) / 100.0 * usable
            points.append((x, y))
        curve = _smooth(points, steps=5)
        # keep overshoot inside the chart box
        curve = [(min(max(px, x0), x1), min(max(py, cy0 + 0.5 * k), cy1 - 0.5 * k)) for px, py in curve]

        poly = [(px - x0, py - cy0) for px, py in curve] + [(cw, ch), (0, ch)]
        area_mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(area_mask).polygon(poly, fill=255)
        accent = p["accent"]
        area = Image.new("RGBA", (cw, ch), accent)
        area.putalpha(ImageChops.multiply(self._gradient, area_mask))
        base.alpha_composite(area, (int(round(x0)), int(round(cy0))))

        # 4. crisp foreground: text, chart line, bar fills
        fg = Image.new("RGBA", size, (0, 0, 0, 0))
        d = ImageDraw.Draw(fg)
        bx = self._px

        # clock + live seconds
        hm = now.strftime("%H:%M")
        ss = f":{now.second:02d}"
        d.text((bx(IX), bx(Y_CLOCK)), hm, font=self.f_clock, fill=p["bright"], anchor="ls")
        hm_w = d.textlength(hm, font=self.f_clock)
        d.text((bx(IX) + hm_w + bx(2.5), bx(Y_CLOCK)), ss, font=self.f_sec, fill=p["accent"], anchor="ls")

        # date + day progress
        date_text = f"{WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]}"
        d.text((bx(IX), bx(Y_DATE)), date_text, font=self.f_date, fill=p["muted"], anchor="ls")
        day_frac = (now.hour * 3600 + now.minute * 60 + now.second) / 86400.0
        d.text(
            (bx(IR), bx(Y_DATE)),
            f"день {day_frac * 100:.0f}%",
            font=self.f_foot,
            fill=p["faint"],
            anchor="rs",
        )

        # CPU header + chart
        cpu_pct = clamp(float(snap.get("cpu", {}).get("percent") or 0.0))
        self._tracked(d, bx(IX), bx(Y_CPU), "CPU", self.f_label, p["muted"])
        d.text(
            (bx(IR), bx(Y_CPU)),
            f"{cpu_pct:.0f}%",
            font=self.f_value,
            fill=p["crit"] if cpu_pct >= 92 else p["value"],
            anchor="rs",
        )

        line_w = max(2, int(round(2.0 * k)))
        d.line(curve, fill=accent, width=line_w, joint="curve")
        ex, ey = curve[-1]
        dot_r = 2.7 * k
        d.ellipse([ex - dot_r, ey - dot_r, ex + dot_r, ey + dot_r], fill=accent)
        halo_r = 6.2 * k
        d.ellipse(
            [ex - halo_r, ey - halo_r, ex + halo_r, ey + halo_r],
            outline=p["halo"],
            width=max(1, int(round(1.2 * k))),
        )

        # RAM row
        mem = snap.get("mem") or {}
        mem_pct = clamp(float(mem.get("percent") or 0.0))
        self._tracked(d, bx(IX), bx(Y_RAM), "RAM", self.f_label, p["muted"])
        val = f"{mem_pct:.0f}%"
        d.text(
            (bx(IR), bx(Y_RAM)),
            val,
            font=self.f_value,
            fill=p["crit"] if mem_pct >= 92 else p["value"],
            anchor="rs",
        )
        val_w = d.textlength(val, font=self.f_value)
        detail = f"{float(mem.get('used_gb') or 0):.1f} / {float(mem.get('total_gb') or 0):.1f} GB"
        d.text(
            (bx(IR) - val_w - bx(13), bx(Y_RAM)), detail, font=self.f_detail, fill=p["muted"], anchor="rs"
        )
        self._bar(d, Y_RAM_BAR, mem_pct)

        # GPU row
        gpu = snap.get("gpu")
        self._tracked(d, bx(IX), bx(Y_GPU), "GPU", self.f_label, p["muted"])
        if gpu:
            gpu_pct = clamp(float(gpu.get("percent") or 0.0))
            val = f"{gpu_pct:.0f}%"
            d.text(
                (bx(IR), bx(Y_GPU)),
                val,
                font=self.f_value,
                fill=p["crit"] if gpu_pct >= 92 else p["value"],
                anchor="rs",
            )
            val_w = d.textlength(val, font=self.f_value)
            detail = f"{float(gpu.get('mem_used_mb') or 0) / 1024:.1f} / {float(gpu.get('mem_total_mb') or 0) / 1024:.1f} GB"
            if gpu.get("temp_c"):
                detail += f" · {int(gpu['temp_c'])}°C"
            d.text(
                (bx(IR) - val_w - bx(13), bx(Y_GPU)),
                detail,
                font=self.f_detail,
                fill=p["muted"],
                anchor="rs",
            )
            self._bar(d, Y_GPU_BAR, gpu_pct)
        else:
            d.text((bx(IR), bx(Y_GPU)), "—", font=self.f_value, fill=p["faint"], anchor="rs")
            val_w = d.textlength("—", font=self.f_value)
            d.text(
                (bx(IR) - val_w - bx(13), bx(Y_GPU)),
                "нет данных",
                font=self.f_detail,
                fill=p["faint"],
                anchor="rs",
            )

        # NET row: right-aligned group  ↓ 18 KB/s   ↑ 5 KB/s
        self._tracked(d, bx(IX), bx(Y_NET), "NET", self.f_label, p["muted"])
        net = snap.get("net") or {}
        segs = [
            ("↓ ", p["accent"], self.f_rate),
            (fmt_rate(net.get("down_bps")), p["value"], self.f_rate),
            ("   ", p["value"], self.f_rate),
            ("↑ ", p["accent"], self.f_rate),
            (fmt_rate(net.get("up_bps")), p["value"], self.f_rate),
        ]
        total_w = sum(d.textlength(text, font=fnt) for text, _c, fnt in segs)
        cur_x = bx(IR) - total_w
        for text, color, fnt in segs:
            d.text((cur_x, bx(Y_NET)), text, font=fnt, fill=color, anchor="ls")
            cur_x += d.textlength(text, font=fnt)

        # footer micro line: disk + uptime
        disk = snap.get("disk") or {}
        disk_text = f"{disk.get('drive', 'C:')} {float(disk.get('percent') or 0):.0f}%"
        d.text((bx(IX), bx(Y_FOOT)), disk_text, font=self.f_foot, fill=p["faint"], anchor="ls")
        d.text(
            (bx(IR), bx(Y_FOOT)),
            f"uptime {fmt_uptime(snap.get('uptime'))}",
            font=self.f_foot,
            fill=p["faint"],
            anchor="rs",
        )

        return Image.alpha_composite(base, fg)

    # -- outputs -----------------------------------------------------------
    def frame_bgra(self, snap: dict, now: datetime) -> bytes:
        """Premultiplied BGRA pixels at physical size, ready for UpdateLayeredWindow."""
        high = self._high(snap, now)
        r, g, b, a = high.split()
        r = ImageChops.multiply(r, a)
        g = ImageChops.multiply(g, a)
        b = ImageChops.multiply(b, a)
        size = (self.w_px, self.h_px)
        resample = Image.Resampling.LANCZOS
        r = r.resize(size, resample)
        g = g.resize(size, resample)
        b = b.resize(size, resample)
        a = a.resize(size, resample)
        return Image.merge("RGBA", (r, g, b, a)).tobytes("raw", "BGRA")

    def preview(self, snap: dict, now: datetime) -> Image.Image:
        """Straight-alpha physical-size image (for previews/tests)."""
        high = self._high(snap, now)
        return high.resize((self.w_px, self.h_px), Image.Resampling.LANCZOS)


# kind -> (gradient top, gradient bottom, blob 1, blob 2, blob 3, bottom band)
PREVIEW_BACKDROPS: dict[str, tuple] = {
    "dark": ((18, 22, 30), (56, 58, 76), (120, 74, 58), (42, 72, 108), (36, 94, 86), (15, 17, 21)),
    "mono-dark": ((18, 18, 18), (56, 56, 56), (110, 110, 110), (90, 90, 90), (80, 80, 80), (15, 15, 15)),
    "mono-light": (
        (225, 225, 225),
        (170, 170, 170),
        (200, 200, 200),
        (190, 190, 190),
        (185, 185, 185),
        (130, 130, 130),
    ),
    "light": (
        (214, 222, 232),
        (168, 180, 196),
        (236, 196, 170),
        (150, 178, 214),
        (160, 196, 186),
        (120, 132, 148),
    ),
    "neon": ((14, 16, 36), (38, 34, 72), (92, 58, 150), (36, 88, 140), (30, 128, 120), (10, 10, 22)),
    "sepia": ((92, 74, 54), (140, 116, 86), (178, 140, 96), (110, 94, 80), (130, 118, 82), (72, 58, 42)),
}


def make_preview_background(w: int, h: int, kind: str = "dark") -> Image.Image:
    """Wallpaper-like backdrop so translucency, shadow and contrast can be judged."""
    top, bottom, blob1, blob2, blob3, band = PREVIEW_BACKDROPS.get(kind, PREVIEW_BACKDROPS["dark"])
    bg = Image.new("RGBA", (w, h), (*top, 255))
    d = ImageDraw.Draw(bg)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line(
            [(0, y), (w, y)],
            fill=(
                int(top[0] + (bottom[0] - top[0]) * t),
                int(top[1] + (bottom[1] - top[1]) * t),
                int(top[2] + (bottom[2] - top[2]) * t),
                255,
            ),
        )
    d.ellipse([-120, 40, 260, 420], fill=(*blob1, 255))
    d.ellipse([w - 220, -160, w + 120, 220], fill=(*blob2, 255))
    d.ellipse([w - 90, h - 150, w + 160, h + 120], fill=(*blob3, 255))
    d.rectangle([0, int(h * 0.62), w, h], fill=(*band, 255))
    return bg.filter(ImageFilter.GaussianBlur(radius=38))
