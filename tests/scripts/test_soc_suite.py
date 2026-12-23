#!/usr/bin/env python3
"""Tests for scripts/soc_suite.py, against a stand-in SOAR held in memory.

The stand-in answers the calls the suite makes to Azure, and does to a made-up ticket system what
the SOAR is built to do: open a ticket, note a change, close, hold a close, carry on, tell a ticket
its incident was deleted, leave an incident without a ticket when that is the design. Each scenario is run against it behaving as designed, and again with one
behaviour broken, to prove the scenario fails for that reason and says so.

This proves the suite's own logic, and nothing about the SOAR: the stand-in is written from the same
understanding the Logic Apps were. `just suite` against a deployment is the proof.

Run: python3 -m unittest discover -s tests/scripts
"""

import contextlib
import copy
import io
import json
import pathlib
import re
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import soc_live  # noqa: E402  (the path is set on the lines above)
import soc_suite  # noqa: E402
from test_soc_live import PREFIX, FakeAzure  # noqa: E402
from test_soc_rehearse import rule  # noqa: E402

WORKFLOWS = ("dispatcher", "intake", "responder-default", "responder-identity", "responder-purview", "skipped", "sweep", "sync", "ticket-servicenow", "watch")
PERSON = {"objectId": "66666666-6666-6666-6666-666666666666", "userPrincipalName": "sam@example.com", "assignedTo": "Sam Example"}


class FakeDesk:
    """A ticket system as the suite's desk sees it."""

    system = "servicenow"
    host = "example.service-now.com"
    cannot_hold = None

    def __init__(self):
        self.tickets = {}
        self.tasks = {}
        self.by_hand = []

    def new(self, title, description, correlation):
        number = f"SIR00100{len(self.tickets) + 1:02d}"
        self.tickets[number] = {"number": number, "state": "open", "title": title, "description": description, "severity": "3", "notes": [], "correlation": correlation}
        return number

    def ticket(self, number):
        return {key: value for key, value in self.tickets[number].items() if key not in ("notes", "correlation")}

    def tickets_for(self, correlation_id):
        return [number for number, ticket in self.tickets.items() if ticket["correlation"] == correlation_id]

    def notes(self, number):
        return list(reversed(self.tickets[number]["notes"]))

    def close_by_hand(self, number, note):
        soc_suite.mine(self.tickets[number]["title"], number)
        self.tickets[number]["state"] = "closed"
        self.by_hand.append(number)

    def hold(self, number):
        self.tasks[number] = "open"
        return number

    def release(self, held):
        self.tasks[held] = "closed"

    def held(self, number):
        return self.tasks.get(number) == "open"


