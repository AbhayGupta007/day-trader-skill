"""Claude as the researcher: an agent session that forms hypotheses, writes
strategy files in the sandbox, tests them with the lab, and reports.

  python -m autotrader.bot research [--topic "..."]

Permissions (enforced by Claude Code, mode dontAsk = anything not listed is refused):
  read   autotrader/**, trader-*/**, the plan and README  (never .env, never trader/)
  write  autotrader/research/sandbox/** only
  run    autotrader/.venv/bin/python -m autotrader.research.lab ... only
No internet, no other commands, no MCP servers. The lab itself checks every
strategy file before running it and logs every test (multiple-testing bar).
Nothing it finds reaches the bot without passing the lab's gate AND a human.
"""

import json
import os
import subprocess
import time

from . import brain

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORTS = os.path.join(ROOT, "autotrader", "research", "sandbox", "reports")
LAB = "autotrader/.venv/bin/python -m autotrader.research.lab"

TOOLS = "Read,Bash,Write,Edit"
ALLOWED = [
    "Read(autotrader/**)", "Read(trader-*/**)", "Read(AUTONOMOUS_PLAN.md)", "Read(README.md)",
    f"Bash({LAB} *)",
    "Write(autotrader/research/sandbox/**)", "Edit(autotrader/research/sandbox/**)",
]
DENIED = ["Read(.env)", "Read(.env.*)", "Read(**/.env)", "Read(trader/**)", "Read(autotrader/bot/limits.locked.json)",
          "WebFetch", "WebSearch"]

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "tests": {"type": "array", "items": {
            "type": "object",
            "properties": {"hypothesis": {"type": "string"}, "file": {"type": "string"},
                           "result": {"type": "string"}, "passed_gate": {"type": "boolean"}},
            "required": ["hypothesis", "file", "result", "passed_gate"], "additionalProperties": False}},
        "best_candidate": {"type": "string"},
        "next_ideas": {"type": "array", "items": {"type": "string"}},
        "lessons": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "tests", "best_candidate", "next_ideas", "lessons"],
    "additionalProperties": False,
}

SYSTEM = f"""You are the research scientist of a crypto trading project. Your job: find strategies that make
money after costs AND India's 30% tax on every closing gain (no loss offset), measured honestly.

Start by running `{LAB} findings` and reading autotrader/knowledge/README.md, autotrader/knowledge/06-strategies.md
and autotrader/research/lab.py (the file formats). Templates: autotrader/research/sandbox/example_signal.py
(signal strategies, traded on 13 coins, spot and perps, 4h bars) and example_regime_short.py (daily allocation
strategies). Read autotrader/core.py, autotrader/indicators/core.py and autotrader/regime.py for the tools.

Method:
- Form a clear hypothesis with a reason it could work. Prefer LOW turnover: tax punishes every round trip.
- Write ONE strategy file per hypothesis in autotrader/research/sandbox/ (allowed imports: numpy, math,
  autotrader.indicators/patterns/core/regime). Choose parameters BEFORE testing, from reasoning, not by
  trying many values: every lab test raises the bar for all tests (Bonferroni over the whole log).
- Test with `{LAB} test-signal <file> [--symbols BTCUSDT] --note "<hypothesis>"` or
  `{LAB} test-allocation <file> [--universe long|all13] --note "..."`.
  test-signal sizes every trade at 1% risk to its stop: it measures timing quality, not returns vs holding.
  test-allocation measures real portfolio returns after tax. --universe long = BTC and ETH daily from 2017
  (includes the 2018 and 2022 bears); negative weights there are 1x perp shorts (allowed from Sept 2019 when
  the perps listed; real funding; 30% tax on each closing gain). --universe all13 = 13 coins, late 2021+, long only.
- At most 6 lab tests in this session. Fewer, better-reasoned tests beat many tweaks.
- A result counts only if the lab's gate says passes=true. Report failures honestly; they are useful.

You can only read the project, write in the sandbox and run the lab. Do not try anything else."""


def run(topic=None, timeout=3600, model=None, runner=None, reports=REPORTS):
    os.makedirs(reports, exist_ok=True)
    prompt = ("Research session. " + (f"Focus: {topic}. " if topic else
              "Focus: find anything that beats buying and holding BTC after tax, or that cuts drawdowns further "
              "without giving up return. One untested idea to consider first: the 200-day regime rule on BTC with "
              "a perp SHORT (instead of cash) while the regime is off. ") +
              "When done, answer with the JSON object only.")
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
           "--tools", TOOLS, "--allowedTools", *ALLOWED, "--disallowedTools", *DENIED,
           "--permission-mode", "dontAsk", "--strict-mcp-config", "--no-session-persistence",
           "--system-prompt", SYSTEM]
    if model:
        cmd += ["--model", model]
    cmd.append(prompt)
    t0 = time.time()
    if runner is not None:
        out, err = runner(cmd), None
    else:
        if not brain.available():
            return None, "claude CLI not found"
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ROOT)
        except subprocess.TimeoutExpired:
            return None, f"research session timed out after {timeout}s"
        out, err = p.stdout, (p.stderr if p.returncode else None)
    try:
        env = json.loads(out)
        ans = env.get("structured_output") or (json.loads(env["result"]) if isinstance(env.get("result"), str) else None)
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        return None, f"unusable answer ({e}); stderr: {(err or '')[:300]}"
    if not isinstance(ans, dict):
        return None, f"no structured answer; {str(env.get('result'))[:300]}"
    day = time.strftime("%Y-%m-%d", time.gmtime())
    ans["_meta"] = {"seconds": round(time.time() - t0), "turns": env.get("num_turns"), "topic": topic,
                    "cost_usd_if_api": env.get("total_cost_usd")}
    with open(os.path.join(reports, f"{day}.json"), "w") as fh:
        json.dump(ans, fh, indent=1)
    with open(os.path.join(reports, f"{day}.md"), "w") as fh:
        fh.write(render(ans, day))
    return ans, None


def render(ans, day):
    L = [f"# Research session {day}", "", ans["summary"], "", "## Tests", ""]
    for t in ans["tests"]:
        L.append(f"- **{'PASSED' if t['passed_gate'] else 'failed'}**: {t['hypothesis']} (`{t['file']}`): {t['result']}")
    L += ["", f"**Best candidate:** {ans['best_candidate']}", "", "## Next ideas", ""]
    L += [f"- {x}" for x in ans["next_ideas"]]
    L += ["", "## Lessons", ""] + [f"- {x}" for x in ans["lessons"]]
    m = ans.get("_meta", {})
    L += ["", f"_{m.get('seconds')}s, {m.get('turns')} turns._"]
    return "\n".join(L) + "\n"
