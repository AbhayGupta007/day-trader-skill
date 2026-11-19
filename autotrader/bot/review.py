"""The self-review: Claude studies its own finished trades and rewrites its playbook.

  python -m autotrader.bot pro review         run one now (also: the dashboard's "Review now" button)

It runs by itself (from the dashboard engine) when enough new trades have finished:
  every `review_every_days` days if at least `review_min_trades` new trades finished, or as soon as
  `review_max_trades` new trades finished.

Claude gets every finished trade (with the market it was opened in, its stated odds and how it ended), the trades
still open, the scorecard, its current playbook and all its lessons. It may look at the charts of past trades,
re-run backtests and read the knowledge pages. It does NOT trade in a review.

It answers with:
  playbook      the full new playbook (markdown): what it trades, when, how it sizes, what it has dropped and why
  lessons       the cleaned list of lessons (merged, wrong ones removed) that replaces the old list
  setups        a verdict per setup type: conviction / keep_testing / drop, with the evidence
  trade_notes   per trade: idea_wrong / timing_wrong / management_error / bad_luck / good_trade, and a note
  calibration   how its stated chances compare with what happened, and the correction it will apply
  summary       plain English for the owner

Files (in trader/pro/): playbook.md (read by every trading session), reviews/<date>.md, reviews.jsonl,
lessons_archive.jsonl (old lessons are archived, never lost).
"""

import json
import os
import shutil
import time

from . import hindsight, ledger, lessons, pro
from .skills import tc as load_tc

SCHEMA = {
    "type": "object",
    "properties": {
        "playbook": {"type": "string"},
        "lessons": {"type": "array", "items": {
            "type": "object",
            "properties": {"text": {"type": "string"},
                           "supports": {"type": "array", "items": {"type": "string"}},
                           "contradicts": {"type": "array", "items": {"type": "string"}}},
            "required": ["text", "supports", "contradicts"], "additionalProperties": False}},
        "setups": {"type": "array", "items": {
            "type": "object",
            "properties": {"setup_type": {"type": "string"},
                           "verdict": {"type": "string", "enum": ["conviction", "keep_testing", "drop"]},
                           "conditions": {"type": "string"}, "evidence": {"type": "string"}},
            "required": ["setup_type", "verdict", "conditions", "evidence"], "additionalProperties": False}},
        "trade_notes": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "string"},
                           "verdict": {"type": "string", "enum": ["idea_wrong", "timing_wrong", "management_error",
                                                                  "bad_luck", "good_trade"]},
                           "note": {"type": "string"}},
            "required": ["id", "verdict", "note"], "additionalProperties": False}},
        "calibration": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["playbook", "lessons", "setups", "trade_notes", "calibration", "summary"],
    "additionalProperties": False,
}

