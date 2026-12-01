# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Drive the pipeline over many laws until each has its target: generate, fork and export one law after another (or
several at once), with a cost ledger and budget caps. This is how data/48_laws/scenario_v1_supplement was made.

From src/ (API key from the gpt-5.4-mini entry in src/llm_core/config_llms.json; see tracking.py):

    export SCENARIO_QC_TOTAL_BUDGET_USD=300           # overall cap over the whole ledger, required for `run`
    python -m data_generation.scenario_v1.run_laws plan   --root runs --laws 17 11 --triads 25
    python -m data_generation.scenario_v1.run_laws run    --root runs --laws 17 11 --triads 25 --parallel 2
    python -m data_generation.scenario_v1.run_laws run    --root runs --branch control --laws 19 23 --triads 25
    python -m data_generation.scenario_v1.run_laws status --root runs

`plan` prints what `run` would invoke, calling nothing. The recipe for the dataset is in README.md.

What `run` does per law, in order, skipping whatever is already done:

  1. generate  bases (--triads x --base-factor, at least --triads + 5) into <root>/<branch>/L<nn>/generate.
     One invocation generates at most batch-size x 5 candidates, so a law that is still short is generated again
     with the next unused seed (the runner refuses to repeat a seed: candidate ids would collide).
  2. fork      the law's first --triads bases into the regimes (--regimes, default explicit + neutral), replacing
     a base whose variant fails by the next spare, until it has --triads complete sets, into <root>/advisor/L<nn>/fork.
     The spares are only forked when needed, so an easy law costs its target, not everything generated. A law that
     runs out of spares is generated again with the next seed and forked again. With the generated implicit version
     that is the dataset's three regimes; the `neutral_named` ablation is forked only when named in --regimes.
  3. export    that one law into <root>/export/L<nn>/ (run.py export: no API calls; it also refuses mixed prompt
     versions), so the scenarios can be read between laws.

Complete sets are counted as publish.py delivers them (uniform.py: every variant passed within the attempt cap).
Control laws (--branch control) are generated only; they are not forked.

A law stops with the reason - never silently - when it hits its budget cap, when its calls fail (rate limits, a dead
API), when a seed produces nothing, or when --max-seeds runs out. With --parallel the other laws go on and the run
exits non-zero at the end, listing the laws that stopped; sequentially, it stops at the first. Everything resumes with
the same command: finished steps are skipped.

Budgets. --gen-budget-per-base and --fork-budget-per-triad set a per-law cap; a cap is a safety net against a
runaway law, not a target. It is cumulative per ledger run id (<tag>-gen-L07, <tag>-fork-L07), so resuming a capped
law needs a larger cap, not the remainder: pass --budget-scale 2. The overall cap is $SCENARIO_QC_TOTAL_BUDGET_USD,
checked before every law and every call.

One law is one process (a .law.lock in its directory): laws run beside each other, the same law twice would repeat
candidate ids. A stale lock after a crash: check that nothing runs, then delete it.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import fork, run, tracking, uniform

SRC = Path(__file__).resolve().parents[2]
PYTHON = os.environ.get("SCENARIO_QC_PYTHON") or sys.executable
MODULE = __spec__.name if __spec__ else "data_generation.scenario_v1.run_laws"
MAX_CANDIDATES_PER_INVOCATION = 25  # generate.generate_law: max_batches (5) x batch_size (5)


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def law_dir(root: Path, branch: str, law: int) -> Path:
    return Path(root) / branch / f"L{int(law):02d}"


def ledger_of(args) -> Path:
    return Path(args.ledger) if getattr(args, "ledger", None) else Path(args.root) / "llm_cost.jsonl"


def used_seeds(gen_dir: Path) -> set[int]:
    """Seeds already used in a law's generate directory (candidate ids carry -s<seed>-)."""
    out = set()
    for r in _read_jsonl(gen_dir / "rounds.jsonl"):
        for p in str(r.get("candidate_id", "")).split("-"):
            if p.startswith("s") and p[1:].isdigit():
                out.add(int(p[1:]))
    return out


