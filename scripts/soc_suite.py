#!/usr/bin/env python3
"""Prove everything a deployed SOAR is built to do, against the real ticket system.

`just e2e` proves one thing: an incident's ticket opens and closes. This runs every behaviour the
SOAR has, each on a test incident of its own and all at the same time, and says which held. Each
scenario raises and closes real tickets in the ticket system the SOAR uses.

  soc_suite.py [--only NAME ...] [--skip NAME ...] [--timeout-minutes 30] [--no-ticket-system]
  soc_suite.py --list

The scenarios:

  open-close       a ticket opens for an incident and closes with it, and one ticket holds it
  no-description   an incident with no description still gets a ticket
  confidential     an incident for the purview responder is raised as confidential, and its rows say so
  route-<key>      each other responder takes an incident labelled route:<key>
  skipped          an incident labelled route:skipped gets no ticket, and a comment and a row that say
                   so; run again it stays as it is; with the label taken off, it gets its ticket
  severity         a change of severity is noted on the ticket, and the ticket's own severity is left alone
  owner            a change of owner is noted on the ticket
  reopen           a reopened incident reopens its ticket, or is carried on in a new one
  closed-by-hand   a ticket someone closed while the incident is open is carried on at the next change
  held-close       a close the ticket system refuses is held, noted once, and goes through once it can
  deleted          the ticket of a deleted incident is told once, by the sweep
  again            the dispatcher run again on an incident raises no second ticket
  alert            an Azure Monitor alert raises a ticket through intake, and a resolved one is noted
  rehearsal-<key>  each rehearsal rule the workspace has (stacks/02-content, rehearsal_rules)

A whole run takes about 40 minutes and raises about 28 tickets, each closed again but the deleted
incident's, which the suite closes by hand when it can. Two scenarios set the pace: held-close and
deleted wait out the sweep's own waiting period (sweep.grace_minutes, 20 by default) before they run
the sweep, since the sweep leaves an incident alone for that long after its last change.

A scenario that needs something that is not there is not run, and the summary says what it needed.
Given the ticket system's administrator sign-in, the scenarios also read each ticket in the ticket
system itself, to check what the SOAR's own answers cannot show:

  ServiceNow   SERVICENOW_INSTANCE_URL and SERVICENOW_PASSWORD (SERVICENOW_USERNAME, default admin),
               or ldo's SNOW_INSTANCE_URL, SNOW_INSTANCE_USERNAME and SNOW_INSTANCE_PASSWORD
  Jira         JIRA_SITE_URL, JIRA_EMAIL and JIRA_API_TOKEN (or JIRA_INSTANCE and JIRA_TOKEN)

Without them the scenarios still run, on what Microsoft Sentinel, the Logic Apps' runs and
SocIncidents_CL show, and closed-by-hand and held-close, which have to act in the ticket system,
are not run. Nothing is ever asked for at a prompt, and no sign-in is printed.

It acts as whoever the Azure CLI is signed in as, which needs Microsoft Sentinel Contributor on the
workspace, Logic App Contributor on the SOAR's resource group (to run the sweep now), and for the
alert scenario Monitoring Contributor on the platform's. Exits 1 if any scenario failed.

The recipe is `just suite`. --environment is the Terraform workspace (default: TF_WORKSPACE, else dev).
"""

import argparse
import base64
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# The two scripts beside this one, wherever it is run from.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import servicenow_setup
import soc_live
from soc_live import Failed, Skipped

# How the comment on an incident no ticket is raised for begins, and how its row's Detail does.
NO_TICKET_COMMENT = "No ticket is raised for this incident, by design"
NO_TICKET_ROW = "No ticket is raised for the incident, by design"

# A ticket the suite may close by hand has one of these in its title: nothing else is touched.
TEST_TITLES = (soc_live.TEST_MARK, "Rehearsal (", "Azure Monitor alert")
SERVICENOW_SECURITY_INCIDENT = "sn_si_incident"
SERVICENOW_RESPONSE_TASK = "sn_si_task"
# ServiceNow's own values, on a stock instance: a response task that is open, and closed complete.
TASK_OPEN, TASK_CLOSED, TICKET_CLOSED = "10", "3", "3"


class ServiceNowDesk:
    """A ServiceNow instance's tickets, read and changed as its administrator."""

    system = "servicenow"

    def __init__(self, instance):
        self.instance = instance
        self.host = urllib.parse.urlsplit(instance.base).netloc.lower()

    def call(self, method, path, query=None, body=None):
        try:
            return self.instance.call(method, path, query, body)
        except servicenow_setup.Refused as refused:
            raise Failed(f"ServiceNow: {refused}") from refused

    def find(self, table, query, fields):
        found = self.call("GET", f"/api/now/table/{table}", {"sysparm_query": query, "sysparm_fields": fields, "sysparm_limit": "1"})
        return found[0] if found else None

    def record(self, number):
        if not servicenow_setup.TICKET_NUMBER.match(number or ""):
            raise Failed(f"{number!r} is not a ServiceNow ticket number.")
        found = self.find("task", f"number={number}", "sys_id,number,active,short_description,description,correlation_id,sys_class_name")
        if not found:
            raise Failed(f"ServiceNow has no ticket {number}.")
        return found

    def ticket(self, number):
        record = self.record(number)
        own = self.find(record["sys_class_name"], f"sys_id={record['sys_id']}", "severity") or {}
        return {
            "number": record["number"],
            "state": "open" if str(record.get("active")).lower() == "true" else "closed",
            "title": record.get("short_description") or "",
            "description": record.get("description") or "",
            "severity": own.get("severity"),
        }

    def tickets_for(self, correlation_id):
        soc_live.check_correlation(correlation_id)
        found = self.call(
            "GET", "/api/now/table/task",
            {"sysparm_query": f"correlation_id={correlation_id}^ORDERBYsys_created_on", "sysparm_fields": "number", "sysparm_limit": "20"},
        )
        return [record["number"] for record in found or []]

    def notes(self, number):
        record = self.record(number)
        found = self.call(
            "GET", "/api/now/table/sys_journal_field",
            {
                "sysparm_query": f"element_id={record['sys_id']}^element=work_notes^ORDERBYDESCsys_created_on",
                "sysparm_fields": "value",
                "sysparm_limit": "30",
            },
        )
        return [note.get("value") or "" for note in found or []]

    def close_by_hand(self, number, note):
        record = self.record(number)
        mine(record.get("short_description"), number)
        if record["sys_class_name"] != SERVICENOW_SECURITY_INCIDENT:
            raise Skipped(f"ticket {number} is in {record['sys_class_name']}, and the suite closes by hand only in {SERVICENOW_SECURITY_INCIDENT}")
        self.call(
            "PATCH", f"/api/now/table/{SERVICENOW_SECURITY_INCIDENT}/{record['sys_id']}",
            body={"state": TICKET_CLOSED, "close_notes": note, "work_notes": note},
        )
        if self.ticket(number)["state"] != "closed":
            raise Failed(f"ServiceNow took the close of ticket {number} by hand and left it open.")

    # Why no ticket here can be held open against a close, or None when one can.
    cannot_hold = None

    def hold(self, number):
        """Gives the ticket an open response task, which ServiceNow will not close a security incident past."""
        record = self.record(number)
        mine(record.get("short_description"), number)
        if record["sys_class_name"] != SERVICENOW_SECURITY_INCIDENT:
            raise Skipped(f"ticket {number} is in {record['sys_class_name']}: only a security incident is held open by a response task")
        made = self.call(
            "POST", f"/api/now/table/{SERVICENOW_RESPONSE_TASK}",
            body={"parent": record["sys_id"], "short_description": f"{soc_live.TEST_MARK}: a response task that holds its ticket open", "state": TASK_OPEN},
        )
        return made["sys_id"]

    def release(self, held):
        self.call("PATCH", f"/api/now/table/{SERVICENOW_RESPONSE_TASK}/{held}", body={"state": TASK_CLOSED, "close_notes": "Closed by the suite."})


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so a sign-in is never sent on to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise Failed(f"Jira answered with a redirect to {urllib.parse.urlsplit(newurl).netloc or 'another address'}, which is not followed with a sign-in.")


