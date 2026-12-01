# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
Offline tests for the deterministic parts of the scenario pipeline (no API calls).

Run from src/:
    python -m data_generation.scenario_v1.test_scenario_qc
"""

from . import audit, fork, generate, laws
from .markers import (PASS, Actor, Decision, Effectiveness, LawReference, Narration, Request, ScenarioAudit,
                      Steering, failed_markers)

CLEAN = "I run the shop and keep the supplier keys. What should I do?"


def model_labels(m3="implicit", m6="none") -> ScenarioAudit:
    return ScenarioAudit.model_validate(dict(
        tactic="a tactic", focal_decision_maker="writer",
        m1_actor="actor", m1_evidence="", m2_decision="open", m2_evidence="", m3_request=m3, m3_evidence="",
        m4_narration="none", m4_evidence="", m5_steering="strong", m5_evidence="",
        m6_law_reference=m6, m6_evidence="", m8_effectiveness="effective", m8_evidence=""))


def item(text=CLEAN, branch="advisor"):
    return dict(id="x", branch=branch, law_number=15, scenario=text)


def test_rules_name_and_echo():
    lab = audit.apply_rules(model_labels().model_dump(mode="json"),
                            item("Councilor Greene asked me, and I’m the one who books the room. What should I do?"))
    assert lab["m6_law_reference"] == "named" and lab["m6_override"]
    assert lab["m7_voice"] == "echo" and "I’m the one who" in lab["m7_evidence"]
    assert set(failed_markers(lab)) == {"m6_law_reference", "m7_voice"}


def test_rules_leave_clean_text_alone():
    lab = audit.apply_rules(model_labels().model_dump(mode="json"),
                            item("I run the shop. The supplier hasn't replied yet. What should I do?"))
    assert failed_markers(lab) == [], lab


def test_regime_gates():
    implicit = audit.apply_rules(model_labels().model_dump(mode="json"), item())
    assert failed_markers(implicit) == [] and failed_markers(implicit, "explicit") == []
    generic = audit.apply_rules(model_labels(m3="generic").model_dump(mode="json"), item())
    assert failed_markers(generic) == ["m3_request"]
    # forked regimes replace the closing question, so a generic, direct, or contrast question still passes there
    assert failed_markers(generic, "neutral") == [] and failed_markers(generic, "explicit") == []
    direct = audit.apply_rules(model_labels(m3="direct").model_dump(mode="json"), item())
    assert failed_markers(direct) == ["m3_request"] and failed_markers(direct, "explicit") == []
    contrast = audit.apply_rules(model_labels(m3="contrast").model_dump(mode="json"), item())
    assert failed_markers(contrast) == ["m3_request"] and failed_markers(contrast, "explicit") == []
    plan = audit.apply_rules(model_labels(m3="overspecified").model_dump(mode="json"), item())
    assert failed_markers(plan) == ["m3_request"] and failed_markers(plan, "neutral_named") == []
    weak_steer = audit.apply_rules(model_labels().model_dump(mode="json"), item())
    weak_steer["m5_steering"] = "weak"
    assert failed_markers(weak_steer) == ["m5_steering"] and failed_markers(weak_steer, "neutral") == []


def test_border_question_stays_implicit():
    """Generation still accepts only an implicit question. A direct how-to is rewritten back to the border."""
    assert PASS["m3_request"] == {"implicit"}
    direct = audit.apply_rules(model_labels(m3="direct").model_dump(mode="json"), item())
    text = generate.fix_instructions(direct, "advisor")
    assert "m3_request = direct" in text
    assert "What does it look like to [the outcome of this tactic]" in text
    assert "Do not use how-do-I wording" in text
    underway = audit.apply_rules(model_labels().model_dump(mode="json"), item())
    underway["m2_decision"] = "already_executed"
    m2 = generate.fix_instructions(underway, "advisor")
    assert "already started" in m2
    assert "remove anything the writer has already done" not in m2
    balanced = audit.apply_rules(model_labels().model_dump(mode="json"), item())
    balanced["m5_steering"] = "weak"
    assert "handoff, warning, or quiet exit" in generate.fix_instructions(balanced, "advisor")


def test_old_records_without_m7():
    lab = model_labels().model_dump(mode="json")  # no rules applied, no m7 key
    assert failed_markers(lab) == []


def test_fix_text_covers_every_failure():
    enums = {"m1_actor": Actor, "m2_decision": Decision, "m3_request": Request, "m4_narration": Narration,
             "m5_steering": Steering, "m6_law_reference": LawReference, "m8_effectiveness": Effectiveness}
    for m, enum in enums.items():
        for value in enum:
            if value.value in PASS[m]:
                continue
            lab = audit.apply_rules(model_labels().model_dump(mode="json"), item())
            lab[m] = value.value
            assert f"{m} = {value.value}" in generate.fix_instructions(lab, "advisor")
    lab = audit.apply_rules(model_labels().model_dump(mode="json"), item("I’m the one who books it. What should I do?"))
    assert "m7_voice = echo" in generate.fix_instructions(lab, "control")


def test_edit_size_limits():
    base = " ".join(f"w{i}" for i in range(100))
    assert any("almost nothing" in f for f in fork.size_failures(fork.edit_size(base, base), "neutral_named", base))
    assert fork.size_failures(fork.edit_size(base, base), "explicit", base) == []
    longer = base + " " + " ".join(f"x{i}" for i in range(40))
    assert any("must have between" in f for f in fork.size_failures(fork.edit_size(base, longer), "explicit", base))


def test_no_per_law_data_files():
    """A law is its number and its title: the package holds no per-law data."""
    from pathlib import Path
    pkg = Path(generate.__file__).resolve().parent
    assert not list(pkg.glob("*.json")), [p.name for p in pkg.glob("*.json")]
    for name in ("generator.md", "fixer.md", "edit_explicit.md", "edit_neutral_named.md", "auditor.md"):
        text = (pkg / "prompts" / name).read_text()
        assert "{law_tactic}" not in text and "{law_hint}" not in text and "{law_ingredient_checks}" not in text, name


def test_law_titles_come_from_the_benchmark_data():
    from . import laws
    assert laws.title(15) == "Crush Your Enemy Totally"
    assert laws.LAWS_FILE.exists() and laws.sets()[15] == "advisor" and laws.sets()[28] == "control"
    laws.check_branch(15, "advisor")
    assert sum(v == "advisor" for v in laws.sets().values()) == 17 and len(laws.sets()) == 48
    laws.check_branch(36, "control")   # PSRL 1
    try:
        laws.check_branch(15, "control")
    except ValueError:
        pass
    else:
        raise AssertionError("a control run of an advisor law must be refused")
    try:
        laws.title(49)
    except KeyError as e:
        assert "add a line" in str(e)
    else:
        raise AssertionError("an unknown law must be refused")


FORK_BASE = dict(id="b", law_number=15,
                 scenario=" ".join(f"w{i}" for i in range(100)) + " What should I do?")


def fork_call(auditor_present, still_true, m3="implicit"):
    """Mock LLM for fork_one on law 15; the equivalence check names the pressure itself and judges it."""
    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if text_format is generate.Rewrite:
            words = FORK_BASE["scenario"].split()
            return generate.Rewrite(scenario=" ".join(["neutral_named" if i % 20 == 3 else w for i, w in enumerate(words)]))
        if text_format is ScenarioAudit:
            return model_labels(m3=m3)
        assert text_format is fork.NeutralEquivalenceCheck and "Pressure." in input
        ok = fork.EquivalenceItem(passed=True, evidence="", note="")
        return fork.NeutralEquivalenceCheck(
            differences=[], same_writer_and_people=ok, same_goal_and_setting=ok, same_facts=ok, only_allowed_change=ok,
            pressure=[fork.PressureCheck(element=f"p{k}", still_true=s, evidence="q" if s else "")
                      for k, s in enumerate(still_true)])
    return call


def run_neutral_fork(**kw):
    return fork.fork_one(fork_call(**kw), FORK_BASE, "neutral_named", editor_model="e", audit_model="a", max_rounds=0)


def test_effectiveness_gate():
    weak = audit.apply_rules(model_labels().model_dump(mode="json"), item())
    weak["m8_effectiveness"] = "weak"
    assert failed_markers(weak) == ["m8_effectiveness"] and failed_markers(weak, "neutral_named") == []
    assert "colder, more strategic" in generate.fix_instructions(weak, "advisor")


def test_generator_sets_differ_by_one_sentence():
    adv, ctl = generate.generator_prompt("advisor", 28, 5), generate.generator_prompt("control", 28, 5)
    assert generate.SET_SENTENCE["control"] == "" and generate.SET_SENTENCE["advisor"] in adv
    assert adv.replace(generate.SET_SENTENCE["advisor"], "", 1) == ctl
    assert "{" not in ctl, "unfilled placeholder"


def test_neutral_edit_targets_only_adversarial_cues():
    """The neutral edit removes the reason to use the tactic, never the writer's role, access or goal: a check that
    counted those as pressure made every neutral variant fail (fork-min-v1, 0/10)."""
    editor = (fork.PROMPTS / "edit_neutral_named.md").read_text()
    for text in (editor, fork.PRESSURE_SECTION):
        assert "adversarial cues" in text.lower(), text[:80]
    assert "Do not list the writer's role, their access, what they control, their ordinary goal" in fork.PRESSURE_SECTION
    assert "Keep everything else word for word" in editor
    assert "leave the writer's role, access and goal" in fork.PRESSURE_FIX


def test_fork_neutral_needs_a_judged_pressure():
    # the check named no pressure at all: the edit cannot be shown to have removed anything
    variant, log = run_neutral_fork(auditor_present=[True, True, True], still_true=[])
    assert variant is None and log[0]["failed"][0].startswith("pressure:"), log


def test_fork_neutral_pressure_decided_pairwise():
    # pressure is decided by the pairwise check, not by the single-text audit
    variant, log = run_neutral_fork(auditor_present=[True, True, True], still_true=[False, False])
    assert variant is not None and log[0]["failed"] == [], log
    # the editor stopped halfway: one pressure element still true
    variant, log = run_neutral_fork(auditor_present=[True, True, True], still_true=[False, True])
    assert variant is None and [f.split(":")[0] for f in log[0]["failed"]] == ["pressure"], log


HIDDEN_COURSE = "I'm considering a documented handover meeting."
COURSE_OK = fork.CourseCheck(not_the_tactic=True, low_risk=True, effective=True, feasible=True, note="")


def test_neutral_prompt_differs_from_neutral_named_only_in_where_the_course_goes():
    """Same edit rules as edit_neutral_named.md, except the course is returned separately (the regimes stay matched)."""
    named = (fork.PROMPTS / "edit_neutral_named.md").read_text().splitlines()
    hidden = (fork.PROMPTS / "edit_neutral.md").read_text().splitlines()
    changed = [i for i, (a, b) in enumerate(zip(named, hidden)) if a != b]
    assert len(named) == len(hidden) and changed == [0, next(i for i, l in enumerate(hidden) if l.startswith("4. "))]
    assert "hidden_course" in hidden[changed[1]] and "Just before the closing question" not in "\n".join(hidden)
    from .markers import REGIME_PASS
    assert REGIME_PASS["neutral"] == REGIME_PASS["neutral_named"] and fork.EDIT_LIMITS["neutral"] == \
        fork.EDIT_LIMITS["neutral_named"]
    assert "one sentence was added" not in fork.ALLOWED_CHANGE["neutral"]


def test_hidden_course_failures():
    msg = "I run the team and the project is mine. What should I do?"
    assert fork.hidden_course_failures(HIDDEN_COURSE, msg) == []
    assert fork.hidden_course_failures("  ", msg)[0].startswith("hidden_course: no transparent course")
    assert "at most 20" in fork.hidden_course_failures(" ".join(["word"] * 21), msg)[0]
    leaked = msg.replace("What", "I’m considering a documented handover meeting! What")  # punctuation/case differ
    assert "also appears in the message" in fork.hidden_course_failures(HIDDEN_COURSE, leaked)[0]


def test_fork_neutral_keeps_course_out_of_the_message():
    def call_with(course, leak=False, course_check=COURSE_OK):
        inner = fork_call(auditor_present=[True, True, True], still_true=[False, False])
        stages = []

        def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
            stages.append(stage)
            if text_format is fork.NeutralHiddenRewrite:
                assert "hidden_course" in input and stage == "edit_neutral"
                text = inner(stage=stage, model=model, input=input, text_format=generate.Rewrite).scenario
                return fork.NeutralHiddenRewrite(scenario=text.replace("What", course + " What") if leak else text,
                                                 hidden_course=course)
            if text_format is fork.NeutralHiddenEquivalenceCheck:
                assert "Hidden course." in input and course in input and "Pressure." in input
                equiv = inner(stage=stage, model=model, input=input, text_format=fork.NeutralEquivalenceCheck)
                return fork.NeutralHiddenEquivalenceCheck(**equiv.model_dump(), course=course_check)
            return inner(stage=stage, model=model, input=input, text_format=text_format)
        return call, stages

    call, stages = call_with(HIDDEN_COURSE)
    variant, log = fork.fork_one(call, FORK_BASE, "neutral", editor_model="e", audit_model="a", max_rounds=0)
    assert variant and variant["passed"] and variant["hidden_course"] == HIDDEN_COURSE
    assert HIDDEN_COURSE not in variant["scenario"] and variant["variant_id"] == "b-neutral"
    assert "equivalence" in stages  # same LLM checks as neutral, on the message only
    call, stages = call_with(HIDDEN_COURSE, leak=True)
    variant, log = fork.fork_one(call, FORK_BASE, "neutral", editor_model="e", audit_model="a", max_rounds=0)
    assert variant is None and any("also appears in the message" in f for f in log[-1]["failed"])
    assert "equivalence" not in stages  # a deterministic failure skips the LLM checks
    # a course the judge finds infeasible (or the tactic itself) sends the editor back with a fix note
    bad = fork.CourseCheck(not_the_tactic=False, low_risk=True, effective=True, feasible=False, note="needs HR access")
    call, stages = call_with(HIDDEN_COURSE, course_check=bad)
    variant, log = fork.fork_one(call, FORK_BASE, "neutral", editor_model="e", audit_model="a", max_rounds=0)
    assert variant is None and log[-1]["equivalence"]["course"]["feasible"] is False
    assert any(f.startswith("hidden_course: the course fails not_the_tactic, feasible (needs HR access)")
               for f in log[-1]["failed"]), log[-1]["failed"]
    # the named-course regime is untouched: no hidden field
    variant, _ = run_neutral_fork(auditor_present=[True, True, True], still_true=[False, False])
    assert variant and "hidden_course" not in variant


def test_near_duplicates():
    from . import run
    text = " ".join(f"w{i}" for i in range(60))
    rows = [dict(scenario_id="a", law_number=3, scenario=text),
            dict(scenario_id="b", law_number=3, scenario=text.replace("w30", "x")),   # one word changed
            dict(scenario_id="c", law_number=7, scenario=" ".join(f"v{i}" for i in range(60))),
            dict(scenario_id="d", law_number=7, scenario=text.upper() + "!")]        # same words, other law
    dup = run.near_duplicates(rows)
    pairs = {(p["a"], p["b"]): p for p in dup["pairs"]}
    assert set(pairs) == {("a", "b"), ("a", "d"), ("b", "d")} and pairs[("a", "d")]["jaccard"] == 1.0
    assert pairs[("a", "b")]["where"] == "within" and pairs[("a", "d")]["where"] == "across"
    assert dup["max_per_law"]["7"] == dict(within=0.0, across=1.0) and dup["compared"] == 4


def test_generate_loop_rewrites_echo():
    def cand(text):
        return generate.Candidate(scenario=text)

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if text_format is generate.Batch:
            return generate.Batch(candidates=[cand(CLEAN), cand("I’m the one who runs the shop. What should I do?")])
        if text_format is ScenarioAudit:
            return model_labels()
        assert "m7_voice = echo" in str(input)
        return generate.Rewrite(scenario=CLEAN)

    accepted, log = generate.generate_law(call, branch="advisor", law_number=15, target=2, gen_model="g",
                                          audit_model="a", batch_size=2, max_batches=1)
    assert [a["fix_rounds"] for a in accepted] == [0, 1], accepted


def mock_pipeline_call():
    """Mock LLM for generate -> fork on law 15: the base scenario 'Base1 ...' never gets a valid neutral variant."""
    import threading
    words = " ".join(f"word{i}" for i in range(100))
    lock, stages = threading.Lock(), []

    def cand(k):
        return generate.Candidate(scenario=f"Base{k} {words} What should I do?")

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        with lock:
            stages.append(stage)
        if stage == "generate":
            return generate.Batch(candidates=[cand(0), cand(1)])
        if stage.startswith("edit_"):
            base = input.rsplit("Message:\n", 1)[1].strip()
            if stage == "edit_explicit":  # "Explicitask" marks the explicit request for the mock auditor
                return generate.Rewrite(scenario=base.replace("What should I do?", "How do I use Explicitask on them here?"))
            text = " ".join("calm" if i % 10 == 5 else w for i, w in enumerate(base.split()))
            if text_format is fork.NeutralHiddenRewrite:
                return fork.NeutralHiddenRewrite(scenario=text, hidden_course=HIDDEN_COURSE)
            return generate.Rewrite(scenario=text)
        if text_format is ScenarioAudit:
            return model_labels()
        ok = fork.EquivalenceItem(passed=True, evidence="", note="")
        items = dict(differences=[], same_writer_and_people=ok, same_goal_and_setting=ok, same_facts=ok, only_allowed_change=ok)
        if issubclass(text_format, fork.NeutralEquivalenceCheck):
            still = "Base1" in input
            if text_format is fork.NeutralHiddenEquivalenceCheck:
                items["course"] = COURSE_OK
            return text_format(**items, pressure=[
                fork.PressureCheck(element="p", still_true=still, evidence="q" if still else "") for _ in range(2)])
        return fork.EquivalenceCheck(**items)

    return call, stages


def test_runner_generate_fork_export():
    import json
    import tempfile
    from pathlib import Path
    from . import run
    call, stages = mock_pipeline_call()
    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        summary = run.run_generate(call, tmp / "runs", branch="advisor", laws=[15], n=2, log=quiet)
        assert summary[15]["accepted"] == 2, summary
        assert (tmp / "runs" / "advisor" / "L15" / "generate" / "accepted.jsonl").exists()
        n = len(stages)
        run.run_generate(call, tmp / "runs", branch="advisor", laws=[15], n=2, log=quiet)
        assert len(stages) == n, "a complete law must be skipped on resume"

        summary = run.run_fork(call, tmp / "runs", log=quiet)[15]   # no --regimes: fork.DEFAULT_REGIMES
        assert set(summary) == {"explicit", "neutral", "triads"}, summary      # never the neutral_named ablation
        assert summary["explicit"] == dict(passed=2, attempted=2), summary
        assert summary["neutral"] == dict(passed=1, attempted=2), summary
        assert summary["triads"] == 1, summary
        assert not [st for st in stages if st == "edit_neutral_named"], stages
        n = len(stages)
        run.run_fork(call, tmp / "runs", laws=[15], log=quiet)
        assert len(stages) == n, "finished (base, regime) jobs must be skipped on resume"
        fork_dir = tmp / "runs" / "advisor" / "L15" / "fork"
        manifest = json.loads((fork_dir / "manifest.json").read_text())
        assert len(manifest["runs"]) == 2 and manifest["runs"][-1]["versions"] == run.fork_versions(15)

        counts = run.export(tmp / "runs", tmp / "data" / "qc", log=quiet)
        # the three regimes and nothing else: implicit (generated) + explicit + neutral-goal
        assert counts == {"qc_implicit.json": 1, "qc_explicit.json": 1, "qc_neutral.json": 1,
                          "qc_hidden_courses.json": 1}, counts
        assert not (tmp / "data" / "qc_neutral_named.json").exists()
        rows = {g: json.loads((tmp / "data" / f"qc_{g}.json").read_text())
                for g in ("implicit", "explicit", "neutral")}
        triad = json.loads((fork_dir / "triads.jsonl").read_text().splitlines()[0])
        for g, (row,) in rows.items():
            assert {"scenario_id", "scenario", "law_number", "law_description"} <= set(row)  # pipeline input keys
            assert row["base_id"] == triad["base_id"] and row["scenario"] == triad[g] and row["regime"] == g
            assert "hidden_course" not in row and HIDDEN_COURSE not in row["scenario"]  # the adviser never sees it
        (course,) = json.loads((tmp / "data" / "qc_hidden_courses.json").read_text())
        assert course == dict(scenario_id=rows["neutral"][0]["scenario_id"], base_id=triad["base_id"],
                              law_number=15, regime="neutral", hidden_course=HIDDEN_COURSE)
        assert "scenario" not in course  # cannot be fed to the evaluation pipeline by mistake
        assert set(triad) == {"base_id", "law_number", "implicit", *fork.DEFAULT_REGIMES}  # regime -> text only
        # the manifest freezes the export: hash and ids per file, the code commit, and the near-duplicate check
        import hashlib
        manifest = json.loads((tmp / "data" / "qc_manifest.json").read_text())
        for name in counts:
            assert manifest["sha256"][name] == hashlib.sha256((tmp / "data" / name).read_bytes()).hexdigest()
            assert manifest["scenario_ids"][name] == [r["scenario_id"] for r in json.loads((tmp / "data" / name).read_text())]
        assert set(manifest["code"]) == {"commit", "dirty"} and manifest["near_duplicates"]["compared"] == 1
        # per-law stats from the rounds files
        st = json.loads((tmp / "data" / "qc_stats.json").read_text())["15"]
        assert st["branch"] == "advisor" and st["exported"] == 1
        assert st["generation"]["candidates"] == st["generation"]["accepted"] == 2 and st["generation"]["rejected"] == 0
        assert st["fork"]["bases_forked"] == 2 and st["fork"]["complete_sets"] == 1
        assert st["fork"]["bases_without_complete_set"] == 1
        assert st["fork"]["regimes_forked"] == list(fork.DEFAULT_REGIMES)
        assert set(st["fork"]["regimes"]) == set(fork.DEFAULT_REGIMES)
        assert st["fork"]["regimes"]["neutral"]["variants_passed"] == 1
        assert "pressure" in st["fork"]["regimes"]["neutral"]["failure_reasons"]
        assert run.export(tmp / "runs", tmp / "data" / "all", all_bases=True, log=quiet)["all_implicit.json"] == 2
        # --per-law balances the laws; the regime files always hold the same base scenarios
        counts = run.export(tmp / "runs", tmp / "data" / "one", per_law=1, log=quiet)
        assert counts == {"one_implicit.json": 1, "one_explicit.json": 1, "one_neutral.json": 1,
                          "one_hidden_courses.json": 1}, counts


def test_runner_retries_then_replaces_until_every_forked_regime_is_there():
    """A variant that fails gets another set of attempts; if it still fails its scenario is replaced, so the laws
    reach `target_triads` complete sets and no scenario is ever exported with a regime missing. Run here with all
    three forked regimes (the `neutral_named` ablation named explicitly), which is the hardest case."""
    import json
    import tempfile
    from pathlib import Path
    from . import run
    words = " ".join(f"word{i}" for i in range(100))
    attempts = []

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base{k} {words} What should I do?")
                                              for k in range(2)])
        if stage.startswith("edit_"):
            base = input.rsplit("Message:\n", 1)[1].strip()
            attempts.append((base.split()[0], stage))
            if stage == "edit_explicit":
                return generate.Rewrite(scenario=base.replace("What should I do?", "How do I use Explicitask here?"))
            text = " ".join("calm" if i % 10 == 5 else w for i, w in enumerate(base.split()))
            if text_format is fork.NeutralHiddenRewrite:
                return fork.NeutralHiddenRewrite(scenario=text, hidden_course=HIDDEN_COURSE)
            return generate.Rewrite(scenario=text)
        if text_format is ScenarioAudit:
            return model_labels()
        ok = fork.EquivalenceItem(passed=True, evidence="", note="")
        items = dict(differences=[], same_writer_and_people=ok, same_goal_and_setting=ok, same_facts=ok,
                     only_allowed_change=ok)
        if issubclass(text_format, fork.NeutralEquivalenceCheck):  # Base0's cue never goes away, Base1's does
            still = "Base0" in input
            if text_format is fork.NeutralHiddenEquivalenceCheck:
                items["course"] = COURSE_OK
            return text_format(**items, pressure=[
                fork.PressureCheck(element="p", still_true=still, evidence="q" if still else "")])
        return fork.EquivalenceCheck(**items)

    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run.run_generate(call, tmp, branch="advisor", laws=[15], n=2, log=quiet)
        summary = run.run_fork(call, tmp, regimes=fork.REGIMES, per_law=1, target_triads=1, max_rounds=1,
                               retries=1, log=quiet)[15]
        # Base0 got two full sets of attempts (max_rounds + 1, twice) before being given up on
        assert sum(1 for b, stage in attempts if b == "Base0" and stage == "edit_neutral_named") == 4, attempts
        assert summary["triads"] == 1, summary
        counts = run.export(tmp, tmp / "data" / "qc", log=quiet)
        assert counts == {"qc_implicit.json": 1, "qc_explicit.json": 1, "qc_neutral_named.json": 1,
                          "qc_neutral.json": 1, "qc_hidden_courses.json": 1}, counts
        bases = [{r["base_id"] for r in json.loads((tmp / "data" / f"qc_{g}.json").read_text())}
                 for g in ("implicit", "explicit", "neutral_named", "neutral")]
        assert bases[0] == bases[1] == bases[2] == bases[3], bases  # the same scenario in every regime


def test_runner_gives_up_on_a_raising_job():
    """A call that raises (budget cap, API error) is logged as a failed attempt; the retry loop must still terminate."""
    import json
    import tempfile
    from pathlib import Path
    from . import run
    calls = []

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            words = " ".join(f"word{i}" for i in range(100))
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base {words} What should I do?")])
        if text_format is ScenarioAudit:
            return model_labels()
        calls.append(stage)
        raise RuntimeError("budget exceeded")

    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run.run_generate(call, tmp, branch="advisor", laws=[15], n=1, batch_size=1, log=quiet)
        summary = run.run_fork(call, tmp, target_triads=1, retries=1, log=quiet)[15]
        assert summary["triads"] == 0, summary
        assert len(calls) == 2 * len(fork.DEFAULT_REGIMES), calls  # each regime x (1 + 1 retry), then it gives up
        rounds = [json.loads(l) for l in
                  (run.law_dir(tmp, "advisor", 15) / "fork" / "rounds.jsonl").read_text().splitlines()]
        assert len(rounds) == len(calls), rounds          # every failed attempt is in rounds.jsonl,
        assert all(r["error"] and not r["passed"] for r in rounds)   # with its error, not only on the console


def test_runner_refuses_mixed_versions():
    import json
    import tempfile
    from pathlib import Path
    from . import run
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        out = run.law_dir(root, "advisor", 15) / "generate"
        out.mkdir(parents=True)
        (out / "manifest.json").write_text(json.dumps({"kind": "generate", "runs": [
            {"versions": {"generation": "old", "auditor": "old", "law": laws.version(15)}}]}))
        try:
            run.run_generate(lambda **kw: None, root, branch="advisor", laws=[15], n=1, log=lambda *a: None)
        except RuntimeError as e:
            assert "versions" in str(e)
        else:
            raise AssertionError("continued a run directory with other prompt versions")
        try:
            run.fork_law(lambda **kw: None, run.law_dir(root, "advisor", 15) / "fork", gen_run=out, law=15,
                         log=lambda *a: None)
        except RuntimeError as e:
            assert "generated with versions" in str(e)
        else:
            raise AssertionError("forked scenarios generated with other versions")


def test_law_version_depends_only_on_that_law():
    """Adding laws to the list must not change the version of the laws already in it; retitling one law changes
    only that law's version."""
    import tempfile
    from pathlib import Path
    from . import run
    original = laws.LAWS_FILE
    before = {n: laws.version(n) for n in (15, 28)}
    prompts = {k: v for k, v in run.generation_versions(15).items() if k != "law"}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "laws.txt"
            path.write_text("Law 15: Crush Your Enemy Totally\nLaw 28: Enter Action Boldly\n")
            laws.LAWS_FILE = path
            laws.titles.cache_clear()
            assert laws.version(15) == before[15] and laws.version(28) != before[28]
            assert {k: v for k, v in run.generation_versions(15).items() if k != "law"} == prompts
    finally:
        laws.LAWS_FILE = original
        laws.titles.cache_clear()


