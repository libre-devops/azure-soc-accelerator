#!/usr/bin/env python3
"""Tests for scripts/soc_live.py, against a stand-in for Azure held in memory.

The stand-in answers the calls the script makes to Azure Resource Manager and Log Analytics, and
moves a story on each time the script would wait, so the tests reach nothing and wait for nothing.
They prove what the script sends and how it reads what comes back. They do not prove how Sentinel
or Logic Apps behave: `just e2e` against a deployment does that.

Run: python3 -m unittest discover -s tests/scripts
"""

import contextlib
import copy
import io
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import soc_live  # noqa: E402  (the path is set on the line above)

SUBSCRIPTION = "00000000-0000-0000-0000-000000000000"
WORKSPACE_GUID = "44444444-4444-4444-4444-444444444444"
PREFIX = "logic-ldo-uks-dev-"
WORKFLOWS = ("dispatcher", "responder-default", "responder-identity", "sync", "sweep", "ticket-servicenow")
TICKET = "Ticket SIR0010001 (servicenow) holds this incident: https://example.service-now.com/nav_to.do?x=1. Correlation id: {name}."


def run(run_id, status, start="2026-12-20T19:00:00Z", error=None):
    properties = {"startTime": start, "status": status}
    if error:
        properties["error"] = {"message": error}
    return {"name": run_id, "properties": properties}


class FakeAzure:
    """Azure as the script sees it: an incident, the SOAR's runs, comments and rows.

    story is a list of changes; each time the script waits, the next one happens.
    """

    def __init__(self, incident=None, story=()):
        self.incident = incident
        self.story = list(story)
        self.clock = 0.0
        self.runs = {}
        self.comments = []
        self.rows = []
        self.puts = []
        self.deleted = []
        self.queries = []

    def subscription(self):
        return SUBSCRIPTION

    def wait(self, seconds):
        self.clock += seconds
        if self.story:
            self.story.pop(0)(self)

    def now(self):
        """The time as the script's waits see it: it moves only when the script would have waited, so
        a wait for something that never happens gives up at once, and no test spends real minutes."""
        return self.clock

    def touch(self):
        """Sentinel gives an incident a new etag whenever anything is written to it."""
        self.incident["etag"] = f'"{int(self.incident["etag"].strip(chr(34))) + 1}"'

    def comment(self, message, time="2026-12-20T19:00:05Z"):
        """A comment, as a responder leaves one: it moves the incident's etag too."""
        self.comments.append({"createdTimeUtc": time, "message": message})
        self.touch()

    def arm_list(self, path, api_version, what, parameters=None, passed_on=False):
        """A list read to its last page. The runs of a correlation id are read this way, and nothing
        else is here: Azure cuts a Logic App's runs into pages before it applies the filter, so the
        first page alone can miss a run."""
        assert path.endswith("/runs") and parameters["$top"] == soc_live.RUN_PAGE, (path, parameters)
        return self.arm("GET", path, api_version, what, parameters=parameters)["value"]

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        # Every answer is a copy, as Azure's are: what the script holds goes stale when Azure moves on.
        if method == "GET" and path.endswith("/workspaces/log-ldo-uks-dev-001"):
            return {"properties": {"customerId": WORKSPACE_GUID}}
        if method == "GET" and path.endswith("/providers/Microsoft.SecurityInsights/incidents"):
            number = int(parameters["$filter"].rsplit(" ", 1)[1])
            found = self.incident and self.incident["properties"].get("incidentNumber") == number
            return {"value": [copy.deepcopy(self.incident)] if found else []}
        if method == "GET" and path.endswith("/comments"):
            return {"value": [{"properties": comment} for comment in self.comments]}
        if method == "GET" and "/incidents/" in path:
            if self.incident is None or path.rsplit("/", 1)[1] != self.incident["name"]:
                raise soc_live.Failed(f"Could not {what}: HTTP 404. Not found.", status=404)
            return copy.deepcopy(self.incident)
        if method == "PUT" and "/incidents/" in path:
            name = path.rsplit("/", 1)[1]
            self.puts.append(body)
            if self.incident is None:
                self.incident = {"name": name, "etag": '"1"', "properties": {**body["properties"], "incidentNumber": 7}}
            else:
                if body.get("etag") not in (None, self.incident["etag"]):
                    raise soc_live.Failed(
                        f"Could not {what}: HTTP 409. Newer version of resource '{name}' exists. Data was not saved", status=409,
                    )
                self.incident["properties"].update(body["properties"])
                self.touch()
            if self.story and body["properties"]["status"] in ("New", "Closed"):
                self.story.pop(0)(self)
            return copy.deepcopy(self.incident)
        if method == "DELETE" and "/incidents/" in path:
            self.deleted.append(path.rsplit("/", 1)[1])
            self.incident = None
            return {}
        if method == "GET" and path.endswith("/providers/Microsoft.Logic/workflows"):
            return {"value": [{"name": PREFIX + name} for name in WORKFLOWS]}
        if method == "GET" and path.endswith("/runs"):
            assert parameters["$filter"].startswith("ClientTrackingId eq '"), parameters
            return {"value": self.runs.get(path.split("/")[-2][len(PREFIX):], [])}
        raise AssertionError(f"An unexpected call: {method} {path}")

    def query(self, workspace_guid, kql, what, timespan=None):
        assert workspace_guid == WORKSPACE_GUID
        self.queries.append((kql, timespan))
        return self.rows


class FakeStandardAzure(FakeAzure):
    """The same estate on the enterprise tier: no Consumption Logic App, and one Logic App Standard
    app for each workflow. Every call it is sent is kept, to see where each went."""

    def __init__(self, *arguments, **options):
        super().__init__(*arguments, **options)
        self.calls = []
        self.passed_on = []

    def tenant_id(self):
        return "11111111-1111-1111-1111-111111111111"

    def arm_list(self, path, api_version, what, parameters=None, passed_on=False):
        self.passed_on.append(passed_on)
        return super().arm_list(path, api_version, what, parameters=parameters)

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        self.calls.append((method, path, api_version, body))
        if method == "GET" and path.endswith("/providers/Microsoft.Logic/workflows"):
            return {"value": []}
        if method == "GET" and path.endswith("/providers/Microsoft.Web/sites"):
            # Another app in the resource group is not one of the SOAR's.
            return {"value": [{"name": PREFIX + name} for name in WORKFLOWS] + [{"name": "func-someone-elses"}]}
        if method == "GET" and path.endswith("/triggers"):
            return {"value": [{"name": "Recurrence"}]}
        if method == "POST" and (path.endswith("/run") or path.endswith("/runPlaybook")):
            return {}
        if method == "POST" and path.endswith("/listCallbackUrl"):
            return {"value": "https://made-up.example/trigger"}
        return super().arm(method, path, api_version, what, body=body, parameters=parameters)


def incident(number=7, status="New", **properties):
    return {
        "name": "55555555-5555-5555-5555-555555555555",
        "etag": '"7"',
        "properties": {
            "incidentNumber": number,
            "title": "Something happened",
            "description": "What happened",
            "severity": "Medium",
            "status": status,
            "owner": {"objectId": None, "email": None, "assignedTo": None, "userPrincipalName": None, "ownerType": None},
            "labels": [],
            "providerName": "Azure Sentinel",
            "createdTimeUtc": "2026-12-20T19:00:00Z",
            **properties,
        },
    }


def main(fake, *arguments):
    out, err = io.StringIO(), io.StringIO()
    with (
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
        mock.patch.object(soc_live.time, "sleep", fake.wait),
        mock.patch.object(soc_live.time, "monotonic", fake.now),
    ):
        try:
            code = soc_live.main(["--environment", "dev", *arguments], azure=fake)
        except SystemExit as stopped:
            code = stopped.code
    return code, out.getvalue(), err.getvalue()


class ProgressTests(unittest.TestCase):
    def test_a_line_reaches_a_pipe_as_it_is_written(self):
        piped = io.BytesIO()
        stream = io.TextIOWrapper(piped, encoding="utf-8")
        stream.write("before\n")
        self.assertEqual(piped.getvalue(), b"", "a pipe is given nothing until the buffer fills")
        soc_live.show_progress(stream)
        stream.write("Raised incident 1.\n")
        self.assertEqual(piped.getvalue(), b"before\nRaised incident 1.\n")

    def test_a_stream_that_cannot_be_changed_is_left_alone(self):
        soc_live.show_progress(io.StringIO())


