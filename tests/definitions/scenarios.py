#!/usr/bin/env python3
"""Run the SOAR's Logic App definitions offline, one scenario at a time.

Each scenario gives a rendered definition a trigger and a made-up answer for every call it makes to
another service, runs it with `ldo-go logicapp eval`, and checks what the run did: which way it
went, what it sent, and what it wrote to the incident table. Nothing here reaches Azure or a ticket
system.

Render first (`python3 scripts/render_definitions.py`), then:

    python3 tests/definitions/scenarios.py [--ldo-go PATH] [--only TEXT] [--hosting standard|standard-entra]

With `--hosting standard` the same scenarios run the same workflows as Logic App Standard hosts
them (build/standard). There a call to another Logic App is two steps, and the first, which reads
the callee's address, is given a made-up address here. With `--hosting standard-entra` they run the
Standard render in which such a call is one step that carries a Microsoft Entra ID token
(build/standard-entra). Nothing else about a scenario changes, so a scenario that passes on one and
fails on another has found a difference the rewrite made.

Scenarios marked `exit` run a workflow's failure exit, which reads how every step ended, including
steps in a branch the run never took. They are skipped, and reported as skipped, when the ldo-go in
use cannot model that (it is checked once, with a three action workflow, before the scenarios run).

Azure checks a body against a Request trigger's schema before a run starts, and the offline run
does not. So each scenario is also held to the schemas here: its own trigger body has to fit its
workflow's trigger schema, unless the scenario says it goes past the trigger on purpose
(`fits=False`), and every body a run sends to another Logic App has to fit that Logic App's trigger
schema. A caller and the Logic App it calls are written apart, and this is where they are held to
each other.

The incident table is held to in the same way. A data collection rule drops a column its table
does not have, and says nothing, so every row every scenario writes is checked against the columns
stacks/01-platform declares: no column the table lacks, no value of the wrong type, and every
column there but a number or a time the row has no value for.
"""

import argparse
import copy
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
# Which render the scenarios run. It is read here and not in main, because some scenarios read a
# rendered definition as they are listed.
_hosting = argparse.ArgumentParser(add_help=False)
_hosting.add_argument("--hosting", choices=("consumption", "standard", "standard-entra"), default="consumption")
HOSTING = _hosting.parse_known_args()[0].hosting
STANDARD = HOSTING in ("standard", "standard-entra")
# Standard, with each call between apps carrying a Microsoft Entra ID token and no signed address.
ENTRA = HOSTING == "standard-entra"
BUILD = ROOT / "build" / HOSTING if STANDARD else ROOT / "build"
DEFINITIONS = BUILD / "definitions"
PARAMETERS = BUILD / "parameters"
# The names the checks are written with, and the names the render in use gives.
CONSUMPTION_PREFIX = "logic-ldo-uks-dev-"
PREFIX = "logic-ldo-uks-dev-ent-" if ENTRA else "logic-ldo-uks-dev-std-" if STANDARD else CONSUMPTION_PREFIX
# On Standard, the step that reads the address of the Logic App the next step calls. A call that
# carries a Microsoft Entra ID token has no such step.
ADDRESS_STEP = "HTTP_-_Callback_URL_for_"
# What a call that carries a Microsoft Entra ID token posts to: the callee's own host name, then
# its workflow and trigger.
INVOKE_URI = re.compile(r"https://(?P<app>[^./]+)\.[^/]+/api/(?P<workflow>[^/]+)/triggers/[^/]+/invoke")
# The made-up signature each made-up address carries, to find wherever a run puts it.
SIGNATURE = "made-up-signature-0f1e2d3c"
# How the id Microsoft Sentinel runs the dispatcher by ends: the Logic App's on Consumption, and on
# Standard the app's and then its one workflow's.
DISPATCHER_PLAYBOOK = (
    f"Microsoft.Web/sites/{PREFIX}dispatcher/workflows/{PREFIX}dispatcher" if STANDARD else f"Microsoft.Logic/workflows/{PREFIX}dispatcher"
)
NOW = "2026-01-10T00:00:05Z"

CID = "11111111-2222-3333-4444-555555555555"
WORKSPACE = "99999999-8888-7777-6666-555555555555"
ARM = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-dev-001"
    "/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-dev-001"
    f"/providers/Microsoft.SecurityInsights/Incidents/{CID}"
)
PRODUCT = "Azure Active Directory Identity Protection"
# The tenant the offline render gives the Logic Apps (modules/soar/workflows/render).
TENANT = "00000000-0000-0000-0000-000000000000"
# The incident's link in the Defender portal. Microsoft documents it in additionalData
# (IncidentAdditionalData in the Microsoft Sentinel REST API), and the API gives it there, but what
# Sentinel handed a playbook from a workspace in that portal came without it: it names who provides
# the incident and the Defender incident id, as below. So the Logic Apps build the link from those
# and the tenant, in the form the API gives, and use one a payload does carry as it stands.
DEFENDER = f"https://security.microsoft.com/incident2/7001/overview?tid={TENANT}"
SUPPLIED = "https://security.microsoft.com/incidents/7001?tid=given-by-sentinel"
INCIDENT = {
    "id": ARM,
    "name": CID,
    "type": "Microsoft.SecurityInsights/Incidents",
    "properties": {
        "title": 'Unfamiliar sign-in properties for "alex"',
        "description": "A sign-in from an unfamiliar location.",
        "severity": "High",
        "status": "New",
        "incidentNumber": 42,
        "createdTimeUtc": "2026-01-09T22:00:00Z",
        "providerName": "Microsoft XDR",
        "providerIncidentId": "7001",
        "incidentUrl": "https://portal.azure.com/#asset/Microsoft_Azure_Security_Insights/Incident" + ARM,
        "owner": {"objectId": None, "email": None, "assignedTo": None, "userPrincipalName": None},
        "labels": [],
        "additionalData": {"alertsCount": 2, "alertProductNames": [PRODUCT], "tactics": ["InitialAccess"]},
        "alerts": [
            {"properties": {"alertDisplayName": "Unfamiliar sign-in properties", "severity": "High", "productName": PRODUCT, "timeGenerated": "2026-01-09T21:58:00Z"}},
            {"properties": {"alertDisplayName": "Atypical travel", "severity": "Medium", "productName": PRODUCT, "timeGenerated": "2026-01-09T21:59:00Z"}},
        ],
        "relatedEntities": [
            {"kind": "Account", "properties": {"accountName": "alex", "upnSuffix": "example.com", "aadUserId": "aaaaaaaa-0000-0000-0000-000000000001", "friendlyName": "alex"}},
            {"kind": "Ip", "properties": {"address": "203.0.113.7", "friendlyName": "203.0.113.7"}},
            {"kind": "Url", "properties": {"url": "http://bad.example.net/login", "friendlyName": "http://bad.example.net/login"}},
            {"kind": "Host", "properties": {"hostName": "pc01", "dnsDomain": "example.com", "friendlyName": "pc01"}},
        ],
    },
}
WEBHOOK = {"objectSchemaType": "Incident", "objectEventType": "Create", "workspaceId": WORKSPACE, "object": INCIDENT}
ETAG = "W/\"datetime'2026-01-09T23%3A00%3A00.0000000Z'\""
ENVELOPE = {"correlationId": CID, "incidentArmId": ARM, "workspaceId": WORKSPACE, "ledgerEtag": ETAG, "decision": "open", "responder": "identity", "incident": INCIDENT}
TICKET = {
    "ticketSystem": "servicenow",
    "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b",
    "ticketNumber": "SIR0010042",
    "ticketUrl": "https://example.service-now.com/nav_to.do?uri=%2Fsn_si_incident.do%3Fsys_id%3D9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b",
    "state": "open",
    "created": True,
}


def ok(code=200, body=None):
    """A call that succeeded."""
    return {"status": "Succeeded", "outputs": {"statusCode": code, **({"body": body} if body is not None else {})}}


def refused(code, body=None):
    """A call the other side refused."""
    return {"status": "Failed", "code": str(code), "outputs": {"statusCode": code, **({"body": body} if body is not None else {})}}


def rows(*found):
    """A ledger query's answer."""
    return ok(200, {"value": list(found)})


def row(etag='W/"e1"', **properties):
    """One ledger row."""
    return {"odata.etag": etag, "PartitionKey": WORKSPACE, "RowKey": CID, **properties}


def webhook(**properties):
    changed = copy.deepcopy(WEBHOOK)
    changed["object"]["properties"].update(properties)
    return changed


def envelope(**properties):
    changed = copy.deepcopy(ENVELOPE)
    changed["incident"]["properties"].update(properties)
    return changed


def without(trigger, *names):
    """The trigger with incident properties taken away, as a sparse incident has them."""
    changed = copy.deepcopy(trigger)
    properties = (changed.get("object") or changed["incident"])["properties"]
    for name in names:
        properties.pop(name, None)
    properties["additionalData"] = {}
    return changed


class Run:
    """What one offline run did."""

    def __init__(self, steps, verdict):
        self.steps = {step["action"].split("/")[-1]: step for step in steps}
        self.listed = steps
        self.verdict = verdict

    @staticmethod
    def _value(found):
        if isinstance(found, str) and found[:1] in "[{":
            try:
                return json.loads(found)
            except ValueError:
                return found
        return found

    def status(self, name):
        return self.steps[name]["status"] if name in self.steps else "not reached"

    def gave(self, name):
        """What an action produced."""
        found = self._value(self.steps[name]["outputs"])
        return found["body"] if isinstance(found, dict) and set(found) == {"body"} else found

    def sent(self, name):
        """What an action was given."""
        return self._value(self.steps[name]["inputs"])

    def body(self, name):
        sent = self.sent(name)
        return sent.get("body") if isinstance(sent, dict) else sent

    def each(self, name):
        """What an action was given every time it ran: once for each turn of a loop."""
        return [self._value(step["inputs"]) for step in self.listed if step["action"].split("/")[-1] == name]


SCENARIOS = []


LEASE_UNTIL = "2026-01-10T00:15:05.0000000Z"
LEASED_ETAG = 'W/"leased"'
# The write by which a run that fails gives its lease back, in sync's failure exit.
RELEASE = "HTTP_-_Release_lease_failed"


def leased(mocks):
    """Sync takes its incident's ledger row for itself before it does anything else. Unless a scenario
    says how that goes, the row is free, the write that takes it is accepted, and the read-back shows
    this run holding it, with the row version that write gave it. A run that fails gives the lease
    back, and unless a scenario says how that goes, the ledger accepts that write too."""
    read = mocks.get("HTTP_-_Read_ledger_row")
    found = ((read.get("outputs") or {}).get("body") or {}).get("value") if isinstance(read, dict) else None
    lease = {}
    if "HTTP_-_Take_sync_lease" not in mocks:
        lease["HTTP_-_Take_sync_lease"] = ok(204)
    if "HTTP_-_Confirm_sync_lease" not in mocks and found:
        lease["HTTP_-_Confirm_sync_lease"] = rows({**found[0], "odata.etag": LEASED_ETAG, "SyncLeaseRun": "offline", "SyncLeaseUntil": LEASE_UNTIL})
    if RELEASE not in mocks:
        lease[RELEASE] = ok(204)
    return {**lease, **mocks}


# A call that got no answer in time, and the ledger's refusal of a write that carries a row version
# the row no longer has.
TIMED_OUT = {"status": "TimedOut", "code": "ActionTimedOut", "error": {"code": "ActionTimedOut", "message": "The action timed out."}}
NOT_THIS_VERSION = refused(412, {"odata.error": {"code": "UpdateConditionNotSatisfied"}})


def given_back(run):
    """True when a run that failed gave its lease back: the write went, carried the row version read
    under the lease, and changed nothing else on the row."""
    if run.status(RELEASE) != "Succeeded":
        return f"{RELEASE} ended {run.status(RELEASE)}"
    return same((run.sent(RELEASE)["headers"]["If-Match"], sorted(run.body(RELEASE)), run.body(RELEASE)["SyncLeaseUntil"]), (LEASED_ETAG, ["LastTouched", "SyncLeaseUntil"], ""))


def unanswered(run):
    """The calls to a ticket Logic App that a failed run found had ended without its answer."""
    return [call["name"] for call in run.gave("Filter_-_Ticket_calls_unanswered")]


def own_502_codes():
    """The error code of every 502 a rendered ticket Logic App sends itself. Sync knows such an answer
    from a 502 the platform gives in a ticket Logic App's place by this code, so the two are held to
    each other here."""
    found = set()

    def walk(actions):
        for action in actions.values():
            if action.get("type") == "Response" and action.get("inputs", {}).get("statusCode") == 502:
                found.add(action["inputs"]["body"]["error"]["code"])
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    for path in DEFINITIONS.glob(f"{PREFIX}ticket-*.json"):
        walk(json.loads(path.read_text(encoding="utf-8"))["actions"])
    return found


def scenario(title, workflow, trigger, mocks, expect, checks, parameters=None, exit=False, fits=True):
    if workflow == "sync":
        mocks = leased(mocks)
    SCENARIOS.append({"title": title, "workflow": workflow, "trigger": trigger, "mocks": mocks, "expect": expect, "checks": checks, "parameters": parameters or {}, "exit": exit, "fits": fits})


def misfit(value, schema, where="the body"):
    """Why a value does not fit a JSON schema, or None when it fits. It knows the keywords the
    trigger schemas here use: type, enum, minLength, maxLength, required, properties, items, anyOf,
    allOf, oneOf and not."""
    kinds = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
    wanted = schema.get("type")
    if wanted is not None:
        def is_a(kind):
            if kind in ("number", "integer"):
                return isinstance(value, int if kind == "integer" else (int, float)) and not isinstance(value, bool)
            return isinstance(value, kinds[kind])

        if not any(is_a(kind) for kind in (wanted if isinstance(wanted, list) else [wanted])):
            return f"{where} is {type(value).__name__}, and the schema wants {wanted}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where} is {value!r}, which is not one of {schema['enum']}"
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            return f"{where} is shorter than {schema['minLength']}"
        if len(value) > schema.get("maxLength", len(value)):
            return f"{where} is longer than {schema['maxLength']}"
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                return f"{where} has no {name}"
        for name, inner in schema.get("properties", {}).items():
            if name in value:
                found = misfit(value[name], inner, f"{where}.{name}")
                if found:
                    return found
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for position, item in enumerate(value):
            found = misfit(item, schema["items"], f"{where}[{position}]")
            if found:
                return found
    for inner in schema.get("allOf", []):
        found = misfit(value, inner, where)
        if found:
            return found
    if "anyOf" in schema and all(misfit(value, inner, where) for inner in schema["anyOf"]):
        return f"{where} fits none of the shapes the schema allows (the first says: {misfit(value, schema['anyOf'][0], where)})"
    if "oneOf" in schema and sum(1 for inner in schema["oneOf"] if not misfit(value, inner, where)) != 1:
        return f"{where} does not fit exactly one of the shapes the schema allows"
    if "not" in schema and not misfit(value, schema["not"], where):
        return f"{where} fits a shape the schema rules out"
    return None


def trigger_schema(definition):
    """The schema a rendered definition's Request trigger checks a body against, if it checks one."""
    if not definition.is_file():
        return None
    for trigger in json.loads(definition.read_text(encoding="utf-8"))["triggers"].values():
        if trigger.get("type") == "Request" and trigger.get("operationOptions") == "EnableSchemaValidation":
            return trigger.get("inputs", {}).get("schema")
    return None


def contract_problems(case, run):
    """Where a scenario's bodies would be refused by a trigger in Azure before a run started."""
    problems = []
    own = trigger_schema(DEFINITIONS / f"{PREFIX}{case['workflow']}.json")
    if own is not None and case["fits"]:
        found = misfit(case["trigger"], own)
        if found:
            problems.append(f"the trigger body would be refused before a run started: {found} (say fits=False if the scenario goes past the trigger on purpose)")
    if own is not None and not case["fits"] and misfit(case["trigger"], own) is None:
        problems.append("the scenario says its body does not fit the trigger's schema, and it does")
    for name, step in run.steps.items():
        if not name.startswith("Workflow_-_") or step["status"] == "Skipped":
            continue
        sent = run.sent(name)
        target = callee_app(run, name)
        # The ticket Logic Apps are rendered once and called from both renders, so the one a render
        # with Jira for new tickets names is found without that render's own prefix.
        schema = trigger_schema(DEFINITIONS / f"{target}.json") or trigger_schema(DEFINITIONS / f"{target.replace(f'{PREFIX}jira-', PREFIX, 1)}.json")
        if schema is None:
            problems.append(f"{name} calls {target or 'nothing'}, which is not a rendered Logic App with a checked trigger")
            continue
        found = misfit(sent.get("body"), schema, f"what {name} sends")
        if found:
            problems.append(f"{target} would refuse it at its trigger: {found}")
    return problems


# SocIncidents_CL's columns, each with its type, as the platform stack declares them for the table and
# for the stream the data collection rule takes rows on.
COLUMNS = dict(re.findall(r'\{ name = "(\w+)", type = "(\w+)"', (ROOT / "stacks" / "01-platform" / "locals.tf").read_text(encoding="utf-8")))
COLUMN_KINDS = {"string": str, "boolean": bool, "int": int, "datetime": str}


def row_problems(run, ingestion_uri):
    """Where a row a run wrote to the incident table would not reach it whole. A Logic App that is
    given no address for the table writes no rows, so there is nothing of its to read."""
    problems = []
    for step in run.listed if ingestion_uri else []:
        sent = Run._value(step.get("inputs"))
        if step["status"] == "Skipped" or not isinstance(sent, dict) or sent.get("uri") != ingestion_uri:
            continue
        name = step["action"].split("/")[-1]
        written = sent.get("body")
        if not isinstance(written, list) or not all(isinstance(one, dict) for one in written):
            problems.append(f"{name} sends the incident table {type(written).__name__}, not a list of rows")
            continue
        for one in written:
            stage = one.get("Stage")
            unknown = sorted(set(one) - set(COLUMNS))
            if unknown:
                problems.append(f"{name}: its {stage} row has {', '.join(unknown)}, which the table does not, so the data collection rule would drop it")
            for column, kind in COLUMNS.items():
                value = one.get(column)
                # A number or a time a row has no value for is left out or empty; every other column is written.
                if value is None and kind in ("int", "datetime"):
                    continue
                if column not in one:
                    problems.append(f"{name}: its {stage} row has no {column}")
                elif not isinstance(value, COLUMN_KINDS[kind]) or (kind == "int" and isinstance(value, bool)):
                    problems.append(f"{name}: its {stage} row gives {column} as {value!r}, and the column is {kind}")
    return problems


REFUSALS = []


def refusal(title, workflow, body):
    """A body the workflow's trigger refuses before a run starts. Nothing is run: the body is held
    to the rendered trigger schema, which is what Azure does with it."""
    REFUSALS.append({"title": title, "workflow": workflow, "body": body})


def same(got, wanted):
    return True if got == wanted else f"got {got!r}, wanted {wanted!r}"


def idle(run, name):
    """True when an action did not run, whether it was skipped or sat in a branch the run never took."""
    status = run.status(name)
    return True if status in ("Skipped", "not reached") else f"{name} ended {status}"


def starts(got, wanted):
    return True if str(got).startswith(wanted) else f"got {got!r}, wanted it to start {wanted!r}"


def holds(got, wanted):
    """True when the text holds the wanted text. For text with an object written into it by string():
    Azure writes the object compact, and an evaluator may space it, so only the words are checked."""
    return True if wanted in str(got) else f"got {got!r}, wanted it to hold {wanted!r}"


def called(run):
    """The calls to another service a run made, by step name.

    On Standard a step that reads another Logic App's address is part of the call that follows it,
    and is not listed apart.
    """
    return sorted(
        name for name, step in run.steps.items()
        if name.startswith(("HTTP_-_", "Workflow_-_")) and not name.startswith(ADDRESS_STEP) and step["status"] != "Skipped"
    )


def callee_app(run, name):
    """The rendered Logic App a call went to: on Standard, the app whose address was read for it, or
    the app whose own address the call posted to."""
    if ENTRA:
        sent = run.sent(name)
        found = INVOKE_URI.fullmatch(sent.get("uri", "") if isinstance(sent, dict) else "")
        return found["app"] if found else ""
    if STANDARD:
        asked = run.steps.get(ADDRESS_STEP + name.removeprefix("Workflow_-_"))
        sent = Run._value(asked["inputs"]) if asked else None
        found = re.search(r"/providers/Microsoft\.Web/sites/([^/]+)/", sent.get("uri", "") if isinstance(sent, dict) else "")
        return found[1] if found else ""
    sent = run.sent(name)
    return (((sent.get("host") or {}).get("workflow") or {}).get("id", "") if isinstance(sent, dict) else "").rsplit("/", 1)[-1]


def callee(run, name):
    """The same, by the name the Consumption render gives it, so a check reads the same for both."""
    return CONSUMPTION_PREFIX + callee_app(run, name).removeprefix(PREFIX)


def playbook(run):
    """The playbook a run asked Microsoft Sentinel to run, from its resource provider on."""
    return run.body("HTTP_-_Run_dispatcher")["logicAppsResourceId"].split("/providers/", 1)[1]


# Dispatcher --------------------------------------------------------------------------------------

OURS = rows(row(State="claimed", ClaimedBy="offline"))
DISPATCH = {"Workflow_-_Responder_identity": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}
EXIT = {"HTTP_-_Record_failure": ok(204), "HTTP_-_Comment_failure_on_incident": ok(201)}

scenario("a new incident is claimed, routed by product and recorded", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, **DISPATCH}, "Succeeded", [
        ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "open")),
        ("claim", lambda run: same({key: run.body("HTTP_-_Claim_incident")[key] for key in ("State", "ClaimedBy", "RowKey", "PartitionKey", "ProviderIncidentId")},
                                   {"State": "claimed", "ClaimedBy": "offline", "RowKey": CID, "PartitionKey": WORKSPACE, "ProviderIncidentId": "7001"})),
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "ours")),
        ("responder", lambda run: same(run.gave("Compose_-_Responder"), "identity")),
        ("the responder is handed the row version the dispatcher confirmed", lambda run: same(run.gave("Compose_-_Envelope")["ledgerEtag"], 'W/"e1"')),
        ("rows", lambda run: same([(r["Stage"], r["Responder"], r["ProviderIncidentId"]) for r in run.body("HTTP_-_Record_dispatch")],
                                  [("received", "", "7001"), ("claimed", "", "7001"), ("dispatched", "identity", "7001")])),
        ("no row says the incident is confidential: identity is an ordinary responder", lambda run: same([r["Confidential"] for r in run.body("HTTP_-_Record_dispatch")], [False, False, False])),
        ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
    ])

scenario("another run claimed first (409): a duplicate, nothing is raised", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": refused(409), "HTTP_-_Confirm_claim": rows(row(State="claimed", ClaimedBy="another-run")), "HTTP_-_Record_duplicate": ok(204)}, "Succeeded", [
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "held")),
        ("no responder is called", lambda run: idle(run, "Switch_-_Responder")),
        ("rows", lambda run: same([(r["Stage"], r["Detail"]) for r in run.body("HTTP_-_Record_duplicate")], [("received", ""), ("duplicate", "The claim is held by run another-run")])),
    ])

scenario("the claim is refused (403) and the ledger shows no claim: the run fails", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": refused(403, {"odata.error": {"code": "AuthorizationPermissionMismatch"}}), "HTTP_-_Confirm_claim": rows(), **EXIT}, "Failed", [
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "refused")),
        ("verdict", lambda run: same(run.gave("Compose_-_Run_result"), "failed")),
        ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Claim_incident failed (403): ")),
        ("failed row", lambda run: same({key: run.body("HTTP_-_Record_failure")[0][key] for key in ("Stage", "Decision", "CorrelationId", "ProviderIncidentId")},
                                        {"Stage": "failed", "Decision": "open", "CorrelationId": CID, "ProviderIncidentId": "7001"})),
        ("the dispatcher's failed row never says an incident is confidential: it may fail before it chooses", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Confidential"], False)),
        ("the comment has an id made from the incident's", lambda run: same(run.sent("HTTP_-_Comment_failure_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000f1-2222-3333-4444-555555555555")),
    ], exit=True)

scenario("the claim write is accepted but the ledger shows no claim: the run fails and says so", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": rows(), **EXIT}, "Failed", [
        ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The ledger did not confirm that this run holds the incident, and no other run holds it")),
    ], exit=True)

scenario("the ledger cannot be read (500): the run fails and nothing is decided", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": refused(500, {"odata.error": {"code": "InternalError"}}), **EXIT}, "Failed", [
        ("nothing decided", lambda run: idle(run, "Compose_-_Decision_code")),
        ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Read_ledger_row failed (500): ")),
        ("failed row has no decision", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Decision"], "")),
    ], exit=True)

scenario("closed before any ticket: skipped, with the reason", "dispatcher", webhook(status="Closed"),
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Record_no_action": ok(204)}, "Succeeded", [
        ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Detail"]) for r in run.body("HTTP_-_Record_no_action")],
                                  [("received", "skip", ""), ("skipped", "skip", "The incident was closed before a ticket was raised")])),
    ])

scenario("an incident with a ticket is handed to sync", "dispatcher", webhook(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(State="open", TicketSystem="servicenow", TicketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", TicketNumber="SIR0010042", TicketUrl="https://x")), "Workflow_-_Sync": ok(202, {}), "HTTP_-_Record_sync_dispatch": ok(204)}, "Succeeded", [
        ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Responder"], r["TicketNumber"]) for r in run.body("HTTP_-_Record_sync_dispatch")],
                                  [("received", "sync", "", "SIR0010042"), ("dispatched", "sync", "sync", "SIR0010042")])),
    ])

scenario("an incident whose ticket a confidential responder raised is handed to sync: the dispatcher's rows do not say so, and sync's do", "dispatcher", webhook(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(State="open", Responder="purview", TicketSystem="servicenow", TicketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", TicketNumber="SIR0010042", TicketUrl="https://x")), "Workflow_-_Sync": ok(202, {}), "HTTP_-_Record_sync_dispatch": ok(204)}, "Succeeded", [
        ("rows", lambda run: same([(r["Stage"], r["Confidential"]) for r in run.body("HTTP_-_Record_sync_dispatch")], [("received", False), ("dispatched", False)])),
    ])

scenario("ticket and incident both closed: skipped", "dispatcher", webhook(status="Closed"),
    {"HTTP_-_Read_ledger_row": rows(row(State="closed", TicketSystem="servicenow", TicketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")), "HTTP_-_Record_no_action": ok(204)}, "Succeeded", [
        ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "skip:The incident and its ticket are both closed")),
    ])

scenario("another run is raising the ticket (5 minutes ago): deferred, recorded as a duplicate", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(row(State="opening", ClaimedBy="another-run", LastTouched="2026-01-09T23:55:05.0000000Z")), "HTTP_-_Record_no_action": ok(204)}, "Succeeded", [
        ("rows", lambda run: same([(r["Stage"], r["Decision"]) for r in run.body("HTTP_-_Record_no_action")], [("received", "defer"), ("duplicate", "defer")])),
    ])

scenario("a claim gone quiet (16 minutes) is taken over by the row's version", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(row('W/"old"', State="opening", ClaimedBy="another-run", LastTouched="2026-01-09T23:44:00.0000000Z")), "HTTP_-_Take_over_claim": ok(204),
     "HTTP_-_Confirm_claim": rows(row('W/"new"', State="claimed", ClaimedBy="offline")), **DISPATCH}, "Succeeded", [
        ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "resume")),
        ("only if unchanged", lambda run: same(run.sent("HTTP_-_Take_over_claim")["headers"]["If-Match"], 'W/"old"')),
        ("envelope", lambda run: same((run.gave("Compose_-_Envelope")["ledgerEtag"], run.gave("Compose_-_Envelope")["decision"]), ('W/"new"', "resume"))),
    ])

scenario("a take-over lost to another run (412): a duplicate", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(row('W/"old"', State="claimed", ClaimedBy="another-run", LastTouched="2026-01-09T23:00:00.0000000Z")), "HTTP_-_Take_over_claim": refused(412),
     "HTTP_-_Confirm_claim": rows(row('W/"theirs"', State="claimed", ClaimedBy="a-third-run")), "HTTP_-_Record_duplicate": ok(204)}, "Succeeded", [
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "held")),
    ])

scenario("a take-over refused (403) with the row unchanged: the run fails", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(row('W/"old"', State="claimed", ClaimedBy="another-run", LastTouched="2026-01-09T23:00:00.0000000Z")), "HTTP_-_Take_over_claim": refused(403),
     "HTTP_-_Confirm_claim": rows(row('W/"old"', State="claimed", ClaimedBy="another-run")), **EXIT}, "Failed", [
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "refused")),
        ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Take_over_claim failed (403)")),
    ], exit=True)

scenario("a row with no time on it counts as quiet", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(row(State="claimed", ClaimedBy="another-run")), "HTTP_-_Take_over_claim": ok(204), "HTTP_-_Confirm_claim": OURS, **DISPATCH}, "Succeeded", [
        ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "resume")),
    ])

scenario("a route tag overrides the product routes", "dispatcher", webhook(labels=[{"labelName": "Route:Email", "labelType": "User"}]),
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, "Workflow_-_Responder_email": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
        ("responder", lambda run: same(run.gave("Compose_-_Responder"), "email")),
    ])

scenario("a route tag that names no responder goes to the default responder", "dispatcher", webhook(labels=[{"labelName": "route:nosuch", "labelType": "User"}]),
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, "Workflow_-_Responder_fallback": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
        ("the default responder is called", lambda run: same(run.status("Workflow_-_Responder_fallback"), "Succeeded")),
    ])

scenario("two products: the route with the lower priority number wins", "dispatcher",
    webhook(additionalData={"alertProductNames": ["Microsoft Defender for Cloud", "Office 365 Advanced Threat Protection"]}),
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, "Workflow_-_Responder_email": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
        ("responder", lambda run: same(run.gave("Compose_-_Responder"), "email")),
    ])


def routed(*products):
    """A new incident whose alerts came from these products, claimed and ready to route."""
    return webhook(additionalData={"alertProductNames": list(products)})


def claimed(responder):
    """The calls a new incident's dispatch makes, with the one responder it is expected to reach."""
    return {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, f"Workflow_-_Responder_{responder}": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}


for product in ("Microsoft Data Loss Prevention", "Microsoft Purview Data Loss Prevention", "Microsoft 365 Insider Risk Management", "Insider Risk Management"):
    scenario(f"an incident from {product} goes to the purview responder", "dispatcher", routed(product), claimed("purview"), "Succeeded", [
        ("responder", lambda run: same(run.gave("Compose_-_Responder"), "purview")),
        ("rows", lambda run: same(run.body("HTTP_-_Record_dispatch")[-1]["Responder"], "purview")),
        ("the dispatched row says the incident is confidential, and the rows from before the choice do not", lambda run: same([r["Confidential"] for r in run.body("HTTP_-_Record_dispatch")], [False, False, True])),
    ])

for product in ("Microsoft Defender XDR", "Microsoft 365 Defender"):
    scenario(f"an incident from {product} goes to the xdr responder", "dispatcher", routed(product), claimed("xdr"), "Succeeded", [
        ("responder", lambda run: same(run.gave("Compose_-_Responder"), "xdr")),
    ])

scenario("a product name in another case still matches its route", "dispatcher", routed("MICROSOFT PURVIEW DATA LOSS PREVENTION"), claimed("purview"), "Succeeded", [
    ("responder", lambda run: same(run.gave("Compose_-_Responder"), "purview")),
])

# First match wins: an incident that spans products goes to the first route one of its products
# matches, and is never sent to xdr because it spans them.
scenario("an incident spanning Defender XDR, Defender for Endpoint and Purview goes to purview, its first match", "dispatcher",
    routed("Microsoft Defender XDR", "Microsoft Defender for Endpoint", "Microsoft Data Loss Prevention"), claimed("purview"), "Succeeded", [
    ("responder", lambda run: same(run.gave("Compose_-_Responder"), "purview")),
    ("xdr is not called", lambda run: idle(run, "Workflow_-_Responder_xdr")),
])

scenario("an incident spanning Defender XDR and Defender for Endpoint goes to endpoint, not to xdr", "dispatcher",
    routed("Microsoft 365 Defender", "Microsoft Defender for Endpoint"), claimed("endpoint"), "Succeeded", [
    ("responder", lambda run: same(run.gave("Compose_-_Responder"), "endpoint")),
    ("xdr is not called", lambda run: idle(run, "Workflow_-_Responder_xdr")),
])

scenario("an incident spanning products with no route of their own goes to the default responder, not to xdr", "dispatcher",
    routed("Microsoft Sentinel", "A product nobody routes"), claimed("default"), "Succeeded", [
    ("responder", lambda run: same(run.gave("Compose_-_Responder"), "default")),
    ("xdr is not called", lambda run: idle(run, "Workflow_-_Responder_xdr")),
])

scenario("an incident with no tags, products, alerts or entities is still claimed", "dispatcher",
    without(WEBHOOK, "labels", "alerts", "relatedEntities", "owner", "description", "providerIncidentId", "providerIncidentUrl"),
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, "Workflow_-_Responder_default": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
        ("responder", lambda run: same(run.gave("Compose_-_Responder"), "default")),
        ("rows", lambda run: same([r["ProviderIncidentId"] for r in run.body("HTTP_-_Record_dispatch")], ["", "", ""])),
    ])

scenario("the responder cannot be called (400): the run fails and names the call", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS,
     "Workflow_-_Responder_identity": refused(400, {"error": {"code": "TriggerInputSchemaMismatch"}}), **EXIT}, "Failed", [
        ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Responder_identity failed (400): ")),
    ], exit=True)

# No ticket, by design. The render names three products in skipped.products: Defender for Cloud
# Apps under both its names, which the cloud route names too, and Defender for IoT's older name,
# which no route names. An incident is left without a ticket only when every one of its products is
# one of those, or it carries the label route:skipped. Anything else is routed as if nothing were
# skipped.
MDA = "Microsoft Cloud App Security"
IOT = "Azure Security Center for IoT"
BY_DESIGN = "No ticket is raised for the incident, by design"
SKIPPING = {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, "Workflow_-_Skipped": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}
SKIPPED_ROW = row('W/"skipped"', State="skipped", Responder="skipped", ResponderRunId="an-earlier-run", SkippedProducts=MDA.lower())

scenario("an incident whose alerts all come from a skipped product is claimed and handed to skipped: no responder is called", "dispatcher", routed(MDA), SKIPPING, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "open")),
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "skipped")),
    ("it is claimed as any incident is, so of two runs only one records the decision", lambda run: same(run.body("HTTP_-_Claim_incident")["State"], "claimed")),
    ("skipped is handed the row version the dispatcher confirmed", lambda run: same((run.body("Workflow_-_Skipped")["ledgerEtag"], run.body("Workflow_-_Skipped")["responder"]), ('W/"e1"', "skipped"))),
    ("the only Logic App called is skipped", lambda run: same([name for name in called(run) if name.startswith("Workflow_-_")], ["Workflow_-_Skipped"])),
    ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Responder"], r["Detail"]) for r in run.body("HTTP_-_Record_dispatch")],
                              [("received", "open", "", ""), ("claimed", "open", "", ""), ("dispatched", "open", "skipped", f"Products: {MDA.lower()}")])),
])

scenario("a skipped product's name in another case is still skipped", "dispatcher", routed("MICROSOFT DEFENDER FOR CLOUD APPS"), SKIPPING, "Succeeded", [
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "skipped")),
])

scenario("two skipped products and nothing else: skipped", "dispatcher", routed(MDA, IOT), SKIPPING, "Succeeded", [
    ("none of its products is one a ticket is raised for", lambda run: same(run.gave("Filter_-_Ticketed_products"), [])),
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "skipped")),
])

scenario("a skipped product beside one that is ticketed: the incident is ticketed, by the responder it would have gone to anyway", "dispatcher",
    routed(MDA, "Microsoft Defender for Endpoint"), claimed("endpoint"), "Succeeded", [
    ("the product a ticket is raised for", lambda run: same(run.gave("Filter_-_Ticketed_products"), ["microsoft defender for endpoint"])),
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "endpoint")),
    ("skipped is not called", lambda run: idle(run, "Workflow_-_Skipped")),
])

scenario("a skipped product beside a product no route names: ticketed, and the skipped product's own route still takes it", "dispatcher",
    routed(MDA, "A product nobody routes"), claimed("cloud"), "Succeeded", [
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "cloud")),
    ("skipped is not called", lambda run: idle(run, "Workflow_-_Skipped")),
])

scenario("a skipped product no route names beside another no route names: ticketed by the default responder", "dispatcher",
    routed(IOT, "A product nobody routes"), claimed("default"), "Succeeded", [
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "default")),
])

scenario("a skipped product beside a confidential one: the confidential responder takes the incident, and the row says so", "dispatcher",
    routed(MDA, "Microsoft Data Loss Prevention"), claimed("purview"), "Succeeded", [
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "purview")),
    ("the dispatched row is confidential", lambda run: same(run.body("HTTP_-_Record_dispatch")[-1]["Confidential"], True)),
])

scenario("the label route:skipped leaves an incident without a ticket whatever its products", "dispatcher", webhook(labels=[{"labelName": "Route:Skipped", "labelType": "User"}]), SKIPPING, "Succeeded", [
    ("its product is one a ticket is raised for", lambda run: same(run.gave("Filter_-_Ticketed_products"), [PRODUCT.lower()])),
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "skipped")),
    ("no responder is called", lambda run: idle(run, "Workflow_-_Responder_identity")),
])

