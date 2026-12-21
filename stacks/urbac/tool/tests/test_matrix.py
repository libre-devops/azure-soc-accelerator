"""The review table: the committed Markdown is what the model gives now, and the workbook holds the same."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from urbac_model.matrix import INHERITED, OWN, rows, to_markdown, write_xlsx
from urbac_model.model import MATRIX_FILE, Model

from .conftest import STACK


def test_the_committed_matrix_is_what_the_model_gives_now(model: Model) -> None:
    committed = (STACK / MATRIX_FILE).read_text(encoding="utf-8")
    assert committed == to_markdown(model), "docs/role-matrix.md is out of date: run `just matrix` in stacks/urbac and commit it"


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