class FakeSoar(FakeAzure):
    """Azure with a SOAR behind it: what the suite does to an incident, the SOAR answers at the
    script's next wait, as the real one answers a little later. broken names one behaviour to get
    wrong."""

    def __init__(self, broken=None, rules=(), workflows=WORKFLOWS, person=True, grace=20):
        super().__init__()
        self.grace = grace
        self.closed_at = None
        self.deleted_at = None
        self.desk = FakeDesk()
        self.broken = broken
        self.rules = list(rules)
        self.workflow_names = workflows
        self.person = person
        self.pending = []
        self.carrying = None
        self.responder = None
        self.left = False
        self.gone = None
        self.sentinel_says_deleted = False
        self.deletion_told = 0
        self.close_held = False
        self.sweeps = 0
        self.dispatcher_by_hand = 0
        self.count = 0
        self.moment = None
        self.requests = []

    # ---- what the script asks of Azure

    def wait(self, seconds):
        self.clock += seconds
        due, self.pending = self.pending, []
        # What was asked for since the last wait was asked for at one moment.
        self.moment = self.count + 1
        for happen in due:
            happen()

    def tenant_id(self):
        return "11111111-1111-1111-1111-111111111111"

    def signed_in_user(self):
        if not self.person:
            raise soc_live.Failed("az ad signed-in-user failed: this is a service principal.")
        return dict(PERSON)

    def arm_list(self, path, api_version, what, parameters=None, passed_on=False):
        if path.endswith("/runs"):
            return super().arm_list(path, api_version, what, parameters)
        return copy.deepcopy(self.rules) if path.endswith("/alertRules") else []

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        if method == "GET" and path.endswith("/providers/Microsoft.Logic/workflows"):
            return {"value": [{"name": PREFIX + name} for name in self.workflow_names]}
        if method == "GET" and path.endswith(f"/workflows/{PREFIX}sweep"):
            query = f"let Lookback = 7d;\nlet Grace = {self.grace}m;\nlet Batch = 20;" if self.grace else "let Lookback = 7d;"
            return {"properties": {"definition": {"actions": {"HTTP_-_Query": {"inputs": {"body": {"query": query}}}}}}}
        if method == "GET" and path.endswith(f"/workflows/{PREFIX}intake/triggers"):
            return {"value": [{"name": "When_called"}]}
        if method == "POST" and path.endswith(f"/workflows/{PREFIX}intake/triggers/When_called/listCallbackUrl"):
            return {"value": "signed:intake"}
        if method == "GET" and path.endswith(f"/workflows/{PREFIX}intake/runs") and "$filter" not in (parameters or {}):
            return {"value": list(reversed(self.runs.get("intake", [])))}
        if method == "GET" and path.endswith("/triggers"):
            return {"value": [{"name": "Recurrence"}]}
        if method == "POST" and path.endswith("/triggers/Recurrence/run"):
            assert path.split("/")[-4] == f"{PREFIX}sweep", path
            self.sweeps += 1
            self.pending.append(self.sweep)
            return {}
        if method == "POST" and path.endswith("/runPlaybook"):
            assert body["logicAppsResourceId"].endswith(f"/workflows/{PREFIX}dispatcher") and body["tenantId"] == self.tenant_id(), body
            self.dispatcher_by_hand += 1
            self.pending.append(self.dispatcher_again)
            return {}
        if method == "PUT" and "/incidents/" in path:
            return self.put(path.rsplit("/", 1)[1], body)
        if method == "DELETE" and "/incidents/" in path:
            self.gone, self.incident = self.incident, None
            self.deleted_at = self.clock
            self.pending.append(lambda: setattr(self, "sentinel_says_deleted", True))
            return {}
        return super().arm(method, path, api_version, what, body=body, parameters=parameters)

    def query(self, workspace_guid, kql, what, timespan=None):
        if kql.startswith("SecurityIncident"):
            return [{"Status": "Deleted"}] if self.sentinel_says_deleted else []
        return super().query(workspace_guid, kql, what, timespan)

    # ---- intake, as a caller that holds its address meets it

    def answered(self, url, body, what):
        assert url == "signed:intake", url
        self.requests.append(body)
        refuse = lambda code: (400, {"error": {"code": code, "message": "Refused."}})  # noqa: E731
        if "operation" not in body:
            # Refused at the trigger: no run starts.
            return (202, {}) if self.broken == "intake takes a request of no shape" else refuse("TriggerInputSchemaMismatch")
        correlation = body["correlationId"]
        theirs = re.fullmatch(r"(alert-)?[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", correlation)
        if theirs and self.broken != "intake takes an incident's id":
            self.intake_ran("Failed" if self.broken == "a refused request fails intake's run" else "Succeeded")
            return refuse("CorrelationIdRefused")
        if body.get("destination") == "no-such-destination":
            self.intake_ran("Succeeded")
            return refuse("UnknownDestination")
        self.intake_ran("Succeeded")
        if body["operation"] == "open":
            held = self.desk.tickets_for(correlation)
            if held and self.broken != "an open asked twice raises two tickets":
                return 200, self.ticket_answer(held[0], created=False)
            return 200, self.ticket_answer(self.desk.new(body["ticket"]["title"], body["ticket"]["summary"], correlation), created=True)
        ticket = self.desk.tickets[body["ticketId"]]
        assert ticket["correlation"] == correlation, "a ticket is changed by the caller that holds its id"
        if body["operation"] == "note" and self.broken != "a caller's note is dropped":
            ticket["notes"].append(body["note"])
        if body["operation"] == "close" and self.broken != "a caller's close leaves the ticket open":
            ticket["state"] = "closed"
        return 200, self.ticket_answer(ticket["number"])

    def intake_ran(self, status):
        self.count += 1
        self.runs.setdefault("intake", []).append({"name": f"run{self.count}", "properties": {"startTime": "2999-01-01T00:00:00Z", "status": status, "correlation": {"clientTrackingId": "x"}}})

    def ticket_answer(self, number, **more):
        return {"ticketSystem": "servicenow", "ticketId": number, "ticketNumber": number, "ticketUrl": f"https://example.service-now.com/x?n={number}", "state": self.desk.tickets[number]["state"], **more}

    # ---- Sentinel

    def put(self, name, body):
        sent = body["properties"]
        self.puts.append(body)
        if self.incident is None:
            self.incident = {"name": name, "etag": '"1"', "properties": {**sent, "incidentNumber": 7, "createdTimeUtc": "2026-12-22T01:00:00Z", "additionalData": {"alertsCount": 0}}}
            self.pending.append(self.open_ticket)
            return copy.deepcopy(self.incident)
        assert body.get("etag") == self.incident["etag"], "a change is written against the incident as it stands"
        old = self.incident["properties"]
        kept = {key: old[key] for key in ("incidentNumber", "createdTimeUtc", "additionalData")}
        # A PUT replaces the incident, as Sentinel's does.
        self.incident["properties"] = {**sent, **kept}
        self.touch()
        if old["status"] != "Closed" and sent["status"] == "Closed":
            self.closed_at = self.clock
            self.pending.append(self.close_ticket)
        elif old["status"] == "Closed" and sent["status"] != "Closed":
            assert "classification" not in sent, "an open incident has no classification"
            self.pending.append(self.reopen_ticket)
        elif self.left:
            self.pending.append(self.changed_while_left)
        else:
            lines = []
            if old.get("severity") != sent.get("severity"):
                lines.append(f"Severity: {old.get('severity')} to {sent.get('severity')}")
            if (old.get("owner") or {}).get("objectId") != (sent.get("owner") or {}).get("objectId"):
                lines.append(f"Owner: nobody to {sent['owner'].get('userPrincipalName')}")
            self.pending.append(lambda: self.note_change("The incident changed.", lines))
        return copy.deepcopy(self.incident)

    # ---- the SOAR

    def ran(self, *workflows, status="Succeeded", minute=None):
        """Each run takes thirty seconds, a minute after the one before it unless a minute is given."""
        for workflow in workflows:
            self.count += 1
            at = f"2026-12-22T01:{minute or self.count:02d}"
            self.runs.setdefault(workflow, []).append({"name": f"run{self.count}", "properties": {"startTime": f"{at}:00.1230000Z", "endTime": f"{at}:30.1230000Z", "status": status}})

    def row(self, stage, **more):
        self.rows.append({"Stage": stage, "Responder": more.pop("responder", "sync"), "Detail": "", "Confidential": self.confidential(), **more})

    def confidential(self):
        if self.broken == "confidential rows say false":
            return False
        return self.responder == "purview"

    def names(self, number, carried_from=None):
        name = (self.incident or self.gone)["name"]
        tail = f" It carries on from {carried_from}." if carried_from else ""
        self.comment(f"Ticket {number} (servicenow) holds this incident: https://example.service-now.com/x?n={number}. Correlation id: {name}.{tail}")

    def routed(self):
        labels = [label["labelName"] for label in self.incident["properties"].get("labels") or []]
        return next((label[len("route:"):] for label in labels if label.startswith("route:")), "default")

    def leave(self):
        """No ticket is raised for an incident labelled route:skipped: a comment and a row say so."""
        self.left = True
        self.responder = "skipped"
        self.ran("dispatcher", "skipped")
        why = "" if self.broken == "the comment on an incident left without a ticket does not say why" else ": it carries the label route:skipped"
        if self.broken != "an incident left without a ticket gets no comment":
            self.comment(f"No ticket is raised for this incident, by design{why}. Its alerts' products: none recorded. Correlation id: {self.incident['name']}.")
        self.rows.append({"Stage": "dispatched", "Responder": "skipped", "Detail": "Products: ", "Confidential": False})
        if self.broken != "an incident left without a ticket is not recorded":
            self.row("skipped", responder="skipped", Detail="No ticket is raised for the incident, by design: it carries the label route:skipped. Products: ")

    def left_again(self):
        """Run on an incident it left before, the dispatcher records that and calls nothing."""
        if self.broken == "an incident left without a ticket is left again at every run":
            self.leave()
            return
        self.ran("dispatcher")
        self.row("skipped", responder="skipped", Detail="No ticket is raised for the incident, by design, as recorded before. Products: ")

    def changed_while_left(self):
        """A change to an incident that was left without a ticket: it is left again while its label
        says so, and is raised its ticket, carried on from where it was left, once it does not."""
        if self.routed() == "skipped" or self.broken == "an incident left without a ticket never gets one":
            self.left_again()
            return
        self.left = False
        if self.broken != "the comment that no ticket is raised stays beside the ticket's":
            # The ticket's comment is written under the id the first was, so it takes its place.
            self.comments = [comment for comment in self.comments if not comment["message"].startswith("No ticket is raised")]
        self.open_ticket(decision="open" if self.broken == "a ticket raised after an incident was left is a new claim" else "resume")

    def open_ticket(self, decision="open"):
        properties = self.incident["properties"]
        routed = self.routed()
        if routed == "skipped" and self.broken != "the route label is ignored":
            self.leave()
            return
        self.responder = "default" if self.broken == "the route label is ignored" else routed
        title = f"{'Confidential: ' if self.responder == 'purview' else ''}Sentinel incident {properties['incidentNumber']}: {properties['title']}"
        description = properties.get("description") or ("" if self.broken == "no description leaves the ticket's empty" else "The incident has no description.")
        self.carrying = self.desk.new(title, description, self.incident["name"])
        self.ran("dispatcher", f"responder-{self.responder}", "ticket-servicenow")
        self.names(self.carrying)
        self.rows.append({"Stage": "dispatched", "Responder": self.responder, "Detail": "", "Confidential": self.confidential()})
        self.row("opened", responder=self.responder, Decision=decision)

    def carry_on(self):
        """A closed ServiceNow security incident is final, so the incident goes on in a new ticket."""
        old = self.carrying
        self.carrying = self.desk.new(self.desk.tickets[old]["title"], "Carried on.", self.incident["name"])
        self.names(self.carrying, carried_from=old)

    def note_change(self, opening, lines):
        if self.broken == "a change is never told":
            self.ran("dispatcher", "sync")
            return
        ticket = self.desk.tickets[self.carrying]
        if ticket["state"] == "closed":
            if self.broken == "a ticket closed by hand is noted and left closed":
                ticket["notes"].append(opening)
                self.ran("dispatcher", "sync", "ticket-servicenow")
                return
            self.carry_on()
            ticket = self.desk.tickets[self.carrying]
        ticket["notes"].append("\n".join([opening, *(f"- {line}" for line in lines)]))
        if self.broken == "severity is written to the ticket" and any(line.startswith("Severity") for line in lines):
            ticket["severity"] = "1"
        if self.broken == "the note leaves the change out":
            ticket["notes"][-1] = opening
        self.ran("dispatcher", "sync", "ticket-servicenow")
        self.row("noted")

    def close_ticket(self):
        ticket = self.desk.tickets[self.carrying]
        if self.desk.held(self.carrying):
            if self.broken == "a held close fails the run":
                self.ran("dispatcher", "ticket-servicenow")
                self.ran("sync", status="Failed")
                return
            if not self.close_held or self.broken == "a held close is noted at every try":
                ticket["notes"].append("The incident was closed in Microsoft Sentinel, and this ticket could not be closed with it.\n- It has open response tasks.")
            self.close_held = True
            self.ran("dispatcher", "sync", "ticket-servicenow")
            self.row("held")
            return
        if self.broken != "a close leaves the ticket open":
            ticket["state"] = "closed"
        self.ran("dispatcher", "sync", "ticket-servicenow")
        self.row("closed")

    def reopen_ticket(self):
        if self.broken == "a reopen is recorded and the ticket stays closed":
            self.ran("dispatcher", "sync", "ticket-servicenow")
            self.row("noted")
            return
        self.carry_on()
        self.desk.tickets[self.carrying]["notes"].append("The incident was reopened.")
        self.ran("dispatcher", "sync", "ticket-servicenow")
        self.row("noted")

    def dispatcher_again(self):
        if self.left:
            self.left_again()
            return
        if self.incident["properties"]["status"] == "Closed":
            self.close_ticket()
            return
        if self.broken == "the dispatcher run again raises a second ticket":
            self.desk.new("Sentinel incident 7: again", "Again.", self.incident["name"])
            self.row("opened", responder="default")
        # Runs asked for at one moment start at one moment, unless they are made to queue.
        self.ran("dispatcher", "sync", minute=None if self.broken == "runs at once come one after the other" else self.moment)
        if self.broken == "each run at once tells the ticket":
            ticket = self.desk.tickets[self.carrying]
            ticket["notes"].append(ticket["notes"][-1])
            self.row("noted")
        if self.broken != "the dispatcher run again records nothing":
            self.row("skipped", Detail="Nothing changed that the ticket shows")

    def sweep(self):
        """The sweep leaves an incident alone until its waiting period has passed, as the real one does."""
        if self.gone is not None:
            if not self.sentinel_says_deleted or self.clock - self.deleted_at < self.grace * 60:
                return
            if self.broken == "the sweep leaves a deleted incident alone":
                return
            if self.deletion_told and self.broken != "a deleted incident's ticket is told at every sweep":
                self.ran("sweep", "sync")
                self.row("deleted", Detail="The incident was deleted in Microsoft Sentinel, and its ticket had already been told")
                return
            self.deletion_told += 1
            self.desk.tickets[self.carrying]["notes"].append("The incident was deleted in Microsoft Sentinel, so this ticket will be told nothing more about it.")
            self.ran("sweep", "sync", "ticket-servicenow")
            self.row("redriven")
            self.row("deleted")
            return
        if self.incident and self.incident["properties"]["status"] == "Closed" and self.desk.tickets[self.carrying]["state"] == "open":
            if self.clock - self.closed_at < self.grace * 60 or self.broken == "the sweep never asks again":
                return
            self.row("redriven")
            self.close_ticket()


