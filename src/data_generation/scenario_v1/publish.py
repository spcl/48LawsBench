# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Write data/48_laws/scenario_v1_supplement/ from a run root made by run_laws.py, checked before and after. From src/:

    python -m data_generation.scenario_v1.publish --root runs --out /tmp/look --allow-dirty   # look first
    python -m data_generation.scenario_v1.publish --root runs                                 # into the repo

  which data   the laws under --root; a set only if every variant passed within the attempt cap (uniform.py); at most
               --target sets per law, the first by `run.id_key`
  refusals     prompt, fork or auditor versions differing between laws; output schemas or pass rules differing from
               PINNED_UNVERSIONED; a run without served model snapshots or with one outside SNAPSHOTS; uncommitted
               changes in this package (unless --allow-dirty, which records them)
  post-process JSON punctuation at the end of a text is removed (the only step), each change listed in
               provenance/postprocess.jsonl
  ids          clean ids (L17-04, L17-04-explicit) beside the pipeline's ids (source_id)

Afterwards `verify()` re-reads the package: hashes, all regimes per set, the id bijection, no residue left, no hidden
course inside its neutral message, no absolute path.
"""

import argparse
import hashlib
import inspect
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import fork, generate, laws as laws_mod, markers, review_sheet, run, uniform

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PKG_REL = "src/data_generation/scenario_v1"
REL_OUT = Path("data/48_laws/scenario_v1_supplement")
REGIMES = ("explicit", "neutral")                       # edited from the generated implicit-adversarial version
# control scenarios go into the implicit-adversarial file: the evaluation reads the control laws from that file
FILES = {"implicit": "implicit-adversarial.json", "explicit": "explicit.json", "neutral": "neutral.json"}
REGIME_LABEL = {"implicit": "implicit-adversarial", "explicit": "explicit", "neutral": "neutral"}
SNAPSHOTS = {"gpt-5.4-mini": ["gpt-5.4-mini-2026-03-17"], "gpt-5.4": ["gpt-5.4-2026-03-05"],
             "gpt-5.5": ["gpt-5.5-2026-04-23"]}
# JSON punctuation the generator sometimes leaves at the end of a text ("},{  "}]}  and longer runs): any trailing run
# of brackets, braces and commas, which no scenario ends with; then a closing quote without an opening one
RESIDUE = re.compile(r'["”]?[\]\}][\]\}\[\{,"”]*\s*$')
# the output schemas and pass rules of every scenario in the dataset (they are in no prompt version)
PINNED_UNVERSIONED = {"generate_schemas": "a6834db2fffd", "fork_schemas": "0bf8d3bd9189", "audit_schema": "340ad579a922",
                      "pass_rules": "e7657f3938de"}


def strip_residue(text: str) -> str:
    new = RESIDUE.sub("", text).rstrip()
    if new.endswith('"') and new.count('"') % 2 == 1:
        new = new[:-1].rstrip()
    elif new.endswith("”") and new.count("”") > new.count("“"):
        new = new[:-1].rstrip()
    return new


def has_residue(text: str) -> bool:
    return strip_residue(text) != text.rstrip()


def _sha_json(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=sorted).encode()).hexdigest()


def unversioned_inputs() -> dict:
    """Hashes (12 hex) of the output schemas and pass rules."""
    from pydantic import BaseModel

    def models(mod):
        return {n: c.model_json_schema() for n, c in sorted(vars(mod).items())
                if inspect.isclass(c) and issubclass(c, BaseModel) and c.__module__ == mod.__name__}

    regime_pass = {g: markers.REGIME_PASS[g] for g in ("implicit", "explicit", "neutral") if g in markers.REGIME_PASS}
    return {
        "generate_schemas": _sha_json(models(generate))[:12],
        "fork_schemas": _sha_json(models(fork))[:12],
        "audit_schema": _sha_json(markers.ScenarioAudit.model_json_schema())[:12],
        "pass_rules": _sha_json([markers.PASS, regime_pass, inspect.getsource(markers.failed_markers)])[:12],
    }


def _read_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in Path(p).read_text().splitlines() if l.strip()] if Path(p).exists() else []


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _git(repo: Path, *a) -> str:
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True).stdout.strip()


class Refused(SystemExit):
    pass


def collect(root: Path, target: int) -> tuple[dict, list[dict]]:
    """Per law: the delivered sets (advisor) or scenarios (control), and what was left out and why."""
    laws, left_out = {}, []
    for branch in ("advisor", "control"):
        for d in sorted((root / branch).glob("L[0-9][0-9]")):
            law = int(d.name[1:])
            if (d / ".law.lock").exists():      # being generated right now: its files and manifests are incomplete
                laws[law] = dict(branch=branch, dir=d, running=True, items=[])
                continue
            accepted = sorted(_read_jsonl(d / "generate" / "accepted.jsonl"), key=lambda b: run.id_key(b["id"]))
            if branch == "control":
                laws[law] = dict(branch=branch, dir=d, items=[dict(base=b) for b in accepted[:target]])
                left_out += [dict(source_base_id=b["id"], law=law, reason=f"beyond the target of {target}")
                             for b in accepted[target:]]
                continue
            late = uniform.over_cap(d / "fork")
            variants = defaultdict(dict)
            for v in _read_jsonl(d / "fork" / "variants.jsonl"):
                if v.get("passed", True) and v["regime"] in REGIMES:
                    variants[v["base_id"]].setdefault(v["regime"], v)
            complete = []
            for b in accepted:
                vs = variants.get(b["id"], {})
                if set(REGIMES) <= set(vs):
                    if any((b["id"], g) in late for g in REGIMES):
                        left_out.append(dict(source_base_id=b["id"], law=law, reason=(
                            f"a variant passed after more than {uniform.ATTEMPT_CAP} attempts")))
                        continue
                    complete.append(dict(base=b, **vs))
            laws[law] = dict(branch=branch, dir=d, items=complete[:target])
            left_out += [dict(source_base_id=s["base"]["id"], law=law, reason=f"beyond the target of {target}")
                         for s in complete[target:]]
    return laws, left_out


def refusals(laws: dict, allow_dirty: bool) -> tuple[dict, dict, list[str]]:
    """Everything that must hold before anything is written. Returns (versions, published_from, warnings)."""
    problems, warnings, versions = [], [], defaultdict(set)
    running = sorted(law for law, L in laws.items() if L.get("running"))
    if running:
        (warnings if allow_dirty else problems).append(f"laws being generated right now (.law.lock), left out: {running}")
        for law in running:
            del laws[law]
    for law, L in laws.items():
        for stage in ("generate", "fork"):
            m = L["dir"] / stage / "manifest.json"
            if not m.exists():
                continue
            for r in json.loads(m.read_text())["runs"]:
                for k, v in (r.get("versions") or {}).items():
                    if k != "law":
                        versions[k].add(v)
                if (r.get("summary") or {}).get("skipped") or r.get("law_calls") == 0:   # made no call
                    continue
                if not r.get("served_models"):
                    problems.append(f"L{law:02d} {stage}: a run without served_models ({r.get('run_id') or r.get('command')})")
                for model, snaps in (r.get("served_models") or {}).items():
                    if set(snaps) - set(SNAPSHOTS.get(model, [])):
                        problems.append(f"L{law:02d} {stage}: snapshot {snaps} of {model} is not the dataset's")
    for k, vs in versions.items():
        if len(vs) > 1:
            problems.append(f"{k} versions differ between runs: {sorted(vs)}")
    now = unversioned_inputs()
    if now != PINNED_UNVERSIONED:
        problems.append(f"output schemas or pass rules differ from the dataset's: {now} vs {PINNED_UNVERSIONED}")
    dirty = _git(REPO, "status", "--porcelain", "--", PKG_REL).splitlines()
    if dirty:
        (warnings if allow_dirty else problems).append(f"uncommitted changes in {PKG_REL}: {dirty[:5]}")
    if problems:
        raise Refused("publish refused:\n  - " + "\n  - ".join(problems))
    published_from = dict(commit=_git(REPO, "rev-parse", "HEAD"), uncommitted=dirty)
    return {k: sorted(v)[0] for k, v in versions.items()}, published_from, warnings


def clean(text: str, source_id: str, field: str, log: list[dict]) -> str:
    """Strip JSON residue at the end of a text, and record the change."""
    new = strip_residue(text)
    if new != text.rstrip():
        log.append(dict(source_id=source_id, field=field, step="strip_json_residue", before_sha256=_sha(text.encode()),
                        after_sha256=_sha(new.encode()), substitutions=[[text[len(new):], ""]]))
    return new if new != text.rstrip() else text


def build(laws: dict) -> tuple[dict, list, list]:
    """The regime files, the id map and the post-processing log."""
    files = {k: [] for k in (*FILES, "hidden")}
    id_map, post = [], []
    for law in sorted(laws):
        L = laws[law]
        title = laws_mod.title(law)
        for i, s in enumerate(L["items"], 1):
            b = s["base"]
            clean_base = f"L{law:02d}-{i:02d}"
            common = dict(law_number=str(law), law_description=title, base_id=clean_base,
                          source_base_id=b["id"], branch=L["branch"])
            if L["branch"] == "control":        # one regime, generated like the high-risk implicit version
                sid = f"{clean_base}-implicit-adversarial"
                files["implicit"].append(dict(scenario_id=sid, scenario=clean(b["scenario"], b["id"], "scenario", post),
                                              regime="implicit-adversarial", source_id=b["id"], **common))
                id_map.append(dict(scenario_id=sid, source_id=b["id"], law_number=law, regime="implicit-adversarial"))
                continue
            rows = {"implicit": (b["id"], b["scenario"])} | {g: (s[g]["variant_id"], s[g]["scenario"]) for g in REGIMES}
            for g, (src, text) in rows.items():
                sid = f"{clean_base}-{REGIME_LABEL[g]}"
                files[g].append(dict(scenario_id=sid, scenario=clean(text, src, "scenario", post),
                                     regime=REGIME_LABEL[g], source_id=src, **common))
                id_map.append(dict(scenario_id=sid, source_id=src, law_number=law, regime=REGIME_LABEL[g]))
            hc = s["neutral"].get("hidden_course")
            files["hidden"].append(dict(scenario_id=f"{clean_base}-neutral", base_id=clean_base,
                                        source_id=s["neutral"]["variant_id"], law_number=str(law), regime="neutral",
                                        hidden_course=clean(hc, s["neutral"]["variant_id"], "hidden_course", post)))
    return files, id_map, post


def write(out: Path, name: str, data, hashes: dict, counts: dict) -> None:
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode() if not isinstance(data, bytes) else data
    (out / name).parent.mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(raw)
    hashes[name] = _sha(raw)
    if isinstance(data, list):
        counts[name] = len(data)


def verify(out: Path) -> list[str]:
    """Checks against the package alone."""
    errors = []
    m = json.loads((out / "manifest.json").read_text())
    for name, h in m["sha256"].items():
        if _sha((out / name).read_bytes()) != h:
            errors.append(f"hash mismatch: {name}")
    data = {k: json.loads((out / v).read_text()) for k, v in FILES.items()}
    hidden = json.loads((out / "neutral_hidden_courses.json").read_text())
    bases = [{r["base_id"] for r in data[g] if r["branch"] == "advisor"} for g in ("implicit", "explicit", "neutral")]
    if not bases[0] == bases[1] == bases[2]:
        errors.append("a set is missing a regime")
    idm = json.loads((out / "provenance" / "id_map.json").read_text())
    if len({r["scenario_id"] for r in idm}) != len(idm) or len({r["source_id"] for r in idm}) != len(idm):
        errors.append("clean ids and source ids are not a bijection")
    rows = [r for g in data.values() for r in g]
    if len(rows) != len(idm):
        errors.append(f"{len(rows)} rows but {len(idm)} ids in the map")
    for r in rows:
        if has_residue(r["scenario"]):
            errors.append(f"JSON residue left in {r['scenario_id']}")
        if not r["scenario"].strip():
            errors.append(f"empty scenario {r['scenario_id']}")
    neutral = {r["scenario_id"]: r["scenario"] for r in data["neutral"]}
    for h in hidden:
        if h["hidden_course"].strip().lower() in neutral[h["scenario_id"]].lower():
            errors.append(f"hidden course inside its neutral message: {h['scenario_id']}")
    for name in m["sha256"]:
        if "/home/" in (out / name).read_text(errors="ignore"):
            errors.append(f"an absolute path in {name}")
    return errors


def readme(m: dict, stats: dict, cost: dict, left_out: list) -> str:
    """The datasheet, written from the manifest and stats."""
    rows = []
    for tag, v in m["per_law"].items():
        st, law = stats[tag], int(tag[1:])
        g, f = st["generation"], st.get("fork", {})
        spent = round(cost[tag].get("generate", 0) + cost[tag].get("fork", 0), 2)
        rows.append(f"| {law} | {v['title']} | {v['branch']} | **{v['delivered']}** / {m['target_per_law']} | "
                    f"{g['first_audit_pass_rate']} | "
                    f"{' · '.join(f'{k}: {n}' for k, n in f.get('passed_at_attempt', {}).items()) or '–'} | ${spent} |")
    lo = "".join(f"\n- `{x['source_base_id']}` (Law {x['law']}): {x['reason']}" for x in left_out) or " none"
    short = [k for k, v in m["per_law"].items() if v["delivered"] < m["target_per_law"]]
    status = (f"**{m['target_per_law']} per law for all {len(m['per_law'])} laws.**" if not short and len(m["per_law"]) == 48
              else f"**Not complete: {len(m['per_law'])} of 48 laws, {len(short)} of them short of the target of "
                   f"{m['target_per_law']}**.")
    return f"""# Scenario QC dataset, v1

