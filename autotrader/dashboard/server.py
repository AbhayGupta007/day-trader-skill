"""The dashboard's API (127.0.0.1 only). The page is served by web.py in front of this API.

  python -m autotrader.dashboard            # starts the tool and opens http://127.0.0.1:8766

GET  /api/state        everything the page shows
GET  /api/report       the last Claude session report (markdown)
POST /api/permission   {"trading": bool, "account": "demo"|"live", "confirm": "LIVE"}
POST /api/session      run a Claude session now
POST /api/emergency    emergency stop
POST /api/review       run Claude's self-review now
POST /api/cancel       {"symbol": "ETHUSDT"} cancel that coin's pending limit entry
POST /api/pace         {"pace": "normal"|"fast"} how often Claude looks
POST /api/strategy-limits {...} the owner's limits on Claude's strategies (clamped to bounds)
POST /api/strategy     {"name": ..., "action": "pause"|"resume"|"retire"} the owner's say over one strategy
POST /api/proposal     {"id": ..., "action": "approve"|"reject", "note": ...} a code change Claude proposed
POST requests must carry the page's token (header X-Token): other web pages
cannot press the buttons.
"""

import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler

from ..bot import controls, ledger, pending, pro, proposals, review, runner, strategies
from ..bot.skills import ROOT, tc as load_tc

TOKEN = secrets.token_hex(16)
MAX_BODY = 64_000


def read_jsonl(path, n):
    return pro.tail_jsonl(path, n)                 # reads only the end of the file


def live_requirements(tc):
    """What must be true before LIVE can be switched on. Returns a list of unmet items."""
    from ..bot import guard
    missing = ["the live trading path itself (live orders, enforced live limits): not built yet; until then the tool "
               "trades only the demo account"]
    if not (os.environ.get("BINANCE_API_KEY") or _env_file_has("BINANCE_API_KEY")):
        missing.append("live API keys (BINANCE_API_KEY / BINANCE_API_SECRET in .env, trading-only, no withdrawals)")
    prof = guard.limits().get("pro_trader", {})
    if "live" not in prof.get("allowed_modes", []):
        missing.append("the locked guard's pro_trader profile must allow live (a human edit + re-seal)")
    if not any(prof.get(k) is not None for k in ("max_loss_per_trade_pct", "daily_loss_limit_pct", "max_leverage")):
        missing.append("live risk limits (max loss per trade, daily loss limit, max leverage) in the guard profile")
    return missing


def _env_file_has(key):
    p = os.path.join(ROOT, ".env")
    if not os.path.exists(p):
        return False
    for line in open(p):
        k, _, v = line.strip().partition("=")
        if k.strip() == key and v.strip():
            return True
    return False


