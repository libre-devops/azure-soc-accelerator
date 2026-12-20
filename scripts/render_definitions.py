#!/usr/bin/env python3
"""Render the SOAR's Logic App definitions offline, and optionally check them.

Terraform renders the definitions from stacks/03-soar/workflows with the made-up values in its
render folder: no provider, no backend and no Azure sign-in. Each rendered definition is written to
build/definitions/<workflow name>.json, exactly as it would deploy, and the parameter values it
would be given to build/parameters/<workflow name>.json, for the scenario tests.

With --check, each one is then given to `ldo-go logicapp check`, told which parameters the
deployment supplies and which connections it wires, so a parameter a definition declares and nothing
supplies fails here and not in Azure.

Usage: render_definitions.py [--check] [--ldo-go PATH]
"""

import argparse
import base64
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RENDER = ROOT / "stacks" / "03-soar" / "workflows" / "render"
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


def check(gate, paths, ldo_go):
    """Check each definition. True when all pass."""
    passed = True
    for name, path in paths.items():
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
