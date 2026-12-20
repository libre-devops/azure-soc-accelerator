# A reference Security Operations Centre on Microsoft Sentinel, as Terraform stacks. Run `just` to
# list the recipes.
#
# Needs bash, Python 3, Node.js 22 or later, Terraform (through tfenv or tenv, or the version
# .terraform-version names on PATH), tflint, trivy, gitleaks and ldo-go. Nothing here signs in to
# Azure: each stack is initialised without its backend, and nothing plans or applies. The recipes
# that work stack by stack walk stacks/*/, so a new stack needs no change here.

set shell := ["bash", "-euo", "pipefail", "-c"]

# The Terraform every recipe runs. tfenv and tenv both switch to the version this names.
export TFENV_TERRAFORM_VERSION := trim(read(justfile_directory() / ".terraform-version"))

# The rules tflint applies inside every stack, by absolute path so they hold under --chdir.
tflint_config := justfile_directory() / ".tflint.hcl"

# The ldo-go the Logic App recipes run: the one on PATH, or another build with `just ldo_go=<path> gate`.
ldo_go := "ldo-go"

# List the recipes.
default:
    @just --list --unsorted

# Every stack formatted, initialised without its backend, and valid.
check: _terraform-version
    terraform fmt -check -recursive stacks
    failed=""; \
    for d in stacks/*/; do \
      compgen -G "${d}*.tf" > /dev/null || continue; \
      echo "== ${d%/}"; \
      { terraform -chdir="$d" init -backend=false -input=false > /dev/null \
        && terraform -chdir="$d" validate; } || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# Format every stack.
fmt: _terraform-version
    terraform fmt -recursive stacks

# Initialise every stack without its backend: the providers and modules the other recipes read.
init: _terraform-version
    failed=""; \
    for d in stacks/*/; do \
      compgen -G "${d}*.tf" > /dev/null || continue; \
      echo "== ${d%/}"; \
      terraform -chdir="$d" init -backend=false -input=false > /dev/null || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# tflint in every stack, with the azurerm ruleset and Terraform's recommended rules.
lint: init
    tflint --init --config "{{ tflint_config }}"
    failed=""; \
    for d in stacks/*/; do \
      compgen -G "${d}*.tf" > /dev/null || continue; \
      echo "== ${d%/}"; \
      tflint --chdir="$d" --config="{{ tflint_config }}" || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# trivy's misconfiguration checks over the whole repository, then the Jira app's dependencies against known vulnerabilities: a HIGH or CRITICAL finding fails, bar those .trivyignore.yaml lists with a reason.
scan: init
    trivy config --ignorefile .trivyignore.yaml --severity HIGH,CRITICAL --exit-code 1 .
    trivy fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 apps/jira

# Render every Logic App definition from its template into build/definitions, with made-up values and no Azure sign-in.
render: _terraform-version
    python3 scripts/render_definitions.py

# The rendered definitions checked offline against what Azure rejects or what fails once it runs (a warning fails too), then run through the scenario tests.
gate: _terraform-version
    python3 scripts/render_definitions.py --check --ldo-go "{{ ldo_go }}"
    python3 tests/definitions/scenarios.py --ldo-go "{{ ldo_go }}"

# terraform test in every stack that has tests.
test: init
    failed=""; \
    for d in stacks/*/; do \
      compgen -G "${d}tests/*.tftest.hcl" > /dev/null || compgen -G "${d}*.tftest.hcl" > /dev/null || continue; \
      echo "== ${d%/}"; \
      terraform -chdir="$d" test || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# The scripts' own tests, against a stand-in on this machine: no ServiceNow instance and no sign-in.
test-scripts:
    python3 -m unittest discover -s tests/scripts

# The Jira app's own tests, against stand-ins for Microsoft Entra ID's keys and for Jira: nothing to install and nothing reached.
test-app:
    cd apps/jira && node --test "test/*.test.js"

# gitleaks over the working tree, uncommitted changes included. CI scans every commit as well.
secrets:
    gitleaks dir --config .gitleaks.toml --redact --verbose .

# Everything CI checks, and the tests.
ci: check lint scan gate test test-scripts test-app secrets

# Stop when the Terraform on PATH is not the one .terraform-version names.
_terraform-version:
    @terraform version -json | grep "\"terraform_version\": \"${TFENV_TERRAFORM_VERSION}\"" > /dev/null \
      || { echo "Terraform ${TFENV_TERRAFORM_VERSION} is needed (.terraform-version): install it, or use tfenv or tenv." >&2; exit 1; }
