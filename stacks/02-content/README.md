# 02-content

Microsoft Sentinel content for the workspace that `01-platform` creates and onboards: Content Hub
solutions, workbooks, data connectors, the subscription activity log, and one analytics rule with
the watchlist it reads. Nothing here needs a Microsoft Defender XDR licence. Anything that needs a
licence or a directory role is behind an `enable_` variable that is off by default.

## Before you apply

- Apply `01-platform` first, in the same Terraform workspace. This stack finds the resource group
  and the Microsoft Sentinel workspace by name (see `upstream.tf`), and the names come from
  `terraform.workspace`.
- Contributor on the subscription that holds the workspace covers everything that is on by
  default. The connectors that need a directory role say so below.

## What it deploys

| What | Module | Notes |
| --- | --- | --- |
| Content Hub solutions | `libre-devops/sentinel-content-hub-solution/azapi` | `content_hub_solutions`. Installs templates only; see below. |
| Workbooks | `libre-devops/sentinel-workbook/azurerm` | The module's four baseline workbooks (incident overview, identity sign-in analysis, ingestion health, detection activity), plus any in `workbooks`. Tune or drop a baseline one with `workbook_baseline_overrides`. |
| Activity log export | `libre-devops/diagnostic-settings/azurerm` | A subscription diagnostic setting that sends the activity log to the `AzureActivity` table. |
| Data connectors | `libre-devops/sentinel-data-connector/azurerm` | Each behind its own switch, all off by default. |
| Watchlist `wl-approved-deployers` | `libre-devops/sentinel-watchlist/azapi` | Rows from `watchlists/approved-deployers.csv`. Retries Sentinel's "does not exist" answer for a watchlist it has just created, which can last a while after the workspace is recreated. |
| Analytics rule | `libre-devops/sentinel-alert-rule/azurerm` | Query from `rules/unapproved-role-assignment.kql`. |
| Rehearsal rules | `libre-devops/sentinel-alert-rule/azurerm`, `libre-devops/sentinel-automation-rule/azurerm` | None unless `rehearsal_rules` names responders. Each is created turned off: see [Rehearsals](#rehearsals). |

What the stack adds to the workspace, and what stays off until its switch is set:

![Libre DevOps - Sentinel Content Diagram](docs/diagrams/export/02-content-Sentinel-content.svg)

## Switches

| Variable | Default | Brings in | Needs | Cost to leave on |
| --- | --- | --- | --- | --- |
| `enable_activity_log` | `true` | `AzureActivity` for each subscription in `activity_log_subscription_ids` (default: the workspace's subscription) | `Microsoft.Insights/diagnosticSettings/write` on each subscription | Free: a Microsoft Sentinel free data source |
| `enable_entra_id_connector` | `false` | Microsoft Entra ID Protection alerts (`SecurityAlert`) | Security Administrator or Global Administrator; Microsoft Entra ID P2 for the alerts | Free to ingest |
| `enable_microsoft_365_connector` | `false` | Exchange, SharePoint and Teams audit (`OfficeActivity`) | Security Administrator or Global Administrator; Microsoft 365 on the tenant | Free to ingest |
| `enable_defender_for_cloud_connector` | `false` | Microsoft Defender for Cloud alerts (`SecurityAlert`) | A paid Defender for Cloud plan, or no alerts arrive | Free to ingest; the plan is billed by Defender for Cloud |
| `enable_defender_xdr_connector` | `false` | Microsoft Defender XDR incidents and alerts (`SecurityIncident`, `SecurityAlert`) | A Defender XDR licence; Security Administrator or Global Administrator. Leave off on a workspace connected to the Microsoft Defender portal, which owns this connector there | Free to ingest |
| `enable_threat_intelligence_connector` | `false` | Microsoft Defender Threat Intelligence indicators | `threat_intelligence_lookback_date`; no licence or directory role | Billed as ingestion; an earlier lookback date imports more |
| `enable_role_assignment_rule` | `true` | Runs the example rule; when `false` it is deployed disabled | The deploying identities in the watchlist (see below) | None of its own |
| `rehearsal_rules` | `[]` | For each responder named, one rehearsal rule, turned off, and one automation rule that tags its incidents | A SOAR stack to rehearse; Microsoft Sentinel Contributor to run a rehearsal | None while a rule is off; a rehearsal raises one real ticket |

The roles are Microsoft Entra ID roles held by the identity that applies the stack. Azure refuses
the tenant connectors without one, and refuses the Defender XDR connector on a tenant without the
licence.

The Entra ID connector carries ID Protection alerts only. Sign-in and audit logs (`SigninLogs`,
`AuditLogs`) reach a workspace through a tenant diagnostic setting, which this stack does not create,
so the `identity-signin-analysis` baseline workbook stays empty without one. Drop it with
`workbook_baseline_overrides = { "identity-signin-analysis" = { enabled = false } }` if you prefer.

Azure refuses a second diagnostic setting that sends the same activity log category from the same
subscription to the same workspace. If the subscription already exports its activity log to this
workspace, set `enable_activity_log = false`.

With the defaults the only data ingested is `AzureActivity`, which is free. Content Hub solutions,
workbooks and analytics rules have no charge of their own.

## Content Hub solutions

A solution installs templates: analytics rule, workbook and playbook templates, and a data
connector page. None of them runs or ingests until it is turned on. The
`content_hub_solutions_with_connector_pages` output names the installed solutions that ship a
connector page.

The default list needs no licence and no directory role:

| Content id | Solution |
| --- | --- |
| `azuresentinel.azure-sentinel-solution-azureactivity` | Azure Activity: rule templates, hunting queries and workbooks over `AzureActivity` |
| `azuresentinel.azure-sentinel-solution-sentinelsoaressentials` | Sentinel SOAR Essentials: playbook and workbook templates |
| `microsoftsentinelcommunity.azure-sentinel-solution-sochandbook` | SOC Handbook: workbook templates |

The solution that matches each connector, to add to `content_hub_solutions` when you turn the
connector on:

| Connector | Content id |
| --- | --- |
| Microsoft Entra ID | `azuresentinel.azure-sentinel-solution-azureactivedirectory` |
| Microsoft 365 | `azuresentinel.azure-sentinel-solution-office365` |
| Microsoft Defender for Cloud | `azuresentinel.azure-sentinel-solution-microsoftdefenderforcloud` |
| Microsoft Defender XDR | `azuresentinel.azure-sentinel-solution-microsoft365defender` |
| Threat intelligence | `azuresentinel.azure-sentinel-solution-threatintelligence-updated` |

Each content id is the `publisherId` and `offerId` from the solution's `SolutionMetadata.json` in the
[Azure/Azure-Sentinel](https://github.com/Azure/Azure-Sentinel/tree/master/Solutions) repository,
joined with a dot. The plan fails with a clear message if the catalog does not have an id, or flags
it deprecated (set `allow_deprecated = true` on it to install it anyway).

## The example rule and watchlist

The pattern to copy for estate-owned content: the query and the rows live in their own files and
are read with `file()`, so they can be linted and tested without Terraform.

- `rules/unapproved-role-assignment.kql` finds role assignments in `AzureActivity` written by a
  caller that is not on the watchlist. It is plain KQL: paste it into Logs in the workspace to run
  it.
- `watchlists/approved-deployers.csv` holds the approved callers, keyed on `Caller`. A person
  appears as a sign-in name; a service principal or managed identity appears as its object id. The
  two rows in it are examples: replace them with the identities that deploy the estate, or every
  deployment that assigns a role raises an incident.

The rule runs hourly over two hours and keeps only events that arrived in the last hour, so a late
event is still seen and no event alerts twice. It maps the caller (by name and by object id), the
caller's IP address and the role assignment resource as entities, and the MITRE ATT&CK tactics
Persistence and Privilege Escalation with technique T1098 (Account Manipulation). It raises one
alert per assignment and groups alerts from the same caller into one incident over six hours.

The watchlist alias appears in both `locals.tf` and the query; a `check` warns at plan if they
differ. The rule's id is derived from when the stack first created it, because Sentinel refuses a
new rule with the id of one deleted recently, which would otherwise break a destroy then apply.

How a role assignment by a caller not on the watchlist becomes an incident, up to where the SOAR
stack's automation rules take it:

![Libre DevOps - Sentinel Content Detection Diagram](docs/diagrams/export/02-content-Role-assignment-to-incident.svg)

## Rehearsals

A test incident made through the API has no alerts and no entities, so it cannot show what a
responder writes on a ticket for its product. A rehearsal rule can: it is a scheduled analytics
rule whose query returns one made-up row, mapped to the kinds of entity one responder reads, so
Microsoft Sentinel itself raises an incident with an alert and entities on it, in a tenant that has
none of the products.

How a rehearsal runs, up to where the SOAR stack's automation rules take the tagged incident:

![Libre DevOps - Sentinel Content Rehearsal Diagram](docs/diagrams/export/02-content-Rehearsal-to-incident.svg)

```hcl
rehearsal_rules = ["endpoint", "identity", "purview"]
```

(`export TF_VAR_rehearsal_rules='["endpoint","identity","purview"]'` for the `just` recipes.) None
exists unless you name it. The names are the responders `modules/soar` ships:

| Responder | What its alert carries |
| --- | --- |
| `cloud` | An Azure resource, a cloud application, an account and an IP address |
| `default` | An account, an IP address and a URL |
| `email` | A mail message, the mailbox it reached and a URL |
| `endpoint` | A device, an account, a file, its hash and a process |
| `identity` | An account and an IP address |
| `purview` | An account, a file, a device, a mailbox, a mail message, a URL and a cloud application |
| `xdr` | An account, a device, an IP address, a URL, a file, its hash and a domain |

**Running one.** `just rehearse endpoint` turns the rule on, waits for its incident and the ticket,
checks the incident went to `responder-endpoint`, waits for the rule's next alert to join the
incident and for the ticket to be told of it, turns the rule off again, and closes the incident,
which closes the ticket. `just rehearse all` does every responder the workspace has a rule for, at
the same time. A rehearsal raises and closes one real ticket, takes about twenty minutes, and needs
Microsoft Sentinel Contributor on the workspace. It stops before turning anything on when the rule
has no room left under its limit, or when an incident from an earlier rehearsal is still open, and
says which.

**How the incident reaches its responder.** A scheduled rule's alerts say they come from Microsoft
Sentinel, which no route names, so on their own they would all go to the default responder. An
alert cannot be given a product's name instead: once a workspace is in the Microsoft Defender
portal, Microsoft drops an alert that names one of its own products, and no incident is made. So
each rule has an automation rule that tags its incidents `rehearsal` and `route:<responder>`, and
the route tag is what tells the dispatcher to send an incident to a responder whatever raised it.
The tagging rules run at `rehearsal_automation_rule_order` (10), ahead of a SOAR stack's own rules
(100 by default), so the tag is on the incident when the dispatcher is run. The default responder's
rehearsal carries no route tag: it reaches that responder the way an incident from an unlisted
product does, by matching no route.

**Why Microsoft Defender does not merge them.** In a workspace that is in the Microsoft Defender
portal, Defender places every alert: alerts that share an entity go into one incident whichever
rule raised them, and a rule's own grouping settings do not stop it. The rehearsals share their
made-up account and device, so two run at once made one incident, which went to one responder (the
incident the other had raised was closed with the tag `Redirected`, and its ticket closed as
merged, which is the SOAR doing what it should). So each rehearsal rule's description starts with
`#DONT_CORR#`, Microsoft's tag for leaving a rule out of correlation: its alerts are then placed by
the rule's own grouping and nothing else. The tag is read only at the very start of the
description, and means nothing in a workspace that is not in that portal. `just rehearse` checks
that the incident holds no other rule's alerts, and says so when it does. Only the rehearsal rules
carry the tag: a detection's alerts belong in the incident Defender builds.

**Why it is safe to keep.**

- Every rule is created turned off, and every apply turns it off again. Only `just rehearse` turns
  one on, and it turns it off however the rehearsal ends.
- Each rule limits itself: its query counts the alerts it has raised in the last two hours and
  returns nothing once there are four, so a rule left on cannot flood the ticket system. It runs
  every five minutes, and its alerts join one open incident for five hours, so a rule left on
  raises a new ticket every five hours at most, not one a run.
- Every value is made up. Names are under `example.com`, the IP address is from a range kept for
  documentation, the Azure resource is in a subscription of all zeros, and the file hash is that of
  an empty file. The queries are in `rules/rehearsal` and read no table of the product they stand
  in for: paste one into Logs to see its row.
- The alerts are Low, and named "Rehearsal (<responder>): a made-up alert about ...", so nobody
  mistakes one for the real thing.

**A responder of your own.** Add its key to `rehearsal_catalogue` in `rehearsal.tf`, with the
entities it reads, and a query beside the others that gives those entities' columns. A `check`
warns at plan if a rule maps a column its query does not give, or counts its alerts by another
name than the rule gives them.

**What a rehearsal has shown in Azure.** `just rehearse all` has run against a deployment whose
workspace is in the Microsoft Defender portal. Microsoft Sentinel took every rule, with its row
from a `datatable`, and mapped each kind of entity from it. A rule that is turned on runs at once,
as a new rule does, and not at its next interval. The dispatcher is given the incident with the
tag the earlier automation rule added, which Microsoft's pages do not say. An alert that joins by
the rule's grouping starts the SOAR's rule for a changed incident, and the ticket is told of it.
One thing is still to be seen: a rule left on reaching its limit and raising nothing more. The
count the limit reads from `SecurityAlert` is as the rule expects.

Two things Microsoft Sentinel does that the rules and `just rehearse` allow for:

- Its stable API versions refuse a rule with more than five entity mappings, though a rule can
  hold ten, so a rule of seven is read and written back through a preview version, as Terraform's
  provider writes it.
- It refuses a rule sent back with the time it was last changed, so that is left out.

## Not in this stack

- User and entity behaviour analytics, anomalies and the other Microsoft Sentinel settings: no
  libre-devops module exposes them yet.
- Microsoft Entra ID sign-in and audit logs: a tenant diagnostic setting, not a Sentinel connector.
- Anything that needs Microsoft Defender XDR, such as custom detection rules, which arrive later as
  their own stack.
- Logic Apps, the automation rules that run them, the dashboard and the alerts, which other stacks
  own.

## Outputs

`workbook_ids`, `alert_rule_ids`, `watchlist_ids`, `data_connector_ids`,
`content_hub_solution_ids`, `content_hub_installed_versions`,
`content_hub_solutions_with_connector_pages` and `activity_log_diagnostic_setting_ids`: each a map,
described in `outputs.tf`.

## Diagrams

The pages are draw.io's, in [docs/diagrams/02-content.drawio](docs/diagrams/02-content.drawio).
Edit the file in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG
with the diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [Sentinel content](docs/diagrams/export/02-content-Sentinel-content.svg) | What the stack adds to the workspace `01-platform` made: the watchlist, the analytics rule, the three Content Hub solutions, the four baseline workbooks, the five data connectors (all off by default), the rehearsal rules and their automation rules (none unless named) and the activity log's diagnostic setting. |
| [Role assignment to incident](docs/diagrams/export/02-content-Role-assignment-to-incident.svg) | How the example rule turns a role assignment by a caller not on the watchlist into an incident: what it reads, when it fires, and how it groups alerts. It stops where the SOAR stack's automation rules take over. |
| [Rehearsal to incident](docs/diagrams/export/02-content-Rehearsal-to-incident.svg) | How a rehearsal runs: `just rehearse` turns the rule on, the rule limits itself by counting its own alerts, every alert joins one incident, and the automation rule tags it `rehearsal` and `route:<responder>`. It stops where the SOAR stack's automation rules take over. |