class NamesTests(unittest.TestCase):
    def test_the_names_are_the_ones_the_stacks_give(self):
        # A made-up organisation and region, and the names built from them here: `just rebrand`
        # rewrites a written-out resource name and leaves a code on its own alone, so a name written
        # out beside its codes would stop matching them after a rename.
        brand = {"short": "abc", "loc": "xyz"}
        estate = soc_live.Estate("tst", brand)
        stem = "-".join((brand["short"], brand["loc"], "tst"))
        self.assertEqual(
            (estate.platform_rg, estate.workspace, estate.soar_rg, estate.logic_prefix, estate.health_action_group),
            (f"rg-{stem}-001", f"log-{stem}-001", f"rg-{stem}-002", f"logic-{stem}-", f"ag-{stem}-001"),
        )

    def test_the_brand_is_read_from_the_repository(self):
        brand = soc_live.read_brand()
        self.assertTrue(brand["short"] and brand["loc"])


class RaiseTests(unittest.TestCase):
    def test_a_test_incident_is_new_and_low(self):
        fake = FakeAzure()
        code, out, _ = main(fake, "raise")
        self.assertEqual(code, 0)
        properties = fake.puts[0]["properties"]
        self.assertEqual((properties["status"], properties["severity"], properties["title"]), ("New", "Low", soc_live.TEST_TITLE))
        self.assertNotIn("labels", properties)
        self.assertRegex(fake.incident["name"], soc_live.GUID)
        self.assertIn("Raised incident 7", out)

    def test_a_responder_is_named_by_its_route_label(self):
        fake = FakeAzure()
        main(fake, "raise", "--responder", "identity", "--severity", "Medium")
        self.assertEqual(fake.puts[0]["properties"]["labels"], [{"labelName": "route:identity"}])
        self.assertEqual(fake.puts[0]["properties"]["severity"], "Medium")

    def test_a_responder_that_is_not_a_key_is_refused(self):
        code, _, err = main(FakeAzure(), "raise", "--responder", "Identity; drop")
        self.assertEqual(code, 2)
        self.assertIn("--responder must be a responder's key", err)

    def test_an_incident_labelled_for_no_ticket_is_raised_but_never_waited_on(self):
        fake = FakeAzure()
        code, out, _ = main(fake, "raise", "--responder", "skipped")
        self.assertEqual(code, 0)
        self.assertEqual(fake.puts[0]["properties"]["labels"], [{"labelName": "route:skipped"}])
        self.assertIn("labelled route:skipped", out)
        for arguments in (("raise", "--responder", "skipped", "--wait"), ("e2e", "--responder", "skipped")):
            fake = FakeAzure()
            code, _, err = main(fake, *arguments)
            self.assertEqual((code, fake.puts), (2, []), arguments)
            self.assertIn("--responder skipped leaves the incident without a ticket, by design", err)

    def test_the_description_is_the_tests_own_unless_one_is_given(self):
        fake = FakeAzure()
        main(fake, "raise")
        self.assertEqual(fake.puts[0]["properties"]["description"], soc_live.TEST_DESCRIPTION)
        fake = FakeAzure()
        main(fake, "raise", "--description", "Line one\n\tLine two with a \"quote\"")
        self.assertEqual(fake.puts[0]["properties"]["description"], "Line one\n\tLine two with a \"quote\"")

    def test_an_incident_can_be_raised_with_no_description_at_all(self):
        fake = FakeAzure()
        code, _, _ = main(fake, "raise", "--no-description", "--severity", "Informational")
        self.assertEqual(code, 0)
        self.assertNotIn("description", fake.puts[0]["properties"])


class DeleteTests(unittest.TestCase):
    def test_a_test_incident_is_deleted(self):
        fake = FakeAzure(incident(title=soc_live.TEST_TITLE))
        code, out, _ = main(fake, "delete", "7")
        self.assertEqual((code, fake.deleted), (0, ["55555555-5555-5555-5555-555555555555"]))
        self.assertIn("Deleted incident 7.", out)
        self.assertIn("close it by hand", out)

    def test_a_test_incident_under_a_title_of_its_own_is_deleted(self):
        fake = FakeAzure(incident(title=f"{soc_live.TEST_MARK}: an incident with no description"))
        code, _, _ = main(fake, "delete", "7")
        self.assertEqual((code, len(fake.deleted)), (0, 1))

    def test_an_incident_that_is_not_a_test_is_left_alone(self):
        fake = FakeAzure(incident(title="Something happened"))
        code, _, err = main(fake, "delete", "7")
        self.assertEqual((code, fake.deleted), (1, []))
        self.assertIn("is not a test incident", err)

    def test_an_incident_that_only_mentions_the_mark_is_left_alone(self):
        fake = FakeAzure(incident(title=f"Phishing, not an {soc_live.TEST_MARK}"))
        code, _, _ = main(fake, "delete", "7")
        self.assertEqual((code, fake.deleted), (1, []))

    def test_an_incident_that_is_not_there_is_said_so(self):
        code, _, err = main(FakeAzure(), "delete", "9")
        self.assertEqual(code, 1)
        self.assertIn("There is no incident 9", err)


