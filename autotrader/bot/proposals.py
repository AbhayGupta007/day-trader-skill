"""Code changes Claude proposes to the tool itself. Claude proposes; the owner approves on the dashboard.

How Claude proposes a change:
  1. write the complete new version of each file it wants to change (or add) under
       trader/pro/proposals/drafts/<draft>/<path in the repo>      e.g. drafts/better_scan/trader-scanner/scan.py
  2. python -m autotrader.bot.proposals submit <draft> --title "..." --why "..."
The tool then checks the paths, builds the diff, copies the code base to a temporary folder, applies the change
there and runs the whole test suite. The proposal waits on the dashboard with its diff and test result; nothing in
the real code changes until the owner clicks Approve (and it only applies if the files have not changed since).
After approval the dashboard must be restarted to load the new code.

  python -m autotrader.bot.proposals list

Never changeable this way: the locked guard and its limits, the order executor and limit entries, the Binance
client and the shared data/key loader, the strategy sandbox and its gate, the owner's controls; also what limits
and judges Claude (its session permissions and rules, the self-review, the strategy runner, the trade ledger and
hindsight records, the lesson evidence and decay checks), the dashboard's engine, page server and API, this file,
secrets, git internals and the runtime data folder. A proposal that changes test files is flagged for the owner.
"""

import argparse
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from .skills import ROOT, tc as load_tc

PROTECTED = {
    "autotrader/bot/guard.py", "autotrader/bot/limits.locked.json", "autotrader/bot/guard.sha256",
    "autotrader/bot/pro_exec.py", "autotrader/bot/pending.py", "trader-broker/ticket.py",
    "autotrader/bot/strategy_sandbox.py", "autotrader/bot/strategies.py", "autotrader/bot/controls.py",
    "autotrader/bot/proposals.py", "autotrader/dashboard/server.py",
    # what limits and judges Claude: its permissions and rules, the owner's limits in force, the trade records,
    # the evidence and decay checks, the watchdog and emergency stop, the local-only page server
    "autotrader/bot/pro.py", "autotrader/bot/review.py", "autotrader/bot/runner.py", "autotrader/bot/decay.py",
    "autotrader/bot/lessons.py", "autotrader/bot/ledger.py", "autotrader/bot/hindsight.py",
    "autotrader/dashboard/engine.py", "autotrader/dashboard/web.py", "autotrader/bot/skills.py",
    "trader-common/tc.py",
    # code that runs on import (it could change any module at run time)
    "autotrader/__init__.py", "autotrader/bot/__init__.py", "autotrader/dashboard/__init__.py",
    "autotrader/__main__.py", "autotrader/bot/__main__.py", "autotrader/dashboard/__main__.py", "conftest.py",
    "autotrader/tests/conftest.py", "tests/conftest.py",
}
PROTECTED_PREFIX = (".git/", "trader/", ".env", "autotrader/.venv/")
TEST_TIMEOUT = 900


def pdir(tc):
    from .pro import pdir as p
    d = os.path.join(p(tc), "proposals")
    os.makedirs(os.path.join(d, "drafts"), exist_ok=True)
    return d


def read_all(tc):
    return tc.read_json(os.path.join(pdir(tc), "proposals.json"), None) or []


def save_all(tc, rows):
    tc.write_json(os.path.join(pdir(tc), "proposals.json"), rows)


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16] if text is not None else None


def path_problem(rel):
    rel = rel.replace(os.sep, "/")
    if rel.startswith("/") or ".." in rel.split("/"):
        return f"{rel}: outside the code base"
    if rel in PROTECTED or rel.startswith(PROTECTED_PREFIX) or os.path.basename(rel).startswith(".env"):
        return f"{rel}: protected (the safety layer cannot be changed by Claude)"
    if "__pycache__" in rel or rel.endswith(".pyc"):
        return f"{rel}: a cache file"
    return None


def collect(draft_dir):
    files = {}
    for base, _, names in os.walk(draft_dir):
        for n in names:
            full = os.path.join(base, n)
            files[os.path.relpath(full, draft_dir).replace(os.sep, "/")] = open(full).read()
    return files


