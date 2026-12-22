"""Tests for scripts/query_cases.py: the queries it builds from the repository's own, and how it reads
their answers. The cases themselves only mean something in a real query engine: `just query-cases`."""

import contextlib
import io
import json
import pathlib
import re
import sys
import unittest
import urllib.error
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import query_cases  # noqa: E402
import soc_live  # noqa: E402

SUITES = list(query_cases.SUITES.values())


def right(suite):
    return [{"Case": name, "Want": suite.want(case), "Got": suite.want(case)} for name, case in suite.cases.items()]


def put(kql):
    """The cases a built query puts and what each expects, read from its table of expectations."""
    block = kql[kql.index("let Expected = datatable"):]
    return re.findall(r'^\s*"([^"]+)", "([^"]*)",?$', block[:block.index("];")], re.MULTILINE)


# How long each of the sweep's incidents has waited, which is the order it takes them up in.
WAITED = {name: case[2] for cases in (query_cases.SWEEP_CASES, query_cases.BATCH_CASES) for name, case in cases.items()}


class FakeSentinel:
    """Answers each query as its cases expect, but for the rows a test puts wrong, and but for what a
    real engine did that no expectation covers: a query that takes up only so many incidents a run
    (the sweep's Batch) lists that many of the cases due, the longest-waiting first, and no more."""

    def __init__(self, wrong=None):
        self.wrong = wrong or {}
        self.asked = []
        self.estate = soc_live.Estate("dev", {"short": "ldo", "loc": "uks"})

    def run_query(self, kql, timespan=None):
        self.asked.append(kql)
        rows = [{"Case": name, "Want": want, "Got": want} for name, want in put(kql)]
        batch = re.search(r"^let Batch = (\d+);", kql, re.MULTILINE)
        if batch:
            due = sorted((row for row in rows if row["Got"]), key=lambda row: -WAITED[row["Case"]])
            for row in due[int(batch.group(1)):]:
                row["Got"] = ""
        return [{**row, "Got": self.wrong.get(row["Case"], row["Got"])} for row in rows]


# The tables each query reads. The tiles of held closes and of incidents left without a ticket by
# design read the incident table alone.
READS = {"held": ["SocIncidents_CL"], "skipped": ["SocIncidents_CL"]}

# The tile of incidents left without a ticket by design counts decisions that were made, not
# incidents that are open, and no row is written when such an incident is deleted (it has no ticket
# to be told): a deleted incident is nothing the tile could leave out.
COUNTS_DECISIONS = {"skipped-by-design.kql"}


