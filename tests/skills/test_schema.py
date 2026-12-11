"""The SKILL.md parser is a recognizer: every closed vocabulary rejects, every
cross-reference is checked, and the valid fixture parses to the expected shape."""

from __future__ import annotations

import copy

import pytest

from avaloka.skills import primitives as prim
from avaloka.skills.schema import (
    CHECKS, PERMISSIVE_SPDX, ROLE_CATALOGUE, Skill, SkillError, parse_skill, resolve, validate,
)
from avaloka.recipes.registry import RECIPE_IDS

from ._fixture import BODY, FRONT, mutated, render


def test_fixture_parses_to_the_declared_shape():
    s = parse_skill(render())
    assert isinstance(s, Skill)
    assert s.id == "general/sample" and s.major == 1
    assert [r.role for r in s.required] == ["timestamp", "amount"]
    assert s.required[0].base == "time" and "total" in s.required[1].hints
    assert [st.uses for st in s.steps] == ["recipe:profile", "recipe:trend", "primitive:robust_z", "sql:by_cat"]
    assert s.steps[1].after == ("s1",)
    assert s.swarm.essential == ("base",) and s.swarm.merge == "worst_verdict"
    assert s.dataset.planted_truth[0].kind == "value"
    assert set(s.sections) == {"Use when", "Clarify first", "Method", "Statistical guards", "Report"}
    assert validate(s) == []


def _rejects(front, body=BODY, field=None):
    with pytest.raises(SkillError) as e:
        parse_skill(render(front, body))
    if field:
        assert field in str(e.value), str(e.value)


@pytest.mark.parametrize("key,value", [
    ("status", "draft"), ("domain", "fintech"), ("level", "analytics"), ("editions", ["community"]),
    ("outputs", ["pdf"]), ("checks", ["be_careful"]), ("version", "1"), ("version", 1.0),
    ("name", "Sample_Skill"), ("description", "two\nlines"), ("questions", ["only", "two"]),
    ("references", ["https://example.org"]),
])
def test_closed_top_level_values_are_rejected(key, value):
    _rejects(mutated(**{key: value}), field=key)


@pytest.mark.parametrize("missing", [k for k in FRONT if k != "sources"])
def test_every_required_key_is_required(missing):
    _rejects(mutated(**{missing: None}), field="missing keys")


def test_unknown_top_level_key_is_rejected():
    fm = mutated(); fm["tags"] = ["x"]
    _rejects(fm, field="unknown keys")


def test_role_must_be_in_the_catalogue():
    fm = mutated(); fm["roles"]["required"][0] = {"role": "txn_date"}
    _rejects(fm, field="roles.required[0].role")


def test_role_catalogue_bases_are_structural_roles():
    from avaloka.outcomes.semantics import ROLES
    assert all(base in ROLES for base, _ in ROLE_CATALOGUE.values())


def test_role_cannot_be_both_required_and_optional():
    fm = mutated(); fm["roles"]["optional"] = [{"role": "amount"}]
    _rejects(fm, field="both required and optional")


@pytest.mark.parametrize("uses", ["recipe:forecast", "primitive:magic", "model:xgboost", "profile", "train:thing"])
def test_uses_must_resolve_to_a_known_kind_and_id(uses):
    fm = mutated(); fm["steps"][0]["uses"] = uses
    _rejects(fm, field="steps[0].uses")


def test_recipe_ids_are_the_registry_ids():
    assert "profile" in RECIPE_IDS and "trend" in RECIPE_IDS   # the fixture relies on these


def test_sql_step_placeholders_must_be_declared_roles():
    fm = mutated(); fm["steps"][3]["query"] = "SELECT {merchant_id} FROM t"
    _rejects(fm, field="placeholders")


def test_sql_step_needs_a_query_and_only_sql_steps_carry_one():
    fm = mutated(); del fm["steps"][3]["query"]
    _rejects(fm, field="steps[3].query")
    fm = mutated(); fm["steps"][0]["query"] = "SELECT 1"
    _rejects(fm, field="steps[0].query")


def test_param_role_references_must_be_declared():
    fm = mutated(); fm["steps"][1]["params"]["measure"] = "$revenue"
    _rejects(fm, field="$revenue")


def test_step_after_must_exist_and_be_acyclic():
    fm = mutated(); fm["steps"][1]["after"] = ["s9"]
    _rejects(fm, field="after")
    fm = mutated(); fm["steps"][0]["after"] = ["s2"]
    _rejects(fm, field="cycle")


def test_duplicate_step_ids_are_rejected():
    fm = mutated(); fm["steps"][1]["id"] = "s1"
    _rejects(fm, field="duplicate step ids")


def test_lanes_must_be_declared_and_used():
    fm = mutated(); fm["steps"][0]["lane"] = "ghost"
    _rejects(fm, field="undeclared lanes")
    fm = mutated(); fm["swarm"]["lanes"] = ["base", "score", "idle"]
    _rejects(fm, field="no step")