scenario("a route label that names a responder tickets an incident whose products are all skipped", "dispatcher",
    webhook(labels=[{"labelName": "route:endpoint", "labelType": "User"}], additionalData={"alertProductNames": [MDA]}), claimed("endpoint"), "Succeeded", [
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "endpoint")),
    ("skipped is not called", lambda run: idle(run, "Workflow_-_Skipped")),
])

scenario("skipped cannot be called (400): the run fails and names the call", "dispatcher", routed(MDA),
    {**SKIPPING, "Workflow_-_Skipped": refused(400, {"error": {"code": "TriggerInputSchemaMismatch"}}), **EXIT}, "Failed", [
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Skipped failed (400): ")),
], exit=True)

scenario("an incident the ledger says was skipped changes and is still skipped: nothing is called, and the row names the products as they are now", "dispatcher",
    webhook(status="Active", additionalData={"alertProductNames": [MDA, IOT]}),
    {"HTTP_-_Read_ledger_row": rows(SKIPPED_ROW), "HTTP_-_Record_no_action": ok(204)}, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), f"skip:{BY_DESIGN}")),
    ("the ledger is only read", lambda run: same(called(run), ["HTTP_-_Read_ledger_row", "HTTP_-_Record_no_action"])),
    ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Responder"], r["Status"], r["Detail"]) for r in run.body("HTTP_-_Record_no_action")],
                              [("received", "skip", "", "Active", ""), ("skipped", "skip", "skipped", "Active", f"{BY_DESIGN}, as recorded before. Products: {MDA.lower()}, {IOT.lower()}")])),
])

scenario("a skipped incident is closed: recorded as skipped still, with its new status", "dispatcher", webhook(status="Closed", additionalData={"alertProductNames": [MDA]}),
    {"HTTP_-_Read_ledger_row": rows(SKIPPED_ROW), "HTTP_-_Record_no_action": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([(r["Stage"], r["Responder"], r["Status"]) for r in run.body("HTTP_-_Record_no_action")], [("received", "", "Closed"), ("skipped", "skipped", "Closed")])),
])

scenario("an alert from a ticketed product joins a skipped incident: the row is taken over and the incident goes to that product's responder", "dispatcher",
    webhook(status="Active", additionalData={"alertProductNames": [MDA, "Microsoft Defender for Endpoint"]}),
    {"HTTP_-_Read_ledger_row": rows(SKIPPED_ROW), "HTTP_-_Take_over_claim": ok(204), "HTTP_-_Confirm_claim": rows(row('W/"new"', State="claimed", ClaimedBy="offline", Responder="skipped")),
     "Workflow_-_Responder_endpoint": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "resume")),
    ("only if the row is as it was read", lambda run: same(run.sent("HTTP_-_Take_over_claim")["headers"]["If-Match"], 'W/"skipped"')),
    ("the row is claimed again", lambda run: same(run.body("HTTP_-_Take_over_claim")["State"], "claimed")),
    ("the responder is handed the new row version", lambda run: same((run.gave("Compose_-_Envelope")["ledgerEtag"], run.gave("Compose_-_Envelope")["responder"]), ('W/"new"', "endpoint"))),
    ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Responder"]) for r in run.body("HTTP_-_Record_dispatch")], [("received", "resume", ""), ("claimed", "resume", ""), ("dispatched", "resume", "endpoint")])),
    ("skipped is not called", lambda run: idle(run, "Workflow_-_Skipped")),
])

scenario("a skipped incident is given a route label that names a responder: taken over and ticketed", "dispatcher",
    webhook(labels=[{"labelName": "route:identity", "labelType": "User"}], additionalData={"alertProductNames": [MDA]}),
    {"HTTP_-_Read_ledger_row": rows(SKIPPED_ROW), "HTTP_-_Take_over_claim": ok(204), "HTTP_-_Confirm_claim": rows(row('W/"new"', State="claimed", ClaimedBy="offline")), **DISPATCH}, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "resume")),
    ("who it is for", lambda run: same(run.gave("Compose_-_Responder"), "identity")),
])

scenario("a skipped incident that would be ticketed now, but is closed: no ticket is raised for a closed incident", "dispatcher",
    webhook(status="Closed", additionalData={"alertProductNames": [MDA, "Microsoft Defender for Endpoint"]}),
    {"HTTP_-_Read_ledger_row": rows(SKIPPED_ROW), "HTTP_-_Record_no_action": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([(r["Stage"], r["Responder"], r["Detail"]) for r in run.body("HTTP_-_Record_no_action")],
                              [("received", "", ""), ("skipped", "", "The incident was closed before a ticket was raised")])),
])

scenario("two runs take a skipped incident up for a ticket at once: the one refused (412) records a duplicate", "dispatcher",
    webhook(additionalData={"alertProductNames": [MDA, "Microsoft Defender for Endpoint"]}),
    {"HTTP_-_Read_ledger_row": rows(SKIPPED_ROW), "HTTP_-_Take_over_claim": refused(412), "HTTP_-_Confirm_claim": rows(row('W/"theirs"', State="claimed", ClaimedBy="the-other-run")), "HTTP_-_Record_duplicate": ok(204)}, "Succeeded", [
    ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "held")),
    ("no responder is called", lambda run: idle(run, "Switch_-_Responder")),
])

scenario("a claim gone quiet on an incident that is for skipped: taken over and handed to skipped again", "dispatcher", routed(MDA),
    {"HTTP_-_Read_ledger_row": rows(row('W/"old"', State="claimed", ClaimedBy="another-run", Responder="skipped", LastTouched="2026-01-09T23:44:00.0000000Z")), "HTTP_-_Take_over_claim": ok(204),
     "HTTP_-_Confirm_claim": rows(row('W/"new"', State="claimed", ClaimedBy="offline")), "Workflow_-_Skipped": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "resume")),
    ("skipped is handed the decision", lambda run: same(run.body("Workflow_-_Skipped")["decision"], "resume")),
])

scenario("an incident with a ticket whose products are all skipped now: its ticket is still kept in step", "dispatcher", webhook(status="Active", additionalData={"alertProductNames": [MDA]}),
    {"HTTP_-_Read_ledger_row": rows(row(State="open", TicketSystem="servicenow", TicketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", TicketNumber="SIR0010042", TicketUrl="https://x")), "Workflow_-_Sync": ok(202, {}), "HTTP_-_Record_sync_dispatch": ok(204)}, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "sync")),
])

# Responders --------------------------------------------------------------------------------------

TAKEN = {"HTTP_-_Take_incident": ok(204), "HTTP_-_Confirm_take": rows(row('W/"h1"', State="opening", ClaimedBy="dispatcher-run", ResponderRunId="offline"))}
RAISED = {**TAKEN, "Workflow_-_Open_ticket": ok(200, TICKET), "HTTP_-_Record_ticket_on_ledger": ok(204), "HTTP_-_Comment_on_incident": ok(201), "HTTP_-_Record_opened": ok(204)}
ACCOUNT = "alex | alex@example.com | object id aaaaaaaa-0000-0000-0000-000000000001"


def sections(run):
    return [(section["heading"], section["lines"]) for section in run.gave("Compose_-_Ticket")["sections"]]


def headings(run):
    return [heading for heading, _ in sections(run)]


def section(run, heading):
    """The lines of one section of the ticket, or None when the ticket leaves it out."""
    return next((lines for name, lines in sections(run) if name == heading), None)


# Every ticket ends with its alerts: each one's name, product, severity and time, then the incident's
# link in the Defender portal when it has one. The product's own sections come first.
ALERTS = [f"Unfamiliar sign-in properties ({PRODUCT}, High, 2026-01-09T21:58:00Z)", f"Atypical travel ({PRODUCT}, Medium, 2026-01-09T21:59:00Z)", f"In the Microsoft Defender portal: {DEFENDER}"]
SAFE_ACCOUNT = "alex | alex[@]example[.]com | object id aaaaaaaa-0000-0000-0000-000000000001"

# What the ledger keeps of the alerts and entities a ticket has been told of: one key each. These
# alerts carry no id, so each is keyed by its name, product and time; an entity is keyed by its kind
# and what identifies it. The responder records them from the payload it raised the ticket from,
# and sync names only what is not among them.
ALERT_KEYS = [f"unfamiliar sign-in properties|{PRODUCT.lower()}|2026-01-09t21:58:00z", f"atypical travel|{PRODUCT.lower()}|2026-01-09t21:59:00z"]
ENTITY_KEYS = ["account:alex@example.com", "ip:203.0.113.7", "url:http://bad.example.net/login", "host:pc01.example.com"]


def told(run, action):
    """The alert and entity keys an action wrote to the ledger row, read back as lists."""
    written = run.body(action)
    return json.loads(written["SyncedAlertIds"]), json.loads(written["SyncedEntityKeys"])


scenario("identity: takes the incident, raises the ticket and records it", "responder-identity", ENVELOPE, RAISED, "Succeeded", [
    ("the opened row does not say the incident is confidential", lambda run: same(run.body("HTTP_-_Record_opened")[0]["Confidential"], False)),
    ("the take is conditional on the version the dispatcher confirmed", lambda run: same(run.sent("HTTP_-_Take_incident")["headers"]["If-Match"], ETAG)),
    ("the title carries the number the Defender portal shows, and no prefix", lambda run: same(run.gave("Compose_-_Ticket")["title"], 'Incident 7001: Unfamiliar sign-in properties for "alex"')),
    ("the link opens the incident in the Defender portal", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], DEFENDER)),
    ("facts", lambda run: same({fact["name"]: fact["value"] for fact in run.gave("Compose_-_Ticket")["facts"]},
        {"Incident number": "7001", "Microsoft Sentinel incident number": "42", "Severity": "High", "Status": "New", "Created (UTC)": "2026-01-09T22:00:00Z",
         "Products": PRODUCT, "Tactics": "InitialAccess", "Owner": "Unassigned", "Correlation id": CID})),
    ("sections, with sign-in names and addresses made safe", lambda run: same(sections(run), [
        ("Accounts", [SAFE_ACCOUNT]),
        ("IP addresses (made safe)", ["203[.]0[.]113[.]7"]),
        ("Alerts", ALERTS)])),
    ("no destination: the ticket goes where new tickets go", lambda run: same(run.body("Workflow_-_Open_ticket")["destination"], "")),
    ("the ledger write is conditional on the version this run confirmed", lambda run: same(run.sent("HTTP_-_Record_ticket_on_ledger")["headers"]["If-Match"], 'W/"h1"')),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_ticket_on_ledger")[key] for key in ("State", "TicketDestination", "TicketId", "TicketNumber", "SyncedStatus", "SyncedSeverity", "SyncedOwner", "SyncedAlertCount")},
        {"State": "open", "TicketDestination": "", "TicketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "TicketNumber": "SIR0010042", "SyncedStatus": "New", "SyncedSeverity": "High", "SyncedOwner": "", "SyncedAlertCount": "2"})),
    ("the ledger keeps the alerts and entities the ticket was raised with, in the same write", lambda run: same(told(run, "HTTP_-_Record_ticket_on_ledger"), (ALERT_KEYS, ENTITY_KEYS))),
    ("opened row", lambda run: same({key: run.body("HTTP_-_Record_opened")[0][key] for key in ("Stage", "Decision", "Responder", "TicketSystem", "TicketNumber", "Detail")},
        {"Stage": "opened", "Decision": "open", "Responder": "identity", "TicketSystem": "servicenow", "TicketNumber": "SIR0010042", "Detail": ""})),
    ("comment", lambda run: starts(run.body("HTTP_-_Comment_on_incident")["properties"]["message"], "Ticket SIR0010042 (servicenow) holds this incident: https://example.service-now.com/")),
    ("the comment takes its id from the incident's, so recording the ticket a second time rewrites it", lambda run: same(run.sent("HTTP_-_Comment_on_incident")["uri"].rsplit("/comments/", 1)[1], "000000c1" + CID[8:])),
    ("on the incident", lambda run: same(run.sent("HTTP_-_Comment_on_incident")["uri"].rsplit("/comments/", 1)[0], f"https://management.azure.com{ARM}")),
    ("the comment is recorded first, the opened row next and the ledger last: a run that fails part way leaves the ledger saying no ticket is open, so the next run records all three again",
        lambda run: same(waits_for("responder-identity", "HTTP_-_Comment_on_incident", "HTTP_-_Record_opened", "HTTP_-_Record_ticket_on_ledger"), [[], ["HTTP_-_Comment_on_incident"], ["HTTP_-_Record_opened"]])),
])

scenario("the comment cannot be written (403): the ledger is not marked open, so the next run finds the ticket and records it again", "responder-identity", ENVELOPE,
    {**RAISED, "HTTP_-_Comment_on_incident": refused(403, {"error": {"code": "AuthorizationFailed"}}), **EXIT}, "Failed", [
    ("the ticket was opened", lambda run: same(run.status("Workflow_-_Open_ticket"), "Succeeded")),
    ("no opened row", lambda run: idle(run, "HTTP_-_Record_opened")),
    ("the ledger is not marked open", lambda run: idle(run, "HTTP_-_Record_ticket_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Comment_on_incident failed (403): ")),
], exit=True)

scenario("the opened row cannot be written (503): the ledger is not marked open", "responder-identity", ENVELOPE,
    {**RAISED, "HTTP_-_Record_opened": refused(503, {"error": {"code": "ServiceUnavailable"}}), **EXIT}, "Failed", [
    ("the comment was written", lambda run: same(run.status("HTTP_-_Comment_on_incident"), "Succeeded")),
    ("the ledger is not marked open", lambda run: idle(run, "HTTP_-_Record_ticket_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Record_opened failed (503): ")),
], exit=True)

scenario("the ledger write is refused (412, the run was overtaken): the run fails with the comment and the row already written", "responder-identity", ENVELOPE,
    {**RAISED, "HTTP_-_Record_ticket_on_ledger": refused(412, {"odata.error": {"code": "UpdateConditionNotSatisfied"}}), **EXIT}, "Failed", [
    ("the comment was written", lambda run: same(run.status("HTTP_-_Comment_on_incident"), "Succeeded")),
    ("the opened row was written", lambda run: same(run.status("HTTP_-_Record_opened"), "Succeeded")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Record_ticket_on_ledger failed (412): ")),
], exit=True)

scenario("default: every entity by kind, and web addresses made safe to read", "responder-default", ENVELOPE, RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [("Entities", ["Account: alex", "Ip: 203.0.113.7", "Host: pc01"]), ("URLs (made safe)", ["hxxp://bad[.]example[.]net/login"])])),
], parameters={"responder": "default"})

scenario("endpoint: devices and accounts, and a section with nothing in it is left out", "responder-endpoint", ENVELOPE, RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [("Devices", ["pc01 | pc01.example.com"]), ("Accounts", [ACCOUNT])])),
])

# An endpoint incident's entities as Microsoft Defender sends them: an entity once for every alert it
# appears in, a process with nothing but its process id beside the same process with its command
# line, and a remote management tool's encoded command line, thousands of characters long.
FETCH = "cmd.exe /c fetch.exe http://bad.example.net/a.exe"
REPEATED_PROCESS = {"kind": "Process", "properties": {"processId": "2468", "commandLine": FETCH, "friendlyName": FETCH}}
NUMBER_ONLY_PROCESS = {"kind": "Process", "properties": {"processId": "2468", "friendlyName": "2468"}}
ENCODED = "powershell -NoProfile -EncodedCommand " + "cABhAHIAYQBt" * 340
ENCODED_PROCESS = {"kind": "Process", "properties": {"processId": "4032", "commandLine": ENCODED, "friendlyName": ENCODED}}
REPEATED_FILE = {"kind": "File", "properties": {"fileName": "fetch.exe", "directory": "C:\\Tools", "friendlyName": "fetch.exe"}}
AS_DEFENDER_SENDS = [REPEATED_PROCESS, NUMBER_ONLY_PROCESS, REPEATED_FILE, REPEATED_PROCESS, ENCODED_PROCESS, REPEATED_FILE, NUMBER_ONLY_PROCESS, REPEATED_PROCESS]

scenario("endpoint: entities as Microsoft Defender sends them: each line once, no process that is only a number, a long command line cut", "responder-endpoint",
    envelope(relatedEntities=AS_DEFENDER_SENDS), RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [
        ("Files", ["fetch.exe | C:\\Tools"]),
        ("Processes", ["cmd.exe /c fetch.exe hxxp://bad.example.net/a.exe", f"{ENCODED[:500]} ... ({len(ENCODED)} characters)"]),
    ])),
    ("the ledger keeps one key for each entity named, and none for the number", lambda run: same(
        sorted(key.split(":", 1)[0] + ":" + key.split(":", 1)[1][:12] for key in told(run, "HTTP_-_Record_ticket_on_ledger")[1]),
        ["file:c:/tools|fet", "process:cmd.exe /c f", "process:powershell -"])),
])

scenario("email: web addresses made safe to read", "responder-email", ENVELOPE, RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [("URLs (made safe)", ["hxxp://bad[.]example[.]net/login"])])),
])

scenario("cloud: accounts and addresses, made safe", "responder-cloud", ENVELOPE, RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [("Accounts", [SAFE_ACCOUNT]), ("IP addresses (made safe)", ["203[.]0[.]113[.]7"])])),
])

scenario("an IPv6 address and an account with no sign-in name are made safe too", "responder-identity",
    envelope(relatedEntities=[{"kind": "Ip", "properties": {"address": "2001:db8::7"}}, {"kind": "Account", "properties": {"accountName": "svc.backup", "friendlyName": "svc.backup"}}]), RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [("Accounts", ["svc.backup"]), ("IP addresses (made safe)", ["2001[:]db8[:][:]7"])])),
])

scenario("a sparse incident still gets a ticket, with Sentinel's own number and link", "responder-identity",
    without(ENVELOPE, "labels", "alerts", "relatedEntities", "owner", "description", "providerIncidentId"), RAISED, "Succeeded", [
    ("title", lambda run: same(run.gave("Compose_-_Ticket")["title"], 'Incident 42: Unfamiliar sign-in properties for "alex"')),
    ("link", lambda run: starts(run.gave("Compose_-_Ticket")["sourceUrl"], "https://portal.azure.com/")),
    ("summary", lambda run: same(run.gave("Compose_-_Ticket")["summary"], "No description came with the incident, and no alerts.")),
    ("sections", lambda run: same(run.gave("Compose_-_Ticket")["sections"], [])),
    ("alert count", lambda run: same(run.body("HTTP_-_Record_ticket_on_ledger")["SyncedAlertCount"], "0")),
    ("told of nothing, and the lists still kept, so sync names whatever arrives", lambda run: same(told(run, "HTTP_-_Record_ticket_on_ledger"), ([], []))),
])

scenario("a payload that carries the Defender link in additionalData, where Microsoft documents it: used as it stands, not built", "responder-identity",
    envelope(additionalData={"alertsCount": 2, "alertProductNames": [PRODUCT], "providerIncidentUrl": SUPPLIED}), RAISED, "Succeeded", [
    ("link", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], SUPPLIED)),
    ("the last alert line", lambda run: same(section(run, "Alerts")[-1], f"In the Microsoft Defender portal: {SUPPLIED}")),
])

scenario("a payload with the Defender link at the top of the incident's properties: the link is still found", "responder-identity",
    envelope(providerIncidentUrl=SUPPLIED), RAISED, "Succeeded", [
    ("link", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], SUPPLIED)),
    ("the last alert line", lambda run: same(section(run, "Alerts")[-1], f"In the Microsoft Defender portal: {SUPPLIED}")),
])

scenario("a Defender link that came as an empty string is as missing as one left out: the link is built", "responder-identity",
    envelope(additionalData={"alertsCount": 2, "alertProductNames": [PRODUCT], "providerIncidentUrl": ""}, providerIncidentUrl=""), RAISED, "Succeeded", [
    ("link", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], DEFENDER)),
])

scenario("an incident under the name Microsoft Defender XDR had before: its link is built too", "responder-identity",
    envelope(providerName="Microsoft 365 Defender"), RAISED, "Succeeded", [
    ("link", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], DEFENDER)),
])

# An incident made through the API, or raised in a workspace that is not in the Defender portal:
# Sentinel provides it, its provider id is its own number, and no incident in that portal has it.
scenario("an incident Microsoft Sentinel provides has no place in the Defender portal: the ticket links to it in the Azure portal", "responder-identity",
    envelope(providerName="Azure Sentinel", providerIncidentId="42"), RAISED, "Succeeded", [
    ("link", lambda run: starts(run.gave("Compose_-_Ticket")["sourceUrl"], "https://portal.azure.com/")),
    ("the alerts end without a Defender link", lambda run: same(section(run, "Alerts"), ALERTS[:2])),
])

scenario("an incident that names no provider is given no Defender link either", "responder-identity",
    without(ENVELOPE, "providerName"), RAISED, "Succeeded", [
    ("link", lambda run: starts(run.gave("Compose_-_Ticket")["sourceUrl"], "https://portal.azure.com/")),
])

# Mail as Sentinel really sends it: a message's senders it does not know are empty strings, not
# missing, what was done with it is "Unknown", and a mailbox's sign-in name is an empty string.
MESSAGE_ID = "00000000-0000-0000-0000-00000000aaaa"
UNKNOWN_SENDER = {"kind": "MailMessage", "properties": {
    "fileEntityIds": [], "recipient": "sam@example.org", "p1Sender": "", "p1SenderDisplayName": "", "p1SenderDomain": "", "p2Sender": "", "p2SenderDisplayName": "", "p2SenderDomain": "",
    "networkMessageId": MESSAGE_ID, "subject": "Invoice overdue", "antispamDirection": "Unknown", "deliveryAction": "Unknown", "friendlyName": MESSAGE_ID}}
KNOWN_SENDER = {"kind": "MailMessage", "properties": {**UNKNOWN_SENDER["properties"], "p1Sender": "bounce@mailer.example.net", "p2Sender": "billing@example.net", "deliveryAction": "Blocked"}}
ENVELOPE_SENDER = {"kind": "MailMessage", "properties": {**UNKNOWN_SENDER["properties"], "p1Sender": "bounce@mailer.example.net", "deliveryAction": "Delivered"}}
MAILBOX = {"kind": "Mailbox", "properties": {"mailboxPrimaryAddress": "sam@example.org", "upn": "", "friendlyName": "sam@example.org"}}
UNNAMED_MAILBOX = {"kind": "Mailbox", "properties": {"mailboxPrimaryAddress": "", "upn": "", "friendlyName": "Shared finance"}}

scenario("email: a message as Sentinel sends it, its sender an empty string: said to be unknown, and a delivery it calls Unknown left off", "responder-email",
    {**envelope(relatedEntities=[UNKNOWN_SENDER, KNOWN_SENDER, ENVELOPE_SENDER, MAILBOX, UNNAMED_MAILBOX]), "responder": "email"}, RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run)[:-1], [
        ("Mail messages", ["From an unknown sender to sam@example.org | Invoice overdue",
                           "From billing@example.net to sam@example.org | Invoice overdue | Blocked",
                           "From bounce@mailer.example.net to sam@example.org | Invoice overdue | Delivered"]),
        ("Mailboxes", ["sam@example.org", "Shared finance"])])),
])

# The alerts section lists at most 30 alerts and counts the rest against the larger of the alerts
# that came with the incident and Sentinel's own count of them.
FORTY = [{"id": f"{ARM}/alerts/{i}", "properties": {"alertDisplayName": f"Alert {i}", "severity": "Low", "productName": PRODUCT, "timeGenerated": f"2026-01-09T21:{i:02d}:00Z"}} for i in range(1, 41)]

scenario("more than 30 alerts: 30 listed, the rest counted, then the Defender link", "responder-identity",
    envelope(alerts=FORTY, additionalData={"alertsCount": 40, "alertProductNames": [PRODUCT]}), RAISED, "Succeeded", [
    ("lines", lambda run: same(section(run, "Alerts"),
        [f"Alert {i} ({PRODUCT}, Low, 2026-01-09T21:{i:02d}:00Z)" for i in range(1, 31)] + ["Not listed here: 10 more, of 40 in all.", f"In the Microsoft Defender portal: {DEFENDER}"])),
    ("the ledger keeps every alert by its own id, the ten not listed too", lambda run: same(told(run, "HTTP_-_Record_ticket_on_ledger")[0], [str(i) for i in range(1, 41)])),
])

scenario("Sentinel counts more alerts than came with the incident: those are counted as not listed", "responder-identity",
    envelope(additionalData={"alertsCount": 5, "alertProductNames": [PRODUCT]}), RAISED, "Succeeded", [
    ("lines", lambda run: same(section(run, "Alerts"), ALERTS[:2] + ["Not listed here: 3 more, of 5 in all.", ALERTS[2]])),
])

scenario("an alert with no time generated gives its start time, and one with neither says so", "responder-identity",
    envelope(alerts=[{"properties": {"alertDisplayName": "One", "severity": "Low", "productName": PRODUCT, "startTimeUtc": "2026-01-09T20:00:00Z"}}, {"properties": {"alertDisplayName": "Two"}}]), RAISED, "Succeeded", [
    ("lines", lambda run: same(section(run, "Alerts")[:2], [f"One ({PRODUCT}, Low, 2026-01-09T20:00:00Z)", "Two (unknown product, no severity, no time given)"])),
])

scenario("two alerts that read alike are still two lines", "responder-identity",
    envelope(alerts=[{"id": "a1", "properties": {"alertDisplayName": "Same", "severity": "Low", "productName": PRODUCT, "timeGenerated": "2026-01-09T20:00:00Z"}},
                     {"id": "a2", "properties": {"alertDisplayName": "Same", "severity": "Low", "productName": PRODUCT, "timeGenerated": "2026-01-09T20:00:00Z"}}]), RAISED, "Succeeded", [
    ("lines", lambda run: same(section(run, "Alerts")[:2], [f"Same ({PRODUCT}, Low, 2026-01-09T20:00:00Z)"] * 2)),
])

# Purview: data loss prevention and insider risk, one responder, every ticket confidential and raised
# in the destination the render gives it (confidential, a ServiceNow destination).
DLP = "Microsoft Data Loss Prevention"
IRM = "Microsoft Insider Risk Management"
HANDLING = [
    "Confidential: this ticket names a person and what they did with the organisation's data.",
    "Do not contact or alert the subject, or anyone who might tell them.",
    "Microsoft Defender XDR does not pseudonymise this data, so share this ticket only with people cleared to see it.",
]
DLP_ALERTS = [
    {"id": "d1", "properties": {"alertDisplayName": "DLP policy (Finance data) matched for document (budget.xlsx) in SharePoint", "severity": "Medium", "productName": DLP,
                                "timeGenerated": "2026-01-09T21:58:00Z", "alertLink": "https://purview.microsoft.com/alerts/d1"}},
    {"id": "d2", "properties": {"alertDisplayName": "DLP policy (Finance data) matched for document (budget.xlsx) in SharePoint", "severity": "Medium", "productName": DLP,
                                "timeGenerated": "2026-01-09T21:59:00Z", "alertLink": "https://purview.microsoft.com/alerts/d2"}},
]
IRM_ALERTS = [
    {"id": "i1", "properties": {"alertDisplayName": "Data leaks", "severity": "High", "productName": IRM, "timeGenerated": "2026-01-09T20:00:00Z",
                                "description": "Sent 40 files to sam@example.org, then shared http://share.example.org/f with a guest.", "alertLink": "https://purview.microsoft.com/alerts/i1"}},
]
DLP_ENTITIES = [
    {"kind": "Account", "properties": {"accountName": "alex", "upnSuffix": "example.com", "aadUserId": "aaaaaaaa-0000-0000-0000-000000000001", "friendlyName": "alex"}},
    {"kind": "File", "properties": {"fileName": "budget.xlsx", "directory": "https://example.sharepoint.com/sites/finance/Shared Documents", "friendlyName": "budget.xlsx"}},
    {"kind": "File", "properties": {"fileName": "notes.txt", "directory": "C:\\Users\\alex", "friendlyName": "notes.txt"}},
    {"kind": "MailMessage", "properties": {"sender": "alex@example.com", "recipient": "sam@example.org", "subject": "Figures, see http://share.example.org", "deliveryAction": "Delivered"}},
    {"kind": "Mailbox", "properties": {"mailboxPrimaryAddress": "alex@example.com"}},
    {"kind": "Url", "properties": {"url": "http://share.example.org/f", "friendlyName": "http://share.example.org/f"}},
    {"kind": "Host", "properties": {"hostName": "pc01", "dnsDomain": "example.com", "friendlyName": "pc01"}},
    {"kind": "CloudApplication", "properties": {"appName": "Microsoft SharePoint Online"}},
]
PURVIEW_ACCOUNT = "alex | alex[@]example[.]com | object id aaaaaaaa-0000-0000-0000-000000000001"


def handed_to(responder, trigger):
    """The trigger as the dispatcher hands it to this responder."""
    return {**trigger, "responder": responder}


def purview(alerts, products, entities=None):
    return handed_to("purview", envelope(alerts=alerts, relatedEntities=entities if entities is not None else DLP_ENTITIES,
                                         additionalData={"alertsCount": len(alerts), "alertProductNames": products}))


scenario("purview: a confidential title, raised in its own destination, and the destination recorded on the ledger", "responder-purview",
    purview(DLP_ALERTS + IRM_ALERTS, [DLP, IRM]), RAISED, "Succeeded", [
    ("the title says it is confidential", lambda run: same(run.gave("Compose_-_Ticket")["title"], 'Confidential: Incident 7001: Unfamiliar sign-in properties for "alex"')),
    ("and so does the opened row, for whoever reads the incident table", lambda run: same(run.body("HTTP_-_Record_opened")[0]["Confidential"], True)),
    ("the open names the destination", lambda run: same((run.body("Workflow_-_Open_ticket")["operation"], run.body("Workflow_-_Open_ticket")["destination"]), ("open", "confidential"))),
    ("through the ticket Logic App of the destination's system", lambda run: same(callee(run, "Workflow_-_Open_ticket"), "logic-ldo-uks-dev-ticket-servicenow")),
    ("the ledger keeps the destination, for every later change", lambda run: same({key: run.body("HTTP_-_Record_ticket_on_ledger")[key] for key in ("State", "TicketSystem", "TicketDestination", "TicketId")},
        {"State": "open", "TicketSystem": "servicenow", "TicketDestination": "confidential", "TicketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"})),
    ("handling comes first", lambda run: same(sections(run)[0], ("Handling", HANDLING))),
    ("every part, in order, and the alerts last", lambda run: same(headings(run), [
        "Handling", "Subject accounts", "Insider risk indicators", "Policies and rules matched", "Files", "Mail messages", "Mailboxes",
        "URLs (made safe)", "Devices", "Cloud applications", "Alert links", "Triage", "Alerts"])),
])

scenario("purview: mail as Sentinel sends it, a sender that is an empty string and a mailbox with no address: named for what is known", "responder-purview",
    purview(DLP_ALERTS, [DLP], [UNKNOWN_SENDER, ENVELOPE_SENDER, UNNAMED_MAILBOX]), RAISED, "Succeeded", [
    ("mail", lambda run: same((section(run, "Mail messages"), section(run, "Mailboxes")),
        (["From an unknown sender to sam[@]example[.]org | Invoice overdue", "From bounce[@]mailer[.]example[.]net to sam[@]example[.]org | Invoice overdue | Delivered"], ["Shared finance"]))),
])

scenario("purview: the data loss prevention part, each policy and rule once, and every address made safe", "responder-purview", purview(DLP_ALERTS, [DLP]), RAISED, "Succeeded", [
    ("subject accounts", lambda run: same(section(run, "Subject accounts"), [PURVIEW_ACCOUNT])),
    ("policies and rules", lambda run: same(section(run, "Policies and rules matched"), ["DLP policy (Finance data) matched for document (budget.xlsx) in SharePoint"])),
    ("files", lambda run: same(section(run, "Files"), ["budget.xlsx | hxxps://example[.]sharepoint[.]com/sites/finance/Shared Documents", "notes.txt | C:\\Users\\alex"])),
    ("mail", lambda run: same((section(run, "Mail messages"), section(run, "Mailboxes")),
        (["From alex[@]example[.]com to sam[@]example[.]org | Figures, see hxxp://share.example.org | Delivered"], ["alex[@]example[.]com"]))),
    ("URLs", lambda run: same(section(run, "URLs (made safe)"), ["hxxp://share[.]example[.]org/f"])),
    ("devices", lambda run: same(section(run, "Devices"), ["pc01 | pc01[.]example[.]com"])),
    ("cloud applications", lambda run: same(section(run, "Cloud applications"), ["Microsoft SharePoint Online"])),
    ("alert links, left to be opened", lambda run: same(section(run, "Alert links"), [
        "DLP policy (Finance data) matched for document (budget.xlsx) in SharePoint: https://purview.microsoft.com/alerts/d1",
        "DLP policy (Finance data) matched for document (budget.xlsx) in SharePoint: https://purview.microsoft.com/alerts/d2"])),
    ("no insider risk part", lambda run: same(section(run, "Insider risk indicators"), None)),
])

scenario("purview: the insider risk part, the subject and what the alert says they did, and nothing of data loss prevention", "responder-purview",
    purview(IRM_ALERTS, [IRM], entities=DLP_ENTITIES[:1]), RAISED, "Succeeded", [
    ("still confidential", lambda run: same((run.gave("Compose_-_Ticket")["title"].startswith("Confidential: "), sections(run)[0][0]), (True, "Handling"))),
    ("subject accounts", lambda run: same(section(run, "Subject accounts"), [PURVIEW_ACCOUNT])),
    ("indicators, with web and mail addresses made safe", lambda run: same(section(run, "Insider risk indicators"),
        ["Data leaks: Sent 40 files to sam[@]example.org, then shared hxxp://share.example.org/f with a guest."])),
    ("only the parts with something in them", lambda run: same(headings(run), ["Handling", "Subject accounts", "Insider risk indicators", "Alert links", "Triage", "Alerts"])),
])

scenario("purview with Jira for new tickets: still raised in its ServiceNow destination, through ServiceNow's ticket Logic App", "jira-responder-purview",
    purview(DLP_ALERTS, [DLP]), RAISED, "Succeeded", [
    ("the ticket Logic App called", lambda run: same(callee(run, "Workflow_-_Open_ticket"), "logic-ldo-uks-dev-jira-ticket-servicenow")),
    ("asked once, as every responder asks", lambda run: same(run.sent("Workflow_-_Open_ticket").get("retryPolicy"), {"type": "none"})),
    ("the destination", lambda run: same(run.body("Workflow_-_Open_ticket")["destination"], "confidential")),
])

# Defender XDR: the incident as Defender knows it, MITRE ATT&CK, and the entities, made safe.
XDR_ENTITIES = [
    {"kind": "Account", "properties": {"accountName": "alex", "upnSuffix": "example.com", "aadUserId": "aaaaaaaa-0000-0000-0000-000000000001", "friendlyName": "alex"}},
    {"kind": "Host", "properties": {"hostName": "pc01", "dnsDomain": "example.com", "friendlyName": "pc01"}},
    {"kind": "Ip", "properties": {"address": "203.0.113.7"}},
    {"kind": "Ip", "properties": {"address": "2001:db8::7"}},
    {"kind": "File", "properties": {"fileName": "payload.exe", "directory": "C:\\Users\\alex\\Downloads", "friendlyName": "payload.exe"}},
    {"kind": "FileHash", "properties": {"algorithm": "SHA256", "hashValue": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}},
    {"kind": "Url", "properties": {"url": "https://bad.example.net/x"}},
    {"kind": "DnsResolution", "properties": {"domainName": "bad.example.net"}},
]

scenario("xdr: the Defender incident, MITRE ATT&CK, and the accounts, devices, addresses and files, made safe", "responder-xdr",
    handed_to("xdr", envelope(relatedEntities=XDR_ENTITIES,
                              additionalData={"alertsCount": 2, "alertProductNames": ["Microsoft Defender XDR"], "tactics": ["InitialAccess", "Execution"], "techniques": ["T1078", "T1204"]})),
    RAISED, "Succeeded", [
    ("no prefix and no destination", lambda run: same((run.gave("Compose_-_Ticket")["title"][:9], run.body("Workflow_-_Open_ticket")["destination"]), ("Incident ", ""))),
    ("sections", lambda run: same(sections(run)[:-1], [
        ("Microsoft Defender XDR incident", ["Incident id: 7001", f"Link: {DEFENDER}"]),
        ("MITRE ATT&CK", ["Tactics: InitialAccess, Execution", "Techniques: T1078, T1204"]),
        ("Accounts", [PURVIEW_ACCOUNT]),
        ("Devices", ["pc01 | pc01[.]example[.]com"]),
        ("IP addresses (made safe)", ["203[.]0[.]113[.]7", "2001[:]db8[:][:]7"]),
        ("Files", ["payload.exe | C:\\Users\\alex\\Downloads"]),
        ("File hashes", ["SHA256: e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"]),
        ("URLs (made safe)", ["hxxps://bad[.]example[.]net/x"]),
        ("Domains (made safe)", ["bad[.]example[.]net"])])),
])

