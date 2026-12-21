#!/usr/bin/env python3
"""Prove the sweep's query on made-up incidents, in a real workspace's own query engine.

The sweep decides which incidents to drive through the dispatcher again with one KQL query, and a
query cannot be run offline. This runs it as it stands in the repository, with the two tables it
reads replaced by made-up rows: a let statement of the same name comes before the table, so nothing
is read from the workspace and nothing is written to it. Each case is one incident and the rows of
SocIncidents_CL that belong to it, with the reason the query should give for it, or none.

Usage: query_cases.py --environment dev          run the cases and say which are wrong
       query_cases.py --print                    print the query that would be run, and stop

Exits 0 when every case came out as expected, 1 when one did not or the query could not be run.
"""

import argparse
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
SWEEP = REPO / "modules" / "soar" / "workflows" / "queries" / "sweep.kql"
DAY = 1440

STATUS = "The incident's status is Closed and its ticket was last told New"
NO_TICKET = "The incident has no ticket"
FAILED = "A run for the incident failed after its ticket was last told"
RAISED_CLOSED = "The incident was closed when its ticket was raised, and the ticket has not been told to close"


def tries(*minutes_ago, status="Closed"):
    """The sweep's own rows for one incident: one for each time it took the incident up."""
    return [("redriven", status, "Low", minutes) for minutes in minutes_ago]


# name: (the incident's status, its severity, minutes since it last changed,
#        its rows as (stage, status, severity, minutes ago), the reason expected or None)
# The query's own defaults apply: 7 days back, 20 minutes' grace, waits doubling up to 4 hours.
CASES = {
    # Whether an incident is out of step at all.
    "no-ticket": ("New", "Low", 30, [], NO_TICKET),
    "no-ticket-within-the-grace": ("New", "Low", 5, [], None),
    "closed-and-never-seen": ("Closed", "Low", 30, [], None),
    "in-step": ("New", "Low", 30, [("opened", "New", "Low", 60)], None),
    "status-differs": ("Closed", "Low", 30, [("opened", "New", "Low", 180)], STATUS),
    "severity-differs": ("New", "High", 30, [("opened", "New", "Low", 60)], "The incident's severity is High and its ticket was last told Low"),
    "a-duplicate-row-is-not-a-ticket": ("New", "Low", 30, [("duplicate", "New", "Low", 60)], NO_TICKET),
    "a-skipped-row-accounts-for-it": ("Closed", "Low", 30, [("skipped", "Closed", "Low", 60)], None),
    "closed-and-told-so": ("Closed", "Low", 30, [("opened", "New", "Low", 90), ("closed", "Closed", "Low", 60)], None),
    "noted-after-its-close": ("Closed", "High", 30, [("opened", "New", "Low", 90), ("closed", "Closed", "Low", 60), ("noted", "Closed", "High", 40)], None),
    # A ticket older than the sweep looks back still counts.
    "ticket-opened-three-weeks-ago": ("Closed", "Low", 60, [("opened", "New", "Low", 20 * DAY)], STATUS),
    # A claim taken over raises the ticket whatever the incident's status.
    "ticket-raised-when-already-closed": ("Closed", "Low", 30, [("opened", "Closed", "Low", 60)], RAISED_CLOSED),
    "ticket-raised-when-already-closed-waits-its-turn": ("Closed", "Low", 30, [("opened", "Closed", "Low", 60), *tries(10)], None),
    # A run that failed after the ticket was last told.
    "failed-after-told": ("New", "Low", 30, [("opened", "New", "Low", 120), ("failed", "New", "Low", 60)], FAILED),
    "failed-before-told": ("New", "Low", 30, [("failed", "New", "Low", 180), ("opened", "New", "Low", 120)], None),
    "failed-closed-and-never-told": ("Closed", "Low", 30, [("failed", "Closed", "Low", 60)], FAILED),
    # The waits between tries: 20 minutes, then 40, 80, 160, and 4 hours from then on.
    "one-try-fifteen-minutes-ago": ("Closed", "Low", 30, [("opened", "New", "Low", 180), *tries(15)], None),
    "one-try-twenty-five-minutes-ago": ("Closed", "Low", 30, [("opened", "New", "Low", 180), *tries(25)], f"{STATUS} (try 2)"),
    "three-tries-the-last-seventy-minutes-ago": ("Closed", "Low", 30, [("opened", "New", "Low", 400), *tries(300, 250, 70)], None),
    "three-tries-the-last-ninety-minutes-ago": ("Closed", "Low", 30, [("opened", "New", "Low", 400), *tries(300, 250, 90)], f"{STATUS} (try 4)"),
    "eight-tries-the-last-three-hours-ago": ("Closed", "Low", 30, [("opened", "New", "Low", 3000), *tries(2900, 2800, 2700, 2600, 2000, 1500, 900, 180)], None),
    "eight-tries-the-last-five-hours-ago": ("Closed", "Low", 30, [("opened", "New", "Low", 3000), *tries(2900, 2800, 2700, 2600, 2000, 1500, 900, 300)], f"{STATUS} (try 9)"),
    "forty-tries": ("Closed", "Low", 30, [("opened", "New", "Low", 4 * DAY), *tries(*(3 * DAY - 60 * n for n in range(39)), 300)], f"{STATUS} (try 41)"),
    "tries-for-longer-than-it-looks-back": ("Closed", "Low", 30, [("opened", "New", "Low", 9 * DAY), *tries(8 * DAY, DAY)], None),
    "tries-before-the-ticket-was-last-told-do-not-count": ("Closed", "Low", 30, [*tries(180, 120, status="New"), ("opened", "New", "Low", 60)], STATUS),
    "no-ticket-and-failing": ("New", "Low", 30, [("failed", "New", "Low", 100), *tries(50, status="New"), ("failed", "New", "Low", 49)], f"{NO_TICKET} (try 2)"),
    "no-ticket-and-failing-waits-its-turn": ("New", "Low", 30, [("failed", "New", "Low", 100), *tries(12, status="New"), ("failed", "New", "Low", 11)], None),
}

