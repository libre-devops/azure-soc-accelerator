"""diff and discover against a stand-in for Microsoft Graph: no network, and no Azure CLI."""

from __future__ import annotations

import email.message
import io
import subprocess
import urllib.request
import urllib.response
from collections.abc import Callable
from typing import Any

import pytest

from urbac_model.diff import DRIFT, NOT_COMPARED, SAME, compare
from urbac_model.discover import apply, discover
from urbac_model.graph import ROLE_ASSIGNMENTS, ROLE_DEFINITIONS, GraphClient, GraphError, UrllibTransport, get_token
from urbac_model.model import Catalogue, Model

from .conftest import WORKSPACE, FakeTransport, fake_action


def definition(model: Model, role: str, actions: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"id-{role}",
        "displayName": role,
        "description": model.roles[role].description,
        "isBuiltIn": False,
        "rolePermissions": [{"allowedResourceActions": actions or []}],
        **extra,
    }


def assignment(role: str, scopes: list[str], principals: list[str] | None = None, name: str | None = None) -> dict[str, Any]:
    return {
        "id": f"assignment-{role}",
        "displayName": name if name is not None else f"{role} to SG-{role}",
        "roleDefinitionId": f"id-{role}",
        "principalIds": principals if principals is not None else ["00000000-0000-0000-0000-000000000001"],
        "appScopeIds": scopes,
    }


def reader(model: Model, catalogue: Catalogue) -> tuple[dict[str, Any], dict[str, Any]]:
    """XDR-SOC-Reader as the stack would deploy it, with the confirmed fake values."""
    role = "XDR-SOC-Reader"
    actions = [fake_action(key) for key in model.resolved_permissions(role)]
    scopes = [catalogue.confirmed_identifier(leaf) or catalogue.confirmed_app_scope_id(leaf) or "" for leaf in model.role_leaves(role)]
    return definition(model, role, actions), assignment(role, scopes)


# diff


def test_a_tenant_matching_the_model_is_the_same(model: Model, confirmed_catalogue: Catalogue) -> None:
    role, held = reader(model, confirmed_catalogue)
    report = compare(model, confirmed_catalogue, [role], [held], {"XDR-SOC-Reader"})
    assert report.exit_code == SAME, report.lines()


def test_an_extra_permission_in_the_tenant_is_drift(model: Model, confirmed_catalogue: Catalogue) -> None:
    role, held = reader(model, confirmed_catalogue)
    role["rolePermissions"][0]["allowedResourceActions"].append("microsoft.xdr/test/extra/manage")
    report = compare(model, confirmed_catalogue, [role], [held])
    assert report.exit_code == DRIFT
    assert any("microsoft.xdr/test/extra/manage" in line for line in report.drift)


def test_an_assignment_over_every_data_source_is_drift(model: Model, confirmed_catalogue: Catalogue) -> None:
    role, held = reader(model, confirmed_catalogue)
    held["appScopeIds"] = ["/"]
    report = compare(model, confirmed_catalogue, [role], [held])
    assert report.exit_code == DRIFT
    assert any("every data source" in line for line in report.drift)


def test_a_role_held_by_two_principals_is_drift(model: Model, confirmed_catalogue: Catalogue) -> None:
    role, held = reader(model, confirmed_catalogue)
    held["principalIds"].append("00000000-0000-0000-0000-000000000002")
    assert compare(model, confirmed_catalogue, [role], [held]).exit_code == DRIFT


def test_a_model_named_role_the_model_lacks_is_drift_and_others_are_listed(model: Model, confirmed_catalogue: Catalogue) -> None:
    portal = {"id": "id-portal", "displayName": "XDR-Made-In-Portal", "rolePermissions": []}
    imported = {"id": "id-imported", "displayName": "Security Reader (imported)", "rolePermissions": []}
    report = compare(model, confirmed_catalogue, [portal, imported], [])
    assert report.drift == ["XDR-Made-In-Portal: in the tenant, not in the model"]
    assert any("Security Reader (imported)" in line for line in report.notes)


