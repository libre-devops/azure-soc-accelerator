#!/usr/bin/env python3
"""Prove the queries that read an incident's state on made-up incidents, in a real workspace's own
query engine.

Four queries say what is done about an incident, or what people are shown of it, from what the
workspace says: the sweep's (which incidents to drive through the dispatcher again, or hand to sync
as deleted), watch's (which to look at again after their ticket opened), the alert's for an
incident with no ticket, and the dashboard's for a close a ticket system is holding. A query cannot
be run offline. Each is run as it stands in the repository, with the tables it reads replaced by
made-up rows: a let statement of the same name comes before the query reads the table, so nothing
is read from the workspace and nothing is written to it. Each case is one incident and the rows
that belong to it, with what the query should say of it, or nothing.

The sweep takes up only so many incidents a run (its Batch), the longest-waiting first, so its
cases are put to it in groups no bigger than that: more due at once would lose some to the batch
and not to a fault. The batch has cases of its own, which are put all at once to show it.

Usage: query_cases.py --environment dev          run every case and say which are wrong
       query_cases.py --only watch               one query's cases: sweep, sweep-batch, watch, no-ticket or held
       query_cases.py --print --only sweep       print the query that would be run, and stop

Exits 0 when every case came out as expected, 1 when one did not or a query could not be run.
"""

import argparse
import collections
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
DAY = 1440

STATUS = "The incident's status is Closed and its ticket was last told New"
NO_TICKET = "The incident has no ticket"
FAILED = "A run for the incident failed after its ticket was last told"
RAISED_CLOSED = "The incident was closed when its ticket was raised, and the ticket has not been told to close"
DELETED = "The incident was deleted in Microsoft Sentinel, and its ticket has not been told"


def tries(*minutes_ago, status="Closed"):
    """The sweep's own rows for one incident: one for each time it took the incident up."""
    return [("redriven", status, "Low", minutes) for minutes in minutes_ago]


# The sweep: which incidents it drives through the dispatcher again, and why.
# name: (the incident's status, its severity, minutes since it last changed,
#        its rows as (stage, status, severity, minutes ago), the reason expected or None)
# The query's own defaults apply: 7 days back, 20 minutes' grace, waits doubling up to 4 hours.
SWEEP_CASES = {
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
    # A close the ticket system would not make: the two still differ, so the close is asked for again.
    "close-held": ("Closed", "Low", 30, [("opened", "New", "Low", 180), ("held", "Closed", "Low", 60)], STATUS),
    "close-held-waits-its-turn": ("Closed", "Low", 30, [("opened", "New", "Low", 180), *tries(15), ("held", "Closed", "Low", 14)], None),
    "close-held-is-asked-again": ("Closed", "Low", 30, [("opened", "New", "Low", 180), *tries(70), ("held", "Closed", "Low", 69), *tries(45), ("held", "Closed", "Low", 44)], f"{STATUS} (try 3)"),
    "close-held-then-made": ("Closed", "Low", 30, [("opened", "New", "Low", 180), ("held", "Closed", "Low", 60), ("closed", "Closed", "Low", 40)], None),
    "close-held-then-the-incident-opened-again": ("Active", "Low", 30, [("opened", "New", "Low", 180), ("held", "Closed", "Low", 60), ("noted", "Active", "Low", 25)], None),
    # An incident someone deleted: Sentinel runs nothing on it, so it is never driven, and it is
    # listed only for its ticket to be told, while that ticket is open and has not been.
    "deleted-and-never-seen": ("Deleted", "Low", 30, [], None),
    "deleted-with-its-ticket-open": ("Deleted", "Low", 30, [("opened", "New", "Low", 180)], DELETED),
    "deleted-within-the-grace": ("Deleted", "Low", 5, [("opened", "New", "Low", 180)], None),
    "deleted-after-a-close-that-failed": ("Deleted", "Low", 60, [("opened", "New", "Low", 180), ("failed", "Closed", "Low", 90)], DELETED),
    "deleted-with-its-ticket-closed": ("Deleted", "Low", 30, [("opened", "New", "Low", 180), ("closed", "Closed", "Low", 90)], None),
    "deleted-with-its-ticket-reopened": ("Deleted", "Low", 30, [("opened", "New", "Low", 180), ("closed", "Closed", "Low", 90), ("noted", "Active", "Low", 60)], DELETED),
    "deleted-with-its-close-held": ("Deleted", "Low", 30, [("opened", "New", "Low", 180), ("held", "Closed", "Low", 90)], DELETED),
    "deleted-and-its-ticket-told": ("Deleted", "Low", 60, [("opened", "New", "Low", 180), ("deleted", "Deleted", "Low", 30)], None),
    "deleted-with-no-ticket-of-its-own": ("Deleted", "Low", 30, [("linked", "New", "Low", 180)], None),
    "deleted-with-a-failed-run-and-no-ticket": ("Deleted", "Low", 30, [("failed", "New", "Low", 180)], None),
    "deleted-one-try-since-waits-its-turn": ("Deleted", "Low", 60, [("opened", "New", "Low", 180), *tries(10, status="Deleted")], None),
    "deleted-one-try-since-is-due": ("Deleted", "Low", 60, [("opened", "New", "Low", 180), *tries(40, status="Deleted")], f"{DELETED} (try 2)"),
    "deleted-tries-before-it-was-deleted-do-not-count": ("Deleted", "Low", 30, [("opened", "New", "Low", 9 * DAY), *tries(8 * DAY, 100)], DELETED),
}

