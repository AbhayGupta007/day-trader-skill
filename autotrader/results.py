"""SQLite log of every backtest run, so results are never lost or cherry-picked.

`n_trials` per strategy family is what the multiple-testing penalty will use:
the more variants tried, the higher the bar a result must clear.
"""

import json
import os
import sqlite3
import time

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.db")


def _conn():
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS runs(
        id INTEGER PRIMARY KEY, ts REAL, kind TEXT, strategy TEXT, params TEXT, market TEXT,
        symbol TEXT, interval TEXT, start_t INTEGER, end_t INTEGER, metrics TEXT)""")
    return c


def log_run(kind, strategy, params, market, symbol, interval, start_t, end_t, metrics):
    with _conn() as c:
        c.execute("INSERT INTO runs(ts,kind,strategy,params,market,symbol,interval,start_t,end_t,metrics)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (time.time(), kind, strategy, json.dumps(params, sort_keys=True), market, symbol,
                   interval, int(start_t), int(end_t), json.dumps(metrics, default=float)))


def n_trials(strategy):
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM runs WHERE strategy=?", (strategy,)).fetchone()[0]


def recent(limit=20):
    with _conn() as c:
        return c.execute("SELECT id,kind,strategy,params,market,symbol,interval,metrics FROM runs"
                         " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
