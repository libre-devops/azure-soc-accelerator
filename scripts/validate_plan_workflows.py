#!/usr/bin/env python3
"""Ask Azure whether it would accept each Logic App a Terraform plan creates or changes.

Each definition, with the parameter values the plan gives it, goes to `ldo-go logicapp validate`,
which posts it to the Logic Apps validate endpoint of its region: Azure checks it as it would on a
deploy and creates nothing. The offline gate cannot see what only Azure enforces, such as how long
a trigger's description may be or which keywords a validated trigger schema may use, so
Invoke-SocStack.ps1 runs this between the plan and the apply, and a definition Azure refuses stops
the run before anything changes. What is checked is the saved plan the apply then carries out.

Azure answers NotFound for a definition that calls a Logic App, or uses a connection, that does not
exist yet. A definition that refers to something the same plan creates is listed as not checked,
with what it waits for, and the next plan checks it. So is one Terraform knows only once it applies.

Usage: validate_plan_workflows.py PLAN_JSON [--ldo-go PATH]

Exits 0 when Azure accepted every definition it was asked about, 3 when it refused one, and 1 when
it could not be asked: no answer is never taken for a pass.
"""

import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile

WORKFLOWS = "microsoft.logic/workflows"
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SCOPE = re.compile(r"^/subscriptions/(?P<subscription>[^/]+)/resourceGroups/(?P<group>[^/]+)$", re.IGNORECASE)


def masked(text):
    """Text with every GUID hidden: Azure's messages can name the subscription."""
    return GUID.sub("<guid>", text)


def resource_id(after):
    """The id an azapi_resource will have, from its parent, type and name; None if one is unknown."""
    parent, kind, name = after.get("parent_id"), after.get("type"), after.get("name")
    if not all(isinstance(value, str) for value in (parent, kind, name)):
        return None
    return f"{parent}/providers/{kind.split('@')[0]}/{name}"


def unknown_within(marks):
    """Whether Terraform's after_unknown marks anything in a value as known only after the apply."""
    if marks is True:
        return True
    if isinstance(marks, dict):
        return any(unknown_within(value) for value in marks.values())
    if isinstance(marks, list):
        return any(unknown_within(value) for value in marks)
    return False


def body_of(after):
    """An azapi_resource's body as an object: azapi 2 plans it as one, older versions as JSON text."""
    body = after.get("body")
    return json.loads(body) if isinstance(body, str) else (body or {})


def read(plan):
    """The ids of everything the plan creates, and each Logic App it creates or changes."""
    created, workflows = set(), []
    for change in plan.get("resource_changes", []):
        if change.get("type") != "azapi_resource":
            continue
        actions = change["change"]["actions"]
        after = change["change"].get("after") or {}
        identifier = resource_id(after)
        if "create" in actions and identifier:
            created.add(identifier.lower())
        if (after.get("type") or "").split("@")[0].lower() == WORKFLOWS and ("create" in actions or "update" in actions):
            workflows.append({
                "name": after.get("name") or change["address"],
                "id": (identifier or "").lower(),
                "after": after,
                "unknown": unknown_within((change["change"].get("after_unknown") or {}).get("body")),
            })
    return created, workflows


def waits_for(workflow, created):
    """The names of what the plan creates that this definition refers to, itself aside."""
    text = json.dumps(body_of(workflow["after"])).lower()
    return sorted(
        identifier.rsplit("/", 1)[1]
        for identifier in created
        if identifier != workflow["id"] and re.search(re.escape(identifier) + r'(?=["/?]|$)', text)
    )


def ask(workflow, ldo_go, folder):
    """Azure's verdict on one definition, through ldo-go: (verdict, detail)."""
    after = workflow["after"]
    scope = SCOPE.match(after.get("parent_id") or "")
    if not scope or not isinstance(after.get("location"), str):
        return "not checked", "its resource group or region is known only after the apply"
    properties = body_of(after).get("properties") or {}
    document = {
        "name": workflow["name"],
        "properties": {"definition": properties.get("definition"), "parameters": properties.get("parameters") or {}},
    }
    path = pathlib.Path(folder) / f"{workflow['name']}.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    command = [
        ldo_go, "logicapp", "validate", str(path),
        "--resource-group", scope["group"], "--subscription", scope["subscription"],
        "--location", after["location"], "--name", workflow["name"], "--output", "json",
    ]
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return "ERROR", f"{ldo_go} is not installed"
    if done.returncode == 0:
        return "accepted", ""
    if done.returncode == 3:
        try:
            verdict = json.loads(done.stdout)
            verdict = verdict[0] if isinstance(verdict, list) else verdict
            return "REFUSED", masked(f"{verdict.get('code')}: {verdict.get('message')}")
        except (ValueError, IndexError, AttributeError):
            return "REFUSED", masked(done.stdout.strip()[:600])
    return "ERROR", masked((done.stderr or done.stdout).strip()[:600])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("plan", type=pathlib.Path, help="the plan as JSON, from terraform show -json")
    parser.add_argument("--ldo-go", default="ldo-go", help="the ldo-go to run (default: the one on PATH)")
    arguments = parser.parse_args(argv)

    try:
        plan = json.loads(arguments.plan.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"Could not read the plan {arguments.plan}: {error}", file=sys.stderr)
        return 1
    created, workflows = read(plan)
    if not workflows:
        print("The plan creates or changes no Logic App, so Azure has nothing to check.")
        return 0

    results = []
    with tempfile.TemporaryDirectory(prefix="validate-plan-") as folder:
        for workflow in sorted(workflows, key=lambda found: found["name"]):
            if workflow["unknown"]:
                results.append((workflow["name"], "not checked", "Terraform knows its definition only once it applies; the next plan checks it"))
                continue
            waiting = waits_for(workflow, created)
            if waiting:
                results.append((workflow["name"], "not checked", f"it refers to {', '.join(waiting)}, which this plan creates; the next plan checks it"))
                continue
            results.append((workflow["name"], *ask(workflow, arguments.ldo_go, folder)))

    print("Azure's verdict on each Logic App the plan creates or changes:")
    width = max(len(name) for name, _, _ in results)
    for name, verdict, detail in results:
        print(f"  {name:<{width}}  {verdict}{(': ' + detail) if detail else ''}")
    verdicts = {verdict for _, verdict, _ in results}
    if "REFUSED" in verdicts:
        print("Azure would refuse the apply: fix the definition first. Nothing was applied.", file=sys.stderr)
        return 3
    if "ERROR" in verdicts:
        print("Azure could not be asked about every definition, so the apply does not go ahead.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
