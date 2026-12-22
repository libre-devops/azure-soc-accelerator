#!/usr/bin/env python3
"""Tests for the limits scripts/render_definitions.py holds each definition to beyond ldo-go's check.

Each limit was learned from an apply Azure refused. The tests prove the rule reads a definition as
Azure does; that Azure refuses what the rule finds is proven by the refusals themselves, and by
`ldo-go logicapp validate` before each apply.

Run: python3 -m unittest discover -s tests/scripts
"""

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


if __name__ == "__main__":
    unittest.main()
