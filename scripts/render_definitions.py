#!/usr/bin/env python3
"""Render the SOAR's Logic App definitions offline, and optionally check them.

Terraform renders the definitions from modules/soar/workflows with the made-up values in its
render folder: no provider, no backend and no Azure sign-in. Each rendered definition is written to
build/definitions/<workflow name>.json, exactly as it would deploy, and the parameter values it
would be given to build/parameters/<workflow name>.json, for the scenario tests.

With --check, each one is then given to `ldo-go logicapp check`, told which parameters the
deployment supplies and which connections it wires, so a parameter a definition declares and nothing
supplies fails here and not in Azure. Each is also held to limits Azure enforces that ldo-go's
offline check does not know yet (azure_limits below), each learned from an apply Azure refused, and
to one rule of how Azure decides whether a run failed (unended_catches below), learned from a run.

The render folder also renders the same workflows as Logic App Standard hosts them, one app for each
workflow. Those go to build/standard: definitions and parameters as above, and apps/<app name> with
the workflow.json and parameters.json the app is deployed with. With --check they are held to the
same checks and to what the rewrite for Standard must have done (standard_rules below). They are
rendered twice: as each call between apps asks for a signed callback URL (build/standard), and as
each carries a Microsoft Entra ID token (build/standard-entra).

Usage: render_definitions.py [--check] [--ldo-go PATH]
"""

import argparse
import base64
import json
import pathlib
import re
import shutil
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
STANDARD = ROOT / "build" / "standard"
ENTRA = ROOT / "build" / "standard-entra"
# The step that reads the address of another app's trigger (modules/soar/workflows, peer_call_steps).
ADDRESS_STEP = "HTTP_-_Callback_URL_for_"
# What a call between apps posts to when it carries a Microsoft Entra ID token: the callee's own host
# name, then its workflow and trigger (modules/soar/workflows, peer_call_steps_entra_id).
INVOKE_URI = re.compile(r"^https://(?P<app>[^./]+)\.(?P<suffix>[^/]+)/api/(?P<workflow>[^/]+)/triggers/(?P<trigger>[^/]+)/invoke$")
ADDRESS_URI = re.compile(
    r"^https://management\.azure\.com/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Web/sites/(?P<app>[^/]+)"
    r"/hostruntime/runtime/webhooks/workflow/api/management/workflows/(?P<workflow>[^/]+)/triggers/(?P<trigger>[^/]+)/listCallbackUrl$"
)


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
    """Give the three gates: for each workflow, its definition and what the deployment supplies.

    "consumption" holds the Logic Apps as Consumption hosts them, and "standard" the same workflows
    as Logic App Standard hosts them, each with what its app's package holds. "entra" is the
    Standard render again, with each call between apps carrying a Microsoft Entra ID token.
    """
    terraform("init", "-backend=false", "-input=false")
    # Base64 keeps the value whole through the console, which would otherwise print it as quoted
    # HCL with its own escapes.
    printed = terraform("console", stdin="base64encode(jsonencode({ consumption = local.gate, standard = local.gate_standard, entra = local.gate_entra }))\n")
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


def write(gate, out=OUT, values_out=VALUES):
    """Write each definition and its parameter values to the build folder, replacing what was there."""
    for folder in (out, values_out):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.json"):
            old.unlink()
    paths = {}
    for name, workflow in sorted(gate.items()):
        definition = json.loads(workflow["definition"])
        path = out / f"{name}.json"
        path.write_text(json.dumps(definition, indent=2) + "\n", encoding="utf-8")
        values = {key: typed(parameter) for key, parameter in workflow["parameters"].items()}
        (values_out / f"{name}.json").write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
        paths[name] = path
    return paths


