"""urbac-model: check the role model, show it as a table, and compare it with a tenant.

    urbac-model lint                 the model's rules; exit 1 when one fails
    urbac-model resolve              every role with inheritance and data source sets worked out, as JSON
    urbac-model matrix [--xlsx F]    the review tables, to docs/role-matrix.md and the README's role table
                                     (and a workbook when asked)
    urbac-model diff [--roles R]     the tenant against the model: exit 0 same, 1 drift, 2 not compared
    urbac-model discover [--write]   proposals for the catalogue from the tenant's urbac-discover roles

diff and discover read Microsoft Graph and change nothing in the tenant. Everything else reads only
the two files in the stack folder.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TextIO

from . import diff as diff_module
from . import discover as discover_module
from .graph import GraphClient, GraphError, Transport, get_token
from .matrix import write_markdown, write_readme, write_xlsx
from .model import CATALOGUE_FILE, MATRIX_FILE, MODEL_FILE, README_FILE, Catalogue, InheritanceError, Model, ModelError, find_stack_dir
from .rules import lint


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="urbac-model",
        description="Check the Defender XDR unified RBAC role model, show it as a table, and compare it with a tenant.",
    )
    parser.add_argument(
        "--stack-dir",
        type=Path,
        help="the stack folder (default: the nearest folder at or above this one that holds role-model.yaml)",
    )
    parser.add_argument("--model", type=Path, help=f"the role model (default: <stack>/{MODEL_FILE})")
    parser.add_argument("--catalogue", type=Path, help=f"the permission catalogue (default: <stack>/{CATALOGUE_FILE})")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    commands.add_parser("lint", help="check the model and the catalogue against the rules; exit 1 when one fails")
    commands.add_parser("resolve", help="print every role with inheritance and data source sets worked out, as JSON")

    matrix = commands.add_parser(
        "matrix", help="write the review tables: each role's permissions and what it is used for, then roles against permissions"
    )
    matrix.add_argument("--markdown", type=Path, help=f"where the Markdown goes (default: <stack>/{MATRIX_FILE})")
    matrix.add_argument("--readme", type=Path, help=f"the README whose role table is kept current (default: <stack>/{README_FILE})")
    matrix.add_argument("--xlsx", type=Path, help="also write the table as a workbook here (never committed)")

    diff = commands.add_parser("diff", help="compare the tenant's roles and assignments with the model, reading only")
    diff.add_argument(
        "--roles",
        help="the roles the stack deploys, comma separated or as a JSON list: one missing from the tenant is drift",
    )

    discover = commands.add_parser("discover", help="propose catalogue entries from the tenant's urbac-discover roles, reading only")
    discover.add_argument("--write", action="store_true", help="write the proposals to the catalogue, marked confirmed today")
    return parser


def _roles(text: str | None) -> set[str] | None:
    if text is None:
        return None
    text = text.strip()
    if text.startswith("["):
        return {str(role) for role in json.loads(text)}
    return {role.strip() for role in text.split(",") if role.strip()}


def main(
    argv: list[str] | None = None,
    *,
    cwd: Path | None = None,
    transport: Transport | None = None,
    env: Mapping[str, str] = os.environ,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    today: datetime.date | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    args = build_parser().parse_args(argv)
    stack = args.stack_dir or find_stack_dir(cwd or Path.cwd())
    model_path = args.model or stack / MODEL_FILE
    catalogue_path = args.catalogue or stack / CATALOGUE_FILE

    def say(line: str = "") -> None:
        print(line, file=out)

    try:
        model = Model.load(model_path)
        catalogue = Catalogue.load(catalogue_path)
    except ModelError as error:
        print(f"urbac-model: {error}", file=err)
        return 2

    if args.command == "lint":
        result = lint(model, catalogue)
        for finding in result.failures:
            say(f"FAIL {finding}")
        for finding in result.unresolved:
            say(f"{finding}")
        confirmed = sum(1 for key in model.permission_keys if catalogue.confirmed_actions(key) is not None)
        workloads = sum(1 for name in catalogue.data_sources if catalogue.confirmed_identifier(name))
        workspaces = sum(1 for name in catalogue.sentinel_workspaces if catalogue.confirmed_app_scope_id(name))
        say(
            f"lint: {len(model.roles)} roles, {len(result.failures)} failures, {len(result.unresolved)} unresolved. "
            f"Confirmed in the catalogue: {confirmed} of {len(model.permission_keys)} permissions, "
            f"{workloads} of {len(catalogue.data_sources)} data sources, "
            f"{workspaces} of {len(catalogue.sentinel_workspaces)} Sentinel workspaces."
        )
        return 0 if result.passed else 1

    if args.command == "resolve":
        resolved = {}
        for name, role in model.roles.items():
            try:
                permissions = model.resolved_permissions(name)
            except InheritanceError as error:
                print(f"urbac-model: {name}: {error}", file=err)
                return 1
            leaves, _ = model.expand(role.data_sources)
            resolved[name] = {
                "description": role.description,
                "access_tier": role.access_tier,
                "inherits": role.inherits,
                "time_bound_days": role.raw.get("time_bound_days"),
                "permissions": permissions,
                "data_sources": leaves,
                "group": f"SG-{name}",
            }
        say(json.dumps(resolved, indent=2))
        return 0

    if args.command == "matrix":
        markdown = args.markdown or stack / MATRIX_FILE
        write_markdown(model, markdown)
        say(f"matrix: wrote {markdown}")
        readme = args.readme or stack / README_FILE
        if write_readme(model, readme):
            say(f"matrix: wrote the role table in {readme}")
        else:
            say(f"matrix: no role table written to {readme}: the file, or its two role-table marker lines, is missing")
        if args.xlsx:
            write_xlsx(model, args.xlsx)
            say(f"matrix: wrote {args.xlsx}")
        return 0

    try:
        client = GraphClient(get_token(env=env, run=run, which=which), transport)
        definitions = client.role_definitions()
        assignments = client.role_assignments()
    except GraphError as error:
        print(f"urbac-model: {error}", file=err)
        return 2

    if args.command == "diff":
        try:
            selected = _roles(args.roles)
        except ValueError as error:
            print(f"urbac-model: --roles is not a list of role names: {error}", file=err)
            return 2
        report = diff_module.compare(model, catalogue, definitions, assignments, selected)
        for line in report.lines():
            say(line)
        return report.exit_code

    found = discover_module.discover(model, catalogue, definitions, assignments)
    say(f"Action strings on the tenant's roles ({len(found.actions)}):")
    for action in found.actions:
        say(f"  {action}")
    say(f"appScopeIds on the tenant's assignments ({len(found.app_scope_ids)}):")
    for scope in found.app_scope_ids:
        say(f"  {scope}")
    for warning in found.warnings:
        say(f"warning: {warning}")
    date = (today or datetime.date.today()).isoformat()
    updated, changes = discover_module.apply(catalogue, found, date)
    say(f"Proposed for {catalogue_path.name} ({len(changes)}):")
    for change in changes:
        say(f"  {change}")
    if args.write and changes:
        catalogue_path.write_text(updated.dump(), encoding="utf-8", newline="\n")
        say(f"discover: wrote {catalogue_path}, with these marked confirmed on {date}")
    elif changes:
        say("discover: nothing written; run again with --write to record these")
    else:
        say("discover: no urbac-discover roles or assignments to read")
    return 0


if __name__ == "__main__":
    sys.exit(main())
