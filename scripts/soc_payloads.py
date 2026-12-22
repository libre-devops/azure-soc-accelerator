#!/usr/bin/env python3
"""What a deployment's Logic Apps were really called with, saved for the scenario tests.

`just payload-save <incident number>` reads from run history what called each Logic App for one
test incident (the dispatcher, a responder, sync, the ticket Logic App), replaces everything of the
deployment's own, and writes each as a file in build/payloads. `--alert <correlation id>` does the
same for what an action group sent intake. From there a payload is copied by hand into
tests/definitions/payloads, where the scenarios named "as sent" run it.

Nothing is written as it came. The replacing is done in memory, and if anything of yours is still
in a payload afterwards, nothing at all is written.

Only a test incident is read: one a rehearsal rule raised, or one this repository's own tests
raised. Their accounts, hosts and addresses are made up. A real incident's are not, and no tool can
tell which of its values matter, so a real incident is refused.

What is replaced:

- every GUID, by a numbered stand-in that is the same wherever that GUID appears. The
  subscription's and the tenant's become the zero GUID, as in the offline render. A GUID that is
  already made up is kept: one whose first part is a single character repeated, or the one Azure
  Monitor's own test alert carries;
- a ticket's record id (32 hexadecimal characters), by one stand-in, and a ServiceNow or Atlassian
  host, by example.service-now.com or example.atlassian.net;
- an email address that is not at example.com, example.org or example.net;
- the name of a person who owns the incident, wrote a comment on it or changed it;
- an alert's links to its query results, which hold the query and the workspace.

The names of the deployment's own resources are left as they are: they are the names in
brand.toml, which the scenarios use too.

Before a payload is committed, read the summary this prints (every host, address and name left in
what was written) and then the file itself.
"""

import argparse
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

import soc_live
from soc_live import Failed

ROOT = Path(__file__).resolve().parent.parent

GUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
# A record id in a link, where the characters before it can be hexadecimal too (sys_id%3D).
LINKED_RECORD = re.compile(r"(sys_id(?:%3D|=))[0-9a-fA-F]{32}")
# A record id on its own. A file hash of 64 characters is not one.
RECORD = re.compile(r"(?<![0-9a-fA-F-])[0-9a-fA-F]{32}(?![0-9a-fA-F-])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HOSTS = (
    (re.compile(r"https://[A-Za-z0-9-]+\.service-now\.com"), "https://example.service-now.com"),
    (re.compile(r"https://[A-Za-z0-9-]+\.atlassian\.net"), "https://example.atlassian.net"),
)
URL = re.compile(r"https?://([A-Za-z0-9.-]+)")

ZERO = "00000000-0000-0000-0000-000000000000"
STAND_IN_RECORD = "9f3c0a1b9f3c0a1b9f3c0a1b9f3c0a1b"
# What Azure Monitor's own test alert is called, under a subscription of ones.
TEST_ALERT = "12345678-1234-1234-1234-1234567890ab"
EXAMPLE_DOMAINS = ("@example.com", "@example.org", "@example.net")
PERSON = {"name": "Sam Example", "assignedTo": "Sam Example", "userPrincipalName": "sam@example.com", "email": "sam@example.com"}
# Where a payload names a person. A name anywhere else (an alert dimension's, an entity's) is the
# payload's own, and stays.
PEOPLE = ("owner", "author", "updatedBy", "createdBy")
# A comment a Logic App wrote is signed with the Logic App's name, which is no person's.
PLAYBOOK = "Comment created from playbook"
# What a summary lists, so whoever commits a payload sees every name left in it.
NAMED = ("name", "assignedTo", "userPrincipalName", "email", "friendlyName", "displayName", "accountName", "hostName", "upn", "mailboxPrimaryAddress", "recipient", "sender")
REHEARSAL = "Rehearsal ("


def made_up(guid):
    guid = guid.lower()
    return len(set(guid[:8])) == 1 or guid == TEST_ALERT


def is_test(incident):
    """An incident this repository raised: a rehearsal rule's, or a test's."""
    properties = incident.get("properties") or {}
    title, description = properties.get("title") or "", properties.get("description") or ""
    return title.startswith(REHEARSAL) or soc_live.TEST_MARK in title or description.startswith("Raised by scripts/soc_live.py")


def replaced(payloads, subscription, tenant):
    """The payloads with everything of the deployment's own replaced: {name: body}, in the order
    given. One mapping serves them all, so a GUID has the same stand-in in each."""
    mapping = {subscription.lower(): ZERO, tenant.lower(): ZERO}

    def stand_in(match):
        guid = match.group(0).lower()
        if made_up(guid):
            return match.group(0)
        if guid not in mapping:
            mapping[guid] = f"aaaaaaaa-0000-0000-0000-{len(mapping) - 1:012d}"
        return mapping[guid]

    def text(value):
        value = GUID.sub(stand_in, value)
        value = LINKED_RECORD.sub(lambda match: match.group(1) + STAND_IN_RECORD, value)
        value = RECORD.sub(STAND_IN_RECORD, value)
        for host, example in HOSTS:
            value = host.sub(example, value)
        return EMAIL.sub(lambda match: match.group(0) if match.group(0).lower().endswith(EXAMPLE_DOMAINS) else PERSON["email"], value)

    def walk(value, key=None, parent=None):
        if isinstance(value, dict):
            return {text(name): walk(inner, name, key) for name, inner in value.items()}
        if isinstance(value, list):
            return [walk(inner, key, parent) for inner in value]
        if not isinstance(value, str):
            return value
        if key and key.startswith("linkTo"):
            return f"https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/{key}"
        if parent in PEOPLE and key in PERSON and value and not value.startswith(PLAYBOOK):
            return PERSON[key]
        return text(value)

    return {name: walk(body) for name, body in payloads.items()}


