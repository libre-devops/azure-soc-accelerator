# 03-observability

The SOC's own health, watched from outside the Logic Apps. If a Logic App breaks, something that does
not depend on a Logic App has to say so, so this stack builds two things that run in Azure itself:

- a shared Azure portal dashboard that pins every resource in the estate and reads `SocIncidents_CL`,
  keyed on the correlation id, beside the platform's own metrics and logs;
- five Azure Monitor log search alerts (scheduled query rules) and two activity log alerts, sent to
  two action groups: one emails and raises a ticket through the SOAR's `intake` Logic App, the other,
  for outages, only emails.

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
account, then this stack's action groups and alerts. Two kinds are left out: the dashboard
itself, and the workbooks, whose resource names are GUIDs; the inventory lists those by title.

The tiles here and in the Logic Apps section are the resources Resource Graph found when the stack
was last applied, with this stack's own action groups and alerts added by name, so they show from
the first apply. The `pinned_resource_ids` output lists them in the order they are shown.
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
| Incidents with no ticket | Sentinel incidents that are not closed or deleted, older than the grace period, with no `opened` row and no other row that names a ticket. An incident left without a ticket by design is not listed, unless it has held a product its `skipped` row does not name for longer than the grace period. Should be empty. | `open_item_lookback` |
| Claims that never finished | Incidents whose latest row is `claimed` or `dispatched` and older than the grace period. Should be empty. | `open_item_lookback` |
| Minutes from incident to ticket, by responder | Median and 95th percentile wait from Sentinel creating the incident to the ticket being opened. | 7 days |
| Failures by Logic App | `failed` rows, by the Logic App that wrote them and the reason it gave. | 7 days |
| Closes a ticket system is holding | Incidents closed in Microsoft Sentinel whose ticket would not close with them and has not closed since: since when, how often the close has been asked for, and what the ticket system said. A held close fails no run and fires no alert, since only a person can do what the ticket system is waiting for, so this is where it shows. Each line is a ticket for someone to finish and close. | 30 days |
| Incidents the default responder took, by product | Tickets the default responder opened, each counted once under every product its incident's alerts came from (`AdditionalData.alertProductNames` in `SecurityIncident`), with the last of them. A product that turns up here often is one no route names: give it a route in the SOAR stack's `responders`. | 30 days |
| Incidents left without a ticket by design, by product | Incidents no ticket was raised for because every one of their products is named in the SOAR stack's `skipped`, or they carry the label `route:skipped`: each counted once under every product it held when that was last recorded, with the last of them. An incident that got a ticket after all, once another product's alert joined it, is not counted. This is where the list of skipped products shows what it costs: a number that surprises is a reason to look at the list. | 30 days |

### Logic Apps

The SOAR resource group, a row for each role in the order an incident meets it, each row led by a
label and each tile opening its Logic App:

| Row | What is in it |
| --- | --- |
| Dispatcher | Microsoft Sentinel's one way in, which decides from the ledger what each incident needs. |
| Responders | One for each product, each building the ticket for an incident the dispatcher has claimed. |
| Skipped | The responder that raises no ticket: records an incident left without one by design, and says so on the incident. |
| Ticket systems | One for each ticket system, opening, noting, closing and reopening its tickets. |
| Sync | Carries an incident's changes to its ticket, and closes or reopens it. |
| Watch | Sends a new ticket's incident through the dispatcher again a few times in its first hour or so, so the ticket is told of the alerts and entities Microsoft Sentinel adds after it opens. |
| Sweep | Sends incidents whose ticket is missing or out of step through the dispatcher again. |
| Intake | Raises a ticket for whatever posts to it: the SOC health alerts below, or any other caller. |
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

Each log search alert is a scheduled query rule in the platform resource group, scoped to the
Sentinel workspace, and fires when its query returns any row. Each is switched on by its own
variable. "Ticket" says whether the alert also raises a ticket, or only emails (below).

