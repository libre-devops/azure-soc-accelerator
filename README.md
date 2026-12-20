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

## Status

Built and checked offline; not yet applied to Azure.

- The checks below run on your own machine and in CI with no sign-in. Nothing in this repository
  has been deployed or tested against a real subscription, ServiceNow instance or Jira site yet,
  and the deploy and destroy workflows have not been run.
- ServiceNow and Jira are the ticket systems so far, and one deployment can have either or both.
  GitHub Issues is to come, as one more ticket system Logic App behind the same responders.
- The Logic Apps are Consumption first, as the cheapest way to run them. Running the same
  definitions on Logic App Standard in an App Service Environment is to come.

## How it works

1. Microsoft Sentinel raises an incident, and an automation rule runs one Logic App, `dispatcher`.
2. `dispatcher` takes one correlation id for the incident (the Sentinel incident's resource name, a
   GUID), reads the incident's row in an Azure Storage table (the ledger), decides what the
   incident needs (open a ticket, resume a claim that stalled, tell the ticket what changed, or
   nothing), claims the incident by inserting its row, and calls the Logic App for the product
   that raised it, a responder.
3. A responder builds a ticket in a form no ticket system owns, and calls the one Logic App for the
   ticket system in use, `ticket-servicenow` or `ticket-jira`. Only that Logic App knows the ticket
   system.
4. Every step writes a row to the custom log table `SocIncidents_CL` in the Sentinel workspace,
   and sets the Logic Apps' client tracking id to the correlation id, so one id follows an incident
   through every run, every row and the ticket.
5. A timer, the sweep, reads Sentinel's own record of its incidents and sends any whose ticket is
   missing or out of step through `dispatcher` again, so an incident a run failed on is not lost.

[stacks/03-soar](stacks/03-soar/README.md) has the design in full.
[docs/servicenow.md](docs/servicenow.md) connects a ServiceNow instance, and
[docs/jira.md](docs/jira.md) a Jira Cloud site.

<!-- BEGIN_ARCHITECTURE_DIAGRAM: the architecture diagram goes here, in place of the line below. -->
*The architecture diagram goes here.*
<!-- END_ARCHITECTURE_DIAGRAM -->

## The stacks

| Stack | What it deploys |
| --- | --- |
| `stacks/01-platform` | Resource group, the Microsoft Sentinel workspace with the `SocIncidents_CL` table, data collection endpoint and rule, the ledger storage account and table, a network security perimeter and its access log workspace |
| `stacks/02-content` | Content Hub solutions, workbooks, data connectors, analytics rules and watchlists |
| `stacks/03-soar` | The Logic Apps (the dispatcher, the product responders, a ticket Logic App for each ticket system, sync and the sweep), their identities and roles, the Sentinel connection and the automation rules |
| `stacks/04-observability` | A portal dashboard and Azure Monitor alerts over `SocIncidents_CL`, the Logic App run logs and `SentinelHealth` |

Beside the stacks, `apps/jira` holds the one piece that is not Terraform: a small Forge app that
runs on a Jira Cloud site and lets the Jira ticket Logic App sign in with its managed identity.

