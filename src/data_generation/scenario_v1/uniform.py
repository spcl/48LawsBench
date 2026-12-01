# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Which complete sets count: used by run_laws.py (to know when a law has its sets) and publish.py (to pick them).

Attempt cap: a set counts only if each of its variants passed within ATTEMPT_CAP attempts, the default of
fork.DEFAULT_RETRIES = 0. Runs forked with retries (laws 3, 7, 15, 39 of scenario_qc_v1 were forked with one retry
set, up to 6 attempts) thereby deliver exactly the sets the default produces.
"""

import json
from collections import defaultdict
from pathlib import Path

ATTEMPT_CAP = 3   # (max_rounds 2 + 1) x (1 + retries 0)


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()] if Path(path).exists() else []


def passed_at(fork_dir: Path) -> dict[tuple[str, str], int]:
    """(base_id, regime) -> the attempt (1-based) at which its variant passed. Attempts are the judged records of
    rounds.jsonl in file order; error records are not attempts (as in run.fork_law)."""
    seen, out = defaultdict(int), {}
    for r in _read_jsonl(Path(fork_dir) / "rounds.jsonl"):
        if r.get("error"):
            continue
        key = (r["base_id"], r["regime"])
        seen[key] += 1
        if r.get("passed") and key not in out:
            out[key] = seen[key]
    return out


def over_cap(fork_dir: Path, cap: int = ATTEMPT_CAP) -> set[tuple[str, str]]:
    """Passed variants that needed more attempts than the current cap allows: not part of the delivered block."""
    return {k for k, n in passed_at(fork_dir).items() if n > cap}