def still_yours(bodies, yours):
    """What of the deployment's own is still in the payloads: (file, what kind of value). The values
    themselves are never given back, since the place this is printed may be a shared one."""
    found = []
    for name, body in bodies.items():
        written = json.dumps(body).lower()
        for what, value in yours:
            if value and value.lower() in written:
                found.append((name, what))
        for guid in GUID.findall(written):
            if not made_up(guid) and not guid.startswith("aaaaaaaa-0000-0000-0000-"):
                found.append((name, "a GUID that was not replaced"))
    return sorted(set(found))


def left(bodies):
    """Every host, address and name left in the payloads, for a person to read before a commit."""
    hosts, addresses, names = set(), set(), set()

    def walk(value, key=None):
        if isinstance(value, dict):
            for name, inner in value.items():
                walk(inner, name)
        elif isinstance(value, list):
            for inner in value:
                walk(inner, key)
        elif isinstance(value, str):
            hosts.update(URL.findall(value))
            addresses.update(EMAIL.findall(value))
            # A stand-in for a GUID names nothing.
            if key in NAMED and value and not GUID.fullmatch(value):
                names.add(value)

    for body in bodies.values():
        walk(body)
    return sorted(hosts), sorted(addresses), sorted(names)


def yours(azure):
    """What must not be in a saved payload, each with what kind of value it is."""
    values = [("the subscription id", azure.subscription()), ("the tenant id", azure.tenant_id())]
    try:
        person = azure.signed_in_user()
    except Failed:
        # Signed in as an application: there is no person to look for.
        person = {}
    address = person.get("userPrincipalName") or ""
    values += [("your object id", person.get("objectId") or ""), ("your sign-in name", address), ("your name", person.get("assignedTo") or "")]
    if "@" in address:
        values.append(("your sign-in domain", address.split("@", 1)[1]))
    for variable in ("SERVICENOW_INSTANCE_URL", "JIRA_SITE_URL"):
        host = urllib.parse.urlsplit(os.environ.get(variable, "")).netloc
        if host:
            values.append((f"the host in {variable}", host))
    return values


def called_with(sentinel, tracking, label, what):
    """What called each run that carried a correlation id: {file name: body}, oldest run first."""
    payloads, count = {}, {}
    runs = sentinel.runs(tracking)
    if not runs:
        raise Failed(f"No run carried {what}, so nothing was written. Run history keeps a run for 90 days.")
    for run in runs:
        count[run["workflow"]] = count.get(run["workflow"], 0) + 1
        payloads[f"{label}-{run['workflow']}-{count[run['workflow']]}"] = sentinel.trigger_body(run["workflow"], run["id"])
    return payloads


def save(sentinel, numbers, alerts, folder, out):
    payloads = {}
    for number in numbers:
        incident = sentinel.incident(number)
        if not is_test(incident):
            raise Failed(
                f"Incident {number} is not a test incident, so nothing was read. Only an incident a rehearsal rule raised "
                "(just rehearse) or this repository's tests raised (just e2e, just suite, just incident-raise) is saved: "
                "its accounts, hosts and addresses are made up, and a real incident's are not."
            )
        payloads.update(called_with(sentinel, incident["name"], f"incident-{number}", f"incident {number}'s correlation id"))
    for place, alert in enumerate(alerts, start=1):
        soc_live.check_tracking(alert)
        payloads.update(called_with(sentinel, alert, f"alert-{place}", f"the correlation id {alert}"))

    bodies = replaced(payloads, sentinel.azure.subscription(), sentinel.azure.tenant_id())
    found = still_yours(bodies, yours(sentinel.azure))
    if found:
        listed = "\n".join(f"  {name}: {what}" for name, what in found)
        raise Failed(f"Nothing was written: after the replacing, something of yours is still in what was read.\n{listed}")

    folder.mkdir(parents=True, exist_ok=True)
    for name, body in bodies.items():
        (folder / f"{name}.json").write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote {folder / f'{name}.json'}", file=out)
    hosts, addresses, names = left(bodies)
    print("\nLeft in what was written. Read these, and the files, before any of it is committed:", file=out)
    print(f"  hosts: {', '.join(hosts) or 'none'}", file=out)
    print(f"  email addresses: {', '.join(addresses) or 'none'}", file=out)
    print("  names:", file=out)
    for name in names:
        print(f"    {name}", file=out)
    return 0


def main(argv=None, sentinel=None, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    parser = argparse.ArgumentParser(
        prog="just payload-save",
        description="Save what a deployment's Logic Apps were called with for a test incident, with everything of the deployment's own replaced.",
    )
    parser.add_argument("--environment", default="dev", help="the environment the SOAR is deployed to (default: dev)")
    parser.add_argument("--alert", action="append", default=[], metavar="CORRELATION_ID", help="also what intake was sent for an alert, by the correlation id on its ticket; repeat for more")
    parser.add_argument("--to", default=str(ROOT / "build" / "payloads"), metavar="FOLDER", help="where the files are written (default: build/payloads, which git ignores)")
    parser.add_argument("numbers", nargs="*", type=int, metavar="NUMBER", help="the number of a test incident")
    args = parser.parse_args(argv)
    if not args.numbers and not args.alert:
        parser.error("give a test incident's number, or --alert with an alert's correlation id")
    try:
        if sentinel is None:
            sentinel = soc_live.Sentinel(soc_live.Azure(), soc_live.Estate(args.environment, soc_live.read_brand()))
        return save(sentinel, args.numbers, args.alert, Path(args.to), out)
    except Failed as failed:
        print(failed, file=err)
        return 1


if __name__ == "__main__":
    sys.exit(main())