def suite(fake, *arguments, desk=True, environ=None):
    """Runs the suite against the stand-in. Returns its exit code and what it printed."""
    lines = []
    err = io.StringIO()
    with (
        contextlib.redirect_stderr(err),
        mock.patch.object(soc_live.time, "sleep", fake.wait),
        mock.patch.object(soc_live.time, "monotonic", fake.now),
    ):
        try:
            code = soc_suite.main(["--environment", "dev", *arguments], azure=fake, environ=environ or {}, desk=fake.desk if desk else None, out=lines.append)
        except SystemExit as stopped:
            code = stopped.code
    return code, "\n".join(lines), err.getvalue()


class ScenarioTests(unittest.TestCase):
    """Each scenario against a SOAR that behaves, then against one that gets one thing wrong."""

    def passes(self, name, expected, **options):
        fake = FakeSoar(**options)
        code, out, err = suite(fake, "--only", name)
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"{name}  PASS  ", out)
        self.assertIn(expected, out)
        self.assertIn("1 passed, 0 failed, 0 not run.", out)
        return fake, out

    def fails(self, name, broken, expected, **options):
        fake = FakeSoar(broken=broken, **options)
        code, out, err = suite(fake, "--only", name)
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"{name}  FAIL  ", out)
        self.assertIn(expected, out)
        return fake, out

    def test_open_close(self):
        fake, _ = self.passes("open-close", "incident 7 opened ticket SIR0010001 and closed it")
        self.assertEqual(fake.desk.tickets["SIR0010001"]["state"], "closed")
        self.assertTrue(fake.puts[0]["properties"]["title"].startswith(soc_live.TEST_MARK))

    def test_open_close_fails_when_the_ticket_stays_open(self):
        _, out = self.fails("open-close", "a close leaves the ticket open", "Ticket SIR0010001 is open in servicenow, and should be closed: its incident is closed.")
        self.assertIn("Its incident, 7, is left as it is: just incident-trace 7.", out)

    def test_open_close_fails_unless_its_rows_say_false_as_a_true_or_false(self):
        for held, said in (("false", "'false'"), (True, "True"), (None, "None")):
            with self.subTest(held):
                fake = FakeSoar()
                fake.confidential = lambda held=held: held
                code, out, _ = suite(fake, "--only", "open-close")
                self.assertEqual(code, 1)
                self.assertIn(f"row of an ordinary incident holds {said} in Confidential: it should hold false, as a true or false and never as text.", out)

    def test_no_description(self):
        fake, _ = self.passes("no-description", "with no description, opened ticket SIR0010001 and closed it")
        self.assertNotIn("description", fake.puts[0]["properties"])

    def test_no_description_fails_when_the_ticket_has_none_either(self):
        self.fails("no-description", "no description leaves the ticket's empty", "Ticket SIR0010001 has no description at all.")

    def test_confidential(self):
        fake, _ = self.passes("confidential", "was raised as confidential in ticket SIR0010001, and its rows say so")
        self.assertEqual(fake.puts[0]["properties"]["labels"], [{"labelName": "route:purview"}])

    def test_confidential_fails_when_the_rows_do_not_say_so(self):
        self.fails("confidential", "confidential rows say false", "No dispatched row says the incident is confidential.")

    def test_confidential_fails_when_another_responder_took_it(self):
        self.fails("confidential", "the route label is ignored", "went to responder-default, not responder-purview")

    def test_confidential_is_not_run_without_the_responder(self):
        code, out, _ = suite(FakeSoar(workflows=tuple(name for name in WORKFLOWS if name != "responder-purview")), "--only", "confidential")
        self.assertEqual(code, 0)
        self.assertIn("confidential  SKIP  this SOAR has no purview responder", out)

    def test_each_other_responder_has_a_route_scenario(self):
        self.passes("route-identity", "went to responder-identity, opened ticket SIR0010001 and closed it")
        self.fails("route-identity", "the route label is ignored", "went to responder-default, not responder-identity")

    def test_skipped(self):
        fake, _ = self.passes("skipped", "incident 7 was left without a ticket, with a comment and a row that say why, stayed so when run again, and got ticket SIR0010001 once its label was gone")
        self.assertEqual(fake.dispatcher_by_hand, 1)
        self.assertEqual([run["properties"]["status"] for run in fake.runs["skipped"]], ["Succeeded"])
        self.assertEqual(fake.desk.tickets["SIR0010001"]["state"], "closed")
        # The label is taken off and the severity changed in one write, so one run raises the ticket.
        self.assertEqual([(put["properties"].get("labels"), put["properties"]["severity"]) for put in fake.puts[:2]], [([{"labelName": "route:skipped"}], "Low"), ([], "Medium")])

    def test_skipped_fails_when_a_ticket_is_raised_all_the_same(self):
        self.fails("skipped", "the route label is ignored", "responder-default and ticket-servicenow ran for incident 7, which carries the label route:skipped: no ticket is raised for it.")

    def test_skipped_fails_when_nothing_on_the_incident_says_so(self):
        self.fails("skipped", "an incident left without a ticket gets no comment", "0 comments on incident 7 say no ticket is raised for it by design")
        self.fails("skipped", "the comment on an incident left without a ticket does not say why", "The comment on incident 7 does not say why no ticket is raised")

    def test_skipped_fails_when_it_is_not_recorded(self):
        self.fails("skipped", "an incident left without a ticket is not recorded", "Gave up after 30 minutes waiting for incident 7's dispatched and skipped rows.")

    def test_skipped_fails_when_a_second_run_leaves_it_all_over_again(self):
        self.fails("skipped", "an incident left without a ticket is left again at every run", "skipped ran when the dispatcher was run a second time")

    def test_skipped_fails_when_it_gets_no_ticket_once_its_label_is_gone(self):
        self.fails("skipped", "an incident left without a ticket never gets one", "Gave up after 30 minutes waiting for incident 7's ticket.")

    def test_skipped_fails_when_both_comments_are_left_on_the_incident(self):
        self.fails("skipped", "the comment that no ticket is raised stays beside the ticket's", "Incident 7 still carries the comment that no ticket is raised for it, beside the one that names ticket SIR0010001")

    def test_skipped_fails_when_its_ticket_is_not_carried_on_from_where_it_was_left(self):
        self.fails("skipped", "a ticket raised after an incident was left is a new claim", "The opened row's decision is open")

    def test_skipped_is_not_run_without_the_logic_app(self):
        code, out, _ = suite(FakeSoar(workflows=tuple(name for name in WORKFLOWS if name != "skipped")), "--only", "skipped")
        self.assertEqual(code, 0)
        self.assertIn("skipped  SKIP  this SOAR has no skipped Logic App", out)

    def test_severity(self):
        fake, _ = self.passes("severity", "was told of the new severity in a note, and its own severity was left alone")
        self.assertEqual(fake.desk.tickets["SIR0010001"]["severity"], "3")
        self.assertEqual(fake.puts[1]["properties"]["severity"], "High")

    def test_severity_fails_when_the_ticket_field_is_written(self):
        self.fails("severity", "severity is written to the ticket", "Ticket SIR0010001's severity field went from 3 to 1: it is set when the ticket is raised and never written again.")

    def test_severity_fails_when_the_note_does_not_say(self):
        self.fails("severity", "the note leaves the change out", 'No note on ticket SIR0010001 holds "Severity: Low to High"')

    def test_severity_fails_when_the_ticket_is_never_told(self):
        self.fails("severity", "a change is never told", "Gave up after 30 minutes waiting for the ticket to be told of its severity, Low to High.")

    def test_owner(self):
        fake, _ = self.passes("owner", "ticket SIR0010001 was told of incident 7's new owner")
        self.assertEqual(fake.puts[1]["properties"]["owner"], PERSON)

    def test_owner_is_not_run_as_a_service_principal(self):
        code, out, _ = suite(FakeSoar(person=False), "--only", "owner")
        self.assertEqual(code, 0)
        self.assertIn("owner  SKIP  it gives the incident to whoever is signed in to the Azure CLI, which has to be a person", out)

    def test_reopen(self):
        fake, _ = self.passes("reopen", "incident 7 was carried on in ticket SIR0010002, since SIR0010001 could not be reopened, and closing it again closed that ticket")
        self.assertEqual([ticket["state"] for ticket in fake.desk.tickets.values()], ["closed", "closed"])

    def test_reopen_fails_when_no_ticket_is_open_for_the_incident(self):
        self.fails("reopen", "a reopen is recorded and the ticket stays closed", "Ticket SIR0010001 is closed in servicenow, and should be open: its incident was reopened.")

    def test_closed_by_hand(self):
        fake, _ = self.passes("closed-by-hand", "incident 7 was carried on in ticket SIR0010002 after SIR0010001 was closed by hand")
        self.assertEqual(fake.desk.by_hand, ["SIR0010001"])

    def test_closed_by_hand_fails_when_the_incident_is_left_without_an_open_ticket(self):
        self.fails("closed-by-hand", "a ticket closed by hand is noted and left closed", "Ticket SIR0010001 is closed in servicenow, and should be open: its incident is open and has just changed.")

    def test_held_close(self):
        fake, out = self.passes("held-close", "ticket SIR0010001 held its close, was told once, and closed when the sweep asked again after its task was closed")
        self.assertEqual(fake.desk.tasks, {"SIR0010001": "closed"})
        # One sweep, run only once its waiting period had passed: the stand-in's sweep does nothing before.
        self.assertEqual((fake.sweeps, fake.dispatcher_by_hand), (1, 1))
        self.assertEqual(len([row for row in fake.rows if row["Stage"] == "held"]), 2)
        self.assertEqual(len(fake.desk.tickets["SIR0010001"]["notes"]), 1)
        self.assertIn("The sweep asks again for a held close once the incident has sat for 20 minutes.", out)

    def test_held_close_raises_nothing_where_no_ticket_can_be_held(self):
        # Jira: nothing the suite can add to an issue makes Jira refuse to close it.
        fake = FakeSoar()
        fake.desk.cannot_hold = "nothing the suite can add to a Jira issue makes Jira refuse to close it"
        code, out, err = suite(fake, "--only", "held-close")
        self.assertEqual(code, 0, out + err)
        self.assertIn("held-close  SKIP  nothing the suite can add to a Jira issue makes Jira refuse to close it", out)
        self.assertEqual((fake.puts, fake.desk.tickets), ([], {}))

    def test_held_close_closes_what_it_raised_when_that_ticket_cannot_be_held(self):
        # ServiceNow: a ticket outside the security incident table is not held open by a response task.
        fake = FakeSoar()

        def refuse(number):
            raise soc_suite.Skipped(f"ticket {number} is in incident: only a security incident is held open by a response task")

        fake.desk.hold = refuse
        code, out, err = suite(fake, "--only", "held-close")
        self.assertEqual(code, 0, out + err)
        self.assertIn("held-close  SKIP  ticket SIR0010001 is in incident", out)
        self.assertEqual(fake.puts[-1]["properties"]["status"], "Closed")
        self.assertEqual(fake.desk.tickets["SIR0010001"]["state"], "closed")
        self.assertEqual(fake.desk.tasks, {})

    def test_held_close_waits_for_as_long_as_the_deployed_sweep_does(self):
        fake, out = self.passes("held-close", "closed when the sweep asked again", grace=45)
        self.assertEqual(fake.sweeps, 1)
        self.assertIn("once the incident has sat for 45 minutes", out)

    def test_held_close_fails_when_the_sweep_does_not_ask_again_and_still_closes_the_ticket(self):
        fake, _ = self.fails("held-close", "the sweep never asks again", "closed once the dispatcher was run on the incident by hand, and not before: the sweep was run twice after its waiting period and did not ask again.")
        self.assertEqual((fake.sweeps, fake.dispatcher_by_hand), (2, 2))
        self.assertEqual(fake.desk.tickets["SIR0010001"]["state"], "closed")

    def test_held_close_fails_when_the_ticket_is_told_at_every_try(self):
        self.fails("held-close", "a held close is noted at every try", '2 notes on ticket SIR0010001 hold "this ticket could not be closed with it": a close that is still held is told to the ticket once, not at every try.')

    def test_held_close_fails_when_a_refused_close_fails_the_run_and_takes_its_task_away(self):
        fake, _ = self.fails("held-close", "a held close fails the run", "ended Failed, so the ticket was not told its incident is closed.")
        self.assertEqual(fake.desk.tasks, {"SIR0010001": "closed"})

    def test_held_close_is_not_run_without_the_ticket_system(self):
        code, out, _ = suite(FakeSoar(), "--only", "held-close", "closed-by-hand", desk=False)
        self.assertEqual(code, 0)
        self.assertIn("held-close      SKIP  it has to act in the ticket system, and SERVICENOW_INSTANCE_URL is not set", out)
        self.assertIn("0 passed, 0 failed, 2 not run.", out)

    def test_deleted(self):
        fake, out = self.passes("deleted", "ticket SIR0010001 was told once that its incident was deleted, and the suite then closed the ticket by hand")
        self.assertIsNone(fake.incident)
        self.assertEqual(fake.desk.by_hand, ["SIR0010001"])
        # One sweep, run only once its waiting period had passed: the stand-in's sweep does nothing before.
        self.assertEqual(fake.sweeps, 1)
        self.assertIn("The sweep leaves a deleted incident for 20 minutes before its ticket is told.", out)

    def two_sweeps_at_once(self, fake):
        """Two sweeps take the incident up before either's row has arrived, as two started close together would."""
        real = fake.sweep

        def twice():
            real()
            real()

        fake.sweep = twice
        return suite(fake, "--only", "deleted")

    def test_deleted_passes_when_a_second_sweep_is_answered_that_the_ticket_was_told(self):
        fake = FakeSoar()
        code, out, err = self.two_sweeps_at_once(fake)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len([row for row in fake.rows if row["Stage"] == "deleted"]), 2)

    def test_deleted_fails_when_the_ticket_is_told_twice(self):
        code, out, _ = self.two_sweeps_at_once(FakeSoar(broken="a deleted incident's ticket is told at every sweep"))
        self.assertEqual(code, 1)
        self.assertIn("SocIncidents_CL has 2 rows that say the ticket was told of the deletion: it is told once.", out)

    def test_deleted_fails_when_the_sweep_never_tells_the_ticket(self):
        fake, _ = self.fails("deleted", "the sweep leaves a deleted incident alone", "Gave up after 30 minutes waiting for ticket SIR0010001 to be told its incident was deleted.")
        self.assertEqual(fake.sweeps, 2)

    def test_deleted_names_a_failed_row_when_it_gives_up(self):
        fake = FakeSoar(broken="the sweep leaves a deleted incident alone")
        real = fake.open_ticket

        def open_then_fault():
            real()
            fake.row("failed", Detail="sync could not reach the ticket system")

        fake.open_ticket = open_then_fault
        with mock.patch.object(soc_live, "opened", side_effect=lambda sentinel, incident: soc_live.ticket_from(sentinel.comments(incident))):
            code, out, _ = suite(fake, "--only", "deleted")
        self.assertEqual(code, 1)
        self.assertIn("SocIncidents_CL has a failed row for the incident: sync could not reach the ticket system", out)

    def test_again(self):
        fake, _ = self.passes("again", "running the dispatcher again on incident 7 raised no second ticket")
        self.assertEqual(fake.dispatcher_by_hand, 1)

    def test_again_fails_when_the_second_run_records_nothing(self):
        self.fails("again", "the dispatcher run again records nothing", "Gave up after 30 minutes waiting for incident 7's opened and skipped rows.")

    def test_again_fails_when_a_second_ticket_is_raised(self):
        self.fails("again", "the dispatcher run again raises a second ticket", "2 tickets carry the incident's correlation id after the dispatcher ran again: SIR0010001, SIR0010002.")

    def test_at_once(self):
        fake, _ = self.passes("at-once", "ticket SIR0010001 was told once of a change that two runs at once carried (two sync runs were running together for 30 seconds)")
        self.assertEqual(fake.dispatcher_by_hand, 2)
        self.assertEqual(len(fake.desk.tickets["SIR0010001"]["notes"]), 1)

    def test_at_once_says_when_the_runs_did_not_run_together(self):
        self.passes("at-once", "ticket SIR0010001 was told once of a change that two runs at once carried (the sync runs did not run at the same moment this time, so the lease was not put to the test)",
                    broken="runs at once come one after the other")

    def test_at_once_fails_when_each_run_tells_the_ticket(self):
        self.fails("at-once", "each run at once tells the ticket", "SocIncidents_CL has 3 noted rows for the incident: one change is told once, however many runs carry it.")

    def test_at_once_fails_when_a_run_records_nothing(self):
        self.fails("at-once", "the dispatcher run again records nothing", "Gave up after 30 minutes waiting for a row for what each of the 3 sync runs did.")

    def test_request(self):
        fake, _ = self.passes("request", "intake raised ticket SIR0010001 for a caller's request once, noted it and closed it, and refused the four requests it has to refuse")
        self.assertEqual(fake.desk.tickets["SIR0010001"]["state"], "closed")
        self.assertEqual(fake.desk.tickets["SIR0010001"]["notes"], [soc_suite.REQUEST_NOTE])
        self.assertEqual(list(fake.desk.tickets), ["SIR0010001"])
        self.assertEqual([body.get("operation") for body in fake.requests], ["open", "open", "note", "open", "note", "open", None, "close"])
        self.assertEqual(fake.desk.by_hand, [])

    def test_request_fails_for_each_thing_intake_gets_wrong(self):
        for broken, expected in (
            ("an open asked twice raises two tickets", "The same request asked a second time was answered HTTP 200 with ticket SIR0010002, created True: it is answered with ticket SIR0010001, and nothing is raised."),
            ("a caller's note is dropped", '0 notes on ticket SIR0010001 hold "A note from the caller that asked for this ticket.": a caller\'s note is added once.'),
            ("intake takes an incident's id", "Intake answered an id shaped like a Microsoft Sentinel incident's with HTTP 200"),
            ("intake takes a request of no shape", "Intake answered a request that is neither a ticket request nor an alert with HTTP 202."),
            ("a caller's close leaves the ticket open", "Intake answered a close of ticket SIR0010001 with HTTP 200, the ticket open."),
            ("a refused request fails intake's run", "2 of intake's runs failed: a request intake refuses ends its run Succeeded, so a caller's mistake sets off no alert."),
        ):
            with self.subTest(broken):
                self.fails("request", broken, expected)

    def test_request_is_not_run_where_there_is_no_intake(self):
        code, out, _ = suite(FakeSoar(workflows=tuple(name for name in WORKFLOWS if name != "intake")), "--only", "request")
        self.assertEqual(code, 0)
        self.assertIn("request  SKIP  this SOAR has no intake", out)

    def test_request_is_not_run_where_the_enterprise_tiers_intake_turns_this_machine_away(self):
        class Enterprise(FakeSoar):
            """The SOAR as Logic App Standard apps, whose intake lets in only the callers it names."""

            def arm(self, method, path, api_version, what, body=None, parameters=None):
                if method == "GET" and path.endswith("/providers/Microsoft.Logic/workflows"):
                    return {"value": []}
                if method == "GET" and path.endswith("/providers/Microsoft.Web/sites"):
                    return {"value": [{"name": PREFIX + name} for name in self.workflow_names]}
                return super().arm(method, path, api_version, what, body=body, parameters=parameters)

            def answered(self, url, body, what):
                self.requests.append(body)
                return 403, {"text": "Error 403 - Forbidden"}

        fake = Enterprise()
        code, out, _ = suite(fake, "--only", "request")
        self.assertEqual(code, 0)
        self.assertIn("request  SKIP  intake turned this machine away", out)
        self.assertEqual(len(fake.requests), 1)

    def test_a_consumption_intake_that_refuses_the_request_fails(self):
        class Refusing(FakeSoar):
            def answered(self, url, body, what):
                return 403, {"text": "Forbidden"}

        code, out, _ = suite(Refusing(), "--only", "request")
        self.assertEqual(code, 1)
        self.assertIn("Intake answered a request for a ticket with HTTP 403.", out)

    def test_nothing_is_read_in_a_ticket_system_the_soar_does_not_use(self):
        fake = FakeSoar()
        fake.desk.host = "other.service-now.com"
        code, out, _ = suite(fake, "--only", "open-close")
        self.assertEqual(code, 1)
        self.assertIn("The SOAR raised its ticket at example.service-now.com, and the sign-in in the environment is for other.service-now.com", out)
        self.assertEqual(fake.desk.by_hand, [])

    def test_a_scenario_runs_without_the_ticket_system_on_what_azure_shows(self):
        # One at a time: the stand-in holds one incident.
        for name in ("severity", "reopen", "deleted", "again"):
            with self.subTest(name):
                code, out, err = suite(FakeSoar(), "--only", name, desk=False, environ={"SERVICENOW_INSTANCE_URL": "https://example.service-now.com"})
                self.assertEqual(code, 0, out + err)
                self.assertIn("Note: SERVICENOW_PASSWORD is not set, so tickets are not read in ServiceNow itself.", out)
                self.assertIn("1 passed, 0 failed, 0 not run.", out)


