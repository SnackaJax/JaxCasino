"""Draws the /serverstats page as a PNG: headline numbers, wagered per game, daily volume, activity by hour and
the credits in circulation over time.

Takes plain data (no Discord objects) so it can run in a worker thread. Drawn at 2x and downscaled.
Colours follow one rule: every chart is a single series, so every bar is the same blue, and all
numbers and labels use the text colours, never the bar colour.
"""
import io
import math
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from utils.table_image import K, box, fit, font, s, text, text_width
from utils import bignum
from utils.bignum import credits_text

W, H = 1000, 1036
UPPER_BOTTOM = 674             # bottom of the per-game / per-day / per-hour panels
PAD = 24

SURFACE = (26, 26, 25)        # #1a1a19
PANEL = (35, 35, 33)
GRID = (56, 56, 53)           # #383835
INK = (240, 239, 236)         # #f0efec  primary text
INK_2 = (195, 194, 183)       # #c3c2b7  secondary text
INK_3 = (138, 137, 130)       # muted text
SERIES = (57, 135, 229)       # #3987e5  the one series colour
BRAND = (245, 196, 72)        # brand gold, only for the title mark


@dataclass
class StatsInfo:
    server: str
    period: str                                   # e.g. "LAST 7 DAYS"
    kpis: list[tuple[str, str, str]]              # (label, value, sub-line)
    per_game: list[tuple[str, int, int]]          # (game, wagered, plays), largest first
    daily: list[tuple[str, int]]                  # (day label, wagered), oldest first
    hours: list[int] = field(default_factory=lambda: [0] * 24)  # games started per hour of day
    footer: str = ""
    circulation: list[tuple[float, int]] = field(default_factory=list)  # (unix time, credits held), oldest first
    circulation_start: float | None = None        # left edge of the time axis (period start); None = first point


def short(n: float) -> str:
    n = int(n)
    if abs(n) >= 10 ** 12:
        return bignum.short(n, 1)   # 1.2T, 3.4Qa, 2.1Qi, ...
    for div, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if abs(n) >= div:
            v = n / div
            return (f"{v:.1f}".removesuffix(".0") if abs(v) < 100 else f"{v:.0f}") + suffix
    return f"{credits_text(n)}"


def nice_step(raw: float) -> float:
    """Rounds a gridline spacing up to 1, 2 or 5 × a power of ten."""
    if raw <= 0:
        return 1
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


LOG_RATIO = 20   # switch a chart to a log scale when its peak is more than this many times its median value


