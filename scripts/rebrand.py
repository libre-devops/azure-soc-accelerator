"""Rename the estate for another organisation: its names in Azure, its repository and its title.

    just rebrand --short cso --loc euw --location westeurope --dry-run     # what would change
    just rebrand --short cso --loc euw --location westeurope \\
        --repository https://github.com/contoso/contoso-soc \\
        --display-name "Contoso SOC" --owners "@contoso/soc-engineering"

Every name is a parameter, and one left out keeps its current value. The current names are read
from brand.toml, so the rename can be run again later, and run back. What is renamed:

  short, loc       The organisation and region codes in every resource name (rg-<short>-<loc>-dev-001,
                   sa<short><loc>dev001), as written and in capitals, and the defaults of the short
                   and loc variables.
  location         The Azure region: the location variables' defaults, and every place the tests and
                   the offline renders name it.
  repository       Every link to the repository, its owner/name path, and its name on its own: the
                   state key prefix, the deployed_repo default and the Application tag.
  display_name     The title.
  owners           The owners in .github/CODEOWNERS.

LICENSE is never touched: the MIT licence requires its copyright and permission notice to stay with
the code. The modules the estate is built from, the actions its workflows use and the tools it runs
keep their own names and addresses.

Rename before the first apply. A resource's name is part of what it is in Azure, so new names on an
estate that exists replace every resource in it.

Standard library only, Python 3.11 or later.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
BRAND_FILE = "brand.toml"

# Never rewritten: the licence keeps its notice, brand.toml is written from the names, lock files
# hold no names, and this script, the check that proves a rename and their tests hold none of the
# estate's: the names in them are examples and made-up ones, which stay as they are.
SKIP_FILES = {
    "LICENSE",
    BRAND_FILE,
    "scripts/rebrand.py",
    "scripts/rebrand_check.py",
    "tests/scripts/test_rebrand.py",
    "tests/scripts/test_rebrand_check.py",
}
SKIP_NAMES = {".terraform.lock.hcl", "package-lock.json"}
SKIP_DIRS = {".git", ".terraform", "node_modules", "build", "__pycache__", ".venv"}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".zip", ".gz", ".pdf"}

CODE = re.compile(r"^[a-z][a-z0-9]{1,4}$")
LOCATION = re.compile(r"^[a-z][a-z0-9]{2,30}$")
OWNER = re.compile(r"^(@[A-Za-z0-9][A-Za-z0-9-]*(/[A-Za-z0-9._-]+)?|[^@\s]+@[^@\s]+\.[^@\s]+)$")


@dataclasses.dataclass(frozen=True)
class Brand:
    """The names the estate goes by, as brand.toml holds them."""

    display_name: str
    repository: str
    short: str
    loc: str
    location: str
    owners: str

    @classmethod
    def load(cls, path: Path) -> Brand:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls(**{field.name: str(data[field.name]) for field in dataclasses.fields(cls)})

    def save(self, path: Path) -> None:
        lines = [
            "# The names this estate goes by. Change them with `just rebrand`, never by hand: the recipe rewrites",
            "# the code, the tests and the docs to match, then this file.",
            *(f'{field.name} = "{getattr(self, field.name)}"' for field in dataclasses.fields(self)),
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    @property
    def repository_path(self) -> str:
        """The repository's path on its host: owner/name on GitHub."""
        return urlparse(self.repository).path.strip("/")

    @property
    def repository_name(self) -> str:
        return self.repository_path.rsplit("/", 1)[-1]

    def problems(self) -> list[str]:
        """What stops these names being used where they go."""
        found = []
        if not CODE.match(self.short):
            found.append("--short must be 2 to 5 lowercase letters and digits, starting with a letter")
        if not CODE.match(self.loc):
            found.append("--loc must be 2 to 5 lowercase letters and digits, starting with a letter")
        if not LOCATION.match(self.location):
            found.append("--location must be an Azure region name, such as westeurope")
        url = urlparse(self.repository)
        if url.scheme != "https" or not url.netloc or "/" not in self.repository_path:
            found.append("--repository must be an https address with an owner and a name, such as https://github.com/contoso/contoso-soc")
        elif not re.match(r"^[A-Za-z0-9._-]+$", self.repository_name):
            found.append("--repository must end in the repository's name: letters, digits, dots, hyphens and underscores")
        if not self.display_name.strip() or "\n" in self.display_name or '"' in self.display_name:
            found.append("--display-name must be one line, with no double quote")
        owners = self.owners.split()
        if not owners or not all(OWNER.match(owner) for owner in owners):
            found.append("--owners must be GitHub users or teams (@name, @org/team) or email addresses, separated by spaces")
        if self.short == self.loc:
            found.append("--short and --loc must differ, or a name could not be read back")
        return found