def test_a_selected_role_missing_from_the_tenant_is_drift(model: Model, confirmed_catalogue: Catalogue) -> None:
    assert compare(model, confirmed_catalogue, [], [], {"XDR-Auditor"}).exit_code == DRIFT
    assert compare(model, confirmed_catalogue, [], []).exit_code == SAME


def test_unconfirmed_permissions_are_not_compared_and_never_called_the_same(model: Model, catalogue: Catalogue) -> None:
    role = definition(model, "XDR-SOC-Reader", ["microsoft.xdr/test/anything/read"])
    report = compare(model, catalogue, [role], [assignment("XDR-SOC-Reader", ["anything"])])
    assert report.exit_code == NOT_COMPARED
    assert report.drift == []
    assert any("not confirmed" in line for line in report.not_compared)


def test_a_drifted_tenant_reports_drift_even_when_some_things_are_not_compared(model: Model, catalogue: Catalogue) -> None:
    role = definition(model, "XDR-SOC-Reader", [], description="Changed in the portal.")
    assert compare(model, catalogue, [role], []).exit_code == DRIFT


# discover


def test_discover_proposes_what_the_temporary_roles_hold(model: Model, catalogue: Catalogue) -> None:
    definitions = [
        {
            "displayName": "urbac-discover alerts:manage",
            "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/alerts/manage"]}],
        },
        {"displayName": "XDR-Something-Else", "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/other/read"]}]},
    ]
    assignments = [
        {"displayName": "urbac-discover endpoint", "appScopeIds": ["test-endpoint-scope"]},
        {"displayName": f"urbac-discover {WORKSPACE}", "appScopeIds": ["test-workspace-scope"]},
    ]
    found = discover(model, catalogue, definitions, assignments)
    assert found.actions == ["microsoft.xdr/test/alerts/manage", "microsoft.xdr/test/other/read"]
    assert found.app_scope_ids == ["test-endpoint-scope", "test-workspace-scope"]
    assert found.permissions == {"alerts:manage": ["microsoft.xdr/test/alerts/manage"]}
    assert found.data_sources == {"endpoint": "test-endpoint-scope"}
    assert found.workspaces == {WORKSPACE: "test-workspace-scope"}
    assert found.warnings == []


def test_discover_warns_rather_than_guesses(model: Model, catalogue: Catalogue) -> None:
    definitions = [
        {"displayName": "urbac-discover no_such:read", "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/x/read"]}]},
        {
            "displayName": "urbac-discover response:manage",
            "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/a/manage", "microsoft.xdr/test/b/read"]}],
        },
    ]
    assignments = [
        {"displayName": "urbac-discover identity", "appScopeIds": ["a", "b"]},
        {"displayName": "urbac-discover office365", "appScopeIds": ["/"]},
        {"displayName": "urbac-discover nowhere", "appScopeIds": ["c"]},
    ]
    found = discover(model, catalogue, definitions, assignments)
    assert list(found.permissions) == ["response:manage"]
    assert found.data_sources == {}
    assert len(found.warnings) == 5


def test_applying_a_discovery_confirms_exactly_what_was_read(model: Model, catalogue: Catalogue) -> None:
    definitions = [
        {
            "displayName": "urbac-discover alerts:manage",
            "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/test/alerts/manage"]}],
        }
    ]
    found = discover(model, catalogue, definitions, [{"displayName": "urbac-discover endpoint", "appScopeIds": ["test-endpoint"]}])
    updated, changes = apply(catalogue, found, "2026-01-02")
    assert len(changes) == 2
    alerts = updated.permissions["alerts:manage"]
    assert (alerts.actions, alerts.confirmed, alerts.confirmed_on) == (["microsoft.xdr/test/alerts/manage"], True, "2026-01-02")
    assert alerts.hint == catalogue.permissions["alerts:manage"].hint
    assert updated.data_sources["endpoint"].identifier == "test-endpoint"
    assert updated.data_sources["endpoint"].confirmed
    unchanged = [key for key, entry in updated.permissions.items() if entry != catalogue.permissions[key]]
    assert unchanged == ["alerts:manage"]
    assert catalogue.permissions["alerts:manage"].confirmed is False


