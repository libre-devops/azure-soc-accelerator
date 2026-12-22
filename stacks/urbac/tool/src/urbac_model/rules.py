"""The checks the role model must pass before it is deployed.

Rules 1 to 12 are the role model's own rules, one function each. The checks after them hold the model
and the catalogue together: every key in one is in the other, inheritance resolves, and every data
source is something the stack can scope an assignment to. A placeholder (a value in angle brackets)
is reported as unresolved, and does not fail the lint: it is a fact still to be found in a tenant,
and the stack refuses any role that would need it.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable

from .model import (
    MAX_DEPTH,
    TIERS,
    Catalogue,
    InheritanceError,
    Model,
    is_placeholder,
)

ROLE_NAME = re.compile(r"^XDR-[A-Za-z0-9]+(-[A-Za-z0-9]+)*$")
GROUP_PREFIX = "SG-"
# Microsoft Entra ID takes a group display name of up to 256 characters.
GROUP_NAME_LIMIT = 256

EMAIL_INVESTIGATOR = "XDR-Email-Content-Investigator"
EMAIL_CONTENT_KEYS = ("email_content:read", "email_content_quarantine:read")
PLATFORM_DATA_ROLES = ("XDR-Platform-Engineer", "XDR-Platform-Admin")
WORKLOAD_ADMIN_PREFIX = "XDR-Workload-Admin-"

# Role fields that would ask for every data source, now and in future. The model has no such field,
# and rule 4 fails a role that adds one.
EVERY_DATA_SOURCE_FIELDS = ("all_data_sources", "include_future_data_sources", "include_future")
ROLE_FIELDS = {"description", "used_for", "data_sources", "access_tier", "inherits", "permissions", "time_bound_days"}

# A Log Analytics workspace name: 4 to 63 letters, digits and hyphens, starting and ending with a
# letter or digit.
WORKSPACE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,61}[A-Za-z0-9]$")
GUID = re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
# The form the stack's module takes an action string in.
ACTION = re.compile(r"^microsoft\.xdr(/[a-z0-9*._-]+)+$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclasses.dataclass(frozen=True)
class Finding:
    """One thing wrong with the model or the catalogue, or one thing still unresolved."""

    check: str
    role: str | None
    keys: tuple[str, ...]
    message: str

    def __str__(self) -> str:
        where = f"{self.role}: " if self.role else ""
        keys = f" [{', '.join(self.keys)}]" if self.keys else ""
        return f"{self.check}: {where}{self.message}{keys}"


Check = Callable[[Model, Catalogue], list[Finding]]


def _resolved(model: Model, name: str) -> list[str] | None:
    """A role's permissions after inheritance, or None when inheritance cannot be resolved (the
    inheritance check reports that)."""
    try:
        return model.resolved_permissions(name)
    except InheritanceError:
        return None


def _sentinel_leaves(model: Model, catalogue: Catalogue, name: str) -> list[str]:
    """The data sources of a role that are Microsoft Sentinel workspaces."""
    sentinel = set(model.sentinel_entries()) | set(catalogue.sentinel_workspaces)
    return [leaf for leaf in model.role_leaves(name) if leaf in sentinel and not is_placeholder(leaf)]


def rule_1_permission_keys_exist(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 1: every permission key in every role exists in permission_catalogue."""
    found = []
    for name, role in model.roles.items():
        missing = [key for key in role.permissions if key not in model.permission_sections]
        if missing:
            found.append(Finding("rule 1", name, tuple(missing), "holds permissions that permission_catalogue does not list"))
    return found


