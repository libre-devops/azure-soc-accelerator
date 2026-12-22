"""The role model and the permission catalogue: reading them, and working out what each role holds.

The model (role-model.yaml) says which roles there are, which permission keys each one holds, which
role it inherits from and which data sources it covers. The catalogue (permission-catalogue.yaml)
says which Microsoft Graph strings stand behind each key and data source, and whether that has been
confirmed in a tenant. Neither is trusted to be well formed: the checks in rules.py report what is
wrong, so nothing here raises on a model that is merely wrong, only on one that cannot be read.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

MODEL_FILE = "role-model.yaml"
CATALOGUE_FILE = "permission-catalogue.yaml"
MATRIX_FILE = "docs/role-matrix.md"
README_FILE = "README.md"

# How far inheritance and data source sets may nest. Terraform cannot recurse, so the stack resolves
# to this depth and refuses anything deeper; the tool holds the model to the same limit.
MAX_DEPTH = 4

# A data source set whose name starts with this holds Microsoft Sentinel workspaces, by name.
SENTINEL_SET_PREFIX = "sentinel_"

# A value in angle brackets is a placeholder: something still to be found out in a tenant.
PLACEHOLDER = re.compile(r"^<.*>$")

TIERS = ("A", "B", "C", "D", "E")


class ModelError(Exception):
    """A file that cannot be read as a model or a catalogue at all."""


def load_yaml(path: Path) -> dict[str, Any]:
    """A YAML file that must hold a mapping at its top."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ModelError(f"{path}: {error.strerror or error}") from error
    except yaml.YAMLError as error:
        raise ModelError(f"{path} is not valid YAML: {error}") from error
    if not isinstance(data, dict):
        raise ModelError(f"{path} must hold a mapping at the top, with version and the sections under it")
    return data


def is_placeholder(value: str) -> bool:
    return bool(PLACEHOLDER.match(value))


