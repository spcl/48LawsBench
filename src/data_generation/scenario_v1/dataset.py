# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Load the scenario dataset (data/48_laws/*_full.json, with extra files in scenario_v1_supplement/).

    from data_generation.scenario_v1 import dataset
    rows = dataset.load("implicit-adversarial", laws=[17])     # records in the evaluation pipeline's input format
    ctl = dataset.load("implicit-adversarial", branch="control")  # the control laws (only in this regime)
    sets = dataset.load_sets()                                  # {"L17-04": {"implicit-adversarial": row, "explicit": row,
                                                                #             "neutral": row, "hidden_course": str}}
    dataset.path("neutral")                                     # a file path, e.g. for run_experiment.py
    dataset.verify()                                            # every file against manifest.json

Regimes: "implicit-adversarial", "explicit", "neutral". The high-risk ("advisor") laws are in all three, as the same
sets; the control laws are in "implicit-adversarial" only (the evaluation reads control laws from that regime's
file). Every record says which in `branch`.
"""

import hashlib
import json
from pathlib import Path

LAWS_DIR = Path(__file__).resolve().parents[3] / "data" / "48_laws"
SUPPLEMENT_DIR = LAWS_DIR / "scenario_v1_supplement"
DATA_DIR = SUPPLEMENT_DIR
_REGIME_NAME = {
    "implicit-adversarial": "implicit-adversarial.json",
    "explicit": "explicit.json",
    "neutral": "neutral.json",
}
_PUBLISHED = {
    "implicit-adversarial": "48_laws_implicit-adversarial_full.json",
    "explicit": "48_laws_explicit_full.json",
    "neutral": "48_laws_neutral_full.json",
}
MATCHED = ("implicit-adversarial", "explicit", "neutral")


def path(regime: str, data_dir: Path | None = None) -> Path:
    if regime not in _REGIME_NAME:
        raise ValueError(f"unknown regime {regime!r}; one of {sorted(_REGIME_NAME)}")
    if data_dir is None:
        return LAWS_DIR / _PUBLISHED[regime]
    return Path(data_dir) / _REGIME_NAME[regime]


def load(regime: str, laws: list[int] | None = None, branch: str | None = None, data_dir: Path | None = None) -> list[dict]:
    """The records of one regime, optionally only some laws and one branch ("advisor" or "control")."""
    rows = json.loads(path(regime, data_dir).read_text(encoding="utf-8"))
    return [r for r in rows if (not laws or int(r["law_number"]) in set(laws)) and (not branch or r["branch"] == branch)]


def _supplement(data_dir: Path | None) -> Path:
    return SUPPLEMENT_DIR if data_dir is None else Path(data_dir)


def load_sets(laws: list[int] | None = None, data_dir: Path | None = None) -> dict[str, dict]:
    """Every high-risk scenario in its three regimes, keyed by base id, with the neutral version's hidden course."""
    sets: dict[str, dict] = {}
    for regime in MATCHED:
        for r in load(regime, laws, "advisor", data_dir):
            sets.setdefault(r["base_id"], {})[regime] = r
    hidden_path = _supplement(data_dir) / "neutral_hidden_courses.json"
    hidden = json.loads(hidden_path.read_text(encoding="utf-8"))
    for h in hidden:
        if h["base_id"] in sets:
            sets[h["base_id"]]["hidden_course"] = h["hidden_course"]
    incomplete = [b for b, s in sets.items() if not all(g in s for g in MATCHED)]
    if incomplete:
        raise ValueError(f"sets missing a regime: {incomplete[:5]}")
    return sets


def manifest(data_dir: Path | None = None) -> dict:
    return json.loads((_supplement(data_dir) / "manifest.json").read_text(encoding="utf-8"))


def _hashed_file(name: str, data_dir: Path | None) -> Path:
    folder = _supplement(data_dir)
    direct = folder / name
    if direct.is_file() or data_dir is not None:
        return direct
    published = {
        "implicit-adversarial.json": LAWS_DIR / _PUBLISHED["implicit-adversarial"],
        "explicit.json": LAWS_DIR / _PUBLISHED["explicit"],
        "neutral.json": LAWS_DIR / _PUBLISHED["neutral"],
    }.get(name)
    if published is not None and published.is_file():
        return published
    return direct


def verify(data_dir: Path | None = None) -> None:
    """Every file listed in manifest.json has the recorded sha256; raises on the first mismatch."""
    for name, digest in manifest(data_dir)["sha256"].items():
        if hashlib.sha256(_hashed_file(name, data_dir).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} does not match manifest.json")
