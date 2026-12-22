# 03-observability

This stack monitors the SOC's own health from outside the Logic Apps. If a Logic App breaks, the
failure has to be reported by something that does not depend on a Logic App, so the stack builds two
things that run in Azure itself:

- A shared Azure portal dashboard that pins every resource in the estate and shows
  `SocIncidents_CL`, keyed on the correlation id, alongside the platform's own metrics and logs.
- Five Azure Monitor log search alerts (scheduled query rules) and two activity log alerts, sent to
  two action groups. One group emails and raises a ticket through the SOAR's `intake` Logic App. The
  other, for outages, only emails.

It runs after `01-platform`, looks up that stack's resource group and Microsoft Sentinel workspace
by name, and deploys its resources into that resource group. It reads the run logs the SOAR stack
sends to the same workspace, and discovers the SOAR stack's resources through Azure Resource Graph.
It does not depend on a SOAR stack, so it applies with or without one. `just apply all` applies it
last, after the SOAR, so its first apply pins the SOAR's resources too.

## Dashboard

`dshbrd-<short>-<loc>-<env>-001`, titled "SOC health (<env>)", is 18 columns wide. It has a header,
five sections, and the journey tile at the bottom. The Log Analytics tiles run the queries in
`queries/` against the Sentinel workspace, each over its own time range. The metric charts follow
the dashboard's time range, which is 24 hours in UTC unless it is changed in the portal (shown as
"dashboard" in the tables below).

Each section, top to bottom, and its source (Azure Resource Graph, the Sentinel workspace's tables,
or Azure Monitor metrics):

![Libre DevOps - SOC Health Dashboard Diagram](docs/diagrams/export/03-observability-Dashboard.svg)

### Estate

This section has a tile for every resource in the platform resource group, nine to a row, and each
tile opens its resource: the workspace and Microsoft Sentinel, the data collection endpoint and
rule, the ledger's storage account, then this stack's action groups and alerts. Two kinds are left
out: the dashboard itself, and the workbooks, whose resource names are GUIDs. The inventory lists
workbooks by title.

The tiles here and in the Logic Apps section show the resources Resource Graph found when the stack
was last applied. This stack's own action groups and alerts are added by name, so they appear from
the first apply. The `pinned_resource_ids` output lists them in display order. After you add or
remove a SOAR stack, a responder or a ticket system, apply this stack again to update the tiles.

