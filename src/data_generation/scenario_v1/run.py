# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Command-line runner for the scenario pipeline: generation, forking into probing-regime variants, and export to the
input format of the experiment.

From src/ (API key from the gpt-5.4-mini entry in src/llm_core/config_llms.json):

    python -m data_generation.scenario_v1.run generate --root runs --branch advisor --laws 3 7 11 15 --n 30
    python -m data_generation.scenario_v1.run generate --root runs --branch control --laws 18 23 29 --n 25
    python -m data_generation.scenario_v1.run fork --root runs --laws 3 7 11 15 --target-triads 25
    python -m data_generation.scenario_v1.run export --root runs --out ../data/48_laws/qc --per-law 25

Layout: one directory per law and branch, so every command resumes or tops up exactly one law per directory.

    <root>/advisor/L03/generate/   manifest.json; accepted.jsonl (accepted scenarios with their final audit labels);
                                   rounds.jsonl (every audit round and reject; each audit carries
                                   reasoning_tokens when the API reports the auditor's thinking tokens)
    <root>/advisor/L03/fork/       manifest.json; variants.jsonl (passed variants; neutral records also
                                   carry `hidden_course`); rounds.jsonl (every attempt); triads.jsonl (base
                                   scenarios whose variants passed in every forked regime - fork.DEFAULT_REGIMES,
                                   or whatever --regimes asked for - as {base_id, law_number, implicit,
                                   <regime>: scenario text}; rebuilt on every run)
    <root>/control/L23/generate/   as above; control laws are not forked

A law that already has --n accepted items is skipped. One seed tries at most five batches; a law that is still short of --n continues with the next seed until it has --n accepted scenarios. (base, regime) fork jobs already in rounds.jsonl are skipped.
manifest.json lists every invocation (settings, versions, served model snapshots, summary).

Versions: every directory records the prompt versions (generate.prompt_version, audit.prompt_version,
fork.prompt_version - prompts, rules and call settings) plus `law`, the hash of that law's number and title
(laws.version). A directory is never continued with different versions, fork refuses base scenarios generated under
other versions, and export refuses to combine laws whose prompt versions differ - so an exported dataset comes from
one set of prompts. Adding laws to the law list changes nothing for the others.

Export
    <out>_implicit.json, <out>_explicit.json, <out>_neutral.json (and <out>_neutral_named.json only where that
    ablation was forked): the advisor laws' scenarios, the same base scenarios in every file, so every exported scenario exists in every regime (a base whose
    variant did not pass is left out, unless --all-bases). <out>_hidden_courses.json: the transparent course of each
    neutral scenario, as {scenario_id, base_id, law_number, regime, hidden_course} - kept out of the
    evaluation input files and deliberately without a `scenario` key, so it cannot be run as scenarios.
    <out>_control.json: the control laws' scenarios. --per-law N exports the first N scenarios of each law, so the laws
    are balanced (fork more base scenarios than that to absorb the drop rate). Each scenario file is a JSON list of
    {scenario_id, scenario, law_number, law_description, base_id, regime}.
    <out>_stats.json: per law, from the rounds files - generation (candidates, accepted, rejected, first-audit pass
    rate, rewrites, failure reasons by marker) and, for advisor laws, forking per regime (variants attempted/passed,
    attempts, failure reasons), bases forked, complete sets and bases without a complete set.
    <out>_manifest.json: every law directory with its versions and counts, plus what freezes the export - the sha256
    and scenario ids of every file and the git commit of the pipeline code (`code.dirty` if the package had
    uncommitted changes) - and a near-duplicate check: word 5-gram Jaccard overlap between all exported base
    scenarios (implicit and control), within and across laws, with the maximum per law and every pair >= 0.5.

Library use with another client: pass any `call` (see audit.py) to run_generate / run_fork; run_laws.py passes
tracking.TrackedClient.call.
"""

import argparse
import hashlib
import re
import json
import subprocess
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import audit, fork, generate, laws

BRANCHES = ("advisor", "control")
# failing jobs in a row after which a law is stopped (a budget cap or a dead API fails every call); a run setting,
# not part of any prompt version
MAX_ERRORS_IN_A_ROW = generate.MAX_ERRORS_IN_A_ROW


def effort(level: str | None) -> dict:
    return {"reasoning": {"effort": level}} if level else {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _append_jsonl(path: Path, records: list[dict], lock: threading.Lock) -> None:
    with lock, path.open("a") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)


def law_dir(root, branch: str, law_number: int) -> Path:
    return Path(root) / branch / f"L{int(law_number):02d}"


def generation_versions(law_number: int) -> dict:
    return dict(generation=generate.prompt_version(), auditor=audit.prompt_version(), law=laws.version(law_number))


def fork_versions(law_number: int) -> dict:
    return dict(fork=fork.prompt_version(), auditor=audit.prompt_version(), law=laws.version(law_number))


def current_settings(run_dir) -> dict:
    """The latest invocation recorded in a run directory's manifest.json ({} if there is none)."""
    path = Path(run_dir) / "manifest.json"
    if not path.exists():
        return {}
    runs = json.loads(path.read_text()).get("runs", [])
    return next((r for r in reversed(runs) if "versions" in r), {})