SYSTEM = f"""You are a professional crypto trader doing your periodic review of your own trading journal, the way
good traders do every weekend. You do NOT trade in this session. Your trading sessions will read what you write here.

Tools (working directory = project root):
  {pro.PY} -m autotrader.bot.ledger --trades 50       your finished trades in detail
  {pro.PY} -m autotrader.bot.chart XRP --tf 1h --market perp --bars 120 --end "2026-11-13 18:00" --levels entry=1.022,stop=1.047,target=0.975
                                                   chart of a past trade (bars up to --end, UTC); then Read the PNG
  {pro.PY} -m autotrader.bot.setup_test ...           backtest a setup on years of history (--list for triggers)
  {pro.PY} -m autotrader.bot.patterns SOL --tf 4h     patterns on live bars
  autotrader/knowledge/*.md                        your reference library

What to do:
1. Go through the finished trades (look at the charts of the important ones: the biggest wins, the biggest losses and
   any that surprise you). For each, decide honestly: was the IDEA wrong, the TIMING wrong, the MANAGEMENT wrong
   (stop too tight, closed too early, held too long), or was it a sound trade that lost to normal BAD LUCK
   (or a GOOD TRADE that won for the right reasons)? Losing trades are not automatically mistakes.
   `how` says how each trade ended: stop, target, "closed by Claude" (your own decision), or "closed by owner
   (emergency stop)": those were closed by the account owner, not by you, so they say nothing about your exit
   management; judge only the idea and the entry (chart what the price did afterwards).
   `management` lists your decision on the trade in each session while it was open (keep / adjust / close, whether
   you still believed the idea, how it stood then). Judge those too: did you hold losers too long or close winners
   too early? Did keeping trades past their time limit pay?
This demo account is practice for live trading: everything you conclude here prepares the move to real money.
Trades are labelled "conviction" (would be taken live) or "test" (taken to learn whether a setup works); risk_pct is
the loss at the stop as % of equity (the plan: about 0.5% for tests, 0.5-1% for conviction).
Your playbook's filters (minimum probability, dropped setups, stacking limits) govern CONVICTION trades only. In demo,
test trades may still try dropped or untested setups so they gather real results: do not write rules that forbid test
trades; instead list in the playbook which setups most need more test trades and in which conditions.

2. Judge each setup type: `conviction` (enough evidence that it pays, in which conditions), `keep_testing`
   (not enough trades yet or mixed), or `drop` (clearly loses). Be careful with small numbers: fewer than about
   15 trades of a type is weak evidence; use backtests (setup_test) to add evidence. Say in which market conditions
   (BTC trend, the coin's structure) a setup works or fails: the record stores the market each trade was opened in.
3. Stacking: overlapping trades in the same direction are one market call (see "independent market calls" and
   "by stacking"). Judge whether stacking several same-direction trades helped or hurt, and set a rule for it.
4. Sizing: did trades risk what the plan says (risk_pct: about 0.5% for tests, 0.5-1% for conviction)? Note any
   drift. Calibration: compare the chances you stated with how often targets were really hit; write the correction you
   will apply (e.g. "my 45% calls hit 30%: subtract about 10 points").
5. Rewrite the PLAYBOOK from scratch (markdown, at most about 600 words): the setups you trade with conviction and
   exactly when; what you are still testing; what you dropped and why; how you size and place stops; the
   calibration correction; and the mistakes you will avoid. It must follow from the evidence, not from hope.
6. Clean your LESSONS: merge duplicates, remove lessons the results contradict, keep at most 20 short ones. Each
   lesson is a hypothesis until trades prove it: for each, list the ids of the trades that SUPPORT it and that
   CONTRADICT it (ids from your finished trades, your strategies' trades, or the skipped ideas followed in
   hindsight). Be honest: a trade that went against the lesson belongs in `contradicts`. The tool checks every id
   (unknown ids are dropped) and marks a lesson "established" only with 3+ supporting trades and at least twice as
   many for as against; one with 3+ against and more against than for is "disproved" and archived. Like the
   playbook, lessons must not forbid test trades: write thresholds and bans as filters for conviction trades
   (e.g. "conviction trades need EV above +0.1R"), not as rules for every trade.
`summary`: plain English for the account owner (at most 200 words): what worked, what did not, what changes."""


def _due(st, cfg, n_closed, now):
    since = n_closed - st.get("review_closed_at", 0)
    age_days = (now - st.get("last_review_at", 0)) / 86_400_000
    if since >= cfg["review_max_trades"]:
        return f"{since} new finished trades"
    if since >= cfg["review_min_trades"] and age_days >= cfg["review_every_days"]:
        return f"weekly review ({since} new finished trades)"
    return None


def due(tc=None):
    tc = tc or load_tc()
    if pro.paused(pro.load_state(tc), tc.now_ms()):
        return None
    outs = ledger.read_outcomes(tc)
    return _due(pro.load_state(tc), pro.cfg_of(tc), len(outs), tc.now_ms())


def run_review(reason="manual", runner=None):
    tc = load_tc()
    os.makedirs(pro.pdir(tc), exist_ok=True)
    try:
        lock = pro.claude_lock(tc)
    except pro.Busy as e:
        pro.event(tc, "error", f"review skipped: {e}")
        return {"ts": tc.now_ms(), "reason": reason, "errors": [str(e)]}
    try:
        return _run_review(tc, reason, runner)
    finally:
        lock.close()


