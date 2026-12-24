#!/usr/bin/env python3
"""Tests for the rehearsal in scripts/soc_live.py, against the stand-in for Azure held in memory.

They prove what the script asks of Azure and how it reads what comes back: that a rule is turned on
only when a rehearsal can use it, is turned off again however the rehearsal ends, and that each way
a rehearsal can go wrong is told apart. They do not prove how Microsoft Sentinel treats a rule or an
automation rule: `just rehearse` against a deployment does that.

Run: python3 -m unittest discover -s tests/scripts
"""

import argparse
import contextlib
import contextlib
import copy
import datetime
import io
import json
import pathlib
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import soc_live  # noqa: E402  (the path is set on the lines above)
from test_soc_live import PREFIX, SUBSCRIPTION, TICKET, WORKFLOWS, FakeAzure, incident, main, run  # noqa: E402

WORKSPACE = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-ldo-uks-dev-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-dev-001"
RULE_NAME = "99999999-9999-9999-9999-999999999999"
RULE_ID = f"{WORKSPACE}/providers/Microsoft.SecurityInsights/alertRules/{RULE_NAME}"


ENTITY_KINDS = ("Account", "File", "Host", "Mailbox", "MailMessage", "URL", "CloudApplication")


def sentinel_for(fake):
    """Sentinel over the stand-in, under the names the repository's brand gives: the stand-in's names
    are written out, and `just rebrand` rewrites those with the brand, so codes written here on their
    own would stop matching them."""
    return soc_live.Sentinel(fake, soc_live.Estate("dev", soc_live.read_brand()))


def rule(responder="endpoint", name=RULE_NAME, enabled=False):
    return {
        "id": f"{WORKSPACE}/providers/Microsoft.SecurityInsights/alertRules/{name}",
        "name": name,
        "etag": '"1"',
        "kind": "Scheduled",
        "properties": {
            "displayName": f"Rehearsal: the {responder} responder",
            "description": "#DONT_CORR# Raises one made-up alert.",
            "enabled": enabled,
            # Seven, as the purview and xdr rehearsal rules have: more than a stable version takes.
            "entityMappings": [{"entityType": kind, "fieldMappings": [{"identifier": "Name", "columnName": "HostName"}]} for kind in ENTITY_KINDS],
            "query": "datatable(HostName: string) ['rehearsal-host-01']",
            "queryFrequency": "PT5M",
            "queryPeriod": "PT2H",
            "severity": "Low",
            # As Sentinel returns a rule: with what it sets itself, and a template name of nothing.
            "alertRuleTemplateName": None,
            "lastModifiedUtc": "2026-12-22T01:37:43.442522Z",
        },
    }


def rehearsal_incident(responder="endpoint", **properties):
    labels = [{"labelName": "rehearsal", "labelType": "AutoAssigned"}]
    if responder != "default":
        labels.append({"labelName": f"route:{responder}", "labelType": "AutoAssigned"})
    return incident(
        title=f"Rehearsal ({responder}): a made-up alert about rehearsal-host-01",
        relatedAnalyticRuleIds=[RULE_ID.upper()],
        additionalData={"alertsCount": 1},
        labels=labels,
        createdTimeUtc="2999-01-01T00:00:00Z",
        **properties,
    )


class FakeRehearsalAzure(FakeAzure):
    """Azure as a rehearsal sees it: the workspace's analytics rules, the alerts a rehearsal rule
    has raised, and the one incident the rule raises once it is on."""

    def __init__(self, rules=None, alerts=(), workflows=None, story=(), **options):
        super().__init__(story=story, **options)
        self.rules = {found["name"]: found for found in ([rule()] if rules is None else rules)}
        self.alerts = list(alerts)
        self.switches = []
        self.workflow_names = WORKFLOWS + ("responder-endpoint",) if workflows is None else workflows
        self.refuse_off = False
        self.listed = []

    def arm_list(self, path, api_version, what, parameters=None, passed_on=False):
        if path.endswith("/runs"):
            return super().arm_list(path, api_version, what, parameters)
        self.listed.append((path, parameters))
        if path.endswith("/alertRules"):
            return [copy.deepcopy(found) for found in self.rules.values()]
        if path.endswith("/incidents"):
            wanted = parameters["$filter"]
            since = wanted.split(" ")[2]
            found = [self.incident] if self.incident else []
            found = [one for one in found if one["properties"]["createdTimeUtc"] >= since]
            if "properties/status ne 'Closed'" in wanted:
                found = [one for one in found if one["properties"]["status"] != "Closed"]
            return copy.deepcopy(found)
        raise AssertionError(f"An unexpected list: {path}")

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        if "/alertRules/" in path:
            name = path.rsplit("/", 1)[1]
            if method == "GET":
                return copy.deepcopy(self.rules[name])
            if method == "PUT":
                if self.refuse_off and not body["properties"]["enabled"]:
                    raise soc_live.Failed(f"Could not {what}: HTTP 403. Not allowed.", status=403)
                assert body["kind"] == "Scheduled" and body["etag"] == self.rules[name]["etag"], body
                # Sentinel's own answer to a rule sent back as it was read, read-only property and all.
                if "lastModifiedUtc" in body["properties"]:
                    raise soc_live.Failed(
                        f"Could not {what}: HTTP 400. Read-only property 'lastModifiedUtc' cannot be assigned. Path 'properties.lastModifiedUtc'",
                        status=400,
                    )
                # And to a rule with more entity mappings than its stable versions take.
                if len(body["properties"]["entityMappings"]) > 5 and not api_version.endswith("-preview"):
                    raise soc_live.Failed(
                        f"Could not {what}: HTTP 400. Invalid data model. [: Invalid length of '{len(body['properties']['entityMappings'])}' "
                        "for 'EntityMappings'. 'EntityMappings' length should be between '1' and '5']",
                        status=400,
                    )
                # The whole rule is sent back, or the PUT would strip it.
                assert body["properties"]["query"] == self.rules[name]["properties"]["query"], body
                assert "alertRuleTemplateName" in body["properties"], body
                self.rules[name]["properties"] = {**body["properties"], "lastModifiedUtc": "2026-12-22T02:00:00Z"}
                self.switches.append(body["properties"]["enabled"])
                return copy.deepcopy(self.rules[name])
        if method == "GET" and path.endswith("/providers/Microsoft.Logic/workflows"):
            return {"value": [{"name": PREFIX + name} for name in self.workflow_names]}
        return super().arm(method, path, api_version, what, body=body, parameters=parameters)

    def query(self, workspace_guid, kql, what, timespan=None):
        if kql.startswith("SecurityAlert"):
            self.queries.append((kql, timespan))
            return [{"SystemAlertId": str(index), "Raised": raised} for index, raised in enumerate(self.alerts)]
        return super().query(workspace_guid, kql, what, timespan)


