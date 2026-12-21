#!/usr/bin/env python3
"""Run the SOAR's Logic App definitions offline, one scenario at a time.

Each scenario gives a rendered definition a trigger and a made-up answer for every call it makes to
another service, runs it with `ldo-go logicapp eval`, and checks what the run did: which way it
went, what it sent, and what it wrote to the incident table. Nothing here reaches Azure or a ticket
system.

Render first (`python3 scripts/render_definitions.py`), then:

    python3 tests/definitions/scenarios.py [--ldo-go PATH] [--only TEXT]

Scenarios marked `exit` run a workflow's failure exit, which reads how every step ended, including
steps in a branch the run never took. They are skipped, and reported as skipped, when the ldo-go in
use cannot model that (it is checked once, with a three action workflow, before the scenarios run).

Azure checks a body against a Request trigger's schema before a run starts, and the offline run
does not. So each scenario is also held to the schemas here: its own trigger body has to fit its
workflow's trigger schema, unless the scenario says it goes past the trigger on purpose
(`fits=False`), and every body a run sends to another Logic App has to fit that Logic App's trigger
schema. A caller and the Logic App it calls are written apart, and this is where they are held to
each other.
"""

import argparse
import copy
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DEFINITIONS = ROOT / "build" / "definitions"
PARAMETERS = ROOT / "build" / "parameters"
PREFIX = "logic-ldo-uks-dev-"
NOW = "2026-01-10T00:00:05Z"

CID = "11111111-2222-3333-4444-555555555555"
WORKSPACE = "99999999-8888-7777-6666-555555555555"
ARM = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-dev-001"
    "/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-dev-001"
    f"/providers/Microsoft.SecurityInsights/Incidents/{CID}"
)
PRODUCT = "Azure Active Directory Identity Protection"
DEFENDER = "https://security.microsoft.com/incident2/7001/overview"
# The Defender portal's link is in additionalData, where Microsoft documents it (IncidentAdditionalData
# in the Microsoft Sentinel REST API and connector references), not at the top of the properties.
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
        "providerIncidentId": "7001",
        "incidentUrl": "https://portal.azure.com/#asset/Microsoft_Azure_Security_Insights/Incident" + ARM,
        "owner": {"objectId": None, "email": None, "assignedTo": None, "userPrincipalName": None},
        "labels": [],
        "additionalData": {"alertsCount": 2, "alertProductNames": [PRODUCT], "tactics": ["InitialAccess"], "providerIncidentUrl": DEFENDER},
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


def scenario(title, workflow, trigger, mocks, expect, checks, parameters=None, exit=False, fits=True):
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
        callee = (((sent.get("host") or {}).get("workflow") or {}).get("id", "") if isinstance(sent, dict) else "").rsplit("/", 1)[-1]
        # The ticket Logic Apps are rendered once and called from both renders, so the one a render
        # with Jira for new tickets names is found without that render's own prefix.
        schema = trigger_schema(DEFINITIONS / f"{callee}.json") or trigger_schema(DEFINITIONS / f"{callee.replace(f'{PREFIX}jira-', PREFIX, 1)}.json")
        if schema is None:
            problems.append(f"{name} calls {callee or 'nothing'}, which is not a rendered Logic App with a checked trigger")
            continue
        found = misfit(sent.get("body"), schema, f"what {name} sends")
        if found:
            problems.append(f"{callee} would refuse it at its trigger: {found}")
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
    """The calls to another service a run made, by step name."""
    return sorted(name for name, step in run.steps.items() if name.startswith(("HTTP_-_", "Workflow_-_")) and step["status"] != "Skipped")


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
        ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
    ])

scenario("another run claimed first (409): a duplicate, nothing is raised", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": refused(409), "HTTP_-_Confirm_claim": rows(row(State="claimed", ClaimedBy="another-run")), "HTTP_-_Record_duplicate": ok(204)}, "Succeeded", [
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "held")),
        ("no responder", lambda run: idle(run, "Compose_-_Responder")),
        ("rows", lambda run: same([(r["Stage"], r["Detail"]) for r in run.body("HTTP_-_Record_duplicate")], [("received", ""), ("duplicate", "The claim is held by run another-run")])),
    ])

scenario("the claim is refused (403) and the ledger shows no claim: the run fails", "dispatcher", WEBHOOK,
    {"HTTP_-_Read_ledger_row": rows(), "HTTP_-_Claim_incident": refused(403, {"odata.error": {"code": "AuthorizationPermissionMismatch"}}), "HTTP_-_Confirm_claim": rows(), **EXIT}, "Failed", [
        ("claim state", lambda run: same(run.gave("Compose_-_Claim_state"), "refused")),
        ("verdict", lambda run: same(run.gave("Compose_-_Run_result"), "failed")),
        ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "HTTP_-_Claim_incident failed (403): ")),
        ("failed row", lambda run: same({key: run.body("HTTP_-_Record_failure")[0][key] for key in ("Stage", "Decision", "CorrelationId", "ProviderIncidentId")},
                                        {"Stage": "failed", "Decision": "open", "CorrelationId": CID, "ProviderIncidentId": "7001"})),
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

scenario("a payload with the Defender link at the top of the incident's properties: the link is still found", "responder-identity",
    envelope(additionalData={"alertsCount": 2, "alertProductNames": [PRODUCT]}, providerIncidentUrl=DEFENDER), RAISED, "Succeeded", [
    ("link", lambda run: same(run.gave("Compose_-_Ticket")["sourceUrl"], DEFENDER)),
    ("the last alert line", lambda run: same(section(run, "Alerts")[-1], f"In the Microsoft Defender portal: {DEFENDER}")),
])

# The alerts section lists at most 30 alerts and counts the rest against the larger of the alerts
# that came with the incident and Sentinel's own count of them.
FORTY = [{"id": f"{ARM}/alerts/{i}", "properties": {"alertDisplayName": f"Alert {i}", "severity": "Low", "productName": PRODUCT, "timeGenerated": f"2026-01-09T21:{i:02d}:00Z"}} for i in range(1, 41)]