scenario("xdr: an incident with no Defender id, link or MITRE data leaves those parts out", "responder-xdr",
    handed_to("xdr", without(ENVELOPE, "providerIncidentId")), RAISED, "Succeeded", [
    ("sections", lambda run: same(headings(run), ["Accounts", "Devices", "IP addresses (made safe)", "URLs (made safe)", "Alerts"])),
    ("the alerts end without a Defender link", lambda run: same(section(run, "Alerts"), ALERTS[:2])),
])

# Once a workspace is in the Defender portal, Microsoft says incidents reach ticketing integrations
# without their description, so the summary falls back to the alerts rather than to nothing.
MANY_ALERTS = [{"properties": {"alertDisplayName": f"Alert {i}", "severity": "Low", "productName": PRODUCT}} for i in range(1, 8)]

scenario("no description: the summary lists the alerts instead", "responder-identity", envelope(description=""), RAISED, "Succeeded", [
    ("summary", lambda run: same(run.gave("Compose_-_Ticket")["summary"],
        f"No description came with the incident. Its alerts: Unfamiliar sign-in properties ({PRODUCT}, High); Atypical travel ({PRODUCT}, Medium).")),
])

scenario("no description and many alerts: the summary lists five and counts the rest", "responder-identity",
    envelope(description="", alerts=MANY_ALERTS), RAISED, "Succeeded", [
    ("summary", lambda run: same(run.gave("Compose_-_Ticket")["summary"],
        "No description came with the incident. Its alerts: " + "; ".join(f"Alert {i} ({PRODUCT}, Low)" for i in range(1, 6)) + "; and 2 more.")),
])

scenario("the incident was taken over before this run (412): a duplicate, no ticket", "responder-identity", ENVELOPE,
    {"HTTP_-_Take_incident": refused(412), "HTTP_-_Confirm_take": rows(row('W/"moved"', State="claimed", ClaimedBy="a-later-dispatcher-run")), "HTTP_-_Record_duplicate": ok(204)}, "Succeeded", [
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "held")),
    ("no ticket", lambda run: idle(run, "Workflow_-_Open_ticket")),
    ("row", lambda run: same(run.body("HTTP_-_Record_duplicate")[0]["Stage"], "duplicate")),
])

scenario("the take's answer was lost and retried (412, but the row is this run's): carries on", "responder-identity", ENVELOPE,
    {**RAISED, "HTTP_-_Take_incident": refused(412)}, "Succeeded", [
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "ours")),
])

scenario("the take is refused (403) and the row is unchanged: the run fails", "responder-identity", ENVELOPE,
    {"HTTP_-_Take_incident": refused(403), "HTTP_-_Confirm_take": rows(row(ETAG, State="claimed", ClaimedBy="dispatcher-run")), **EXIT}, "Failed", [
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "refused")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Take_incident failed (403)")),
    ("failed row", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Responder"], run.body("HTTP_-_Record_failure")[0]["Decision"], run.body("HTTP_-_Record_failure")[0]["Confidential"]), ("identity", "open", False))),
    ("comment id", lambda run: same(run.sent("HTTP_-_Comment_failure_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000f2-2222-3333-4444-555555555555")),
], exit=True)

scenario("a confidential responder's run fails: its failed row still says the incident is confidential", "responder-purview", handed_to("purview", ENVELOPE),
    {"HTTP_-_Take_incident": refused(403), "HTTP_-_Confirm_take": rows(row(ETAG, State="claimed", ClaimedBy="dispatcher-run")), **EXIT}, "Failed", [
    ("failed row", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Responder"], run.body("HTTP_-_Record_failure")[0]["Stage"], run.body("HTTP_-_Record_failure")[0]["Confidential"]), ("purview", "failed", True))),
], exit=True)

# The trigger's schema refuses an envelope with no row version, or an empty one, before a run starts
# (see the refusals below). This is the run's own guard behind it, so the scenario goes past the
# trigger on purpose.
scenario("a call that carries no row version is refused: the take is never unconditional", "responder-identity", {**ENVELOPE, "ledgerEtag": ""},
    {"HTTP_-_Take_incident": refused(400), "HTTP_-_Confirm_take": rows(row('W/"h0"', State="claimed", ClaimedBy="dispatcher-run")), **EXIT}, "Failed", [
    ("the take cannot match any row", lambda run: same(run.sent("HTTP_-_Take_incident")["headers"]["If-Match"], "missing")),
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "refused")),
    ("no ticket", lambda run: idle(run, "Workflow_-_Open_ticket")),
], exit=True, fits=False)

scenario("the ticket system refuses: the run fails with what it said, and the ledger is not touched", "responder-identity", ENVELOPE,
    {**TAKEN, "Workflow_-_Open_ticket": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Create_ticket failed (403): User Not Authorized"}}), **EXIT}, "Failed", [
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_ticket_on_ledger")),
    ("what failed", lambda run: same("User Not Authorized" in run.gave("Compose_-_Failure_detail") and run.gave("Compose_-_Failure_detail").startswith("Workflow_-_Open_ticket failed (502): "), True)),
], exit=True)

scenario("an answer with no ticket id is refused before the ledger is written", "responder-identity", ENVELOPE,
    {**TAKEN, "Workflow_-_Open_ticket": ok(200, {"ticketSystem": "servicenow", "ticketId": "", "ticketNumber": ""}), **EXIT}, "Failed", [
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_ticket_on_ledger")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The ticket Logic App answered without a ticket id, so nothing was recorded")),
], exit=True)

scenario("the ticket already existed: the opened row says so", "responder-identity", ENVELOPE,
    {**RAISED, "Workflow_-_Open_ticket": ok(200, {**TICKET, "created": False})}, "Succeeded", [
    ("detail", lambda run: starts(run.body("HTTP_-_Record_opened")[0]["Detail"], "The ticket already existed for this correlation id.")),
])

# Skipped -----------------------------------------------------------------------------------------

SKIP = handed_to("skipped", envelope(additionalData={"alertsCount": 2, "alertProductNames": [MDA]}))
SKIP_TAKEN = {"HTTP_-_Take_incident": ok(204), "HTTP_-_Confirm_take": rows(row('W/"h1"', State="claimed", ClaimedBy="dispatcher-run", Responder="skipped", ResponderRunId="offline"))}
SKIP_RECORDED = {**SKIP_TAKEN, "HTTP_-_Comment_on_incident": ok(201), "HTTP_-_Record_skipped": ok(204), "HTTP_-_Record_skip_on_ledger": ok(204)}
EVERY_ALERT = "every alert on it comes from a product no ticket is raised for"

scenario("skipped: takes the incident, comments on it, writes the skipped row and marks the ledger last; no ticket Logic App is called", "skipped", SKIP, SKIP_RECORDED, "Succeeded", [
    ("the take names this run and leaves the state alone", lambda run: same({key: value for key, value in run.body("HTTP_-_Take_incident").items() if key != "LastTouched"}, {"Responder": "skipped", "ResponderRunId": "offline"})),
    ("only with the row version the dispatcher held", lambda run: same(run.sent("HTTP_-_Take_incident")["headers"]["If-Match"], ETAG)),
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "ours")),
    ("the comment has the id a responder's ticket comment has, so a ticket raised later takes its place", lambda run: same(run.sent("HTTP_-_Comment_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000c1-2222-3333-4444-555555555555")),
    ("the comment says there is no ticket, that it is a decision, and why", lambda run: same(run.body("HTTP_-_Comment_on_incident")["properties"]["message"],
        f"No ticket is raised for this incident, by design: {EVERY_ALERT}. Its alerts' products: {MDA}. The incident is left as it is for whoever works it, "
        f"and a ticket is raised if an alert from a product that is ticketed joins it. Correlation id: {CID}.")),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_skipped")[0][key] for key in ("Stage", "Decision", "Responder", "TicketSystem", "TicketId", "TicketNumber", "TicketUrl", "Confidential", "Detail")},
        {"Stage": "skipped", "Decision": "open", "Responder": "skipped", "TicketSystem": "", "TicketId": "", "TicketNumber": "", "TicketUrl": "", "Confidential": False,
         "Detail": f"{BY_DESIGN}: {EVERY_ALERT}. Products: {MDA.lower()}"})),
    ("one row", lambda run: same(len(run.body("HTTP_-_Record_skipped")), 1)),
    ("the ledger is marked skipped, with the products", lambda run: same({key: run.body("HTTP_-_Record_skip_on_ledger")[key] for key in ("State", "SkippedProducts")}, {"State": "skipped", "SkippedProducts": MDA.lower()})),
    ("only with the row version this run confirmed", lambda run: same(run.sent("HTTP_-_Record_skip_on_ledger")["headers"]["If-Match"], 'W/"h1"')),
    ("everything it called", lambda run: same(called(run), sorted(SKIP_RECORDED))),
    ("the incident is not changed: the only call to Microsoft Sentinel is the comment", lambda run: same([name for name in called(run) if urllib.parse.urlsplit(str(run.sent(name).get("uri", ""))).hostname == "management.azure.com"], ["HTTP_-_Comment_on_incident"])),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("skipped: an incident sent here by its label says so, and names the products it has", "skipped",
    handed_to("skipped", envelope(labels=[{"labelName": "rehearsal", "labelType": "User"}, {"labelName": "Route:Skipped", "labelType": "User"}])), SKIP_RECORDED, "Succeeded", [
    ("why", lambda run: same(run.gave("Compose_-_Reason"), "it carries the label route:skipped")),
    ("row", lambda run: same(run.body("HTTP_-_Record_skipped")[0]["Detail"], f"{BY_DESIGN}: it carries the label route:skipped. Products: {PRODUCT.lower()}")),
    ("comment", lambda run: starts(run.body("HTTP_-_Comment_on_incident")["properties"]["message"], f"No ticket is raised for this incident, by design: it carries the label route:skipped. Its alerts' products: {PRODUCT}. ")),
])

NO_PRODUCTS = without(handed_to("skipped", ENVELOPE), "alerts", "relatedEntities", "description")
NO_PRODUCTS["incident"]["properties"]["labels"] = [{"labelName": "route:skipped", "labelType": "User"}]

scenario("skipped: an incident with no products recorded, sent here by its label", "skipped", NO_PRODUCTS, SKIP_RECORDED, "Succeeded", [
    ("row", lambda run: same(run.body("HTTP_-_Record_skipped")[0]["Detail"], f"{BY_DESIGN}: it carries the label route:skipped. Products: ")),
    ("comment", lambda run: holds(run.body("HTTP_-_Comment_on_incident")["properties"]["message"], "Its alerts' products: none recorded. ")),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_skip_on_ledger")["SkippedProducts"], "")),
])

scenario("skipped: an incident that holds a confidential product's alert is still marked confidential in the table", "skipped",
    handed_to("skipped", envelope(additionalData={"alertsCount": 1, "alertProductNames": ["Microsoft Purview Data Loss Prevention"]})), SKIP_RECORDED, "Succeeded", [
    ("confidential", lambda run: same(run.gave("Compose_-_Confidential"), True)),
    ("row", lambda run: same(run.body("HTTP_-_Record_skipped")[0]["Confidential"], True)),
])

scenario("skipped: handed an incident whose claim was taken over, it records what the run that resumed it decided", "skipped", {**SKIP, "decision": "resume"}, SKIP_RECORDED, "Succeeded", [
    ("row", lambda run: same(run.body("HTTP_-_Record_skipped")[0]["Decision"], "resume")),
])

scenario("skipped: the incident was taken over before this run (412): a duplicate, and nothing is said on the incident", "skipped", SKIP,
    {"HTTP_-_Take_incident": refused(412), "HTTP_-_Confirm_take": rows(row('W/"moved"', State="claimed", ClaimedBy="a-later-dispatcher-run")), "HTTP_-_Record_duplicate": ok(204)}, "Succeeded", [
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "held")),
    ("no comment", lambda run: idle(run, "HTTP_-_Comment_on_incident")),
    ("the ledger is not marked", lambda run: idle(run, "HTTP_-_Record_skip_on_ledger")),
    ("row", lambda run: same((run.body("HTTP_-_Record_duplicate")[0]["Stage"], run.body("HTTP_-_Record_duplicate")[0]["Responder"]), ("duplicate", "skipped"))),
])

scenario("skipped: the take's answer was lost and retried (412, but the row is this run's): carries on", "skipped", SKIP,
    {**SKIP_RECORDED, "HTTP_-_Take_incident": refused(412)}, "Succeeded", [
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "ours")),
    ("the ledger is marked", lambda run: same(run.body("HTTP_-_Record_skip_on_ledger")["State"], "skipped")),
])

scenario("skipped: the take is refused (403) and the row is unchanged: the run fails", "skipped", SKIP,
    {"HTTP_-_Take_incident": refused(403), "HTTP_-_Confirm_take": rows(row(ETAG, State="claimed", ClaimedBy="dispatcher-run")), **EXIT}, "Failed", [
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "refused")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Take_incident failed (403)")),
    ("failed row", lambda run: same({key: run.body("HTTP_-_Record_failure")[0][key] for key in ("Stage", "Responder", "Decision", "Confidential")}, {"Stage": "failed", "Responder": "skipped", "Decision": "open", "Confidential": False})),
    ("the failure comment has an id of its own, apart from the comment that says there is no ticket", lambda run: same(run.sent("HTTP_-_Comment_failure_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000f4-2222-3333-4444-555555555555")),
], exit=True)

scenario("skipped: a failed run on an incident that holds a confidential product's alert still says so", "skipped",
    handed_to("skipped", envelope(additionalData={"alertsCount": 1, "alertProductNames": ["Microsoft Data Loss Prevention"]})),
    {"HTTP_-_Take_incident": refused(403), "HTTP_-_Confirm_take": rows(row(ETAG, State="claimed", ClaimedBy="dispatcher-run")), **EXIT}, "Failed", [
    ("failed row", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Confidential"], True)),
], exit=True)

# The trigger's schema refuses an envelope with no row version before a run starts (see the refusals
# below). This is the run's own guard behind it, so the scenario goes past the trigger on purpose.
scenario("skipped: a call that carries no row version is refused: the take is never unconditional", "skipped", {**SKIP, "ledgerEtag": ""},
    {"HTTP_-_Take_incident": refused(400), "HTTP_-_Confirm_take": rows(row('W/"h0"', State="claimed", ClaimedBy="dispatcher-run")), **EXIT}, "Failed", [
    ("the take cannot match any row", lambda run: same(run.sent("HTTP_-_Take_incident")["headers"]["If-Match"], "missing")),
    ("take state", lambda run: same(run.gave("Compose_-_Take_state"), "refused")),
    ("no comment", lambda run: idle(run, "HTTP_-_Comment_on_incident")),
], exit=True, fits=False)

scenario("skipped: the comment cannot be written (403): the run fails with no row and the ledger not marked, so the run that takes the claim over does it all again", "skipped", SKIP,
    {**SKIP_TAKEN, "HTTP_-_Comment_on_incident": refused(403, {"error": {"code": "AuthorizationFailed"}}), **EXIT}, "Failed", [
    ("no skipped row", lambda run: idle(run, "HTTP_-_Record_skipped")),
    ("the ledger is not marked", lambda run: idle(run, "HTTP_-_Record_skip_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Comment_on_incident failed (403): ")),
], exit=True)

scenario("skipped: the skipped row cannot be written (503): the ledger is not marked", "skipped", SKIP,
    {**SKIP_TAKEN, "HTTP_-_Comment_on_incident": ok(201), "HTTP_-_Record_skipped": refused(503), **EXIT}, "Failed", [
    ("the ledger is not marked", lambda run: idle(run, "HTTP_-_Record_skip_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Record_skipped failed (503)")),
], exit=True)

scenario("skipped: the ledger write is refused (412, the run was overtaken): the run fails with the comment and the row already written", "skipped", SKIP,
    {**SKIP_RECORDED, "HTTP_-_Record_skip_on_ledger": refused(412), **EXIT}, "Failed", [
    ("the comment was written", lambda run: same(run.status("HTTP_-_Comment_on_incident"), "Succeeded")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Record_skip_on_ledger failed (412)")),
], exit=True)

# The ServiceNow ticket Logic App -------------------------------------------------------------------

SID = "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"
LINK = "https://example.service-now.com/nav_to.do?uri=%2Fsn_si_incident.do%3Fsys_id%3D"
RECORD = {"sys_id": SID, "number": "SIR0010042", "active": "true", "correlation_id": CID}
ASKED = {
    "title": 'Incident 7001: Unfamiliar sign-in properties for "alex"',
    "severity": "High",
    "category": "identity",
    "summary": "A sign-in from an unfamiliar location.",
    "sourceUrl": "https://security.microsoft.com/incident2/7001/overview",
    "facts": [{"name": "Incident number", "value": "7001"}, {"name": "Tactics", "value": ""}, {"name": "Owner", "value": "Unassigned"}],
    "sections": [{"heading": "Alerts", "lines": ["One", "Two"]}, {"heading": "Accounts", "lines": ["alex"]}],
}


def ask(**request):
    return {"correlationId": CID, **request}


def held(**changes):
    """The read a note, a close or a reopen makes before it changes anything: the ticket the request
    names, carrying the request's correlation id, open unless the changes say otherwise."""
    return {"HTTP_-_Read_ticket": ok(200, {"result": [{**RECORD, "state": "16", **changes}]})}


TRIES = {"type": "fixed", "count": 2, "interval": "PT10S"}


scenario("open: no ticket carries the correlation id, so one is created", "ticket-servicenow", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("lookup: an open ticket before a closed one, then the oldest", lambda run: same(run.sent("HTTP_-_Find_ticket")["queries"]["sysparm_query"], f"correlation_id={CID}^ORDERBYDESCactive^ORDERBYsys_created_on")),
    ("table", lambda run: same(run.sent("HTTP_-_Create_ticket")["uri"], "https://example.service-now.com/api/now/table/sn_si_incident")),
    ("identity", lambda run: same(run.sent("HTTP_-_Create_ticket")["authentication"]["type"], "ManagedServiceIdentity")),
    ("the create is never sent twice", lambda run: same(run.sent("HTTP_-_Create_ticket").get("retryPolicy"), {"type": "none"})),
    ("the lookup is tried three times at most", lambda run: same(run.sent("HTTP_-_Find_ticket").get("retryPolicy"), TRIES)),
    ("it asks for the correlation id back", lambda run: same(run.sent("HTTP_-_Find_ticket")["queries"]["sysparm_fields"], "sys_id,number,active,state,correlation_id")),
    ("fields", lambda run: same({key: value for key, value in run.body("HTTP_-_Create_ticket").items() if key != "description"},
        {"contact_type": "integration", "short_description": ASKED["title"], "correlation_id": CID, "correlation_display": "Microsoft Sentinel", "severity": "1"})),
    ("description", lambda run: same(run.body("HTTP_-_Create_ticket")["description"],
        "A sign-in from an unfamiliar location.\n\nIncident number: 7001\nOwner: Unassigned\n\nAlerts\n- One\n- Two\n\nAccounts\n- alex\n\nSource: https://security.microsoft.com/incident2/7001/overview")),
    ("answer", lambda run: same(run.body("Response_-_Created"), TICKET)),
])

scenario("open: a request that gives no link, as a caller of intake may: the description ends with its last section and no empty line for one", "ticket-servicenow",
    ask(operation="open", ticket={key: value for key, value in ASKED.items() if key != "sourceUrl"}),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("description", lambda run: same(run.body("HTTP_-_Create_ticket")["description"],
        "A sign-in from an unfamiliar location.\n\nIncident number: 7001\nOwner: Unassigned\n\nAlerts\n- One\n- Two\n\nAccounts\n- alex")),
])

scenario("open: a link that is an empty string is no link", "ticket-servicenow", ask(operation="open", ticket={**ASKED, "sourceUrl": ""}),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("description", lambda run: same(run.body("HTTP_-_Create_ticket")["description"].rsplit("\n", 1)[-1], "- alex")),
])

scenario("open: a ticket already carries the correlation id, so none is created", "ticket-servicenow", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Find_ticket": ok(200, {"result": [{**RECORD, "active": "false"}]})}, "Succeeded", [
    ("nothing created", lambda run: idle(run, "HTTP_-_Create_ticket")),
    ("answer", lambda run: same({key: run.body("Response_-_Found")[key] for key in ("ticketNumber", "state", "created")}, {"ticketNumber": "SIR0010042", "state": "closed", "created": False})),
])

scenario("open: a long title is cut to fit, and a severity with no mapping is sent empty", "ticket-servicenow", ask(operation="open", ticket={**ASKED, "title": "T" * 400, "severity": "Odd"}),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("title", lambda run: same(len(run.body("HTTP_-_Create_ticket")["short_description"]), 160)),
    ("severity", lambda run: same(run.body("HTTP_-_Create_ticket")["severity"], "")),
])

scenario("open: a ticket with nothing but a title", "ticket-servicenow", ask(operation="open", ticket={"title": "Only a title"}),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("created", lambda run: same(run.status("HTTP_-_Create_ticket"), "Succeeded")),
])

scenario("note", "ticket-servicenow", ask(operation="note", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", note="The incident changed.\n- Status: New to Active"),
    {**held(), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("record", lambda run: same(run.sent("HTTP_-_Add_note")["uri"], "https://example.service-now.com/api/now/table/sn_si_incident/9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")),
    ("fields", lambda run: same(run.body("HTTP_-_Add_note"), {"work_notes": "The incident changed.\n- Status: New to Active"})),
    ("the ticket is read first, by its id and the correlation id together", lambda run: same(
        (run.sent("HTTP_-_Read_ticket")["uri"], run.sent("HTTP_-_Read_ticket")["queries"]["sysparm_query"], run.sent("HTTP_-_Read_ticket")["queries"]["sysparm_fields"]),
        ("https://example.service-now.com/api/now/table/sn_si_incident", f"sys_id={SID}^correlation_id={CID}", "sys_id,number,active,state,correlation_id"))),
    ("each call is tried three times at most", lambda run: same((run.sent("HTTP_-_Read_ticket").get("retryPolicy"), run.sent("HTTP_-_Add_note").get("retryPolicy")), (TRIES, TRIES))),
    ("answer", lambda run: same(run.body("Response_-_Noted")["created"], False)),
])

scenario("close", "ticket-servicenow", ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", resolution="The incident was closed. Classification: TruePositive."),
    {**held(), "HTTP_-_Close_ticket": ok(200, {"result": {**RECORD, "active": "false", "state": "3"}})}, "Succeeded", [
    ("fields", lambda run: same(run.body("HTTP_-_Close_ticket"), {"state": "3", "close_notes": "The incident was closed. Classification: TruePositive."})),
    ("the state is asked for back", lambda run: same(run.sent("HTTP_-_Close_ticket")["queries"]["sysparm_fields"], "sys_id,number,active,state")),
    ("answer", lambda run: same(run.body("Response_-_Closed")["state"], "closed")),
])

# ServiceNow refuses a close in one of two ways. A write rule on a field drops the change and the
# answer is 200 with the record as it was; a business rule that stops the update answers 403, as the
# stock rule that keeps a security incident open while it has open response tasks did when tried
# live on 21 Dec 2026. Neither is a fault of this workflow: both are answered with the ticket, still
# open, and what refused the close, and the run does not fail, so no alert is raised for a ticket
# that only needs someone to act on it.
scenario("close: ServiceNow keeps the ticket open, so the caller is given the ticket, still open, and why, and the run does not fail", "ticket-servicenow",
    ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", resolution="The incident was closed."),
    {**held(), "HTTP_-_Close_ticket": ok(200, {"result": {**RECORD, "state": "16"}})}, "Succeeded", [
    ("answer", lambda run: same((run.sent("Response_-_Not_closed")["statusCode"], run.body("Response_-_Not_closed")),
        (200, {"ticketSystem": "servicenow", "ticketId": SID, "ticketNumber": "SIR0010042", "ticketUrl": f"{LINK}{SID}", "state": "open", "created": False,
               "refused": "ServiceNow kept the ticket in state 16 rather than close it: a write rule or a business rule kept the change from landing."}))),
    ("no answer says closed", lambda run: idle(run, "Response_-_Closed")),
])

ABORTED = {"error": {"message": "Operation Failed", "detail": "Operation against file 'sn_si_incident' was aborted by Business Rule "
           "'Disallow closure with open response task^0a1b'. Business Rule Stack:Disallow closure with open response task"}, "status": "failure"}
CLOSE = ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", resolution="The incident was closed.")

scenario("close: ServiceNow refuses out loud (403), so the caller is given the ticket, still open, and ServiceNow's own words, and the run does not fail", "ticket-servicenow",
    CLOSE, {**held(), "HTTP_-_Close_ticket": refused(403, ABORTED)}, "Succeeded", [
    ("answer", lambda run: same((run.sent("Response_-_Close_refused")["statusCode"], run.body("Response_-_Close_refused")),
        (200, {"ticketSystem": "servicenow", "ticketId": SID, "ticketNumber": "SIR0010042", "ticketUrl": f"{LINK}{SID}", "state": "open", "created": False,
               "refused": "ServiceNow refused to close the ticket (403): Operation against file 'sn_si_incident' was aborted by Business Rule "
                          "'Disallow closure with open response task^0a1b'. Business Rule Stack:Disallow closure with open response task"}))),
    ("no answer says closed", lambda run: idle(run, "Response_-_Closed")),
    ("nor that the close failed", lambda run: idle(run, "Response_-_Close_failed")),
    # Azure ends this run Failed unless it is ended outright: the step that follows only a close
    # that worked is skipped, and a step skipped after a failure counts as one nothing handled.
    # The evaluator here does not model that, so the gate's unended_catches rule holds the shape.
    ("the run is ended as succeeded outright", lambda run: same(run.status("Terminate_-_Close_refused"), "Succeeded")),
])

# The refusal goes onto the ticket for a person to read, so it is ServiceNow's words and not the
# whole of its answer, whatever form the answer takes.
for title, answer, words in [
    ("an error with a message and no detail gives the message", {"error": {"message": "Operation Failed"}, "status": "failure"}, "Operation Failed"),
    ("an error that is one line of text gives the line", {"error": "Forbidden by policy"}, "Forbidden by policy"),
    ("an answer that is not JSON is quoted as it came", "<html>Forbidden</html>", "<html>Forbidden</html>"),
    ("an answer with no error in it is quoted as it came", {"status": "failure"}, None),
    ("no answer at all says no reason was given", None, "no reason was given"),
]:
    scenario(f"close: a refusal out loud (403) is told in ServiceNow's words: {title}", "ticket-servicenow", CLOSE,
        {**held(), "HTTP_-_Close_ticket": refused(403, answer)}, "Succeeded", [
        ("refused", (lambda words: lambda run: starts(run.body("Response_-_Close_refused")["refused"], "ServiceNow refused to close the ticket (403): ") if words is None
            else same(run.body("Response_-_Close_refused")["refused"], f"ServiceNow refused to close the ticket (403): {words}"))(words)),
        ("the ticket is still the caller's own", lambda run: same((run.body("Response_-_Close_refused")["ticketNumber"], run.body("Response_-_Close_refused")["state"]), ("SIR0010042", "open"))),
    ])

scenario("close: a long refusal is cut to 300 characters", "ticket-servicenow", CLOSE,
    {**held(), "HTTP_-_Close_ticket": refused(403, {"error": {"message": "Operation Failed", "detail": "x" * 900}})}, "Succeeded", [
    ("refused", lambda run: same(run.body("Response_-_Close_refused")["refused"], "ServiceNow refused to close the ticket (403): " + "x" * 300)),
])

scenario("close: any other failure of the close is answered 502, and the run fails", "ticket-servicenow",
    ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", resolution="The incident was closed."),
    {**held(), "HTTP_-_Close_ticket": refused(500, {"error": {"message": "Internal error"}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Close_failed")["statusCode"], run.body("Response_-_Close_failed")["error"]["code"]), (502, "TicketFailed"))),
    ("what failed", lambda run: starts(run.body("Response_-_Close_failed")["error"]["message"], "HTTP_-_Close_ticket failed (500): ")),
    ("in ServiceNow's words", lambda run: holds(run.body("Response_-_Close_failed")["error"]["message"], "Internal error")),
    ("not told it was refused", lambda run: idle(run, "Response_-_Close_refused")),
])

scenario("close: a ticket someone cancelled first reads as closed", "ticket-servicenow", ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"),
    {**held(), "HTTP_-_Close_ticket": ok(200, {"result": {**RECORD, "active": "false", "state": "7"}})}, "Succeeded", [
    ("answer", lambda run: same(run.body("Response_-_Closed")["state"], "closed")),
])

scenario("close: the ticket is closed already, so nothing is written to it and the answer says closed", "ticket-servicenow",
    ask(operation="close", ticketId=SID, resolution="The incident was closed."), held(active="false", state="3"), "Succeeded", [
    ("answer", lambda run: same((run.body("Response_-_Closed_already")["state"], run.body("Response_-_Closed_already")["ticketNumber"], run.body("Response_-_Closed_already")["created"]), ("closed", "SIR0010042", False))),
    ("nothing written", lambda run: same(called(run), ["HTTP_-_Read_ticket"])),
])

scenario("close with a destination: a ticket someone resolved already keeps their resolution", "ticket-servicenow",
    ask(operation="close", ticketId=SID, destination="platform-outages", resolution="Azure Monitor resolved the alert."), held(active="true", state="6"), "Succeeded", [
    ("read in that destination's table", lambda run: same(run.sent("HTTP_-_Read_ticket")["uri"], "https://example.service-now.com/api/now/table/incident")),
    ("nothing written", lambda run: same(called(run), ["HTTP_-_Read_ticket"])),
    ("answer", lambda run: same(run.body("Response_-_Closed_already")["state"], "closed")),
])

# The fence. A note, a close and a reopen only ever change a ticket that carries the request's
# correlation id: tried live on 21 Dec 2026, a note sent through intake under one correlation id
# landed on another incident's ticket, because nothing compared the two.
for operation in ("note", "close", "reopen"):
    scenario(f"{operation}: no ticket with that id carries the correlation id, so it is refused with a 409 and nothing is changed", "ticket-servicenow",
        ask(operation=operation, ticketId=SID, note="The disk was cleared.", resolution="Done."), {"HTTP_-_Read_ticket": ok(200, {"result": []})}, "Succeeded", [
        ("refused", lambda run: same((run.sent("Response_-_Ticket_mismatch")["statusCode"], run.body("Response_-_Ticket_mismatch")["error"]["code"]), (409, "TicketMismatch"))),
        ("why", lambda run: starts(run.body("Response_-_Ticket_mismatch")["error"]["message"], f"No ticket {SID} in sn_si_incident carries the correlation id {CID}, as far as this identity can read")),
        ("nothing changed", lambda run: same(called(run), ["HTTP_-_Read_ticket"])),
    ])

scenario("note: ServiceNow answers the read with a ticket that carries another correlation id, so it is refused all the same", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note="The disk was cleared."), {"HTTP_-_Read_ticket": ok(200, {"result": [{**RECORD, "correlation_id": "another-incident"}]})}, "Succeeded", [
    ("refused", lambda run: same((run.sent("Response_-_Ticket_mismatch")["statusCode"], run.body("Response_-_Ticket_mismatch")["error"]["code"]), (409, "TicketMismatch"))),
    ("nothing changed", lambda run: same(called(run), ["HTTP_-_Read_ticket"])),
])

# ServiceNow's search does not tell capital letters from small ones: tried live on 21 Dec 2026, a
# lookup by an id in capitals found the ticket that carries it in small letters. To ServiceNow they
# are one id, so they are one id here.
scenario("note: the request gives the correlation id in other capitals than the ticket carries, and it is the same ticket", "ticket-servicenow",
    {"operation": "note", "correlationId": "CHANGE-4471", "ticketId": SID, "note": "The disk was cleared."},
    {"HTTP_-_Read_ticket": ok(200, {"result": [{**RECORD, "correlation_id": "change-4471"}]}), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("not refused", lambda run: idle(run, "Response_-_Ticket_mismatch")),
    ("noted", lambda run: same(run.body("HTTP_-_Add_note"), {"work_notes": "The disk was cleared."})),
])

scenario("open: the lookup answers with the ticket of the same id in other capitals, and it is taken, not made again", "ticket-servicenow",
    {"operation": "open", "correlationId": "Change-4471", "ticket": ASKED},
    {"HTTP_-_Find_ticket": ok(200, {"result": [{**RECORD, "correlation_id": "CHANGE-4471"}]})}, "Succeeded", [
    ("taken", lambda run: same((run.body("Response_-_Found")["ticketNumber"], run.body("Response_-_Found")["created"]), ("SIR0010042", False))),
    ("nothing created", lambda run: idle(run, "HTTP_-_Create_ticket")),
])

scenario("note: ServiceNow answers the read with a ticket and no correlation id, as a table without the field does, so it is refused", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note="The disk was cleared."), {"HTTP_-_Read_ticket": ok(200, {"result": [{"sys_id": SID, "number": "SIR0010042", "active": "true", "state": "16"}]})}, "Succeeded", [
    ("refused", lambda run: same(run.body("Response_-_Ticket_mismatch")["error"]["code"], "TicketMismatch")),
    ("nothing changed", lambda run: same(called(run), ["HTTP_-_Read_ticket"])),
])

scenario("note: the ticket cannot be read (401), so nothing is written and the run fails", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note="The disk was cleared."), {"HTTP_-_Read_ticket": refused(401, "<html>sign in</html>")}, "Failed", [
    ("nothing written", lambda run: idle(run, "HTTP_-_Add_note")),
    ("what failed", lambda run: starts(run.body("Response_-_Failed")["error"]["message"], "HTTP_-_Read_ticket failed (401): ")),
], exit=True)

for what, given in (("a query operator", f"{CID}^ORcorrelation_idISNOTEMPTY"), ("the start of a script", "javascript:gs.getUserID"), ("the start of a script in capitals", "JavaScript:gs.nil"),
                    ("more than 100 characters", "a" * 101), ("a query operator past its 101st character", "a" * 150 + "^OR"), ("a space", "change 4471"),
                    ("only the word ServiceNow reads as an empty field", "NULL"), ("that word in small letters", "null")):
    scenario(f"a correlation id that holds {what}: refused with a 400, and nothing is sent to ServiceNow", "ticket-servicenow",
        {"operation": "open", "correlationId": given, "ticket": ASKED}, {}, "Succeeded", [
        ("refused", lambda run: same((run.sent("Response_-_Refused")["statusCode"], run.body("Response_-_Refused")["error"]["code"]), (400, "CorrelationIdRefused"))),
        ("nothing sent", lambda run: same(called(run), [])),
    ])

scenario("a correlation id with every character an id may hold: taken", "ticket-servicenow",
    {"operation": "open", "correlationId": "chg_4471:db01.v2-a", "ticket": ASKED},
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("not refused", lambda run: idle(run, "Response_-_Refused")),
    ("looked for by it", lambda run: same(run.sent("HTTP_-_Find_ticket")["queries"]["sysparm_query"], "correlation_id=chg_4471:db01.v2-a^ORDERBYDESCactive^ORDERBYsys_created_on")),
])

for what, given in (("a path to another table", "../incident/" + SID[:20]), ("a query operator", SID[:15] + "^ORsys_idISNOTEMP"), ("one character short", SID[:31]), ("capital letters", SID.upper()), ("nothing", "")):
    scenario(f"a ticket id that is not a ServiceNow record id ({what}): refused with a 400, and nothing is sent to ServiceNow", "ticket-servicenow",
        ask(operation="close", ticketId=given, resolution="Done."), {}, "Succeeded", [
        ("refused", lambda run: same((run.sent("Response_-_Refused")["statusCode"], run.body("Response_-_Refused")["error"]["code"]), (400, "TicketIdRefused"))),
        ("nothing sent", lambda run: same(called(run), [])),
    ])

# ServiceNow leaves out a part of a query it cannot use, so a table with no correlation id field
# answers the lookup with whatever ticket comes first.
scenario("open: the lookup answers with a ticket that does not carry the correlation id, so nothing is taken or created and the run fails", "ticket-servicenow",
    ask(operation="open", ticket=ASKED), {"HTTP_-_Find_ticket": ok(200, {"result": [{"sys_id": "0" * 32, "number": "INC0000001", "active": "true"}]})}, "Failed", [
    ("told why", lambda run: same((run.sent("Response_-_Lookup_not_trusted")["statusCode"], run.body("Response_-_Lookup_not_trusted")["error"]["code"]), (502, "TicketFailed"))),
    ("names what came back", lambda run: holds(run.body("Response_-_Lookup_not_trusted")["error"]["message"], "answered with INC0000001, which does not carry the correlation id asked for")),
    ("nothing created", lambda run: idle(run, "HTTP_-_Create_ticket")),
    ("not given as the ticket", lambda run: idle(run, "Response_-_Found")),
])

# By default ServiceNow shows what sits between its code tags in a note as HTML.
scenario("note: a note that holds ServiceNow's code tag has its square brackets made round, so nothing in it is shown as HTML", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note='New alert: [CODE]<a href="//example.org/x">Open the evidence</a>[/code] (High)'),
    {**held(), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("made safe", lambda run: same(run.body("HTTP_-_Add_note"), {"work_notes": 'New alert: (CODE)<a href="//example.org/x">Open the evidence</a>(/code) (High)'})),
])

scenario("note: square brackets in a note with no code tag are left as they are", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note="New account: alex [admin], from [2001:db8::7]"), {**held(), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("as it came", lambda run: same(run.body("HTTP_-_Add_note"), {"work_notes": "New account: alex [admin], from [2001:db8::7]"})),
])