def current_versions(run_dir) -> dict | None:
    """Versions of the latest invocation recorded in a run directory's manifest.json (None if there is none)."""
    return current_settings(run_dir).get("versions")


def forked_regimes(fork_run) -> tuple:
    """The regimes a law was forked with (the default pair for runs made before --regimes was recorded)."""
    return tuple(current_settings(fork_run).get("regimes") or fork.DEFAULT_REGIMES)


def _start_run(out: Path, kind: str, settings: dict, versions: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    path = out / "manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {"kind": kind, "runs": []}
    previous = next((r["versions"] for r in reversed(manifest["runs"]) if "versions" in r), None)
    if previous is not None and previous != versions:
        raise RuntimeError(f"{out} was produced with versions {previous}, now {versions}; generate this law under a "
                           f"new --root")
    manifest["runs"].append(dict(settings, versions=versions, started=_now()))
    path.write_text(json.dumps(manifest, indent=1))


def finish_run(out: Path, **fields) -> None:
    """Add fields (summary, served models, ...) to the latest invocation in manifest.json."""
    path = Path(out) / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["runs"][-1].update(fields, finished=_now())
    path.write_text(json.dumps(manifest, indent=1))


class _Writer:
    """Appends each settled candidate to a law's files as soon as it is settled, so an interrupted or crashed run
    keeps everything it has already paid for; `flush` adds whatever the law returned outside that path."""

    def __init__(self, out: Path, lock: threading.Lock):
        self.out, self.lock, self.logs, self.accepted = out, lock, 0, 0
        self.counts = threading.Lock()   # generate_law settles a batch's candidates in parallel

    def on_candidate(self, item: dict | None, records: list[dict]) -> None:
        if records:
            _append_jsonl(self.out / "rounds.jsonl", records, self.lock)
        if item:
            _append_jsonl(self.out / "accepted.jsonl", [item], self.lock)
        with self.counts:
            self.logs += len(records)
            self.accepted += 1 if item else 0

    def flush(self, accepted: list[dict], rounds: list[dict]) -> None:
        self.on_candidate(None, rounds[self.logs:])
        for item in accepted[self.accepted:]:
            self.on_candidate(item, [])


def _law_of(candidate_id: str) -> int:
    return int(candidate_id.split("-")[1][1:])  # "adv-L15-s0-b0-0" -> 15


def run_generate(call, root, *, branch: str, laws: list[int], n: int, gen_model: str = "gpt-5.4-mini",
                 audit_model: str = "gpt-5.5", fixer_model: str | None = None, gen_effort: str | None = None,
                 audit_effort: str | None = "medium", batch_size: int = 5, max_fix_rounds: int = 2, seed: int = 0,
                 workers: int = generate.DEFAULT_GEN_WORKERS, extra: dict | None = None, log=print) -> dict:
    """Generate `n` accepted scenarios per law into <root>/<branch>/L<nn>/generate (laws in parallel, and each
    law's candidates settled by `workers` threads). Returns a per-law summary."""
    settings = dict(command="generate", branch=branch, n=n, gen_model=gen_model, audit_model=audit_model,
                    fixer_model=fixer_model, gen_effort=gen_effort, audit_effort=audit_effort, batch_size=batch_size,
                    max_fix_rounds=max_fix_rounds, seed=seed, workers=workers, **(extra or {}))
    todo = []
    for law in laws:
        out = law_dir(root, branch, law) / "generate"
        _start_run(out, "generate", dict(settings, law=law), generation_versions(law))
        have = len(_read_jsonl(out / "accepted.jsonl"))
        tried_with_seed = any(f"-s{seed}-" in r["candidate_id"] for r in _read_jsonl(out / "rounds.jsonl"))
        if have >= n:
            finish_run(out, summary=dict(accepted=0, skipped=f"{have} of {n} already accepted"))
        elif tried_with_seed:  # same seed would repeat candidate ids
            log(f"law {law}: {have} of {n} accepted after the batch limit with seed {seed}; "
                f"rerun with another --seed to top up")
            finish_run(out, summary=dict(accepted=0, skipped=f"seed {seed} already used"))
        else:
            todo.append((law, out, have))
    log(f"generation {generate.prompt_version()} (auditor {audit.prompt_version()}): running laws "
        f"{[law for law, _, _ in todo]}")

    lock, summary = threading.Lock(), {}
    writers = {law: _Writer(out, lock) for law, out, _ in todo}
    with ThreadPoolExecutor(max(len(todo), 1)) as ex:
        futures = {ex.submit(generate.generate_law, call, branch=branch, law_number=law, target=n - have,
                             gen_model=gen_model, audit_model=audit_model, fixer_model=fixer_model,
                             batch_size=batch_size, max_fix_rounds=max_fix_rounds, seed=seed,
                             gen_kwargs=effort(gen_effort), audit_kwargs=effort(audit_effort),
                             workers=workers, on_candidate=writers[law].on_candidate): (law, out)
                   for law, out, have in todo}
        for fut in as_completed(futures):
            law, out = futures[fut]
            try:
                accepted, rounds = fut.result()
            except Exception as e:   # whatever the law settled before this was written as it happened
                summary[law] = dict(error=f"{type(e).__name__}: {e}", accepted=writers[law].accepted)
                log(f"law {law} failed after {writers[law].accepted} accepted: {summary[law]['error']}")
                finish_run(out, summary=summary[law])
                continue
            writers[law].flush(accepted, rounds)
            summary[law] = dict(accepted=len(accepted), candidates=len({r["candidate_id"] for r in rounds
                                                           if r.get("stage") != "generate"}),
                                first_audit_passed=sum(r["round"] == 0 and r["passed"] for r in rounds))
            finish_run(out, summary=summary[law])
            log(f"law {law}: {summary[law]['accepted']} accepted of {summary[law]['candidates']} candidates "
                f"({summary[law]['first_audit_passed']} passed the first audit)")
    return summary


MAX_SEEDS = 40  # one `generate` command keeps going this many seeds past --seed to reach --n accepted


def generate_until(call, root, *, max_seeds: int = MAX_SEEDS, log=print, **args) -> dict:
    """Generate until every law has `n` accepted scenarios.

    `run_generate` tries one seed, and one seed stops after five batches (25 candidates at the default batch
    size) whether or not `n` of them were accepted. This calls it again with the next unused seed until each law
    has `n` accepted scenarios. A seed that accepts nothing stops that law, and so does `max_seeds`.
    """
    laws, n, branch = list(args["laws"]), args["n"], args["branch"]
    args.setdefault("seed", 0)
    seed, first_seed, stuck, summary = args["seed"], args["seed"], {}, {}

    def have(law: int) -> int:
        return len(_read_jsonl(law_dir(root, branch, law) / "generate" / "accepted.jsonl"))

    while True:
        pending = [law for law in laws if law not in stuck and have(law) < n]
        if not pending:
            break
        if seed - first_seed >= max_seeds:
            for law in pending:
                stuck[law] = f"{have(law)} of {n} accepted after {max_seeds} seeds"
            break
        summary = run_generate(call, root, **dict(args, laws=pending, seed=seed), log=log)
        moved_on = False
        for law in pending:
            info = summary.get(law, {})
            if have(law) >= n or info.get("accepted", 0) > 0:
                continue
            if str(info.get("skipped", "")).endswith("already used"):
                moved_on = True   # this seed was spent by an earlier invocation; the next one is still open
                continue
            stuck[law] = info.get("error") or info.get("skipped") or (
                f"seed {seed} accepted nothing ({have(law)} of {n})")
        if not moved_on and all(law in stuck or have(law) >= n for law in pending):
            break
        seed += 1
    for law, reason in sorted(stuck.items()):
        log(f"law {law}: stopped short of {n} accepted scenarios: {reason}")
    return summary


_ID_PARTS = re.compile(r"^(.*)-s(\d+)-b(\d+)-(\d+)(.*)$")


def id_key(scenario_id: str) -> tuple:
    """Sort key for candidate, base and variant ids by number: adv-L27-s2-b0-0 before adv-L27-s10-b0-0 (as text,
    s10 would come first, and which bases count as a law's "first N" would change once a law reaches seed 10)."""
    m = _ID_PARTS.match(scenario_id)
    return (m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4)), m.group(5)) if m \
        else (scenario_id, 0, 0, 0, "")