scenario("more than 30 alerts: 30 listed, the rest counted, then the Defender link", "responder-identity",
    envelope(alerts=FORTY, additionalData={"alertsCount": 40, "alertProductNames": [PRODUCT], "providerIncidentUrl": DEFENDER}), RAISED, "Succeeded", [
    ("lines", lambda run: same(section(run, "Alerts"),
        [f"Alert {i} ({PRODUCT}, Low, 2026-01-09T21:{i:02d}:00Z)" for i in range(1, 31)] + ["Not listed here: 10 more, of 40 in all.", f"In the Microsoft Defender portal: {DEFENDER}"])),
    ("the ledger keeps every alert by its own id, the ten not listed too", lambda run: same(told(run, "HTTP_-_Record_ticket_on_ledger")[0], [str(i) for i in range(1, 41)])),
])

scenario("Sentinel counts more alerts than came with the incident: those are counted as not listed", "responder-identity",
    envelope(additionalData={"alertsCount": 5, "alertProductNames": [PRODUCT]}), RAISED, "Succeeded", [
    ("lines", lambda run: same(section(run, "Alerts"), ALERTS[:2] + ["Not listed here: 3 more, of 5 in all."])),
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
                                         additionalData={"alertsCount": len(alerts), "alertProductNames": products, "providerIncidentUrl": DEFENDER}))


scenario("purview: a confidential title, raised in its own destination, and the destination recorded on the ledger", "responder-purview",
    purview(DLP_ALERTS + IRM_ALERTS, [DLP, IRM]), RAISED, "Succeeded", [
    ("the title says it is confidential", lambda run: same(run.gave("Compose_-_Ticket")["title"], 'Confidential: Incident 7001: Unfamiliar sign-in properties for "alex"')),
    ("the open names the destination", lambda run: same((run.body("Workflow_-_Open_ticket")["operation"], run.body("Workflow_-_Open_ticket")["destination"]), ("open", "confidential"))),
    ("through the ticket Logic App of the destination's system", lambda run: same(run.sent("Workflow_-_Open_ticket")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-ticket-servicenow")),
    ("the ledger keeps the destination, for every later change", lambda run: same({key: run.body("HTTP_-_Record_ticket_on_ledger")[key] for key in ("State", "TicketSystem", "TicketDestination", "TicketId")},
        {"State": "open", "TicketSystem": "servicenow", "TicketDestination": "confidential", "TicketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"})),
    ("handling comes first", lambda run: same(sections(run)[0], ("Handling", HANDLING))),
    ("every part, in order, and the alerts last", lambda run: same(headings(run), [
        "Handling", "Subject accounts", "Insider risk indicators", "Policies and rules matched", "Files", "Mail messages", "Mailboxes",
        "URLs (made safe)", "Devices", "Cloud applications", "Alert links", "Triage", "Alerts"])),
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
    ("the ticket Logic App called", lambda run: same(run.sent("Workflow_-_Open_ticket")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-jira-ticket-servicenow")),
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
                              additionalData={"alertsCount": 2, "alertProductNames": ["Microsoft Defender XDR"], "tactics": ["InitialAccess", "Execution"], "techniques": ["T1078", "T1204"], "providerIncidentUrl": DEFENDER})),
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
    ("failed row", lambda run: same((run.body("HTTP_-_Record_failure")[0]["Responder"], run.body("HTTP_-_Record_failure")[0]["Decision"]), ("identity", "open"))),
    ("comment id", lambda run: same(run.sent("HTTP_-_Comment_failure_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000f2-2222-3333-4444-555555555555")),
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

# The ServiceNow ticket Logic App -------------------------------------------------------------------

SID = "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"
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
        "A sign-in from an unfamiliar location.\n\nIncident number: 7001\nOwner: Unassigned\n\nAlerts\n- One\n- Two\n\nAccounts\n- alex\n\nIncident: https://security.microsoft.com/incident2/7001/overview")),
    ("answer", lambda run: same(run.body("Response_-_Created"), TICKET)),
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
# live on 21 Dec 2026. Both are answered 409, which a caller does not ask again at once.
scenario("close: ServiceNow keeps the ticket open, so the caller is told with a 409 and the run fails", "ticket-servicenow",
    ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", resolution="The incident was closed."),
    {**held(), "HTTP_-_Close_ticket": ok(200, {"result": {**RECORD, "state": "16"}})}, "Failed", [
    ("refused", lambda run: same((run.sent("Response_-_Not_closed")["statusCode"], run.body("Response_-_Not_closed")["error"]["code"]), (409, "TicketNotClosed"))),
    ("why", lambda run: starts(run.body("Response_-_Not_closed")["error"]["message"], "ServiceNow kept SIR0010042 in state 16 rather than close it")),
    ("no answer says closed", lambda run: idle(run, "Response_-_Closed")),
])

ABORTED = {"error": {"message": "Operation Failed", "detail": "Operation against file 'sn_si_incident' was aborted by Business Rule "
           "'Disallow closure with open response task^0a1b'. Business Rule Stack:Disallow closure with open response task"}, "status": "failure"}

scenario("close: ServiceNow refuses out loud (403), so the caller is told with a 409 and the run fails", "ticket-servicenow",
    ask(operation="close", ticketId="9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", resolution="The incident was closed."),
    {**held(), "HTTP_-_Close_ticket": refused(403, ABORTED)}, "Failed", [
    ("refused", lambda run: same((run.sent("Response_-_Close_refused")["statusCode"], run.body("Response_-_Close_refused")["error"]["code"]), (409, "TicketNotClosed"))),
    ("why", lambda run: starts(run.body("Response_-_Close_refused")["error"]["message"], "ServiceNow refused to close the ticket (403): ")),
    ("in ServiceNow's words", lambda run: holds(run.body("Response_-_Close_refused")["error"]["message"],
        "Operation against file 'sn_si_incident' was aborted by Business Rule 'Disallow closure with open response task^0a1b'")),
    ("and when it can be", lambda run: holds(run.body("Response_-_Close_refused")["error"]["message"], "It can be closed once whatever holds it open is done.")),
    ("no answer says closed", lambda run: idle(run, "Response_-_Closed")),
    ("nor that the close failed", lambda run: idle(run, "Response_-_Close_failed")),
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
    ("answer", lambda run: same((run.body("Response_-_Reopened")["state"], run.body("Response_-_Reopened")["created"]), ("open", False))),
    ("nothing else is called", lambda run: same(called(run), ["HTTP_-_Read_ticket", "HTTP_-_Reopen_ticket"])),
])

CLOSED = {**RECORD, "active": "false", "state": "3"}
CONTINUATION = {"sys_id": "a1b2", "number": "SIR0010050", "active": "true", "state": "10"}
WAS = {"number": "SIR0010042", "short_description": ASKED["title"], "description": "A sign-in from an unfamiliar location.", "severity": "1"}
LINK = "https://example.service-now.com/nav_to.do?uri=%2Fsn_si_incident.do%3Fsys_id%3D"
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

scenario("open with a destination: a resolved ticket found again reads as closed, so intake does not close it twice", "ticket-servicenow",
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

scenario("open: the app is asked once, with this deployment's settings, and only its six answers are passed on", "ticket-jira", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Open_ticket": ok(200, {**ISSUE, "somethingElse": "never passed on"})}, "Succeeded", [
    ("address", lambda run: same((run.sent("HTTP_-_Open_ticket")["method"], run.sent("HTTP_-_Open_ticket")["uri"]), ("POST", APP))),
    ("signed in as Jira's ticket identity, for Jira's audience", lambda run: same(
        (run.sent("HTTP_-_Open_ticket")["authentication"]["type"], run.sent("HTTP_-_Open_ticket")["authentication"]["identity"].rsplit("/", 1)[1], run.sent("HTTP_-_Open_ticket")["authentication"]["audience"]),
        ("ManagedServiceIdentity", "id-ldo-uks-dev-002", "api://00000000-0000-0000-0000-000000000001"))),
    ("the open is never sent twice", lambda run: same(run.sent("HTTP_-_Open_ticket").get("retryPolicy"), {"type": "none"})),
    ("request", lambda run: same(run.body("HTTP_-_Open_ticket"), {"correlationId": CID, "operation": "open", "ticket": ASKED, "jira": JIRA})),
    ("answer", lambda run: same(run.body("Response_-_Opened"), ISSUE)),
    ("the other step did not run", lambda run: idle(run, "HTTP_-_Tell_ticket")),
])

scenario("open: an issue already carries the correlation id, so the app made none", "ticket-jira", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Open_ticket": ok(200, {**ISSUE, "state": "closed", "created": False})}, "Succeeded", [
    ("answer", lambda run: same({key: run.body("Response_-_Opened")[key] for key in ("ticketNumber", "state", "created")}, {"ticketNumber": "SOC-7", "state": "closed", "created": False})),
])

scenario("note: sent by the step that may be tried again", "ticket-jira", ask(operation="note", ticketId="10042", note="The incident changed.\n- Status: New to Active"),
    {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "created": False})}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Tell_ticket"), {"correlationId": CID, "operation": "note", "ticketId": "10042", "note": "The incident changed.\n- Status: New to Active", "jira": JIRA})),
    ("it is tried three times at most", lambda run: same(run.sent("HTTP_-_Tell_ticket").get("retryPolicy"), {"type": "fixed", "count": 2, "interval": "PT10S"})),
    ("answer", lambda run: same(run.body("Response_-_Told"), {**ISSUE, "created": False})),
    ("the open step did not run", lambda run: idle(run, "HTTP_-_Open_ticket")),
])

