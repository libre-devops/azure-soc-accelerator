# A reference Security Operations Centre on Microsoft Sentinel, as Terraform stacks. Run `just` to
# list the recipes, and `just tools` to see which of the tools they need are on this machine.
#
# The checks need bash, Python 3, Node.js 22 or later, Terraform (through tfenv or tenv, or the
# version .terraform-version names on PATH), tflint, trivy, gitleaks, ldo-go and uv (for the unified
# RBAC tool). None of them signs in to Azure: each stack is initialised without its backend, and
# nothing is planned or applied.
# They walk stacks/*/, each stack's prerequisites/ and modules/*/, so a new stack or module needs no
# change here.
#
# plan, apply and destroy change the estate. They need PowerShell 7, the LibreDevOpsHelpers module
# (`just update-ldo-pwsh`) and the Azure CLI, signed in. The "prove it" recipes work in a deployed
# environment as the Azure CLI's account: e2e, incident-raise and incident-close raise or close
# incidents, and so real tickets; rehearse turns a rehearsal rule on and off, and its incident
# raises a real ticket; suite does all of that at once, and with the ticket system's sign-in reads
# and closes its own test tickets there; incident-delete deletes a test incident; incident-trace
# and query only read. The servicenow recipes reach the ServiceNow instance.

set shell := ["bash", "-euo", "pipefail", "-c"]

# The Terraform every recipe runs. tfenv and tenv both switch to the version this names.
export TFENV_TERRAFORM_VERSION := trim(read(justfile_directory() / ".terraform-version"))

# The rules tflint applies inside every stack, by absolute path so they hold under --chdir.
tflint_config := justfile_directory() / ".tflint.hcl"

# The ldo-go the Logic App recipes run: the one on PATH, or another build with `just ldo_go=<path> gate`.
ldo_go := "ldo-go"

# The environment plan, apply and destroy work in, which is the Terraform workspace. TF_WORKSPACE
# sets it, or `just workspace=tst plan`.
workspace := env_var_or_default("TF_WORKSPACE", "dev")

# The SOAR an environment has: a folder stacks/soar-<name>, named without its "soar-". SOC_SOAR sets
# it, or `just soar=jira plan`.
soar := env_var_or_default("SOC_SOAR", "servicenow-oidc")

# What every state key starts with, the same as deploy.yml and destroy.yml give the action.
state_key_prefix := "azure-soc-accelerator"

# draw.io's own exporter, packaged to run with no screen, pinned by digest. Renovate moves it.
# renovate: datasource=docker depName=docker.io/rlespinasse/drawio-export
drawio_export := "docker.io/rlespinasse/drawio-export:v4.60.0@sha256:2c133c2bbb42ba97fb3c8aca83fd62be3927fef8c7caeba2673d4092b7f6c578"

# What runs the exporter: podman, or docker with CONTAINER_ENGINE=docker or `just container=docker diagrams`.
container := env_var_or_default("CONTAINER_ENGINE", "podman")

alias validate := check
alias brand := rebrand

# List the recipes.
default:
    @just --list --unsorted

# Which of the tools the recipes need are on this machine, and at what version.
[group('start here')]
tools:
    @for tool in bash python3 node terraform tflint trivy gitleaks "{{ ldo_go }}" uv pwsh az jq "{{ container }}"; do \
      if command -v "$tool" > /dev/null 2>&1; then \
        case "$tool" in \
          terraform) version="$(terraform version 2>&1 || true)" ;; \
          gitleaks) version="$(gitleaks version 2>&1 || true)" ;; \
          az) version="$(az version --query '"azure-cli"' --output tsv 2> /dev/null || echo present)" ;; \
          *) version="$("$tool" --version 2>&1 || true)" ;; \
        esac; \
        printf '  %-10s %s\n' "$(basename "$tool")" "${version%%$'\n'*}"; \
      else \
        printf '  %-10s %s\n' "$(basename "$tool")" "NOT FOUND"; \
      fi; \
    done
    @echo "Terraform ${TFENV_TERRAFORM_VERSION} is the version .terraform-version names."