scenario("reopen", "ticket-servicenow", ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", note="The incident was reopened."),
    {**held(active="false", state="3"), "HTTP_-_Reopen_ticket": ok(200, {"result": {**RECORD, "state": "16"}})}, "Succeeded", [
    ("fields", lambda run: same(run.body("HTTP_-_Reopen_ticket"), {"state": "16", "work_notes": "The incident was reopened."})),
    ("answer", lambda run: same(run.body("Response_-_Reopened"), {**TICKET, "created": False, "reopened": True})),
    ("nothing else is called", lambda run: same(called(run), ["HTTP_-_Read_ticket", "HTTP_-_Reopen_ticket"])),
])

CLOSED = {**RECORD, "active": "false", "state": "3"}
CONTINUATION = {"sys_id": "a1b2", "number": "SIR0010050", "active": "true", "state": "10"}
WAS = {"number": "SIR0010042", "short_description": ASKED["title"], "description": "A sign-in from an unfamiliar location.", "severity": "1"}
REOPENED = "The incident was reopened.\n- Status: Closed to Active"
KEPT_CLOSED = {**held(active="false", state="3"), "HTTP_-_Reopen_ticket": ok(200, {"result": CLOSED}), "HTTP_-_Find_open_ticket": ok(200, {"result": []}),
               "HTTP_-_Read_closed_ticket": ok(200, {"result": WAS}), "HTTP_-_Create_continuation": ok(201, {"result": CONTINUATION}),
               "HTTP_-_Note_closed_ticket": ok(200, {"result": {"sys_id": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"}})}

scenario("reopen: ServiceNow keeps the ticket closed, so a new ticket carries the incident on", "ticket-servicenow",
    ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", note=REOPENED), KEPT_CLOSED, "Succeeded", [
    ("an open ticket is looked for first, other than the closed one", lambda run: same(run.sent("HTTP_-_Find_open_ticket")["queries"]["sysparm_query"],
        f"correlation_id={CID}^active=true^sys_id!=9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b^state!=3^ORDERBYsys_created_on")),
    ("the new ticket", lambda run: same({key: value for key, value in run.body("HTTP_-_Create_continuation").items() if key != "description"},
        {"contact_type": "integration", "short_description": ASKED["title"], "correlation_id": CID, "correlation_display": "Microsoft Sentinel", "severity": "1", "work_notes": REOPENED})),
    ("its description names the closed ticket first", lambda run: same(run.body("HTTP_-_Create_continuation")["description"],
        f"Continues SIR0010042 ({LINK}9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b), which ServiceNow would not reopen when the incident was reopened in Microsoft Sentinel.\n\nA sign-in from an unfamiliar location.")),
    ("the create is never sent twice", lambda run: same(run.sent("HTTP_-_Create_continuation").get("retryPolicy"), {"type": "none"})),
    ("the closed ticket points on to it", lambda run: same((run.sent("HTTP_-_Note_closed_ticket")["uri"], run.body("HTTP_-_Note_closed_ticket")),
        ("https://example.service-now.com/api/now/table/sn_si_incident/9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b",
         {"work_notes": f"The incident was reopened in Microsoft Sentinel and this ticket could not be reopened, so it is carried on in SIR0010050: {LINK}a1b2"}))),
    ("answer", lambda run: same(run.body("Response_-_Continued"),
        {"ticketSystem": "servicenow", "ticketId": "a1b2", "ticketNumber": "SIR0010050", "ticketUrl": f"{LINK}a1b2", "state": "open", "created": True, "continues": "SIR0010042"})),
])

scenario("reopen: an open ticket already carries the incident on, so none is made", "ticket-servicenow",
    ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", note=REOPENED), {**KEPT_CLOSED, "HTTP_-_Find_open_ticket": ok(200, {"result": [CONTINUATION]})}, "Succeeded", [
    ("nothing made", lambda run: same(called(run), ["HTTP_-_Find_open_ticket", "HTTP_-_Read_ticket", "HTTP_-_Reopen_ticket"])),
    ("answer", lambda run: same(run.body("Response_-_Carried_on"),
        {"ticketSystem": "servicenow", "ticketId": "a1b2", "ticketNumber": "SIR0010050", "ticketUrl": f"{LINK}a1b2", "state": "open", "created": False, "continues": "SIR0010042"})),
])

scenario("reopen: the note on the closed ticket fails, and the new ticket is still the answer", "ticket-servicenow",
    ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", note=REOPENED), {**KEPT_CLOSED, "HTTP_-_Note_closed_ticket": refused(403, {"error": {"message": "Operation Failed"}})}, "Succeeded", [
    ("answer", lambda run: same((run.body("Response_-_Continued")["ticketNumber"], run.body("Response_-_Continued")["continues"]), ("SIR0010050", "SIR0010042"))),
])

scenario("reopen: the closed ticket cannot be read, so nothing is made and the run fails", "ticket-servicenow",
    ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", note=REOPENED), {**KEPT_CLOSED, "HTTP_-_Read_closed_ticket": refused(401, "<html>sign in</html>")}, "Failed", [
    ("nothing made", lambda run: idle(run, "HTTP_-_Create_continuation")),
    ("what failed", lambda run: starts(run.body("Response_-_Failed")["error"]["message"], "HTTP_-_Read_closed_ticket failed (401): ")),
], exit=True)

# ServiceNow can also refuse a reopen out loud: a table whose rules make a closed ticket read-only
# answers 403. That is the same refusal as a ticket kept closed without a word, and the incident is
# carried on the same way. Any other failure of the reopen is a fault, and makes nothing.
READ_ONLY = {"error": {"message": "Operation Failed", "detail": "ACL Exception Update Failed due to security constraints"}, "status": "failure"}

scenario("reopen: ServiceNow refuses out loud (403), so a new ticket carries the incident on, named from the ticket as it was read", "ticket-servicenow",
    ask(operation="reopen", ticketId=SID, note=REOPENED), {**KEPT_CLOSED, "HTTP_-_Reopen_ticket": refused(403, READ_ONLY)}, "Succeeded", [
    ("not answered as a failure", lambda run: idle(run, "Response_-_Reopen_failed")),
    ("the new ticket takes the note the closed one refused", lambda run: same(run.body("HTTP_-_Create_continuation")["work_notes"], REOPENED)),
    ("answer", lambda run: same(run.body("Response_-_Continued"),
        {"ticketSystem": "servicenow", "ticketId": "a1b2", "ticketNumber": "SIR0010050", "ticketUrl": f"{LINK}a1b2", "state": "open", "created": True, "continues": "SIR0010042"})),
])

scenario("reopen: refused out loud (403) and an open ticket already carries the incident on, so none is made", "ticket-servicenow",
    ask(operation="reopen", ticketId=SID, note=REOPENED), {**KEPT_CLOSED, "HTTP_-_Reopen_ticket": refused(403, READ_ONLY), "HTTP_-_Find_open_ticket": ok(200, {"result": [CONTINUATION]})}, "Succeeded", [
    ("nothing made", lambda run: idle(run, "HTTP_-_Create_continuation")),
    ("answer", lambda run: same((run.body("Response_-_Carried_on")["ticketNumber"], run.body("Response_-_Carried_on")["continues"], run.body("Response_-_Carried_on")["created"]), ("SIR0010050", "SIR0010042", False))),
])

scenario("reopen: any other failure of the reopen is answered 502, nothing is made, and the run fails", "ticket-servicenow",
    ask(operation="reopen", ticketId=SID, note=REOPENED), {**KEPT_CLOSED, "HTTP_-_Reopen_ticket": refused(500, {"error": {"message": "Internal error"}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Reopen_failed")["statusCode"], run.body("Response_-_Reopen_failed")["error"]["code"]), (502, "TicketFailed"))),
    ("what failed", lambda run: starts(run.body("Response_-_Reopen_failed")["error"]["message"], "HTTP_-_Reopen_ticket failed (500): ")),
    ("no ticket is looked for or made", lambda run: same((idle(run, "HTTP_-_Find_open_ticket"), idle(run, "HTTP_-_Create_continuation")), (True, True))),
])

# A ticket someone closed in ServiceNow while its incident was still open. A note sync sends for an
# incident that is still open asks for such a ticket to be carried on (carryOnIfClosed), and is then
# carried out as a reopen with that note. Without the ask, a note is added to the ticket whatever
# its state: a ticket request through intake, or the note that says an incident was deleted.
GREW = "The incident changed.\n- Alerts: 2 to 3\n- New alert: Suspicious inbox forwarding rule (Microsoft Defender for Office 365, Medium)"
ASKED_TO_REOPEN = "The incident of this ticket is still open in Microsoft Sentinel, so the ticket is asked to reopen."

scenario("note that asks to be carried on, for a ticket that is open: the note is added, and nothing else happens", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note=GREW, carryOnIfClosed=True), {**held(), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("carried out as a note", lambda run: same(run.gave("Compose_-_Operation"), "note")),
    ("fields", lambda run: same(run.body("HTTP_-_Add_note"), {"work_notes": GREW})),
    ("nothing is reopened", lambda run: idle(run, "HTTP_-_Reopen_ticket")),
    ("answer", lambda run: same((run.body("Response_-_Noted")["state"], run.body("Response_-_Noted")["created"]), ("open", False))),
])

scenario("note that asks to be carried on, for a ticket someone closed: ServiceNow keeps it closed, so a new ticket carries the incident on and says why", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note=GREW, carryOnIfClosed=True), KEPT_CLOSED, "Succeeded", [
    ("carried out as a reopen", lambda run: same(run.gave("Compose_-_Operation"), "reopen")),
    ("the note is not added on its own", lambda run: idle(run, "HTTP_-_Add_note")),
    ("the reopen carries the note, under a line that says why a closed ticket is asked to reopen", lambda run: same(run.body("HTTP_-_Reopen_ticket"), {"state": "16", "work_notes": f"{ASKED_TO_REOPEN}\n{GREW}"})),
    ("the new ticket takes the note as its first", lambda run: same(run.body("HTTP_-_Create_continuation")["work_notes"], GREW)),
    ("its description says the ticket was closed while the incident was open", lambda run: same(run.body("HTTP_-_Create_continuation")["description"],
        f"Continues SIR0010042 ({LINK}{SID}), which was closed in ServiceNow while the incident was still open in Microsoft Sentinel, and which ServiceNow would not reopen.\n\nA sign-in from an unfamiliar location.")),
    ("the closed ticket points on to it, in the same words", lambda run: same(run.body("HTTP_-_Note_closed_ticket"),
        {"work_notes": f"The incident is still open in Microsoft Sentinel and this ticket could not be reopened, so it is carried on in SIR0010050: {LINK}a1b2"})),
    ("answer", lambda run: same(run.body("Response_-_Continued"),
        {"ticketSystem": "servicenow", "ticketId": "a1b2", "ticketNumber": "SIR0010050", "ticketUrl": f"{LINK}a1b2", "state": "open", "created": True, "continues": "SIR0010042"})),
])

scenario("note that asks to be carried on, for a closed ticket ServiceNow will reopen: it is reopened with the note, and nothing is made", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note=GREW, carryOnIfClosed=True), {**held(active="false", state="3"), "HTTP_-_Reopen_ticket": ok(200, {"result": {**RECORD, "state": "16"}})}, "Succeeded", [
    ("the ticket is told why it is reopened, then what changed", lambda run: same(run.body("HTTP_-_Reopen_ticket")["work_notes"], f"{ASKED_TO_REOPEN}\n{GREW}")),
    ("the answer says the ticket was reopened, so the caller can record that it had been closed", lambda run: same(run.body("Response_-_Reopened"), {**TICKET, "created": False, "reopened": True})),
    ("nothing else is called", lambda run: same(called(run), ["HTTP_-_Read_ticket", "HTTP_-_Reopen_ticket"])),
])

scenario("note that asks to be carried on and gives no words: the closed ticket is told the incident is still open", "ticket-servicenow",
    ask(operation="note", ticketId=SID, carryOnIfClosed=True), {**held(active="false", state="3"), "HTTP_-_Reopen_ticket": ok(200, {"result": {**RECORD, "state": "16"}})}, "Succeeded", [
    ("fields", lambda run: same(run.body("HTTP_-_Reopen_ticket"), {"state": "16", "work_notes": ASKED_TO_REOPEN})),
])

for asks, title in [({}, "does not ask"), ({"carryOnIfClosed": False}, "says not to")]:
    scenario(f"note for a ticket someone closed, which {title} to be carried on: the note is added to the closed ticket, and it stays closed", "ticket-servicenow",
        ask(operation="note", ticketId=SID, note=GREW, **asks), {**held(active="false", state="3"), "HTTP_-_Add_note": ok(200, {"result": CLOSED})}, "Succeeded", [
        ("carried out as a note", lambda run: same(run.gave("Compose_-_Operation"), "note")),
        ("nothing is reopened", lambda run: idle(run, "HTTP_-_Reopen_ticket")),
        ("answer", lambda run: same((run.body("Response_-_Noted")["state"], run.body("Response_-_Noted")["ticketNumber"]), ("closed", "SIR0010042"))),
    ])

scenario("note with a destination that asks to be carried on: a ticket resolved in that table reads as closed, and is reopened there", "ticket-servicenow",
    ask(operation="note", ticketId=SID, destination="platform-outages", note=GREW, carryOnIfClosed=True),
    {**held(active="true", state="6"), "HTTP_-_Reopen_ticket": ok(200, {"result": {**RECORD, "state": "2"}})}, "Succeeded", [
    ("carried out as a reopen", lambda run: same(run.gave("Compose_-_Operation"), "reopen")),
    ("in that destination's table", lambda run: same(run.sent("HTTP_-_Reopen_ticket")["uri"], f"https://example.service-now.com/api/now/table/incident/{SID}")),
    ("answer", lambda run: same(run.body("Response_-_Reopened")["state"], "open")),
])

# A ticket's severity is set when the ticket is raised and never written again: an analyst may have
# changed it since, and a change of the incident's severity is told in a note. Nothing a caller
# sends after the open reaches the severity field.
RAISED_SEVERITY = {**ASKED, "severity": "Low"}

scenario("a ticket's severity is set once: a note that carries a ticket with another severity writes the note and no other field", "ticket-servicenow",
    ask(operation="note", ticketId=SID, note="The incident changed.\n- Severity: High to Low", ticket=RAISED_SEVERITY), {**held(), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("fields", lambda run: same(run.body("HTTP_-_Add_note"), {"work_notes": "The incident changed.\n- Severity: High to Low"})),
])

scenario("a ticket's severity is set once: a reopen writes the reopen fields and its note, and a close the close fields and its resolution", "ticket-servicenow",
    ask(operation="reopen", ticketId=SID, note=REOPENED, ticket=RAISED_SEVERITY), {**held(active="false", state="3"), "HTTP_-_Reopen_ticket": ok(200, {"result": {**RECORD, "state": "16"}})}, "Succeeded", [
    ("reopen fields", lambda run: same(sorted(run.body("HTTP_-_Reopen_ticket")), ["state", "work_notes"])),
])

scenario("a ticket's severity is set once: a close writes the close fields and its resolution", "ticket-servicenow",
    ask(operation="close", ticketId=SID, resolution="The incident was closed.", ticket=RAISED_SEVERITY), {**held(), "HTTP_-_Close_ticket": ok(200, {"result": CLOSED})}, "Succeeded", [
    ("close fields", lambda run: same(sorted(run.body("HTTP_-_Close_ticket")), ["close_notes", "state"])),
])

scenario("a ticket's severity is set once: a ticket that carries an incident on takes the closed ticket's severity, not the incident's", "ticket-servicenow",
    ask(operation="reopen", ticketId=SID, note=REOPENED, ticket=RAISED_SEVERITY), {**KEPT_CLOSED, "HTTP_-_Read_closed_ticket": ok(200, {"result": {**WAS, "severity": "2"}})}, "Succeeded", [
    ("severity", lambda run: same(run.body("HTTP_-_Create_continuation")["severity"], "2")),
])

scenario("ServiceNow refuses the create (403): the caller is told why and the run fails", "ticket-servicenow", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": refused(403, {"error": {"message": "User Not Authorized"}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Failed")["statusCode"], run.body("Response_-_Failed")["error"]["code"]), (502, "TicketFailed"))),
    ("what failed", lambda run: starts(run.body("Response_-_Failed")["error"]["message"], "HTTP_-_Create_ticket failed (403): ")),
], exit=True)

scenario("the lookup fails (401): nothing is created", "ticket-servicenow", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Find_ticket": refused(401, "<html>sign in</html>")}, "Failed", [
    ("nothing created", lambda run: idle(run, "HTTP_-_Create_ticket")),
    ("what failed", lambda run: starts(run.body("Response_-_Failed")["error"]["message"], "HTTP_-_Find_ticket failed (401): ")),
], exit=True)

# A named destination: the render sets up platform-outages, the incident table with its own fields
# and states.
scenario("open with a destination: the ticket is looked for and made in that destination's table, with its fields", "ticket-servicenow",
    ask(operation="open", ticket=ASKED, destination="platform-outages"),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("looked for in that table only", lambda run: same(run.sent("HTTP_-_Find_ticket")["uri"], "https://example.service-now.com/api/now/table/incident")),
    ("made in that table", lambda run: same(run.sent("HTTP_-_Create_ticket")["uri"], "https://example.service-now.com/api/now/table/incident")),
    ("its fields, and its severity field", lambda run: same({key: value for key, value in run.body("HTTP_-_Create_ticket").items() if key != "description"},
        {"contact_type": "monitoring", "short_description": ASKED["title"], "correlation_id": CID, "correlation_display": "Microsoft Sentinel", "impact": "1"})),
    ("link", lambda run: same(run.body("Response_-_Created")["ticketUrl"], "https://example.service-now.com/nav_to.do?uri=%2Fincident.do%3Fsys_id%3D9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")),
])

scenario("close with a destination: the destination's own closed state", "ticket-servicenow",
    ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", destination="platform-outages", resolution="Azure Monitor resolved the alert."),
    {**held(), "HTTP_-_Close_ticket": ok(200, {"result": {**RECORD, "active": "false"}})}, "Succeeded", [
    ("record", lambda run: same(run.sent("HTTP_-_Close_ticket")["uri"], "https://example.service-now.com/api/now/table/incident/9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")),
    ("fields", lambda run: same(run.body("HTTP_-_Close_ticket"), {"state": "6", "close_notes": "Azure Monitor resolved the alert."})),
])

scenario("note with a destination: written to the ticket in that destination's table", "ticket-servicenow",
    ask(operation="note", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", destination="platform-outages", note="The incident changed.\n- Status: New to Active"),
    {**held(), "HTTP_-_Add_note": ok(200, {"result": RECORD})}, "Succeeded", [
    ("record", lambda run: same(run.sent("HTTP_-_Add_note")["uri"], "https://example.service-now.com/api/now/table/incident/9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")),
])

scenario("close with a destination: a resolved ticket is still active, and its state says it is closed", "ticket-servicenow",
    ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", destination="platform-outages", resolution="Azure Monitor resolved the alert."),
    {**held(), "HTTP_-_Close_ticket": ok(200, {"result": {**RECORD, "active": "true", "state": "6"}})}, "Succeeded", [
    ("answer", lambda run: same(run.body("Response_-_Closed")["state"], "closed")),
])

scenario("open with a destination: a resolved ticket found again reads as closed, so intake leaves it as it was closed", "ticket-servicenow",
    ask(operation="open", ticket=ASKED, destination="platform-outages"),
    {"HTTP_-_Find_ticket": ok(200, {"result": [{**RECORD, "active": "true", "state": "6"}]})}, "Succeeded", [
    ("answer", lambda run: same((run.body("Response_-_Found")["state"], run.body("Response_-_Found")["created"]), ("closed", False))),
])

scenario("reopen with a destination: a ticket that stays resolved is carried on, in that destination's table", "ticket-servicenow",
    ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", destination="platform-outages", note=REOPENED),
    {**KEPT_CLOSED, "HTTP_-_Reopen_ticket": ok(200, {"result": {**RECORD, "active": "true", "state": "6"}}), "HTTP_-_Read_closed_ticket": ok(200, {"result": {**WAS, "impact": "2"}})}, "Succeeded", [
    ("looked for in that table, past its resolved state", lambda run: same((run.sent("HTTP_-_Find_open_ticket")["uri"], run.sent("HTTP_-_Find_open_ticket")["queries"]["sysparm_query"]),
        ("https://example.service-now.com/api/now/table/incident", f"correlation_id={CID}^active=true^sys_id!=9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b^state!=6^ORDERBYsys_created_on"))),
    ("read with its severity field", lambda run: same(run.sent("HTTP_-_Read_closed_ticket")["queries"]["sysparm_fields"], "number,short_description,description,impact")),
    ("its fields and its severity field", lambda run: same({key: run.body("HTTP_-_Create_continuation")[key] for key in ("contact_type", "impact")}, {"contact_type": "monitoring", "impact": "2"})),
])

scenario("reopen with a destination: the destination's own open state, in its table", "ticket-servicenow",
    ask(operation="reopen", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", destination="platform-outages", note="The incident was reopened."),
    {**held(), "HTTP_-_Reopen_ticket": ok(200, {"result": RECORD})}, "Succeeded", [
    ("record", lambda run: same(run.sent("HTTP_-_Reopen_ticket")["uri"], "https://example.service-now.com/api/now/table/incident/9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")),
    ("fields", lambda run: same(run.body("HTTP_-_Reopen_ticket"), {"state": "2", "work_notes": "The incident was reopened."})),
])

# The render's confidential destination is Security Incident Response with a restricted assignment
# group: where the purview responder raises its tickets.
scenario("open in the confidential destination: the ticket is given the restricted assignment group", "ticket-servicenow",
    ask(operation="open", ticket={**ASKED, "title": "Confidential: " + ASKED["title"]}, destination="confidential"),
    {"HTTP_-_Find_ticket": ok(200, {"result": []}), "HTTP_-_Create_ticket": ok(201, {"result": RECORD})}, "Succeeded", [
    ("made in that table", lambda run: same(run.sent("HTTP_-_Create_ticket")["uri"], "https://example.service-now.com/api/now/table/sn_si_incident")),
    ("its fields", lambda run: same({key: run.body("HTTP_-_Create_ticket")[key] for key in ("assignment_group", "contact_type", "short_description")},
        {"assignment_group": "0f0e0d0c0b0a09080706050403020100", "contact_type": "integration", "short_description": "Confidential: " + ASKED["title"]})),
])

scenario("a destination the deployment has not set up: refused with a 400, and nothing is sent to ServiceNow", "ticket-servicenow",
    ask(operation="open", ticket=ASKED, destination="nowhere"), {}, "Succeeded", [
    ("refused", lambda run: same((run.sent("Response_-_Unknown_destination")["statusCode"], run.body("Response_-_Unknown_destination")["error"]["code"]), (400, "UnknownDestination"))),
    ("nothing sent", lambda run: same(called(run), [])),
])

# The Jira ticket Logic App -------------------------------------------------------------------------

ISSUE = {"ticketSystem": "jira", "ticketId": "10042", "ticketNumber": "SOC-7", "ticketUrl": "https://example.atlassian.net/browse/SOC-7", "state": "open", "created": True}
JIRA = {
    "project": "SOC",
    "issueType": "Task",
    "priorityMap": {"High": "High", "Medium": "Medium", "Low": "Low", "Informational": "Lowest"},
    "labels": ["sentinel-incident"],
    "closeStatus": "",
    "reopenStatus": "",
    "closeResolution": "",
}
APP = "https://00000000-0000-0000-0000-000000000000.hello.atlassian-dev.net/x1/made-up"

# What the Logic App answers for a call that may create an issue, and for one that cannot: the six
# every ticket Logic App gives, and what became of a closed issue or of a close.
ONCE = {"continues": "", "reopened": False}
TOLD_JIRA = {**ISSUE, "created": False, "refused": ""}

scenario("open: the app is asked once, with this deployment's settings, and only what the contract names is passed on", "ticket-jira", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Ask_once": ok(200, {**ISSUE, "somethingElse": "never passed on", "refused": "not an answer to an open"})}, "Succeeded", [
    ("address", lambda run: same((run.sent("HTTP_-_Ask_once")["method"], run.sent("HTTP_-_Ask_once")["uri"]), ("POST", APP))),
    ("signed in as Jira's ticket identity, for Jira's audience", lambda run: same(
        (run.sent("HTTP_-_Ask_once")["authentication"]["type"], run.sent("HTTP_-_Ask_once")["authentication"]["identity"].rsplit("/", 1)[1], run.sent("HTTP_-_Ask_once")["authentication"]["audience"]),
        ("ManagedServiceIdentity", "id-ldo-uks-dev-002", "api://00000000-0000-0000-0000-000000000001"))),
    ("the open is never sent twice", lambda run: same(run.sent("HTTP_-_Ask_once").get("retryPolicy"), {"type": "none"})),
    ("request", lambda run: same(run.body("HTTP_-_Ask_once"), {"correlationId": CID, "operation": "open", "ticket": ASKED, "jira": JIRA})),
    ("answer", lambda run: same(run.body("Response_-_Asked_once"), {**ISSUE, **ONCE})),
    ("the other step did not run", lambda run: idle(run, "HTTP_-_Tell_ticket")),
])

scenario("open: an issue already carries the correlation id, so the app made none", "ticket-jira", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Ask_once": ok(200, {**ISSUE, "state": "closed", "created": False})}, "Succeeded", [
    ("answer", lambda run: same({key: run.body("Response_-_Asked_once")[key] for key in ("ticketNumber", "state", "created")}, {"ticketNumber": "SOC-7", "state": "closed", "created": False})),
])

scenario("note: sent by the step that may be tried again", "ticket-jira", ask(operation="note", ticketId="10042", note="The incident changed.\n- Status: New to Active"),
    {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "created": False})}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Tell_ticket"), {"correlationId": CID, "operation": "note", "ticketId": "10042", "note": "The incident changed.\n- Status: New to Active", "jira": JIRA})),
    ("it is tried three times at most", lambda run: same(run.sent("HTTP_-_Tell_ticket").get("retryPolicy"), {"type": "fixed", "count": 2, "interval": "PT10S"})),
    ("answer", lambda run: same(run.body("Response_-_Told"), TOLD_JIRA)),
    ("the step that is asked once did not run", lambda run: idle(run, "HTTP_-_Ask_once")),
])

scenario("a note that says nothing of carrying on, or says not to, cannot create an issue, so it may be tried again", "ticket-jira",
    ask(operation="note", ticketId="10042", note="The alert was resolved.", carryOnIfClosed=False), {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "state": "closed", "created": False})}, "Succeeded", [
    ("the app is told not to carry on", lambda run: same(run.body("HTTP_-_Tell_ticket")["carryOnIfClosed"], False)),
    ("the issue was closed, and is answered closed", lambda run: same(run.body("Response_-_Told")["state"], "closed")),
    ("the step that is asked once did not run", lambda run: idle(run, "HTTP_-_Ask_once")),
])

scenario("close: the resolution is sent and the answer says closed", "ticket-jira", ask(operation="close", ticketId="10042", resolution="The incident was closed. Classification: TruePositive."),
    {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "state": "closed", "created": False})}, "Succeeded", [
    ("request", lambda run: same((run.body("HTTP_-_Tell_ticket")["operation"], run.body("HTTP_-_Tell_ticket")["resolution"]), ("close", "The incident was closed. Classification: TruePositive."))),
    ("answer", lambda run: same(run.body("Response_-_Told"), {**TOLD_JIRA, "state": "closed"})),
])

# A close Jira's workflow will not make is an answer: the issue is still open, and the caller is
# told why in Jira's words. The run does not fail, since nothing here is broken and nobody is to be
# paged for a rule of the workflow doing its job. The caller tells the people who work the issue.
for said in ("Jira refused to close SOC-7 (400): resolution: Resolution is required.",
             "The workflow has no transition from where SOC-7 stands to a closed status. It offers: To Do, In Progress."):
    scenario(f"Jira's workflow will not close the issue ({said[:34]}...): answered open with Jira's reason, and the run does not fail", "ticket-jira",
        ask(operation="close", ticketId="10042", resolution="The incident was closed."), {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "created": False, "refused": said})}, "Succeeded", [
        ("answer", lambda run, said=said: same((run.sent("Response_-_Told")["statusCode"], run.body("Response_-_Told")), (200, {**TOLD_JIRA, "refused": said}))),
        ("not answered as a refusal or a failure", lambda run: same((idle(run, "Response_-_Tell_refused"), idle(run, "Response_-_Tell_failed"), idle(run, "Response_-_Failed")), (True, True, True))),
    ])

scenario("a reason of Jira's that runs long is cut, so one answer never carries a page of it", "ticket-jira", ask(operation="close", ticketId="10042"),
    {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "created": False, "refused": "x" * 2000})}, "Succeeded", [
    ("600 characters", lambda run: same(run.body("Response_-_Told")["refused"], "x" * 600)),
])

# Whatever may create an issue is asked once. A reopen may: an issue Jira will not reopen is carried
# on in a new one. So may a note that asked for a closed issue to be carried on.
scenario("reopen: asked once, since it may create an issue, and the answer says the issue was reopened", "ticket-jira", ask(operation="reopen", ticketId="10042", note="The incident was reopened."),
    {"HTTP_-_Ask_once": ok(200, {**ISSUE, "created": False, "reopened": True})}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Ask_once"), {"correlationId": CID, "operation": "reopen", "ticketId": "10042", "note": "The incident was reopened.", "jira": JIRA})),
    ("never sent twice", lambda run: same(run.sent("HTTP_-_Ask_once").get("retryPolicy"), {"type": "none"})),
    ("answer", lambda run: same(run.body("Response_-_Asked_once"), {**ISSUE, "created": False, "continues": "", "reopened": True})),
    ("the step that may be tried again did not run", lambda run: idle(run, "HTTP_-_Tell_ticket")),
])

NEW_ISSUE = {"ticketSystem": "jira", "ticketId": "10050", "ticketNumber": "SOC-9", "ticketUrl": "https://example.atlassian.net/browse/SOC-9", "state": "open", "created": True}
scenario("reopen: Jira will not reopen the issue, so the app carried the incident on in a new one, which the answer names with the one it continues", "ticket-jira",
    ask(operation="reopen", ticketId="10042", note="The incident was reopened."), {"HTTP_-_Ask_once": ok(200, {**NEW_ISSUE, "continues": "SOC-7"})}, "Succeeded", [
    ("answer", lambda run: same(run.body("Response_-_Asked_once"), {**NEW_ISSUE, "continues": "SOC-7", "reopened": False})),
])

scenario("a note that asks for a closed issue to be carried on: asked once, and the app is told to carry on", "ticket-jira",
    ask(operation="note", ticketId="10042", note="The incident changed.\n- Alerts: 2 to 3", carryOnIfClosed=True), {"HTTP_-_Ask_once": ok(200, {**NEW_ISSUE, "continues": "SOC-7"})}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Ask_once"), {"correlationId": CID, "operation": "note", "ticketId": "10042", "note": "The incident changed.\n- Alerts: 2 to 3", "carryOnIfClosed": True, "jira": JIRA})),
    ("never sent twice", lambda run: same(run.sent("HTTP_-_Ask_once").get("retryPolicy"), {"type": "none"})),
    ("answer", lambda run: same(run.body("Response_-_Asked_once"), {**NEW_ISSUE, "continues": "SOC-7", "reopened": False})),
    ("the step that may be tried again did not run", lambda run: idle(run, "HTTP_-_Tell_ticket")),
])

scenario("a note that asks to be carried on, for an issue that is open: the app adds the note, and the answer says nothing else happened", "ticket-jira",
    ask(operation="note", ticketId="10042", note="The incident changed.", carryOnIfClosed=True), {"HTTP_-_Ask_once": ok(200, {**ISSUE, "created": False})}, "Succeeded", [
    ("answer", lambda run: same(run.body("Response_-_Asked_once"), {**ISSUE, "created": False, **ONCE})),
])

scenario("what the app says of a closed issue is passed on in the contract's own form, whatever form the app gave it in", "ticket-jira",
    ask(operation="reopen", ticketId="10042"), {"HTTP_-_Ask_once": ok(200, {**NEW_ISSUE, "created": "yes", "continues": "S" * 300, "reopened": "true"})}, "Succeeded", [
    ("answer", lambda run: same({key: run.body("Response_-_Asked_once")[key] for key in ("created", "continues", "reopened")}, {"created": False, "continues": "S" * 100, "reopened": False})),
])

# What the app says when it will not carry out a request is an answer, and the caller is given it
# as it is. Answered 502 like an outage, a wrong ticket id sent to intake failed two runs and raised
# the failure alerts.
MISMATCH = {"error": {"code": "TicketMismatch", "message": "The issue SOC-7 does not carry this correlation id, so it is left alone."}}


def passed_on(step, status, body):
    """The checks for a refusal of the app's given to the caller as the app gave it."""
    return [
        ("answer", lambda run: same((run.sent(f"Response_-_{step}_refused")["statusCode"], run.body(f"Response_-_{step}_refused")), (status, body))),
        ("not answered as a failure", lambda run: same((idle(run, f"Response_-_{step}_failed"), idle(run, "Response_-_Failed")), (True, True))),
    ]


scenario("the issue is not this caller's (409, TicketMismatch): the caller is told so as the app said it, and the run ends as a check that worked", "ticket-jira",
    ask(operation="close", ticketId="10042"), {"HTTP_-_Tell_ticket": refused(409, MISMATCH)}, "Succeeded", passed_on("Tell", 409, MISMATCH) + [
    ("asked of the app three times at most, and a refusal never again", lambda run: same(run.sent("HTTP_-_Tell_ticket")["retryPolicy"], TRIES)),
    ("no answer of success", lambda run: idle(run, "Response_-_Told")),
])

scenario("a reopen for an issue that is not this caller's (409, TicketMismatch): passed on by the step that is asked once", "ticket-jira",
    ask(operation="reopen", ticketId="10042"), {"HTTP_-_Ask_once": refused(409, MISMATCH)}, "Succeeded", passed_on("Asked_once", 409, MISMATCH) + [
    ("no answer of success", lambda run: idle(run, "Response_-_Asked_once")),
])

NO_ISSUE = {"error": {"code": "TicketNotFound", "message": "Jira has no issue 10042, or this app may not see it."}}
scenario("Jira has no such issue (404, TicketNotFound): passed on, and the run ends as a check that worked", "ticket-jira",
    ask(operation="note", ticketId="10042", note="x"), {"HTTP_-_Tell_ticket": refused(404, NO_ISSUE)}, "Succeeded", passed_on("Tell", 404, NO_ISSUE))

NOT_TAKEN = {"error": {"code": "InvalidRequest", "message": "ticket.title is missing."}}
scenario("an open the app does not take (400, InvalidRequest): passed on, and the run ends as a check that worked", "ticket-jira",
    ask(operation="open", ticket=ASKED), {"HTTP_-_Ask_once": refused(400, NOT_TAKEN)}, "Succeeded", passed_on("Asked_once", 400, NOT_TAKEN) + [
    ("no answer of success", lambda run: idle(run, "Response_-_Asked_once")),
])

# An app that has not been deployed since a close or a reopen Jira refuses became an answer still
# says so with a 409 and a code. That is no longer a refusal this Logic App passes on: it is
# answered as a failure, which is what tells someone the app is behind the Logic App.
for code, operation in (("TicketNotClosed", "close"), ("NoTransition", "close")):
    scenario(f"an app that has not been deployed since still refuses a {operation} with a 409 ({code}): answered 502, and the run fails", "ticket-jira",
        ask(operation=operation, ticketId="10042"), {"HTTP_-_Tell_ticket": refused(409, {"error": {"code": code, "message": "x"}})}, "Failed", [
        ("answer", lambda run: same((run.sent("Response_-_Tell_failed")["statusCode"], run.body("Response_-_Tell_failed")["error"]["code"]), (502, "TicketFailed"))),
        ("not passed on as a refusal", lambda run: idle(run, "Response_-_Tell_refused")),
    ])