scenario("close: the resolution is sent and the answer says closed", "ticket-jira", ask(operation="close", ticketId="10042", resolution="The incident was closed. Classification: TruePositive."),
    {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "state": "closed", "created": False})}, "Succeeded", [
    ("request", lambda run: same((run.body("HTTP_-_Tell_ticket")["operation"], run.body("HTTP_-_Tell_ticket")["resolution"]), ("close", "The incident was closed. Classification: TruePositive."))),
    ("answer", lambda run: same((run.body("Response_-_Told")["state"], run.body("Response_-_Told")["created"]), ("closed", False))),
])

scenario("reopen", "ticket-jira", ask(operation="reopen", ticketId="10042", note="The incident was reopened."),
    {"HTTP_-_Tell_ticket": ok(200, {**ISSUE, "created": False})}, "Succeeded", [
    ("request", lambda run: same((run.body("HTTP_-_Tell_ticket")["operation"], run.body("HTTP_-_Tell_ticket")["note"]), ("reopen", "The incident was reopened."))),
    ("answer", lambda run: same(run.body("Response_-_Told")["state"], "open")),
])

# What the app says when it will not carry out a request is an answer, and the caller is given it
# as it is. Answered 502 like an outage, a wrong ticket id sent to intake failed two runs and raised
# the failure alerts, and a close Jira's workflow refuses was asked three times over.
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

NO_ISSUE = {"error": {"code": "TicketNotFound", "message": "Jira has no issue 10042, or this app may not see it."}}
scenario("Jira has no such issue (404, TicketNotFound): passed on, and the run ends as a check that worked", "ticket-jira",
    ask(operation="note", ticketId="10042", note="x"), {"HTTP_-_Tell_ticket": refused(404, NO_ISSUE)}, "Succeeded", passed_on("Tell", 404, NO_ISSUE))

NOT_TAKEN = {"error": {"code": "InvalidRequest", "message": "ticket.title is missing."}}
scenario("an open the app does not take (400, InvalidRequest): passed on, and the run ends as a check that worked", "ticket-jira",
    ask(operation="open", ticket=ASKED), {"HTTP_-_Open_ticket": refused(400, NOT_TAKEN)}, "Succeeded", passed_on("Open", 400, NOT_TAKEN) + [
    ("no answer of success", lambda run: idle(run, "Response_-_Opened")),
])

for code, said in (("TicketNotClosed", "Jira refused to close SOC-7 (400): resolution: Resolution is required."),
                   ("NoTransition", "The workflow has no transition from where SOC-7 stands to a closed status. It offers: To Do, In Progress.")):
    scenario(f"Jira's workflow will not close the issue (409, {code}): the caller is told in Jira's words, and the run fails, since someone has to act", "ticket-jira",
        ask(operation="close", ticketId="10042"), {"HTTP_-_Tell_ticket": refused(409, {"error": {"code": code, "message": said}})}, "Failed",
        passed_on("Tell", 409, {"error": {"code": code, "message": said}}) + [
        ("the run's error", lambda run, code=code, said=said: same(run.sent("Terminate_-_Tell_not_done")["runError"], {"code": code, "message": said})),
    ])

