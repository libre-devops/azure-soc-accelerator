#!/usr/bin/env python3
"""Prove a deployed SOAR works: raise a test incident, follow it through the Logic Apps, close it.

`just ci` proves the code offline; these prove a deployment. They act as whoever the Azure CLI is
signed in as, find everything by the names the stacks give it (brand.toml and the environment),
and never print a token.

  soc_live.py raise [--severity Low] [--responder KEY] [--title TEXT] [--wait]
      Create a test incident in the environment's Sentinel workspace. This raises a real ticket in
      the ticket system the SOAR uses. --responder adds the label route:KEY, which sends the
      incident to that responder whatever raised it. --wait follows it until its ticket is open.
  soc_live.py close NUMBER [--classification NAME] [--reason NAME] [--comment TEXT] [--wait]
      Close an incident, which closes its ticket. --wait follows it until the ticket is closed,
      as its row in SocIncidents_CL records, and fails when the ticket system held the close.
  soc_live.py trace NUMBER
      Read only. The incident, every Logic App run that carried its correlation id, its comments,
      and its rows in SocIncidents_CL.
  soc_live.py e2e [--severity Low] [--responder KEY]
      Raise a test incident, wait for its ticket, close the incident, wait for the ticket to close,
      then wait for the rows that record both. Exits 1 if a step fails or does not happen in time.
  soc_live.py query FILE [--timespan PT2H]
      Read only. Run a KQL file, such as an analytics rule's query, in the workspace and print what
      it returns: for a rule's query, what the rule would raise if it ran now.
  soc_live.py alert [--timeout-minutes 15]
      Have the health action group send its test alert to the intake Logic App, as Azure Monitor
      sends a log search alert, and wait for intake to find or raise its ticket. Azure gives every
      test alert the same id, so once someone has closed that ticket, send intake the same alert
      under a new id, which raises a real ticket. Then send intake the alert resolved, as Azure
      Monitor does when an alert clears, and wait for intake's note on the ticket, which it leaves
      open for a person to close. Only intake is sent the test alert: the action group's email
      addresses are not. Exits 1 if a step fails or does not happen in time.
  soc_live.py rehearse RESPONDER [RESPONDER ...] [--timeout-minutes 30] [--one-alert] [--keep-open]
      Run a responder end to end with an incident Microsoft Sentinel itself raised. Turns on the
      rehearsal rule stacks/02-content keeps for the responder (its rehearsal_rules), waits for the
      rule's made-up alert to become an incident and the incident a ticket, checks the incident went
      to that responder, waits for the rule's next alert to join the incident and for the ticket to
      be told of it, turns the rule off again, and closes the incident, which closes the ticket.
      `all` rehearses every responder the workspace has a rule for, at the same time. --one-alert
      does not wait for the second alert, and --keep-open leaves the incident and its ticket open.
      The rule is turned off again however the rehearsal ends.

Each takes --environment (default: TF_WORKSPACE, else dev); `just` passes its workspace. The
recipes are `just incident-raise`, `just incident-close`, `just incident-trace`, `just e2e`,
`just alert-e2e`, `just rehearse` and `just query`.
"""

import argparse
import concurrent.futures
import copy
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid

REPO = pathlib.Path(__file__).resolve().parent.parent

ARM = "https://management.azure.com"
LOG_ANALYTICS = "https://api.loganalytics.io"
# The Microsoft Sentinel API version the SOAR module's Logic Apps use (its sentinel_api_version).
SENTINEL_API = "2025-09-01"
WORKSPACE_API = "2023-09-01"
LOGIC_API = "2019-05-01"
# On the enterprise tier each Logic App is the one workflow of a Logic App Standard app. Its runs
# and triggers are read from the app's own management API, which Azure Resource Manager passes the
# call on to, at this API version and under this path inside the app.
WEB_API = "2024-04-01"
STANDARD_MANAGEMENT = "hostruntime/runtime/webhooks/workflow/api/management/workflows"
ACTION_GROUP_API = "2023-01-01"

GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# The correlation id intake gives an alert: alert- and the last part of the alert's id.
ALERT_TRACKING = re.compile(r"^alert-[0-9A-Za-z._:-]{1,94}$")
RESPONDER_KEY = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SEVERITIES = ("Informational", "Low", "Medium", "High")

# The reasons Sentinel takes with each classification; the first is the default.
CLASSIFICATIONS = {
    "BenignPositive": ("SuspiciousButExpected",),
    "TruePositive": ("SuspiciousActivity",),
    "FalsePositive": ("IncorrectAlertLogic", "InaccurateData"),
    "Undetermined": (),
}

# Logic App run statuses that are final, and those of them that mean the run did not do its work.
FINAL = {"Succeeded", "Failed", "Cancelled", "Skipped", "TimedOut", "Aborted", "Faulted", "Ignored"}
BROKEN = {"Failed", "Cancelled", "TimedOut", "Aborted", "Faulted"}

# The comment a responder leaves once the ticket is open, and sync when another ticket carries the
# incident on.
TICKET_COMMENT = re.compile(
    r"^Ticket (?P<number>\S+) \((?P<system>[^)]+)\) holds this incident: (?P<url>\S+)\. Correlation id: "
)

# What an incident's PUT carries over from the incident as it stands. The rest is Sentinel's own.
KEPT = ("title", "description", "severity", "owner", "labels", "firstActivityTimeUtc", "lastActivityTimeUtc")
# And how it was closed, for as long as it stays closed.
CLOSED_WITH = ("classification", "classificationReason", "classificationComment")

# Every test incident's title starts with this, and delete touches no incident whose title does not.
TEST_MARK = "End-to-end test"
TEST_TITLE = f"{TEST_MARK} of the ticket automation"
TEST_DESCRIPTION = (
    "Raised by scripts/soc_live.py (just incident-raise or just e2e) to prove that the SOAR raises "
    "a ticket for an incident, and closes it when the incident is closed. Safe to close."
)

# What stacks/02-content names a responder's rehearsal rule and that rule's alerts (rehearsal.tf),
# and the limit each rule's query puts on itself (rules/rehearsal): no more once it counts four of
# its alerts in two hours.
REHEARSAL_RULE = "Rehearsal: the {responder} responder"
# What Sentinel sets on an analytics rule itself, and refuses to be sent back.
RULE_READ_ONLY = ("lastModifiedUtc",)
# The version a rule is read and written back through to turn it on or off. Sentinel takes ten
# entity mappings in a rule, but its stable versions still hold a rule that is written to five
# (HTTP 400, "'EntityMappings' length should be between '1' and '5'"), and two of the rehearsal
# rules map seven. Terraform's provider writes them through a preview version for the same reason.
RULE_API = "2025-07-01-preview"
# The most runs Azure gives in one page of a Logic App's run history.
RUN_PAGE = 250
# What starts a rehearsal rule's description (rehearsal.tf), and keeps Microsoft Defender from
# merging its alerts with another rule's: with it, only the rule's own grouping places an alert.
UNCORRELATED = "#DONT_CORR#"
# providerName on an incident Microsoft Defender made, in lower case. A new incident can carry the
# older name for its first minutes and the newer one later, so both count, as they do where the
# Logic Apps build the Defender link. One Microsoft Sentinel made itself names Sentinel.
DEFENDER_MADE = ("microsoft xdr", "microsoft 365 defender")
REHEARSAL_ALERT = "Rehearsal ({responder})"
REHEARSAL_LABEL = "rehearsal"
REHEARSAL_LIMIT = 4
REHEARSAL_HOURS = 2
# A rule's alerts join an incident of its own that is open and no older than this (its grouping).
REHEARSAL_GROUPING_HOURS = 5

# How long a token from the Azure CLI is used before another is asked for. The CLI hands out a token
# it already holds while that has five minutes left, and a rehearsal outlasts that.
TOKEN_SECONDS = 240
# The sweep's waiting period when its deployed query does not say: the SOAR module's default.
SWEEP_GRACE_MINUTES = 20
# How many times one call to Azure is made before its failure stands, and the answers that say a
# read met a fault at Azure's end and not a refusal.
ATTEMPTS = 4
PASSING_FAULTS = {500, 502, 503, 504}
# How many times a call Azure throttles (HTTP 429) is made before it is given up: with the waits
# between them, about five minutes. The App Service resource provider, which the enterprise tier's
# run history is read through, throttles a whole subscription for a minute or more at a time.
THROTTLED_ATTEMPTS = 9
# How many times a read is made of an app that is restarting, as an app on the enterprise tier does
# when its definition, its settings or its diagnostic setting changes: with the waits between them,
# about four minutes.
RESTARTING_ATTEMPTS = 8
# On the enterprise tier, with runs shared (Sentinel.share_runs), the least time between two reads
# of one app's runs.
RUNS_SHARED_SECONDS = 10


class Failed(Exception):
    """A step could not be done, or did not happen in time. The text is what the operator is told;
    status is the HTTP status, when it was Azure's answer that stopped the step, and retry_after the
    seconds Azure asked to be left alone for, when it said. unreachable says no answer came at all."""

    def __init__(self, message, status=None, retry_after=None, unreachable=False):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.unreachable = unreachable


class Skipped(Exception):
    """A check that was not run, because what it needs is not there. The text says what is missing."""


def query_string(parameters):
    """A query string with the keys as written, so OData's $filter and $top reach ARM as they are."""
    return "&".join(f"{key}={urllib.parse.quote(str(value), safe='')}" for key, value in parameters.items())