def write_standard(gate, folder=STANDARD):
    """Write a Logic App Standard render to its build folder, replacing what was there.

    definitions and parameters are as for Consumption, for the checks. apps/<app name> holds the two
    files the app is deployed with, as Terraform built them.
    """
    shutil.rmtree(folder, ignore_errors=True)
    paths = write(gate, folder / "definitions", folder / "parameters")
    for name, workflow in sorted(gate.items()):
        app = folder / "apps" / name
        app.mkdir(parents=True)
        for file, text in (("workflow.json", workflow["standard"]["workflow_json"]), ("parameters.json", workflow["standard"]["parameters_json"])):
            (app / file).write_text(json.dumps(json.loads(text), indent=2) + "\n", encoding="utf-8")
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


def sibling_sets(actions, in_loop=False):
    """Each set of actions that sit side by side, at every depth, and whether a loop holds it."""
    if not actions:
        return
    yield actions, in_loop
    for action in actions.values():
        inside = in_loop or action.get("type") in ("Until", "Foreach")
        yield from sibling_sets(action.get("actions"), inside)
        yield from sibling_sets((action.get("else") or {}).get("actions"), inside)
        for case in (action.get("cases") or {}).values():
            yield from sibling_sets(case.get("actions"), inside)
        yield from sibling_sets((action.get("default") or {}).get("actions"), inside)


def ends_the_run(actions):
    """Whether every path through a set of actions ends at a Terminate."""
    if not actions:
        return False
    followed = {earlier for action in actions.values() for earlier in action.get("runAfter") or {}}
    return all(action_ends_the_run(action) for name, action in actions.items() if name not in followed)


def action_ends_the_run(action):
    kind = action.get("type")
    if kind == "Terminate":
        return True
    if kind == "If":
        return ends_the_run(action.get("actions")) and ends_the_run((action.get("else") or {}).get("actions"))
    if kind == "Switch":
        branches = [case.get("actions") for case in (action.get("cases") or {}).values()]
        return all(ends_the_run(branch) for branch in [*branches, (action.get("default") or {}).get("actions")])
    if kind == "Scope":
        return ends_the_run(action.get("actions"))
    return False


def unended_catches(definition):
    """A failure caught beside a step that follows only success, and not ended by a Terminate.

    When an action fails, Azure skips whatever follows only its success, and counts a step skipped
    that way as a failure nothing handled: the scope and the run end Failed, whatever a second
    step that catches the failure goes on to do. ldo-go's evaluator ends such a run Succeeded, so
    the scenarios cannot see it. A catch beside a success-only step therefore has to end the run
    itself on every path, with a Terminate that says which way: Failed for a fault, Succeeded for a
    refusal that is an answer. Inside a loop a Terminate is not allowed, and there the failure is
    left to end the run after the loop, so a loop's steps are not held to this.
    """
    found = []
    for siblings, in_loop in sibling_sets(definition.get("actions")):
        if in_loop:
            continue
        for name, action in siblings.items():
            for earlier, statuses in (action.get("runAfter") or {}).items():
                if "Failed" not in statuses or "Succeeded" in statuses:
                    continue
                beside = sorted(
                    other for other, sibling in siblings.items()
                    if other != name and earlier in (sibling.get("runAfter") or {})
                    and not {"Failed", "TimedOut"} & set(sibling["runAfter"][earlier])
                )
                if not beside:
                    continue
                # The catch and every step that follows it, as one set, has to end the run.
                chain, grew = {name}, True
                while grew:
                    more = {other for other, sibling in siblings.items() if set(sibling.get("runAfter") or {}) & chain} - chain
                    chain, grew = chain | more, bool(more)
                if not ends_the_run({step: siblings[step] for step in chain}):
                    found.append(
                        f"action {name}: it catches a failure of {earlier} beside {', '.join(beside)}, which follows only its "
                        f"success. Azure skips that step when {earlier} fails and ends the run Failed whatever {name} "
                        "does, so every path from the catch has to end the run itself with a Terminate"
                    )
    return found