def run_tests(changes):
    """Copy the code base, apply the change there, run the test suite. Returns (passed, last lines of output)."""
    tmp = tempfile.mkdtemp(prefix="claude-proposal-")
    try:
        dst = os.path.join(tmp, "repo")
        shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", ".venv", "trader", "__pycache__",
                                                                 ".pytest_cache", ".env"))
        for rel, text in changes.items():
            p = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write(text)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BINANCE", "CLAUDE_CODE_OAUTH"))}
        env["TRADER_DIR"] = os.path.join(tmp, "trader")
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=dst, env=env,
                           capture_output=True, text=True, timeout=TEST_TIMEOUT)
        out = (r.stdout + r.stderr).strip().splitlines()
        return r.returncode == 0, "\n".join(out[-40:])
    except subprocess.TimeoutExpired:
        return False, f"the tests took longer than {TEST_TIMEOUT}s"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def submit(tc, draft, title, why):
    draft_dir = os.path.join(pdir(tc), "drafts", draft)
    if not draft or "/" in draft or ".." in draft or not os.path.isdir(draft_dir):
        return {"ok": False, "why": f"no draft folder trader/pro/proposals/drafts/{draft}/"}
    if len((title or "").strip()) < 5 or len((why or "").strip()) < 20:
        return {"ok": False, "why": "give a --title and a --why (what it changes and why it is better)"}
    changes = collect(draft_dir)
    if not changes:
        return {"ok": False, "why": "the draft folder is empty"}
    bad = [p for p in (path_problem(r) for r in changes) if p]
    if bad:
        return {"ok": False, "why": "; ".join(bad)}
    files, diff = [], []
    for rel, new in sorted(changes.items()):
        p = os.path.join(ROOT, rel)
        old = open(p).read() if os.path.exists(p) else None
        if old == new:
            continue
        files.append({"path": rel, "base_hash": _sha(old), "new": new, "added": old is None})
        diff += difflib.unified_diff((old or "").splitlines(True), new.splitlines(True),
                                     fromfile=f"a/{rel}" if old is not None else "/dev/null", tofile=f"b/{rel}")
    if not files:
        return {"ok": False, "why": "the draft is identical to the current code"}
    passed, output = run_tests({f["path"]: f["new"] for f in files})
    touches_tests = [f["path"] for f in files if "/tests/" in "/" + f["path"] or os.path.basename(f["path"]).startswith("test_")
                     or f["path"].endswith("conftest.py")]
    pid = f"p{int(time.time() * 1000)}"
    with _lock(tc):
        rows = read_all(tc)
        rows.append({"id": pid, "ts": tc.now_ms(), "title": title.strip()[:120], "why": why.strip()[:2000],
                     "files": files, "diff": "".join(diff)[:200_000], "tests_passed": passed, "test_output": output,
                     "changes_tests": touches_tests, "status": "waiting"})
        save_all(tc, rows)
    shutil.rmtree(draft_dir, ignore_errors=True)
    from .pro import event
    event(tc, "proposal", f"Claude proposed a code change: {title.strip()[:100]} "
                          f"({len(files)} file(s), tests {'pass' if passed else 'FAIL'}); waiting for your approval")
    return {"ok": True, "id": pid, "tests_passed": passed, "files": [f["path"] for f in files],
            "note": "waiting for the owner's approval on the dashboard" + ("" if passed else
                    "; the tests FAIL, so it will most likely be rejected: fix it and submit again")}


class _lock:
    def __init__(self, tc):
        self.path = os.path.join(pdir(tc), "proposals.lock")

    def __enter__(self):
        import fcntl
        self.fh = open(self.path, "w")
        fcntl.flock(self.fh, fcntl.LOCK_EX)

    def __exit__(self, *exc):
        self.fh.close()


def decide(tc, pid, approve, note=""):
    with _lock(tc):
        return _decide(tc, pid, approve, note)


def _decide(tc, pid, approve, note=""):
    rows = read_all(tc)
    p = next((r for r in rows if r["id"] == pid), None)
    if not p:
        raise ValueError(f"no proposal {pid}")
    if p["status"] != "waiting":
        raise ValueError(f"proposal {pid} is already {p['status']}")
    from .pro import event
    if approve:
        for f in p["files"]:
            if path_problem(f["path"]):
                raise ValueError(path_problem(f["path"]))
            cur = os.path.join(ROOT, f["path"])
            now_hash = _sha(open(cur).read()) if os.path.exists(cur) else None
            if now_hash != f["base_hash"]:
                raise ValueError(f"{f['path']} changed after the proposal was made: ask Claude to propose it again")
        for f in p["files"]:
            cur = os.path.join(ROOT, f["path"])
            os.makedirs(os.path.dirname(cur), exist_ok=True)
            with open(cur, "w") as fh:
                fh.write(f["new"])
        p["status"] = "approved"
        event(tc, "proposal", f"you approved code change {pid}: {p['title']}. Restart the dashboard to load it.")
    else:
        p["status"] = "rejected"
        event(tc, "proposal", f"you rejected code change {pid}: {p['title']}" + (f" ({note})" if note else ""))
    p.update(decided_at=tc.now_ms(), note=(note or "")[:500])
    save_all(tc, rows)
    return p


def summary_text(tc, n=8):
    rows = read_all(tc)[-n:]
    if not rows:
        return "No code proposals yet."
    return "\n".join(f"- {r['id']} [{r['status']}] {r['title']} (tests {'pass' if r['tests_passed'] else 'FAIL'})"
                     + (f"; owner's note: {r['note']}" if r.get("note") else "") for r in rows)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["submit", "list"])
    p.add_argument("draft", nargs="?")
    p.add_argument("--title", default="")
    p.add_argument("--why", default="")
    a = p.parse_args(argv)
    tc = load_tc()
    if a.cmd == "list":
        print(summary_text(tc, 20))
    else:
        print(json.dumps(submit(tc, a.draft, a.title, a.why), indent=1))


if __name__ == "__main__":
    main()
