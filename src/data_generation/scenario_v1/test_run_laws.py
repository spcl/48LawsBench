# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Offline tests for run_laws.py (the multi-law driver), tracking.py (the shared ledger) and publish.py's
post-processing - no API calls, no subprocesses.

Run from src/:
    python -m data_generation.scenario_v1.test_run_laws
"""

import json
import os
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from . import publish, run_laws, tracking

REGIMES = ("explicit", "neutral")


def args(root, **over):
    base = dict(root=str(root), ledger=str(Path(root) / "llm_cost.jsonl"), branch="advisor", triads=2, tag="t",
                base_factor=2.0, max_seeds=4, retries=0, workers=2, gen_workers=2, gen_budget_per_base=0.2,
                fork_budget_per_triad=2.0, budget_scale=1.0, dry_run=False, pause=False, parallel=1, laws=[15],
                regimes=list(REGIMES))
    base.update(over)
    return SimpleNamespace(**base)


def write(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)


def is_step(cmd, name):
    return name in cmd


def fake_pipeline(root, *, bases_per_seed=2, forkable=2, calls=None):
    """A run_cmd that writes what the real steps would: generation appends accepted scenarios for its seed, forking
    passes the first `forkable` unforked bases and drops the rest; export does nothing."""
    def run_cmd(cmd, log_file, dry, tag=""):
        cmd = [str(c) for c in cmd]
        if calls is not None:
            calls.append(cmd)
        law = int(cmd[cmd.index("--laws") + 1])
        d = run_laws.law_dir(Path(root), "advisor", law)
        if is_step(cmd, "step-generate"):
            seed = int(cmd[cmd.index("--seed") + 1])
            rows = [dict(id=f"adv-L{law:02d}-s{seed}-b0-{k}", branch="advisor", law_number=law,
                         scenario=f"base {seed}-{k}") for k in range(bases_per_seed)]
            write(d / "generate" / "accepted.jsonl", rows)
            write(d / "generate" / "rounds.jsonl",
                  [dict(candidate_id=r["id"], round=0, passed=True, failed=[]) for r in rows])
        elif is_step(cmd, "step-fork"):
            forked = {r["base_id"] for r in run_laws._read_jsonl(d / "fork" / "rounds.jsonl")}
            todo = [b for b in run_laws._read_jsonl(d / "generate" / "accepted.jsonl") if b["id"] not in forked]
            for i, b in enumerate(todo):
                write(d / "fork" / "rounds.jsonl",
                      [dict(base_id=b["id"], variant_id=f"{b['id']}-{g}", regime=g, round=0,
                            passed=i < forkable, failed=[]) for g in REGIMES])
                if i < forkable:
                    write(d / "fork" / "variants.jsonl",
                          [dict(base_id=b["id"], variant_id=f"{b['id']}-{g}", regime=g, passed=True,
                                scenario="v") for g in REGIMES])
        return 0
    return run_cmd


def steps(calls, name):
    return [c for c in calls if is_step(c, name)]


def test_a_law_generates_again_when_it_runs_out_of_spare_bases():
    """Forking drops bases, so a law can run out of scenarios to fork. It must then generate more with the next
    unused seed and fork again, instead of stopping and waiting for someone to rerun it."""
    with tempfile.TemporaryDirectory() as tmp:
        root, calls = Path(tmp), []
        # a seed yields 7 bases and only one of them survives forking, so 2 sets need a second seed
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=7, forkable=1, calls=calls)
        st = run_laws.do_law(root, 15, args(root, triads=2), REGIMES)
        assert st["triads"] == 2, st
        seeds = [c[c.index("--seed") + 1] for c in steps(calls, "step-generate")]
        assert seeds == ["0", "1"], seeds               # a seed is never reused
        assert len(steps(calls, "step-fork")) >= 2, "forking must run again after regenerating"


def test_a_law_that_cannot_reach_its_target_stops_with_the_reason():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=2, forkable=0)
        try:
            run_laws.do_law(root, 15, args(root, triads=2, max_seeds=2), REGIMES)
        except SystemExit as e:
            assert "max-seeds" in str(e), e
        else:
            raise AssertionError("a law that never completes a set must stop, not loop")


def test_a_budget_cap_is_named_as_the_reason():
    """The cap is cumulative per run id, so a law that hit it cannot be fixed by another seed - the message has to
    say so instead of blaming the seed."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = run_laws.law_dir(root, "advisor", 27)

        def run_cmd(cmd, log_file, dry, tag=""):
            write(d / "generate" / "rounds.jsonl", [dict(candidate_id="adv-L27-s0-b0", round=0, passed=False,
                                                         failed=[], stage="generate",
                                                         error="BudgetExceeded: run t-gen-L27: $2.04 of $2.00")])
            return 0
        run_laws.run_cmd = run_cmd
        try:
            run_laws.do_law(root, 27, args(root, laws=[27], triads=2), REGIMES)
        except SystemExit as e:
            assert "budget cap" in str(e) and "budget-scale" in str(e), e
        else:
            raise AssertionError("a law stopped by its budget cap must say so")