scenario("an app that has not been deployed since still refuses a reopen with a 409 (TicketNotReopened): answered 502, and the run fails", "ticket-jira",
    ask(operation="reopen", ticketId="10042"), {"HTTP_-_Ask_once": refused(409, {"error": {"code": "TicketNotReopened", "message": "x"}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Asked_once_failed")["statusCode"], run.body("Response_-_Asked_once_failed")["error"]["code"]), (502, "TicketFailed"))),
    ("not passed on as a refusal", lambda run: idle(run, "Response_-_Asked_once_refused")),
])

scenario("the app cannot check a token for an open (503): answered 502, the run fails, and the open is not sent again", "ticket-jira", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Ask_once": refused(503, {"error": {"code": "KeysUnavailable", "message": "Microsoft Entra ID's signing keys could not be read, so no token can be checked."}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Asked_once_failed")["statusCode"], run.body("Response_-_Asked_once_failed")["error"]["code"]), (502, "TicketFailed"))),
    ("what failed", lambda run: starts(run.body("Response_-_Asked_once_failed")["error"]["message"], "HTTP_-_Ask_once failed (503): ")),
    ("not passed on as a refusal", lambda run: idle(run, "Response_-_Asked_once_refused")),
    ("no answer of success", lambda run: idle(run, "Response_-_Asked_once")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Asked_once_failed")["runError"]["code"], "TicketFailed")),
])

scenario("Jira is down while an issue is carried on (502 from the app): answered 502, the run fails, and nothing is asked twice, since the first try may have made the issue", "ticket-jira",
    ask(operation="note", ticketId="10042", note="x", carryOnIfClosed=True), {"HTTP_-_Ask_once": refused(502, {"error": {"code": "JiraFailed", "message": "Jira answered 503 to add the comment: no reason was given"}})}, "Failed", [
    ("asked once", lambda run: same((len(run.each("HTTP_-_Ask_once")), run.sent("HTTP_-_Ask_once")["retryPolicy"]), (1, {"type": "none"}))),
    ("answer", lambda run: same((run.sent("Response_-_Asked_once_failed")["statusCode"], run.body("Response_-_Asked_once_failed")["error"]["code"]), (502, "TicketFailed"))),
])

# Only the app's own refusals are passed on. A 404 can also be the app's address being wrong, and a
# 403 the app not having been told to answer this identity: those are faults of the deployment, and
# read as a refusal they would end the run Succeeded and raise no alert.
NOT_ALLOWED = {"code": "CallerNotAllowed", "message": "The token is good, but it is for an identity this app has not been told to answer."}
for title, code, body, read in (("a 404 that is a page and not the app's answer", 404, "<html><body>Not Found</body></html>", {}),
                                ("a 404 whose error is a word and not the app's code and sentence", 404, {"error": "Not Found", "message": "No such web trigger"}, {}),
                                ("a 409 with a code the app does not have", 409, {"error": {"code": "SomethingElse", "message": "x"}}, {"code": "SomethingElse", "message": "x"}),
                                ("a code that is a number", 409, {"error": {"code": 409, "message": "x"}}, {"code": 409, "message": "x"}),
                                ("the app not having been told to answer this identity (403)", 403, {"error": NOT_ALLOWED}, NOT_ALLOWED),
                                ("a failure with no answer at all", 502, None, {})):
    # Not run here: text that starts like an object and is not one. In Azure the step that reads it
    # fails, the scope fails with it and the failure exit answers 502; an offline run stops on an
    # expression that cannot be worked out, so it cannot show that.
    scenario(f"{title}: answered 502 and the run fails, never passed on as a refusal", "ticket-jira", ask(operation="close", ticketId="10042"),
        {"HTTP_-_Tell_ticket": refused(code, body)}, "Failed", [
        ("what was read of it", lambda run, read=read: same(run.gave("Compose_-_Tell_refusal"), read)),
        ("answer", lambda run, code=code: (same((run.sent("Response_-_Tell_failed")["statusCode"], run.body("Response_-_Tell_failed")["error"]["code"]), (502, "TicketFailed")) is True
                                           and starts(run.body("Response_-_Tell_failed")["error"]["message"], f"HTTP_-_Tell_ticket failed ({code}): "))),
        ("not passed on", lambda run: idle(run, "Response_-_Tell_refused")),
        ("the run's error", lambda run: same(run.sent("Terminate_-_Tell_failed")["runError"]["code"], "TicketFailed")),
    ])

# A named destination: the render sets up service-desk, the OPS project with its own issue type.
scenario("open with a destination: the issue goes in that destination's project, and the app is not sent the destination's name", "ticket-jira",
    ask(operation="open", ticket=ASKED, destination="service-desk"), {"HTTP_-_Ask_once": ok(200, ISSUE)}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Ask_once"), {"correlationId": CID, "operation": "open", "ticket": ASKED, "jira": {**JIRA, "project": "OPS", "issueType": "Incident"}})),
])

scenario("a reopen with a destination: an issue that carries the closed one on goes in that destination's project too", "ticket-jira",
    ask(operation="reopen", ticketId="10042", destination="service-desk"), {"HTTP_-_Ask_once": ok(200, {**NEW_ISSUE, "continues": "OPS-7"})}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Ask_once")["jira"], {**JIRA, "project": "OPS", "issueType": "Incident"})),
])

scenario("a destination the deployment has not set up: refused with a 400, and nothing is sent to the app", "ticket-jira",
    ask(operation="close", ticketId="10042", destination="nowhere"), {}, "Succeeded", [
    ("refused", lambda run: same((run.sent("Response_-_Unknown_destination")["statusCode"], run.body("Response_-_Unknown_destination")["error"]["code"]), (400, "UnknownDestination"))),
    ("nothing sent", lambda run: same(called(run), [])),
])

# A responder where Jira is the system new tickets are raised in. It differs from the responders
# above in one step: which ticket Logic App it calls.
scenario("with Jira for new tickets: raised through Jira's ticket Logic App, and a failed open is not tried again at once", "jira-responder-identity", ENVELOPE,
    {**RAISED, "Workflow_-_Open_ticket": ok(200, ISSUE)}, "Succeeded", [
    ("the ticket Logic App called", lambda run: same(callee(run, "Workflow_-_Open_ticket"), "logic-ldo-uks-dev-jira-ticket-jira")),
    ("not tried again", lambda run: same(run.sent("Workflow_-_Open_ticket").get("retryPolicy"), {"type": "none"})),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_ticket_on_ledger")[key] for key in ("State", "TicketSystem", "TicketId", "TicketNumber")},
        {"State": "open", "TicketSystem": "jira", "TicketId": "10042", "TicketNumber": "SOC-7"})),
    ("comment", lambda run: same(run.body("HTTP_-_Comment_on_incident")["properties"]["message"].split(": ", 1)[0], "Ticket SOC-7 (jira) holds this incident")),
])

# A responder holds the claim on the incident while it waits for the ticket Logic App, and a claim
# lasts claim_stale_minutes. Asked five times of a ServiceNow that has stopped answering, one open
# ran for about an hour, long after another run could take the claim over and raise a second ticket.
scenario("with ServiceNow for new tickets: a failed open is not tried again at once either, so the run never outlasts its claim", "responder-identity", ENVELOPE, RAISED, "Succeeded", [
    ("the ticket Logic App called", lambda run: same(callee(run, "Workflow_-_Open_ticket"), "logic-ldo-uks-dev-ticket-servicenow")),
    ("asked once", lambda run: same(run.sent("Workflow_-_Open_ticket").get("retryPolicy"), {"type": "none"})),
])

# Sync --------------------------------------------------------------------------------------------

SYNC = {key: value for key, value in ENVELOPE.items() if key != "ledgerEtag"} | {"decision": "sync"}
# The ledger row as the responder leaves it, told of the incident's alerts and entities. OLDER is a
# row written before the ledger kept those lists.
LEDGER = dict(State="open", TicketSystem="servicenow", TicketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", TicketNumber="SIR0010042", TicketUrl="https://x", SyncedStatus="New", SyncedSeverity="High", SyncedOwner="", SyncedAlertCount="2",
              SyncedAlertIds=json.dumps(ALERT_KEYS), SyncedEntityKeys=json.dumps(ENTITY_KEYS))
OLDER = {key: value for key, value in LEDGER.items() if key not in ("SyncedAlertIds", "SyncedEntityKeys")}
TOLD = {"Workflow_-_Ticket_servicenow": ok(200, TICKET), "HTTP_-_Record_sync_on_ledger": ok(204), "HTTP_-_Record_synced": ok(204)}
# A close is recorded only once the ticket Logic App answers that the ticket is closed.
TOLD_CLOSED = {**TOLD, "Workflow_-_Ticket_servicenow": ok(200, {**TICKET, "state": "closed", "created": False})}
# A run with nothing to tell still gives the incident's ledger row back, and writes its row.
NOTHING = {"HTTP_-_Record_nothing_told_on_ledger": ok(204), "HTTP_-_Record_nothing_to_tell": ok(204)}


def changed(**properties):
    trigger = copy.deepcopy(SYNC)
    trigger["incident"]["properties"].update(properties)
    return trigger


scenario("status and owner changed: one note that lists both", "sync", changed(status="Active", owner={"userPrincipalName": "sam@example.com"}),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("request", lambda run: same({key: run.gave("Compose_-_Request")[key] for key in ("operation", "ticketId", "note")},
        {"operation": "note", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": "The incident changed.\n- Status: New to Active\n- Owner: nobody to sam@example.com"})),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_sync_on_ledger")[key] for key in ("State", "SyncedStatus", "SyncedOwner")}, {"State": "open", "SyncedStatus": "Active", "SyncedOwner": "sam@example.com"})),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_synced")[0][key] for key in ("Stage", "Detail", "TicketNumber", "Status")},
        {"Stage": "noted", "Detail": "Status: New to Active; Owner: nobody to sam@example.com", "TicketNumber": "SIR0010042", "Status": "Active"})),
    ("an ordinary incident on an ordinary ticket: the row does not say it is confidential", lambda run: same((run.gave("Compose_-_Confidential"), run.body("HTTP_-_Record_synced")[0]["Confidential"]), (False, False))),
    ("the same ticket carries the incident, so nothing is written to the incident", lambda run: idle(run, "HTTP_-_Comment_new_ticket_on_incident")),
    ("the incident is still open, so the note asks for a ticket someone closed to be carried on", lambda run: same(run.gave("Compose_-_Request")["carryOnIfClosed"], True)),
])

# The rule for a changed incident runs on a change of owner too, so the ticket hears who has the
# incident without waiting for something else to change.
scenario("the owner alone changed: one note that says who has the incident now", "sync", changed(owner={"userPrincipalName": "sam@example.com"}),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("request", lambda run: same({key: run.gave("Compose_-_Request")[key] for key in ("operation", "ticketId", "note")},
        {"operation": "note", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": "The incident changed.\n- Owner: nobody to sam@example.com"})),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_sync_on_ledger")[key] for key in ("State", "SyncedStatus", "SyncedSeverity", "SyncedOwner")},
        {"State": "open", "SyncedStatus": "New", "SyncedSeverity": "High", "SyncedOwner": "sam@example.com"})),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_synced")[0][key] for key in ("Stage", "Detail", "Status")},
        {"Stage": "noted", "Detail": "Owner: nobody to sam@example.com", "Status": "New"})),
])

scenario("the owner was taken off: one note that says nobody has the incident", "sync",
    changed(owner={"objectId": None, "email": None, "assignedTo": None, "userPrincipalName": None}),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedOwner": "sam@example.com"})), **TOLD}, "Succeeded", [
    ("request", lambda run: same({key: run.gave("Compose_-_Request")[key] for key in ("operation", "note")},
        {"operation": "note", "note": "The incident changed.\n- Owner: sam@example.com to nobody"})),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["SyncedOwner"], "")),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_synced")[0][key] for key in ("Stage", "Detail")},
        {"Stage": "noted", "Detail": "Owner: sam@example.com to nobody"})),
])

scenario("the owner is the one the ticket was told: nothing to tell", "sync", changed(owner={"userPrincipalName": "sam@example.com"}),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedOwner": "sam@example.com"})), **NOTHING}, "Succeeded", [
    ("no ticket call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("row", lambda run: same(run.body("HTTP_-_Record_nothing_to_tell")[0]["Stage"], "skipped")),
])

scenario("the incident was closed: the ticket is closed with the classification", "sync",
    changed(status="Closed", classification="TruePositive", classificationReason="SuspiciousActivity", classificationComment="Confirmed with the user"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("request", lambda run: same((run.gave("Compose_-_Request")["operation"], run.gave("Compose_-_Request")["resolution"]),
        ("close", "The incident was closed. Classification: TruePositive. Reason: SuspiciousActivity. Comment: Confirmed with the user."))),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["State"], "closed")),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Stage"], "closed")),
    ("nothing is written to the incident", lambda run: idle(run, "HTTP_-_Comment_new_ticket_on_incident")),
    ("a close asks for nothing to be carried on", lambda run: same(run.gave("Compose_-_Request")["carryOnIfClosed"], False)),
])

scenario("a closing comment that already ends a sentence keeps its own full stop", "sync",
    changed(status="Closed", classification="BenignPositive", classificationReason="SuspiciousButExpected", classificationComment="Closed by hand, a test. "),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("resolution", lambda run: same(run.gave("Compose_-_Request")["resolution"],
        "The incident was closed. Classification: BenignPositive. Reason: SuspiciousButExpected. Comment: Closed by hand, a test.")),
])

scenario("a closing comment of only spaces reads as none given", "sync",
    changed(status="Closed", classification="FalsePositive", classificationReason="IncorrectAlertLogic", classificationComment="   "),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("resolution", lambda run: same(run.gave("Compose_-_Request")["resolution"],
        "The incident was closed. Classification: FalsePositive. Reason: IncorrectAlertLogic. Comment: none given.")),
])

scenario("the incident was merged into another: the ticket is closed as merged, not as resolved", "sync",
    changed(status="Closed", classification="Undetermined", labels=[{"labelName": "Redirected", "labelType": "AutoAssigned"}]),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("request", lambda run: same((run.gave("Compose_-_Request")["operation"], run.gave("Compose_-_Request")["resolution"]),
        ("close", "The incident was merged into another incident in the Microsoft Defender portal, which closed it. "
                  "Its alerts are worked under that incident now, so this ticket is closed as merged, not as resolved."))),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["State"], "closed")),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]),
        ("closed", "Merged into another incident. Status: New to Closed"))),
])

scenario("the incident was reopened: the ticket is reopened", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "State": "closed", "SyncedStatus": "Closed"})), **TOLD}, "Succeeded", [
    ("request", lambda run: same((run.gave("Compose_-_Request")["operation"], run.gave("Compose_-_Request")["note"]), ("reopen", "The incident was reopened.\n- Status: Closed to Active"))),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["State"], "open")),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]), ("noted", "Reopened. Status: Closed to Active"))),
    ("the ticket itself was reopened, so the incident's comment still names the right one", lambda run: idle(run, "HTTP_-_Comment_new_ticket_on_incident")),
    ("a reopen carries on by itself, so it does not ask", lambda run: same(run.gave("Compose_-_Request")["carryOnIfClosed"], False)),
])

CARRIED_ON = {"ticketSystem": "servicenow", "ticketId": "a1b2", "ticketNumber": "SIR0010050", "ticketUrl": f"{LINK}a1b2", "state": "open", "created": True, "continues": "SIR0010042"}

scenario("the incident was reopened and its ticket could not be: the ticket that carries it on is recorded, and named on the incident", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "State": "closed", "SyncedStatus": "Closed"})), **TOLD, "Workflow_-_Ticket_servicenow": ok(200, CARRIED_ON), "HTTP_-_Comment_new_ticket_on_incident": ok(201)}, "Succeeded", [
    ("the incident is told which ticket carries it now, in the words the responder's comment uses, and which it carries on from", lambda run: same(run.body("HTTP_-_Comment_new_ticket_on_incident")["properties"]["message"],
        f"Ticket SIR0010050 (servicenow) holds this incident: {LINK}a1b2. Correlation id: {CID}. It carries on from SIR0010042, which could not be reopened.")),
    ("as a new comment on the incident", lambda run: starts(run.sent("HTTP_-_Comment_new_ticket_on_incident")["uri"], f"https://management.azure.com{ARM}/comments/")),
    ("as sync's own identity", lambda run: same(run.sent("HTTP_-_Comment_new_ticket_on_incident")["authentication"], {"type": "ManagedServiceIdentity", "audience": "https://management.azure.com/"})),
    ("the incident is told before the ledger takes the new ticket, so a run that fails between the two is asked again and tells it then",
        lambda run: same(waits_for("sync", "Condition_-_Carried_on_in_another_ticket", "HTTP_-_Record_sync_on_ledger", "HTTP_-_Record_synced"), [["Compose_-_Ticket_now"], ["Condition_-_Carried_on_in_another_ticket"], ["HTTP_-_Record_sync_on_ledger"]])),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_sync_on_ledger")[key] for key in ("State", "TicketId", "TicketNumber", "TicketUrl")},
        {"State": "open", "TicketId": "a1b2", "TicketNumber": "SIR0010050", "TicketUrl": f"{LINK}a1b2"})),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_synced")[0][key] for key in ("Stage", "Detail", "TicketId", "TicketNumber")},
        {"Stage": "noted", "Detail": "Reopened. SIR0010050 continues SIR0010042, which could not be reopened. Status: Closed to Active", "TicketId": "a1b2", "TicketNumber": "SIR0010050"})),
])

scenario("the incident cannot be told which ticket carries it on (403): the ledger keeps the old ticket, so the next run asks again and tells it then", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "State": "closed", "SyncedStatus": "Closed"})), **TOLD, "Workflow_-_Ticket_servicenow": ok(200, CARRIED_ON),
     "HTTP_-_Comment_new_ticket_on_incident": refused(403, {"error": {"code": "AuthorizationFailed"}}), **EXIT}, "Failed", [
    ("the ledger is left as it was", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("no row says the ticket was told", lambda run: idle(run, "HTTP_-_Record_synced")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Comment_new_ticket_on_incident failed (403): ")),
], exit=True)

scenario("a close the ticket system answers open: nothing is recorded, a failed row, and the run fails", "sync", changed(status="Closed", classification="TruePositive"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD, **EXIT}, "Failed", [
    ("the ledger is not marked closed", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("no closed row", lambda run: idle(run, "HTTP_-_Record_synced")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"),
        "The servicenow ticket SIR0010042 answered open when it was asked to close, so the change did not land and the ledger is left as it was")),
    ("failed row", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Stage"], "failed")),
], exit=True)

scenario("a reopen the ticket system answers closed: nothing is recorded, and the run fails", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "State": "closed", "SyncedStatus": "Closed"})), **TOLD_CLOSED, **EXIT}, "Failed", [
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "The servicenow ticket SIR0010042 answered closed when it was asked to reopen")),
], exit=True)

# A note for an incident that is still open asks for a closed ticket to be carried on, so an answer
# that says closed is a ticket Logic App that did not: the incident would be open with no open ticket.
scenario("a note that asked for the ticket to be carried on is answered closed: nothing is recorded, and the run fails", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED, **EXIT}, "Failed", [
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "The servicenow ticket SIR0010042 answered closed when it was asked to note")),
], exit=True)

scenario("nothing the ticket shows has changed: skipped, and the ticket system is not called", "sync", changed(),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **NOTHING}, "Succeeded", [
    ("no call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("row", lambda run: same((run.body("HTTP_-_Record_nothing_to_tell")[0]["Stage"], run.body("HTTP_-_Record_nothing_to_tell")[0]["Detail"]), ("skipped", "Nothing changed that the ticket shows"))),
    ("the ledger row is given back with its lists as they were", lambda run: same((told(run, "HTTP_-_Record_nothing_told_on_ledger"), run.body("HTTP_-_Record_nothing_told_on_ledger")["SyncLeaseUntil"]), ((ALERT_KEYS, ENTITY_KEYS), ""))),
    ("the ledger is written before the row, so a run whose row is lost has still given the incident back", lambda run: same(waits_for("sync", "HTTP_-_Record_nothing_to_tell"), [["HTTP_-_Record_nothing_told_on_ledger"]])),
])

scenario("an alert was added: a note", "sync", changed(additionalData={"alertsCount": 3}),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"], "The incident changed.\n- Alerts: 2 to 3")),
])

# Microsoft Sentinel adds alerts and entities to an incident after its ticket has opened. Sync names
# on the ticket each one it has not been told of, made safe to read as the ticket's sections are,
# and keeps their keys on the ledger row so none is named twice.
LATE_ALERT = {"id": f"{ARM}/alerts/B2C3", "name": "B2C3", "properties": {"systemAlertId": "B2C3", "alertDisplayName": "Suspicious inbox forwarding rule", "productName": "Microsoft Defender for Office 365", "severity": "Medium"}}
LATE_ENTITIES = [
    ({"kind": "Account", "properties": {"accountName": "sam", "upnSuffix": "example.org", "aadUserId": "aaaaaaaa-0000-0000-0000-000000000002", "friendlyName": "sam"}},
     "account:sam@example.org", "New account: sam | sam[@]example[.]org | object id aaaaaaaa-0000-0000-0000-000000000002"),
    ({"kind": "Host", "properties": {"hostName": "pc02", "dnsDomain": "example.com", "friendlyName": "pc02"}}, "host:pc02.example.com", "New device: pc02 | pc02[.]example[.]com"),
    ({"kind": "Ip", "properties": {"address": "2001:db8::7"}}, "ip:2001:db8::7", "New IP address: 2001[:]db8[:][:]7"),
    ({"kind": "Url", "properties": {"url": "https://bad.example.net/x"}}, "url:https://bad.example.net/x", "New URL: hxxps://bad[.]example[.]net/x"),
    ({"kind": "DnsResolution", "properties": {"domainName": "bad.example.net"}}, "dnsresolution:bad.example.net", "New domain: bad[.]example[.]net"),
    ({"kind": "Mailbox", "properties": {"mailboxPrimaryAddress": "sam@example.org"}}, "mailbox:sam@example.org", "New mailbox: sam[@]example[.]org"),
    ({"kind": "MailMessage", "properties": {"sender": "alex@example.com", "recipient": "sam@example.org", "subject": "Figures, see http://share.example.org", "deliveryAction": "Delivered"}},
     "mailmessage:alex@example.com|sam@example.org|figures, see http://share.example.org",
     "New mail message: From alex[@]example[.]com to sam[@]example[.]org | Figures, see hxxp://share.example.org | Delivered"),
    # As Sentinel sends them: a sender that is an empty string, and a mailbox with no address.
    (UNKNOWN_SENDER, f"mailmessage:{MESSAGE_ID}", "New mail message: From an unknown sender to sam[@]example[.]org | Invoice overdue"),
    (UNNAMED_MAILBOX, "mailbox:shared finance", "New mailbox: Shared finance"),
    ({"kind": "File", "properties": {"fileName": "payload.exe", "directory": "C:\\Users\\alex\\Downloads", "friendlyName": "payload.exe"}},
     "file:c:/users/alex/downloads|payload.exe", "New file: payload.exe | C:\\Users\\alex\\Downloads"),
    ({"kind": "FileHash", "properties": {"algorithm": "SHA256", "hashValue": "E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855"}},
     "filehash:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "New file hash: SHA256: E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855"),
    ({"kind": "CloudApplication", "properties": {"appId": 20892, "appName": "Microsoft SharePoint Online"}}, "cloudapplication:20892", "New cloud application: Microsoft SharePoint Online"),
    ({"kind": "RegistryValue", "properties": {"friendlyName": "Run value pointing at http://bad.example.net as alex@example.com"}},
     "registryvalue:run value pointing at http://bad.example.net as alex@example.com", "New entity (RegistryValue): Run value pointing at hxxp://bad.example.net as alex[@]example.com"),
]
# The entities the ticket was raised with, sent again in another order and with a domain in capitals:
# the same entities, so none is named.
AGAIN = list(reversed(INCIDENT["properties"]["relatedEntities"][:3])) + [{"kind": "Host", "properties": {"hostName": "PC01", "dnsDomain": "Example.COM", "friendlyName": "PC01"}}]


def late(*entities, alerts=None, count=3, **properties):
    """The incident with the alert that arrived late, and these entities after the ones it was raised with."""
    return changed(alerts=INCIDENT["properties"]["alerts"] + ([LATE_ALERT] if alerts is None else alerts), relatedEntities=AGAIN + [entity for entity, _, _ in entities],
                   additionalData={"alertsCount": count}, **properties)


scenario("alerts and entities that arrived after the ticket opened: each named once, made safe, and kept on the ledger", "sync", late(*LATE_ENTITIES),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("a note", lambda run: same(run.gave("Compose_-_Request")["operation"], "note")),
    ("the note names each, alerts first", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"),
        ["The incident changed.", "- Alerts: 2 to 3", "- New alert: Suspicious inbox forwarding rule (Microsoft Defender for Office 365, Medium)"] + [f"- {line}" for _, _, line in LATE_ENTITIES])),
    ("the ledger keeps them all, in the same write as the values", lambda run: same(told(run, "HTTP_-_Record_sync_on_ledger"),
        (ALERT_KEYS + ["b2c3"], [ENTITY_KEYS[2], ENTITY_KEYS[1], ENTITY_KEYS[0], ENTITY_KEYS[3]] + [key for _, key, _ in LATE_ENTITIES]))),
    ("the ledger write carries the row version read under the lease, so it is refused if anything else wrote the row meanwhile", lambda run: same(run.sent("HTTP_-_Record_sync_on_ledger")["headers"]["If-Match"], LEASED_ETAG)),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]),
        ("noted", f"Alerts: 2 to 3; New alerts: 1, new entities: {len(LATE_ENTITIES)}"))),
])

scenario("processes that arrive late, as Microsoft Defender sends them: named once by command line, a long one cut, and one that is only a number neither named nor counted", "sync",
    late(*[(entity, None, None) for entity in AS_DEFENDER_SENDS if entity["kind"] == "Process"], alerts=[], count=2),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), ["The incident changed.",
        "- New process: cmd.exe /c fetch.exe hxxp://bad.example.net/a.exe",
        f"- {('New process: ' + ENCODED)[:500]} ... ({len('New process: ' + ENCODED)} characters)"])),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "New alerts: 0, new entities: 2")),
    ("the ledger gains two keys, and none for the number", lambda run: same(
        [key[:20] for key in told(run, "HTTP_-_Record_sync_on_ledger")[1][4:]], ["process:cmd.exe /c f", "process:powershell -"])),
])

scenario("only an entity arrived: a note that names it, and nothing else", "sync", late(LATE_ENTITIES[3], alerts=[], count=2),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"], "The incident changed.\n- New URL: hxxps://bad[.]example[.]net/x")),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "New alerts: 0, new entities: 1")),
])

scenario("the same alerts and entities sent again, reordered and in other capitals: nothing is named", "sync", late(alerts=[], count=2),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **NOTHING}, "Succeeded", [
    ("nothing to tell", lambda run: same(run.gave("Compose_-_Operation"), "none")),
    ("no call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("the ledger keeps the same keys, the incident's own first", lambda run: same(told(run, "HTTP_-_Record_nothing_told_on_ledger"), (ALERT_KEYS, [ENTITY_KEYS[2], ENTITY_KEYS[1], ENTITY_KEYS[0], ENTITY_KEYS[3]]))),
])

scenario("a ticket raised with no entities: the first entities to arrive are named", "sync", late(LATE_ENTITIES[2], alerts=[], count=2),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedEntityKeys": "[]"})), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), ["The incident changed.",
        "- New URL: hxxp://bad[.]example[.]net/login", "- New IP address: 203[.]0[.]113[.]7", "- New account: alex | alex[@]example[.]com | object id aaaaaaaa-0000-0000-0000-000000000001",
        "- New device: PC01 | PC01[.]Example[.]COM", "- New IP address: 2001[:]db8[:][:]7"])),
])

THIRTY_FIVE = [{"id": f"{ARM}/alerts/late-{i}", "properties": {"alertDisplayName": f"Late alert {i}", "severity": "Low", "productName": PRODUCT}} for i in range(1, 36)]

scenario("more than 30 new: 30 named, alerts first, and the rest counted", "sync", late(*LATE_ENTITIES[:3], alerts=THIRTY_FIVE, count=37),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"),
        ["The incident changed.", "- Alerts: 2 to 37"] + [f"- New alert: Late alert {i} ({PRODUCT}, Low)" for i in range(1, 31)] + ["- and 8 more"])),
    ("every one is kept on the ledger, named or counted", lambda run: same(len(told(run, "HTTP_-_Record_sync_on_ledger")[0]), 37)),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "Alerts: 2 to 37; New alerts: 35, new entities: 3")),
])

MANY = [{"id": f"{ARM}/alerts/{i}", "properties": {"alertDisplayName": f"Alert {i}", "severity": "Low", "productName": PRODUCT}} for i in range(1, 202)]

scenario("more alerts than the ledger keeps: none is named, rather than the same ones at every sync", "sync", late(alerts=MANY[2:], count=201),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("only the count is told", lambda run: same(run.gave("Compose_-_Request")["note"], "The incident changed.\n- Alerts: 2 to 201")),
    ("the ledger keeps the first 200", lambda run: same(told(run, "HTTP_-_Record_sync_on_ledger")[0], ALERT_KEYS + [str(i) for i in range(3, 201)])),
])

scenario("a row from before the ledger kept them: what is there now is recorded, and nothing is named", "sync", changed(status="Active", relatedEntities=AGAIN + [LATE_ENTITIES[3][0]]),
    {"HTTP_-_Read_ledger_row": rows(row(**OLDER)), **TOLD}, "Succeeded", [
    ("the note is the change alone", lambda run: same(run.gave("Compose_-_Request")["note"], "The incident changed.\n- Status: New to Active")),
    ("recorded", lambda run: same(told(run, "HTTP_-_Record_sync_on_ledger"), (ALERT_KEYS, [ENTITY_KEYS[2], ENTITY_KEYS[1], ENTITY_KEYS[0], ENTITY_KEYS[3], "url:https://bad.example.net/x"]))),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "Status: New to Active")),
])

scenario("a row from before the ledger kept them, and nothing changed: recorded with nothing said", "sync", changed(),
    {"HTTP_-_Read_ledger_row": rows(row(**OLDER)), **NOTHING}, "Succeeded", [
    ("no call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("skipped", lambda run: same(run.body("HTTP_-_Record_nothing_to_tell")[0]["Stage"], "skipped")),
    ("recorded", lambda run: same(told(run, "HTTP_-_Record_nothing_told_on_ledger"), (ALERT_KEYS, ENTITY_KEYS))),
    ("with the row version read under the lease", lambda run: same(run.sent("HTTP_-_Record_nothing_told_on_ledger")["headers"]["If-Match"], LEASED_ETAG)),
])

scenario("a close names nothing, so what arrived stays untold on the ledger", "sync", late(*LATE_ENTITIES[:2], alerts=[], count=2, status="Closed", classification="TruePositive"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("closed", lambda run: same(run.gave("Compose_-_Request")["operation"], "close")),
    ("the lists are as they were", lambda run: same(told(run, "HTTP_-_Record_sync_on_ledger"), (ALERT_KEYS, ENTITY_KEYS))),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]), ("closed", "Status: New to Closed"))),
])

scenario("a close of a row from before the ledger kept them: what is there now is recorded", "sync", changed(status="Closed", classification="TruePositive"),
    {"HTTP_-_Read_ledger_row": rows(row(**OLDER)), **TOLD_CLOSED}, "Succeeded", [
    ("recorded", lambda run: same(told(run, "HTTP_-_Record_sync_on_ledger"), (ALERT_KEYS, ENTITY_KEYS))),
])

scenario("a ticket raised in Jira is told through Jira's ticket Logic App, whichever system new tickets go to", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "TicketSystem": "jira", "TicketId": "10042", "TicketNumber": "SOC-7"})),
     "Workflow_-_Ticket_jira": ok(200, {**ISSUE, "created": False}), "HTTP_-_Record_sync_on_ledger": ok(204), "HTTP_-_Record_synced": ok(204)}, "Succeeded", [
    ("ServiceNow is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("request", lambda run: same({key: run.body("Workflow_-_Ticket_jira")[key] for key in ("operation", "ticketId", "correlationId")}, {"operation": "note", "ticketId": "10042", "correlationId": CID})),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_synced")[0][key] for key in ("Stage", "TicketSystem", "TicketNumber")}, {"Stage": "noted", "TicketSystem": "jira", "TicketNumber": "SOC-7"})),
])

# A ticket is found only where it was raised, so sync tells it in the destination the ledger row
# records, the one the responder raised it in.
CONFIDENTIAL = {**LEDGER, "TicketDestination": "confidential"}

scenario("a ticket raised in a destination is noted in that destination", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**CONFIDENTIAL)), **TOLD}, "Succeeded", [
    ("request", lambda run: same({key: run.body("Workflow_-_Ticket_servicenow")[key] for key in ("operation", "destination", "ticketId")},
        {"operation": "note", "destination": "confidential", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"})),
])

scenario("a ticket raised in a destination is closed in that destination", "sync", changed(status="Closed", classification="TruePositive"),
    {"HTTP_-_Read_ledger_row": rows(row(**CONFIDENTIAL)), **TOLD_CLOSED}, "Succeeded", [
    ("request", lambda run: same({key: run.body("Workflow_-_Ticket_servicenow")[key] for key in ("operation", "destination", "ticketId")},
        {"operation": "close", "destination": "confidential", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"})),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["State"], "closed")),
])

scenario("a ticket raised in a destination is reopened in that destination", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**CONFIDENTIAL, "State": "closed", "SyncedStatus": "Closed"})), **TOLD}, "Succeeded", [
    ("request", lambda run: same((run.body("Workflow_-_Ticket_servicenow")["operation"], run.body("Workflow_-_Ticket_servicenow")["destination"]), ("reopen", "confidential"))),
])

scenario("a ledger row that records no destination names none: the ticket is told where new tickets go", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("request", lambda run: same(run.body("Workflow_-_Ticket_servicenow")["destination"], "")),
])

scenario("a Jira ticket raised in a destination is told through Jira, in that destination", "sync", changed(status="Closed"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "TicketSystem": "jira", "TicketDestination": "service-desk", "TicketId": "10042", "TicketNumber": "OPS-7"})),
     "Workflow_-_Ticket_jira": ok(200, {**ISSUE, "state": "closed", "created": False}), "HTTP_-_Record_sync_on_ledger": ok(204), "HTTP_-_Record_synced": ok(204)}, "Succeeded", [
    ("request", lambda run: same({key: run.body("Workflow_-_Ticket_jira")[key] for key in ("operation", "destination", "ticketId")},
        {"operation": "close", "destination": "service-desk", "ticketId": "10042"})),
    ("ServiceNow is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
])

scenario("the ledger has no row for the incident: the run fails and guesses nothing", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(), **EXIT}, "Failed", [
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The ledger holds no ticket for this incident, so there is nothing to tell")),
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("failed row", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Responder"], run.body("HTTP_-_Record_failure")[0]["Decision"]), ("sync", "sync"))),
    ("a run that fails before it can tell does not say the incident is confidential", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Confidential"], False)),
    ("this run never held the lease, so it has none to give back", lambda run: idle(run, RELEASE)),
    ("comment id", lambda run: same(run.sent("HTTP_-_Comment_failure_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000f3-2222-3333-4444-555555555555")),
], exit=True)

UNKNOWN_SYSTEM = {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "TicketSystem": "another"})), "HTTP_-_Record_unknown_ticket_system": ok(204)}
RELEASE_UNKNOWN = "HTTP_-_Release_lease_unknown_ticket_system"

scenario("the ledger names a ticket system this deployment does not have: the lease is given back, a failed row and a failed run", "sync", changed(status="Active"),
    {**UNKNOWN_SYSTEM, RELEASE_UNKNOWN: ok(204)}, "Failed", [
    ("row", lambda run: same((run.body("HTTP_-_Record_unknown_ticket_system")[0]["Stage"], run.body("HTTP_-_Record_unknown_ticket_system")[0]["Detail"]),
        ("failed", "The ledger names the ticket system another, which this deployment has no ticket Logic App for"))),
    ("the lease is given back with the row version read under it, and nothing else on the row changes", lambda run: same(
        (run.sent(RELEASE_UNKNOWN)["headers"]["If-Match"], sorted(run.body(RELEASE_UNKNOWN)), run.body(RELEASE_UNKNOWN)["SyncLeaseUntil"]), (LEASED_ETAG, ["LastTouched", "SyncLeaseUntil"], ""))),
    ("the run ends inside the scope, so the failure exit never runs and gives nothing back itself", lambda run: idle(run, RELEASE)),
    ("the lease goes back first, and the row and the end of the run follow however that write ends", lambda run: same(
        waits_for("sync", "HTTP_-_Record_unknown_ticket_system", "Terminate_-_Unknown_ticket_system", statuses=True),
        [{RELEASE_UNKNOWN: ["Succeeded", "Failed", "TimedOut"]}, {"HTTP_-_Record_unknown_ticket_system": ["Succeeded", "Failed", "TimedOut"]}])),
])

scenario("a ticket system this deployment does not have, and the ledger will not take the lease back (412): the failed row is written and the run fails all the same", "sync", changed(status="Active"),
    {**UNKNOWN_SYSTEM, RELEASE_UNKNOWN: refused(412, {"odata.error": {"code": "UpdateConditionNotSatisfied"}})}, "Failed", [
    ("the write was tried, and refused", lambda run: same(run.status(RELEASE_UNKNOWN), "Failed")),
    ("row", lambda run: same(run.body("HTTP_-_Record_unknown_ticket_system")[0]["Stage"], "failed")),
    ("the run ends as it did before", lambda run: same(run.sent("Terminate_-_Unknown_ticket_system")["runError"]["code"], "UnknownTicketSystem")),
])

scenario("the ticket system refuses the close (409): the ledger is not marked closed, and the ticket Logic App is asked once", "sync", changed(status="Closed"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketNotClosed", "message": "ServiceNow refused to close the ticket (403): Operation Failed"}}), **EXIT}, "Failed", [
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("asked once", lambda run: same(run.sent("Workflow_-_Ticket_servicenow").get("retryPolicy"), {"type": "none"})),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (409): ")),
    ("the ticket Logic App answered, so nothing is still working on the ticket, and the lease is given back", given_back),
], exit=True)

scenario("the ticket Logic App fails (502): it is not asked again at once, so one failure is one failed run", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}}), **EXIT}, "Failed", [
    ("asked once", lambda run: same(run.sent("Workflow_-_Ticket_servicenow").get("retryPolicy"), {"type": "none"})),
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (502): ")),
    ("a 502 with the code TicketFailed is the ticket Logic App's own answer, so the lease is given back", given_back),
    ("that code is what every 502 a ticket Logic App sends itself carries", lambda run: same(own_502_codes(), {"TicketFailed"})),
], exit=True)

