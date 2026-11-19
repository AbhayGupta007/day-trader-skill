"""Lessons are hypotheses until the trades prove them.

Each lesson carries its evidence: the ids of finished trades (Claude's own, its strategies', or skipped ideas
followed in hindsight) that SUPPORT it and that CONTRADICT it. The self-review links the evidence; this code
checks every id against the real records (an id that does not exist is dropped, so evidence cannot be invented)
and sets the status by rule:
  established   at least MIN_SUPPORT supporting trades, and at least twice as many as contradicting ones
  disproved     at least MIN_SUPPORT contradicting trades, and more than supporting ones (archived, no longer shown)
  hypothesis    everything else: shown to Claude as an idea to test, never as a reason by itself to skip a trade
A new lesson from a trading session starts as a hypothesis with no evidence.
"""

import json
import os

MIN_SUPPORT = 3
MAX_LESSONS = 25


def valid_ids(tc):
    from . import hindsight, ledger
    from .runner import FOLDER
    ids = {o["id"] for o in ledger.read_outcomes(tc)} | {o["id"] for o in ledger.read_outcomes(tc, FOLDER)}
    return ids | {r["id"] for r in hindsight.read_rows(tc)}


def status_of(supports, contradicts):
    s, c = len(supports), len(contradicts)
    if c >= MIN_SUPPORT and c > s:
        return "disproved"
    if s >= MIN_SUPPORT and s >= 2 * c:
        return "established"
    return "hypothesis"


def make(text, supports=(), contradicts=(), ids=None, now=0, source="review"):
    """One lesson record, with only real trade ids kept."""
    keep = (lambda xs: sorted({x for x in xs if x in ids})) if ids is not None else (lambda xs: sorted(set(xs)))
    sup, con = keep(supports or []), keep(contradicts or [])
    return {"ts": now, "lesson": str(text)[:300], "from": source, "supports": sup, "contradicts": con,
            "status": status_of(sup, con),
            "dropped_ids": len(set(supports or []) - set(sup)) + len(set(contradicts or []) - set(con))}


def refresh(tc, lessons):
    """Re-check the evidence of stored lessons (old lessons without evidence become hypotheses)."""
    ids = valid_ids(tc)
    return [make(l.get("lesson", ""), l.get("supports", []), l.get("contradicts", []), ids, l.get("ts", 0),
                 l.get("from", "session")) for l in lessons]


def split(lessons):
    est = [l for l in lessons if l.get("status") == "established"]
    hyp = [l for l in lessons if l.get("status", "hypothesis") == "hypothesis"]
    return est, hyp


def prompt_text(lessons):
    est, hyp = split(lessons)
    L = []
    if est:
        L.append("Established lessons (backed by your trades; follow them unless today's evidence clearly differs):")
        L += [f"- {l['lesson']} [{len(l['supports'])} trades for, {len(l['contradicts'])} against]" for l in est]
    if hyp:
        L.append("Unproven hypotheses (ideas to test; not yet backed by enough trades, so never by themselves a "
                 "reason to skip a trade):")
        L += [f"- {l['lesson']} [{len(l.get('supports', []))} for, {len(l.get('contradicts', []))} against]"
              for l in hyp[-15:]]
    return "\n".join(L) or "No lessons yet."


def archive(tc, lessons, now):
    from .pro import pdir
    with open(os.path.join(pdir(tc), "lessons_archive.jsonl"), "a") as fh:
        for l in lessons:
            fh.write(json.dumps({**l, "archived": now}) + "\n")