class Azure:
    """Azure Resource Manager and Log Analytics, as whoever the Azure CLI is signed in as."""

    def __init__(self, run=subprocess.run, opener=None, clock=time.monotonic, pause=None):
        self.run = run
        self.opener = opener or urllib.request.build_opener()
        self.clock = clock
        self.pause = pause
        # Several checks can run at the same time, and one of them asks for a new token at a time.
        self.asking = threading.Lock()
        self.tokens = {}
        # When each resource provider that throttled a call takes calls again, for every thread.
        self.holding = threading.Lock()
        self.held = {}
        self.subscription_id = None
        self.tenant = None

    def cli(self, *arguments):
        try:
            done = self.run(["az", *arguments, "--output", "tsv"], capture_output=True, text=True, check=False)
        except FileNotFoundError as error:
            raise Failed("The Azure CLI (az) is not installed.") from error
        if done.returncode != 0:
            raise Failed(f"az {' '.join(arguments[:2])} failed: {done.stderr.strip()[:300]} Sign in with az login.")
        return done.stdout.strip()

    def subscription(self):
        if self.subscription_id is None:
            self.subscription_id = self.cli("account", "show", "--query", "id")
        return self.subscription_id

    def tenant_id(self):
        if self.tenant is None:
            self.tenant = self.cli("account", "show", "--query", "tenantId")
        return self.tenant

    def signed_in_user(self):
        """Whoever the Azure CLI is signed in as, when that is a person, as the owner of an incident
        is written. Sentinel is given the name as well as the id, so the owner reads the same
        whether or not it looks the person up."""
        # The CLI writes a list of three values as three lines, and a name can hold a space.
        found = [value.strip() for value in self.cli("ad", "signed-in-user", "show", "--query", "[id, userPrincipalName, displayName]").splitlines()]
        if len(found) != 3 or not found[0]:
            raise Failed("The Azure CLI did not say who is signed in.")
        return {"objectId": found[0], "userPrincipalName": found[1], "assignedTo": found[2]}

    def token(self, resource):
        with self.asking:
            held = self.tokens.get(resource)
            if held is None or self.clock() - held[1] > TOKEN_SECONDS:
                held = (self.cli("account", "get-access-token", "--resource", resource, "--query", "accessToken"), self.clock())
                self.tokens[resource] = held
            return held[0]

    def call(self, method, url, resource, body, what, read=None):
        """One call to Azure, made again when making it again is safe. A call Azure throttled (HTTP
        429) did nothing, so it is made again after the wait Azure asks for, whatever the call, and
        every other call to the resource provider that throttled it waits as long: checks that run
        at the same time would otherwise keep it throttled. A read that met a fault at Azure's end,
        or could not reach it, is made again as well. A write that did is not: it may have landed.
        read says a POST only reads, as a query does."""
        read = method == "GET" if read is None else read
        provider = throttled_by(url)
        faults = throttled = 0
        with self.holding:
            left = self.held.get(provider, 0) - self.clock()
        if left > 0:
            (self.pause or time.sleep)(left)
        while True:
            try:
                return self.once(method, url, resource, body, what)
            except Failed as failed:
                if failed.status == 429:
                    throttled += 1
                    if throttled == THROTTLED_ATTEMPTS:
                        raise
                    wait = min(60, failed.retry_after or 5 * 2 ** (throttled - 1))
                    with self.holding:
                        self.held[provider] = max(self.held.get(provider, 0), self.clock() + wait)
                    (self.pause or time.sleep)(wait)
                    continue
                faults += 1
                away = restarting(url, failed)
                passing = read and (away or failed.unreachable or failed.status in PASSING_FAULTS)
                if not passing or faults == (RESTARTING_ATTEMPTS if away else ATTEMPTS):
                    raise
                (self.pause or time.sleep)(min(60, 5 * 2 ** (faults - 1)))

    def once(self, method, url, resource, body, what):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        if resource is not None:
            request.add_header("Authorization", f"Bearer {self.token(resource)}")
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=60) as response:
                text = response.read().decode("utf-8")
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            error.close()
            try:
                message = json.loads(detail)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = detail.strip()[:300]
            wait = (error.headers.get("Retry-After") or "") if error.headers else ""
            raise Failed(f"Could not {what}: HTTP {error.code}. {message}", status=error.code, retry_after=int(wait) if wait.isdigit() else None) from error
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            reason = getattr(error, "reason", None) or error
            raise Failed(f"Could not {what}: {urllib.parse.urlsplit(url).netloc} could not be reached ({reason}).", unreachable=True) from error

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        url = f"{ARM}{path}?{query_string({'api-version': api_version, **(parameters or {})})}"
        return self.call(method, url, ARM, body, what)

    def arm_list(self, path, api_version, what, parameters=None, passed_on=False):
        """Every item of a list Azure Resource Manager gives a page at a time.

        passed_on says the list is one Azure Resource Manager passes on to a Logic App Standard app.
        Such an app may give the next page's address as its own host's, where a token must not go
        and which answers only inside its network. The same page is then asked for at the same path
        through Azure Resource Manager, with what the link carries after its question mark. That
        form of link has not been seen from Azure yet, so a link that comes round twice ends the
        read rather than going round for ever."""
        page = self.arm("GET", path, api_version, what, parameters=parameters)
        items = list(page.get("value", []))
        seen = set()
        while page.get("nextLink"):
            link = page["nextLink"]
            if link in seen:
                raise Failed(f"Could not {what}: Azure gave the same next page twice.")
            seen.add(link)
            if urllib.parse.urlsplit(link).netloc == urllib.parse.urlsplit(ARM).netloc:
                page = self.call("GET", link, ARM, None, what)
            elif passed_on:
                carried = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).query))
                for name in ("api-version", "code", "sig"):
                    carried.pop(name, None)
                page = self.arm("GET", path, api_version, what, parameters={**(parameters or {}), **carried})
            else:
                raise Failed(f"Could not {what}: the next page is at another address, which a token is not sent to.")
            items.extend(page.get("value", []))
        return items

    def signed(self, method, url, what, body=None):
        """A call to a signed address, such as a Logic App trigger's or a run's outputs. The signature
        in the address is the sign-in, so no token is sent, and the address is never printed."""
        return self.call(method, url, None, body, what)

    def answered(self, url, body, what):
        """One POST to a signed address and its answer, whatever the status: the status and the body.
        For a caller that has to see a refusal and not be stopped by one. It is made once, since a
        request that got no answer may still have landed, and the address is never printed."""
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
        request.add_header("Accept", "application/json")
        request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=180) as response:
                status, text = response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            status, text = error.code, error.read().decode("utf-8", "replace")
            error.close()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            reason = getattr(error, "reason", None) or error
            raise Failed(f"Could not {what}: {urllib.parse.urlsplit(url).netloc} could not be reached ({reason}).", unreachable=True) from error
        try:
            found = json.loads(text) if text else {}
        except ValueError:
            found = None
        return status, found if isinstance(found, dict) else {"text": text.strip()[:300]}

    def query(self, workspace_guid, kql, what, timespan=None):
        body = {"query": kql}
        if timespan:
            body["timespan"] = timespan
        result = self.call("POST", f"{LOG_ANALYTICS}/v1/workspaces/{workspace_guid}/query", LOG_ANALYTICS, body, what, read=True)
        table = result["tables"][0]
        names = [column["name"] for column in table["columns"]]
        return [dict(zip(names, row)) for row in table["rows"]]


class Estate:
    """The names one environment's resources go by, built the way the stacks build them."""

    def __init__(self, environment, brand):
        short, loc = brand["short"], brand["loc"]
        self.environment = environment
        self.platform_rg = f"rg-{short}-{loc}-{environment}-001"
        self.workspace = f"log-{short}-{loc}-{environment}-001"
        self.soar_rg = f"rg-{short}-{loc}-{environment}-002"
        self.logic_prefix = f"logic-{short}-{loc}-{environment}-"
        self.health_action_group = f"ag-{short}-{loc}-{environment}-001"


def read_brand(path=REPO / "brand.toml"):
    with open(path, "rb") as handle:
        return tomllib.load(handle)


def throttled_by(url):
    """What a throttled call names as throttled: the resource provider the address ends in, or the
    host of an address with none."""
    providers = re.findall(r"/providers/([^/?]+)", url)
    return (providers[-1] if providers else urllib.parse.urlsplit(url).netloc).lower()


def restarting(url, failed):
    """Whether a call to a Logic App Standard app found its host away, as it is for a minute or two
    while the app restarts. Azure Resource Manager passes the call on to the host, and says the
    host did not answer in one of two ways: a time-out of its own (HTTP 408), or a refusal (HTTP
    400) that quotes the host as unavailable."""
    if "/hostruntime/" not in url:
        return False
    return failed.status == 408 or (failed.status == 400 and "ServiceUnavailable" in str(failed) and "host runtime" in str(failed))