def story(responder="endpoint", took=None, second_alert=True, rows=None):
    """A rehearsal that goes as it should, one step each time the script waits."""
    took = took or f"responder-{responder}"

    def raised(fake):
        fake.incident = rehearsal_incident(responder)

    def opened(fake):
        fake.runs = {
            "dispatcher": [run("d1", "Succeeded")],
            took: [run("r1", "Succeeded")],
            "ticket-servicenow": [run("t1", "Succeeded")],
        }
        fake.comment(TICKET.format(name=fake.incident["name"]))

    def joined(fake):
        fake.incident["properties"]["additionalData"] = {"alertsCount": 2}

    def looked(fake):
        # Watch's look, which finds nothing new: a run of sync that tells the ticket nothing.
        fake.runs["dispatcher"].append(run("d2", "Succeeded"))
        fake.runs["sync"] = [run("s1", "Succeeded")]

    def told(fake):
        fake.runs["dispatcher"].append(run("d3", "Succeeded"))
        fake.runs["sync"].append(run("s2", "Succeeded"))
        fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

    def closed(fake):
        fake.runs["dispatcher"].append(run("d4", "Succeeded"))
        fake.runs.setdefault("sync", []).append(run("s3", "Succeeded"))
        fake.runs["ticket-servicenow"].append(run("t3", "Succeeded"))
        stages = ("received", "dispatched", "opened", "noted", "closed") if second_alert else ("received", "dispatched", "opened", "closed")
        fake.rows = rows if rows is not None else [{"Stage": stage, "Responder": responder, "Detail": ""} for stage in stages]

    return [raised, opened, joined, looked, told, closed] if second_alert else [raised, opened, closed]


SECOND = "66666666-6666-6666-6666-666666666666"


class FakeTakenOverAzure(FakeRehearsalAzure):
    """Azure as a rehearsal sees it when its rule's first alert came before the workspace was in the
    Defender portal: two incidents, each with its own runs and comments. The one the script is on is
    held as the parent holds its one incident, and the first is set aside once Defender opens the
    second."""

    def __init__(self, **options):
        super().__init__(**options)
        self.aside = None

    def take_over(self, second):
        self.aside = (self.incident, self.runs, self.comments)
        self.incident, self.runs, self.comments = second, {}, []

    @contextlib.contextmanager
    def first(self):
        """The first incident in the place of the second, for one call."""
        current = (self.incident, self.runs, self.comments)
        self.incident, self.runs, self.comments = self.aside
        try:
            yield
        finally:
            self.aside = (self.incident, self.runs, self.comments)
            self.incident, self.runs, self.comments = current

    def arm_list(self, path, api_version, what, parameters=None, passed_on=False):
        found = super().arm_list(path, api_version, what, parameters)
        if self.aside and path.endswith("/incidents"):
            with self.first():
                found = super().arm_list(path, api_version, what, parameters) + found
        return found

    def arm(self, method, path, api_version, what, body=None, parameters=None):
        # A call names its incident in the path, or in the filter when it asks for the incident's runs.
        if self.aside and self.aside[0]["name"] in f"{path} {parameters}":
            with self.first():
                return super().arm(method, path, api_version, what, body=body, parameters=parameters)
        return super().arm(method, path, api_version, what, body=body, parameters=parameters)


