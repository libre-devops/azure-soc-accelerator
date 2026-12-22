"""Inheritance, data source sets, the checks beyond the twelve rules, and the catalogue file itself."""

from __future__ import annotations

from typing import Any

import pytest

from urbac_model.model import CATALOGUE_FILE, Catalogue, InheritanceError, Model
from urbac_model.rules import lint

from .conftest import STACK, WORKSPACE

# The only strings the catalogue may hold before anything is confirmed: five seen in Microsoft's own
# examples. Anything else would be an invented action string, so a hint from anywhere else fails here.
# A sixth example, microsoft.xdr/securityposture/read, was dropped: Microsoft Graph refuses it as not
# a valid permission when it is sent in a role definition (22 December 2026).
# The last two are held under the name Microsoft Graph stores them by. The examples give them
# without "core", and a role created with that spelling is read back with it (22 December 2026).
KNOWN_HINTS = {
    "microsoft.xdr/secops/securitydata/alerts/manage",
    "microsoft.xdr/secops/securitydata/response/manage",
    "microsoft.xdr/secops/rawdata/huntingschema/read",
    "microsoft.xdr/configuration/security/core/read",
    "microsoft.xdr/configuration/security/core/manage",
}


def failing_checks(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> set[str]:
    return {finding.check for finding in lint(Model.from_dict(model_data), Catalogue.from_dict(catalogue_data)).failures}


def test_inheritance_is_resolved_into_one_flat_list(model: Model) -> None:
    t1 = model.roles["XDR-SOC-Analyst-T1"].permissions
    t2 = model.roles["XDR-SOC-Analyst-T2"].permissions
    t3 = model.roles["XDR-SOC-Analyst-T3"].permissions
    resolved = model.resolved_permissions("XDR-SOC-Analyst-T3")
    assert resolved == [*t1, *t2, *t3]
    assert len(resolved) == len(set(resolved))
    assert model.ancestors("XDR-SOC-Analyst-T3") == ["XDR-SOC-Analyst-T2", "XDR-SOC-Analyst-T1"]


def test_the_workload_admin_roles_share_one_permission_list(model: Model) -> None:
    lists = {tuple(role.permissions) for name, role in model.roles.items() if name.startswith("XDR-Workload-Admin-")}
    assert lists == {("security_data_basics:read", "core_security_settings:manage", "system_settings:read")}


def test_own_and_inherited_are_told_apart(model: Model) -> None:
    marks = model.own_or_inherited("XDR-Platform-Admin")
    assert marks["core_security_settings:manage"] == "own"
    assert marks["data:manage"] == "inherited"


def test_data_source_sets_come_down_to_named_leaves(model: Model) -> None:
    assert model.role_leaves("XDR-SOC-Reader") == ["endpoint", "identity", "office365", "cloud_apps", WORKSPACE]
    assert model.role_leaves("XDR-Workload-Admin-Identity") == ["identity"]
    assert model.role_leaves("XDR-AppSec-Scanner") == ["<confirm in tenant>"]
    assert model.sentinel_entries() == [WORKSPACE]


def test_a_cycle_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    model_data["roles"]["XDR-SOC-Analyst-T1"]["inherits"] = "XDR-SOC-Analyst-T3"
    model = Model.from_dict(model_data)
    with pytest.raises(InheritanceError, match="cycle"):
        model.ancestors("XDR-SOC-Analyst-T1")
    assert failing_checks(model_data, catalogue_data) == {"inheritance"}


def test_a_missing_parent_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    model_data["roles"]["XDR-SOC-Analyst-T2"]["inherits"] = "XDR-SOC-Analyst-T0"
    with pytest.raises(InheritanceError, match="not a role in the model"):
        Model.from_dict(model_data).ancestors("XDR-SOC-Analyst-T2")
    assert "inheritance" in failing_checks(model_data, catalogue_data)


def chain(model_data: dict[str, Any], length: int) -> str:
    """Roles XDR-Chain-0 to XDR-Chain-<length>, each inheriting the one before. Returns the last."""
    for n in range(length + 1):
        role = {"description": "A link.", "data_sources": ["endpoint"], "access_tier": "A", "permissions": [f"chain_{n}:read"]}
        if n:
            role["inherits"] = f"XDR-Chain-{n - 1}"
        model_data["roles"][f"XDR-Chain-{n}"] = role
    return f"XDR-Chain-{length}"


def test_four_levels_of_inheritance_resolve(model_data: dict[str, Any]) -> None:
    last = chain(model_data, 4)
    assert len(Model.from_dict(model_data).ancestors(last)) == 4


def test_five_levels_of_inheritance_are_refused_as_the_stack_refuses_them(model_data: dict[str, Any]) -> None:
    last = chain(model_data, 5)
    with pytest.raises(InheritanceError, match="more than 4"):
        Model.from_dict(model_data).ancestors(last)


def test_sets_nested_too_deep_are_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    sets = model_data["data_source_sets"]
    sets.update({"d1": ["d2"], "d2": ["d3"], "d3": ["d4"], "d4": ["d5"], "d5": ["endpoint"]})
    model_data["roles"]["XDR-SOC-Reader"]["data_sources"] = "d1"
    assert failing_checks(model_data, catalogue_data) == {"data sources"}


def test_sets_in_a_cycle_are_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    model_data["data_source_sets"].update({"loop_a": ["loop_b"], "loop_b": ["loop_a"]})
    model_data["roles"]["XDR-SOC-Reader"]["data_sources"] = "loop_a"
    assert failing_checks(model_data, catalogue_data) == {"data sources"}


def test_an_unknown_data_source_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    model_data["roles"]["XDR-Posture-Reader"]["data_sources"] = ["endpoints"]
    assert failing_checks(model_data, catalogue_data) == {"data sources"}


def test_a_sentinel_workspace_the_catalogue_lacks_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    model_data["data_source_sets"]["sentinel_prod"].append("log-not-in-the-catalogue")
    assert failing_checks(model_data, catalogue_data) == {"data sources"}


def test_a_placeholder_is_unresolved_and_not_a_failure(model: Model, catalogue: Catalogue) -> None:
    result = lint(model, catalogue)
    assert result.passed
    assert {(finding.role, finding.keys) for finding in result.unresolved} == {
        (None, ("<confirm in tenant>",)),
        ("XDR-AppSec-Scanner", ("<confirm in tenant>",)),
    }


def test_a_model_key_missing_from_the_catalogue_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    del catalogue_data["permissions"]["alerts:manage"]
    assert failing_checks(model_data, catalogue_data) == {"catalogue"}


def test_a_catalogue_key_the_model_lacks_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    catalogue_data["permissions"]["no_such_permission:read"] = {"actions": [], "confirmed": False, "confirmed_on": None}
    assert failing_checks(model_data, catalogue_data) == {"catalogue"}


@pytest.mark.parametrize(
    "entry",
    [
        {"actions": [], "confirmed": True, "confirmed_on": "2026-01-01"},
        {"actions": ["microsoft.xdr/test/a/read"], "confirmed": True, "confirmed_on": None},
        {"actions": ["microsoft.xdr/test/*"], "confirmed": True, "confirmed_on": "2026-01-01"},
        {"actions": ["Microsoft.XDR/Test"], "confirmed": False, "confirmed_on": None},
        {"actions": [], "confirmed": False, "confirmed_on": None, "confirmd": True},
    ],
    ids=["confirmed without actions", "confirmed without a date", "a wildcard", "not an action string", "a misspelt field"],
)
def test_a_malformed_catalogue_entry_is_refused(entry: dict[str, Any], model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    catalogue_data["permissions"]["alerts:manage"] = entry
    assert failing_checks(model_data, catalogue_data) == {"catalogue"}


def test_a_misspelt_role_field_is_refused(model_data: dict[str, Any], catalogue_data: dict[str, Any]) -> None:
    role = model_data["roles"]["XDR-SOC-Analyst-T2"]
    role["inherit"] = role.pop("inherits")
    # Without its parent, T2 also breaks rule 11 (response without alerts on Sentinel) and rule 7 does not apply.
    assert "structure" in failing_checks(model_data, catalogue_data)


def test_every_shipped_role_says_what_it_is_used_for(model: Model) -> None:
    for role in model.roles.values():
        assert isinstance(role.used_for, str), role.name
        assert role.used_for.strip(), role.name
        assert role.used_for != role.description, f"{role.name}: used_for says who and why, not what the description says"


@pytest.mark.parametrize("used_for", [None, "", 7, ["a", "list"]], ids=["absent", "empty", "a number", "a list"])
def test_a_role_that_does_not_say_what_it_is_used_for_is_refused(
    model_data: dict[str, Any], catalogue_data: dict[str, Any], used_for: Any
) -> None:
    assert "structure" not in failing_checks(model_data, catalogue_data)
    role = model_data["roles"]["XDR-SOC-Lead"]
    if used_for is None:
        del role["used_for"]
    else:
        role["used_for"] = used_for
    found = [f for f in lint(Model.from_dict(model_data), Catalogue.from_dict(catalogue_data)).failures if f.check == "structure"]
    assert len(found) == 1
    assert "XDR-SOC-Lead" in str(found[0])
    assert "used_for" in str(found[0])


def test_the_committed_catalogue_is_what_the_tool_writes(catalogue: Catalogue) -> None:
    assert (STACK / CATALOGUE_FILE).read_text(encoding="utf-8") == catalogue.dump()


def test_the_committed_catalogue_follows_the_model_and_invents_no_hint(model: Model, catalogue: Catalogue) -> None:
    assert list(catalogue.permissions) == model.permission_keys
    for key, entry in catalogue.permissions.items():
        assert entry.hint is None or entry.hint in KNOWN_HINTS, key
    assert set(catalogue.unplaced_hints) <= KNOWN_HINTS


def test_a_dumped_catalogue_reads_back_the_same(confirmed_catalogue: Catalogue) -> None:
    import yaml

    again = Catalogue.from_dict(yaml.safe_load(confirmed_catalogue.dump()))
    assert again == confirmed_catalogue