@dataclasses.dataclass
class Rule:
    """One rename, applied to every file it covers."""

    label: str
    pattern: re.Pattern[str]
    replacement: str
    only: str | None = None

    def apply(self, relative: str, text: str) -> tuple[str, int]:
        if self.only is not None and relative != self.only:
            return text, 0
        return self.pattern.subn(lambda _: self.replacement, text)


def variable_default(name: str, old: str, new: str) -> Rule:
    """The default of one Terraform variable, wherever a file declares it."""
    pattern = re.compile(
        r'(?s)(?<=variable "' + re.escape(name) + r'" \{)((?:(?!\n\}).)*?\bdefault\s*=\s*)"' + re.escape(old) + '"'
    )

    class _Rule(Rule):
        def apply(self, relative: str, text: str) -> tuple[str, int]:
            return self.pattern.subn(lambda m: f'{m.group(1)}"{new}"', text)

    return _Rule(f"variable {name}", pattern, new)


def rules(old: Brand, new: Brand) -> list[Rule]:
    """Every rename from old to new, in the order they are applied."""
    out: list[Rule] = []

    def add(label: str, before: str, after: str, regex: str | None = None, only: str | None = None) -> None:
        if before == after:
            return
        out.append(Rule(label, re.compile(regex or re.escape(before)), after, only))

    # Links first, then the owner/name path, then the name on its own, so each is renamed once.
    add("repository", old.repository, new.repository)
    add("repository path", old.repository_path, new.repository_path,
        regex=r"(?<![A-Za-z0-9._/-])" + re.escape(old.repository_path) + r"(?![A-Za-z0-9_-])")
    add("repository name", old.repository_name, new.repository_name,
        regex=r"(?<![A-Za-z0-9_-])" + re.escape(old.repository_name) + r"(?![A-Za-z0-9_])")
    add("display name", old.display_name, new.display_name)

    # Resource names: <type>-<short>-<loc>-<env>-<nn>, and the storage account's sa<short><loc><env><nn>.
    # Each is renamed as it is written and in capitals too: Azure compares names without regard to
    # case and gives some back in capitals, and a test of that writes one so. A name in any other
    # mix of cases is left for leftovers() to report.
    if (old.short, old.loc) != (new.short, new.loc):
        add("resource names", f"{old.short}-{old.loc}-", f"{new.short}-{new.loc}-",
            regex=r"(?<![A-Za-z0-9])" + re.escape(f"{old.short}-{old.loc}-"))
        add("resource names in capitals", f"{old.short}-{old.loc}-".upper(), f"{new.short}-{new.loc}-".upper(),
            regex=r"(?<![A-Za-z0-9])" + re.escape(f"{old.short}-{old.loc}-".upper()))
        add("storage account names", f"sa{old.short}{old.loc}", f"sa{new.short}{new.loc}",
            regex=r"\bsa" + re.escape(f"{old.short}{old.loc}") + r"(?=[a-z0-9])")
        add("storage account names in capitals", f"sa{old.short}{old.loc}".upper(), f"sa{new.short}{new.loc}".upper(),
            regex=r"\bSA" + re.escape(f"{old.short}{old.loc}".upper()) + r"(?=[A-Z0-9])")
        add("defaults tables", f"`{old.short}`, `{old.loc}`, `{old.location}`",
            f"`{new.short}`, `{new.loc}`, `{new.location}`")
    for name, before, after in (("short", old.short, new.short), ("loc", old.loc, new.loc), ("location", old.location, new.location)):
        if before != after:
            out.append(variable_default(name, before, after))
    add("location", old.location, new.location, regex=r"\b" + re.escape(old.location) + r"\b")

    add("owners", old.owners, new.owners,
        regex=r"(?m)(?<=\s)" + re.escape(old.owners) + r"$", only=".github/CODEOWNERS")
    return out