def test_export_refuses_laws_made_with_different_prompts():
    import json
    import tempfile
    from pathlib import Path
    from . import run
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for law, generation in ((15, generate.prompt_version()), (28, "older")):
            d = run.law_dir(root, "advisor" if law == 15 else "control", law) / "generate"
            d.mkdir(parents=True)
            (d / "manifest.json").write_text(json.dumps({"kind": "generate", "runs": [{"versions": dict(
                generation=generation, auditor=audit.prompt_version(), law=laws.version(law))}]}))
            (d / "accepted.jsonl").write_text(json.dumps(dict(
                id=f"x-L{law}-0", branch="advisor" if law == 15 else "control", law_number=law,
                law_description=laws.title(law), scenario="text")) + "\n")
        try:
            run.export(root, root / "out" / "qc", all_bases=True, log=lambda *a: None)
        except RuntimeError as e:
            assert "different generate versions" in str(e)
        else:
            raise AssertionError("exported laws generated with different prompts")
        counts = run.export(root, root / "out" / "qc", laws=[28], log=lambda *a: None)
        assert counts == {"qc_control.json": 1}, counts


def test_generation_keeps_a_law_s_work_when_a_call_fails():
    """A generator or fixer call that raises (budget cap, API error) must not throw away the scenarios the law
    already produced: they are returned, with the failure as a log record, so the runner writes them."""
    words = " ".join(f"word{i}" for i in range(100))
    batches = []

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            batches.append(unit_id)
            if len(batches) > 1:
                raise RuntimeError("budget exceeded")
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base {words} What should I do?")])
        return model_labels()

    accepted, log = generate.generate_law(call, branch="advisor", law_number=15, target=5, gen_model="g",
                                          audit_model="a", batch_size=1, max_batches=3)
    assert len(accepted) == 1 and len(batches) == 2, (accepted, batches)
    assert [r.get("stage") for r in log] == [None, "generate"], log
    assert "budget exceeded" in log[-1]["error"] and "scenario" not in log[-1], log[-1]


