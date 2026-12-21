"""Help with filling in the catalogue from a tenant, reading only.

The procedure (README.md, The first run in a tenant) makes temporary roles and assignments in the
Defender portal, each named `urbac-discover <name>`:

- a custom role with one permission ticked, named for the permission key it stands for, such as
  `urbac-discover alerts:manage`;
- an assignment of any role over one data source, named for the workload or the Sentinel workspace,
  such as `urbac-discover endpoint` or `urbac-discover log-ldo-uks-prd-001`.

This reads them back and proposes the catalogue entry for each. It never creates, changes or
deletes anything in the tenant: deleting the temporary roles afterwards is done in the portal.
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Mapping
from typing import Any

from .graph import allowed_actions
from .model import Catalogue, DataSourceEntry, Model, PermissionEntry, WorkspaceEntry

PREFIX = "urbac-discover "


@dataclasses.dataclass
class Discovery:
    # Every action string on any role definition, and every appScopeId on any assignment.
    actions: list[str] = dataclasses.field(default_factory=list)
    app_scope_ids: list[str] = dataclasses.field(default_factory=list)
    # What the discovery roles and assignments say: key or name to what was read.
    permissions: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    data_sources: dict[str, str] = dataclasses.field(default_factory=dict)
    workspaces: dict[str, str] = dataclasses.field(default_factory=dict)
    # Things to look at before trusting a proposal.
    warnings: list[str] = dataclasses.field(default_factory=list)

    @property
    def proposals(self) -> int:
        return len(self.permissions) + len(self.data_sources) + len(self.workspaces)


def _discover_name(display_name: Any) -> str | None:
    """The name after the prefix, or None for anything that is not a discovery role or assignment."""
    text = str(display_name or "")
    if not text.startswith(PREFIX):
        return None
    return text[len(PREFIX) :].strip() or None


def discover(
    model: Model,
    catalogue: Catalogue,
    definitions: list[Mapping[str, Any]],
    assignments: list[Mapping[str, Any]],
) -> Discovery:
    found = Discovery()
    actions: dict[str, None] = {}
    for definition in definitions:
        for action in allowed_actions(definition):
            actions.setdefault(action, None)
    found.actions = sorted(actions)
    found.app_scope_ids = sorted({str(scope) for a in assignments for scope in a.get("appScopeIds") or []})

    for definition in definitions:
        key = _discover_name(definition.get("displayName"))
        if key is None:
            continue
        if key not in model.permission_sections:
            found.warnings.append(f"{PREFIX}{key}: not a permission key in the model, so nothing is proposed for it")
            continue
        strings = allowed_actions(definition)
        if not strings:
            found.warnings.append(f"{PREFIX}{key}: holds no action strings")
            continue
        if key in found.permissions:
            found.warnings.append(f"{PREFIX}{key}: more than one role has this name; the first is used")
            continue
        if len(strings) > 1:
            found.warnings.append(
                f"{PREFIX}{key}: holds {len(strings)} action strings; check the portal did not tick another permission with it"
            )
        found.permissions[key] = strings

    seen: dict[str, str] = {}
    for key, strings in found.permissions.items():
        for action in strings:
            other = seen.setdefault(action, key)
            if other != key:
                found.warnings.append(f"{action} is proposed for both {other} and {key}")

    sentinel = set(model.sentinel_entries()) | set(catalogue.sentinel_workspaces)
    for assignment in assignments:
        name = _discover_name(assignment.get("displayName"))
        if name is None:
            continue
        scopes = [str(scope) for scope in assignment.get("appScopeIds") or []]
        if len(scopes) != 1:
            found.warnings.append(f"{PREFIX}{name}: an assignment over {len(scopes)} data sources; tick exactly one")
            continue
        if scopes[0] == "/":
            found.warnings.append(f"{PREFIX}{name}: covers every data source; tick the one data source instead")
            continue
        if name in catalogue.data_sources:
            found.data_sources[name] = scopes[0]
        elif name in sentinel:
            found.workspaces[name] = scopes[0]
        else:
            found.warnings.append(f"{PREFIX}{name}: neither a workload in the catalogue nor a Sentinel workspace in the model")
    return found


def apply(catalogue: Catalogue, found: Discovery, today: str) -> tuple[Catalogue, list[str]]:
    """The catalogue with what was read marked confirmed today, and a line for each change."""
    updated = copy.deepcopy(catalogue)
    changes: list[str] = []
    for key, strings in found.permissions.items():
        old = updated.permissions.get(key) or PermissionEntry(actions=[])
        updated.permissions[key] = PermissionEntry(actions=list(strings), hint=old.hint, confirmed=True, confirmed_on=today)
        changes.append(f"{key}: {', '.join(strings)}")
    for name, identifier in found.data_sources.items():
        old = updated.data_sources.get(name) or DataSourceEntry()
        updated.data_sources[name] = DataSourceEntry(identifier=identifier, hint=old.hint, confirmed=True, confirmed_on=today)
        changes.append(f"data source {name}: {identifier}")
    for name, scope in found.workspaces.items():
        updated.sentinel_workspaces[name] = WorkspaceEntry(app_scope_id=scope, confirmed=True, confirmed_on=today)
        changes.append(f"Sentinel workspace {name}: {scope}")
    return updated, changes