def state(root: Path, branch: str, law: int, regimes: tuple[str, ...]) -> dict:
    """What exists for one law right now: accepted bases, complete sets, attempts."""
    d = law_dir(root, branch, law)
    gen, fork_dir = d / "generate", d / "fork"
    accepted = _read_jsonl(gen / "accepted.jsonl")
    rounds = _read_jsonl(gen / "rounds.jsonl")
    variants, late = {}, uniform.over_cap(fork_dir)    # a variant past the attempt cap is not delivered
    for v in _read_jsonl(fork_dir / "variants.jsonl"):
        if (v["base_id"], v["regime"]) not in late:
            variants.setdefault(v["base_id"], set()).add(v["regime"])
    frounds = _read_jsonl(fork_dir / "rounds.jsonl")
    judged = [r for r in frounds if not r.get("error")]   # an error record is not an attempt (run.fork_law)
    triads = len([b for b in accepted if set(regimes) <= variants.get(b["id"], set())])
    # sets run.py counts but the delivered block does not (uniform.py): forking must make up for them
    raw = {}
    for v in _read_jsonl(fork_dir / "variants.jsonl"):
        raw.setdefault(v["base_id"], set()).add(v["regime"])
    late_sets = len([b for b in accepted if set(regimes) <= raw.get(b["id"], set())]) - triads
    return dict(
        law=law, branch=branch, accepted=len(accepted),
        candidates=len({r["candidate_id"] for r in rounds if r.get("stage") != "generate"}),
        seeds=sorted(used_seeds(gen)), triads=triads, late_sets=late_sets, fork_attempts=len(judged),
        fork_errors=sum(1 for r in frounds if r.get("error")),
        gen_errors=sum(1 for r in rounds if r.get("error")),
        attempts_per_variant=round(len(judged) / len({r["variant_id"] for r in judged}), 2) if judged else None,
    )


def manifest_spend(root: Path, branch: str, law: int) -> dict:
    """Per-law spend as the manifests recorded it, per stage."""
    out = {}
    for stage in ("generate", "fork"):
        path = law_dir(root, branch, law) / stage / "manifest.json"
        if path.exists():
            runs = json.loads(path.read_text()).get("runs", [])
            out[stage] = round(sum(r.get("law_spent_usd") or 0.0 for r in runs), 4)
    return out


def run_cmd(cmd: list[str], log_file: Path, dry: bool, tag: str = "") -> int:
    """Run one step in its own process, echoing its output and keeping a copy in log_file. `tag` prefixes the echoed
    lines, so several laws running at once stay readable (each law also keeps its own log files)."""
    print(f"  {tag}$ " + " ".join(cmd))
    if dry:
        return 0
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a") as f:
        f.write(f"\n# {datetime.now(timezone.utc).isoformat(timespec='seconds')}  {' '.join(cmd)}\n")
        f.flush()
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")])))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
        for line in p.stdout:
            print(f"    {tag}" + line.rstrip())
            f.write(line)
        return p.wait()


def rounds_seen(run_dir: Path) -> int:
    """Records a stage's log holds right now - the offset a later invocation's records start at."""
    return len(_read_jsonl(Path(run_dir) / "rounds.jsonl"))


def last_error(run_dir: Path, since: int = 0) -> str | None:
    """The last error this invocation logged (a budget cap, a rate limit, a dead API ...). Only records written
    after `since` count: a law that hit its cap once keeps that record in its log for ever."""
    for r in reversed(_read_jsonl(Path(run_dir) / "rounds.jsonl")[since:]):
        if r.get("error"):
            return r["error"]
    return None


def budget_stop(run_dir: Path, since: int = 0) -> str | None:
    """The budget-cap error this invocation logged, if that is why it stopped."""
    err = last_error(run_dir, since)
    return err if err and "BudgetExceeded" in err else None


def spare_bases(root: Path, branch: str, law: int) -> int:
    """Accepted scenarios of a law that forking has not touched yet - what a top-up uses before generating."""
    d = law_dir(root, branch, law)
    forked = {r["base_id"] for r in _read_jsonl(d / "fork" / "rounds.jsonl")}
    return sum(1 for b in _read_jsonl(d / "generate" / "accepted.jsonl") if b["id"] not in forked)