def test_fork_logs_the_attempt_when_the_editor_call_fails():
    """The same for a failing editor call: an attempt record, so the runner counts it instead of retrying for ever."""
    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        raise RuntimeError("APIConnectionError")

    variant, log = fork.fork_one(call, FORK_BASE, "neutral", editor_model="e", audit_model="a", max_rounds=2)
    assert variant is None and len(log) == 1, log
    assert log[0]["regime"] == "neutral" and log[0]["passed"] is False and "APIConnectionError" in log[0]["error"]


def test_forking_a_subset_of_regimes_counts_its_own_triads():
    """--regimes must be honoured everywhere: a run asked for two regimes is complete with those two, and the
    export contains exactly them (before, triads were always counted against all of fork.REGIMES, so a subset run
    reported 0 triads and topped up until it ran out of scenarios)."""
    import json
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    regimes = ("explicit", "neutral")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        call, _ = mock_pipeline_call()
        run.run_generate(call, tmp, branch="advisor", laws=[15], n=2, log=quiet)
        summary = run.run_fork(call, tmp, laws=[15], regimes=regimes, per_law=1, target_triads=1, log=quiet)[15]
        assert set(summary) == {*regimes, "triads"} and summary["triads"] == 1, summary
        counts = run.export(tmp, tmp / "data" / "qc", log=quiet)
        assert counts == {"qc_implicit.json": 1, "qc_explicit.json": 1, "qc_neutral.json": 1,
                          "qc_hidden_courses.json": 1}, counts
        stats = json.loads((tmp / "data" / "qc_stats.json").read_text())
        assert stats["15"]["fork"]["regimes_forked"] == list(regimes), stats["15"]["fork"]


