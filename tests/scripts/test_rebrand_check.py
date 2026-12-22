"""Tests for scripts/rebrand_check.py, on a small made-up estate: this repository is never copied or changed.

The made-up estate holds the two scripts, a brand.toml and a few files with its names in them, as a
git repository of its own. Its names are built here from the codes, never written out.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import rebrand  # noqa: E402
import rebrand_check  # noqa: E402

OLD = rebrand.Brand(
    display_name="Made-up Estate",
    repository="https://git.example.com/made-up/estate",
    short="abc",
    loc="xyz",
    location="madeupregion",
    owners="@made-up/owners",
)
OLD_NAME = f"rg-{OLD.short}-{OLD.loc}-dev-001"
NEW_NAME = f"rg-{rebrand_check.EXAMPLE.short}-{rebrand_check.EXAMPLE.loc}-dev-001"

# Run in the copy: writes down, in the file named, where it ran, the name it found there and
# whether the ignored folder came with it.
LOOK = (
    "import pathlib, sys; "
    "pathlib.Path(sys.argv[1]).write_text('|'.join(["
    "str(pathlib.Path.cwd()), "
    "pathlib.Path('stacks/names.tf').read_text().strip(), "
    "str(pathlib.Path('ignored').exists()), "
    "pathlib.Path('brand.toml').read_text()]))"
)


class RebrandCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="rebrand-check-test-"))
        self.estate = self.work / "estate"
        for folder in ("scripts", "stacks", "ignored"):
            (self.estate / folder).mkdir(parents=True)
        for script in ("rebrand.py", "rebrand_check.py"):
            shutil.copy2(ROOT / "scripts" / script, self.estate / "scripts" / script)
        OLD.save(self.estate / rebrand.BRAND_FILE)
        (self.estate / "stacks" / "names.tf").write_text(f'name = "{OLD_NAME}"\n', encoding="utf-8")
        (self.estate / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        (self.estate / "ignored" / "left-behind.txt").write_text(OLD_NAME, encoding="utf-8")
        subprocess.run(["git", "-C", str(self.estate), "init", "--quiet"], check=True)
        self.before = self.snapshot()
        self.seen = self.work / "seen.txt"

    def tearDown(self) -> None:
        shutil.rmtree(self.work, ignore_errors=True)

    def snapshot(self) -> dict[str, bytes]:
        # Every file of the estate but git's own and the bytecode Python keeps beside a script it runs.
        return {
            str(path.relative_to(self.estate)): path.read_bytes()
            for path in sorted(self.estate.rglob("*"))
            if path.is_file() and not {".git", "__pycache__"}.intersection(path.relative_to(self.estate).parts)
        }

    def check(self, *args: str) -> subprocess.CompletedProcess[str]:
        # The estate's own copy of the script, as `just rebrand-check` runs it.
        return subprocess.run(
            [sys.executable, "scripts/rebrand_check.py", *args],
            cwd=self.estate, capture_output=True, text=True, timeout=120, check=False,
        )

    def look(self) -> list[str]:
        return self.seen.read_text(encoding="utf-8").split("|")

    def test_the_command_runs_in_a_renamed_copy_and_the_estate_is_left_alone(self) -> None:
        done = self.check("--", sys.executable, "-c", LOOK, str(self.seen))
        self.assertEqual(done.returncode, 0, done.stderr)
        where, name, ignored_came, brand = self.look()

        self.assertNotEqual(Path(where), self.estate)
        self.assertEqual(Path(where).name, rebrand_check.EXAMPLE.repository_name)
        self.assertEqual(name, f'name = "{NEW_NAME}"')
        self.assertIn(f'short = "{rebrand_check.EXAMPLE.short}"', brand)
        # What git ignores is not the repository's own, so a .terraform folder or a build stays behind.
        self.assertEqual(ignored_came, "False")

        self.assertEqual(self.snapshot(), self.before)
        self.assertFalse(Path(where).exists(), "the copy is removed once the checks end")
        self.assertIn("passes", done.stdout)

    def test_names_given_take_the_place_of_the_examples(self) -> None:
        done = self.check("--short", "qrs", "--loc", "tuv", "--", sys.executable, "-c", LOOK, str(self.seen))
        self.assertEqual(done.returncode, 0, done.stderr)
        _, name, _, brand = self.look()
        self.assertEqual(name, 'name = "rg-qrs-tuv-dev-001"')
        self.assertIn(f'location = "{rebrand_check.EXAMPLE.location}"', brand)

    def test_it_ends_as_the_command_ends(self) -> None:
        done = self.check("--", sys.executable, "-c", "raise SystemExit(7)")
        self.assertEqual(done.returncode, 7)
        self.assertIn("failed in the renamed copy", done.stderr)
        self.assertEqual(self.snapshot(), self.before)

    def test_keep_leaves_the_renamed_copy_and_says_where(self) -> None:
        done = self.check("--keep", "--", sys.executable, "-c", LOOK, str(self.seen))
        self.assertEqual(done.returncode, 0, done.stderr)
        where = Path(self.look()[0])
        try:
            self.assertIn(f"The renamed copy is left at {where}", done.stdout)
            self.assertEqual((where / "stacks" / "names.tf").read_text(encoding="utf-8"), f'name = "{NEW_NAME}"\n')
        finally:
            shutil.rmtree(where.parent, ignore_errors=True)

    def test_the_names_the_estate_has_prove_nothing_and_are_refused(self) -> None:
        same = [
            item for field in ("display_name", "repository", "short", "loc", "location", "owners")
            for item in (f"--{field.replace('_', '-')}", getattr(OLD, field))
        ]
        done = self.check(*same, "--", sys.executable, "-c", LOOK, str(self.seen))
        self.assertEqual(done.returncode, 2)
        self.assertIn("Give other names", done.stderr)
        self.assertFalse(self.seen.exists(), "the command is not run")

    def test_a_rename_that_is_refused_checks_nothing(self) -> None:
        done = self.check("--short", "Not-A-Code", "--", sys.executable, "-c", LOOK, str(self.seen))
        self.assertEqual(done.returncode, 2)
        self.assertIn("nothing was checked", done.stderr)
        self.assertFalse(self.seen.exists(), "the command is not run")
        self.assertEqual(self.snapshot(), self.before)

    def test_a_command_that_cannot_be_started_is_an_error(self) -> None:
        done = self.check("--", "no-such-command-anywhere")
        self.assertEqual(done.returncode, 2)
        self.assertIn("Could not run", done.stderr)


if __name__ == "__main__":
    unittest.main()
