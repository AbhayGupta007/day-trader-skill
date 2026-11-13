"""Load a script from a skill folder (the folder names have hyphens)."""

import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(folder, name):
    path = os.path.join(ROOT, folder, name + ".py")
    spec = importlib.util.spec_from_file_location("trader_" + folder.replace("-", "_") + "_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def bars(closes, start=1_794_441_600_000, step=300_000, spread=0.001, vol=100.0):
    """Synthetic bars: open = previous close, high/low a small spread around."""
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append({"t": start + i * step, "o": o, "h": max(o, c) * (1 + spread), "l": min(o, c) * (1 - spread),
                    "c": c, "v": vol, "qv": vol * c})
        prev = c
    return out