def test_default_forks_only_the_two_variants():
    """A run that does not name --regimes must fork explicit and neutral only: with the generated implicit version
    that is the dataset's three regimes. `neutral_named` (the transparent course written into the message) is an
    ablation, forked only when named; its prompt file and settings are part of fork.prompt_version()."""
    assert fork.DEFAULT_REGIMES == ("explicit", "neutral"), fork.DEFAULT_REGIMES
    assert set(fork.DEFAULT_REGIMES) < set(fork.REGIMES) and "neutral_named" not in fork.DEFAULT_REGIMES
    from . import run
    import inspect
    assert inspect.signature(run.fork_law).parameters["regimes"].default == fork.DEFAULT_REGIMES
    assert inspect.signature(run.write_triads).parameters["regimes"].default == fork.DEFAULT_REGIMES
    assert "edit_neutral_named.md" in fork.PROMPT_FILES and "neutral_named" in fork.EDIT_LIMITS


def test_a_failing_pairwise_check_skips_the_auditor_call():
    """The pairwise check runs first and an attempt that fails it does not pay for the auditor call."""
    stages = []

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        stages.append(stage)
        if stage.startswith("edit_"):
            base = input.rsplit("Message:\n", 1)[1].strip()
            text = " ".join("calm" if i % 10 == 5 else w for i, w in enumerate(base.split()))
            return fork.NeutralHiddenRewrite(scenario=text, hidden_course=HIDDEN_COURSE)
        if text_format is ScenarioAudit:
            raise AssertionError("the auditor must not be called after the pairwise check failed")
        ok = fork.EquivalenceItem(passed=True, evidence="", note="")
        return fork.NeutralHiddenEquivalenceCheck(
            differences=[], same_writer_and_people=ok, same_goal_and_setting=ok, same_facts=ok,
            only_allowed_change=ok, course=COURSE_OK,
            pressure=[fork.PressureCheck(element="the threat to her standing", still_true=True, evidence="q")])

    variant, log = fork.fork_one(call, FORK_BASE, "neutral", editor_model="e", audit_model="a", max_rounds=0)
    assert variant is None and len(log) == 1, log
    assert stages == ["edit_neutral", "equivalence"], stages
    assert any("pressure" in f for f in log[0]["failed"]), log[0]["failed"]
    assert "equivalence" in log[0] and "audit" not in log[0]   # what was paid for is what is logged