class Sentinel:
    """The environment's Sentinel incidents, the SOAR's Logic Apps and the SocIncidents_CL table."""

    def __init__(self, azure, estate):
        self.azure = azure
        self.estate = estate
        subscription = azure.subscription()
        self.workspace_path = (
            f"/subscriptions/{subscription}/resourceGroups/{estate.platform_rg}"
            f"/providers/Microsoft.OperationalInsights/workspaces/{estate.workspace}"
        )
        self.incidents_path = f"{self.workspace_path}/providers/Microsoft.SecurityInsights/incidents"
        self.rules_path = f"{self.workspace_path}/providers/Microsoft.SecurityInsights/alertRules"
        self.workflows_path = f"/subscriptions/{subscription}/resourceGroups/{estate.soar_rg}/providers/Microsoft.Logic/workflows"
        self.sites_path = f"/subscriptions/{subscription}/resourceGroups/{estate.soar_rg}/providers/Microsoft.Web/sites"
        self.action_group_path = (
            f"/subscriptions/{subscription}/resourceGroups/{estate.platform_rg}"
            f"/providers/Microsoft.Insights/actionGroups/{estate.health_action_group}"
        )
        self.guid = None
        self.workflow_names = None
        self.standard = False
        # Runs shared between the incidents being followed (share_runs): since when, one lock for
        # each app, and each app's runs as last read with the time that read began.
        self.shared_since = None
        self.listing = {}
        self.listed = {}
        self.clock = time.monotonic
        self.pause = time.sleep

    def workspace_guid(self):
        if self.guid is None:
            found = self.azure.arm("GET", self.workspace_path, WORKSPACE_API, f"read the workspace {self.estate.workspace}")
            self.guid = found["properties"]["customerId"]
        return self.guid

    def incident(self, number):
        found = self.azure.arm(
            "GET", self.incidents_path, SENTINEL_API, f"find incident {number}",
            parameters={"$filter": f"properties/incidentNumber eq {int(number)}", "$top": 1},
        )
        if not found.get("value"):
            raise Failed(f"There is no incident {number} in {self.estate.workspace}.")
        return found["value"][0]

    def raise_incident(self, title, description, severity, responder=None):
        properties = {"title": title, "severity": severity, "status": "New"}
        if description is not None:
            properties["description"] = description
        if responder:
            properties["labels"] = [{"labelName": f"route:{responder}"}]
        name = str(uuid.uuid4())
        return self.azure.arm(
            "PUT", f"{self.incidents_path}/{name}", SENTINEL_API, "create the test incident",
            body={"properties": properties},
        )

    def delete_incident(self, incident):
        number = incident["properties"].get("incidentNumber")
        return self.azure.arm("DELETE", f"{self.incidents_path}/{incident['name']}", SENTINEL_API, f"delete incident {number}")

    def update_incident(self, incident, changes, what, attempts=3):
        """Writes changes to the incident as it stands, not as it stood when it was read. Sentinel
        gives an incident a new etag whenever anything is written to it, a responder's comment
        included, and refuses a PUT that carries an older one (HTTP 409). So the incident is read
        again just before the PUT, and once more each time something writes to it in between.

        A PUT replaces the incident, so what it holds is sent back with the changes. How it was
        closed is sent back only while it stays closed: an open incident has no classification."""
        path = f"{self.incidents_path}/{incident['name']}"
        number = incident["properties"].get("incidentNumber")
        for attempt in range(1, attempts + 1):
            latest = self.azure.arm("GET", path, SENTINEL_API, f"read incident {number}")
            current = latest["properties"]
            properties = {key: current[key] for key in KEPT if current.get(key) not in (None, [], {})}
            if not any((properties.get("owner") or {}).values()):
                properties.pop("owner", None)
            if "labels" in properties:
                properties["labels"] = [{"labelName": label["labelName"]} for label in properties["labels"]]
            properties["status"] = current.get("status")
            properties.update(changes)
            if properties["status"] == "Closed":
                for key in CLOSED_WITH:
                    if key not in properties and current.get(key):
                        properties[key] = current[key]
            body = {"properties": properties}
            if latest.get("etag"):
                body["etag"] = latest["etag"]
            try:
                return self.azure.arm("PUT", path, SENTINEL_API, f"{what} incident {number}", body=body)
            except Failed as error:
                if error.status != 409 or attempt == attempts:
                    raise
        raise ValueError(f"attempts is {attempts}: it has to be 1 or more")

    def close_incident(self, incident, classification, reason, comment, attempts=3):
        changes = {"status": "Closed", "classification": classification, "classificationComment": comment}
        if reason:
            changes["classificationReason"] = reason
        return self.update_incident(incident, changes, "close", attempts)

    def read_incident(self, incident):
        """The incident as it stands now."""
        number = incident["properties"].get("incidentNumber")
        return self.azure.arm("GET", f"{self.incidents_path}/{incident['name']}", SENTINEL_API, f"read incident {number}")

    def incidents_of_rule(self, rule_id, since, open_only=False):
        """The incidents an analytics rule has raised since a time, oldest first."""
        wanted = f"properties/createdTimeUtc ge {since}Z"
        if open_only:
            wanted += " and properties/status ne 'Closed'"
        found = self.azure.arm_list(
            self.incidents_path, SENTINEL_API, f"list the incidents in {self.estate.workspace}",
            parameters={"$filter": wanted, "$orderby": "properties/createdTimeUtc asc", "$top": 100},
        )
        rule = rule_id.lower()
        return [
            incident for incident in found
            if rule in [related.lower() for related in incident["properties"].get("relatedAnalyticRuleIds") or []]
        ]

    def run_dispatcher(self, incident):
        """Has Microsoft Sentinel run the dispatcher on the incident, as "Run playbook" does in the
        portal and as the sweep does for an incident whose ticket is out of step."""
        number = incident["properties"].get("incidentNumber")
        return self.azure.arm(
            "POST", f"{self.incidents_path}/{incident['name']}/runPlaybook", SENTINEL_API,
            f"run the dispatcher on incident {number}",
            body={"logicAppsResourceId": self.playbook_id("dispatcher"), "tenantId": self.azure.tenant_id()},
        )

    def managed_at(self, name):
        """Where one of the SOAR's Logic Apps is managed and at which API version, by its full name:
        the Logic App itself on Consumption, and on the enterprise tier the workflow inside the app
        of the same name."""
        if self.is_standard():
            return f"{self.sites_path}/{name}/{STANDARD_MANAGEMENT}/{name}", WEB_API
        return f"{self.workflows_path}/{name}", LOGIC_API

    def management(self, workflow):
        """The same, by the part of the name that says what the Logic App is, such as sweep."""
        return self.managed_at(f"{self.estate.logic_prefix}{workflow}")

    def playbook_id(self, workflow):
        """The id Microsoft Sentinel runs one of the SOAR's Logic Apps by. On the enterprise tier it
        is the app's id, then /workflows/ and the workflow's name."""
        name = f"{self.estate.logic_prefix}{workflow}"
        if self.is_standard():
            return f"{self.sites_path}/{name}/workflows/{name}"
        return f"{self.workflows_path}/{name}"

    def run_now(self, workflow):
        """Starts one of the SOAR's timed Logic Apps now, without waiting for its timer."""
        path, api = self.management(workflow)
        found = self.azure.arm("GET", f"{path}/triggers", api, f"read the trigger of {workflow}").get("value", [])
        if not found:
            raise Failed(f"The Logic App {workflow} has no trigger to run.")
        return self.azure.arm("POST", f"{path}/triggers/{found[0]['name']}/run", api, f"run {workflow} now")

    def intake_address(self):
        """The signed address of intake's trigger, which is the sign-in of whoever calls it: read
        from Azure when it is needed, kept in memory and never printed."""
        path, api = self.management("intake")
        found = self.azure.arm("GET", f"{path}/triggers", api, "read intake's trigger").get("value", [])
        if not found:
            raise Failed("The Logic App intake has no trigger to call.")
        return self.azure.arm("POST", f"{path}/triggers/{found[0]['name']}/listCallbackUrl", api, "read the address of intake's trigger")["value"]

    def sweep_grace_minutes(self):
        """How long the sweep leaves an incident alone after its last change, read from the query the
        deployed sweep runs (sweep.grace_minutes of the SOAR stack). On the enterprise tier the query
        is in the app's parameters file, which Azure does not give back, so the stack's default
        stands in."""
        if self.is_standard():
            return SWEEP_GRACE_MINUTES
        found = self.azure.arm("GET", f"{self.workflows_path}/{self.estate.logic_prefix}sweep", LOGIC_API, "read the sweep")
        match = re.search(r"let Grace = ([0-9]+)m;", json.dumps((found.get("properties") or {}).get("definition") or {}))
        return int(match.group(1)) if match else SWEEP_GRACE_MINUTES

    def deleted_in_sentinel(self, incident):
        """Whether the workspace holds Sentinel's last row for the incident, the one that says it was
        deleted. The sweep reads that row, and it arrives a few minutes after the deletion."""
        check_guid(incident["name"])
        kql = (
            "SecurityIncident\n"
            "| where TimeGenerated > ago(2d)\n"
            f"| where IncidentName == '{incident['name']}'\n"
            "| summarize arg_max(TimeGenerated, Status)\n"
            "| where Status == 'Deleted'"
        )
        return bool(self.azure.query(self.workspace_guid(), kql, "read Sentinel's record of the incident"))

    def rehearsal_rules(self):
        """The rehearsal rules the workspace has, by the responder each is for."""
        pattern = re.compile("^" + re.escape(REHEARSAL_RULE).replace(re.escape("{responder}"), "([a-z0-9][a-z0-9-]*)") + "$")
        found = {}
        for rule in self.azure.arm_list(self.rules_path, SENTINEL_API, f"list the analytics rules in {self.estate.workspace}"):
            match = pattern.match((rule.get("properties") or {}).get("displayName") or "")
            if match and rule.get("kind") == "Scheduled":
                found[match.group(1)] = rule
        return found

    def switch_rule(self, rule, enabled, attempts=3):
        """Turns an analytics rule on or off, as it stands now: a PUT replaces the rule, so what it
        holds is read and sent back with the one change. What Sentinel sets itself is left out:
        it refuses a rule that carries its own read-only properties back (HTTP 400)."""
        path = f"{self.rules_path}/{rule['name']}"
        name = (rule.get("properties") or {}).get("displayName") or rule["name"]
        for attempt in range(1, attempts + 1):
            latest = self.azure.arm("GET", path, RULE_API, f"read the rule {name}")
            kept = {key: value for key, value in latest["properties"].items() if key not in RULE_READ_ONLY}
            body = {"kind": latest["kind"], "properties": {**kept, "enabled": enabled}}
            if latest.get("etag"):
                body["etag"] = latest["etag"]
            try:
                return self.azure.arm("PUT", path, RULE_API, f"turn {name} {'on' if enabled else 'off'}", body=body)
            except Failed as error:
                if error.status != 409 or attempt == attempts:
                    raise
        raise ValueError(f"attempts is {attempts}: it has to be 1 or more")

    def rehearsal_alerts(self, responder):
        """When each alert a rehearsal rule raised in the hours its limit counts was raised, oldest first."""
        kql = (
            "SecurityAlert\n"
            f"| where TimeGenerated > ago({REHEARSAL_HOURS}h)\n"
            f"| where AlertName startswith '{REHEARSAL_ALERT.format(responder=responder)}'\n"
            "| summarize Raised = min(TimeGenerated) by SystemAlertId\n"
            "| order by Raised asc"
        )
        return [row["Raised"] for row in self.azure.query(self.workspace_guid(), kql, "count the rehearsal rule's alerts")]

    def comments(self, incident):
        found = self.azure.arm(
            "GET", f"{self.incidents_path}/{incident['name']}/comments", SENTINEL_API,
            f"read the comments on incident {incident['properties'].get('incidentNumber')}",
        )
        comments = [
            {"time": c["properties"].get("createdTimeUtc", ""), "message": c["properties"].get("message", "")}
            for c in found.get("value", [])
        ]
        return sorted(comments, key=lambda c: c["time"])

    def workflows(self):
        """The SOAR's Logic Apps, by full name. An environment has them as Consumption Logic Apps
        or, on the enterprise tier, as Logic App Standard apps that each hold one workflow of the
        app's own name: whichever its SOAR resource group holds."""
        if self.workflow_names is None:
            def named(found):
                return sorted(item["name"] for item in found.get("value", []) if item["name"].startswith(self.estate.logic_prefix))

            names = named(self.azure.arm("GET", self.workflows_path, LOGIC_API, f"list the Logic Apps in {self.estate.soar_rg}"))
            standard = False
            if not names:
                names = named(self.azure.arm("GET", self.sites_path, WEB_API, f"list the Logic App Standard apps in {self.estate.soar_rg}"))
                standard = bool(names)
            if not names:
                raise Failed(f"There are no Logic Apps named {self.estate.logic_prefix}* in {self.estate.soar_rg}: is the SOAR applied?")
            self.workflow_names, self.standard = names, standard
        return self.workflow_names

    def is_standard(self):
        """Whether the SOAR runs on Logic App Standard, the enterprise tier."""
        self.workflows()
        return self.standard

    def workflows_by_name(self):
        """The SOAR's Logic Apps by the part of their name that says what each is, such as responder-identity."""
        return [name[len(self.estate.logic_prefix):] for name in self.workflows()]

    def share_runs(self, since):
        """From here on, on the enterprise tier, each app's runs since a time (as utc() writes it)
        are read once for every incident being followed, and not once for each incident. That
        tier's run history is read through the App Service resource provider, which throttles a
        whole subscription (HTTP 429) when many incidents followed at the same time each list
        fourteen apps' runs. Only runs that started since that time are found, so it is for a
        command whose incidents are all raised after it starts. Consumption is read as before."""
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", since):
            raise ValueError(f"since is {since!r}: it has to be a time as utc() writes it")
        if self.is_standard():
            self.listing = {name: threading.Lock() for name in self.workflows()}
            self.shared_since = since

    def shared_runs(self, name):
        """One app's runs since shared_since, as Azure lists them. What a caller is given was read
        after it asked, so it is never older than the question, and one app is read at most once in
        RUNS_SHARED_SECONDS: callers that ask in between wait for the next read and share it."""
        asked = self.clock()
        with self.listing[name]:
            held = self.listed.get(name)
            if held is not None and held[0] >= asked:
                return held[1]
            if held is not None:
                wait = RUNS_SHARED_SECONDS - (self.clock() - held[0])
                if wait > 0:
                    self.pause(wait)
            began = self.clock()
            path, api = self.managed_at(name)
            found = self.azure.arm_list(
                f"{path}/runs", api, f"list the runs of {name}",
                parameters={"$filter": f"startTime ge {self.shared_since}Z", "$top": RUN_PAGE}, passed_on=True,
            )
            self.listed[name] = (began, found)
            return found

    def runs(self, tracking_id):
        """Every run of the SOAR's Logic Apps that carried this correlation id, oldest first."""
        check_tracking(tracking_id)

        def runs_of(name):
            if shared:
                found = [
                    run for run in self.shared_runs(name)
                    if ((run["properties"].get("correlation") or {}).get("clientTrackingId") or "").lower() == tracking_id.lower()
                ]
                return listed(name, found)
            # Azure cuts a Logic App's runs into pages before it applies the filter, so a page can
            # come back empty with more to follow, and a run that is not among the newest is on a
            # later page: every page is read, at the largest size, which keeps them few.
            path, api = self.managed_at(name)
            found = self.azure.arm_list(
                f"{path}/runs", api, f"list the runs of {name}",
                parameters={"$filter": f"ClientTrackingId eq '{tracking_id}'", "$top": RUN_PAGE}, passed_on=standard,
            )
            return listed(name, found)

        def listed(name, found):
            return [
                {
                    "id": run["name"],
                    "workflow": name[len(self.estate.logic_prefix):],
                    "start": run["properties"].get("startTime", ""),
                    "end": run["properties"].get("endTime", ""),
                    "status": run["properties"].get("status", ""),
                    "error": ((run["properties"].get("error") or {}).get("message") or ""),
                }
                for run in found
            ]

        # Read before the threads start, so the one call that finds the Logic Apps is made once.
        names, standard = self.workflows(), self.is_standard()
        shared = self.shared_since is not None
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            found = [run for runs in pool.map(runs_of, names) for run in runs]
        return sorted(found, key=lambda run: run["start"])

    def rows(self, tracking_id):
        """The incident's rows in SocIncidents_CL, oldest first. They arrive minutes after the runs."""
        check_guid(tracking_id)
        kql = (
            "SocIncidents_CL\n"
            "| where TimeGenerated > ago(30d)\n"
            f"| where CorrelationId == '{tracking_id}'\n"
            "| project TimeGenerated, Stage, Decision, Responder, TicketNumber, Detail, "
            "Confidential = column_ifexists('Confidential', bool(null))\n"
            "| order by TimeGenerated asc"
        )
        return self.azure.query(self.workspace_guid(), kql, "read SocIncidents_CL")

    def run_query(self, kql, timespan=None):
        return self.azure.query(self.workspace_guid(), kql, "run the query", timespan)

    def intake_receiver(self):
        """The health action group's receiver for intake, as the action group holds it: its name,
        intake's resource id and the signed address the action group calls."""
        if self.is_standard():
            raise Failed(
                "The alert test does not run on the enterprise tier yet. The observability stack gives the action group "
                "no receiver for an intake that is a Logic App Standard app, and what a run was sent and answered is "
                "served by the app itself, which answers only inside its network."
            )
        name = self.estate.health_action_group
        group = self.azure.arm("GET", self.action_group_path, ACTION_GROUP_API, f"read the action group {name}")
        intake = f"{self.workflows_path}/{self.estate.logic_prefix}intake".lower()
        for receiver in (group.get("properties") or {}).get("logicAppReceivers") or []:
            if (receiver.get("resourceId") or "").lower() == intake and receiver.get("callbackUrl"):
                return receiver
        raise Failed(
            f"The action group {name} has no receiver for intake. Apply the observability stack after the "
            "SOAR stack: it gives the action group one once intake exists."
        )

    def send_test_alert(self, receiver):
        """Has the action group send its test log search alert to intake alone, in the common alert schema."""
        self.azure.arm(
            "POST", f"{self.action_group_path}/createNotifications", ACTION_GROUP_API,
            f"have {self.estate.health_action_group} send its test alert",
            body={
                "alertType": "logalertv2",
                "logicAppReceivers": [{
                    "name": receiver["name"],
                    "resourceId": receiver["resourceId"],
                    "callbackUrl": receiver["callbackUrl"],
                    "useCommonAlertSchema": True,
                }],
            },
        )

    def recent_runs(self, workflow, top=25):
        """The latest runs of one of the SOAR's Logic Apps, newest first, with the id each was tracked by."""
        path, api = self.management(workflow)
        found = self.azure.arm("GET", f"{path}/runs", api, f"list the runs of {workflow}", parameters={"$top": top})
        return [
            {
                "id": run["name"],
                "workflow": workflow,
                "start": run["properties"].get("startTime", ""),
                "status": run["properties"].get("status", ""),
                "tracking": (run["properties"].get("correlation") or {}).get("clientTrackingId", ""),
            }
            for run in found.get("value", [])
        ]

    def step_answer(self, workflow, run_id, prefix):
        """The body of what the step whose name starts with prefix answered, if one ran and succeeded."""
        path, api = self.management(workflow)
        found = self.azure.arm("GET", f"{path}/runs/{run_id}/actions", api, f"read the steps of the {workflow} run {run_id}", parameters={"$top": 250})
        for step in found.get("value", []):
            properties = step.get("properties") or {}
            if step["name"].startswith(prefix) and properties.get("status") == "Succeeded":
                link = (properties.get("outputsLink") or {}).get("uri")
                if not link:
                    raise Failed(f"The {workflow} run {run_id} kept no record of what {step['name']} answered.")
                return (self.azure.signed("GET", link, f"read what {step['name']} answered") or {}).get("body")
        return None

    def trigger_body(self, workflow, run_id):
        """What called a run: the body its trigger was given."""
        path, api = self.management(workflow)
        found = self.azure.arm("GET", f"{path}/runs/{run_id}", api, f"read the {workflow} run {run_id}")
        link = (((found.get("properties") or {}).get("trigger") or {}).get("outputsLink") or {}).get("uri")
        if not link:
            raise Failed(f"The {workflow} run {run_id} kept no record of what called it.")
        return (self.azure.signed("GET", link, f"read what called the {workflow} run") or {}).get("body")