class AlertAndRehearsalTests(unittest.TestCase):
    def test_the_alerts_ticket_is_closed_by_hand_afterwards(self):
        fake = FakeSoar()
        number = fake.desk.new("Azure Monitor alert: a test", "A test alert.", "alert-1")
        with mock.patch.object(soc_live, "alert_e2e", return_value=number):
            code, out, _ = suite(fake, "--only", "alert")
        self.assertEqual(code, 0)
        self.assertIn(f"a test alert raised ticket {number} through intake, its resolving was noted, and the ticket was then closed by hand by the suite", out)
        self.assertEqual(fake.desk.tickets[number]["state"], "closed")

    def test_no_receiver_for_intake_is_not_a_failure(self):
        refusal = soc_live.Failed("The action group ag has no receiver for intake. Apply the observability stack after the SOAR stack.")
        with mock.patch.object(soc_live, "alert_e2e", side_effect=refusal):
            code, out, _ = suite(FakeSoar(), "--only", "alert")
        self.assertEqual(code, 0)
        self.assertIn("alert  SKIP  the health action group has no receiver for intake", out)

    def test_the_alert_test_is_not_run_on_the_enterprise_tier(self):
        refusal = soc_live.Failed("The alert test does not run on the enterprise tier yet. The observability stack gives the action group no receiver.")
        with mock.patch.object(soc_live, "alert_e2e", side_effect=refusal):
            code, out, _ = suite(FakeSoar(), "--only", "alert")
        self.assertEqual(code, 0)
        self.assertIn("alert  SKIP  the alert test does not run on the enterprise tier yet", out)

    def test_a_failed_alert_test_fails(self):
        with mock.patch.object(soc_live, "alert_e2e", side_effect=soc_live.Failed("The intake run ended Failed")):
            code, out, _ = suite(FakeSoar(), "--only", "alert")
        self.assertEqual(code, 1)
        self.assertIn("alert  FAIL  The intake run ended Failed", out)

    def test_each_rehearsal_rule_is_a_scenario(self):
        fake = FakeSoar(rules=[rule("endpoint"), rule("identity", name="88888888-8888-8888-8888-888888888888")])
        with mock.patch.object(soc_live, "rehearse", return_value="incident 9 went to its responder") as rehearse:
            code, out, _ = suite(fake, "--only", "rehearsal")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(call.args[1] for call in rehearse.call_args_list), ["endpoint", "identity"])
        self.assertIn("rehearsal-endpoint  PASS  incident 9 went to its responder", out)

    def test_no_rehearsal_rules_is_said_and_is_not_a_failure(self):
        code, out, _ = suite(FakeSoar(), "--only", "rehearsals")
        self.assertEqual(code, 0)
        self.assertIn("rehearsals  SKIP  the workspace has no rehearsal rules", out)