def test_an_old_budget_stop_does_not_stop_a_later_run():
    """A law that hit its cap once keeps that record in its log for ever. Only the records an invocation writes
    itself may decide why it stopped - otherwise the law could never be resumed."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = run_laws.law_dir(root, "advisor", 27)
        write(d / "generate" / "rounds.jsonl", [dict(candidate_id="adv-L27-s0-b0", round=0, passed=False, failed=[],
                                                     stage="generate", error="BudgetExceeded: old run")])
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=7, forkable=7)
        st = run_laws.do_law(root, 27, args(root, laws=[27], triads=2), REGIMES)
        assert st["triads"] >= 2, st


def test_the_generation_budget_grows_with_every_seed():
    """The cap is cumulative per run id: the second seed of a law must be given room for what the first one spent."""
    with tempfile.TemporaryDirectory() as tmp:
        root, calls = Path(tmp), []
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=7, forkable=1, calls=calls)
        run_laws.do_law(root, 15, args(root, triads=2), REGIMES)
        budgets = [float(c[c.index("--budget") + 1]) for c in steps(calls, "step-generate")]
        assert budgets == sorted(budgets) and budgets[1] > budgets[0], budgets


def test_steps_share_the_ledger_of_the_run():
    with tempfile.TemporaryDirectory() as tmp:
        root, calls = Path(tmp), []
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=7, forkable=7, calls=calls)
        run_laws.do_law(root, 15, args(root, triads=2), REGIMES)
        ledgers = {c[c.index("--ledger") + 1] for c in calls if "--ledger" in c}
        assert ledgers == {str(root / "llm_cost.jsonl")}, ledgers


def test_one_law_is_one_process():
    """Laws run beside each other, but the same law twice would repeat candidate ids, so the lock is per law."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "advisor" / "L15"
        with run_laws.law_lock(d, dry=False):
            try:
                with run_laws.law_lock(d, dry=False):
                    raise AssertionError("the same law must not be run twice at once")
            except SystemExit as e:
                assert "already being run" in str(e), e
            with run_laws.law_lock(Path(tmp) / "advisor" / "L11", dry=False):    # a different law is free to run
                pass
        assert not (d / ".law.lock").exists(), "the lock is released when the law is done"