# the client


def test_the_client_only_gets_and_follows_pages_on_graph() -> None:
    second = ROLE_DEFINITIONS + "?$skiptoken=two"
    transport = FakeTransport(
        {
            ROLE_DEFINITIONS: (200, {"value": [{"id": "1"}], "@odata.nextLink": second}),
            second: (200, {"value": [{"id": "2"}]}),
        }
    )
    assert [item["id"] for item in GraphClient("a-token", transport).role_definitions()] == ["1", "2"]
    assert [url for url, _ in transport.calls] == [ROLE_DEFINITIONS, second]
    assert all(headers["Authorization"] == "Bearer a-token" for _, headers in transport.calls)


def test_the_client_never_follows_a_page_off_graph() -> None:
    transport = FakeTransport({ROLE_ASSIGNMENTS: (200, {"value": [], "@odata.nextLink": "https://example.com/steal"})})
    with pytest.raises(GraphError, match="not on Microsoft Graph"):
        GraphClient("a-token", transport).role_assignments()
    assert len(transport.calls) == 1


class RedirectingNetwork(urllib.request.HTTPSHandler):
    """Stands in for the network below urllib: answers every request with a redirect elsewhere."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[str, str | None]] = []

    def https_open(self, req: urllib.request.Request) -> Any:
        self.seen.append((req.full_url, req.get_header("Authorization")))
        headers = email.message.Message()
        headers["Location"] = "https://elsewhere.invalid/roleDefinitions"
        response = urllib.response.addinfourl(io.BytesIO(b"{}"), headers, req.full_url, 302)
        response.msg = "Found"
        return response


def test_the_real_transport_follows_no_redirect_so_the_token_goes_nowhere_else() -> None:
    network = RedirectingNetwork()
    transport = UrllibTransport(handlers=[network])
    status, _ = transport.get(ROLE_DEFINITIONS, {"Authorization": "Bearer made-up"})
    assert status == 302
    assert network.seen == [(ROLE_DEFINITIONS, "Bearer made-up")]
    with pytest.raises(GraphError, match="answered 302"):
        GraphClient("made-up", transport).role_definitions()


def test_the_real_transport_sends_nothing_off_graph() -> None:
    network = RedirectingNetwork()
    with pytest.raises(GraphError, match="anywhere but Microsoft Graph"):
        UrllibTransport(handlers=[network]).get("https://graph.microsoft.com.elsewhere.invalid/beta", {})
    assert network.seen == []


def test_a_refusal_from_graph_is_an_error() -> None:
    transport = FakeTransport({ROLE_DEFINITIONS: (403, {"error": {"code": "Forbidden", "message": "Missing permission"}})})
    with pytest.raises(GraphError, match="403: Forbidden Missing permission"):
        GraphClient("a-token", transport).role_definitions()


def test_the_token_comes_from_the_environment_first() -> None:
    def never(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise AssertionError("the Azure CLI should not be run")

    assert get_token({"URBAC_GRAPH_TOKEN": " from-env "}, run=never, which=lambda _: "/usr/bin/az") == "from-env"


def test_the_token_falls_back_to_the_azure_cli() -> None:
    calls: list[list[str]] = []

    def fake_az(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="from-az\n", stderr="")

    assert get_token({}, run=fake_az, which=lambda _: "/usr/bin/az") == "from-az"
    assert calls == [
        ["/usr/bin/az", "account", "get-access-token", "--resource-type", "ms-graph", "--query", "accessToken", "--output", "tsv"]
    ]


@pytest.mark.parametrize(
    ("which", "answer"),
    [
        (lambda _: None, None),
        (lambda _: "/usr/bin/az", subprocess.CompletedProcess([], 1, stdout="", stderr="Please run az login")),
    ],
    ids=["no Azure CLI", "Azure CLI not signed in"],
)
def test_no_token_is_an_error(which: Callable[[str], str | None], answer: Any) -> None:
    with pytest.raises(GraphError):
        get_token({}, run=lambda *args, **kwargs: answer, which=which)