| Alert | Severity | Ticket | Fires when | What to do |
| --- | --- | --- | --- | --- |
| An incident has no ticket | 1 | Yes | An incident that is not closed or deleted, older than the grace period, has no `opened` row, and no other row that names a ticket. One left without a ticket by design does not count while its `skipped` row names every product it has. | Run `incidents-without-ticket.kql` to list them, then the journey query for each. No rows at all means the dispatcher never ran: check the "Sentinel could not run" alert and the automation rule. A `failed` row says which step broke. Raise the ticket by hand if the fix will take a while. |
| A claim never finished | 2 | Yes | An incident's latest row is `claimed` or `dispatched` and older than the grace period. | Run `unfinished-claims.kql`, then the journey query: the last row names the Logic App and run. Open that run's history; if it failed, the "A Logic App run failed" alert has the error code. |
| A Logic App run failed | 2 | Yes | A Logic App run ended Failed, TimedOut or Aborted, other than the runs that raise tickets for alerts. Each Logic App has an alert, and a ticket, of its own, whose title names it. Timer runs (the sweep and watch) are covered too: their correlation id is the run's own id. | Run `logic-app-failed-runs.kql`: it gives the workflow, run id, error code and correlation id. Open the run's history in the portal to see the failing action. A failed watch run writes no row: its run history is the only record. A ticket it missed is sent through again at its next offset. |
| Sentinel could not run a playbook or rule | 1 | Yes | `SentinelHealth` recorded an automation rule run or playbook trigger that did not succeed. | Run `sentinel-health.kql`: `Reason` and `Description` say why, and name the automation rule or playbook to fix. An incident whose playbook never started will usually show under "An incident has no ticket" too. |
| A ticket could not be raised | 1 | No | The `intake` Logic App, or a run it started for an alert (its correlation id starts `alert-`), ended Failed, TimedOut or Aborted. Each Logic App has an alert of its own, which names it. | Run `logic-app-failed-runs.kql` and open the run: a ticket system that refused or did not answer is the usual cause. The alert that asked for the ticket still emailed; raise that ticket by hand if the fix will take a while. When the run's error names `Workflow_-_Note_alert_resolved_...`, the alert's ticket exists but has no note saying the alert resolved: look at the alert in Azure Monitor and close the ticket by hand when its cause is dealt with. |

Every alert resolves itself once its query returns nothing, so a condition that lasts raises one
alert rather than one per evaluation. The two alerts about failed runs are split by the Logic App's
name: Azure Monitor keeps an alert for each Logic App, which fires and resolves on its own and raises
a ticket of its own, so while one Logic App's alert is open a failure in another still fires. One
fault can fail runs in more than one Logic App, a responder and the ticket Logic App it called for
example, and then raises a ticket for each. While an alert is open, a second failed run of the same
Logic App does not notify again, and nor does a second stuck incident: the dashboard lists them all.
The three alerts about the automation as a whole are not split, so an outage that holds up many
incidents raises one ticket rather than one for each. The two alerts about incidents still waiting
read `open_item_lookback` (two days by default) rather than one evaluation window. The other three
read `alert_window_duration`, 30 minutes by default against a 15 minute frequency, so diagnostics that
reach the workspace late are still read; Logic Apps' completed events can take 10 to 15 minutes to
arrive.

Each rule runs its query as its own system-assigned managed identity, which this stack grants Log
Analytics Reader on the workspace. The first evaluations after the first apply can fail until that
role assignment takes effect.

A Logic App's runs reach the workspace only once its diagnostic setting has started exporting, which
Azure does some time after the setting is created: about twenty minutes in a new environment here,
and up to ninety by Microsoft's account. Runs before that are never exported. So for the first half
hour or so after the SOAR is first applied, a failed run raises no alert and the dashboard's run
tiles do not count it: read the Logic App's run history, or `just incident-trace`, which does.

Two activity log alerts watch for outages, which no query of the workspace can see when the workspace
is what is down. They are global, scoped to the subscription, and free.