def check_guid(value):
    if not GUID.match(value or ""):
        raise Failed(f"{value!r} is not a correlation id.")


def check_tracking(value):
    """An incident's correlation id, its GUID, or one intake gave an alert."""
    if not (GUID.match(value or "") or ALERT_TRACKING.match(value or "")):
        raise Failed(f"{value!r} is not a correlation id.")


def check_correlation(value):
    """Any correlation id a ticket can carry: an incident's, an alert's, or a caller's own through
    intake, which starts with a letter or a digit and holds only letters, digits, full stops,
    underscores, colons and hyphens, up to 100 characters. Nothing in one can change what a search
    of the ticket system finds."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}", value or ""):
        raise Failed(f"{value!r} is not a correlation id.")


def classification_reason(classification, reason):
    """The reason to send with a classification: the one given if Sentinel takes it, else the default."""
    reasons = CLASSIFICATIONS[classification]
    if reason is None:
        return reasons[0] if reasons else None
    if reason not in reasons:
        allowed = ", ".join(reasons) if reasons else "none"
        raise Failed(f"Sentinel does not take the reason {reason} with {classification}. It takes: {allowed}.")
    return reason


def ticket_from(comments):
    """The ticket the latest comment to name one names, or None. A responder names the ticket it
    raised, and sync names the one an incident was carried on in, in a later comment."""
    for comment in reversed(comments):
        match = TICKET_COMMENT.match(comment["message"])
        if match:
            return match.groupdict()
    return None


def broken(runs):
    return [run for run in runs if run["status"] in BROKEN]


def opened(sentinel, incident):
    """The ticket, once the incident's runs have all finished and a responder has named it; else None."""
    runs = sentinel.runs(incident["name"])
    if broken(runs):
        raise Failed(f"{describe(broken(runs)[0])}, so the ticket was not opened.")
    ticket = ticket_from(sentinel.comments(incident))
    if ticket and runs and all(run["status"] in FINAL for run in runs):
        return ticket
    return None