class CloseTests(unittest.TestCase):
    def test_the_incident_is_kept_and_the_classification_set(self):
        fake = FakeAzure(incident(labels=[{"labelName": "route:identity", "labelType": "User"}]))
        code, out, _ = main(fake, "close", "7", "--comment", "Checked with the owner.")
        self.assertEqual(code, 0)
        body = fake.puts[0]
        self.assertEqual(body["etag"], '"7"')
        self.assertEqual(
            body["properties"],
            {
                "title": "Something happened",
                "description": "What happened",
                "severity": "Medium",
                "labels": [{"labelName": "route:identity"}],
                "status": "Closed",
                "classification": "BenignPositive",
                "classificationReason": "SuspiciousButExpected",
                "classificationComment": "Checked with the owner.",
            },
        )
        self.assertIn("Closed incident 7 as BenignPositive (SuspiciousButExpected).", out)

    def test_an_owner_is_kept(self):
        owner = {"objectId": "66666666-6666-6666-6666-666666666666", "email": "sam@example.com", "assignedTo": "Sam", "userPrincipalName": "sam@example.com", "ownerType": "User"}
        fake = FakeAzure(incident(owner=owner))
        main(fake, "close", "7")
        self.assertEqual(fake.puts[0]["properties"]["owner"], owner)

    def test_undetermined_takes_no_reason(self):
        fake = FakeAzure(incident())
        main(fake, "close", "7", "--classification", "Undetermined")
        self.assertNotIn("classificationReason", fake.puts[0]["properties"])

    def test_a_reason_the_classification_does_not_take_is_refused(self):
        fake = FakeAzure(incident())
        code, _, err = main(fake, "close", "7", "--classification", "FalsePositive", "--reason", "SuspiciousActivity")
        self.assertEqual(code, 1)
        self.assertIn("does not take the reason SuspiciousActivity with FalsePositive", err)
        self.assertEqual(fake.puts, [])

    def test_a_closed_incident_is_left_alone(self):
        fake = FakeAzure(incident(status="Closed"))
        code, _, err = main(fake, "close", "7")
        self.assertEqual(code, 1)
        self.assertIn("already closed", err)
        self.assertEqual(fake.puts, [])

    def test_an_incident_that_is_not_there_is_said_so(self):
        code, _, err = main(FakeAzure(incident()), "close", "99")
        self.assertEqual(code, 1)
        self.assertIn("There is no incident 99 in log-ldo-uks-dev-001.", err)

    def test_waiting_for_the_close_counts_only_the_runs_it_started(self):
        def closing(fake):
            fake.runs["dispatcher"].append(run("d2", "Succeeded"))
            fake.runs["sync"] = [run("s1", "Running")]

        def closed(fake):
            fake.runs["sync"] = [run("s1", "Succeeded")]
            fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

        def recorded(fake):
            fake.rows = fake.rows + [{"Stage": "closed", "TicketNumber": "SIR0010001", "Detail": ""}]

        fake = FakeAzure(incident(), story=[closing, closed, recorded])
        # The runs that opened the ticket were there before the close, and do not count for it.
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "ticket-servicenow": [run("t1", "Succeeded")]}
        fake.rows = [{"Stage": "opened", "TicketNumber": "SIR0010001", "Detail": ""}]
        fake.comment(TICKET.format(name=fake.incident["name"]))
        code, out, err = main(fake, "close", "7", "--wait")
        self.assertEqual(code, 0, err)
        self.assertIn("The ticket was asked to close: dispatcher Succeeded, sync Succeeded, ticket-servicenow Succeeded.", out)
        self.assertIn("Ticket SIR0010001 is closed.", out)

    def test_a_close_the_ticket_system_holds_fails_and_says_why(self):
        # The runs all succeed when a close is held: only the row says the ticket is still open.
        def closing(fake):
            fake.runs["dispatcher"].append(run("d2", "Succeeded"))
            fake.runs["sync"] = [run("s1", "Succeeded")]
            fake.runs["ticket-servicenow"] += [run("t2", "Succeeded"), run("t3", "Succeeded")]

        def recorded(fake):
            fake.rows = fake.rows + [{"Stage": "held", "TicketNumber": "SIR0010001", "Detail": "The ticket could not be closed, and was told so. An open task holds it."}]

        fake = FakeAzure(incident(), story=[closing, recorded])
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "ticket-servicenow": [run("t1", "Succeeded")]}
        fake.rows = [{"Stage": "opened", "TicketNumber": "SIR0010001", "Detail": ""}]
        fake.comment(TICKET.format(name=fake.incident["name"]))
        code, out, err = main(fake, "close", "7", "--wait")
        self.assertEqual(code, 1)
        self.assertIn("The ticket system would not close ticket SIR0010001, which stays open: The ticket could not be closed, and was told so. An open task holds it.", err)
        self.assertNotIn("is closed.", out)

    def test_a_close_is_judged_by_its_own_row_and_not_by_an_earlier_one(self):
        # An incident closed, reopened and closed again: the first close's row is not this close's.
        def closing(fake):
            fake.runs["dispatcher"].append(run("d2", "Succeeded"))
            fake.runs["sync"] = [run("s1", "Succeeded")]
            fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

        def recorded(fake):
            fake.rows = fake.rows + [{"Stage": "held", "TicketNumber": "SIR0010001", "Detail": "An open task holds it."}]

        fake = FakeAzure(incident(), story=[closing, recorded])
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "ticket-servicenow": [run("t1", "Succeeded")]}
        fake.rows = [{"Stage": stage, "TicketNumber": "SIR0010001", "Detail": ""} for stage in ("opened", "closed", "reopened")]
        fake.comment(TICKET.format(name=fake.incident["name"]))
        code, _, err = main(fake, "close", "7", "--wait")
        self.assertEqual(code, 1)
        self.assertIn("The ticket system would not close ticket SIR0010001", err)

    def test_an_incident_with_no_ticket_is_closed_and_not_waited_for(self):
        # One left without a ticket by design: the dispatcher records its close, and no ticket Logic App runs.
        fake = FakeAzure(incident())
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "skipped": [run("k1", "Succeeded")]}
        fake.comment("No ticket is raised for this incident, by design: it carries the label route:skipped.")
        code, out, err = main(fake, "close", "7", "--wait")
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.puts[-1]["properties"]["status"], "Closed")
        self.assertIn("No comment on incident 7 names a ticket, so there is none to wait for.", out)
        self.assertEqual(fake.clock, 0.0)

    def test_a_sync_that_never_tells_the_ticket_fails(self):
        def closing(fake):
            fake.runs["sync"] = [run("s1", "Succeeded")]

        fake = FakeAzure(incident(), story=[closing])
        fake.runs = {"ticket-servicenow": [run("t1", "Succeeded")]}
        fake.comment(TICKET.format(name=fake.incident["name"]))
        code, _, err = main(fake, "close", "7", "--wait")
        self.assertEqual(code, 1)
        self.assertIn("sync finished without the ticket Logic App running", err)

    def test_a_close_that_loses_a_race_reads_the_incident_again(self):
        fake = FakeAzure(incident())
        read = fake.arm

        def arm(method, path, *arguments, **options):
            answer = read(method, path, *arguments, **options)
            # Something writes to the incident between the close's read and its PUT, once.
            if method == "GET" and path.endswith(fake.incident["name"]) and len(fake.comments) == 0:
                fake.comment("Something else wrote to the incident.")
            return answer

        fake.arm = arm
        code, _, err = main(fake, "close", "7")
        self.assertEqual(code, 0, err)
        self.assertEqual([body["etag"] for body in fake.puts], ['"7"', '"8"'])
        self.assertEqual(fake.incident["properties"]["status"], "Closed")

    def test_a_close_that_keeps_losing_the_race_gives_up(self):
        fake = FakeAzure(incident())
        read = fake.arm

        def arm(method, path, *arguments, **options):
            answer = read(method, path, *arguments, **options)
            if method == "GET" and path.endswith(fake.incident["name"]):
                fake.comment("Something else wrote to the incident.")
            return answer

        fake.arm = arm
        code, _, err = main(fake, "close", "7")
        self.assertEqual(code, 1)
        self.assertIn("HTTP 409. Newer version of resource", err)
        self.assertEqual(len(fake.puts), 3)
        self.assertEqual(fake.incident["properties"]["status"], "New")

    def test_a_refusal_that_is_not_a_race_is_not_tried_again(self):
        fake = FakeAzure(incident())
        read = fake.arm

        def arm(method, path, *arguments, **options):
            if method == "PUT":
                fake.puts.append(options.get("body"))
                raise soc_live.Failed("Could not close incident 7: HTTP 400. Bad request.", status=400)
            return read(method, path, *arguments, **options)

        fake.arm = arm
        code, _, err = main(fake, "close", "7")
        self.assertEqual(code, 1)
        self.assertIn("HTTP 400", err)
        self.assertEqual(len(fake.puts), 1)


class EndToEndTests(unittest.TestCase):
    def test_a_ticket_opened_closed_and_recorded_passes(self):
        def raised(fake):
            fake.runs = {"dispatcher": [run("d1", "Running")]}

        def opened(fake):
            fake.runs = {
                "dispatcher": [run("d1", "Succeeded")],
                "responder-default": [run("r1", "Succeeded")],
                "ticket-servicenow": [run("t1", "Succeeded")],
            }
            # The responder's comment moves the incident's etag, so the close must not use the
            # incident as it was raised.
            fake.comment(TICKET.format(name=fake.incident["name"]))

        def closing(fake):
            fake.runs["dispatcher"].append(run("d2", "Succeeded"))
            fake.runs["sync"] = [run("s1", "Running")]

        def closed(fake):
            fake.runs["sync"] = [run("s1", "Succeeded")]
            fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

        def recorded(fake):
            fake.rows = [{"Stage": stage, "Detail": ""} for stage in ("received", "claimed", "dispatched", "opened", "received", "dispatched", "closed")]

        fake = FakeAzure(story=[raised, opened, closing, closed, recorded])
        code, out, err = main(fake, "e2e")
        self.assertEqual(code, 0, err)
        self.assertIn("Ticket SIR0010001 (servicenow) is open", out)
        self.assertIn("PASS: incident 7 opened its ticket and closed it, and both are recorded.", out)
        self.assertEqual([body["properties"]["status"] for body in fake.puts], ["New", "Closed"])
        self.assertIn(f"where CorrelationId == '{fake.incident['name']}'", fake.queries[-1][0])

    def test_a_close_the_ticket_system_holds_fails_the_test_and_says_why(self):
        def raised(fake):
            fake.runs = {"dispatcher": [run("d1", "Running")]}

        def opened(fake):
            fake.runs = {"dispatcher": [run("d1", "Succeeded")], "responder-default": [run("r1", "Succeeded")], "ticket-servicenow": [run("t1", "Succeeded")]}
            fake.comment(TICKET.format(name=fake.incident["name"]))

        def closing(fake):
            fake.runs["dispatcher"].append(run("d2", "Succeeded"))
            fake.runs["sync"] = [run("s1", "Succeeded")]
            fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

        def recorded(fake):
            fake.rows = [{"Stage": stage, "TicketNumber": "SIR0010001", "Detail": "A workflow rule holds it." if stage == "held" else ""} for stage in ("received", "claimed", "dispatched", "opened", "received", "dispatched", "held")]

        fake = FakeAzure(story=[raised, opened, closing, recorded])
        code, out, err = main(fake, "e2e")
        self.assertEqual(code, 1)
        self.assertIn("The ticket system would not close ticket SIR0010001, which stays open: A workflow rule holds it.", err)
        self.assertNotIn("PASS", out)

    def test_a_failed_run_fails_and_leaves_the_incident_open(self):
        def raised(fake):
            fake.runs = {"dispatcher": [run("d1", "Running")]}

        def failed(fake):
            fake.runs = {
                "dispatcher": [run("d1", "Succeeded")],
                "responder-default": [run("r1", "Failed", start="2026-12-20T19:00:02Z", error="The ticket system refused the call")],
            }

        fake = FakeAzure(story=[raised, failed])
        code, out, err = main(fake, "e2e")
        self.assertEqual(code, 1)
        self.assertIn("The responder-default run that started at 19:00:02 ended Failed (The ticket system refused the call)", err)
        self.assertIn("Incident 7 is left open", out)
        self.assertEqual(len(fake.puts), 1)