def make_handler(engine):
    tc = load_tc()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, default=str)).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            """Only answer requests addressed to this machine (blocks DNS-rebinding web pages)."""
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self):
            if not self._local():
                return self._send(403, {"error": "wrong host"})
            path = self.path.split("?")[0]
            if path == "/api/state":
                d = engine.get()
                st = pro.load_state(tc)
                pdir = pro.pdir(tc)
                d.update(
                    permission=pro.permission(tc),
                    practice=pro.practice_on(pro.cfg_of(tc), pro.permission(tc), tc),
                    live_missing=live_requirements(tc),
                    claude={"watch": st.get("watch", []), "next_check_at": st.get("next_check_at"),
                            "last_session_at": st.get("last_session_at"), "lessons": st.get("lessons", [])[-15:],
                            "start_equity": st.get("start_equity"), "start_btc": st.get("start_btc"),
                            "sessions": len(st.get("sessions", [])), "paused_until": st.get("paused_until")},
                    last_session=(read_jsonl(os.path.join(pdir, "journal.jsonl"), 1) or [None])[-1],
                    sessions=[{k: s.get(k) for k in ("ts", "reason", "summary", "actions", "results", "tools", "ideas",
                                                    "market_view", "seconds", "errors")}
                              for s in read_jsonl(os.path.join(pdir, "journal.jsonl"), 20)][::-1],
                    events=read_jsonl(os.path.join(pdir, "events.jsonl"), 150)[::-1],
                    equity=read_jsonl(os.path.join(pdir, "equity.jsonl"), 3000),
                    benchmark=tc.read_json(os.path.join(ROOT, "trader", "bot", "state.json"), {}) or {},
                    research=_research_summary(),
                    pending=pending.describe(pending.load(tc), tc.now_ms()),
                    track_record=ledger.load_scorecard(tc),
                    playbook=_read(os.path.join(pdir, "playbook.md")),
                    review={"last_at": st.get("last_review_at"), "verdicts": st.get("setup_verdicts", []),
                            "due": review.due(tc), "closed_since": len(ledger.read_outcomes(tc))
                            - st.get("review_closed_at", 0), "last": _last_review(pdir)},
                    tool_usage=tool_usage_tally(tc, pdir),
                    setup_tests=read_jsonl(os.path.join(pdir, "setup_tests.jsonl"), 12)[::-1],
                    controls=controls.load(tc),
                    strategies=strategies_view(tc),
                    proposals=[{k: p.get(k) for k in ("id", "ts", "title", "why", "status", "tests_passed", "test_output",
                                                      "note", "decided_at", "changes_tests")}
                               | {"files": [f["path"] for f in p["files"]],
                                  "diff": p.get("diff", "")[:60_000] if p.get("status") == "waiting" else ""}
                               for p in proposals.read_all(tc)[-20:]][::-1],
                    now=tc.now_ms(),
                )
                return self._send(200, d)
            if path == "/api/report":
                p = os.path.join(pro.pdir(tc), "last_report.md")
                return self._send(200, open(p).read() if os.path.exists(p) else "No session yet.", "text/plain; charset=utf-8")
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._local() or self.headers.get("X-Token") != TOKEN:
                return self._send(403, {"error": "bad token"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._send(400, {"error": "bad Content-Length"})
            if n < 0 or n > MAX_BODY:
                return self._send(413, {"error": f"request body over {MAX_BODY} bytes"})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError):
                return self._send(400, {"error": "the body is not valid JSON"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "the body must be a JSON object"})
            path = self.path.split("?")[0]
            if path == "/api/permission":
                account = body.get("account", pro.permission(tc)["account"])
                if account == "live":
                    if body.get("confirm") != "LIVE":
                        return self._send(400, {"error": "type LIVE to confirm switching to the live account"})
                    missing = live_requirements(tc)
                    if missing:
                        return self._send(400, {"error": "live is not ready", "missing": missing})
                return self._send(200, pro.set_permission(tc, trading=body.get("trading"), account=account,
                                                          manage_open=body.get("manage_open")))
            if path == "/api/session":
                if engine.get().get("claude_busy"):
                    return self._send(409, {"error": "Claude is already in a session"})
                threading.Thread(target=engine.run_claude, args=("you asked from the dashboard",), daemon=True).start()
                return self._send(200, {"started": True})
            if path == "/api/cancel":
                sym = tc.norm_symbol(str(body.get("symbol", "")))
                n = pending.cancel(sym, tc)
                pro.event(tc, "order", f"you cancelled {n} pending {sym} limit entr{'y' if n == 1 else 'ies'} from the dashboard")
                return self._send(200, {"cancelled": n})
            if path == "/api/review":
                if engine.get().get("claude_busy"):
                    return self._send(409, {"error": "Claude is busy; try again when it is done"})
                threading.Thread(target=engine.run_review, args=("you asked from the dashboard",), daemon=True).start()
                return self._send(200, {"started": True})
            if path == "/api/pace":
                try:
                    return self._send(200, engine.set_pace(body.get("pace")))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if path == "/api/strategy-limits":
                new, bad = controls.update_strategy_limits(tc, body.get("settings") or {})
                if bad:
                    return self._send(400, {"error": "; ".join(bad), "settings": new})
                pro.event(tc, "permission", "you changed the limits on Claude's strategies: "
                                            + ", ".join(f"{k}={v}" for k, v in (body.get("settings") or {}).items()))
                return self._send(200, {"settings": new})
            if path == "/api/strategy":
                name, act = str(body.get("name", "")), body.get("action")
                try:
                    if act in ("pause", "resume"):
                        return self._send(200, strategies.set_owner_pause(tc, name, act == "pause"))
                    if act == "retire":
                        return self._send(200, strategies.retire(tc, name, body.get("why") or "retired by the owner",
                                                                 by="the owner"))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(400, {"error": "action must be pause, resume or retire"})
            if path == "/api/proposal":
                try:
                    p = proposals.decide(tc, str(body.get("id")), body.get("action") == "approve", body.get("note") or "")
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"status": p["status"]})
            if path == "/api/emergency":
                return self._send(200, {"results": engine.emergency_stop()})
            return self._send(404, {"error": "not found"})

    return H


ALL_TOOLS = ["account", "quotes/clock", "chart", "looked at chart", "scanner", "news", "analyst", "whales",
             "patterns", "backtest", "pre-trade check", "track record", "entry check", "exit plan", "time machine", "knowledge", "research findings"]