def _run_review(tc, reason, runner):
    cfg = pro.cfg_of(tc)
    st = pro.load_state(tc)
    now = tc.now_ms()
    pd = pro.pdir(tc)
    pro.event(tc, "review", f"Claude self-review started: {reason}")
    rec = {"ts": now, "reason": reason, "errors": []}
    try:
        ledger.update(tc, on_close=lambda o: pro.event(tc, "closed", pro.ledger_line(o)))
    except Exception as e:  # noqa: BLE001
        rec["errors"].append(f"ledger: {e}")
    outs = ledger.read_outcomes(tc)
    done = {o["id"] for o in outs}
    still_open = [t for t in ledger.read_jsonl(ledger._path(tc, "trades.jsonl")) if ledger.trade_id(t) not in done]
    from . import hindsight
    sc = ledger.scorecard(outs, len(still_open), hindsight.read_rows(tc))
    playbook_p = os.path.join(pd, "playbook.md")
    playbook = open(playbook_p).read() if os.path.exists(playbook_p) else "(no playbook yet: this is your first review)"
    past = ledger.read_jsonl(os.path.join(pd, "reviews.jsonl"))[-3:]
    FULL = 60
    older = max(0, len(outs) - FULL)
    shown = outs[-FULL:]
    prompt = (f"Self-review. Time: {tc.fmt_ms(now)}. Why: {reason}.\n\n"
              f"Scorecard:\n{ledger.render(sc)}\n\n"
              f"Every finished trade (oldest first; r = result in multiples of the planned risk; how = stop/target/"
              f"closed early; context = the market when it was opened)"
              + (f" - the last {FULL} in full; the {older} older ones are counted in the scorecard above "
                 f"(`ledger --trades N` lists them)" if older else "")
              + f":\n{json.dumps(shown, indent=1, default=str)}\n\n"
              f"Trades still open: {json.dumps(still_open, default=str)}\n\n"
              f"Your current playbook:\n{playbook}\n\n"
              f"Your lessons so far, with their evidence (trade ids): "
              f"{json.dumps([{k: l.get(k) for k in ('lesson', 'status', 'supports', 'contradicts')} for l in lessons.refresh(tc, st.get('lessons', []))])}\n\n"
              f"Skipped ideas followed in hindsight (id, coin, side, skip reason, outcome, R; usable as evidence): "
              f"{json.dumps([[h['id'], h['symbol'], h['side'], h.get('skip_reason'), h['status'], h.get('r')] for h in hindsight.read_rows(tc)[-80:]])}\n\n"
              f"Your last reviews' summaries: {json.dumps([p.get('summary') for p in past])}\n\n"
              f"Your own strategies (code that trades by itself; judge them too, retire the ones that do not work "
              f"live with `strategies retire NAME --why ...`):\n{_strategies_text(tc)}\n\n"
              "Do the review with the tools, then answer with the JSON object only.")
    allowed = ["Read(autotrader/**)", "Read(trader-*/**)", "Read(trader/pro/charts/**)",
               f"Bash({pro.PY} -m autotrader.bot.chart *)", f"Bash({pro.PY} -m autotrader.bot.ledger *)",
               f"Bash({pro.PY} -m autotrader.bot.setup_test *)", f"Bash({pro.PY} -m autotrader.bot.patterns *)",
               f"Bash({pro.PY} -m autotrader.bot.strategies list)", f"Bash({pro.PY} -m autotrader.bot.strategies show *)",
               f"Bash({pro.PY} -m autotrader.bot.strategies backtest *)",
               f"Bash({pro.PY} -m autotrader.bot.strategies retire *)", "Read(trader/pro/strategies/*.py)",
               f"Bash({pro.PY} -m autotrader.research.lab findings)"]
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(SCHEMA),
           "--tools", "Read,Bash", "--allowedTools", *allowed, "--disallowedTools", *pro.DENIED,
           "--permission-mode", "dontAsk", "--strict-mcp-config", "--no-session-persistence", "--system-prompt", SYSTEM]
    if cfg.get("model"):
        cmd += ["--model", cfg["model"]]
    cmd.append(prompt)
    t0 = time.time()
    out = None

    def on_tool(label, detail):
        pro.event(tc, "tool", f"Review used {label}", detail=str(detail)[:300])

    try:
        if runner is not None:
            out = runner(cmd)
        else:
            if not shutil.which("claude"):
                raise RuntimeError("claude CLI not found")
            out = pro._stream_claude(cmd, dict(os.environ, TRADER_DIR=pd), cfg["review_timeout_s"], on_tool)
        ans, tools, _ = pro.parse_stream(out, on_tool if runner is not None else None)
        if not isinstance(ans, dict):
            raise ValueError("no structured answer")
    except Exception as e:  # noqa: BLE001
        rec["errors"].append(f"review failed: {e}")
        st = pro.load_state(tc)
        if not pro.note_limit(tc, st, f"{e} {(out or '')[-2000:] if isinstance(out, str) else ''}", now, "self-review"):
            pro.event(tc, "error", f"Claude self-review failed: {e}")
        st["last_review_attempt_at"] = now
        pro.save_state(tc, st)
        return rec
    rec.update(seconds=round(time.time() - t0), tools=tools, closed_trades=len(outs), **ans)
    apply(tc, st, ans, now, len(outs))
    with open(os.path.join(pd, "reviews.jsonl"), "a") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")
    _report(tc, rec, sc)
    pro.event(tc, "review", f"Self-review done ({rec['seconds']}s): playbook rewritten, "
              f"{len(ans['lessons'])} lessons kept, verdicts: "
              + (", ".join(f"{s['setup_type']} {s['verdict']}" for s in ans["setups"]) or "none"))
    return rec