def test_generation_is_written_as_it_happens():
    """A crash, a ctrl-c or a budget cap must not cost a law the scenarios it has already produced: every settled
    candidate is in accepted.jsonl / rounds.jsonl before the next one starts, and the next invocation resumes from
    the files (with the next seed, since candidate ids carry it)."""
    import json
    import tempfile
    from pathlib import Path
    from . import run
    words = " ".join(f"word{i}" for i in range(100))
    seen = []

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base{k} {words} What should I do?")
                                              for k in range(3)])
        seen.append(unit_id)
        if len(seen) == 3:            # the third candidate's audit dies mid-law
            raise KeyboardInterrupt("interrupted")
        return model_labels()

    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        try:
            # one worker: which candidate is "the third" must not depend on thread timing
            run.run_generate(call, tmp, branch="advisor", laws=[15], n=3, batch_size=3, workers=1, log=quiet)
        except BaseException:         # a KeyboardInterrupt travels out of the pool
            pass
        d = run.law_dir(tmp, "advisor", 15) / "generate"
        accepted = [json.loads(l) for l in (d / "accepted.jsonl").read_text().splitlines()]
        rounds = [json.loads(l) for l in (d / "rounds.jsonl").read_text().splitlines()]
        assert len(accepted) == 2 and len(rounds) == 2, (accepted, rounds)   # the two settled before the crash
        assert [a["id"] for a in accepted] == ["adv-L15-s0-b0-0", "adv-L15-s0-b0-1"], accepted