def taken_over_story(responder="endpoint"):
    """A rehearsal whose first alert Microsoft Sentinel made into an incident, and whose next alert
    Microsoft Defender opened a second incident for: one step each time the script waits, or closes
    an incident."""

    def raised(fake):
        fake.incident = rehearsal_incident(responder)

    def opened(fake):
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], f"responder-{responder}": [run("r1", "Succeeded")], "ticket-servicenow": [run("t1", "Succeeded")]}
        fake.comment(TICKET.format(name=fake.incident["name"]))

    def took_over(fake):
        second = rehearsal_incident(responder, number=8, providerName="Microsoft XDR")
        second["name"] = SECOND
        second["properties"]["createdTimeUtc"] = "2999-01-01T00:05:00Z"
        fake.take_over(second)

    def first_closed(fake):
        # The first incident's close, which the script makes while the fake has it in place.
        fake.runs["dispatcher"].append(run("d2", "Succeeded"))
        fake.runs["sync"] = [run("s2", "Succeeded")]
        fake.runs["ticket-servicenow"].append(run("t2", "Succeeded"))

    def second_opened(fake):
        fake.runs = {"dispatcher": [run("d5", "Succeeded")], f"responder-{responder}": [run("r5", "Succeeded")], "ticket-servicenow": [run("t5", "Succeeded")]}
        fake.comment(TICKET.format(name=SECOND).replace("SIR0010001", "SIR0010002"))

    def joined(fake):
        fake.incident["properties"]["additionalData"] = {"alertsCount": 2}

    def told(fake):
        fake.runs["dispatcher"].append(run("d6", "Succeeded"))
        fake.runs["sync"] = [run("s6", "Succeeded")]
        fake.runs["ticket-servicenow"].append(run("t6", "Succeeded"))

    def closed(fake):
        fake.runs["dispatcher"].append(run("d7", "Succeeded"))
        fake.runs["sync"].append(run("s7", "Succeeded"))
        fake.runs["ticket-servicenow"].append(run("t7", "Succeeded"))
        fake.rows = [{"Stage": stage, "Responder": responder, "Detail": ""} for stage in ("received", "dispatched", "opened", "noted", "closed")]

    return [raised, opened, took_over, first_closed, second_opened, joined, told, closed]


class TakenOverTests(unittest.TestCase):
    """Which incident, if any, Microsoft Defender opened in place of adding to the rehearsal's."""

    class Listing:
        def __init__(self, found):
            self.found, self.asked = found, []

        def incidents_of_rule(self, rule_id, since, open_only=False):
            self.asked.append((rule_id, since))
            return self.found

    def made(self, name, provider):
        return {"name": name, "properties": {"providerName": provider}}

    def test_an_incident_defender_made_is_never_looked_past(self):
        listing = self.Listing([self.made("b", "Microsoft XDR")])
        self.assertIsNone(soc_live.taken_over(listing, self.made("a", "Microsoft XDR"), rule(), "2026-12-22T11:00:00"))
        self.assertEqual(listing.asked, [])

    def test_a_later_incident_defender_made_takes_over_from_one_sentinel_made(self):
        first, second = self.made("a", "Azure Sentinel"), self.made("b", "Microsoft XDR")
        listing = self.Listing([first, second])
        self.assertIs(soc_live.taken_over(listing, first, rule(), "2026-12-22T11:00:00"), second)
        self.assertEqual(listing.asked, [(RULE_ID, "2026-12-22T11:00:00")])

    def test_defender_is_known_by_its_older_name_too(self):
        # Seen in a workspace the day it became the Defender portal's primary: a new incident said
        # "Microsoft 365 Defender" for its first minutes and "Microsoft XDR" later.
        first, second = self.made("a", "Azure Sentinel"), self.made("b", "Microsoft 365 Defender")
        listing = self.Listing([first, second])
        self.assertIs(soc_live.taken_over(listing, first, rule(), "2026-12-22T11:00:00"), second)
        self.assertIsNone(soc_live.taken_over(self.Listing([first]), second, rule(), "2026-12-22T11:00:00"))

    def test_an_incident_with_no_provider_name_is_not_defenders(self):
        first = self.made("a", "Azure Sentinel")
        nameless = {"name": "b", "properties": {}}
        self.assertFalse(soc_live.defender_made(nameless))
        self.assertIsNone(soc_live.taken_over(self.Listing([first, nameless]), first, rule(), "2026-12-22T11:00:00"))

    def test_another_incident_sentinel_made_does_not(self):
        first = self.made("a", "Azure Sentinel")
        self.assertIsNone(soc_live.taken_over(self.Listing([first, self.made("b", "Azure Sentinel")]), first, rule(), "2026-12-22T11:00:00"))

    def test_the_incident_itself_is_not_its_own_successor(self):
        first = self.made("a", "Azure Sentinel")
        self.assertIsNone(soc_live.taken_over(self.Listing([first]), first, rule(), "2026-12-22T11:00:00"))


