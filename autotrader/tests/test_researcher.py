import json
import os

import pytest

from autotrader.bot import researcher
from autotrader.research import lab


def test_permissions_are_minimal(tmp_path):
    seen = {}

    def spy(cmd):
        seen["cmd"] = cmd
        return json.dumps({"structured_output": {"summary": "s", "tests": [], "best_candidate": "none",
                                                 "next_ideas": [], "lessons": []}, "num_turns": 1})
    ans, err = researcher.run(runner=spy, reports=str(tmp_path))
    cmd = seen["cmd"]
    assert err is None and ans["summary"] == "s"
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"            # nothing outside the allow list
    assert cmd[cmd.index("--tools") + 1] == "Read,Bash,Write,Edit"
    allowed = cmd[cmd.index("--allowedTools") + 1: cmd.index("--disallowedTools")]
    bash = [a for a in allowed if a.startswith("Bash(")]
    assert bash == [f"Bash({researcher.LAB} *)"]                           # one command only
    assert all(a.startswith(("Read(", "Bash(")) or "research/sandbox/" in a for a in allowed)
    denied = cmd[cmd.index("--disallowedTools") + 1: cmd.index("--permission-mode")]
    assert "Read(.env)" in denied and "Read(trader/**)" in denied
    assert "--strict-mcp-config" in cmd


def test_lab_blocks_unsafe_strategy_code():
    bad = ["import os", "import subprocess", "from autotrader import bot", "from autotrader import data",
           "x = open('f')", "eval('1')", "y = (1).__class__", "s = '__import__'", "import autotrader.bot.guard",
           "class A: pass", "global x", "from . import x"]
    for src in bad:
        with pytest.raises(lab.LabError):
            lab.check_source(src)
    lab.check_source("import numpy as np\nfrom autotrader import indicators as ind\nfrom autotrader.core import Signals\n")


def test_lab_refuses_files_outside_the_sandbox(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("def make():\n    return 1\n")
    with pytest.raises(lab.LabError):
        lab.load_module(str(f), "make")


def test_lab_gate_tightens_with_every_test():
    assert lab.gate(0.01, True, 1)["passes"]
    assert not lab.gate(0.01, True, 10)["passes"]                          # same p, more tests: fails
    assert not lab.gate(0.0001, False, 1)["passes"]                        # beating random is not enough


def test_sandbox_module_runs_with_reduced_builtins():
    path = os.path.join(lab.SANDBOX, "example_regime_short.py")
    fn = lab.load_module(path, "weights")
    assert callable(fn)
