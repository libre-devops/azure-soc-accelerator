#!/usr/bin/env python3
"""Tests for the limits scripts/render_definitions.py holds each definition to beyond ldo-go's check.

Each limit was learned from an apply Azure refused. The tests prove the rule reads a definition as
Azure does; that Azure refuses what the rule finds is proven by the refusals themselves, and by
`ldo-go logicapp validate` before each apply.

Run: python3 -m unittest discover -s tests/scripts
"""

import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "scripts"))

import render_definitions  # noqa: E402  (the path is set on the line above)


def request(schema=None, description="Takes the request.", options="EnableSchemaValidation"):
    trigger = {"type": "Request", "kind": "Http", "description": description, "inputs": {"schema": schema or {"type": "object"}}}
    if options:
        trigger["operationOptions"] = options
    return trigger


def definition(trigger, actions=None):
    return {"triggers": {"When_called": trigger}, "actions": actions or {}}


ID_WITH_PATTERN = {
    "type": "object",
    "anyOf": [{"properties": {"correlationId": {"type": "string", "not": {"pattern": "^alert-"}}}}],
}


class AzureLimitTests(unittest.TestCase):
    def test_a_trigger_description_of_1024_characters_is_taken_and_1025_refused(self):
        self.assertEqual(render_definitions.azure_limits(definition(request(description="x" * 1024))), [])
        [finding] = render_definitions.azure_limits(definition(request(description="x" * 1025)))
        self.assertIn("1025 characters, and Azure takes at most 1024 (TriggerDescriptionTooLong)", finding)

    def test_an_action_description_of_1024_characters_is_taken_and_1025_refused(self):
        step = {"type": "Compose", "description": "x" * 1024, "inputs": "x"}
        self.assertEqual(render_definitions.azure_limits(definition(request(), {"Compose_-_Request": step})), [])
        [finding] = render_definitions.azure_limits(definition(request(), {"Compose_-_Request": {**step, "description": "x" * 1025}}))
        self.assertEqual(finding, "action Compose_-_Request: its description is 1025 characters, and Azure takes at most 1024 (ActionDescriptionTooLong)")

    def test_an_action_description_is_measured_at_every_depth(self):
        long = {"type": "Compose", "description": "x" * 1025, "inputs": "x"}
        short = {"type": "Compose", "description": "Says why.", "inputs": "x"}
        places = {
            "a scope": {"Scope_-_Work": {"type": "Scope", "description": "The work.", "actions": {"Compose_-_Deep": long}}},
            "a loop": {"Until_-_Done": {"type": "Until", "description": "Tries.", "actions": {"Compose_-_Deep": long}}},
            "an else": {"Condition_-_Which": {"type": "If", "description": "Chooses.", "actions": {"Compose_-_Kept": short}, "else": {"actions": {"Compose_-_Deep": long}}}},
            "a case": {"Switch_-_Which": {"type": "Switch", "description": "Chooses.", "cases": {"one": {"case": "one", "actions": {"Compose_-_Deep": long}}}, "default": {"actions": {}}}},
            "a default": {"Switch_-_Which": {"type": "Switch", "description": "Chooses.", "cases": {}, "default": {"actions": {"Scope_-_Rest": {"type": "Scope", "description": "The rest.", "actions": {"Compose_-_Deep": long}}}}}},
        }
        for where, actions in places.items():
            with self.subTest(where):
                [finding] = render_definitions.azure_limits(definition(request(), actions))
                self.assertIn("action Compose_-_Deep: its description is 1025 characters", finding)

    def test_a_pattern_anywhere_in_a_validated_request_schema_is_refused(self):
        [finding] = render_definitions.azure_limits(definition(request(ID_WITH_PATTERN)))
        self.assertIn("its schema uses pattern", finding)
        self.assertIn("TriggerInputSchemaNotSupported", finding)

    def test_pattern_properties_are_refused_too(self):
        schema = {"type": "object", "patternProperties": {"^x-": {"type": "string"}}}
        [finding] = render_definitions.azure_limits(definition(request(schema)))
        self.assertIn("its schema uses patternProperties", finding)

    def test_a_property_called_pattern_is_a_name_not_the_keyword(self):
        schema = {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]}
        self.assertEqual(render_definitions.azure_limits(definition(request(schema))), [])

    def test_a_schema_azure_does_not_validate_may_use_a_pattern(self):
        self.assertEqual(render_definitions.azure_limits(definition(request(ID_WITH_PATTERN, options=None))), [])

    def test_an_open_api_connection_anywhere_turns_validation_on(self):
        nested = {"Scope_-_Work": {"type": "Scope", "actions": {"Send_-_Mail": {"type": "OpenApiConnection"}}}}
        [finding] = render_definitions.azure_limits(definition(request(ID_WITH_PATTERN, options=None), nested))
        self.assertIn("its schema uses pattern", finding)

    def test_every_rendered_definition_is_within_the_limits(self):
        definitions = sorted(render_definitions.OUT.glob("*.json"))
        if not definitions:
            self.skipTest("nothing rendered yet: just gate renders the definitions first")
        for path in definitions:
            with self.subTest(path.name):
                rendered = render_definitions.json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(render_definitions.azure_limits(rendered), [])
                self.assertEqual(render_definitions.unended_catches(rendered), [])