def use_log(values) -> bool:
    """True when one spike would flatten the rest: the peak is over LOG_RATIO × the median of the non-zero values."""
    nz = sorted(v for v in values if v > 0)
    return len(nz) >= 2 and nz[-1] > LOG_RATIO * nz[len(nz) // 2]


class LogAxis:
    """A log10 axis whose gridlines fall on whole powers of ten (1k, 10k, ... or every few decades when the range is
    wide). frac(v) is where v sits between the bottom (0) and top (1); zero and below sit on the bottom."""

    def __init__(self, low, high, max_ticks: int = 5):
        lo = math.floor(math.log10(low))
        hi = max(math.ceil(math.log10(high)), lo + 1)
        self.every = max(1, math.ceil((hi - lo) / max_ticks))
        # anchored at the top, so any spare room goes under the data instead of above the peak
        self.lo, self.hi = hi - self.every * math.ceil((hi - lo) / self.every), hi

    def frac(self, v) -> float:
        if v <= 0:
            return 0.0
        return min(max((math.log10(v) - self.lo) / (self.hi - self.lo), 0.0), 1.0)

    def ticks(self) -> list[int]:
        return [10 ** e for e in range(self.lo, self.hi + 1, self.every)]


def bar_h(d: ImageDraw.ImageDraw, x, y, length, thick, fill) -> None:
    """Horizontal bar from a left baseline: square at the baseline, 4px rounded at the data end."""
    if length <= 0:
        return
    r = min(4, length / 2, thick / 2)
    d.rounded_rectangle(box(x, y, x + length, y + thick), radius=s(r), fill=fill)
    if length > r:
        d.rectangle(box(x, y, x + min(r, length), y + thick), fill=fill)


def bar_v(d: ImageDraw.ImageDraw, x, base, height, thick, fill) -> None:
    """Column growing up from `base`: square at the baseline, 4px rounded at the top."""
    if height <= 0:
        return
    r = min(4, height / 2, thick / 2)
    d.rounded_rectangle(box(x, base - height, x + thick, base), radius=s(r), fill=fill)
    if height > r:
        d.rectangle(box(x, base - min(r, height), x + thick, base), fill=fill)


def panel(d, x0, y0, x1, y1, title: str, subtitle: str = "", note: str = "") -> None:
    """note: a muted remark right after the title, e.g. "log scale"."""
    d.rounded_rectangle(box(x0, y0, x1, y1), radius=s(12), fill=PANEL)
    text(d, x0 + 18, y0 + 26, title, font("bold", 16), INK, anchor="lm")
    if note:
        nx = x0 + 18 + text_width(d, title, font("bold", 16)) + 8
        text(d, nx, y0 + 27, f"· {note}", font("regular", 12), INK_3, anchor="lm")
    if subtitle:
        text(d, x1 - 18, y0 + 26, subtitle, font("regular", 13), INK_3, anchor="rm")


def empty(d, cx, cy, msg="No games in this period yet") -> None:
    text(d, cx, cy, msg, font("regular", 15), INK_3)


def draw_kpis(d, y, kpis) -> None:
    n = len(kpis)
    gap = 12
    w = (W - PAD * 2 - gap * (n - 1)) / n
    for i, (label, value, sub) in enumerate(kpis):
        x = PAD + i * (w + gap)
        d.rounded_rectangle(box(x, y, x + w, y + 104), radius=s(12), fill=PANEL)
        text(d, x + 16, y + 22, label.upper(), font("bold", 11), INK_3, anchor="lm")
        f = font("bold", 30)
        while text_width(d, value, f) > w - 28 and f.size > 16 * K:
            f = font("bold", f.size // K - 2)
        text(d, x + 16, y + 56, value, f, INK, anchor="lm")
        text(d, x + 16, y + 86, fit(d, sub, font("regular", 12), w - 28), font("regular", 12), INK_2, anchor="lm")


def draw_games(d, x0, y0, x1, y1, rows) -> None:
    log = use_log([r[1] for r in rows])
    panel(d, x0, y0, x1, y1, "Wagered by game", "plays", "log scale" if log else "")
    if not rows:
        return empty(d, (x0 + x1) / 2, (y0 + y1) / 2 + 14)
    top = y0 + 58
    avail = y1 - 16 - top
    band = min(34, avail / len(rows))
    thick = min(18, band - 8)
    label_w, plays_w, value_w = 118, 46, 60
    bx = x0 + 18 + label_w
    bmax = x1 - 18 - plays_w - value_w - bx
    biggest = max(r[1] for r in rows) or 1
    if log:   # bars start one decade below the smallest game, so even that one gets a visible bar
        lo = math.floor(math.log10(min(r[1] for r in rows if r[1] > 0))) - 1
        hi = math.log10(biggest)
    f_label, f_val = font("regular", 14), font("bold", 13)
    for i, (name, wagered, plays) in enumerate(rows):
        cy = top + band * i + band / 2
        text(d, x0 + 18, cy, fit(d, name, f_label, label_w - 8), f_label, INK_2, anchor="lm")
        if not wagered:
            length = 0
        elif log:
            length = max(2, bmax * (math.log10(wagered) - lo) / (hi - lo))
        else:
            length = max(2, bmax * wagered / biggest)
        bar_h(d, bx, cy - thick / 2, length, thick, SERIES)
        text(d, bx + length + 8, cy, short(wagered), f_val, INK, anchor="lm")
        text(d, x1 - 18, cy, f"{credits_text(plays)}", font("regular", 13), INK_3, anchor="rm")


def draw_daily(d, x0, y0, x1, y1, days) -> None:
    total = sum(v for _, v in days)
    log = use_log([v for _, v in days])
    panel(d, x0, y0, x1, y1, f"Wagered per day", f"last {len(days)} days", "log scale" if log else "")
    if not total:
        return empty(d, (x0 + x1) / 2, (y0 + y1) / 2 + 14, f"No games in the last {len(days)} days")
    left, right = x0 + 52, x1 - 18
    top, base = y0 + 66, y1 - 34
    peak_v = max(v for _, v in days)
    if log:
        # gridlines on powers of ten; the bottom line is the decade below the quietest day, not 0
        axis = LogAxis(min(v for _, v in days if v > 0), peak_v, max_ticks=4)
        frac = axis.frac
        ticks = axis.ticks()
    else:
        step = nice_step(peak_v / 3)
        scale_max = max(step * math.ceil(peak_v / step), 1)
        frac = lambda v: v / scale_max
        ticks = [0] + [step * i for i in range(1, int(round(scale_max / step)) + 1)]
    # recessive grid on round numbers, labelled on the left
    for tick in ticks:
        gy = base - (base - top) * frac(tick)
        d.line(box(left, gy, right, gy), fill=GRID, width=s(1))
        text(d, left - 8, gy, short(tick), font("regular", 11), INK_3, anchor="rm")
    slot = (right - left) / len(days)
    thick = min(24, slot - 2)  # 2px surface gap when bars touch
    peak = max(range(len(days)), key=lambda i: days[i][1])
    every = max(1, math.ceil(len(days) / 7))
    for i, (label, v) in enumerate(days):
        x = left + slot * i + (slot - thick) / 2
        bar_v(d, x, base, max((base - top) * frac(v), 3 if log else 0) if v else 0, thick, SERIES)
        if (len(days) - 1 - i) % every == 0:  # counted back from today, so today always has a label
            text(d, x + thick / 2, base + 16, label, font("regular", 11), INK_3)
    # direct label on the peak day only
    px = left + slot * peak + slot / 2
    py = base - (base - top) * frac(days[peak][1])
    f = font("bold", 12)
    px = min(max(px, left + text_width(d, short(peak_v), f) / 2), right - text_width(d, short(peak_v), f) / 2)
    text(d, px, py - 10, short(peak_v), f, INK)


def draw_hours(d, x0, y0, x1, y1, hours) -> None:
    total = sum(hours)
    busiest = max(range(24), key=lambda h: hours[h]) if total else None
    sub = f"busiest {busiest:02d}:00–{(busiest + 1) % 24:02d}:00" if busiest is not None else ""
    panel(d, x0, y0, x1, y1, "Games by hour of day", sub)
    if not total:
        return empty(d, (x0 + x1) / 2, (y0 + y1) / 2 + 14)
    left, right = x0 + 18, x1 - 18
    top, base = y0 + 56, y1 - 34
    d.line(box(left, base, right, base), fill=GRID, width=s(1))
    slot = (right - left) / 24
    thick = slot - 2
    biggest = max(hours)
    for h, n in enumerate(hours):
        x = left + slot * h + 1
        bar_v(d, x, base, (base - top) * n / biggest if n else 0, thick, SERIES)
        if h % 6 == 0:
            text(d, x + thick / 2, base + 16, f"{h:02d}:00", font("regular", 11), INK_3)


def draw_circulation(img, d, x0, y0, x1, y1, points, axis_start) -> None:
    from utils.balance_image import draw_chart   # imported here: balance_image builds on this module
    if not points:
        panel(d, x0, y0, x1, y1, "Credits in circulation")
        return empty(d, (x0 + x1) / 2, (y0 + y1) / 2 + 14, "No balance history yet")
    draw_chart(img, d, x0, y0, x1, y1, points, axis_start, title="Credits in circulation",
               steady="No change in this period · steady at {end:,} credits", max_pct=1000, log="auto")


def render_stats(info: StatsInfo) -> bytes:
    img = Image.new("RGB", (W * K, H * K), SURFACE)
    d = ImageDraw.Draw(img)

    # header
    d.ellipse(box(PAD, 22, PAD + 14, 36), fill=BRAND)
    text(d, PAD + 24, 29, "JAX CASINO · SERVER STATS", font("bold", 12), INK_3, anchor="lm")
    text(d, PAD, 62, fit(d, info.server, font("bold", 28), W - 2 * PAD - 220), font("bold", 28), INK, anchor="lm")
    f = font("bold", 13)
    pw = text_width(d, info.period, f) + 28
    d.rounded_rectangle(box(W - PAD - pw, 46, W - PAD, 76), radius=s(15), fill=PANEL, outline=GRID, width=s(1))
    text(d, W - PAD - pw / 2, 61, info.period, f, INK)

    draw_kpis(d, 96, info.kpis)

    top = 216
    mid = PAD + 470
    draw_games(d, PAD, top, mid, UPPER_BOTTOM, info.per_game)
    draw_daily(d, mid + 16, top, W - PAD, top + 250, info.daily)
    draw_hours(d, mid + 16, top + 266, W - PAD, UPPER_BOTTOM, info.hours)
    draw_circulation(img, d, PAD, UPPER_BOTTOM + 16, W - PAD, H - 46, info.circulation, info.circulation_start)

    if info.footer:
        text(d, PAD, H - 22, info.footer, font("regular", 12), INK_3, anchor="lm")

    out = img.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
