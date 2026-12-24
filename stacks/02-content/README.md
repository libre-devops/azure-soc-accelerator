# 02-content

Microsoft Sentinel content for the workspace that `01-platform` creates and onboards: Content Hub
solutions, workbooks, data connectors, the subscription activity log, and one analytics rule with
the watchlist it reads. Nothing in this stack needs a Microsoft Defender XDR licence. Anything that
needs a licence or a directory role is behind an `enable_` variable that defaults to off.

## Prerequisites

- Apply `01-platform` first, in the same Terraform workspace. This stack looks up the resource group
  and the Microsoft Sentinel workspace by name (see `upstream.tf`), and the names are derived from
  `terraform.workspace`.
- Contributor on the subscription that contains the workspace is enough for everything that is on by
  default. Connectors that need a directory role are marked under Switches.

## What it deploys

| What | Module | Notes |
| --- | --- | --- |
| Content Hub solutions | `libre-devops/sentinel-content-hub-solution/azapi` | `content_hub_solutions`. Installs templates only; see below. |
| Workbooks | `libre-devops/sentinel-workbook/azurerm` | The module's four baseline workbooks (incident overview, identity sign-in analysis, ingestion health, detection activity), plus any in `workbooks`. Adjust or disable a baseline workbook with `workbook_baseline_overrides`. The module ships [eleven more](https://github.com/libre-devops/terraform-azurerm-sentinel-workbook#workbooks) that are off by default: naming one in `workbook_baseline_overrides`, for example `{ "shift-handover" = {} }`, adds it. |
| Activity log export | `libre-devops/diagnostic-settings/azurerm` | A subscription diagnostic setting that sends the activity log to the `AzureActivity` table. |
| Data connectors | `libre-devops/sentinel-data-connector/azurerm` | Each has its own switch, and all are off by default. |
| Watchlist `wl-approved-deployers` | `libre-devops/sentinel-watchlist/azapi` | Rows from `watchlists/approved-deployers.csv`. The module retries Sentinel's "does not exist" answer for a watchlist it has just created, which can last a while after the workspace is recreated. |
| Analytics rule | `libre-devops/sentinel-alert-rule/azurerm` | Query from `rules/unapproved-role-assignment.kql`. |
| Rehearsal rules | `libre-devops/sentinel-alert-rule/azurerm`, `libre-devops/sentinel-automation-rule/azurerm` | None unless `rehearsal_rules` lists responders. Each is created disabled: see [Rehearsals](#rehearsals). |

![Libre DevOps - Sentinel Content Diagram](docs/diagrams/export/02-content-Sentinel-content.svg)

## Feature flags

| Variable | Default | Brings in | Needs | Cost to leave on |
| --- | --- | --- | --- | --- |
| `enable_activity_log` | `true` | `AzureActivity` for each subscription in `activity_log_subscription_ids` (default: the workspace's subscription) | `Microsoft.Insights/diagnosticSettings/write` on each subscription | Free. It is a Microsoft Sentinel free data source |
| `enable_entra_id_connector` | `false` | Microsoft Entra ID Protection alerts (`SecurityAlert`) | Security Administrator or Global Administrator; Microsoft Entra ID P2 for the alerts | Free to ingest |
| `enable_microsoft_365_connector` | `false` | Exchange, SharePoint and Teams audit (`OfficeActivity`) | Security Administrator or Global Administrator; Microsoft 365 on the tenant | Free to ingest |
| `enable_defender_for_cloud_connector` | `false` | Microsoft Defender for Cloud alerts (`SecurityAlert`) | A paid Defender for Cloud plan; without one, no alerts arrive. This is the subscription-based connector. For a workspace in the Microsoft Defender portal, Microsoft says to use the tenant-based connector instead, which this stack does not create: see [Defaults that stop a test](../../docs/defender-testing.md#defaults-that-stop-a-test) | Free to ingest; the plan is billed by Defender for Cloud |
| `enable_defender_xdr_connector` | `false` | Microsoft Defender XDR incidents and alerts (`SecurityIncident`, `SecurityAlert`) | A Defender XDR licence; Security Administrator or Global Administrator. Leave it off on a workspace connected to the Microsoft Defender portal, because the portal owns this connector there | Free to ingest |
| `enable_insider_risk_connector` | `false` | Microsoft Purview Insider Risk Management alerts (`SecurityAlert`). It brings in alerts, not incidents: see [Insider risk incidents](../../docs/defender-testing.md#insider-risk-incidents) | Security Administrator or Global Administrator; Microsoft 365 E5, or the Compliance or Insider Risk Management add-on; Export alerts turned on in Insider Risk Management settings | Billed as ingestion unless Microsoft says otherwise: its list of free data sources does not name these alerts |
| `enable_threat_intelligence_connector` | `false` | Microsoft Defender Threat Intelligence indicators | `threat_intelligence_lookback_date`; no licence or directory role | Billed as ingestion; an earlier lookback date imports more |
| `enable_role_assignment_rule` | `true` | Runs the example rule; when `false` the rule is deployed disabled | The deploying identities in the watchlist (see below) | None for the rule itself |
| `rehearsal_rules` | `[]` | For each responder listed, one rehearsal rule, created disabled, and one automation rule that tags its incidents | A SOAR stack to rehearse; Microsoft Sentinel Contributor to run a rehearsal | None while a rule is disabled; a rehearsal raises one real ticket |

The roles are Microsoft Entra ID roles held by the identity that applies the stack. Azure rejects
the tenant connectors without one, and rejects the Defender XDR connector on a tenant without the
licence.

The Entra ID connector brings in ID Protection alerts only. Sign-in and audit logs (`SigninLogs`,
`AuditLogs`) reach a workspace through a tenant diagnostic setting, which this stack does not
create, so the `identity-signin-analysis` baseline workbook stays empty without one. You can disable
it with `workbook_baseline_overrides = { "identity-signin-analysis" = { enabled = false } }`.

Azure rejects a second diagnostic setting that sends the same activity log category from the same
subscription to the same workspace. If the subscription already exports its activity log to this
workspace, set `enable_activity_log = false`.

With the defaults, the only data ingested is `AzureActivity`, which is free. Content Hub solutions,
workbooks and analytics rules are not charged for.

## Content Hub solutions

A solution installs templates: analytics rule, workbook and playbook templates, and a data connector
page. None of them runs or ingests data until you enable it. The
`content_hub_solutions_with_connector_pages` output lists the installed solutions that include a
connector page.

The default list needs no licence and no directory role:

| Content id | Solution |
| --- | --- |
| `azuresentinel.azure-sentinel-solution-azureactivity` | Azure Activity: rule templates, hunting queries and workbooks over `AzureActivity` |
| `azuresentinel.azure-sentinel-solution-sentinelsoaressentials` | Sentinel SOAR Essentials: playbook and workbook templates |
| `microsoftsentinelcommunity.azure-sentinel-solution-sochandbook` | SOC Handbook: workbook templates |

When you turn a connector on, add its matching solution to `content_hub_solutions`:

| Connector | Content id |
| --- | --- |
| Microsoft Entra ID | `azuresentinel.azure-sentinel-solution-azureactivedirectory` |
| Microsoft 365 | `azuresentinel.azure-sentinel-solution-office365` |
| Microsoft Defender for Cloud | `azuresentinel.azure-sentinel-solution-microsoftdefenderforcloud` |
| Microsoft Defender XDR | `azuresentinel.azure-sentinel-solution-microsoft365defender` |
| Threat intelligence | `azuresentinel.azure-sentinel-solution-threatintelligence-updated` |

Each content id is the `publisherId` and `offerId` from the solution's `SolutionMetadata.json` in
the [Azure/Azure-Sentinel](https://github.com/Azure/Azure-Sentinel/tree/master/Solutions)
repository, joined with a dot. The plan fails with a clear message if the catalog does not have an
id, or if the catalog flags it as deprecated. Set `allow_deprecated = true` on a deprecated solution
to install it anyway.

## Example rule and watchlist

This is the pattern to copy for content your estate owns. The query and the rows are kept in their
own files and read with `file()`, so they can be linted and tested without Terraform.

- `rules/unapproved-role-assignment.kql` finds role assignments in `AzureActivity` written by a
  caller that is not on the watchlist. It is plain KQL, so you can paste it into Logs in the
  workspace and run it.
- `watchlists/approved-deployers.csv` lists the approved callers, keyed on `Caller`. A person
  appears as a sign-in name, and a service principal or managed identity appears as its object id.
  The two rows in the file are examples. Replace them with the identities that deploy the estate,
  otherwise every deployment that assigns a role raises an incident.

The rule runs hourly over the last two hours and keeps only events that arrived in the last hour, so
a late event is still picked up and no event alerts twice. It maps the caller (by name and by object
id), the caller's IP address and the role assignment resource as entities, and sets the MITRE ATT&CK
tactics Persistence and Privilege Escalation with technique T1098 (Account Manipulation). It raises
one alert per assignment and groups alerts from the same caller into one incident over six hours.

The watchlist alias appears in both `locals.tf` and the query, and a `check` warns at plan time if
they differ. The rule's id is derived from the time the stack first created it. Sentinel rejects a
new rule that reuses the id of a recently deleted one, which would otherwise break a destroy
followed by an apply.

From a role assignment by a caller not on the watchlist to an incident, up to where the SOAR stack's
automation rules take over:

![Libre DevOps - Sentinel Content Detection Diagram](docs/diagrams/export/02-content-Role-assignment-to-incident.svg)

## Rehearsals

A test incident created through the API has no alerts and no entities, so it cannot show what a
responder writes on a ticket for its product. A rehearsal rule can. It is a scheduled analytics rule
whose query returns one made-up row, mapped to the entity types one responder reads. Microsoft
Sentinel itself then raises an incident with an alert and entities on it, even in a tenant that has
none of the products.

A rehearsal, up to where the SOAR stack's automation rules pick up the tagged incident:

![Libre DevOps - Sentinel Content Rehearsal Diagram](docs/diagrams/export/02-content-Rehearsal-to-incident.svg)

```hcl
rehearsal_rules = ["endpoint", "identity", "purview"]
```

For the `just` recipes, use `export TF_VAR_rehearsal_rules='["endpoint","identity","purview"]'`. No
rehearsal rule exists unless you list its responder. The names are the responders `modules/soar`
ships:

| Responder | Entities on its alert |
| --- | --- |
| `cloud` | An Azure resource, a cloud application, an account and an IP address |
| `default` | An account, an IP address and a URL |
| `email` | A mail message, the mailbox it reached and a URL |
| `endpoint` | A device, an account, a file, its hash and a process |
| `identity` | An account and an IP address |
| `purview` | An account, a file, a device, a mailbox, a mail message, a URL and a cloud application |
| `xdr` | An account, a device, an IP address, a URL, a file, its hash and a domain |

### Running a rehearsal

`just rehearse endpoint` does the following:

1. Enables the rule, and waits for its incident and the ticket.
2. Checks that the incident went to `responder-endpoint`.
3. Waits for the rule's next alert to join the incident, and for the ticket to be updated with it.
4. Disables the rule again.
5. Closes the incident, which closes the ticket.

`just rehearse all` runs every responder the workspace has a rule for, at the same time. A rehearsal
raises and closes one real ticket, takes about twenty minutes, and needs Microsoft Sentinel
Contributor on the workspace. It stops before enabling anything, and reports why, if the rule has no
room left under its limit or an incident from an earlier rehearsal is still open.

### How the incident reaches its responder

A scheduled rule's alerts have Microsoft Sentinel as their product, which no route matches, so on
their own they would all go to the default responder. An alert cannot be given a product's name
instead. Once a workspace is in the Microsoft Defender portal, Microsoft drops an alert whose
product name is one of its own products, and no incident is created.

Each rehearsal rule therefore has an automation rule that tags its incidents `rehearsal` and
`route:<responder>`. The route tag makes the dispatcher send the incident to that responder,
regardless of what raised it. The tagging rules run at `rehearsal_automation_rule_order` (10), ahead
of a SOAR stack's own rules (100 by default), so the tag is already on the incident when the
dispatcher runs. The default responder's rehearsal has no route tag. It reaches that responder as an
incident from an unlisted product does, by matching no route.

### Why Microsoft Defender does not merge them

In a workspace that is in the Microsoft Defender portal, Defender decides which incident each alert
goes into. Alerts that share an entity go into one incident regardless of the rule that raised them,
and a rule's own grouping settings do not prevent it. The rehearsals share their made-up account and
device, so two rehearsals run at the same time produced one incident, which went to one responder.
The incident the other rule had raised was closed with the tag `Redirected`, and its ticket was
closed as merged, which is the correct SOAR behaviour.

Each rehearsal rule's description therefore starts with `#DONT_CORR#`, Microsoft's tag for excluding
a rule from correlation. Its alerts are then grouped only by the rule's own grouping settings. The
tag is read only at the very start of the description, and has no effect in a workspace that is not
in the Defender portal. `just rehearse` checks that the incident contains no other rule's alerts,
and reports it if it does. Only the rehearsal rules have the tag, because a detection's alerts
belong in the incident Defender builds.

### A workspace newly connected to the Defender portal

A tenant that uses the Microsoft Defender portal connects a new workspace to it some minutes after
the workspace is created. In one deployment this took about ten minutes. Until then Microsoft
Sentinel creates the incidents. Afterwards Defender creates them, and it does not add an alert to an
incident that Sentinel created. A rule whose first alert came before the connection therefore gets a
second incident for its next alert, and the first incident never receives another alert.

`just rehearse` handles this. When the rule's first incident was created by Sentinel and a later one
by Defender, it closes the first, which closes its ticket, and continues with the second. The result
reports both incidents. An incident's `providerName` shows which service created it:

| `providerName` | Created by |
| --- | --- |
| `Azure Sentinel` | Microsoft Sentinel |
| `Microsoft XDR` | Microsoft Defender |

### Why it is safe to keep

- Every rule is created disabled, and every apply disables it again. Only `just rehearse` enables a
  rule, and it disables the rule again however the rehearsal ends.
- Each rule limits itself. Its query counts the alerts the rule has raised in the last two hours and
  returns no rows once there are four, so a rule left enabled cannot flood the ticket system. The
  count is one run behind, because Microsoft Sentinel runs a scheduled rule on data that ends five
  minutes before the run. A rule left enabled therefore raises five alerts and then stops. The rule
  runs every five minutes and its alerts join one open incident for five hours, so a rule left
  enabled raises at most one new ticket every five hours, not one per run.
- Every value is made up. Names are under `example.com`, the IP address is from a range reserved for
  documentation, the Azure resource is in a subscription of all zeros, and the file hash is the hash
  of an empty file. The queries are in `rules/rehearsal` and do not read any table of the product
  they imitate. Paste one into Logs to see its row.
- The alerts are Low severity and are titled "Rehearsal (<responder>): a made-up alert about ...",
  so they are not mistaken for real alerts.

### Rehearsing your own responder

To rehearse a responder you have added, add its key to `rehearsal_catalogue` in `rehearsal.tf` with
the entities it reads, and add a query next to the others that returns those entities' columns. A
`check` warns at plan time if a rule maps a column its query does not return, or if its query counts
the rule's alerts under a different name from the one the rule gives them.

### What rehearsals have verified in Azure

`just rehearse all` has been run against a deployment whose workspace is in the Microsoft Defender
portal. It showed that:

- Microsoft Sentinel accepts every rule, with its row from a `datatable`, and maps each entity type
  from it.
- A rule that is enabled runs immediately, as a new rule does, and not at its next interval.
- The dispatcher receives the incident with the tag the earlier automation rule added, which
  Microsoft's documentation does not state.
- An alert that joins through the rule's grouping triggers the SOAR's rule for a changed incident,
  and the ticket is updated with it.
- A rule left enabled raises five alerts, five minutes apart, and then stops.
- A rule's first alert, raised before a new workspace was connected to the Defender portal, became
  an incident created by Microsoft Sentinel. The rule's later alerts went into a second incident,
  created by Defender.

The rules and `just rehearse` work around two Microsoft Sentinel behaviours:

- Its stable API versions reject a rule with more than five entity mappings, although a rule can
  have ten. A rule with seven is therefore read and written back through a preview version, as
  Terraform's provider writes it.
- It rejects a rule that is sent back with the time it was last changed, so that field is left out.

## Out of scope

- User and entity behaviour analytics, anomalies and the other Microsoft Sentinel settings. No
  libre-devops module exposes them yet. Turn UEBA on in the Defender portal after deploying:
  [UEBA and the behaviours layer](../../docs/defender.md#ueba-and-the-behaviours-layer) has the
  steps.
- Microsoft Entra ID sign-in and audit logs. These need a tenant diagnostic setting, not a Sentinel
  connector.
- Anything that needs Microsoft Defender XDR, such as custom detection rules. These are planned as a
  separate stack.
- Logic Apps, the automation rules that run them, the dashboard and the alerts. Other stacks own
  these.

## Outputs

`workbook_ids`, `alert_rule_ids`, `watchlist_ids`, `data_connector_ids`, `content_hub_solution_ids`,
`content_hub_installed_versions`, `content_hub_solutions_with_connector_pages` and
`activity_log_diagnostic_setting_ids`. Each is a map, described in `outputs.tf`.

## Diagrams

The diagrams are draw.io pages in
[docs/diagrams/02-content.drawio](docs/diagrams/02-content.drawio). Edit the file in draw.io, then
run `just diagrams` to export each page to `docs/diagrams/export` as an SVG with the diagram
embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Sentinel content](docs/diagrams/export/02-content-Sentinel-content.svg) | What the stack adds to the workspace `01-platform` created: the watchlist, the analytics rule, the three Content Hub solutions, the four baseline workbooks, the five data connectors (all off by default), the rehearsal rules and their automation rules (none unless listed) and the activity log's diagnostic setting. |
| [Role assignment to incident](docs/diagrams/export/02-content-Role-assignment-to-incident.svg) | How the example rule turns a role assignment by a caller not on the watchlist into an incident: what it reads, when it fires, and how it groups alerts. It ends where the SOAR stack's automation rules take over. |
| [Rehearsal to incident](docs/diagrams/export/02-content-Rehearsal-to-incident.svg) | How a rehearsal runs: `just rehearse` enables the rule, the rule limits itself by counting its own alerts, every alert joins one incident, and the automation rule tags it `rehearsal` and `route:<responder>`. It ends where the SOAR stack's automation rules take over. |