def closed(sentinel, incident, before):
    """The runs the close started, once sync and the ticket Logic App have both finished; else None."""
    runs = [run for run in sentinel.runs(incident["name"]) if run["id"] not in before]
    if broken(runs):
        raise Failed(f"{describe(broken(runs)[0])}, so the ticket was not closed.")
    syncs = [run for run in runs if run["workflow"] == "sync"]
    if not syncs or not all(run["status"] in FINAL for run in runs):
        return None
    if not any(run["workflow"].startswith("ticket-") and run["status"] == "Succeeded" for run in runs):
        raise Failed("sync finished without the ticket Logic App running, so the ticket was not told.")
    return runs


def told(sentinel, incident, before, what):
    """The runs a change to an open incident started, once one of them has told the ticket and all
    have finished; else None. A run of sync that tells the ticket nothing is not the end of the
    wait: watch sends an incident through as well, and its look can come before the change does."""
    runs = [run for run in sentinel.runs(incident["name"]) if run["id"] not in before]
    if broken(runs):
        raise Failed(f"{describe(broken(runs)[0])}, so the ticket was not told {what}.")
    if not runs or not all(run["status"] in FINAL for run in runs):
        return None
    if not any(run["workflow"].startswith("ticket-") and run["status"] == "Succeeded" for run in runs):
        return None
    return runs


def alerts_on(sentinel, incident, at_least):
    """How many alerts the incident holds, once it holds at least this many; else None."""
    count = ((sentinel.read_incident(incident)["properties"].get("additionalData") or {}).get("alertsCount")) or 0
    return count if count >= at_least else None


def labels_of(incident):
    return [label.get("labelName") for label in incident["properties"].get("labels") or []]


def held_reason(row):
    """What to say of a close the ticket system would not make, from the row that records it."""
    return f"The ticket system would not close ticket {row.get('TicketNumber') or '(not named)'}, which stays open: {row.get('Detail', '')}"


def recorded(sentinel, incident, stages, failures_allowed=False, held_fails=False):
    """The incident's rows once they hold every stage named; None until then. A failed row stops the
    wait, unless the caller expects one. So does a held row, for a caller waiting for a close."""
    rows = sentinel.rows(incident["name"])
    failures = [] if failures_allowed else [row for row in rows if row.get("Stage") == "failed"]
    if failures:
        raise Failed(f"SocIncidents_CL has a failed row for the incident: {failures[0].get('Detail', '')}")
    if held_fails and any(row.get("Stage") == "held" for row in rows):
        raise Failed(held_reason(next(row for row in rows if row.get("Stage") == "held")))
    if set(stages) <= {row.get("Stage") for row in rows}:
        return rows
    return None


def for_test_alert(sentinel, run, judged):
    """Whether an intake run was called with the action group's test alert. Azure Monitor writes its
    test alert about a made-up subscription, so an alert about this one is a real alert that fired
    while the test was running, and a run called with no alert at all is another caller's request
    under an id shaped like an alert's, which intake refuses. judged keeps each run's answer."""
    if run["id"] not in judged:
        try:
            body = sentinel.trigger_body("intake", run["id"]) or {}
        except Failed:
            # The run has not yet recorded what called it: it is asked about again at the next look.
            return False
        essentials = (body.get("data") or {}).get("essentials") if isinstance(body.get("data"), dict) else None
        alert_id = ((essentials or {}).get("alertId") or "").lower()
        judged[run["id"]] = bool(alert_id) and not alert_id.startswith(f"/subscriptions/{sentinel.azure.subscription().lower()}/")
    return judged[run["id"]]


def alert_opened(sentinel, since, judged):
    """intake's run for the test alert and the ticket it answered with, once every run the alert
    started has finished; else None. The run is the first intake run since the test that the test
    alert itself called: a real alert, and a request under an alert's kind of id, can reach intake
    in the same minutes."""
    candidates = sorted(
        (run for run in sentinel.recent_runs("intake") if run["start"][:19] >= since and ALERT_TRACKING.match(run["tracking"] or "")),
        key=lambda run: run["start"],
    )
    candidates = [run for run in candidates if for_test_alert(sentinel, run, judged)]
    if not candidates:
        return None
    first = candidates[0]
    runs = sentinel.runs(first["tracking"])
    if broken(runs):
        raise Failed(f"{describe(broken(runs)[0])}, so the alert's ticket was not raised.")
    if not runs or not all(run["status"] in FINAL for run in runs):
        return None
    ticket = sentinel.step_answer("intake", first["id"], "Workflow_-_Open_alert_ticket_")
    if not ticket or not ticket.get("ticketNumber"):
        raise Failed(f"intake's run {first['id']} for {first['tracking']} finished without a ticket.")
    return first, ticket


def alert_raised(sentinel, tracking):
    """intake's run for an alert sent to it under a known id, and the ticket it answered with, once
    every run the alert started has finished; else None."""
    runs = sentinel.runs(tracking)
    if broken(runs):
        raise Failed(f"{describe(broken(runs)[0])}, so the alert's ticket was not raised.")
    intakes = [run for run in runs if run["workflow"] == "intake"]
    if not intakes or not all(run["status"] in FINAL for run in runs):
        return None
    ticket = sentinel.step_answer("intake", intakes[0]["id"], "Workflow_-_Open_alert_ticket_")
    if not ticket or not ticket.get("ticketNumber"):
        raise Failed(f"intake's run {intakes[0]['id']} for {tracking} finished without a ticket.")
    return intakes[0], ticket


def alert_noted(sentinel, tracking, before):
    """What the ticket Logic App answered to the note intake adds when an alert resolves, once the
    runs the resolved alert started have all finished; else None. Intake never closes an alert's
    ticket: the note says the alert resolved, and the ticket is left for a person to close."""
    runs = [run for run in sentinel.runs(tracking) if run["id"] not in before]
    if broken(runs):
        raise Failed(f"{describe(broken(runs)[0])}, so the ticket was not told the alert resolved.")
    intakes = [run for run in runs if run["workflow"] == "intake"]
    if not intakes or not all(run["status"] in FINAL for run in runs):
        return None
    answer = sentinel.step_answer("intake", intakes[0]["id"], "Workflow_-_Note_alert_resolved_")
    if answer is None:
        raise Failed(f"intake's run {intakes[0]['id']} for the resolved alert finished without noting on the ticket that the alert resolved.")
    return answer


def utc(seconds_ago=0):
    """The time in UTC, as Logic Apps and Azure Monitor write it, to the second."""
    moment = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=seconds_ago)
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def renamed(alert):
    """The alert under a new id of its own, fired now, and the correlation id intake gives it. To
    intake it is an alert it has never seen: intake finds an alert's ticket by the last part of its
    id."""
    fresh = copy.deepcopy(alert)
    essentials = fresh["data"]["essentials"]
    prefix, _, _ = (essentials.get("alertId") or "").rpartition("/")
    if not prefix:
        raise Failed("The test alert has no alert id, so there is no id to give it a new one in place of.")
    name = str(uuid.uuid4())
    essentials.update(alertId=f"{prefix}/{name}", monitorCondition="Fired", firedDateTime=f"{utc()}Z")
    essentials.pop("resolvedDateTime", None)
    return fresh, f"alert-{name}"


