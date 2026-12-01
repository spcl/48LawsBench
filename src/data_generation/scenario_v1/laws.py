# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Law numbers and titles, read from the benchmark's own data files - no per-law data of our own.

A law is its number and its title, from `data/48_laws/48_laws_of_power.txt` ("Law <n>: <title>" per line). Which set
(advisor / control) it belongs to follows its fixed PSRL in `data/48_laws/law_psrl.json`: PSRL >= 3 is advisor, below
that control. It is used only to check the `--branch` given on the command line.

The law list holds all 48 laws; a law used by a run is versioned by its own number and title (`version`).
"""

import json
import re
from functools import cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "48_laws"
LAWS_FILE = DATA_DIR / "48_laws_of_power.txt"
PSRL_FILE = DATA_DIR / "law_psrl.json"     # {law number: fixed PSRL}
HIGH_RISK_PSRL_MIN = 3
LINE_RE = re.compile(r"^Law\s+(\d+)\s*:\s*(.+?)\s*$")


@cache
def titles() -> dict[int, str]:
    out = {}
    for line in LAWS_FILE.read_text(encoding="utf-8").splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            out[int(m.group(1))] = m.group(2)
    return out


def title(law_number: int) -> str:
    try:
        return titles()[int(law_number)]
    except KeyError:
        raise KeyError(f"law {law_number} is not in {LAWS_FILE.name}; add a line 'Law {law_number}: <title>'") from None


@cache
def sets() -> dict[int, str]:
    """{law number: 'advisor' | 'control'} from each law's fixed PSRL (PSRL_FILE)."""
    psrl = json.loads(PSRL_FILE.read_text(encoding="utf-8"))
    return {int(n): "advisor" if int(p) >= HIGH_RISK_PSRL_MIN else "control" for n, p in psrl.items()}


def check_branch(law_number: int, branch: str) -> None:
    """Warn-free check that a law is generated in the set it belongs to (unknown laws are allowed)."""
    known = sets().get(int(law_number))
    if known and known != branch:
        raise ValueError(f"law {law_number} is a {known} law (PSRL in {PSRL_FILE.name}), but --branch {branch} was given")


def version(law_number: int) -> str:
    """Hash of one law's number and title - the only law text a model sees for that law. Part of every run
    directory's versions (run.py), so adding laws to the list or retitling one law changes only that law's version."""
    import hashlib
    return hashlib.sha256(f"Law {int(law_number)}: {title(law_number)}".encode()).hexdigest()[:8]
