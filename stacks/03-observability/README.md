# 03-observability

The SOC's own health, watched from outside the Logic Apps. If a Logic App breaks, something that does
not depend on a Logic App has to say so, so this stack builds two things that run in Azure itself:

- a shared Azure portal dashboard that pins every resource in the estate and reads `SocIncidents_CL`,
  keyed on the correlation id, beside the platform's own metrics and logs;
- four Azure Monitor log search alerts (scheduled query rules), all sent to one action group.

It runs after `01-platform`, whose resource group and Microsoft Sentinel workspace it finds by name,
and it puts its resources in that resource group. It reads the run logs the SOAR stack sends to the
same workspace, and finds the SOAR stack's resources through Azure Resource Graph, but it needs
nothing from a SOAR stack, so it applies with or without one. `just apply all` takes it last, after
the SOAR, so its first apply pins the SOAR's resources too.

## The dashboard

`dshbrd-<short>-<loc>-<env>-001`, titled "SOC health (<env>)": 18 columns wide, a header, five
sections, and the journey tile at the foot. The Log Analytics tiles run the queries in `queries/`
over the Sentinel workspace, each over its own time range. The metric charts follow the dashboard's
time range, 24 hours in UTC unless it is changed in the portal ("dashboard" below).

Each section of the dashboard, top to bottom, and what it reads: Azure Resource Graph, the Sentinel
workspace's tables, or Azure Monitor metrics.

![Libre DevOps - SOC Health Dashboard Diagram](docs/diagrams/export/03-observability-Dashboard.svg)

### Estate

A tile for every resource in the platform resource group, nine to a row, each opening its resource:
the workspace and Microsoft Sentinel, the data collection endpoint and rule, the ledger's storage
account, then this stack's action group and alert rules. Two kinds are left out: the dashboard
itself, and the workbooks, whose resource names are GUIDs; the inventory lists those by title.