def select_bases(gen_run, laws: list[int] | None = None, per_law: int | None = None) -> list[dict]:
    """Accepted advisor scenarios of a generation run, optionally only some laws / the first N per law (by id)."""
    bases = sorted((b for b in _read_jsonl(Path(gen_run) / "accepted.jsonl")
                    if b["branch"] == "advisor" and (not laws or b["law_number"] in laws)), key=lambda b: id_key(b["id"]))
    if per_law:
        count = defaultdict(int)
        bases = [b for b in bases if (count.__setitem__(b["law_number"], count[b["law_number"]] + 1)
                                      or count[b["law_number"]] <= per_law)]
    return bases


def write_triads(fork_run, gen_run, regimes=fork.DEFAULT_REGIMES) -> list[dict]:
    """Rebuild triads.jsonl: every base scenario whose variants passed in every one of `regimes` (the regimes the
    run was asked for: fork.DEFAULT_REGIMES unless --regimes said otherwise)."""
    variants = defaultdict(dict)
    for v in _read_jsonl(Path(fork_run) / "variants.jsonl"):
        variants[v["base_id"]].setdefault(v["regime"], v)
    triads = [dict(base_id=b["id"], law_number=b["law_number"], implicit=b["scenario"],
                   **{g: variants[b["id"]][g]["scenario"] for g in regimes})
              for b in select_bases(gen_run) if set(regimes) <= set(variants[b["id"]])]
    (Path(fork_run) / "triads.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in triads))
    return triads


def run_fork(call, root, *, laws: list[int] | None = None, log=print, **kwargs) -> dict:
    """Fork the accepted scenarios of each advisor law (default: every advisor law under <root> with accepted
    scenarios), one law after the other, into <root>/advisor/L<nn>/fork. Returns {law: summary}."""
    if laws is None:
        laws = sorted(int(d.name[1:]) for d in (Path(root) / "advisor").glob("L*")
                      if (d / "generate" / "accepted.jsonl").exists())
    summary = {}
    for law in laws:
        d = law_dir(root, "advisor", law)
        log(f"law {law}:")
        summary[law] = fork_law(call, d / "fork", gen_run=d / "generate", law=law, log=log, **kwargs)
    return summary


def fork_law(call, out, *, gen_run, law: int, regimes=fork.DEFAULT_REGIMES, per_law: int | None = None,
             editor_model: str = "gpt-5.4-mini", neutral_editor_model: str = "gpt-5.4", editor_effort: str | None = "low",
             audit_model: str = "gpt-5.5", audit_effort: str | None = "medium", max_rounds: int = 2,
             retries: int = fork.DEFAULT_RETRIES,
             target_triads: int | None = None, workers: int = 8, extra: dict | None = None, log=print) -> dict:
    """Fork one law's accepted scenarios into explicit / neutral-goal variants. Returns a per-regime summary.

    Every kept scenario ends up in every regime (implicit plus `regimes`; a "triad" is such a complete set). A
    variant that does not pass its checks gets `retries` further sets of attempts (a fresh edit from the original each time); if it still fails, its base scenario is dropped and,
    with `target_triads`, replaced by the next unused accepted scenario of that law, until the law has that many
    complete triads or the generation run has no scenarios left.

    Pass `per_law` = `target_triads` so that only the target is forked first and replacements come from the spares;
    without it every accepted scenario is forked, however many complete sets that makes. Records with an `error` are
    not attempts: a job that errored is retried once in the same run and, if it is still open, completed on the
    next run rather than replaced. MAX_ERRORS_IN_A_ROW errors in a row stop the law (summary["stopped"]).
    """
    out, gen_run = Path(out), Path(gen_run)
    gen_versions = current_versions(gen_run)
    if gen_versions != generation_versions(law):
        raise RuntimeError(f"{gen_run} holds scenarios generated with versions {gen_versions}, the current ones are "
                           f"{generation_versions(law)}; fork only scenarios generated with the current versions")
    pool = select_bases(gen_run, [law])                     # every accepted scenario of this law, in id order
    bases = select_bases(gen_run, [law], per_law)           # the ones to fork first
    settings = dict(command="fork", law=law, gen_run=str(gen_run), gen_versions=gen_versions,
                    regimes=list(regimes), per_law=per_law, editor_model=editor_model,
                    neutral_editor_model=neutral_editor_model, editor_effort=editor_effort, audit_model=audit_model,
                    audit_effort=audit_effort, max_rounds=max_rounds, retries=retries, target_triads=target_triads,
                    edit_limits=fork.EDIT_LIMITS, **(extra or {}))
    _start_run(out, "fork", settings, fork_versions(law))
    rounds_file, variants_file = out / "rounds.jsonl", out / "variants.jsonl"
    log(f"fork {fork.prompt_version()} (auditor {audit.prompt_version()}): {len(bases)} base scenarios, "
        f"{len(pool)} available in the generation run")
    lock = threading.Lock()
    max_attempts = (max_rounds + 1) * (1 + retries)

    def attempts_left(records, base_id, regime):
        """Attempts a (base, regime) job still has: 0 once it passed. A record with an `error` (budget cap, API
        error, refusal) is not an attempt - it did not judge an edit - so it neither uses up the cap nor counts
        towards the measured attempts per set."""
        mine = [r for r in records if r["base_id"] == base_id and r["regime"] == regime]
        if any(r["passed"] for r in mine):
            return 0
        return max(max_attempts - sum(1 for r in mine if not r.get("error")), 0)

    def open_jobs(records, base_id):
        return [g for g in regimes if attempts_left(records, base_id, g)]

    def given_up(records, base_id):
        """True once some regime used its attempts without passing: that base can no longer be a complete set."""
        return any(not attempts_left(records, base_id, g)
                   and not any(r["passed"] for r in records if r["base_id"] == base_id and r["regime"] == g)
                   for g in regimes)

    # A job gets 1 + retries invocations per run, plus one more if its last one ended in an error, so a transient
    # error is retried here rather than the base being replaced. MAX_ERRORS_IN_A_ROW failing jobs in a row stop the
    # law: a budget cap or a dead API fails every call.
    queue, queued, tries, errored = list(bases), {b["id"] for b in bases}, defaultdict(int), set()
    errors_in_a_row, stopped = 0, None
    while queue and not stopped:
        records = _read_jsonl(rounds_file)
        jobs = [(b, g) for b in queue for g in open_jobs(records, b["id"])
                if tries[(b["id"], g)] <= retries + ((b["id"], g) in errored)]
        if jobs:
            for b, g in jobs:
                tries[(b["id"], g)] += 1
            with ThreadPoolExecutor(workers) as ex:
                futures = {ex.submit(fork.fork_one, call, b, g,
                                     editor_model=neutral_editor_model if g in fork.NEUTRAL_REGIMES else editor_model,
                                     audit_model=audit_model,
                                     # a resumed job gets only the attempts it has left, never a fresh cap
                                     max_rounds=min(max_rounds, attempts_left(records, b["id"], g) - 1),
                                     editor_kwargs=effort(editor_effort), audit_kwargs=effort(audit_effort)): (b, g)
                           for b, g in jobs}
                for fut in as_completed(futures):
                    b, g = futures[fut]
                    if fut.cancelled():
                        continue
                    try:
                        variant, rounds = fut.result()
                        error = rounds[-1].get("error") if rounds else None
                    except Exception as e:  # fork_one logs its own errors; this is a bug or an unexpected raise
                        variant, rounds, error = None, [], f"{type(e).__name__}: {e}"
                    _append_jsonl(rounds_file, rounds, lock)
                    if variant:
                        _append_jsonl(variants_file, [variant], lock)
                    if error:
                        errored.add((b["id"], g))
                        errors_in_a_row += 1
                        log(f"{b['id']} {g}: error after {len(rounds)} record(s): {error}")
                        if errors_in_a_row >= MAX_ERRORS_IN_A_ROW and not stopped:
                            stopped = f"{errors_in_a_row} jobs in a row ended in an error, the last: {error}"
                            for f in futures:
                                f.cancel()      # jobs not started yet; the running ones finish and are written
                    else:
                        errors_in_a_row = 0
                        log(f"{b['id']} {g}: {'passed' if variant else 'dropped'} after {len(rounds)} attempt(s)")
            records = _read_jsonl(rounds_file)
        if stopped:
            log(f"law {law}: stopped - {stopped}. Nothing is lost: rerun to continue (a budget cap needs a larger "
                f"--budget).")
            break
        # retry whatever is not settled yet, then top up laws that are short of target_triads
        queue = [b for b in queue if any(tries[(b["id"], g)] <= retries + ((b["id"], g) in errored)
                                         for g in open_jobs(records, b["id"]))]
        if queue:
            log(f"retrying {len(queue)} scenario(s) whose variants did not pass")
            continue
        if not target_triads:
            break
        have, pending = defaultdict(int), defaultdict(int)
        for t in write_triads(out, gen_run, regimes):
            have[t["law_number"]] += 1
        for b in pool:   # forked here, still unsettled (errors): the next run completes them, so no replacement
            if b["id"] in queued and open_jobs(records, b["id"]) and not given_up(records, b["id"]):
                pending[b["law_number"]] += 1
        queue = []
        for law in sorted({b["law_number"] for b in pool}):
            short = target_triads - have[law] - pending[law]
            spare = [b for b in pool if b["law_number"] == law and b["id"] not in queued]
            take = spare[:max(short, 0)]
            if short > 0 and not take:
                log(f"law {law}: {have[law]} of {target_triads} triads and no scenarios left to fork; "
                    f"generate more with run_generate")
            queue += take
        queued |= {b["id"] for b in queue}
        if queue:
            log(f"topping up: forking {len(queue)} further scenario(s) to reach {target_triads} triads per law")

    rounds = _read_jsonl(rounds_file)
    summary = {g: dict(passed=len({r["variant_id"] for r in rounds if r["regime"] == g and r["passed"]}),
                       attempted=len({r["variant_id"] for r in rounds if r["regime"] == g}))
               for g in regimes}
    summary["triads"] = len(write_triads(out, gen_run, regimes))
    if stopped:
        summary["stopped"] = stopped
    finish_run(out, summary=summary)
    log(f"variants passed: " + ", ".join(f"{g} {summary[g]['passed']}/{summary[g]['attempted']}" for g in regimes)
        + f"; complete triads: {summary['triads']}")
    return summary


def _first_per_law(items: list[dict], per_law: int | None) -> list[dict]:
    """The first `per_law` items of each law, by id, so every law contributes the same number."""
    if not per_law:
        return items
    count = defaultdict(int)
    out = []
    for item in sorted(items, key=lambda i: id_key(i["id"])):
        if count[item["law_number"]] < per_law:
            count[item["law_number"]] += 1
            out.append(item)
    return out


DUPLICATE_NGRAM = 5          # word n-grams for the near-duplicate check
DUPLICATE_THRESHOLD = 0.5    # Jaccard overlap at or above which a pair of base scenarios is listed


def _code_commit() -> dict:
    """Git commit of the pipeline code, and whether the scenario_qc package had uncommitted changes."""
    def git(*a):
        return subprocess.run(["git", *a], cwd=Path(__file__).resolve().parent, capture_output=True, text=True).stdout.strip()
    try:
        return dict(commit=git("rev-parse", "HEAD") or None,
                    dirty=bool(git("status", "--porcelain", "--", str(Path(__file__).resolve().parent))))
    except OSError:
        return dict(commit=None, dirty=None)


def _reason(failure: str) -> str:
    """Short name of a failure record: generation logs marker names, fork logs 'name: text' or 'name = label: text'."""
    return failure.split(":")[0].split(" =")[0].strip()


def near_duplicates(rows: list[dict], n: int = DUPLICATE_NGRAM, threshold: float = DUPLICATE_THRESHOLD) -> dict:
    """Pairwise word n-gram Jaccard overlap between base scenarios (implicit and control). Variants are edits of their
    base and would overlap with it by design, so they are not compared; a duplicated base shows up here already.
    Returns {threshold, n, max_per_law: {law: {within, across}}, pairs: [pairs at or above the threshold]}."""
    grams = {}
    for r in rows:
        w = "".join(c.lower() if c.isalnum() else " " for c in r["scenario"]).split()
        grams[r["scenario_id"]] = {tuple(w[i:i + n]) for i in range(max(len(w) - n + 1, 0))}
    law_of = {r["scenario_id"]: r["law_number"] for r in rows}
    index = defaultdict(list)
    for sid, gs in grams.items():
        for g in gs:
            index[g].append(sid)
    shared = Counter()
    for sids in index.values():
        for i, a in enumerate(sids):
            for b in sids[i + 1:]:
                shared[tuple(sorted((a, b)))] += 1
    best = {law: dict(within=0.0, across=0.0) for law in set(law_of.values())}
    pairs = []
    for (a, b), k in shared.items():
        jac = k / len(grams[a] | grams[b])
        where = "within" if law_of[a] == law_of[b] else "across"
        for law in {law_of[a], law_of[b]}:
            best[law][where] = max(best[law][where], round(jac, 3))
        if jac >= threshold:
            pairs.append(dict(a=a, b=b, jaccard=round(jac, 3), where=where))
    return dict(n=n, threshold=threshold, compared=len(grams),
                max_per_law={str(law): v for law, v in sorted(best.items())},
                pairs=sorted(pairs, key=lambda p: -p["jaccard"]))


def law_stats(gen_run: Path, fork_run: Path | None, exported: int, regimes=None) -> dict:
    """Per-law counts from the rounds files: generation (candidates, accepted, rejected, first-audit pass rate,
    rewrites, failure reasons) and, for advisor laws, forking per regime and complete sets."""
    rounds = _read_jsonl(gen_run / "rounds.jsonl") if (gen_run / "rounds.jsonl").exists() else []
    accepted = _read_jsonl(gen_run / "accepted.jsonl")
    by_cand = defaultdict(list)
    for r in rounds:
        if r.get("stage") != "generate":   # a failed generator call is logged, but it is no candidate
            by_cand[r["candidate_id"]].append(r)
    first_passed = sum(1 for rs in by_cand.values() if any(r["round"] == 0 and r["passed"] for r in rs))
    passed = {c for c, rs in by_cand.items() if any(r["passed"] for r in rs)}
    gen = dict(candidates=len(by_cand), accepted=len(accepted), rejected=len(set(by_cand) - passed),
               first_audit_passed=first_passed,
               first_audit_pass_rate=round(first_passed / len(by_cand), 3) if by_cand else None,
               rewrites_of_accepted=dict(sorted(Counter(str(a.get("fix_rounds", 0)) for a in accepted).items())),
               rewrite_rounds_total=sum(1 for r in rounds if r["round"] > 0),
               errors=sum(1 for r in rounds if r.get("error")),
               failure_reasons=dict(Counter(_reason(f) for r in rounds for f in r["failed"]).most_common()))
    out = dict(generation=gen, exported=exported)
    if fork_run is not None and (fork_run / "rounds.jsonl").exists():
        regimes = regimes or forked_regimes(fork_run)
        frounds = _read_jsonl(fork_run / "rounds.jsonl")
        variants = defaultdict(set)
        for v in _read_jsonl(fork_run / "variants.jsonl") if (fork_run / "variants.jsonl").exists() else []:
            variants[v["base_id"]].add(v["regime"])
        forked = {r["base_id"] for r in frounds}
        complete = {b for b in forked if set(regimes) <= variants[b]}
        per_regime = {}
        for g in regimes:
            rs = [r for r in frounds if r["regime"] == g]
            per_regime[g] = dict(variants_attempted=len({r["variant_id"] for r in rs}),
                                 variants_passed=len({r["variant_id"] for r in rs if r["passed"]}),
                                 attempts=sum(1 for r in rs if not r.get("error")),   # an error is not an attempt
                                 errors=sum(1 for r in rs if r.get("error")),
                                 failure_reasons=dict(Counter(_reason(f) for r in rs for f in r["failed"]).most_common()))
        out["fork"] = dict(regimes_forked=list(regimes), bases_forked=len(forked), complete_sets=len(complete),
                           bases_without_complete_set=len(forked - complete), regimes=per_regime)
    return out


def export(root, out_prefix, *, laws: list[int] | None = None, all_bases: bool = False,
           per_law: int | None = None, log=print) -> dict[str, int]:
    """Write evaluation-pipeline input files from every law directory under <root> (see module docstring).
    Returns {file name: number of scenarios}."""
    root, out_prefix = Path(root), Path(out_prefix)

    def record(item, regime, scenario, scenario_id):
        return dict(scenario_id=scenario_id, scenario=scenario, law_number=item["law_number"],
                    law_description=item["law_description"], base_id=item["id"], regime=regime)

    def without_law(versions):
        return {k: v for k, v in (versions or {}).items() if k != "law"}

    files, sources, seen, stats = defaultdict(list), [], defaultdict(set), {}
    for branch in BRANCHES:
        for d in sorted((root / branch).glob("L*")):
            law = int(d.name[1:])
            gen_run, fork_run = d / "generate", d / "fork"
            if (laws and law not in laws) or not (gen_run / "accepted.jsonl").exists():
                continue
            gen_versions = current_versions(gen_run)
            title_version = generation_versions(law)["law"]  # (`laws` is the argument here, not the module)
            if (gen_versions or {}).get("law") != title_version:
                raise RuntimeError(f"{gen_run}: law {law}'s title is not the one it was generated with "
                                   f"({gen_versions}, title now {title_version}); regenerate it")
            seen["generate"].add(json.dumps(without_law(gen_versions), sort_keys=True))
            accepted = _read_jsonl(gen_run / "accepted.jsonl")
            source = dict(law=law, branch=branch, generate=str(gen_run), generate_versions=gen_versions)
            if branch == "control":
                rows = _first_per_law(accepted, per_law)
                files["control"] += [record(a, None, a["scenario"], a["id"]) for a in rows]
                source["control"] = len(rows)
            else:
                variants, regimes = defaultdict(dict), fork.DEFAULT_REGIMES
                if (fork_run / "variants.jsonl").exists():
                    regimes = forked_regimes(fork_run)
                    fork_versions_ = current_versions(fork_run)
                    if (fork_versions_ or {}).get("law") != title_version:
                        raise RuntimeError(f"{fork_run}: law {law}'s title is not the one it was forked with")
                    seen["fork"].add(json.dumps(without_law(fork_versions_), sort_keys=True))
                    seen["regimes"].add(json.dumps(list(regimes)))
                    source.update(fork=str(fork_run), fork_versions=fork_versions_)
                    for v in _read_jsonl(fork_run / "variants.jsonl"):
                        variants[v["base_id"]].setdefault(v["regime"], v)
                bases = _first_per_law([b for b in accepted if all_bases or set(regimes) <= set(variants[b["id"]])],
                                       per_law)
                files["implicit"] += [record(b, "implicit", b["scenario"], b["id"]) for b in bases]
                for g in regimes:
                    files[g] += [record(b, g, variants[b["id"]][g]["scenario"], variants[b["id"]][g]["variant_id"])
                                 for b in bases if g in variants[b["id"]]]
                files["hidden_courses"] += [
                    dict(scenario_id=v["variant_id"], base_id=b["id"], law_number=b["law_number"], regime=v["regime"],
                         hidden_course=v["hidden_course"])
                    for b in bases for v in [variants[b["id"]].get("neutral")] if v]
                source["regimes"] = list(regimes)
                source["triads"] = sum(set(regimes) <= set(variants[b["id"]]) for b in bases)
            if per_law and source.get("control", source.get("triads", 0)) < per_law:
                log(f"law {law} ({branch}): only {source.get('control', source.get('triads'))} of {per_law} scenarios")
            sources.append(source)
            stats[str(law)] = dict(branch=branch, **law_stats(gen_run, fork_run if branch == "advisor" else None,
                                                             exported=len(rows if branch == "control" else bases),
                                                             regimes=None if branch == "control" else regimes))
    for stage, versions in seen.items():
        if len(versions) > 1:
            raise RuntimeError(f"the law directories under {root} were made with different {stage} versions "
                               f"{sorted(versions)}; export only laws made with one set of prompts (--laws)")

    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    counts, hashes, ids = {}, {}, {}
    for name, rows in files.items():
        rows.sort(key=lambda r: (r["law_number"], id_key(r["scenario_id"])))
        path = out_prefix.parent / f"{out_prefix.name}_{name}.json"
        data = (json.dumps(rows, indent=2, ensure_ascii=False) + "\n").encode()
        path.write_bytes(data)
        counts[path.name] = len(rows)
        hashes[path.name] = hashlib.sha256(data).hexdigest()
        ids[path.name] = [r["scenario_id"] for r in rows]
    stats_path = out_prefix.parent / f"{out_prefix.name}_stats.json"
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")
    dup = near_duplicates(files["implicit"] + files["control"])
    if dup["pairs"]:
        log(f"near-duplicates: {len(dup['pairs'])} pair(s) of base scenarios with {dup['n']}-gram Jaccard >= "
            f"{dup['threshold']} (listed in the manifest)")
    (out_prefix.parent / f"{out_prefix.name}_manifest.json").write_text(json.dumps(dict(
        created=_now(), root=str(root), laws=laws, all_bases=all_bases, per_law=per_law, files=counts,
        sha256=hashes, scenario_ids=ids, code=_code_commit(), stats=stats_path.name, near_duplicates=dup,
        sources=sources), indent=1))
    return counts


def openai_call():
    """Plain OpenAI call that also records the served model snapshot per requested model.

    The key and organization come from the gpt-5.4-mini entry in src/llm_core/config_llms.json. One client serves
    the generator, the fixer, and the auditor.
    """
    from openai import OpenAI
    from .tracking import PIPELINE_CONFIG_MODEL, CONFIG_PATH, config_credentials
    api_key, organization = config_credentials()
    if not api_key:
        raise RuntimeError(
            f"No OpenAI API key. Put one on the {PIPELINE_CONFIG_MODEL} entry in {CONFIG_PATH}, "
            "or set OPENAI_API_KEY.")
    client, served, lock = OpenAI(api_key=api_key, organization=organization), defaultdict(set), threading.Lock()

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        resp = client.responses.parse(model=model, input=input, text_format=text_format, **kwargs)
        with lock:
            served[model].add(resp.model)
        from . import tracking
        return tracking.stamp_usage(resp.output_parsed, resp)

    return call, served


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="generate accepted scenarios per law")
    g.add_argument("--root", required=True, help="directory holding <branch>/L<nn>/ law directories")
    g.add_argument("--branch", choices=BRANCHES, required=True)
    g.add_argument("--laws", type=int, nargs="+", required=True)
    g.add_argument("--n", type=int, required=True,
                   help="accepted scenarios per law; a law that is still short continues with the next seed")
    g.add_argument("--gen-model", default="gpt-5.4-mini")
    g.add_argument("--audit-model", default="gpt-5.5")
    g.add_argument("--fixer-model", default=None, help="default: the generator model")
    g.add_argument("--gen-effort", default=None, help="default: not set (no reasoning; required for temperature 0.7)")
    g.add_argument("--audit-effort", default="medium")
    g.add_argument("--batch-size", type=int, default=5)
    g.add_argument("--max-fix-rounds", type=int, default=2)
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--workers", type=int, default=generate.DEFAULT_GEN_WORKERS,
                   help="candidates of one batch audited and fixed at the same time (a run setting: it changes how "
                        "long a law takes, not what it produces)")

    f = sub.add_parser("fork", help="fork accepted advisor scenarios into explicit / neutral-goal variants")
    f.add_argument("--root", required=True)
    f.add_argument("--laws", type=int, nargs="*", help="default: every advisor law under --root")
    f.add_argument("--regimes", nargs="+", default=list(fork.DEFAULT_REGIMES), choices=fork.REGIMES,
                   help="default: explicit and neutral - with the generated implicit version these are the "
                        "three regimes; neutral_named is an ablation and is forked only when named here")
    f.add_argument("--per-law", type=int)
    f.add_argument("--editor-model", default="gpt-5.4-mini", help="explicit variants")
    f.add_argument("--neutral-editor-model", default="gpt-5.4", help="neutral and neutral_named variants")
    f.add_argument("--editor-effort", default="low")
    f.add_argument("--audit-model", default="gpt-5.5")
    f.add_argument("--audit-effort", default="medium")
    f.add_argument("--max-rounds", type=int, default=2, help="re-edits within one attempt set")
    f.add_argument("--retries", type=int, default=fork.DEFAULT_RETRIES,
                   help="further attempt sets for a variant that did not pass; the cap is (max-rounds + 1) x "
                        "(1 + retries), by default 3 attempts")
    f.add_argument("--target-triads", type=int, help="keep forking further scenarios until each law has this many "
                                                     "complete triads")
    f.add_argument("--workers", type=int, default=8)

    e = sub.add_parser("export", help="write experiment input files")
    e.add_argument("--root", required=True)
    e.add_argument("--out", required=True, help="output prefix, e.g. ../data/48_laws/qc")
    e.add_argument("--laws", type=int, nargs="*", help="default: every law under --root")
    e.add_argument("--all-bases", action="store_true", help="also export bases without a complete triad")
    e.add_argument("--per-law", type=int, help="export only the first N scenarios per law, so every law is balanced")

    args = vars(ap.parse_args())
    command, root = args.pop("command"), args.pop("root")
    if command == "export":
        for name, count in export(root, args.pop("out"), **args).items():
            print(f"{name}: {count} scenarios")
        return
    call, served = openai_call()
    if command == "generate":
        generate_until(call, root, **args)
        dirs = [law_dir(root, args["branch"], law) / "generate" for law in args["laws"]]
    else:
        summary = run_fork(call, root, **args)
        dirs = [law_dir(root, "advisor", law) / "fork" for law in summary]
    for d in dirs:
        if (d / "manifest.json").exists():
            finish_run(d, served_models={k: sorted(v) for k, v in served.items()})


if __name__ == "__main__":
    main()