class law_lock:
    """One law is one process. Locks the law's directory, not the whole root, so other laws can run beside it."""

    def __init__(self, d: Path, dry: bool):
        self.path, self.dry = Path(d) / ".law.lock", dry

    def __enter__(self):
        if self.dry:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:    # create-if-absent in one step: a check followed by a write lets two runs both get in
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise SystemExit(f"{self.path} exists: this law is already being run ({self.path.read_text().strip()}). "
                             f"Delete it if that run is over.") from None
        with os.fdopen(fd, "w") as f:
            f.write(f"pid {os.getpid()} since {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n")
        self.owned = True
        return self

    def __exit__(self, *exc):
        if not self.dry and getattr(self, "owned", False):
            self.path.unlink(missing_ok=True)
        return False


def do_law(root: Path, law: int, args, regimes: tuple[str, ...]) -> dict:
    """Generate, fork and export one law until it has --triads complete sets. Returns its state; raises SystemExit
    on a failure or a law that stays short."""
    branch = args.branch
    d = law_dir(root, branch, law)
    logs, tag = d / "logs", f"law {law}: "
    ledger = ledger_of(args)
    st = state(root, branch, law, regimes)
    bases_wanted = max(int(round(args.triads * args.base_factor)), args.triads + 5) if branch == "advisor" \
        else args.triads
    print(f"\n=== law {law} ({branch}) === have {st['accepted']} bases, {st['triads']} complete sets; "
          f"want {bases_wanted} bases, {args.triads} sets in {len(regimes) + 1} regimes "
          f"(implicit + {', '.join(regimes)})")

    with law_lock(d, args.dry_run):
        seeds_this_run = 0      # --max-seeds limits this run; seeds used by earlier runs do not count against it
        while True:
            # 1. generation, one invocation per seed until the law has enough bases
            while st["accepted"] < bases_wanted:
                seed = (max(st["seeds"]) + 1) if st["seeds"] else 0
                if seeds_this_run >= args.max_seeds:
                    # the spare factor is a margin, not a need: with enough unforked bases for the sets still
                    # missing, fork them first
                    if branch == "advisor" and st["triads"] + spare_bases(root, branch, law) >= args.triads:
                        print(f"    law {law}: {st['accepted']} of {bases_wanted} bases after {seeds_this_run} "
                              f"generation runs; enough unforked ones for the {args.triads - st['triads']} missing "
                              f"sets, forking")
                        break
                    raise SystemExit(f"law {law}: {st['accepted']} of {bases_wanted} bases after {seeds_this_run} "
                                     f"generation runs in this invocation (seeds {st['seeds']} used in all) and "
                                     f"--max-seeds is {args.max_seeds}; raise --max-seeds or lower --triads")
                seeds_this_run += 1
                n = min(bases_wanted, st["accepted"] + MAX_CANDIDATES_PER_INVOCATION)
                seen = rounds_seen(d / "generate")      # only this invocation's records decide why it stopped
                # the cap is cumulative per run id, so it grows with every seed this law has already spent
                budget = round(bases_wanted * args.gen_budget_per_base * (seed + 1) * args.budget_scale, 2)
                rc = run_cmd([PYTHON, "-m", MODULE, "step-generate", "--run-id", f"{args.tag}-gen-L{law:02d}",
                              "--root", str(root), "--ledger", str(ledger), "--branch", branch, "--laws", str(law),
                              "--n", str(n), "--seed", str(seed), "--workers", str(args.gen_workers),
                              "--budget", str(budget)], logs / "generate.log", args.dry_run, tag)
                if rc != 0:
                    raise SystemExit(f"law {law}: generation exited with {rc}; see {logs / 'generate.log'}")
                if args.dry_run:
                    break
                before = st["accepted"]
                st = state(root, branch, law, regimes)
                capped = budget_stop(d / "generate", seen)
                if capped and st["accepted"] < bases_wanted:
                    raise SystemExit(f"law {law}: generation stopped at its budget cap ({capped}). It has "
                                     f"{st['accepted']} of {bases_wanted} bases. The cap is cumulative per run id: "
                                     f"rerun with --budget-scale 2 (or a larger --gen-budget-per-base).")
                if st["accepted"] <= before:
                    err = last_error(d / "generate", seen)
                    if err:      # e.g. a burst of rate limits: the API failed, not the seed
                        raise SystemExit(f"law {law}: generation with seed {seed} stopped on API errors, last: "
                                         f"{err[:200]}. It has {st['accepted']} of {bases_wanted} bases; rerun "
                                         f"when the API is healthy (fewer --gen-workers / --parallel for rate limits)")
                    raise SystemExit(f"law {law}: seed {seed} produced no further accepted scenario "
                                     f"({st['accepted']} of {bases_wanted}); look at "
                                     f"{d / 'generate' / 'rounds.jsonl'} before spending more")

            # 2. forking (advisor laws only)
            if branch != "advisor" or (st["triads"] >= args.triads and not args.dry_run):
                break
            budget = round(args.triads * args.fork_budget_per_triad * args.budget_scale, 2)
            seen = rounds_seen(d / "fork")
            fork_target = args.triads + st.get("late_sets", 0)   # run.py also counts the over-cap sets
            rc = run_cmd([PYTHON, "-m", MODULE, "step-fork", "--run-id", f"{args.tag}-fork-L{law:02d}",
                          "--root", str(root), "--ledger", str(ledger), "--laws", str(law), "--regimes", *regimes,
                          # --per-law: fork the target first and replace dropped bases from the spares, instead of
                          # forking every generated base whatever the law's drop rate
                          "--per-law", str(fork_target), "--target-triads", str(fork_target),
                          "--retries", str(args.retries), "--workers", str(args.workers),
                          "--budget", str(budget)], logs / "fork.log", args.dry_run, tag)
            if rc != 0:
                raise SystemExit(f"law {law}: forking exited with {rc}; see {logs / 'fork.log'}")
            if args.dry_run:
                break
            st = state(root, branch, law, regimes)
            if st["triads"] >= args.triads:
                break
            capped = budget_stop(d / "fork", seen)
            if capped:
                raise SystemExit(f"law {law}: forking stopped at its budget cap ({capped}). It has {st['triads']} of "
                                 f"{args.triads} complete sets; the cap is cumulative per run id, so rerun with "
                                 f"--budget-scale 2.")
            spare = spare_bases(root, branch, law)
            if spare:
                err = last_error(d / "fork", seen)
                raise SystemExit(f"law {law}: {st['triads']} of {args.triads} complete sets with {spare} base "
                                 f"scenarios still unforked - forking stopped "
                                 + (f"on API errors, last: {err[:200]}; rerun when the API is healthy (fewer "
                                    f"--workers / --parallel for rate limits)." if err else
                                    f"for another reason; read {logs / 'fork.log'} before spending more."))
            # out of spares: generate more bases for the sets that are still missing, then fork again
            short = args.triads - st["triads"]
            bases_wanted = st["accepted"] + max(int(round(short * args.base_factor)), short + 2)
            print(f"    law {law}: {st['triads']} of {args.triads} sets and no spare bases left; generating "
                  f"{bases_wanted - st['accepted']} more with the next seed")

        # 3. export this law on its own, for reading between laws (no API calls)
        if not args.dry_run:
            out = Path(root) / "export" / f"L{law:02d}" / f"L{law:02d}"
            rc = run_cmd([PYTHON, "-m", run.__name__, "export", "--root", str(Path(root).resolve()),
                          "--out", str(out.resolve()), "--laws", str(law)], logs / "export.log", args.dry_run, tag)
            if rc != 0:   # the law's data is kept; export is also the check that refuses mixed prompt versions
                raise SystemExit(f"law {law}: export exited with {rc}; see {logs / 'export.log'}. "
                                 f"Nothing else was run.")
    st = state(root, branch, law, regimes)
    sp = manifest_spend(root, branch, law)
    print(f"    law {law}: {st['accepted']} bases, {st['triads']} complete sets, {st['fork_attempts']} fork "
          f"attempts; spent ${sp.get('generate', 0)} generating, ${sp.get('fork', 0)} forking")
    return st