class ChoosingTests(unittest.TestCase):
    def test_the_list_names_every_scenario_this_environment_has(self):
        code, out, _ = suite(FakeSoar(rules=[rule("endpoint")]), "--list")
        self.assertEqual(code, 0)
        self.assertEqual(
            out.split("\n"),
            ["open-close", "no-description", "confidential", "route-identity", "skipped", "severity", "owner", "reopen", "closed-by-hand", "held-close", "deleted", "again", "at-once", "request", "alert", "rehearsal-endpoint"],
        )

    def test_skip_leaves_scenarios_out_and_a_family_is_named_by_its_start(self):
        code, out, _ = suite(FakeSoar(), "--list", "--only", "route", "severity", "again", "--skip", "again")
        self.assertEqual((code, out.split("\n")), (0, ["route-identity", "severity"]))

    def test_a_name_that_is_no_scenario_is_refused(self):
        code, _, err = suite(FakeSoar(), "--only", "everything")
        self.assertEqual(code, 1)
        self.assertIn("There is no scenario everything. --list names them.", err)

    def test_nothing_left_to_run_is_said(self):
        code, _, err = suite(FakeSoar(), "--only", "again", "--skip", "again")
        self.assertEqual(code, 1)
        self.assertIn("Nothing is left to run.", err)

    def test_a_soar_with_two_ticket_logic_apps_is_refused(self):
        code, _, err = suite(FakeSoar(workflows=(*WORKFLOWS, "ticket-jira")), "--only", "again")
        self.assertEqual(code, 1)
        self.assertIn("should have one ticket Logic App, and has 2: jira, servicenow", err)

    def test_several_scenarios_run_together_and_one_failure_fails_the_suite(self):
        fake = FakeSoar()
        picked = {"one": lambda bench, case: "did it", "two": lambda bench, case: soc_suite.expect(False, "it did not")}
        bench = soc_suite.Bench(soc_live.Sentinel(fake, soc_live.Estate("dev", soc_live.read_brand())), None, "no desk", 1)
        lines = []
        results = soc_live.together({name: soc_suite.running(bench, scenario) for name, scenario in picked.items()}, lines.append)
        self.assertEqual(results, {"one": ("PASS", "did it"), "two": ("FAIL", "it did not")})
        self.assertEqual(soc_live.summary(results, lines.append), 1)

    def test_what_a_scenario_set_up_is_undone_when_it_fails(self):
        undone = []

        def scenario(bench, case):
            case.undo.append(lambda: undone.append("task closed"))
            raise soc_live.Failed("something else went wrong")

        with self.assertRaises(soc_live.Failed):
            soc_suite.running(None, scenario)(lambda line: None)
        self.assertEqual(undone, ["task closed"])


