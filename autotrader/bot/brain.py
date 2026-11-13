"""The Claude brain: reviews the bot's proposed decision with the market
context, the measured strategy cards and the knowledge base.

Powers (by design, enforced in code, not only in the prompt):
  * it can FOLLOW, REDUCE (size_factor < 1) or VETO an entry
  * it can never increase a size, never block an exit, never pick a symbol or
    a strategy outside what the rules proposed
  * if Claude is unavailable, slow, or answers outside the schema, the bot
    falls back to the rules alone and says so

It runs through the Claude Code CLI in headless mode (`claude -p`) with every
tool disabled: it can only read the prompt and answer JSON.
"""

import json
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KNOWLEDGE = os.path.join(os.path.dirname(HERE), "knowledge")

SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["follow", "reduce", "veto"]},
        "size_factor": {"type": "number", "minimum": 0, "maximum": 1},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "reasoning": {"type": "string"},
        "risks": {"type": "array", "items": {"type": "string"}},
        "lesson": {"type": "string"},
    },
    "required": ["decision", "size_factor", "confidence", "reasoning", "risks"],
    "additionalProperties": False,
}

SYSTEM = """You are the risk reviewer of a slow, rules-based crypto trading bot.
Each day the rules propose one decision for BTC (buy to a target allocation, sell to cash, or hold).
Your job: read the evidence and either FOLLOW the rules, REDUCE the size of an entry, or VETO an entry.

Hard limits (the code enforces them; do not argue with them):
- You cannot increase any size. size_factor is between 0 and 1.
- You cannot block a sale/exit; for exits just explain.
- You cannot suggest other coins or strategies.

How to judge:
- The strategy (hold BTC above its 200-day average) is the only one that survived 5 years of honest
  backtesting after costs and India's 30% per-trade tax. Most textbook patterns tested as coin flips.
  Do not veto because of a candlestick or chart pattern alone.
- Good reasons to reduce or veto an entry: a hack, exchange outage, stablecoin depeg, a delisting
  or regulatory shock in the news; extreme crowding (very high funding, retail very long) right at entry;
  a breaker or data problem in the context.
- Ordinary volatility, scary headlines without substance, or a weak day are not reasons.
- When in doubt, FOLLOW: the rules were tested, your judgement was not.

Write `reasoning` in plain English for a beginner (at most 90 words). `risks`: 0-3 short items.
`lesson`: optional, one sentence worth remembering for future decisions."""


def available():
    return shutil.which("claude") is not None


def build_prompt(context):
    cards = os.path.join(KNOWLEDGE, "cards.json")
    findings = []
    if os.path.exists(cards):
        with open(cards) as fh:
            doc = json.load(fh)
        findings = doc.get("findings", [])
        alloc = doc.get("allocation_strategies", {}).get("results", [])
        context = dict(context, strategy_backtest=[r for r in alloc if r["name"].startswith("regime BTC")])
    return ("Measured findings from this project's backtests:\n- " + "\n- ".join(findings) +
            "\n\nToday's context and the rules' proposal (JSON):\n" + json.dumps(context, indent=1, default=str) +
            "\n\nAnswer with the JSON object only.")


def ask(context, timeout=240, model=None, runner=None):
    """Return (review dict, error or None). Never raises."""
    prompt = build_prompt(context)
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--tools", "",
           "--no-session-persistence", "--strict-mcp-config", "--system-prompt", SYSTEM]
    if model:
        cmd += ["--model", model]
    cmd.append(prompt)
    try:
        if runner is not None:
            out = runner(cmd)
        else:
            if not available():
                return None, "claude CLI not found"
            with tempfile.TemporaryDirectory() as empty:          # no project files, no CLAUDE.md
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=empty)
            if p.returncode != 0:
                return None, f"claude exited {p.returncode}: {(p.stderr or p.stdout)[:300]}"
            out = p.stdout
        return parse(out), None
    except subprocess.TimeoutExpired:
        return None, f"claude timed out after {timeout}s"
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        return None, f"unusable answer: {e}"
    except OSError as e:
        return None, f"could not run claude: {e}"


def parse(stdout):
    """Pull the structured answer out of the CLI's JSON envelope and validate it."""
    env = json.loads(stdout)
    if isinstance(env, dict) and env.get("is_error"):
        raise ValueError(f"claude reported an error: {str(env.get('result'))[:200]}")
    ans = env.get("structured_output") if isinstance(env, dict) else None
    if ans is None:
        res = env.get("result") if isinstance(env, dict) else env
        ans = json.loads(res) if isinstance(res, str) else res
    return validate(ans)


def validate(ans):
    if not isinstance(ans, dict):
        raise ValueError("answer is not an object")
    if ans.get("decision") not in ("follow", "reduce", "veto"):
        raise ValueError(f"bad decision {ans.get('decision')!r}")
    f = float(ans.get("size_factor", 1.0))
    if not 0.0 <= f <= 1.0:
        raise ValueError(f"size_factor {f} outside 0..1")
    if ans["decision"] == "veto":
        f = 0.0
    elif ans["decision"] == "follow":
        f = 1.0
    out = {"decision": ans["decision"], "size_factor": f, "confidence": ans.get("confidence", "low"),
           "reasoning": str(ans.get("reasoning", ""))[:1200], "risks": [str(r)[:200] for r in ans.get("risks", [])][:5],
           "lesson": str(ans.get("lesson", ""))[:300]}
    return out


def apply(review, action):
    """Apply a review to the rules' action. Exits and holds are never changed."""
    if review is None or action["kind"] != "buy":
        return action, "rules only" if review is None else "brain cannot change exits or holds"
    f = min(1.0, max(0.0, review["size_factor"]))
    if f >= 0.999:
        return action, "brain followed the rules"
    new = dict(action, value=action["value"] * f, brain_factor=f)
    if f <= 0.0 or new["value"] <= 0:
        new.update(kind="hold", value=0.0, note="brain vetoed the entry")
        return new, "brain vetoed the entry"
    return new, f"brain reduced the entry to {f:.0%}"