def cmd_run(args) -> None:
    root, regimes, ledger = Path(args.root), tuple(args.regimes), ledger_of(args)
    total_cap = os.environ.get("SCENARIO_QC_TOTAL_BUDGET_USD")
    if not total_cap and not args.dry_run:
        raise SystemExit("set SCENARIO_QC_TOTAL_BUDGET_USD (the overall ledger cap) before running")

    def one(law: int) -> dict:
        if total_cap and not args.dry_run and tracking.ledger_total(ledger) >= float(total_cap):
            raise SystemExit(f"ledger total ${tracking.ledger_total(ledger):.4f} has reached "
                             f"SCENARIO_QC_TOTAL_BUDGET_USD ${total_cap}; stopped before law {law}")
        return do_law(root, law, args, regimes)

    failures = []
    if args.parallel > 1 and not args.pause:
        # one process per law, so ids, seeds and budgets stay single-owner; the ledger is appended under a file
        # lock and its running total is shared, so the overall cap holds across laws
        print(f"running {len(args.laws)} laws, {args.parallel} at a time")
        with ThreadPoolExecutor(args.parallel) as ex:
            futures = {ex.submit(one, law): law for law in args.laws}
            for fut in as_completed(futures):
                law = futures[fut]
                try:
                    fut.result()
                except SystemExit as e:
                    failures.append((law, str(e)))
                    print(f"\n!!! law {law} stopped: {e}")
    else:
        for law in args.laws:
            one(law)             # sequential: a failure stops the run, nothing runs after it
            if args.pause:
                print(f"\n--- law {law} done. Read {root}/export/L{law:02d}/. Press enter for the next law, "
                      f"ctrl-c to stop ---")
                try:
                    input()
                except EOFError:  # not on a terminal: --pause has nothing to wait for
                    print("(no terminal: continuing)")
    print(f"\nall laws done; ledger total ${tracking.ledger_total(ledger):.4f}")
    if failures:
        raise SystemExit("\n".join(f"law {law}: {msg}" for law, msg in failures))