scenario("Jira's workflow will not reopen the issue (409, TicketNotReopened): passed on, and the run fails", "ticket-jira",
    ask(operation="reopen", ticketId="10042"), {"HTTP_-_Tell_ticket": refused(409, {"error": {"code": "TicketNotReopened", "message": "Jira refused to reopen SOC-7 (400): Only the reporter may reopen."}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Tell_refused")["statusCode"], run.body("Response_-_Tell_refused")["error"]["code"]), (409, "TicketNotReopened"))),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Tell_not_done")["runError"]["code"], "TicketNotReopened")),
])

scenario("the app cannot check a token for an open (503): answered 502, the run fails, and the open is not sent again", "ticket-jira", ask(operation="open", ticket=ASKED),
    {"HTTP_-_Open_ticket": refused(503, {"error": {"code": "KeysUnavailable", "message": "Microsoft Entra ID's signing keys could not be read, so no token can be checked."}})}, "Failed", [
    ("answer", lambda run: same((run.sent("Response_-_Open_failed")["statusCode"], run.body("Response_-_Open_failed")["error"]["code"]), (502, "TicketFailed"))),
    ("what failed", lambda run: starts(run.body("Response_-_Open_failed")["error"]["message"], "HTTP_-_Open_ticket failed (503): ")),
    ("not passed on as a refusal", lambda run: idle(run, "Response_-_Open_refused")),
    ("no answer of success", lambda run: idle(run, "Response_-_Opened")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Open_failed")["runError"]["code"], "TicketFailed")),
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
    ask(operation="open", ticket=ASKED, destination="service-desk"), {"HTTP_-_Open_ticket": ok(200, ISSUE)}, "Succeeded", [
    ("request", lambda run: same(run.body("HTTP_-_Open_ticket"), {"correlationId": CID, "operation": "open", "ticket": ASKED, "jira": {**JIRA, "project": "OPS", "issueType": "Incident"}})),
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
    ("the ticket Logic App called", lambda run: same(run.sent("Workflow_-_Open_ticket")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-jira-ticket-jira")),
    ("not tried again", lambda run: same(run.sent("Workflow_-_Open_ticket").get("retryPolicy"), {"type": "none"})),
    ("ledger", lambda run: same({key: run.body("HTTP_-_Record_ticket_on_ledger")[key] for key in ("State", "TicketSystem", "TicketId", "TicketNumber")},
        {"State": "open", "TicketSystem": "jira", "TicketId": "10042", "TicketNumber": "SOC-7"})),
    ("comment", lambda run: same(run.body("HTTP_-_Comment_on_incident")["properties"]["message"].split(": ", 1)[0], "Ticket SOC-7 (jira) holds this incident")),
])

# A responder holds the claim on the incident while it waits for the ticket Logic App, and a claim
# lasts claim_stale_minutes. Asked five times of a ServiceNow that has stopped answering, one open
# ran for about an hour, long after another run could take the claim over and raise a second ticket.
scenario("with ServiceNow for new tickets: a failed open is not tried again at once either, so the run never outlasts its claim", "responder-identity", ENVELOPE, RAISED, "Succeeded", [
    ("the ticket Logic App called", lambda run: same(run.sent("Workflow_-_Open_ticket")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-ticket-servicenow")),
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
    ("the same ticket carries the incident, so nothing is written to the incident", lambda run: idle(run, "HTTP_-_Comment_new_ticket_on_incident")),
])

scenario("the incident was closed: the ticket is closed with the classification", "sync",
    changed(status="Closed", classification="TruePositive", classificationReason="SuspiciousActivity", classificationComment="Confirmed with the user"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("request", lambda run: same((run.gave("Compose_-_Request")["operation"], run.gave("Compose_-_Request")["resolution"]),
        ("close", "The incident was closed. Classification: TruePositive. Reason: SuspiciousActivity. Comment: Confirmed with the user."))),
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["State"], "closed")),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Stage"], "closed")),
    ("nothing is written to the incident", lambda run: idle(run, "HTTP_-_Comment_new_ticket_on_incident")),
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

scenario("a note is recorded whatever state the ticket is in: only a close or a reopen is checked", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD_CLOSED}, "Succeeded", [
    ("ledger", lambda run: same(run.body("HTTP_-_Record_sync_on_ledger")["State"], "open")),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Stage"], "noted")),
])

scenario("nothing the ticket shows has changed: skipped, and the ticket system is not called", "sync", changed(),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "HTTP_-_Record_nothing_to_tell": ok(204)}, "Succeeded", [
    ("no call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("row", lambda run: same((run.body("HTTP_-_Record_nothing_to_tell")[0]["Stage"], run.body("HTTP_-_Record_nothing_to_tell")[0]["Detail"]), ("skipped", "Nothing changed that the ticket shows"))),
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_told_on_ledger")),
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
    ("the ledger write updates only a row that is there", lambda run: same(run.sent("HTTP_-_Record_sync_on_ledger")["headers"]["If-Match"], "*")),
    ("row", lambda run: same((run.body("HTTP_-_Record_synced")[0]["Stage"], run.body("HTTP_-_Record_synced")[0]["Detail"]),
        ("noted", f"Alerts: 2 to 3; New alerts: 1, new entities: {len(LATE_ENTITIES)}"))),
])

scenario("only an entity arrived: a note that names it, and nothing else", "sync", late(LATE_ENTITIES[3], alerts=[], count=2),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), **TOLD}, "Succeeded", [
    ("note", lambda run: same(run.gave("Compose_-_Request")["note"], "The incident changed.\n- New URL: hxxps://bad[.]example[.]net/x")),
    ("row", lambda run: same(run.body("HTTP_-_Record_synced")[0]["Detail"], "New alerts: 0, new entities: 1")),
])

scenario("the same alerts and entities sent again, reordered and in other capitals: nothing is named", "sync", late(alerts=[], count=2),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "HTTP_-_Record_nothing_to_tell": ok(204)}, "Succeeded", [
    ("nothing to tell", lambda run: same(run.gave("Compose_-_Operation"), "none")),
    ("no call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("the ledger is not written", lambda run: idle(run, "HTTP_-_Record_told_on_ledger")),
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
    {"HTTP_-_Read_ledger_row": rows(row(**OLDER)), "HTTP_-_Record_nothing_to_tell": ok(204), "HTTP_-_Record_told_on_ledger": ok(204)}, "Succeeded", [
    ("no call", lambda run: idle(run, "Workflow_-_Ticket_servicenow")),
    ("skipped", lambda run: same(run.body("HTTP_-_Record_nothing_to_tell")[0]["Stage"], "skipped")),
    ("recorded", lambda run: same(told(run, "HTTP_-_Record_told_on_ledger"), (ALERT_KEYS, ENTITY_KEYS))),
    ("only a row that is there is written", lambda run: same(run.sent("HTTP_-_Record_told_on_ledger")["headers"]["If-Match"], "*")),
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
    ("comment id", lambda run: same(run.sent("HTTP_-_Comment_failure_on_incident")["uri"].rsplit("/", 1)[1].split("?")[0], "000000f3-2222-3333-4444-555555555555")),
], exit=True)

scenario("the ledger names a ticket system this deployment does not have: a failed row and a failed run", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**{**LEDGER, "TicketSystem": "another"})), "HTTP_-_Record_unknown_ticket_system": ok(204)}, "Failed", [
    ("row", lambda run: same((run.body("HTTP_-_Record_unknown_ticket_system")[0]["Stage"], run.body("HTTP_-_Record_unknown_ticket_system")[0]["Detail"]),
        ("failed", "The ledger names the ticket system another, which this deployment has no ticket Logic App for"))),
])

scenario("the ticket system refuses the close (409): the ledger is not marked closed, and the ticket Logic App is asked once", "sync", changed(status="Closed"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketNotClosed", "message": "ServiceNow refused to close the ticket (403): Operation Failed"}}), **EXIT}, "Failed", [
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("asked once", lambda run: same(run.sent("Workflow_-_Ticket_servicenow").get("retryPolicy"), {"type": "none"})),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (409): ")),
], exit=True)

scenario("the ticket Logic App fails (502): it is not asked again at once, so one failure is one failed run", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}}), **EXIT}, "Failed", [
    ("asked once", lambda run: same(run.sent("Workflow_-_Ticket_servicenow").get("retryPolicy"), {"type": "none"})),
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Ticket_servicenow failed (502): ")),
], exit=True)

