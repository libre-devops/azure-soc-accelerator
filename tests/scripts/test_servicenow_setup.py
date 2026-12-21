#!/usr/bin/env python3
"""Tests for scripts/servicenow_setup.py, against a stand-in for the ServiceNow Table API.

The stand-in runs on this machine and keeps its records in memory, so the tests need no ServiceNow
instance and send nothing anywhere else. They prove what the script sends and that running it twice
makes nothing twice. They do not prove how ServiceNow itself behaves.

Run: python3 -m unittest discover -s tests/scripts
"""

import base64
import contextlib
import http.server
import io
import json
import os
import pathlib
import sys
import threading
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import servicenow_setup  # noqa: E402  (the path is set on the line above)

IDENTITY_USER = servicenow_setup.IDENTITY_USER

TENANT = "11111111-1111-1111-1111-111111111111"
AUDIENCE = "22222222-2222-2222-2222-222222222222"
IDENTITY = "33333333-3333-3333-3333-333333333333"
OTHER = "44444444-4444-4444-4444-444444444444"
GONE = "55555555-5555-5555-5555-555555555555"
SIGN_IN = "Basic " + base64.b64encode(b"admin:made-up-password").decode("ascii")


class TableApi(http.server.BaseHTTPRequestHandler):
    """A few tables held in memory, answering the calls the script makes."""

    def log_message(self, format, *args):  # noqa: A002  (the base class names it)
        pass

    def answer(self, status, body=None, headers=None):
        payload = json.dumps(body).encode("utf-8") if body is not None else b""
        self.send_response(status)
        for name, value in (headers or {}).items():
            # A line break in a value would start a header of its own, so none is ever sent.
            self.send_header(name, str(value).replace("\r", "").replace("\n", ""))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def handle_call(self):
        state = self.server.state
        url = urllib.parse.urlsplit(self.path)
        state["calls"].append((self.command, url.path))

        if state["redirect_to"]:
            return self.answer(302, headers={"Location": state["redirect_to"]})
        if self.headers.get("Authorization") != SIGN_IN:
            return self.answer(401, {"error": {"message": "User Not Authenticated"}})

        parts = url.path.strip("/").split("/")
        if parts[:3] != ["api", "now", "table"] or len(parts) not in (4, 5):
            return self.answer(404, {"error": {"message": "No such path"}})
        table = state["tables"].setdefault(parts[3], [])
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None

        if self.command == "GET":
            query = urllib.parse.parse_qs(url.query).get("sysparm_query", [""])[0]
            terms = [term.split("=", 1) for term in query.split("^") if "=" in term]
            found = [row for row in table if all(row.get(field) == value for field, value in terms)]
            return self.answer(200, {"result": found})
        if self.command == "POST":
            state["made"] += 1
            row = {**body, "sys_id": f"{state['made']:032x}"}
            table.append(row)
            return self.answer(201, {"result": row})
        if self.command == "PATCH":
            for row in table:
                if row["sys_id"] == parts[4]:
                    row.update(body)
                    return self.answer(200, {"result": row})
            return self.answer(404, {"error": {"message": "No Record found"}})
        if self.command == "DELETE":
            for row in table:
                if row["sys_id"] == parts[4]:
                    table.remove(row)
                    # ServiceNow answers a delete with no body.
                    self.send_response(204)
                    self.end_headers()
                    return None
            return self.answer(404, {"error": {"message": "No Record found"}})
        return self.answer(405, {"error": {"message": "Method not allowed"}})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_call  # noqa: N815  (the base class names them)