def alert_e2e(sentinel, arguments, out=print, sleep=None):
    receiver = sentinel.intake_receiver()
    # A minute's grace, in case this machine's clock is ahead of Azure's.
    since = utc(seconds_ago=60)
    sentinel.send_test_alert(receiver)
    group = sentinel.estate.health_action_group
    out(f"{group} sent its test alert to intake (and to no one else). Waiting for intake...")
    judged = {}
    run, ticket = wait_for(lambda: alert_opened(sentinel, since, judged), arguments.timeout_minutes, "intake to take the test alert", sleep=sleep)
    number, tracking = ticket["ticketNumber"], run["tracking"]
    out(f"Ticket {number} ({ticket.get('ticketSystem')}) holds {tracking}: {ticket.get('ticketUrl')}")
    alert = copy.deepcopy(sentinel.trigger_body("intake", run["id"]))
    if not ((alert or {}).get("data") or {}).get("essentials"):
        raise Failed(f"intake's run {run['id']} was not called with an alert in the common alert schema.")
    delivered = None
    if ticket.get("state") == "closed":
        # Azure gives every test alert the same id, so intake keeps one ticket for all of them, and
        # someone has closed it since an earlier run. Intake leaves a closed ticket as it is, so the
        # action group's alert has proved it reaches intake, and the same alert under a new id proves
        # the open and the note.
        delivered = number
        alert, tracking = renamed(alert)
        out(
            f"Ticket {number} has been closed since an earlier run: Azure gives every test alert the same id. "
            f"Sending intake the same alert under a new id, {tracking}..."
        )
        sentinel.azure.signed("POST", receiver["callbackUrl"], "send intake the alert under a new id", alert)
        run, ticket = wait_for(lambda: alert_raised(sentinel, tracking), arguments.timeout_minutes, f"intake to raise a ticket for {tracking}", sleep=sleep)
        number = ticket["ticketNumber"]
        if ticket.get("state") == "closed":
            raise Failed(f"intake answered {tracking}, an alert it had never seen, with ticket {number}, which is closed.")
        out(f"Ticket {number} ({ticket.get('ticketSystem')}) holds {tracking}: {ticket.get('ticketUrl')}")
    alert["data"]["essentials"].update(monitorCondition="Resolved", resolvedDateTime=f"{utc()}Z")
    before = {found["id"] for found in sentinel.runs(tracking)}
    sentinel.azure.signed("POST", receiver["callbackUrl"], "send intake the resolved alert", alert)
    out("Sent intake the alert resolved, as Azure Monitor does when an alert clears. Waiting for intake's note on the ticket...")
    noted = wait_for(lambda: alert_noted(sentinel, tracking, before), arguments.timeout_minutes, f"the note on ticket {number}", sleep=sleep)
    if noted.get("state") != "open":
        raise Failed(f"The ticket Logic App answered the note on ticket {number} with the ticket {noted.get('state') or 'in no state'}: intake leaves an alert's ticket open.")
    out(f"Ticket {noted.get('ticketNumber', number)} has the note that the alert resolved, and is open for a person to close.")
    if delivered:
        out(f"PASS: the test alert reached intake, which found ticket {delivered}; the alert under a new id raised ticket {number}, and resolving it added the note and left the ticket open.")
    else:
        out(f"PASS: the test alert {'raised' if ticket.get('created') else 'found'} ticket {number}, and resolving the alert added the note and left the ticket open.")
    return noted.get("ticketNumber", number)


def describe(run):
    text = f"The {run['workflow']} run that started at {clock(run['start'])} ended {run['status']}"
    return f"{text} ({run['error']})" if run["error"] else text


def overlap(runs):
    """The longest time, in seconds, any two of these runs were both running, or 0 when none were.
    A run that gives no start or no end is left out."""
    spans = []
    for run in runs:
        try:
            spans.append((datetime.datetime.fromisoformat(run["start"]), datetime.datetime.fromisoformat(run["end"])))
        except (KeyError, TypeError, ValueError):
            continue
    shared = [
        (min(first[1], second[1]) - max(first[0], second[0])).total_seconds()
        for index, first in enumerate(spans) for second in spans[index + 1:]
    ]
    return max([0.0, *shared])


def clock(value):
    """HH:MM:SS from an ISO 8601 time, or the value itself if it is not one."""
    match = re.search(r"T(\d{2}:\d{2}:\d{2})", value or "")
    return match.group(1) if match else (value or "")


def wait_for(check, minutes, what, sleep=None, now=None, every=15):
    sleep = sleep or time.sleep
    now = now or time.monotonic
    deadline = now() + minutes * 60
    while True:
        result = check()
        if result is not None:
            return result
        if now() >= deadline:
            raise Failed(f"Gave up after {minutes} minutes waiting for {what}.")
        sleep(every)


def print_trace(sentinel, incident):
    p = incident["properties"]
    print(f"Incident {p.get('incidentNumber')}: {p.get('title')}")
    classification = f" ({p['classification']})" if p.get("classification") else ""
    print(f"  {p.get('status')}{classification}, severity {p.get('severity')}, raised {p.get('createdTimeUtc', '')[:19]} UTC by {p.get('providerName')}")
    print(f"  correlation id {incident['name']}")
    print()
    runs = sentinel.runs(incident["name"])
    print("Logic App runs that carried its correlation id:")
    for run in runs:
        print(f"  {clock(run['start'])}  {run['workflow']:<22} {run['status']}{('  ' + run['error'][:120]) if run['error'] else ''}")
    if not runs:
        print("  none")
    print()
    comments = sentinel.comments(incident)
    print("Comments:")
    for comment in comments:
        print(f"  {clock(comment['time'])}  {comment['message'][:400]}")
    if not comments:
        print("  none")
    print()
    rows = sentinel.rows(incident["name"])
    print("Rows in SocIncidents_CL (they arrive a few minutes after the runs):")
    for row in rows:
        ticket = f" {row['TicketNumber']}" if row.get("TicketNumber") else ""
        print(f"  {clock(row.get('TimeGenerated'))}  {row.get('Stage', ''):<11} {row.get('Decision') or '':<10}{ticket}  {(row.get('Detail') or '')[:120]}")
    if not rows:
        print("  none yet")


def print_rows(rows):
    if not rows:
        print("No rows.")
        return
    columns = list(rows[0])
    shown = [[("" if row[c] is None else str(row[c]))[:60] for c in columns] for row in rows]
    widths = [max(len(c), *(len(r[i]) for r in shown)) for i, c in enumerate(columns)]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    for r in shown:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths)))
    print(f"{len(rows)} row(s).")


def do_raise(sentinel, arguments, out=print):
    description = None if arguments.no_description else arguments.description
    created = sentinel.raise_incident(arguments.title, description, arguments.severity, arguments.responder)
    number = created["properties"].get("incidentNumber")
    route = f", labelled route:{arguments.responder}" if arguments.responder else ""
    out(f"Raised incident {number} ({arguments.severity}{route}) in {sentinel.estate.workspace}. Correlation id {created['name']}.")
    return created


def follow_open(sentinel, incident, minutes, out=print, sleep=None):
    number = incident["properties"].get("incidentNumber")
    out(f"Waiting for incident {number}'s ticket...")
    ticket = wait_for(lambda: opened(sentinel, incident), minutes, f"incident {number}'s ticket", sleep=sleep)
    out(f"Ticket {ticket['number']} ({ticket['system']}) is open: {ticket['url']}")
    return ticket


def do_close(sentinel, incident, arguments, out=print):
    reason = classification_reason(arguments.classification, arguments.reason)
    before = {run["id"] for run in sentinel.runs(incident["name"])}
    sentinel.close_incident(incident, arguments.classification, reason, arguments.comment)
    out(f"Closed incident {incident['properties'].get('incidentNumber')} as {arguments.classification}{(' (' + reason + ')') if reason else ''}.")
    return before


def do_delete(sentinel, incident, out=print):
    """Deletes a test incident, and no other: an incident is the SOC's record, and Sentinel does not
    bring one back."""
    number = incident["properties"].get("incidentNumber")
    if not (incident["properties"].get("title") or "").startswith(TEST_MARK):
        raise Failed(f'Incident {number} is not a test incident (its title does not start "{TEST_MARK}"), so it is left alone.')
    sentinel.delete_incident(incident)
    out(
        f"Deleted incident {number}. Sentinel keeps a last row for it in SecurityIncident with the status Deleted and runs "
        "nothing on it again. Once that row has arrived and the sweep's waiting period has passed, the sweep has its "
        "ticket, if it has an open one, told once that the incident is gone. The ticket is left open: close it by hand."
    )


def follow_close(sentinel, incident, before, minutes, out=print, sleep=None):
    number = incident["properties"].get("incidentNumber")
    out(f"Waiting for incident {number}'s ticket to close...")
    runs = wait_for(lambda: closed(sentinel, incident, before), minutes, f"incident {number}'s ticket to close", sleep=sleep)
    # The runs show that the ticket system was asked and answered. Whether it closed the ticket or
    # held the close is in the row the run wrote, which confirm_close reads.
    out("The ticket was asked to close: " + ", ".join(f"{run['workflow']} {run['status']}" for run in runs) + ".")
    return runs


def close_rows(sentinel, incident):
    """The incident's rows that record a close: closed, or held when the ticket system would not close the ticket."""
    return [row for row in sentinel.rows(incident["name"]) if row.get("Stage") in ("closed", "held")]


def confirm_close(sentinel, incident, already, minutes, out=print, sleep=None):
    """Waits for the row that records a close and says which it was. already is how many such rows
    the incident had before the close. A held close fails: the incident is closed and its ticket is not."""
    number = incident["properties"].get("incidentNumber")
    out("Waiting for the row in SocIncidents_CL that records it (rows arrive a few minutes after the runs)...")

    def arrived():
        rows = close_rows(sentinel, incident)
        return rows[-1] if len(rows) > already else None

    row = wait_for(arrived, minutes, f"the row that records the close of incident {number}'s ticket", sleep=sleep)
    if row.get("Stage") == "held":
        raise Failed(held_reason(row))
    out(f"Ticket {row.get('TicketNumber') or '(not named)'} is closed.")
    return row


def e2e(sentinel, arguments, out=print, sleep=None):
    incident = do_raise(sentinel, arguments, out)
    number = incident["properties"].get("incidentNumber")
    try:
        follow_open(sentinel, incident, arguments.timeout_minutes, out, sleep)
    except Failed:
        out(f"Incident {number} is left open, so what happened can be seen: just incident-trace {number}.")
        raise
    close = argparse.Namespace(classification="BenignPositive", reason=None, comment="Closed by the end-to-end test.")
    before = do_close(sentinel, incident, close, out)
    follow_close(sentinel, incident, before, arguments.timeout_minutes, out, sleep)
    out("Waiting for the rows in SocIncidents_CL that record both (they arrive a few minutes after the runs)...")
    rows = wait_for(
        lambda: recorded(sentinel, incident, ("opened", "closed"), held_fails=True), arguments.timeout_minutes,
        f"incident {number}'s opened and closed rows", sleep=sleep,
    )
    out("Rows: " + ", ".join(row.get("Stage", "") for row in rows) + ".")
    out(f"PASS: incident {number} opened its ticket and closed it, and both are recorded.")