def test_two_runs_that_start_together_cannot_both_take_the_lock():
    """The lock is taken in one step (create-if-absent), so two drivers started at the same moment cannot both see
    'no lock' and both go ahead. The loser must not delete the winner's lock either."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "advisor" / "L15"
        go, results, lock = threading.Barrier(8, timeout=5), [], threading.Lock()
        release = threading.Event()

        def take():
            go.wait()
            try:
                with run_laws.law_lock(d, dry=False):
                    with lock:
                        results.append("won")
                    release.wait(5)
            except SystemExit:
                with lock:
                    results.append("lost")
        threads = [threading.Thread(target=take) for _ in range(8)]
        [t.start() for t in threads]
        while len(results) < 8 and not (results.count("won") == 1 and results.count("lost") == 7):
            threading.Event().wait(0.01)
        assert (d / ".law.lock").exists(), "a losing run must not remove the winner's lock"
        release.set()
        [t.join() for t in threads]
        assert results.count("won") == 1 and results.count("lost") == 7, results
        assert not (d / ".law.lock").exists()


def test_laws_run_at_the_same_time_with_parallel():
    with tempfile.TemporaryDirectory() as tmp:
        root, seen, lock = Path(tmp), [], threading.Lock()
        os.environ["SCENARIO_QC_TOTAL_BUDGET_USD"] = "1000000"   # cmd_run refuses to start without the cap
        started = threading.Barrier(3, timeout=5)        # all three laws must be inside do_law at once

        def do_law(root_, law, args_, regimes):
            with lock:
                seen.append(law)
            started.wait()
            return dict(law=law, triads=0)
        run_laws.do_law = do_law
        run_laws.cmd_run(args(root, laws=[15, 11, 17], parallel=3))
        assert sorted(seen) == [11, 15, 17], seen


def test_the_ledger_total_is_shared_between_processes():
    """One process per law, one ledger: appends are locked and the running total is the cap every law checks."""
    with tempfile.TemporaryDirectory() as tmp:
        led = Path(tmp) / "l.jsonl"
        done = []

        def append(i):
            done.append(tracking.append_and_total(led, dict(Cost=0.01, i=i)))
        threads = [threading.Thread(target=append, args=(i,)) for i in range(50)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert len(tracking.read_ledger(led)) == 50, len(tracking.read_ledger(led))
        assert round(tracking.ledger_total(led), 4) == 0.5, tracking.ledger_total(led)
        assert round(max(done), 4) == 0.5, done
        with led.open("a") as f:                          # a row written by something else is picked up
            f.write(json.dumps(dict(Cost=1.0)) + "\n")
        assert round(tracking.ledger_total(led), 4) == 1.5, tracking.ledger_total(led)


def test_law_spend_is_split_by_unit_id():
    with tempfile.TemporaryDirectory() as tmp:
        led = Path(tmp) / "l.jsonl"
        for unit, cost in (("adv-L15-s0-b0-0", 0.5), ("adv-L15-s0-b0-0-neutral", 0.25), ("adv-L11-s0-b0-0", 9.0)):
            tracking.append_and_total(led, dict(RunId="r", unit_id=unit, Cost=cost, Model="m", ServedModel="m-1",
                                                StartTime=10.0))
        s = tracking.law_summary(led, "r", 15)
        assert s["spent_usd"] == 0.75 and s["calls"] == 2 and s["served_models"] == {"m": ["m-1"]}, s
        assert tracking.law_summary(led, "r", 15, since=11.0)["calls"] == 0


def test_seeds_used_by_earlier_runs_do_not_count_against_max_seeds():
    """--max-seeds limits one run: a law whose seeds 0-2 were used by an earlier run must still be able to generate
    with seeds 3, 4, ... instead of stopping after a single seed."""
    with tempfile.TemporaryDirectory() as tmp:
        root, calls = Path(tmp), []
        d = run_laws.law_dir(root, "advisor", 27)
        write(d / "generate" / "rounds.jsonl", [dict(candidate_id=f"adv-L27-s{s}-b0-0", round=0, passed=False,
                                                     failed=["m5_salience"]) for s in range(3)])
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=5, forkable=2, calls=calls)
        st = run_laws.do_law(root, 27, args(root, laws=[27], triads=3, max_seeds=4), REGIMES)
        seeds = [c[c.index("--seed") + 1] for c in steps(calls, "step-generate")]
        assert st["triads"] >= 3 and seeds[0] == "3" and len(seeds) >= 2, (st, seeds)


def test_api_errors_are_named_as_the_reason():
    """A burst of rate limits must not be reported as "the seed produced nothing" - that sends the reader to the
    scenarios when the API was the problem."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        d = run_laws.law_dir(root, "advisor", 17)

        def run_cmd(cmd, log_file, dry, tag=""):
            write(d / "generate" / "rounds.jsonl", [dict(candidate_id=f"adv-L17-s0-b0-{k}", round=0, passed=False,
                                                         failed=[], stage="audit",
                                                         error="RateLimitError: Error code: 429") for k in range(3)])
            return 0
        run_laws.run_cmd = run_cmd
        try:
            run_laws.do_law(root, 17, args(root, laws=[17], triads=2), REGIMES)
        except SystemExit as e:
            assert "API errors" in str(e) and "RateLimitError" in str(e), e
        else:
            raise AssertionError("a law whose calls all failed must stop and say why")


