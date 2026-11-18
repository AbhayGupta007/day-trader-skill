"""Small Pillow chart renderer for PNG charts.

Used for the chart images Claude reads (bot/chart.py) and the pattern gallery
(research/gallery.py). The new dashboard draws its own interactive chart in the browser from
raw bars (/api/bars). The price scale always includes every level and
indicator line passed in `include`, and lines are clipped to the plot area.
"""

from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFont


UP, DOWN, INK, MUTED = "#1a9e6f", "#d1495b", "#1f2933", "#8a94a6"


def _font(size=13, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(name, size)
    except OSError:
        return ImageFont.load_default()


class CandleCanvas:
    """Coordinate system and drawing primitives for a candlestick window."""

    def __init__(self, times, opens, highs, lows, closes, volumes=None, *, width=1300, height=700,
                 title="", highlight=None, volume=True, include=None):
        """include: extra prices the scale must show (stops, targets, indicator values)."""
        self.t = list(times)
        self.o = list(map(float, opens))
        self.h = list(map(float, highs))
        self.l = list(map(float, lows))
        self.c = list(map(float, closes))
        self.v = list(map(float, volumes)) if volumes is not None else [0.0] * len(self.c)
        self.n = len(self.c)
        self.width, self.height = width, height
        self.left, self.right, self.top = 72, 92, 58
        self.volume = bool(volume and any(self.v))
        self.price_bottom = height - (150 if self.volume else 58)
        self.plot_width = width - self.left - self.right
        self.plot_height = self.price_bottom - self.top
        extra = []
        for value in include or []:
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if value == value and value > 0:
                extra.append(value)
        lo, hi = min(self.l + extra), max(self.h + extra)
        pad = max((hi - lo) * 0.07, abs(hi) * 0.0005, 1e-9)
        self.lo, self.hi = lo - pad, hi + pad
        self.image = Image.new("RGB", (width, height), "#ffffff")
        self.draw = ImageDraw.Draw(self.image, "RGBA")
        self.layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))   # lines: clipped to the plot area on save
        self.ldraw = ImageDraw.Draw(self.layer)
        self.regular, self.small, self.bold = _font(13), _font(11), _font(13, True)
        self.highlight = set(highlight or [])
        self.title = title
        self._background()
        self.candles()

    def x(self, index):
        return self.left + (index + 0.5) * self.plot_width / max(self.n, 1)

    def y(self, value):
        return self.top + (self.hi - float(value)) / max(self.hi - self.lo, 1e-12) * self.plot_height

    def _background(self):
        if self.title:
            self.draw.text((self.left, 21), self.title, fill=INK, font=_font(15, True))
        for j in range(6):
            y = self.top + j * self.plot_height / 5
            value = self.hi - j * (self.hi - self.lo) / 5
            self.draw.line((self.left, y, self.width - self.right, y), fill="#e8ebf0", width=1)
            self.draw.text((self.width - self.right + 8, y - 7), f"{value:,.6g}", fill=MUTED, font=self.small)
        labels = min(6, max(2, self.n))
        for j in range(labels):
            idx = round(j * (self.n - 1) / max(labels - 1, 1))
            x = self.x(idx)
            self.draw.line((x, self.top, x, self.price_bottom), fill="#f1f3f6", width=1)
            dt = datetime.fromtimestamp(self.t[idx] / 1000, timezone.utc)
            label = dt.strftime("%b %d") if self.n > 80 else dt.strftime("%d %H:%M")
            self.draw.text((x - 24, self.height - 35), label, fill=MUTED, font=self.small)

    def candles(self):
        body = max(2, self.plot_width / max(self.n, 1) * 0.68)
        vmax = max(self.v) if self.v else 0
        for i in range(self.n):
            color = UP if self.c[i] >= self.o[i] else DOWN
            alpha = 255 if not self.highlight or i in self.highlight else 105
            x = self.x(i)
            self.draw.line((x, self.y(self.l[i]), x, self.y(self.h[i])), fill=color + f"{alpha:02x}", width=1)
            y1, y2 = sorted((self.y(self.o[i]), self.y(self.c[i])))
            if y2 - y1 < 1:
                y2 = y1 + 1
            self.draw.rectangle((x - body / 2, y1, x + body / 2, y2), fill=color + f"{alpha:02x}")
            if self.volume and vmax:
                vh = self.v[i] / vmax * 88
                self.draw.rectangle((x - body / 2, self.height - 55 - vh, x + body / 2, self.height - 55),
                                    fill=color + "70")

    def line(self, values, color=INK, width=2, start=0):
        points = []
        for i, value in enumerate(values):
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if value != value:
                continue
            points.append((self.x(start + i), self.y(value)))
        if len(points) > 1:
            self.ldraw.line(points, fill=color, width=width, joint="curve")

    def segment(self, i1, p1, i2, p2, color=INK, width=2):
        self.ldraw.line((self.x(i1), self.y(p1), self.x(i2), self.y(p2)), fill=color, width=width)

    def hline(self, value, label="", color=INK, width=2, i1=None, i2=None):
        """Horizontal level, across the whole chart or from bar i1 to bar i2."""
        y = self.y(value)
        x1 = self.left if i1 is None else self.x(i1)
        x2 = self.width - self.right if i2 is None else self.x(i2)
        self.ldraw.line((x1, y, x2, y), fill=color, width=width)
        if label:
            size = self.ldraw.textlength(label, font=self.small)
            self.ldraw.rectangle((x1 + 3, y - 17, x1 + 12 + size, y - 2), fill="#ffffffdf")
            self.ldraw.text((x1 + 7, y - 16), label, fill=color, font=self.small)

    def legend(self, items):
        """items: [(label, color)] drawn top right, e.g. which line is which EMA."""
        x = self.width - self.right
        for label, color in reversed(items):
            size = self.draw.textlength(label, font=self.small)
            x -= size + 30
            self.draw.line((x, 30, x + 18, 30), fill=color, width=3)
            self.draw.text((x + 22, 23), label, fill=INK, font=self.small)

    def vline(self, index, color=INK):
        x = self.x(index)
        self.ldraw.line((x, self.top, x, self.price_bottom), fill=color, width=1)

    def band(self, i1, i2, color="#f2c14e", alpha=38):
        x1 = self.x(i1) - self.plot_width / max(self.n, 1) * 0.5
        x2 = self.x(i2) + self.plot_width / max(self.n, 1) * 0.5
        self.draw.rectangle((x1, self.top, x2, self.price_bottom), fill=color + f"{alpha:02x}")

    def box(self, i1, low, i2, high, color=INK):
        self.ldraw.rectangle((self.x(i1), self.y(high), self.x(i2), self.y(low)), outline=color, width=2)

    def marker(self, index, value, kind="up", label="", color=INK):
        x, y = self.x(index), self.y(value)
        points = [(x, y - 6), (x - 6, y + 5), (x + 6, y + 5)] if kind == "up" else [(x, y + 6), (x - 6, y - 5), (x + 6, y - 5)]
        self.ldraw.polygon(points, fill=color)
        if label:
            offset = 10 if kind == "down" else -23
            self.ldraw.text((x - self.ldraw.textlength(label, font=self.small) / 2, y + offset), label, fill=color,
                            font=self.small)

    def label(self, index, value, text, color=INK, dy=-22):
        self.ldraw.text((self.x(index) + 7, self.y(value) + dy), text, fill=color, font=self.bold)

    def save(self, path):
        box = (0, self.top - 4, self.width - self.right, self.price_bottom + 4)   # plot area (left labels allowed)
        clipped = Image.new("RGBA", self.layer.size, (0, 0, 0, 0))
        clipped.paste(self.layer.crop(box), box[:2])
        out = self.image.convert("RGBA")
        out.alpha_composite(clipped)
        out.convert("RGB").save(path, "PNG", optimize=True)

