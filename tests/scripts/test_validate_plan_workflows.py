#!/usr/bin/env python3
"""Tests for scripts/validate_plan_workflows.py, with plans held in memory and a stand-in for ldo-go.

The stand-in answers as ldo-go does: 0 when Azure would accept a definition, 3 and a JSON verdict
when it would refuse one, and 1 when Azure could not be asked. It writes down every call and the
document it was given, so the tests reach no Azure. That Azure refuses what the stand-in is told to
refuse is proven against a deployment, not here.

Run: python3 -m unittest discover -s tests/scripts
"""

import contextlib
import io
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import validate_plan_workflows as check  # noqa: E402  (the path is set on the line above)

SUBSCRIPTION = "00000000-0000-0000-0000-000000000000"
NAMED_IN_MESSAGES = "4c1d7a52-9b3e-4f60-8e21-6d0f5a9c3b17"
GROUP = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-ldo-uks-dev-002"
WORKFLOW = "Microsoft.Logic/workflows@2019-05-01"

# Answers as ldo-go does, by what the definition's trigger description holds.
STAND_IN = f'''#!/usr/bin/env python3
import json, os, sys
document = json.load(open(sys.argv[3]))
with open(os.environ["STAND_IN_LOG"], "a") as log:
    log.write(json.dumps({{"arguments": sys.argv[1:], "document": document}}) + "\\n")
said = json.dumps(document)
if "REFUSE" in said:
    print(json.dumps({{"code": "TriggerDescriptionTooLong", "location": "uksouth", "valid": False, "workflow": document["name"],
        "message": "The description of trigger When_called in /subscriptions/{NAMED_IN_MESSAGES} is too long."}}))
    sys.exit(3)
if "UNREACHABLE" in said:
    print("error: Azure Resource Manager: HTTP 503 ServiceUnavailable", file=sys.stderr)
    sys.exit(1)
print(json.dumps({{"valid": True, "workflow": document["name"]}}))
'''


def workflow_id(name):
    return f"{GROUP}/providers/Microsoft.Logic/workflows/{name}"


def definition(*calls, description="Takes the request."):
    actions = {
        f"Workflow_-_Call_{i}": {"type": "Workflow", "inputs": {"host": {"workflow": {"id": workflow_id(name)}, "triggerName": "When_called"}}}
        for i, name in enumerate(calls)
    }
    return {"triggers": {"When_called": {"type": "Request", "kind": "Http", "description": description}}, "actions": actions}