def test_essential_names_exactly_min_lanes():
    fm = mutated(); fm["swarm"]["essential"] = ["base", "score"]
    _rejects(fm, field="swarm.essential")
    fm = mutated(); fm["swarm"]["min_lanes"] = 3
    _rejects(fm, field="swarm.min_lanes")


def test_preview_editions_cap_min_lanes_at_two():
    fm = mutated()
    fm["steps"].append({"id": "s5", "uses": "recipe:describe", "lane": "third"})
    fm["swarm"] = {"lanes": ["base", "score", "third"], "min_lanes": 3,
                   "essential": ["base", "score", "third"], "merge": "vote"}
    _rejects(fm, field="swarm.min_lanes")
    fm["editions"] = ["professional", "enterprise"]
    assert parse_skill(render(fm)).swarm.min_lanes == 3


def test_merge_rule_is_closed():
    fm = mutated(); fm["swarm"]["merge"] = "average"
    _rejects(fm, field="swarm.merge")


@pytest.mark.parametrize("spdx", ["CC-BY-SA-4.0", "CC-BY-NC-4.0", "DbCL-1.0", "ODbL-1.0", "NOASSERTION", "GPL-3.0-only", "AGPL-3.0"])
def test_only_permissive_licences_pass(spdx):
    assert spdx not in PERMISSIVE_SPDX
    fm = mutated(); fm["dataset"]["public"][0]["spdx"] = spdx
    _rejects(fm, field="spdx")


def test_generator_spec_shape_and_truth_kinds():
    fm = mutated(); fm["dataset"]["generator"] = "numpy:random"
    _rejects(fm, field="dataset.generator")
    fm = mutated(); fm["dataset"]["planted_truth"][0]["kind"] = "guess"
    _rejects(fm, field="planted_truth[0].kind")
    fm = mutated(); fm["dataset"]["planted_truth"] = []
    _rejects(fm, field="planted_truth")


def test_sources_bounds():
    fm = mutated(sources={"min": 2, "max": 1})
    _rejects(fm, field="sources")
    assert parse_skill(render(mutated(sources={"min": 1, "max": 3}))).sources_max == 3


@pytest.mark.parametrize("body,field", [
    (BODY.replace("## Clarify first", "## Clarify"), "sections must start"),
    (BODY.replace("## Report\nText.\n", ""), "sections must start"),
    (BODY + "\n## Pricing\nText.\n", "unknown sections"),
    (BODY.replace("## Method\nText.", "## Method\n"), "is empty"),
    (BODY.replace("## Use when\nText.\n", "## Use when\nText.\n## Use when\nAgain.\n"), "sections must start"),
])
def test_body_sections_are_fixed(body, field):
    _rejects(copy.deepcopy(FRONT), body=body, field=field)


def test_optional_editions_section_is_allowed():
    s = parse_skill(render(body=BODY + "\n## Editions\nFiles only on OSS.\n"))
    assert "Editions" in s.sections


def test_missing_front_matter_fence_is_rejected():
    with pytest.raises(SkillError):
        parse_skill("name: x\n" + BODY)


def test_validate_checks_the_tree_position(tmp_path):
    p = tmp_path / "general" / "other" / "SKILL.md"
    p.parent.mkdir(parents=True)
    p.write_text(render(), encoding="utf-8")
    s = parse_skill(p.read_text(), p)
    assert any("directory" in m for m in validate(s))
    good = tmp_path / "general" / "sample" / "SKILL.md"
    good.parent.mkdir(parents=True)
    good.write_text(render(), encoding="utf-8")
    assert validate(parse_skill(good.read_text(), good)) == []


def test_resolution_is_consistent_only_when_status_matches_reality():
    s = parse_skill(render())                      # planned, robust_z planned, generator absent
    r = resolve(s)
    assert r.unresolved_uses == ("primitive:robust_z",) and not r.generator_resolved
    assert r.consistent and not r.complete
    ready = parse_skill(render(mutated(status="ready")))
    assert not resolve(ready).consistent


def test_primitive_registry_is_well_formed():
    assert prim.PRIMITIVE_IDS and len(set(prim.PRIMITIVE_IDS)) == len(prim.PRIMITIVE_IDS)
    for p in prim.PRIMITIVES.values():
        assert p.status in prim.STATUSES
        if p.status == "implemented":
            assert p.resolve(), f"{p.id} claims an implementation that does not import"
    with pytest.raises(ValueError):
        prim.PrimitiveSpec("x", "t", status="implemented")
    with pytest.raises(KeyError):
        prim.get("nothing")


def test_checks_vocabulary_names_the_statistical_guards_the_design_requires():
    for c in ("leakage_safe_split", "baseline_to_beat", "multiple_testing_control", "double_entry_balance"):
        assert c in CHECKS
