---
description: Run the project's tests, report real output, fix root causes without touching existing tests
argument-hint: "[test path or filter]"
---
Run the project's tests ($ARGUMENTS; default: `python3 -m pytest -q` for Python, otherwise the project's own test command). Paste the real command and real output.

If something fails: find the root cause, make the smallest fix, rerun. Never delete or edit existing tests, never add conftest.py tricks, never claim success without a passing rerun.