scenario("the ledger's ticket is gone from the ticket system (409 TicketMismatch): the run fails and says so", "sync", changed(status="Active"),
    {"HTTP_-_Read_ledger_row": rows(row(**LEDGER)), "Workflow_-_Ticket_servicenow": refused(409, {"error": {"code": "TicketMismatch", "message": "No ticket carries the correlation id, as far as this identity can read"}}), **EXIT}, "Failed", [
    ("ledger untouched", lambda run: idle(run, "HTTP_-_Record_sync_on_ledger")),
    ("what failed", lambda run: holds(run.gave("Compose_-_Failure_detail"), "TicketMismatch")),
], exit=True)

# Sweep -------------------------------------------------------------------------------------------


def found(number, reason):
    return json.dumps({"correlationId": f"{number:08d}-0000-0000-0000-000000000000", "incidentNumber": number, "providerIncidentId": str(7000 + number), "severity": "High", "status": "New", "reason": reason})


scenario("two incidents found (each value sent as text): both are driven and recorded", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"name": "PrimaryResult", "rows": [[found(7, "The incident has no ticket")], [found(8, "The incident's status is Closed and its ticket was last told Active")]]}]}),
     "HTTP_-_Run_dispatcher": ok(204), "HTTP_-_Record_redriven": ok(204)}, "Succeeded", [
    ("rows", lambda run: same([(r["Stage"], r["CorrelationId"], r["IncidentNumber"], r["ProviderIncidentId"], r["Detail"]) for r in run.body("HTTP_-_Record_redriven")],
        [("redriven", "00000007-0000-0000-0000-000000000000", 7, "7007", "The incident has no ticket"),
         ("redriven", "00000008-0000-0000-0000-000000000000", 8, "7008", "The incident's status is Closed and its ticket was last told Active")])),
    ("the playbook run is asked of the incident", lambda run: same(run.sent("HTTP_-_Run_dispatcher")["uri"].split("/providers/Microsoft.SecurityInsights/")[1].split("?")[0], "incidents/00000008-0000-0000-0000-000000000000/runPlaybook")),
    ("the playbook is the dispatcher", lambda run: same(run.body("HTTP_-_Run_dispatcher")["logicAppsResourceId"].rsplit("/", 1)[1], "logic-ldo-uks-dev-dispatcher")),
    ("each row carries the time the sweep took the incidents up, not the time it was written", lambda run: same([r["TimeGenerated"] for r in run.body("HTTP_-_Record_redriven")], [run.gave("Compose_-_Taken_up_at")] * 2)),
    ("every try is kept, with how it ended", lambda run: same(sorted((d["value"]["incident"]["incidentNumber"], d["value"]["status"], d["value"]["code"]) for d in run.each("Append_to_array_variable_-_Drive")), [(7, "Succeeded", "204"), (8, "Succeeded", "204")])),
    ("none was left undriven", lambda run: same((run.gave("Filter_-_Not_driven"), run.status("HTTP_-_Record_not_driven")), ([], "not reached"))),
    ("no fault", lambda run: same((run.gave("Compose_-_Run_result"), run.status("HTTP_-_Record_failure")), ("ok", "not reached"))),
])

scenario("the query the sweep sends carries the deployment's limits, and reads the whole of the incident table", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": []}]})}, "Succeeded", [
    ("the four limits", lambda run: same([line in run.body("HTTP_-_Find_incidents")["query"] for line in ("let Lookback = 7d;", "let Grace = 20m;", "let Batch = 20;", "let RetryCap = 240m;")], [True] * 4)),
    ("a run that failed is a reason", lambda run: holds(run.body("HTTP_-_Find_incidents")["query"], "A run for the incident failed after its ticket was last told")),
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
        [("failed", "00000007-0000-0000-0000-000000000000", 7, "7007", "High", "New", "logic-ldo-uks-dev-sweep")])),
    ("saying what Sentinel answered", lambda run: starts(run.body("HTTP_-_Record_not_driven")[0]["Detail"], "The sweep could not run the dispatcher on the incident (404): ")),
    ("in Sentinel's own words", lambda run: holds(run.body("HTTP_-_Record_not_driven")[0]["Detail"], "Incident was not found")),
    ("the run's own failed row counts them and names the first", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "1 of 2 incidents could not be run through the dispatcher. The first was incident 7 (404): ")),
    ("that row is about no one incident", lambda run: same(run.body("HTTP_-_Record_failure")[0]["CorrelationId"], "")),
    ("the run's error says the same", lambda run: starts(run.sent("Terminate_-_Sweep_failed")["runError"]["message"], "1 of 2 incidents could not be run through the dispatcher.")),
])