ALERT_GUID = "12345678-1234-1234-1234-1234567890ab"
ALERT_TRACKING = f"alert-{ALERT_GUID}"
INTAKE_ID = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-ldo-uks-dev-002/providers/Microsoft.Logic/workflows/{PREFIX}intake"
CALLBACK = "https://prod-00.uksouth.logic.azure.com/workflows/x/triggers/When_called/paths/invoke?sp=x&sig=not-to-be-printed"
# Azure Monitor writes its test alert about a made-up subscription, which is how it is told from a real one.
TEST_ALERT = {
    "schemaId": "azureMonitorCommonAlertSchema",
    "data": {
        "essentials": {
            "alertId": f"/subscriptions/11111111-1111-1111-1111-111111111111/providers/Microsoft.AlertsManagement/alerts/{ALERT_GUID}",
            "alertRule": "test-logAlertRule-v2",
            "severity": "Sev3",
            "monitorCondition": "Fired",
        },
        "alertContext": {},
    },
}
RAISED = {"ticketSystem": "servicenow", "ticketId": "dee0", "ticketNumber": "SIR0010010", "ticketUrl": "https://example.service-now.com/x", "state": "open", "created": True}
FRESH = {"ticketSystem": "servicenow", "ticketId": "dee1", "ticketNumber": "SIR0010011", "ticketUrl": "https://example.service-now.com/y", "state": "open", "created": True}


APP = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-ldo-uks-dev-002/providers/Microsoft.Web/sites/{PREFIX}"
MANAGEMENT = "hostruntime/runtime/webhooks/workflow/api/management/workflows"


class StandardTests(unittest.TestCase):
    """The enterprise tier: each Logic App is the one workflow of a Logic App Standard app."""

    def sentinel(self, fake):
        # The names come from brand.toml, as they do when the script runs, so these tests hold for
        # an estate that has been renamed.
        return soc_live.Sentinel(fake, soc_live.Estate("dev", soc_live.read_brand()))

    def test_the_apps_are_found_when_there_is_no_consumption_logic_app(self):
        sentinel = self.sentinel(FakeStandardAzure())
        self.assertTrue(sentinel.is_standard())
        self.assertEqual(sentinel.workflows_by_name(), sorted(WORKFLOWS))

    def test_consumption_logic_apps_are_still_found_first(self):
        fake = FakeAzure()
        sentinel = self.sentinel(fake)
        self.assertFalse(sentinel.is_standard())
        self.assertEqual(sentinel.playbook_id("dispatcher"), f"{sentinel.workflows_path}/{PREFIX}dispatcher")
        self.assertEqual(sentinel.management("sweep"), (f"{sentinel.workflows_path}/{PREFIX}sweep", soc_live.LOGIC_API))

    def test_an_empty_resource_group_is_said_so(self):
        class Empty(FakeStandardAzure):
            def arm(self, method, path, api_version, what, body=None, parameters=None):
                if method == "GET" and path.endswith("/providers/Microsoft.Web/sites"):
                    return {"value": []}
                return super().arm(method, path, api_version, what, body=body, parameters=parameters)

        with self.assertRaisesRegex(soc_live.Failed, "is the SOAR applied"):
            self.sentinel(Empty()).workflows()

    def test_runs_are_read_from_the_workflow_inside_each_app(self):
        fake = FakeStandardAzure()
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "sync": [run("s1", "Failed", error="It broke")]}
        found = self.sentinel(fake).runs("55555555-5555-5555-5555-555555555555")
        self.assertEqual([(one["workflow"], one["id"], one["status"], one["error"]) for one in found], [("dispatcher", "d1", "Succeeded", ""), ("sync", "s1", "Failed", "It broke")])
        read = sorted(path for method, path, api, _ in fake.calls if path.endswith("/runs"))
        self.assertEqual(read, sorted(f"{APP}{name}/{MANAGEMENT}/{PREFIX}{name}/runs" for name in WORKFLOWS))
        self.assertEqual({api for method, path, api, _ in fake.calls if path.endswith("/runs")}, {soc_live.WEB_API})
        # Each read says its next page may be at the app's own address.
        self.assertEqual(fake.passed_on, [True] * len(WORKFLOWS))

    def test_sentinel_is_asked_to_run_the_dispatcher_by_its_app_and_workflow(self):
        fake = FakeStandardAzure(incident=incident())
        self.sentinel(fake).run_dispatcher(fake.incident)
        method, path, api, body = fake.calls[-1]
        self.assertTrue(path.endswith("/runPlaybook"))
        self.assertEqual(body["logicAppsResourceId"], f"{APP}dispatcher/workflows/{PREFIX}dispatcher")

    def test_a_timer_is_started_through_the_workflow_inside_its_app(self):
        fake = FakeStandardAzure()
        self.sentinel(fake).run_now("sweep")
        method, path, api, _ = fake.calls[-1]
        self.assertEqual((method, path, api), ("POST", f"{APP}sweep/{MANAGEMENT}/{PREFIX}sweep/triggers/Recurrence/run", soc_live.WEB_API))

    def test_the_sweeps_grace_is_the_stacks_default(self):
        fake = FakeStandardAzure()
        self.assertEqual(self.sentinel(fake).sweep_grace_minutes(), soc_live.SWEEP_GRACE_MINUTES)
        self.assertFalse([path for method, path, api, _ in fake.calls if path.endswith(f"{PREFIX}sweep")])

    def test_the_alert_test_says_it_does_not_run_here_yet(self):
        code, out, err = main(FakeStandardAzure(), "alert")
        self.assertEqual(code, 1, out)
        self.assertIn("The alert test does not run on the enterprise tier yet", err)

    def test_a_ticket_opened_closed_and_recorded_passes(self):
        def raised(fake):
            fake.runs = {"dispatcher": [run("d1", "Running")]}

        def opened(fake):
            fake.runs = {
                "dispatcher": [run("d1", "Succeeded")],
                "responder-default": [run("r1", "Succeeded")],
                "ticket-servicenow": [run("t1", "Succeeded")],
            }
            fake.comment(TICKET.format(name=fake.incident["name"]))

        def closing(fake):
            fake.runs["dispatcher"].append(run("d2", "Succeeded"))
            fake.runs["sync"] = [run("s1", "Running")]

        def closed(fake):
            fake.runs["sync"] = [run("s1", "Succeeded")]
            fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

        def recorded(fake):
            fake.rows = [{"Stage": stage, "Detail": ""} for stage in ("received", "claimed", "dispatched", "opened", "received", "dispatched", "closed")]

        fake = FakeStandardAzure(story=[raised, opened, closing, closed, recorded])
        code, out, err = main(fake, "e2e")
        self.assertEqual(code, 0, err)
        self.assertIn("PASS: incident 7 opened its ticket and closed it, and both are recorded.", out)