class Build(unittest.TestCase):
    def test_the_tables_a_query_reads_are_made_up_before_it_reads_them(self):
        for suite in SUITES:
            built = query_cases.build(suite)
            tables = READS.get(suite.name, ["SecurityIncident", "SocIncidents_CL"])
            reads = min(built.index(f"({name}") for name in tables)
            for name in tables:
                self.assertLess(built.index(f"let {name} = datatable"), reads, suite.name)

    def test_a_query_is_given_no_table_it_does_not_read(self):
        built = query_cases.build(query_cases.SUITES["held"])
        self.assertNotIn("SecurityIncident", built)

    def test_the_query_is_the_repositorys_own_from_its_first_statement(self):
        for suite in SUITES:
            own = suite.path.read_text(encoding="utf-8")
            own = own[own.index(suite.first):].rstrip()
            statements, _, answer = own.rpartition(";\n")
            built = query_cases.build(suite)
            for statement in statements.split(";\n"):
                self.assertIn(statement + ";\n", built, suite.name)
            self.assertIn(f"let Listed = {answer}\n| project Case = ", built, suite.name)

    def test_watchs_rows_are_timed_from_the_beat_the_query_keeps(self):
        built = query_cases.build(query_cases.SUITES["watch"])
        self.assertLess(built.index("let Now ="), built.index("let SecurityIncident = datatable"))
        self.assertIn("TimeGenerated = Now - 1m * Ago", built)

    def test_every_case_has_an_expectation(self):
        for suite in SUITES:
            built = query_cases.build(suite)
            for name, case in suite.cases.items():
                self.assertEqual(built.count(f'"{name}", "{suite.want(case)}"\n') + built.count(f'"{name}", "{suite.want(case)}",\n'), 1, name)

    def test_every_case_is_given_its_rows(self):
        # The tile of incidents left by design names a case inside a row's Detail, never as a whole value.
        rows = {"sweep": lambda case: 1 + len(case[3]), "sweep-batch": lambda case: 1 + len(case[3]), "watch": lambda case: len(case[0]) + len(case[1]), "no-ticket": lambda case: len(case[0]) + len(case[1]), "held": lambda case: len(case[0]), "skipped": lambda case: 0}
        for suite in SUITES:
            built = query_cases.build(suite)
            for name, case in suite.cases.items():
                self.assertEqual(built.count(f'"{name}"'), 1 + rows[suite.name](case), name)

    def test_no_comment_swallows_a_query(self):
        # A // comment runs to the end of its line, so no built query may start a line inside one.
        for suite in SUITES:
            self.assertFalse(any(line.lstrip().startswith("//") for line in query_cases.build(suite).splitlines()), suite.name)

    def test_a_query_of_another_shape_is_refused(self):
        sweep, watch = query_cases.SUITES["sweep"], query_cases.SUITES["watch"]
        for query in ("SecurityIncident | take 1", "let Lookback = 7d; SecurityIncident | take 1", "let Lookback = 7d;\nlet Other = 1;\n"):
            with self.assertRaises(ValueError, msg=query):
                query_cases.build(sweep, query)
        with self.assertRaises(ValueError):
            query_cases.build(watch, "let Offsets = dynamic([5]);\nSocIncidents_CL | take 1")

    def test_case_names_are_plain_and_belong_to_one_query(self):
        names = [name for suite in SUITES for name in suite.cases]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertRegex(name, r"^[a-z0-9-]+$")

    def test_each_query_has_a_case_for_a_deleted_incident(self):
        for path in {suite.path for suite in SUITES if suite.path.name not in COUNTS_DECISIONS}:
            cases = [(name, suite.want(case)) for suite in SUITES if suite.path == path for name, case in suite.cases.items()]
            self.assertTrue(any("deleted" in name and not want for name, want in cases), path.name)

    def test_a_made_up_column_has_the_type_the_query_gives_it(self):
        # A literal 1 is a long, the query's own leg says int, and a union keeps the two apart:
        # the real engine then found no column of that name (SEM0100) and refused the query.
        built = query_cases.build(query_cases.SUITES["held"])
        self.assertIn("IncidentNumber: int", built)
        self.assertIn("IncidentNumber = int(1)", built)


