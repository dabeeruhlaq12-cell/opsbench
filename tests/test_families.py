"""Every family: solvable from documents alone, deterministic, and robust to bad answers."""

from __future__ import annotations

import json

import pytest

from opsbench.core import META_FILE, TASK_FILE, Grade
from opsbench.registry import FAMILIES, get_family
from opsbench.splits import make_instance

from .conftest import FAMILY_IDS

MALFORMED = [None, [], "approve everything", 42, {"unexpected": True}, {"invoices": "all good"}]


def test_family_ids_unique_and_documented():
    assert len(FAMILY_IDS) == len(set(FAMILY_IDS)) == 10
    for f in FAMILIES:
        assert f.id and f.title and f.category and f.summary


def test_reference_solver_passes_every_public_instance(public_instances):
    for inst in public_instances:
        family = get_family(inst.family)
        files = {k: v for k, v in inst.workspace().items() if k not in (TASK_FILE, META_FILE)}
        grade = family.grade(family.solve(files), inst.truth)
        assert grade.passed, (inst.instance_id, grade.error, [c for c in grade.checks if not c.ok])


def test_empty_answer_scores_low(public_instances):
    for inst in public_instances:
        assert get_family(inst.family).grade({}, inst.truth).score <= 0.3, inst.instance_id


@pytest.mark.parametrize("family_id", FAMILY_IDS)
def test_generation_is_deterministic(family_id):
    for index in range(3):
        a = make_instance(family_id, "public", index)
        b = make_instance(family_id, "public", index)
        assert a == b


@pytest.mark.parametrize("family_id", FAMILY_IDS)
@pytest.mark.parametrize("answer", MALFORMED, ids=repr)
def test_malformed_answers_never_crash(family_id, answer):
    inst = make_instance(family_id, "public", 0)
    grade = get_family(family_id).grade(answer, inst.truth)
    assert isinstance(grade, Grade)
    assert not grade.passed


def test_truth_never_leaks_into_workspace(public_instances):
    for inst in public_instances:
        blob = json.dumps(inst.workspace())
        assert "truth" not in inst.workspace()
        # The serialised truth as a whole must not appear verbatim in the documents.
        assert json.dumps(inst.truth, sort_keys=True) not in blob


@pytest.mark.parametrize("family_id", FAMILY_IDS)
def test_partial_credit_exists(family_id):
    """Perturbing a correct answer should usually cost something but not everything."""
    family = get_family(family_id)
    partial = 0
    for index in range(10):
        inst = make_instance(family_id, "public", index)
        files = {k: v for k, v in inst.workspace().items() if k not in (TASK_FILE, META_FILE)}
        answer = family.solve(files)
        perturbed = _perturb(answer)
        score = family.grade(perturbed, inst.truth).score
        assert score < 1.0 or perturbed == answer
        partial += 0.0 < score < 1.0
    assert partial >= 5, f"only {partial}/10 perturbed answers earned partial credit"


def _perturb(answer):
    """Change the first number found (depth-first) by +137."""
    done = [False]

    def walk(node):
        if done[0]:
            return node
        if isinstance(node, bool):
            return node
        if isinstance(node, (int, float)):
            done[0] = True
            return node + 137
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    out = walk(answer)
    if not done[0]:
        # No number anywhere: flip the first string value instead.
        out = json.loads(json.dumps(answer))
        _flip_first_string(out)
    return out


def _flip_first_string(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, str):
                node[k] = v + "_x"
                return True
            if _flip_first_string(v):
                return True
    if isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str):
                node[i] = v + "_x"
                return True
            if _flip_first_string(v):
                return True
    return False
