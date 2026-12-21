"""Tests for scripts/query_cases.py: the query it builds from the sweep's own, and how it reads the
answer. The cases themselves only mean something in a real query engine: `just query-cases`."""

import contextlib
import io
import pathlib
import sys
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import query_cases  # noqa: E402
import soc_live  # noqa: E402

SWEEP = (REPO / "modules" / "soar" / "workflows" / "queries" / "sweep.kql").read_text(encoding="utf-8")


class FakeSentinel:
    def __init__(self, answer):
        self.answer = answer
        self.asked = None
        self.estate = soc_live.Estate("dev", {"short": "ldo", "loc": "uks"})

    def run_query(self, kql, timespan=None):
        self.asked = kql
        return self.answer


def right():
    return [{"Case": name, "Want": case[4] or "", "Got": case[4] or ""} for name, case in query_cases.CASES.items()]


class Build(unittest.TestCase):
    def test_the_two_tables_are_made_up_before_the_query_reads_them(self):
        built = query_cases.build(SWEEP)
        self.assertLess(built.index("let SecurityIncident = datatable"), built.index("let Lookback"))
        self.assertLess(built.index("let SocIncidents_CL = datatable"), built.index("let Lookback"))

    def test_the_query_is_the_repositorys_own_from_its_first_let(self):
        built = query_cases.build(SWEEP)
        own = SWEEP[SWEEP.index("let Lookback"):SWEEP.index("\nIncidents\n| join")]
        self.assertIn(own, built)
        self.assertIn("let Listed = Incidents\n| join kind=leftouter Told", built)

    def test_every_case_is_an_incident_and_an_expectation(self):
        built = query_cases.build(SWEEP)
        for name in query_cases.CASES:
            self.assertEqual(built.count(f'"{name}"'), 2 + len(query_cases.CASES[name][3]), name)

    def test_no_comment_swallows_the_query(self):
        # A // comment runs to the end of its line, so the built query must not start inside one.
        self.assertFalse(any(line.lstrip().startswith("//") for line in query_cases.build(SWEEP).splitlines()))

    def test_a_query_of_another_shape_is_refused(self):
        with self.assertRaises(ValueError):
            query_cases.build("SecurityIncident | take 1")

    def test_case_names_are_unique_and_plain(self):
        for name in query_cases.CASES:
            self.assertRegex(name, r"^[a-z0-9-]+$")


class Verdicts(unittest.TestCase):
    def test_every_case_as_expected(self):
        self.assertEqual(query_cases.verdicts(right()), [])

    def test_a_wrong_reason_is_named(self):
        answer = right()
        answer[0]["Got"] = "Something else"
        self.assertEqual(query_cases.verdicts(answer), [(answer[0]["Case"], answer[0]["Want"], "Something else")])

    def test_a_case_the_answer_leaves_out_is_wrong(self):
        self.assertEqual(len(query_cases.verdicts(right()[1:])), 1)
        self.assertEqual(query_cases.verdicts(right()[1:])[0][2], "no answer")


def run(arguments, fake):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = query_cases.main(arguments, sentinel=fake)
    return code, out.getvalue()


class Main(unittest.TestCase):
    def test_all_right_exits_zero(self):
        fake = FakeSentinel(right())
        code, out = run(["--environment", "dev"], fake)
        self.assertEqual(code, 0)
        self.assertIn("let SocIncidents_CL = datatable", fake.asked)
        self.assertIn(f"{len(query_cases.CASES)} of {len(query_cases.CASES)} cases as expected", out)

    def test_one_wrong_exits_one_and_names_it(self):
        answer = right()
        answer[3]["Got"] = "x"
        code, out = run([], FakeSentinel(answer))
        self.assertEqual(code, 1)
        self.assertIn(f"WRONG {answer[3]['Case']}: ", out)

    def test_print_shows_the_query_and_asks_nothing(self):
        fake = FakeSentinel(right())
        code, out = run(["--print"], fake)
        self.assertEqual((code, fake.asked), (0, None))
        self.assertIn("let Expected = datatable", out)


if __name__ == "__main__":
    unittest.main()