class JiraDesk:
    """A Jira Cloud site's issues, read and changed with an API token."""

    system = "jira"

    def __init__(self, site, email, token, opener=None):
        parts = urllib.parse.urlsplit(site.strip().rstrip("/"))
        if parts.scheme != "https" or not parts.netloc or parts.path not in ("", "/"):
            raise Failed("The Jira site has to be an https address with nothing after the host, such as https://example.atlassian.net.")
        self.base = f"https://{parts.netloc}"
        self.host = parts.netloc.lower()
        self.authorisation = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
        self.opener = opener or urllib.request.build_opener(NoRedirects)

    def call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(f"{self.base}{path}", data=data, method=method)
        request.add_header("Authorization", self.authorisation)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=60) as response:
                text = response.read().decode("utf-8")
                return json.loads(text) if text.strip() else {}
        except urllib.error.HTTPError as error:
            error.close()
            raise Failed(f"Jira refused {method} {path.split('?')[0]} with HTTP {error.code}.", status=error.code) from error
        except urllib.error.URLError as error:
            raise Failed(f"Jira could not be reached at {self.base}: {error.reason}") from error

    def key(self, number):
        if not re.match(r"^[A-Z][A-Z0-9_]+-[0-9]+$", number or ""):
            raise Failed(f"{number!r} is not a Jira issue key.")
        return number

    def ticket(self, number):
        fields = self.call("GET", f"/rest/api/3/issue/{self.key(number)}?fields=summary,status,priority,description")["fields"]
        done = ((fields.get("status") or {}).get("statusCategory") or {}).get("key") == "done"
        return {
            "number": number,
            "state": "closed" if done else "open",
            "title": fields.get("summary") or "",
            "description": plain(fields.get("description")),
            "severity": (fields.get("priority") or {}).get("name"),
        }

    def tickets_for(self, correlation_id):
        soc_live.check_correlation(correlation_id)
        found = self.call("POST", "/rest/api/3/search/jql", {"jql": f'socCorrelationId = "{correlation_id}" ORDER BY created ASC', "fields": ["summary"], "maxResults": 20})
        return [issue["key"] for issue in found.get("issues") or []]

    def notes(self, number):
        found = self.call("GET", f"/rest/api/3/issue/{self.key(number)}/comment?orderBy=-created&maxResults=30")
        return [plain(comment.get("body")) for comment in found.get("comments") or []]

    def close_by_hand(self, number, note):
        mine(self.ticket(number)["title"], number)
        ways = self.call("GET", f"/rest/api/3/issue/{self.key(number)}/transitions").get("transitions") or []
        closing = [way for way in ways if ((way.get("to") or {}).get("statusCategory") or {}).get("key") == "done"]
        if not closing:
            raise Skipped(f"issue {number}'s workflow offers no way to a done status from where it stands")
        self.call("POST", f"/rest/api/3/issue/{number}/comment", {"body": {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": note}]}]}})
        self.call("POST", f"/rest/api/3/issue/{number}/transitions", {"transition": {"id": closing[0]["id"]}})
        if self.ticket(number)["state"] != "closed":
            raise Failed(f"Jira took the close of issue {number} by hand and left it open.")

    cannot_hold = "nothing the suite can add to a Jira issue makes Jira refuse to close it: that is the site's own workflow"

    def hold(self, number):
        raise Skipped(self.cannot_hold)

    def release(self, held):
        return None


def plain(document):
    """The text of an Atlassian document, which is how Jira holds a description and a comment."""
    if isinstance(document, str):
        return document
    if isinstance(document, list):
        return "\n".join(part for part in (plain(item) for item in document) if part)
    if isinstance(document, dict):
        if document.get("type") == "text":
            return document.get("text") or ""
        return plain(document.get("content") or [])
    return ""


def mine(title, number):
    """Stops unless the ticket is one a test raised: the suite changes no other ticket by hand."""
    if not any(mark in (title or "") for mark in TEST_TITLES):
        raise Failed(f"Ticket {number} is not a test's ticket (its title names no test), so it is left alone.")


def desk_for(system, environ, enabled=True):
    """The ticket system as its administrator, and why not when there is none. Nothing is asked for."""
    if not enabled:
        return None, "the ticket system itself was left out (--no-ticket-system)"
    if system == "servicenow":
        url = environ.get("SERVICENOW_INSTANCE_URL") or environ.get("TF_VAR_servicenow_instance_url") or environ.get("SNOW_INSTANCE_URL")
        if not url:
            return None, "SERVICENOW_INSTANCE_URL is not set, so tickets are not read in ServiceNow itself"
        if environ.get("SERVICENOW_PASSWORD"):
            username, password = environ.get("SERVICENOW_USERNAME") or "admin", environ["SERVICENOW_PASSWORD"]
        elif environ.get("SNOW_INSTANCE_PASSWORD") and servicenow_setup.same_instance(environ.get("SNOW_INSTANCE_URL", ""), url):
            username, password = environ.get("SNOW_INSTANCE_USERNAME") or "admin", environ["SNOW_INSTANCE_PASSWORD"]
        else:
            return None, "SERVICENOW_PASSWORD is not set, so tickets are not read in ServiceNow itself"
        address = servicenow_setup.instance_address(url)
        parts = urllib.parse.urlsplit(address)
        if parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/") or parts.query or parts.fragment:
            return None, "SERVICENOW_INSTANCE_URL is not the https address of an instance alone, so no sign-in is sent to it"
        return ServiceNowDesk(servicenow_setup.Instance(address, username, password)), ""
    if system == "jira":
        site = environ.get("JIRA_SITE_URL") or environ.get("JIRA_INSTANCE")
        email = environ.get("JIRA_EMAIL")
        token = environ.get("JIRA_API_TOKEN") or environ.get("JIRA_TOKEN")
        if not (site and email and token):
            return None, "JIRA_SITE_URL, JIRA_EMAIL and JIRA_API_TOKEN are not all set, so issues are not read in Jira itself"
        return JiraDesk(site if "://" in site else f"https://{site}", email, token), ""
    return None, f"the suite does not know the ticket system {system}"


def ticket_system(workflows):
    """The ticket system the SOAR raises tickets in, from the ticket Logic App it has."""
    found = sorted(name[len("ticket-"):] for name in workflows if name.startswith("ticket-"))
    if len(found) != 1:
        raise Failed(f"The SOAR should have one ticket Logic App, and has {len(found)}: {', '.join(found) or 'none'}.")
    return found[0]


class Bench:
    """What every scenario works with: the environment, the ticket system if it can be reached, and
    how long to wait."""

    def __init__(self, sentinel, desk, why_no_desk, minutes, sleep=None, rules=None):
        self.sentinel = sentinel
        self.desk = desk
        self.why_no_desk = why_no_desk
        self.minutes = minutes
        self.sleep = sleep
        self.rules = rules or {}

    def need_desk(self):
        if self.desk is None:
            raise Skipped(f"it has to act in the ticket system, and {self.why_no_desk}")
        return self.desk

    def wait(self, check, what):
        return soc_live.wait_for(check, self.minutes, what, sleep=self.sleep)


class Case:
    """One scenario's run: how it says things, the incident it raised, and what to undo at the end."""

    def __init__(self, say):
        self.say = say
        self.incident = None
        self.undo = []


def expect(condition, message):
    if not condition:
        raise Failed(message)


def raised(bench, case, name, severity="Low", responder=None, description=soc_live.TEST_DESCRIPTION):
    """A test incident of the scenario's own, and its ticket once that is open."""
    title = f"{soc_live.TEST_MARK} of the ticket automation: {name}"
    case.incident = bench.sentinel.raise_incident(title, description, severity, responder)
    number = case.incident["properties"].get("incidentNumber")
    case.say(f"Raised incident {number} ({severity}{', labelled route:' + responder if responder else ''}).")
    ticket = soc_live.follow_open(bench.sentinel, case.incident, bench.minutes, case.say, bench.sleep)
    if bench.desk is not None:
        # The sign-in in the environment has to be for the ticket system this SOAR raises tickets in:
        # nothing is read or changed anywhere else.
        there = urllib.parse.urlsplit(ticket.get("url") or "").netloc.lower()
        expect(there == bench.desk.host, f"The SOAR raised its ticket at {there or 'no address'}, and the sign-in in the environment is for {bench.desk.host}: the two have to be the same ticket system.")
    return case.incident, ticket


def changed(bench, case, changes, verb, what):
    """Writes a change to the scenario's incident and waits for its ticket to be told."""
    incident = case.incident
    before = {run["id"] for run in bench.sentinel.runs(incident["name"])}
    bench.sentinel.update_incident(incident, changes, verb)
    case.say(f"Changed incident {incident['properties'].get('incidentNumber')}: {what}. Waiting for the ticket to be told...")
    return bench.wait(lambda: soc_live.told(bench.sentinel, incident, before, f"of {what}"), f"the ticket to be told of {what}")


def finished(bench, case):
    """Closes the scenario's incident and waits for its ticket to close."""
    close = argparse.Namespace(classification="BenignPositive", reason=None, comment="Closed by the suite: a test incident.")
    before = soc_live.do_close(bench.sentinel, case.incident, close, case.say)
    soc_live.follow_close(bench.sentinel, case.incident, before, bench.minutes, case.say, bench.sleep)


def rows_with(bench, case, stages):
    number = case.incident["properties"].get("incidentNumber")
    case.say(f"Waiting for incident {number}'s rows in SocIncidents_CL ({', '.join(stages)})...")
    return bench.wait(
        lambda: soc_live.recorded(bench.sentinel, case.incident, stages),
        f"incident {number}'s {' and '.join(stages)} rows",
    )


def carried_by(bench, case):
    """The ticket the incident's comments say holds it now."""
    ticket = soc_live.ticket_from(bench.sentinel.comments(case.incident))
    expect(ticket, "No comment on the incident names a ticket.")
    return ticket


def state_of(bench, number, wanted, why):
    """Checks the ticket's state in the ticket system itself, when that can be reached."""
    if bench.desk is None:
        return
    found = bench.desk.ticket(number)["state"]
    expect(found == wanted, f"Ticket {number} is {found} in {bench.desk.system}, and should be {wanted}: {why}.")


def notes_holding(bench, number, text):
    """How many of the ticket's notes hold the text, or None when the ticket system cannot be read."""
    if bench.desk is None:
        return None
    return len([note for note in bench.desk.notes(number) if text in note])


def noted_with(bench, number, text, why):
    found = notes_holding(bench, number, text)
    expect(found is None or found > 0, f'No note on ticket {number} holds "{text}": {why}.')


def noted_once(bench, number, text, why):
    found = notes_holding(bench, number, text)
    expect(found is None or found == 1, f'{found} notes on ticket {number} hold "{text}": {why}.')


def wait_out(bench, case, minutes, since, why):
    """Waits until the sweep's waiting period, and a minute more, has passed since a reading of the clock."""
    seconds = (minutes + 1) * 60
    left = seconds - (time.monotonic() - since)
    if left <= 0:
        return
    case.say(f"{why} Waiting {max(1, round(left / 60))} more minutes...")
    soc_live.wait_for(lambda: True if time.monotonic() - since >= seconds else None, minutes + 2, "the sweep's waiting period to pass", sleep=bench.sleep, every=30)


def run_again(bench, case, why):
    """Runs the dispatcher on the scenario's incident, as an operator would with "Run playbook", and
    waits for it and the sync run it starts to finish."""
    sentinel, incident = bench.sentinel, case.incident
    before = {run["id"] for run in sentinel.runs(incident["name"])}
    sentinel.run_dispatcher(incident)
    case.say(f"Ran the dispatcher on the incident {why}. Waiting for it to finish...")

    def ran():
        runs = [run for run in sentinel.runs(incident["name"]) if run["id"] not in before]
        if soc_live.broken(runs):
            raise Failed(f"{soc_live.describe(soc_live.broken(runs)[0])}, when the dispatcher was run {why}.")
        started = {run["workflow"] for run in runs}
        if {"dispatcher", "sync"} <= started and all(run["status"] in soc_live.FINAL for run in runs):
            return runs
        return None

    return bench.wait(ran, f"the dispatcher's run {why}")


def confidential_values(rows, stage):
    return [row.get("Confidential") for row in rows if row.get("Stage") == stage]


def open_close(bench, case):
    incident, ticket = raised(bench, case, "a ticket opens and closes")
    number = ticket["number"]
    state_of(bench, number, "open", "its incident is open")
    if bench.desk:
        held = bench.desk.tickets_for(incident["name"])
        expect(held == [number], f"{len(held)} tickets carry the incident's correlation id ({', '.join(held) or 'none'}); one incident has one ticket, {number}.")
    finished(bench, case)
    state_of(bench, number, "closed", "its incident is closed")
    for row in rows_with(bench, case, ("opened", "closed")):
        value, stage = row.get("Confidential"), row.get("Stage")
        # The rows that say a ticket was opened and closed must say false; no row may say anything else.
        if value is False or (value is None and stage not in ("opened", "closed")):
            continue
        raise Failed(f"The {stage} row of an ordinary incident holds {value!r} in Confidential: it should hold false, as a true or false and never as text.")
    return f"incident {incident['properties'].get('incidentNumber')} opened ticket {number} and closed it"


def no_description(bench, case):
    incident, ticket = raised(bench, case, "an incident with no description", severity="Informational", description=None)
    if bench.desk:
        expect(bench.desk.ticket(ticket["number"])["description"].strip(), f"Ticket {ticket['number']} has no description at all.")
    finished(bench, case)
    return f"incident {incident['properties'].get('incidentNumber')}, with no description, opened ticket {ticket['number']} and closed it"


def confidential(bench, case):
    if "responder-purview" not in bench.sentinel.workflows_by_name():
        raise Skipped("this SOAR has no purview responder")
    incident, ticket = raised(bench, case, "a confidential incident", responder="purview")
    soc_live.check_route(bench.sentinel, incident, "purview")
    if bench.desk:
        title = bench.desk.ticket(ticket["number"])["title"]
        expect(title.startswith("Confidential"), f'Ticket {ticket["number"]}\'s title does not start "Confidential": "{title[:60]}".')
    finished(bench, case)
    rows = rows_with(bench, case, ("dispatched", "opened", "closed"))
    expect(True in confidential_values(rows, "dispatched"), "No dispatched row says the incident is confidential.")
    for stage in ("opened", "closed"):
        values = confidential_values(rows, stage)
        expect(all(value is True for value in values), f"A {stage} row of a confidential incident holds {values!r} in Confidential, and should hold true.")
    return f"incident {incident['properties'].get('incidentNumber')} was raised as confidential in ticket {ticket['number']}, and its rows say so"


def route(responder):
    def scenario(bench, case):
        incident, ticket = raised(bench, case, f"the {responder} responder", responder=responder)
        soc_live.check_route(bench.sentinel, incident, responder)
        finished(bench, case)
        return f"incident {incident['properties'].get('incidentNumber')} went to responder-{responder}, opened ticket {ticket['number']} and closed it"
    return scenario


def by_design(rows):
    """The rows that say no ticket is raised for an incident by design: sync writes skipped rows too,
    for a change a ticket does not show, and names itself as their responder."""
    return [row for row in rows if row.get("Stage") == "skipped" and row.get("Responder") == "skipped"]


def skipped(bench, case):
    """An incident no ticket is raised for, by design. A label is the one way a test incident can be
    one: it has no alerts, so no product of its own to be on the list of those that are skipped."""
    sentinel = bench.sentinel
    if "skipped" not in sentinel.workflows_by_name():
        raise Skipped("this SOAR has no skipped Logic App")
    title = f"{soc_live.TEST_MARK} of the ticket automation: no ticket, by design"
    case.incident = incident = sentinel.raise_incident(title, soc_live.TEST_DESCRIPTION, "Low", "skipped")
    number = incident["properties"].get("incidentNumber")
    case.say(f"Raised incident {number} (Low, labelled route:skipped). Waiting for it to be left without a ticket...")

    def ticketing(runs):
        return sorted({run["workflow"] for run in runs if run["workflow"].startswith(("responder-", "ticket-"))})

    def left():
        runs = sentinel.runs(incident["name"])
        if soc_live.broken(runs):
            raise Failed(f"{soc_live.describe(soc_live.broken(runs)[0])}, so the incident was not left as designed.")
        if ticketing(runs):
            raise Failed(f"{' and '.join(ticketing(runs))} ran for incident {number}, which carries the label route:skipped: no ticket is raised for it.")
        if {"dispatcher", "skipped"} <= {run["workflow"] for run in runs} and all(run["status"] in soc_live.FINAL for run in runs):
            return runs
        return None

    first = bench.wait(left, f"incident {number} to be left without a ticket")
    comments = sentinel.comments(incident)
    expect(soc_live.ticket_from(comments) is None, f"A comment on incident {number} names a ticket, and none should have been raised.")
    said = [comment for comment in comments if comment["message"].startswith(NO_TICKET_COMMENT)]
    expect(len(said) == 1, f"{len(said)} comments on incident {number} say no ticket is raised for it by design: there should be one, for whoever works the incident.")
    expect("route:skipped" in said[0]["message"], f"The comment on incident {number} does not say why no ticket is raised: it should name the label route:skipped.")
    if bench.desk:
        held = bench.desk.tickets_for(incident["name"])
        expect(not held, f"{len(held)} tickets carry incident {number}'s correlation id, and none should have been raised: {', '.join(held)}.")
    rows = rows_with(bench, case, ("dispatched", "skipped"))
    recorded = by_design(rows)
    expect(len(recorded) == 1, f"SocIncidents_CL has {len(recorded)} rows that say no ticket is raised for incident {number} by design, and should have one.")
    detail = recorded[0].get("Detail") or ""
    expect(detail.startswith(NO_TICKET_ROW) and "route:skipped" in detail, f'The row\'s detail is "{detail}": it should start "{NO_TICKET_ROW}" and name the label route:skipped.')
    expect(not [row for row in rows if row.get("Stage") == "opened"], f"SocIncidents_CL has an opened row for incident {number}, and no ticket should have been raised.")

    # Run again, it is left as it is: nothing is called, no second comment, and a row says so.
    seen = {run["id"] for run in first}
    sentinel.run_dispatcher(incident)
    case.say(f"Ran the dispatcher on incident {number} a second time. Waiting for it to say the incident is still left...")

    def left_again():
        runs = [run for run in sentinel.runs(incident["name"]) if run["id"] not in seen]
        if soc_live.broken(runs):
            raise Failed(f"{soc_live.describe(soc_live.broken(runs)[0])}, when the dispatcher was run a second time.")
        found = soc_live.recorded(sentinel, incident, ("skipped",))
        if runs and all(run["status"] in soc_live.FINAL for run in runs) and found and len(by_design(found)) > 1:
            return runs, found
        return None

    again, rows = bench.wait(left_again, f"the row that says incident {number} is still left without a ticket")
    others = sorted({run["workflow"] for run in again} - {"dispatcher"})
    expect(not others, f"{' and '.join(others)} ran when the dispatcher was run a second time: an incident already left without a ticket is recorded by the dispatcher alone.")
    expect("as recorded before" in (by_design(rows)[-1].get("Detail") or ""), "The second row does not say the incident was left without a ticket before.")
    said = [comment for comment in sentinel.comments(incident) if comment["message"].startswith(NO_TICKET_COMMENT)]
    expect(len(said) == 1, f"{len(said)} comments on incident {number} say no ticket is raised for it, after the dispatcher ran again: there should still be one.")
    expect((sentinel.read_incident(incident)["properties"].get("status")) == "New", f"Incident {number} is no longer New: leaving it without a ticket must not change it.")

    # With the label gone it is an incident like any other, and the next change to it raises its ticket.
    sentinel.update_incident(incident, {"labels": [], "severity": "Medium"}, "take the label off")
    case.say(f"Took the label off incident {number} and changed its severity, Low to Medium. Its ticket should be raised now.")
    ticket = soc_live.follow_open(sentinel, incident, bench.minutes, case.say, bench.sleep)
    comments = sentinel.comments(incident)
    said = [comment for comment in comments if comment["message"].startswith(NO_TICKET_COMMENT)]
    expect(not said, f"Incident {number} still carries the comment that no ticket is raised for it, beside the one that names ticket {ticket['number']}: the second replaces the first.")
    if bench.desk:
        held = bench.desk.tickets_for(incident["name"])
        expect(held == [ticket["number"]], f"{len(held)} tickets carry incident {number}'s correlation id, and there should be one: {', '.join(held)}.")
    rows = rows_with(bench, case, ("opened",))
    opens = [row for row in rows if row.get("Stage") == "opened"]
    expect(len(opens) == 1, f"SocIncidents_CL has {len(opens)} opened rows for incident {number}, and should have one.")
    expect(opens[0].get("Decision") == "resume", f"The opened row's decision is {opens[0].get('Decision')}: an incident left without a ticket is carried on from where it was left, which is resume.")
    finished(bench, case)
    return f"incident {number} was left without a ticket, with a comment and a row that say why, stayed so when run again, and got ticket {ticket['number']} once its label was gone"


def severity(bench, case):
    _, ticket = raised(bench, case, "a change of severity")
    number = ticket["number"]
    before = bench.desk.ticket(number)["severity"] if bench.desk else None
    changed(bench, case, {"severity": "High"}, "change the severity of", "its severity, Low to High")
    rows_with(bench, case, ("opened", "noted"))
    noted_with(bench, number, "Severity: Low to High", "a change of severity is told in a note")
    if bench.desk:
        after = bench.desk.ticket(number)["severity"]
        expect(after == before, f"Ticket {number}'s severity field went from {before} to {after}: it is set when the ticket is raised and never written again.")
    finished(bench, case)
    return f"ticket {number} was told of the new severity in a note, and its own severity was left alone"


def owner(bench, case):
    try:
        person = bench.sentinel.azure.signed_in_user()
    except Failed as failed:
        raise Skipped("it gives the incident to whoever is signed in to the Azure CLI, which has to be a person") from failed
    incident, ticket = raised(bench, case, "a change of owner")
    changed(bench, case, {"owner": person}, "change the owner of", "its owner")
    rows_with(bench, case, ("opened", "noted"))
    noted_with(bench, ticket["number"], "Owner: nobody to ", "a change of owner is told in a note")
    finished(bench, case)
    return f"ticket {ticket['number']} was told of incident {incident['properties'].get('incidentNumber')}'s new owner"


def reopen(bench, case):
    incident, first = raised(bench, case, "a reopened incident")
    finished(bench, case)
    state_of(bench, first["number"], "closed", "its incident is closed")
    changed(bench, case, {"status": "Active"}, "reopen", "being reopened")
    now = carried_by(bench, case)
    state_of(bench, now["number"], "open", "its incident was reopened")
    if now["number"] != first["number"]:
        state_of(bench, first["number"], "closed", "the incident was carried on in another ticket")
        how = f"was carried on in ticket {now['number']}, since {first['number']} could not be reopened"
    else:
        how = f"reopened ticket {first['number']}"
    finished(bench, case)
    state_of(bench, now["number"], "closed", "its incident is closed again")
    return f"incident {incident['properties'].get('incidentNumber')} {how}, and closing it again closed that ticket"


def closed_by_hand(bench, case):
    desk = bench.need_desk()
    incident, first = raised(bench, case, "a ticket closed by hand")
    desk.close_by_hand(first["number"], "Closed by hand by the suite, while its incident is still open.")
    case.say(f"Closed ticket {first['number']} by hand in {desk.system}, with its incident still open.")
    changed(bench, case, {"severity": "Medium"}, "change the severity of", "its severity, Low to Medium")
    now = carried_by(bench, case)
    state_of(bench, now["number"], "open", "its incident is open and has just changed")
    if now["number"] != first["number"]:
        state_of(bench, first["number"], "closed", "the incident was carried on in another ticket")
        how = f"was carried on in ticket {now['number']}"
    else:
        how = f"reopened ticket {first['number']}"
    finished(bench, case)
    state_of(bench, now["number"], "closed", "its incident is closed")
    return f"incident {incident['properties'].get('incidentNumber')} {how} after {first['number']} was closed by hand"


HELD_NOTE = "this ticket could not be closed with it"


def held_close(bench, case):
    desk = bench.need_desk()
    # Asked before anything is raised, so a scenario that cannot run leaves no incident or ticket behind.
    if desk.cannot_hold:
        raise Skipped(desk.cannot_hold)
    sentinel = bench.sentinel
    incident, ticket = raised(bench, case, "a close the ticket system holds")
    number = ticket["number"]
    grace = sentinel.sweep_grace_minutes()
    try:
        held = desk.hold(number)
    except Skipped:
        # This ticket cannot be held open. Its incident is closed like any other, and its ticket with it.
        close = argparse.Namespace(classification="BenignPositive", reason=None, comment="Closed by the suite: a test incident.")
        soc_live.follow_close(sentinel, incident, soc_live.do_close(sentinel, incident, close, case.say), bench.minutes, case.say, bench.sleep)
        raise
    case.undo.append(lambda: desk.release(held))
    case.say(f"Gave ticket {number} an open response task, which {desk.system} will not close it past.")
    close = argparse.Namespace(classification="BenignPositive", reason=None, comment="Closed by the suite: a test incident.")
    before = soc_live.do_close(sentinel, incident, close, case.say)
    closed_at = time.monotonic()
    bench.wait(lambda: soc_live.told(sentinel, incident, before, "its incident is closed"), f"ticket {number} to be asked to close")
    rows_with(bench, case, ("opened", "held"))
    state_of(bench, number, "open", "the ticket system refused the close")
    noted_once(bench, number, HELD_NOTE, "a held close is told to the ticket in a note")

    run_again(bench, case, "again, while the ticket is still held open")
    state_of(bench, number, "open", "the ticket system refused the close a second time")
    noted_once(bench, number, HELD_NOTE, "a close that is still held is told to the ticket once, not at every try")

    desk.release(held)
    case.undo.clear()
    case.say("Closed the response task, so nothing holds the ticket open now.")
    wait_out(bench, case, grace, closed_at, f"The sweep asks again for a held close once the incident has sat for {grace} minutes.")
    started = time.monotonic()
    tried = {"sweeps": 0, "by_hand": False}

    def closed_now():
        if desk.ticket(number)["state"] == "closed":
            return True
        waited = time.monotonic() - started
        # The sweep is run when its waiting period has passed, and once more ten minutes on, in case
        # the first came before Sentinel's own record of the close did. If neither closes the ticket
        # the dispatcher is run on the incident, which is what the sweep would have done.
        if tried["sweeps"] == 0 or (tried["sweeps"] == 1 and waited >= 600):
            sentinel.run_now("sweep")
            tried["sweeps"] += 1
            case.say("Ran the sweep.")
        elif tried["sweeps"] == 2 and waited >= 1200 and not tried["by_hand"]:
            sentinel.run_dispatcher(incident)
            tried["by_hand"] = True
            case.say("Two sweeps have not closed the ticket. Ran the dispatcher on the incident, as an operator would.")
        return None

    soc_live.wait_for(closed_now, bench.minutes, f"ticket {number} to close once nothing held it", sleep=bench.sleep, every=60)
    if tried["by_hand"]:
        raise Failed(f"Ticket {number} closed once the dispatcher was run on the incident by hand, and not before: the sweep was run twice after its waiting period and did not ask again.")
    return f"ticket {number} held its close, was told once, and closed when the sweep asked again after its task was closed"


DELETED_NOTE = "was deleted in Microsoft Sentinel"


def deleted(bench, case):
    sentinel = bench.sentinel
    incident, ticket = raised(bench, case, "a deleted incident")
    number = ticket["number"]
    grace = sentinel.sweep_grace_minutes()
    soc_live.do_delete(sentinel, incident, lambda _line: None)
    deleted_at = time.monotonic()
    case.say(f"Deleted incident {incident['properties'].get('incidentNumber')}. Waiting for Microsoft Sentinel's last row for it, which the sweep reads (a few minutes)...")
    bench.wait(lambda: sentinel.deleted_in_sentinel(incident) or None, "Sentinel's record that the incident was deleted")
    wait_out(bench, case, grace, deleted_at, f"The sweep leaves a deleted incident for {grace} minutes before its ticket is told.")
    started = time.monotonic()
    sweeps = []

    def told_of_deletion():
        # The rows arrive a few minutes after the runs, so the sweep is run once, and once more ten
        # minutes on if nothing has shown. A second hand-off tells the ticket nothing: sync's own
        # record says it has been told. A failed row does not end the wait: a look at the incident
        # between its deletion and Sentinel's row for it can fail, and is not what this is about.
        rows = soc_live.recorded(sentinel, incident, ("deleted",), failures_allowed=True)
        if rows is None and (not sweeps or (len(sweeps) == 1 and time.monotonic() - started >= 600)):
            sentinel.run_now("sweep")
            sweeps.append(1)
            case.say("Ran the sweep, which hands a deleted incident to sync.")
        return rows

    try:
        rows = soc_live.wait_for(told_of_deletion, bench.minutes, f"ticket {number} to be told its incident was deleted", sleep=bench.sleep, every=60)
    except Failed as failed:
        faults = [row.get("Detail") or "" for row in sentinel.rows(incident["name"]) if row.get("Stage") == "failed"]
        if faults:
            raise Failed(f"{failed} SocIncidents_CL has a failed row for the incident: {faults[-1]}") from failed
        raise
    told = [row for row in rows if row.get("Stage") == "deleted" and "already been told" not in (row.get("Detail") or "")]
    expect(len(told) == 1, f"SocIncidents_CL has {len(told)} rows that say the ticket was told of the deletion: it is told once.")
    state_of(bench, number, "open", "a deleted incident's ticket is left for a person to close")
    noted_once(bench, number, DELETED_NOTE, "a deleted incident's ticket is told once")
    end = "and the ticket is left open for a person to close"
    if bench.desk:
        try:
            bench.desk.close_by_hand(number, "Closed by the suite: the test incident this ticket was raised for was deleted, so nothing else will close it.")
            end = "and the suite then closed the ticket by hand"
        except Skipped:
            pass  # The desk cannot close this ticket: it stays open, as the result says.
    return f"ticket {number} was told once that its incident was deleted, {end}"


def again(bench, case):
    incident, ticket = raised(bench, case, "the dispatcher run again")
    run_again(bench, case, "a second time")
    now = carried_by(bench, case)
    expect(now["number"] == ticket["number"], f"After the dispatcher ran again the incident is held by ticket {now['number']}, not {ticket['number']}.")
    if bench.desk:
        held = bench.desk.tickets_for(incident["name"])
        expect(held == [ticket["number"]], f"{len(held)} tickets carry the incident's correlation id after the dispatcher ran again: {', '.join(held)}.")
    rows_with(bench, case, ("opened", "skipped"))
    finished(bench, case)
    rows = rows_with(bench, case, ("opened", "closed"))
    opens = len([row for row in rows if row.get("Stage") == "opened"])
    expect(opens == 1, f"SocIncidents_CL has {opens} opened rows for the incident: running the dispatcher again must raise nothing.")
    return f"running the dispatcher again on incident {incident['properties'].get('incidentNumber')} raised no second ticket"


def at_once(bench, case):
    """One change to an incident, and the dispatcher run on it twice at the same moment, as a person's
    "Run playbook" and a timer's run can land together. sync takes a lease on the incident's ledger
    row, so one run waits for the other and finds the ticket already told."""
    sentinel = bench.sentinel
    incident, ticket = raised(bench, case, "two runs at once")
    number, name = ticket["number"], incident["properties"].get("incidentNumber")
    before = {run["id"] for run in sentinel.runs(incident["name"])}
    sentinel.update_incident(incident, {"severity": "High"}, "change the severity of")
    for _ in range(2):
        sentinel.run_dispatcher(incident)
    case.say(f"Changed incident {name}'s severity, Low to High, and ran the dispatcher on it twice at once. Waiting for both to finish...")

    def both():
        runs = [run for run in sentinel.runs(incident["name"]) if run["id"] not in before]
        if soc_live.broken(runs):
            raise Failed(f"{soc_live.describe(soc_live.broken(runs)[0])}, when the dispatcher was run twice at once.")
        syncs = [run for run in runs if run["workflow"] == "sync"]
        return syncs if len(syncs) >= 2 and all(run["status"] in soc_live.FINAL for run in runs) else None

    syncs = bench.wait(both, "both runs of the dispatcher, and the sync run each starts, to finish")

    def outcomes():
        # Each sync run records what it did, told the ticket or found nothing to tell, so the count
        # is taken once every run that finished has its row.
        rows = soc_live.recorded(sentinel, incident, ("opened",)) or []
        said = [row for row in rows if row.get("Stage") in ("noted", "skipped")]
        return said if len(said) >= len(syncs) else None

    case.say(f"Waiting for the rows in SocIncidents_CL that say what each of the {len(syncs)} sync runs did...")
    said = bench.wait(outcomes, f"a row for what each of the {len(syncs)} sync runs did")
    told = len([row for row in said if row.get("Stage") == "noted"])
    expect(told == 1, f"SocIncidents_CL has {told} noted rows for the incident: one change is told once, however many runs carry it.")
    noted_once(bench, number, "Severity: Low to High", "two runs at once for one change tell the ticket once")
    shared = soc_live.overlap(syncs)
    finished(bench, case)
    lease = f"two sync runs were running together for {shared:.0f} seconds" if shared >= 1 else "the sync runs did not run at the same moment this time, so the lease was not put to the test"
    return f"ticket {number} was told once of a change that two runs at once carried ({lease})"


REQUEST_NOTE = "A note from the caller that asked for this ticket."


def request(bench, case):
    """A ticket of a caller's own through intake, by the id the caller keeps: raised, not raised a
    second time, noted and closed. And the requests intake has to refuse: an id shaped like an
    incident's or an alert's, whose tickets are not a caller's to touch, a destination the deployment
    does not have, and a request that is no shape intake takes."""
    sentinel = bench.sentinel
    if f"{sentinel.estate.logic_prefix}intake" not in sentinel.workflows():
        raise Skipped("this SOAR has no intake")
    address = sentinel.intake_address()
    since = soc_live.utc(seconds_ago=60)
    mine_id = f"suite-{uuid.uuid4().hex[:16]}"
    ticket = {
        "title": f"{soc_live.TEST_MARK} of the ticket automation: a caller's own ticket",
        "severity": "Low",
        "summary": "Raised by just suite to prove that a caller's request through intake raises, notes and closes a ticket. Safe to close.",
        "facts": [{"name": "Raised by", "value": "just suite"}],
    }

    def ask(body, what):
        return sentinel.azure.answered(address, body, f"ask intake to {what}")

    def said(answer):
        error = answer.get("error")
        return f"{error.get('code')}: {error.get('message')}" if isinstance(error, dict) else json.dumps(answer)[:300]

    status, opened = ask({"operation": "open", "correlationId": mine_id, "ticket": ticket}, "raise a ticket")
    if status == 403 and sentinel.is_standard():
        raise Skipped(
            "intake turned this machine away: on the enterprise tier it lets in Azure Monitor's action groups "
            "and the addresses in intake_allowed_caller_ips"
        )
    expect(status == 200 and opened.get("ticketNumber") and opened.get("ticketId"), f"Intake answered a request for a ticket with HTTP {status}. {said(opened)}")
    number, ticket_id = opened["ticketNumber"], opened["ticketId"]
    expect(opened.get("state") == "open" and opened.get("created") is True, f"Intake answered a request for a new ticket with ticket {number}, {opened.get('state')}, created {opened.get('created')}.")
    case.say(f"Intake raised ticket {number} for a caller's request, {mine_id}.")

    status, again = ask({"operation": "open", "correlationId": mine_id, "ticket": ticket}, "raise the same ticket again")
    expect(status == 200 and again.get("ticketNumber") == number and not again.get("created"),
           f"The same request asked a second time was answered HTTP {status} with ticket {again.get('ticketNumber')}, created {again.get('created')}: it is answered with ticket {number}, and nothing is raised.")

    status, noted = ask({"operation": "note", "correlationId": mine_id, "ticketId": ticket_id, "note": REQUEST_NOTE}, f"note ticket {number}")
    expect(status == 200 and noted.get("state") == "open", f"Intake answered a note on ticket {number} with HTTP {status}. {said(noted)}")
    noted_once(bench, number, REQUEST_NOTE, "a caller's note is added once")

    incident_id = str(uuid.uuid4())
    refusals = (
        ("an id shaped like a Microsoft Sentinel incident's", {"operation": "open", "correlationId": incident_id, "ticket": ticket}, "CorrelationIdRefused"),
        ("an id shaped like an alert's", {"operation": "note", "correlationId": f"alert-{incident_id}", "ticketId": ticket_id, "note": REQUEST_NOTE}, "CorrelationIdRefused"),
        ("a destination this deployment does not have", {"operation": "open", "correlationId": f"{mine_id}-elsewhere", "destination": "no-such-destination", "ticket": ticket}, "UnknownDestination"),
    )
    for what, body, code in refusals:
        status, answer = ask(body, f"take {what}")
        found = (answer.get("error") or {}).get("code") if isinstance(answer.get("error"), dict) else None
        expect(status == 400 and found == code, f"Intake answered {what} with HTTP {status}, {found or said(answer)}: it is refused with 400, {code}, and nothing is raised.")
    status, answer = ask({"request": "This is neither a ticket request nor an alert."}, "take a request that is neither shape")
    expect(status == 400, f"Intake answered a request that is neither a ticket request nor an alert with HTTP {status}. {said(answer)}")
    case.say("Intake refused the four requests it has to refuse.")

    status, closed = ask({"operation": "close", "correlationId": mine_id, "ticketId": ticket_id, "resolution": "Closed by the suite: a test ticket."}, f"close ticket {number}")
    expect(status == 200 and closed.get("state") == "closed", f"Intake answered a close of ticket {number} with HTTP {status}, the ticket {closed.get('state')}. {said(closed)}")
    state_of(bench, number, "closed", "the caller closed it through intake")
    if bench.desk:
        held = bench.desk.tickets_for(mine_id)
        expect(held == [number], f"{len(held)} tickets carry the caller's id: {', '.join(held)}.")
        for what, body, _ in refusals:
            raised_for = bench.desk.tickets_for(body["correlationId"])
            expect(not raised_for, f"A ticket, {', '.join(raised_for)}, was raised for {what}.")
    failed = [run for run in sentinel.recent_runs("intake") if run["start"] >= since and run["status"] in soc_live.BROKEN]
    expect(not failed, f"{len(failed)} of intake's runs failed: a request intake refuses ends its run Succeeded, so a caller's mistake sets off no alert.")
    return f"intake raised ticket {number} for a caller's request once, noted it and closed it, and refused the four requests it has to refuse"


def alert(bench, case):
    try:
        number = soc_live.alert_e2e(bench.sentinel, argparse.Namespace(timeout_minutes=bench.minutes), case.say, bench.sleep)
    except Failed as failed:
        if "does not run on the enterprise tier yet" in str(failed):
            raise Skipped("the alert test does not run on the enterprise tier yet") from failed
        if failed.status == 404 or "has no receiver for intake" in str(failed):
            raise Skipped("the health action group has no receiver for intake: apply 03-observability after the SOAR stack") from failed
        raise
    end = "left open for a person to close"
    if bench.desk:
        try:
            bench.desk.close_by_hand(number, "Closed by the suite: the ticket of its test alert.")
            end = "then closed by hand by the suite"
        except Skipped:
            pass  # The desk cannot close this ticket: it stays open, as the result says.
    return f"a test alert raised ticket {number} through intake, its resolving was noted, and the ticket was {end}"


def rehearsal(responder):
    def scenario(bench, case):
        arguments = argparse.Namespace(timeout_minutes=bench.minutes, one_alert=False, keep_open=False)
        return soc_live.rehearse(bench.sentinel, responder, arguments, case.say, bench.sleep, bench.rules)
    return scenario


def no_rehearsals(_bench, _case):
    raise Skipped("the workspace has no rehearsal rules: name responders in rehearsal_rules and apply stacks/02-content")


def scenarios(workflows, rules):
    """Every scenario this environment can be asked for, in the order the summary lists them."""
    found = {
        "open-close": open_close,
        "no-description": no_description,
        "confidential": confidential,
    }
    for name in sorted(workflows):
        if name.startswith("responder-") and name not in ("responder-default", "responder-purview"):
            found[f"route-{name[len('responder-'):]}"] = route(name[len("responder-"):])
    found.update({
        "skipped": skipped,
        "severity": severity,
        "owner": owner,
        "reopen": reopen,
        "closed-by-hand": closed_by_hand,
        "held-close": held_close,
        "deleted": deleted,
        "again": again,
        "at-once": at_once,
        "request": request,
        "alert": alert,
    })
    for responder in sorted(rules):
        found[f"rehearsal-{responder}"] = rehearsal(responder)
    if not rules:
        found["rehearsals"] = no_rehearsals
    return found


def chosen(found, only, skip):
    """The scenarios asked for. A name can be a scenario's own, or the start of several (route, rehearsal)."""
    def matching(name):
        hits = [known for known in found if known == name or known.startswith(f"{name}-")]
        if not hits:
            raise Failed(f"There is no scenario {name}. --list names them.")
        return hits

    names = [hit for name in only for hit in matching(name)] if only else list(found)
    left_out = {hit for name in skip for hit in matching(name)}
    picked = {name: found[name] for name in dict.fromkeys(names) if name not in left_out}
    if not picked:
        raise Failed("Nothing is left to run.")
    return picked


def running(bench, scenario):
    """A scenario as a task: what it raised is named when it fails, and what it set up is undone."""
    def task(say):
        case = Case(say)
        try:
            return scenario(bench, case)
        except Failed as failed:
            number = (case.incident or {}).get("properties", {}).get("incidentNumber")
            hint = f" Its incident, {number}, is left as it is: just incident-trace {number}." if number else ""
            raise Failed(f"{failed}{hint}", status=failed.status) from failed
        finally:
            for undo in case.undo:
                try:
                    undo()
                except Failed as failed:
                    say(f"Could not undo what the scenario set up: {failed}")
    return task


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--environment", default=os.environ.get("TF_WORKSPACE") or "dev", help="the environment, which is the Terraform workspace (default: TF_WORKSPACE, else dev)")
    parser.add_argument("--only", nargs="+", default=[], metavar="NAME", help="run only these scenarios; route and rehearsal name every one of theirs")
    parser.add_argument("--skip", nargs="+", default=[], metavar="NAME", help="leave these scenarios out")
    parser.add_argument("--list", action="store_true", help="name the scenarios this environment has, and stop")
    parser.add_argument("--timeout-minutes", type=int, default=30, help="how long to wait for each step (default: 30)")
    parser.add_argument("--no-ticket-system", action="store_true", help="do not read or change tickets in the ticket system itself")
    arguments = parser.parse_args(argv)
    if not re.match(r"^[a-z0-9]+$", arguments.environment):
        parser.error("--environment must be a Terraform workspace name, such as dev")
    return arguments


def main(argv=None, azure=None, environ=None, desk=None, out=print, sleep=None):
    arguments = parse(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    try:
        sentinel = soc_live.Sentinel(azure or soc_live.Azure(), soc_live.Estate(arguments.environment, soc_live.read_brand()))
        # Every incident the suite follows is raised after this, and it follows them all at once.
        sentinel.share_runs(soc_live.utc(seconds_ago=120))
        workflows = sentinel.workflows_by_name()
        rules = sentinel.rehearsal_rules()
        picked = chosen(scenarios(workflows, rules), arguments.only, arguments.skip)
        if arguments.list:
            for name in picked:
                out(name)
            return 0
        system = ticket_system(workflows)
        found, why = (desk, "") if desk is not None else desk_for(system, environ, not arguments.no_ticket_system)
        out(f"The SOAR raises its tickets in {system}." + (" Tickets are read there as well, as its administrator." if found else f" Note: {why}."))
        bench = Bench(sentinel, found, why, arguments.timeout_minutes, sleep, rules)
        out(f"Running {len(picked)} scenario{'' if len(picked) == 1 else 's'}{' at the same time' if len(picked) > 1 else ''}: {', '.join(picked)}.")
        results = soc_live.together({name: running(bench, scenario) for name, scenario in picked.items()}, out)
        return soc_live.summary(results, out)
    except Failed as failed:
        print(f"FAIL: {failed}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    soc_live.show_progress()
    sys.exit(main())
