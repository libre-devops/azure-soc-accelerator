"""Read-only calls to Microsoft Graph's Defender role management API, with the standard library.

Only two collections are read, the role definitions and the role assignments, and only with GET.
Nothing here can write to a tenant. The transport is a small interface so the tests can stand in for
Graph without a network.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol

GRAPH_HOST = "https://graph.microsoft.com/"
DEFENDER_ROOT = GRAPH_HOST + "beta/roleManagement/defender"
ROLE_DEFINITIONS = DEFENDER_ROOT + "/roleDefinitions"
ROLE_ASSIGNMENTS = DEFENDER_ROOT + "/roleAssignments"

TOKEN_VARIABLE = "URBAC_GRAPH_TOKEN"

# More pages than any tenant should have: a guard against a nextLink that never ends.
MAX_PAGES = 200


class GraphError(Exception):
    """Graph could not be asked, or did not answer with what was asked for."""


class Transport(Protocol):
    def get(self, url: str, headers: Mapping[str, str]) -> tuple[int, bytes]:
        """GET a URL. Returns the HTTP status and the body."""
        ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follows no redirect. urllib sends a request's headers on to wherever a redirect points, the
    token among them, and Graph answers these two collections itself, so a redirect is an answer to
    report (its status), never one to follow."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class UrllibTransport:
    """The real transport: one GET at a time, with a timeout, to Microsoft Graph and nowhere else."""

    def __init__(self, timeout: float = 60.0, handlers: Iterable[urllib.request.BaseHandler] = ()) -> None:
        self.timeout = timeout
        # handlers is for the tests, which stand in for the network below urllib.
        self._opener = urllib.request.build_opener(_NoRedirect, *handlers)

    def get(self, url: str, headers: Mapping[str, str]) -> tuple[int, bytes]:
        if not url.startswith(GRAPH_HOST):
            raise GraphError(f"refusing to send the token anywhere but Microsoft Graph: {url}")
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()
        except (urllib.error.URLError, TimeoutError) as error:
            raise GraphError(f"could not reach Microsoft Graph: {getattr(error, 'reason', error)}") from error


Runner = Callable[..., subprocess.CompletedProcess[str]]


def get_token(
    env: Mapping[str, str] = os.environ,
    run: Runner = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> str:
    """A Microsoft Graph token: URBAC_GRAPH_TOKEN, else the Azure CLI's.

    Microsoft Entra ID will not give a person's Azure CLI sign-in the Defender role management
    permissions, so the Azure CLI fallback works when the CLI is signed in as a service principal or
    a managed identity that holds RoleManagement.Read.Defender (or ReadWrite). Otherwise put a token
    for such an identity in URBAC_GRAPH_TOKEN.
    """
    token = env.get(TOKEN_VARIABLE, "").strip()
    if token:
        return token
    az = which("az")
    if az is None:
        raise GraphError(f"set {TOKEN_VARIABLE}, or install the Azure CLI and sign in as an identity that may read Defender roles")
    try:
        result = run(
            [az, "account", "get-access-token", "--resource-type", "ms-graph", "--query", "accessToken", "--output", "tsv"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise GraphError(f"could not run the Azure CLI: {error}") from error
    token = (result.stdout or "").strip()
    if result.returncode != 0 or not token:
        raise GraphError(
            f"the Azure CLI gave no Microsoft Graph token ({(result.stderr or '').strip() or 'no reason given'}). "
            f"Sign in with az login, or set {TOKEN_VARIABLE}."
        )
    return token


class GraphClient:
    def __init__(self, token: str, transport: Transport | None = None) -> None:
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._transport = transport or UrllibTransport()

    def list(self, url: str) -> list[dict[str, Any]]:
        """Every item of a collection, following nextLink, which must stay on Microsoft Graph."""
        items: list[dict[str, Any]] = []
        next_url: str | None = url
        for _ in range(MAX_PAGES):
            if next_url is None:
                return items
            if not next_url.startswith(GRAPH_HOST):
                raise GraphError(f"Graph's next page is not on Microsoft Graph, so it was not followed: {next_url}")
            status, body = self._transport.get(next_url, self._headers)
            if status != 200:
                raise GraphError(f"GET {next_url} answered {status}: {_graph_message(body)}")
            try:
                page = json.loads(body)
            except ValueError as error:
                raise GraphError(f"GET {next_url} did not answer with JSON") from error
            value = page.get("value") if isinstance(page, dict) else None
            if not isinstance(value, list):
                raise GraphError(f"GET {next_url} answered without a value list")
            items.extend(item for item in value if isinstance(item, dict))
            next_url = page.get("@odata.nextLink")
        raise GraphError(f"stopped after {MAX_PAGES} pages of {url}")

    def role_definitions(self) -> list[dict[str, Any]]:
        return self.list(ROLE_DEFINITIONS)

    def role_assignments(self) -> list[dict[str, Any]]:
        return self.list(ROLE_ASSIGNMENTS)


def _graph_message(body: bytes) -> str:
    try:
        error = json.loads(body).get("error", {})
        return f"{error.get('code', '')} {error.get('message', '')}".strip() or "no message"
    except (ValueError, AttributeError):
        return "no message"


def allowed_actions(definition: Mapping[str, Any]) -> list[str]:
    """Every allowedResourceActions string of a role definition, in the order Graph gave them."""
    found: dict[str, None] = {}
    for permission in definition.get("rolePermissions") or []:
        for action in (permission or {}).get("allowedResourceActions") or []:
            found.setdefault(str(action), None)
    return list(found)