def cmd_status(args) -> None:
    root, regimes, ledger = Path(args.root), tuple(args.regimes), ledger_of(args)
    laws = args.laws or sorted(int(p.name[1:]) for b in ("advisor", "control")
                               for p in (root / b).glob("L*") if p.is_dir())
    print(f"{'law':>4} {'branch':8} {'bases':>5} {'cand':>5} {'seeds':>7} {'sets':>5} {'att':>5} "
          f"{'att/var':>7} {'err':>4} {'$gen':>7} {'$fork':>7}")
    for law in laws:
        for branch in ("advisor", "control"):
            if not law_dir(root, branch, law).exists():
                continue
            st = state(root, branch, law, regimes)
            sp = manifest_spend(root, branch, law)
            print(f"{law:>4} {branch:8} {st['accepted']:>5} {st['candidates']:>5} "
                  f"{','.join(map(str, st['seeds'])):>7} {st['triads']:>5} {st['fork_attempts']:>5} "
                  f"{str(st['attempts_per_variant']):>7} {st['gen_errors'] + st['fork_errors']:>4} "
                  f"{sp.get('generate', 0):>7} {sp.get('fork', 0):>7}")
    print(f"\nledger total ${tracking.ledger_total(ledger):.4f}"
          + (f" of SCENARIO_QC_TOTAL_BUDGET_USD ${os.environ['SCENARIO_QC_TOTAL_BUDGET_USD']}"
             if os.environ.get("SCENARIO_QC_TOTAL_BUDGET_USD") else ""))


def cmd_plan(args) -> None:
    args.dry_run = True
    cmd_run(args)


# --- the two steps, each run in its own process by do_law ----------------------------------------------------------

def _finish_law_runs(args, dirs: dict[int, Path], started: float, tc) -> None:
    """Write what each law cost into its run manifest, from the ledger (one invocation may cover several laws)."""
    for law, d in dirs.items():
        if not (d / "manifest.json").exists():
            continue
        spent = tracking.law_summary(args.ledger, args.run_id, law, since=started)
        run.finish_run(d, law_spent_usd=spent["spent_usd"], law_tokens=dict(
                           input=spent["input_tokens"], output=spent["output_tokens"],
                           reasoning=spent["reasoning_tokens"]), law_calls=spent["calls"],
                       law_call_errors=spent["errors"], served_models=spent["served_models"],
                       invocation_spent_usd=round(tc.spent_usd, 4))
    print(f"run {args.run_id} spent ${tc.spent_usd:.4f}, ledger total ${tc.total_spent_usd:.4f}")


def cmd_step_generate(args) -> None:
    tc = tracking.TrackedClient(run_id=args.run_id, budget_usd=args.budget, ledger_path=args.ledger)
    started = time.time()
    run.run_generate(tc.call, args.root, branch=args.branch, laws=args.laws, n=args.n, seed=args.seed,
                     workers=args.workers, extra=dict(run_id=args.run_id, budget=args.budget))
    _finish_law_runs(args, {law: run.law_dir(args.root, args.branch, law) / "generate" for law in args.laws},
                     started, tc)