def step(kind="Compose", after=None, **more):
    return {"type": kind, "description": "Says why.", "runAfter": after or {}, **more}


def terminate(status, after=None):
    return step("Terminate", after, inputs={"runStatus": status})


def close(catch, catch_after=("Failed",), **beside):
    """A call, a step that follows only its success, and a catch of its failure, side by side."""
    return {
        "HTTP_-_Close": step("Http"),
        "Response_-_Closed": step("Response", {"HTTP_-_Close": ["Succeeded"]}),
        "Condition_-_Refused": {**catch, "runAfter": {"HTTP_-_Close": list(catch_after)}},
        **beside,
    }


class UnendedCatchTests(unittest.TestCase):
    """A run Azure ended Failed though its failure was caught: the catch sat beside a step that follows only success."""

    def found(self, actions):
        return render_definitions.unended_catches(definition(request(), actions))

    def test_a_catch_that_answers_and_stops_there_is_found(self):
        refused = step("If", actions={"Response_-_Refused": step("Response")},
                       **{"else": {"actions": {"Response_-_Failed": step("Response"), "Terminate_-_Failed": terminate("Failed", {"Response_-_Failed": ["Succeeded"]})}}})
        [finding] = self.found(close(refused))
        self.assertIn("action Condition_-_Refused: it catches a failure of HTTP_-_Close beside Response_-_Closed", finding)
        self.assertIn("has to end the run itself with a Terminate", finding)

    def test_a_catch_that_ends_the_run_on_every_path_is_not(self):
        refused = step("If",
                       actions={"Response_-_Refused": step("Response"), "Terminate_-_Refused": terminate("Succeeded", {"Response_-_Refused": ["Succeeded", "Failed"]})},
                       **{"else": {"actions": {"Response_-_Failed": step("Response"), "Terminate_-_Failed": terminate("Failed", {"Response_-_Failed": ["Succeeded"]})}}})
        self.assertEqual(self.found(close(refused)), [])

    def test_the_steps_that_follow_the_catch_count_as_its_paths(self):
        chain = {"Compose_-_Refusal": step(after={"Condition_-_Refused": ["Succeeded"]})}
        self.assertEqual(len(self.found(close(step(), **chain))), 1)
        ended = {**chain, "Terminate_-_Refused": terminate("Succeeded", {"Compose_-_Refusal": ["Succeeded"]})}
        self.assertEqual(self.found(close(step(), **ended)), [])

    def test_a_switch_ends_the_run_only_when_every_case_and_its_default_do(self):
        ends = {"Terminate_-_Ended": terminate("Failed")}
        switch = step("Switch", cases={"one": {"case": "one", "actions": ends}}, default={"actions": ends})
        self.assertEqual(self.found(close(switch)), [])
        open_default = step("Switch", cases={"one": {"case": "one", "actions": ends}}, default={"actions": {}})
        self.assertEqual(len(self.found(close(open_default))), 1)

    def test_one_step_that_follows_success_and_failure_alike_is_not_a_catch(self):
        actions = {"HTTP_-_Close": step("Http"), "Condition_-_Outcome": step("If", {"HTTP_-_Close": ["Succeeded", "Failed", "TimedOut"]}, actions={})}
        self.assertEqual(self.found(actions), [])

    def test_a_catch_with_nothing_beside_it_is_the_failure_exit_and_not_found(self):
        actions = {"Scope_-_Work": step("Scope", actions={}), "Scope_-_Failed": step("Scope", {"Scope_-_Work": ["Failed", "TimedOut"]}, actions={})}
        self.assertEqual(self.found(actions), [])

    def test_it_is_found_at_any_depth_but_not_inside_a_loop(self):
        refused = step("If", actions={"Response_-_Refused": step("Response")})
        nested = {"Scope_-_Work": step("Scope", actions={"Switch_-_Operation": step("Switch", cases={"close": {"case": "close", "actions": close(refused)}}, default={"actions": {}})})}
        self.assertEqual(len(self.found(nested)), 1)
        looped = {"Until_-_Settled": step("Until", actions=close(refused))}
        self.assertEqual(self.found(looped), [], "a Terminate cannot be used inside a loop")


