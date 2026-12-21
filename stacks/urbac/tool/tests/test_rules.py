"""The twelve rules: the shipped model passes each one, and a model that breaks only one rule fails
with that rule's number and no other."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from urbac_model.model import Catalogue, Model
from urbac_model.rules import RULES, lint

from .conftest import WORKSPACE

Change = Callable[[dict[str, Any], dict[str, Any]], None]


def add(role: str, *keys: str) -> Change:
    def change(model: dict[str, Any], catalogue: dict[str, Any]) -> None:
        model["roles"][role]["permissions"] += list(keys)

    return change


def remove(role: str, key: str) -> Change:
    def change(model: dict[str, Any], catalogue: dict[str, Any]) -> None:
        model["roles"][role]["permissions"].remove(key)

    return change


def set_field(role: str, field: str, value: Any) -> Change:
    def change(model: dict[str, Any], catalogue: dict[str, Any]) -> None:
        if value is None:
            del model["roles"][role][field]
        else:
            model["roles"][role][field] = value

    return change


def rename(old: str, new: str) -> Change:
    def change(model: dict[str, Any], catalogue: dict[str, Any]) -> None:
        model["roles"][new] = model["roles"].pop(old)

    return change


def copy_role(old: str, new: str) -> Change:
    def change(model: dict[str, Any], catalogue: dict[str, Any]) -> None:
        model["roles"][new] = dict(model["roles"][old])

    return change


def sentinel_set(*members: str) -> Change:
    """Replace the Sentinel set, and list its members in the catalogue, so only rule 4 can object."""

    def change(model: dict[str, Any], catalogue: dict[str, Any]) -> None:
        model["data_source_sets"]["sentinel_prod"] = list(members)
        for member in members:
            catalogue["sentinel_workspaces"][member] = {"app_scope_id": None, "confirmed": False, "confirmed_on": None}

    return change


BREAKS: list[tuple[int, str, Change]] = [
    (1, "a role holds a key the catalogue section does not list", add("XDR-SOC-Reader", "no_such_permission:read")),
    (2, "a role name outside the pattern", rename("XDR-SOC-Reader", "XDR_SOC_Reader")),
    (2, "two roles whose groups differ only by letter case", copy_role("XDR-SOC-Reader", "XDR-SOC-READER")),
    (3, "a role with no access tier", set_field("XDR-SOC-Reader", "access_tier", None)),
    (3, "a role with no description", set_field("XDR-Posture-Reader", "description", None)),
    (3, "a tier outside A to E", set_field("XDR-SOC-Reader", "access_tier", "F")),
    (4, "a wildcard in the Sentinel set", sentinel_set("*")),
    (4, "a Sentinel entry that is an id rather than a name", sentinel_set("00000000-0000-0000-0000-000000000000")),
    (4, "a Sentinel entry that is a path", sentinel_set("/subscriptions/x/resourceGroups/y/workspaces/z")),
    (4, "a role asking for every data source", set_field("XDR-SOC-Reader", "all_data_sources", True)),
    (5, "access management with another manage permission", add("XDR-Access-Admin", "system_settings:manage")),
    (6, "executing and approving hard actions in one role", add("XDR-SOC-Lead", "execute_hard_actions:manage")),
    (7, "email content outside the investigator role", add("XDR-SOC-Analyst-T2", "email_content:read")),
    (7, "the email content investigator below tier E", set_field("XDR-Email-Content-Investigator", "access_tier", "D")),
    (8, "advanced live response below tier D", set_field("XDR-SOC-Analyst-T3", "access_tier", "C")),
    (9, "data management outside the platform roles", add("XDR-Detection-Engineer", "data:manage")),
    (10, "a workload admin over two data sources", set_field("XDR-Workload-Admin-Endpoint", "data_sources", ["endpoint", "identity"])),
    (10, "a workload admin over a Sentinel workspace", set_field("XDR-Workload-Admin-Endpoint", "data_sources", [WORKSPACE])),
    (11, "a Sentinel responder with alerts but not response", remove("XDR-SOC-Analyst-T1", "response:manage")),
    (11, "a Sentinel responder with response but not alerts", remove("XDR-SOC-Analyst-T1", "alerts:manage")),
    (12, "a role restating a permission it inherits", add("XDR-SOC-Analyst-T2", "alerts:manage")),
    (12, "a role listing a permission twice", add("XDR-Auditor", "playbooks:read")),
]


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.__name__)
def test_the_shipped_model_passes_each_rule(rule: Callable[[Model, Catalogue], list[Any]], model: Model, catalogue: Catalogue) -> None:
    assert rule(model, catalogue) == []


def test_the_shipped_model_lints_with_no_failures(model: Model, catalogue: Catalogue) -> None:
    result = lint(model, catalogue)
    assert result.passed, [str(finding) for finding in result.failures]


def test_every_rule_has_its_number_and_its_text() -> None:
    assert [rule.__name__.split("_")[1] for rule in RULES] == [str(n) for n in range(1, 13)]
    for number, rule in enumerate(RULES, 1):
        assert rule.__doc__ is not None
        assert rule.__doc__.startswith(f"Rule {number}:")


def test_every_rule_has_a_breaking_case() -> None:
    assert {number for number, _, _ in BREAKS} == set(range(1, 13))


@pytest.mark.parametrize(("number", "why", "change"), BREAKS, ids=[f"rule {n}: {why}" for n, why, _ in BREAKS])
def test_a_model_breaking_one_rule_fails_with_that_rule_only(
    number: int, why: str, change: Change, model_data: dict[str, Any], catalogue_data: dict[str, Any]
) -> None:
    change(model_data, catalogue_data)
    result = lint(Model.from_dict(model_data), Catalogue.from_dict(catalogue_data))
    assert not result.passed, why
    assert {finding.check for finding in result.failures} == {f"rule {number}"}, [str(f) for f in result.failures]


def test_a_failure_names_the_rule_the_role_and_the_keys(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    add("XDR-SOC-Lead", "execute_hard_actions:manage")(model_data, catalogue_data)
    [finding] = lint(Model.from_dict(model_data), Catalogue.from_dict(catalogue_data)).failures
    assert str(finding).startswith("rule 6: XDR-SOC-Lead: ")
    assert finding.keys == ("execute_hard_actions:manage", "approve_hard_actions:manage")


def test_rule_7_follows_inheritance(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    add("XDR-SOC-Analyst-T2", "email_content:read")(model_data, catalogue_data)
    failures = lint(Model.from_dict(model_data), Catalogue.from_dict(catalogue_data)).failures
    assert {finding.role for finding in failures} == {"XDR-SOC-Analyst-T2", "XDR-SOC-Analyst-T3"}


def test_rule_11_applies_only_to_roles_that_cover_sentinel(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    # The posture roles cover the endpoint only, so one half of the pair is allowed there.
    add("XDR-Posture-Remediator", "response:manage")(model_data, catalogue_data)
    assert lint(Model.from_dict(model_data), Catalogue.from_dict(catalogue_data)).passed
