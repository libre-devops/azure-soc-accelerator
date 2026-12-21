"""Tests for scripts/query_cases.py: the queries it builds from the repository's own, and how it reads
their answers. The cases themselves only mean something in a real query engine: `just query-cases`."""

import contextlib
import io
import pathlib
import sys
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import query_cases  # noqa: E402
import soc_live  # noqa: E402

SUITES = list(query_cases.SUITES.values())


def right(suite):
    return [{"Case": name, "Want": suite.want(case), "Got": suite.want(case)} for name, case in suite.cases.items()]


def suite_of(kql):
    """The suite a built query belongs to: the one whose first case it names."""
    return next(suite for suite in SUITES if f'"{next(iter(suite.cases))}"' in kql)


class FakeSentinel:
    """Answers each query as its suite expects, but for the rows a test puts wrong."""

    def __init__(self, wrong=None):
        self.wrong = wrong or {}
        self.asked = []
        self.estate = soc_live.Estate("dev", {"short": "ldo", "loc": "uks"})

    def run_query(self, kql, timespan=None):
        self.asked.append(kql)
        return [{**row, "Got": self.wrong.get(row["Case"], row["Got"])} for row in right(suite_of(kql))]


# The tables each query reads. The tile of held closes reads the incident table alone.
READS = {"held": ["SocIncidents_CL"]}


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
        rows = {"sweep": lambda case: 1 + len(case[3]), "watch": lambda case: len(case[0]) + len(case[1]), "no-ticket": lambda case: len(case[0]) + len(case[1]), "held": lambda case: len(case[0])}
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
        for suite in SUITES:
            self.assertTrue(any("deleted" in name and not suite.want(case) for name, case in suite.cases.items()), suite.name)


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
        self.assertEqual((code, len(fake.asked)), (0, len(SUITES)))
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
        self.assertEqual(out.count("let Expected = datatable"), len(SUITES))

    def test_a_query_the_engine_refuses_exits_one(self):
        class Refusing(FakeSentinel):
            def run_query(self, kql, timespan=None):
                raise soc_live.Failed("the query was refused")

        code, _, err = run([], Refusing())
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the query was refused", err)


if __name__ == "__main__":
    unittest.main()