# The sweep's batch: twenty-five incidents with no ticket are due at once, each a minute longer than
# the last, and a run takes up twenty, the longest-waiting first. The five that changed last are
# left for the next run. Same shape as the sweep's cases, and put to the query all at once.
SWEEP_BATCH = 20
BATCH_CASES = {
    f"no-ticket-for-{minutes}-minutes": ("New", "Low", minutes, [], NO_TICKET if minutes >= 35 else None)
    for minutes in range(30, 55)
}

# Watch: which incidents it looks at again, and how long after their ticket opened. Times are minutes
# before the beat the query keeps (its Now), so a case falls in the same window whenever this is run.
# name: (its rows as (stage, status, minutes before the beat),
#        what SecurityIncident says of it as (status, minutes before the beat),
#        the minutes since its ticket opened that the query should give, or None)
# The query's own defaults apply: a look 5, 15, 35 and 75 minutes after a ticket opens, every 5 minutes.
WATCH_CASES = {
    # The window a ticket's opened row falls in: each is one interval long and ends its offset before the beat.
    "opened-seven-minutes-before": ([("opened", "New", 7)], [("New", 8)], 5),
    "opened-twelve-minutes-before-is-between-two-looks": ([("opened", "New", 12)], [("New", 13)], None),
    "opened-seventeen-minutes-before": ([("opened", "New", 17)], [("New", 18)], 15),
    "opened-thirty-seven-minutes-before": ([("opened", "New", 37)], [("New", 38)], 35),
    "opened-seventy-seven-minutes-before": ([("opened", "New", 77)], [("New", 78)], 75),
    "opened-two-hours-before-is-past-the-last-look": ([("opened", "New", 120)], [("New", 121)], None),
    "a-window-takes-its-first-moment": ([("opened", "New", 10)], [("New", 11)], 5),
    "a-window-leaves-its-last-moment-to-the-next-run": ([("opened", "New", 5)], [("New", 6)], None),
    "opened-twice-is-listed-once": ([("opened", "New", 17), ("opened", "New", 7)], [("New", 18)], 5),
    "no-ticket-opened": ([("received", "New", 7), ("dispatched", "New", 7)], [("New", 8)], None),
    # A closed incident's ticket has nothing more to be told.
    "closed-since": ([("opened", "New", 17), ("closed", "Closed", 3)], [("New", 18), ("Closed", 4)], None),
    "closed-and-the-close-failed": ([("opened", "New", 17), ("failed", "Closed", 3)], [("New", 18), ("Closed", 4)], None),
    "noted-since": ([("opened", "New", 17), ("noted", "Active", 3)], [("New", 18), ("Active", 4)], 15),
    # An incident someone deleted: Sentinel runs nothing on it.
    "deleted-since": ([("opened", "New", 17)], [("New", 18), ("Deleted", 4)], None),
    "changed-since-and-not-deleted": ([("opened", "New", 17)], [("New", 18), ("Active", 4)], 15),
    "nothing-in-securityincident": ([("opened", "New", 17)], [], 15),
}

