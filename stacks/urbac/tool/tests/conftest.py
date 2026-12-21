"""Shared fixtures: the stack's own model and catalogue, read fresh for each test.

Nothing here reaches a network or runs the Azure CLI. The action strings and identifiers the tests
confirm are made up (microsoft.xdr/test/...), never real discoveries.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from urbac_model.model import CATALOGUE_FILE, MODEL_FILE, Catalogue, Model

STACK = Path(__file__).resolve().parents[2]
# The first Sentinel workspace the model names, which an estate edits for its own.
WORKSPACE = str(yaml.safe_load((STACK / MODEL_FILE).read_text(encoding="utf-8"))["data_source_sets"]["sentinel_prod"][0])


def plain(data: Any) -> Any:
    """A copy that shares nothing. YAML aliases (the workload admin roles share one list) become
    separate lists, so a test changing one role changes only that role."""
    return json.loads(json.dumps(data))


def fake_action(key: str) -> str:
    """A made-up action string for a key, plainly not a real one."""
    return "microsoft.xdr/test/" + key.replace(":", "/").replace("_", "-")


@pytest.fixture
def model_data() -> dict[str, Any]:
    return plain(yaml.safe_load((STACK / MODEL_FILE).read_text(encoding="utf-8")))


@pytest.fixture
def catalogue_data() -> dict[str, Any]:
    return plain(yaml.safe_load((STACK / CATALOGUE_FILE).read_text(encoding="utf-8")))


@pytest.fixture
def model(model_data: dict[str, Any]) -> Model:
    return Model.from_dict(model_data)


@pytest.fixture
def catalogue(catalogue_data: dict[str, Any]) -> Catalogue:
    return Catalogue.from_dict(catalogue_data)


@pytest.fixture
def confirmed_catalogue_data(catalogue_data: dict[str, Any]) -> dict[str, Any]:
    """The shipped catalogue with everything confirmed, with made-up values."""
    data = plain(catalogue_data)
    for key, entry in data["permissions"].items():
        entry.update(actions=[fake_action(key)], confirmed=True, confirmed_on="2026-01-01")
    for name, entry in data["data_sources"].items():
        entry.update(identifier=f"test-{name}", confirmed=True, confirmed_on="2026-01-01")
    for name, entry in data["sentinel_workspaces"].items():
        entry.update(app_scope_id=f"test-scope-{name}", confirmed=True, confirmed_on="2026-01-01")
    return data


@pytest.fixture
def confirmed_catalogue(confirmed_catalogue_data: dict[str, Any]) -> Catalogue:
    return Catalogue.from_dict(confirmed_catalogue_data)


class FakeTransport:
    """Stands in for Microsoft Graph: answers GETs from a table, and records every call."""

    def __init__(self, answers: dict[str, tuple[int, Any]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, headers: Any) -> tuple[int, bytes]:
        self.calls.append((url, dict(headers)))
        status, body = self.answers.get(url, (404, {"error": {"code": "NotFound", "message": "not in the fake"}}))
        return status, json.dumps(body).encode("utf-8")


@pytest.fixture
def fake_graph() -> Callable[..., FakeTransport]:
    def make(definitions: list[dict[str, Any]], assignments: list[dict[str, Any]]) -> FakeTransport:
        from urbac_model.graph import ROLE_ASSIGNMENTS, ROLE_DEFINITIONS

        return FakeTransport(
            {
                ROLE_DEFINITIONS: (200, {"value": definitions}),
                ROLE_ASSIGNMENTS: (200, {"value": assignments}),
            }
        )

    return make
