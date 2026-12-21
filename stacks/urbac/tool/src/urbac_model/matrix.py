"""The role model as a table to review: roles as rows, permissions as columns.

The Markdown is committed beside the model (docs/role-matrix.md), so a pull request that changes the
model shows the change as a table too, and a test keeps the two the same. The workbook is the same
table for people who review in a spreadsheet; it is written only when asked for, and never committed.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from .model import InheritanceError, Model

OWN = "x"
INHERITED = "i"


@dataclasses.dataclass(frozen=True)
class Row:
    role: str
    tier: str
    inherits: str
    data_sources: str
    covers: str
    description: str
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
                time_bound_days=str(role.raw.get("time_bound_days", "")),
                marks=marks,
            )
        )
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def to_markdown(model: Model) -> str:
    keys = model.permission_keys
    table = rows(model)
    lines = [
        "# Role matrix",
        "",
        "Written from `role-model.yaml` by `just matrix`: do not edit it by hand. A change to the model",
        "changes this table in the same pull request, so it can be reviewed as a table. `x` is a permission",
        "the role is given itself, `i` one it inherits. The access tiers are described in the README.",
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
        "| Role | Tier | " + " | ".join(f"`{key}`" for key in keys) + " |",
        "| --- | --- | " + " | ".join(":---:" for _ in keys) + " |",
    ]
    for row in table:
        lines.append(f"| `{row.role}` | {row.tier} | " + " | ".join(row.marks.get(key, "") for key in keys) + " |")
    lines += [
        "",
        "## Data source sets",
        "",
        "| Set | Names | Comes down to |",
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
    roles.append(["Role", "Tier", "Time bound (days)", "Inherits", "Data sources", "Covers", "Description"])
    for row in table:
        roles.append([row.role, row.tier, row.time_bound_days, row.inherits, row.data_sources, row.covers, row.description])
    for cell in roles[1]:
        cell.font = bold
    for letter, width in zip("ABCDEFG", (34, 6, 18, 26, 26, 60, 80), strict=True):
        roles.column_dimensions[letter].width = width
    roles.freeze_panes = "B2"

    sets = book.create_sheet("Data source sets")
    sets.append(["Set", "Names", "Comes down to"])
    for name, members in model.data_source_sets.items():
        sets.append([name, ", ".join(members), ", ".join(model.expand([name])[0])])
    for cell in sets[1]:
        cell.font = bold
    for letter, width in zip("ABC", (20, 40, 70), strict=True):
        sets.column_dimensions[letter].width = width

    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