| Alert | Fires when | What to do |
| --- | --- | --- |
| Azure has an incident affecting the SOC | Azure Service Health declares an incident, in this region or a global one, on a service in `alert_service_health_services`: Logic Apps, Log Analytics, Microsoft Sentinel, Azure Monitor, alerts and action groups, Storage, Microsoft Entra ID or Azure Resource Manager. | Open Service Health in the portal for Microsoft's updates. Expect the other alerts to fire, or to go quiet, until it is resolved, and watch the incident queue by hand meanwhile. |
| The Sentinel workspace or the ledger is down | Azure Resource Health reports the workspace or the ledger's storage account unavailable or degraded, through Azure's doing rather than a change of ours. | Open the resource's Resource health blade. Logic Apps are not covered by Resource Health, which is why the Service Health alert names them. |

### Where the alerts go

Two action groups in the platform resource group, both emailing `alert_email_addresses`:

- `ag-<short>-<loc>-<env>-001`, for the SOC health alerts, also posts each alert to the SOAR's
  `intake` Logic App, which raises a ticket when the alert fires. When the alert resolves, intake
  adds one note to the ticket saying so and when, and leaves it open: an alert resolves when its
  condition stops, which does not mean its cause was dealt with, so a person closes the ticket. The
  email goes whether or not the ticket is raised.
- `ag-<short>-<loc>-<env>-002`, for the outages and "A ticket could not be raised", only emails. An
  outage may stop tickets too, and routing intake's own failures back through intake would loop: a
  ticket system that is down would fail intake, fire an alert, and send that alert to intake again.

Intake raises the ticket in the SOAR's own ticket system and table, unless
`alert_ticket_destination` names one of the SOAR's other ticket destinations. That name reaches
intake as the alert rule's custom property `destination`, so a rule can ask for a different
destination of its own. With no SOAR stack the first group has no Logic App receiver, and the alerts
only email. With no address in `alert_email_addresses` neither group emails, and the action group
module warns at plan.

Azure Monitor calls a Logic App receiver at the signed URL of its trigger, so this stack reads
intake's URL when it applies, as a sensitive value: no plan or log shows it. It is kept in state,
and Azure gives it back to anyone who can read the action group, because the action group API does
not treat a receiver's URL as a secret. Whoever holds it can raise tickets through intake and send it
a made-up alert, though never reach an incident's ticket (intake refuses an incident's correlation
id). So keep Reader on the platform resource group, and on the state account, to the people who run
the SOC. The URL changes if intake is recreated, so apply this stack again after its SOAR stack, as
`just apply all` does.

Each action group also has a system-assigned managed identity, an Azure Monitor preview that needs
api-version 2024-10-01-preview or later (`action_group_api_version`). Nothing uses it yet: once it is
generally available, intake can take the action group's Microsoft Entra ID token in place of the
signed URL, and the URL the action group gives back will open nothing on its own. An estate that
wants that now can use a secure webhook instead:
[docs/intake-secure-webhook.md](../../docs/intake-secure-webhook.md) shows how.

The four SOC health alerts: the tables each reads, and the action group that emails and raises a ticket through intake.

![Libre DevOps - SOC Health Alerts Diagram](docs/diagrams/export/03-observability-Alerts.svg)

The alerts that only email: what each reads or watches, and why none of them reaches intake.

![Libre DevOps - SOC Health Outage Alerts Diagram](docs/diagrams/export/03-observability-Outage-alerts.svg)

## The queries