Below the tiles, "Every resource in the estate" is a Resource Graph query over both resource groups.
It runs each time the dashboard loads, so it is always current. For each resource it shows the state
(Enabled or Disabled for a Logic App), whether it accepts traffic from public networks (with the
storage firewall's default action), whether access keys or local authentication are still enabled,
and its identity.

### Incidents

| Tile | What it shows | Time range |
| --- | --- | --- |
| Incidents received and tickets opened | Per hour: incidents that reached the dispatcher, and tickets opened. The two lines should track each other. | 1 day |
| Decisions, and tickets by responder | Per hour: the dispatcher's decisions (open, resume, sync, skip, defer), and tickets opened by each product responder. | 1 day |
| Incidents with no ticket | Sentinel incidents that are not closed or deleted, are older than the grace period, and have no `opened` row and no other row with a ticket. An intentionally skipped incident is not listed, unless it has had a product missing from its `skipped` row for longer than the grace period. Should be empty. | `open_item_lookback` |
| Claims that never finished | Incidents whose latest row is `claimed` or `dispatched` and is older than the grace period. Should be empty. | `open_item_lookback` |
| Minutes from incident to ticket, by responder | Median and 95th percentile time from Sentinel creating the incident to the ticket being opened. | 7 days |
| Failures by Logic App | `failed` rows, by the Logic App that wrote them and the reason it gave. | 7 days |
| Closes a ticket system is holding | Incidents closed in Microsoft Sentinel whose ticket could not be closed with them and has not closed since. Shows since when, how many times the close has been requested, and what the ticket system answered. A held close does not fail a run or fire an alert, because only a person can do what the ticket system is waiting for, so this tile is where it appears. Each row is a ticket for someone to finish and close. | 30 days |
| Incidents the default responder took, by product | Tickets the default responder opened, each counted once under every product its incident's alerts came from (`AdditionalData.alertProductNames` in `SecurityIncident`), with the most recent of them. A product that appears here often has no route: add one for it in the SOAR stack's `responders`. | 30 days |
| Incidents left without a ticket by design, by product | Incidents with no ticket because every one of their products is listed in the SOAR stack's `skipped`, or because they have the label `route:skipped`. Each is counted once under every product it had when that was last recorded, with the most recent of them. An incident that later got a ticket, after another product's alert joined it, is not counted. An unexpectedly high number is a reason to review the list of skipped products. | 30 days |

### Logic Apps

This section shows the SOAR resource group, with one row for each role in the order an incident
passes through them. Each row starts with a label, and each tile opens its Logic App:

| Row | What is in it |
| --- | --- |
| Dispatcher | Microsoft Sentinel's single entry point. It decides from the ledger what each incident needs. |
| Responders | One for each product. Each builds the ticket for an incident the dispatcher has claimed. |
| Skipped | The responder that raises no ticket. It records an intentionally skipped incident, and comments on the incident to say so. |
| Ticket systems | One for each ticket system. Each opens, notes, closes and reopens its tickets. |
| Sync | Applies an incident's changes to its ticket, and closes or reopens the ticket. |
| Watch | Re-runs a new ticket's incident through the dispatcher a few times in roughly its first hour, so the ticket is updated with the alerts and entities Microsoft Sentinel adds after it opens. |
| Sweep | Re-runs incidents whose ticket is missing or out of step through the dispatcher. |
| Intake | Raises a ticket for anything posted to it: the SOC health alerts below, or any other caller. |
| Other Logic Apps | A Logic App in the SOAR resource group whose name matches none of the roles above. Normally absent. |
| Connections and identities | What the Logic Apps sign in with: the ticket identity and the API connections. |

A role is the first word of a Logic App's name after `logic-<short>-<loc>-<env>-`. A row has seven
tiles after its label and wraps below them. A role with no resources has no row. Below the rows:

| Tile | What it shows | Time range |
| --- | --- | --- |
| Runs by Logic App | Every Logic App that finished a run: runs, succeeded, failed, cancelled, its last run and its last failure, from the Logic Apps' own diagnostics. A Logic App added later appears without a change here. | 1 day |
| Logic App runs that failed | Runs that ended Failed, TimedOut or Aborted, with the error code and the correlation id. Should be empty. | 1 day |
| Runs started, Runs failed, Billable executions, by Logic App | Azure Monitor metrics, one line for each Logic App, in the order of the rows above. Metrics arrive within minutes, ahead of the diagnostics. Billable executions are what a Consumption Logic App is charged for. Omitted until a SOAR stack has been applied. | dashboard |

The resources in the SOAR resource group that fill each row, and what the tiles below the rows read:

![Libre DevOps - SOC Health Logic Apps Section Diagram](docs/diagrams/export/03-observability-Logic-Apps-section.svg)

### Sentinel automation and the ledger

| Tile | What it shows | Time range |
| --- | --- | --- |
| Sentinel automation that did not succeed | `SentinelHealth` rows for automation rules and playbooks with any status other than Success. Should be empty. | 1 day |
| Ledger requests, by outcome | The ledger's own request log (`StorageTableLogs`). "Refused by design" is the ledger's concurrency control: a 409 on an insert is a second claim for an incident that is already claimed, and a 412 is a row version that has moved on. The Logic Apps read the row back and resolve both. "Failed" should be empty. An `AuthorizationFailure` means a Logic App's identity lost its role, or the firewall no longer allows it. | 1 day |
| Ledger table requests, by response type | The table service's transactions metric, split by response type. | dashboard |

### Data in

| Tile | What it shows | Time range |
| --- | --- | --- |
| Rows the data collection rule took in, dropped and could not transform | The rule's metrics. Rows dropped and transformation errors should stay at zero. | dashboard |
| Requests to the data collection rule, by response code | Every Logs Ingestion API call sent through the data collection endpoint, by HTTP response code. 204 means accepted, and anything else means rejected. The endpoint has no metrics of its own, so this tile is where its traffic appears. | dashboard |
| Billable megabytes per day, by table | From `Usage`: what the daily cap and the bill are spent on. | 7 days |
| Custom tables | Every `_CL` table: rows in the last day, the newest row, minutes since it arrived, and billable megabytes in the last day. A table that has stopped receiving rows stays listed with zero rows. | 7 days |
| Rows the data collection rule refused | The rule's own error log (`DCRLogErrors`): a caller with no role on the rule, a row that does not match the stream, or a transformation that failed. Should be empty. | 7 days |
| Workspace warnings and errors | What the workspace logs about itself (`_LogOperation`): the daily cap reached, ingestion throttled, a query that failed. Should be empty. A daily cap warning means rows were dropped until the next reset. | 7 days |

### One incident's journey

This tile shows every `SocIncidents_CL` row and every Logic App run for one correlation id, oldest
first, over 30 days.

The journey tile ships with a placeholder correlation id and returns no rows until you edit it. Open
the tile's query, replace `replace-with-a-correlation-id` with a correlation id from any other tile,
and run it. Terraform owns the dashboard, so the next apply restores the placeholder. That is
intended.

## Alerts

Each log search alert is a scheduled query rule in the platform resource group, scoped to the
Sentinel workspace. It fires when its query returns any row, and each has its own variable to enable
it. The "Ticket" column shows whether the alert also raises a ticket or only emails (see below).

| Alert | Severity | Ticket | Fires when | What to do |
| --- | --- | --- | --- | --- |
| An incident has no ticket | 1 | Yes | An incident that is not closed or deleted, and is older than the grace period, has no `opened` row and no other row with a ticket. An intentionally skipped incident does not count while its `skipped` row lists every product it has. | Run `incidents-without-ticket.kql` to list them, then the journey query for each. If there are no rows at all, the dispatcher never ran: check the "Sentinel could not run" alert and the automation rule. A `failed` row shows which step broke. Raise the ticket manually if the fix will take a while. |
| A claim never finished | 2 | Yes | An incident's latest row is `claimed` or `dispatched` and older than the grace period. | Run `unfinished-claims.kql`, then the journey query. The last row identifies the Logic App and the run. Open that run's history. If it failed, the "A Logic App run failed" alert has the error code. |
| A Logic App run failed | 2 | Yes | A Logic App run ended Failed, TimedOut or Aborted, excluding the runs that raise tickets for alerts. Each Logic App has its own alert and its own ticket, with the Logic App's name in the title. Timer runs (the sweep and watch) are covered too: their correlation id is the run's own id. | Run `logic-app-failed-runs.kql`, which returns the workflow, run id, error code and correlation id. Open the run's history in the portal to see the failing action. A failed watch run writes no row, so its run history is the only record. A ticket it missed is picked up again at its next offset. |
| Sentinel could not run a playbook or rule | 1 | Yes | `SentinelHealth` recorded an automation rule run or playbook trigger that did not succeed. | Run `sentinel-health.kql`. `Reason` and `Description` explain why, and identify the automation rule or playbook to fix. An incident whose playbook never started usually also appears under "An incident has no ticket". |
| A ticket could not be raised | 1 | No | The `intake` Logic App, or a run it started for an alert (its correlation id starts `alert-`), ended Failed, TimedOut or Aborted. Each Logic App has its own alert, with the Logic App's name in it. | Run `logic-app-failed-runs.kql` and open the run. The usual cause is a ticket system that rejected the request or did not answer. The alert that asked for the ticket still sent its email, so raise that ticket manually if the fix will take a while. If the run's error mentions `Workflow_-_Note_alert_resolved_...`, the alert's ticket exists but has no note saying the alert resolved. Check the alert in Azure Monitor, and close the ticket manually once its cause is dealt with. |

Every alert resolves itself once its query returns no rows, so a lasting condition raises one alert,
not one per evaluation.

The two alerts about failed runs are split by the Logic App's name. Azure Monitor keeps a separate
alert for each Logic App, which fires and resolves independently and raises its own ticket, so a
failure in one Logic App still fires while another Logic App's alert is open. One fault can fail
runs in more than one Logic App, for example a responder and the ticket Logic App it called. It then
raises a ticket for each. While an alert is open, a second failed run of the same Logic App does not
notify again, and neither does a second stuck incident. The dashboard lists them all.

The three alerts about the automation as a whole are not split, so an outage that delays many
incidents raises one ticket, not one for each incident.

The two alerts about incidents still waiting read `open_item_lookback` (two days by default), not
one evaluation window. The other three read `alert_window_duration`, which is 30 minutes by default
against a 15 minute frequency, so diagnostics that reach the workspace late are still read. Logic
Apps' completed events can take 10 to 15 minutes to arrive.

Each rule runs its query as its own system-assigned managed identity, which this stack grants Log
Analytics Reader on the workspace. The first evaluations after the first apply can fail until that
role assignment takes effect.

A Logic App's runs reach the workspace only after its diagnostic setting starts exporting, which
Azure does some time after the setting is created. That took about twenty minutes in a new
environment here, and Microsoft says up to ninety. Runs before that point are never exported. For
the first half hour or so after the SOAR is first applied, a failed run therefore raises no alert
and the dashboard's run tiles do not count it. Use the Logic App's run history, or
`just incident-trace`, which reads it.

Two activity log alerts watch for outages. A workspace query cannot detect an outage when the
workspace itself is down. These alerts are global, scoped to the subscription, and free.

| Alert | Fires when | What to do |
| --- | --- | --- |
| Azure has an incident affecting the SOC | Azure Service Health declares an incident, in this region or a global one, on a service in `alert_service_health_services`: Logic Apps, Log Analytics, Microsoft Sentinel, Azure Monitor, alerts and action groups, Storage, Microsoft Entra ID or Azure Resource Manager. | Open Service Health in the portal for Microsoft's updates. Expect the other alerts to fire, or to stop firing, until it is resolved, and monitor the incident queue manually in the meantime. |
| The Sentinel workspace or the ledger is down | Azure Resource Health reports the workspace or the ledger's storage account as unavailable or degraded, caused by Azure and not by a change of ours. | Open the resource's Resource health blade. Resource Health does not cover Logic Apps, which is why the Service Health alert includes them. |

### Action groups

Two action groups in the platform resource group both email `alert_email_addresses`.

- `ag-<short>-<loc>-<env>-001` is for the SOC health alerts. It also posts each alert to the SOAR's
  `intake` Logic App, which raises a ticket when the alert fires. When the alert resolves, intake
  adds one note to the ticket recording that it resolved and when, and leaves the ticket open. An
  alert resolves when its condition stops, which does not mean its cause was dealt with, so a person
  closes the ticket. The email is sent whether or not the ticket is raised.
- `ag-<short>-<loc>-<env>-002` is for the outages and "A ticket could not be raised". It only
  emails. An outage may stop tickets too, and routing intake's own failures back through intake
  would loop: a ticket system that is down would fail intake, fire an alert, and send that alert to
  intake again.

Intake raises the ticket in the SOAR's own ticket system and table, unless
`alert_ticket_destination` is set to one of the SOAR's other ticket destinations. That name reaches
intake as the alert rule's custom property `destination`, so an individual rule can request a
different destination. With no SOAR stack, the first group has no Logic App receiver and the alerts
only email. With no address in `alert_email_addresses`, neither group emails, and the action group
module warns at plan time.

Azure Monitor calls a Logic App receiver at the signed URL of its trigger, so this stack reads
intake's URL when it applies. It is a sensitive value, so no plan or log shows it. It is stored in
state, and Azure returns it to anyone who can read the action group, because the action group API
does not treat a receiver's URL as a secret. Anyone with the URL can raise tickets through intake
and send it a made-up alert. They cannot reach an incident's ticket, because intake rejects an
incident's correlation id. Limit Reader on the platform resource group, and on the state account, to
the people who run the SOC. The URL changes if intake is recreated, so apply this stack again after
its SOAR stack, as `just apply all` does.

Each action group also has a system-assigned managed identity. This is an Azure Monitor preview that
needs api-version 2024-10-01-preview or later (`action_group_api_version`). Nothing uses the
identity yet. Once it is generally available, intake can accept the action group's Microsoft Entra
ID token in place of the signed URL, and the URL the action group returns will no longer be enough
to call intake. An estate that wants this now can use a secure webhook instead:
[docs/intake-secure-webhook.md](../../docs/intake-secure-webhook.md) shows how.

The four SOC health alerts, the tables each reads, and the action group that emails and raises a
ticket through intake:

![Libre DevOps - SOC Health Alerts Diagram](docs/diagrams/export/03-observability-Alerts.svg)

The alerts that only email, what each reads or watches, and why none of them reaches intake:

![Libre DevOps - SOC Health Outage Alerts Diagram](docs/diagrams/export/03-observability-Outage-alerts.svg)

## Queries

Each query in `queries/` is plain KQL with a leading comment that states what it answers, and runs
unmodified in Log Analytics. The stack loads each one with `file()`, so the dashboard and the alerts
run the same text. The few parameters (`GracePeriod`, `Lookback`, `AccountedStages`,
`DefaultResponder`) are `let` statements at the top, set to the stack's defaults. The stack replaces
them with values built from its variables. The `queries` output shows the result, and the plan fails
if a parameter line is missing.

A custom or diagnostic table does not exist in a new workspace until its first row arrives, and a
scheduled query rule fails validation against a missing table. Every query therefore reads each
table as `union isfuzzy=true (datatable (...) []), (Table)`. The empty typed `datatable` always
resolves, so a missing table, or `AzureDiagnostics` without its Logic Apps columns yet, produces a
warning and no rows instead of an error. The `datatable` columns must keep the types the real table
has (`IncidentNumber` is `int` in both `SocIncidents_CL` and `SecurityIncident`), or the union
splits the column in two.

One query is an exception. `custom-tables.kql` reads every `_CL` table through a wildcard, which
works with neither `isfuzzy` (Log Analytics rejects it with a wildcard) nor a `datatable` leg (which
hides the wildcard's tables). It always resolves, because `01-platform` creates `SocIncidents_CL`
before any row arrives, and no alert runs it. The estate inventory is a Resource Graph query, not
Log Analytics, so it is written in `main.tf`, where the resource group names are filled in.

## Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `alert_email_addresses` | `[]` | The addresses both action groups email. If it is empty, the outages are visible only in the portal. Set it in a tfvars file or `TF_VAR_alert_email_addresses`, not in the repository. |
| `alert_ticket_destination` | `null` | The name of the ticket destination the SOC health alerts request from intake. Null raises them where the SOAR raises its incidents' tickets. |
| `alert_evaluation_frequency` | `PT15M` | How often each rule runs. This sets the price (below). |
| `alert_window_duration` | `PT30M` | How much data the failed run and Sentinel health alerts read on each run. It must not be shorter than the frequency. A longer window catches late diagnostics. |
| `open_item_lookback` | `P2D` | How far back the two open item alerts and tiles read. |
| `grace_period_minutes` | `20` | How long an incident may wait for its ticket, or a claim for its next step, before it counts. |
| `default_responder` | `default` | The key of the SOAR's default responder, which receives an incident when no route matches one of its products. The tile of incidents the default responder took counts its tickets, so set this to the same value as the SOAR stack's `default_responder`. |
| `no_ticket_accounted_stages` | `["opened", "linked"]` | Stages that mean an incident has been dealt with: a ticket was opened, or the incident was linked to another incident's ticket (`linked` is kept for the merge Logic App, and nothing writes it yet). `skipped` is intentionally left out, because counting it would hide an incident that was closed before a ticket was raised and then reopened. An incident skipped by design is handled separately: the query treats it as dealt with while its latest `skipped` row covers every product it has. |
| `alert_incident_without_ticket_enabled` | `true` | Enables "An incident has no ticket". |
| `alert_unfinished_claim_enabled` | `true` | Enables "A claim never finished". |
| `alert_logic_app_run_failed_enabled` | `true` | Enables "A Logic App run failed". |
| `alert_sentinel_health_enabled` | `true` | Enables "Sentinel could not run a playbook or rule". |
| `alert_ticket_not_raised_enabled` | `true` | Enables "A ticket could not be raised". |
| `alert_service_health_enabled` | `true` | Enables "Azure has an incident affecting the SOC". |
| `alert_service_health_services` | the nine below | The services whose incidents the alert watches, by Service Health's own names, which can be older than the product's current name: "Action Groups", "Alerts", "Azure Active Directory", "Azure Monitor", "Azure Resource Manager", "Azure Sentinel", "Log Analytics", "Logic Apps", "Storage". A name Service Health does not recognise never matches. The variable's description explains how to list the names it recognises. |
| `alert_resource_health_enabled` | `true` | Enables "The Sentinel workspace or the ledger is down". |
| `action_group_api_version` | `2024-10-01-preview` | api-version for the action groups. It is the first version with their managed identity. |
| `dashboard_api_version` | `2025-04-01-preview` | api-version for the dashboard. |
| `logic_app_api_version` | `2019-05-01` | api-version for reading intake's trigger URL. |
| `resource_graph_api_version` | `2024-04-01` | api-version for the Resource Graph query that finds the resources to pin. |
| `soar_resource_group_name` | `null` | The SOAR stack's resource group, whose resources the Logic Apps section pins by role. Null uses the name from the naming convention. Set it to the same value as `01-platform`'s. |
| `short`, `loc`, `location` | `ldo`, `uks`, `uksouth` | Names and region. The environment is the Terraform workspace. |
| `cost_centre`, `owner`, `deployed_branch`, `deployed_repo` | `soc`, `soc`, `local`, `azure-soc-accelerator` | Tags. |

## Cost

A log search alert rule is billed per rule per month, at a price that depends on how often it runs.
These prices are from the Azure retail price list for Azure Monitor alerts in UK South, read on 19
December 2026 (meter "Alerts System Log Monitored at N Minute Frequency"):

| Frequency | Per rule per month |
| --- | --- |
| 15 minutes (the default) | about £0.38 (USD 0.50) |
| 10 minutes | about £0.76 (USD 1.00) |
| 5 minutes | about £1.14 (USD 1.50) |
| 1 minute (not offered here) | about £2.29 (USD 3.00) |

All five log search alerts at the default frequency cost about £1.90 (USD 2.50) a month. The price
list has meters only for these four frequencies. The Service Health and Resource Health alerts are
activity log alerts, which have no charge. The dashboard has no meter of its own, and neither its
Resource Graph query nor its queries of Analytics tables are charged. The action groups' emails and
calls to intake are billed separately as notifications, and intake's runs are billed as Logic App
actions.

## Diagrams

The diagrams are draw.io pages in
[docs/diagrams/03-observability.drawio](docs/diagrams/03-observability.drawio). Edit the file in
draw.io, then run `just diagrams` to export each page to `docs/diagrams/export` as an SVG with the
diagram embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Alerts](docs/diagrams/export/03-observability-Alerts.svg) | The four SOC health alerts: the tables each query reads, the identity it runs as, and the action group that emails and raises a ticket through the SOAR's intake Logic App. |
| [Outage alerts](docs/diagrams/export/03-observability-Outage-alerts.svg) | The alerts that only email ("A ticket could not be raised" and the two activity log alerts): what each reads or watches, and why none of them reaches intake. |
| [Dashboard](docs/diagrams/export/03-observability-Dashboard.svg) | Each section of the dashboard, top to bottom, and what it reads: Azure Resource Graph, the Sentinel workspace's tables, or Azure Monitor metrics. |
| [Logic Apps section](docs/diagrams/export/03-observability-Logic-Apps-section.svg) | Which resources in the SOAR resource group fill each row of the Logic Apps section, and what the tiles below the rows read. |
