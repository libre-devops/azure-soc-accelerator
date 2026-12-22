#!/usr/bin/env python3
"""Tests for scripts/soc_payloads.py, against a stand-in deployment held in memory.

What matters most here is what must never happen: a payload written with something of the
deployment's own still in it, or a real incident read at all.

Run: python3 -m unittest discover -s tests/scripts
"""

import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import soc_live
import soc_payloads

# Made up for these tests, in the shape of real ones: no first part is one character repeated.
SUBSCRIPTION = "3f2b9c1e-7a44-4d0b-9e51-0c6a2d8f1b73"
TENANT = "8d1c4e2a-5b36-4f7e-a2c9-6e0b3d9f4a15"
INCIDENT = "c4a7e1b2-9d35-4f68-b0a1-2e7c5d8f9a36"
ALERT = "5e9b2d7c-1f46-4a83-8c02-7d3e6f1a9b54"
OBJECT = "a2f8c6e4-3b17-4d92-9e05-1c7b4a6d8f20"
RECORD = "e1cb457d83dd971008409529feaad35a"
SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
MICROSOFT_TEST = "12345678-1234-1234-1234-1234567890ab"
WORKSPACE = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-one/providers/Microsoft.OperationalInsights/workspaces/log-one"


def dispatcher_body(title="Rehearsal (xdr): a made-up alert about rehearsal-host-01", person="Pat Real"):
    return {
        "workspaceId": OBJECT,
        "object": {
            "id": f"{WORKSPACE}/providers/Microsoft.SecurityInsights/Incidents/{INCIDENT}",
            "name": INCIDENT,
            "properties": {
                "title": title,
                "incidentUrl": f"https://portal.azure.com/#asset/Microsoft_Azure_Security_Insights/Incident{WORKSPACE}/providers/Microsoft.SecurityInsights/Incidents/{INCIDENT}",
                "owner": {"objectId": OBJECT, "email": "pat.real@contoso.example", "assignedTo": person, "userPrincipalName": "pat.real@contoso.example"},
                "alerts": [{"properties": {"alertLink": f"https://security.microsoft.com/alerts/sn{ALERT}?tid={TENANT}", "systemAlertId": ALERT}}],
                "relatedEntities": [
                    {"kind": "Account", "properties": {"accountName": "rehearsal.user", "friendlyName": "rehearsal.user@example.com"}},
                    {"kind": "FileHash", "properties": {"hashValue": SHA256, "friendlyName": f"{SHA256}(SHA256)"}},
                ],
                "comments": [{"properties": {
                    "message": f"Ticket SIR0010042 is open: https://dev12345.service-now.com/nav_to.do?uri=%2Fsn_si_incident.do%3Fsys_id%3D{RECORD}.",
                    "author": {"name": "Comment created from playbook - logic-one-responder-xdr", "email": None, "userPrincipalName": None, "objectId": OBJECT},
                }}],
            },
        },
        "incidentUpdates": {"updatedBy": {"source": "User", "name": person}},
    }


ALERT_BODY = {
    "schemaId": "azureMonitorCommonAlertSchema",
    "data": {
        "essentials": {"alertId": f"/subscriptions/{SUBSCRIPTION}/providers/Microsoft.AlertsManagement/alerts/{ALERT}", "alertRule": "A Logic App run failed"},
        "alertContext": {"condition": {"allOf": [{
            "dimensions": [{"name": "Workflow", "value": "logic-one-watch"}],
            "linkToSearchResultsUI": f"https://portal.azure.com#@{TENANT}/blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/source/Alerts/q/secret-query",
        }]}},
    },
}


class FakeAzure:
    def __init__(self, person=True):
        self.person = person

    def subscription(self):
        return SUBSCRIPTION

    def tenant_id(self):
        return TENANT

    def signed_in_user(self):
        if not self.person:
            raise soc_live.Failed("Signed in as an application.")
        return {"objectId": OBJECT, "userPrincipalName": "pat.real@contoso.example", "assignedTo": "Pat Real"}


class FakeSentinel:
    """A deployment with one incident, and what each of its runs was called with."""

    def __init__(self, title="Rehearsal (xdr): a made-up alert about rehearsal-host-01", description="", bodies=None, person=True):
        self.azure = FakeAzure(person)
        self.title, self.description = title, description
        self.bodies = bodies if bodies is not None else {"d1": dispatcher_body(title), "d2": dispatcher_body(title), "s1": {"correlationId": INCIDENT, "decision": "sync"}}
        self.read = []

    def incident(self, number):
        return {"name": INCIDENT, "properties": {"incidentNumber": number, "title": self.title, "description": self.description}}

    def runs(self, tracking):
        if tracking.startswith("alert-"):
            return [{"id": "i1", "workflow": "intake"}] if tracking == f"alert-{ALERT}" else []
        return [{"id": "d1", "workflow": "dispatcher"}, {"id": "s1", "workflow": "sync"}, {"id": "d2", "workflow": "dispatcher"}]

    def trigger_body(self, workflow, run_id):
        self.read.append(run_id)
        return ALERT_BODY if run_id == "i1" else self.bodies[run_id]


