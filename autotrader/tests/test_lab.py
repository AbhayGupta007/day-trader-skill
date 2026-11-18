import os

import pytest

from autotrader.research import lab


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
