"""Load the 11 trader skills (and their shared trader-common) as modules, so
the bot calls exactly the code a human runs by hand."""

import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CACHE = {}

SKILLS = {
    "scanner": ("trader-scanner", "scan"),
    "news": ("trader-news", "news"),
    "entry": ("trader-entry", "entry"),
    "exit": ("trader-exit", "exit"),
    "timemachine": ("trader-timemachine", "timemachine"),
    "budget": ("trader-budget", "size"),
    "risk": ("trader-risk", "check"),
    "broker": ("trader-broker", "ticket"),
    "alerts": ("trader-alerts", "alerts"),
    "analyst": ("trader-analyst", "structure"),
    "whales": ("trader-whales", "whales"),
}


def _load(folder, name):
    key = (folder, name)
    if key not in _CACHE:
        path = os.path.join(ROOT, folder, name + ".py")
        spec = importlib.util.spec_from_file_location(f"skill_{folder.replace('-', '_')}_{name}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CACHE[key] = mod
    return _CACHE[key]


def tc():
    common = os.path.join(ROOT, "trader-common")
    if common not in sys.path:
        sys.path.insert(0, common)
    import tc as mod  # noqa: PLC0415  the same module object the skills import
    return mod


def skill(name):
    folder, mod = SKILLS[name]
    tc()
    return _load(folder, mod)