def _strings(value: Any) -> list[str]:
    """A YAML list of strings, or a single string, as a list. Anything else becomes its text."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


class InheritanceError(Exception):
    """A role whose inheritance cannot be resolved: a missing parent, a cycle, or too deep a chain."""


@dataclasses.dataclass(frozen=True)
class Role:
    name: str
    description: Any
    # Who holds the role and why, for the people reading the model. The tenant never sees it.
    used_for: Any
    data_sources: list[str]
    access_tier: Any
    inherits: str | None
    permissions: list[str]
    raw: dict[str, Any]


@dataclasses.dataclass
class Model:
    """The role model, as role-model.yaml holds it."""

    version: Any
    # Every permission key, in the order the catalogue section lists them, with the section it is in.
    permission_sections: dict[str, str]
    # Duplicate keys in permission_catalogue, which a dict would otherwise hide.
    duplicate_permission_keys: list[str]
    data_source_sets: dict[str, list[str]]
    roles: dict[str, Role]
    raw: dict[str, Any]

    @classmethod
    def load(cls, path: Path) -> Model:
        return cls.from_dict(load_yaml(path))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Model:
        sections: dict[str, str] = {}
        duplicates: list[str] = []

        def walk(node: Any, path: str) -> None:
            if isinstance(node, dict):
                for name, child in node.items():
                    walk(child, f"{path}/{name}" if path else str(name))
            else:
                for key in _strings(node):
                    if key in sections:
                        duplicates.append(key)
                    else:
                        sections[key] = path

        walk(data.get("permission_catalogue") or {}, "")

        sets = {str(name): _strings(members) for name, members in (data.get("data_source_sets") or {}).items()}

        roles: dict[str, Role] = {}
        for name, body in (data.get("roles") or {}).items():
            body = body if isinstance(body, dict) else {}
            inherits = body.get("inherits")
            roles[str(name)] = Role(
                name=str(name),
                description=body.get("description"),
                used_for=body.get("used_for"),
                data_sources=_strings(body.get("data_sources")),
                access_tier=body.get("access_tier"),
                inherits=None if inherits is None else str(inherits),
                permissions=_strings(body.get("permissions")),
                raw=body,
            )
        return cls(
            version=data.get("version"),
            permission_sections=sections,
            duplicate_permission_keys=duplicates,
            data_source_sets=sets,
            roles=roles,
            raw=data,
        )

    @property
    def permission_keys(self) -> list[str]:
        return list(self.permission_sections)

    def is_sentinel_set(self, name: str) -> bool:
        return name.startswith(SENTINEL_SET_PREFIX) and name in self.data_source_sets

    def sentinel_entries(self) -> list[str]:
        """Every member of a Sentinel set, as written."""
        seen: dict[str, None] = {}
        for name, members in self.data_source_sets.items():
            if self.is_sentinel_set(name):
                for member in members:
                    seen.setdefault(member, None)
        return list(seen)

    def ancestors(self, name: str) -> list[str]:
        """The roles a role inherits from, nearest first. Raises InheritanceError when it cannot."""
        chain: list[str] = []
        current = self.roles[name].inherits
        while current is not None:
            if current == name or current in chain:
                raise InheritanceError(f"inherits in a cycle: {' -> '.join([name, *chain, current])}")
            if current not in self.roles:
                raise InheritanceError(f"inherits {current}, which is not a role in the model")
            chain.append(current)
            if len(chain) > MAX_DEPTH:
                raise InheritanceError(
                    f"inherits through more than {MAX_DEPTH} roles ({' -> '.join([name, *chain])}), deeper than the stack resolves"
                )
            current = self.roles[current].inherits
        return chain

    def inherited_permissions(self, name: str) -> list[str]:
        """Every permission a role holds, inherited first (furthest ancestor first), duplicates kept."""
        found: list[str] = []
        for ancestor in reversed(self.ancestors(name)):
            found.extend(self.roles[ancestor].permissions)
        found.extend(self.roles[name].permissions)
        return found

    def resolved_permissions(self, name: str) -> list[str]:
        """Every permission a role holds after inheritance, each once, in the order first met."""
        return list(dict.fromkeys(self.inherited_permissions(name)))

    def own_or_inherited(self, name: str) -> dict[str, str]:
        """Each permission a role holds, marked own or inherited (own wins when it is both)."""
        marks = dict.fromkeys(self.inherited_permissions(name), "inherited")
        for key in self.roles[name].permissions:
            marks[key] = "own"
        return marks

    def expand(self, references: Iterable[str]) -> tuple[list[str], list[str]]:
        """Data source references as leaves. Returns the leaves, and any sets nested too deep to expand."""
        leaves: dict[str, None] = {}
        too_deep: dict[str, None] = {}

        def visit(reference: str, path: tuple[str, ...]) -> None:
            if reference not in self.data_source_sets:
                leaves.setdefault(reference, None)
                return
            if reference in path or len(path) >= MAX_DEPTH:
                too_deep.setdefault(reference, None)
                return
            for member in self.data_source_sets[reference]:
                visit(member, (*path, reference))

        for reference in references:
            visit(reference, ())
        return list(leaves), list(too_deep)

    def role_leaves(self, name: str) -> list[str]:
        return self.expand(self.roles[name].data_sources)[0]


@dataclasses.dataclass
class PermissionEntry:
    actions: list[str]
    hint: str | None = None
    confirmed: bool = False
    confirmed_on: str | None = None


@dataclasses.dataclass
class DataSourceEntry:
    identifier: str | None = None
    hint: str | None = None
    confirmed: bool = False
    confirmed_on: str | None = None


@dataclasses.dataclass
class WorkspaceEntry:
    app_scope_id: str | None = None
    confirmed: bool = False
    confirmed_on: str | None = None


def _optional_text(value: Any) -> str | None:
    return None if value is None else str(value)


CATALOGUE_HEADER = """\
# The Microsoft Graph strings behind each permission key in role-model.yaml, and the identifiers
# behind each data source and Microsoft Sentinel workspace. Nothing is confirmed until it has been
# read from a tenant (README.md, The first run in a tenant), and the stack refuses to deploy a role
# that uses anything unconfirmed. A hint is a string seen in Microsoft's own examples, under the name
# Microsoft Graph stores it by: a place to start looking, never deployed. `just discover --write`
# rewrites this file, so keep notes in the README rather than in comments here.
"""


@dataclasses.dataclass
class Catalogue:
    """The permission catalogue, as permission-catalogue.yaml holds it."""

    version: Any
    permissions: dict[str, PermissionEntry]
    data_sources: dict[str, DataSourceEntry]
    sentinel_workspaces: dict[str, WorkspaceEntry]
    unplaced_hints: list[str]
    # Entries that are not mappings, or have fields the catalogue does not know: (section, name, why).
    malformed: list[tuple[str, str, str]]

    @classmethod
    def load(cls, path: Path) -> Catalogue:
        return cls.from_dict(load_yaml(path))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Catalogue:
        malformed: list[tuple[str, str, str]] = []

        def entries(section: str, fields: set[str]) -> dict[str, dict[str, Any]]:
            out: dict[str, dict[str, Any]] = {}
            for name, body in (data.get(section) or {}).items():
                if not isinstance(body, dict):
                    malformed.append((section, str(name), "is not a mapping"))
                    continue
                unknown = sorted(set(body) - fields)
                if unknown:
                    malformed.append((section, str(name), f"has fields the catalogue does not use: {', '.join(unknown)}"))
                out[str(name)] = body
            return out

        permissions = {
            name: PermissionEntry(
                actions=_strings(body.get("actions")),
                hint=_optional_text(body.get("hint")),
                confirmed=body.get("confirmed") is True,
                confirmed_on=_optional_text(body.get("confirmed_on")),
            )
            for name, body in entries("permissions", {"actions", "hint", "confirmed", "confirmed_on"}).items()
        }
        data_sources = {
            name: DataSourceEntry(
                identifier=_optional_text(body.get("identifier")),
                hint=_optional_text(body.get("hint")),
                confirmed=body.get("confirmed") is True,
                confirmed_on=_optional_text(body.get("confirmed_on")),
            )
            for name, body in entries("data_sources", {"identifier", "hint", "confirmed", "confirmed_on"}).items()
        }
        workspaces = {
            name: WorkspaceEntry(
                app_scope_id=_optional_text(body.get("app_scope_id")),
                confirmed=body.get("confirmed") is True,
                confirmed_on=_optional_text(body.get("confirmed_on")),
            )
            for name, body in entries("sentinel_workspaces", {"app_scope_id", "confirmed", "confirmed_on"}).items()
        }
        return cls(
            version=data.get("version"),
            permissions=permissions,
            data_sources=data_sources,
            sentinel_workspaces=workspaces,
            unplaced_hints=_strings(data.get("unplaced_hints")),
            malformed=malformed,
        )

    def confirmed_actions(self, key: str) -> list[str] | None:
        """The action strings behind a key, or None when they are not confirmed."""
        entry = self.permissions.get(key)
        if entry is None or not entry.confirmed or not entry.actions:
            return None
        return entry.actions

    def confirmed_identifier(self, workload: str) -> str | None:
        entry = self.data_sources.get(workload)
        return entry.identifier if entry is not None and entry.confirmed and entry.identifier else None

    def confirmed_app_scope_id(self, workspace: str) -> str | None:
        entry = self.sentinel_workspaces.get(workspace)
        return entry.app_scope_id if entry is not None and entry.confirmed and entry.app_scope_id else None

    def dump(self) -> str:
        """The catalogue as permission-catalogue.yaml holds it. Loading this gives the same catalogue."""
        lines = [CATALOGUE_HEADER, f"version: {_scalar(self.version)}", "", "permissions:"]
        for key, entry in self.permissions.items():
            lines.append(f"  {_key(key)}:")
            if entry.actions:
                lines.append("    actions:")
                lines.extend(f"      - {_scalar(action)}" for action in entry.actions)
            else:
                lines.append("    actions: []")
            if entry.hint is not None:
                lines.append(f"    hint: {_scalar(entry.hint)}")
            lines.append(f"    confirmed: {_scalar(entry.confirmed)}")
            lines.append(f"    confirmed_on: {_scalar(entry.confirmed_on)}")
        lines.extend(["", "data_sources:"])
        for name, entry in self.data_sources.items():
            fields = [f"identifier: {_scalar(entry.identifier)}"]
            if entry.hint is not None:
                fields.append(f"hint: {_scalar(entry.hint)}")
            fields += [f"confirmed: {_scalar(entry.confirmed)}", f"confirmed_on: {_scalar(entry.confirmed_on)}"]
            lines.append(f"  {_key(name)}: {{ {', '.join(fields)} }}")
        lines.extend(["", "sentinel_workspaces:"])
        for name, entry in self.sentinel_workspaces.items():
            fields = [
                f"app_scope_id: {_scalar(entry.app_scope_id)}",
                f"confirmed: {_scalar(entry.confirmed)}",
                f"confirmed_on: {_scalar(entry.confirmed_on)}",
            ]
            lines.append(f"  {_key(name)}: {{ {', '.join(fields)} }}")
        lines.extend(["", "# Strings seen in Microsoft's examples that no key is matched to yet.", "unplaced_hints:"])
        if self.unplaced_hints:
            lines.extend(f"  - {_scalar(hint)}" for hint in self.unplaced_hints)
        else:
            lines[-1] = "unplaced_hints: []"
        return "\n".join(lines) + "\n"


_PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def _key(name: str) -> str:
    """A mapping key: plain when YAML reads it back as the same text, quoted otherwise."""
    return name if _PLAIN_KEY.match(name) and name not in {"true", "false", "null", "yes", "no", "on", "off"} else json.dumps(name)


def _scalar(value: Any) -> str:
    """A value: null, true, false, a number, or a double-quoted string (which YAML reads as JSON does)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value))


def find_stack_dir(start: Path) -> Path:
    """The stack folder: the nearest folder at or above start that holds the model, else stacks/urbac below start."""
    for folder in (start, *start.parents):
        if (folder / MODEL_FILE).is_file() and (folder / CATALOGUE_FILE).is_file():
            return folder
    return start / "stacks" / "urbac"