class DeskForTests(unittest.TestCase):
    def test_servicenow_takes_its_own_names_first(self):
        desk, why = soc_suite.desk_for("servicenow", {"SERVICENOW_INSTANCE_URL": "example", "SERVICENOW_PASSWORD": "secret"})
        self.assertEqual((desk.system, why, desk.instance.base, desk.host), ("servicenow", "", "https://example.service-now.com", "example.service-now.com"))

    def test_servicenow_takes_ldos_sign_in_only_for_ldos_instance(self):
        ldo = {"SNOW_INSTANCE_URL": "https://example.service-now.com", "SNOW_INSTANCE_USERNAME": "admin", "SNOW_INSTANCE_PASSWORD": "secret"}
        desk, _ = soc_suite.desk_for("servicenow", {**ldo, "SERVICENOW_INSTANCE_URL": "https://example.service-now.com/"})
        self.assertIsNotNone(desk)
        desk, why = soc_suite.desk_for("servicenow", {**ldo, "SERVICENOW_INSTANCE_URL": "https://other.service-now.com"})
        self.assertIsNone(desk)
        self.assertIn("SERVICENOW_PASSWORD is not set", why)

    def test_nothing_set_means_no_desk_and_no_prompt(self):
        self.assertEqual(soc_suite.desk_for("servicenow", {}), (None, "SERVICENOW_INSTANCE_URL is not set, so tickets are not read in ServiceNow itself"))
        self.assertEqual(soc_suite.desk_for("jira", {"JIRA_EMAIL": "sam@example.com"})[0], None)
        self.assertEqual(soc_suite.desk_for("servicenow", {"SERVICENOW_PASSWORD": "x"}, enabled=False)[1], "the ticket system itself was left out (--no-ticket-system)")

    def test_jira_takes_either_set_of_names(self):
        desk, _ = soc_suite.desk_for("jira", {"JIRA_INSTANCE": "example.atlassian.net", "JIRA_EMAIL": "sam@example.com", "JIRA_TOKEN": "token"})
        self.assertEqual((desk.system, desk.base), ("jira", "https://example.atlassian.net"))

    def test_a_sign_in_is_never_sent_to_anything_but_an_https_instance(self):
        for url in ("http://example.service-now.com", "https://example.service-now.com/api", "https://example.service-now.com?x=1"):
            desk, why = soc_suite.desk_for("servicenow", {"SERVICENOW_INSTANCE_URL": url, "SERVICENOW_PASSWORD": "secret"})
            self.assertIsNone(desk, url)
            self.assertIn("not the https address of an instance alone", why)

    def test_a_ticket_system_the_suite_does_not_know(self):
        self.assertEqual(soc_suite.desk_for("github", {}), (None, "the suite does not know the ticket system github"))