def every_string(value, where=""):
    """Every string in a JSON value, with where it is."""
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from every_string(inner, f"{where}.{key}" if where else key)
    elif isinstance(value, list):
        for position, inner in enumerate(value):
            yield from every_string(inner, f"{where}[{position}]")


def secured(action, what):
    """Whether an action keeps its inputs or its outputs out of run history."""
    return what in (((action.get("runtimeConfiguration") or {}).get("secureData") or {}).get("properties") or [])


def signed_url_rules(workflow, gate, actions, strings):
    """A call by signed callback URL: two steps, and the address goes nowhere it could be read.

    One step reads the address of the callee's trigger from Azure Resource Manager, and the call
    posts to it. That address carries a signature anyone could call the callee with, so the rules
    here are mostly about where it may go: the step that reads it hides its outputs, the call
    hides its inputs, and nothing else in the definition reads it. result() gives the inputs and
    outputs of the steps directly inside a scope, hidden or not, so neither step may sit directly
    inside a scope a result() names (standard_rules checks that for every hidden step).
    """
    found = []
    callees = set()
    for step, action in actions.items():
        if not step.startswith(ADDRESS_STEP):
            continue
        inputs = action.get("inputs") if isinstance(action.get("inputs"), dict) else {}
        call = "Workflow_-_" + step.removeprefix(ADDRESS_STEP)
        uri = ADDRESS_URI.match(inputs.get("uri") or "")
        if action.get("type") != "Http" or inputs.get("method") != "POST" or not uri:
            found.append(f"action {step}: it has to be an HTTP POST to a trigger's listCallbackUrl in Azure Resource Manager")
            continue
        callees.add(uri["app"])
        callee = gate.get(uri["app"])
        trigger = json.loads(callee["definition"]).get("triggers", {}).get(uri["trigger"]) if callee else None
        if uri["app"] != uri["workflow"] or trigger is None or trigger.get("type") != "Request":
            found.append(f"action {step}: it asks for {uri['trigger']} of {uri['workflow']} in {uri['app']}, which is not a rendered app with that Request trigger")
        if inputs.get("authentication") != {"type": "ManagedServiceIdentity", "audience": "https://management.azure.com/"}:
            found.append(f"action {step}: it has to sign in as the app's own identity, for https://management.azure.com/")
        if not secured(action, "outputs"):
            found.append(f"action {step}: its outputs hold a signed address and have to be kept out of run history")
        # The call, and where else the address may be named: how the step ended, its status code,
        # and its message only when it did not succeed.
        reads = f"@{{body('{step}')?['value']}}"
        follows = actions.get(call) or {}
        if (
            follows.get("type") != "Http"
            or not isinstance(follows.get("inputs"), dict)
            or follows["inputs"].get("uri") != reads
            or follows["inputs"].get("method") != "POST"
            or follows.get("runAfter") != {step: ["Succeeded"]}
        ):
            found.append(f"action {step}: {call} has to be the HTTP POST to the address it read, run after it succeeded")
        elif not secured(follows, "inputs"):
            found.append(f"action {call}: its inputs hold a signed address and have to be kept out of run history")
        allowed = {
            reads,
            f"@{{actions('{step}')?['status']}}",
            f"@{{coalesce(actions('{step}')?['outputs']?['statusCode'], actions('{step}')?['code'])}}",
            f"@{{if(equals(actions('{step}')?['status'], 'Succeeded'), '', take(string(coalesce(actions('{step}')?['outputs']?['body'], actions('{step}')?['error'], '')), 300))}}",
        }
        for where, text in strings:
            if f"'{step}'" in text and text not in allowed:
                found.append(f"{where}: it reads what {step} returned, which holds a signed address, in a way that is not known to be safe")
    if sorted(callees) != workflow["standard"]["callees"]:
        found.append(f"it calls {sorted(callees)}, and the module says {workflow['standard']['callees']}: the roles would not match the calls")

    return found