class Groups(unittest.TestCase):
    """The sweep takes up twenty incidents a run, and more of its cases than that are due."""

    def test_the_sweeps_cases_go_in_groups_no_bigger_than_its_batch(self):
        sweep = query_cases.SUITES["sweep"]
        found = query_cases.groups(sweep)
        self.assertGreater(sum(1 for case in sweep.cases.values() if sweep.want(case)), query_cases.SWEEP_BATCH)
        self.assertTrue(all(len(cases) <= query_cases.SWEEP_BATCH for cases in found))
        self.assertEqual([name for cases in found for name in cases], list(sweep.cases))

    def test_put_all_at_once_the_batch_would_lose_some(self):
        sweep = query_cases.SUITES["sweep"]
        answer = FakeSentinel().run_query(query_cases.build(sweep))
        self.assertEqual(len(query_cases.verdicts(sweep, answer)), sum(1 for case in sweep.cases.values() if sweep.want(case)) - query_cases.SWEEP_BATCH)
        self.assertEqual([wrong for cases in query_cases.groups(sweep) for wrong in query_cases.verdicts(sweep, FakeSentinel().run_query(query_cases.build(sweep, cases=cases)), cases)], [])

    def test_a_query_with_no_batch_takes_its_cases_at_once(self):
        for name in ("watch", "no-ticket", "held"):
            suite = query_cases.SUITES[name]
            self.assertEqual(query_cases.groups(suite), [suite.cases], name)

    def test_the_batchs_own_cases_are_put_at_once_and_are_more_than_it_takes(self):
        batch = query_cases.SUITES["sweep-batch"]
        self.assertEqual(query_cases.groups(batch), [batch.cases])
        self.assertIn(f"let Batch = {query_cases.SWEEP_BATCH};", batch.path.read_text(encoding="utf-8"))
        wanted = [name for name, case in batch.cases.items() if batch.want(case)]
        self.assertEqual(len(wanted), query_cases.SWEEP_BATCH)
        self.assertGreater(len(batch.cases), query_cases.SWEEP_BATCH)
        # The ones left for the next run are the ones that changed last.
        left = [case[2] for case in batch.cases.values() if not batch.want(case)]
        self.assertLess(max(left), min(case[2] for case in batch.cases.values() if batch.want(case)))
        self.assertEqual(query_cases.verdicts(batch, FakeSentinel().run_query(query_cases.build(batch))), [])


class Verdicts(unittest.TestCase):
    def test_every_case_as_expected(self):
        for suite in SUITES:
            self.assertEqual(query_cases.verdicts(suite, right(suite)), [], suite.name)

    def test_a_wrong_answer_is_named(self):
        for suite in SUITES:
            answer = right(suite)
            answer[0]["Got"] = "Something else"
            self.assertEqual(query_cases.verdicts(suite, answer), [(answer[0]["Case"], answer[0]["Want"], "Something else")], suite.name)

    def test_a_case_the_answer_leaves_out_is_wrong(self):
        for suite in SUITES:
            found = query_cases.verdicts(suite, right(suite)[1:])
            self.assertEqual([wrong[2] for wrong in found], ["no answer"], suite.name)


def run(arguments, fake):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = query_cases.main(arguments, sentinel=fake)
    return code, out.getvalue(), err.getvalue()


class Main(unittest.TestCase):
    def test_all_right_runs_every_query_and_exits_zero(self):
        fake = FakeSentinel()
        code, out, _ = run(["--environment", "dev"], fake)
        total = sum(len(suite.cases) for suite in SUITES)
        self.assertEqual((code, len(fake.asked)), (0, sum(len(query_cases.groups(suite)) for suite in SUITES)))
        self.assertIn(f"{total} of {total} cases as expected", out)
        for suite in SUITES:
            self.assertIn(f"{suite.name}: {len(suite.cases)} of {len(suite.cases)} cases as expected", out)

    def test_one_wrong_exits_one_and_names_it(self):
        name = list(query_cases.WATCH_CASES)[3]
        code, out, _ = run([], FakeSentinel({name: "x"}))
        self.assertEqual(code, 1)
        self.assertIn(f"WRONG watch, {name}: ", out)

    def test_only_runs_one_query(self):
        fake = FakeSentinel()
        code, out, _ = run(["--only", "no-ticket"], fake)
        self.assertEqual((code, len(fake.asked)), (0, 1))
        self.assertNotIn("sweep:", out)

    def test_print_shows_the_queries_and_asks_nothing(self):
        fake = FakeSentinel()
        code, out, _ = run(["--print"], fake)
        self.assertEqual((code, fake.asked), (0, []))
        self.assertEqual(out.count("let Expected = datatable"), sum(len(query_cases.groups(suite)) for suite in SUITES))

    def test_a_query_the_engine_refuses_exits_one(self):
        class Refusing(FakeSentinel):
            def run_query(self, kql, timespan=None):
                raise soc_live.Failed("the query was refused")

        code, _, err = run([], Refusing())
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the query was refused", err)