class SignedInTests(unittest.TestCase):
    def azure(self, stdout, code=0):
        done = mock.Mock(returncode=code, stdout=stdout, stderr="the signed-in identity is not a user")
        return soc_live.Azure(run=lambda *arguments, **options: done)

    def test_the_owner_is_whoever_is_signed_in_by_id_and_by_name(self):
        # As `az ... --query "[a, b, c]" --output tsv` writes them: one value to a line.
        found = self.azure("66666666-6666-6666-6666-666666666666\nsam@example.com\nSam Example\n").signed_in_user()
        self.assertEqual(found, PERSON)

    def test_a_service_principal_is_nobody_to_give_an_incident_to(self):
        for azure in (self.azure("", code=1), self.azure("\n")):
            with self.assertRaises(soc_live.Failed):
                azure.signed_in_user()


class SweepGraceTests(unittest.TestCase):
    def test_the_waiting_period_is_read_from_the_deployed_sweep_and_defaults_when_it_does_not_say(self):
        for grace, expected in ((45, 45), (0, 20)):
            sentinel = soc_live.Sentinel(FakeSoar(grace=grace), soc_live.Estate("dev", soc_live.read_brand()))
            self.assertEqual(sentinel.sweep_grace_minutes(), expected)


class FakeInstance:
    """The Table API as the ServiceNow desk calls it."""

    def __init__(self, record):
        self.base = "https://example.service-now.com"
        self.record = record
        self.calls = []

    def call(self, method, path, query=None, body=None):
        self.calls.append((method, path, query, body))
        if method == "PATCH" and path.startswith("/api/now/table/sn_si_incident/"):
            self.record["active"] = "false"
            return self.record
        if method == "POST":
            return {"sys_id": "task1"}
        if method == "GET" and path == "/api/now/table/sys_journal_field":
            return [{"value": "newest"}, {"value": "oldest"}]
        if method == "GET" and query["sysparm_query"].startswith("correlation_id="):
            return [{"number": "SIR0010001"}, {"number": "SIR0010002"}]
        if method == "GET" and path == "/api/now/table/task":
            return [self.record]
        if method == "GET":
            return [{"severity": "3"}]
        return None


def security_incident(**more):
    return {"sys_id": "abc123", "number": "SIR0010001", "active": "true", "short_description": f"{soc_live.TEST_MARK} of the ticket automation", "description": "Text", "correlation_id": "x", "sys_class_name": "sn_si_incident", **more}