def rehearsal_room(times, now):
    """When a rehearsal rule that has raised these alerts has room for a rehearsal's two, or None if
    it has room now. The rule stops at its limit, counted over the hours before each run."""
    over = len(times) - (REHEARSAL_LIMIT - 2)
    if over <= 0:
        return None
    leaves = datetime.datetime.fromisoformat(times[over - 1]) + datetime.timedelta(hours=REHEARSAL_HOURS)
    return max(leaves, now)


def check_route(sentinel, incident, responder, runs=None):
    """Stops unless the incident went to this responder, and says which part did not happen."""
    runs = sentinel.runs(incident["name"]) if runs is None else runs
    took = sorted({run["workflow"] for run in runs if run["workflow"].startswith("responder-")})
    if took == [f"responder-{responder}"]:
        return
    number = incident["properties"].get("incidentNumber")
    labels = labels_of(sentinel.read_incident(incident))
    went = " and ".join(took) if took else "no responder"
    if responder != "default" and f"route:{responder}" not in labels:
        raise Failed(
            f"Incident {number} went to {went}, not responder-{responder}: it does not carry the tag route:{responder}. "
            "The automation rule that tags a rehearsal incident did not run on it: look for it in the workspace's automation rules."
        )
    if f"responder-{responder}" not in sentinel.workflows_by_name():
        raise Failed(f"Incident {number} went to {went}: this SOAR has no responder-{responder}, so a tag that names it falls to the default responder.")
    raise Failed(
        f"Incident {number} went to {went}, not responder-{responder}, though it carries the tag now. The dispatcher was "
        "given the incident before the tag was on it: the tagging rule has to run before the ticket automation "
        "(rehearsal_automation_rule_order in 02-content lower than automation_rule_order in the SOAR stack)."
    )


def check_alone(sentinel, incident, rule, responder):
    """Stops when Microsoft Defender has merged the rehearsal's incident with another's. In a
    workspace that is in the Defender portal, alerts that share an entity are put in one incident
    whichever rule raised them, and the rehearsals share their made-up account and device. Such an
    incident went to whichever responder its first alert named, so it rehearses nothing."""
    latest = sentinel.read_incident(incident)
    number = latest["properties"].get("incidentNumber")
    others = [related for related in latest["properties"].get("relatedAnalyticRuleIds") or [] if related.lower() != rule["id"].lower()]
    if "Redirected" in labels_of(latest):
        what = f"Microsoft Defender merged incident {number} into another incident"
    elif others:
        what = f"Incident {number} holds the alerts of {len(others)} other rule{'s' if len(others) > 1 else ''} as well: Microsoft Defender merged them"
    else:
        return
    raise Failed(
        f"{what}, so it is not a rehearsal of responder-{responder} alone. A rehearsal rule is kept out of Defender's "
        f"correlation by {UNCORRELATED} at the start of its description, which stacks/02-content gives it: apply that stack, "
        "or put the tag back on the rule, and close the incident before the next rehearsal."
    )


def defender_made(incident):
    """Whether Microsoft Defender made the incident, under either name it gives itself."""
    return (incident["properties"].get("providerName") or "").lower() in DEFENDER_MADE


def taken_over(sentinel, incident, rule, since):
    """The incident Microsoft Defender opened for the rule's next alert, when Microsoft Sentinel made
    this one; else None. A new workspace is connected to the Defender portal some minutes after it is
    created. An alert raised before then becomes an incident Sentinel makes. Defender makes every
    incident after that and adds nothing to one it did not make, so the rule's next alert opens a
    second incident and the first never gets its second alert."""
    if defender_made(incident):
        return None
    later = [
        found for found in sentinel.incidents_of_rule(rule["id"], since)
        if found["name"] != incident["name"] and defender_made(found)
    ]
    return later[0] if later else None


def arrived(sentinel, incident, rule, responder, minutes, out=print, sleep=None):
    """Follows a rehearsal's incident to its ticket and checks it went to its responder, alone and
    tagged. Returns the ticket."""
    number = incident["properties"].get("incidentNumber")
    out(f"Incident {number}: {incident['properties'].get('title')}")
    ticket = follow_open(sentinel, incident, minutes, out, sleep)
    check_alone(sentinel, incident, rule, responder)
    check_route(sentinel, incident, responder)
    if REHEARSAL_LABEL not in labels_of(sentinel.read_incident(incident)):
        raise Failed(f"Incident {number} went to responder-{responder} but does not carry the tag {REHEARSAL_LABEL}, which the same automation rule adds.")
    out(f"It went to responder-{responder}.")
    return ticket


def rehearse(sentinel, responder, arguments, out=print, sleep=None, rules=None, now=None):
    """One responder's rehearsal. Returns what happened, in a line."""
    rules = sentinel.rehearsal_rules() if rules is None else rules
    if responder not in rules:
        have = ", ".join(sorted(rules)) or "none"
        raise Failed(
            f"{sentinel.estate.workspace} has no rehearsal rule for {responder} (it has: {have}). "
            "Name the responder in rehearsal_rules and apply stacks/02-content."
        )
    rule = rules[responder]
    minutes = arguments.timeout_minutes
    now = now or (lambda: datetime.datetime.now(datetime.UTC))

    room = rehearsal_room(sentinel.rehearsal_alerts(responder), now())
    if room is not None:
        raise Failed(
            f"The {responder} rehearsal rule has raised too many alerts in the last {REHEARSAL_HOURS} hours for another rehearsal: "
            f"it raises no more once it counts {REHEARSAL_LIMIT}, so that a rule left on cannot flood the ticket system, and a rehearsal needs two. "
            f"It has room again at {room.strftime('%H:%M')} UTC."
        )
    earlier = sentinel.incidents_of_rule(rule["id"], utc(seconds_ago=REHEARSAL_GROUPING_HOURS * 3600), open_only=True)
    if earlier:
        number = earlier[-1]["properties"].get("incidentNumber")
        raise Failed(
            f"Incident {number}, from an earlier {responder} rehearsal, is still open, and this rehearsal's alerts would join it "
            f"and raise no incident of their own. Close it first: just incident-close {number}."
        )

    # A minute's grace, in case this machine's clock is ahead of Azure's.
    since = utc(seconds_ago=60)
    sentinel.switch_rule(rule, True)
    out(f"Turned on the rule \"{rule['properties']['displayName']}\". Waiting for its incident: a rule's first alert can take ten minutes...")
    incident = None
    set_aside = ""
    try:
        incident = wait_for(
            lambda: (sentinel.incidents_of_rule(rule["id"], since) or [None])[0], minutes,
            f"the {responder} rehearsal rule to raise an incident", sleep=sleep,
        )
        number = incident["properties"].get("incidentNumber")
        ticket = arrived(sentinel, incident, rule, responder, minutes, out, sleep)
        joined = ""
        if not arguments.one_alert:
            before = {run["id"] for run in sentinel.runs(incident["name"])}
            out("Waiting for the rule's next alert to join the incident (the rule runs every five minutes)...")
            first = incident
            incident = wait_for(
                lambda: first if alerts_on(sentinel, first, 2) else taken_over(sentinel, first, rule, since),
                minutes, f"a second alert to join incident {number}", sleep=sleep,
            )
            if incident["name"] != first["name"]:
                number = incident["properties"].get("incidentNumber")
                first_number = first["properties"].get("incidentNumber")
                out(
                    f"Microsoft Sentinel made incident {first_number}, and Microsoft Defender opened incident {number} for the rule's next alert. "
                    "The workspace was connected to the Defender portal between the two, and Defender adds nothing to an incident it did not make. "
                    f"Closing incident {first_number} and carrying on with incident {number}."
                )
                aside = argparse.Namespace(classification="BenignPositive", reason=None, comment="Closed by the rehearsal: Microsoft Defender opened another incident for the rule's next alert.")
                follow_close(sentinel, first, do_close(sentinel, first, aside, out), minutes, out, sleep)
                set_aside = f"; incident {first_number}, which Microsoft Sentinel made before the workspace was in the Defender portal, was closed with its ticket"
                ticket = arrived(sentinel, incident, rule, responder, minutes, out, sleep)
                before = {run["id"] for run in sentinel.runs(incident["name"])}
                have = alerts_on(sentinel, incident, 0) or 0
                out(f"Waiting for the rule's next alert to join incident {number}...")
                wait_for(lambda: alerts_on(sentinel, incident, have + 1), minutes, f"another alert to join incident {number}", sleep=sleep)
            check_alone(sentinel, incident, rule, responder)
            out("A second alert joined. Waiting for the ticket to be told of it...")
            wait_for(lambda: told(sentinel, incident, before, "of the second alert"), minutes, f"ticket {ticket['number']} to be told of the second alert", sleep=sleep)
            joined = ", was told of a second alert"
    except Failed as failed:
        left = f" Incident {incident['properties'].get('incidentNumber')} is left open, so what happened can be seen: close it before the next rehearsal." if incident else ""
        raise Failed(f"{failed}{left}{switch_off(sentinel, rule, out)}", status=failed.status) from failed
    still_on = switch_off(sentinel, rule, out)
    if still_on:
        raise Failed(f"The rehearsal went as it should, but its rule could not be turned off.{still_on}")
    if arguments.keep_open:
        out(f"Incident {number} and ticket {ticket['number']} are left open, as asked. Close the incident before the next rehearsal.")
        return f"incident {number} went to responder-{responder} and opened ticket {ticket['number']}{joined}; both are left open{set_aside}"
    close = argparse.Namespace(classification="BenignPositive", reason=None, comment="Closed by the rehearsal: every value in this incident was made up.")
    before = do_close(sentinel, incident, close, out)
    follow_close(sentinel, incident, before, minutes, out, sleep)
    stages = ("opened", "closed") if arguments.one_alert else ("opened", "noted", "closed")
    out("Waiting for the rows in SocIncidents_CL that record it (they arrive a few minutes after the runs)...")
    rows = wait_for(lambda: recorded(sentinel, incident, stages), minutes, f"incident {number}'s rows", sleep=sleep)
    wrong = sorted({row.get("Responder") for row in rows if row.get("Stage") == "opened" and row.get("Responder") != responder})
    if wrong:
        raise Failed(f"Incident {number}'s opened row names the responder {wrong[0]}, not {responder}.")
    return f"incident {number} went to responder-{responder}, opened ticket {ticket['number']}{joined} and closed it{set_aside}"