# The stacks, and the order `all` takes them in for a plan or an apply, and for a destroy.
[group('start here')]
stacks:
    @echo "Numbered stacks, which every environment has, in order:"
    @for d in stacks/[0-9]*/; do d="${d%/}"; d="${d#stacks/}"; printf '  %-28s stack=%s\n' "$d" "${d#*-}"; done
    @echo "SOAR stacks, of which an environment has one (now soar={{ soar }}):"
    @for d in stacks/soar-*/; do d="${d%/}"; d="${d#stacks/}"; printf '  %-28s soar=%s\n' "$d" "${d#soar-}"; done
    @echo "all, for a plan or an apply: platform, content, soar-{{ soar }}, observability"
    @echo "all, for a destroy:          observability, soar-{{ soar }}, content, platform"
    @echo "SOAR prerequisites, applied by name once before the SOAR and destroyed after it (stack=prerequisites):"
    @for d in stacks/soar-*/prerequisites/; do [ -d "$d" ] || continue; d="${d%/prerequisites/}"; d="${d#stacks/}"; printf '  %-36s soar=%s\n' "$d/prerequisites" "${d#soar-}"; done
    @echo "Stacks all never takes, applied only by name, and their prerequisites (stack=<name>-prerequisites):"
    @echo "  urbac                                stack=urbac, once per tenant: stacks/urbac/README.md"
    @echo "  urbac/prerequisites                  stack=urbac-prerequisites"

# Every stack and module formatted, initialised without its backend, and valid.
[group('check')]
check: _terraform-version
    terraform fmt -check -recursive stacks modules
    failed=""; \
    for d in stacks/*/ stacks/*/prerequisites/ modules/*/; do \
      compgen -G "${d}*.tf" > /dev/null || continue; \
      echo "== ${d%/}"; \
      { terraform -chdir="$d" init -backend=false -input=false > /dev/null \
        && terraform -chdir="$d" validate; } || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# Format every stack and module.
[group('check')]
fmt: _terraform-version
    terraform fmt -recursive stacks modules

# Initialise every stack and module without its backend: the providers and modules the other recipes read.
[group('check')]
init: _terraform-version
    failed=""; \
    for d in stacks/*/ stacks/*/prerequisites/ modules/*/; do \
      compgen -G "${d}*.tf" > /dev/null || continue; \
      echo "== ${d%/}"; \
      terraform -chdir="$d" init -backend=false -input=false > /dev/null || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# tflint in every stack and module, with the azurerm ruleset and Terraform's recommended rules.
[group('check')]
lint: init
    tflint --init --config "{{ tflint_config }}"
    failed=""; \
    for d in stacks/*/ stacks/*/prerequisites/ modules/*/; do \
      compgen -G "${d}*.tf" > /dev/null || continue; \
      echo "== ${d%/}"; \
      tflint --chdir="$d" --config="{{ tflint_config }}" || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# trivy's misconfiguration checks over the whole repository, then the Jira app's dependencies (the TypeScript compiler and the other development packages included) and the unified RBAC tool's against known vulnerabilities: a HIGH or CRITICAL finding fails, bar those .trivyignore.yaml lists with a reason.
[group('check')]
scan: init
    trivy config --ignorefile .trivyignore.yaml --severity HIGH,CRITICAL --exit-code 1 .
    trivy fs --scanners vuln --include-dev-deps --severity HIGH,CRITICAL --exit-code 1 apps/jira
    trivy fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 stacks/urbac/tool

# Render every Logic App definition from its template into build/definitions, with made-up values and no Azure sign-in.
[group('check')]
render: _terraform-version
    python3 scripts/render_definitions.py

# The rendered definitions checked offline against what Azure rejects or what fails once it runs (a warning fails too), then run through the scenario tests: once as Consumption hosts them, and twice as Logic App Standard does, for each way one app calls another (a signed callback URL, and a Microsoft Entra ID token).
[group('check')]
gate: _terraform-version
    python3 scripts/render_definitions.py --check --ldo-go "{{ ldo_go }}"
    python3 tests/definitions/scenarios.py --ldo-go "{{ ldo_go }}"
    python3 tests/definitions/scenarios.py --ldo-go "{{ ldo_go }}" --hosting standard
    python3 tests/definitions/scenarios.py --ldo-go "{{ ldo_go }}" --hosting standard-entra

# terraform test in every stack and module that has tests.
[group('check')]
test: init
    failed=""; \
    for d in stacks/*/ stacks/*/prerequisites/ modules/*/; do \
      compgen -G "${d}tests/*.tftest.hcl" > /dev/null || compgen -G "${d}*.tftest.hcl" > /dev/null || continue; \
      echo "== ${d%/}"; \
      terraform -chdir="$d" test || failed="$failed ${d%/}"; \
    done; \
    [ -z "$failed" ] || { echo "Failed:$failed" >&2; exit 1; }