def serve():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), TableApi)
    server.state = {
        "calls": [],
        "made": 0,
        "redirect_to": None,
        "tables": {
            "sys_db_object": [{"sys_id": "a" * 32, "name": "sn_si_incident"}],
            "sys_user_role": [{"sys_id": "b" * 32, "name": "sn_si.basic"}],
        },
    }
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Directory:
    """Microsoft Entra ID as the teardown sees it: the identities it has, and any it cannot answer for."""

    def __init__(self, *existing, unanswered=()):
        self.existing = set(existing)
        self.unanswered = set(unanswered)
        self.asked = []

    def exists(self, object_id):
        self.asked.append(object_id)
        if object_id in self.unanswered:
            raise servicenow_setup.Refused(f"Microsoft Entra ID did not say whether the identity {object_id} exists (HTTP 403), so nothing more was changed.")
        return object_id in self.existing


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.server = serve()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.tables = self.server.state["tables"]
        # The environment is put back after each test. A real sign-in held in the shell, such as ldo's
        # SNOW_* settings, is taken out first, so a test can never send it, even to the stand-in.
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("SERVICENOW_INSTANCE_URL", "SERVICENOW_USERNAME", "SNOW_INSTANCE_URL", "SNOW_INSTANCE_USERNAME", "SNOW_INSTANCE_PASSWORD"):
            os.environ.pop(name, None)
        os.environ["SERVICENOW_PASSWORD"] = "made-up-password"

    def run_script(self, *extra, url=None, with_url=True):
        """Run the script and return (exit code, what it printed, what it printed as errors)."""
        arguments = [*(["--instance-url", url or self.url] if with_url else []), *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = servicenow_setup.main(arguments)
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue(), err.getvalue()

    def set_up(self, *extra, url=None, with_url=True):
        return self.run_script(
            "--tenant-id", TENANT, "--audience-client-id", AUDIENCE, "--identity-object-id", IDENTITY, *extra, url=url, with_url=with_url
        )

    def tear_down(self, *extra, directory=None):
        """Run --teardown against the stand-in and a directory held in memory."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = servicenow_setup.main(["--instance-url", self.url, "--teardown", *extra], directory=directory or Directory())
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue(), err.getvalue()

    def three_builds(self):
        """Users setup made for three identities, and a person's account, which is none of setup's."""
        for identity in (IDENTITY, OTHER, GONE):
            self.run_script("--tenant-id", TENANT, "--audience-client-id", AUDIENCE, "--identity-object-id", identity)
        self.tables["sys_user"].append({"sys_id": "c" * 32, "user_name": "alex", "first_name": "Alex", "last_name": IDENTITY_USER, "active": "true"})

    def user(self, user_name):
        found = [row for row in self.tables["sys_user"] if row["user_name"] == user_name]
        return found[0] if found else None

    def use_ldo_sign_in(self, instance_url):
        """Hold the sign-in as ldo's SNOW_* settings for instance_url, and nothing else."""
        os.environ.pop("SERVICENOW_PASSWORD", None)
        os.environ["SNOW_INSTANCE_URL"] = instance_url
        os.environ["SNOW_INSTANCE_USERNAME"] = "admin"
        os.environ["SNOW_INSTANCE_PASSWORD"] = "made-up-password"

    def test_the_first_run_writes_the_trust_the_user_and_the_role(self):
        code, out, err = self.set_up()
        self.assertEqual((code, err), (0, ""))

        (provider,) = self.tables["oidc_provider_configuration"]
        self.assertEqual(provider["oidc_url"], f"https://login.microsoftonline.com/{TENANT}/v2.0/.well-known/openid-configuration")
        self.assertEqual(provider["issuer_uri"], f"https://login.microsoftonline.com/{TENANT}/v2.0")
        self.assertEqual((provider["user_claim"], provider["user_field"]), ("oid", "user_name"))
        self.assertEqual((provider["enable_jti_verification"], provider["jti_claim"]), ("false", "uti"))

        (entity,) = self.tables["oauth_oidc_entity"]
        self.assertEqual(entity["client_id"], AUDIENCE)
        self.assertEqual((entity["type"], entity["token_format"]), ("oauth_provider", "jwt"))
        self.assertEqual(entity["oidc_provider_configuration"], provider["sys_id"])

        (user,) = self.tables["sys_user"]
        self.assertEqual((user["user_name"], user["web_service_access_only"]), (IDENTITY, "true"))

        (grant,) = self.tables["sys_user_has_role"]
        self.assertEqual((grant["user"], grant["role"]), (user["sys_id"], "b" * 32))

        self.assertIn(f'servicenow_audience     = "api://{AUDIENCE}"', out)
        self.assertNotIn("made-up-password", out)

    def test_a_second_run_makes_nothing_twice(self):
        self.set_up()
        made = self.server.state["made"]
        code, out, _ = self.set_up()

        self.assertEqual(code, 0)
        self.assertEqual(self.server.state["made"], made)
        for table in ("oidc_provider_configuration", "oauth_oidc_entity", "sys_user", "sys_user_has_role"):
            self.assertEqual(len(self.tables[table]), 1, table)
        self.assertIn("updated  user", out)
        self.assertIn("held     role: sn_si.basic", out)

    def test_a_second_run_puts_a_changed_setting_back(self):
        self.set_up()
        self.tables["oauth_oidc_entity"][0]["token_format"] = "opaque"
        self.set_up()
        self.assertEqual(self.tables["oauth_oidc_entity"][0]["token_format"], "jwt")

    def test_a_role_the_instance_does_not_have_stops_the_run(self):
        code, _, err = self.set_up("--role", "no.such.role")
        self.assertEqual(code, 1)
        self.assertIn("The role no.such.role does not exist", err)
        self.assertNotIn("sys_user_has_role", self.tables)

    def test_a_missing_table_stops_the_run_before_anything_is_written(self):
        code, _, err = self.set_up("--table", "x_not_installed")
        self.assertEqual(code, 1)
        self.assertIn("The table x_not_installed does not exist", err)
        self.assertEqual(self.server.state["made"], 0)

    def test_a_wrong_password_is_reported_and_not_printed(self):
        os.environ["SERVICENOW_PASSWORD"] = "another-made-up-password"
        code, out, err = self.set_up()
        self.assertEqual(code, 1)
        self.assertIn("HTTP 401", err)
        self.assertNotIn("another-made-up-password", out + err)

    def test_a_redirect_is_refused_and_the_sign_in_is_not_sent_on(self):
        elsewhere = serve()
        self.addCleanup(elsewhere.server_close)
        self.addCleanup(elsewhere.shutdown)
        self.server.state["redirect_to"] = f"http://127.0.0.1:{elsewhere.server_address[1]}/wake"

        code, _, err = self.set_up()

        self.assertEqual(code, 1)
        self.assertIn("answered with a redirect", err)
        self.assertEqual(elsewhere.state["calls"], [])

    def test_a_dry_run_calls_nothing(self):
        code, out, _ = self.set_up("--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(self.server.state["calls"], [])
        self.assertEqual(json.loads(out[out.index("{") : out.rindex("}") + 1])["entity"]["token_format"], "jwt")

    def test_an_address_that_is_not_https_is_refused(self):
        code, _, err = self.set_up(url="http://example.service-now.com")
        self.assertEqual(code, 2)
        self.assertIn("must be an https address", err)

    def test_an_identity_that_is_not_a_guid_is_refused(self):
        code, _, err = self.run_script("--tenant-id", TENANT, "--audience-client-id", AUDIENCE, "--identity-object-id", "not-a-guid")
        self.assertEqual(code, 2)
        self.assertIn("--identity-object-id is needed, and must be a GUID", err)

    def test_show_choices_lists_values_and_changes_nothing(self):
        self.tables["sys_choice"] = [
            {"sys_id": "c" * 32, "name": "sn_si_incident", "element": "state", "inactive": "false", "value": "3", "label": "Closed"},
            {"sys_id": "d" * 32, "name": "sn_si_incident", "element": "close_code", "inactive": "false", "value": "101", "label": "Threat mitigated"},
        ]
        code, out, _ = self.run_script("--show-choices")
        self.assertEqual(code, 0)
        self.assertIn("     3  Closed", out)
        self.assertIn("sn_si_incident.close_code", out)
        self.assertIn("   101  Threat mitigated", out)
        self.assertIn("none defined on this table", out)
        self.assertEqual(self.server.state["made"], 0)
        self.assertTrue(all(method == "GET" for method, _ in self.server.state["calls"]))

    def ticket(self, number, correlation_id, created_by=IDENTITY, **fields):
        return {"sys_id": number.lower().rjust(32, "0"), "number": number, "correlation_id": correlation_id, "sys_created_by": created_by, "state": "Closed", **fields}

    def test_show_ticket_finds_a_ticket_by_its_number_and_changes_nothing(self):
        self.tables["sn_si_incident"] = [
            self.ticket("SIR0010001", TENANT, closed_at="2026-12-20 11:00:32", close_notes="The incident was closed."),
        ]
        code, out, _ = self.run_script("--show-ticket", "SIR0010001", "--identity-object-id", IDENTITY)
        self.assertEqual(code, 0)
        self.assertIn("SIR0010001  Closed", out)
        self.assertIn("raised by the ticket identity: yes", out)
        self.assertIn("close notes     The incident was closed.", out)
        self.assertTrue(all(method == "GET" for method, _ in self.server.state["calls"]))

    def test_show_ticket_says_when_another_account_raised_it(self):
        self.tables["sn_si_incident"] = [self.ticket("SIR0010001", TENANT, created_by="admin")]
        code, out, _ = self.run_script("--show-ticket", "SIR0010001", "--identity-object-id", IDENTITY)
        self.assertEqual(code, 0)
        self.assertIn("raised by the ticket identity: no", out)

    def test_show_ticket_calls_out_two_tickets_for_one_correlation_id(self):
        self.tables["sn_si_incident"] = [self.ticket("SIR0010001", TENANT), self.ticket("SIR0010002", TENANT)]
        code, out, _ = self.run_script("--show-ticket", TENANT)
        self.assertEqual(code, 1)
        self.assertIn("2 tickets carry this correlation id", out)

    def test_show_ticket_takes_only_a_number_or_a_correlation_id(self):
        code, _, err = self.run_script("--show-ticket", "SIR0010001^ORnumberISNOTEMPTY")
        self.assertEqual(code, 2)
        self.assertIn("--show-ticket takes a ticket number", err)
        self.assertEqual(self.server.state["calls"], [])

    def test_the_instance_can_come_from_the_environment(self):
        os.environ["SERVICENOW_INSTANCE_URL"] = self.url
        code, _, err = self.set_up(with_url=False)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.tables["sys_user"]), 1)

    def test_without_an_instance_the_run_stops(self):
        code, _, err = self.set_up(with_url=False)
        self.assertEqual(code, 2)
        self.assertIn("--instance-url is needed", err)

    def test_an_instance_name_alone_means_its_service_now_address(self):
        arguments = servicenow_setup.parse(["--instance-url", "dev12345", "--show-choices"])
        self.assertEqual(arguments.instance_url, "https://dev12345.service-now.com")

    def test_ldo_settings_sign_in_to_ldo_instance(self):
        self.use_ldo_sign_in(self.url)
        with mock.patch.object(servicenow_setup.getpass, "getpass") as asked:
            code, out, err = self.set_up(with_url=False)
        self.assertEqual((code, err), (0, ""))
        asked.assert_not_called()
        self.assertIn("password from ldo's SNOW_INSTANCE_PASSWORD", out)
        self.assertNotIn("made-up-password", out)

    def test_ldo_password_is_never_sent_to_another_instance(self):
        self.use_ldo_sign_in("https://elsewhere.service-now.com")
        with mock.patch.object(servicenow_setup.getpass, "getpass", return_value="typed-password") as asked:
            code, _, err = self.set_up()
        asked.assert_called_once()
        # The stand-in accepts only made-up-password, so the typed one is refused: ldo's was not sent.
        self.assertEqual(code, 1)
        self.assertIn("HTTP 401", err)

    def test_ldo_password_is_not_used_for_another_user(self):
        self.use_ldo_sign_in(self.url)
        with mock.patch.object(servicenow_setup.getpass, "getpass", return_value="typed-password") as asked:
            self.set_up("--username", "someone.else")
        asked.assert_called_once()

    def test_teardown_deactivates_the_users_whose_identity_is_gone_and_keeps_the_rest(self):
        self.three_builds()
        directory = Directory(IDENTITY, OTHER)
        code, out, err = self.tear_down(directory=directory)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual({name: self.user(name)["active"] for name in (IDENTITY, OTHER, GONE, "alex")},
                         {IDENTITY: "true", OTHER: "true", GONE: "false", "alex": "true"})
        self.assertIn(f"deactivated user: {GONE}", out)
        self.assertIn(f"kept     user: {OTHER}, whose identity Microsoft Entra ID still has", out)
        self.assertIn("3 user(s) setup made: 2 kept, 1 whose identity is gone.", out)
        # Only the users setup made are asked about: a person's account is none of its business.
        self.assertEqual(sorted(directory.asked), sorted([IDENTITY, OTHER, GONE]))
        self.assertNotIn("made-up-password", out + err)

    def test_teardown_with_delete_deletes_them(self):
        self.three_builds()
        code, out, _ = self.tear_down("--delete", directory=Directory(IDENTITY, OTHER))
        self.assertEqual(code, 0)
        self.assertIsNone(self.user(GONE))
        self.assertEqual(sorted(row["user_name"] for row in self.tables["sys_user"]), sorted([IDENTITY, OTHER, "alex"]))
        self.assertIn(f"deleted user: {GONE}", out)

    def test_a_teardown_dry_run_says_what_it_would_do_and_changes_nothing(self):
        self.three_builds()
        before = json.dumps(self.tables["sys_user"], sort_keys=True)
        code, out, _ = self.tear_down("--dry-run", "--delete", directory=Directory(IDENTITY))
        self.assertEqual(code, 0)
        self.assertEqual(json.dumps(self.tables["sys_user"], sort_keys=True), before)
        self.assertIn(f"would delete user: {OTHER}", out)
        self.assertIn(f"would delete user: {GONE}", out)
        self.assertFalse([call for call in self.server.state["calls"] if call[0] in ("PATCH", "DELETE", "POST") and "/sys_user/" in call[1]])

    def test_teardown_keeps_this_environments_identity_whatever_entra_id_says(self):
        # A just-made identity can take a moment to show in Microsoft Graph.
        self.three_builds()
        code, out, _ = self.tear_down("--identity-object-id", IDENTITY, directory=Directory())
        self.assertEqual(code, 0)
        self.assertEqual((self.user(IDENTITY)["active"], self.user(OTHER)["active"], self.user(GONE)["active"]), ("true", "false", "false"))
        self.assertIn(f"kept     user: {IDENTITY}, this environment's ticket identity", out)

    def test_teardown_stops_when_entra_id_gives_no_clear_answer(self):
        self.three_builds()
        code, _, err = self.tear_down(directory=Directory(IDENTITY, unanswered=[OTHER]))
        self.assertEqual(code, 1)
        self.assertIn(f"did not say whether the identity {OTHER} exists", err)
        self.assertEqual((self.user(OTHER)["active"], self.user(GONE)["active"]), ("true", "true"))

    def test_setup_makes_a_deactivated_user_active_again(self):
        self.three_builds()
        self.tear_down(directory=Directory(IDENTITY, OTHER))
        self.run_script("--tenant-id", TENANT, "--audience-client-id", AUDIENCE, "--identity-object-id", GONE)
        self.assertEqual(self.user(GONE)["active"], "true")

    def test_teardown_with_no_users_of_setups_says_so(self):
        code, out, _ = self.tear_down(directory=Directory())
        self.assertEqual(code, 0)
        self.assertIn("No user here is one setup made for a ticket identity.", out)

    def test_delete_goes_with_teardown(self):
        code, _, err = self.run_script("--delete")
        self.assertEqual(code, 2)
        self.assertIn("--delete goes with --teardown", err)