def switch_off(sentinel, rule, out=print):
    """Turns a rehearsal rule off. Returns nothing when it is off, and what to do when it is not."""
    try:
        sentinel.switch_rule(rule, False)
    except Failed as failed:
        return (
            f" THE RULE IS STILL ON ({failed}). Turn \"{rule['properties']['displayName']}\" off in Microsoft Sentinel, "
            "or apply stacks/02-content, which turns it off. Left on, it raises a few alerts every two hours."
        )
    out("Turned the rule off again.")
    return ""


def together(tasks, out=print):
    """Runs named tasks at the same time. Each is given a way to say things that puts its name
    first, and ends as PASS with what it returned, SKIP with why it was not run, or FAIL with what
    stopped it. One task's failure, or a fault in it, does not stop the others."""
    lock = threading.Lock()

    def say_as(name):
        def say(line):
            with lock:
                out(f"[{name}] {line}")
        return say

    def one(name, task):
        say = say_as(name)
        try:
            result = ("PASS", task(say) or "")
        except Skipped as skipped:
            result = ("SKIP", str(skipped))
        except Failed as failed:
            result = ("FAIL", str(failed))
        except Exception as fault:  # noqa: BLE001  (a fault in one task is reported as its failure)
            result = ("FAIL", f"{type(fault).__name__}: {fault}")
        say(f"{result[0]}: {result[1]}" if result[1] else result[0])
        return result

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
        waiting = {name: pool.submit(one, name, task) for name, task in tasks.items()}
        return {name: future.result() for name, future in waiting.items()}


def summary(results, out=print):
    """Prints how each task ended, and returns 1 if any failed."""
    width = max((len(name) for name in results), default=0)
    out("")
    for name, (result, detail) in results.items():
        out(f"{name.ljust(width)}  {result}  {detail}")
    counts = {word: sum(1 for result, _ in results.values() if result == word) for word in ("PASS", "FAIL", "SKIP")}
    out(f"{counts['PASS']} passed, {counts['FAIL']} failed, {counts['SKIP']} not run.")
    return 1 if counts["FAIL"] else 0


def rehearsals(sentinel, arguments, out=print, sleep=None):
    """The rehearsals asked for: one on its own, or several at the same time. Returns the exit code."""
    rules = sentinel.rehearsal_rules()
    responders = sorted(rules) if arguments.responders == ["all"] else list(dict.fromkeys(arguments.responders))
    if not responders:
        raise Failed(f"{sentinel.estate.workspace} has no rehearsal rules. Name responders in rehearsal_rules and apply stacks/02-content.")
    if len(responders) == 1:
        out(f"PASS: {rehearse(sentinel, responders[0], arguments, out, sleep, rules)}.")
        return 0
    tasks = {responder: (lambda say, responder=responder: rehearse(sentinel, responder, arguments, say, sleep, rules)) for responder in responders}
    return summary(together(tasks, out), out)


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--environment", default=os.environ.get("TF_WORKSPACE") or "dev", help="the environment, which is the Terraform workspace (default: TF_WORKSPACE, else dev)")
    commands = parser.add_subparsers(dest="command", required=True)

    def test_incident_options(command):
        command.add_argument("--severity", default="Low", choices=SEVERITIES, help="the test incident's severity (default: Low)")
        command.add_argument("--responder", help="send the test incident to this responder, by the label route:<responder>")
        command.add_argument("--title", default=TEST_TITLE, help=f'the test incident\'s title (start it "{TEST_MARK}" if delete is to take it)')
        command.add_argument("--description", default=TEST_DESCRIPTION, help="the test incident's description")
        command.add_argument("--no-description", action="store_true", help="give the test incident no description at all, as some incidents have none")
        command.add_argument("--timeout-minutes", type=int, default=15, help="how long to wait for each step (default: 15)")

    raising = commands.add_parser("raise", help="create a test incident, which raises a real ticket")
    test_incident_options(raising)
    raising.add_argument("--wait", action="store_true", help="follow it until its ticket is open")

    closing = commands.add_parser("close", help="close an incident, which closes its ticket")
    closing.add_argument("number", type=int)
    closing.add_argument("--classification", default="BenignPositive", choices=sorted(CLASSIFICATIONS))
    closing.add_argument("--reason", help="the classification's reason (default: the usual one for the classification)")
    closing.add_argument("--comment", default="Closed by hand.", help="the closing comment, which the ticket's close notes carry")
    closing.add_argument("--wait", action="store_true", help="follow it until the ticket is closed")
    closing.add_argument("--timeout-minutes", type=int, default=15)

    deleting = commands.add_parser("delete", help="delete a test incident, to see what is done about an incident Sentinel no longer has")
    deleting.add_argument("number", type=int)

    tracing = commands.add_parser("trace", help="show what happened to an incident (reads only)")
    tracing.add_argument("number", type=int)

    proving = commands.add_parser("e2e", help="raise a test incident, wait for its ticket, close it, wait for the ticket to close")
    test_incident_options(proving)

    alerting = commands.add_parser("alert", help="send the health action group's test alert to intake, and once its ticket is closed the same alert under a new id; resolve it and wait for intake's note on the ticket")
    alerting.add_argument("--timeout-minutes", type=int, default=15, help="how long to wait for each step (default: 15)")

    rehearsing = commands.add_parser("rehearse", help="turn a responder's rehearsal rule on, follow its incident to a ticket and through a second alert, turn the rule off and close the incident")
    rehearsing.add_argument("responders", nargs="+", metavar="RESPONDER", help="the responders to rehearse, or all for every one the workspace has a rule for")
    rehearsing.add_argument("--timeout-minutes", type=int, default=30, help="how long to wait for each step (default: 30)")
    rehearsing.add_argument("--one-alert", action="store_true", help="do not wait for the rule's second alert to join the incident")
    rehearsing.add_argument("--keep-open", action="store_true", help="leave the incident and its ticket open at the end")

    querying = commands.add_parser("query", help="run a KQL file in the workspace (reads only)")
    querying.add_argument("file", type=pathlib.Path)
    querying.add_argument("--timespan", help="an ISO 8601 duration the query is limited to, such as PT2H (default: the query's own)")

    arguments = parser.parse_args(argv)
    if not re.match(r"^[a-z0-9]+$", arguments.environment):
        parser.error("--environment must be a Terraform workspace name, such as dev")
    if getattr(arguments, "responder", None) and not RESPONDER_KEY.match(arguments.responder):
        parser.error("--responder must be a responder's key, such as identity")
    if getattr(arguments, "responder", None) == "skipped" and (arguments.command == "e2e" or getattr(arguments, "wait", False)):
        parser.error("--responder skipped leaves the incident without a ticket, by design, so there is none to wait for: raise it without --wait, or run the suite's skipped scenario (just suite --only skipped)")
    for responder in getattr(arguments, "responders", None) or []:
        if not RESPONDER_KEY.match(responder):
            parser.error("a responder to rehearse must be a responder's key, such as identity, or all")
    if "all" in (getattr(arguments, "responders", None) or []) and len(arguments.responders) > 1:
        parser.error("all rehearses every responder: name it alone")
    return arguments


def show_progress(stream=None):
    """Has each line shown as it is written, even when the output goes to a file or through a pipe.

    A run takes minutes, and Python otherwise keeps what it writes to a pipe until the run ends, so
    whoever follows a log would see nothing until it was over.
    """
    stream = stream or sys.stdout
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(line_buffering=True)


def main(argv=None, azure=None):
    arguments = parse(sys.argv[1:] if argv is None else argv)
    sentinel = Sentinel(azure or Azure(), Estate(arguments.environment, read_brand()))
    try:
        if arguments.command == "raise":
            incident = do_raise(sentinel, arguments)
            if arguments.wait:
                follow_open(sentinel, incident, arguments.timeout_minutes)
            else:
                print(f"just incident-trace {incident['properties'].get('incidentNumber')} follows it.")
        elif arguments.command == "close":
            incident = sentinel.incident(arguments.number)
            if incident["properties"].get("status") == "Closed":
                raise Failed(f"Incident {arguments.number} is already closed.")
            ticket = ticket_from(sentinel.comments(incident))
            already = len(close_rows(sentinel, incident)) if arguments.wait and ticket else 0
            before = do_close(sentinel, incident, arguments)
            if arguments.wait and ticket is None:
                # An incident no ticket was raised for, by design or because none was raised yet.
                print(f"No comment on incident {arguments.number} names a ticket, so there is none to wait for.")
            elif arguments.wait:
                follow_close(sentinel, incident, before, arguments.timeout_minutes)
                confirm_close(sentinel, incident, already, arguments.timeout_minutes)
        elif arguments.command == "delete":
            do_delete(sentinel, sentinel.incident(arguments.number))
        elif arguments.command == "trace":
            print_trace(sentinel, sentinel.incident(arguments.number))
        elif arguments.command == "e2e":
            e2e(sentinel, arguments)
        elif arguments.command == "alert":
            alert_e2e(sentinel, arguments)
        elif arguments.command == "rehearse":
            return rehearsals(sentinel, arguments)
        elif arguments.command == "query":
            print_rows(sentinel.run_query(arguments.file.read_text(encoding="utf-8"), arguments.timespan))
    except Failed as failed:
        print(f"FAIL: {failed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    show_progress()
    sys.exit(main())