scenario("the ledger's ticket is gone from the ticket system (409 TicketMismatch): the run fails and says so", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketMismatch", "message": "No ticket carries the correlation id, as far as this identity can read"}}), **EXIT}, "Failed", [
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("what failed", lambda run: holds(run.gave("Compose_-_Failure_detail"), "TicketMismatch")),
    ("the lease is given back", given_back),
], exit=True)

# The lease. Sync takes its incident's ledger row for itself before it compares or tells anything, so
# two runs for one incident never tell the ticket the same change twice. The row says which run
# holds it and until when; the write that takes it carries the row version just read, and the row
# read back afterwards says whether this run got it.
ANOTHER = {"SyncLeaseRun": "another-run", "SyncLeaseUntil": "2026-01-10T00:05:00.0000000Z"}
RAN_OUT = {"SyncLeaseRun": "another-run", "SyncLeaseUntil": "2026-01-09T23:55:00.0000000Z"}
ACTIVE = {**LEDGER, "SyncedStatus": "Active"}
WAIT = "Wait_-_For_the_run_that_holds_the_incident"


def ours(**ledger):
    """The ledger's answer to the read-back when this run holds the row."""
    return rows(row(LEASED_ETAG, **ledger, SyncLeaseRun="offline", SyncLeaseUntil=LEASE_UNTIL))


scenario("the lease: taken with the row version just read, for fifteen minutes, and given back by the write that ends the run", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("the row is read with its version", lambda run: same(run.sent("HTTP_-_Read_ledger_row")["headers"]["Accept"], "application/json;odata=fullmetadata")),
    ("taken with that version", lambda run: same(run.sent("HTTP_-_Take_sync_lease")["headers"]["If-Match"], 'W/"e1"')),
    ("for this run, for fifteen minutes", lambda run: same(run.body("HTTP_-_Take_sync_lease"), {"SyncLeaseRun": "offline", "SyncLeaseUntil": LEASE_UNTIL})),
    ("the row is read back whether the write was accepted or refused", lambda run: same(waits_for("sync", "HTTP_-_Confirm_sync_lease", statuses=True), [{"HTTP_-_Take_sync_lease": ["Succeeded", "Failed", "TimedOut"]}])),
    ("one turn is enough", lambda run: same(len(run.each("HTTP_-_Read_ledger_row")), 1)),
    ("nothing waited", lambda run: idle(run, WAIT)),
    ("the write that ends the run carries the version read back, and gives the lease back", lambda run: same(
        (run.sent("HTTP_-_Record_sync_on_ledger")["headers"]["If-Match"], run.body("HTTP_-_Record_sync_on_ledger")["SyncLeaseUntil"]), (LEASED_ETAG, ""))),
])

scenario("another run is telling the ticket: this run waits, takes the incident once it is given back, and tells nothing that run already told", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": [rows(row(**LEDGER, **ANOTHER)), rows(row('W/"e2"', **ACTIVE, SyncLeaseRun="another-run", SyncLeaseUntil=""))],
     "HTTP_-_Confirm_sync_lease": ours(**ACTIVE), **NOTHING}, "Succeeded", [
    ("it waited once", lambda run: same(len(run.each(WAIT)), 1)),
    ("ten seconds", lambda run: same(rendered("sync", WAIT)["inputs"], {"interval": {"count": 10, "unit": "Second"}})),
    ("it took nothing while the row was held", lambda run: same(len(run.each("HTTP_-_Take_sync_lease")), 1)),
    ("with the version the other run left", lambda run: same(run.sent("HTTP_-_Take_sync_lease")["headers"]["If-Match"], 'W/"e2"')),
    ("the other run told the ticket, so this one has nothing to tell", lambda run: same(run.gave("Compose_-_Operation"), "none")),
    ("the ticket system is not called a second time", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
])

scenario("a lease whose time has passed belongs to a run that never finished, and is taken over", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, **RAN_OUT)), **TOLD}, "Succeeded", [
    ("nothing waited", lambda run: idle(run, WAIT)),
    ("taken", lambda run: same(run.body("HTTP_-_Take_sync_lease")["SyncLeaseRun"], "offline")),
    ("and the ticket is told", lambda run: same(run.gave("Compose_-_Request")["operation"], "note")),
])

scenario("two runs take the incident at once and the ledger accepts the other (412): this run waits its turn", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": [rows(row(**LEDGER)), rows(row('W/"e2"', **LEDGER, **ANOTHER)), rows(row('W/"e3"', **ACTIVE, SyncLeaseRun="another-run", SyncLeaseUntil=""))],
     "HTTP_-_Take_sync_lease": [refused(412, {"odata.error": {"code": "UpdateConditionNotSatisfied"}}), ok(204)],
     "HTTP_-_Confirm_sync_lease": [rows(row('W/"e2"', **LEDGER, **ANOTHER)), ours(**ACTIVE)], **NOTHING}, "Succeeded", [
    ("three turns: refused, held, taken", lambda run: same((len(run.each("HTTP_-_Read_ledger_row")), len(run.each("HTTP_-_Take_sync_lease")), len(run.each(WAIT))), (3, 2, 1))),
    ("a refusal of that kind is not a fault", lambda run: same(run.gave("Compose_-_Operation"), "none")),
    ("the ticket system is not called a second time", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
])

scenario("the write that takes the incident lands and its answer is lost, so the retry is refused (412): the row names this run, and it goes on", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "HTTP_-_Take_sync_lease": refused(412, {"odata.error": {"code": "UpdateConditionNotSatisfied"}}),
     "HTTP_-_Confirm_sync_lease": ours(**LEDGER), **TOLD}, "Succeeded", [
    ("read from the row, not from the write's answer", lambda run: same(run.gave("Compose_-_Lease_after"), "ours")),
    ("the ticket is told", lambda run: same(run.gave("Compose_-_Request")["operation"], "note")),
])

scenario("the ledger will not let this run take the incident (403): nothing is told, the loop does not ask again, and the run fails with what the ledger said", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "HTTP_-_Take_sync_lease": refused(403, {"odata.error": {"code": "AuthorizationPermissionMismatch"}}),
     "HTTP_-_Confirm_sync_lease": rows(row(**LEDGER)), **EXIT}, "Failed", [
    ("asked once", lambda run: same(len(run.each("HTTP_-_Take_sync_lease")), 1)),
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "The ledger row could not be taken for this run (403): ")),
    ("in the ledger's words", lambda run: holds(run.gave("Compose_-_Failure_detail"), "AuthorizationPermissionMismatch")),
    ("this run never held the lease, so it has none to give back", lambda run: idle(run, RELEASE)),
    ("failed row", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Stage"], "failed")),
], exit=True)

scenario("the ledger cannot be read (403): nothing is told, the loop does not ask again, and the run fails", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": refused(403, {"odata.error": {"code": "AuthorizationFailure"}}), **EXIT}, "Failed", [
    ("read once", lambda run: same(len(run.each("HTTP_-_Read_ledger_row")), 1)),
    ("nothing is taken", lambda run: idle(run, "HTTP_-_Take_sync_lease")),
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "The ledger row could not be read (403): ")),
    ("this run never held the lease, so it has none to give back", lambda run: idle(run, RELEASE)),
], exit=True)

scenario("the row cannot be read back after the lease was asked for (500): this run cannot know it holds the incident, tells nothing, and fails", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "HTTP_-_Confirm_sync_lease": refused(500, {"odata.error": {"code": "InternalError"}}), **EXIT}, "Failed", [
    ("one turn", lambda run: same(len(run.each("HTTP_-_Read_ledger_row")), 1)),
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "The ledger row could not be read back after the lease was asked for (500): ")),
    ("a run that cannot know it holds the lease does not try to give it back", lambda run: idle(run, RELEASE)),
], exit=True)

scenario("another run holds the incident for the whole of the wait: this run tells nothing, and fails", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, **ANOTHER)), **EXIT}, "Failed", [
    ("it looked 105 times, ten seconds apart, which outlasts a lease of fifteen minutes", lambda run: same(
        (len(run.each("HTTP_-_Read_ledger_row")), len(run.each(WAIT)), rendered("sync", "Until_-_Lease_settled")["limit"]), (105, 105, {"count": 105, "timeout": "PT25M"}))),
    ("it never took the row", lambda run: idle(run, "HTTP_-_Take_sync_lease")),
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "Another run held this incident for the whole of the wait, so this run told the ticket nothing")),
    ("the lease is the other run's, and is left alone", lambda run: idle(run, RELEASE)),
], exit=True)

scenario("a ledger row that names no ticket: there is nothing to take, and the run fails", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(State="claimed", ClaimedBy="a-dispatcher-run")), **EXIT}, "Failed", [
    ("nothing is taken", lambda run: idle(run, "HTTP_-_Take_sync_lease")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The ledger holds no ticket for this incident, so there is nothing to tell")),
    ("this run never held the lease, so it has none to give back", lambda run: idle(run, RELEASE)),
], exit=True)

scenario("something else wrote the row while this run held it (412 on the write that ends the run): the run fails, and no row says the ticket was told", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD, "HTTP_-_Record_sync_on_ledger": NOT_THIS_VERSION, RELEASE: NOT_THIS_VERSION, **EXIT}, "Failed", [
    ("no row says the ticket was told", lambda run: idle(run, "HTTP_-_Record_synced")),
    ("the lease is asked back with the same row version, and refused as that write was: it is no longer this run's to give", lambda run: same(
        (run.status(RELEASE), run.sent(RELEASE)["headers"]["If-Match"]), ("Failed", LEASED_ETAG))),
    ("what failed is the write that ended the run, not the one that asked the lease back", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Record_sync_on_ledger failed (412): ")),
], exit=True)

# A run that fails gives its lease back, so the next run for the incident does not wait for the
# lease to run out. It does so only when it holds the lease, and only when every ticket Logic App it
# called has answered: one that never answered may still be telling the ticket, and the lease is
# what keeps another run from telling the ticket the same thing beside it.
#
# A ticket Logic App answers 502 itself when its own work fails, with the code TicketFailed. The
# platform answers 502 or 504 in its place when it ended without a response or did not answer in
# time, so the status alone does not say which. The bodies below stand in for the platform's: what
# sync reads is that none of them is the ticket Logic App's own.
NOT_ANSWERED = [
    ("times out", TIMED_OUT),
    ("ends with no status", {"status": "Failed", "code": "BadGateway", "error": {"code": "BadGateway", "message": "The connection was closed."}}),
    ("is answered 502 by the platform, not by the ticket Logic App", refused(502, {"error": {"code": "NoResponse", "message": "The server did not receive a response from an upstream server."}})),
    ("is answered 502 with a page that is not JSON", refused(502, "<html><body>Bad Gateway</body></html>")),
    ("is answered 504 by the platform", refused(504, {"error": {"code": "GatewayTimeout", "message": "The gateway did not receive a response in time."}})),
    ("is answered 408", refused(408, {"error": {"code": "RequestTimeout", "message": "The request timed out."}})),
]

for how, answer in NOT_ANSWERED:
    scenario(f"the call to the ticket Logic App {how}: the run fails and keeps its lease, since the ticket Logic App may still be telling the ticket", "sync", changed(status="Active"),
        {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": answer, **EXIT}, "Failed", [
        ("the call that ended without the ticket Logic App's answer", lambda run: same(unanswered(run), ["Workflow_-_Ticket_servicenow"])),
        ("the lease is kept, and runs out by itself", lambda run: idle(run, RELEASE)),
        ("the ledger is left as it was", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
        ("the failure is recorded as any other is", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Stage"], run.status("HTTP_-_Comment_failure_on_incident")), ("failed", "Succeeded"))),
        ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (")),
    ], exit=True)

REFUSED_RELEASES = [
    ("the ledger refuses the write (412)", NOT_THIS_VERSION, "Failed"),
    ("the ledger cannot be reached (503)", refused(503, {"odata.error": {"code": "ServerBusy"}}), "Failed"),
    ("the write times out", TIMED_OUT, "TimedOut"),
]

for how, answer, ended in REFUSED_RELEASES:
    scenario(f"a failed run cannot give its lease back, because {how}: it still fails with what stopped it, and the failure is still recorded", "sync", changed(status="Closed"),
        {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketNotClosed", "message": "ServiceNow refused to close the ticket (403): Operation Failed"}}),
         RELEASE: answer, **EXIT}, "Failed", [
        ("the write was tried", lambda run, ended=ended: same(run.status(RELEASE), ended)),
        ("what failed is the ticket Logic App's refusal, not that write", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (409): ")),
        ("the failed row says so", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "Workflow_-_Ticket_servicenow failed (409): ")),
        ("the incident is told so", lambda run: holds(run.body("HTTP_-_Comment_failure_on_incident")["properties"]["message"], "What failed: Workflow_-_Ticket_servicenow failed (409): ")),
        ("and the run ends with it", lambda run: same(
            (run.sent("Terminate_-_Run_failed")["runError"]["code"], run.sent("Terminate_-_Run_failed")["runError"]["message"].startswith("Workflow_-_Ticket_servicenow failed (409): ")), ("SyncFailed", True))),
    ], exit=True)

scenario("the failure exit gives the lease back before it records the failure, and nothing it does there can change what the run says failed", "sync", changed(status="Closed"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketNotClosed", "message": "ServiceNow refused to close the ticket (403): Operation Failed"}}), **EXIT}, "Failed", [
    ("given back", given_back),
    ("every call sync makes to a ticket Logic App is asked about, the note that a close is held included", lambda run: same(
        sorted(call["name"] for call in run.gave("Compose_-_Ticket_calls")), sorted(name for name in operations("sync")))),
    ("the row and the comment come after it, however it ends", lambda run: same(
        waits_for("sync", "HTTP_-_Record_failure", statuses=True), [{"Condition_-_Lease_can_be_given_back": ["Succeeded", "Failed", "Skipped", "TimedOut"]}])),
    ("the write is not among the calls the failure is read from, so a refusal of it is never what the run says failed", lambda run: same(
        RELEASE in [call["name"] for call in run.gave("Compose_-_Calls")], False)),
    ("only sync has a lease, so no other workflow's failure exit has these steps", lambda run: same(
        sorted(path.stem.removeprefix(PREFIX) for path in DEFINITIONS.glob("*.json") if RELEASE in path.read_text(encoding="utf-8")), ["sync"])),
], exit=True)

# Runs for one incident can finish out of order. A run that carries an older picture of the incident
# than the ticket has been told tells nothing: compared with the newer record it would undo it.
NEWER = {**LEDGER, "State": "closed", "SyncedStatus": "Closed", "SyncedSeverity": "Low", "SyncedModified": "2026-01-09T23:30:00.0000000Z"}
STALE = {"HTTP_-_Release_lease_stale": ok(204), "HTTP_-_Record_stale": ok(204)}

scenario("an older picture of the incident than its ticket has been told: nothing is told, so the ticket of an incident closed a moment later is not reopened", "sync",
    changed(status="Active", lastModifiedTimeUtc="2026-01-09T23:29:59.5Z"), {"HTTP_-_Read_ledger_row": rows(row(**NEWER)), **STALE}, "Succeeded", [
    ("stale", lambda run: same(run.gave("Compose_-_Operation"), "stale")),
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("the lease is given back, and nothing else on the row changes", lambda run: same(sorted(run.body("HTTP_-_Release_lease_stale")), ["LastTouched", "SyncLeaseUntil"])),
    ("with the row version read under the lease", lambda run: same(run.sent("HTTP_-_Release_lease_stale")["headers"]["If-Match"], LEASED_ETAG)),
    ("the row says why, and carries what the ticket knows, not the older picture", lambda run: same(
        {key: run.body("HTTP_-_Record_stale")[0][key] for key in ("Stage", "Status", "Severity", "Detail")},
        {"Stage": "skipped", "Status": "Closed", "Severity": "Low", "Detail": "This run carried an older picture of the incident than its ticket has been told, so it told the ticket nothing"})),
])

scenario("the same picture of the incident sent again is not older: it is compared as usual, and has nothing to tell", "sync",
    changed(status="Closed", severity="Low", lastModifiedTimeUtc="2026-01-09T23:30:00Z"),
    {"HTTP_-_Read_ledger_row": rows(row(**NEWER)), **NOTHING}, "Succeeded", [
    ("not stale", lambda run: same(run.gave("Compose_-_Stale"), False)),
    ("nothing to tell", lambda run: same(run.gave("Compose_-_Operation"), "none")),
])

scenario("times are compared as times, however many decimal places Microsoft Sentinel gives: half a second later is later", "sync",
    changed(status="Active", lastModifiedTimeUtc="2026-01-09T23:30:00.5Z"), {"HTTP_-_Read_ledger_row": rows(row(**NEWER)), **TOLD}, "Succeeded", [
    ("not stale", lambda run: same(run.gave("Compose_-_Stale"), False)),
    ("the incident was opened again after it was closed, so its ticket is reopened", lambda run: same(run.gave("Compose_-_Request")["operation"], "reopen")),
    ("the ledger records how recent the picture was", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["SyncedModified"], "2026-01-09T23:30:00.5Z")),
])

scenario("a time with no decimal places is older than the same second and a half", "sync",
    changed(status="Active", lastModifiedTimeUtc="2026-01-09T23:30:00Z"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**NEWER, "SyncedModified": "2026-01-09T23:30:00.5Z"})), **STALE}, "Succeeded", [
    ("stale", lambda run: same(run.gave("Compose_-_Operation"), "stale")),
])

scenario("a picture with no time on it is never read as stale, and leaves the ledger's time as it was", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedModified": "2026-01-09T23:30:00.0000000Z"})), **TOLD}, "Succeeded", [
    ("not stale", lambda run: same(run.gave("Compose_-_Stale"), False)),
    ("the ledger's time stays", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["SyncedModified"], "2026-01-09T23:30:00.0000000Z")),
])

# A ticket's severity is set when the ticket is raised and never written again. A change of the
# incident's severity is told in a note, and the field is left to the people working the ticket.
scenario("the incident's severity changed: told in a note, and nothing in the request can set the ticket's severity", "sync", changed(severity="Low"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"], "The incident changed.\n- Severity: High to Low")),
    ("the request has no part of a ticket in it", lambda run: same(sorted(run.body("Workflow_-_Ticket_servicenow")), ["carryOnIfClosed", "correlationId", "destination", "note", "operation", "resolution", "ticketId"])),
    ("the ledger records what the ticket was told", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["SyncedSeverity"], "Low")),
])

# Someone closed the ticket in the ticket system while its incident was still open. The next note
# asks for it to be carried on, and the ticket Logic App reopens it or raises a new ticket.
scenario("someone closed the ticket while the incident was open, and it could not be reopened: the ticket that carries the incident on is recorded, and named on the incident with why", "sync",
    changed(status="Active"), {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD, "Workflow_-_Ticket_servicenow": ok(200, CARRIED_ON), "HTTP_-_Comment_new_ticket_on_incident": ok(201)}, "Succeeded", [
    ("asked as a note", lambda run: same((run.body("Workflow_-_Ticket_servicenow")["operation"], run.body("Workflow_-_Ticket_servicenow")["carryOnIfClosed"]), ("note", True))),
    ("the incident is told which ticket carries it now, and why", lambda run: same(run.body("HTTP_-_Comment_new_ticket_on_incident")["properties"]["message"],
        f"Ticket SIR0010050 (servicenow) holds this incident: {LINK}a1b2. Correlation id: {CID}. It carries on from SIR0010042, which was closed while this incident was still open, and could not be reopened.")),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_sync_on_ledger")[key] for key in ("State", "TicketId", "TicketNumber", "TicketUrl")},
        {"State": "open", "TicketId": "a1b2", "TicketNumber": "SIR0010050", "TicketUrl": f"{LINK}a1b2"})),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_synced")[0][key] for key in ("Stage", "Detail", "TicketNumber")},
        {"Stage": "noted", "Detail": "The ticket was closed while the incident was still open. SIR0010050 continues SIR0010042, which could not be reopened. Status: New to Active", "TicketNumber": "SIR0010050"})),
])

scenario("someone closed the ticket while the incident was open, and the ticket system reopened it: the row says so, and the incident's comment still names the right ticket", "sync",
    changed(status="Active"), {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD, "Workflow_-_Ticket_servicenow": ok(200, {**TICKET, "created": False, "reopened": True})}, "Succeeded", [
    ("nothing is written to the incident", lambda run: idle(run, "HTTP_-_Comment_new_ticket_on_incident")),
    ("ledger", lambda run: same((run.body("HTTP_-_Record_sync_on_ledger")["State"], run.body("HTTP_-_Record_sync_on_ledger")["TicketNumber"]), ("open", "SIR0010042"))),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "The ticket was closed while the incident was still open, and was reopened. Status: New to Active")),
])

# A close the ticket system will not make is an answer, not a fault: the ticket is told once, the
# ledger keeps the ticket open and remembers the close is held, and the run does not fail. The sweep
# sees a closed incident whose ticket was last told it was open, and asks again.
REFUSAL = "ServiceNow refused to close the ticket (403): Operation against file 'sn_si_incident' was aborted by Business Rule 'Disallow closure with open response task^0a1b'."
KEPT_OPEN = {"Workflow_-_Ticket_servicenow": ok(200, {**TICKET, "created": False, "refused": REFUSAL}), "HTTP_-_Record_close_held_on_ledger": ok(204), "HTTP_-_Record_held": ok(204)}
HELD_SINCE = {**LEDGER, "SyncedStatus": "Closed", "CloseHeldSince": "2026-01-09T22:00:00.0000000Z", "CloseHeldReason": REFUSAL}
CLOSING = dict(status="Closed", classification="TruePositive", classificationReason="SuspiciousActivity", classificationComment="Confirmed with the user", owner={"userPrincipalName": "sam@example.com"})

scenario("the ticket system will not close the ticket: the ticket is told once, with why and the resolution, the ledger holds the close, and the run does not fail", "sync", changed(**CLOSING),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **KEPT_OPEN, "Workflow_-_Note_close_held_servicenow": ok(200, {**TICKET, "created": False})}, "Succeeded", [
    ("held", lambda run: same(run.gave("Compose_-_Outcome"), "held")),
    ("the ticket is told", lambda run: same(run.body("Workflow_-_Note_close_held_servicenow"), {"operation": "note", "correlationId": CID, "destination": "", "ticketId": SID, "note": "\n".join([
        "The incident was closed in Microsoft Sentinel, and this ticket could not be closed with it.",
        f"- {REFUSAL}",
        "- The incident was closed. Classification: TruePositive. Reason: SuspiciousActivity. Comment: Confirmed with the user.",
        "- Status: New to Closed",
        "- Owner: nobody to sam@example.com",
        "The ticket stays open until someone closes it here. The close is also asked for again from time to time over the next 7 days, and goes through once nothing holds the ticket open."])})),
    ("asked once", lambda run: same(run.sent("Workflow_-_Note_close_held_servicenow").get("retryPolicy"), {"type": "none"})),
    ("the ledger keeps the ticket open, remembers the close is held and why, records what the ticket was told, and gives the lease back", lambda run: same(
        {key: value for key, value in run.body("HTTP_-_Record_close_held_on_ledger").items() if key not in ("LastSyncedAt", "LastTouched")},
        {"CloseHeldSince": "2026-01-10T00:00:05.0000000Z", "CloseHeldReason": REFUSAL, "SyncedStatus": "Closed", "SyncedSeverity": "High", "SyncedOwner": "sam@example.com", "SyncedAlertCount": "2", "SyncedModified": "", "SyncLeaseUntil": ""})),
    ("the ticket is told before the ledger says it was, so a note that fails is tried again", lambda run: same(
        waits_for("sync", "HTTP_-_Record_close_held_on_ledger", "HTTP_-_Record_held"), [["Condition_-_Ticket_not_yet_told_the_close_is_held"], ["HTTP_-_Record_close_held_on_ledger"]])),
    ("a held row, not a closed one", lambda run: same({key: run.body("HTTP_-_Record_held")[0][key] for key in ("Stage", "Status", "TicketNumber", "Detail")},
        {"Stage": "held", "Status": "Closed", "TicketNumber": "SIR0010042", "Detail": f"The ticket could not be closed, and was told so. {REFUSAL}"})),
    ("nothing says the ticket was closed", lambda run: same((idle(run, "HTTP_-_Record_sync_on_ledger"), idle(run, "HTTP_-_Record_synced")), (True, True))),
])

scenario("the close is still refused at a later try: the ticket is not told a second time, and the ledger keeps when it was first held", "sync", changed(**CLOSING),
    {"HTTP_-_Read_ledger_row": rows(row(**HELD_SINCE)), **KEPT_OPEN}, "Succeeded", [
    ("asked to close again", lambda run: same(run.body("Workflow_-_Ticket_servicenow")["operation"], "close")),
    ("no second note", lambda run: idle(run, "Workflow_-_Note_close_held_servicenow")),
    ("first held", lambda run: same(run.body("HTTP_-_Record_close_held_on_ledger")["CloseHeldSince"], "2026-01-09T22:00:00.0000000Z")),
    ("row", lambda run: same((run.body("HTTP_-_Record_held")[0]["Stage"], run.body("HTTP_-_Record_held")[0]["Detail"]), ("held", f"The ticket still could not be closed. {REFUSAL}"))),
])

scenario("a held close goes through at a later try: recorded closed, and no longer held", "sync", changed(**CLOSING),
    {"HTTP_-_Read_ledger_row": rows(row(**HELD_SINCE)), **TOLD_CLOSED}, "Succeeded", [
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_sync_on_ledger")[key] for key in ("State", "CloseHeldSince", "CloseHeldReason")}, {"State": "closed", "CloseHeldSince": "", "CloseHeldReason": ""})),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Stage"], "closed")),
])

scenario("the incident is opened again while its close is held: the ticket hears of it, and the close is no longer held", "sync", changed(status="Active", owner={"userPrincipalName": "sam@example.com"}),
    {"HTTP_-_Read_ledger_row": rows(row(**{**HELD_SINCE, "SyncedOwner": "sam@example.com"})), **TOLD}, "Succeeded", [
    ("note", lambda run: same((run.gave("Compose_-_Request")["operation"], run.gave("Compose_-_Request")["note"]), ("note", "The incident changed.\n- Status: Closed to Active"))),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_sync_on_ledger")[key] for key in ("State", "SyncedStatus", "CloseHeldSince")}, {"State": "open", "SyncedStatus": "Active", "CloseHeldSince": ""})),
])

scenario("the note that says the close is held cannot be written (502): the run fails, and the ledger does not say the ticket was told, so the next try tells it", "sync", changed(**CLOSING),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **KEPT_OPEN, "Workflow_-_Note_close_held_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}}), **EXIT}, "Failed", [
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_close_held_on_ledger")),
    ("no held row", lambda run: idle(run, "HTTP_-_Record_held")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Note_close_held_servicenow failed (502): ")),
    ("the ticket Logic App answered both times it was called, so the lease is given back", given_back),
], exit=True)

scenario("the note that says the close is held gets no answer: the run fails and keeps its lease, since the ticket Logic App may still be writing the note", "sync", changed(**CLOSING),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **KEPT_OPEN, "Workflow_-_Note_close_held_servicenow": TIMED_OUT, **EXIT}, "Failed", [
    ("the close was answered, and the note was not", lambda run: same(unanswered(run), ["Workflow_-_Note_close_held_servicenow"])),
    ("the lease is kept", lambda run: idle(run, RELEASE)),
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_close_held_on_ledger")),
    ("failed row", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Stage"], "failed")),
], exit=True)

scenario("a Jira issue that will not close is told through Jira's ticket Logic App, in the destination it was raised in", "sync", changed(**CLOSING),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "TicketSystem": "jira", "TicketDestination": "service-desk", "TicketId": "10042", "TicketNumber": "OPS-7"})),
     "Workflow_-_Ticket_jira": ok(200, {**ISSUE, "created": False, "refused": "Jira would not move OPS-7 to Done: a field the workflow asks for is not set."}),
     "Workflow_-_Note_close_held_jira": ok(200, {**ISSUE, "created": False}), "HTTP_-_Record_close_held_on_ledger": ok(204), "HTTP_-_Record_held": ok(204)}, "Succeeded", [
    ("the note", lambda run: same({key: run.body("Workflow_-_Note_close_held_jira")[key] for key in ("operation", "destination", "ticketId")}, {"operation": "note", "destination": "service-desk", "ticketId": "10042"})),
    ("ServiceNow is not called", lambda run: same((idle(run, "Workflow_-_Ticket_servicenow"), idle(run, "Workflow_-_Note_close_held_servicenow")), (True, True))),
    ("row", lambda run: same((run.body("HTTP_-_Record_held")[0]["Stage"], run.body("HTTP_-_Record_held")[0]["TicketSystem"]), ("held", "jira"))),
])

# An alert from a confidential product (data loss prevention, insider risk) names a person and what
# they did with the organisation's data. The first responder to take an incident keeps it, so such
# an alert can join an incident whose ticket is read by people who are not cleared for it. That
# ticket is told only that a confidential alert arrived and where it can be read.
DLP = {"id": f"{ARM}/alerts/D1P0", "name": "D1P0", "properties": {"systemAlertId": "D1P0", "alertDisplayName": "Payroll figures shared outside the organisation by alex", "productName": "Microsoft Data Loss Prevention", "severity": "High"}}
SHARED = ({"kind": "File", "properties": {"fileName": "payroll-2026.xlsx", "directory": "/sites/finance/Shared Documents", "friendlyName": "payroll-2026.xlsx"}},
          "file:/sites/finance/shared documents|payroll-2026.xlsx", "New file: payroll-2026.xlsx | /sites/finance/Shared Documents")
WHERE = f"- Those cleared to see them can read them on the incident: {DEFENDER}"


def joined(*alerts, entities=(SHARED,), products=("Microsoft Data Loss Prevention",), **properties):
    """The incident after these alerts and entities joined it, with the products its alerts come from."""
    return changed(alerts=INCIDENT["properties"]["alerts"] + list(alerts), relatedEntities=AGAIN + [entity for entity, _, _ in entities],
                   additionalData={"alertsCount": 2 + len(alerts), "alertProductNames": [PRODUCT, *products]}, **properties)


scenario("a confidential alert joins an incident whose ticket is not confidential: the ticket is told only that it arrived, and where to read it", "sync", joined(DLP),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="identity")), **TOLD}, "Succeeded", [
    ("detail is kept off the ticket", lambda run: same(run.gave("Compose_-_Withhold"), True)),
    ("the note counts, and names neither the alert, its product nor the entity", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), [
        "The incident changed.", "- Alerts: 2 to 3",
        "- Confidential alerts that arrived, not described on this ticket: 1",
        "- Entities that arrived, not named on this ticket because the incident holds a confidential alert: 1", WHERE])),
    ("nothing of the alert or the file is in the request", lambda run: same([word for word in ("Payroll", "payroll", "Data Loss", "alex") if word in json.dumps(run.body("Workflow_-_Ticket_servicenow"))], [])),
    ("the ledger keeps their keys, so neither is ever named later", lambda run: same(
        (told(run, "HTTP_-_Record_sync_on_ledger")[0][-1], told(run, "HTTP_-_Record_sync_on_ledger")[1][-1]), ("d1p0", SHARED[1]))),
    ("the row counts them", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "Alerts: 2 to 3; New alerts: 1, new entities: 1; kept off the ticket as confidential: alerts 1, entities 1")),
    ("the row says the incident is confidential, though its ticket is not", lambda run: same((run.gave("Compose_-_Confidential"), run.body("HTTP_-_Record_synced")[0]["Confidential"]), (True, True))),
])

scenario("the same alert on a ticket a confidential responder raised: named in full, as the people who read that ticket are cleared for it", "sync", joined(DLP),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="purview")), **TOLD}, "Succeeded", [
    ("nothing is kept off", lambda run: same(run.gave("Compose_-_Withhold"), False)),
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), ["The incident changed.", "- Alerts: 2 to 3",
        "- New alert: Payroll figures shared outside the organisation by alex (Microsoft Data Loss Prevention, High)", f"- {SHARED[2]}"])),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "Alerts: 2 to 3; New alerts: 1, new entities: 1")),
    ("the row says the incident is confidential: a confidential responder raised its ticket", lambda run: same((run.gave("Compose_-_Confidential"), run.body("HTTP_-_Record_synced")[0]["Confidential"]), (True, True))),
])

scenario("a ticket a confidential responder raised stays confidential when the incident holds none of its alerts now: every row of sync's says so", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="purview")), **TOLD}, "Succeeded", [
    ("nothing is kept off its own ticket", lambda run: same(run.gave("Compose_-_Withhold"), False)),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Confidential"]), ("noted", True))),
])

scenario("nothing to tell a ticket a confidential responder raised: the skipped row says the incident is confidential all the same", "sync", changed(),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="purview")), **NOTHING}, "Succeeded", [
    ("row", lambda run: same((run.body("HTTP_-_Record_nothing_to_tell")[0]["Stage"], run.body("HTTP_-_Record_nothing_to_tell")[0]["Confidential"]), ("skipped", True))),
])

scenario("a run for a confidential incident fails once it knows: the failed row says the incident is confidential", "sync", joined(DLP),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="purview")), "Workflow_-_Ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}}), **EXIT}, "Failed", [
    ("failed row", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Stage"], run.body("HTTP_-_Record_failure")[0]["Confidential"]), ("failed", True))),
], exit=True)

scenario("a confidential alert and an ordinary one arrive together: the ordinary one is named, the confidential one counted, and no entity is named", "sync", joined(DLP, LATE_ALERT),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="identity")), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), [
        "The incident changed.", "- Alerts: 2 to 4", "- New alert: Suspicious inbox forwarding rule (Microsoft Defender for Office 365, Medium)",
        "- Confidential alerts that arrived, not described on this ticket: 1",
        "- Entities that arrived, not named on this ticket because the incident holds a confidential alert: 1", WHERE])),
])

scenario("an incident that already holds a confidential alert: an entity that arrives later is counted, not named, since nothing says which alert it came with", "sync", joined(DLP),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedAlertCount": "3", "SyncedAlertIds": json.dumps(ALERT_KEYS + ["d1p0"])}, Responder="identity")), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), [
        "The incident changed.", "- Entities that arrived, not named on this ticket because the incident holds a confidential alert: 1", WHERE])),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "New alerts: 0, new entities: 1; kept off the ticket as confidential: alerts 0, entities 1")),
])

scenario("the incident's list of products names a confidential one, in other capitals, though no alert in the payload does: detail is still kept off", "sync",
    joined(products=("MICROSOFT INSIDER RISK MANAGEMENT",)), {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("a row that names no responder is read as not confidential", lambda run: same(run.gave("Compose_-_Withhold"), True)),
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), [
        "The incident changed.", "- Entities that arrived, not named on this ticket because the incident holds a confidential alert: 1", WHERE])),
])

scenario("an incident with no confidential alert names what arrives, whoever raised its ticket", "sync", joined(LATE_ALERT, products=("Microsoft Defender for Office 365",)),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="identity")), **TOLD}, "Succeeded", [
    ("nothing is kept off", lambda run: same(run.gave("Compose_-_Withhold"), False)),
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"), ["The incident changed.", "- Alerts: 2 to 3",
        "- New alert: Suspicious inbox forwarding rule (Microsoft Defender for Office 365, Medium)", f"- {SHARED[2]}"])),
])

scenario("an incident Microsoft Sentinel provides has no place in the Defender portal: the note sends its readers to the incident's link in the Azure portal", "sync",
    changed(alerts=INCIDENT["properties"]["alerts"] + [DLP], additionalData={"alertsCount": 3}, providerName="Azure Sentinel", providerIncidentId="42"), {"HTTP_-_Read_ledger_row": rows(row(**LEDGER, Responder="identity")), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n")[-1], f"- Those cleared to see them can read them on the incident: {INCIDENT['properties']['incidentUrl']}")),
])

scenario("an incident that holds a confidential alert is closed: the analyst's comment sums up the whole incident, so it is kept off an ordinary ticket", "sync",
    joined(DLP, status="Closed", classification="TruePositive", classificationReason="SuspiciousActivity", classificationComment="alex sent the payroll figures to a personal mailbox"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedAlertCount": "3"}, Responder="identity")), **TOLD_CLOSED}, "Succeeded", [
    ("resolution", lambda run: same(run.gave("Compose_-_Request")["resolution"],
        "The incident was closed. Classification: TruePositive. Reason: SuspiciousActivity. Comment: kept off this ticket, because the incident holds a confidential alert. "
        f"Those cleared to see it can read it on the incident: {DEFENDER}")),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]),
        ("closed", "The closing comment was kept off the ticket, because the incident holds a confidential alert. Status: New to Closed"))),
])

scenario("the same close on a ticket a confidential responder raised keeps the analyst's comment", "sync",
    joined(DLP, status="Closed", classification="TruePositive", classificationReason="SuspiciousActivity", classificationComment="alex sent the payroll figures to a personal mailbox"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "SyncedAlertCount": "3"}, Responder="purview")), **TOLD_CLOSED}, "Succeeded", [
    ("resolution", lambda run: same(run.gave("Compose_-_Request")["resolution"],
        "The incident was closed. Classification: TruePositive. Reason: SuspiciousActivity. Comment: alex sent the payroll figures to a personal mailbox.")),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "Status: New to Closed")),
])

