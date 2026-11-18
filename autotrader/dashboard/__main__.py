"""python -m autotrader.dashboard  ->  starts the tool and opens http://127.0.0.1:8766"""
import argparse

from .web import serve


def main():
    parser = argparse.ArgumentParser(prog="python -m autotrader.dashboard")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    serve(args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
