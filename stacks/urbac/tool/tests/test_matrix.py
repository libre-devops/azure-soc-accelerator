"""The review table: the committed Markdown is what the model gives now, and the workbook holds the same."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from urbac_model.matrix import (
    INHERITED,
    OWN,
    README_END,
    README_START,
    readme_block,
    role_table,
    rows,
    to_markdown,
    with_role_table,
    write_readme,
    write_xlsx,
)
from urbac_model.model import MATRIX_FILE, README_FILE, Model

from .conftest import STACK


def test_the_committed_matrix_is_what_the_model_gives_now(model: Model) -> None:
    committed = (STACK / MATRIX_FILE).read_text(encoding="utf-8")
    assert committed == to_markdown(model), "docs/role-matrix.md is out of date: run `just matrix` in stacks/urbac and commit it"


def test_the_readme_role_table_is_what_the_model_gives_now(model: Model) -> None:
    readme = (STACK / README_FILE).read_text(encoding="utf-8")
    assert readme.count(README_START) == 1, "README.md has lost the line that starts its role table"
    assert readme.count(README_END) == 1, "README.md has lost the line that ends its role table"
    assert readme_block(model) in readme, "the role table in README.md is out of date: run `just matrix` in stacks/urbac and commit it"
    assert with_role_table(readme, model) == readme


def test_the_role_table_has_a_row_for_each_role_with_what_it_is_used_for(model: Model) -> None:
    table = role_table(model)
    assert table[0] == "| Role | Permissions | Used for |"
    body = table[2:]
    assert [line.split("`")[1] for line in body] == list(model.roles)
    for line, role in zip(body, model.roles.values(), strict=True):
        assert line.endswith(f"| {role.used_for} |"), role.name
    assert "\n".join(table) in to_markdown(model)


def test_the_role_table_lists_a_roles_own_permissions_then_the_ones_it_inherits(model: Model) -> None:
    table = {line.split("`")[1]: line.split(" | ")[1] for line in role_table(model)[2:]}
    assert table["XDR-SOC-Reader"] == "`security_data_basics:read`, `automation_rules:read`, `playbooks:read`"
    own, inherited = table["XDR-SOC-Analyst-T3"].split("<br>")
    assert own == "`advanced_live_response:manage`, `approve_soft_actions:manage`, `analytics_jobs_schedule:read`"
    assert inherited.startswith("Inherited from `XDR-SOC-Analyst-T2`: ")
    # Through T2 it holds T1's as well, and every permission it holds is in the cell once.
    assert "`alerts:manage`" in inherited
    assert "`basic_live_response:manage`" in inherited
    held = table["XDR-SOC-Analyst-T3"].replace("Inherited from `XDR-SOC-Analyst-T2`: ", "").replace("<br>", ", ")
    assert held.split(", ") == [
        f"`{key}`"
        for key in [
            *model.roles["XDR-SOC-Analyst-T3"].permissions,
            *[key for key in model.resolved_permissions("XDR-SOC-Analyst-T3") if key not in model.roles["XDR-SOC-Analyst-T3"].permissions],
        ]
    ]


def test_a_change_to_the_model_changes_the_table(model_data: dict, model: Model) -> None:
    model_data["roles"]["XDR-SOC-Reader"]["permissions"].append("integrations:read")
    model_data["roles"]["XDR-SOC-Reader"]["used_for"] = "Someone else."
    changed = Model.from_dict(model_data)
    row = next(line for line in role_table(changed) if line.startswith("| `XDR-SOC-Reader`"))
    assert row.endswith("`playbooks:read`, `integrations:read` | Someone else. |")
    assert role_table(changed) != role_table(model)


def test_the_readme_keeps_everything_outside_its_role_table(model: Model, tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(f"# Before\n\n{README_START}\nan old table\n{README_END}\n\nAfter.\n", encoding="utf-8")
    assert write_readme(model, readme) is True
    text = readme.read_text(encoding="utf-8")
    assert text.startswith("# Before\n\n" + README_START + "\n| Role | Permissions | Used for |")
    assert text.endswith(README_END + "\n\nAfter.\n")
    assert "an old table" not in text
    assert write_readme(model, readme) is True
    assert readme.read_text(encoding="utf-8") == text


def test_a_readme_with_no_place_for_the_table_is_left_alone(model: Model, tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# No table here\n", encoding="utf-8")
    assert write_readme(model, readme) is False
    assert readme.read_text(encoding="utf-8") == "# No table here\n"
    assert write_readme(model, tmp_path / "missing.md") is False


def test_roles_are_rows_and_permissions_are_columns(model: Model) -> None:
    text = to_markdown(model)
    permissions = text.split("## Permissions", 1)[1].split("## Data source sets", 1)[0]
    header = next(line for line in permissions.splitlines() if line.startswith("| Role"))
    assert header.count("|") == len(model.permission_keys) + 3
    body = [line for line in permissions.splitlines() if line.startswith("| `XDR-")]
    assert [line.split("`")[1] for line in body] == list(model.roles)


def test_inherited_permissions_are_marked_apart_from_a_roles_own(model: Model) -> None:
    row = next(row for row in rows(model) if row.role == "XDR-SOC-Analyst-T3")
    assert row.marks["advanced_live_response:manage"] == OWN
    assert row.marks["basic_live_response:manage"] == INHERITED
    assert row.marks["alerts:manage"] == INHERITED
    assert "email_content:read" not in row.marks


def test_the_workbook_holds_the_same_table(model: Model, tmp_path: Path) -> None:
    path = tmp_path / "role-matrix.xlsx"
    write_xlsx(model, path)
    book = load_workbook(path)
    assert book.sheetnames == ["Matrix", "Roles", "Data source sets"]
    matrix = book["Matrix"]
    header = [cell.value for cell in matrix[1]]
    assert header == ["Role", "Tier", *model.permission_keys]
    assert [row[0].value for row in matrix.iter_rows(min_row=2)] == list(model.roles)
    reader = next(row for row in matrix.iter_rows(min_row=2, values_only=True) if row[0] == "XDR-SOC-Reader")
    held = {key for key, mark in zip(header[2:], reader[2:], strict=True) if mark}
    assert held == {"security_data_basics:read", "automation_rules:read", "playbooks:read"}