def strategies_view(tc):
    """Claude's strategies (status, backtest, gate, live record), the runner's state and the owner's limits."""
    st = runner.load_state(tc)
    day = tc.utc_day(tc.now_ms())
    outs = ledger.read_outcomes(tc, runner.FOLDER)
    hold = tc.read_json(strategies._holdout_file(tc), None) or {}
    rows = strategies.view(tc)
    for r in rows:                                    # the owner sees the hidden holdout numbers; Claude never does
        last = (hold.get(r["name"]) or [None])[-1]
        r["holdout_last"] = {"ts": last["ts"], "passed": last["passed"],
                             "total": (last.get("result") or {}).get("total"),
                             "failures": (last.get("result") or {}).get("failures"),
                             "error": (last.get("result") or {}).get("error")} if last else None
    return {"list": rows, "open": list(st.get("open", {}).values()),
            "stopped_today": st.get("stopped_day") == day,
            "today_usdt": round(sum(o["pnl_usdt"] for o in outs if tc.utc_day(o["closed"]) == day), 2),
            "scorecard": ledger.load_scorecard(tc, runner.FOLDER),
            "recent": [{k: o.get(k) for k in ("symbol", "side", "setup_type", "how", "r", "pnl_usdt", "hours", "closed")}
                       for o in outs[-15:]][::-1],
            "gate": strategies.GATE, "holdout_gate": strategies.HOLDOUT_GATE, "holdout_share": strategies.HOLDOUT_SHARE,
            "bounds": {k: list(v) for k, v in controls.BOUNDS.items()}}


def tool_usage(sessions):
    """How often each tool was used across all of Claude's sessions (a chained command counts every tool in it)."""
    use = {t: {"tool": t, "calls": 0, "sessions": 0, "last": None} for t in ALL_TOOLS}
    for s in sessions:
        seen = set()
        for t in s.get("tools") or []:
            for label in str(t.get("tool", "")).split(" + "):
                u = use.setdefault(label, {"tool": label, "calls": 0, "sessions": 0, "last": None})
                u["calls"] += 1
                u["last"] = s.get("ts")
                seen.add(label)
        for label in seen:
            use[label]["sessions"] += 1
    return {"sessions": len(sessions), "tools": sorted(use.values(), key=lambda u: (-u["sessions"], -u["calls"], u["tool"]))}


def tool_usage_tally(tc, pdir):
    """The running tool tally (built once from the journal if it does not exist yet)."""
    p = os.path.join(pdir, "tool_usage.json")
    d = tc.read_json(p, None) or {"sessions": 0, "tools": {}}
    if not d["sessions"]:                            # not built yet: count from the journal without writing
        full = tool_usage(read_jsonl(os.path.join(pdir, "journal.jsonl"), 1_000_000))
        d = {"sessions": full["sessions"],
             "tools": {t["tool"]: {k: t[k] for k in ("calls", "sessions", "last")} for t in full["tools"] if t["calls"]}}
    use = {t: {"tool": t, "calls": 0, "sessions": 0, "last": None} for t in ALL_TOOLS}
    for k, v in d["tools"].items():
        use[k] = {"tool": k, **v}
    for k in AUTO_FED:
        use.setdefault(k, {"tool": k, "calls": 0, "sessions": 0, "last": None})["auto"] = AUTO_FED[k]
    for k in ("entry check", "exit plan", "time machine"):          # now inside the pre-trade check
        if k in use:
            use[k]["inside"] = "pre-trade check"
    return {"sessions": d["sessions"], "tools": sorted(use.values(), key=lambda u: (-u["sessions"], -u["calls"], u["tool"]))}


# what reaches Claude every session without it calling anything (engine overview or the session prompt)
AUTO_FED = {"scanner": "29-coin setups in every overview", "news": "latest headlines in every overview",
            "whales": "whale flow in every overview", "analyst": "crowding and funding in every overview",
            "patterns": "1h/4h patterns in every overview", "track record": "scorecard in every session",
            "research findings": "findings list in every session"}


def _read(p):
    return open(p).read() if os.path.exists(p) else None


def _last_review(pdir):
    r = read_jsonl(os.path.join(pdir, "reviews.jsonl"), 1)
    return {k: r[-1].get(k) for k in ("ts", "summary", "calibration", "closed_trades")} if r else None


def _research_summary():
    cards = os.path.join(ROOT, "autotrader", "knowledge", "cards.json")
    findings = []
    if os.path.exists(cards):
        findings = json.load(open(cards)).get("findings", [])
    reports = os.path.join(ROOT, "autotrader", "research", "sandbox", "reports")
    sessions = sorted(f for f in os.listdir(reports) if f.endswith(".md")) if os.path.isdir(reports) else []
    return {"findings": findings, "research_sessions": sessions[-5:]}


def shutdown_pending(tc):
    """Cancel resting limit entries: while the tool is off nobody would place the stop of a fill or enforce the
    expiry. A part that already filled stays, with its stop and target."""
    from ..bot import pending
    try:
        n = pending.cancel("*", tc)
    except Exception as e:  # noqa: BLE001
        msg = f"WARNING: could not cancel the resting limit entries ({e}); cancel them in the Binance app"
        pro.event(tc, "error", msg)
        return msg
    msg = (f"Cancelled {n} resting limit entr{'y' if n == 1 else 'ies'} (nobody protects fills while the tool is off)."
           if n else "No resting limit entries.")
    if n:
        pro.event(tc, "order", msg)
    return msg