Each query in `queries/` is plain KQL, with a leading comment saying what it answers, and runs as it
stands in Log Analytics. The stack loads each with `file()`, so the dashboard and the alerts run the
same text. The few parameters (`GracePeriod`, `Lookback`, `AccountedStages`, `DefaultResponder`) are
`let` statements at the top holding the stack's defaults, which the stack swaps for values built from
its variables; the `queries` output shows the result, and the plan stops if a parameter line has gone.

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
| `alert_email_addresses` | `[]` | Who both action groups email. Empty leaves the outages visible only in the portal. Set it in a tfvars file or `TF_VAR_alert_email_addresses`, not in the repository. |
| `alert_ticket_destination` | `null` | The ticket destination the SOC health alerts ask intake for, by name. Null raises them where the SOAR raises its incidents' tickets. |
| `alert_evaluation_frequency` | `PT15M` | How often each rule runs. Sets the price (below). |
| `alert_window_duration` | `PT30M` | How much data the failed run and Sentinel health alerts read each run. Not shorter than the frequency; longer catches late diagnostics. |
| `open_item_lookback` | `P2D` | How far back the two open item alerts and tiles read. |
| `grace_period_minutes` | `20` | How long an incident may wait for its ticket, or a claim for its next step, before it counts. |
| `default_responder` | `default` | The SOAR's default responder, by its key: the one an incident goes to when no route names one of its products. The tile of incidents the default responder took counts its tickets, so set it to the same value as the SOAR stack's `default_responder`. |
| `no_ticket_accounted_stages` | `["opened", "linked"]` | Stages that mean an incident is dealt with: a ticket was opened, or the incident was linked to another incident's ticket (`linked` is kept for the merge Logic App, which nothing writes yet). `skipped` is left out on purpose: the dispatcher only skips a closed incident, a closed incident is never listed, and counting the row would hide an incident that was skipped and then opened again. |
| `alert_incident_without_ticket_enabled` | `true` | Run "An incident has no ticket". |
| `alert_unfinished_claim_enabled` | `true` | Run "A claim never finished". |
| `alert_logic_app_run_failed_enabled` | `true` | Run "A Logic App run failed". |
| `alert_sentinel_health_enabled` | `true` | Run "Sentinel could not run a playbook or rule". |
| `alert_ticket_not_raised_enabled` | `true` | Run "A ticket could not be raised". |
| `alert_service_health_enabled` | `true` | Run "Azure has an incident affecting the SOC". |
| `alert_service_health_services` | the nine below | The services whose incidents it watches, by Service Health's own names, which can be older than the product's: "Action Groups", "Alerts", "Azure Active Directory", "Azure Monitor", "Azure Resource Manager", "Azure Sentinel", "Log Analytics", "Logic Apps", "Storage". A name Service Health does not know never matches; the variable's description says how to list the names it knows. |
| `alert_resource_health_enabled` | `true` | Run "The Sentinel workspace or the ledger is down". |
| `action_group_api_version` | `2024-10-01-preview` | api-version for the action groups: the first with their managed identity. |
| `dashboard_api_version` | `2025-04-01-preview` | api-version for the dashboard. |
| `logic_app_api_version` | `2019-05-01` | api-version for reading intake's trigger URL. |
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

All five log search alerts at the default frequency come to about £1.90 (USD 2.50) a month. The
price list has meters only for these four frequencies. Activity log alerts, which the Service Health
and Resource Health alerts are, have no charge. The dashboard has no meter of its own, and neither
its Resource Graph query nor its queries of Analytics tables are charged. The action groups' emails
and calls to intake are billed separately as notifications, and intake's runs as Logic App actions.

## Diagrams

The pages are draw.io's, in [docs/diagrams/03-observability.drawio](docs/diagrams/03-observability.drawio).
Edit the file in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG
with the diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [Alerts](docs/diagrams/export/03-observability-Alerts.svg) | The four SOC health alerts: the tables each query reads, the identity it reads them as, and the action group that emails and raises a ticket through the SOAR's intake Logic App. |
| [Outage alerts](docs/diagrams/export/03-observability-Outage-alerts.svg) | The alerts that only email, "A ticket could not be raised" and the two activity log alerts: what each reads or watches, and why none of them reaches intake. |
| [Dashboard](docs/diagrams/export/03-observability-Dashboard.svg) | Each section of the dashboard, top to bottom, and what it reads: Azure Resource Graph, the Sentinel workspace's tables, or Azure Monitor metrics. |
| [Logic Apps section](docs/diagrams/export/03-observability-Logic-Apps-section.svg) | Which resource in the SOAR resource group fills each row of the Logic Apps section, and what the tiles under the rows read. |