SITES = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-example/providers/Microsoft.Web/sites"
ADDRESS = "HTTP_-_Callback_URL_for_Open_ticket"
CALL = "Workflow_-_Open_ticket"
MESSAGE = (
    f"@{{if(equals(actions('{ADDRESS}')?['status'], 'Succeeded'), '', "
    f"take(string(coalesce(actions('{ADDRESS}')?['outputs']?['body'], actions('{ADDRESS}')?['error'], '')), 300))}}"
)


def standard_gate():
    """A caller and the app it calls, as the Logic App Standard render gives them, with nothing wrong."""
    address = step(
        "Http",
        inputs={
            "method": "POST",
            "uri": f"https://management.azure.com{SITES}/callee/hostruntime/runtime/webhooks/workflow/api/management/workflows/callee/triggers/When_called/listCallbackUrl",
            "queries": {"api-version": "2024-04-01"},
            "authentication": {"type": "ManagedServiceIdentity", "audience": "https://management.azure.com/"},
        },
        runtimeConfiguration={"secureData": {"properties": ["outputs"]}},
    )
    call = step(
        "Http",
        after={ADDRESS: ["Succeeded"]},
        inputs={"method": "POST", "uri": f"@{{body('{ADDRESS}')?['value']}}", "body": {"operation": "open"}},
        runtimeConfiguration={"secureData": {"properties": ["inputs"]}},
    )
    calls = step("Compose", inputs=[{"name": ADDRESS, "status": f"@{{actions('{ADDRESS}')?['status']}}", "message": MESSAGE}])
    caller = {
        "parameters": {"limit": {"type": "Int"}, "note": {"type": "String", "defaultValue": "none"}},
        "triggers": {"Microsoft_Sentinel_incident": {"type": "ApiConnectionWebhook", "inputs": {"host": {"connection": {"referenceName": "azuresentinel"}}}}},
        "actions": {
            "Scope_-_Work": step("Scope", actions={"Condition_-_Open": step("If", actions={ADDRESS: address, CALL: call})}),
            "Condition_-_Run_failed": step(
                "If",
                after={"Scope_-_Work": ["Failed"]},
                actions={"Compose_-_Calls": calls, "Filter_-_Failed_steps": step("Query", inputs={"from": "@result('Scope_-_Work')", "where": "@equals(item()?['status'], 'Failed')"})},
            ),
        },
    }
    callee = {"parameters": {}, "triggers": {"When_called": request()}, "actions": {}}

    def app(rendered, parameters, callees, connections):
        declared = rendered["parameters"]
        values = {name: {"type": declared[name]["type"], "value": render_definitions.typed(parameters[name]) if name in parameters else declared[name]["defaultValue"]} for name in declared}
        return {
            "definition": json.dumps(rendered),
            "parameters": parameters,
            "standard": {
                "callees": callees,
                "connections": connections,
                "parameters_json": json.dumps(values),
                "workflow_json": json.dumps({"definition": {key: value for key, value in rendered.items() if key != "parameters"}, "kind": "Stateful"}),
            },
        }

    return {"caller": app(caller, {"limit": {"type": "Int", "value": "5"}}, ["callee"], ["azuresentinel"]), "callee": app(callee, {}, [], [])}