def entra_rules(workflow, gate, actions, strings):
    """A call with a Microsoft Entra ID token: one step, to the callee's own address, signed in.

    Nothing asks Azure Resource Manager for an address, so no step may read one. Each call posts to
    a rendered app's own host name, to the Request trigger of its one workflow, as the caller's own
    identity and for the one audience every call in the render names. The address holds no
    signature, so the call hides nothing from run history.
    """
    found = []
    callees = set()
    audiences = set()
    for step, action in actions.items():
        if step.startswith(ADDRESS_STEP):
            found.append(f"action {step}: a call that carries a Microsoft Entra ID token asks Azure Resource Manager for no address")
        if not step.startswith("Workflow_-_"):
            continue
        inputs = action.get("inputs") if isinstance(action.get("inputs"), dict) else {}
        uri = INVOKE_URI.match(inputs.get("uri") or "")
        if action.get("type") != "Http" or inputs.get("method") != "POST" or not uri:
            found.append(f"action {step}: it has to be an HTTP POST to the trigger of another app, at https://<app>.<domain>/api/<workflow>/triggers/<trigger>/invoke")
            continue
        callees.add(uri["app"])
        callee = gate.get(uri["app"])
        trigger = json.loads(callee["definition"]).get("triggers", {}).get(uri["trigger"]) if callee else None
        if uri["app"] != uri["workflow"] or trigger is None or trigger.get("type") != "Request":
            found.append(f"action {step}: it calls {uri['trigger']} of {uri['workflow']} in {uri['app']}, which is not a rendered app with that Request trigger")
        signs_in = inputs.get("authentication") if isinstance(inputs.get("authentication"), dict) else {}
        if set(signs_in) != {"type", "audience"} or signs_in.get("type") != "ManagedServiceIdentity" or not re.fullmatch(r"api://[0-9a-f-]{36}", signs_in.get("audience") or ""):
            found.append(f"action {step}: it has to sign in as the app's own identity, for the audience api://<application id> and nothing else")
        else:
            audiences.add(signs_in["audience"])
        if not (inputs.get("queries") or {}).get("api-version"):
            found.append(f"action {step}: the address of a trigger needs an api-version")
        if any(key in (inputs.get("uri") or "") for key in ("sig=", "sp=", "sv=")) or any(key in (inputs.get("queries") or {}) for key in ("sig", "sp", "sv")):
            found.append(f"action {step}: its address carries a signature, which a call with a token must not")
    if len(audiences) > 1:
        found.append(f"its calls ask for tokens for {sorted(audiences)}: every call between apps names the one audience")
    # A request to Azure Resource Manager for another app's address ends /listCallbackUrl. The
    # dispatcher's own trigger gives Microsoft Sentinel its address with the function
    # listCallbackUrl(), which is not that and stays.
    if any("/listCallbackUrl" in text for _where, text in strings):
        found.append("it still asks Azure Resource Manager for a callback URL, which a call that carries a Microsoft Entra ID token has no use for")
    if sorted(callees) != workflow["standard"]["callees"]:
        found.append(f"it calls {sorted(callees)}, and the module says {workflow['standard']['callees']}: the callees would not let the calls in")
    return found