def own_files(root: Path) -> list[str]:
    """The repository's own files, relative to root: what git tracks or would, else a walk."""
    try:
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8").split("\0")
        names = sorted({name for name in listed if name})
    except (OSError, subprocess.CalledProcessError):
        names = sorted(
            str(path.relative_to(root)).replace("\\", "/")
            for path in root.rglob("*")
            if path.is_file() and not SKIP_DIRS.intersection(path.relative_to(root).parts)
        )
    return [name for name in names if (root / name).is_file()]


def files(root: Path) -> list[str]:
    """Those of the repository's own files a rename reads: text, and not one it leaves alone."""
    return [
        name for name in own_files(root)
        if name not in SKIP_FILES
        and Path(name).name not in SKIP_NAMES
        and not SKIP_DIRS.intersection(Path(name).parts)
        and Path(name).suffix.lower() not in BINARY_SUFFIXES
    ]


def rename(root: Path, old: Brand, new: Brand, dry_run: bool) -> dict[str, dict[str, int]]:
    """Apply every rule to every file. Returns, per file changed, how many of each rename it took."""
    changed: dict[str, dict[str, int]] = {}
    plan = rules(old, new)
    for relative in files(root):
        path = root / relative
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        counts: dict[str, int] = {}
        for rule in plan:
            text, count = rule.apply(relative, text)
            if count:
                counts[rule.label] = counts.get(rule.label, 0) + count
        if counts:
            changed[relative] = counts
            if not dry_run:
                path.write_bytes(text.encode("utf-8"))
    return changed


def leftovers(root: Path, old: Brand, new: Brand) -> list[str]:
    """Places an old resource name survived, in any mix of cases: one the rules do not rename."""
    if (old.short, old.loc) == (new.short, new.loc):
        return []
    pattern = re.compile(
        r"(?<![A-Za-z0-9])" + re.escape(f"{old.short}-{old.loc}-") + r"|\bsa" + re.escape(f"{old.short}{old.loc}") + r"(?=[a-z0-9])",
        re.IGNORECASE,
    )
    found = []
    for relative in files(root):
        try:
            text = (root / relative).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if pattern.search(line):
                found.append(f"{relative}:{number}: {line.strip()}")
    return found


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    current = Brand.load(root / BRAND_FILE)
    parser = argparse.ArgumentParser(
        prog="just rebrand",
        description="Rename the estate for another organisation. A name left out keeps its current value.",
    )
    parser.add_argument("--short", help=f"organisation code in resource names (now {current.short})")
    parser.add_argument("--loc", help=f"region code in resource names (now {current.loc})")
    parser.add_argument("--location", help=f"Azure region (now {current.location})")
    parser.add_argument("--repository", help=f"the repository's https address (now {current.repository})")
    parser.add_argument("--display-name", help=f"the title (now {current.display_name})")
    parser.add_argument("--owners", help=f"code owners, separated by spaces (now {current.owners})")
    parser.add_argument("--dry-run", action="store_true", help="show what would change, and change nothing")
    args = parser.parse_args(argv)

    new = dataclasses.replace(
        current,
        **{
            field: value.strip().removesuffix(".git").rstrip("/") if field == "repository" else value.strip()
            for field, value in {
                "short": args.short, "loc": args.loc, "location": args.location,
                "repository": args.repository, "display_name": args.display_name, "owners": args.owners,
            }.items()
            if value is not None
        },
    )
    problems = new.problems()
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 2
    if new == current:
        print("Nothing to rename: those are the names the estate has.")
        return 0

    changed = rename(root, current, new, args.dry_run)
    for relative, counts in changed.items():
        print(f"  {relative}: " + ", ".join(f"{label} {count}" for label, count in counts.items()))
    verb = "Would rename" if args.dry_run else "Renamed"
    print(f"{verb} in {len(changed)} files.")
    if args.dry_run:
        return 0

    new.save(root / BRAND_FILE)
    missed = leftovers(root, current, new)
    if missed:
        print("An old resource name is left in these places; rename them by hand:", file=sys.stderr)
        print("\n".join(f"  {line}" for line in missed), file=sys.stderr)
        return 1
    print("brand.toml now holds the new names. Check the renamed estate with `just ci`.")
    print("The Libre DevOps logo and links in the README are left as they are; replace them by hand if you wish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