class StandardRuleTests(unittest.TestCase):
    """What the rewrite for Logic App Standard must have done, each rule with the miss it finds."""

    def found(self, change=None, package=None):
        """The findings for the caller, after a change to its definition or to its package."""
        gate = standard_gate()
        if change:
            rendered = json.loads(gate["caller"]["definition"])
            change(rendered, rendered["actions"]["Scope_-_Work"]["actions"]["Condition_-_Open"]["actions"])
            gate["caller"]["definition"] = json.dumps(rendered)
            # The package is kept in step, so that only the rule under test can speak.
            gate["caller"]["standard"]["workflow_json"] = json.dumps({"definition": {key: value for key, value in rendered.items() if key != "parameters"}, "kind": "Stateful"})
        if package:
            package(gate["caller"]["standard"])
        return render_definitions.standard_rules("caller", gate["caller"], gate)

    def assert_one(self, findings, text):
        self.assertEqual(len(findings), 1, findings)
        self.assertIn(text, findings[0])

    def test_a_rewritten_call_with_nothing_wrong_has_no_findings(self):
        self.assertEqual(self.found(), [])
        gate = standard_gate()
        self.assertEqual(render_definitions.standard_rules("callee", gate["callee"], gate), [])

    def test_a_workflow_action_left_behind_is_found(self):
        findings = self.found(lambda rendered, steps: steps[CALL].update(type="Workflow"))
        self.assertTrue(any("still a Workflow action" in finding for finding in findings), findings)

    def test_the_address_step_has_to_hide_its_outputs_and_the_call_its_inputs(self):
        self.assert_one(self.found(lambda rendered, steps: steps[ADDRESS].pop("runtimeConfiguration")), f"action {ADDRESS}: its outputs hold a signed address")
        self.assert_one(self.found(lambda rendered, steps: steps[CALL].pop("runtimeConfiguration")), f"action {CALL}: its inputs hold a signed address")
        self.assert_one(self.found(lambda rendered, steps: steps[CALL]["runtimeConfiguration"]["secureData"].update(properties=["outputs"])), f"action {CALL}: its inputs hold a signed address")

    def test_the_address_step_asks_azure_resource_manager_as_the_app_itself(self):
        def elsewhere(rendered, steps):
            steps[ADDRESS]["inputs"]["uri"] = steps[ADDRESS]["inputs"]["uri"].replace("management.azure.com", "example.com")

        self.assertTrue(any("listCallbackUrl in Azure Resource Manager" in finding for finding in self.found(elsewhere)))
        self.assert_one(self.found(lambda rendered, steps: steps[ADDRESS]["inputs"]["authentication"].update(audience="https://vault.azure.net")), "sign in as the app's own identity")
        self.assertTrue(any("listCallbackUrl in Azure Resource Manager" in finding for finding in self.found(lambda rendered, steps: steps[ADDRESS]["inputs"].update(method="GET"))))

    def test_the_app_and_trigger_asked_for_have_to_be_rendered(self):
        def unknown(rendered, steps):
            steps[ADDRESS]["inputs"]["uri"] = steps[ADDRESS]["inputs"]["uri"].replace("/callee/", "/nowhere/")

        def other_trigger(rendered, steps):
            steps[ADDRESS]["inputs"]["uri"] = steps[ADDRESS]["inputs"]["uri"].replace("When_called", "Other")

        self.assertTrue(any("not a rendered app with that Request trigger" in finding for finding in self.found(unknown)))
        self.assert_one(self.found(other_trigger), "not a rendered app with that Request trigger")

    def test_the_call_posts_to_the_address_read_and_only_after_it_was(self):
        for change in (
            lambda rendered, steps: steps[CALL].update(runAfter={}),
            lambda rendered, steps: steps[CALL]["inputs"].update(uri="https://example.com"),
            lambda rendered, steps: steps[CALL]["inputs"].update(method="GET"),
            lambda rendered, steps: steps[CALL].update(runAfter={ADDRESS: ["Succeeded", "Failed"]}),
        ):
            self.assert_one(self.found(change), f"{CALL} has to be the HTTP POST to the address it read")

    def test_nothing_else_reads_what_the_address_step_returned(self):
        unguarded = f"@{{take(string(coalesce(actions('{ADDRESS}')?['outputs']?['body'], '')), 300)}}"

        def leak(rendered, steps):
            rendered["actions"]["Compose_-_Leak"] = step("Compose", inputs=f"@body('{ADDRESS}')")

        def copied(rendered, steps):
            rendered["actions"]["Condition_-_Run_failed"]["actions"]["Compose_-_Calls"]["inputs"][0]["message"] = unguarded

        self.assert_one(self.found(leak), "actions.Compose_-_Leak.inputs: it reads what")
        self.assert_one(self.found(copied), "Compose_-_Calls.inputs[0].message: it reads what")

    def test_a_hidden_step_may_not_sit_directly_inside_a_scope_a_result_reads(self):
        def moved(rendered, steps):
            rendered["actions"]["Scope_-_Work"]["actions"]["HTTP_-_Other"] = step("Http", inputs={"method": "GET", "uri": "https://example.com"}, runtimeConfiguration={"secureData": {"properties": ["inputs"]}})

        self.assert_one(self.found(moved), "action HTTP_-_Other: it sits directly inside Scope_-_Work, which a result() reads")

    def test_a_connection_is_named_by_reference_and_has_to_be_wired(self):
        def host(rendered):
            return rendered["triggers"]["Microsoft_Sentinel_incident"]["inputs"]["host"]

        self.assert_one(self.found(lambda rendered, steps: host(rendered).update(connection={"name": "@parameters('$connections')['azuresentinel']['connectionId']"}))[1:], "named by referenceName alone")
        self.assert_one(self.found(lambda rendered, steps: host(rendered).update(connection={"referenceName": "other"})), "nothing wires the connection other")
        self.assertTrue(any("$connections" in finding for finding in self.found(lambda rendered, steps: rendered["parameters"].update({"$connections": {"type": "Object", "defaultValue": {}}}))))

    def test_the_callees_the_module_gives_are_the_apps_the_definition_calls(self):
        self.assert_one(self.found(package=lambda standard: standard.update(callees=[])), "the roles would not match the calls")

    def test_the_package_is_the_definition_and_every_parameter_it_declares(self):
        self.assert_one(self.found(package=lambda standard: standard.update(workflow_json=json.dumps({"definition": {}, "kind": "Stateful"}))), "its workflow.json is not the definition")
        whole = json.loads(standard_gate()["caller"]["standard"]["parameters_json"])
        self.assert_one(self.found(package=lambda standard: standard.update(parameters_json=json.dumps({"limit": whole["limit"]}))), "its parameters.json holds ['limit']")
        for wrong in ({**whole, "limit": {"type": "Int", "value": 6}}, {**whole, "limit": {"type": "String", "value": 5}}, {**whole, "note": {"type": "String", "value": "other"}}):
            text = json.dumps(wrong)
            [finding] = self.found(package=lambda standard, text=text: standard.update(parameters_json=text))
            self.assertIn("does not give it the declared type and the value the deployment supplies", finding)