def standard_rules(name, workflow, gate, entra=False):
    """What the rewrite for Logic App Standard must have done to a definition: one line for each miss.

    An app cannot call a workflow in another app with a Workflow action, so each such call is an
    HTTPS request, in one of two forms (signed_url_rules and entra_rules hold each to its own). The
    rest holds the app's package to the definition.
    """
    found = []
    definition = json.loads(workflow["definition"])
    actions = dict(every_action(definition.get("actions")))
    strings = list(every_string(definition))

    for step, action in actions.items():
        if action.get("type") == "Workflow":
            found.append(f"action {step}: it is still a Workflow action, which cannot call a workflow in another app")
    if any("$connections" in text for _where, text in strings) or "$connections" in (definition.get("parameters") or {}):
        found.append("it still names a connection through $connections, which a Standard workflow does not have")
    for kind, steps in (("trigger", definition.get("triggers") or {}), ("action", actions)):
        for step, action in steps.items():
            inputs = action.get("inputs")
            connection = (inputs.get("host") or {}).get("connection") if isinstance(inputs, dict) else None
            if connection is None:
                continue
            if set(connection) != {"referenceName"}:
                found.append(f"{kind} {step}: its connection has to be named by referenceName alone")
            elif connection["referenceName"] not in workflow["standard"]["connections"]:
                found.append(f"{kind} {step}: nothing wires the connection {connection['referenceName']} it names")

    found.extend(entra_rules(workflow, gate, actions, strings) if entra else signed_url_rules(workflow, gate, actions, strings))

    named = {scope for _where, text in strings for scope in re.findall(r"result\('([^']+)'\)", text)}
    for scope in sorted(named):
        for step, action in ((actions.get(scope) or {}).get("actions") or {}).items():
            if secured(action, "inputs") or secured(action, "outputs"):
                found.append(f"action {step}: it sits directly inside {scope}, which a result() reads, and result() gives a step's inputs and outputs whether or not they are hidden")

    package = json.loads(workflow["standard"]["workflow_json"])
    if package.get("kind") != "Stateful" or package.get("definition") != {key: value for key, value in definition.items() if key != "parameters"}:
        found.append("its workflow.json is not the definition without its parameters, as a stateful workflow")
    declared = definition.get("parameters") or {}
    values = json.loads(workflow["standard"]["parameters_json"])
    if set(values) != set(declared):
        found.append(f"its parameters.json holds {sorted(values)}, and the definition declares {sorted(declared)}")
    for parameter in sorted(set(values) & set(declared)):
        wanted = typed(workflow["parameters"][parameter]) if parameter in workflow["parameters"] else declared[parameter].get("defaultValue")
        if values[parameter].get("type", "").lower() != declared[parameter].get("type", "").lower() or values[parameter].get("value") != wanted:
            found.append(f"parameter {parameter}: its parameters.json does not give it the declared type and the value the deployment supplies")
    return found


def check(gate, paths, ldo_go, standard=False, entra=False):
    """Check each definition. True when all pass."""
    passed = True
    for name, path in paths.items():
        definition = json.loads(path.read_text(encoding="utf-8"))
        for finding in azure_limits(definition) + unended_catches(definition) + (standard_rules(name, gate[name], gate, entra) if standard else []):
            print(f"{path.relative_to(ROOT)}: {finding}")
            passed = False
        command = [ldo_go, "logicapp", "check", str(path), "--strict", "--schema"]
        for parameter in gate[name]["supplied"]:
            command += ["--supplied", parameter]
        # ldo-go knows a wired connection as an entry in $connections, which a Standard definition
        # does not have. standard_rules holds each connection a Standard definition names to what
        # is wired.
        for connection in [] if standard else gate[name]["connections"]:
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

    gates = render()
    paths = write(gates["consumption"])
    print(f"Rendered {len(paths)} definitions to {OUT.relative_to(ROOT)}")
    standard = write_standard(gates["standard"])
    print(f"Rendered {len(standard)} Logic App Standard apps to {STANDARD.relative_to(ROOT)}")
    entra = write_standard(gates["entra"], ENTRA)
    print(f"Rendered {len(entra)} Logic App Standard apps that call each other with a Microsoft Entra ID token to {ENTRA.relative_to(ROOT)}")
    if arguments.check:
        passed = check(gates["consumption"], paths, arguments.ldo_go)
        passed = check(gates["standard"], standard, arguments.ldo_go, standard=True) and passed
        passed = check(gates["entra"], entra, arguments.ldo_go, standard=True, entra=True) and passed
        if not passed:
            sys.exit(3)


if __name__ == "__main__":
    main()