def run(sentinel, *arguments):
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as folder:
        code = soc_payloads.main([*arguments, "--to", folder], sentinel=sentinel, out=out, err=err)
        written = {path.name: path.read_text(encoding="utf-8") for path in sorted(pathlib.Path(folder).glob("*"))}
    return code, written, out.getvalue(), err.getvalue()


class ReplacedTests(unittest.TestCase):
    def setUp(self):
        self.body = soc_payloads.replaced({"one": dispatcher_body(), "two": ALERT_BODY}, SUBSCRIPTION, TENANT)
        self.text = json.dumps(self.body)

    def test_the_subscription_and_the_tenant_become_the_zero_guid(self):
        self.assertNotIn(SUBSCRIPTION, self.text)
        self.assertNotIn(TENANT, self.text)
        self.assertTrue(self.body["one"]["object"]["id"].startswith(f"/subscriptions/{soc_payloads.ZERO}/resourceGroups/rg-one/"))
        self.assertTrue(self.body["one"]["object"]["properties"]["alerts"][0]["properties"]["alertLink"].endswith(f"?tid={soc_payloads.ZERO}"))

    def test_a_guid_has_one_stand_in_wherever_it_appears_and_across_the_payloads(self):
        properties = self.body["one"]["object"]["properties"]
        name = self.body["one"]["object"]["name"]
        self.assertRegex(name, r"^aaaaaaaa-0000-0000-0000-\d{12}$")
        self.assertTrue(self.body["one"]["object"]["id"].endswith(name))
        self.assertTrue(properties["incidentUrl"].endswith(name))
        alert = properties["alerts"][0]["properties"]["systemAlertId"]
        self.assertNotEqual(alert, name)
        self.assertIn(f"/alerts/sn{alert}?", properties["alerts"][0]["properties"]["alertLink"])
        # The same alert id, in the other payload.
        self.assertTrue(self.body["two"]["data"]["essentials"]["alertId"].endswith(alert))
        self.assertNotIn(INCIDENT, self.text)
        self.assertNotIn(ALERT, self.text)

    def test_a_guid_that_is_already_made_up_is_kept(self):
        kept = {"alertId": f"/subscriptions/11111111-1111-1111-1111-111111111111/providers/Microsoft.AlertsManagement/alerts/{MICROSOFT_TEST}", "tenant": soc_payloads.ZERO}
        self.assertEqual(soc_payloads.replaced({"one": kept}, SUBSCRIPTION, TENANT)["one"], kept)

    def test_replacing_again_changes_nothing(self):
        self.assertEqual(soc_payloads.replaced(self.body, SUBSCRIPTION, TENANT), self.body)

    def test_a_ticket_record_id_and_host_are_replaced_and_a_file_hash_is_not(self):
        message = self.body["one"]["object"]["properties"]["comments"][0]["properties"]["message"]
        self.assertEqual(message, f"Ticket SIR0010042 is open: https://example.service-now.com/nav_to.do?uri=%2Fsn_si_incident.do%3Fsys_id%3D{soc_payloads.STAND_IN_RECORD}.")
        self.assertNotIn(RECORD, self.text)
        self.assertIn(SHA256, self.text)
        self.assertEqual(soc_payloads.replaced({"one": {"id": RECORD, "site": "https://contoso.atlassian.net/browse/SOC-1"}}, SUBSCRIPTION, TENANT)["one"],
                         {"id": soc_payloads.STAND_IN_RECORD, "site": "https://example.atlassian.net/browse/SOC-1"})

    def test_a_person_is_replaced_where_a_payload_names_one_and_a_logic_app_is_not(self):
        properties = self.body["one"]["object"]["properties"]
        self.assertEqual({key: properties["owner"][key] for key in ("email", "assignedTo", "userPrincipalName")},
                         {"email": "sam@example.com", "assignedTo": "Sam Example", "userPrincipalName": "sam@example.com"})
        self.assertEqual(self.body["one"]["incidentUpdates"]["updatedBy"], {"source": "User", "name": "Sam Example"})
        self.assertEqual(properties["comments"][0]["properties"]["author"]["name"], "Comment created from playbook - logic-one-responder-xdr")
        self.assertNotIn("Pat", self.text)

    def test_a_name_that_is_not_a_persons_stays(self):
        self.assertEqual(self.body["two"]["data"]["alertContext"]["condition"]["allOf"][0]["dimensions"], [{"name": "Workflow", "value": "logic-one-watch"}])
        entities = self.body["one"]["object"]["properties"]["relatedEntities"]
        self.assertEqual(entities[0]["properties"], {"accountName": "rehearsal.user", "friendlyName": "rehearsal.user@example.com"})

    def test_an_address_elsewhere_is_replaced_and_an_example_one_is_kept(self):
        body = soc_payloads.replaced({"one": {"note": "Told pat.real@contoso.example and rehearsal.user@example.com"}}, SUBSCRIPTION, TENANT)
        self.assertEqual(body["one"]["note"], "Told sam@example.com and rehearsal.user@example.com")

    def test_an_alerts_links_to_its_results_are_replaced_whole(self):
        link = self.body["two"]["data"]["alertContext"]["condition"]["allOf"][0]["linkToSearchResultsUI"]
        self.assertEqual(link, "https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/linkToSearchResultsUI")
        self.assertNotIn("secret-query", self.text)


