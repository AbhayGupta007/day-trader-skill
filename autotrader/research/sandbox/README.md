# Research sandbox

Strategy files (written by you, or earlier by the retired Claude researcher) go here and are
tested only through `python -m autotrader.research.lab`. The lab checks every
file before running it (allowed imports: numpy, math, autotrader.indicators /
patterns / core / regime; no file, process or network access) and logs every
test in `lab_log.jsonl`, which sets the multiple-testing bar.