# The alert for an incident with no ticket: which incidents it lists.
# name: (what SecurityIncident says of it as (status, minutes ago), oldest first, the first being when
#        it was created, its rows as (stage, ticket id), whether the alert should list it)
# The query's own defaults apply: 20 minutes' grace, 2 days back.
NO_TICKET_CASES = {
    "nothing-recorded": ([("New", 30)], [], True),
    "within-the-grace": ([("New", 10)], [], False),
    "created-longer-ago-than-it-looks-back": ([("New", 3 * DAY)], [], False),
    "worked-on-and-nothing-recorded": ([("New", 60), ("Active", 30)], [], True),
    "closed": ([("New", 60), ("Closed", 30)], [], False),
    "deleted": ([("New", 60), ("Deleted", 30)], [], False),
    "ticket-opened": ([("New", 30)], [("received", ""), ("dispatched", ""), ("opened", "abc")], False),
    "linked-to-another-incidents-ticket": ([("New", 30)], [("linked", "")], False),
    "its-opened-row-lost-and-noted-since": ([("New", 30)], [("noted", "abc")], False),
    "received-and-nothing-more": ([("New", 30)], [("received", ""), ("dispatched", "")], True),
    "a-failed-run-is-not-a-ticket": ([("New", 30)], [("received", ""), ("failed", "")], True),
    "another-run-held-it": ([("New", 30)], [("duplicate", "")], True),
    "skipped-while-closed-then-opened-again": ([("New", 90), ("Closed", 60), ("Active", 30)], [("skipped", "")], True),
}

# The dashboard's tile of closes a ticket system is holding: which incidents it lists, and how often
# it says the close has been asked for since the ticket last stood otherwise.
# name: (its rows as (stage, minutes ago), how often the tile should say the close was held, or None)
HELD_CASES = {
    "held-once": ([("opened", 180), ("held", 60)], 1),
    "held-and-asked-again": ([("opened", 180), ("held", 90), ("held", 60), ("held", 20)], 3),
    "held-then-the-close-went-through": ([("opened", 180), ("held", 60), ("closed", 30)], None),
    "held-then-the-incident-opened-again": ([("opened", 180), ("held", 60), ("noted", 30)], None),
    "held-again-after-the-incident-opened-again": ([("opened", 300), ("held", 240), ("held", 200), ("noted", 120), ("held", 30)], 1),
    "held-then-the-incident-was-deleted": ([("opened", 180), ("held", 60), ("deleted", 30)], None),
    "closed-and-never-held": ([("opened", 180), ("noted", 90), ("closed", 30)], None),
    # Rows that say nothing of the ticket do not end a held close: the runs that asked again, and
    # the sweep's own.
    "held-with-runs-since-that-say-nothing-of-the-ticket": ([("opened", 180), ("held", 60), ("received", 30), ("dispatched", 30), ("redriven", 25), ("failed", 20)], 1),
    "no-ticket-at-all": ([("received", 30), ("dispatched", 30)], None),
}


def table(name, columns, rows, extend):
    """A let statement that stands in for a table of that name: its made-up rows, then the columns
    worked out from them."""
    def value(item):
        return f'"{item}"' if isinstance(item, str) else str(item)

    lines = ",\n    ".join(", ".join(value(item) for item in row) for row in rows)
    return f"let {name} = datatable ({columns}) [\n    {lines}\n] | extend {extend};"


def sweep_tables(cases):
    incidents = [(name, number, case[0], case[1], case[2]) for number, (name, case) in enumerate(cases.items(), start=1)]
    rows = [(name, stage, status, severity, ago) for name, case in cases.items() for stage, status, severity, ago in case[3]]
    return [
        table("SecurityIncident", "IncidentName: string, IncidentNumber: int, Status: string, Severity: string, Ago: int", incidents,
              'TimeGenerated = now() - 1m * Ago, LastModifiedTime = now() - 1m * Ago, ProviderIncidentId = "", Title = IncidentName'),
        # The rows that say something of a ticket carry its id, as the Logic Apps write them.
        table("SocIncidents_CL", "CorrelationId: string, Stage: string, Status: string, Severity: string, Ago: int", rows,
              'TimeGenerated = now() - 1m * Ago, TicketId = iff(Stage in ("opened", "noted", "closed", "held", "deleted"), "ticket", "")'),
    ]