scenario("no incident can be driven: each has its rows, and the run fails", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[found(7, "x")], [found(8, "y")]]}]}),
     "HTTP_-_Run_dispatcher": refused(403, {"error": {"code": "AuthorizationFailed"}}), "HTTP_-_Record_redriven": ok(204), "HTTP_-_Record_not_driven": ok(204), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("two redriven rows", lambda run: same(len(run.body("HTTP_-_Record_redriven")), 2)),
    ("two failed rows", lambda run: same(sorted(r["IncidentNumber"] for r in run.body("HTTP_-_Record_not_driven")), [7, 8])),
    ("the count", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "2 of 2 incidents could not be run through the dispatcher.")),
])

scenario("the redriven rows cannot be written: the run fails and names the write", "sweep", None,
    {"HTTP_-_Find_incidents": ok(200, {"tables": [{"rows": [[found(7, "x")]]}]}), "HTTP_-_Run_dispatcher": ok(204),
     "HTTP_-_Record_redriven": refused(503, {"error": {"code": "ServiceUnavailable"}}), "HTTP_-_Record_failure": ok(204)}, "Failed", [
    ("the incident was still driven", lambda run: same(run.status("HTTP_-_Run_dispatcher"), "Succeeded")),
    ("what failed", lambda run: starts(run.body("HTTP_-_Record_failure")[0]["Detail"], "Condition_-_Anything_driven failed")),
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
    ("the playbook is the dispatcher, in this tenant", lambda run: same((run.body("HTTP_-_Run_dispatcher")["logicAppsResourceId"].rsplit("/", 1)[1], bool(run.body("HTTP_-_Run_dispatcher")["tenantId"])),
        ("logic-ldo-uks-dev-dispatcher", True))),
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
NOT_CLOSED = {"error": {"code": "TicketNotClosed", "message": "ServiceNow refused to close the ticket (403): Operation against file 'sn_si_incident' was aborted by Business Rule 'Abort close with open tasks'."}}


def alert(condition="Fired", destination=None, context=None, **essentials):
    """An Azure Monitor alert as an action group sends it, in the common alert schema."""
    changed = copy.deepcopy(ALERT)
    changed["data"]["essentials"].update(monitorCondition=condition, **essentials)
    if destination is not None:
        changed["data"]["customProperties"] = {"destination": destination}
    if context is not None:
        changed["data"]["alertContext"] = context
    return changed


def waits_for(workflow, *names):
    """The steps each named step runs after, in the rendered definition. A run in which every step
    succeeds cannot show which came first, and a step in the wrong place only shows when one fails."""
    found = {}

    def walk(actions):
        for name, action in actions.items():
            found[name] = sorted(action.get("runAfter", {}))
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads((DEFINITIONS / f"{PREFIX}{workflow}.json").read_text(encoding="utf-8"))["actions"])
    return [found[name] for name in names]


def kinds(workflow):
    """Every type of action in a rendered definition."""
    found = set()

    def walk(actions):
        for action in actions.values():
            found.add(action["type"])
            walk(action.get("actions", {}))
            walk(action.get("else", {}).get("actions", {}))
            walk(action.get("default", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                walk(case.get("actions", {}))

    walk(json.loads((DEFINITIONS / f"{PREFIX}{workflow}.json").read_text(encoding="utf-8"))["actions"])
    return found


scenario("a fired alert: answered at once, then a ticket is opened for it, with alert- and the alert's own id as its correlation id", "intake", alert(), OPENED, "Succeeded", [
    ("answered at once", lambda run: same((run.sent("Response_-_Accepted")["statusCode"], run.body("Response_-_Accepted")["correlationId"]), (202, ALERT_CID))),
    ("the correlation id fits ServiceNow's field", lambda run: True if len(run.gave("Compose_-_Correlation_id")) <= 100 else "it is longer than 100 characters"),
    ("the ticket Logic App new tickets go to", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_servicenow")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-ticket-servicenow")),
    ("request", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")[key] for key in ("operation", "correlationId", "destination")},
        {"operation": "open", "correlationId": ALERT_CID, "destination": ""})),
    ("ticket", lambda run: same({key: run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"][key] for key in ("title", "severity", "summary", "sourceUrl")},
        {"title": "Azure Monitor alert: A Logic App run failed", "severity": "High", "summary": "A run of a SOAR Logic App failed.", "sourceUrl": FILTERED})),
    ("facts", lambda run: same({fact["name"]: fact["value"] for fact in run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["facts"]},
        {"Alert rule": "A Logic App run failed", "Severity": "Sev1", "Monitoring service": "Log Alerts V2", "Signal type": "Log", "Fired (UTC)": "2026-01-09T23:50:00.0000000Z",
         "Affected resources": "log-ldo-uks-dev-001", "Alert id": ALERT_ID, "Correlation id": ALERT_CID})),
    ("sections", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["sections"], [{"heading": "Affected resource ids", "lines": [WORKSPACE_ARM]}])),
    ("a failed open is asked again only after a wait that makes it safe", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_servicenow").get("retryPolicy"), ALERT_TRIES)),
    ("nothing is closed", lambda run: idle(run, "Workflow_-_Close_alert_ticket_servicenow")),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

# Sync and the sweep work from Microsoft Sentinel's incidents and the ledger, and never search a
# ticket table. A ticket intake raises has no incident, no ledger row and no incident table row, so
# however many share a table with incident tickets, neither ever meets one.
scenario("a ticket intake raises is the ticket system's alone: no ledger row, no incident row and no call to Sentinel, so sync and the sweep never meet it", "intake", alert(), OPENED, "Succeeded", [
    ("its one call is to the ticket Logic App", lambda run: same(called(run), ["Workflow_-_Open_alert_ticket_servicenow"])),
    ("nothing in it can reach the ledger, the incident table or Sentinel", lambda run: True if not kinds("intake") & {"Http", "ApiConnection", "ApiConnectionWebhook"} else f"it has {kinds('intake')}"),
])

scenario("a resolved alert: its ticket is found and closed, saying when Azure Monitor resolved it", "intake", alert("Resolved", resolvedDateTime="2026-01-10T00:00:00.0000000Z"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Close_alert_ticket_servicenow": ok(200, CLOSED)}, "Succeeded", [
    ("the ticket is found first", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["operation"], "open")),
    ("close", lambda run: same(run.body("Workflow_-_Close_alert_ticket_servicenow"),
        {"operation": "close", "correlationId": ALERT_CID, "destination": "", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "resolution": "Azure Monitor resolved the alert at 2026-01-10T00:00:00.0000000Z (UTC)."})),
    ("a failed close is asked again as the open is", lambda run: same(run.sent("Workflow_-_Close_alert_ticket_servicenow").get("retryPolicy"), ALERT_TRIES)),
    ("the close happened, so nothing more is said", lambda run: same((idle(run, "Workflow_-_Note_alert_resolved_servicenow"), idle(run, "Set_variable_-_Close_not_done")), (True, True))),
    ("no fault", lambda run: same(run.gave("Compose_-_Run_result"), "ok")),
])

# Nothing asks again for an alert once its run ends, so a close that did not happen has to be said
# where people will see it: on the ticket when the ticket system refused, and in the failed run.
scenario("a resolved alert whose ticket the ticket system will not close: the ticket is told the alert resolved, and the run fails", "intake",
    alert("Resolved", resolvedDateTime="2026-01-10T00:00:00.0000000Z"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Close_alert_ticket_servicenow": refused(409, NOT_CLOSED), "Workflow_-_Note_alert_resolved_servicenow": ok(200, FOUND)}, "Failed", [
    ("the note", lambda run: same(run.body("Workflow_-_Note_alert_resolved_servicenow"), {
        "operation": "note", "correlationId": ALERT_CID, "destination": "", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b",
        "note": "Azure Monitor resolved the alert at 2026-01-10T00:00:00.0000000Z (UTC). This ticket was left open, because the ticket system refused to close it. "
                "Close it by hand once what holds it open is dealt with. What the ticket system said: " + NOT_CLOSED["error"]["message"]})),
    ("the note is asked once", lambda run: same(run.sent("Workflow_-_Note_alert_resolved_servicenow").get("retryPolicy"), {"type": "none"})),
    ("the fault names the ticket", lambda run: starts(run.sent("Set_variable_-_Close_not_done")["value"], "Azure Monitor resolved the alert, and its ticket SIR0010042 could not be closed (409): ")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Close_alert_ticket_servicenow failed (409): ")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Run_failed")["runError"]["code"], "IntakeFailed")),
], exit=True)

scenario("a resolved alert whose close cannot be made at all: no note is tried, and the run fails", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Close_alert_ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Close_ticket failed (503)"}})}, "Failed", [
    ("no note", lambda run: idle(run, "Workflow_-_Note_alert_resolved_servicenow")),
    ("the fault", lambda run: starts(run.sent("Set_variable_-_Close_not_done")["value"], "Azure Monitor resolved the alert, and its ticket SIR0010042 could not be closed (502): ")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Close_alert_ticket_servicenow failed (502): ")),
], exit=True)

scenario("a resolved alert whose close is never answered: a 502 stands in for the answer, no note is tried, and the run fails", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Close_alert_ticket_servicenow": {"status": "TimedOut", "code": "ActionTimedOut"}}, "Failed", [
    ("no note", lambda run: idle(run, "Workflow_-_Note_alert_resolved_servicenow")),
    ("the fault", lambda run: (starts(run.sent("Set_variable_-_Close_not_done")["value"], "Azure Monitor resolved the alert, and its ticket SIR0010042 could not be closed (502): ") is True
                               and holds(run.sent("Set_variable_-_Close_not_done")["value"], "The ticket Logic App did not answer."))),
    ("failed", lambda run: same(run.gave("Compose_-_Run_result"), "failed")),
], exit=True)