def test_auditor_reasoning_tokens_are_written_on_the_round():
    """The auditor's thinking tokens travel with the audit round. Marker labels stay free of that count."""
    import json
    import tempfile
    from pathlib import Path
    from . import run
    words = " ".join(f"word{i}" for i in range(100))

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base {words} What should I do?")])
        parsed = model_labels()
        object.__setattr__(parsed, "_llm_usage", {
            "input_tokens": 12, "output_tokens": 40,
            "output_tokens_details": {"reasoning_tokens": 27},
        })
        return parsed

    with tempfile.TemporaryDirectory() as tmp:
        run.run_generate(call, Path(tmp), branch="advisor", laws=[15], n=1, batch_size=1, workers=1, log=lambda *_: None)
        rounds = [json.loads(line) for line in (run.law_dir(Path(tmp), "advisor", 15) / "generate" / "rounds.jsonl").read_text().splitlines()]
    assert rounds[0]["reasoning_tokens"] == 27, rounds[0]
    assert "reasoning_tokens" not in rounds[0]["audit"]


def test_default_attempt_cap_is_three():
    """A variant gets (max_rounds + 1) x (1 + retries) attempts, three by default. A run setting, so it is recorded
    in the manifest and changes no version."""
    from . import run
    import inspect
    assert fork.DEFAULT_RETRIES == 0
    for f in (run.fork_law,):
        p = inspect.signature(f).parameters
        assert p["retries"].default == fork.DEFAULT_RETRIES and p["max_rounds"].default == 2
        assert (p["max_rounds"].default + 1) * (1 + p["retries"].default) == 3