def watch_tables(cases):
    incidents = [(name, status, ago) for name, case in cases.items() for status, ago in case[1]]
    rows = [(name, stage, status, ago) for name, case in cases.items() for stage, status, ago in case[0]]
    return [
        table("SecurityIncident", "IncidentName: string, Status: string, Ago: int", incidents, "TimeGenerated = Now - 1m * Ago"),
        table("SocIncidents_CL", "CorrelationId: string, Stage: string, Status: string, Ago: int", rows, "TimeGenerated = Now - 1m * Ago"),
    ]


def no_ticket_tables(cases):
    incidents = [(name, number, status, ago, case[0][0][1]) for number, (name, case) in enumerate(cases.items(), start=1) for status, ago in case[0]]
    rows = [(name, stage, ticket) for name, case in cases.items() for stage, ticket in case[1]]
    return [
        table("SecurityIncident", "IncidentName: string, IncidentNumber: int, Status: string, Ago: int, CreatedAgo: int", incidents,
              'TimeGenerated = now() - 1m * Ago, CreatedTime = now() - 1m * CreatedAgo, Title = IncidentName, Severity = "Low"'),
        table("SocIncidents_CL", "CorrelationId: string, Stage: string, TicketId: string", rows, "TimeGenerated = now()"),
    ]


def held_tables(cases):
    rows = [(name, stage, ago) for name, case in cases.items() for stage, ago in case[0]]
    return [
        # The number is an int, as the query's own typed leg has it: a column of another type is a
        # second column to a union, and the query then finds none of that name.
        table("SocIncidents_CL", "CorrelationId: string, Stage: string, Ago: int", rows,
              'TimeGenerated = now() - 1m * Ago, IncidentNumber = int(1), IncidentTitle = CorrelationId, TicketSystem = "servicenow", TicketNumber = "SIR0010001", TicketUrl = "", Detail = "The ticket could not be closed"'),
    ]


# One query and its cases. first is the query's first statement, where its opening comment ends.
# after names the statement the made-up tables follow, for a query whose rows are timed from a value
# it works out itself, and is None when the tables can come first. want gives what a case expects in
# the words the query answers with, and case and got read the same two things from the query's answer.
# whole says the cases are put to the query all at once, however many it takes up in a run.
Suite = collections.namedtuple("Suite", "name path cases first after tables want case got whole", defaults=(False,))

SUITES = {
    "sweep": Suite(
        "sweep", REPO / "modules" / "soar" / "workflows" / "queries" / "sweep.kql", SWEEP_CASES, "let Lookback", None, sweep_tables,
        lambda case: case[4] or "", "tostring(Incident.correlationId)", "tostring(Incident.reason)",
    ),
    "sweep-batch": Suite(
        "sweep-batch", REPO / "modules" / "soar" / "workflows" / "queries" / "sweep.kql", BATCH_CASES, "let Lookback", None, sweep_tables,
        lambda case: case[4] or "", "tostring(Incident.correlationId)", "tostring(Incident.reason)", True,
    ),
    "watch": Suite(
        "watch", REPO / "modules" / "soar" / "workflows" / "queries" / "watch.kql", WATCH_CASES, "let Offsets", "let Now =", watch_tables,
        lambda case: f"listed {case[2]} minutes after its ticket opened" if case[2] else "",
        "tostring(Incident.correlationId)", 'strcat("listed ", tostring(Incident.minutesSinceOpened), " minutes after its ticket opened")',
    ),
    "no-ticket": Suite(
        "no-ticket", REPO / "stacks" / "03-observability" / "queries" / "incidents-without-ticket.kql", NO_TICKET_CASES, "let GracePeriod", None, no_ticket_tables,
        lambda case: "listed" if case[2] else "", "CorrelationId", '"listed"',
    ),
    "held": Suite(
        "held", REPO / "stacks" / "03-observability" / "queries" / "held-closes.kql", HELD_CASES, "let SocIncidents", None, held_tables,
        lambda case: f"held, asked {case[1]}" if case[1] else "", "CorrelationId", 'strcat("held, asked ", tostring(Tries))',
    ),
}