scenario("a refused close whose note cannot be written either: the run still fails", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, FOUND), "Workflow_-_Close_alert_ticket_servicenow": refused(409, NOT_CLOSED),
     "Workflow_-_Note_alert_resolved_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Add_note failed (503)"}})}, "Failed", [
    ("the fault is still handed on", lambda run: starts(run.sent("Set_variable_-_Close_not_done")["value"], "Azure Monitor resolved the alert, and its ticket SIR0010042 could not be closed (409): ")),
    ("a log search alert gives no time it resolved", lambda run: starts(run.body("Workflow_-_Note_alert_resolved_servicenow")["note"], "Azure Monitor resolved the alert. This ticket was left open")),
    ("failed", lambda run: same(run.gave("Compose_-_Run_result"), "failed")),
], exit=True)

scenario("a resolved alert in Jira whose issue will not close: the note goes to Jira's ticket Logic App, under the destination's name", "intake",
    alert("Resolved", destination="service-desk"),
    {"Workflow_-_Open_alert_ticket_jira": ok(200, {**ISSUE, "created": False}),
     "Workflow_-_Close_alert_ticket_jira": refused(409, {"error": {"code": "TicketNotClosed", "message": "Jira refused to close SOC-7 (400): resolution: Resolution is required."}}),
     "Workflow_-_Note_alert_resolved_jira": ok(200, {**ISSUE, "created": False})}, "Failed", [
    ("the close names the issue", lambda run: same((run.body("Workflow_-_Close_alert_ticket_jira")["ticketId"], run.sent("Workflow_-_Close_alert_ticket_jira").get("retryPolicy")), ("10042", ALERT_TRIES))),
    ("the note", lambda run: same({key: run.body("Workflow_-_Note_alert_resolved_jira")[key] for key in ("operation", "destination", "ticketId")}, {"operation": "note", "destination": "service-desk", "ticketId": "10042"})),
    ("what Jira said is in it", lambda run: holds(run.body("Workflow_-_Note_alert_resolved_jira")["note"], "What the ticket system said: Jira refused to close SOC-7 (400): resolution: Resolution is required.")),
    ("ServiceNow is not called", lambda run: same((idle(run, "Workflow_-_Close_alert_ticket_servicenow"), idle(run, "Workflow_-_Note_alert_resolved_servicenow")), (True, True))),
    ("the fault names the issue", lambda run: starts(run.sent("Set_variable_-_Close_not_done")["value"], "Azure Monitor resolved the alert, and its ticket SOC-7 could not be closed (409): ")),
], exit=True)