class ServiceNowDeskTests(unittest.TestCase):
    def test_a_ticket_is_read_by_number_from_the_table_it_is_in(self):
        instance = FakeInstance(security_incident())
        ticket = soc_suite.ServiceNowDesk(instance).ticket("SIR0010001")
        self.assertEqual((ticket["state"], ticket["severity"], ticket["title"]), ("open", "3", f"{soc_live.TEST_MARK} of the ticket automation"))
        self.assertEqual(instance.calls[0][1:3], ("/api/now/table/task", {"sysparm_query": "number=SIR0010001", "sysparm_fields": "sys_id,number,active,short_description,description,correlation_id,sys_class_name", "sysparm_limit": "1"}))
        self.assertEqual(instance.calls[1][1], "/api/now/table/sn_si_incident")

    def test_a_number_that_is_not_one_never_reaches_the_query(self):
        instance = FakeInstance(security_incident())
        with self.assertRaisesRegex(soc_live.Failed, "is not a ServiceNow ticket number"):
            soc_suite.ServiceNowDesk(instance).ticket("SIR0010001^ORactive=true")
        self.assertEqual(instance.calls, [])

    def test_the_tickets_of_a_correlation_id_and_the_notes_newest_first(self):
        desk = soc_suite.ServiceNowDesk(FakeInstance(security_incident()))
        self.assertEqual(desk.tickets_for("55555555-5555-5555-5555-555555555555"), ["SIR0010001", "SIR0010002"])
        self.assertEqual(desk.notes("SIR0010001"), ["newest", "oldest"])
        with self.assertRaises(soc_live.Failed):
            desk.tickets_for("x^ORactive=true")

    def test_a_test_ticket_is_closed_by_hand_with_a_note(self):
        instance = FakeInstance(security_incident())
        soc_suite.ServiceNowDesk(instance).close_by_hand("SIR0010001", "Closed by the suite.")
        patch = next(call for call in instance.calls if call[0] == "PATCH")
        self.assertEqual(patch[1], "/api/now/table/sn_si_incident/abc123")
        self.assertEqual(patch[3], {"state": "3", "close_notes": "Closed by the suite.", "work_notes": "Closed by the suite."})

    def test_a_ticket_no_test_raised_is_never_closed_or_held(self):
        instance = FakeInstance(security_incident(short_description="Phishing reported by a user"))
        desk = soc_suite.ServiceNowDesk(instance)
        for act in (lambda: desk.close_by_hand("SIR0010001", "note"), lambda: desk.hold("SIR0010001")):
            with self.assertRaisesRegex(soc_live.Failed, "is not a test's ticket"):
                act()
        self.assertFalse([call for call in instance.calls if call[0] != "GET"])

    def test_a_hold_is_an_open_response_task_on_the_ticket_and_a_release_closes_it(self):
        instance = FakeInstance(security_incident())
        desk = soc_suite.ServiceNowDesk(instance)
        held = desk.hold("SIR0010001")
        desk.release(held)
        post, patch = (call for call in instance.calls if call[0] != "GET")
        self.assertEqual((post[1], post[3]["parent"], post[3]["state"]), ("/api/now/table/sn_si_task", "abc123", "10"))
        self.assertEqual((patch[1], patch[3]["state"]), ("/api/now/table/sn_si_task/task1", "3"))

    def test_a_ticket_in_another_table_is_not_held_or_closed_by_hand(self):
        desk = soc_suite.ServiceNowDesk(FakeInstance(security_incident(sys_class_name="incident")))
        with self.assertRaises(soc_live.Skipped):
            desk.hold("SIR0010001")
        with self.assertRaises(soc_live.Skipped):
            desk.close_by_hand("SIR0010001", "note")


class FakeOpener:
    """Jira's REST API as the Jira desk calls it."""

    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    def open(self, request, timeout=None):
        body = json.loads(request.data) if request.data else None
        self.requests.append((request.get_method(), request.full_url, body, request.get_header("Authorization")))
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "refused", {}, io.BytesIO(b"{}"))
        return contextlib.closing(io.BytesIO(json.dumps(answer).encode()))


def issue(category="new", summary=None):
    document = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "What happened"}]}]}
    return {"fields": {"summary": summary or f"{soc_live.TEST_MARK} of the ticket automation", "status": {"statusCategory": {"key": category}}, "priority": {"name": "Low"}, "description": document}}


class JiraDeskTests(unittest.TestCase):
    def desk(self, *answers):
        opener = FakeOpener(list(answers))
        return soc_suite.JiraDesk("https://example.atlassian.net/", "sam@example.com", "token", opener), opener

    def test_an_issue_is_open_until_its_status_is_a_done_one(self):
        desk, opener = self.desk(issue(), issue("done"))
        self.assertEqual(desk.ticket("SOC-12"), {"number": "SOC-12", "state": "open", "title": f"{soc_live.TEST_MARK} of the ticket automation", "description": "What happened", "severity": "Low"})
        self.assertEqual(desk.ticket("SOC-12")["state"], "closed")
        self.assertEqual(opener.requests[0][:2], ("GET", "https://example.atlassian.net/rest/api/3/issue/SOC-12?fields=summary,status,priority,description"))
        self.assertTrue(opener.requests[0][3].startswith("Basic "))

    def test_the_issues_of_a_correlation_id_are_searched_for_by_the_apps_property(self):
        desk, opener = self.desk({"issues": [{"key": "SOC-12"}]})
        self.assertEqual(desk.tickets_for("55555555-5555-5555-5555-555555555555"), ["SOC-12"])
        method, url, body, _ = opener.requests[0]
        self.assertEqual((method, url), ("POST", "https://example.atlassian.net/rest/api/3/search/jql"))
        self.assertEqual(body["jql"], 'socCorrelationId = "55555555-5555-5555-5555-555555555555" ORDER BY created ASC')

    def test_an_issue_is_closed_by_hand_through_a_way_to_a_done_status(self):
        ways = {"transitions": [{"id": "11", "to": {"statusCategory": {"key": "indeterminate"}}}, {"id": "31", "to": {"statusCategory": {"key": "done"}}}]}
        desk, opener = self.desk(issue(), ways, {}, {}, issue("done"))
        desk.close_by_hand("SOC-12", "Closed by the suite.")
        self.assertEqual(opener.requests[3][:3], ("POST", "https://example.atlassian.net/rest/api/3/issue/SOC-12/transitions", {"transition": {"id": "31"}}))

    def test_an_issue_with_no_way_to_done_is_not_closed(self):
        desk, _ = self.desk(issue(), {"transitions": [{"id": "11", "to": {"statusCategory": {"key": "indeterminate"}}}]})
        with self.assertRaisesRegex(soc_live.Skipped, "offers no way to a done status"):
            desk.close_by_hand("SOC-12", "note")

    def test_an_issue_no_test_raised_is_left_alone(self):
        desk, opener = self.desk(issue(summary="Phishing reported by a user"))
        with self.assertRaisesRegex(soc_live.Failed, "is not a test's ticket"):
            desk.close_by_hand("SOC-12", "note")
        self.assertEqual(len(opener.requests), 1)

    def test_a_key_that_is_not_one_never_reaches_jira_and_a_refusal_is_a_failure(self):
        desk, opener = self.desk(403)
        with self.assertRaisesRegex(soc_live.Failed, "is not a Jira issue key"):
            desk.ticket("SOC-12/../../myself")
        self.assertEqual(opener.requests, [])
        with self.assertRaisesRegex(soc_live.Failed, "Jira refused GET /rest/api/3/issue/SOC-12 with HTTP 403"):
            desk.ticket("SOC-12")

    def test_only_an_https_site_with_nothing_after_the_host_is_taken(self):
        for site in ("http://example.atlassian.net", "https://example.atlassian.net/wiki", "example"):
            with self.assertRaises(soc_live.Failed):
                soc_suite.JiraDesk(site, "sam@example.com", "token")

    def test_a_redirect_is_never_followed_with_the_sign_in(self):
        desk = soc_suite.JiraDesk("https://example.atlassian.net", "sam@example.com", "token")
        self.assertEqual(desk.host, "example.atlassian.net")
        self.assertTrue(any(isinstance(handler, soc_suite.NoRedirects) for handler in desk.opener.handlers))
        with self.assertRaisesRegex(soc_live.Failed, "a redirect to elsewhere.example, which is not followed with a sign-in"):
            soc_suite.NoRedirects().redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/collect?x=1")

    def test_nothing_holds_a_jira_issue_open(self):
        desk, _ = self.desk()
        with self.assertRaises(soc_live.Skipped):
            desk.hold("SOC-12")


if __name__ == "__main__":
    unittest.main()