AUDIENCE = "api://00000000-0000-0000-0000-000000000002"
INVOKE = "https://callee.ase-example.p.azurewebsites.net/api/callee/triggers/When_called/invoke"


def entra_gate():
    """The same caller and callee, as the render gives them when a call carries a Microsoft Entra ID token."""
    gate = standard_gate()
    rendered = json.loads(gate["caller"]["definition"])
    steps = rendered["actions"]["Scope_-_Work"]["actions"]["Condition_-_Open"]["actions"]
    del steps[ADDRESS]
    steps[CALL] = step(
        "Http",
        inputs={
            "method": "POST",
            "uri": INVOKE,
            "queries": {"api-version": "2022-05-01"},
            "authentication": {"type": "ManagedServiceIdentity", "audience": AUDIENCE},
            "body": {"operation": "open"},
        },
    )
    rendered["actions"]["Condition_-_Run_failed"]["actions"]["Compose_-_Calls"]["inputs"] = [{"name": CALL, "status": f"@{{actions('{CALL}')?['status']}}"}]
    gate["caller"]["definition"] = json.dumps(rendered)
    gate["caller"]["standard"]["workflow_json"] = json.dumps({"definition": {key: value for key, value in rendered.items() if key != "parameters"}, "kind": "Stateful"})
    return gate