class RehearseTests(unittest.TestCase):
    def test_a_rehearsal_runs_from_its_rule_to_a_closed_ticket(self):
        fake = FakeRehearsalAzure(story=story())
        code, out, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.switches, [True, False])
        self.assertIn('Turned on the rule "Rehearsal: the endpoint responder".', out)
        self.assertIn("Incident 7: Rehearsal (endpoint): a made-up alert about rehearsal-host-01", out)
        self.assertIn("It went to responder-endpoint.", out)
        self.assertIn("A second alert joined.", out)
        self.assertIn("Turned the rule off again.", out)
        self.assertIn("PASS: incident 7 went to responder-endpoint, opened ticket SIR0010001, was told of a second alert and closed it.", out)
        self.assertEqual(fake.puts[-1]["properties"]["status"], "Closed")
        self.assertIn("every value in this incident was made up", fake.puts[-1]["properties"]["classificationComment"])
        # The rule is off before the incident is closed, so no alert can raise another.
        self.assertLess(out.index("Turned the rule off again."), out.index("Closed incident 7"))

    def test_a_first_incident_sentinel_made_is_set_aside_for_the_one_defender_opened(self):
        fake = FakeTakenOverAzure(story=taken_over_story())
        code, out, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 0, err + out)
        self.assertIn("Microsoft Sentinel made incident 7, and Microsoft Defender opened incident 8 for the rule's next alert.", out)
        self.assertIn("Closing incident 7 and carrying on with incident 8.", out)
        self.assertIn(
            "PASS: incident 8 went to responder-endpoint, opened ticket SIR0010002, was told of a second alert and closed it; "
            "incident 7, which Microsoft Sentinel made before the workspace was in the Defender portal, was closed with its ticket.",
            out,
        )
        # Both are closed, the first as soon as it is known that nothing will join it.
        first, second = fake.aside[0], fake.incident
        self.assertEqual((first["properties"]["status"], second["properties"]["status"]), ("Closed", "Closed"))
        self.assertIn("Microsoft Defender opened another incident", first["properties"]["classificationComment"])
        self.assertLess(out.index("Closed incident 7"), out.index("Incident 8: Rehearsal (endpoint)"))
        self.assertEqual(fake.switches, [True, False])
        self.assertEqual(fake.story, [])

    def test_the_second_incident_is_held_to_the_same_checks_as_the_first(self):
        # Defender's incident went to another responder: the rehearsal fails on it, with the first closed.
        steps = taken_over_story()
        steps[4] = lambda fake: (fake.runs.update({"dispatcher": [run("d5", "Succeeded")], "responder-default": [run("r5", "Succeeded")], "ticket-servicenow": [run("t5", "Succeeded")]}), fake.comment(TICKET.format(name=SECOND)))
        fake = FakeTakenOverAzure(story=steps)
        code, out, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1, out)
        self.assertIn("Incident 8 went to responder-default, not responder-endpoint", err + out)
        self.assertIn("Incident 8 is left open", err + out)
        self.assertEqual(fake.switches, [True, False])


    def test_the_rules_alerts_are_counted_by_the_name_the_rule_gives_them(self):
        fake = FakeRehearsalAzure(story=story())
        main(fake, "rehearse", "endpoint")
        counted = next(kql for kql, _ in fake.queries if kql.startswith("SecurityAlert"))
        self.assertIn("| where TimeGenerated > ago(2h)", counted)
        self.assertIn("| where AlertName startswith 'Rehearsal (endpoint)'", counted)

    def test_the_incident_is_found_by_the_rule_that_raised_it_whatever_the_case_of_its_id(self):
        fake = FakeRehearsalAzure(story=story())
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 0, err)
        path, parameters = fake.listed[-1]
        self.assertTrue(path.endswith("/providers/Microsoft.SecurityInsights/incidents"))
        self.assertRegex(parameters["$filter"], r"^properties/createdTimeUtc ge \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_one_alert_does_not_wait_for_a_second(self):
        fake = FakeRehearsalAzure(story=story(second_alert=False))
        code, out, err = main(fake, "rehearse", "endpoint", "--one-alert")
        self.assertEqual(code, 0, err)
        self.assertNotIn("second alert", out)
        self.assertIn("PASS: incident 7 went to responder-endpoint, opened ticket SIR0010001 and closed it.", out)

    def test_keep_open_turns_the_rule_off_and_closes_nothing(self):
        fake = FakeRehearsalAzure(story=story())
        code, out, err = main(fake, "rehearse", "endpoint", "--keep-open")
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.switches, [True, False])
        self.assertEqual(fake.puts, [])
        self.assertIn("both are left open", out)
        self.assertEqual(fake.incident["properties"]["status"], "New")

    def test_the_default_rehearsal_reaches_the_default_responder_with_no_route_tag(self):
        fake = FakeRehearsalAzure(rules=[rule("default")], story=story("default"))
        code, out, err = main(fake, "rehearse", "default")
        self.assertEqual(code, 0, err)
        self.assertEqual(soc_live.labels_of(rehearsal_incident("default")), ["rehearsal"])
        self.assertIn("went to responder-default", out)

    def test_a_responder_with_no_rule_is_said_so_and_nothing_is_turned_on(self):
        fake = FakeRehearsalAzure(rules=[rule("identity")])
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("has no rehearsal rule for endpoint (it has: identity)", err)
        self.assertIn("rehearsal_rules", err)
        self.assertEqual(fake.switches, [])

    def test_a_rule_of_another_kind_or_name_is_not_a_rehearsal_rule(self):
        other = rule(name="88888888-8888-8888-8888-888888888888")
        other["properties"]["displayName"] = "Rehearsal: the endpoint responder (copy)"
        nrt = rule("identity", name="77777777-7777-7777-7777-777777777777")
        nrt["kind"] = "NRT"
        sentinel = sentinel_for(FakeRehearsalAzure(rules=[other, nrt, rule("email")]))
        self.assertEqual(sorted(sentinel.rehearsal_rules()), ["email"])

    def test_a_rule_near_its_limit_is_not_turned_on(self):
        now = datetime.datetime.now(datetime.UTC)
        alerts = [(now - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z") for minutes in (90, 60, 30)]
        fake = FakeRehearsalAzure(alerts=alerts)
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("has raised too many alerts in the last 2 hours", err)
        leaves = now - datetime.timedelta(minutes=90) + datetime.timedelta(hours=2)
        self.assertIn(f"It has room again at {leaves.strftime('%H:%M')} UTC.", err)
        self.assertEqual(fake.switches, [])

    def test_an_open_incident_from_an_earlier_rehearsal_stops_the_next(self):
        fake = FakeRehearsalAzure(incident=rehearsal_incident())
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("Incident 7, from an earlier endpoint rehearsal, is still open", err)
        self.assertIn("just incident-close 7", err)
        self.assertEqual(fake.switches, [])
        self.assertIn("properties/status ne 'Closed'", fake.listed[-1][1]["$filter"])

    def test_a_closed_incident_from_an_earlier_rehearsal_does_not(self):
        # Only the open check sees it; the new incident is looked for from a minute before the rule is turned on.
        fake = FakeRehearsalAzure(incident=rehearsal_incident(status="Closed"), story=[])
        fake.incident["properties"]["createdTimeUtc"] = "2000-01-01T00:00:00Z"
        code, _, err = main(fake, "rehearse", "endpoint", "--timeout-minutes", "0")
        self.assertEqual(code, 1)
        self.assertIn("Gave up after 0 minutes waiting for the endpoint rehearsal rule to raise an incident.", err)
        self.assertEqual(fake.switches, [True, False])

    def test_the_rule_is_turned_off_when_the_rehearsal_fails(self):
        def raised(fake):
            fake.incident = rehearsal_incident()

        def failed(fake):
            fake.runs = {"dispatcher": [run("d1", "Succeeded")], "responder-endpoint": [run("r1", "Failed", error="The ticket system refused the call")]}

        fake = FakeRehearsalAzure(story=[raised, failed])
        code, out, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertEqual(fake.switches, [True, False])
        self.assertIn("ended Failed (The ticket system refused the call)", err)
        self.assertIn("Incident 7 is left open, so what happened can be seen: close it before the next rehearsal.", err)
        self.assertIn("Turned the rule off again.", out)
        self.assertEqual(fake.puts, [])

    def test_a_rule_that_cannot_be_turned_off_is_said_loudly(self):
        fake = FakeRehearsalAzure(story=story())
        fake.refuse_off = True
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("THE RULE IS STILL ON", err)
        self.assertIn('Turn "Rehearsal: the endpoint responder" off in Microsoft Sentinel', err)
        # Nothing is closed while the rule could still raise alerts into a new incident.
        self.assertEqual(fake.puts, [])

    def test_an_incident_the_tagging_rule_missed_says_so(self):
        def untagged(fake):
            fake.incident = rehearsal_incident()
            fake.incident["properties"]["labels"] = []

        steps = story(took="responder-default")
        fake = FakeRehearsalAzure(story=[untagged, *steps[1:]])
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("went to responder-default, not responder-endpoint: it does not carry the tag route:endpoint", err)
        self.assertEqual(fake.switches, [True, False])

    def test_an_incident_tagged_after_the_dispatcher_read_it_says_so(self):
        fake = FakeRehearsalAzure(story=story(took="responder-default"))
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("though it carries the tag now", err)
        self.assertIn("rehearsal_automation_rule_order in 02-content lower than automation_rule_order", err)

    def test_a_rule_with_more_mappings_than_a_stable_version_takes_is_still_switched(self):
        # Sentinel's limit is ten, and its stable versions refuse six: found on the purview and xdr rules.
        fake = FakeRehearsalAzure(story=story())
        self.assertEqual(main(fake, "rehearse", "endpoint")[0], 0)
        self.assertEqual(fake.switches, [True, False])
        with mock.patch.object(soc_live, "RULE_API", soc_live.SENTINEL_API):
            code, _, err = main(FakeRehearsalAzure(story=story()), "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("'EntityMappings' length should be between '1' and '5'", err)

    def test_an_incident_defender_merged_other_rules_into_is_not_a_rehearsal(self):
        # Five rehearsals at once made one incident, which went to the first one's responder.
        other = f"{WORKSPACE}/providers/Microsoft.SecurityInsights/alertRules/11111111-1111-1111-1111-111111111111"

        def merged(fake):
            fake.incident = rehearsal_incident()
            fake.incident["properties"]["relatedAnalyticRuleIds"] = [RULE_ID.upper(), other, other.replace("1111-111111111111", "2222-222222222222")]

        fake = FakeRehearsalAzure(story=[merged, *story()[1:]])
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("holds the alerts of 2 other rules as well: Microsoft Defender merged them, so it is not a rehearsal of responder-endpoint alone", err)
        self.assertIn("#DONT_CORR# at the start of its description", err)
        self.assertEqual(fake.switches, [True, False])

    def test_an_incident_merged_only_once_its_second_alert_came_is_caught_too(self):
        other = f"{WORKSPACE}/providers/Microsoft.SecurityInsights/alertRules/11111111-1111-1111-1111-111111111111"
        steps = story()

        def joined_by_another_rule(fake):
            steps[2](fake)
            fake.incident["properties"]["relatedAnalyticRuleIds"].append(other)

        fake = FakeRehearsalAzure(story=[*steps[:2], joined_by_another_rule, *steps[3:]])
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("holds the alerts of 1 other rule as well", err)

    def test_an_incident_defender_merged_away_says_so(self):
        def redirected(fake):
            fake.incident = rehearsal_incident()
            fake.incident["properties"]["labels"].append({"labelName": "Redirected", "labelType": "AutoAssigned"})

        fake = FakeRehearsalAzure(story=[redirected, *story()[1:]])
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("Microsoft Defender merged incident", err)
        self.assertIn("into another incident, so it is not a rehearsal of responder-endpoint alone", err)

    def test_a_soar_without_the_responder_says_so(self):
        fake = FakeRehearsalAzure(workflows=WORKFLOWS, story=story(took="responder-default"))
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("this SOAR has no responder-endpoint", err)

    def test_a_row_that_names_another_responder_fails(self):
        rows = [{"Stage": stage, "Responder": "default", "Detail": ""} for stage in ("opened", "noted", "closed")]
        fake = FakeRehearsalAzure(story=story(rows=rows))
        code, _, err = main(fake, "rehearse", "endpoint")
        self.assertEqual(code, 1)
        self.assertIn("opened row names the responder default, not endpoint", err)

    def test_all_names_every_rule_and_is_named_alone(self):
        code, _, err = main(FakeRehearsalAzure(), "rehearse", "all", "endpoint")
        self.assertEqual(code, 2)
        self.assertIn("name it alone", err)
        code, _, err = main(FakeRehearsalAzure(rules=[]), "rehearse", "all")
        self.assertEqual(code, 1)
        self.assertIn("has no rehearsal rules", err)

    def test_a_responder_that_is_not_a_key_is_refused(self):
        code, _, err = main(FakeRehearsalAzure(), "rehearse", "Endpoint'; drop")
        self.assertEqual(code, 2)
        self.assertIn("must be a responder's key", err)


class RoomTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.UTC)

    def at(self, *minutes_ago):
        return [(self.NOW - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.1234567Z") for minutes in minutes_ago]

    def test_two_alerts_or_fewer_leave_room_for_a_rehearsals_two(self):
        self.assertIsNone(soc_live.rehearsal_room([], self.NOW))
        self.assertIsNone(soc_live.rehearsal_room(self.at(100, 10), self.NOW))

    def test_three_wait_for_the_earliest_to_leave_the_window(self):
        self.assertEqual(soc_live.rehearsal_room(self.at(100, 50, 10), self.NOW).strftime("%H:%M"), "12:20")

    def test_four_wait_for_the_second_earliest(self):
        self.assertEqual(soc_live.rehearsal_room(self.at(100, 50, 20, 10), self.NOW).strftime("%H:%M"), "13:10")


class ToldTests(unittest.TestCase):
    def sentinel(self, fake):
        return sentinel_for(fake)

    def test_a_sync_that_told_the_ticket_nothing_is_not_the_end_of_the_wait(self):
        fake = FakeAzure(incident())
        fake.runs = {"dispatcher": [run("d1", "Succeeded"), run("d2", "Succeeded")], "sync": [run("s1", "Succeeded")]}
        self.assertIsNone(soc_live.told(self.sentinel(fake), fake.incident, {"d1"}, "of the change"))

    def test_a_run_still_going_is_waited_for(self):
        fake = FakeAzure(incident())
        fake.runs = {"sync": [run("s1", "Running")], "ticket-servicenow": [run("t1", "Succeeded")]}
        self.assertIsNone(soc_live.told(self.sentinel(fake), fake.incident, set(), "of the change"))

    def test_the_runs_are_given_once_the_ticket_logic_app_has_succeeded(self):
        fake = FakeAzure(incident())
        fake.runs = {"dispatcher": [run("d1", "Succeeded")], "sync": [run("s1", "Succeeded")], "ticket-servicenow": [run("t0", "Succeeded"), run("t1", "Succeeded")]}
        found = soc_live.told(self.sentinel(fake), fake.incident, {"t0"}, "of the change")
        self.assertEqual(sorted(one["id"] for one in found), ["d1", "s1", "t1"])

    def test_a_broken_run_fails_and_says_what_was_not_told(self):
        fake = FakeAzure(incident())
        fake.runs = {"sync": [run("s1", "Failed", error="The ledger refused the write")]}
        with self.assertRaisesRegex(soc_live.Failed, "The ledger refused the write.*so the ticket was not told of the change"):
            soc_live.told(self.sentinel(fake), fake.incident, set(), "of the change")


class UpdateTests(unittest.TestCase):
    def sentinel(self, fake):
        return sentinel_for(fake)

    def test_a_change_keeps_the_status_and_the_rest_of_the_incident(self):
        fake = FakeAzure(incident(status="Active"))
        self.sentinel(fake).update_incident(fake.incident, {"severity": "High"}, "change the severity of")
        self.assertEqual(fake.puts[0]["properties"], {"title": "Something happened", "description": "What happened", "severity": "High", "status": "Active"})
        self.assertEqual(fake.puts[0]["etag"], '"7"')

    def test_a_change_to_a_closed_incident_keeps_how_it_was_closed(self):
        closed = incident(status="Closed", classification="BenignPositive", classificationReason="SuspiciousButExpected", classificationComment="Checked.")
        fake = FakeAzure(closed)
        self.sentinel(fake).update_incident(fake.incident, {"severity": "High"}, "change the severity of")
        sent = fake.puts[0]["properties"]
        self.assertEqual((sent["status"], sent["classification"], sent["classificationReason"], sent["classificationComment"]), ("Closed", "BenignPositive", "SuspiciousButExpected", "Checked."))

    def test_a_reopened_incident_is_sent_without_how_it_was_closed(self):
        closed = incident(status="Closed", classification="BenignPositive", classificationReason="SuspiciousButExpected", classificationComment="Checked.")
        fake = FakeAzure(closed)
        self.sentinel(fake).update_incident(fake.incident, {"status": "Active"}, "reopen")
        sent = fake.puts[0]["properties"]
        self.assertEqual(sent["status"], "Active")
        self.assertFalse({"classification", "classificationReason", "classificationComment"} & set(sent))


class AzureTests(unittest.TestCase):
    def test_a_token_is_asked_for_again_once_it_is_four_minutes_old(self):
        asked = []
        clock = [0.0]

        def cli(arguments, **_):
            asked.append(arguments)
            return argparse.Namespace(returncode=0, stdout=f"token-{len(asked)}\n", stderr="")

        azure = soc_live.Azure(run=cli, clock=lambda: clock[0])
        self.assertEqual(azure.token(soc_live.ARM), "token-1")
        clock[0] = 200.0
        self.assertEqual(azure.token(soc_live.ARM), "token-1")
        clock[0] = 241.0
        self.assertEqual(azure.token(soc_live.ARM), "token-2")
        self.assertEqual(len(asked), 2)
        self.assertNotIn("token-1", " ".join(asked[0]))

    def test_a_list_follows_its_pages_and_sends_no_token_elsewhere(self):
        azure = soc_live.Azure(run=None)
        pages = {
            "first": {"value": [1, 2], "nextLink": f"{soc_live.ARM}/next?page=2"},
            f"{soc_live.ARM}/next?page=2": {"value": [3], "nextLink": "https://example.com/next?page=3"},
        }
        called = []

        def call(method, url, resource, body, what):
            called.append(url)
            return pages["first"] if "api-version" in url else pages[url]

        azure.call = call
        with self.assertRaisesRegex(soc_live.Failed, "the next page is at another address"):
            azure.arm_list("/things", "2025-09-01", "list the things")
        self.assertEqual(called[1:], [f"{soc_live.ARM}/next?page=2"])
        pages[f"{soc_live.ARM}/next?page=2"] = {"value": [3]}
        self.assertEqual(azure.arm_list("/things", "2025-09-01", "list the things"), [1, 2, 3])


class Answers:
    """An opener that answers each call in turn: with a status and headers to refuse with, a fault to
    raise, or a body."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            status, headers = answer
            raise urllib.error.HTTPError(request.full_url, status, "refused", headers, io.BytesIO(b'{"error": {"message": "Not now."}}'))
        if isinstance(answer, Exception):
            raise answer
        return contextlib.closing(io.BytesIO(json.dumps(answer).encode()))


class RetryTests(unittest.TestCase):
    """A call is made again only when making it again is safe."""

    URL = "https://example.com/thing"

    def azure(self, *answers):
        opener, waits = Answers(*answers), []
        return soc_live.Azure(run=None, opener=opener, pause=waits.append), opener, waits

    def test_a_throttled_call_waits_as_long_as_azure_asks_and_is_made_again(self):
        azure, opener, waits = self.azure((429, {"Retry-After": "7"}), (429, {}), {"value": 1})
        self.assertEqual(azure.call("GET", self.URL, None, None, "read the thing"), {"value": 1})
        self.assertEqual((opener.calls, waits), (3, [7, 10]))

    def test_a_throttled_write_is_made_again_since_azure_did_nothing_with_it(self):
        azure, opener, waits = self.azure((429, {"Retry-After": "600"}), {})
        self.assertEqual(azure.call("PUT", self.URL, None, {"a": 1}, "write the thing"), {})
        self.assertEqual((opener.calls, waits), (2, [60]))

    def test_a_read_that_met_a_passing_fault_or_no_answer_is_made_again(self):
        faults = ((503, {}), urllib.error.URLError("no route"), TimeoutError("timed out"), ConnectionResetError("reset"))
        for fault in faults:
            with self.subTest(fault):
                azure, opener, waits = self.azure(fault, {"value": 1})
                self.assertEqual(azure.call("GET", self.URL, None, None, "read the thing"), {"value": 1})
                self.assertEqual((opener.calls, waits), (2, [5]))

    def test_a_query_is_a_read_though_it_is_a_post(self):
        azure, opener, _ = self.azure((502, {}), {"tables": []})
        self.assertEqual(azure.call("POST", self.URL, None, {"query": "T"}, "run the query", read=True), {"tables": []})
        self.assertEqual(opener.calls, 2)

    def test_a_workspace_query_is_made_again_after_a_passing_fault(self):
        def cli(arguments, **_):
            return argparse.Namespace(returncode=0, stdout="token\n", stderr="")

        opener, waits = Answers((502, {}), {"tables": [{"columns": [{"name": "Stage"}], "rows": [["opened"]]}]}), []
        azure = soc_live.Azure(run=cli, opener=opener, pause=waits.append)
        self.assertEqual(azure.query("55555555-5555-5555-5555-555555555555", "SocIncidents_CL", "read the rows"), [{"Stage": "opened"}])
        self.assertEqual((opener.calls, waits), (2, [5]))

    def test_a_write_that_met_a_fault_is_not_made_again_since_it_may_have_landed(self):
        for fault in ((503, {}), urllib.error.URLError("no route")):
            with self.subTest(fault):
                azure, opener, waits = self.azure(fault, {})
                with self.assertRaises(soc_live.Failed):
                    azure.call("PUT", self.URL, None, {"a": 1}, "write the thing")
                self.assertEqual((opener.calls, waits), (1, []))

    def test_a_refusal_is_not_asked_again(self):
        for status in (400, 401, 403, 404, 409):
            with self.subTest(status):
                azure, opener, waits = self.azure((status, {}), {})
                with self.assertRaises(soc_live.Failed) as refused:
                    azure.call("GET", self.URL, None, None, "read the thing")
                self.assertEqual((refused.exception.status, opener.calls, waits), (status, 1, []))

    def test_a_call_that_keeps_failing_is_given_up_with_its_last_answer(self):
        azure, opener, waits = self.azure(*[(503, {})] * 4)
        with self.assertRaisesRegex(soc_live.Failed, "Could not read the thing: HTTP 503. Not now."):
            azure.call("GET", self.URL, None, None, "read the thing")
        self.assertEqual((opener.calls, waits), (4, [5, 10, 20]))

    def test_a_sign_in_that_fails_is_said_at_once(self):
        waits = []

        def cli(arguments, **_):
            return argparse.Namespace(returncode=1, stdout="", stderr="Please run az login.")

        azure = soc_live.Azure(run=cli, opener=Answers(), pause=waits.append)
        with self.assertRaisesRegex(soc_live.Failed, "Sign in with az login"):
            azure.call("GET", self.URL, soc_live.ARM, None, "read the thing")
        self.assertEqual(waits, [])


class TogetherTests(unittest.TestCase):
    def test_each_task_ends_as_a_pass_a_failure_or_not_run_and_none_stops_another(self):
        def passes(say):
            say("working")
            return "did the thing"

        def fails(_say):
            raise soc_live.Failed("the ticket did not open")

        def skipped(_say):
            raise soc_live.Skipped("needs the ticket system's sign-in")

        def faulty(_say):
            raise KeyError("ticketNumber")

        lines = []
        results = soc_live.together({"one": passes, "two": fails, "three": skipped, "four": faulty}, lines.append)
        self.assertEqual(
            results,
            {
                "one": ("PASS", "did the thing"),
                "two": ("FAIL", "the ticket did not open"),
                "three": ("SKIP", "needs the ticket system's sign-in"),
                "four": ("FAIL", "KeyError: 'ticketNumber'"),
            },
        )
        self.assertIn("[one] working", lines)
        self.assertIn("[one] PASS: did the thing", lines)
        self.assertIn("[two] FAIL: the ticket did not open", lines)

    def test_the_summary_fails_when_anything_failed_and_not_for_what_was_not_run(self):
        lines = []
        self.assertEqual(soc_live.summary({"one": ("PASS", "ok"), "three": ("SKIP", "why")}, lines.append), 0)
        self.assertIn("1 passed, 0 failed, 1 not run.", lines)
        self.assertEqual(soc_live.summary({"one": ("PASS", "ok"), "two": ("FAIL", "why")}, lines.append), 1)
        self.assertIn("two  FAIL  why", lines)


if __name__ == "__main__":
    unittest.main()