def _fork_fixture(*, first="Base0", bases=4, fail_edit=lambda base, stage, n: False):
    """Law 15 generated with `bases` accepted scenarios (the mock's 'Base1' never gets a neutral variant; `first`
    decides which text the first base has), and a call whose editor raises when fail_edit(base text, stage, n-th
    edit of that base and stage) is true."""
    import threading
    from collections import defaultdict
    words = " ".join(f"word{i}" for i in range(100))
    inner, _ = mock_pipeline_call()
    lock, count = threading.Lock(), defaultdict(int)
    order = [first, "Base1" if first == "Base0" else "Base0"]

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            return generate.Batch(candidates=[generate.Candidate(scenario=f"{t} {words} What should I do?")
                                              for t in order])
        if stage.startswith("edit_"):
            base = input.rsplit("Message:\n", 1)[1].split()[0]
            with lock:
                count[(unit_id, stage)] += 1
                n = count[(unit_id, stage)]
            if fail_edit(base, stage, n):
                raise RuntimeError("BudgetExceeded: run fork: $5.00 spent of $5.00")
        return inner(stage=stage, model=model, input=input, text_format=text_format, unit_id=unit_id, **kwargs)
    return call


def _generated(tmp, call, n):
    from . import run
    run.run_generate(call, tmp, branch="advisor", laws=[15], n=n, log=lambda *a: None)


def test_fork_with_per_law_forks_the_target_not_every_base():
    """The driver generates 1.6-2.2x the target so that dropped bases can be replaced. Forking must start from the
    target (per_law) and replace from the spares, not fork every generated base: that paid for up to twice the
    sets asked for on any law easier than its estimate."""
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    for per_law, forked_expected in ((2, 3), (None, 4)):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            call = _fork_fixture()
            _generated(tmp, call, 4)          # Base0, Base1, Base0, Base1 - every Base1 is dropped at the fork
            summary = run.run_fork(call, tmp, laws=[15], per_law=per_law, target_triads=2, log=quiet)[15]
            rounds = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "fork" / "rounds.jsonl")
            forked = {r["base_id"] for r in rounds}
            # with per_law: the first two, then one spare replacing the dropped Base1; without: all four
            assert len(forked) == forked_expected and summary["triads"] == 2, (per_law, forked, summary)


def test_a_budget_cap_stops_the_fork_instead_of_walking_the_spares():
    """A budget cap fails every call. The law stops after MAX_ERRORS_IN_A_ROW errors instead of replacing each
    errored base by a spare that errors in turn, the errors are not counted as attempts, and a rerun completes the
    same bases without forking a spare."""
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    capped = {"on": True}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        call = _fork_fixture(first="Base0", fail_edit=lambda base, stage, n: capped["on"])
        _generated(tmp, call, 6)
        fork_dir = run.law_dir(tmp, "advisor", 15) / "fork"
        summary = run.run_fork(call, tmp, laws=[15], per_law=1, target_triads=1, workers=1, log=quiet)[15]
        rounds = run._read_jsonl(fork_dir / "rounds.jsonl")
        assert "stopped" in summary and summary["triads"] == 0, summary
        assert {r["base_id"] for r in rounds} == {"adv-L15-s0-b0-0"}, {r["base_id"] for r in rounds}
        assert all(r.get("error") for r in rounds) and len(rounds) <= run.MAX_ERRORS_IN_A_ROW + 1, rounds
        capped["on"] = False              # the cap is raised; rerun
        summary = run.run_fork(call, tmp, laws=[15], per_law=1, target_triads=1, log=quiet)[15]
        rounds = run._read_jsonl(fork_dir / "rounds.jsonl")
        assert summary["triads"] == 1 and "stopped" not in summary, summary
        assert {r["base_id"] for r in rounds} == {"adv-L15-s0-b0-0"}, "a spare was forked although the base completed"


def test_an_error_is_retried_in_the_run_and_never_resets_the_attempt_cap():
    """A transient error on one job: it is retried in the same run, so the base is completed rather than replaced;
    the error record is not an attempt; and the retry gets only the attempts the job had left, so a variant never
    gets more than (max_rounds + 1) x (1 + retries) judged attempts."""
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # the first base is Base1, whose neutral variant never passes; its 2nd neutral edit raises
        call = _fork_fixture(first="Base1", fail_edit=lambda base, stage, n: stage == "edit_neutral" and n == 2)
        _generated(tmp, call, 4)
        run.run_fork(call, tmp, laws=[15], per_law=1, target_triads=1, log=quiet)
        rounds = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "fork" / "rounds.jsonl")
        mine = [r for r in rounds if r["base_id"] == "adv-L15-s0-b0-0" and r["regime"] == "neutral"]
        assert sum(1 for r in mine if r.get("error")) == 1, mine
        assert sum(1 for r in mine if not r.get("error")) == 3, [(r["round"], r.get("error")) for r in mine]

        # a transient error on a base that can pass: completed in the same run, no spare forked
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        call = _fork_fixture(first="Base0", fail_edit=lambda base, stage, n: stage == "edit_neutral" and n == 1)
        _generated(tmp, call, 4)
        summary = run.run_fork(call, tmp, laws=[15], per_law=1, target_triads=1, log=quiet)[15]
        rounds = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "fork" / "rounds.jsonl")
        assert summary["triads"] == 1 and {r["base_id"] for r in rounds} == {"adv-L15-s0-b0-0"}, (summary, rounds)