# An incident someone deleted in Microsoft Sentinel fires nothing, and Sentinel will run nothing on
# it. The sweep finds it and tells sync, which tells the ticket once and leaves the rest to a person.
GONE = {"correlationId": CID, "incidentArmId": ARM, "workspaceId": WORKSPACE, "decision": "deleted",
        "incident": {"id": ARM, "name": CID, "properties": {"title": INCIDENT["properties"]["title"], "severity": "High", "status": "Deleted", "incidentNumber": 42, "providerIncidentId": "7001"}}}
TOLD_GONE = {"Workflow_-_Ticket_servicenow": ok(200, {**TICKET, "created": False}), "HTTP_-_Record_deleted_on_ledger": ok(204), "HTTP_-_Record_deleted": ok(204)}

scenario("the sweep says the incident was deleted: the ticket is told once, nothing is asked to be carried on, and a deleted row ends it", "sync", GONE,
    {"HTTP_-_Read_ledger_row": rows(row(**ACTIVE)), **TOLD_GONE}, "Succeeded", [
    ("request", lambda run: same(run.body("Workflow_-_Ticket_servicenow"), {"operation": "note", "correlationId": CID, "destination": "", "ticketId": SID, "carryOnIfClosed": False, "resolution": run.body("Workflow_-_Ticket_servicenow")["resolution"],
        "note": "The incident was deleted in Microsoft Sentinel, so this ticket will be told nothing more about it. It is left as it is, for someone here to finish and close."})),
    ("the ledger records when, gives the lease back, and changes nothing else", lambda run: same(
        (sorted(run.body("HTTP_-_Record_deleted_on_ledger")), run.body("HTTP_-_Record_deleted_on_ledger")["DeletedAt"], run.body("HTTP_-_Record_deleted_on_ledger")["SyncLeaseUntil"]),
        (["DeletedAt", "LastTouched", "SyncLeaseUntil"], "2026-01-10T00:00:05.0000000Z", ""))),
    ("row", lambda run: same({key: run.body("HTTP_-_Record_deleted")[0][key] for key in ("Stage", "Decision", "Status", "TicketNumber", "IncidentNumber", "Detail")},
        {"Stage": "deleted", "Decision": "deleted", "Status": "Deleted", "TicketNumber": "SIR0010042", "IncidentNumber": 42, "Detail": "The incident was deleted in Microsoft Sentinel, and its ticket was told"})),
    ("the ticket is neither closed nor reopened, and the ledger's record of what it was told is left alone", lambda run: same((idle(run, "HTTP_-_Record_sync_on_ledger"), idle(run, "HTTP_-_Record_synced")), (True, True))),
])

scenario("a deleted incident whose ticket a confidential responder raised: the deleted row says the incident was confidential", "sync", GONE,
    {"HTTP_-_Read_ledger_row": rows(row(**ACTIVE, Responder="purview")), **TOLD_GONE}, "Succeeded", [
    ("row", lambda run: same((run.body("HTTP_-_Record_deleted")[0]["Stage"], run.body("HTTP_-_Record_deleted")[0]["Confidential"]), ("deleted", True))),
])

scenario("a deleted incident whose ticket is closed already is told all the same, and stays closed", "sync", GONE,
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "State": "closed", "SyncedStatus": "Closed"})), **TOLD_GONE, "Workflow_-_Ticket_servicenow": ok(200, {**TICKET, "state": "closed", "created": False})}, "Succeeded", [
    ("told as a note, with nothing carried on", lambda run: same((run.body("Workflow_-_Ticket_servicenow")["operation"], run.body("Workflow_-_Ticket_servicenow")["carryOnIfClosed"]), ("note", False))),
    ("row", lambda run: same(run.body("HTTP_-_Record_deleted")[0]["Stage"], "deleted")),
])

scenario("the ledger says the ticket has heard of the deletion already: it is not told twice, and the deleted row is written again", "sync", GONE,
    {"HTTP_-_Read_ledger_row": rows(row(**ACTIVE, DeletedAt="2026-01-09T23:40:00.0000000Z")), "HTTP_-_Release_lease_deleted_told": ok(204), "HTTP_-_Record_deleted_again": ok(204)}, "Succeeded", [
    ("the ticket system is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("the lease is given back", lambda run: same(run.body("HTTP_-_Release_lease_deleted_told")["SyncLeaseUntil"], "")),
    ("row", lambda run: same((run.body("HTTP_-_Record_deleted_again")[0]["Stage"], run.body("HTTP_-_Record_deleted_again")[0]["Detail"]),
        ("deleted", "The incident was deleted in Microsoft Sentinel, and its ticket had already been told"))),
])

scenario("the ticket cannot be told the incident was deleted (502): the run fails, and the ledger does not say it was told, so the sweep's next try tells it", "sync", GONE,
    {"HTTP_-_Read_ledger_row": rows(row(**ACTIVE)), "Workflow_-_Ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}}), **EXIT}, "Failed", [
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_deleted_on_ledger")),
    ("no deleted row", lambda run: idle(run, "HTTP_-_Record_deleted")),
    ("failed row", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Stage"], run.body("HTTP_-_Record_failure")[0]["Decision"]), ("failed", "deleted"))),
], exit=True)

# Sweep -------------------------------------------------------------------------------------------


DELETED_REASON = "The incident was deleted in Microsoft Sentinel, and its ticket has not been told"


def found(number, reason, **more):
    return json.dumps({"correlationId": f"{number:08d}-0000-0000-0000-000000000000", "incidentNumber": number, "providerIncidentId": str(7000 + number), "severity": "High", "status": "New", "reason": reason, **more})


def gone(number):
    """An incident someone deleted, as the query returns it for its ticket to be told."""
    return found(number, DELETED_REASON, status="Deleted", title="Unfamiliar sign-in properties")


scenario("two incidents found (each value sent as text): both are driven and recorded", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"name": "PrimaryResult", "rows": [[found(7, "The incident has no ticket")], [found(8, "The incident's status is Closed and its ticket was last told Active")]]}]}),
     "HTTP_-_Run_dispatcher": ok(204), "HTTP_-_Record_redriven": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([(r["Stage"], r["CorrelationId"], r["IncidentNumber"], r["ProviderIncidentId"], r["Detail"]) for r in run.body("HTTP_-_Record_redriven")],
        [("redriven", "00000007-0000-0000-0000-000000000000", 7, "7007", "The incident has no ticket"),
         ("redriven", "00000008-0000-0000-0000-000000000000", 8, "7008", "The incident's status is Closed and its ticket was last told Active")])),
    ("the playbook run is asked of the incident", lambda run: same(run.sent("HTTP_-_Run_dispatcher")["uri"].split("/providers/Microsoft.SecurityInsights/")[1].split("?")[0], "incidents/00000008-0000-0000-0000-000000000000/runPlaybook")),
    ("the playbook is the dispatcher", lambda run: same(playbook(run), DISPATCHER_PLAYBOOK)),
    ("each row carries the time the sweep took the incidents up, not the time it was written", lambda run: same([r["TimeGenerated"] for r in run.body("HTTP_-_Record_redriven")], [run.gave("Compose_-_Taken_up_at")] * 2)),
    ("no row of the sweep's says an incident is confidential: it reads no ledger and no alerts, so it cannot tell", lambda run: same([r["Confidential"] for r in run.body("HTTP_-_Record_redriven")], [False, False])),
    ("every try is kept, with how it ended", lambda run: same(sorted((d["value"]["incident"]["incidentNumber"], d["value"]["status"], d["value"]["code"]) for d in run.each("Append_to_array_variable_-_Drive")), [(7, "Succeeded", "204"), (8, "Succeeded", "204")])),
    ("none was left undriven", lambda run: same((run.gave("Filter_-_Not_driven"), run.status("HTTP_-_Record_not_driven")), ([], "not reached"))),
    ("no fault", lambda run: same((run.gave("Compose_-_Run_result"), run.status("HTTP_-_Record_failure")), ("ok", "not reached"))),
])

scenario("the query the sweep sends carries the deployment's limits, and reads the whole of the incident table", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": []}]})}, "Succeeded", [
    ("the four limits", lambda run: same([line in run.body("HTTP_-_Find_incidents")["query"] for line in ("let Lookback = 7d;", "let Grace = 20m;", "let Batch = 20;", "let RetryCap = 240m;")], [True] * 4)),
    ("a run that failed is a reason", lambda run: holds(run.body("HTTP_-_Find_incidents")["query"], "A run for the incident failed after its ticket was last told")),
    ("so is a deleted incident whose ticket has not been told", lambda run: holds(run.body("HTTP_-_Find_incidents")["query"], DELETED_REASON)),
    ("the workspace", lambda run: starts(run.sent("HTTP_-_Find_incidents")["uri"], "https://api.loganalytics.io/v1/workspaces/")),
    ("as the sweep's own identity", lambda run: same(run.sent("HTTP_-_Find_incidents")["authentication"], {"type": "ManagedServiceIdentity", "audience": "https://api.loganalytics.io"})),
])

scenario("a value sent as an object is read the same way", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[json.loads(found(9, "The incident has no ticket"))]]}]}), "HTTP_-_Run_dispatcher": ok(204), "HTTP_-_Record_redriven": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([r["IncidentNumber"] for r in run.body("HTTP_-_Record_redriven")], [9])),
])

scenario("nothing found: nothing is driven and no row is written", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"name": "PrimaryResult", "rows": []}]})}, "Succeeded", [
    ("no rows", lambda run: idle(run, "HTTP_-_Record_redriven")),
])

scenario("the query is refused (403): a failed row and a failed run, and nothing is driven", "sweep", None,
    {"HTTP_-_Find_incidents": refused(403, {"error": {"code": "InsufficientAccessError"}}), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("row", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Stage"], "failed")),
    ("what failed", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "HTTP_-_Find_incidents failed (403): ")),
])

scenario("an answer with an error beside its table: the run fails, and nothing is driven on part of an answer", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[found(7, "The incident has no ticket")]]}], "error": {"code": "PartialError", "message": "Query result was truncated"}}), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("nothing driven", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("no redriven row", lambda run: idle(run, "HTTP_-_Record_redriven")),
    ("the failed row says so", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "The query answered without a whole table: ")),
    ("and carries what the service said", lambda run: holds(run.body("HTTP_-_Record_failure")[0]["Detail"], "PartialError")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Sweep_failed")["runError"]["code"], "SweepFailed")),
])

scenario("an answer with no table: the run fails, rather than read as nothing to do", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {}), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("nothing driven", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("the failed row", lambda run: same(run.body("HTTP_-_Record_failure")[0]["Detail"], "The query answered without a whole table: no table came back")),
])

NOT_FOUND = {"error": {"code": "NotFound", "message": "Incident was not found"}}

scenario("one incident cannot be driven: the others still are, it gets a failed row of its own, and the run fails", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[found(7, "The incident has no ticket")], [found(8, "The incident's status is Closed and its ticket was last told New (try 3)")]]}]}),
     "HTTP_-_Run_dispatcher": [refused(404, NOT_FOUND), ok(204)], "HTTP_-_Record_redriven": ok(204), "HTTP_-_Record_not_driven": ok(204), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("both were tried", lambda run: same(sorted((d["value"]["incident"]["incidentNumber"], d["value"]["status"], d["value"]["code"]) for d in run.each("Append_to_array_variable_-_Drive")), [(7, "Failed", "404"), (8, "Succeeded", "204")])),
    ("both have their redriven row, which is what paces the next try", lambda run: same([(r["Stage"], r["IncidentNumber"], r["Detail"]) for r in run.body("HTTP_-_Record_redriven")],
        [("redriven", 7, "The incident has no ticket"), ("redriven", 8, "The incident's status is Closed and its ticket was last told New (try 3)")])),
    ("the one that could not be driven has a failed row under its own correlation id", lambda run: same([(r["Stage"], r["CorrelationId"], r["IncidentNumber"], r["ProviderIncidentId"], r["Severity"], r["Status"], r["Workflow"]) for r in run.body("HTTP_-_Record_not_driven")],
        [("failed", "00000007-0000-0000-0000-000000000000", 7, "7007", "High", "New", f"{PREFIX}sweep")])),
    ("saying what Sentinel answered", lambda run: starts(run.body("HTTP_-_Record_not_driven")[0]["Detail"], "The sweep could not run the dispatcher on the incident (404): ")),
    ("in Sentinel's own words", lambda run: holds(run.body("HTTP_-_Record_not_driven")[0]["Detail"], "Incident was not found")),
    ("the run's own failed row counts them and names the first", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"],
        "1 of 2 incidents could not be taken up. The first was incident 7, where the sweep could not run the dispatcher on the incident (404): ")),
    ("that row is about no one incident", lambda run: same(run.body("HTTP_-_Record_failure")[0]["CorrelationId"], "")),
    ("the run's error says the same", lambda run: starts(run.sent("Terminate_-_Sweep_failed")["runError"]["message"], "1 of 2 incidents could not be taken up.")),
])

scenario("no incident can be driven: each has its rows, and the run fails", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[found(7, "x")], [found(8, "y")]]}]}),
     "HTTP_-_Run_dispatcher": refused(403, {"error": {"code": "AuthorizationFailed"}}), "HTTP_-_Record_redriven": ok(204), "HTTP_-_Record_not_driven": ok(204), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("two redriven rows", lambda run: same(len(run.body("HTTP_-_Record_redriven")), 2)),
    ("two failed rows", lambda run: same(sorted(r["IncidentNumber"] for r in run.body("HTTP_-_Record_not_driven")), [7, 8])),
    ("the count", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "2 of 2 incidents could not be taken up.")),
])

scenario("the redriven rows cannot be written: the run fails and names the write", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[found(7, "x")]]}]}), "HTTP_-_Run_dispatcher": ok(204),
     "HTTP_-_Record_redriven": refused(503, {"error": {"code": "ServiceUnavailable"}}), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("the incident was still driven", lambda run: same(run.status("HTTP_-_Run_dispatcher"), "Succeeded")),
    ("what failed", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "Condition_-_Anything_driven failed")),
])

# An incident someone deleted. Sentinel runs nothing on an incident it no longer has, so the sweep
# cannot drive one through the dispatcher: the query returns it only for its ticket to be told, and
# the sweep hands it straight to sync.
GONE_ID = "00000009-0000-0000-0000-000000000000"
# The workspace the sweep was deployed for, which is the one whose record it reads: the id Sentinel
# sends with an incident, and so the ledger's partition for it.
SWEPT_WORKSPACE = "00000000-0000-0000-0000-000000000000"
GONE_ARM = f"{ARM.rsplit('/providers/Microsoft.SecurityInsights/', 1)[0]}/providers/Microsoft.SecurityInsights/Incidents/{GONE_ID}"

scenario("an incident someone deleted is handed to sync, described as Sentinel would send it, and is not driven through the dispatcher", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[gone(9)]]}]}), "Workflow_-_Tell_sync_incident_deleted": ok(202), "HTTP_-_Record_redriven": ok(204)}, "Succeeded", [
    ("sync is sent the decision and the incident", lambda run: same(run.body("Workflow_-_Tell_sync_incident_deleted"), {
        "correlationId": GONE_ID, "incidentArmId": GONE_ARM, "workspaceId": SWEPT_WORKSPACE, "decision": "deleted",
        "incident": {"id": GONE_ARM, "name": GONE_ID, "properties": {"title": "Unfamiliar sign-in properties", "severity": "High", "status": "Deleted", "incidentNumber": 9, "providerIncidentId": "7009"}}})),
    ("Sentinel is not asked to run anything on an incident it no longer has", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("the try is kept", lambda run: same([(d["value"]["incident"]["incidentNumber"], d["value"]["what"], d["value"]["status"], d["value"]["code"]) for d in run.each("Append_to_array_variable_-_Handed_to_sync")],
        [(9, "hand the deleted incident to sync", "Succeeded", "202")])),
    ("its redriven row, which is what paces the next try if sync cannot tell the ticket", lambda run: same(
        [(r["Stage"], r["CorrelationId"], r["IncidentNumber"], r["IncidentTitle"], r["Status"], r["Detail"]) for r in run.body("HTTP_-_Record_redriven")],
        [("redriven", GONE_ID, 9, "Unfamiliar sign-in properties", "Deleted", DELETED_REASON)])),
    ("no fault", lambda run: same((run.gave("Compose_-_Run_result"), run.status("HTTP_-_Record_failure")), ("ok", "not reached"))),
])

scenario("a deleted incident and one that is out of step in one sweep: each goes its own way", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[gone(9)], [found(8, "The incident has no ticket")]]}]}),
     "Workflow_-_Tell_sync_incident_deleted": ok(202), "HTTP_-_Run_dispatcher": ok(204), "HTTP_-_Record_redriven": ok(204)}, "Succeeded", [
    ("sync is called once, for the deleted one", lambda run: same([call["body"]["correlationId"] for call in run.each("Workflow_-_Tell_sync_incident_deleted")], [GONE_ID])),
    ("the dispatcher is run once, on the other", lambda run: same([call["uri"].split("/incidents/")[1].split("/")[0] for call in run.each("HTTP_-_Run_dispatcher")], ["00000008-0000-0000-0000-000000000000"])),
    ("two redriven rows", lambda run: same([(r["IncidentNumber"], r["Status"]) for r in run.body("HTTP_-_Record_redriven")], [(9, "Deleted"), (8, "New")])),
])

scenario("sync cannot be called for a deleted incident (502): the others are still taken up, it gets a failed row of its own, and the run fails", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[gone(9)], [found(8, "The incident has no ticket")]]}]}),
     "Workflow_-_Tell_sync_incident_deleted": refused(502, {"error": {"code": "BadGateway", "message": "The workflow could not be reached"}}), "HTTP_-_Run_dispatcher": ok(204),
     "HTTP_-_Record_redriven": ok(204), "HTTP_-_Record_not_driven": ok(204), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("the other incident was still driven", lambda run: same(len(run.each("HTTP_-_Run_dispatcher")), 1)),
    ("both have their redriven row", lambda run: same(len(run.body("HTTP_-_Record_redriven")), 2)),
    ("the deleted one has a failed row under its own correlation id", lambda run: same(
        [(r["Stage"], r["CorrelationId"], r["Status"]) for r in run.body("HTTP_-_Record_not_driven")], [("failed", GONE_ID, "Deleted")])),
    ("saying what the sweep could not do", lambda run: starts(run.body("HTTP_-_Record_not_driven")[0]["Detail"], "The sweep could not hand the deleted incident to sync (502): ")),
    ("the run's own failed row", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"],
        "1 of 2 incidents could not be taken up. The first was incident 9, where the sweep could not hand the deleted incident to sync (502): ")),
])

scenario("a deleted incident the workspace's last record gives no title for is still handed to sync", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[json.dumps({key: value for key, value in json.loads(gone(9)).items() if key != "title"})]]}]}),
     "Workflow_-_Tell_sync_incident_deleted": ok(202), "HTTP_-_Record_redriven": ok(204)}, "Succeeded", [
    ("an empty title, not a missing one", lambda run: same(run.body("Workflow_-_Tell_sync_incident_deleted")["incident"]["properties"]["title"], "")),
    ("row", lambda run: same(run.body("HTTP_-_Record_redriven")[0]["IncidentTitle"], "")),
])

# Watch -------------------------------------------------------------------------------------------
#
# Watch runs a new ticket's incident through the dispatcher again a set number of minutes after the
# ticket opened, so sync can name what arrived since. It decides nothing, writes no row and never
# reads the ledger: its query's answer is all it acts on, and a failed run is its only record.


def opened(number, minutes):
    return json.dumps({"correlationId": f"{number:08d}-0000-0000-0000-000000000000", "minutesSinceOpened": minutes})


scenario("two incidents whose tickets opened a while ago (one value sent as text, one as an object): each run through the dispatcher, and nothing written", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"name": "PrimaryResult", "rows": [[opened(7, 5)], [json.loads(opened(8, 35))]]}]}), "HTTP_-_Run_dispatcher": ok(204)}, "Succeeded", [
    ("each incident's playbook run is asked for", lambda run: same(run.sent("HTTP_-_Run_dispatcher")["uri"].split("/providers/Microsoft.SecurityInsights/")[1].split("?")[0],
        "incidents/00000008-0000-0000-0000-000000000000/runPlaybook")),
    ("the playbook is the dispatcher, in this tenant", lambda run: same((playbook(run), bool(run.body("HTTP_-_Run_dispatcher")["tenantId"])),
        (DISPATCHER_PLAYBOOK, True))),
    ("as watch's own identity, to Azure Resource Manager", lambda run: same(run.sent("HTTP_-_Run_dispatcher")["authentication"], {"type": "ManagedServiceIdentity", "audience": "https://management.azure.com/"})),
    ("its only calls: the query and the playbook runs", lambda run: same(called(run), ["HTTP_-_Find_incidents", "HTTP_-_Run_dispatcher"])),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("the query is sent to the workspace, as watch's own identity", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": []}]})}, "Succeeded", [
    ("the query", lambda run: starts(run.body("HTTP_-_Find_incidents")["query"], "// Incidents whose ticket opened a set number of minutes ago")),
    ("the deployment's offsets", lambda run: same("let Offsets = dynamic([5, 15, 35, 75]);" in run.body("HTTP_-_Find_incidents")["query"], True)),
    ("the workspace", lambda run: starts(run.sent("HTTP_-_Find_incidents")["uri"], "https://api.loganalytics.io/v1/workspaces/")),
    ("the audience", lambda run: same(run.sent("HTTP_-_Find_incidents")["authentication"]["audience"], "https://api.loganalytics.io")),
])

scenario("nothing found: nothing is run through, and the run succeeds", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"name": "PrimaryResult", "rows": []}]})}, "Succeeded", [
    ("nothing run through", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("its only call", lambda run: same(called(run), ["HTTP_-_Find_incidents"])),
])

scenario("the query fails (403): the run fails, and nothing is run through", "watch", None,
    {"HTTP_-_Find_incidents": refused(403, {"error": {"code": "InsufficientAccessError"}})}, "Failed", [
    ("nothing run through", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Find_incidents failed (403): ")),
    ("no row and no comment: watch has no one incident", lambda run: idle(run, "HTTP_-_Record_failure")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Run_failed")["runError"]["code"], "WatchFailed")),
], exit=True)

scenario("an answer with an error beside its table: the run fails, and nothing is run through on part of an answer", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[opened(7, 5)]]}], "error": {"code": "PartialError", "message": "Query result was truncated"}})}, "Failed", [
    ("nothing run through", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "The query answered without a whole table: ")),
], exit=True)

scenario("an answer with no table: the run fails, rather than read as nothing to do", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {})}, "Failed", [
    ("nothing run through", lambda run: idle(run, "HTTP_-_Run_dispatcher")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The query answered without a whole table: no table came back")),
], exit=True)

scenario("one incident cannot be run through: the others still are, and the failed run names it and what Sentinel said", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[opened(7, 5)], [opened(8, 15)]]}]}),
     "HTTP_-_Run_dispatcher": [refused(404, {"error": {"code": "NotFound", "message": "Incident was not found"}}), ok(204)]}, "Failed", [
    ("both tried", lambda run: same(run.sent("HTTP_-_Run_dispatcher")["uri"].split("/incidents/")[1].split("/")[0], "00000008-0000-0000-0000-000000000000")),
    ("each answer is kept with its incident", lambda run: same([(kept["value"]["correlationId"][:8], kept["value"]["status"], kept["value"]["code"]) for kept in run.each("Append_to_array_variable_-_Run")],
        [("00000007", "Failed", "404"), ("00000008", "Succeeded", "204")])),
    ("how many, and the first by its correlation id", lambda run: starts(run.gave("Compose_-_Failure_detail"),
        "1 of 2 incidents could not be run through the dispatcher. The first was the incident 00000007-0000-0000-0000-000000000000 (404): ")),
    ("in Sentinel's own words", lambda run: holds(run.gave("Compose_-_Failure_detail"), "Incident was not found")),
    ("the run's error says the same", lambda run: starts(run.sent("Terminate_-_Run_failed")["runError"]["message"], "1 of 2 incidents could not be run through the dispatcher.")),
    ("still no row: watch has no table to write to", lambda run: idle(run, "HTTP_-_Record_failure")),
], exit=True)

scenario("no incident can be run through: each is tried, and the run counts them", "watch", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[opened(7, 5)], [opened(8, 15)]]}]}), "HTTP_-_Run_dispatcher": refused(403, {"error": {"code": "AuthorizationFailed"}})}, "Failed", [
    ("the count, and the first", lambda run: starts(run.gave("Compose_-_Failure_detail"),
        "2 of 2 incidents could not be run through the dispatcher. The first was the incident 00000007-0000-0000-0000-000000000000 (403): ")),
], exit=True)

# Intake ------------------------------------------------------------------------------------------

ALERT_GUID = "b9569717-bc32-442f-add5-83a997729330"
ALERT_ID = f"/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.AlertsManagement/alerts/{ALERT_GUID}"
ALERT_CID = f"alert-{ALERT_GUID}"
WORKSPACE_ARM = "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/rg-ldo-uks-dev-001/providers/microsoft.operationalinsights/workspaces/log-ldo-uks-dev-001"
FILTERED = "https://portal.azure.com#@example.com/blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/source/Alerts.EmailLinks/q/filtered"
# "A Logic App run failed" splits its rows by the Logic App's name, the Workflow column, so each of its
# alerts carries that one dimension in its condition, as a log search alert of the current kind (Log
# Alerts V2) gives it in the common alert schema.
FAILED_LOGIC_APP = f"{PREFIX}sync"
ALERT = {
    "schemaId": "azureMonitorCommonAlertSchema",
    "data": {
        "essentials": {
            "alertId": ALERT_ID,
            "alertRule": "A Logic App run failed",
            "severity": "Sev1",
            "signalType": "Log",
            "monitorCondition": "Fired",
            "monitoringService": "Log Alerts V2",
            "alertTargetIDs": [WORKSPACE_ARM],
            "configurationItems": ["log-ldo-uks-dev-001"],
            "originAlertId": "made-up",
            "firedDateTime": "2026-01-09T23:50:00.0000000Z",
            "description": "A run of a SOAR Logic App failed.",
            "essentialsVersion": "1.0",
            "alertContextVersion": "1.0",
        },
        "alertContext": {
            "conditionType": "LogQueryCriteria",
            "condition": {
                "windowSize": "PT15M",
                "allOf": [{
                    "searchQuery": "AzureDiagnostics | where status_s == 'Failed'",
                    "operator": "GreaterThan",
                    "threshold": "0",
                    "timeAggregation": "Count",
                    "dimensions": [{"name": "Workflow", "value": FAILED_LOGIC_APP}],
                    "metricValue": 1.0,
                    "linkToSearchResultsUI": "https://portal.azure.com#@example.com/blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/source/Alerts.EmailLinks/q/all",
                    "linkToFilteredSearchResultsUI": FILTERED,
                }],
            },
        },
        "customProperties": None,
    },
}
REQUEST = {
    "operation": "open",
    "correlationId": "change-4471",
    "ticket": {"title": "Disk full on db01", "severity": "Medium", "summary": "The data disk is 98% full.", "facts": [{"name": "Host", "value": "db01"}]},
}
FOUND = {**TICKET, "created": False}
CLOSED = {**TICKET, "state": "closed", "created": False}
OPENED = {"Workflow_-_Open_alert_ticket_servicenow": ok(200, TICKET)}
# How intake asks again for an alert's ticket: twice more, ten minutes apart, and never at once.
ALERT_TRIES = {"type": "fixed", "count": 2, "interval": "PT10M"}
# The facts every alert's ticket carries, in order. The alert's dimensions go in after the first.
ALERT_FACTS = ["Alert rule", "Severity", "Monitoring service", "Signal type", "Fired (UTC)", "Affected resources", "Alert id", "Correlation id"]
# The scenarios' NOW as Logic Apps writes utcNow(), to seven places of a second.
NOW_WRITTEN = "2026-01-10T00:00:05.0000000Z"
# What the note on a resolved alert's ticket says after the time.
LEFT_OPEN = " This ticket is left open for a person to close: an alert resolves when its condition stops, which does not mean its cause has been dealt with."


def alert(condition="Fired", destination=None, context=None, **essentials):
    """An Azure Monitor alert as an action group sends it, in the common alert schema."""
    changed = copy.deepcopy(ALERT)
    changed["data"]["essentials"].update(monitorCondition=condition, **essentials)
    if destination is not None:
        changed["data"]["customProperties"] = {"destination": destination}
    if context is not None:
        changed["data"]["alertContext"] = context
    return changed


def split(workflow, guid):
    """An alert of "A Logic App run failed" for one Logic App: an alert instance of its own, with its
    own id, and the Logic App's name as its one dimension."""
    changed = alert(alertId=ALERT_ID.replace(ALERT_GUID, guid))
    changed["data"]["alertContext"]["condition"]["allOf"][0]["dimensions"] = [{"name": "Workflow", "value": workflow}]
    return changed


def without_dimensions(how):
    """The alert with no dimensions in its condition: the key left out, null as a simple log alert
    gives it, or an empty list."""
    changed = alert()
    condition = changed["data"]["alertContext"]["condition"]["allOf"][0]
    if how == "left out":
        del condition["dimensions"]
    else:
        condition["dimensions"] = None if how == "null" else []
    return changed


def operations(workflow):
    """The operation of every call a rendered definition makes to another Logic App, by step name: the
    one written in the call, or the caller's, for a call that passes on the body it was sent."""
    found = {}

    def walk(actions):
        for name, action in actions.items():
            # On Standard a call to another Logic App keeps its name and is an HTTPS request.
            if action["type"] == "Workflow" or (STANDARD and name.startswith("Workflow_-_")):
                body = action["inputs"].get("body")
                found[name] = body.get("operation") if isinstance(body, dict) else "the caller's"
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads((DEFINITIONS / f"{PREFIX}{workflow}.json").read_text(encoding="utf-8"))["actions"])
    return found


def rendered(workflow, name):
    """One step of a rendered definition, for what a run does not show, such as how long a wait is."""
    found = {}

    def walk(actions):
        for key, action in actions.items():
            found[key] = action
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads((DEFINITIONS / f"{PREFIX}{workflow}.json").read_text(encoding="utf-8"))["actions"])
    return found[name]


def waits_for(workflow, *names, statuses=False):
    """The steps each named step runs after, in the rendered definition, and with statuses, how each
    of them has to have ended. A run in which every step succeeds cannot show which came first, and
    a step in the wrong place only shows when one fails."""
    found = {}

    def walk(actions):
        for name, action in actions.items():
            found[name] = action.get("runAfter", {}) if statuses else sorted(action.get("runAfter", {}))
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads((DEFINITIONS / f"{PREFIX}{workflow}.json").read_text(encoding="utf-8"))["actions"])
    return [found[name] for name in names]


def reaches_outside(workflow):
    """The steps of a rendered definition that could reach something other than another Logic App.

    On Consumption a call to another Logic App is a Workflow action, so every HTTPS request and
    every connector step is listed. On Standard such a call is two HTTPS requests, and those two
    are not listed when they are exactly that: one to Azure Resource Manager for a trigger's
    address, and one to the address it gave. With a Microsoft Entra ID token it is one request, and
    is not listed when it goes to the trigger of a rendered app's own workflow.
    """
    found = []

    def walk(actions):
        for name, action in actions.items():
            if action["type"] in ("Http", "ApiConnection", "ApiConnectionWebhook"):
                uri = str(action["inputs"].get("uri", "")) if isinstance(action.get("inputs"), dict) else ""
                asks = name.startswith(ADDRESS_STEP) and re.fullmatch(r"https://management\.azure\.com/.+/providers/Microsoft\.Web/sites/.+/listCallbackUrl", uri)
                calls = name.startswith("Workflow_-_") and uri == f"@{{body('{ADDRESS_STEP}{name.removeprefix('Workflow_-_')}')?['value']}}"
                if ENTRA:
                    posts = INVOKE_URI.fullmatch(uri) if name.startswith("Workflow_-_") else None
                    asks = False
                    calls = bool(posts) and posts["app"] == posts["workflow"] and (DEFINITIONS / f"{posts['app']}.json").is_file()
                if not (STANDARD and action["type"] == "Http" and (asks or calls)):
                    found.append(name)
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads((DEFINITIONS / f"{PREFIX}{workflow}.json").read_text(encoding="utf-8"))["actions"])
    return sorted(found)


scenario("a fired alert: answered at once, then a ticket is opened for it, with alert- and the alert's own id as its correlation id", "intake", alert(), OPENED, "Succeeded", [
    ("answered at once", lambda run: same((run.sent("Response_-_Accepted")["statusCode"], run.body("Response_-_Accepted")["correlationId"]), (202, ALERT_CID))),
    ("the correlation id fits ServiceNow's field", lambda run: True if len(run.gave("Compose_-_Correlation_id")) <= 100 else "it is longer than 100 characters"),
    ("the ticket Logic App new tickets go to", lambda run: same(callee(run, "Workflow_-_Open_alert_ticket_servicenow"), "logic-ldo-uks-dev-ticket-servicenow")),
    ("request", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")[key] for key in ("operation", "correlationId", "destination")},
        {"operation": "open", "correlationId": ALERT_CID, "destination": ""})),
    ("ticket", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"][key] for key in ("title", "severity", "summary", "sourceUrl")},
        {"title": f"Azure Monitor alert: A Logic App run failed (Workflow: {FAILED_LOGIC_APP})", "severity": "High", "summary": "A run of a SOAR Logic App failed.", "sourceUrl": FILTERED})),
    ("facts", lambda run: same({fact["name"]: fact["value"] for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"]},
        {"Alert rule": "A Logic App run failed", "Workflow": FAILED_LOGIC_APP, "Severity": "Sev1", "Monitoring service": "Log Alerts V2", "Signal type": "Log", "Fired (UTC)": "2026-01-09T23:50:00.0000000Z",
         "Affected resources": "log-ldo-uks-dev-001", "Alert id": ALERT_ID, "Correlation id": ALERT_CID})),
    ("the Logic App the alert is for comes straight after the alert rule", lambda run: same([fact["name"] for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"]],
        ALERT_FACTS[:1] + ["Workflow"] + ALERT_FACTS[1:])),
    ("sections", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["sections"], [{"heading": "Affected resource ids", "lines": [WORKSPACE_ARM]}])),
    ("a failed open is asked again only after a wait that makes it safe", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_servicenow").get("retryPolicy"), ALERT_TRIES)),
    ("the alert has not resolved, so there is no note", lambda run: idle(run, "Workflow_-_Note_alert_resolved_servicenow")),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

# "A Logic App run failed" splits its rows by the Logic App's name, so Azure Monitor keeps an alert for
# each Logic App, with an id and a fired and resolved state of its own. Each is a ticket of its own,
# named for its Logic App, and a failure in one Logic App is never hidden under another's open alert.
SPLIT = {"b9569717-bc32-442f-add5-83a997729330": f"{PREFIX}sync", "0d1e2f3a-4b5c-4d6e-8f70-8192a3b4c5d6": f"{PREFIX}responder-identity"}
for split_guid, split_workflow in SPLIT.items():
    scenario(f"one rule's alerts for two Logic Apps are two tickets: the alert for {split_workflow} has a correlation id of its own, and its ticket names that Logic App", "intake",
        split(split_workflow, split_guid), OPENED, "Succeeded", [
        ("its own correlation id, from its own alert id", lambda run, guid=split_guid: same((run.gave("Compose_-_Correlation_id"), run.body("Workflow_-_Open_alert_ticket_servicenow")["correlationId"]), (f"alert-{guid}", f"alert-{guid}"))),
        ("not the other Logic App's", lambda run, guid=split_guid: True if all(f"alert-{other}" != run.gave("Compose_-_Correlation_id") for other in SPLIT if other != guid) else "it is the other alert's"),
        ("the title names its Logic App", lambda run, workflow=split_workflow: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["title"], f"Azure Monitor alert: A Logic App run failed (Workflow: {workflow})")),
        ("a fact names it", lambda run, workflow=split_workflow: same([fact for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"] if fact["name"] == "Workflow"], [{"name": "Workflow", "value": workflow}])),
    ])

# An alert whose rule splits by nothing carries no dimensions: the key left out, null as a simple log
# alert gives it, or an empty list. Its ticket is as it would be without them.
for how in ("left out", "null", "an empty list"):
    scenario(f"an alert with no dimensions ({how}): its ticket is titled by the alert rule alone, with the facts every alert's ticket has", "intake", without_dimensions(how), OPENED, "Succeeded", [
        ("title", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["title"], "Azure Monitor alert: A Logic App run failed")),
        ("facts", lambda run: same([fact["name"] for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"]], ALERT_FACTS)),
        ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
    ])

# Sync and the sweep work from Microsoft Sentinel's incidents and the ledger, and never search a
# ticket table. A ticket intake raises has no incident, no ledger row and no incident table row, so
# however many share a table with incident tickets, neither ever meets one.
scenario("a ticket intake raises is the ticket system's alone: no ledger row, no incident row and no call to Sentinel, so sync and the sweep never meet it", "intake", alert(), OPENED, "Succeeded", [
    ("its one call is to the ticket Logic App", lambda run: same(called(run), ["Workflow_-_Open_alert_ticket_servicenow"])),
    ("nothing in it can reach the ledger, the incident table or Sentinel", lambda run: same(reaches_outside("intake"), [])),
])

# A resolved alert's ticket is never closed by intake: an alert resolves when its condition stops,
# which does not mean its cause was dealt with. Intake finds the ticket the way it always has, with an
# open, and adds one note saying the alert resolved and when, for a person to close it.
scenario("a resolved alert: its ticket is found, and given one note saying Azure Monitor resolved it and when, and that it is left open for a person to close", "intake",
    alert("Resolved", resolvedDateTime="2026-01-10T00:00:00.0000000Z"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Note_alert_resolved_servicenow": ok(200, FOUND)}, "Succeeded", [
    ("the ticket is found first", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["operation"], "open")),
    ("the note", lambda run: same(run.body("Workflow_-_Note_alert_resolved_servicenow"), {
        "operation": "note", "correlationId": ALERT_CID, "destination": "", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b",
        "note": "Azure Monitor resolved the alert at 2026-01-10T00:00:00.0000000Z (UTC)." + LEFT_OPEN})),
    ("it never asks for a closed ticket to be carried on in a new one", lambda run: True if "carryOnIfClosed" not in run.body("Workflow_-_Note_alert_resolved_servicenow") else "it does"),
    ("the note is asked once, so it is never written twice", lambda run: same(run.sent("Workflow_-_Note_alert_resolved_servicenow").get("retryPolicy"), {"type": "none"})),
    ("its two calls are the open and the note: no close", lambda run: same(called(run), ["Workflow_-_Note_alert_resolved_servicenow", "Workflow_-_Open_alert_ticket_servicenow"])),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("intake can never close a ticket of its own accord: an alert's calls only open and note, and only a caller's ticket request can ask for a close", "intake", alert(), OPENED, "Succeeded", [
    ("each call and its operation", lambda run: same(operations("intake"), {
        "Workflow_-_Ticket_jira": "the caller's", "Workflow_-_Ticket_servicenow": "the caller's",
        "Workflow_-_Open_alert_ticket_jira": "open", "Workflow_-_Open_alert_ticket_servicenow": "open",
        "Workflow_-_Note_alert_resolved_jira": "note", "Workflow_-_Note_alert_resolved_servicenow": "note"})),
])

scenario("an alert that resolved before it had a ticket: one is opened for the record, given the note, and left open", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, TICKET), "Workflow_-_Note_alert_resolved_servicenow": ok(200, FOUND)}, "Succeeded", [
    ("opened", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["operation"], "open")),
    ("the payload gives no time it resolved, so the note says when intake was told, and why the ticket is new", lambda run: same(run.body("Workflow_-_Note_alert_resolved_servicenow")["note"],
        f"Azure Monitor told intake at {NOW_WRITTEN} (UTC) that the alert had resolved, and gave no time of its own." + LEFT_OPEN
        + " Intake had no ticket for this alert until it resolved, so this one was raised then, for the record.")),
    ("its two calls are the open and the note: no close", lambda run: same(called(run), ["Workflow_-_Note_alert_resolved_servicenow", "Workflow_-_Open_alert_ticket_servicenow"])),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("a resolved alert whose note cannot be written: the run fails, naming the note, so the failure is heard of", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Note_alert_resolved_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}})}, "Failed", [
    ("not asked again", lambda run: same(run.sent("Workflow_-_Note_alert_resolved_servicenow").get("retryPolicy"), {"type": "none"})),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Note_alert_resolved_servicenow failed (502): ")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Run_failed")["runError"]["code"], "IntakeFailed")),
], exit=True)