Each stack is a Terraform root configuration with its own state, applied in number order. A later
stack finds what an earlier one made by its name, in its `upstream.tf` and nowhere else. The
environment is the Terraform workspace (`dev`, `tst`, `uat`, `ppd`, `prd`), and every name follows
the [Libre DevOps naming convention](https://libredevops.org/docs/documents/azure-naming-convention/):
in `dev`, the platform's resource group is `rg-ldo-uks-dev-001` and the Sentinel workspace
`log-ldo-uks-dev-001`.

## Quick start

You need bash, Python 3, Node.js 22 or later, [just](https://just.systems), Terraform 1.17.3 (with
[tenv](https://github.com/tofuutils/tenv) or [tfenv](https://github.com/tfutils/tfenv), which read
`.terraform-version`), [tflint](https://github.com/terraform-linters/tflint),
[trivy](https://github.com/aquasecurity/trivy), [gitleaks](https://github.com/gitleaks/gitleaks),
[ldo-go](https://github.com/libre-devops/ldo-go-cli) and, to plan or apply, the
[Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli).

```sh
git clone https://github.com/libre-devops/azure-soc-accelerator.git
cd azure-soc-accelerator
az login       # for a plan or an apply: the checks need no sign-in
just check     # every stack formatted, initialised without its backend, and valid
```

| Recipe | What it does |
| --- | --- |
| `just check` | Checks every stack is formatted, initialises it without its backend, and validates it |
| `just fmt` | Formats every stack |
| `just lint` | Runs tflint in every stack, with the azurerm ruleset and Terraform's recommended rules |
| `just scan` | Runs trivy's misconfiguration checks, and checks the Jira app's dependencies for known vulnerabilities; a HIGH or CRITICAL finding fails |
| `just render` | Renders every Logic App definition from its template into `build/definitions` |
| `just gate` | Renders the definitions, checks each with `ldo-go logicapp check --strict --schema`, then runs the scenario tests |
| `just test` | Runs `terraform test` in every stack that has tests |
| `just test-scripts` | Runs the scripts' own tests, against a stand-in on your machine |
| `just test-app` | Runs the Jira app's tests, against stand-ins for Microsoft Entra ID's signing keys and for Jira |
| `just secrets` | Scans the working tree for secrets with gitleaks |
| `just ci` | All of the above but `fmt` and `render` |

The recipes walk `stacks/*/`, so a new stack needs no change to the justfile, and every Terraform
call runs the version in `.terraform-version`.

### A plan from your own machine

Each stack has a `backend_override.tf.example`, a local backend for a plan without the remote state.
Git ignores the copy:

```sh
cp stacks/01-platform/backend_override.tf.example stacks/01-platform/backend_override.tf
terraform -chdir=stacks/01-platform init -reconfigure
terraform -chdir=stacks/01-platform workspace select -or-create dev
terraform -chdir=stacks/01-platform plan
```

## Deploying from GitHub

`deploy.yml` and `destroy.yml` run only by hand, for one stack or all of them, in one environment.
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
| `SERVICENOW_INSTANCE_URL` | The ServiceNow instance `stacks/03-soar` raises tickets in, such as `https://example.service-now.com`. Setting it is what deploys the ServiceNow ticket Logic App |
| `SERVICENOW_AUDIENCE` | The audience ServiceNow's ticket identity asks for a token for, `api://<application id>`: see [docs/servicenow.md](docs/servicenow.md) |
| `JIRA_WEB_TRIGGER_URL` | The web trigger of the Forge app on your Jira site. Setting it is what deploys the Jira ticket Logic App: see [docs/jira.md](docs/jira.md) |
| `JIRA_AUDIENCE` | The audience Jira's ticket identity asks for a token for, `api://<application id>` |
| `JIRA_PROJECT` | The key of the Jira project issues are raised in |
| `TICKET_SYSTEM` | Where new tickets are raised, `servicenow` or `jira`. Needed only when both are set up |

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

## What is checked

| Check | What it catches | Run it with |
| --- | --- | --- |
| Format | a Terraform file not in Terraform's own layout | `just check`, CI |
| Validate | a stack that does not initialise without its backend, or is not valid | `just check`, CI |
| tflint | Terraform's recommended rules and the azurerm ruleset, over each stack and the module calls it makes | `just lint`, CI |
| trivy | a HIGH or CRITICAL misconfiguration | `just scan`, CI |
| Logic App definitions | what Azure would reject in a rendered definition, or what would fail once it runs, given the parameters and connections the stack supplies; a warning fails too | `just gate`, CI |
| Scenarios | a definition that takes the wrong path: each one is run offline against a made-up incident with every call mocked, and the path taken and what was sent are asserted | `just gate`, CI |
| Tests | a stack that no longer plans from nothing, or plans the wrong things, with every provider mocked | `just test`, CI |
| Script tests | a script that sends the wrong thing, or makes something twice | `just test-scripts`, CI |
| App tests | a token the Jira app should refuse and does not, or an operation that does the wrong thing in Jira | `just test-app`, CI |
| App dependencies | an npm package the Jira app depends on with a known vulnerability | `just scan`, CI |
| Secrets | a key, token or password in the working tree, or in any commit | `just secrets`, CI |
| CodeQL | security and quality findings in the workflows, the scripts and the Jira app | CI and weekly |
| Dependency review | a pull request that adds a dependency with a known advisory | CI, on pull requests |
| OpenSSF Scorecard | how the repository is kept: pinned dependencies, token permissions, branch protection | weekly |

Every action is pinned by commit SHA, every tool CI downloads by version and SHA-256, and every npm
package by the hash in the app's lock file. Renovate opens a pull request for each new version of a
module, provider, action, tool or package, on Saturday mornings, three days after its release.

## Layout

```text
stacks/01-platform/          the Sentinel workspace, data collection, the ledger and the perimeter
stacks/02-content/           what raises incidents: solutions, rules, connectors, watchlists, workbooks
stacks/03-soar/              the Logic Apps and how Sentinel runs them
stacks/03-soar/workflows/    the Logic App definitions, as a module that creates nothing
stacks/04-observability/     the dashboard and the alerts
apps/jira/                   the Forge app that lets the Jira ticket Logic App sign in with its identity
docs/                        connecting a ticket system
scripts/                     rendering the definitions, and setting ServiceNow up
tests/                       the scenario tests for the definitions, and the scripts' tests
.github/workflows/           CI, CodeQL, dependency review, Scorecard, and the manual deploy and destroy
justfile                     the checks, as just recipes
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Each pull request fills in the template, passes CI, and is
reviewed by the people in [CODEOWNERS](.github/CODEOWNERS). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE).
