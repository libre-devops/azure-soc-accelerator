#!/usr/bin/env python3
"""Check that every relative link in the repository's Markdown resolves.

A relative link must point at a file that exists. A link with an anchor (`#heading`), to the same
file or to another Markdown file, must match a heading there, using the anchor GitHub generates for
it. Links to other sites are not fetched. Links inside code blocks are ignored.

Run: python3 scripts/check_links.py            (from anywhere in the repository)
     just links
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
EXTERNAL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
SKIPPED_FOLDERS = {".git", ".terraform", ".venv", "node_modules", "build"}


def anchor(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation removed, spaces as hyphens."""
    text = heading.strip().lower().replace("`", "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def outside_fences(text: str) -> list[tuple[int, str]]:
    """Each line that is not inside a code block, with its line number."""
    lines, fenced = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            lines.append((number, line))
    return lines


def anchors(text: str) -> set[str]:
    """Every anchor a file's headings give. A repeated heading gets -1, -2 and so on, as on GitHub."""
    seen: dict[str, int] = {}
    found = set()
    for _, line in outside_fences(text):
        match = HEADING.match(line)
        if not match:
            continue
        base = anchor(match.group(2))
        count = seen.get(base, 0)
        seen[base] = count + 1
        found.add(base if count == 0 else f"{base}-{count}")
    return found


def markdown_files(root: pathlib.Path) -> list[str]:
    """The Markdown files git tracks, or every one under root when root is not a repository."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "*.md"], capture_output=True, text=True, check=False)
    if listed.returncode == 0 and listed.stdout.strip():
        return [line for line in listed.stdout.splitlines() if line]
    return sorted(
        path.relative_to(root).as_posix() for path in root.rglob("*.md") if not SKIPPED_FOLDERS.intersection(path.relative_to(root).parts)
    )


def check(root: pathlib.Path, files: list[str]) -> list[str]:
    """Every broken link, as `file:line: what is wrong`."""
    root = root.resolve()
    texts: dict[str, str] = {}

    def read(name: str) -> str:
        if name not in texts:
            texts[name] = (root / name).read_text(encoding="utf-8")
        return texts[name]

    problems = []
    for name in files:
        for number, line in outside_fences(read(name)):
            for target in LINK.findall(line):
                if EXTERNAL.match(target):
                    continue
                path, _, fragment = target.partition("#")
                linked = name
                if path:
                    resolved = ((root / name).parent / path).resolve()
                    if not resolved.is_relative_to(root):
                        problems.append(f"{name}:{number}: {target} points outside the repository")
                        continue
                    if not resolved.exists():
                        problems.append(f"{name}:{number}: {target} points at a file that does not exist")
                        continue
                    linked = resolved.relative_to(root).as_posix()
                if fragment and linked.endswith(".md") and fragment not in anchors(read(linked)):
                    problems.append(f"{name}:{number}: {target} matches no heading in {linked}")
    return problems


def main() -> int:
    root = pathlib.Path(__file__).resolve().parent.parent
    files = markdown_files(root)
    problems = check(root, files)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"links: {len(problems)} broken, in {len(files)} Markdown files", file=sys.stderr)
        return 1
    print(f"links: none broken, in {len(files)} Markdown files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