class SaveTests(unittest.TestCase):
    def test_each_run_is_written_once_replaced_and_named_by_its_logic_app_in_order(self):
        sentinel = FakeSentinel()
        code, written, _, err = run(sentinel, "23")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(written), ["incident-23-dispatcher-1.json", "incident-23-dispatcher-2.json", "incident-23-sync-1.json"])
        self.assertEqual(sentinel.read, ["d1", "s1", "d2"])
        everything = "".join(written.values())
        for yours in (SUBSCRIPTION, TENANT, INCIDENT, ALERT, OBJECT, RECORD, "Pat", "contoso", "dev12345"):
            self.assertNotIn(yours, everything)
        # The incident's id is the same stand-in in the dispatcher's payload and in sync's.
        name = json.loads(written["incident-23-dispatcher-1.json"])["object"]["name"]
        self.assertEqual(json.loads(written["incident-23-sync-1.json"])["correlationId"], name)

    def test_the_summary_lists_every_host_address_and_name_left(self):
        _, _, out, _ = run(FakeSentinel(), "23")
        self.assertIn("hosts: example.service-now.com, portal.azure.com, security.microsoft.com", out)
        self.assertIn("email addresses: rehearsal.user@example.com, sam@example.com", out)
        for name in ("Sam Example", "rehearsal.user", "Comment created from playbook - logic-one-responder-xdr"):
            self.assertIn(f"    {name}\n", out)

    def test_an_alert_is_saved_by_its_correlation_id(self):
        code, written, _, err = run(FakeSentinel(), "--alert", f"alert-{ALERT}")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(written), ["alert-1-intake-1.json"])
        self.assertEqual(json.loads(written["alert-1-intake-1.json"])["data"]["essentials"]["alertRule"], "A Logic App run failed")

    def test_a_real_incident_is_refused_before_anything_of_it_is_read(self):
        sentinel = FakeSentinel(title="Suspicious sign-in for pat.real", description="A real alert.")
        code, written, _, err = run(sentinel, "23")
        self.assertEqual(code, 1)
        self.assertIn("Incident 23 is not a test incident, so nothing was read.", err)
        self.assertEqual((written, sentinel.read), ({}, []))

    def test_an_incident_the_tests_raised_is_read_whatever_its_title(self):
        for title, description in ((f"{soc_live.TEST_MARK} of the ticket automation", ""), ("two changes at once", soc_live.TEST_DESCRIPTION)):
            code, written, _, err = run(FakeSentinel(title=title, description=description), "23")
            self.assertEqual((code, len(written)), (0, 3), err)

    def test_nothing_is_written_when_something_of_yours_is_left(self):
        # A person's name in running text, where nothing marks it as one.
        bodies = {"d1": {"note": "Pat Real asked for this to be closed."}, "d2": {}, "s1": {}}
        code, written, _, err = run(FakeSentinel(bodies=bodies), "23")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was written", err)
        self.assertIn("incident-23-dispatcher-1: your name", err)
        self.assertNotIn("Pat", err)
        self.assertEqual(written, {})

    def test_a_host_named_in_the_environment_is_looked_for(self):
        bodies = {"d1": {"note": "See contoso.example.internal for the ticket"}, "d2": {}, "s1": {}}
        with mock.patch.dict("os.environ", {"SERVICENOW_INSTANCE_URL": "https://contoso.example.internal"}):
            code, written, _, err = run(FakeSentinel(bodies=bodies), "23")
        self.assertEqual((code, written), (1, {}))
        self.assertIn("the host in SERVICENOW_INSTANCE_URL", err)

    def test_an_application_signed_in_has_no_person_to_look_for(self):
        code, written, _, err = run(FakeSentinel(person=False), "23")
        self.assertEqual((code, len(written)), (0, 3), err)

    def test_a_number_or_an_alert_has_to_be_given(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            soc_payloads.main([], sentinel=FakeSentinel())

    def test_nothing_is_written_when_no_run_carried_one_of_the_ids_asked_for(self):
        other = f"alert-{OBJECT}"
        code, written, _, err = run(FakeSentinel(), "23", "--alert", other)
        self.assertEqual((code, written), (1, {}))
        self.assertIn(f"No run carried the correlation id {other}, so nothing was written.", err)

    def test_an_alert_id_that_is_no_correlation_id_is_refused(self):
        code, written, _, err = run(FakeSentinel(), "--alert", "alert-x' or 1 eq 1")
        self.assertEqual((code, written), (1, {}))
        self.assertIn("is not a correlation id", err)


if __name__ == "__main__":
    unittest.main()
