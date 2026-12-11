"""Schema v1.1 (the breadth catalogue's additions) bites: the new domains, roles and
check ids are recognised, the optional guard sentence is kept, and the old refusals
still hold for anything outside the lists."""

from __future__ import annotations

import pytest

from avaloka.skills import primitives
from avaloka.skills.schema import (CHECKS, DOMAINS, DOMAIN_TO_VOCAB, ROLE_CATALOGUE, SkillError, parse_skill)
from avaloka.outcomes import semantics as _sem
from tests.skills._fixture import mutated, render


def test_method_domains_are_recognised_and_mapped_to_a_vocabulary():
    for d in ("data_engineering", "statistics", "econometrics", "time_series", "ml", "customer", "risk"):
        assert d in DOMAINS and d in DOMAIN_TO_VOCAB
        parse_skill(render(mutated(domain=d)))


def test_structural_roles_map_onto_base_roles():
    for r in ("measure", "dimension", "arm", "group", "outcome", "unit_id", "weight", "key", "stage"):
        base, hints = ROLE_CATALOGUE[r]
        assert base in _sem.ROLES and hints
    roles = {"required": [{"role": "timestamp"}, {"role": "amount"}, {"role": "measure"},
                          {"role": "arm", "hints": ["variant"]}],
             "optional": [{"role": "category"}]}
    s = parse_skill(render(mutated(roles=roles)))
    assert s.required[2].base == "measure" and s.required[3].base == "dimension" and "variant" in s.required[3].hints


def test_check_may_carry_a_guard_sentence():
    s = parse_skill(render(mutated(checks=["min_rows", {"id": "min_group_n", "guard": "30 rows per group."}])))
    assert s.checks == ("min_rows", "min_group_n")
    assert s.guards == {"min_group_n": "30 rows per group."}


@pytest.mark.parametrize("bad", [
    [{"id": "min_group_n"}],                                    # guard missing
    [{"id": "min_group_n", "guard": ""}],                      # empty guard
    [{"id": "not_a_check", "guard": "x"}],                     # id outside CHECKS
    [{"id": "min_group_n", "guard": "x", "note": "y"}],        # unknown key
    [{"id": "min_rows", "guard": "x"}, "min_rows"],            # duplicate id
])
def test_guarded_check_is_still_a_recognizer(bad):
    with pytest.raises(SkillError):
        parse_skill(render(mutated(checks=bad)))


def test_new_check_ids_are_in_the_closed_list():
    for c in ("welch_not_student", "parallel_trends_tested", "small_cell_suppression", "control_total_tie_out",
              "exposure_offset", "out_of_time_validation", "declared_before_running"):
        assert c in CHECKS


def test_implemented_library_primitives_name_an_import_path():
    for pid, spec in primitives.PRIMITIVES.items():
        if spec.status == "implemented":
            assert spec.module and ":" in spec.module, pid
    assert primitives.PRIMITIVES["scipy.stats.ttest_ind"].resolve()
    assert not primitives.PRIMITIVES["causal.synthetic_control"].resolve()
