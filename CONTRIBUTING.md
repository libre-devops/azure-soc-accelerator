# Contributing to Libre DevOps repositories

Your contributions mean a lot to us, and we welcome the community at every opportunity, whether
you are reporting an issue, reviewing code, proposing a fix, suggesting a feature, or interested
in becoming a maintainer.

## Development happens on GitHub

We use GitHub to host the code, track issues and feature requests, and review pull requests.
The most effective way to propose a change is a pull request following the
[GitHub flow](https://docs.github.com/en/get-started/using-github/github-flow).

## Workflow

1. Fork the repository and branch from `main`.
2. Make your change, keeping it consistent with the
   [Libre DevOps standards](https://libredevops.org/docs/documents): the
   [Terraform standard](https://libredevops.org/docs/documents/terraform-standards/) and the
   [Azure naming convention](https://libredevops.org/docs/documents/azure-naming-convention/).
3. Build from the published Libre DevOps modules, referenced by their registry source with a
   pessimistic pin. If a module is missing or lacks what you need, open an issue instead of
   declaring the resource directly.
4. Keep each stack self-contained. A stack reads a value from another stack only in its own
   `upstream.tf`. Code that every SOAR stack shares lives in `modules/soar`. A SOAR stack itself
   only looks up the platform, sets names and passes its ticket system's settings to the module.
5. Run `just ci`. It runs everything CI runs, plus the tests: the format and validate checks on
   every stack and module, tflint, trivy, the Logic App definition check
   ([ldo-go](https://github.com/libre-devops/ldo-go-cli)), the Terraform tests, the scripts' tests,
   the Jira app's tests, PSScriptAnalyzer and the secret scan.
6. Keep the estate renameable. `just rebrand` rewrites every resource name that is written out in
   full (`rg-<short>-<loc>-dev-001`) and the defaults of the `short` and `loc` variables, but not a
   code that appears on its own. A test that passes the codes to something and hard-codes the name
   it expects back is therefore renamed on one side only, and fails for anyone who renames the
   estate. Build the expected name from the same codes instead. `just rebrand-check` runs every
   check on a renamed copy, and CI runs the tests on a renamed copy too.
7. Commit each stack's and module's `.terraform.lock.hcl` with any change to its providers.

## Keep it secret free

Do not commit a secret, password, key, subscription id, tenant id or object id to this repository,
whether in a file, a default, an example or a comment. The workflows sign in with OIDC, and the
Logic Apps with managed identities. `just secrets` and CI scan for secrets, but they cannot detect
an id, so check your change yourself.

## Pull requests

- Keep changes focused and the history readable, with one concern per pull request.
- Fill in the pull request template, including how the change was checked.
- Ensure CI is green before review. The code owners in [CODEOWNERS](.github/CODEOWNERS) review
  every change.

## Reporting issues

Open an issue that describes what you saw, what you expected and the stack it concerns. Include
the relevant versions: Terraform, the providers, the module, and ldo-go. Remove any name or id from
your own estate first. Report a vulnerability through [SECURITY.md](SECURITY.md), not in an issue.

## Licence

By contributing, you agree that your contributions are licensed under the
[MIT License](./LICENSE).
