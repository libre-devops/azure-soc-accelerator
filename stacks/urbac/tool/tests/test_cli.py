"""The command line, end to end, on copies of the stack's files and a stand-in for Microsoft Graph."""

from __future__ import annotations

import datetime
import io
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from urbac_model.cli import main
from urbac_model.model import CATALOGUE_FILE, MATRIX_FILE, MODEL_FILE, README_FILE, Catalogue

from .conftest import STACK, FakeTransport


@pytest.fixture
def stack(tmp_path: Path) -> Path:
    """A copy of the stack's model, catalogue and matrix, which a test may change."""
    (tmp_path / "docs").mkdir()
    for name in (MODEL_FILE, CATALOGUE_FILE, MATRIX_FILE):
        shutil.copy2(STACK / name, tmp_path / name)
    return tmp_path


def run(stack: Path, *args: str, **kwargs: Any) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(args), cwd=stack, out=out, err=err, env={"URBAC_GRAPH_TOKEN": "a-token"}, **kwargs)
    return code, out.getvalue(), err.getvalue()


def test_lint_passes_on_the_shipped_files(stack: Path) -> None:
    code, out, _ = run(stack, "lint")
    assert code == 0
    assert "0 failures" in out
    assert "0 of 44 permissions" in out or "of 44 permissions" in out


def test_lint_fails_with_the_rule_number(stack: Path) -> None:
    model = yaml.safe_load((stack / MODEL_FILE).read_text(encoding="utf-8"))
    model["roles"]["XDR-SOC-Lead"]["permissions"] = [*model["roles"]["XDR-SOC-Lead"]["permissions"], "execute_hard_actions:manage"]
    (stack / MODEL_FILE).write_text(yaml.safe_dump(model), encoding="utf-8")
    code, out, _ = run(stack, "lint")
    assert code == 1
    assert "FAIL rule 6: XDR-SOC-Lead" in out


def test_a_file_that_is_not_yaml_cannot_be_checked(stack: Path) -> None:
    (stack / MODEL_FILE).write_text("roles: [unclosed", encoding="utf-8")
    code, _, err = run(stack, "lint")
    assert code == 2
    assert "not valid YAML" in err


def test_the_stack_folder_is_found_from_the_tool_folder() -> None:
    out = io.StringIO()
    assert main(["lint"], cwd=STACK / "tool", out=out, err=io.StringIO()) == 0


def test_resolve_prints_flat_roles_as_json(stack: Path) -> None:
    code, out, _ = run(stack, "resolve")
    assert code == 0
    resolved = json.loads(out)
    assert "alerts:manage" in resolved["XDR-SOC-Analyst-T3"]["permissions"]
    assert resolved["XDR-Workload-Admin-Email"]["data_sources"] == ["office365"]
    assert resolved["XDR-SOC-Reader"]["group"] == "SG-XDR-SOC-Reader"


def test_matrix_writes_the_markdown_and_the_workbook_only_when_asked(stack: Path) -> None:
    (stack / MATRIX_FILE).unlink()
    assert run(stack, "matrix")[0] == 0
    assert (stack / MATRIX_FILE).read_text(encoding="utf-8") == (STACK / MATRIX_FILE).read_text(encoding="utf-8")
    assert list(stack.rglob("*.xlsx")) == []
    assert run(stack, "matrix", "--xlsx", str(stack / "matrix.xlsx"))[0] == 0
    assert (stack / "matrix.xlsx").is_file()


