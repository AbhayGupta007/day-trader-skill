from pathlib import Path

from PIL import Image

from autotrader.bot import chart


class FakeMarket:
    @staticmethod
    def norm_symbol(symbol):
        return symbol if symbol.endswith("USDT") else symbol + "USDT"

    @staticmethod
    def px(value):
        return f"{value:.2f}"

    @staticmethod
    def tpath(name):
        return name

    @staticmethod
    def klines(symbol, interval, limit, market, end=None):
        rows = []
        for i in range(80):
            close = 100 + i * 0.15 + (i % 5 - 2) * 0.2
            rows.append({"t": 1_700_000_000_000 + i * 3_600_000, "o": close - 0.2,
                         "h": close + 0.8, "l": close - 0.7, "c": close, "v": 100 + i})
        return rows


def test_pillow_chart_renderer_writes_a_real_png(monkeypatch, tmp_path):
    monkeypatch.setattr(chart, "load_tc", lambda: FakeMarket())
    path = chart.render("BTC", "1h", 60, "perp", out_dir=str(tmp_path),
                        levels=[(102.0, "entry", "#7a5af8")])
    with Image.open(path) as image:
        assert image.format == "PNG"
        assert image.size == (1300, 700)


def test_project_has_no_old_plotting_framework_dependency_or_imports():
    root = Path(__file__).parents[1]
    sources = [root / "requirements.txt", *root.rglob("*.py")]
    forbidden = "matplot" + "lib"
    for source in sources:
        if ".venv" not in source.parts:
            assert forbidden not in source.read_text().lower(), source
