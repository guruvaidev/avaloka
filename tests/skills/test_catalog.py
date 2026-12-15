"""Every SKILL.md in the tree parses, sits in the right directory, and is
honest about its status. A ``planned`` skill is reported as xfail naming what
it waits on; a ``ready`` skill must resolve completely, must have a generator
whose truth ids match its front matter, and must have a golden directory
(tests/skills/golden/<domain>/<name>/) that the runner test executes. Nothing
here passes silently: a planned skill that resolves fails ("promote it"), and
a ready skill with no golden fails ("prove it")."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path

import pytest

from avaloka.skills.schema import SKILLS_ROOT, discover, load_skill, resolve

GOLDEN = Path(__file__).parent / "golden"
PATHS = discover(SKILLS_ROOT)
IDS = [f"{p.parent.parent.name}/{p.parent.name}" for p in PATHS]


def test_the_six_deep_skills_are_present():
    expected = {"finance/fraud", "supply_chain/demand-forecast", "subscription/churn",
                "general/anomaly-iforest", "adtech/adtech-supply-demand", "finance/pnl-ledger"}
    assert expected <= set(IDS), sorted(expected - set(IDS))


@pytest.mark.parametrize("path", PATHS, ids=IDS)
def test_skill_parses_and_sits_in_its_directory(path):
    skill = load_skill(path)
    assert skill.id == f"{path.parent.parent.name}/{path.parent.name}"


@pytest.mark.parametrize("path", PATHS, ids=IDS)
def test_status_matches_what_resolves(path):
    skill = load_skill(path)
    r = resolve(skill)
    if skill.status == "ready":
        assert r.complete, f"{skill.id} is ready but {r.missing()} do not resolve"
    else:
        assert not r.complete, f"{skill.id} is planned but everything resolves: promote it to ready"
        pytest.xfail(f"{skill.id} planned; waiting on {r.missing()}")


@pytest.mark.parametrize("path", PATHS, ids=IDS)
def test_ready_skill_generator_plants_exactly_its_truth(path):
    skill = load_skill(path)
    if skill.status != "ready":
        pytest.xfail(f"{skill.id} planned; generator {skill.dataset.generator} not implemented")
    mod, _, fn = skill.dataset.generator.partition(":")
    generated = getattr(import_module(mod), fn)(skill.dataset.seed)
    assert generated.tables, "generator produced no tables"
    assert set(generated.truth) == {t.id for t in skill.dataset.planted_truth}
    again = getattr(import_module(mod), fn)(skill.dataset.seed)
    assert again.truth == generated.truth, "generator is not deterministic for its seed"


@pytest.mark.parametrize("path", PATHS, ids=IDS)
def test_ready_skill_has_a_golden_case(path):
    skill = load_skill(path)
    if skill.status != "ready":
        pytest.xfail(f"{skill.id} planned; no golden expected yet")
    golden = GOLDEN / skill.domain / skill.name
    assert (golden / "expected.json").exists(), (
        f"{skill.id} is ready but has no {golden}/expected.json; the runner test needs it")


def test_question_wording_is_varied_enough_for_intent_fixtures():
    for p in PATHS:
        s = load_skill(p)
        firsts = {q.split()[0].lower() for q in s.questions}
        assert len(firsts) >= 2, f"{s.id}: every question starts with the same word"
