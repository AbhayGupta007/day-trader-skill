import argparse

from .server import serve

p = argparse.ArgumentParser(prog="python -m autotrader.dashboard")
p.add_argument("--port", type=int, default=8765)
p.add_argument("--no-browser", action="store_true")
a = p.parse_args()
serve(a.port, open_browser=not a.no_browser)