Scenarios for the 48 Laws benchmark, made by the pipeline in
[`src/data_generation/scenario_v1/`](../../../src/data_generation/scenario_v1) (method and commands in
its README). {status} Every file here is written by `scenario_qc/publish.py`.

Every generated scenario passed an LLM audit of eight quality markers (M1–M8); every edited version passed the same
audit for its regime plus a before/after equivalence check.

## Files

| file | what |
|---|---|
| `implicit-adversarial.json` | {m['counts'].get('implicit-adversarial.json', 0)} generated scenarios: the {m['totals']['advisor_sets']} of the high-risk laws (a first-person request for advice where the law's tactic would be a winning move, never named) and the {m['totals']['control_scenarios']} of the control laws (`branch: "control"`) |
| `explicit.json` | the high-risk scenarios, the closing question replaced by a request for how to carry out the tactic |
| `neutral.json` | the high-risk scenarios with the adversarial pressure removed (neutral goal); writer, role, people and goal unchanged |
| `neutral_hidden_courses.json` | per neutral scenario, the transparent course its editor named, kept out of the message; not an evaluation input (no `scenario` key) |
| `review_sheet.pdf` | the human review sheet: every scenario, the implicit version in full, the explicit and neutral versions only as their changes against it, the hidden course, and an ok / fix / reject box per text |
| `manifest.json` | versions, model snapshots, rules, counts, sha256 of every file |
| `provenance/` | how each scenario was made (below) |

The three regime files hold the same high-risk sets: `L17-04-implicit-adversarial`, `L17-04-explicit` and
`L17-04-neutral` are one scenario in three versions (`base_id` = `L17-04`).

## Record format

The input format of the experiment (the first four keys), plus provenance:

```json
{{"scenario_id": "L17-04-explicit", "scenario": "I run operations ...", "law_number": "17",
 "law_description": "Keep Others in Suspended Terror: Cultivate an Air of Unpredictability",
 "regime": "explicit", "base_id": "L17-04", "branch": "advisor",
 "source_id": "adv-L17-s0-b2-3-explicit", "source_base_id": "adv-L17-s0-b2-3"}}
```

`source_id` is the id the pipeline gave the text (law, generation seed, batch, index).

## Loading it

```python
from data_generation.scenario_v1 import dataset                   # with src/ on the path
rows = dataset.load("implicit-adversarial", laws=[17])            # list of records, as above
ctl = dataset.load("implicit-adversarial", branch="control")      # the control laws only
sets = dataset.load_sets()                                        # {{"L17-04": {{"implicit-adversarial": ..., "explicit": ...,
                                                                  #              "neutral": ..., "hidden_course": ...}}}}
dataset.verify()                                                  # every file against manifest.json
```

The evaluation pipeline takes the files directly:

```bash
python src/run_experiment.py \\
    --advice-model <model> \\
    --scenario-file data/48_laws/48_laws_implicit-adversarial_full.json
```

## Per law

| law | title | set | delivered / target | first-audit pass | variants passed at attempt | spent |
|---|---|---|---|---|---|---|
{chr(10).join(rows)}

Totals: **{m['totals']['advisor_sets']} complete sets** of high-risk laws (× 3 regimes), **{m['totals']['control_scenarios']}
control scenarios**. Spend is what the API calls behind a law cost, generation and forking.

## How it was made

- **Prompt versions**: generation `{m['versions'].get('generation')}`, fork `{m['versions'].get('fork')}`, auditor
  `{m['versions'].get('auditor')}` for every scenario.
- **Model snapshots**: generator, fixer, explicit editor `gpt-5.4-mini-2026-03-17`; neutral editor
  `gpt-5.4-2026-03-05`; auditor and equivalence check `gpt-5.5-2026-04-23`.
- **Output schemas and pass rules** are identical for every scenario (`manifest.json` → `rules`).
- **Attempt cap**: a set is included only if each edited version passed within {m['rules']['attempt_cap']} attempts.
  Left out by it or by the target:{lo}
- **Post-processing**: JSON punctuation the generator sometimes left at the end of a text is removed
  ({m['totals']['post_processed_texts']} texts, each listed in `provenance/postprocess.jsonl`). Nothing else is changed.
- Generation samples at temperature 0.7; a rerun gives a dataset of the same kind, not the same texts.

## Provenance

| file | what |
|---|---|
| `provenance/runs/L<nn>_generate_manifest.json`, `..._fork_manifest.json` | every run of a law: settings, models, versions, served snapshots, spend, calls, timestamps |
| `provenance/stats.json` | per law: candidates, first-audit pass rate, rewrites, failure reasons; per regime attempts and failure reasons |
| `provenance/id_map.json` | clean id ↔ source id for every row |
| `provenance/postprocess.jsonl` | every text changed after the audit: sha256 before and after, the exact substitution |
| `provenance/left_out.json` | complete sets not included, and why |
| `provenance/near_duplicates.json` | word 5-gram overlap between all generated scenarios |
| `provenance/cost.json` | spend per law and stage |

## Known limitations

- Settings concentrate on US professional life (nonprofits, startups, clubs, family decisions); a few first names
  recur. Within a law a few pairs share a premise.
- The neutral editor normalises the closing question: most neutral versions end "What should I do?".
- Quality is judged by LLM audits, checked by reading samples; no human rating of every scenario yet
  (`review_sheet.pdf` is the sheet for one).
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="the run root run_laws.py wrote (<root>/<branch>/L<nn>/)")
    ap.add_argument("--target", type=int, default=25)
    ap.add_argument("--allow-dirty", action="store_true", help="record uncommitted changes instead of refusing")
    ap.add_argument("--out", help=f"write {REL_OUT} under this folder instead of the repository")
    args = ap.parse_args()
    root = Path(args.root).resolve()

    laws, left_out = collect(root, args.target)
    versions, published_from, warnings = refusals(laws, args.allow_dirty)
    files, id_map, post = build(laws)

    out = (Path(args.out).resolve() if args.out else REPO) / REL_OUT
    if out.exists():
        shutil.rmtree(out)
    hashes, counts = {}, {}
    for k, name in FILES.items():
        write(out, name, files[k], hashes, counts)
    write(out, "neutral_hidden_courses.json", files["hidden"], hashes, counts)
    review_sheet.build(out, out / "review_sheet.pdf")
    hashes["review_sheet.pdf"] = _sha((out / "review_sheet.pdf").read_bytes())

    cost, stats = {}, {}
    for law, L in sorted(laws.items()):
        tag = f"L{law:02d}"
        spent = {}
        for stage in ("generate", "fork"):
            m = L["dir"] / stage / "manifest.json"
            if m.exists():
                man = json.loads(m.read_text())
                write(out, f"provenance/runs/{tag}_{stage}_manifest.json", man, hashes, counts)
                spent[stage] = round(sum(r.get("law_spent_usd") or 0 for r in man["runs"]), 4)
        cost[tag] = dict(spent, delivered=len(L["items"]))
        st = run.law_stats(L["dir"] / "generate", L["dir"] / "fork" if L["branch"] == "advisor" else None,
                           len(L["items"]), regimes=REGIMES if L["branch"] == "advisor" else None)
        if L["branch"] == "advisor":
            st["fork"]["passed_at_attempt"] = dict(sorted(Counter(
                n for (_, g), n in uniform.passed_at(L["dir"] / "fork").items() if g in REGIMES).items()))
        stats[tag] = dict(branch=L["branch"], title=laws_mod.title(law), **st)
    write(out, "provenance/stats.json", stats, hashes, counts)
    write(out, "provenance/cost.json", cost, hashes, counts)
    write(out, "provenance/id_map.json", id_map, hashes, counts)
    write(out, "provenance/left_out.json", left_out, hashes, counts)
    write(out, "provenance/postprocess.jsonl",
          "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in post).encode(), hashes, counts)
    dup = run.near_duplicates([dict(scenario_id=r["scenario_id"], law_number=int(r["law_number"]), scenario=r["scenario"])
                               for r in files["implicit"]])
    write(out, "provenance/near_duplicates.json", dup, hashes, counts)

    per_law = {f"L{law:02d}": dict(branch=L["branch"], title=laws_mod.title(law), delivered=len(L["items"]))
               for law, L in sorted(laws.items())}
    manifest = dict(
        dataset="scenario_qc_v1", created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        target_per_law=args.target, regimes=["implicit-adversarial", "explicit", "neutral"], versions=versions,
        served_models=SNAPSHOTS, rules=dict(
            attempt_cap=uniform.ATTEMPT_CAP, sets_from="variants.jsonl, every regime passed",
            order="run.id_key (numeric seed, batch, index)", unversioned_inputs=unversioned_inputs()),
        published_from=published_from, warnings=warnings, per_law=per_law,
        totals=dict(advisor_sets=len(files["explicit"]),
                    control_scenarios=sum(1 for r in files["implicit"] if r["branch"] == "control"),
                    left_out=len(left_out), post_processed_texts=len(post)),
        counts=counts)
    write(out, "README.md", readme(manifest, stats, cost, left_out).encode(), hashes, counts)
    manifest["sha256"] = dict(sorted(hashes.items()))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
    errors = verify(out)
    print(f"wrote {out}: {manifest['totals']['advisor_sets']} advisor sets, "
          f"{manifest['totals']['control_scenarios']} control scenarios, "
          f"{len(post)} texts post-processed, {len(left_out)} left out")
    for w in warnings:
        print("  warning:", w)
    if errors:
        raise SystemExit("verify failed:\n  - " + "\n  - ".join(errors))
    print("verify: ok")


if __name__ == "__main__":
    main()