def build(suite, query=None, cases=None):
    """The query to run for one suite: the repository's own from its first statement, over made-up
    tables, with its answer joined to what each case expects."""
    query = suite.path.read_text(encoding="utf-8") if query is None else query
    cases = suite.cases if cases is None else cases
    if suite.first not in query:
        raise ValueError(f"{suite.path.name} is not shaped as this expects: it has no statement starting {suite.first!r}.")
    statements, end, answer = query[query.index(suite.first):].rstrip().rpartition(";\n")
    if not end or ";" in answer:
        raise ValueError(f"{suite.path.name} is not shaped as this expects: let statements, then one statement that gives the answer.")
    statements += end
    cut = 0
    if suite.after:
        if suite.after not in statements:
            raise ValueError(f"{suite.path.name} is not shaped as this expects: it has no statement starting {suite.after!r}.")
        cut = statements.index(end, statements.index(suite.after)) + len(end)
    expected = ",\n    ".join(f'"{name}", "{suite.want(case)}"' for name, case in cases.items())
    return "\n".join(part for part in [
        statements[:cut].rstrip(),
        *suite.tables(cases),
        f"let Expected = datatable (Case: string, Want: string) [\n    {expected}\n];",
        statements[cut:].rstrip(),
        f"let Listed = {answer.strip()}",
        f"| project Case = {suite.case}, Got = {suite.got};",
        'Expected | join kind=leftouter Listed on Case | extend Got = coalesce(Got, "") | project Case, Want, Got | order by Case asc',
    ] if part)


def groups(suite, query=None):
    """A suite's cases in the groups they are put to its query in: all at once, unless the query
    takes up only so many incidents a run, when no group is bigger than that."""
    query = suite.path.read_text(encoding="utf-8") if query is None else query
    batch = re.search(r"^let Batch = (\d+);", query, re.MULTILINE)
    size = len(suite.cases) if suite.whole or not batch else int(batch.group(1))
    names = list(suite.cases)
    return [{name: suite.cases[name] for name in names[start:start + size]} for start in range(0, len(names), size)]


def verdicts(suite, answer, cases=None):
    """(name, wanted, got) for every case that came out wrong, a case the answer leaves out included."""
    cases = suite.cases if cases is None else cases
    got = {row["Case"]: row.get("Got") or "" for row in answer}
    return [(name, suite.want(case), got.get(name, "no answer")) for name, case in cases.items() if got.get(name, "no answer") != suite.want(case)]


def main(argv=None, sentinel=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0].replace("\n", " "))
    parser.add_argument("--environment", default="dev", help="the environment whose workspace runs the queries (default: dev)")
    parser.add_argument("--only", choices=list(SUITES), help="run one query's cases, not all of them")
    parser.add_argument("--print", action="store_true", dest="show", help="print each query that would be run, and stop")
    arguments = parser.parse_args(argv)
    suites = [SUITES[arguments.only]] if arguments.only else list(SUITES.values())
    if arguments.show:
        for suite in suites:
            for cases in groups(suite):
                print(f"// {suite.name}: {suite.path.relative_to(REPO)} over made-up rows\n{build(suite, cases=cases)}\n")
        return 0
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import soc_live

    total = wrong = 0
    try:
        sentinel = sentinel or soc_live.Sentinel(soc_live.Azure(), soc_live.Estate(arguments.environment, soc_live.read_brand()))
        for suite in suites:
            found = [wrong for cases in groups(suite) for wrong in verdicts(suite, sentinel.run_query(build(suite, cases=cases)), cases)]
            for name, wanted, got in found:
                print(f"WRONG {suite.name}, {name}: expected {wanted or 'not to be listed'}; got {got or 'not listed'}")
            print(f"{suite.name}: {len(suite.cases) - len(found)} of {len(suite.cases)} cases as expected ({suite.path.relative_to(REPO)})")
            total += len(suite.cases)
            wrong += len(found)
    except (soc_live.Failed, ValueError) as failed:
        print(f"FAIL: {failed}", file=sys.stderr)
        return 1
    print(f"{total - wrong} of {total} cases as expected, in {sentinel.estate.workspace}'s query engine.")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