# The scripts' own tests, against a stand-in on this machine: no ServiceNow instance and no sign-in.
[group('check')]
test-scripts:
    python3 -m unittest discover -s tests/scripts

# The Jira app's own tests, against stand-ins for Microsoft Entra ID's keys and for Jira. It installs the packages package-lock.json names (no install script is run), compiles the TypeScript, which fails on a type error, and runs the tests. Only the npm registry is reached.
[group('check')]
test-app:
    cd apps/jira && npm ci --ignore-scripts --no-audit --no-fund && npm test

# Bundles the Jira app the way `forge deploy` does, with the installed Forge CLI's own bundler and TypeScript, then calls the bundled function once. It fails on what a deploy would refuse (a type error, an import the bundler cannot resolve), without a sign-in and without uploading anything. It needs the Forge CLI on the PATH, or the folder of its package in FORGE_CLI, so `just ci` does not run it.
[group('check')]
bundle-app:
    cd apps/jira && npm ci --ignore-scripts --no-audit --no-fund && node ../../scripts/forge_bundle.mjs

# PSScriptAnalyzer over the PowerShell scripts: an error or a warning fails.
[group('check')]
pwsh-analyze:
    pwsh -NoProfile -Command "if (-not (Get-Module -ListAvailable PSScriptAnalyzer)) { Install-Module PSScriptAnalyzer -Scope CurrentUser -Force }; \$found = Get-ChildItem -Path scripts -Filter *.ps1 -File | ForEach-Object { Invoke-ScriptAnalyzer -Path \$_.FullName -Severity Error,Warning }; if (\$found) { \$found | Format-Table -AutoSize | Out-String | Write-Host; exit 1 }; 'PSScriptAnalyzer: clean'"

# gitleaks over the working tree, uncommitted changes included. CI scans every commit as well.
[group('check')]
secrets:
    gitleaks dir --config .gitleaks.toml --redact --verbose .

# No en dash or em dash in any file: the house style writes a comma, a colon or brackets instead.
[group('check')]
dashes:
    @if git grep -nI -e "$(printf '\342\200\223')" -e "$(printf '\342\200\224')" -- .; then \
      echo "Above: an en dash or em dash. Rewrite it with a comma, a colon or brackets." >&2; exit 1; \
    fi
    @echo "dashes: none"

# Every relative Markdown link points at a file that exists, and every anchor at a heading. test-scripts runs it too.
[group('check')]
links:
    python3 scripts/check_links.py

# Everything CI checks, and the tests.
[group('check')]
ci: check lint scan gate test test-scripts test-app urbac-lint urbac-test pwsh-analyze secrets dashes links

# Every name is a parameter; `just rebrand --help` lists them. Without --dry-run it rewrites the
# code, the tests and the docs, and brand.toml with them. Run `just ci` afterwards.
[doc('Rename the estate for another organisation, e.g. just rebrand --short cso --loc euw --location westeurope --dry-run')]
[group('make it yours')]
[positional-arguments]
rebrand *args:
    python3 scripts/rebrand.py "$@"