def rule_2_names_and_groups(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 2: role names match ^XDR-[A-Za-z0-9]+(-[A-Za-z0-9]+)*$, and each role has exactly one
    group, named SG- plus the role name.

    The group is not written in the model: it is derived from the role's name, so every role has one
    by construction. What can still go wrong is the name itself, a group name Microsoft Entra ID would
    refuse for its length, and two roles whose groups would be told apart only by letter case, which
    is no way to tell groups apart.
    """
    found = []
    seen: dict[str, str] = {}
    for name in model.roles:
        if not ROLE_NAME.match(name):
            found.append(Finding("rule 2", name, (), "is not a role name of the form XDR-<Function>-<Tier or Level>"))
        group = GROUP_PREFIX + name
        if len(group) > GROUP_NAME_LIMIT:
            found.append(Finding("rule 2", name, (group,), f"derives a group name longer than {GROUP_NAME_LIMIT} characters"))
        other = seen.setdefault(group.lower(), name)
        if other != name:
            found.append(Finding("rule 2", name, (group,), f"derives the same group as {other}, letter case aside"))
    return found


def rule_3_required_fields(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 3: every role has description, data_sources and access_tier, and the tier is one of A to E."""
    found = []
    for name, role in model.roles.items():
        missing = [field for field in ("description", "data_sources", "access_tier") if not role.raw.get(field)]
        if missing:
            found.append(Finding("rule 3", name, tuple(missing), "is missing required fields"))
        if role.access_tier and role.access_tier not in TIERS:
            found.append(Finding("rule 3", name, (str(role.access_tier),), "has an access tier that is not one of A to E"))
        if role.description is not None and not isinstance(role.description, str):
            found.append(Finding("rule 3", name, ("description",), "has a description that is not text"))
    return found


def rule_4_named_data_sources_only(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 4: no assignment uses "Include future data sources automatically" or an All scope for
    Sentinel, and Sentinel workspaces appear by name only.

    What it can see: the model's own words. It fails a role that adds a field asking for every data
    source, a data source set or role that names a wildcard (`*`, `/`, or `All` where no set of that
    name exists), and a Sentinel entry that is not a workspace name (an id, a path, a GUID). The
    stack never sets all_data_sources, so a model that passes cannot ask for one.

    What it cannot see: an assignment made in the portal with the box ticked. That is drift, and
    `urbac-model diff` reports an assignment in the tenant that covers every data source.
    """
    found = []

    def wildcard(entry: str) -> bool:
        return "*" in entry or entry.strip() == "/" or (entry.strip().lower() == "all" and entry not in model.data_source_sets)

    for set_name, members in model.data_source_sets.items():
        bad = [member for member in members if wildcard(member)]
        if bad:
            found.append(
                Finding("rule 4", None, tuple(bad), f"data source set {set_name} names a wildcard rather than data sources by name")
            )
    for name, role in model.roles.items():
        asks = [field for field in EVERY_DATA_SOURCE_FIELDS if field in role.raw]
        if asks:
            found.append(Finding("rule 4", name, tuple(asks), "asks for every data source, now and in future"))
        bad = [entry for entry in role.data_sources if wildcard(entry)]
        if bad:
            found.append(Finding("rule 4", name, tuple(bad), "names a wildcard rather than data sources by name"))
    for entry in model.sentinel_entries():
        if is_placeholder(entry) or wildcard(entry):
            continue
        if not WORKSPACE_NAME.match(entry) or GUID.match(entry):
            found.append(Finding("rule 4", None, (entry,), "is a Sentinel entry that is not a workspace name"))
    return found


def rule_5_access_admin_manages_nothing_else(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 5: no role grants authorization:manage together with any other :manage permission."""
    found = []
    for name in model.roles:
        held = _resolved(model, name)
        if held is None or "authorization:manage" not in held:
            continue
        others = [key for key in held if key.endswith(":manage") and key != "authorization:manage"]
        if others:
            found.append(Finding("rule 5", name, tuple(others), "manages access and also holds other :manage permissions"))
    return found


def rule_6_execute_and_approve_apart(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 6: no role grants execute_hard_actions:manage together with approve_hard_actions:manage."""
    found = []
    for name in model.roles:
        held = _resolved(model, name)
        if held and "execute_hard_actions:manage" in held and "approve_hard_actions:manage" in held:
            found.append(
                Finding(
                    "rule 6",
                    name,
                    ("execute_hard_actions:manage", "approve_hard_actions:manage"),
                    "both executes and approves hard actions",
                )
            )
    return found


def rule_7_email_content_isolated(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 7: email_content:read and email_content_quarantine:read appear only in
    XDR-Email-Content-Investigator, which must be tier E."""
    found = []
    for name, role in model.roles.items():
        held = _resolved(model, name) or []
        content = [key for key in EMAIL_CONTENT_KEYS if key in held]
        if content and name != EMAIL_INVESTIGATOR:
            found.append(Finding("rule 7", name, tuple(content), f"reads email content, which only {EMAIL_INVESTIGATOR} may"))
        if name == EMAIL_INVESTIGATOR and role.access_tier != "E":
            found.append(Finding("rule 7", name, (str(role.access_tier),), "reads email content, so it must be tier E"))
    return found


def rule_8_advanced_live_response_tier(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 8: advanced_live_response:manage appears only in tier D or E roles."""
    found = []
    for name, role in model.roles.items():
        held = _resolved(model, name) or []
        if "advanced_live_response:manage" in held and role.access_tier not in ("D", "E"):
            found.append(
                Finding("rule 8", name, ("advanced_live_response:manage",), f"runs scripts on devices at tier {role.access_tier}, below D")
            )
    return found


def rule_9_data_manage_platform_only(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 9: data:manage appears only in XDR-Platform-Engineer and XDR-Platform-Admin."""
    found = []
    for name in model.roles:
        held = _resolved(model, name) or []
        if "data:manage" in held and name not in PLATFORM_DATA_ROLES:
            found.append(Finding("rule 9", name, ("data:manage",), f"manages data, which only {' and '.join(PLATFORM_DATA_ROLES)} may"))
    return found


def rule_10_workload_admin_one_source(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 10: XDR-Workload-Admin-* roles have exactly one data source, and it is not a Sentinel
    workspace."""
    found = []
    sentinel = set(model.sentinel_entries()) | set(catalogue.sentinel_workspaces)
    for name in model.roles:
        if not name.startswith(WORKLOAD_ADMIN_PREFIX):
            continue
        leaves = model.role_leaves(name)
        if len(leaves) != 1:
            found.append(Finding("rule 10", name, tuple(leaves), f"covers {len(leaves)} data sources, not exactly one"))
        on_sentinel = [leaf for leaf in leaves if leaf in sentinel]
        if on_sentinel:
            found.append(Finding("rule 10", name, tuple(on_sentinel), "covers a Sentinel workspace"))
    return found


def rule_11_sentinel_responder_pair(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 11: a role that covers Sentinel and holds response:manage also holds alerts:manage, and
    the reverse, so it matches Microsoft's mapping of the Sentinel Responder role exactly."""
    found = []
    for name in model.roles:
        held = _resolved(model, name)
        if held is None or not _sentinel_leaves(model, catalogue, name):
            continue
        has_response, has_alerts = "response:manage" in held, "alerts:manage" in held
        if has_response != has_alerts:
            missing = "alerts:manage" if has_response else "response:manage"
            found.append(Finding("rule 11", name, (missing,), "covers Sentinel with one half of the Responder pair and not the other"))
    return found


def rule_12_no_duplicates(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Rule 12: after inheritance is resolved, no role's permission list contains duplicates."""
    found = []
    for name in model.roles:
        try:
            held = model.inherited_permissions(name)
        except InheritanceError:
            continue
        seen: set[str] = set()
        twice: dict[str, None] = {}
        for key in held:
            if key in seen:
                twice.setdefault(key, None)
            seen.add(key)
        if twice:
            found.append(Finding("rule 12", name, tuple(twice), "holds permissions twice once inheritance is resolved"))
    return found


RULES: tuple[Check, ...] = (
    rule_1_permission_keys_exist,
    rule_2_names_and_groups,
    rule_3_required_fields,
    rule_4_named_data_sources_only,
    rule_5_access_admin_manages_nothing_else,
    rule_6_execute_and_approve_apart,
    rule_7_email_content_isolated,
    rule_8_advanced_live_response_tier,
    rule_9_data_manage_platform_only,
    rule_10_workload_admin_one_source,
    rule_11_sentinel_responder_pair,
    rule_12_no_duplicates,
)


def check_structure(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Both files are version 1, a role's fields are ones the model uses, each role says what it is
    used for, and no key is listed twice."""
    found = []
    if model.version != 1:
        found.append(Finding("structure", None, (str(model.version),), "role-model.yaml is not version 1"))
    if catalogue.version != 1:
        found.append(Finding("structure", None, (str(catalogue.version),), "permission-catalogue.yaml is not version 1"))
    if not model.roles:
        found.append(Finding("structure", None, (), "role-model.yaml has no roles"))
    if model.duplicate_permission_keys:
        found.append(Finding("structure", None, tuple(model.duplicate_permission_keys), "permission_catalogue lists keys twice"))
    for name, role in model.roles.items():
        unknown = sorted(set(role.raw) - ROLE_FIELDS - set(EVERY_DATA_SOURCE_FIELDS))
        if unknown:
            found.append(
                Finding("structure", name, tuple(unknown), "has fields the model does not use (a misspelt inherits is lost silently)")
            )
        if not role.used_for:
            found.append(Finding("structure", name, ("used_for",), "does not say what it is used for: who holds the role, and why"))
        elif not isinstance(role.used_for, str):
            found.append(Finding("structure", name, ("used_for",), "has a used_for that is not text"))
        if "time_bound_days" in role.raw and not (isinstance(role.raw["time_bound_days"], int) and role.raw["time_bound_days"] > 0):
            found.append(Finding("structure", name, ("time_bound_days",), "has a time_bound_days that is not a whole number of days"))
    return found


def check_catalogue_matches_model(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Every permission key in the model has a catalogue entry, the catalogue has no key the model
    lacks, and each entry is well formed: a confirmed entry has actions in the form Graph takes and
    the date it was confirmed, and no wildcard (which would take in whatever Microsoft adds later)."""
    found = []
    missing = [key for key in model.permission_keys if key not in catalogue.permissions]
    if missing:
        found.append(Finding("catalogue", None, tuple(missing), "permission-catalogue.yaml has no entry for these model keys"))
    extra = [key for key in catalogue.permissions if key not in model.permission_sections]
    if extra:
        found.append(Finding("catalogue", None, tuple(extra), "permission-catalogue.yaml has entries for keys the model does not list"))
    for section, name, why in catalogue.malformed:
        found.append(Finding("catalogue", None, (name,), f"the {section} entry {why}"))
    for key, entry in catalogue.permissions.items():
        bad = [action for action in entry.actions if not ACTION.match(action) or "*" in action]
        if bad:
            found.append(Finding("catalogue", None, (key, *bad), "has actions that are not single microsoft.xdr action strings"))
        if entry.confirmed and (not entry.actions or not DATE.match(entry.confirmed_on or "")):
            found.append(Finding("catalogue", None, (key,), "is confirmed without actions or without the date it was confirmed"))
    for name, entry in catalogue.data_sources.items():
        if entry.confirmed and (not entry.identifier or not DATE.match(entry.confirmed_on or "")):
            found.append(Finding("catalogue", None, (name,), "is a data source confirmed without an identifier or the date"))
    for name, entry in catalogue.sentinel_workspaces.items():
        if entry.confirmed and (not entry.app_scope_id or not DATE.match(entry.confirmed_on or "")):
            found.append(Finding("catalogue", None, (name,), "is a Sentinel workspace confirmed without an app_scope_id or the date"))
        if entry.app_scope_id == "/":
            found.append(Finding("catalogue", None, (name,), "has the app_scope_id /, which is every data source now and in future"))
    return found


def check_inheritance(model: Model, catalogue: Catalogue) -> list[Finding]:
    """inherits names a role in the model, never leads round in a cycle, and goes no deeper than the
    stack resolves."""
    found = []
    for name in model.roles:
        try:
            model.ancestors(name)
        except InheritanceError as error:
            found.append(Finding("inheritance", name, (), str(error)))
    return found


def check_data_sources(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Every data source a role or set names comes down to a workload the catalogue lists, a Sentinel
    workspace (a member of a sentinel_ set that the catalogue lists), or a placeholder; sets nest no
    deeper than the stack expands them."""
    found = []
    sentinel = set(model.sentinel_entries())
    for name, role in model.roles.items():
        if not role.data_sources:
            continue
        leaves, too_deep = model.expand(role.data_sources)
        if too_deep:
            found.append(Finding("data sources", name, tuple(too_deep), f"names sets nested deeper than {MAX_DEPTH} levels, or in a cycle"))
        unknown = [leaf for leaf in leaves if not is_placeholder(leaf) and leaf not in catalogue.data_sources and leaf not in sentinel]
        if unknown:
            found.append(
                Finding(
                    "data sources",
                    name,
                    tuple(unknown),
                    "names data sources that are neither a catalogue workload nor a Sentinel workspace",
                )
            )
    unlisted = [entry for entry in sentinel if not is_placeholder(entry) and entry not in catalogue.sentinel_workspaces]
    if unlisted:
        found.append(
            Finding(
                "data sources", None, tuple(unlisted), "permission-catalogue.yaml has no sentinel_workspaces entry for these workspaces"
            )
        )
    return found


EXTRA_CHECKS: tuple[Check, ...] = (
    check_structure,
    check_catalogue_matches_model,
    check_inheritance,
    check_data_sources,
)


def unresolved(model: Model, catalogue: Catalogue) -> list[Finding]:
    """Placeholders still to be filled in: reported, never a failure."""
    found = []
    for set_name, members in model.data_source_sets.items():
        holders = [member for member in members if is_placeholder(member)]
        if holders:
            found.append(
                Finding("unresolved", None, tuple(holders), f"data source set {set_name} holds a placeholder still to be found in a tenant")
            )
    for name in model.roles:
        holders = [leaf for leaf in model.role_leaves(name) if is_placeholder(leaf)]
        if holders:
            found.append(Finding("unresolved", name, tuple(holders), "covers a placeholder, so the stack refuses it until it is filled in"))
    return found


@dataclasses.dataclass
class LintResult:
    failures: list[Finding]
    unresolved: list[Finding]

    @property
    def passed(self) -> bool:
        return not self.failures


def lint(model: Model, catalogue: Catalogue) -> LintResult:
    failures: list[Finding] = []
    for check in (*RULES, *EXTRA_CHECKS):
        failures.extend(check(model, catalogue))
    return LintResult(failures, unresolved(model, catalogue))
