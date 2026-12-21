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

## Not in this stack

- User and entity behaviour analytics, anomalies and the other Microsoft Sentinel settings: no
  libre-devops module exposes them yet.
- Microsoft Entra ID sign-in and audit logs: a tenant diagnostic setting, not a Sentinel connector.
- Anything that needs Microsoft Defender XDR, such as custom detection rules, which arrive later as
  their own stack.
- Logic Apps, automation rules, the dashboard and the alerts, which other stacks own.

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
| [Sentinel content](docs/diagrams/export/02-content-Sentinel-content.svg) | What the stack adds to the workspace `01-platform` made: the watchlist, the analytics rule, the three Content Hub solutions, the four baseline workbooks, the five data connectors (all off by default) and the activity log's diagnostic setting. |
| [Role assignment to incident](docs/diagrams/export/02-content-Role-assignment-to-incident.svg) | How the example rule turns a role assignment by a caller not on the watchlist into an incident: what it reads, when it fires, and how it groups alerts. It stops where the SOAR stack's automation rules take over. |