scenario("a resolved alert in Jira: the note goes to Jira's ticket Logic App, under the destination's name", "intake",
    alert("Resolved", destination="service-desk"),
    {"Workflow_-_Open_alert_ticket_jira": ok(200, {**ISSUE, "created": False}), "Workflow_-_Note_alert_resolved_jira": ok(200, {**ISSUE, "created": False})}, "Succeeded", [
    ("the note", lambda run: same({key: run.body("Workflow_-_Note_alert_resolved_jira")[key] for key in ("operation", "correlationId", "destination", "ticketId")},
        {"operation": "note", "correlationId": ALERT_CID, "destination": "service-desk", "ticketId": "10042"})),
    ("left open", lambda run: holds(run.body("Workflow_-_Note_alert_resolved_jira")["note"], LEFT_OPEN.strip())),
    ("ServiceNow is not called", lambda run: same((idle(run, "Workflow_-_Open_alert_ticket_servicenow"), idle(run, "Workflow_-_Note_alert_resolved_servicenow")), (True, True))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("a resolved alert whose ticket is closed already: it is left as whoever closed it left it, with no note", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, CLOSED)}, "Succeeded", [
    ("no note", lambda run: idle(run, "Workflow_-_Note_alert_resolved_servicenow")),
    ("its one call is the open", lambda run: same(called(run), ["Workflow_-_Open_alert_ticket_servicenow"])),
])

scenario("an alert naming a destination: raised by the ticket Logic App of that destination's system, which is given the name", "intake", alert(destination="service-desk"),
    {"Workflow_-_Open_alert_ticket_jira": ok(200, ISSUE)}, "Succeeded", [
    ("Jira's ticket Logic App", lambda run: same(callee(run, "Workflow_-_Open_alert_ticket_jira"), "logic-ldo-uks-dev-ticket-jira")),
    ("the name goes with it", lambda run: same(run.body("Workflow_-_Open_alert_ticket_jira")["destination"], "service-desk")),
    ("with Jira too a failed open is asked again only after the wait, by when its search has caught up", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_jira").get("retryPolicy"), ALERT_TRIES)),
    ("ServiceNow is not called", lambda run: idle(run, "Workflow_-_Open_alert_ticket_servicenow")),
])

scenario("an alert with no rule name, description, link or resource ids: the ticket still says what it is and where to find it", "intake",
    alert(alertRule="", description="", severity="Sev9", alertTargetIDs=[], context={}), OPENED, "Succeeded", [
    ("ticket", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"][key] for key in ("title", "severity", "summary", "sourceUrl", "sections")},
        {"title": "Azure Monitor alert: an unnamed alert rule", "severity": "", "summary": "The alert rule gives no description.",
         "sourceUrl": "https://portal.azure.com/#blade/Microsoft_Azure_Monitoring/AlertDetailsTemplateBlade/alertId/" + ALERT_ID.replace("/", "%2F"), "sections": []})),
])

scenario("a log search alert of the earlier kind: its own link is used, and its dimensions, which it gives beside its other fields, name it", "intake",
    alert(monitoringService="Log Analytics", context={"LinkToSearchResults": "https://portal.azure.com/#v1/all", "LinkToFilteredSearchResultsUI": "https://portal.azure.com/#v1/filtered",
                                                      "Dimensions": [{"name": "Computer", "value": "web01"}]}), OPENED, "Succeeded", [
    ("link", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["sourceUrl"], "https://portal.azure.com/#v1/filtered")),
    ("title", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["title"], "Azure Monitor alert: A Logic App run failed (Computer: web01)")),
    ("a fact names it", lambda run: same([fact for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"] if fact["name"] == "Computer"], [{"name": "Computer", "value": "web01"}])),
])

scenario("with Jira for new tickets: an alert naming no destination is raised through Jira's ticket Logic App, and a failed open is never asked again at once", "jira-intake", alert(),
    {"Workflow_-_Open_alert_ticket_jira": ok(200, ISSUE)}, "Succeeded", [
    ("Jira's ticket Logic App", lambda run: same(callee(run, "Workflow_-_Open_alert_ticket_jira"), "logic-ldo-uks-dev-jira-ticket-jira")),
    ("asked again only after the wait", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_jira").get("retryPolicy"), ALERT_TRIES)),
])

scenario("an alert naming a destination this deployment does not have: answered, nothing is called, and the run fails, so the failure is heard of", "intake", alert(destination="nowhere"), {}, "Failed", [
    ("answered", lambda run: same(run.sent("Response_-_Accepted")["statusCode"], 202)),
    ("nothing called", lambda run: same(called(run), [])),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The alert names the destination nowhere, which this deployment does not have, so no ticket was raised")),
    ("no row and no comment", lambda run: idle(run, "HTTP_-_Record_failure")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Run_failed")["runError"]["code"], "IntakeFailed")),
], exit=True)

scenario("the ticket Logic App cannot open a resolved alert's ticket: the run fails, and no note is tried", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Create_ticket failed (403)"}})}, "Failed", [
    ("no note", lambda run: idle(run, "Workflow_-_Note_alert_resolved_servicenow")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Open_alert_ticket_servicenow failed (502): ")),
], exit=True)

scenario("the ticket Logic App answers without a ticket id: the run fails, with no ticket to note", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, {**TICKET, "ticketId": ""})}, "Failed", [
    ("no note", lambda run: idle(run, "Workflow_-_Note_alert_resolved_servicenow")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The ticket Logic App answered without a ticket id, so the alert's ticket cannot be found again")),
], exit=True)

scenario("a ticket request naming no destination: passed as it came to the ticket Logic App new tickets go to, and answered with what that said", "intake", REQUEST,
    {"Workflow_-_Ticket_servicenow": ok(200, TICKET)}, "Succeeded", [
    ("passed as it came", lambda run: same(run.body("Workflow_-_Ticket_servicenow"), REQUEST)),
    ("the ticket Logic App new tickets go to", lambda run: same(callee(run, "Workflow_-_Ticket_servicenow"), "logic-ldo-uks-dev-ticket-servicenow")),
    ("not tried again: the caller is waiting", lambda run: same(run.sent("Workflow_-_Ticket_servicenow").get("retryPolicy"), {"type": "none"})),
    ("the answer, with the ticket id", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")), (200, TICKET))),
    ("not answered early", lambda run: idle(run, "Response_-_Accepted")),
    ("its one call", lambda run: same(called(run), ["Workflow_-_Ticket_servicenow"])),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("a ticket request naming a destination: a note sent to the ticket Logic App of that destination's system, naming its ticket", "intake",
    {"operation": "note", "correlationId": "change-4471", "destination": "service-desk", "ticketId": "10042", "note": "The disk was cleared."},
    {"Workflow_-_Ticket_jira": ok(200, {**ISSUE, "created": False})}, "Succeeded", [
    ("passed as it came", lambda run: same(run.body("Workflow_-_Ticket_jira"), {"operation": "note", "correlationId": "change-4471", "destination": "service-desk", "ticketId": "10042", "note": "The disk was cleared."})),
    ("ServiceNow is not called", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("answer", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")["ticketNumber"]), (200, "SOC-7"))),
])

# A caller may ask for a note on a closed ticket to carry the ticket on in a new one, and the ticket
# Logic App's answer may name the closed ticket a new one continues, say it reopened a closed ticket,
# or say what the ticket system said when it would not close one. Intake passes the request on as it
# came and gives the caller the answer whole, so it carries each of them, when the ticket Logic App
# gives it, without knowing any of them.
CARRIED_ON_ANSWER = {**TICKET, "ticketId": "a1b2a1b2a1b2a1b2a1b2a1b2a1b2a1b2", "ticketNumber": "SIR0010050", "continues": "SIR0010042"}
scenario("a caller's note that asks for a closed ticket to be carried on: passed on as it came, and the answer naming the ticket it continues given back whole", "intake",
    {"operation": "note", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": "The disk filled again.", "carryOnIfClosed": True},
    {"Workflow_-_Ticket_servicenow": ok(200, CARRIED_ON_ANSWER)}, "Succeeded", [
    ("passed on as it came", lambda run: same(run.body("Workflow_-_Ticket_servicenow")["carryOnIfClosed"], True)),
    ("the answer, whole", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")), (200, CARRIED_ON_ANSWER))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

REOPENED_ANSWER = {**TICKET, "created": False, "reopened": True}
scenario("a caller's reopen the ticket Logic App answers saying it reopened the closed ticket: the answer, reopened and all, given back whole", "intake",
    {"operation": "reopen", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": "The disk filled again."},
    {"Workflow_-_Ticket_servicenow": ok(200, REOPENED_ANSWER)}, "Succeeded", [
    ("the answer, whole", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")), (200, REOPENED_ANSWER))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

KEPT_OPEN_ANSWER = {**TICKET, "created": False, "refused": "Operation against file 'sn_si_incident' was aborted by Business Rule 'Abort close with open tasks'."}
scenario("a caller's close the ticket system refuses, answered 200 with the ticket open and what the ticket system said: given back whole, and the run ends as a check that worked", "intake",
    {"operation": "close", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "resolution": "Done."},
    {"Workflow_-_Ticket_servicenow": ok(200, KEPT_OPEN_ANSWER)}, "Succeeded", [
    ("the answer, whole", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")), (200, KEPT_OPEN_ANSWER))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("a ticket request naming a destination this deployment does not have: refused with a 400 before anything is called, and the run ends as a check that worked", "intake",
    {**REQUEST, "destination": "nowhere"}, {}, "Succeeded", [
    ("refused", lambda run: same((run.sent("Response_-_Refused")["statusCode"], run.body("Response_-_Refused")["error"]["code"]), (400, "UnknownDestination"))),
    ("nothing called", lambda run: same(called(run), [])),
])

# Azure refuses patterns in a trigger schema, so the run, not the trigger, refuses a correlation id
# the caller may not use: one shaped like an incident's GUID or an alert's, or one a ticket system
# cannot take as an id.
for refused_id, held in [
    ("0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0", "shaped like a Microsoft Sentinel incident's, a GUID"),
    (f"Alert-{ALERT_GUID}", "starting alert-, in any case"),
    ("change 4471", "holding a space"),
    ("-change-4471", "starting with a hyphen"),
]:
    scenario(f"a ticket request with a correlation id {held}: refused with a 400 before anything is called, and the run ends as a check that worked", "intake",
        {"operation": "close", "correlationId": refused_id, "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"}, {}, "Succeeded", [
        ("refused", lambda run: same((run.sent("Response_-_Refused")["statusCode"], run.body("Response_-_Refused")["error"]["code"]), (400, "CorrelationIdRefused"))),
        ("nothing called", lambda run: same(called(run), [])),
    ])

scenario("a ticket request whose correlation id holds every character allowed besides letters and digits: passed on", "intake",
    {"operation": "note", "correlationId": "chg_4471:db01.v2-a", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": "The disk was cleared."},
    {"Workflow_-_Ticket_servicenow": ok(200, FOUND)}, "Succeeded", [
    ("passed on", lambda run: same(called(run), ["Workflow_-_Ticket_servicenow"])),
    ("not refused", lambda run: idle(run, "Response_-_Refused")),
])

scenario("an alert whose id has no last part: answered, nothing is called, and the run fails, so the failure is heard of", "intake",
    alert(alertId="/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.AlertsManagement/alerts/"), {}, "Failed", [
    ("answered", lambda run: same(run.sent("Response_-_Accepted")["statusCode"], 202)),
    ("nothing called", lambda run: same(called(run), [])),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The alert carries no alert id to name its ticket by, so no ticket was raised")),
], exit=True)

for what, given in (("a query operator", "x^ORcorrelation_idISNOTEMPTY"), ("more than 100 characters", "a" * 101)):
    scenario(f"an alert whose id holds {what}: answered, nothing is called, and the run fails", "intake",
        alert(alertId=f"/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.AlertsManagement/alerts/{given}"), {}, "Failed", [
        ("answered", lambda run: same(run.sent("Response_-_Accepted")["statusCode"], 202)),
        ("refused", lambda run: same(run.gave("Compose_-_Refusal"), "AlertIdRefused")),
        ("nothing called", lambda run: same(called(run), [])),
        ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The id the alert carries holds a character no id can, or is longer than 100 characters, so no ticket was raised")),
    ], exit=True)

scenario("the ticket Logic App turns a ticket request away as one it cannot take (400): the caller is told, and the run ends as a check that worked", "intake",
    {"operation": "close", "correlationId": "change-4471", "ticketId": "SIR0010042", "resolution": "Done."},
    {"Workflow_-_Ticket_servicenow": refused(400, {"error": {"code": "TicketIdRefused", "message": "The ticket id is refused. A ServiceNow ticket id is the 32 characters of its record id."}})}, "Succeeded", [
    ("passed on", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")["error"]["code"]), (400, "TicketIdRefused"))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("the ticket is not the caller's to change (409): the caller is told, and the run ends as a check that worked", "intake",
    {"operation": "note", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": "The disk was cleared."},
    {"Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketMismatch", "message": "No ticket carries the correlation id, as far as this identity can read. Nothing was changed."}})}, "Succeeded", [
    ("passed on", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")["error"]["code"]), (409, "TicketMismatch"))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

scenario("a ticket request whose fact has a number for a value, and no other part of a ticket: taken and passed on, since a value is written as text whatever it is", "intake",
    {"operation": "open", "correlationId": "change-4471", "ticket": {"title": "Disk full on db01", "facts": [{"name": "Used", "value": 98}]}},
    {"Workflow_-_Ticket_servicenow": ok(200, TICKET)}, "Succeeded", [
    ("passed on as it came", lambda run: same(run.body("Workflow_-_Ticket_servicenow")["ticket"]["facts"], [{"name": "Used", "value": 98}])),
])

# What a trigger refuses before a run starts. Azure answers these 400 and nothing reports them, so
# the schema is the whole of the check.
OPEN = {"operation": "open", "correlationId": "change-4471", "ticket": {"title": "Disk full on db01"}}
for what, ticket in (("its facts as text", {"facts": "Host: db01"}), ("a fact that is text", {"facts": ["Host: db01"]}), ("a fact's name that is a number", {"facts": [{"name": 7, "value": "db01"}]}),
                     ("its sections as text", {"sections": "Triage"}), ("a section's lines as text", {"sections": [{"heading": "Triage", "lines": "Check the disk"}]}),
                     ("a line that is a list", {"sections": [{"heading": "Triage", "lines": [["Check the disk"]]}]}), ("a summary that is a number", {"summary": 98}),
                     ("a severity that is a number", {"severity": 1}), ("a link that is a list", {"sourceUrl": ["https://example.org"]}), ("no title", {"title": ""})):
    refusal(f"a ticket request with {what}", "intake", {**OPEN, "ticket": {**OPEN["ticket"], **ticket}})
refusal("a note that names no ticket", "intake", {"operation": "note", "correlationId": "change-4471", "note": "The disk was cleared."})
refusal("a correlation id over 100 characters", "intake", {**OPEN, "correlationId": "a" * 101})
refusal("an operation the contract does not have", "intake", {**OPEN, "operation": "delete"})
refusal("an alert that neither fired nor resolved", "intake", alert(condition="Acknowledged"))
refusal("an alert with no id", "intake", {"schemaId": "azureMonitorCommonAlertSchema", "data": {"essentials": {"monitorCondition": "Fired"}}})
refusal("a body that is neither a ticket request nor an alert", "intake", {"hello": "world"})
refusal("an operation the contract does not have", "ticket-servicenow", {"operation": "delete", "correlationId": "change-4471"})
refusal("a request with no correlation id", "ticket-servicenow", {"operation": "open", "ticket": {"title": "Disk full on db01"}})
refusal("a note that asks to be carried on with something other than true or false", "ticket-servicenow", {"operation": "note", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "carryOnIfClosed": "yes"})
refusal("a note that is not text", "ticket-servicenow", {"operation": "note", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": {"text": "x"}})
refusal("an envelope with no row version", "responder-identity", {key: value for key, value in ENVELOPE.items() if key != "ledgerEtag"})
refusal("an envelope with an empty row version", "responder-identity", {**ENVELOPE, "ledgerEtag": ""})
refusal("an envelope with no row version", "skipped", {key: value for key, value in SKIP.items() if key != "ledgerEtag"})
refusal("an envelope with an empty row version", "skipped", {**SKIP, "ledgerEtag": ""})
refusal("an envelope with no incident", "skipped", {key: value for key, value in SKIP.items() if key != "incident"})
refusal("an envelope with no incident", "sync", {key: value for key, value in SYNC.items() if key != "incident"})

scenario("the ticket Logic App refuses a ticket request: the caller is given the refusal as it was, and the run fails", "intake", REQUEST,
    {"Workflow_-_Ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Create_ticket failed (403): User Not Authorized"}})}, "Failed", [
    ("the refusal is passed on", lambda run: same((run.sent("Response_-_Answer")["statusCode"], run.body("Response_-_Answer")["error"]["code"]), (502, "TicketFailed"))),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (502): ")),
], exit=True)

# Running -----------------------------------------------------------------------------------------

PROBE = {
    "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {},
    "triggers": {"When_called": {"type": "Request", "kind": "Http", "inputs": {"schema": {}}}},
    "actions": {
        "Condition": {"type": "If", "expression": {"and": [{"equals": [1, 2]}]}, "actions": {"Not_taken": {"type": "Compose", "inputs": "x", "runAfter": {}}}, "else": {"actions": {}}, "runAfter": {}},
        "Read": {"type": "Compose", "inputs": "@coalesce(actions('Not_taken')?['status'], 'none')", "runAfter": {"Condition": ["Succeeded"]}},
    },
    "outputs": {},
}


# What a deployment's Logic Apps were really called with -------------------------------------------
#
# The payloads in tests/definitions/payloads were saved from the run history of a deployment whose
# workspace is in the Microsoft Defender portal: what Microsoft Sentinel sent the dispatcher for an
# incident a scheduled rule raised, what the dispatcher handed a responder and sync, and what an
# action group sent intake for an alert that fired. Every id, name and address of that deployment
# is replaced; the shapes and every other value are as they came.
#
# The stand-ins above were written from Microsoft's documents, and real payloads differed from
# them more than once: the Defender portal's link is documented and never sent, and a mail
# message's unknown sender is an empty string, not a missing one. These scenarios hold the real
# shapes in place, so a change that only suits the stand-ins fails here.
PAYLOADS = pathlib.Path(__file__).resolve().parent / "payloads"


def sent(name):
    return json.loads((PAYLOADS / f"{name}.json").read_text(encoding="utf-8"))


def in_defender(number):
    return f"https://security.microsoft.com/incident2/{number}/overview?tid={TENANT}"


def rehearsal_alert(responder, about):
    return f"Rehearsal ({responder}): a made-up alert about {about} (Azure Sentinel, Low, 2026-12-22T03:02:23Z)"


scenario("as sent: an incident a rule raised, tagged for a responder by the rule before this one, is claimed and routed by its tag", "dispatcher", sent("dispatcher-created"),
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": ok(204), "HTTP_-_Confirm_claim": OURS, "Workflow_-_Responder_xdr": ok(202, {}), "HTTP_-_Record_dispatch": ok(204)}, "Succeeded", [
    ("decision", lambda run: same(run.gave("Compose_-_Decision_code"), "open")),
    ("the payload carries the tag an earlier automation rule added", lambda run: same(run.gave("Compose_-_Responder"), "xdr")),
    ("the Defender incident number is kept on the ledger", lambda run: same(run.body("HTTP_-_Claim_incident")["ProviderIncidentId"], "296")),
])

scenario("as sent: the email responder's ticket, for a message whose sender Sentinel sent as an empty string", "responder-email", sent("responder-email"), RAISED, "Succeeded", [
    ("title", lambda run: same(run.gave("Compose_-_Ticket")["title"], "Incident 297: Rehearsal (email): a made-up alert about rehearsal.user@example.com")),
    ("the link is built, since the payload has none", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], in_defender(297))),
    ("sections", lambda run: same(sections(run), [
        ("Mail messages", ["From an unknown sender to rehearsal.user@example.com | Rehearsal message: made up, nothing was sent"]),
        ("Mailboxes", ["rehearsal.user@example.com"]),
        ("URLs (made safe)", ["hxxps://rehearsal[.]example[.]com/sign-in"]),
        ("Alerts", [rehearsal_alert("email", "rehearsal.user@example.com"), f"In the Microsoft Defender portal: {in_defender(297)}"]),
    ])),
])

scenario("as sent: the endpoint responder's ticket", "responder-endpoint", sent("responder-endpoint"), RAISED, "Succeeded", [
    ("sections", lambda run: same(sections(run), [
        ("Devices", ["rehearsal-host-01 | rehearsal-host-01.example.com"]),
        ("Accounts", ["rehearsal.user | rehearsal.user@example.com | object id 00000000-0000-0000-0000-000000000001"]),
        ("Files", ["rehearsal-sample.exe | C:\\Rehearsal"]),
        ("File hashes", ["SHA256: e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"]),
        ("Processes", ["rehearsal-sample.exe --made-up"]),
        ("Alerts", [rehearsal_alert("endpoint", "rehearsal-host-01"), f"In the Microsoft Defender portal: {in_defender(298)}"]),
    ])),
])

scenario("as sent: the purview responder's ticket is confidential, and every address in it is made safe", "responder-purview", sent("responder-purview"), RAISED, "Succeeded", [
    ("title", lambda run: same(run.gave("Compose_-_Ticket")["title"], "Confidential: Incident 299: Rehearsal (purview): a made-up alert about rehearsal.user")),
    ("row", lambda run: same(run.body("HTTP_-_Record_opened")[0]["Confidential"], True)),
    ("headings", lambda run: same(headings(run), ["Handling", "Subject accounts", "Files", "Mail messages", "Mailboxes", "URLs (made safe)", "Devices", "Cloud applications", "Alert links", "Triage", "Alerts"])),
    ("mail", lambda run: same((section(run, "Mail messages"), section(run, "Mailboxes")),
        (["From an unknown sender to rehearsal[.]user[@]example[.]com | Rehearsal message: made up, nothing was sent"], ["rehearsal[.]user[@]example[.]com"]))),
    ("the alert's own link came with it", lambda run: starts(section(run, "Alert links")[0], "Rehearsal (purview): a made-up alert about rehearsal.user: https://security.microsoft.com/alerts/sn")),
])

# The keys the xdr responder leaves on the ledger for that payload, which sync reads later.
XDR_ALERT = "aaaaaaaa-0000-0000-0000-000000000007"
XDR_ENTITIES = ["dnsresolution:rehearsal.example.com", "url:https://rehearsal.example.com/sign-in", "host:rehearsal-host-01.example.com", "account:rehearsal.user@example.com",
                "filehash:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "ip:203.0.113.10", "file:c:/rehearsal|rehearsal-sample.exe"]
XDR_LEDGER = {**LEDGER, "SyncedSeverity": "Low", "SyncedAlertCount": "1", "SyncedAlertIds": json.dumps([XDR_ALERT]), "SyncedEntityKeys": json.dumps(XDR_ENTITIES)}

scenario("as sent: the xdr responder's ticket names the Defender incident, links to it, and keys each alert and entity", "responder-xdr", sent("responder-xdr"), RAISED, "Succeeded", [
    ("the Defender part comes first", lambda run: same(sections(run)[0], ("Microsoft Defender XDR incident", ["Incident id: 296", f"Link: {in_defender(296)}"]))),
    ("link", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], in_defender(296))),
    ("the ledger keeps a key for the alert and for each of the seven entities", lambda run: same(told(run, "HTTP_-_Record_ticket_on_ledger"), ([XDR_ALERT], XDR_ENTITIES))),
])

scenario("as sent: a second alert joins by the rule's own grouping, and the dispatcher hands the incident to sync", "dispatcher", sent("dispatcher-alert-added"),
    {"HTTP_-_Read_ledger_row": rows(row(**XDR_LEDGER, Responder="xdr")), "Workflow_-_Sync": ok(202, {}), "HTTP_-_Record_sync_dispatch": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Responder"], r["ProviderIncidentId"]) for r in run.body("HTTP_-_Record_sync_dispatch")],
        [("received", "sync", "", "296"), ("dispatched", "sync", "sync", "296")])),
    ("sync is handed the incident as it now is, with both alerts", lambda run: same(len(run.body("Workflow_-_Sync")["incident"]["properties"]["alerts"]), 2)),
])

scenario("as sent: the second alert is named once, and the entities it repeats are the ones the ticket was told of, so none is named again", "sync", sent("sync-alert-added"),
    {"HTTP_-_Read_ledger_row": rows(row(**XDR_LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"].split("\n"),
        ["The incident changed.", "- Alerts: 1 to 2", "- New alert: Rehearsal (xdr): a made-up alert about rehearsal-host-01 (Azure Sentinel, Low)"])),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]), ("noted", "Alerts: 1 to 2; New alerts: 1, new entities: 0"))),
    ("the ledger keeps both alerts' keys, and the same seven entity keys", lambda run: same((len(told(run, "HTTP_-_Record_sync_on_ledger")[0]), sorted(told(run, "HTTP_-_Record_sync_on_ledger")[1])), (2, sorted(XDR_ENTITIES)))),
])

scenario("as sent: a close by a person is handed to sync, like any other change to an incident with a ticket", "dispatcher", sent("dispatcher-closed"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**XDR_LEDGER, "SyncedAlertCount": "2"}, Responder="xdr")), "Workflow_-_Sync": ok(202, {}), "HTTP_-_Record_sync_dispatch": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([(r["Stage"], r["Decision"], r["Status"]) for r in run.body("HTTP_-_Record_sync_dispatch")], [("received", "sync", "Closed"), ("dispatched", "sync", "Closed")])),
])

scenario("as sent: the incident is closed, and the ticket is closed with how it was classified", "sync", sent("sync-closed"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**XDR_LEDGER, "SyncedAlertCount": "2"})), **TOLD_CLOSED}, "Succeeded", [
    ("request", lambda run: same((run.gave("Compose_-_Request")["operation"], run.gave("Compose_-_Request")["resolution"]),
        ("close", "The incident was closed. Classification: BenignPositive. Reason: SuspiciousButExpected. Comment: Closed by the rehearsal: every value in this incident was made up."))),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Stage"], "closed")),
])

scenario("as sent: an alert from a rule split by Logic App raises a ticket that names the Logic App", "intake", sent("intake-alert-fired"), OPENED, "Succeeded", [
    ("ticket", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"][key] for key in ("title", "severity")},
        {"title": "Azure Monitor alert: A Logic App run failed (Workflow: logic-ldo-uks-dev-watch)", "severity": "Medium"})),
    ("the correlation id is the alert's own id", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["correlationId"], "alert-aaaaaaaa-0000-0000-0000-000000000001")),
    ("the dimension is a fact, after the rule's name", lambda run: same([fact["name"] for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"]][:2], ["Alert rule", "Workflow"])),
    ("the link is the one to the alert's own results", lambda run: holds(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["sourceUrl"], "linkToFilteredSearchResultsUI")),
])

scenario("as sent: the same alert resolving an hour later finds its ticket by the same id, and the note gives the time Azure Monitor gave", "intake", sent("intake-alert-resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Note_alert_resolved_servicenow": ok(200, FOUND)}, "Succeeded", [
    ("the same correlation id as when it fired", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["correlationId"], "alert-aaaaaaaa-0000-0000-0000-000000000001")),
    ("a log search alert of the current kind does say when it resolved", lambda run: same(run.body("Workflow_-_Note_alert_resolved_servicenow")["note"],
        "Azure Monitor resolved the alert at 2026-12-22T05:04:48.4333476Z (UTC)." + LEFT_OPEN)),
    ("its two calls are the open and the note: no close", lambda run: same(called(run), ["Workflow_-_Note_alert_resolved_servicenow", "Workflow_-_Open_alert_ticket_servicenow"])),
])

scenario("as sent: the action group's test alert raises a ticket", "intake", sent("intake-test-alert-fired"), OPENED, "Succeeded", [
    ("ticket", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"][key] for key in ("title", "severity")},
        {"title": "Azure Monitor alert: test-logAlertRule-v2 (Computer: test-computer)", "severity": "Informational"})),
    ("the correlation id", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["correlationId"], "alert-12345678-1234-1234-1234-1234567890ab")),
])


def evaluate(ldo_go, work, definition, trigger, parameters, mocks):
    """Run one definition offline. Gives the steps it took and the last line it said."""
    command = [ldo_go, "logicapp", "eval", str(definition), "--now", NOW, "-o", "json"]
    if parameters is not None:
        (work / "parameters.json").write_text(json.dumps(parameters), encoding="utf-8")
        command += ["--parameters", str(work / "parameters.json")]
    if trigger is not None:
        (work / "trigger.json").write_text(json.dumps(trigger), encoding="utf-8")
        command += ["--trigger", str(work / "trigger.json")]
    for position, (name, result) in enumerate(mocks.items()):
        (work / f"mock{position}.json").write_text(json.dumps(result), encoding="utf-8")
        command += ["--mock", f"{name}={work / f'mock{position}.json'}"]
    # NO_COLOR, not a flag: ldo and ldo-go both honour it, and only one of them has --no-colour.
    done = subprocess.run(command, capture_output=True, text=True, check=False, env={**os.environ, "NO_COLOR": "1"})
    said = done.stderr.strip().splitlines()[-1] if done.stderr.strip() else done.stdout.strip()[:300]
    try:
        steps = json.loads(done.stdout)
    except ValueError:
        steps = []
    return steps, said, done.returncode


def responses(definition):
    """A stand-in answer for every Response action: sending a response reaches nothing offline."""
    names = []

    def walk(actions):
        for name, action in actions.items():
            if action.get("type") == "Response":
                names.append(name)
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads(definition.read_text(encoding="utf-8"))["actions"])
    return {name: {"status": "Succeeded"} for name in names}


def addresses(definition):
    """A made-up address for every step that reads another Logic App's address (Standard only)."""
    names = []

    def walk(actions):
        for name, action in actions.items():
            if name.startswith(ADDRESS_STEP):
                names.append(name)
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads(definition.read_text(encoding="utf-8"))["actions"])
    return {name: ok(200, {"value": f"https://offline.invalid/{name.removeprefix(ADDRESS_STEP)}?sig={SIGNATURE}"}) for name in names}


def signature_problems(run):
    """Where the signature of a callee's address went, other than the two steps that may hold it.

    The address a Standard app reads for a call carries a signature anyone could call the callee
    with. The step that reads it holds it in its outputs and the call holds it in its inputs, and
    both hide those from run history. Any other step that holds it would show it there, or write it
    to the incident table, a ticket or a comment. Every scenario is held to this, so it covers the
    failure exits too, which copy what each call returned.
    """
    problems = []
    for step in run.listed:
        name = step["action"].split("/")[-1]
        for part in ("inputs", "outputs"):
            allowed = (name.startswith(ADDRESS_STEP) and part == "outputs") or (name.startswith("Workflow_-_") and part == "inputs")
            if not allowed and SIGNATURE in json.dumps(step.get(part)):
                problems.append(f"the signature of a callee's address is in the {part} of {name}, which run history shows")
    return sorted(set(problems))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0], parents=[_hosting])
    parser.add_argument("--ldo-go", default="ldo-go", help="the ldo-go to run (default: the one on PATH)")
    parser.add_argument("--only", default="", help="run only the scenarios whose workflow or title holds this text")
    arguments = parser.parse_args()
    if not DEFINITIONS.is_dir():
        sys.exit("No rendered definitions: run scripts/render_definitions.py first")

    failed = skipped = passed = absent = 0
    with tempfile.TemporaryDirectory() as folder:
        work = pathlib.Path(folder)
        (work / "probe.json").write_text(json.dumps(PROBE), encoding="utf-8")
        _, _, code = evaluate(arguments.ldo_go, work, work / "probe.json", {}, None, {})
        reads_untaken = code == 0

        for case in SCENARIOS:
            label = f"{case['workflow']:18} {case['title']}"
            if arguments.only and arguments.only not in label:
                continue
            if case["exit"] and not reads_untaken:
                skipped += 1
                print(f"SKIP {label}")
                continue
            definition = DEFINITIONS / f"{PREFIX}{case['workflow']}.json"
            if STANDARD and not definition.is_file():
                # The Standard render is of the first Consumption render alone.
                absent += 1
                continue
            values = json.loads((PARAMETERS / f"{PREFIX}{case['workflow']}.json").read_text(encoding="utf-8")) | case["parameters"]
            steps, said, _ = evaluate(arguments.ldo_go, work, definition, case["trigger"], values, responses(definition) | addresses(definition) | case["mocks"])
            run = Run(steps, said)
            problems = []
            if f"the run {case['expect']}" not in said:
                problems.append(f"expected the run to have {case['expect']}; it said: {said}")
            problems.extend(contract_problems(case, run))
            problems.extend(row_problems(run, values.get("logs_ingestion_uri")))
            problems.extend(signature_problems(run) if STANDARD else [])
            for name, check in case["checks"]:
                try:
                    outcome = check(run)
                except (KeyError, IndexError, TypeError, AttributeError) as error:
                    outcome = f"could not be read ({type(error).__name__}: {error})"
                if outcome is not True:
                    problems.append(f"{name}: {outcome}")
            if problems:
                failed += 1
                print(f"FAIL {label}")
                for problem in problems:
                    print(f"       {problem}")
            else:
                passed += 1
                print(f"PASS {label}")

        for case in REFUSALS:
            label = f"{case['workflow']:18} refused at the trigger: {case['title']}"
            if arguments.only and arguments.only not in label:
                continue
            if STANDARD and not (DEFINITIONS / f"{PREFIX}{case['workflow']}.json").is_file():
                absent += 1
                continue
            schema = trigger_schema(DEFINITIONS / f"{PREFIX}{case['workflow']}.json")
            if schema is None:
                failed += 1
                print(f"FAIL {label}\n       {case['workflow']} has no trigger schema Azure checks")
            elif misfit(case["body"], schema) is None:
                failed += 1
                print(f"FAIL {label}\n       the trigger's schema takes it")
            else:
                passed += 1
                print(f"PASS {label}")

    print(f"\n{passed} passed, {failed} failed, {skipped} skipped")
    if absent:
        print(f"{absent} more are of workflows the Standard render does not hold (the render with Jira for new tickets) and were not run.")
    if skipped:
        print("Skipped scenarios run a failure exit, which reads steps in branches the run did not take; this ldo-go stops on such a read.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
