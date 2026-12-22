<div align="center">

<a href="https://libredevops.org">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://libredevops.org/assets/libre-devops-white.png">
    <img alt="Libre DevOps" src="https://libredevops.org/assets/libre-devops-black.png" width="320">
  </picture>
</a>

# Azure SOC Accelerator

A reference Security Operations Centre on Microsoft Sentinel, as small Terraform stacks built from
the Libre DevOps modules: clone it, point it at a subscription, and apply it.

[![CI](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/ci.yml/badge.svg)](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/ci.yml)
[![CodeQL](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/codeql.yml/badge.svg)](https://github.com/libre-devops/azure-soc-accelerator/actions/workflows/codeql.yml)
[![Terraform 1.17.3](https://img.shields.io/badge/terraform-1.17.3-7B42BC?logo=terraform&logoColor=white)](.terraform-version)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

</div>

---

A worked example of a security operations centre as code: the Microsoft Sentinel workspace, the
content that raises incidents, and the automation that turns each incident into a ticket, all
applied from Terraform. Each stack is small enough to read, and is composed from the published
Libre DevOps modules. The Logic Apps sign in with managed identities, and no secret is stored.

---

## Get started

Try it in a dev tenant first, with a free ServiceNow developer instance, so nothing reaches
production. You need:

- An Azure subscription in that tenant, where you are Owner (the stacks assign roles) and may create
  an app registration.
- A storage account for Terraform state, with a blob container, where you hold Storage Blob Data
  Contributor. State is read and written with your Microsoft Entra ID sign-in, so the account can
  keep shared keys off.
- A [ServiceNow Personal Developer Instance](https://developer.servicenow.com), with the Security
  Incident Response plugin installed (System Definition > Plugins, without its demo data), and the
  instance's `admin` password.
- Terraform 1.17.3, [just](https://just.systems), the Azure CLI, PowerShell 7 and Python 3.
  `just tools` says what is missing; [Running it](#running-it) lists every tool.

Then:

```sh
# 1. Clone it, and check it builds
git clone https://github.com/libre-devops/azure-soc-accelerator.git
cd azure-soc-accelerator
just tools && just check

# 2. Sign in to the dev tenant, and say where the state goes
az login --tenant <tenant id>
az account set --subscription <subscription id>
export TFSTATE_RESOURCE_GROUP=<resource group> TFSTATE_STORAGE_ACCOUNT=<account> TFSTATE_BLOB_CONTAINER=<container>

# 3. The dev settings, kept out of the repository
export TF_VAR_workspace_daily_quota_gb=1                     # caps what the workspace takes in each day
export TF_VAR_alert_email_addresses='["you@example.com"]'   # who the SOC health alerts email
export TF_VAR_servicenow_instance_url=https://<instance>.service-now.com

# 4. Once per tenant, as a Cloud Application Administrator (docs/defender.md says why)
just defender-unified-actions

# 5. The app registration ServiceNow trusts, then every stack, in order
just apply prerequisites
export TF_VAR_servicenow_audience=<the servicenow_audience output it printed>
just apply all

# 6. As the ServiceNow admin: let the ticket identity in
export SERVICENOW_INSTANCE_URL="$TF_VAR_servicenow_instance_url"
read -rs SERVICENOW_PASSWORD && export SERVICENOW_PASSWORD   # the admin password, kept out of history
just servicenow-setup --dry-run
just servicenow-setup

# 7. Prove it: a test incident opens a security incident in ServiceNow, and closing it closes that
just e2e

# 8. Take it away when you are done
just destroy all
just destroy prerequisites
```

Everything runs in the `dev` workspace unless one is named before the recipe, as in
`just workspace=tst apply all`. To build again soon after a destroy, use another workspace or a new
name (`just rebrand --short <code>`): for well over an hour after a workspace is deleted, Sentinel
can go on resolving its name to the deleted one, and a rebuild under the same name then fails at the
watchlist or the analytics rule. [docs/servicenow.md](docs/servicenow.md) explains each ServiceNow
step, what to do when one fails, and how to remove what `just servicenow-setup` wrote. For Jira
instead, follow [docs/jira.md](docs/jira.md), and name it before each recipe, as in
`just soar=jira apply all`.

## How it works

1. Microsoft Sentinel raises an incident, and an automation rule runs one Logic App, `dispatcher`.
2. `dispatcher` takes one correlation id for the incident (the Sentinel incident's resource name, a
   GUID), reads the incident's row in an Azure Storage table (the ledger), decides what the
   incident needs (open a ticket, resume a claim that stalled, tell the ticket what changed, or
   nothing), claims the incident by inserting its row, and calls the Logic App for the product
   that raised it, a responder: the first route, in priority order, that names one of the
   incident's alert products, or the default responder when none does. An incident whose products
   are all ones you have said need no ticket goes to `skipped` instead, which raises none and says
   so on the incident and in the table: see
   [No ticket, by design](modules/soar/README.md#no-ticket-by-design).
3. A responder builds a ticket in a form no ticket system owns, and calls the one Logic App for the
   ticket system in use, `ticket-servicenow` or `ticket-jira`. Only that Logic App knows the ticket
   system. A responder can raise its tickets in a destination of their own: the Microsoft Purview
   responder's are confidential, and belong where only the people cleared to see them can read
   them.
4. Every step writes a row to the custom log table `SocIncidents_CL` in the Sentinel workspace,
   and sets the Logic Apps' client tracking id to the correlation id, so one id follows an incident
   through every run, every row and the ticket.
5. A second automation rule runs `dispatcher` again when the incident's status, severity or owner
   changes, or an alert is added to it. `dispatcher` finds the ticket on the ledger and calls
   `sync`, which tells the ticket what changed, closes it with the incident, and reopens it or
   carries it on in a new ticket when the incident needs an open one again. One run at a time
   holds an incident, so one change is told once.
6. A timer, the sweep, reads Sentinel's own record of its incidents and sends any whose ticket is
   missing or out of step through `dispatcher` again, so an incident a run failed on is not lost,
   and a close the ticket system held is asked for again. It tells the ticket of an incident
   someone deleted, which nothing else can.
7. Another timer, `watch`, sends each new ticket's incident through `dispatcher` again about 5, 15,
   35 and 75 minutes after the ticket opened, so `sync` names on the ticket the alerts and entities
   Microsoft Sentinel added after it opened.
8. Tickets that are not for an incident come in through `intake`: an Azure Monitor alert, from an
   action group, or a request from any other caller, raised where a named destination says (another
   ServiceNow table or Jira project), or where new tickets go.

[modules/soar](modules/soar/README.md) has the design in full.
[docs/servicenow.md](docs/servicenow.md) connects a ServiceNow instance, and
[docs/jira.md](docs/jira.md) a Jira Cloud site. [docs/defender.md](docs/defender.md) covers the
Microsoft Defender portal, and the one step an admin runs there before the first SOAR apply.
[docs/intake-secure-webhook.md](docs/intake-secure-webhook.md) shows how to switch off intake's
signed URL, and have the action group sign in instead.

![Libre DevOps - SOC Accelerator Diagram](docs/diagrams/export/soc-accelerator-SOC-Accelerator.svg)

## The stacks

An environment has the three numbered stacks and one SOAR stack.

| Stack | What it deploys |
| --- | --- |
| `stacks/01-platform` | Resource group, the Microsoft Sentinel workspace with the `SocIncidents_CL` table, data collection endpoint and rule, the ledger storage account and table behind its firewall, and the diagnostic settings that send every log to the Sentinel workspace |
| `stacks/02-content` | Content Hub solutions, workbooks, data connectors, analytics rules and watchlists |
| `stacks/03-observability` | A portal dashboard that pins every resource in the estate, the Logic Apps in a section of their own with a row for each role, with the data collection rule's, the ledger's and the Logic Apps' metrics, and Azure Monitor alerts over `SocIncidents_CL`, the Logic App run logs and `SentinelHealth`. `all` applies it after the SOAR |
| `stacks/soar-servicenow-oidc` | The whole SOAR, raising its tickets in ServiceNow and signing in to it with a managed identity |
| `stacks/soar-jira` | The whole SOAR, raising its tickets in Jira Cloud through the Forge app in `apps/jira` |
| `stacks/urbac` | Microsoft Defender XDR unified RBAC: the SOC's custom roles, each assigned to one security group over the data sources it names. Tenant-wide, opt in, and never part of `all`: see [Defender unified RBAC](#defender-unified-rbac) |

A SOAR stack is the Logic Apps (the dispatcher, the product responders, skipped, the ticket Logic
App, sync, the sweep, watch and intake), the ticket identity, the roles, the Sentinel connection and the
automation rules.
Each one is a short call to [modules/soar](modules/soar/README.md) with the settings of its ticket
system, so the SOAR is the same whichever system holds the tickets. The SOAR stacks give their
resources the same names, so an environment has one at a time.

Beside the stacks, `apps/jira` holds the one piece that is not Terraform: a small Forge app that
runs on a Jira Cloud site and lets the Jira ticket Logic App sign in with its managed identity.

Each stack is a Terraform root configuration with its own state. The numbered stacks are applied
in number order and the SOAR stack after them. A stack finds what another made by its name, in its
`upstream.tf` and nowhere else. The environment is the Terraform workspace (`dev`, `tst`, `uat`,
`ppd`, `prd`), and every name follows the
[Libre DevOps naming convention](https://libredevops.org/docs/documents/azure-naming-convention/):
in `dev`, the platform's resource group is `rg-ldo-uks-dev-001` and the Sentinel workspace
`log-ldo-uks-dev-001`.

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
[The module's README](modules/soar/README.md#microsoft-defender-xdr-component-by-component) has the
exact product names, the source of each, and both behaviours.

## Defender unified RBAC

`stacks/urbac` gives the people in the SOC their access to Microsoft Defender XDR and Microsoft
Sentinel through unified RBAC, from a role model kept in the repository: twenty roles by function
(reader, three analyst tiers, lead, engineers, administrators, auditor), each assigned to one
Microsoft Entra ID security group over the data sources it names, never every data source. A
Python tool checks the model against twelve rules (separation of duties among them) and writes it
out as tables for review. [The stack's README](stacks/urbac/README.md#the-role-model) has the one to
read first: each role, the permissions it holds, and what it is used for.

It stands apart from the estate: one deployment per tenant, applied by `urbac.yml` as a managed
identity of its own, and nothing is deployed until roles are named. A role is refused until the
Graph strings and identifiers behind it have been read from a tenant and recorded, and none have
been yet. It has not yet been applied to a real tenant. [stacks/urbac/README.md](stacks/urbac/README.md)
has the first run, in order.

## Two tiers

The same SOAR is meant to run on either of two kinds of Logic App. Only the first is built so far.

| | Get started (built) | Enterprise (to come) |
| --- | --- | --- |
| Logic Apps | Consumption, on Microsoft's shared service | Logic App Standard, on an App Service Environment in your virtual network |
| Cost | Each action that runs: a few US dollars a month while no incident arrives, most of it watch's timer | At least one Isolated v2 instance, around the clock |
| Inbound | Public endpoints that take only Microsoft Entra ID sign-ins; the ledger behind a firewall that lets in only the SOAR's Logic Apps; the dispatcher and intake open to any address, with their signed addresses as the gate | The dispatcher open only to Microsoft Sentinel's addresses and intake only to Azure Monitor's; every other Logic App reached only through its private endpoint, or not at all; the ledger and the apps' own storage on private endpoints, with public access off |
| Outbound | Microsoft's shared addresses for the region, which cannot be narrowed | Through your network: a network security group, and your own firewall |
| Use it for | Learning, trials and small estates | An estate that needs its traffic on its own network |

The get-started tier is the cheap way in, not an enterprise design. Its Logic Apps call out from
addresses every Consumption Logic App in the region shares, so nothing on the network can tell them
apart, and what keeps anyone else out is identity alone. Both tiers keep the same rules, which
shrink what can be attacked without costing a working estate anything:

- no storage account keys and no workspace keys, so the data is reached only by signing in with
  Microsoft Entra ID;
- every Logic App has its own managed identity, holding only the roles it needs, at the narrowest
  scope that holds them, or none where it needs none, and no secret is stored;
- each ticket identity can be assigned only in its own region, and only to the kind of resource its
  Logic App runs on;
- every log and metric goes to the one Sentinel workspace.

An Azure Monitor private link scope, for the enterprise tier, is to come, and will be off by default,
because an estate that does not use one already cannot simply turn it on. It changes how every
network that shares its DNS reaches Azure Monitor, so it joins a scope the estate already has, or
stays off.

The enterprise tier, on the same frame as the overview above so the two compare at a glance: the
same platform, with the SOAR on Logic App Standard in an External App Service Environment, one app
for each workflow, and the ledger and the apps' storage on private endpoints. It is a design, not
built yet: [docs/enterprise-tier.md](docs/enterprise-tier.md).

![Libre DevOps - SOC Enterprise Tier Diagram](docs/diagrams/export/soc-accelerator-Enterprise-tier.svg)

## The network boundary

No resource in the platform takes a key: every caller signs in with Microsoft Entra ID. The Sentinel
workspace and the data collection endpoint stay on public endpoints, which take nothing that is not
signed in. The ledger's storage account turns every network away, and lets in each SOAR Logic App
that reads or writes it by its own managed identity, through a resource instance rule naming that
Logic App (never a wildcard over the resource group); a caller still needs a data role on the table.
`01-platform`'s `ledger_logic_apps` lists them, and a SOAR stack refuses to plan while one of its
ledger Logic Apps is missing from the firewall. Every log goes to the one Sentinel workspace, the
ledger's own storage logs included.

There is no network security perimeter. A workspace onboarded to Microsoft Sentinel cannot join
one, and a perimeter keeps its members' logs inside it, so the ledger's own logs could not reach
Sentinel.

![Libre DevOps - SOC Network Boundary Diagram](docs/diagrams/export/soc-accelerator-Network-boundary.svg)

### The enterprise tier (design, not built yet)

On an App Service Environment the network is a boundary as well as identity. Each workflow is an app
of its own. Coming in, the ASE subnet's network security group admits HTTPS from outside only from
Microsoft Sentinel's and Azure Monitor's action group service tags; the dispatcher's access
restriction admits only Sentinel's, and intake's only the action group's. Every other app takes
calls only through its private endpoint, from an app holding a role to fetch its callback URL, or
takes none at all. No scm site takes anything from outside. The ledger and the apps' own storage
have public access off and are reached through private endpoints. Going out, the network security
group allows, in order, the private endpoints, Microsoft Entra ID, Azure Resource Manager, the
region's managed connectors and Azure Monitor, and refuses everything else. Points not settled yet,
with the whole design, are in [docs/enterprise-tier.md](docs/enterprise-tier.md).

![Libre DevOps - SOC Enterprise Ingress Diagram](docs/diagrams/export/soc-accelerator-Enterprise-ingress.svg)

![Libre DevOps - SOC Enterprise Egress Diagram](docs/diagrams/export/soc-accelerator-Enterprise-egress.svg)

## Running it

You need bash, Python 3, Node.js 22 or later, [just](https://just.systems), Terraform 1.17.3 (with
[tenv](https://github.com/tofuutils/tenv) or [tfenv](https://github.com/tfutils/tfenv), which read
`.terraform-version`), [tflint](https://github.com/terraform-linters/tflint),
[trivy](https://github.com/aquasecurity/trivy), [gitleaks](https://github.com/gitleaks/gitleaks),
[ldo-go](https://github.com/libre-devops/ldo-go-cli) and, for the unified RBAC tool,
[uv](https://docs.astral.sh/uv/). To plan, apply or destroy from your own
machine you also need [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell),
the [LibreDevOpsHelpers](https://www.powershellgallery.com/packages/LibreDevOpsHelpers) module
(`just update-ldo-pwsh` installs it), the
[Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) and, to check each plan against
the same policies the deploy workflow does, [Conftest](https://www.conftest.dev). The recipes run in
bash: on Windows, run them from Git Bash or WSL.

```sh
git clone https://github.com/libre-devops/azure-soc-accelerator.git
cd azure-soc-accelerator
just tools     # which of the tools are on this machine
just check     # every stack and module formatted, initialised without its backend, and valid
```

| Recipe | What it does |
| --- | --- |
| `just tools` | Lists the tools the recipes need, and the version of each one found |
| `just stacks` | Lists the stacks, and the order `all` takes them in for an apply and for a destroy |
| `just check` (or `just validate`) | Checks every stack and module is formatted, initialises it without its backend, and validates it |
| `just fmt` | Formats every stack and module |
| `just lint` | Runs tflint in every stack and module, with the azurerm ruleset and Terraform's recommended rules |
| `just scan` | Runs trivy's misconfiguration checks, and checks the Jira app's dependencies for known vulnerabilities; a HIGH or CRITICAL finding fails |
| `just render` | Renders every Logic App definition from its template into `build/definitions` |
| `just gate` | Renders the definitions, checks each with `ldo-go logicapp check --strict --schema`, then runs the scenario tests |
| `just test` | Runs `terraform test` in every stack and module that has tests |
| `just test-scripts` | Runs the scripts' own tests, against a stand-in on your machine, and the rename on a copy of the repository |
| `just test-app` | Runs the Jira app's tests, against stand-ins for Microsoft Entra ID's signing keys and for Jira |
| `just pwsh-analyze` | Runs PSScriptAnalyzer over the PowerShell scripts |
| `just secrets` | Scans the working tree for secrets with gitleaks |
| `just dashes` | Fails on an en dash or em dash in any file: the house style writes a comma, a colon or brackets instead |
| `just ci` | All of the checks: everything CI runs, and the tests |
| `just rebrand` (or `just brand`) | Renames the estate for your organisation: see [Making it yours](#making-it-yours) |
| `just rebrand-check` | Renames a copy of the estate in a temporary folder and runs `just ci` there, to prove it passes its checks under other names; changes nothing here |
| `just diagrams` | Exports each page of the draw.io diagrams as an SVG, with podman (or `just container=docker diagrams`) |
| `just clean` | Removes what Terraform and the recipes leave behind: `.terraform` folders, plan files, rendered definitions, the unified RBAC tool's environment |
| `just update-ldo-pwsh` | Installs LibreDevOpsHelpers, or updates it to the newest |
| `just defender-unified-actions` | Adds Microsoft's UnifiedActions service principal to the signed-in tenant if it is missing, once per tenant: see [docs/defender.md](docs/defender.md) |
| `just servicenow-setup` | Sets the ServiceNow instance up to accept the ticket identity, with the ids looked up in Azure; `--dry-run` shows what it would write |
| `just servicenow-choices` | Lists the state and severity values the instance's table takes, and changes nothing |
| `just servicenow-ticket <ticket>` | Shows a ticket, by its number or its correlation id, and whether the ticket identity raised it; changes nothing |
| `just servicenow-teardown` | Deactivates the users setup made for ticket identities that are gone, which each destroy leaves behind; `--delete` deletes them, `--dry-run` changes nothing |
| `just plan`, `just apply`, `just destroy` | Plans, applies or destroys a stack, or all of them in order, or what a SOAR needs before its first apply (`prerequisites`): see below |
| `just urbac-lint`, `just urbac-test` | Checks the unified RBAC role model and catalogue against the twelve rules and each other, after ruff over the tool; runs the tool's tests |
| `just urbac-matrix` | Writes the role model out as tables in `stacks/urbac/docs/role-matrix.md`, and the table of each role's permissions and what it is used for in the stack's README; `--xlsx <file>` also writes a workbook for review |
| `just urbac-diff`, `just urbac-discover` | Read the tenant's unified RBAC roles through Microsoft Graph and change nothing: compare them with the model, or propose catalogue entries from roles made by hand for discovery |
| `just e2e` | Proves a deployed SOAR end to end with a test incident: see [Proving it works](#proving-it-works) |
| `just incident-raise`, `just incident-close <number>` | Raises a test incident, or closes an incident, and waits for its ticket to open or close |
| `just incident-delete <number>` | Deletes a test incident (one whose title starts "End-to-end test", and no other), to see what is done about an incident Sentinel no longer has |
| `just incident-trace <number>` | Shows what happened to an incident: its Logic App runs, its comments and its rows in `SocIncidents_CL`; changes nothing |
| `just payload-save <number>` | Saves what each Logic App was called with for a test incident to `build/payloads`, with every id, name and address of the deployment replaced, for the scenario tests; `--alert <correlation id>` does the same for an alert |
| `just alert-e2e` | Proves intake end to end with a test alert from the health action group: see [Proving it works](#proving-it-works) |
| `just rehearse <responder>` | Runs a responder end to end with an incident Microsoft Sentinel raises itself, from a rehearsal rule: see [Proving it works](#proving-it-works) |
| `just suite` | Proves everything a deployed SOAR does, each behaviour on a test incident of its own, against the real ticket system: see [Proving it works](#proving-it-works) |
| `just query <file>` | Runs a KQL file in the environment's workspace, such as an analytics rule's query, and changes nothing |
| `just query-cases` | Proves the five queries that read an incident's state (the sweep's, watch's, the alert's for an incident with no ticket, and the dashboard's for a close a ticket system is holding and for the incidents left without a ticket by design) on made-up incidents in the environment workspace's own query engine: it reads nothing from the workspace and changes nothing. With `--demo` it needs no deployment and no sign-in: the queries run in Microsoft's public demonstration workspace, which is sent the made-up rows and nothing else |

The checks walk `stacks/*/`, each stack's `prerequisites/` and `modules/*/`, so a new stack or
module needs no change to the justfile, and every Terraform call runs the version in
`.terraform-version`. None of them signs in to Azure.

### Deploying from your own machine

`just plan`, `just apply` and `just destroy` run the stacks through LibreDevOpsHelpers, the
PowerShell module the deploy workflow's action is built on, with `scripts/Invoke-SocStack.ps1`. Each
stack gets what the workflow gives it: the format check, init against the remote state under the
same key, the workspace, validate, tflint, trivy, the plan, the Conftest policies against the plan,
then the apply. tflint reads every folder under a stack's, so a stack's `prerequisites` folder is
initialised first, with no backend, here and in the workflows: it need never have been applied
from the machine that runs the stack. One check goes further than the workflow's: before the apply, ldo-go
(`ldo-go logicapp validate`) sends each Logic App the plan creates or changes to Azure's own
validate endpoint, with the values the plan gives it, and nothing is applied if Azure would refuse
one or cannot be asked. Azure enforces limits the offline checks cannot see, such as how long a
trigger's description may be. A Logic App that calls one the same plan creates waits for the next
plan, because Azure cannot check a call to a Logic App that does not exist yet
(`scripts/validate_plan_workflows.py`). The first apply of a new environment is checked by none of
this: the resource group the Logic Apps go in does not exist until that apply, so Azure has nowhere
to validate them. There the offline gate is the only fence, which is why `just gate` holds every
definition to each limit an apply has been refused for (a description of a trigger or of an action
is at most 1,024 characters, for one). The state account's firewall is opened to your address for
the run and shut again afterwards, whatever happens; a new rule takes up to a minute to apply, so
the first init waits for it. State is read and written with your Microsoft Entra ID sign-in, never a
storage key, so the state account can keep shared keys off; you need Storage Blob Data Contributor
on it.

```sh
az login
export TFSTATE_RESOURCE_GROUP=<resource group> TFSTATE_STORAGE_ACCOUNT=<account> TFSTATE_BLOB_CONTAINER=<container>
export TF_VAR_servicenow_instance_url=https://example.service-now.com TF_VAR_servicenow_audience=api://<application id>

just apply prerequisites        # once, before the ServiceNow SOAR: its app registration
just plan                       # all the stacks in dev, with the SOAR for ServiceNow
just apply platform             # one stack
just soar=jira apply soar       # the SOAR for Jira
just workspace=tst destroy all  # everything in tst, the dashboard first and the platform last
SOC_PRINT_ONLY=1 just destroy   # the stacks in the order a destroy would take them, and nothing else
```

`stack` is `all`, `platform`, `content`, `observability`, `soar` or `prerequisites`. `workspace` is
the environment (`TF_WORKSPACE` sets it too), and `soar` names the SOAR stack without its `soar-`
(`SOC_SOAR` sets it too). `prerequisites` is what that SOAR needs before its first apply, kept in a
folder inside it: for ServiceNow, the app registration ServiceNow accepts tokens for, whose
`servicenow_audience` output is the one above, and for Jira (`just soar=jira apply prerequisites`)
the one the Forge app accepts them for. Someone who may create app registrations applies it,
once for each environment; `all` never takes it, and a destroy of `all` leaves it for
`just destroy prerequisites`. `urbac` and `urbac-prerequisites` are the unified RBAC stack and the
identity it runs as, which `all` never takes either: see [stacks/urbac/README.md](stacks/urbac/README.md).
The script runs on its own as well:
`pwsh scripts/Invoke-SocStack.ps1 -Operation plan -Stack all -Soar jira`.

### Proving it works

`just e2e` proves a deployed SOAR in the environment `workspace` names. It raises a test incident in
the Sentinel workspace, waits for the responder's comment that names the ticket, closes the
incident, waits for `sync` and the ticket Logic App to close the ticket, then waits for the rows in
`SocIncidents_CL` that record both, which arrive a few minutes after the runs. Any failed run or
failed row fails it, and an incident whose ticket did not open is left open to look at. It raises
and closes a real ticket in the ticket system the SOAR uses. It runs as your Azure CLI sign-in,
which needs Microsoft Sentinel Responder on the workspace and Reader on the SOAR's resource group.
Deleting a test incident needs Microsoft Sentinel Contributor.

```sh
just e2e                          # one test incident, through the responder its product routes to
just e2e --responder identity     # through one responder, by the label route:identity
just incident-raise --no-description --severity Informational   # an incident with as little as Sentinel accepts
just incident-trace 42            # every run, comment and row for incident 42
just incident-close 42            # close it, and wait for its ticket to close
just incident-delete 42           # delete a test incident, as someone deleting one in Sentinel would
just servicenow-ticket SIR0010001 # the ticket itself, read from the instance
just query stacks/02-content/rules/unapproved-role-assignment.kql   # what the rule would raise now
```

`just alert-e2e` does the same for alerts. The health action group sends its test alert to the
`intake` Logic App, as Azure Monitor sends a log search alert in the common alert schema; it is sent
to intake alone, not to the action group's email addresses. The script waits for the ticket, sends
intake the same alert resolved, as Azure Monitor does when an alert clears, and waits for intake's
note on the ticket. Intake never closes an alert's ticket, so the test ticket stays open: close it
by hand when you are done. Azure gives every test alert the same alert id, so intake keeps one
ticket for all of them, and a later run notes that ticket again while it is open. Once it has been
closed, the action group's alert still proves it reaches intake; the script then sends intake the
same alert under a new id, which raises a ticket of its own, and resolves that one. So it can be
run as often as you like. It needs Monitoring Contributor on the platform's resource group, to have
the action group send its test, and Reader on the SOAR's. The alert under a new id is sent to
intake from your machine, so with `intake_allowed_caller_ips` set, your address has to be on it for
the run.

`just rehearse` proves what a test incident made by hand cannot. An incident created through the
API has no alerts and no entities, so it never shows what a responder writes on a ticket for its
product, or what happens when an alert joins an incident that already has a ticket. With
`rehearsal_rules` set in `02-content`, the workspace keeps a rule for each responder named, turned
off, that raises a made-up alert carrying the kinds of entity that responder reads.
`just rehearse endpoint` turns that rule on, waits for Microsoft Sentinel to raise the incident and
for its ticket, checks the incident went to `responder-endpoint`, waits for the rule's next alert
to join the incident and for the ticket to be told of it, turns the rule off again, and closes the
incident. `just rehearse all` does every responder the workspace has a rule for at the same time.
Each rehearsal raises and closes one real ticket and takes about twenty minutes. It needs
Microsoft Sentinel Contributor on the workspace, to turn a rule on and off.
[stacks/02-content](stacks/02-content/README.md#rehearsals) says what each rule raises and why it is
safe to keep.

`just suite` proves the rest. `just e2e` shows that a ticket opens and closes; the suite runs every
behaviour the SOAR has, each on a test incident of its own and all at the same time, and says which
held:

| Scenario | What it proves |
| --- | --- |
| `open-close` | A ticket opens for an incident and closes with it, and one ticket holds it |
| `no-description` | An incident with no description still gets a ticket that has one |
| `confidential` | An incident for the `purview` responder is raised as confidential, and its rows in `SocIncidents_CL` say so |
| `route-<key>` | Each other responder takes an incident labelled `route:<key>` |
| `skipped` | An incident labelled `route:skipped` gets no ticket, and a comment and a row that say so; run again it is left as it is; with the label taken off, its next change raises its ticket and the comment gives way to the ticket's |
| `severity` | A change of severity is told to the ticket in a note, and the ticket's own severity stays as it was raised |
| `owner` | A change of owner is told to the ticket in a note |
| `reopen` | A reopened incident reopens its ticket, or is carried on in a new one where the ticket system keeps a closed ticket closed |
| `closed-by-hand` | A ticket someone closed while its incident is open is carried on at the incident's next change |
| `held-close` | A close the ticket system refuses is held and told to the ticket once, and goes through when the sweep asks again |
| `deleted` | The ticket of a deleted incident is told once, by the sweep |
| `again` | The dispatcher run a second time on an incident raises no second ticket |
| `at-once` | A change that two runs carry at the same moment is told to the ticket once: one run waits for the other, and says how long the two ran together |
| `request` | A caller's own ticket request through intake raises a ticket once, notes it and closes it, and intake refuses an id shaped like an incident's or an alert's, a destination the deployment does not have, and a request that is neither shape it takes |
| `alert` | An Azure Monitor alert raises a ticket through intake, and its resolving is noted, as `just alert-e2e` |
| `rehearsal-<key>` | Each rehearsal rule the workspace has, as `just rehearse` |

```sh
just suite                            # everything: about 40 minutes, and about 28 real tickets
just suite --list                     # the scenarios this environment has
just suite --only severity reopen     # some of them
just suite --skip rehearsal alert     # all but some: route and rehearsal name every one of theirs
```

Each scenario is judged on what Microsoft Sentinel, the Logic Apps' runs and `SocIncidents_CL` show.
Given the ticket system's administrator sign-in in the environment, it also reads each ticket in the
ticket system itself: that it is open or closed, what its notes say, that its severity was not
written again, and that one ticket carries the incident's correlation id. `closed-by-hand` and
`held-close` have to act there, so they are not run without it. For ServiceNow the sign-in is
`SERVICENOW_INSTANCE_URL` and `SERVICENOW_PASSWORD` (and `SERVICENOW_USERNAME`, `admin` if unset),
as for `just servicenow-setup`; for Jira it is `JIRA_SITE_URL`, `JIRA_EMAIL` and `JIRA_API_TOKEN`.
Nothing is asked for at a prompt, a sign-in is sent only to that https address, and it has to be
the ticket system the SOAR raises its tickets in. The suite closes no ticket by hand but one a test
raised.

A scenario that fails leaves its incident and its ticket as they are, and names the incident for
`just incident-trace`. One that needs something the environment does not have is not run, and the
summary says what it needed. `held-close` and `deleted` set the pace: each waits out the sweep's
waiting period (`sweep.grace_minutes`, 20 by default) before it runs the sweep. Every ticket is
closed again, the deleted incident's and the alert's by hand when the suite has the sign-in. The
suite needs Microsoft Sentinel Contributor on the workspace and Logic App Contributor on the SOAR's
resource group, and for `alert` Monitoring Contributor on the platform's. `request` reads the signed
address of intake's trigger, which Logic App Contributor allows, holds it in memory and never
prints it. The suite has run against a deployment that raises its tickets in ServiceNow; with Jira
it has run only against a stand-in, and so has its newest scenario, `skipped`, with either.

`scripts/soc_live.py` is the script behind the incident, alert and rehearsal recipes, and
`scripts/soc_suite.py` the one behind `just suite`; `--help` lists everything each takes.

### With Terraform alone

Each stack has a `backend_override.tf.example`, a local backend for a plan without the remote state.
Git ignores the copy:

```sh
cp stacks/01-platform/backend_override.tf.example stacks/01-platform/backend_override.tf
terraform -chdir=stacks/01-platform init -reconfigure
terraform -chdir=stacks/01-platform workspace select -or-create dev
terraform -chdir=stacks/01-platform plan
```

## Deploying from GitHub

`deploy.yml` and `destroy.yml` run only by hand, for one stack or all of them, in one environment,
with the SOAR stack the `soar` box names.
They sign in through [libre-devops/terraform-azure](https://github.com/libre-devops/terraform-azure)
with OIDC, so no secret is stored; the action also runs tflint and trivy on each stack, and Conftest
policies on each plan. They read these variables, set on the repository or, to give an environment its own
subscription or state, on that GitHub environment:

| Variable | What it holds |
| --- | --- |
| `AZURE_CLIENT_ID` | The client id of the identity the workflows sign in as |
| `AZURE_TENANT_ID` | That identity's tenant |
| `AZURE_SUBSCRIPTION_ID` | The subscription the stacks are applied to |
| `TFSTATE_RESOURCE_GROUP` | The resource group of the state storage account |
| `TFSTATE_STORAGE_ACCOUNT` | The state storage account: the action opens its firewall to the runner for the run, and closes it after |
| `TFSTATE_BLOB_CONTAINER` | The blob container that holds the state |
| `SERVICENOW_INSTANCE_URL` | For `soar-servicenow-oidc`: the ServiceNow instance tickets are raised in, such as `https://example.service-now.com` |
| `SERVICENOW_AUDIENCE` | For `soar-servicenow-oidc`: the audience the ticket identity asks for a token for, `api://<application id>`: see [docs/servicenow.md](docs/servicenow.md) |
| `JIRA_WEB_TRIGGER_URL` | For `soar-jira`: the web trigger of the Forge app on your Jira site: see [docs/jira.md](docs/jira.md) |
| `JIRA_AUDIENCE` | For `soar-jira`: the audience the ticket identity asks for a token for, `api://<application id>` |
| `JIRA_PROJECT` | For `soar-jira`: the key of the Jira project issues are raised in |
| `URBAC_CLIENT_ID` | For `urbac.yml`: the client id of the managed identity `stacks/urbac/prerequisites` makes, which it signs in as |
| `URBAC_ROLES` | For `urbac.yml`: the unified RBAC roles to deploy, as a JSON list; unset, none |
| `URBAC_CREATE_GROUPS`, `URBAC_GROUP_OBJECT_IDS`, `URBAC_GROUP_OWNER_OBJECT_IDS`, `URBAC_SENTINEL_WORKSPACE_NAMES` | For `urbac.yml`: the stack's other inputs, as JSON: see [stacks/urbac/README.md](stacks/urbac/README.md#inputs) |
| `URBAC_WORKSPACE`, `URBAC_RUNS_ON`, `URBAC_SIGN_IN` | For `urbac.yml`: the Terraform workspace its state is kept in (`prd` unset), the runner as JSON (GitHub-hosted unset) and `managed-identity` to sign in as the runner's own identity (OIDC unset) |

The ticket system values are addresses and names, not credentials. A run's log shows the plan, and
so those values, to anyone who may read the log, which for a public repository is everyone. The
two addresses and the two audiences can be set as secrets of the same names instead, and GitHub
then masks them in the log.

Each job runs in the GitHub environment named like the Terraform workspace, so the environment's
protection rules hold for every run, and the identity's federated credential names that
environment as its subject (`repo:<owner>/azure-soc-accelerator:environment:dev`, for example).
The identity needs the roles to create what the stacks create, role assignments among them. Each
stack keeps its own state, under the key `azure-soc-accelerator-stacks-<folder>.tfstate`, in each
workspace.

`urbac.yml` plans, applies or destroys `stacks/urbac` and nothing else, by hand, in the GitHub
environment `urbac`, as the managed identity the stack's prerequisites make. It runs the role
model's lint before the plan, and a destroy goes ahead only once `urbac` is typed to confirm it. It
can run on your own runners, as their managed identity:
[stacks/urbac/README.md](stacks/urbac/README.md#running-it) has both ways.

## Making it yours

`just rebrand` renames the estate for your organisation in one go. `brand.toml` holds the names it
has now, so the rename can be run again later, and run back.

```sh
just rebrand --short cso --loc euw --location westeurope --dry-run    # what would change
just rebrand --short cso --loc euw --location westeurope \
  --repository https://github.com/contoso/contoso-soc \
  --display-name "Contoso SOC" --owners "@contoso/soc-engineering"
just ci
```

| Parameter | Renames |
| --- | --- |
| `--short`, `--loc` | The organisation and region codes in every resource name (`rg-cso-euw-dev-001`, `sacsoeuwdev001`), and the defaults of the `short` and `loc` variables |
| `--location` | The Azure region: the `location` variables' defaults, and every place the tests name it |
| `--repository` | Every link to the repository, and its name on its own: the state key prefix, the `deployed_repo` default and the `Application` tag |
| `--display-name` | The title |
| `--owners` | The code owners in `.github/CODEOWNERS` |

A name left out keeps its current value. `LICENSE` is never changed, since the MIT licence requires
its notice to stay with the code, and the modules, actions and tools the estate uses keep their own
names. Rename before the first apply: a resource's name is part of what it is in Azure, so new
names on an estate that exists replace every resource in it. Replace the Libre DevOps logo at the
top of this page by hand, if you wish.

A resource name is renamed as it is written and in capitals (`RG-CSO-EUW-DEV-001`), since Azure
compares names without regard to case and gives some back in capitals. A name in any other mix of
cases is not guessed at: the rename lists each place and ends with an error, for you to finish by
hand.

To see whether the estate passes its checks under your names before you change anything:

```sh
just rebrand-check --short cso --loc euw --location westeurope    # rename a copy, run just ci there
just rebrand-check -- just test                                   # the example names, another command
```

It copies the repository's own files (what git tracks, and what it would) to a temporary folder,
renames the copy, runs `just ci` there and removes it; `--keep` leaves it for you to look at. A
name left out takes the example above, not the estate's own, so every kind of name is renamed. The
copy has no `.terraform` folders, so each stack is initialised afresh: allow about ten minutes,
and less with `TF_PLUGIN_CACHE_DIR` set. CI does the same on every change, with the tests, so a
test that only passes under today's names is caught before someone renames the estate.

## What is checked

| Check | What it catches | Run it with |
| --- | --- | --- |
| Format | a Terraform file not in Terraform's own layout | `just check`, CI |
| Validate | a stack that does not initialise without its backend, or is not valid | `just check`, CI |
| tflint | Terraform's recommended rules and the azurerm ruleset, over each stack and the module calls it makes | `just lint`, CI |
| trivy | a HIGH or CRITICAL misconfiguration | `just scan`, CI |
| Logic App definitions | what Azure would reject in a rendered definition, or what would fail once it runs, given the parameters and connections the stack supplies; a warning fails too | `just gate`, CI |
| Scenarios | a definition that takes the wrong path: each one is run offline against a made-up incident with every call mocked, and the path taken and what was sent are asserted | `just gate`, CI |
| Tests | a stack or module that no longer plans from nothing, plans the wrong things, or takes a setting it should refuse, with every provider mocked | `just test`, CI |
| Script tests | a script that sends the wrong thing, or makes something twice; a rename that misses a name, touches what it should not, or cannot be run back | `just test-scripts`, CI |
| A renamed estate | a test, a render or a check that passes only under the names the estate has now, and would fail for whoever renames it | `just rebrand-check`; CI, with the tests |
| PowerShell | a PSScriptAnalyzer error or warning in the deploy script | `just pwsh-analyze`, CI |
| App tests | a token the Jira app should refuse and does not, or an operation that does the wrong thing in Jira | `just test-app`, CI |
| Unified RBAC model | a role that breaks one of the twelve rules, a permission catalogue out of step with the model, a role matrix out of date, or a fault in the tool, with Microsoft Graph replaced by a stand-in | `just urbac-lint`, `just urbac-test`, CI |
| Dependencies | an npm package the Jira app depends on, or a Python package the unified RBAC tool depends on, with a known vulnerability | `just scan`, CI |
| Secrets | a key, token or password in the working tree, or in any commit | `just secrets`, CI |
| CodeQL | security and quality findings in the workflows, the scripts and the Jira app | CI and weekly |
| Dependency review | a pull request that adds a dependency with a known advisory | CI, on pull requests |
| OpenSSF Scorecard | how the repository is kept: pinned dependencies, token permissions, branch protection | weekly |

Every action is pinned by commit SHA, every tool CI downloads by version and SHA-256, and every npm
package by the hash in the app's lock file. Renovate opens a pull request for each new version of a
module, provider, action, tool or package, on Saturday mornings, three days after its release.

## Diagrams

The pages are draw.io's, in [docs/diagrams/soc-accelerator.drawio](docs/diagrams/soc-accelerator.drawio).
Edit the file in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG
with the diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [SOC Accelerator](docs/diagrams/export/soc-accelerator-SOC-Accelerator.svg) | What each stack builds in the get-started tier, where it sits, and the paths between them. |
| [Enterprise tier](docs/diagrams/export/soc-accelerator-Enterprise-tier.svg) | The same view for the enterprise tier: the SOAR on Logic App Standard in an App Service Environment, and its private endpoints. Design, not built yet. |
| [Incident to ticket](docs/diagrams/export/soc-accelerator-Incident-to-ticket.svg) | What happens to one incident, in order, and what the dispatcher decides. |
| [Network boundary](docs/diagrams/export/soc-accelerator-Network-boundary.svg) | What reaches the get-started tier, and what is refused. |
| [Enterprise ingress](docs/diagrams/export/soc-accelerator-Enterprise-ingress.svg) | What can reach the SOAR on an App Service Environment, and where everything else is refused. Design, not built yet. |
| [Enterprise egress](docs/diagrams/export/soc-accelerator-Enterprise-egress.svg) | What the SOAR on an App Service Environment reaches going out, rule by rule. Design, not built yet. |
| [Ticket sign-in](docs/diagrams/export/soc-accelerator-Ticket-sign-in.svg) | How a ticket Logic App signs in with no secret, what keeps its identity in place, and why it can touch nothing in Azure. |
| [Stacks](docs/diagrams/export/soc-accelerator-Stacks.svg) | The stacks of one environment, the order they run in, the SOAR stacks to choose from, and the two tiers. |

Each stack also has pages of its own, drawn from that stack's code, in its `docs/diagrams` folder and
shown in its README. `just diagrams` exports them along with these.

| Stack | Its pages |
| --- | --- |
| [01-platform](stacks/01-platform/README.md) | What the platform builds and what the other stacks take from it, who may reach the ledger, and how a row reaches `SocIncidents_CL`. |
| [02-content](stacks/02-content/README.md) | The Sentinel content and what is on by default, and how a role assignment becomes an incident. |
| [03-observability](stacks/03-observability/README.md) | What raises each alert and where it goes, the dashboard section by section, and its Logic Apps section row by row. |
| [soar-servicenow-oidc](stacks/soar-servicenow-oidc/README.md) | The SOAR with ServiceNow: what it builds, one incident to a ticket, the responders, sync, sweep and watch, the sign-in, and every role it grants. |
| [soar-jira](stacks/soar-jira/README.md) | The same six pages for the SOAR with Jira. |
| [urbac](stacks/urbac/README.md) | Defender unified RBAC: what the stack reads and makes, how its workflow signs in and what its identity holds, and the nine steps of the first run in a tenant. |

## Layout

```text
stacks/01-platform/           the Sentinel workspace, data collection, the ledger and its firewall
stacks/02-content/            what raises incidents: solutions, rules, connectors, watchlists, workbooks
stacks/03-observability/      the dashboard and the alerts
stacks/soar-servicenow-oidc/  the SOAR for ServiceNow, signed in to with a managed identity
stacks/soar-jira/             the SOAR for Jira Cloud
stacks/urbac/                 Defender unified RBAC: the role model, the stack, its identity and its tool
modules/soar/                 the SOAR itself: the Logic Apps, the identities and how Sentinel runs them
modules/soar/workflows/       the Logic App definitions, as a module that creates nothing
apps/jira/                    the Forge app that lets the Jira ticket Logic App sign in with its identity
docs/                         connecting a ticket system, and the Defender portal
docs/diagrams/                the draw.io diagrams, and each page exported as an SVG
scripts/                      rendering the definitions, deploying, renaming, and the one-time setup steps
tests/                        the scenario tests for the definitions, and the scripts' tests
.github/workflows/            CI, CodeQL, dependency review, Scorecard, the manual deploy and destroy, and urbac
brand.toml                    the names the estate goes by, which just rebrand changes
justfile                      the checks, the rename and the deploy, as just recipes
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Each pull request fills in the template, passes CI, and is
reviewed by the people in [CODEOWNERS](.github/CODEOWNERS). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE).