class SharedRunsTests(unittest.TestCase):
    """On the enterprise tier, one read of each app's runs serves every incident followed at once."""

    FIRST, SECOND = "55555555-5555-5555-5555-555555555555", "66666666-6666-6666-6666-666666666666"

    def run_of(self, name, tracking, start):
        return {"name": name, "properties": {"startTime": start, "status": "Succeeded", "correlation": {"clientTrackingId": tracking}}}

    def sentinel(self, fake=None):
        fake = fake or FakeStandardAzure()
        fake.listed = []
        runs = {
            "dispatcher": [self.run_of("run-3", self.SECOND, "2026-12-23T01:00:09Z"), self.run_of("run-1", self.FIRST, "2026-12-23T01:00:01Z")],
            # A correlation id is matched whatever its case.
            "ticket-servicenow": [self.run_of("run-2", self.FIRST.upper(), "2026-12-23T01:00:05Z")],
        }

        def arm_list(path, api_version, what, parameters=None, passed_on=False):
            workflow = path.split("/")[-2]
            fake.listed.append((workflow, parameters, passed_on))
            return copy.deepcopy(runs.get(workflow[len(PREFIX):], []))

        if isinstance(fake, FakeStandardAzure):
            fake.arm_list = arm_list
        sentinel = soc_live.Sentinel(fake, soc_live.Estate("dev", soc_live.read_brand()))
        moment, waits = [100.0], []

        def pause(seconds):
            waits.append(seconds)
            moment[0] += seconds

        sentinel.clock, sentinel.pause = (lambda: moment[0]), pause
        return sentinel, fake, moment, waits

    def test_one_read_of_each_app_serves_every_incident(self):
        sentinel, fake, _, waits = self.sentinel()
        sentinel.share_runs("2026-12-23T01:00:00")
        self.assertEqual([(run["id"], run["workflow"]) for run in sentinel.runs(self.FIRST)], [("run-1", "dispatcher"), ("run-2", "ticket-servicenow")])
        self.assertEqual([(run["id"], run["workflow"]) for run in sentinel.runs(self.SECOND)], [("run-3", "dispatcher")])
        self.assertEqual(sorted(workflow for workflow, _, _ in fake.listed), sorted(PREFIX + name for name in WORKFLOWS))
        for _, parameters, passed_on in fake.listed:
            self.assertEqual(parameters, {"$filter": "startTime ge 2026-12-23T01:00:00Z", "$top": soc_live.RUN_PAGE})
            self.assertTrue(passed_on)
        self.assertEqual(waits, [])

    def test_a_later_question_waits_for_the_next_read_and_an_app_is_read_no_more_often(self):
        sentinel, fake, moment, waits = self.sentinel()
        sentinel.share_runs("2026-12-23T01:00:00")
        app = PREFIX + "dispatcher"
        sentinel.shared_runs(app)
        moment[0] += 3
        # Asked three seconds after the last read began: what it is given must be newer than that.
        self.assertEqual(len(sentinel.shared_runs(app)), 2)
        self.assertEqual(waits, [soc_live.RUNS_SHARED_SECONDS - 3])
        self.assertEqual(len(fake.listed), 2)
        # A question no later than the read that has just been made shares it.
        sentinel.shared_runs(app)
        self.assertEqual(len(fake.listed), 2)

    def test_runs_are_not_shared_on_consumption(self):
        fake = FakeAzure()
        sentinel, _, _, _ = self.sentinel(fake)
        sentinel.share_runs("2026-12-23T01:00:00")
        self.assertIsNone(sentinel.shared_since)
        # The stand-in for Consumption takes only a read by correlation id.
        self.assertEqual(sentinel.runs(self.FIRST), [])

    def test_runs_are_shared_only_when_asked_for(self):
        sentinel, fake, _, _ = self.sentinel()
        sentinel.runs(self.FIRST)
        self.assertTrue(all(parameters["$filter"] == f"ClientTrackingId eq '{self.FIRST}'" for _, parameters, _ in fake.listed), fake.listed)

    def test_the_time_is_one_utc_writes(self):
        sentinel, _, _, _ = self.sentinel()
        for wrong in ("yesterday", "2026-12-23T01:00:00Z", "2026-12-23 01:00:00"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                sentinel.share_runs(wrong)


class ThrottledTests(unittest.TestCase):
    """A call Azure throttles, and one that meets a fault at Azure's end."""

    WEB = "https://management.azure.com/subscriptions/s/resourceGroups/rg/providers/Microsoft.Web/sites/app/hostruntime/runtime/webhooks/workflow/api/management/workflows/app/runs?api-version=2024-04-01"
    SENTINEL = "https://management.azure.com/subscriptions/s/resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/w/providers/Microsoft.SecurityInsights/incidents?api-version=2025-07-01-preview"

    def azure(self, answers):
        moment, waits, asked = [0.0], [], []

        def pause(seconds):
            waits.append(seconds)
            moment[0] += seconds

        def once(method, url, resource, body, what):
            asked.append(url)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        azure = soc_live.Azure(run=None, opener=None, clock=lambda: moment[0], pause=pause)
        azure.once = once
        return azure, asked, waits

    def throttled(self, retry_after=None):
        return soc_live.Failed("Could not list the runs: HTTP 429. Throttled.", status=429, retry_after=retry_after)

    def test_what_is_throttled_is_the_resource_provider_the_address_ends_in(self):
        self.assertEqual(soc_live.throttled_by(self.WEB), "microsoft.web")
        self.assertEqual(soc_live.throttled_by(self.SENTINEL), "microsoft.securityinsights")
        self.assertEqual(soc_live.throttled_by("https://api.loganalytics.io/v1/workspaces/w/query"), "api.loganalytics.io")

    def test_a_throttled_call_is_made_again_after_a_longer_wait_each_time(self):
        azure, asked, waits = self.azure([self.throttled(), self.throttled(), self.throttled(), {"value": []}])
        self.assertEqual(azure.call("GET", self.WEB, None, None, "list the runs"), {"value": []})
        self.assertEqual(waits, [5, 10, 20])
        self.assertEqual(len(asked), 4)

    def test_a_throttled_write_is_made_again_too(self):
        azure, asked, waits = self.azure([self.throttled(), {}])
        self.assertEqual(azure.call("PUT", self.SENTINEL, None, {"properties": {}}, "write the incident"), {})
        self.assertEqual(waits, [5])

    def test_the_wait_azure_asks_for_is_the_one_kept(self):
        azure, _, waits = self.azure([self.throttled(retry_after=17), {}])
        azure.call("GET", self.WEB, None, None, "list the runs")
        self.assertEqual(waits, [17])

    def test_a_call_throttled_every_time_is_given_up(self):
        azure, asked, waits = self.azure([self.throttled() for _ in range(soc_live.THROTTLED_ATTEMPTS)])
        with self.assertRaisesRegex(soc_live.Failed, "HTTP 429"):
            azure.call("GET", self.WEB, None, None, "list the runs")
        self.assertEqual(len(asked), soc_live.THROTTLED_ATTEMPTS)
        self.assertEqual(waits, [5, 10, 20, 40, 60, 60, 60, 60])

    def test_every_call_to_the_provider_that_throttled_waits_and_no_other_does(self):
        azure, asked, waits = self.azure([{}, {}])
        # As another thread's throttled call leaves it: Microsoft.Web takes calls again in twelve seconds.
        azure.held["microsoft.web"] = 12.0
        azure.call("GET", self.SENTINEL, None, None, "list the incidents")
        self.assertEqual(waits, [])
        azure.call("GET", self.WEB, None, None, "list the runs")
        self.assertEqual(waits, [12.0])
        self.assertEqual(len(asked), 2)

    def test_a_read_of_an_app_that_is_restarting_is_made_for_about_four_minutes(self):
        away = lambda: soc_live.Failed(  # noqa: E731
            'Could not list the runs: HTTP 400. {"Code":"BadRequest","Message":"Encountered an error (ServiceUnavailable) from host runtime."}', status=400,
        )
        slow = lambda: soc_live.Failed("Could not list the runs: HTTP 408. The operation timed out and could not be completed.", status=408)  # noqa: E731
        azure, asked, waits = self.azure([away(), slow(), away(), slow(), {"value": []}])
        self.assertEqual(azure.call("GET", self.WEB, None, None, "list the runs"), {"value": []})
        self.assertEqual(waits, [5, 10, 20, 40])
        azure, asked, waits = self.azure([away() for _ in range(soc_live.RESTARTING_ATTEMPTS)])
        with self.assertRaisesRegex(soc_live.Failed, "host runtime"):
            azure.call("GET", self.WEB, None, None, "list the runs")
        self.assertEqual((len(asked), sum(waits)), (soc_live.RESTARTING_ATTEMPTS, 5 + 10 + 20 + 40 + 60 + 60 + 60))

    def test_a_refusal_is_not_a_restart_and_nor_is_a_time_out_elsewhere(self):
        refused = soc_live.Failed("Could not list the runs: HTTP 400. The filter is not valid.", status=400)
        azure, asked, waits = self.azure([refused])
        with self.assertRaisesRegex(soc_live.Failed, "filter"):
            azure.call("GET", self.WEB, None, None, "list the runs")
        self.assertEqual((len(asked), waits), (1, []))
        elsewhere = soc_live.Failed("Could not list the incidents: HTTP 408. Timed out.", status=408)
        azure, asked, waits = self.azure([elsewhere])
        with self.assertRaisesRegex(soc_live.Failed, "HTTP 408"):
            azure.call("GET", self.SENTINEL, None, None, "list the incidents")
        self.assertEqual((len(asked), waits), (1, []))
        # A write to an app that is restarting may have landed: it is made once.
        azure, asked, waits = self.azure([soc_live.Failed("Could not run the trigger: HTTP 408. Timed out.", status=408)])
        with self.assertRaisesRegex(soc_live.Failed, "HTTP 408"):
            azure.call("POST", self.WEB, None, {}, "run the trigger")
        self.assertEqual((len(asked), waits), (1, []))

    def test_a_read_that_meets_a_fault_is_made_four_times_and_a_write_once(self):
        fault = lambda: soc_live.Failed("Could not list the runs: HTTP 503. Unavailable.", status=503)  # noqa: E731
        azure, asked, waits = self.azure([fault() for _ in range(4)])
        with self.assertRaisesRegex(soc_live.Failed, "HTTP 503"):
            azure.call("GET", self.WEB, None, None, "list the runs")
        self.assertEqual((len(asked), waits), (4, [5, 10, 20]))
        azure, asked, waits = self.azure([fault()])
        with self.assertRaisesRegex(soc_live.Failed, "HTTP 503"):
            azure.call("PUT", self.SENTINEL, None, {}, "write the incident")
        self.assertEqual((len(asked), waits), (1, []))


class NextPageTests(unittest.TestCase):
    """A list read a page at a time, where the next page's address is not Azure Resource Manager's."""

    def azure(self, pages):
        azure = soc_live.Azure(run=None, opener=None)
        asked = []

        def call(method, url, resource, body, what, read=None):
            asked.append(url)
            return pages.pop(0)

        azure.call = call
        return azure, asked

    def test_a_token_is_never_sent_to_another_address(self):
        azure, asked = self.azure([{"value": [1], "nextLink": "https://elsewhere.example/runs?$skiptoken=abc"}])
        with self.assertRaisesRegex(soc_live.Failed, "another address"):
            azure.arm_list("/x/runs", "2024-04-01", "list the runs")
        self.assertEqual(len(asked), 1)

    def test_an_apps_own_next_page_is_asked_for_through_azure_resource_manager(self):
        azure, asked = self.azure([
            {"value": [1], "nextLink": "https://app.example/runtime/webhooks/workflow/api/management/workflows/w/runs?api-version=2018-11-01&code=made-up&$skiptoken=abc"},
            {"value": [2]},
        ])
        self.assertEqual(azure.arm_list("/x/runs", "2024-04-01", "list the runs", parameters={"$top": 250}, passed_on=True), [1, 2])
        self.assertTrue(all(url.startswith("https://management.azure.com/x/runs?") for url in asked), asked)
        self.assertIn("$skiptoken=abc", asked[1])
        self.assertIn("api-version=2024-04-01", asked[1])
        self.assertNotIn("made-up", asked[1])

    def test_a_next_page_that_comes_round_again_ends_the_read(self):
        link = "https://app.example/runs?$skiptoken=abc"
        azure, asked = self.azure([{"value": [1], "nextLink": link}, {"value": [2], "nextLink": link}])
        with self.assertRaisesRegex(soc_live.Failed, "same next page twice"):
            azure.arm_list("/x/runs", "2024-04-01", "list the runs", passed_on=True)


class FakeAlertAzure(FakeAzure):
    """Azure as the alert test sees it: the health action group, intake's runs and what they recorded.

    The action group's test starts an intake run for the test alert's id, and each wait moves the
    story on. An alert posted to intake starts its runs at once, under the correlation id intake
    gives it, alert- and the last part of its id: a fired one opens a ticket, a resolved one finds
    the ticket its id holds and adds a note to it, leaving it open.
    """

    def __init__(self, receivers=None, raised=None, fresh=None, note_state="open", noted=True, story=()):
        super().__init__(story=story)
        intake = {"name": "soc-intake", "resourceId": INTAKE_ID, "callbackUrl": CALLBACK, "useCommonAlertSchema": True}
        self.receivers = [intake] if receivers is None else receivers
        self.tickets = {ALERT_TRACKING: raised or RAISED}
        self.fresh = fresh or FRESH
        self.note_state = note_state
        self.noted = noted
        self.fresh_status = "Succeeded"
        self.notifications = []
        self.posted = []
        self.steps = {}
        self.triggers = {}
        self.count = 0

    def add_run(self, workflow, status, steps=(), tracking=ALERT_TRACKING, error=None):
        self.count += 1
        run_id = f"{workflow[0]}{self.count}"
        entry = run(run_id, status, start=soc_live.utc() + "Z", error=error)
        entry["properties"]["correlation"] = {"clientTrackingId": tracking}
        self.runs.setdefault(workflow, []).append(entry)
        self.steps[run_id] = list(steps)
        return run_id

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        if method == "GET" and path.endswith("/providers/Microsoft.Insights/actionGroups/ag-ldo-uks-dev-001"):
            return {"properties": {"logicAppReceivers": self.receivers}}
        if method == "POST" and path.endswith("/actionGroups/ag-ldo-uks-dev-001/createNotifications"):
            self.notifications.append(body)
            self.add_run("intake", "Running", [("Workflow_-_Open_alert_ticket_servicenow", f"signed:open:{ALERT_TRACKING}")])
            return {}
        if method == "GET" and path.endswith("/providers/Microsoft.Logic/workflows"):
            return {"value": [{"name": PREFIX + name} for name in (*WORKFLOWS, "intake")]}
        if method == "GET" and path.endswith("/runs") and "$filter" not in (parameters or {}):
            return {"value": list(reversed(self.runs.get("intake", [])))}
        if method == "GET" and path.endswith("/runs"):
            tracking = parameters["$filter"].split("'")[1]
            found = self.runs.get(path.split("/")[-2][len(PREFIX):], [])
            return {"value": [entry for entry in found if entry["properties"]["correlation"]["clientTrackingId"] == tracking]}
        if method == "GET" and path.endswith("/actions"):
            return {"value": [
                {"name": name, "properties": {"status": "Succeeded", "outputsLink": {"uri": link}}}
                for name, link in self.steps[path.split("/")[-2]]
            ]}
        if method == "GET" and "/runs/" in path:
            return {"properties": {"trigger": {"outputsLink": {"uri": f"signed:trigger:{path.rsplit('/', 1)[1]}"}}}}
        return super().arm(method, path, api_version, what, body, parameters)

    def signed(self, method, url, what, body=None):
        if url.startswith("signed:open:"):
            return {"statusCode": 200, "body": self.tickets[url[len("signed:open:"):]]}
        if url.startswith("signed:note:"):
            ticket = self.tickets[url[len("signed:note:"):]]
            return {"statusCode": 200, "body": {**ticket, "state": self.note_state, "created": False}}
        if url.startswith("signed:trigger:"):
            # What called the run: the test alert, unless the run was given something else.
            return {"headers": {}, "body": copy.deepcopy(self.triggers.get(url[len("signed:trigger:"):], TEST_ALERT))}
        if method == "POST" and url == CALLBACK:
            self.posted.append(copy.deepcopy(body))
            essentials = body["data"]["essentials"]
            tracking = "alert-" + essentials["alertId"].rsplit("/", 1)[1]
            if essentials["monitorCondition"] == "Fired":
                self.tickets.setdefault(tracking, self.fresh)
                failed = self.fresh_status != "Succeeded"
                self.add_run("intake", self.fresh_status, [] if failed else [("Workflow_-_Open_alert_ticket_servicenow", f"signed:open:{tracking}")],
                             tracking=tracking, error="The ticket system refused the call" if failed else None)
            else:
                self.add_run("intake", "Succeeded", [
                    ("Workflow_-_Open_alert_ticket_servicenow", f"signed:open:{tracking}"),
                    *([("Workflow_-_Note_alert_resolved_servicenow", f"signed:note:{tracking}")] if self.noted else []),
                ], tracking=tracking)
            self.add_run("ticket-servicenow", "Succeeded", tracking=tracking)
            return {"correlationId": tracking}
        raise AssertionError(f"An unexpected signed call: {method} {url}")


def answered(fake):
    fake.runs["intake"][0]["properties"]["status"] = "Succeeded"
    fake.add_run("ticket-servicenow", "Succeeded")


class AlertTests(unittest.TestCase):
    def test_the_test_alert_raises_a_ticket_and_resolving_it_adds_a_note_and_leaves_it_open(self):
        fake = FakeAlertAzure(story=[answered])
        code, out, err = main(fake, "alert")
        self.assertEqual(code, 0, err)
        self.assertIn(f"Ticket SIR0010010 (servicenow) holds {ALERT_TRACKING}", out)
        self.assertIn("Ticket SIR0010010 has the note that the alert resolved, and is open for a person to close.", out)
        self.assertIn("PASS: the test alert raised ticket SIR0010010, and resolving the alert added the note and left the ticket open.", out)
        # The test goes to intake alone, in the common alert schema: no email address is sent it.
        self.assertEqual(fake.notifications, [{
            "alertType": "logalertv2",
            "logicAppReceivers": [{"name": "soc-intake", "resourceId": INTAKE_ID, "callbackUrl": CALLBACK, "useCommonAlertSchema": True}],
        }])
        self.assertEqual(len(fake.posted), 1)
        essentials = fake.posted[0]["data"]["essentials"]
        self.assertEqual((essentials["monitorCondition"], essentials["alertId"]), ("Resolved", TEST_ALERT["data"]["essentials"]["alertId"]))
        self.assertRegex(essentials["resolvedDateTime"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertNotIn("not-to-be-printed", out + err)

    def test_a_real_alert_and_a_callers_request_that_reach_intake_first_are_not_taken_for_the_test_alert(self):
        fake = FakeAlertAzure(story=[answered])
        real = copy.deepcopy(TEST_ALERT)
        real["data"]["essentials"]["alertId"] = f"/subscriptions/{SUBSCRIPTION}/providers/Microsoft.AlertsManagement/alerts/99999999-9999-9999-9999-999999999999"
        sent = fake.arm

        def arm(method, path, api_version, what, body=None, parameters=None):
            answer = sent(method, path, api_version, what, body, parameters)
            if method == "POST" and path.endswith("/createNotifications"):
                # Both reach intake in the same second as the test alert and are listed before it,
                # and neither run names a ticket.
                fake.triggers[fake.add_run("intake", "Succeeded", tracking="alert-99999999-9999-9999-9999-999999999999")] = real
                fake.triggers[fake.add_run("intake", "Succeeded", tracking="alert-88888888-8888-8888-8888-888888888888")] = {"operation": "note", "correlationId": "alert-88888888-8888-8888-8888-888888888888"}
            return answer

        with mock.patch.object(fake, "arm", arm):
            code, out, err = main(fake, "alert")
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"Ticket SIR0010010 (servicenow) holds {ALERT_TRACKING}", out)
        self.assertIn("PASS: the test alert raised ticket SIR0010010", out)

    def test_a_later_run_finds_the_test_ticket_still_open_and_notes_it_again(self):
        fake = FakeAlertAzure(raised={**RAISED, "created": False}, story=[answered])
        code, out, err = main(fake, "alert")
        self.assertEqual(code, 0, err)
        self.assertEqual([posted["data"]["essentials"]["monitorCondition"] for posted in fake.posted], ["Resolved"])
        self.assertIn("PASS: the test alert found ticket SIR0010010, and resolving the alert added the note and left the ticket open.", out)

    def test_once_someone_closed_the_test_ticket_the_alert_is_sent_again_under_a_new_id(self):
        fake = FakeAlertAzure(raised={**RAISED, "state": "closed", "created": False}, story=[answered])
        code, out, err = main(fake, "alert")
        self.assertEqual(code, 0, err)
        fired, resolved = (posted["data"]["essentials"] for posted in fake.posted)
        old = TEST_ALERT["data"]["essentials"]["alertId"]
        # The same alert, under an id of its own: same resource path, a new last part, fired now.
        self.assertEqual(fired["alertId"].rsplit("/", 1)[0], old.rsplit("/", 1)[0])
        self.assertNotEqual(fired["alertId"], old)
        self.assertRegex(fired["alertId"].rsplit("/", 1)[1], r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$")
        self.assertEqual((fired["monitorCondition"], fired["alertRule"]), ("Fired", "test-logAlertRule-v2"))
        self.assertRegex(fired["firedDateTime"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertNotIn("resolvedDateTime", fired)
        # Then that alert resolved, so the ticket it raised is the one noted.
        self.assertEqual((resolved["monitorCondition"], resolved["alertId"]), ("Resolved", fired["alertId"]))
        tracking = "alert-" + fired["alertId"].rsplit("/", 1)[1]
        self.assertIn("Ticket SIR0010010 has been closed since an earlier run", out)
        self.assertIn(f"Ticket SIR0010011 (servicenow) holds {tracking}", out)
        self.assertIn("PASS: the test alert reached intake, which found ticket SIR0010010; the alert under a new id raised ticket SIR0010011, and resolving it added the note and left the ticket open.", out)
        self.assertNotIn("not-to-be-printed", out + err)

    def test_the_alert_under_a_new_id_fails_and_nothing_is_resolved(self):
        fake = FakeAlertAzure(raised={**RAISED, "state": "closed", "created": False}, story=[answered])
        fake.fresh_status = "Failed"
        code, _, err = main(fake, "alert")
        self.assertEqual(code, 1)
        self.assertIn("ended Failed (The ticket system refused the call), so the alert's ticket was not raised.", err)
        self.assertEqual([posted["data"]["essentials"]["monitorCondition"] for posted in fake.posted], ["Fired"])

    def test_an_alert_under_a_new_id_answered_with_a_closed_ticket_fails(self):
        fake = FakeAlertAzure(raised={**RAISED, "state": "closed", "created": False}, fresh={**FRESH, "state": "closed", "created": False}, story=[answered])
        code, _, err = main(fake, "alert")
        self.assertEqual(code, 1)
        self.assertIn("with ticket SIR0010011, which is closed.", err)
        self.assertEqual(len(fake.posted), 1)

    def test_a_resolve_that_adds_no_note_fails(self):
        fake = FakeAlertAzure(noted=False, story=[answered])
        code, _, err = main(fake, "alert")
        self.assertEqual(code, 1)
        self.assertIn("for the resolved alert finished without noting on the ticket that the alert resolved.", err)

    def test_a_note_answered_with_the_ticket_closed_fails(self):
        fake = FakeAlertAzure(note_state="closed", story=[answered])
        code, _, err = main(fake, "alert")
        self.assertEqual(code, 1)
        self.assertIn("answered the note on ticket SIR0010010 with the ticket closed: intake leaves an alert's ticket open.", err)

    def test_an_action_group_with_no_receiver_for_intake_is_said_so(self):
        fake = FakeAlertAzure(receivers=[])
        code, _, err = main(fake, "alert")
        self.assertEqual(code, 1)
        self.assertIn("The action group ag-ldo-uks-dev-001 has no receiver for intake.", err)
        self.assertEqual(fake.notifications, [])

    def test_a_failed_intake_run_fails_and_nothing_is_resolved(self):
        def failed(fake):
            fake.runs["intake"][0]["properties"].update(status="Failed", error={"message": "The ticket system refused the call"})

        fake = FakeAlertAzure(story=[failed])
        code, _, err = main(fake, "alert")
        self.assertEqual(code, 1)
        self.assertIn("ended Failed (The ticket system refused the call), so the alert's ticket was not raised.", err)
        self.assertEqual(fake.posted, [])

    def test_the_runs_query_takes_only_a_correlation_id(self):
        sentinel = soc_live.Sentinel(FakeAzure(), soc_live.Estate("dev", {"short": "ldo", "loc": "uks"}))
        with self.assertRaises(soc_live.Failed):
            sentinel.runs("alert-x' or 1 eq 1 or '")


class AnsweredTests(unittest.TestCase):
    """A call to a signed address whose answer is wanted whatever its status."""

    ADDRESS = "https://prod-00.uksouth.logic.azure.com/workflows/abc/triggers/When_called/paths/invoke?sig=THE-SIGNATURE"

    class Opener:
        def __init__(self, answer):
            self.answer = answer
            self.requests = []

        def open(self, request, timeout=None):
            self.requests.append(request)
            if isinstance(self.answer, Exception):
                raise self.answer
            status, text = self.answer
            response = io.BytesIO(text.encode())
            response.status = status
            return contextlib.closing(response)

    def ask(self, answer):
        opener = self.Opener(answer)
        azure = soc_live.Azure(run=None, opener=opener)
        return azure.answered(self.ADDRESS, {"operation": "open"}, "ask intake to raise a ticket"), opener

    def test_an_answer_is_given_with_its_status_and_no_token_is_sent(self):
        found, opener = self.ask((200, '{"ticketNumber": "SIR0010001"}'))
        self.assertEqual(found, (200, {"ticketNumber": "SIR0010001"}))
        request = opener.requests[0]
        self.assertEqual((request.get_method(), request.data, request.get_header("Authorization")), ("POST", b'{"operation": "open"}', None))

    def test_a_refusal_is_an_answer_and_not_a_failure(self):
        refusal = urllib.error.HTTPError(self.ADDRESS, 400, "Bad Request", {}, io.BytesIO(b'{"error": {"code": "CorrelationIdRefused", "message": "No."}}'))
        self.assertEqual(self.ask(refusal)[0], (400, {"error": {"code": "CorrelationIdRefused", "message": "No."}}))

    def test_an_answer_that_is_not_json_is_given_as_text(self):
        page = urllib.error.HTTPError(self.ADDRESS, 502, "Bad Gateway", {}, io.BytesIO(b"<html>Bad gateway</html>"))
        self.assertEqual(self.ask(page)[0], (502, {"text": "<html>Bad gateway</html>"}))
        self.assertEqual(self.ask((202, ""))[0], (202, {}))
        self.assertEqual(self.ask((200, "[1, 2]"))[0], (200, {"text": "[1, 2]"}))

    def test_no_answer_at_all_is_a_failure_that_does_not_print_the_address(self):
        with self.assertRaises(soc_live.Failed) as caught:
            self.ask(urllib.error.URLError("timed out"))
        self.assertTrue(caught.exception.unreachable)
        self.assertEqual(str(caught.exception), "Could not ask intake to raise a ticket: prod-00.uksouth.logic.azure.com could not be reached (timed out).")
        self.assertNotIn("sig=", str(caught.exception))


class CorrelationTests(unittest.TestCase):
    def test_an_incidents_an_alerts_and_a_callers_own_id_are_all_correlation_ids(self):
        for value in ("55555555-5555-5555-5555-555555555555", "alert-55555555-5555-5555-5555-555555555555", "suite-28bfd502ab094471", "Team.A_ticket:42", "a" * 100):
            soc_live.check_correlation(value)

    def test_what_could_change_a_search_is_not_one(self):
        for value in ("", None, "x^ORactive=true", "x' or 1 == 1 or '", 'x" OR project = OTHER', "-x", "a b", "a" * 101, "x\nactive=true"):
            with self.subTest(value), self.assertRaises(soc_live.Failed):
                soc_live.check_correlation(value)


class RunPagesTests(unittest.TestCase):
    """Azure cuts a Logic App's runs into pages before it applies the filter: a page can be empty
    with more to follow, and a run that is not among the newest is on a later page."""

    class Paged(soc_live.Azure):
        def __init__(self, pages, prefix):
            super().__init__(run=None)
            self.pages = pages
            self.prefix = prefix
            self.asked = []

        def subscription(self):
            return SUBSCRIPTION

        def call(self, method, url, resource, body, what, read=None):
            self.asked.append(url)
            if url.endswith("/providers/Microsoft.Logic/workflows?api-version=" + soc_live.LOGIC_API):
                return {"value": [{"name": f"{self.prefix}dispatcher"}]}
            position = int(url.rsplit("page=", 1)[1]) if "page=" in url else 0
            runs = self.pages[position]
            more = {"nextLink": f"{soc_live.ARM}/next?page={position + 1}"} if position + 1 < len(self.pages) else {}
            return {"value": runs, **more}

    def test_a_run_on_a_later_page_is_found_and_an_empty_page_does_not_end_the_reading(self):
        # The estate's own prefix, whatever a renamed copy calls it.
        estate = soc_live.Estate("dev", {"short": "ldo", "loc": "uks"})
        azure = self.Paged([[], [run("d1", "Succeeded")], [], [run("d2", "Succeeded", start="2026-12-20T19:05:00Z")]], estate.logic_prefix)
        sentinel = soc_live.Sentinel(azure, estate)
        found = sentinel.runs("55555555-5555-5555-5555-555555555555")
        self.assertEqual([(one["id"], one["workflow"]) for one in found], [("d1", "dispatcher"), ("d2", "dispatcher")])
        first = next(url for url in azure.asked if "/runs?" in url)
        self.assertIn("$top=250", first)
        self.assertIn("ClientTrackingId", first)
        self.assertEqual(len([url for url in azure.asked if "page=" in url]), 3)


class OverlapTests(unittest.TestCase):
    def test_runs_that_were_running_together(self):
        # Azure gives a time to seven places.
        runs = [
            {"start": "2026-12-22T03:09:40.1930000Z", "end": "2026-12-22T03:09:52.5000000Z"},
            {"start": "2026-12-22T03:09:41.1930000Z", "end": "2026-12-22T03:10:03.0000000Z"},
            {"start": "2026-12-22T03:14:00Z", "end": "2026-12-22T03:14:05Z"},
        ]
        self.assertAlmostEqual(soc_live.overlap(runs), 11.307, places=3)

    def test_runs_one_after_the_other_and_runs_with_no_end(self):
        apart = [{"start": "2026-12-22T03:09:40Z", "end": "2026-12-22T03:09:50Z"}, {"start": "2026-12-22T03:09:51Z", "end": "2026-12-22T03:09:59Z"}]
        self.assertEqual(soc_live.overlap(apart), 0)
        self.assertEqual(soc_live.overlap([apart[0], {"start": "2026-12-22T03:09:41Z", "end": ""}, {"start": "2026-12-22T03:09:41Z"}]), 0)
        self.assertEqual(soc_live.overlap([]), 0)


class ReadTests(unittest.TestCase):
    def test_a_ticket_comment_is_read(self):
        found = soc_live.ticket_from([{"time": "", "message": "Looked at it."}, {"time": "", "message": TICKET.format(name="x")}])
        self.assertEqual(found, {"number": "SIR0010001", "system": "servicenow", "url": "https://example.service-now.com/nav_to.do?x=1"})

    def test_the_latest_ticket_comment_is_the_one_read(self):
        carried = "Ticket SIR0010002 (servicenow) holds this incident: https://example.service-now.com/nav_to.do?x=2. Correlation id: x. It carries on from SIR0010001, which could not be reopened."
        found = soc_live.ticket_from([{"time": "1", "message": TICKET.format(name="x")}, {"time": "2", "message": carried}, {"time": "3", "message": "Looked at it."}])
        self.assertEqual(found, {"number": "SIR0010002", "system": "servicenow", "url": "https://example.service-now.com/nav_to.do?x=2"})

    def test_the_rows_query_takes_only_a_correlation_id(self):
        sentinel = soc_live.Sentinel(FakeAzure(), soc_live.Estate("dev", {"short": "ldo", "loc": "uks"}))
        with self.assertRaises(soc_live.Failed):
            sentinel.rows("x' or 1 == 1 or '")

    def test_trace_shows_the_runs_the_comments_and_the_rows(self):
        fake = FakeAzure(incident())
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "ticket-servicenow": [run("t1", "Succeeded", start="2026-12-20T19:00:03Z")]}
        fake.comments = [{"createdTimeUtc": "2026-12-20T19:00:05Z", "message": TICKET.format(name="x")}]
        fake.rows = [{"TimeGenerated": "2026-12-20T19:00:04Z", "Stage": "opened", "Decision": "open", "TicketNumber": "SIR0010001", "Detail": ""}]
        code, out, _ = main(fake, "trace", "7")
        self.assertEqual(code, 0)
        self.assertIn("19:00:03  ticket-servicenow      Succeeded", out)
        self.assertIn("Ticket SIR0010001 (servicenow) holds this incident", out)
        self.assertIn("opened      open       SIR0010001", out)

    def test_query_runs_the_file_as_it_is(self):
        fake = FakeAzure()
        fake.rows = [{"Caller": "sam@example.com", "PrincipalId": "77777777-7777-7777-7777-777777777777"}]
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "rule.kql"
            path.write_text("// a rule\nAzureActivity | take 1\n", encoding="utf-8")
            code, out, _ = main(fake, "query", str(path), "--timespan", "PT2H")
        self.assertEqual(code, 0)
        self.assertEqual(fake.queries, [("// a rule\nAzureActivity | take 1\n", "PT2H")])
        self.assertIn("1 row(s).", out)


if __name__ == "__main__":
    unittest.main()