if __name__ == "__main__":
    unittest.main()


class FakeEngine:
    """Microsoft's demonstration workspace as the script meets it: one address, one key, a query in
    and a table out. It answers each query as its cases expect, or refuses when told to."""

    def __init__(self, refuse=None):
        self.asked = []
        self.refuse = refuse

    def __call__(self, request, timeout=None):
        self.asked.append(request)
        if self.refuse:
            raise self.refuse
        rows = [[name, want, want] for name, want in put(json.loads(request.data)["query"])]
        answer = {"tables": [{"name": "PrimaryResult", "columns": [{"name": "Case"}, {"name": "Want"}, {"name": "Got"}], "rows": rows}]}
        return contextlib.closing(io.BytesIO(json.dumps(answer).encode("utf-8")))


class Demonstration(unittest.TestCase):
    """--demo runs the queries in Microsoft's public demonstration workspace: no deployment, no
    sign-in, and nothing sent but the query and its made-up rows."""

    def test_the_queries_run_with_no_azure_sign_in_and_no_environment(self):
        engine = FakeEngine()
        out = io.StringIO()
        with (
            mock.patch.object(query_cases.urllib.request, "urlopen", engine),
            mock.patch.object(soc_live, "Azure", side_effect=AssertionError("Azure is not asked for anything")),
            contextlib.redirect_stdout(out),
        ):
            code = query_cases.main(["--demo", "--only", "skipped"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("cases as expected, in Microsoft's public demonstration workspace.", out.getvalue())
        self.assertEqual(len(engine.asked), 1)

    def test_it_is_sent_the_query_and_the_published_key_and_nothing_else(self):
        engine = FakeEngine()
        suite = query_cases.SUITES["held"]
        kql = query_cases.build(suite)
        rows = query_cases.Demo(engine).run_query(kql)
        self.assertEqual(query_cases.verdicts(suite, rows), [])
        request = engine.asked[0]
        self.assertEqual((request.get_method(), request.full_url), ("POST", "https://api.loganalytics.io/v1/workspaces/DEMO_WORKSPACE/query"))
        self.assertEqual(json.loads(request.data), {"query": kql})
        self.assertEqual({name.lower(): value for name, value in request.header_items()}, {"content-type": "application/json", "x-api-key": "DEMO_KEY"})

    def test_a_query_the_engine_refuses_says_what_the_engine_said(self):
        said = {"error": {"message": "The request had some invalid properties", "innererror": {"message": "A semantic error occurred.", "innererror": {"message": "SEM0100: 'extend' operator: Failed to resolve scalar expression named 'Nothing'"}}}}
        refusal = urllib.error.HTTPError("https://example.invalid", 400, "Bad Request", {}, io.BytesIO(json.dumps(said).encode("utf-8")))
        with self.assertRaises(query_cases.Failed) as failed:
            query_cases.Demo(FakeEngine(refuse=refusal)).run_query("Nothing")
        self.assertIn("would not run the query (400): SEM0100: 'extend' operator: Failed to resolve scalar expression named 'Nothing'", str(failed.exception))

    def test_an_engine_that_cannot_be_reached_is_a_failure_and_exits_one(self):
        err = io.StringIO()
        with mock.patch.object(query_cases.urllib.request, "urlopen", FakeEngine(refuse=urllib.error.URLError("no route to host"))), contextlib.redirect_stderr(err):
            code = query_cases.main(["--demo", "--only", "held"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL: The demonstration workspace could not be asked", err.getvalue())

    def test_an_answer_with_no_table_is_a_failure(self):
        def empty(request, timeout=None):
            return contextlib.closing(io.BytesIO(b'{"tables": []}'))

        with self.assertRaises(query_cases.Failed):
            query_cases.Demo(empty).run_query("print 1")
