"""Strategy lifecycle: idea -> candidate -> paper -> live -> retired.

Every transition stores the evidence that justified it. Promotion to `live`
requires a human approval flag: the system cannot promote itself to real money.
"""

import json
import os
import sqlite3
import time

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.db")
STATES = ("idea", "candidate", "paper", "live", "retired")
ALLOWED = {
    "idea": {"candidate", "retired"},
    "candidate": {"paper", "idea", "retired"},
    "paper": {"live", "candidate", "retired"},
    "live": {"paper", "retired"},
    "retired": {"idea"},
}


class TransitionError(ValueError):
    pass


def _conn():
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS strategy_state(name TEXT, scope TEXT, state TEXT, updated REAL,"
              " PRIMARY KEY(name, scope))")
    c.execute("CREATE TABLE IF NOT EXISTS strategy_history(name TEXT, scope TEXT, frm TEXT, too TEXT, ts REAL,"
              " evidence TEXT)")
    return c


def get_state(name, scope="default"):
    with _conn() as c:
        row = c.execute("SELECT state FROM strategy_state WHERE name=? AND scope=?", (name, scope)).fetchone()
    return row[0] if row else "idea"


def transition(name, new, evidence, scope="default", human_approved=False):
    old = get_state(name, scope)
    if new == old:
        return old
    if new not in ALLOWED[old]:
        raise TransitionError(f"{name}: {old} -> {new} not allowed")
    if new == "live" and not human_approved:
        raise TransitionError(f"{name}: promotion to live needs explicit human approval")
    now = time.time()
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO strategy_state VALUES(?,?,?,?)", (name, scope, new, now))
        c.execute("INSERT INTO strategy_history VALUES(?,?,?,?,?,?)",
                  (name, scope, old, new, now, json.dumps(evidence, default=float)))
    return new


def all_states():
    with _conn() as c:
        return c.execute("SELECT name, scope, state, updated FROM strategy_state ORDER BY name").fetchall()