scenario("an alert that resolved before it had a ticket: one is opened and closed, so there is a record", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, TICKET), "Workflow_-_Close_alert_ticket_servicenow": ok(200, CLOSED)}, "Succeeded", [
    ("closed", lambda run: same(run.body("Workflow_-_Close_alert_ticket_servicenow")["ticketId"], "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b")),
    ("a log search alert gives no time it resolved", lambda run: same(run.body("Workflow_-_Close_alert_ticket_servicenow")["resolution"], "Azure Monitor resolved the alert.")),
])

scenario("a resolved alert whose ticket is closed already: it is left as whoever closed it left it", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, CLOSED)}, "Succeeded", [
    ("no close", lambda run: idle(run, "Workflow_-_Close_alert_ticket_servicenow")),
])

scenario("an alert naming a destination: raised by the ticket Logic App of that destination's system, which is given the name", "intake", alert(destination="service-desk"),
    {"Workflow_-_Open_alert_ticket_jira": ok(200, ISSUE)}, "Succeeded", [
    ("Jira's ticket Logic App", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_jira")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-ticket-jira")),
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

scenario("a log search alert of the earlier kind: its own link is used", "intake",
    alert(monitoringService="Log Analytics", context={"LinkToSearchResults": "https://portal.azure.com/#v1/all", "LinkToFilteredSearchResultsUI": "https://portal.azure.com/#v1/filtered"}), OPENED, "Succeeded", [
    ("link", lambda run: same(run.body("Workflow_-_Open_alert_ticket_servicenow")["ticket"]["sourceUrl"], "https://portal.azure.com/#v1/filtered")),
])

scenario("with Jira for new tickets: an alert naming no destination is raised through Jira's ticket Logic App, and a failed open is never asked again at once", "jira-intake", alert(),
    {"Workflow_-_Open_alert_ticket_jira": ok(200, ISSUE)}, "Succeeded", [
    ("Jira's ticket Logic App", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_jira")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-jira-ticket-jira")),
    ("asked again only after the wait", lambda run: same(run.sent("Workflow_-_Open_alert_ticket_jira").get("retryPolicy"), ALERT_TRIES)),
])

scenario("an alert naming a destination this deployment does not have: answered, nothing is called, and the run fails, so the failure is heard of", "intake", alert(destination="nowhere"), {}, "Failed", [
    ("answered", lambda run: same(run.sent("Response_-_Accepted")["statusCode"], 202)),
    ("nothing called", lambda run: same(called(run), [])),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The alert names the destination nowhere, which this deployment does not have, so no ticket was raised")),
    ("no row and no comment", lambda run: idle(run, "HTTP_-_Record_failure")),
    ("the run's error", lambda run: same(run.sent("Terminate_-_Run_failed")["runError"]["code"], "IntakeFailed")),
], exit=True)

scenario("the ticket Logic App cannot open an alert's ticket: the run fails, and nothing is closed", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": refused(502, {"error": {"code": "TicketFailed", "message": "HTTP_-_Create_ticket failed (403)"}})}, "Failed", [
    ("no close", lambda run: idle(run, "Workflow_-_Close_alert_ticket_servicenow")),
    ("what failed", lambda run: starts(run.gave("Compose_-_Failure_detail"), "Workflow_-_Open_alert_ticket_servicenow failed (502): ")),
], exit=True)

scenario("the ticket Logic App answers without a ticket id: the run fails, with nothing to close", "intake", alert("Resolved"),
    {"Workflow_-_Open_alert_ticket_servicenow": ok(200, {**TICKET, "ticketId": ""})}, "Failed", [
    ("no close", lambda run: idle(run, "Workflow_-_Close_alert_ticket_servicenow")),
    ("what failed", lambda run: same(run.gave("Compose_-_Failure_detail"), "The ticket Logic App answered without a ticket id, so the alert's ticket cannot be found again")),
], exit=True)

scenario("a ticket request naming no destination: passed as it came to the ticket Logic App new tickets go to, and answered with what that said", "intake", REQUEST,
    {"Workflow_-_Ticket_servicenow": ok(200, TICKET)}, "Succeeded", [
    ("passed as it came", lambda run: same(run.body("Workflow_-_Ticket_servicenow"), REQUEST)),
    ("the ticket Logic App new tickets go to", lambda run: same(run.sent("Workflow_-_Ticket_servicenow")["host"]["workflow"]["id"].rsplit("/", 1)[1], "logic-ldo-uks-dev-ticket-servicenow")),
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
refusal("a note that is not text", "ticket-servicenow", {"operation": "note", "correlationId": "change-4471", "ticketId": "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b", "note": {"text": "x"}})
refusal("an envelope with no row version", "responder-identity", {key: value for key, value in ENVELOPE.items() if key != "ledgerEtag"})
refusal("an envelope with an empty row version", "responder-identity", {**ENVELOPE, "ledgerEtag": ""})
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


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--ldo-go", default="ldo-go", help="the ldo-go to run (default: the one on PATH)")
    parser.add_argument("--only", default="", help="run only the scenarios whose workflow or title holds this text")
    arguments = parser.parse_args()
    if not DEFINITIONS.is_dir():
        sys.exit("No rendered definitions: run scripts/render_definitions.py first")

    failed = skipped = passed = 0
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
            values = json.loads((PARAMETERS / f"{PREFIX}{case['workflow']}.json").read_text(encoding="utf-8")) | case["parameters"]
            steps, said, _ = evaluate(arguments.ldo_go, work, definition, case["trigger"], values, responses(definition) | case["mocks"])
            run = Run(steps, said)
            problems = []
            if f"the run {case['expect']}" not in said:
                problems.append(f"expected the run to have {case['expect']}; it said: {said}")
            problems.extend(contract_problems(case, run))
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
    if skipped:
        print("Skipped scenarios run a failure exit, which reads steps in branches the run did not take; this ldo-go stops on such a read.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
