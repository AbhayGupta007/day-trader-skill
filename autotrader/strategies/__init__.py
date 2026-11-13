from .baseline import donchian_breakout, ema_cross, rsi2_reversion  # noqa: F401
from .library import STRATEGIES

REGISTRY = {name: v[0] for name, v in STRATEGIES.items()}
GRIDS = {name: v[3] for name, v in STRATEGIES.items()}
META = {name: {"family": v[1], "hypothesis": v[2]} for name, v in STRATEGIES.items()}