# A test that writes a resource name out by hand passes under today's names and fails for whoever renames the estate. This copies the repository's own files to a temporary folder, renames the copy and runs `just ci` there, and changes nothing here. Names as for rebrand, the docs' example names unless given; after --, another command than `just ci`; --keep leaves the copy.
[doc('Prove the estate passes its checks under other names, on a copy, e.g. just rebrand-check --short cso --loc euw --location westeurope')]
[group('make it yours')]
[positional-arguments]
rebrand-check *args:
    python3 scripts/rebrand_check.py "$@"

# Export every page of each diagram (the repository's in docs/diagrams, and each stack's in stacks/<stack>/docs/diagrams) as an SVG GitHub shows, into the export folder beside it, with the diagram embedded so draw.io still opens it. Edit a .drawio in draw.io, then run this.
[group('make it yours')]
diagrams:
    for dir in docs/diagrams stacks/*/docs/diagrams; do \
      [ -d "$dir" ] || continue; \
      {{ container }} run --rm -v "{{ justfile_directory() }}/$dir:/data:Z" -w /data {{ drawio_export }} --format svg --output export --embed-diagram --embed-svg-images --embed-svg-fonts false --border 10 . || exit 1; \
    done

# Remove what the recipes and Terraform leave behind: .terraform folders, plan files, rendered definitions, Python caches, the unified RBAC tool's environment, and the Jira app's installed packages and compiled tests. State and lock files are kept.
[group('make it yours')]
clean:
    find . -path ./.git -prune -o -type d \( -name .terraform -o -name __pycache__ \) -prune -exec rm -rf {} +
    rm -rf stacks/urbac/tool/.venv
    rm -rf apps/jira/node_modules apps/jira/.build
    find . -path ./.git -prune -o -type f \( -name 'tfplan*' -o -name '*.tfplan' \) -exec rm -f {} +
    rm -rf build

# The Defender unified RBAC stack's own recipes, run in stacks/urbac by its justfile, which says more.
# They need uv. Only urbac-diff and urbac-discover reach a tenant, and both only read.
urbac := quote(just_executable()) + " --justfile stacks/urbac/justfile --working-directory stacks/urbac"

# ruff over the tool, then the role model and the permission catalogue against the twelve rules and each other.
[group('unified rbac')]
urbac-lint:
    {{ urbac }} lint

# The unified RBAC tool's tests: no tenant and no network.
[group('unified rbac')]
urbac-test:
    {{ urbac }} test

# Write stacks/urbac/docs/role-matrix.md and the role table in the stack's README from the role model. --xlsx <file> also writes a workbook, relative to stacks/urbac, never committed.
[group('unified rbac')]
[positional-arguments]
urbac-matrix *args:
    {{ urbac }} matrix "$@"

# Compare the tenant's unified RBAC roles and assignments with the model, reading only. Needs a Graph token that may read them: stacks/urbac/README.md.
[doc('Compare the tenant with the role model. Example: just urbac-diff --roles XDR-SOC-Reader,XDR-Auditor')]
[group('unified rbac')]
[positional-arguments]
urbac-diff *args:
    {{ urbac }} diff "$@"

# Read the urbac-discover roles made by hand in the portal and propose catalogue entries; --write records them as confirmed today.
[group('unified rbac')]
[positional-arguments]
urbac-discover *args:
    {{ urbac }} discover "$@"

# Install LibreDevOpsHelpers, the PowerShell module plan, apply and destroy run, or update it to the newest on the PowerShell Gallery.
[group('deploy')]
update-ldo-pwsh:
    pwsh -NoProfile -Command "if (Get-Module -ListAvailable LibreDevOpsHelpers) { Update-Module LibreDevOpsHelpers -Force } else { Install-Module LibreDevOpsHelpers -Scope CurrentUser -Force -AllowClobber }; (Get-Module -ListAvailable LibreDevOpsHelpers | Sort-Object Version -Descending | Select-Object -First 1).Version.ToString()"

# Run once per tenant, before the first SOAR apply, by someone signed in to the Azure CLI as a Cloud
# Application Administrator or Application Administrator. Safe to run again: when the service
# principal is already there it says so and changes nothing. docs/defender.md says why it is needed.
[doc("Add Microsoft's UnifiedActions service principal to the signed-in tenant, if it is missing")]
[group('deploy')]
defender-unified-actions:
    bash scripts/defender_unified_actions.sh

# Run after the SOAR stack is applied. It looks the tenant, the audience and the ticket identity up in
# Azure, signs in to the instance as an administrator, and writes the trust, the identity's user and
# its role. Other arguments go to scripts/servicenow_setup.py. docs/servicenow.md, step 3.
[doc('Set the ServiceNow instance up to accept the ticket identity. Example: just servicenow-setup --dry-run')]
[group('servicenow')]
[positional-arguments]
servicenow-setup *args:
    bash scripts/servicenow.sh setup "{{ workspace }}" "$@"

# Reads the instance and changes nothing. docs/servicenow.md, step 4.
[doc('List the state and severity values the ServiceNow table takes. Example: just servicenow-choices incident')]
[group('servicenow')]
servicenow-choices table="sn_si_incident":
    python3 scripts/servicenow_setup.py --show-choices --table "{{ table }}"

# Reads the instance and changes nothing. With the ticket identity found in Azure, it says whether
# that identity raised the ticket. More than one ticket for one correlation id fails. docs/servicenow.md, step 5.
[doc('Show a ticket, by its number or the correlation id it was raised under. Example: just servicenow-ticket SIR0010001')]
[group('servicenow')]
servicenow-ticket ticket:
    bash scripts/servicenow.sh ticket "{{ workspace }}" "{{ ticket }}"

# Each build of the SOAR stack makes a new ticket identity, and each destroy leaves the user setup
# made for it behind. This finds those users, asks Microsoft Entra ID which identities are gone, and
# deactivates their users (--delete deletes them; --dry-run changes nothing). This environment's
# identity is always kept. docs/servicenow.md, Teardown.
[doc('Deactivate the ServiceNow users left behind by ticket identities that are gone. Example: just servicenow-teardown --dry-run')]
[group('servicenow')]
[positional-arguments]
servicenow-teardown *args:
    bash scripts/servicenow.sh teardown "{{ workspace }}" "$@"

# stack is all, platform, content, observability, soar (the SOAR `soar` names) or prerequisites
# (what that SOAR needs before its first apply: for ServiceNow, the app registration ServiceNow
# accepts tokens for, applied by someone who may create one). urbac, the Defender unified RBAC
# roles, and urbac-prerequisites, the identity it runs as, are taken only by name, never by all.
# Changes nothing in the estate: it opens the state account's firewall to this machine for the
# run, and shuts it.
[doc('Plan a stack, or all of them in order, against the remote state. Example: just plan platform')]
[group('deploy')]
plan stack="all": (_stack "plan" stack)

# The plan is shown, then applied without a second question.
[doc('Plan and apply a stack, or all of them in order. Example: just soar=jira apply soar')]
[group('deploy')]
apply stack="all": (_stack "apply" stack)

# The plan is shown, then applied without a second question. `all` takes the dashboard and alerts first and the platform last.
[doc('Plan and destroy a stack, or all of them in reverse. Example: just workspace=tst destroy all')]
[group('deploy')]
destroy stack="all": (_stack "destroy" stack)

# Raises a test incident, waits for its ticket, closes the incident, waits for the ticket to close,
# then waits for the rows in SocIncidents_CL that record both. It raises and closes a real ticket in
# the ticket system the SOAR uses. Exits 1 if a step fails or does not happen in time.
# --responder <key> sends the test incident to one responder. scripts/soc_live.py.
[doc('Prove the SOAR end to end in the environment. Example: just e2e --responder identity')]
[group('prove it')]
[positional-arguments]
e2e *args:
    python3 scripts/soc_live.py --environment "{{ workspace }}" e2e "$@"

# Has the health action group send its test alert to the intake Logic App, which raises a real
# ticket, and waits for it; then sends intake the same alert resolved and waits for intake's note on
# the ticket, which it leaves open for a person to close. Only intake is sent the test alert, not the
# action group's email addresses.
[doc('Prove intake end to end with a test alert from the health action group. Example: just alert-e2e')]
[group('prove it')]
[positional-arguments]
alert-e2e *args:
    python3 scripts/soc_live.py --environment "{{ workspace }}" alert "$@"

# Turns on the rehearsal rule 02-content keeps for a responder (its rehearsal_rules), which raises a
# made-up alert carrying the kinds of entity that responder reads. Waits for the incident and its
# ticket, checks the incident went to that responder, waits for the rule's next alert to join it and
# for the ticket to be told, turns the rule off again, and closes the incident, which closes the
# ticket. `all` rehearses every responder the workspace has a rule for, at the same time. Each
# rehearsal raises and closes one real ticket, and takes about twenty minutes. --one-alert does not
# wait for the second alert; --keep-open leaves the incident and its ticket open.
[doc('Run a responder end to end with an incident Sentinel raises itself. Example: just rehearse endpoint')]
[group('prove it')]
[positional-arguments]
rehearse *args:
    python3 scripts/soc_live.py --environment "{{ workspace }}" rehearse "$@"

# Runs every behaviour the SOAR has against the environment, each on a test incident of its own and
# all at the same time: a ticket opens and closes, an incident with no description, a confidential
# incident, each responder by its route label, a change of severity and of owner, a reopened
# incident, a ticket closed by hand, a close the ticket system holds, a deleted incident, the
# dispatcher run twice, an alert through intake, and each rehearsal rule the workspace has. A whole
# run takes about forty minutes and raises about twenty-five real tickets, closed again. --list
# names the scenarios; --only and --skip choose among them. With the ticket system's administrator
# sign-in in the environment (SERVICENOW_INSTANCE_URL and SERVICENOW_PASSWORD, or JIRA_SITE_URL,
# JIRA_EMAIL and JIRA_API_TOKEN) each ticket is read in the ticket system as well, and the two
# scenarios that act there are run. scripts/soc_suite.py.
[doc('Prove everything a deployed SOAR does, against its real ticket system. Example: just suite --only severity reopen')]
[group('prove it')]
[positional-arguments]
suite *args:
    python3 scripts/soc_suite.py --environment "{{ workspace }}" "$@"

# Creates an incident in the environment's Sentinel workspace, which raises a real ticket, and
# follows it until the ticket is open. --responder <key> and --severity <level> as for e2e.
# --title and --description set its text, to see how a ticket system takes awkward text, and
# --no-description raises it with none, as some incidents have none.
[doc('Raise a test incident and wait for its ticket. Example: just incident-raise --severity Medium')]
[group('prove it')]
[positional-arguments]
incident-raise *args:
    python3 scripts/soc_live.py --environment "{{ workspace }}" raise --wait "$@"

# Closes an incident, which closes its ticket, and follows it until the ticket is closed. The row
# in SocIncidents_CL is what shows it: the recipe fails when the ticket system held the close, and
# returns at once for an incident that has no ticket.
# --classification, --reason and --comment set how it is closed (BenignPositive by default).
[doc('Close an incident and wait for its ticket to close. Example: just incident-close 42')]
[group('prove it')]
[positional-arguments]
incident-close number *args:
    python3 scripts/soc_live.py --environment "{{ workspace }}" close --wait "$@"

# Deletes a test incident (one whose title starts "End-to-end test", and no other), to see what is
# done about an incident Sentinel no longer has: the sweep and watch leave it alone, and its ticket
# stays as it was, for a person to close. Sentinel does not bring a deleted incident back.
[doc('Delete a test incident, as someone deleting an incident in Sentinel would. Example: just incident-delete 42')]
[group('prove it')]
incident-delete number:
    python3 scripts/soc_live.py --environment "{{ workspace }}" delete "{{ number }}"

# Reads only: the incident, every Logic App run that carried its correlation id, its comments and
# its rows in SocIncidents_CL. The first place to look when a ticket did not appear.
[doc('Show what happened to an incident. Example: just incident-trace 42')]
[group('prove it')]
incident-trace number:
    python3 scripts/soc_live.py --environment "{{ workspace }}" trace "{{ number }}"

# Reads run history, and writes to build/payloads, which git ignores. Only a test incident is read
# (a rehearsal's, or one the tests raised), since its accounts and hosts are made up. Every id, name
# and address of the deployment is replaced before anything is written, and nothing is written if
# something of yours is still there. --alert <correlation id> saves what intake was sent for an
# alert. Copy what you want into tests/definitions/payloads and give it a scenario.
[doc("Save what the Logic Apps were called with for a test incident, for the scenario tests. Example: just payload-save 42")]
[group('prove it')]
[positional-arguments]
payload-save *args:
    python3 scripts/soc_payloads.py --environment "{{ workspace }}" "$@"

# Reads only. Run on an analytics rule's query file, it shows what the rule would raise if it ran
# now. --timespan PT2H limits the query to a window.
[doc('Run a KQL file in the environment workspace. Example: just query stacks/02-content/rules/unapproved-role-assignment.kql')]
[group('prove it')]
[positional-arguments]
query file *args:
    python3 scripts/soc_live.py --environment "{{ workspace }}" query "$@"

# Reads nothing from the workspace and writes nothing: the two tables each query reads are replaced
# by made-up rows, and the workspace only lends its query engine. scripts/query_cases.py holds the
# cases, for the sweep's query, watch's, the alert's for an incident with no ticket, and the
# dashboard's for a close a ticket system is holding and for the incidents left without a ticket by
# design. Run it after any change to one of them: modules/soar/workflows/queries/sweep.kql and
# watch.kql, and incidents-without-ticket.kql, held-closes.kql and skipped-by-design.kql in
# stacks/03-observability/queries. Pass --only sweep, watch, no-ticket, held or skipped for one of
# them, and --print to see the queries it would run.
#
# With --demo nothing has to be deployed and nobody has to be signed in: the queries run in
# Microsoft's public demonstration workspace, which answers anyone with the key Microsoft publishes
# for it. It is sent the queries and their made-up rows, and nothing of the environment's.
[doc("Prove the queries that read an incident's state on made-up incidents, in the environment workspace's own query engine, or with --demo in Microsoft's public one. Example: just query-cases --demo --only sweep")]
[group('prove it')]
[positional-arguments]
query-cases *args:
    python3 scripts/query_cases.py --environment "{{ workspace }}" "$@"

# Stop when the Terraform on PATH is not the one .terraform-version names.
_terraform-version:
    @terraform version -json | grep "\"terraform_version\": \"${TFENV_TERRAFORM_VERSION}\"" > /dev/null \
      || { echo "Terraform ${TFENV_TERRAFORM_VERSION} is needed (.terraform-version): install it, or use tfenv or tenv." >&2; exit 1; }

# One Terraform operation over one stack or all of them, through LibreDevOpsHelpers, as the
# libre-devops/terraform-azure action does it in deploy.yml: the same checks, the same state keys.
# SOC_PRINT_ONLY=1 prints the stacks in the order they would be taken, and stops there.
_stack operation stack:
    pwsh -NoProfile -File scripts/Invoke-SocStack.ps1 -Operation "{{ operation }}" -Stack "{{ stack }}" -Workspace "{{ workspace }}" -Soar "{{ soar }}" -StateKeyPrefix "{{ state_key_prefix }}" -LdoGo "{{ ldo_go }}" ${SOC_PRINT_ONLY:+-PrintOnly}
