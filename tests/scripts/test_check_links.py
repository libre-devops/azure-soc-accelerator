#!/usr/bin/env python3
"""Tests for scripts/check_links.py, on Markdown written to a temporary folder.

The last test runs the check over this repository's own Markdown, so a renamed heading or a moved
file that breaks a link fails here and in CI.

Run: python3 -m unittest discover -s tests/scripts
"""

import pathlib
import sys
import tempfile
import unittest

REPOSITORY = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPOSITORY / "scripts"))

import check_links  # noqa: E402  (the path is set on the line above)


class Anchors(unittest.TestCase):
    def test_an_anchor_is_the_heading_in_lower_case_with_hyphens(self):
        self.assertEqual(check_links.anchor("Defender XDR coverage"), "defender-xdr-coverage")

    def test_punctuation_is_removed_and_hyphens_and_underscores_are_kept(self):
        self.assertEqual(check_links.anchor("1. Create the audience"), "1-create-the-audience")
        self.assertEqual(check_links.anchor("Enterprise tier (design only)"), "enterprise-tier-design-only")
        self.assertEqual(check_links.anchor("Opt-in deployment"), "opt-in-deployment")
        self.assertEqual(check_links.anchor("Ingestion into SocIncidents_CL"), "ingestion-into-socincidents_cl")

    def test_a_code_span_keeps_its_text(self):
        self.assertEqual(check_links.anchor("The `Confidential` column"), "the-confidential-column")

    def test_a_repeated_heading_is_numbered(self):
        text = "# Guide\n\n## Deployment\n\n## Deployment\n\n## Deployment\n"
        self.assertEqual(check_links.anchors(text), {"guide", "deployment", "deployment-1", "deployment-2"})

    def test_a_heading_inside_a_code_block_gives_no_anchor(self):
        text = "# Guide\n\n```sh\n# 1. Clone the repository\n```\n"
        self.assertEqual(check_links.anchors(text), {"guide"})


class Links(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return name

    def problems(self, *files):
        return check_links.check(self.root, list(files))

    def test_links_that_resolve_are_accepted(self):
        self.write("docs/guide.md", "# Guide\n\n## Teardown\n\nSee [the front page](../README.md#quick-start).\n")
        self.write("stacks/platform/main.tf", "")
        readme = self.write(
            "README.md",
            "# Estate\n\n## Quick start\n\n"
            "[Teardown](docs/guide.md#teardown), [here](#quick-start), [the guide](docs/guide.md),\n"
            "[the stack](stacks/platform), [a file](stacks/platform/main.tf) and\n"
            "[another site](https://example.com/page#section).\n",
        )
        self.assertEqual(self.problems(readme, "docs/guide.md"), [])

    def test_a_link_to_a_heading_that_was_renamed_is_reported_with_its_line(self):
        self.write("docs/guide.md", "# Guide\n\n## Teardown\n")
        readme = self.write("README.md", "# Estate\n\nSee [the guide](docs/guide.md#taking-it-away).\n")
        self.assertEqual(self.problems(readme), ["README.md:3: docs/guide.md#taking-it-away matches no heading in docs/guide.md"])

    def test_a_link_to_a_missing_heading_in_the_same_file_is_reported(self):
        readme = self.write("README.md", "# Estate\n\nSee [below](#permissions).\n")
        self.assertEqual(self.problems(readme), ["README.md:3: #permissions matches no heading in README.md"])

    def test_a_link_to_a_file_that_does_not_exist_is_reported(self):
        readme = self.write("README.md", "# Estate\n\nSee [the guide](docs/missing.md).\n")
        self.assertEqual(self.problems(readme), ["README.md:3: docs/missing.md points at a file that does not exist"])

    def test_a_link_out_of_the_repository_is_reported(self):
        readme = self.write("README.md", "# Estate\n\nSee [elsewhere](../other/README.md).\n")
        self.assertEqual(self.problems(readme), ["README.md:3: ../other/README.md points outside the repository"])

    def test_a_link_inside_a_code_block_and_an_image_are_ignored(self):
        readme = self.write("README.md", "# Estate\n\n```md\n[not checked](missing.md)\n```\n\n![a picture](missing.svg)\n")
        self.assertEqual(self.problems(readme), [])

    def test_an_anchor_on_a_file_that_is_not_markdown_is_not_checked(self):
        self.write("justfile", "ci:\n")
        readme = self.write("README.md", "# Estate\n\nSee [the recipe](justfile#L1).\n")
        self.assertEqual(self.problems(readme), [])

    def test_without_git_every_markdown_file_under_the_folder_is_found(self):
        self.write("README.md", "# Estate\n")
        self.write("docs/guide.md", "# Guide\n")
        self.write("node_modules/package/README.md", "# Not ours\n")
        self.assertEqual(check_links.markdown_files(self.root), ["README.md", "docs/guide.md"])


class Repository(unittest.TestCase):
    def test_every_link_in_this_repository_resolves(self):
        files = check_links.markdown_files(REPOSITORY)
        self.assertGreater(len(files), 10)
        self.assertEqual(check_links.check(REPOSITORY, files), [])


if __name__ == "__main__":
    unittest.main()
