"""The role model as tables to review: what each role holds and is used for, then roles as rows and
permissions as columns.

The Markdown is committed beside the model (docs/role-matrix.md), so a pull request that changes the
model shows the change as a table too, and a test keeps the two the same. The first of its tables,
each role with its permissions and what it is used for, is also written into the README between two
marker lines, and a test keeps that the same as well. The workbook is the same tables for people who
review in a spreadsheet; it is written only when asked for, and never committed.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from .model import InheritanceError, Model

OWN = "x"
INHERITED = "i"

# The README holds the role table between these two lines, and nothing else may go between them.
README_START = "<!-- role-table:start (written by `just matrix` from role-model.yaml; do not edit by hand) -->"
README_END = "<!-- role-table:end -->"


@dataclasses.dataclass(frozen=True)
class Row:
    role: str
    tier: str
    inherits: str
    data_sources: str
    covers: str
    description: str
    used_for: str
    time_bound_days: str
    marks: dict[str, str]


def rows(model: Model) -> list[Row]:
    """One row per role, in the model's order. A role whose inheritance cannot be resolved shows
    only its own permissions; the lint reports why."""
    out = []
    for name, role in model.roles.items():
        try:
            marks = {key: (OWN if how == "own" else INHERITED) for key, how in model.own_or_inherited(name).items()}
        except InheritanceError:
            marks = dict.fromkeys(role.permissions, OWN)
        out.append(
            Row(
                role=name,
                tier=str(role.access_tier or ""),
                inherits=role.inherits or "",
                data_sources=", ".join(role.data_sources),
                covers=", ".join(model.role_leaves(name)),
                description=str(role.description or ""),
                used_for=str(role.used_for or ""),
                time_bound_days=str(role.raw.get("time_bound_days", "")),
                marks=marks,
            )
        )
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _keys(keys: list[str]) -> str:
    return ", ".join(f"`{key}`" for key in keys)


def role_table(model: Model) -> list[str]:
    """Each role, the permissions it holds and what it is used for, as the lines of a Markdown table.

    A role's own permissions come first, as the model lists them, then the ones it inherits, named
    with the role they come through. Both are worked out from the model, so the table cannot say
    anything the model does not."""
    lines = ["| Role | Permissions | Used for |", "| --- | --- | --- |"]
    for row in rows(model):
        role = model.roles[row.role]
        own = [key for key in dict.fromkeys(role.permissions) if row.marks.get(key) == OWN]
        inherited = [key for key, mark in row.marks.items() if mark == INHERITED]
        permissions = _keys(own)
        if inherited:
            permissions += f"<br>Inherited from `{row.inherits}`: {_keys(inherited)}"
        lines.append(f"| `{row.role}` | {_cell(permissions)} | {_cell(row.used_for)} |")
    return lines


def readme_block(model: Model) -> str:
    """The role table as the README holds it: the two marker lines, and the table between them."""
    return "\n".join([README_START, *role_table(model), README_END])


def with_role_table(readme: str, model: Model) -> str | None:
    """The README's text with its role table brought up to date, or None when it has no place for one."""
    start, end = readme.find(README_START), readme.find(README_END)
    if start < 0 or end < start:
        return None
    return readme[:start] + readme_block(model) + readme[end + len(README_END) :]


def write_readme(model: Model, path: Path) -> bool:
    """Bring the README's role table up to date. False when there is no README, or no place in it."""
    if not path.is_file():
        return False
    updated = with_role_table(path.read_text(encoding="utf-8"), model)
    if updated is None:
        return False
    path.write_text(updated, encoding="utf-8", newline="\n")
    return True


def to_markdown(model: Model) -> str:
    keys = model.permission_keys
    table = rows(model)
    lines = [
        "# Role matrix",
        "",
        "Generated from `role-model.yaml` by `just matrix`. Do not edit it manually. A change to the model",
        "updates these tables in the same pull request, so reviewers see the change as a table. The README",
        "describes the access tiers.",
        "",
        "## Roles, permissions and purpose",
        "",
        "Each role's own permissions, as listed in the model, followed by the permissions it inherits. The",
        "README has the same table.",
        "",
        *role_table(model),
        "",
        "## Roles",
        "",
        "| Role | Tier | Inherits | Data sources | Covers | Description |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in table:
        tier = row.tier + (f" ({row.time_bound_days} days)" if row.time_bound_days else "")
        cells = [f"`{row.role}`", tier, row.inherits, row.data_sources, row.covers, row.description]
        lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    lines += [
        "",
        "## Permissions",
        "",
        "`x` marks a permission assigned to the role directly, and `i` one it inherits.",
        "",
        "| Role | Tier | " + " | ".join(f"`{key}`" for key in keys) + " |",
        "| --- | --- | " + " | ".join(":---:" for _ in keys) + " |",
    ]
    for row in table:
        lines.append(f"| `{row.role}` | {row.tier} | " + " | ".join(row.marks.get(key, "") for key in keys) + " |")
    lines += [
        "",
        "## Data source sets",
        "",
        "| Set | Names | Resolves to |",
        "| --- | --- | --- |",
    ]
    for name, members in model.data_source_sets.items():
        leaves = model.expand([name])[0]
        lines.append(f"| `{name}` | {_cell(', '.join(members))} | {_cell(', '.join(leaves))} |")
    return "\n".join(lines) + "\n"


def write_markdown(model: Model, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_markdown(model), encoding="utf-8", newline="\n")


def write_xlsx(model: Model, path: Path) -> None:
    """The same tables as a workbook: Matrix, Roles and Data source sets."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    keys = model.permission_keys
    table = rows(model)
    book = Workbook()
    bold = Font(bold=True)

    matrix = book.active
    matrix.title = "Matrix"
    matrix.append(["Role", "Tier", *keys])
    for row in table:
        matrix.append([row.role, row.tier, *(row.marks.get(key, "") for key in keys)])
    for cell in matrix[1]:
        cell.font = bold
    for cell in matrix[1][2:]:
        cell.alignment = Alignment(text_rotation=90, horizontal="center")
    for column in matrix.iter_cols(min_col=3, min_row=2):
        for cell in column:
            cell.alignment = Alignment(horizontal="center")
    matrix.column_dimensions["A"].width = 34
    matrix.freeze_panes = "C2"

    roles = book.create_sheet("Roles")
    roles.append(["Role", "Tier", "Time bound (days)", "Inherits", "Data sources", "Covers", "Description", "Used for"])
    for row in table:
        roles.append([row.role, row.tier, row.time_bound_days, row.inherits, row.data_sources, row.covers, row.description, row.used_for])
    for cell in roles[1]:
        cell.font = bold
    for letter, width in zip("ABCDEFGH", (34, 6, 18, 26, 26, 60, 80, 100), strict=True):
        roles.column_dimensions[letter].width = width
    roles.freeze_panes = "B2"

    sets = book.create_sheet("Data source sets")
    sets.append(["Set", "Names", "Resolves to"])
    for name, members in model.data_source_sets.items():
        sets.append([name, ", ".join(members), ", ".join(model.expand([name])[0])])
    for cell in sets[1]:
        cell.font = bold
    for letter, width in zip("ABC", (20, 40, 70), strict=True):
        sets.column_dimensions[letter].width = width

    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