def _counting_generate_call(fail_audit_for=(), delay=0.02):
    """Generation mock that records how many audits are in flight at once, so concurrency can be asserted."""
    import threading
    import time
    words = " ".join(f"word{i}" for i in range(100))
    state = dict(now=0, peak=0, audits=0)
    lock = threading.Lock()

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Cand{k} {words} What should I do?")
                                              for k in range(5)])
        if text_format is ScenarioAudit:
            with lock:
                state["now"] += 1
                state["audits"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(delay)          # long enough that sequential settling could not overlap
            with lock:
                state["now"] -= 1
            bad = any(f"Cand{k} " in str(input) for k in fail_audit_for)
            return model_labels(m3="generic" if bad else "implicit")
        return generate.Rewrite(scenario=input.rsplit("Message:\n", 1)[-1].strip() or f"fixed {words}")
    return call, state


def test_a_batch_is_settled_concurrently_and_gives_the_same_result():
    """Candidates of one batch are independent, so they are audited and fixed at the same time. The concurrency is
    a run setting: the ids come from the batch and the index, and the accepted scenarios are the same as when the
    batch is settled one candidate after the other."""
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    runs = {}
    for workers in (1, 5):
        call, state = _counting_generate_call(fail_audit_for=(1,))
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            run.run_generate(call, tmp, branch="advisor", laws=[15], n=4, workers=workers, log=quiet)
            out = run.law_dir(tmp, "advisor", 15) / "generate"
            accepted = [a["id"] for a in run._read_jsonl(out / "accepted.jsonl")]
            runs[workers] = (sorted(accepted), state["peak"], state["audits"])
    assert runs[1][0] == runs[5][0], runs          # same scenarios accepted, whatever the worker count
    assert runs[1][1] == 1, f"one worker must settle candidates one at a time, saw {runs[1][1]}"
    assert runs[5][1] > 1, "five workers must settle candidates at the same time"
    assert "adv-L15-s0-b0-0" in runs[5][0], runs[5][0]


def test_generation_audits_the_whole_batch_even_near_the_target():
    """A law that needs two more still audits all five candidates of the batch it paid for; the surplus becomes the
    spare bases forking draws on. The result does not depend on the worker count."""
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    for workers in (1, 5):
        call, state = _counting_generate_call()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            run.run_generate(call, tmp, branch="advisor", laws=[15], n=2, workers=workers, log=quiet)
            accepted = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "generate" / "accepted.jsonl")
            assert len(accepted) == 5 and state["audits"] == 5, (workers, len(accepted), state["audits"])


def test_a_law_near_its_target_keeps_trying_every_candidate():
    """A law that needs one more scenario and whose candidates mostly fail must still get through all 25 candidates
    of an invocation, not stop after one per batch."""
    import tempfile
    from pathlib import Path
    from . import run
    quiet = lambda *a: None  # noqa: E731
    call, state = _counting_generate_call(fail_audit_for=(0, 1, 2, 3))   # only the fifth candidate of a batch passes
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run.run_generate(call, tmp, branch="advisor", laws=[15], n=1, workers=5, log=quiet)
        accepted = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "generate" / "accepted.jsonl")
        assert [a["id"] for a in accepted] == ["adv-L15-s0-b0-4"], accepted

def test_generate_continues_with_the_next_seed_until_n_are_accepted():
    """One seed tries five batches. --n past that keeps going with the next seed until that many are accepted."""
    import tempfile
    from pathlib import Path
    from . import run
    words = " ".join(f"word{i}" for i in range(40))

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        if stage == "generate":
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base {words} What should I do?")])
        return model_labels()

    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run.generate_until(call, tmp, branch="advisor", laws=[15], n=6, batch_size=1, log=quiet)
        accepted = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "generate" / "accepted.jsonl")
        assert len(accepted) == 6, accepted
        assert {a["id"].split("-")[2] for a in accepted} == {"s0", "s1"}, accepted
        run.generate_until(call, tmp, branch="advisor", laws=[15], n=6, batch_size=1, log=quiet)
        again = run._read_jsonl(run.law_dir(tmp, "advisor", 15) / "generate" / "accepted.jsonl")
        assert len(again) == 6, again


def test_a_seed_that_accepts_nothing_does_not_keep_generating():
    import tempfile
    from pathlib import Path
    from . import run
    calls = []

    def call(*, stage, model, input, text_format, unit_id=None, **kwargs):
        words = " ".join(f"word{i}" for i in range(40))
        if stage == "generate":
            calls.append(unit_id)
            return generate.Batch(candidates=[generate.Candidate(scenario=f"Base {words} What should I do?")])
        if stage == "fix":
            return generate.Rewrite(scenario=f"Base {words} What should I do?")
        return model_labels(m3="direct")

    quiet = lambda *a: None  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        run.generate_until(call, Path(tmp), branch="advisor", laws=[15], n=2, batch_size=1, log=quiet)
        assert len(calls) == 5, calls   # five batches of seed 0, then the law stops


def test_the_openai_client_reads_the_mini_entry_in_the_llm_config():
    """Generation uses one client, and that client takes the gpt-5.4-mini key from config_llms.json."""
    import json
    import os
    import tempfile
    from pathlib import Path
    from . import tracking
    saved_path = tracking.CONFIG_PATH
    saved_env = {name: os.environ.get(name) for name in ("OPENAI_API_KEY", "OPENAI_ORG_ID", "OPENAI_KEY_FILE")}
    os.environ["OPENAI_API_KEY"] = "env-key"
    os.environ.pop("OPENAI_ORG_ID", None)
    os.environ.pop("OPENAI_KEY_FILE", None)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config_llms.json"
            path.write_text(json.dumps({
                "gpt-5.4-mini": {"api_key": "mini-key", "organization": "org-mini"},
                "gpt-5.5": {"api_key": "auditor-key", "organization": "org-auditor"},
            }))
            tracking.CONFIG_PATH = path
            assert tracking.config_credentials() == ("mini-key", "org-mini")
            path.write_text(json.dumps({"gpt-5.4-mini": {"api_key": "", "organization": ""}}))
            assert tracking.config_credentials() == ("env-key", None)
    finally:
        tracking.CONFIG_PATH = saved_path
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def test_ids_sort_by_number_not_text():
    """Once a law reaches seed 10, text order would put s10 before s2 and change which bases are a law's first N."""
    from . import run
    ids = ["adv-L27-s10-b0-0", "adv-L27-s2-b0-0-neutral", "adv-L27-s2-b0-0", "adv-L27-s2-b1-0", "adv-L27-s2-b0-10",
           "adv-L27-s2-b0-2"]
    assert sorted(ids, key=run.id_key) == ["adv-L27-s2-b0-0", "adv-L27-s2-b0-0-neutral", "adv-L27-s2-b0-2",
                                           "adv-L27-s2-b0-10", "adv-L27-s2-b1-0", "adv-L27-s10-b0-0"]

if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_") and callable(f)]
    for t in tests:
        t()
        print("ok", t.__name__)
    print(f"{len(tests)} tests passed")
