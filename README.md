<div align="center">

<a href="https://libredevops.org">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://libredevops.org/assets/libre-devops-white.png">
    <img alt="Libre DevOps" src="https://libredevops.org/assets/libre-devops-black.png" width="320">
  </picture>
</a>

# Azure SOC Accelerator

A reference Security Operations Centre on Microsoft Sentinel, built as small Terraform stacks from
the Libre DevOps modules. Clone it, point it at a subscription and apply it.

[![CI](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/ci.yml/badge.svg)](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/ci.yml)
[![CodeQL](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/codeql.yml/badge.svg)](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/codeql.yml)
[![Terraform 1.17.3](https://img.shields.io/badge/terraform-1.17.3-7B42BC?logo=terraform&logoColor=white)](.terraform-version)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

</div>

---

This repository is a working example of a security operations centre as code. Terraform deploys the
Microsoft Sentinel workspace, the content that raises incidents, and the automation that turns each
incident into a ticket. Each stack is small enough to read and is composed from the published Libre
DevOps modules. The Logic Apps authenticate with managed identities, so no secrets are stored.

---

## Quick start

Try it in a dev tenant first, with a free ServiceNow developer instance, so that nothing touches
production. You need:

- An Azure subscription in that tenant where you are Owner (the stacks create role assignments) and
  can create an app registration.
- A storage account for Terraform state, with a blob container, on which you have Storage Blob Data
  Contributor. State access uses your Microsoft Entra ID sign-in, so shared key access can stay
  disabled on the account.
- A [ServiceNow Personal Developer Instance](https://developer.servicenow.com) with the Security
  Incident Response plugin installed (System Definition > Plugins, without the demo data), and the
  instance's `admin` password.
- Terraform 1.17.3, [just](https://just.systems), the Azure CLI, PowerShell 7 and Python 3.
  `just tools` reports anything missing, and [Tools and recipes](#tools-and-recipes) has the full list.

Then run:

```sh
# 1. Clone the repository and check that it builds
git clone https://github.com/libre-devops/azure-soc-accelerator.git
cd azure-soc-accelerator
just tools && just check

# 2. Sign in to the dev tenant and set the state location
az login --tenant <tenant id>
az account set --subscription <subscription id>
export TFSTATE_RESOURCE_GROUP=<resource group> TFSTATE_STORAGE_ACCOUNT=<account> TFSTATE_BLOB_CONTAINER=<container>

# 3. Dev settings, kept out of the repository
export TF_VAR_workspace_daily_quota_gb=1                     # daily ingestion cap for the workspace, in GB
export TF_VAR_alert_email_addresses='["you@example.com"]'   # recipients of the SOC health alert emails
export TF_VAR_servicenow_instance_url=https://<instance>.service-now.com

# 4. Once per tenant, as a Cloud Application Administrator (docs/defender.md explains why)
just defender-unified-actions

# 5. Create the app registration ServiceNow trusts, then apply every stack in order
just apply prerequisites
export TF_VAR_servicenow_audience=<the servicenow_audience output it printed>
just apply all

# 6. As the ServiceNow admin, configure the instance to accept the ticket identity
export SERVICENOW_INSTANCE_URL="$TF_VAR_servicenow_instance_url"
read -rs SERVICENOW_PASSWORD && export SERVICENOW_PASSWORD   # the admin password, kept out of shell history
just servicenow-setup --dry-run
just servicenow-setup

# 7. Test it: a test incident opens a security incident in ServiceNow, and closing one closes the other
just e2e

# 8. Tear it down when you are done
just destroy all
just destroy prerequisites
```

Recipes run in the `dev` workspace by default. To use another, set it before the recipe, as in
`just workspace=tst apply all`.

To rebuild soon after a destroy, use another workspace or a new name
(`just rebrand --short <code>`). For well over an hour after a Sentinel workspace is deleted,
Sentinel can keep resolving its name to the deleted workspace, and a rebuild under the same name
then fails at the watchlist or the analytics rule.

[docs/servicenow.md](docs/servicenow.md) explains each ServiceNow step, what to do when one fails,
and how to remove what `just servicenow-setup` wrote. To use Jira instead, follow
[docs/jira.md](docs/jira.md) and set `soar=jira` before each recipe, as in
`just soar=jira apply all`.

## How it works

1. Microsoft Sentinel raises an incident, and an automation rule runs the `dispatcher` Logic App.
2. `dispatcher` uses the incident's resource name (a GUID) as the correlation id and reads the
   incident's row in the ledger, an Azure Storage table. It decides whether to open a ticket,
   resume a stalled claim, sync a change to the existing ticket, or do nothing. To open a ticket,
   it claims the incident by inserting its ledger row, then calls a responder, the Logic App for
   the product that raised the incident.

   The responder is the first route, in priority order, that matches one of the incident's alert
   products, or the default responder if none matches. If every product on the incident is one you
   have excluded from ticketing, the incident goes to `skipped` instead. `skipped` raises no ticket
   and records that in a comment on the incident and in the custom log table. See
   [Skipped incidents](modules/soar/README.md#skipped-incidents).
3. The responder builds the ticket in a system-neutral format and calls the Logic App for the
   ticket system in use, `ticket-servicenow` or `ticket-jira`. Only that Logic App knows about the
   ticket system. A responder can raise its tickets in a separate destination. The Microsoft
   Purview responder's tickets are confidential, for example, and belong somewhere only authorised
   staff can read them.
4. Every step writes a row to the custom log table `SocIncidents_CL` in the Sentinel workspace and
   sets the run's client tracking id to the correlation id, so the same id appears on every run,
   every row and the ticket.
5. A second automation rule runs `dispatcher` again when the incident's status, severity or owner
   changes, or when an alert is added to it. `dispatcher` looks up the ticket in the ledger and
   calls `sync`. `sync` updates the ticket with what changed, closes the ticket when the incident
   closes, and reopens it, or continues in a new ticket, when the incident needs an open ticket
   again. Only one run can hold an incident at a time, so each change is synced once.
6. A timer, the sweep, reads Sentinel's own incident records and re-runs `dispatcher` for any
   incident whose ticket is missing or out of date. This recovers an incident whose run failed,
   and retries a close that the ticket system rejected. The sweep also updates the ticket of an
   incident that someone deleted, which no other part of the SOAR can do.
7. A second timer, `watch`, re-runs `dispatcher` for each new ticket's incident about 5, 15, 35 and
   75 minutes after the ticket opened. `sync` then adds the alerts and entities that Microsoft
   Sentinel attached to the incident after the ticket opened.
8. Tickets that are not for an incident come in through `intake`, as an Azure Monitor alert from an
   action group or a request from any other caller. The ticket is raised in the destination the
   request selects by name (another ServiceNow table or Jira project), or in the default
   destination for new tickets.

| Document | Covers |
| --- | --- |
| [modules/soar](modules/soar/README.md) | The full design |
| [docs/servicenow.md](docs/servicenow.md) | Connecting a ServiceNow instance |
| [docs/jira.md](docs/jira.md) | Connecting a Jira Cloud site |
| [docs/defender.md](docs/defender.md) | The Microsoft Defender portal, and the one-off step an admin runs before the first SOAR apply |
| [docs/defender-testing.md](docs/defender-testing.md) | Raising a harmless alert in each Microsoft Defender product, and what to check afterwards |
| [docs/intake-secure-webhook.md](docs/intake-secure-webhook.md) | Switching off intake's signed URL and having the action group sign in instead |

![Libre DevOps - SOC Accelerator Diagram](docs/diagrams/export/soc-accelerator-SOC-Accelerator.svg)

## Stacks

An environment consists of the three numbered stacks and one SOAR stack.

| Stack | What it deploys |
| --- | --- |
| `stacks/01-platform` | The resource group, the Microsoft Sentinel workspace with the `SocIncidents_CL` table, the data collection endpoint and rule, the ledger storage account and table behind a firewall, and the diagnostic settings that send all logs to the Sentinel workspace |
| `stacks/02-content` | Content Hub solutions, workbooks, data connectors, analytics rules and watchlists |
| `stacks/03-observability` | A portal dashboard that pins every resource in the estate, with the Logic Apps in their own section (one row per role) and metrics for the data collection rule, the ledger and the Logic Apps. Azure Monitor alerts over `SocIncidents_CL`, the Logic App run logs and `SentinelHealth`. `all` applies this stack after the SOAR |
| `stacks/soar-servicenow-oidc` | The complete SOAR, raising its tickets in ServiceNow and signing in to it with a managed identity |
| `stacks/soar-jira` | The complete SOAR, raising its tickets in Jira Cloud through the Forge app in `apps/jira` |
| `stacks/urbac` | Microsoft Defender XDR unified RBAC. The SOC's custom roles, each assigned to one security group and scoped to the data sources the role lists. Tenant-wide and opt-in, and not included in `all`. See [Defender unified RBAC](#defender-unified-rbac) |

A SOAR stack contains the Logic Apps (the dispatcher, the product responders, skipped, the ticket
Logic App, sync, the sweep, watch and intake), the ticket identity, the role assignments, the
Sentinel connection and the automation rules. Each SOAR stack is a short call to
[modules/soar](modules/soar/README.md) with the settings for its ticket system, so the SOAR behaves
the same with either system. The SOAR stacks use the same resource names, so an environment can
have only one of them at a time.

`apps/jira` is the one component that is not Terraform. It is a small Forge app, written in
TypeScript, that runs on a Jira Cloud site and lets the Jira ticket Logic App sign in with its
managed identity.

Each stack is a Terraform root configuration with its own state. The numbered stacks are applied
in numerical order, followed by the SOAR stack. A stack looks up another stack's resources by name,
and all of those lookups are in its `upstream.tf`. The environment is the Terraform workspace
(`dev`, `tst`, `uat`, `ppd` or `prd`), and every resource name follows the
[Libre DevOps naming convention](https://libredevops.org/docs/documents/azure-naming-convention/).
In `dev`, for example, the platform's resource group is `rg-ldo-uks-dev-001` and the Sentinel
workspace is `log-ldo-uks-dev-001`.

![Libre DevOps - SOC Stacks Diagram](docs/diagrams/export/soc-accelerator-Stacks.svg)

## Defender XDR coverage

Every Microsoft Defender XDR component that raises alerts is routed to a responder. Routing matches
the product name on the incident's alerts, so the last column shows whether Microsoft documents
that name.

| Component | Responder | Product name documented by Microsoft |
| --- | --- | --- |
| Microsoft Defender for Endpoint | `endpoint` | Yes |
| Microsoft Defender for IoT | `endpoint` | Yes |
| Microsoft Defender for Office 365 | `email` | Yes |
| Microsoft Defender for Identity | `identity` | Yes |
| Microsoft Entra ID Protection | `identity` | Yes |
| Microsoft Defender for Cloud Apps | `cloud` | Yes |
| App governance | `cloud` | No, community reports only |
| Microsoft Defender for Cloud | `cloud` | Yes |
| Microsoft Purview Data Loss Prevention | `purview`, confidential tickets | No, community reports only |
| Microsoft Purview Insider Risk Management | `purview`, confidential tickets | Yes |
| Microsoft Defender XDR's own detections | `xdr` | Yes |
| Microsoft Sentinel analytics rules | `default` | No, observed in a deployment |
| Microsoft Threat Intelligence, Microsoft Security Copilot detections, Defender for AI services, alerts from another vendor's product | `default` | No name published |

An incident no route matches goes to the default responder, so it still gets a ticket. To stop
raising tickets for a product, add its name to `skipped.products`: an incident is skipped only when
every one of its products is listed. Before relying on the `purview` route, read the two Microsoft
behaviours that can keep data loss prevention and insider risk incidents from arriving.
[The module's README](modules/soar/README.md#defender-xdr-coverage) has the
exact product names, the source of each, and both behaviours.

## Defender unified RBAC

`stacks/urbac` grants SOC staff access to Microsoft Defender XDR and Microsoft Sentinel through
unified RBAC, from a role model kept in the repository. The model has twenty roles defined by
function (reader, three analyst tiers, lead, engineers, administrators, auditor). Each role is
assigned to one Microsoft Entra ID security group and scoped to the data sources the role lists,
not to every data source. A Python tool checks the model against twelve rules, including separation
of duties, and writes it out as tables for review. Start with the table in
[the stack's README](stacks/urbac/README.md#role-model), which lists each role, its permissions
and what it is used for.

The stack is separate from the rest of the estate. It is deployed once per tenant by `urbac.yml`,
which runs as its own managed identity, and it deploys nothing until you list the roles to deploy.
A role is rejected until the Graph strings and identifiers it depends on have been read from a
tenant and recorded. None have been recorded yet, and the stack has not been applied to a real
tenant. [stacks/urbac/README.md](stacks/urbac/README.md) describes the first run, step by step.

## Deployment tiers

The SOAR runs on either of two kinds of Logic App. Both have run in Azure. The enterprise tier was
built from nothing, tested against ServiceNow and destroyed:
[docs/enterprise-tier.md](docs/enterprise-tier.md#live-test-results) has the results and the limits
found.

| | Get started | Enterprise |
| --- | --- | --- |
| Logic Apps | Consumption, on Microsoft's shared service | Logic App Standard, on an App Service Environment in your virtual network |
| Cost | Billed per action run. A few US dollars a month when no incidents arrive, most of it for the `watch` timer | At least one Isolated v2 instance, running continuously |
| Inbound | Public endpoints that accept only Microsoft Entra ID sign-ins. The ledger is behind a firewall that allows only the SOAR's Logic Apps. The dispatcher and intake are open to any address and are protected by their signed URLs | The dispatcher accepts calls only from Microsoft Sentinel's addresses, and intake only from Azure Monitor's. Every other Logic App is reachable only through its private endpoint, or not reachable. The apps' own storage is on private endpoints with public access disabled. The apps reach the ledger through a private endpoint too. The ledger's account keeps its public endpoint, behind its firewall, unless `ledger_public_network_access_enabled = false` is set in `01-platform` |
| Outbound | From Microsoft's shared addresses for the region, which cannot be restricted further | Through your network, with a network security group and your own firewall |
| Use it for | Learning, trials and small estates | Estates that need their traffic to stay on their own network |

The get-started tier is a low-cost entry point, not an enterprise design. Its Logic Apps make
outbound calls from addresses shared by every Consumption Logic App in the region, so network rules
cannot tell them apart from anyone else's, and access control relies on identity only. Both tiers
apply the same baseline controls, which reduce the attack surface at no cost to a working estate:

- Storage account keys and workspace keys are disabled, so data access requires a Microsoft Entra
  ID sign-in.
- Every Logic App has its own managed identity with only the roles it needs, at the narrowest scope
  that works, or with no roles if it needs none. No secrets are stored.
- Each ticket identity can be assigned only in its own region, and only to the type of resource its
  Logic App runs on.
- All logs and metrics go to the Sentinel workspace.

The enterprise tier can send its Azure Monitor traffic through a private endpoint:
`monitor_private_link = true` builds an Azure Monitor private link scope for it. It is off by
default, because a scope changes how every network that shares its DNS reaches Azure Monitor. Use it
only where the estate's network keeps its private DNS to itself
([why](docs/enterprise-tier.md#azure-monitor-no-private-link-scope-by-default)). An estate that
already has a scope names it in `monitor_private_link_scope_id`, and the stack joins that one and
builds none ([how](docs/enterprise-tier.md#joining-a-scope-the-estate-already-has)).

The diagram below shows the enterprise tier in the same layout as the overview above, so the two
can be compared. The platform is the same. The SOAR runs on Logic App Standard in an
External App Service Environment, with one app per workflow, and the ledger and the apps' storage
are on private endpoints. The stack is
[soar-servicenow-oidc-ase](stacks/soar-servicenow-oidc-ase/README.md), and
[docs/enterprise-tier.md](docs/enterprise-tier.md) has the design and what is still to be tested.

![Libre DevOps - SOC Enterprise Tier Diagram](docs/diagrams/export/soc-accelerator-Enterprise-tier.svg)

## Network boundary

No platform resource accepts key-based access, so every caller signs in with Microsoft Entra ID.
The Sentinel workspace and the data collection endpoint stay on public endpoints, which accept only
authenticated requests.

The ledger's storage account denies all network access by default. Each SOAR Logic App that reads
or writes the ledger is allowed through a resource instance rule scoped to that Logic App, not a
wildcard over the resource group, and authenticates with its own managed identity. A caller that
passes the firewall still needs a data role on the table. `ledger_logic_apps` in `01-platform` lists
the allowed Logic Apps, and a SOAR stack fails at plan time if one of its ledger Logic Apps is
missing from the firewall.

Those rules apply to the account's public endpoint, which is the only way a Consumption Logic App
reaches the ledger, so the endpoint is on by default. On the enterprise tier the apps reach the
ledger through a private endpoint, and `ledger_public_network_access_enabled = false` in
`01-platform` turns the public endpoint off. A Consumption SOAR stack fails at plan time while it is
off.

All logs go to the Sentinel workspace, including the ledger's own storage logs.

There is no network security perimeter. A workspace onboarded to Microsoft Sentinel cannot join
one, and a perimeter keeps its members' logs inside it, so the ledger's logs could not reach
Sentinel.

![Libre DevOps - SOC Network Boundary Diagram](docs/diagrams/export/soc-accelerator-Network-boundary.svg)

### Enterprise tier

On an App Service Environment, the network is a boundary in addition to identity. Each workflow is
a separate app.

Inbound:

- The ASE subnet's network security group allows external HTTPS only from the service tags for
  Microsoft Sentinel and for Azure Monitor's action groups.
- The dispatcher's access restriction allows only the Sentinel tag, and intake's allows only the
  action group tag.
- Every other app accepts calls only through its private endpoint, from an app it is told to let
  in, or accepts no calls. By default the caller signs in with a Microsoft Entra ID token for its
  managed identity. With `app_call_authentication = "signed_url"` it holds a role to fetch the called
  app's signed callback URL instead.
- No scm site accepts external traffic.
- The apps' own storage has public access disabled and is reached through private endpoints. The
  apps reach the ledger through a private endpoint as well.

Outbound, the network security group allows, in order, the private endpoints, Microsoft Entra ID,
Azure Resource Manager, Microsoft's managed connectors, Azure Monitor and the ticket system, and
denies everything else.

The full design, including the points not settled yet, is in
[docs/enterprise-tier.md](docs/enterprise-tier.md).

![Libre DevOps - SOC Enterprise Ingress Diagram](docs/diagrams/export/soc-accelerator-Enterprise-ingress.svg)

![Libre DevOps - SOC Enterprise Egress Diagram](docs/diagrams/export/soc-accelerator-Enterprise-egress.svg)

## Tools and recipes

You need:

- bash, Python 3 and Node.js 22 or later
- [just](https://just.systems)
- Terraform 1.17.3, managed with [tenv](https://github.com/tofuutils/tenv) or
  [tfenv](https://github.com/tfutils/tfenv), which read `.terraform-version`
- [tflint](https://github.com/terraform-linters/tflint),
  [trivy](https://github.com/aquasecurity/trivy) and
  [gitleaks](https://github.com/gitleaks/gitleaks)
- [ldo-go](https://github.com/libre-devops/ldo-go-cli)
- [uv](https://docs.astral.sh/uv/), for the unified RBAC tool

To plan, apply or destroy from your own machine, you also need:

- [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell)
- the [LibreDevOpsHelpers](https://www.powershellgallery.com/packages/LibreDevOpsHelpers) module,
  which `just update-ldo-pwsh` installs
- the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli)
- [Conftest](https://www.conftest.dev), to check each plan against the same policies as the deploy
  workflow

The recipes run in bash. On Windows, run them from Git Bash or WSL.

```sh
git clone https://github.com/libre-devops/azure-soc-accelerator.git
cd azure-soc-accelerator
just tools     # shows which of the tools are installed
just check     # checks every stack and module is formatted, initialises without its backend, and is valid
```

| Recipe | What it does |
| --- | --- |
| `just tools` | Lists the tools the recipes need and the version found for each |
| `just stacks` | Lists the stacks and the order `all` uses for an apply and for a destroy |
| `just check` (or `just validate`) | Checks that every stack and module is formatted, initialises it without its backend, and validates it |
| `just fmt` | Formats every stack and module |
| `just lint` | Runs tflint in every stack and module, with the azurerm ruleset and Terraform's recommended rules |
| `just scan` | Runs trivy's misconfiguration checks, and checks the Jira app's dependencies for known vulnerabilities. A HIGH or CRITICAL finding fails the recipe |
| `just render` | Renders every Logic App definition from its template into `build/definitions` |
| `just gate` | Renders the definitions, checks each with `ldo-go logicapp check --strict --schema`, then runs the scenario tests |
| `just test` | Runs `terraform test` in every stack and module that has tests |
| `just test-scripts` | Runs the scripts' own tests against a local mock, and tests the rename on a copy of the repository |
| `just test-app` | Installs the Jira app's locked packages, compiles its TypeScript, and runs its tests against mocks of Microsoft Entra ID's signing keys and of Jira |
| `just bundle-app` | Bundles the Jira app with the installed Forge CLI's own bundler, as `forge deploy` does, and calls the bundled function once. No sign-in, nothing uploaded. Needs the Forge CLI, so `just ci` does not run it |
| `just pwsh-analyze` | Runs PSScriptAnalyzer over the PowerShell scripts |
| `just secrets` | Scans the working tree for secrets with gitleaks |
| `just dashes` | Fails on an en dash or em dash in any file. The house style uses a comma, a colon or brackets instead |
| `just links` | Checks that every relative link in the Markdown points at a file that exists, and every anchor at a heading |
| `just ci` | Runs every check that CI runs, and the tests |
| `just rebrand` (or `just brand`) | Renames the estate for your organisation. See [Rebranding](#rebranding) |
| `just rebrand-check` | Renames a copy of the estate in a temporary folder and runs `just ci` there, to check that it passes under other names. The working tree is not changed |
| `just diagrams` | Exports each page of the draw.io diagrams as an SVG, using podman (or `just container=docker diagrams`) |
| `just clean` | Removes what Terraform and the recipes leave behind: `.terraform` folders, plan files, rendered definitions and the unified RBAC tool's environment |
| `just update-ldo-pwsh` | Installs LibreDevOpsHelpers, or updates it to the latest version |
| `just defender-unified-actions` | Adds Microsoft's UnifiedActions service principal to the signed-in tenant if it is missing. Needed once per tenant. See [docs/defender.md](docs/defender.md) |
| `just servicenow-setup` | Configures the ServiceNow instance to accept the ticket identity, with the ids looked up in Azure. `--dry-run` shows what it would write |
| `just servicenow-choices` | Lists the state and severity values the instance's table accepts. Read-only |
| `just servicenow-ticket <ticket>` | Shows a ticket, by its number or its correlation id, and whether the ticket identity raised it. Read-only |
| `just servicenow-teardown` | Deactivates the users that setup created for ticket identities that no longer exist, which each destroy leaves behind. `--delete` deletes them, and `--dry-run` makes no changes |
| `just plan`, `just apply`, `just destroy` | Plans, applies or destroys one stack, all of them in order, or what a SOAR needs before its first apply (`prerequisites`). See below |
| `just urbac-lint`, `just urbac-test` | `urbac-lint` runs ruff over the tool, then checks the unified RBAC role model and catalogue against the twelve rules and against each other. `urbac-test` runs the tool's tests |
| `just urbac-matrix` | Writes the role model as tables to `stacks/urbac/docs/role-matrix.md`, and writes the table of each role's permissions and what it is used for into the stack's README. `--xlsx <file>` also writes a workbook for review |
| `just urbac-diff`, `just urbac-discover` | Read the tenant's unified RBAC roles through Microsoft Graph without changing them. `urbac-diff` compares them with the model, and `urbac-discover` proposes catalogue entries from roles created manually for discovery |
| `just e2e` | Tests a deployed SOAR end to end with a test incident. See [Testing a deployment](#testing-a-deployment) |
| `just incident-raise`, `just incident-close <number>` | Raises a test incident, or closes an incident, and waits for its ticket to open or close. The close fails if the ticket system holds it, and reports the reason |
| `just incident-delete <number>` | Deletes a test incident, to show how the SOAR handles an incident that Sentinel no longer has. It deletes only an incident whose title starts "End-to-end test" |
| `just incident-trace <number>` | Shows what happened to an incident: its Logic App runs, its comments and its rows in `SocIncidents_CL`. Read-only |
| `just payload-save <number>` | Saves the payload each Logic App was called with for a test incident to `build/payloads`, for the scenario tests, with every id, name and address of the deployment replaced. `--alert <correlation id>` does the same for an alert |
| `just alert-e2e` | Tests intake end to end with a test alert from the health action group. See [Testing a deployment](#testing-a-deployment) |
| `just rehearse <responder>` | Runs a responder end to end with an incident that Microsoft Sentinel raises itself, from a rehearsal rule. See [Testing a deployment](#testing-a-deployment) |
| `just suite` | Tests every behaviour of a deployed SOAR against the real ticket system, each on its own test incident. See [Testing a deployment](#testing-a-deployment) |
| `just query <file>` | Runs a KQL file in the environment's workspace, such as an analytics rule's query. Read-only |
| `just query-cases` | Tests the five queries that read an incident's state (the sweep's, watch's, the alert's for an incident with no ticket, and the dashboard's for a close a ticket system is holding and for incidents skipped intentionally) against made-up incidents, in the environment workspace's own query engine. It reads no data from the workspace and makes no changes. With `--demo` it needs no deployment and no sign-in. The queries then run in Microsoft's public demonstration workspace, which receives only the made-up rows |

The checks iterate over `stacks/*/`, each stack's `prerequisites/` and `modules/*/`, so a new stack
or module needs no change to the justfile. Every Terraform call uses the version in
`.terraform-version`. None of the checks signs in to Azure.

### Deploying locally

`just plan`, `just apply` and `just destroy` run the stacks through `scripts/Invoke-SocStack.ps1`,
which uses LibreDevOpsHelpers, the PowerShell module the deploy workflow's action is built on. Each
stack goes through the same steps as in the workflow:

1. The format check.
2. Init against the remote state under the same key, then the workspace.
3. Validate, tflint and trivy.
4. The plan, then the Conftest policies against the plan.
5. The apply.

tflint reads every folder under a stack's folder, so a stack's `prerequisites` folder is initialised
first, with no backend, here and in the workflows. The prerequisites do not need to have been
applied from the machine that runs the stack.

A local run has one check the workflow does not. Before the apply, ldo-go
(`ldo-go logicapp validate`) sends each Logic App the plan creates or changes to Azure's own
validate endpoint, with the values from the plan. Nothing is applied if Azure would reject a
definition or cannot be reached. Azure enforces limits the offline checks cannot see, such as the
maximum length of a trigger's description. Two cases are not covered:

- A Logic App that calls one created in the same plan is validated on the next plan, because Azure
  cannot check a call to a Logic App that does not exist yet
  (`scripts/validate_plan_workflows.py`).
- The first apply of a new environment. The resource group for the Logic Apps does not exist until
  that apply, so Azure has nowhere to validate them. The offline gate is the only check there,
  which is why `just gate` enforces every limit an apply has been rejected for. For example, the
  description of a trigger or of an action can be at most 1,024 characters.

The script opens the state account's firewall to your address for the run and closes it afterwards,
even if the run fails. A new firewall rule takes up to a minute to apply, so the first init waits
for it. State access uses your Microsoft Entra ID sign-in, not a storage key, so shared key access
can stay disabled on the state account. You need Storage Blob Data Contributor on it.

```sh
az login
export TFSTATE_RESOURCE_GROUP=<resource group> TFSTATE_STORAGE_ACCOUNT=<account> TFSTATE_BLOB_CONTAINER=<container>
export TF_VAR_servicenow_instance_url=https://example.service-now.com TF_VAR_servicenow_audience=api://<application id>

just apply prerequisites        # once, before the ServiceNow SOAR: its app registration
just plan                       # plans every stack in dev, with the SOAR for ServiceNow
just apply platform             # applies one stack
just soar=jira apply soar       # applies the SOAR for Jira
just workspace=tst destroy all  # destroys everything in tst, the dashboard first and the platform last
SOC_PRINT_ONLY=1 just destroy   # prints the stacks in the order a destroy would use, and destroys nothing
```

The recipes take these settings:

| Setting | Value |
| --- | --- |
| `stack` | `all`, `platform`, `content`, `observability`, `soar`, `prerequisites`, `urbac` or `urbac-prerequisites` |
| `workspace` | The environment. `TF_WORKSPACE` also sets it |
| `soar` | The SOAR stack's name without the `soar-` prefix. `SOC_SOAR` also sets it |

`prerequisites` is what the selected SOAR needs before its first apply, kept in a folder inside
that SOAR stack. For ServiceNow it is the app registration ServiceNow accepts tokens for, whose
`servicenow_audience` output is the value used above. For Jira
(`just soar=jira apply prerequisites`) it is the app registration the Forge app accepts tokens for.
Someone who can create app registrations applies it once for each environment. `all` does not
include it, and a destroy of `all` leaves it in place for `just destroy prerequisites`.

`urbac` and `urbac-prerequisites` are the unified RBAC stack and the identity it runs as. `all` does
not include them either. See [stacks/urbac/README.md](stacks/urbac/README.md).

You can also run the script directly:
`pwsh scripts/Invoke-SocStack.ps1 -Operation plan -Stack all -Soar jira`.

### Testing a deployment

`just e2e` tests a deployed SOAR in the environment set by `workspace`:

1. It raises a test incident in the Sentinel workspace.
2. It waits for the responder's comment that identifies the ticket.
3. It closes the incident.
4. It waits for `sync` and the ticket Logic App to close the ticket.
5. It waits for the rows in `SocIncidents_CL` that record both, which arrive a few minutes after
   the runs.

Any failed run or failed row fails the test. If the ticket did not open, the incident is left open
so that you can investigate. The test raises and closes a real ticket in the ticket system the SOAR
uses. It runs as your Azure CLI sign-in, which needs Microsoft Sentinel Responder on the workspace
and Reader on the SOAR's resource group. Deleting a test incident needs Microsoft Sentinel
Contributor.

```sh
just e2e                          # one test incident, through the responder its product routes to
just e2e --responder identity     # through a specific responder, using the label route:identity
just incident-raise --no-description --severity Informational   # an incident with the minimum Sentinel accepts
just incident-trace 42            # every run, comment and row for incident 42
just incident-close 42            # closes it and waits for its ticket to close
just incident-delete 42           # deletes a test incident, as a user deleting one in Sentinel would
just servicenow-ticket SIR0010001 # the ticket itself, read from the instance
just query stacks/02-content/rules/unapproved-role-assignment.kql   # what the rule would raise now
```

`just alert-e2e` does the same for alerts. The health action group sends its test alert to the
`intake` Logic App, in the form Azure Monitor uses for a log search alert in the common alert
schema. The test alert goes only to intake, not to the action group's email addresses. The script
waits for the ticket, sends intake the same alert as resolved (as Azure Monitor does when an alert
clears), and waits for intake's note on the ticket. Intake does not close an alert's ticket, so
the test ticket stays open. Close it manually when you are done.

The test can be run as often as you like. Azure gives every test alert the same alert id, so intake
keeps one ticket for all of them, and a later run adds another note to that ticket while it is
open. Once the ticket has been closed, the action group's alert still confirms that it reaches
intake. The script then sends intake the same alert under a new id, which raises a separate
ticket, and resolves that one.

The recipe needs Monitoring Contributor on the platform's resource group, so that the action group
can send its test, and Reader on the SOAR's. The alert under a new id is sent to intake from your
machine, so if `intake_allowed_caller_ips` is set, your address must be in it for the run.

`just rehearse` covers what a manually created test incident cannot. An incident created through
the API has no alerts and no entities, so it does not show what a responder writes on a ticket for
its product, or what happens when an alert joins an incident that already has a ticket.

With `rehearsal_rules` set in `02-content`, the workspace has a disabled rule for each responder
listed, which raises a made-up alert with the entity types that responder reads.
`just rehearse endpoint` runs one:

1. It enables the rule.
2. It waits for Microsoft Sentinel to raise the incident, and for its ticket.
3. It checks that the incident went to `responder-endpoint`.
4. It waits for the rule's next alert to join the incident, and for the ticket to be updated.
5. It disables the rule and closes the incident.

`just rehearse all` runs every responder the workspace has a rule for, at the same time. Each
rehearsal raises and closes one real ticket and takes about twenty minutes. It needs Microsoft
Sentinel Contributor on the workspace, to enable and disable a rule.
[stacks/02-content](stacks/02-content/README.md#rehearsals) describes what each rule raises and why
it is safe to keep.

`just suite` tests everything else. `just e2e` shows that a ticket opens and closes. The suite runs
every behaviour the SOAR has, each on its own test incident and all at the same time, and reports
which passed:

| Scenario | What it verifies |
| --- | --- |
| `open-close` | A ticket opens for an incident and closes with it, and the incident has exactly one ticket |
| `no-description` | An incident with no description still gets a ticket with a description |
| `confidential` | An incident for the `purview` responder is raised as confidential, and its rows in `SocIncidents_CL` are marked confidential |
| `route-<key>` | Each of the other responders receives an incident labelled `route:<key>` |
| `skipped` | An incident labelled `route:skipped` gets no ticket, and gets a comment and a row that record this. A second run leaves it unchanged. With the label removed, its next change raises its ticket, and the ticket's comment replaces the skipped comment |
| `severity` | A severity change is added to the ticket as a note, and the ticket's own severity stays as it was when raised |
| `owner` | An owner change is added to the ticket as a note |
| `reopen` | A reopened incident reopens its ticket, or continues in a new ticket where the ticket system keeps a closed ticket closed |
| `closed-by-hand` | A ticket that someone closed while its incident is open is continued at the incident's next change |
| `held-close` | A close that the ticket system rejects is held and noted on the ticket once, and goes through when the sweep retries it |
| `deleted` | The sweep updates the ticket of a deleted incident, once |
| `again` | Running the dispatcher a second time on an incident does not raise a second ticket |
| `at-once` | A change delivered by two runs at the same moment is synced to the ticket once. One run waits for the other and reports how long the two overlapped |
| `request` | A caller's own ticket request through intake raises a ticket once, adds a note to it and closes it. Intake rejects an id in the format of an incident's or an alert's, a destination the deployment does not have, and a request in neither of the two formats it accepts |
| `alert` | An Azure Monitor alert raises a ticket through intake, and its resolution is noted, as in `just alert-e2e` |
| `rehearsal-<key>` | Each rehearsal rule the workspace has, as in `just rehearse` |

```sh
just suite                            # everything: about 40 minutes, and about 28 real tickets
just suite --list                     # lists the scenarios this environment has
just suite --only severity reopen     # runs only these
just suite --skip rehearsal alert     # runs all except these; route and rehearsal select every scenario of that kind
```

Each scenario is assessed on what Microsoft Sentinel, the Logic App runs and `SocIncidents_CL` show.
With the ticket system's administrator credentials set as environment variables, the suite also
reads each ticket from the ticket system. It checks whether the ticket is open or closed, what its
notes say, that its severity was not written a second time, and that exactly one ticket has the
incident's correlation id. `closed-by-hand` and `held-close` have to make changes in the ticket
system, so they are not run without the credentials.

| Ticket system | Environment variables |
| --- | --- |
| ServiceNow | `SERVICENOW_INSTANCE_URL` and `SERVICENOW_PASSWORD`, plus `SERVICENOW_USERNAME` (`admin` if unset), as for `just servicenow-setup` |
| Jira | `JIRA_SITE_URL`, `JIRA_EMAIL` and `JIRA_API_TOKEN` |

The suite does not prompt for anything, and sends the credentials only to that https address. They
must be for the ticket system the SOAR raises its tickets in. The only tickets the suite closes
directly are ones a test raised.

A scenario that fails leaves its incident and its ticket as they are, and reports which incident to
pass to `just incident-trace`. A scenario that needs something the environment does not have is not
run, and the summary reports what it needed. `held-close` and `deleted` determine how long the suite
takes, because each waits for the sweep's grace period (`sweep.grace_minutes`, 20 by default)
before it runs the sweep. Every ticket is closed again. The deleted incident's ticket and the
alert's ticket are closed directly in the ticket system, when the suite has the credentials.

The suite needs Microsoft Sentinel Contributor on the workspace and Logic App Contributor on the
SOAR's resource group. `alert` also needs Monitoring Contributor on the platform's resource group.
`request` reads the signed URL of intake's trigger, which Logic App Contributor permits, keeps it
in memory and does not print it.

The suite has run against two deployments, one that raises its tickets in ServiceNow and one in
Jira. On Jira, `held-close` is not run, because nothing the suite can add to an issue makes Jira
reject a close. A held close was tested there by applying the stack with a resolution that the
Jira project's workflow rejects, as [modules/soar](modules/soar/README.md#not-yet-tested-in-azure)
records. `skipped` has run against both by its label, and against the Jira deployment by product
name.

`scripts/soc_live.py` implements the incident, alert and rehearsal recipes, and
`scripts/soc_suite.py` implements `just suite`. Run either with `--help` for the full list of
options.

### Using Terraform directly

Each stack has a `backend_override.tf.example` that configures a local backend, so you can plan
without the remote state. Git ignores the copy you make:

```sh
cp stacks/01-platform/backend_override.tf.example stacks/01-platform/backend_override.tf
terraform -chdir=stacks/01-platform init -reconfigure
terraform -chdir=stacks/01-platform workspace select -or-create dev
terraform -chdir=stacks/01-platform plan
```

## Deploying from GitHub

`deploy.yml` and `destroy.yml` are triggered manually. Each run targets one stack or all of them, in
one environment, with the SOAR stack chosen in the `soar` input. The workflows sign in with OIDC
through [libre-devops/terraform-azure](https://github.com/libre-devops/terraform-azure), so no
secrets are stored. The action also runs tflint and trivy on each stack, and Conftest policies on
each plan.

The workflows read the variables below. Set them on the repository, or on a GitHub environment to
give that environment its own subscription or state.

| Variable | Value |
| --- | --- |
| `AZURE_CLIENT_ID` | The client id of the identity the workflows sign in as |
| `AZURE_TENANT_ID` | That identity's tenant |
| `AZURE_SUBSCRIPTION_ID` | The subscription the stacks are applied to |
| `TFSTATE_RESOURCE_GROUP` | The resource group of the state storage account |
| `TFSTATE_STORAGE_ACCOUNT` | The state storage account. The action opens its firewall to the runner for the run and closes it afterwards |
| `TFSTATE_BLOB_CONTAINER` | The blob container for the state |
| `SERVICENOW_INSTANCE_URL` | For `soar-servicenow-oidc` and `soar-servicenow-oidc-ase`: the ServiceNow instance tickets are raised in, such as `https://example.service-now.com` |
| `SERVICENOW_AUDIENCE` | For `soar-servicenow-oidc` and `soar-servicenow-oidc-ase`: the audience the ticket identity requests a token for, `api://<application id>`. See [docs/servicenow.md](docs/servicenow.md) |
| `TICKET_SYSTEM_ADDRESS_PREFIXES` | For `soar-servicenow-oidc-ase`: where the apps may reach ServiceNow on HTTPS, as a list such as `["203.0.113.0/24"]`. See [its README](stacks/soar-servicenow-oidc-ase/README.md#network-rules) |
| `APP_CALL_AUDIENCE` | For `soar-servicenow-oidc-ase`: the audience one app requests a token for to call another, `api://<application id>`. It is the `app_call_audience` output of [the stack's prerequisites](stacks/soar-servicenow-oidc-ase/prerequisites/README.md). Not needed with `APP_CALL_AUTHENTICATION` set to `signed_url` |
| `APP_CALL_AUTHENTICATION` | For `soar-servicenow-oidc-ase`, optional: `signed_url` to call between apps with a signed callback URL. Unset, it is `entra_id` |
| `JIRA_WEB_TRIGGER_URL` | For `soar-jira`: the web trigger of the Forge app on your Jira site. See [docs/jira.md](docs/jira.md) |
| `JIRA_AUDIENCE` | For `soar-jira`: the audience the ticket identity requests a token for, `api://<application id>` |
| `JIRA_PROJECT` | For `soar-jira`: the key of the Jira project issues are raised in |
| `URBAC_CLIENT_ID` | For `urbac.yml`: the client id of the managed identity that `stacks/urbac/prerequisites` creates, which the workflow signs in as |
| `URBAC_ROLES` | For `urbac.yml`: the unified RBAC roles to deploy, as a JSON list. If unset, none are deployed |
| `URBAC_CREATE_GROUPS`, `URBAC_GROUP_OBJECT_IDS`, `URBAC_GROUP_OWNER_OBJECT_IDS`, `URBAC_SENTINEL_WORKSPACE_NAMES` | For `urbac.yml`: the stack's other inputs, as JSON. See [stacks/urbac/README.md](stacks/urbac/README.md#inputs) |
| `URBAC_WORKSPACE`, `URBAC_RUNS_ON`, `URBAC_SIGN_IN` | For `urbac.yml`: the Terraform workspace its state is kept in (`prd` if unset), the runner as JSON (GitHub-hosted if unset), and `managed-identity` to sign in as the runner's own identity (OIDC if unset) |

The ticket system values are URLs and names, not credentials. A run's log includes the plan,
though, so anyone who can read the log can see those values, and for a public repository that is
everyone. To hide them, set the two URLs and the two audiences as secrets with the same names
instead, and GitHub masks them in the log.

Each job runs in the GitHub environment with the same name as the Terraform workspace, so that
environment's protection rules apply to every run. The identity's federated credential uses that
environment as its subject, for example `repo:<owner>/azure-soc-accelerator:environment:dev`. The
identity needs the roles to create everything the stacks create, including role assignments. Each
stack has its own state in each workspace, under the key
`azure-soc-accelerator-stacks-<folder>.tfstate`.

`urbac.yml` plans, applies or destroys `stacks/urbac` only. It is triggered manually, runs in the
GitHub environment `urbac`, and signs in as the managed identity that the stack's prerequisites
create. It lints the role model before the plan, and a destroy proceeds only after you type `urbac`
to confirm it. It can also run on your own runners, as their managed identity.
[stacks/urbac/README.md](stacks/urbac/README.md#usage) covers both options.

## Rebranding

`just rebrand` renames the estate for your organisation in one step. `brand.toml` records the
current names, so the rename can be repeated later, or reversed.

```sh
just rebrand --short cso --loc euw --location westeurope --dry-run    # shows what would change
just rebrand --short cso --loc euw --location westeurope \
  --repository https://github.com/contoso/contoso-soc \
  --display-name "Contoso SOC" --owners "@contoso/soc-engineering"
just ci
```

| Parameter | Renames |
| --- | --- |
| `--short`, `--loc` | The organisation and region codes in every resource name (`rg-cso-euw-dev-001`, `sacsoeuwdev001`), and the defaults of the `short` and `loc` variables |
| `--location` | The Azure region: the defaults of the `location` variables, and every reference to it in the tests |
| `--repository` | Every link to the repository, and the repository's name where it appears on its own: the state key prefix, the `deployed_repo` default and the `Application` tag |
| `--display-name` | The title |
| `--owners` | The code owners in `.github/CODEOWNERS` |

A parameter you leave out keeps its current value. `LICENSE` is not changed, because the MIT licence
requires its notice to stay with the code. The modules, actions and tools the estate uses also keep
their own names.

Rename before the first apply. In Azure a resource's name is part of its identity, so new names on
an estate that already exists replace every resource in it. Replace the Libre DevOps logo at the
top of this page manually, if you want to.

A resource name is renamed where it appears as written and where it appears in upper case
(`RG-CSO-EUW-DEV-001`), because Azure compares names case-insensitively and returns some of them in
upper case. The rename does not guess at a name in any other mix of cases. It lists each occurrence
and exits with an error, so that you can finish those manually.

To check that the estate passes its checks under your names before you change anything:

```sh
just rebrand-check --short cso --loc euw --location westeurope    # renames a copy and runs just ci there
just rebrand-check -- just test                                   # the example names, with another command
```

`just rebrand-check` copies the repository's own files (what git tracks, and what it would track)
to a temporary folder, renames the copy, runs `just ci` there and removes the copy. `--keep` leaves
the copy in place for you to inspect. A parameter you leave out takes the value from the example
above, not the estate's current value, so every kind of name is renamed. The copy has no
`.terraform` folders, so each stack is initialised from scratch. Allow about ten minutes, or less
with `TF_PLUGIN_CACHE_DIR` set. CI does the same on every change, with the tests, so a test that
passes only under the current names is caught before anyone renames the estate.

## Checks

| Check | What it catches | Run it with |
| --- | --- | --- |
| Format | a Terraform file that is not in Terraform's canonical format | `just check`, CI |
| Validate | a stack that does not initialise without its backend, or is not valid | `just check`, CI |
| tflint | Terraform's recommended rules and the azurerm ruleset, over each stack and the module calls it makes | `just lint`, CI |
| trivy | a HIGH or CRITICAL misconfiguration | `just scan`, CI |
| Logic App definitions | anything in a rendered definition that Azure would reject, or that would fail at run time, given the parameters and connections the stack supplies. A warning also fails the check | `just gate`, CI |
| Scenarios | a definition that takes the wrong path. Each definition is run offline against a made-up incident with every call mocked, and the tests assert the path taken and what was sent | `just gate`, CI |
| Tests | a stack or module that no longer plans from an empty state, plans the wrong resources, or accepts a setting it should reject, with every provider mocked | `just test`, CI |
| Script tests | a script that sends the wrong request, or creates something twice; a rename that misses a name, changes something it should not, or cannot be reversed | `just test-scripts`, CI |
| Links | a relative link in the Markdown to a file that does not exist, or an anchor that matches no heading | `just links`; CI, with the script tests |
| A renamed estate | a test, a render or a check that passes only under the estate's current names, and would fail after a rename | `just rebrand-check`; CI, with the tests |
| PowerShell | a PSScriptAnalyzer error or warning in the deploy script | `just pwsh-analyze`, CI |
| App tests | a type error in the Jira app, a token the app should reject but accepts, or an operation that does the wrong thing in Jira | `just test-app`, CI |
| App bundle | code the tests accept but `forge deploy` would refuse to bundle, or a manifest that names a function the bundle does not export | `just bundle-app`, on a machine with the Forge CLI |
| Unified RBAC model | a role that breaks one of the twelve rules, a permission catalogue that does not match the model, an out-of-date role matrix, or a fault in the tool, with Microsoft Graph mocked | `just urbac-lint`, `just urbac-test`, CI |
| Dependencies | an npm package the Jira app depends on, or a Python package the unified RBAC tool depends on, with a known vulnerability | `just scan`, CI |
| Secrets | a key, token or password in the working tree, or in any commit | `just secrets`, CI |
| CodeQL | security and quality findings in the workflows, the scripts and the Jira app | CI and weekly |
| Dependency review | a pull request that adds a dependency with a known advisory | CI, on pull requests |
| OpenSSF Scorecard | repository hygiene: pinned dependencies, token permissions, branch protection | weekly |

Every action is pinned by commit SHA. Every tool CI downloads is pinned by version and SHA-256, and
every npm package by the hash in the app's lock file. Renovate opens a pull request for each new
version of a module, provider, action, tool or package, on Saturday mornings, three days after its
release.

## Diagrams

The diagrams are draw.io pages in
[docs/diagrams/soc-accelerator.drawio](docs/diagrams/soc-accelerator.drawio). Edit the file in
draw.io, then run `just diagrams` to export each page to `docs/diagrams/export` as an SVG with the
diagram embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [SOC Accelerator](docs/diagrams/export/soc-accelerator-SOC-Accelerator.svg) | What each stack builds in the get-started tier, where it sits, and the paths between them. |
| [Enterprise tier](docs/diagrams/export/soc-accelerator-Enterprise-tier.svg) | The same view for the enterprise tier: the SOAR on Logic App Standard in an App Service Environment, and its private endpoints. |
| [Incident to ticket](docs/diagrams/export/soc-accelerator-Incident-to-ticket.svg) | The steps one incident goes through, in order, and what the dispatcher decides. |
| [Network boundary](docs/diagrams/export/soc-accelerator-Network-boundary.svg) | What can reach the get-started tier, and what is denied. |
| [Enterprise ingress](docs/diagrams/export/soc-accelerator-Enterprise-ingress.svg) | What can reach the SOAR on an App Service Environment, and where everything else is denied. |
| [Enterprise egress](docs/diagrams/export/soc-accelerator-Enterprise-egress.svg) | What the SOAR on an App Service Environment can reach outbound, rule by rule, and the Azure Monitor private link scope, an option that is off by default. |
| [Ticket sign-in](docs/diagrams/export/soc-accelerator-Ticket-sign-in.svg) | How a ticket Logic App signs in without a secret, what restricts where its identity can be assigned, and how little its identity can do in Azure. |
| [Stacks](docs/diagrams/export/soc-accelerator-Stacks.svg) | The stacks of one environment, the order they run in, the SOAR stacks to choose from, and the two tiers. |

Each stack also has its own pages, drawn from that stack's code. They are in the stack's
`docs/diagrams` folder and are shown in its README. `just diagrams` exports them along with the
pages above.

| Stack | Pages |
| --- | --- |
| [01-platform](stacks/01-platform/README.md) | What the platform builds and what the other stacks use from it, who can reach the ledger, and how a row reaches `SocIncidents_CL`. |
| [02-content](stacks/02-content/README.md) | The Sentinel content and what is enabled by default, and how a role assignment becomes an incident. |
| [03-observability](stacks/03-observability/README.md) | What raises each alert and where it goes, the dashboard section by section, and its Logic Apps section row by row. |
| [soar-servicenow-oidc](stacks/soar-servicenow-oidc/README.md) | The SOAR with ServiceNow: what it builds, the path from one incident to a ticket, the responders, sync, sweep and watch, the sign-in, and every role it grants. |
| [soar-jira](stacks/soar-jira/README.md) | The same six pages for the SOAR with Jira. |
| [urbac](stacks/urbac/README.md) | Defender unified RBAC: what the stack reads and creates, how its workflow signs in and what access its identity has, and the nine steps of the first run in a tenant. |

## Repository layout

```text
stacks/01-platform/           the Sentinel workspace, data collection, the ledger and its firewall
stacks/02-content/            content that raises incidents: solutions, rules, connectors, watchlists, workbooks
stacks/03-observability/      the dashboard and the alerts
stacks/soar-servicenow-oidc/  the SOAR for ServiceNow, authenticating with a managed identity
stacks/soar-servicenow-oidc-ase/  the same SOAR on Logic App Standard, in an App Service Environment
stacks/soar-jira/             the SOAR for Jira Cloud
stacks/urbac/                 Defender unified RBAC: the role model, the stack, its identity and its tool
modules/soar/                 the SOAR itself: the Logic Apps, the identities and how Sentinel runs them
modules/soar/workflows/       the Logic App definitions, as a module that creates no resources
modules/soar-standard-hosting/  the Logic App Standard apps the enterprise tier runs the SOAR in
apps/jira/                    the Forge app that lets the Jira ticket Logic App sign in with its identity
docs/                         guides: ticket system setup, the Defender portal, the enterprise tier design
docs/diagrams/                the draw.io diagrams, and each page exported as an SVG
scripts/                      rendering the definitions, deploying, renaming, checks and the one-time setup steps
tests/                        the scenario tests for the definitions, and the scripts' tests
.github/workflows/            CI, CodeQL, dependency review, Scorecard, the manual deploy and destroy, and urbac
brand.toml                    the estate's names, changed by just rebrand
justfile                      the checks, the rename and the deploy, as just recipes
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Every pull request fills in the template, passes CI, and is
reviewed by the code owners in [CODEOWNERS](.github/CODEOWNERS). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE).