def test_matrix_brings_the_readme_role_table_up_to_date(stack: Path) -> None:
    code, out, _ = run(stack, "matrix")
    assert code == 0
    assert "no role table written" in out, "the copy has no README, and that is said, not an error"
    shutil.copy2(STACK / README_FILE, stack / README_FILE)
    model = yaml.safe_load((stack / MODEL_FILE).read_text(encoding="utf-8"))
    model["roles"]["XDR-SOC-Reader"]["used_for"] = "People who only look."
    (stack / MODEL_FILE).write_text(yaml.safe_dump(model, sort_keys=False), encoding="utf-8")
    code, out, _ = run(stack, "matrix")
    assert code == 0
    assert "wrote the role table" in out
    readme = (stack / README_FILE).read_text(encoding="utf-8")
    assert "| People who only look. |" in readme
    shipped = (STACK / README_FILE).read_text(encoding="utf-8")
    assert readme.split("<!-- role-table:start")[0] == shipped.split("<!-- role-table:start")[0]
    assert readme.split("<!-- role-table:end -->")[1] == shipped.split("<!-- role-table:end -->")[1]
    assert "People who only look." in (stack / MATRIX_FILE).read_text(encoding="utf-8")


def graph(definitions: list[dict[str, Any]], assignments: list[dict[str, Any]]) -> FakeTransport:
    from urbac_model.graph import ROLE_ASSIGNMENTS, ROLE_DEFINITIONS

    return FakeTransport({ROLE_DEFINITIONS: (200, {"value": definitions}), ROLE_ASSIGNMENTS: (200, {"value": assignments})})


def test_diff_cannot_compare_what_is_not_confirmed(stack: Path) -> None:
    description = yaml.safe_load((stack / MODEL_FILE).read_text(encoding="utf-8"))["roles"]["XDR-SOC-Reader"]["description"]
    transport = graph([{"id": "1", "displayName": "XDR-SOC-Reader", "description": description, "rolePermissions": []}], [])
    code, out, _ = run(stack, "diff", transport=transport)
    assert code == 2, out
    assert "Not compared:" in out
    assert {url.rsplit("/", 1)[-1] for url, _ in transport.calls} == {"roleDefinitions", "roleAssignments"}


def test_diff_with_nothing_deployed_and_nothing_selected_is_the_same(stack: Path) -> None:
    code, out, _ = run(stack, "diff", transport=graph([], []))
    assert code == 0
    assert "the same as the model" in out


def test_diff_reports_a_selected_role_that_is_missing(stack: Path) -> None:
    code, _, _ = run(stack, "diff", "--roles", '["XDR-Auditor"]', transport=graph([], []))
    assert code == 1


def test_diff_says_when_graph_cannot_be_asked(stack: Path) -> None:
    from urbac_model.graph import ROLE_DEFINITIONS

    transport = FakeTransport({ROLE_DEFINITIONS: (401, {"error": {"code": "InvalidAuthenticationToken", "message": "expired"}})})
    code, _, err = run(stack, "diff", transport=transport)
    assert code == 2
    assert "401" in err


def test_discover_prints_and_writes_nothing_without_write(stack: Path) -> None:
    before = (stack / CATALOGUE_FILE).read_bytes()
    transport = graph(
        [
            {
                "displayName": "urbac-discover alerts:manage",
                "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/alerts/manage"]}],
            }
        ],
        [],
    )
    code, out, _ = run(stack, "discover", transport=transport)
    assert code == 0
    assert "alerts:manage: microsoft.xdr/test/alerts/manage" in out
    assert "nothing written" in out
    assert (stack / CATALOGUE_FILE).read_bytes() == before


def test_discover_write_records_what_it_read_as_confirmed_today(stack: Path) -> None:
    transport = graph(
        [
            {
                "displayName": "urbac-discover alerts:manage",
                "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/alerts/manage"]}],
            }
        ],
        [],
    )
    code, _, _ = run(stack, "discover", "--write", transport=transport, today=datetime.date(2026, 1, 3))
    assert code == 0
    catalogue = Catalogue.load(stack / CATALOGUE_FILE)
    entry = catalogue.permissions["alerts:manage"]
    assert (entry.actions, entry.confirmed, entry.confirmed_on) == (["microsoft.xdr/test/alerts/manage"], True, "2026-01-03")
    assert sum(1 for e in catalogue.permissions.values() if e.confirmed) == 1
    # The written file still passes the lint, and is exactly what the tool writes.
    assert run(stack, "lint")[0] == 0
    assert (stack / CATALOGUE_FILE).read_text(encoding="utf-8") == catalogue.dump()
