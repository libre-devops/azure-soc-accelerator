"""Compare a tenant's unified RBAC roles and assignments with the model, reading only.

Only what the catalogue has confirmed is compared: a role whose permissions or data sources are not
all confirmed is reported as not compared, never as the same. Roles whose names do not start XDR-
are outside the model (Microsoft imports some when a workload is turned over to unified RBAC) and
are listed, not compared.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from typing import Any

from .graph import allowed_actions
from .model import Catalogue, InheritanceError, Model, is_placeholder

MODEL_PREFIX = "XDR-"
# Graph's appScopeId for every data source, now and in future.
EVERY_DATA_SOURCE = "/"

SAME, DRIFT, NOT_COMPARED = 0, 1, 2


@dataclasses.dataclass
class DiffReport:
    drift: list[str] = dataclasses.field(default_factory=list)
    not_compared: list[str] = dataclasses.field(default_factory=list)
    notes: list[str] = dataclasses.field(default_factory=list)

    @property
    def exit_code(self) -> int:
        if self.drift:
            return DRIFT
        return NOT_COMPARED if self.not_compared else SAME

    def lines(self) -> list[str]:
        out: list[str] = []
        for title, items in (("Drift", self.drift), ("Not compared", self.not_compared), ("Notes", self.notes)):
            if items:
                out.append(f"{title}:")
                out.extend(f"  {item}" for item in items)
        if self.drift:
            out.append(f"diff: {len(self.drift)} differences from the model")
        elif self.not_compared:
            out.append(f"diff: no differences in what could be compared, but {len(self.not_compared)} things could not be")
        else:
            out.append("diff: the tenant is the same as the model")
        return out


def expected_actions(model: Model, catalogue: Catalogue, role: str) -> tuple[set[str] | None, list[str]]:
    """The action strings a role should hold, or None with the keys that are not confirmed."""
    keys = model.resolved_permissions(role)
    unconfirmed = [key for key in keys if catalogue.confirmed_actions(key) is None]
    if unconfirmed:
        return None, unconfirmed
    return {action for key in keys for action in catalogue.confirmed_actions(key) or []}, []


def expected_scopes(model: Model, catalogue: Catalogue, role: str) -> tuple[set[str] | None, list[str]]:
    """The appScopeIds a role's assignment should cover, or None with the data sources not confirmed."""
    found: set[str] = set()
    missing: list[str] = []
    for leaf in model.role_leaves(role):
        scope = None if is_placeholder(leaf) else catalogue.confirmed_identifier(leaf) or catalogue.confirmed_app_scope_id(leaf)
        if scope is None:
            missing.append(leaf)
        else:
            found.add(scope)
    return (None, missing) if missing else (found, [])


def _names(items: Iterable[str]) -> str:
    return ", ".join(sorted(items)) or "none"


def compare(
    model: Model,
    catalogue: Catalogue,
    definitions: list[Mapping[str, Any]],
    assignments: list[Mapping[str, Any]],
    selected: set[str] | None = None,
) -> DiffReport:
    report = DiffReport()
    by_name: dict[str, list[Mapping[str, Any]]] = {}
    for definition in definitions:
        if definition.get("isBuiltIn"):
            continue
        by_name.setdefault(str(definition.get("displayName", "")), []).append(definition)
    by_role_id: dict[str, list[Mapping[str, Any]]] = {}
    for assignment in assignments:
        by_role_id.setdefault(str(assignment.get("roleDefinitionId", "")), []).append(assignment)

    for unknown in sorted((selected or set()) - set(model.roles)):
        report.drift.append(f"{unknown}: selected, but not a role in the model")

    for role, body in model.roles.items():
        found = by_name.get(role, [])
        if not found:
            if selected is not None and role in selected:
                report.drift.append(f"{role}: selected, but not in the tenant")
            continue
        if len(found) > 1:
            report.drift.append(f"{role}: {len(found)} roles in the tenant have this name")
            continue
        definition = found[0]

        if (definition.get("description") or None) != (body.description or None):
            report.drift.append(f"{role}: the description differs from the model's")
        try:
            wanted, unconfirmed = expected_actions(model, catalogue, role)
        except InheritanceError as error:
            report.not_compared.append(f"{role}: permissions not compared, its inheritance does not resolve ({error})")
            wanted, unconfirmed = None, []
        actual = set(allowed_actions(definition))
        if wanted is None and unconfirmed:
            report.not_compared.append(f"{role}: permissions not compared, these keys are not confirmed: {_names(unconfirmed)}")
        elif wanted is not None and wanted != actual:
            report.drift.append(
                f"{role}: permissions differ: missing {_names(wanted - actual)}; not in the model {_names(actual - wanted)}"
            )

        held = by_role_id.get(str(definition.get("id", "")), [])
        if not held:
            report.notes.append(f"{role}: no assignment in the tenant (a role with no group has none)")
            continue
        if len(held) > 1:
            report.drift.append(f"{role}: {len(held)} assignments; the model gives each role one group")
        scopes_wanted, scopes_missing = expected_scopes(model, catalogue, role)
        for assignment in held:
            label = str(assignment.get("displayName") or assignment.get("id") or "an assignment")
            principals = assignment.get("principalIds") or []
            scopes = {str(scope) for scope in assignment.get("appScopeIds") or []}
            if len(principals) != 1:
                report.drift.append(f"{role}: {label} is held by {len(principals)} principals, not the role's one group")
            if not str(assignment.get("displayName") or "").startswith(f"{role} to "):
                report.drift.append(f"{role}: {label} is not named {role} to <group>")
            if EVERY_DATA_SOURCE in scopes:
                report.drift.append(f"{role}: {label} covers every data source, now and in future")
            if scopes_wanted is None:
                report.not_compared.append(f"{role}: data sources of {label} not compared, not confirmed: {_names(scopes_missing)}")
            elif scopes - {EVERY_DATA_SOURCE} != scopes_wanted:
                report.drift.append(
                    f"{role}: {label} data sources differ: missing {_names(scopes_wanted - scopes)}; "
                    f"not in the model {_names(scopes - scopes_wanted - {EVERY_DATA_SOURCE})}"
                )

    for name in sorted(by_name):
        if name in model.roles:
            continue
        if name.startswith(MODEL_PREFIX):
            report.drift.append(f"{name}: in the tenant, not in the model")
        elif name.startswith("urbac-discover "):
            report.notes.append(f"{name}: a discovery role still in the tenant; delete it once the catalogue is written")
        else:
            report.notes.append(f"{name}: outside the model, not compared")
    return report