def _strategies_text(tc):
    try:
        from . import strategies
        from .runner import FOLDER
        sc = ledger.load_scorecard(tc, FOLDER)
        return strategies.summary_text(tc) + (f"\nTheir live trades: {ledger.render(sc)}" if sc["closed"] else "")
    except Exception as e:  # noqa: BLE001
        return f"(unavailable: {e})"


def apply(tc, st, ans, now, n_closed):
    """Write the playbook, replace the lessons (archiving the old ones) and remember the setup verdicts."""
    pd = pro.pdir(tc)
    with open(os.path.join(pd, "playbook.md"), "w") as fh:
        fh.write(f"<!-- written by the self-review on {tc.fmt_ms(now)} from {n_closed} finished trades -->\n")
        fh.write(ans["playbook"].strip() + "\n")
    lessons.archive(tc, st.get("lessons", []), now)
    ids = lessons.valid_ids(tc)
    new = [lessons.make(x["text"], x.get("supports"), x.get("contradicts"), ids, now) for x in ans["lessons"]]
    gone = [l for l in new if l["status"] == "disproved"]
    if gone:
        lessons.archive(tc, gone, now)
    st["lessons"] = [l for l in new if l["status"] != "disproved"][:lessons.MAX_LESSONS]
    st["setup_verdicts"] = ans["setups"]
    st["last_review_at"] = now
    st["review_closed_at"] = n_closed
    pro.save_state(tc, st)


def _report(tc, rec, sc):
    d = os.path.join(pro.pdir(tc), "reviews")
    os.makedirs(d, exist_ok=True)
    L = [f"# Self-review {tc.fmt_ms(rec['ts'])}", "", f"**Why:** {rec['reason']}  ", f"**Took:** {rec['seconds']}s, "
         f"{len(rec.get('tools', []))} tool calls, {rec['closed_trades']} finished trades", "", "## Summary", "",
         rec["summary"], "", "## Scorecard", "", "```", ledger.render(sc), "```", "", "## Setup verdicts", ""]
    for s in rec["setups"]:
        L.append(f"- **{s['setup_type']}: {s['verdict']}** ({s['conditions']}): {s['evidence']}")
    L += ["", "## Calibration", "", rec["calibration"], "", "## Trades", ""]
    for n in rec["trade_notes"]:
        L.append(f"- `{n['id']}` **{n['verdict']}**: {n['note']}")
    L += ["", "## Lessons", ""] + [f"- {x['text']} (for: {len(x.get('supports', []))}, against: "
                                    f"{len(x.get('contradicts', []))})" for x in rec["lessons"]]
    L += ["", "## New playbook", "", rec["playbook"]]
    txt = "\n".join(L) + "\n"
    with open(os.path.join(d, time.strftime("%Y-%m-%d_%H%M", time.gmtime(rec["ts"] / 1000)) + ".md"), "w") as fh:
        fh.write(txt)
    with open(os.path.join(pro.pdir(tc), "last_review.md"), "w") as fh:
        fh.write(txt)
