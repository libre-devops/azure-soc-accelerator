"""Tests for scripts/rebrand.py, run on a copy of this repository: the repository itself is never changed.

The names the estate has now are read from brand.toml, so these tests hold after a rebrand too.
"""

from __future__ import annotations

import io
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import rebrand  # noqa: E402

# Names that appear nowhere in the repository, so renaming to them and back again must give back
# every file exactly as it was.
NEW = {
    "short": "qzx",
    "loc": "nqw",
    "location": "norwayeast",
    "repository": "https://git.example.com/qzx-org/qzx-soc",
    "display_name": "Qzx Security Operations",
    "owners": "@qzx-org/soc-engineering @qzx-org/platform",
}


def run(root: Path, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = rebrand.main(list(args), root=root)
    return code, out.getvalue(), err.getvalue()


def as_args(names: dict[str, str]) -> list[str]:
    return [item for key, value in names.items() for item in (f"--{key.replace('_', '-')}", value)]


class RebrandTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="rebrand-test-"))
        self.root = self.work / "repo"
        files = rebrand.files(ROOT) + [rebrand.BRAND_FILE, "LICENSE", "scripts/rebrand.py"]
        for relative in sorted(set(files)):
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, target)
        self.before = {relative: (self.root / relative).read_bytes() for relative in files}
        self.old = rebrand.Brand.load(self.root / rebrand.BRAND_FILE)
        self.before_text = self.everything()
        for token in ("qzx", "nqw", "norwayeast"):
            self.assertNotIn(token, self.before_text, "a test name is already in the repository: pick another")

    def tearDown(self) -> None:
        shutil.rmtree(self.work, ignore_errors=True)

    def read(self, relative: str) -> str:
        return (self.root / relative).read_text(encoding="utf-8")

    def everything(self) -> str:
        return "\n".join(self.read(relative) for relative in rebrand.files(self.root))

    def test_a_dry_run_changes_nothing(self) -> None:
        code, out, _ = run(self.root, *as_args(NEW), "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Would rename", out)
        for relative, content in self.before.items():
            self.assertEqual((self.root / relative).read_bytes(), content, relative)

    def test_every_name_is_renamed_and_nothing_else(self) -> None:
        code, _, err = run(self.root, *as_args(NEW))
        self.assertEqual(code, 0, err)

        self.assertEqual(rebrand.Brand.load(self.root / rebrand.BRAND_FILE), rebrand.Brand(**NEW))
        text = self.everything()
        self.assertNotRegex(text, r"(?<![A-Za-z0-9])" + re.escape(f"{self.old.short}-{self.old.loc}-"))
        self.assertNotIn(self.old.repository, text)
        self.assertNotIn(self.old.display_name, text)
        self.assertIn("qzx-nqw-", text)
        self.assertIn("qzx-soc", text)

        # The licence, the modules the estate is built from, the actions and the tools keep their names.
        # Module sources are counted in the same files before and after, so a source quoted in a doc,
        # as in an example, counts on both sides.
        self.assertEqual((self.root / "LICENSE").read_bytes(), self.before["LICENSE"])
        module_sources = re.compile(r'source\s*=\s*"libre-devops/[^"]+"')
        before_sources = len(module_sources.findall(self.before_text))
        self.assertGreater(before_sources, 0)
        self.assertEqual(len(module_sources.findall(text)), before_sources)
        self.assertIn("uses: libre-devops/terraform-azure@", self.read(".github/workflows/deploy.yml"))
        self.assertIn("ldo-go", self.read(".github/workflows/ci.yml"))

        # A variable's default takes the new value.
        variables = self.read("stacks/01-platform/variables.tf")
        self.assertRegex(variables, r'variable "short" \{[^}]*default\s*=\s*"qzx"')
        self.assertRegex(variables, r'variable "loc" \{[^}]*default\s*=\s*"nqw"')
        self.assertRegex(variables, r'variable "location" \{[^}]*default\s*=\s*"norwayeast"')

        self.assertIn("@qzx-org/soc-engineering @qzx-org/platform", self.read(".github/CODEOWNERS"))

    def test_renaming_back_restores_every_file(self) -> None:
        self.assertEqual(run(self.root, *as_args(NEW))[0], 0)
        old = {key: getattr(self.old, key) for key in NEW}
        code, _, err = run(self.root, *as_args(old))
        self.assertEqual(code, 0, err)
        for relative, content in self.before.items():
            self.assertEqual((self.root / relative).read_bytes(), content, relative)

    def test_the_same_names_change_nothing(self) -> None:
        code, out, _ = run(self.root, "--short", self.old.short)
        self.assertEqual(code, 0)
        self.assertIn("Nothing to rename", out)

    def test_names_azure_would_refuse_are_refused(self) -> None:
        for args in (
            ["--short", "Contoso"],
            ["--short", "c"],
            ["--loc", "west-europe"],
            ["--location", "West Europe"],
            ["--repository", "http://github.com/contoso/soc"],
            ["--repository", "https://github.com/"],
            ["--owners", "contoso"],
            ["--short", "abc", "--loc", "abc"],
        ):
            with self.subTest(args=args):
                code, _, err = run(self.root, *args)
                self.assertEqual(code, 2)
                self.assertTrue(err)
        for relative, content in self.before.items():
            self.assertEqual((self.root / relative).read_bytes(), content, relative)


if __name__ == "__main__":
    unittest.main()