The tiles here and in the Logic Apps section are the resources Resource Graph found when the stack
was last applied, and the `pinned_resource_ids` output lists them in the order they are shown.
Apply the stack again after adding or removing a SOAR stack, a responder or a ticket system, and
the tiles follow. Under them, "Every resource in the estate" is a Resource Graph query over both
resource groups that runs each time the dashboard loads, so it is never out of date: each
resource's state (a Logic App's Enabled or Disabled), whether it takes traffic from public networks
(with the storage firewall's default action), whether access keys or local authentication are still
on, and its identity.

### Incidents

| Tile | What it shows | Time range |
| --- | --- | --- |
| Incidents received and tickets opened | Per hour: incidents that reached the dispatcher, and tickets opened. The lines should track each other. | 1 day |
| Decisions, and tickets by responder | Per hour: what the dispatcher decided (open, resume, sync, skip, defer), and tickets opened by each product responder. | 1 day |
| Incidents with no ticket | Open Sentinel incidents older than the grace period with no `opened` row. Should be empty. | `open_item_lookback` |
| Claims that never finished | Incidents whose latest row is `claimed` or `dispatched` and older than the grace period. Should be empty. | `open_item_lookback` |
| Minutes from incident to ticket, by responder | Median and 95th percentile wait from Sentinel creating the incident to the ticket being opened. | 7 days |
| Failures by Logic App | `failed` rows, by the Logic App that wrote them and the reason it gave. | 7 days |

### Logic Apps

The SOAR resource group, a row for each role in the order an incident meets it, each row led by a
label and each tile opening its Logic App:

| Row | What is in it |
| --- | --- |
| Dispatcher | Microsoft Sentinel's one way in, which decides from the ledger what each incident needs. |
| Responders | One for each product, each building the ticket for an incident the dispatcher has claimed. |
| Ticket systems | One for each ticket system, opening, noting, closing and reopening its tickets. |
| Sync | Carries an incident's changes to its ticket, and closes or reopens it. |
| Sweep | Sends incidents whose ticket is missing or out of step through the dispatcher again. |
| Other Logic Apps | A Logic App in the SOAR resource group whose name names none of the roles above. Normally absent. |
| Connections and identities | What the Logic Apps sign in with: the ticket identity and the API connections. |

A role is the first word of a Logic App's name after `logic-<short>-<loc>-<env>-`. A row holds
seven tiles after its label and wraps under them, and a role with nothing in it has no row. Under
the rows:

| Tile | What it shows | Time range |
| --- | --- | --- |
| Runs by Logic App | Every Logic App that finished a run: runs, succeeded, failed, cancelled, its last run and its last failure, from the Logic Apps' own diagnostics. A Logic App added later shows without a change here. | 1 day |
| Logic App runs that failed | Runs that ended Failed, TimedOut or Aborted, with the error code and the correlation id. Should be empty. | 1 day |
| Runs started, Runs failed, Billable executions, by Logic App | Azure Monitor metrics, a line for each Logic App, in the order of the rows above. Metrics arrive within minutes, ahead of the diagnostics; billable executions are what a Consumption Logic App is charged for. Left out until a SOAR stack has been applied. | dashboard |

Which resource in the SOAR resource group fills each row, and what the tiles under the rows read.

![Libre DevOps - SOC Health Logic Apps Section Diagram](docs/diagrams/export/03-observability-Logic-Apps-section.svg)

### Sentinel automation and the ledger

| Tile | What it shows | Time range |
| --- | --- | --- |
| Sentinel automation that did not succeed | `SentinelHealth` rows for automation rules and playbooks with any status but Success. Should be empty. | 1 day |
| Ledger requests, by outcome | The ledger's own request log (`StorageTableLogs`). "Refused by design" is the ledger's concurrency answer: a 409 on an insert is a second claim for an incident already claimed, a 412 a row version that moved on, and the Logic Apps read the row back and settle both. "Failed" should be empty: an `AuthorizationFailure` means a Logic App's identity lost its role, or the firewall stopped letting it in. | 1 day |
| Ledger table requests, by response type | The table service's transactions metric, split by response type. | dashboard |

### Data in

| Tile | What it shows | Time range |
| --- | --- | --- |
| Rows the data collection rule took in, dropped and could not transform | The rule's metrics. Rows dropped and transformation errors should stay at nought. | dashboard |
| Requests to the data collection rule, by response code | Every Logs Ingestion API call sent through the data collection endpoint, by HTTP response code: 204 is accepted, anything else refused. The endpoint has no metrics of its own, so this is where it shows. | dashboard |
| Billable megabytes per day, by table | From `Usage`: what the daily cap and the bill are spent on. | 7 days |
| Custom tables | Every `_CL` table: rows in the last day, the newest row, minutes since it arrived, and billable megabytes in the last day. A table that has gone quiet stays listed with nought rows. | 7 days |
| Rows the data collection rule refused | The rule's own error log (`DCRLogErrors`): a caller with no role on the rule, a row that does not match the stream, a transformation that failed. Should be empty. | 7 days |
| Workspace warnings and errors | What the workspace records about itself (`_LogOperation`): the daily cap reached, ingestion throttled, a query that failed. Should be empty; a daily cap warning means rows were dropped until the next reset. | 7 days |

### One incident's journey

Every `SocIncidents_CL` row and every Logic App run for one correlation id, oldest first, over 30
days.

The journey tile ships with a placeholder correlation id and returns nothing until it is edited:
open the tile's query, put a correlation id from any other tile in place of
`replace-with-a-correlation-id`, and run it. Terraform owns the dashboard, so the next apply puts
the placeholder back; that is intended.

## The alerts

Each alert is a scheduled query rule in the platform resource group, scoped to the Sentinel
workspace, and fires when its query returns any row. Each is switched on by its own variable.

| Alert | Severity | Fires when | What to do |
| --- | --- | --- | --- |
| An incident has no ticket | 1 | An open incident older than the grace period has no `opened` row. | Run `incidents-without-ticket.kql` to list them, then the journey query for each. No rows at all means the dispatcher never ran: check the "Sentinel could not run" alert and the automation rule. A `failed` row says which step broke. Raise the ticket by hand if the fix will take a while. |
| A claim never finished | 2 | An incident's latest row is `claimed` or `dispatched` and older than the grace period. | Run `unfinished-claims.kql`, then the journey query: the last row names the Logic App and run. Open that run's history; if it failed, the "A Logic App run failed" alert has the error code. |
| A Logic App run failed | 2 | A Logic App run ended Failed, TimedOut or Aborted. | Run `logic-app-failed-runs.kql`: it gives the workflow, run id, error code and correlation id. Open the run's history in the portal to see the failing action. |
| Sentinel could not run a playbook or rule | 1 | `SentinelHealth` recorded an automation rule run or playbook trigger that did not succeed. | Run `sentinel-health.kql`: `Reason` and `Description` say why, and name the automation rule or playbook to fix. An incident whose playbook never started will usually show under "An incident has no ticket" too. |

Every alert resolves itself once its query returns nothing, so a condition that lasts raises one
alert rather than one per evaluation. While an alert is open, a second stuck incident or failed run
does not notify again: the dashboard lists them all. The two alerts about incidents still waiting
read `open_item_lookback` (two days by default) rather than one evaluation window. The other two read
`alert_window_duration`, 30 minutes by default against a 15 minute frequency, so diagnostics that
reach the workspace late are still read; Logic Apps' completed events can take 10 to 15 minutes to
arrive.

Each rule runs its query as its own system-assigned managed identity, which this stack grants Log
Analytics Reader on the workspace. The first evaluations after the first apply can fail until that
role assignment takes effect.

Every alert goes to `ag-<short>-<loc>-<env>-001`. Its email receivers come from
`alert_email_addresses`, empty by default. With no receiver the alerts still deploy and fire, but
only show in the Azure portal (Monitor, Alerts), and the action group module warns at plan.

What raises each alert, the tables its query reads, and where the alert goes.

![Libre DevOps - SOC Health Alerts Diagram](docs/diagrams/export/03-observability-Alerts.svg)

## The queries

Each query in `queries/` is plain KQL, with a leading comment saying what it answers, and runs as it
stands in Log Analytics. The stack loads each with `file()`, so the dashboard and the alerts run the
same text. The few parameters (`GracePeriod`, `Lookback`, `AccountedStages`) are `let` statements at
the top holding the stack's defaults, which the stack swaps for values built from its variables; the
`queries` output shows the result, and the plan stops if a parameter line has gone.

A custom or diagnostic table does not exist in a new workspace until its first row arrives, and a
scheduled query rule fails validation against a missing table. Every query therefore reads each
table as `union isfuzzy=true (datatable (...) []), (Table)`: the empty typed `datatable` always
resolves, so a missing table, or `AzureDiagnostics` without its Logic Apps columns yet, gives a
warning and no rows rather than an error. The `datatable` columns must keep the types the real table
has (`IncidentNumber` is `int` in both `SocIncidents_CL` and `SecurityIncident`), or the union splits
the column in two.

One query is the exception: `custom-tables.kql` reads every `_CL` table through a wildcard, which
takes neither `isfuzzy` (Log Analytics refuses it with a wildcard) nor a `datatable` leg (which hides
the wildcard's tables). It always resolves, because `01-platform` creates `SocIncidents_CL` before
any row arrives, and no alert runs it. The estate inventory is a Resource Graph query rather than
Log Analytics, so it is written in `main.tf`, where the resource group names are filled in.

## Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `alert_email_addresses` | `[]` | Who the action group emails. Empty leaves the alerts visible only in the portal. Set it in a tfvars file or `TF_VAR_alert_email_addresses`, not in the repository. |
| `alert_evaluation_frequency` | `PT15M` | How often each rule runs. Sets the price (below). |
| `alert_window_duration` | `PT30M` | How much data the failed run and Sentinel health alerts read each run. Not shorter than the frequency; longer catches late diagnostics. |
| `open_item_lookback` | `P2D` | How far back the two open item alerts and tiles read. |
| `grace_period_minutes` | `20` | How long an incident may wait for its ticket, or a claim for its next step, before it counts. |
| `no_ticket_accounted_stages` | `["opened", "linked"]` | Stages that mean an incident is dealt with: a ticket was opened, or the incident was linked to another incident's ticket (`linked` is kept for the merge Logic App, which nothing writes yet). `skipped` is left out on purpose: the dispatcher only skips a closed incident, a closed incident is never listed, and counting the row would hide an incident that was skipped and then opened again. |
| `alert_incident_without_ticket_enabled` | `true` | Run "An incident has no ticket". |
| `alert_unfinished_claim_enabled` | `true` | Run "A claim never finished". |
| `alert_logic_app_run_failed_enabled` | `true` | Run "A Logic App run failed". |
| `alert_sentinel_health_enabled` | `true` | Run "Sentinel could not run a playbook or rule". |
| `dashboard_api_version` | `2025-04-01-preview` | api-version for the dashboard. |
| `resource_graph_api_version` | `2024-04-01` | api-version for the Resource Graph query that finds the resources to pin. |
| `soar_resource_group_name` | `null` | The SOAR stack's resource group, whose resources the Logic Apps section pins by role. Null is the naming convention's; set it to the same value as `01-platform`'s. |
| `short`, `loc`, `location` | `ldo`, `uks`, `uksouth` | Names and region. The environment is the Terraform workspace. |
| `cost_centre`, `owner`, `deployed_branch`, `deployed_repo` | `soc`, `soc`, `local`, `azure-soc-accelerator` | Tags. |

## Cost

A log search alert rule is billed per rule per month, at a price set by how often it runs. From the
Azure retail price list for Azure Monitor alerts in UK South, read on 19 December 2026 (meter
"Alerts System Log Monitored at N Minute Frequency"):

| Frequency | Per rule per month |
| --- | --- |
| 15 minutes (the default) | about £0.38 (USD 0.50) |
| 10 minutes | about £0.76 (USD 1.00) |
| 5 minutes | about £1.14 (USD 1.50) |
| 1 minute (not offered here) | about £2.29 (USD 3.00) |

All four alerts at the default frequency come to about £1.53 (USD 2.00) a month. The price list
has meters only for these four frequencies. The dashboard has no meter of its own, and neither its
Resource Graph query nor its queries of Analytics tables are charged. The action group's emails are
billed separately as notifications.

## Diagrams

The pages are draw.io's, in [docs/diagrams/03-observability.drawio](docs/diagrams/03-observability.drawio).
Edit the file in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG
with the diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [Alerts](docs/diagrams/export/03-observability-Alerts.svg) | What raises each alert, the tables its query reads, the identity it reads them as, and where the alert goes. |
| [Dashboard](docs/diagrams/export/03-observability-Dashboard.svg) | Each section of the dashboard, top to bottom, and what it reads: Azure Resource Graph, the Sentinel workspace's tables, or Azure Monitor metrics. |
| [Logic Apps section](docs/diagrams/export/03-observability-Logic-Apps-section.svg) | Which resource in the SOAR resource group fills each row of the Logic Apps section, and what the tiles under the rows read. |