class GraphApi(http.server.BaseHTTPRequestHandler):
    """Microsoft Graph's servicePrincipals, as far as the teardown asks: there, gone, or not saying."""

    def log_message(self, format, *args):  # noqa: A002  (the base class names it)
        pass

    def do_GET(self):  # noqa: N802  (the base class names it)
        self.server.seen.append(self.headers.get("Authorization"))
        object_id = urllib.parse.urlsplit(self.path).path.rsplit("/", 1)[1]
        status = {IDENTITY: 200, GONE: 404}.get(object_id, 403)
        payload = json.dumps({"id": object_id} if status == 200 else {"error": {"code": "x"}}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GraphApi)
        self.server.seen = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

        def az(command, **_):
            self.assertEqual(command[:3], ["az", "account", "get-access-token"])
            self.assertIn("https://graph.microsoft.com", command)
            return mock.Mock(returncode=0, stdout="made-up-token\n", stderr="")

        self.directory = servicenow_setup.Directory(run=az, base=f"http://127.0.0.1:{self.server.server_address[1]}")

    def test_an_identity_that_is_there_exists(self):
        self.assertTrue(self.directory.exists(IDENTITY))
        self.assertEqual(self.server.seen, ["Bearer made-up-token"])

    def test_an_identity_that_is_gone_does_not(self):
        self.assertFalse(self.directory.exists(GONE))

    def test_any_other_answer_stops_the_run(self):
        with self.assertRaises(servicenow_setup.Refused):
            self.directory.exists(OTHER)

    def test_no_token_stops_the_run(self):
        directory = servicenow_setup.Directory(run=lambda command, **_: mock.Mock(returncode=1, stdout="", stderr="Please run az login."))
        with self.assertRaises(servicenow_setup.Refused):
            directory.exists(IDENTITY)


if __name__ == "__main__":
    unittest.main()