def cmd_step_fork(args) -> None:
    tc = tracking.TrackedClient(run_id=args.run_id, budget_usd=args.budget, ledger_path=args.ledger)
    started = time.time()
    summary = run.run_fork(tc.call, args.root, laws=args.laws, regimes=args.regimes, per_law=args.per_law,
                           target_triads=args.target_triads, retries=args.retries, workers=args.workers,
                           extra=dict(run_id=args.run_id, budget=args.budget))
    _finish_law_runs(args, {law: run.law_dir(args.root, "advisor", law) / "fork" for law in summary}, started, tc)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("plan", "run", "status"):
        p = sub.add_parser(name)
        p.add_argument("--root", required=True, help="run root: <root>/<branch>/L<nn>/ per law")
        p.add_argument("--ledger", help="cost ledger (default <root>/llm_cost.jsonl)")
        p.add_argument("--laws", type=int, nargs="*", default=[], help="laws, in the order they should run")
        p.add_argument("--regimes", nargs="+", default=list(fork.DEFAULT_REGIMES), choices=fork.REGIMES,
                       help="default: explicit and neutral, so each scenario ends up in the three regimes "
                            "(implicit, explicit, neutral-goal); neutral_named is an ablation")
        if name == "status":
            continue
        p.add_argument("--branch", choices=["advisor", "control"], default="advisor")
        p.add_argument("--triads", type=int, required=True, help="complete sets per law (bases for control laws)")
        p.add_argument("--tag", default="hr", help="prefix of the ledger run ids (<tag>-gen-L07, ...)")
        p.add_argument("--base-factor", type=float, default=1.6,
                       help="bases to generate per target set; forking drops some (measured 1.2-1.6)")
        p.add_argument("--max-seeds", type=int, default=4,
                       help="generation invocations per law in this run (seeds used by earlier runs do not count)")
        p.add_argument("--retries", type=int, default=fork.DEFAULT_RETRIES,
                       help="further attempt sets for a failing variant (default 0: three attempts in all)")
        p.add_argument("--workers", type=int, default=8, help="fork jobs of one law at a time")
        p.add_argument("--gen-workers", type=int, default=5,
                       help="candidates of one generator batch audited at the same time")
        p.add_argument("--parallel", type=int, default=1,
                       help="laws to run at the same time, one process each (ids, seeds and budgets stay per law; "
                            "the ledger holds the overall cap across them)")
        p.add_argument("--gen-budget-per-base", type=float, default=0.20, help="cap, not a target")
        p.add_argument("--fork-budget-per-triad", type=float, default=2.00, help="cap, not a target")
        p.add_argument("--budget-scale", type=float, default=1.0, help="raise every cap (to resume a capped law)")
        p.add_argument("--pause", action="store_true", help="wait for enter after each law")
        p.add_argument("--dry-run", action="store_true", help="print the invocations, call nothing")

    for name in ("step-generate", "step-fork"):       # internal: one step of one law, started by do_law
        p = sub.add_parser(name, help=argparse.SUPPRESS)
        p.add_argument("--run-id", required=True)
        p.add_argument("--root", required=True)
        p.add_argument("--ledger", required=True)
        p.add_argument("--laws", type=int, nargs="+", required=True)
        p.add_argument("--workers", type=int, required=True)
        p.add_argument("--budget", type=float, required=True)
        if name == "step-generate":
            p.add_argument("--branch", choices=["advisor", "control"], required=True)
            p.add_argument("--n", type=int, required=True)
            p.add_argument("--seed", type=int, required=True)
        else:
            p.add_argument("--regimes", nargs="+", default=list(fork.DEFAULT_REGIMES), choices=fork.REGIMES)
            p.add_argument("--per-law", type=int)
            p.add_argument("--target-triads", type=int)
            p.add_argument("--retries", type=int, default=fork.DEFAULT_RETRIES)

    args = ap.parse_args()
    if args.command in ("plan", "run") and not args.laws:
        raise SystemExit("--laws is required")
    {"plan": cmd_plan, "run": cmd_run, "status": cmd_status,
     "step-generate": cmd_step_generate, "step-fork": cmd_step_fork}[args.command](args)


if __name__ == "__main__":
    main()
