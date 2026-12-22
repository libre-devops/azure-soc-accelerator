#!/usr/bin/env python3
"""Render the SOAR's Logic App definitions offline, and optionally check them.

Terraform renders the definitions from modules/soar/workflows with the made-up values in its
render folder: no provider, no backend and no Azure sign-in. Each rendered definition is written to
build/definitions/<workflow name>.json, exactly as it would deploy, and the parameter values it
would be given to build/parameters/<workflow name>.json, for the scenario tests.

With --check, each one is then given to `ldo-go logicapp check`, told which parameters the
deployment supplies and which connections it wires, so a parameter a definition declares and nothing
supplies fails here and not in Azure. Each is also held to limits Azure enforces that ldo-go's
offline check does not know yet (azure_limits below), each learned from an apply Azure refused.

Usage: render_definitions.py [--check] [--ldo-go PATH]
"""

import argparse
import base64
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRIGGER_DESCRIPTION_LIMIT = 1024
ACTION_DESCRIPTION_LIMIT = 1024
# Where a JSON Schema holds other schemas: under a map of them, a list of them, or one alone.
SCHEMA_MAPS = ("properties", "patternProperties", "definitions", "$defs", "dependentSchemas")
SCHEMA_LISTS = ("anyOf", "allOf", "oneOf", "prefixItems")
SCHEMA_ONE = ("items", "not", "additionalProperties", "additionalItems", "contains", "if", "then", "else", "propertyNames")
RENDER = ROOT / "modules" / "soar" / "workflows" / "render"
OUT = ROOT / "build" / "definitions"
VALUES = ROOT / "build" / "parameters"


def terraform(*arguments, stdin=None):
    """Run Terraform in the render folder and return what it printed."""
    done = subprocess.run(
        ["terraform", f"-chdir={RENDER}", *arguments],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        sys.exit(f"terraform {' '.join(arguments)} failed:\n{done.stdout}{done.stderr}")
    return done.stdout


def render():
    """Give the gate output: for each workflow, its definition and what the deployment supplies."""
    terraform("init", "-backend=false", "-input=false")
    # Base64 keeps the value whole through the console, which would otherwise print it as quoted
    # HCL with its own escapes.
    printed = terraform("console", stdin="base64encode(jsonencode(local.gate))\n")
    return json.loads(base64.b64decode(printed.strip().strip('"')))


def typed(parameter):
    """A parameter's value as the workflow sees it: Terraform passes every value as text."""
    kind, value = parameter["type"], parameter["value"]
    if kind == "Int":
        return int(value)
    if kind == "Bool":
        return value == "true"
    if kind in ("Object", "Array"):
        return json.loads(value)
    return value


def write(gate):
    """Write each definition and its parameter values to the build folder, replacing what was there."""
    for folder in (OUT, VALUES):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.json"):
            old.unlink()
    paths = {}
    for name, workflow in sorted(gate.items()):
        definition = json.loads(workflow["definition"])
        path = OUT / f"{name}.json"
        path.write_text(json.dumps(definition, indent=2) + "\n", encoding="utf-8")
        values = {key: typed(parameter) for key, parameter in workflow["parameters"].items()}
        (VALUES / f"{name}.json").write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
        paths[name] = path
    return paths


def keywords(schema):
    """Every keyword a JSON Schema uses, in it and in the schemas it holds, but not property names."""
    if not isinstance(schema, dict):
        return set()
    found = set(schema)
    for key in SCHEMA_MAPS:
        for inner in (schema.get(key) or {}).values():
            found |= keywords(inner)
    for key in SCHEMA_LISTS:
        for inner in schema.get(key) or []:
            found |= keywords(inner)
    for key in SCHEMA_ONE:
        found |= keywords(schema.get(key))
    return found


def every_action(actions):
    """Every action by name, at every depth: inside a scope or a loop, an else, a switch's cases and its default."""
    for name, action in (actions or {}).items():
        yield name, action
        yield from every_action(action.get("actions"))
        yield from every_action((action.get("else") or {}).get("actions"))
        for case in (action.get("cases") or {}).values():
            yield from every_action(case.get("actions"))
        yield from every_action((action.get("default") or {}).get("actions"))


def action_types(actions):
    """The type of every action, at every depth."""
    return {action.get("type") for _name, action in every_action(actions)}


def azure_limits(definition):
    """What Azure refuses in a definition that ldo-go's offline check passes: one line for each.

    A trigger's description may be at most 1,024 characters (TriggerDescriptionTooLong), and so may
    an action's, at any depth (ActionDescriptionTooLong). A Request trigger's schema may not use
    pattern or patternProperties when Azure validates bodies against it, which it does when the
    trigger sets EnableSchemaValidation or any action is an OpenApiConnection
    (TriggerInputSchemaNotSupported). All three are candidates for ldo-go itself.
    """
    found = []
    for name, action in every_action(definition.get("actions")):
        description = action.get("description") or ""
        if len(description) > ACTION_DESCRIPTION_LIMIT:
            found.append(
                f"action {name}: its description is {len(description)} characters, and Azure takes at most "
                f"{ACTION_DESCRIPTION_LIMIT} (ActionDescriptionTooLong)"
            )
    validates = "OpenApiConnection" in action_types(definition.get("actions"))
    for name, trigger in (definition.get("triggers") or {}).items():
        description = trigger.get("description") or ""
        if len(description) > TRIGGER_DESCRIPTION_LIMIT:
            found.append(
                f"trigger {name}: its description is {len(description)} characters, and Azure takes at most "
                f"{TRIGGER_DESCRIPTION_LIMIT} (TriggerDescriptionTooLong)"
            )
        if trigger.get("type") == "Request" and (validates or "EnableSchemaValidation" in str(trigger.get("operationOptions") or "")):
            refused = sorted(keywords((trigger.get("inputs") or {}).get("schema")) & {"pattern", "patternProperties"})
            if refused:
                found.append(
                    f"trigger {name}: its schema uses {' and '.join(refused)}, which Azure refuses in a schema it "
                    "validates request bodies against (TriggerInputSchemaNotSupported)"
                )
    return found


def check(gate, paths, ldo_go):
    """Check each definition. True when all pass."""
    passed = True
    for name, path in paths.items():
        for finding in azure_limits(json.loads(path.read_text(encoding="utf-8"))):
            print(f"{path.relative_to(ROOT)}: {finding}")
            passed = False
        command = [ldo_go, "logicapp", "check", str(path), "--strict", "--schema"]
        for parameter in gate[name]["supplied"]:
            command += ["--supplied", parameter]
        for connection in gate[name]["connections"]:
            command += ["--connection", connection]
        done = subprocess.run(command, check=False)
        if done.returncode != 0:
            passed = False
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--check", action="store_true", help="check each definition with ldo-go")
    parser.add_argument("--ldo-go", default="ldo-go", help="the ldo-go to run (default: the one on PATH)")
    arguments = parser.parse_args()

    gate = render()
    paths = write(gate)
    print(f"Rendered {len(paths)} definitions to {OUT.relative_to(ROOT)}")
    if arguments.check and not check(gate, paths, arguments.ldo_go):
        sys.exit(3)


if __name__ == "__main__":
    main()