class EntraRuleTests(unittest.TestCase):
    """What a call that carries a Microsoft Entra ID token must be, each rule with the miss it finds."""

    def found(self, change=None, package=None):
        gate = entra_gate()
        if change:
            rendered = json.loads(gate["caller"]["definition"])
            change(rendered, rendered["actions"]["Scope_-_Work"]["actions"]["Condition_-_Open"]["actions"])
            gate["caller"]["definition"] = json.dumps(rendered)
            gate["caller"]["standard"]["workflow_json"] = json.dumps({"definition": {key: value for key, value in rendered.items() if key != "parameters"}, "kind": "Stateful"})
        if package:
            package(gate["caller"]["standard"])
        return render_definitions.standard_rules("caller", gate["caller"], gate, entra=True)

    def assert_one(self, findings, text):
        self.assertEqual(len(findings), 1, findings)
        self.assertIn(text, findings[0])

    def test_a_call_with_nothing_wrong_has_no_findings(self):
        self.assertEqual(self.found(), [])
        gate = entra_gate()
        self.assertEqual(render_definitions.standard_rules("callee", gate["callee"], gate, entra=True), [])

    def test_the_signed_form_of_a_call_does_not_pass_as_this_one(self):
        gate = standard_gate()
        findings = render_definitions.standard_rules("caller", gate["caller"], gate, entra=True)
        self.assertTrue(any("asks Azure Resource Manager for no address" in finding for finding in findings), findings)
        self.assertTrue(any("still asks Azure Resource Manager for a callback URL" in finding for finding in findings), findings)

    def test_a_trigger_that_gives_out_its_own_address_is_not_a_request_for_another_apps(self):
        def subscribes(rendered, steps):
            rendered["triggers"]["Microsoft_Sentinel_incident"]["inputs"]["body"] = {"callback_url": "@{listCallbackUrl()}"}

        self.assertEqual(self.found(subscribes), [])

    def test_the_call_posts_to_the_trigger_of_a_rendered_app(self):
        # A call that is not one is not counted as a call either, so the callees no longer match.
        for change in (
            lambda rendered, steps: steps[CALL]["inputs"].update(method="GET"),
            lambda rendered, steps: steps[CALL]["inputs"].update(uri="https://example.com/anything"),
        ):
            findings = self.found(change)
            self.assertTrue(any("it has to be an HTTP POST to the trigger of another app" in finding for finding in findings), findings)
        for uri in (INVOKE.replace("https://callee.", "https://nowhere."), INVOKE.replace("/api/callee/", "/api/other/"), INVOKE.replace("When_called", "Other")):
            findings = self.found(lambda rendered, steps, uri=uri: steps[CALL]["inputs"].update(uri=uri))
            self.assertTrue(any("not a rendered app with that Request trigger" in finding for finding in findings), findings)

    def test_the_call_signs_in_as_the_app_itself_for_the_audience_and_nothing_else(self):
        for change in (
            lambda rendered, steps: steps[CALL]["inputs"].pop("authentication"),
            lambda rendered, steps: steps[CALL]["inputs"]["authentication"].update(audience="https://management.azure.com/"),
            lambda rendered, steps: steps[CALL]["inputs"]["authentication"].update(type="Basic"),
            lambda rendered, steps: steps[CALL]["inputs"]["authentication"].update(secret="anything"),
        ):
            self.assert_one(self.found(change), "it has to sign in as the app's own identity")

    def test_the_address_needs_an_api_version_and_carries_no_signature(self):
        self.assert_one(self.found(lambda rendered, steps: steps[CALL]["inputs"].pop("queries")), "the address of a trigger needs an api-version")
        self.assert_one(self.found(lambda rendered, steps: steps[CALL]["inputs"]["queries"].update(sig="anything")), "its address carries a signature")

    def test_every_call_names_the_one_audience(self):
        def second(rendered, steps):
            other = json.loads(json.dumps(steps[CALL]))
            other["inputs"]["authentication"]["audience"] = "api://00000000-0000-0000-0000-000000000003"
            steps["Workflow_-_Close_ticket"] = other

        self.assert_one(self.found(second), "every call between apps names the one audience")

    def test_the_callees_the_module_gives_are_the_apps_the_definition_calls(self):
        self.assert_one(self.found(package=lambda standard: standard.update(callees=[])), "the callees would not let the calls in")


if __name__ == "__main__":
    unittest.main()
