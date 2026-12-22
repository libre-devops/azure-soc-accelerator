"""Prove the estate passes its checks under other names, on a copy: the repository is never changed.

    just rebrand-check                                               # example names, then `just ci`
    just rebrand-check --short abc --loc weu --location westeurope   # the names you mean to use
    just rebrand-check -- just test                                  # another command than `just ci`
    just rebrand-check --keep                                        # leave the renamed copy to look at

A test that writes a resource name out by hand passes as the estate is named now, and fails for
whoever renames it. So this copies the repository's own files (what git tracks, and what it would)
to a temporary folder, renames the copy with its scripts/rebrand.py as `just rebrand` would, and
runs the checks there. It ends as the checks end.

A name left out takes the example the docs use, not the estate's own, so that every kind of name is
renamed. The copy starts with no .terraform folders, so each stack is initialised afresh and its
providers downloaded: set TF_PLUGIN_CACHE_DIR to keep them from one run to the next.

Standard library only, Python 3.11 or later.
"""

from __future__ import annotations

import argparse
import dataclasses
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import rebrand

ROOT = Path(__file__).resolve().parent.parent

# The names the docs use as their example.
EXAMPLE = rebrand.Brand(
    display_name="Contoso SOC",
    repository="https://github.com/contoso/contoso-soc",
    short="cso",
    loc="euw",
    location="westeurope",
    owners="@contoso/soc-engineering",
)


def copy(root: Path, target: Path) -> int:
    """Copy the repository's own files to target, as a repository of its own. Returns how many."""
    names = rebrand.own_files(root)
    for name in names:
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, destination)
    # Every file is staged, so a recipe that asks git for the files (the dash check, the rename
    # itself) sees in the copy what it sees in a clone. Nothing is committed.
    subprocess.run(["git", "-C", str(target), "init", "--quiet"], check=True)
    subprocess.run(["git", "-C", str(target), "add", "--all"], check=True)
    return len(names)


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    command = ["just", "ci"]
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]

    current = rebrand.Brand.load(root / rebrand.BRAND_FILE)
    parser = argparse.ArgumentParser(
        prog="just rebrand-check",
        description="Rename a copy of the estate and run its checks there. The repository itself is never changed.",
        epilog="After --, the command to run in the renamed copy in place of `just ci`.",
    )
    for field in dataclasses.fields(rebrand.Brand):
        parser.add_argument(
            f"--{field.name.replace('_', '-')}",
            default=getattr(EXAMPLE, field.name),
            help=f"as for just rebrand (now {getattr(current, field.name)}; here {getattr(EXAMPLE, field.name)} unless given)",
        )
    parser.add_argument("--keep", action="store_true", help="leave the renamed copy where it is, and say where")
    args = parser.parse_args(argv)
    if not command:
        parser.error("give the command to run after --")

    new = rebrand.Brand(**{field.name: getattr(args, field.name) for field in dataclasses.fields(rebrand.Brand)})
    if new == current:
        print("Those are the names the estate has now, so a copy would prove nothing. Give other names.", file=sys.stderr)
        return 2

    work = Path(tempfile.mkdtemp(prefix="rebrand-check-"))
    # The copy's folder is named as a clone of the renamed repository would be.
    estate = work / (new.repository_name or "estate")
    try:
        count = copy(root, estate)
        print(f"Copied {count} files to {estate}.", flush=True)
        renamed = subprocess.run(
            [
                sys.executable, "scripts/rebrand.py",
                *(item for field in dataclasses.fields(rebrand.Brand)
                  for item in (f"--{field.name.replace('_', '-')}", getattr(new, field.name))),
            ],
            cwd=estate, check=False,
        )
        if renamed.returncode != 0:
            print("The rename failed on the copy, so nothing was checked.", file=sys.stderr)
            return renamed.returncode
        print(f"Running `{shlex.join(command)}` in the renamed copy.", flush=True)
        try:
            checked = subprocess.run(command, cwd=estate, check=False)
        except OSError as error:
            print(f"Could not run `{shlex.join(command)}`: {error}", file=sys.stderr)
            return 2
        if checked.returncode == 0:
            print(f"The estate passes `{shlex.join(command)}` as {new.short}-{new.loc} in {new.location}.")
        else:
            print(f"`{shlex.join(command)}` failed in the renamed copy: see above.", file=sys.stderr)
        return checked.returncode
    finally:
        if args.keep:
            print(f"The renamed copy is left at {estate}.")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