LISTED = "\nIncidents\n| join kind=leftouter Told"


def build(query, cases=None):
    """The query to run: the sweep's own, from its first let statement, over made-up tables, joined
    to what each case expects."""
    cases = CASES if cases is None else cases
    if "let Lookback" not in query or LISTED not in query or "| project Incident = bag_pack(" not in query:
        raise ValueError("The sweep's query is not shaped as this expects: its let statements, then Incidents joined to Told, ending in a bag named Incident.")
    incidents = ",\n    ".join(f'"{name}", {number}, "{case[0]}", "{case[1]}", {case[2]}' for number, (name, case) in enumerate(cases.items(), start=1))
    rows = ",\n    ".join(f'"{name}", "{stage}", "{status}", "{severity}", {ago}' for name, case in cases.items() for stage, status, severity, ago in case[3])
    expected = ",\n    ".join(f'"{name}", "{case[4] or ""}"' for name, case in cases.items())
    body = query[query.index("let Lookback"):].replace(LISTED, "\nlet Listed = Incidents\n| join kind=leftouter Told", 1).rstrip()
    return "\n".join([
        "let SecurityIncident = datatable (IncidentName: string, IncidentNumber: int, Status: string, Severity: string, Ago: int) [",
        f"    {incidents}",
        '] | extend TimeGenerated = now() - 1m * Ago, LastModifiedTime = now() - 1m * Ago, ProviderIncidentId = "";',
        "let SocIncidents_CL = datatable (CorrelationId: string, Stage: string, Status: string, Severity: string, Ago: int) [",
        f"    {rows}",
        "] | extend TimeGenerated = now() - 1m * Ago;",
        "let Expected = datatable (Case: string, Want: string) [",
        f"    {expected}",
        "];",
        body,
        "| project Case = tostring(Incident.correlationId), Got = tostring(Incident.reason);",
        'Expected | join kind=leftouter Listed on Case | extend Got = coalesce(Got, "") | project Case, Want, Got | order by Case asc',
    ])


def verdicts(answer, cases=None):
    """(name, wanted, got) for every case that came out wrong, a case the answer leaves out included."""
    cases = CASES if cases is None else cases
    got = {row["Case"]: row.get("Got") or "" for row in answer}
    return [(name, case[4] or "", got.get(name, "no answer")) for name, case in cases.items() if got.get(name, "no answer") != (case[4] or "")]


def main(argv=None, sentinel=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--environment", default="dev", help="the environment whose workspace runs the query (default: dev)")
    parser.add_argument("--print", action="store_true", dest="show", help="print the query and stop")
    arguments = parser.parse_args(argv)
    query = build(SWEEP.read_text(encoding="utf-8"))
    if arguments.show:
        print(query)
        return 0
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import soc_live

    try:
        sentinel = sentinel or soc_live.Sentinel(soc_live.Azure(), soc_live.Estate(arguments.environment, soc_live.read_brand()))
        wrong = verdicts(sentinel.run_query(query))
    except soc_live.Failed as failed:
        print(f"FAIL: {failed}", file=sys.stderr)
        return 1
    for name, wanted, got in wrong:
        print(f"WRONG {name}: expected {wanted or 'not to be listed'}; got {got or 'not listed'}")
    print(f"{len(CASES) - len(wrong)} of {len(CASES)} cases as expected, in {sentinel.estate.workspace}'s query engine.")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
