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
3. Build from the published Libre DevOps modules, by their registry source with a pessimistic pin.
   If a module is missing or lacks what you need, open an issue rather than adding the resource by
   hand.
4. Keep each stack to itself: a value one stack takes from another is read in that stack's
   `upstream.tf` and nowhere else. What every SOAR stack shares lives in `modules/soar`, and a SOAR
   stack only finds the platform, names things and passes its ticket system's settings on.
5. Run `just ci`, which runs everything CI does, and the tests: the format and validate checks on
   every stack and module, tflint, trivy, the Logic App definition check
   ([ldo-go](https://github.com/libre-devops/ldo-go-cli)), the Terraform tests, the scripts' and
   the Jira app's tests, PSScriptAnalyzer and the secret scan.
6. Keep it renameable. `just rebrand` rewrites a resource name wherever one is written out
   (`rg-<short>-<loc>-dev-001`), and the defaults of the `short` and `loc` variables, but never a
   code on its own. So a test that hands the codes to something and writes out the name it expects
   back is renamed on one side only, and fails for whoever renames the estate: build the name it
   expects from the same codes. `just rebrand-check` runs every check on a renamed copy, and CI
   runs the tests on one.
7. Commit each stack's and module's `.terraform.lock.hcl` with any change to its providers.

## Keep it secret free

No secret, password, key, subscription id, tenant id or object id belongs in this repository, in a
file, a default, an example or a comment. The workflows sign in with OIDC, and the Logic Apps with
managed identities. `just secrets` and CI scan for secrets, but they cannot catch an id: check the
change yourself.

## Pull requests

- Keep changes focused and the history readable: one concern to a pull request.
- Fill in the pull request template, including how the change was checked.
- Ensure CI is green before review. The people in [CODEOWNERS](.github/CODEOWNERS) review every
  change.

## Reporting issues

Open an issue with what you saw and what you expected, and the stack it concerns. Include versions
where they matter: Terraform, the providers, the module, and ldo-go. Remove any name or id of your
own estate first. A vulnerability goes through [SECURITY.md](SECURITY.md), not an issue.

## Licence

By contributing, you agree that your contributions are licensed under the
[MIT License](./LICENSE).