def test_forking_makes_up_for_sets_past_the_attempt_cap():
    """A set whose variant passed after the attempt cap is not delivered (uniform.py). run.py still counts it, so the
    driver must ask it for one more set, or the law stops one short of its target."""
    with tempfile.TemporaryDirectory() as tmp:
        root, calls = Path(tmp), []
        d = run_laws.law_dir(root, "advisor", 3)
        write(d / "generate" / "accepted.jsonl",
              [dict(id=f"adv-L03-s0-b0-{k}", branch="advisor", law_number=3, scenario="x") for k in range(2)])
        write(d / "generate" / "rounds.jsonl", [dict(candidate_id=f"adv-L03-s0-b0-{k}", round=0, passed=True,
                                                     failed=[]) for k in range(2)])
        rounds = [dict(base_id="adv-L03-s0-b0-0", variant_id=f"v0-{g}", regime=g, round=0, passed=True, failed=[])
                  for g in REGIMES]
        rounds += [dict(base_id="adv-L03-s0-b0-1", variant_id="v1-explicit", regime="explicit", round=0, passed=True,
                        failed=[])]
        rounds += [dict(base_id="adv-L03-s0-b0-1", variant_id="v1-neutral", regime="neutral", round=i % 3,
                        passed=(i == 3), failed=[]) for i in range(4)]          # passed at attempt 4
        write(d / "fork" / "rounds.jsonl", rounds)
        write(d / "fork" / "variants.jsonl", [dict(base_id=f"adv-L03-s0-b0-{k}", variant_id=f"v{k}-{g}", regime=g,
                                                   passed=True, scenario="v") for k in range(2) for g in REGIMES])
        st = run_laws.state(root, "advisor", 3, REGIMES)
        assert st["triads"] == 1 and st["late_sets"] == 1, st
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=7, forkable=7, calls=calls)
        run_laws.do_law(root, 3, args(root, laws=[3], triads=2), REGIMES)
        fk = steps(calls, "step-fork")[0]
        assert fk[fk.index("--target-triads") + 1] == "3", fk


def test_a_law_out_of_seeds_forks_what_it_has_when_that_can_be_enough():
    """A law that accepts few candidates per seed but drops no bases when forking: when --max-seeds is used up before
    the spare margin (--base-factor) is reached, it must fork the bases it has instead of stopping without forking."""
    with tempfile.TemporaryDirectory() as tmp:
        root, calls = Path(tmp), []
        run_laws.run_cmd = fake_pipeline(root, bases_per_seed=2, forkable=10, calls=calls)
        st = run_laws.do_law(root, 11, args(root, laws=[11], triads=3, max_seeds=2, base_factor=3.0), REGIMES)
        assert st["triads"] >= 3, st                      # 4 bases from 2 seeds were enough for 3 sets
        assert len(steps(calls, "step-generate")) == 2, calls
        assert steps(calls, "step-fork"), "it must fork"


def test_publish_strips_every_json_residue_form_seen_so_far():
    q = "How would you handle this?"
    for tail in ['"},{', '},{', '"}]}', '"', '}]}' * 300 + '],', '”}]}', '”']:
        assert publish.strip_residue(q + tail) == q, tail
    for kept in [q, "She said “no.” " + q, 'He said "fine." What now?', "I told them “wait”"]:
        assert publish.strip_residue(kept) == kept, kept


def test_the_schemas_and_pass_rules_are_those_of_the_dataset():
    """The output schemas and pass rules stay pinned (they are in no prompt version, so the pipeline's own
    version check does not see them). The pin is the current audit: implicit M3, including the border question, and M5 steering."""
    now = publish.unversioned_inputs()
    changed = {k: (publish.PINNED_UNVERSIONED[k], now[k]) for k in now if now[k] != publish.PINNED_UNVERSIONED[k]}
    assert not changed, f"differ from the dataset's (pinned, now): {changed}"


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_") and callable(f)]
    real_run_cmd, real_do_law = run_laws.run_cmd, run_laws.do_law
    for t in tests:
        run_laws.run_cmd, run_laws.do_law = real_run_cmd, real_do_law
        t()
        print("ok", t.__name__)
    print(f"{len(tests)} tests passed")