def change(name, actions=("update",), body=None, unknown=None, kind=WORKFLOW):
    if body is None:
        body = {"properties": {"definition": definition(), "parameters": {"ticket_system": {"value": "servicenow"}}}}
    return {
        "address": f'module.soar.azapi_resource.this["{name}"]',
        "type": "azapi_resource",
        "change": {
            "actions": list(actions),
            "after": {"type": kind, "name": name, "parent_id": GROUP, "location": "uksouth", "body": body},
            "after_unknown": unknown or {},
        },
    }


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        folder = pathlib.Path(self.folder.name)
        self.ldo_go = folder / "ldo-go"
        self.ldo_go.write_text(STAND_IN, encoding="utf-8")
        self.ldo_go.chmod(self.ldo_go.stat().st_mode | stat.S_IXUSR)
        self.log = folder / "asked.jsonl"
        os.environ["STAND_IN_LOG"] = str(self.log)
        self.addCleanup(os.environ.pop, "STAND_IN_LOG", None)

    def run_check(self, *changes, ldo_go=None):
        plan = pathlib.Path(self.folder.name) / "tfplan.plan.json"
        plan.write_text(json.dumps({"resource_changes": list(changes)}), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check.main([str(plan), "--ldo-go", str(ldo_go or self.ldo_go)])
        return code, out.getvalue(), err.getvalue()

    def asked(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_each_logic_app_is_asked_about_in_its_own_scope_with_its_parameter_values(self):
        code, out, err = self.run_check(change("logic-ldo-uks-dev-intake"))
        self.assertEqual(code, 0, err)
        [call] = self.asked()
        self.assertEqual(call["arguments"][:2], ["logicapp", "validate"])
        self.assertEqual(call["arguments"][3:], [
            "--resource-group", "rg-ldo-uks-dev-002", "--subscription", SUBSCRIPTION,
            "--location", "uksouth", "--name", "logic-ldo-uks-dev-intake", "--output", "json",
        ])
        self.assertEqual(call["document"], {
            "name": "logic-ldo-uks-dev-intake",
            "properties": {"definition": definition(), "parameters": {"ticket_system": {"value": "servicenow"}}},
        })
        self.assertIn("logic-ldo-uks-dev-intake  accepted", out)

    def test_a_refusal_stops_the_apply_and_hides_the_subscription(self):
        body = {"properties": {"definition": definition(description="REFUSE")}}
        code, out, err = self.run_check(change("logic-ldo-uks-dev-intake", body=body))
        self.assertEqual(code, 3)
        self.assertIn("REFUSED: TriggerDescriptionTooLong: The description of trigger When_called in /subscriptions/<guid> is too long.", out)
        self.assertNotIn(NAMED_IN_MESSAGES, out + err)
        self.assertIn("Nothing was applied", err)

    def test_a_definition_that_calls_a_logic_app_the_plan_creates_waits_for_the_next_plan(self):
        caller = {"properties": {"definition": definition("logic-ldo-uks-dev-responder-xdr")}}
        code, out, err = self.run_check(
            change("logic-ldo-uks-dev-responder-xdr", actions=("create",)),
            change("logic-ldo-uks-dev-dispatcher", body=caller),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual([call["document"]["name"] for call in self.asked()], ["logic-ldo-uks-dev-responder-xdr"])
        self.assertIn("logic-ldo-uks-dev-dispatcher     not checked: it refers to logic-ldo-uks-dev-responder-xdr, which this plan creates", out)

    def test_a_logic_app_whose_name_only_starts_like_a_new_one_does_not_hold_the_check_back(self):
        caller = {"properties": {"definition": definition("logic-ldo-uks-dev-responder-xdr")}}
        self.run_check(
            change("logic-ldo-uks-dev-responder-x", actions=("create",)),
            change("logic-ldo-uks-dev-dispatcher", body=caller),
        )
        self.assertIn("logic-ldo-uks-dev-dispatcher", [call["document"]["name"] for call in self.asked()])

    def test_a_definition_known_only_after_the_apply_is_not_checked(self):
        code, out, err = self.run_check(change("logic-ldo-uks-dev-sync", unknown={"body": {"properties": {"definition": True}}}))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.asked(), [])
        self.assertIn("not checked: Terraform knows its definition only once it applies", out)

    def test_no_answer_from_azure_is_not_a_pass(self):
        body = {"properties": {"definition": definition(description="UNREACHABLE")}}
        code, _, err = self.run_check(change("logic-ldo-uks-dev-sync", body=body))
        self.assertEqual(code, 1)
        self.assertIn("could not be asked", err)

    def test_an_ldo_go_that_is_not_there_is_not_a_pass(self):
        code, out, _ = self.run_check(change("logic-ldo-uks-dev-sync"), ldo_go="/nowhere/ldo-go")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: /nowhere/ldo-go is not installed", out)

    def test_deletions_and_other_resources_are_left_out(self):
        code, out, err = self.run_check(
            change("logic-ldo-uks-dev-old", actions=("delete",)),
            change("conn-ldo-uks-dev-001", actions=("create",), kind="Microsoft.Web/connections@2016-06-01", body={"properties": {}}),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.asked(), [])
        self.assertIn("creates or changes no Logic App", out)

    def test_a_body_planned_as_text_is_read(self):
        body = json.dumps({"properties": {"definition": definition()}})
        code, _, err = self.run_check(change("logic-ldo-uks-dev-sync", body=body))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.asked()[0]["document"]["properties"]["definition"], definition())


if __name__ == "__main__":
    unittest.main()
