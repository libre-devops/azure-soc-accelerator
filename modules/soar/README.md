# modules/soar

This module is the automation that turns a Microsoft Sentinel incident into a ticket and keeps the
two in sync. It also raises tickets for Azure Monitor alerts and other callers, through
[intake](#intake). It is a set of small Logic Apps, each with one job and, where it needs one, its
own managed identity. It stores no secrets.

A SOAR stack calls the module once. The two stacks are
[soar-servicenow-oidc](../../stacks/soar-servicenow-oidc/README.md) and
[soar-jira](../../stacks/soar-jira/README.md). The stack looks up what `01-platform` created (the
Sentinel workspace, the data collection rule and the ledger table) and passes it in as `platform`,
with the names and the settings of its ticket system. The module creates everything in its own
resource group.

## What it deploys

| Resource | Name | Purpose |
| --- | --- | --- |
| Resource group | `resource_group_name`; the stacks set it to `rg-<short>-<loc>-<env>-002` | Contains everything below. Microsoft Sentinel and the Defender portal are granted their playbook roles on this resource group only. |
| Logic App | `logic-<short>-<loc>-<env>-dispatcher` | The single entry point. Sentinel runs it for every incident it creates or changes. |
| Logic Apps | `logic-<short>-<loc>-<env>-responder-<key>` | One per product. Builds the ticket for an incident that product raised. |
| Logic App | `logic-<short>-<loc>-<env>-skipped` | The responder that raises no ticket. Records that the incident was skipped intentionally, and adds a comment to the incident saying so. See [Skipped incidents](#skipped-incidents). |
| Logic Apps | `logic-<short>-<loc>-<env>-ticket-<system>` | One per configured ticket system: `ticket-servicenow`, `ticket-jira`. These are the only Logic Apps that know about a ticket system. |
| Logic App | `logic-<short>-<loc>-<env>-sync` | Updates the ticket with what changed on the incident, and closes or reopens it. |
| Logic App | `logic-<short>-<loc>-<env>-sweep` | A timer. Finds incidents whose ticket is missing or out of sync and re-runs them through the dispatcher. It passes a deleted incident to `sync`. |
| Logic App | `logic-<short>-<loc>-<env>-watch` | A timer. Re-runs a new ticket's incident through the dispatcher a few times in roughly its first hour, so the ticket is updated with the alerts and entities Microsoft Sentinel adds after it opens. See [Late alerts and entities](#late-alerts-and-entities). |
| Logic App | `logic-<short>-<loc>-<env>-intake` | The entry point for tickets that are not for an incident: Azure Monitor alerts, through an action group, and requests from any other caller. It calls only the ticket Logic Apps. |
| Managed identities | the `identity_name` in each ticket system's settings; the stacks set it to `id-<short>-<loc>-<env>-001` | One per configured ticket system. Its ticket Logic App signs in to the ticket system as this identity. It has no Azure role, and it can be assigned only in its own region and only to a Logic App. |
| API connection | `azuresentinel` | The dispatcher's trigger. It signs in with the dispatcher's own identity. |
| Automation rules | two | Run the dispatcher when an incident is created, and when its status, severity or owner changes or an alert is added to it. |
| Role assignments | | Each Logic App's identity is granted only what that Logic App needs, at the narrowest scope that allows it. |

By default all are Consumption Logic Apps, billed for each action that runs. When no incidents
arrive, only the sweep and watch timers run. See [Cost](#cost).

With `hosting = "standard"` the module creates no Logic App and no connection. It renders the same
definitions for Logic App Standard and describes each app in its `standard_apps` output.
[modules/soar-standard-hosting](../soar-standard-hosting/README.md) builds the apps from that
description, and this module takes their ids and identities back in `standard` for the role
assignments and the automation rules. See [the enterprise tier](../../docs/enterprise-tier.md).

## How an incident becomes a ticket

1. Sentinel creates an incident and an automation rule runs `dispatcher`.
2. `dispatcher` reads the incident's row in the ledger, an Azure Storage table with one row per
   incident, and makes one of these decisions:

   | Decision | When | What happens |
   | --- | --- | --- |
   | `open` | The ledger has no row, and the incident is not closed. | The dispatcher claims the incident and calls the product's responder, or `skipped` if no ticket is raised for the incident. |
   | `resume` | A claim exists with no ticket, and it is older than `claim_stale_minutes`. Or the incident was skipped and now needs a ticket. | The dispatcher takes over the claim and calls the responder. |
   | `defer` | A claim exists and is not yet stale. | Nothing. Another run is raising the ticket. |
   | `sync` | The incident has a ticket. | The dispatcher calls `sync`. |
   | `skip` | The incident was closed before a ticket was raised, or the incident and its ticket are both closed, or the incident was skipped and should still be. | Nothing is called. The row records which case applied. |

3. The responder takes over the claim, builds the ticket in a format that is independent of any
   ticket system, and calls the ticket Logic App, passing the destination if it has one. It then
   comments on the incident with the ticket's number and a link, writes the `opened` row, and
   finally writes the ticket's number and destination to the ledger. The ledger is written last
   because every later run reads it first. If a run fails part way, the ledger still shows no open
   ticket, so the run that takes over the claim finds the ticket by its correlation id and records
   all three again. The comment's id is derived from the incident's id, so a repeat overwrites the
   comment instead of adding a second one.
4. The ticket Logic App searches for a ticket that already has the incident's correlation id, and
   creates one only if none exists.

Later changes use the same entry point. A second automation rule runs `dispatcher` again when the
incident's status, severity or owner changes, or an alert is added to it. All four conditions are in
one rule, so a change that meets two of them starts one run. The dispatcher finds the ticket in the
ledger and calls `sync`. `sync` compares the incident with what was last synced to the ticket and
sends a note, a close or a reopen. A note describes what changed and lists each alert and entity not
yet synced to the ticket. If there is nothing to send, that outcome is recorded too.
[How sync handles a change](#how-sync-handles-a-change) has the details.

![Libre DevOps - Incident to Ticket Diagram](../../docs/diagrams/export/soc-accelerator-Incident-to-ticket.svg)

### Claiming an incident

Sentinel can run a playbook twice for one incident, and two runs must not raise two tickets. The
claim prevents this. It relies on two Azure Table storage guarantees: inserting a row that already
exists fails, and an update conditional on a row version (an ETag) fails if the row has changed
since.

- To open, the dispatcher inserts the row. One run's insert succeeds and all others fail.
- To resume, the dispatcher updates the stale row, conditional on the version it read.
- In both cases it reads the row back and relies only on that result. The run owns the incident if
  the row identifies this run. If the row identifies another run, that run owns the incident. Any
  other outcome is a failure.
- The responder takes over the claim the same way, using the version the dispatcher confirmed,
  before it calls the ticket system. A responder that another run has overtaken raises nothing.

The row's partition key is the workspace's id and its row key is the correlation id. Its state moves
through `claimed`, `opening`, `open` and `closed`, or from `claimed` to `skipped` for a skipped
incident. The row stores:

- the ticket's system, id, number and address;
- the destination the ticket was raised in (`TicketDestination`, empty for the default location for
  new tickets);
- the responder that raised it;
- what was last synced to the ticket: status, severity, owner, number of alerts, the alerts and
  entities already synced, and the last-modified time of the incident as it was when synced.

`sync` stores three more things on the row: its lease, a close that the ticket system is holding,
and that the ticket was notified of its incident's deletion
([How sync handles a change](#how-sync-handles-a-change)).

### Correlation id

The correlation id is the incident's resource name in Microsoft Sentinel, a GUID that does not
change. It is used as:

- a field on the ticket, which is how a ticket is found again: `correlation_id` in ServiceNow, the
  `socIncident` issue property in Jira;
- the ledger's row key;
- `CorrelationId` on every row in `SocIncidents_CL`;
- the client tracking id of every Logic App run, so the run logs can be searched by it.

Given one id, `03-observability` shows everything that happened to an incident, in order.

### Late alerts and entities

Microsoft Sentinel keeps adding alerts and entities to an incident after raising it, often after the
ticket is open. Entities in particular arrive late. Two mechanisms get them onto the ticket:

- The automation rule for a changed incident runs the dispatcher when an alert is added. An added
  alert does not change the status, severity or owner, so the rule has a separate condition for it.
  A single write that meets two of the rule's conditions (a new severity and a new owner, for
  example) runs the dispatcher once, and the payload lists both in `incidentUpdates.updatedFields`.
  Two writes run it twice, even half a second apart. Each run has its own change, and the ticket
  gets a note for each, in order.
- `watch`, a timer, re-runs the incident of each new ticket through the dispatcher 5, 15, 35 and 75
  minutes after the ticket opened (`watch.offsets_minutes`), because an entity that arrives on its
  own does not trigger an automation rule.
  - It asks Sentinel to run the dispatcher on the incident, as the sweep does, so the run gets the
    incident as it is at that moment.
  - It finds the tickets from their `opened` rows in `SocIncidents_CL`, timed by when each row
    reached the workspace (its ingestion time) and not by when it was written. A row that arrives
    late therefore delays the runs and is not missed.
  - It excludes an incident whose latest row shows it as closed, and one that Sentinel reports as
    deleted.
  - Each run reads one time window per offset, the same length as the timer's interval. The windows
    of one run continue from those of the previous run, so a ticket is re-run once per offset. Two
    offsets closer together than the interval can fall in the same run, which re-runs the ticket
    once for both.
  - The windows are shifted half an interval back from each run, so a run that starts slightly early
    or late reads the same windows. A check therefore happens between half an interval and one and a
    half intervals after its offset. With the defaults, the first check is between 7.5 and 12.5
    minutes after the ticket opened.
  - Watch writes no rows, does not touch the ledger and makes no decisions. The dispatcher and
    `sync` runs it starts record what they did.

The ledger row stores a key for each alert and each entity already synced to the ticket
(`SyncedAlertIds` and `SyncedEntityKeys`, each a JSON list of at most 200 keys). The responder
records the ones in the payload it raised the ticket from, in the same write that records the
ticket.

Whenever `sync` updates the ticket, it lists each alert (name, product and severity) and each entity
(one line, made safe in the same way as the ticket's sections) that is not already in those lists.
It lists at most 30 lines, followed by a count of the rest, and adds the keys once the ticket system
has accepted the note. An alert's key is its own id. An entity's key is its kind and its identifier
(an account's sign-in name, a device's full name, an address, a URL, a file's folder and name, a
hash), lower-cased. An entity sent again in a different order or case is therefore not listed twice.
A note with nothing to report is not sent.

- A ledger row written before these lists existed has neither. `sync` then records the incident's
  current alerts and entities and lists none of them, so an older ticket is not filled with items it
  already shows. The next alert or entity to arrive is the first one listed.
- A close lists nothing new, because a ticket is closed with its resolution only. The lists are left
  unchanged, and anything that arrived is listed the next time the ticket is updated, including by a
  reopen.
- While an incident has more alerts, or more entities, than the ledger stores (200), none of that
  kind is listed. An item left off a full list cannot be distinguished from a new one, so it would
  be listed again at every sync. The note's Alerts line still gives the alert count.
- If the ledger write after a note is lost, the next note lists the same alerts and entities again.
  A duplicate note is preferable to a missing one.

### How sync handles a change

#### One run at a time per incident

Two runs for one incident often start within a second of each other, because the automation rule,
the sweep and watch can all submit the same incident. Before `sync` compares anything, it takes a
lease on the incident's ledger row. The lease is the run's name and an expiry time fifteen minutes
ahead, written conditionally on the row version it read, so only one of two runs can write it. A run
that finds the row leased waits ten seconds and checks again, for slightly longer than a lease
lasts. It then compares the incident with what the other run recorded, so the same change is not
sent twice. Every path that succeeds ends with a single write that records what was synced to the
ticket and releases the lease.

A run that fails releases its lease as well, if it holds one, with a write that changes nothing
else on the row and is conditional on the row version read under the lease. In two cases the lease
is left to expire, and the next run for that incident can wait up to fifteen minutes:

- A ticket Logic App was called and did not answer: the call timed out, or the platform answered
  HTTP 502 or 504 in its place. That Logic App may still be updating the ticket, and the lease is
  what stops another run from sending the same change alongside it. A ticket Logic App that fails
  answers HTTP 502 itself, with the code `TicketFailed`. That is an answer, as a refusal such as
  HTTP 409 is, so the lease is released.
- The ledger refuses the release, for example because the row has changed since the run read it
  (HTTP 412). The run still fails with the original error, and the `failed` row and the comment on
  the incident are still written.

Fifteen minutes is longer than a ticket Logic App takes over a read and a note when the ticket
system has stopped responding: three attempts of up to 2 minutes each, ten seconds apart, for each
of the two calls, which is 12 minutes 40 seconds. A held close and a reopen make more calls, so
such a run can still be working when its lease expires. If another run then takes the row, the
ledger refuses the slower run's final write, because the row version has changed, and the ticket
may receive the same update from both runs.

#### Out-of-order runs

Runs can finish out of order, so the ledger stores the last-modified time of the incident as it was
when last synced to the ticket (`SyncedModified`). A run with an older version of the incident than
that writes a `skipped` row and sends nothing to the ticket. Comparing an older version with a newer
record would undo the newer change, for example by reopening the ticket of an incident that was
closed a moment later.

#### Confirming a close or a reopen

`sync` records a close or a reopen only when the `state` in the response confirms it: closed for a
close, open for a reopen. A ticket system can accept a request and leave the ticket unchanged. If a
close that did not happen were recorded, the ticket would stay open permanently, because the ledger
would show nothing left to close. A response in the wrong state, with no reason given, leaves the
ledger unchanged and fails the run, with a `failed` row that records the response. The sweep retries
later.

#### Severity is set once

A ticket's severity field is set when the ticket is raised and is not written again, so later
changes to it by the ticket system or the people working the ticket are not overwritten. A severity
change on the incident reaches the ticket as a line in a note ("Severity: High to Low"), and the
field is left unchanged.

#### Held closes

ServiceNow keeps a security incident open while it has open response tasks, and a Jira workflow may
have no transition to a closed status from the issue's current status. For a close like this, the
ticket Logic App responds with the ticket still open and the reason, in `refused`. `sync` then adds
one note to the ticket, stating that the incident is closed in Microsoft Sentinel, what the ticket
system responded, and the resolution the ticket would have been closed with. `sync` writes a `held`
row and the run succeeds, because nothing is broken and only a person can do what the ticket system
is waiting for.

The ledger stores when the close was first held (`CloseHeldSince`), so the ticket gets the note
once. Later attempts write a `held` row and add nothing to the ticket. The
[sweep](#failure-handling) sees a closed incident with an open ticket and retries at its usual
intervals, and the close succeeds once nothing is keeping the ticket open. After
`sweep.lookback_days` the sweep stops retrying, and the ticket is left for a person to close. A held
close does not fail a run, so no alert fires for it. The `held` rows are its record.

#### Ticket closed while its incident is open

Someone can close a ticket in the ticket system while the incident is still open in Microsoft
Sentinel. `sync` is not notified when this happens, so it finds out the next time the incident
changes. A note for an open incident is sent with `carryOnIfClosed`, and the ticket Logic App then
handles a closed ticket the way a reopen would. The ticket is reopened if the ticket system allows
it. If it does not (a closed ServiceNow security incident is final, and a Jira workflow may have no
transition back), a new ticket is raised that continues the closed one, and each ticket references
the other. The note is added to whichever ticket now tracks the incident, and the note's row records
which of the two happened. A note does not reopen the ticket of a closed incident.

#### Continuation in a new ticket

A response can identify another ticket (`continues`), as it does when a reopen or a note continues
in a new ticket. `sync` first adds a comment to the incident that gives the new ticket and the
ticket it continues from. The ledger row is then updated to the new ticket, and every later note,
close and reopen goes to it. It is a new comment because the Microsoft Defender portal does not show
an edit made to a comment through the API.

#### Confidential alerts on an ordinary ticket

The first responder to handle an incident keeps it, so an alert that joins later goes to the ticket
the incident already has. When that alert comes from a product of a responder marked `confidential`
(data loss prevention and insider risk, with the module's defaults), and the ticket was raised by a
responder that is not, `sync` withholds the confidential detail:

- The note gives the number of confidential alerts that arrived and the incident's link, for staff
  authorised to read them. It does not list the alerts or their product.
- New entities are counted and not listed, because an incident's entities do not show which alert
  they came with.
- For as long as the incident has such an alert, the analyst's closing comment is left off the
  ticket and the link is given in its place, because the comment is free text about the case.

Alerts from other products are listed as usual, and the `noted` row counts what was withheld. The
incident itself still shows everything to anyone who can read it in Microsoft Sentinel. There are
two limits. `sync` does not move the incident to a confidential ticket, and it cannot remove what a
ticket has already been given. An incident sent to an ordinary responder by a `route:` label is
raised as an ordinary ticket with everything that responder shows, regardless of its products. Label
a confidential incident only for a confidential responder.

#### Deleted incidents

Microsoft Sentinel cannot run anything on an incident that no longer exists, so no automation rule
or dispatcher run can report a deletion. The sweep reads the last row Sentinel keeps for the
incident and passes it to `sync` directly. `sync` adds one note to the ticket, stating that the
incident was deleted and that the ticket will receive no further updates. It records the deletion on
the ledger (`DeletedAt`) and writes a `deleted` row. The ticket is otherwise left unchanged, for a
person to finish and close, because a deletion does not show whether the work is done. A ticket that
is already closed gets no note.

## Audit trail

The dispatcher, the responders, `skipped`, `sync` and the sweep write a row to `SocIncidents_CL` in
the Sentinel workspace at each step. Run history expires and cannot be queried. The table can be.

| Stage | Written by | Meaning |
| --- | --- | --- |
| `received` | dispatcher | A run started for the incident. The row includes the decision. |
| `claimed` | dispatcher | The ledger confirmed that this run owns the incident. |
| `dispatched` | dispatcher | The responder, `skipped` or `sync` was called. The row lists the incident's products. |
| `duplicate` | dispatcher, responder, skipped | Another run owns the incident, so this one stopped. |
| `skipped` | dispatcher, sync, skipped | No action was needed, and the row gives the reason. A row with `skipped` as its responder means the incident was skipped intentionally, and it ends with the products that decision was based on. |
| `opened` | responder | The ticket was raised, or an existing one was found. The row includes its number and address. |
| `noted` | sync | The ticket was updated with what changed. |
| `closed` | sync | The ticket was closed. |
| `held` | sync | The incident is closed and the ticket system did not close its ticket. The row gives the ticket system's response. |
| `deleted` | sync | The incident was deleted in Microsoft Sentinel, and its ticket was notified. |
| `redriven` | sweep | The sweep picked up the incident to re-run it through the dispatcher, or to pass it to `sync` as deleted. The row gives the reason and the retry number (attempts after the first). |
| `failed` | any | A run failed. The row gives the call that failed and the response it received. |

Intake writes no rows. Its tickets are not for an incident, so the ticket system and intake's own
run logs are their record. Watch writes no rows either, because the dispatcher and `sync` runs it
starts write their own. The ticket Logic Apps write none: each returns its result to its caller,
which records it.

### The `Confidential` column

This column is true on rows about an incident whose detail is restricted to authorised readers. A
query, a workbook or an agent reading the table can therefore identify these incidents without
knowing which responders or products are marked `confidential`. It is true on:

- the dispatcher's `dispatched` row, when the responder it chose is a confidential one;
- every row a confidential responder writes;
- the rows `skipped` writes for an incident that has an alert from a confidential responder's
  product;
- the rows `sync` writes when a confidential responder raised the incident's ticket, or when the
  incident has a confidential alert that joined an ordinary ticket
  ([How sync handles a change](#how-sync-handles-a-change)).

It is false on every other row, including a row written before its run had the information to
decide. That covers the dispatcher's other rows, a `failed` row from a `sync` run that ended before
it had read the ledger and the alerts, and every row the sweep writes, because the sweep reads
neither. Treat an incident as confidential if any of its rows is true. A single false row is not
conclusive. A row written before the column existed has no value in it.

## Failure handling

- Each Logic App does its work inside one scope, and a run in which that scope fails ends as Failed,
  so a broken run does not report success. The dispatcher, a responder and `sync` first write a
  `failed` row and comment on the incident. The sweep writes a `failed` row. The ticket Logic App
  can write only to the ticket system, so it returns the reason to its caller.
- The detail gives the call that failed, its status and the other service's response. An error
  response from the ticket system is passed back through the ticket Logic App and the responder, and
  appears on the incident.
- A failed read is not treated as an empty result. If the ledger cannot be read, the dispatcher
  stops. It does not conclude that the incident is new.
- The product's own section of a ticket is the only step allowed to fail. The ticket is raised
  without it, and the row records that.
- The sweep runs every `sweep.interval_minutes`. It reads Sentinel's own record of its incidents, so
  it finds:
  - an incident no Logic App ever ran for;
  - one whose status or severity no longer matches what was synced to the ticket;
  - one that was already closed when its ticket was raised (a claim that is taken over raises the
    ticket regardless of the incident's status);
  - one with a run that failed after the ticket was last synced, such as a note that could not be
    added.

  It reads the rows of `SocIncidents_CL` as far back as the table retains them, so a ticket opened
  weeks ago is still matched when its incident closes today. It re-runs each incident through the
  dispatcher, at most `sweep.batch_size` per run, oldest first.
- The sweep does not retry indefinitely. An incident it has not tried since its ticket was last
  synced is due immediately. After an attempt that changes nothing, it waits `sweep.grace_minutes`,
  then twice that, doubling up to `sweep.retry_cap_minutes` (four hours). It stops once the first of
  those attempts is older than `sweep.lookback_days`. This covers a ticket system outage. A close
  that the ticket system is holding, such as a ticket its own rules keep open, is retried a few
  times a day for a week and then left to a person. The incident's next change, or a manual run of
  the dispatcher on it, restarts the retries.
- The sweep paces itself from its own `redriven` rows. A row is not visible to a query for about a
  minute after it is written. Two runs within a couple of minutes of each other can therefore pick
  up the same incident twice, for example when one is started manually just before the timer's run.
  The dispatcher decides from the ledger, not from the workspace, so the second run gets a `skipped`
  row and nothing is done twice.
- A deleted incident cannot go through the dispatcher. Sentinel keeps a last row for it in
  `SecurityIncident` with the status `Deleted`, and cannot run anything on an incident that no
  longer exists. Watch excludes it. The sweep picks it up when its ticket is open and has not been
  notified, and passes it to `sync` directly with the contents of that last row.
  [`sync` notifies the ticket once](#how-sync-handles-a-change). A deleted incident with no
  ticket, or with a closed ticket, is left alone. The `Deleted` row takes a few minutes to reach the
  workspace, so a run that starts just after a deletion can still try the dispatcher on the incident
  once, and that attempt fails.
- If the sweep's query cannot be run, or its result is incomplete, the run fails instead of being
  treated as nothing to do. An incident the sweep cannot pass on does not stop the others. That
  incident gets a `failed` row under its own correlation id, which gives the action that failed
  (running the dispatcher on the incident, or passing the deleted incident to `sync`) and the
  response. The run fails once all incidents have been tried.
- The first run of the sweep and of watch is one interval after first deployment, and at least half
  an hour after it. A timer with no start time fires as soon as its Logic App is created, before the
  Logic App's identity has any role, and that run is denied access. A plan applied more than half an
  hour after it was created can still lose its first run this way. The next run works.
- Watch runs every `watch.interval_minutes`. If its query cannot be run, or the result is incomplete
  (an error alongside the table, or no table), the run fails instead of being treated as nothing to
  do. Watch re-runs incidents one at a time. An incident it cannot re-run does not stop the others,
  and the run fails once all have been tried. The run's error gives the number that could not be run
  and the correlation id of the first, with Sentinel's response. Watch writes no rows, so a failed
  watch run is its own record, and `03-observability` reports it under "A Logic App run failed". A
  ticket that a failed run missed is re-run at its next offset.
- Intake has no incident to comment on and writes no rows, so a failed intake run is its own record.
  `03-observability` raises "A ticket could not be raised" when an intake run fails. That alert only
  sends email, so it cannot loop back through intake.

## Routes and responders

`responders` maps a short key to the alert products that responder handles. Every key becomes a
Logic App, `responder-<key>`, rendered from one template
(`workflows/templates/responder.json.tftpl`), and every key with products is a route. The dispatcher
sends each incident to one responder, using the first of these rules that applies:

1. A label `route:<key>` on the incident sends it to that responder, regardless of its products. The
   label `route:skipped` skips it.
2. An incident whose alert products are all listed in `skipped.products` is skipped. See
   [Skipped incidents](#skipped-incidents).
3. The routes are tried in `priority` order, lowest first. The first route that lists one of the
   incident's alert products (`alertProductNames`, matched case-insensitively) gets the incident.
4. An incident that no route matches goes to `default_responder`.

The first match gets the whole incident. An incident with alerts from several products goes to the
first route that matches any of them. Spanning several products does not send it to `xdr`. A
Defender XDR incident with an endpoint alert goes to `endpoint`, and one with a data loss prevention
alert goes to `purview`, regardless of its other alerts.

| Priority | Responder | Products | Ticket sections |
| --- | --- | --- | --- |
| 5 | `purview` | Microsoft Data Loss Prevention, Microsoft Purview Data Loss Prevention, Microsoft Insider Risk Management, Microsoft 365 Insider Risk Management, Microsoft Purview Insider Risk Management, Insider Risk Management | Handling first, then subject accounts, insider risk indicators, the policies and rules matched, files, mail, URLs, devices, cloud applications, each alert's link and triage steps. Titled Confidential. |
| 10 | `identity` | Microsoft Entra ID Protection, Azure Active Directory Identity Protection, Microsoft Defender for Identity, Azure Advanced Threat Protection | Accounts and IP addresses. |
| 20 | `endpoint` | Microsoft Defender for Endpoint, Microsoft Defender Advanced Threat Protection, Microsoft Defender for IoT, Azure Security Center for IoT | Devices, accounts, files, file hashes and processes. |
| 30 | `email` | Microsoft Defender for Office 365, Office 365 Advanced Threat Protection | Mail messages, mailboxes and URLs. |
| 40 | `cloud` | Microsoft Defender for Cloud, Azure Security Center, Microsoft Defender for Cloud Apps, Microsoft Cloud App Security, Microsoft Application Protection | Azure resources, cloud applications, accounts and IP addresses. |
| 90 | `xdr` | Microsoft Defender XDR, Microsoft 365 Defender | The Defender incident's id and link, MITRE ATT&CK tactics and techniques, accounts, devices, IP addresses, files, file hashes, URLs and domains. |
| | `default` | any other | The incident's entities and URLs. |

A product's name here is the name on its alerts. Microsoft renames products, so a route lists the
names an incident might have, old and new. An incident's product names are in `SecurityIncident`, in
`AdditionalData.alertProductNames`. The `03-observability` tile "Incidents the default responder
took, by product" lists any name that is not on a route.

### Defender XDR coverage

Every Defender XDR component that raises alerts is covered. Each one either has a route to a
responder or goes to the default responder, and any of them can be excluded from ticketing by adding
its product name to `skipped.products`.

Most alerts still use the name their product had years ago. Each route therefore matches that name
and the product's current name as well, in case Microsoft renames it on the alerts.
`tests/plan.tftest.hcl` checks the routed rows of this table and fails if a name is removed from its
route.

| Component | Product name on its alerts | Also matched (unconfirmed rename) | Responder | Source of the name |
| --- | --- | --- | --- | --- |
| Microsoft Defender for Endpoint | `Microsoft Defender Advanced Threat Protection` | `Microsoft Defender for Endpoint` | `endpoint` | Defender XDR data connector |
| Microsoft Defender for IoT | `Azure Security Center for IoT` | `Microsoft Defender for IoT` | `endpoint` | Microsoft Sentinel API reference |
| Microsoft Defender for Office 365 | `Office 365 Advanced Threat Protection` | `Microsoft Defender for Office 365` | `email` | Defender XDR data connector |
| Microsoft Defender for Identity | `Azure Advanced Threat Protection` | `Microsoft Defender for Identity` | `identity` | Microsoft Sentinel API reference |
| Microsoft Entra ID Protection | `Azure Active Directory Identity Protection` | `Microsoft Entra ID Protection` | `identity` | Microsoft Sentinel API reference |
| Microsoft Defender for Cloud Apps | `Microsoft Cloud App Security` | `Microsoft Defender for Cloud Apps` | `cloud` | Microsoft Sentinel API reference |
| App governance | `Microsoft Application Protection` | | `cloud` | Community reports only |
| Microsoft Defender for Cloud | `Azure Security Center` | `Microsoft Defender for Cloud` | `cloud` | Microsoft Sentinel API reference |
| Microsoft Purview Data Loss Prevention | `Microsoft Data Loss Prevention` | `Microsoft Purview Data Loss Prevention` | `purview` | Community reports only |
| Microsoft Purview Insider Risk Management | `Microsoft 365 Insider Risk Management` | `Microsoft Purview Insider Risk Management`, `Microsoft Insider Risk Management`, `Insider Risk Management` | `purview` | Insider risk data connector |
| Microsoft Defender XDR's own detections | `Microsoft 365 Defender`, `Microsoft Defender XDR` | | `xdr` | Defender XDR data connector |
| Microsoft Sentinel analytics rules | `Azure Sentinel` | | `default_responder`, intentionally | Observed in a deployment |
| Microsoft Threat Intelligence | Not known | | `default_responder` | No name published |
| Microsoft Security Copilot detections | Not known | | `default_responder` | No name published |
| Defender for AI services | Not known | | `default_responder` | No name published |
| Alerts Defender XDR ingests from another vendor's product | Not known | | `default_responder` | No name published |

Defender Vulnerability Management and Security Exposure Management are not in Microsoft's list of
alert sources, so they have no row.

How much each source can be relied on:

| Source of the name | What it means |
| --- | --- |
| Microsoft Sentinel API reference | The name is in the API's list of products, `MicrosoftSecurityProductName`. |
| Defender XDR data connector | Microsoft's Defender XDR data connector filters `SecurityAlert` on the name. |
| Insider risk data connector | Microsoft's insider risk data connector filters `SecurityAlert` on the name. |
| Observed in a deployment | An incident from a scheduled analytics rule had this name in a deployment of this module. |
| Community reports only | Seen in other people's workspaces. No Microsoft page lists the name. |
| Unconfirmed rename (third column) | A guess at the name a rename would produce. None has been seen on an alert. A wrong guess matches nothing, and a right one keeps the product on its route after a rename. |
| No name published | Microsoft documents no product name. The incident goes to the default responder, so it still gets a ticket. The `03-observability` tile "Incidents the default responder took, by product" shows the name it had, which is the name to add to a route or to `skipped.products`. |

To list every product name a workspace has received:

```kusto
SecurityAlert
| where TimeGenerated > ago(90d)
| summarize Alerts = count() by ProductName, ProviderName
```

Two Microsoft behaviours decide whether Microsoft Purview incidents arrive in the first place:

| Product | What Microsoft does | Effect | What to do |
| --- | --- | --- | --- |
| Microsoft Purview Data Loss Prevention | Since 12 October 2026, a built-in alert tuning rule in the Defender portal, "Set-As-Behavior - Data Loss Prevention (DLP) Alerts", records a policy match as a behaviour. | No alert is raised, so there is no incident and no ticket. | Disable the rule (System, Settings, Microsoft Defender XDR, Alert tuning). `purview` receives data loss prevention incidents from then on. |
| Microsoft Purview Insider Risk Management | Microsoft says an insider risk incident that Defender XDR shares with Microsoft Sentinel has no alerts. | An incident with no alerts has no product name, so no route matches. It would go to the default responder as an ordinary ticket, not a confidential one. | Use Microsoft's Purview Insider Risk Management data connector for Microsoft Sentinel (`enable_insider_risk_connector` in [stacks/02-content](../../stacks/02-content/README.md#feature-flags)), whose alerts have the name `purview` matches, and turn off insider risk sharing with Defender XDR. The connector's alerts need an analytics rule to become incidents: see [Insider risk incidents](../../docs/defender-testing.md#insider-risk-incidents). This is untested on a tenant with the product: see [Not yet tested in Azure](#not-yet-tested-in-azure). |

### Ticket contents

The template builds the ticket from its title, severity, summary and facts, then the product's
sections, and finally an **Alerts** section, which every responder includes. The Alerts section
lists each alert's name, product, severity and time for up to 30 alerts, followed by a count of any
more the incident has and the incident's link in the Microsoft Defender portal, if it has one. The
ticket's own link also opens the Defender portal when that link exists, and the Azure portal
otherwise.

An incident provided by Microsoft Defender XDR has that link. Once the workspace is onboarded to the
Defender portal, that is every incident a rule or a product raises. Microsoft documents the link in
the incident's `additionalData`, and the Microsoft Sentinel API returns it there. The payload
Sentinel passes to a playbook does not include it, only the provider's name and the Defender
incident id. The responders and `sync` therefore build the link from that id and the tenant, in the
format the API returns (`https://security.microsoft.com/incident2/<id>/overview?tid=<tenant>`). If a
payload does include a link, they use it unchanged. An incident provided by Microsoft Sentinel
itself, such as one created through the API, does not exist in the Defender portal, so its ticket
links to the Azure portal.

Sentinel sends some values it does not know as an empty string instead of omitting them. This
applies to the senders of a mail message and to a mailbox's sign-in name, as Sentinel's own rules
map them. A ticket shows "an unknown sender" for one of these, and omits a delivery that Sentinel
gives as `Unknown`.

Values that a person could click or paste by mistake are made safe (defanged). This applies to the
sections that `purview`, `xdr`, `identity` and `cloud` build, and to the lines `sync` adds for
alerts and entities that arrive later. The default and email responders already do the same for
URLs. The replacements are:

- `hxxp` for `http`, and `[.]` for each dot, in URLs, domains and host names;
- `[.]` and `[:]` in IP addresses;
- `[@]` and `[.]` in email addresses and user principal names.

Free text, such as an alert's description, keeps its dots and loses only what makes it a link
(`http` and `@`). Links into Microsoft's portals are left unchanged, because they are needed to work
the ticket.

### purview

Data loss prevention and insider risk management share one responder. Both are Microsoft Purview
alerts about what a person did with the organisation's data. Every ticket `purview` raises is
confidential, whichever of the two kinds of alert the incident has and regardless of its other
alerts:

- The title starts with `Confidential: `, the responder's `title_prefix`, before the incident's
  number, so the ticket is marked in a ticket list before anyone opens it.
- The first section is **Handling**. It states that the ticket is confidential, that the subject is
  not to be contacted or alerted, and that Microsoft Defender XDR does not pseudonymise this data,
  so the ticket is shared only with staff authorised to see it.
- The remaining sections depend on which alerts the incident has. The data loss prevention sections
  are the policies and rules matched, as the alerts give them, then files, mail messages, mailboxes,
  URLs, devices and cloud applications. The insider risk sections are the subject accounts, and each
  alert's indicators from its description. Each alert's link and the triage steps follow. An empty
  section is omitted.

Routing does not restrict access. A ticket raised where everyone works can be read by everyone. Give
`purview` a `destination` that only staff authorised to see these cases can read (see
[Destination for confidential tickets](#destination-for-confidential-tickets)).

`purview` is marked `confidential`, which covers an incident that another responder handled first.
An incident goes to `purview` only if it has one of its alerts when the ticket is raised. A data
loss prevention or insider risk alert can join an incident that already has an ordinary ticket. That
ticket then gets a note that a confidential alert arrived and where to read it, with no detail of
the alert ([How sync handles a change](#how-sync-handles-a-change)).

### xdr

`xdr` is the last route, at priority 90. It handles an incident whose alerts Defender XDR raised
itself, with none from a product on an earlier route. Its sections give the Defender incident's id
and link, the MITRE ATT&CK tactics and techniques Microsoft Sentinel recorded for the incident, then
the accounts, devices, IP addresses, files, file hashes, URLs and domains among its entities.

### Skipped incidents

Some products' alerts are handled in the product itself, or not at all. A ticket for each of their
incidents only hides the tickets that matter. List those products in `skipped`:

```hcl
skipped = {
  products = ["Microsoft Cloud App Security", "Microsoft Defender for Cloud Apps"]
}
```

`skipped` is the responder that raises no ticket. It is a separate Logic App and is always deployed,
but it does nothing until a product is listed for it or an incident is labelled for it. The
dispatcher decides as follows, and the first row that applies wins:

| Incident | Result |
| --- | --- |
| Has the label `route:skipped` | Skipped, regardless of its products. |
| Has the label `route:<key>` for a responder | Sent to that responder, even if every one of its products is in `skipped.products`. |
| Has no alert products | Routed as normal. An incident is not skipped when nothing shows where it came from. |
| Every alert product is in `skipped.products` | Skipped. |
| At least one alert product is not in `skipped.products` | Routed as normal, across all of its products. The ticket lists every alert, including those from listed products. |

Three points follow from the table:

- A single alert from an unlisted product is enough to raise a ticket, whether or not that product
  has a route. Defender XDR correlates alerts from several products into one incident, and an alert
  that is noise on its own can be evidence next to another. An incident with a Defender for Cloud
  Apps alert and an endpoint alert goes to `endpoint`, and its ticket lists both.
- A product can be on a route and in `skipped.products` at the same time. Leave it on its route,
  because the route still decides where a mixed incident goes.
- Matching is exact and case-insensitive, as it is for routes. List both the name the alerts use and
  the product's current name: see
  [the table above](#defender-xdr-coverage).

A skipped incident is still recorded. The dispatcher claims it and calls `skipped` as it would any
responder. `skipped` takes over the claim, then:

1. comments on the incident, stating that no ticket is raised for it intentionally, the reason (its
   products, or its label), and that a ticket is raised if an alert from a ticketed product joins
   it;
2. writes a `skipped` row to `SocIncidents_CL` with `skipped` as its responder, the reason and the
   incident's products;
3. sets the ledger row to `skipped`, as the last step, so a run that failed part way is taken over
   and repeated.

`skipped` does not close or modify the incident. It stays in the queue for whoever handles it in the
Defender portal. What happens afterwards:

| Event | Result |
| --- | --- |
| The incident changes and should still be skipped | The dispatcher writes a `skipped` row with the incident's current products. Nothing is called and no second comment is added. |
| An alert from a ticketed product joins it, or its label is changed to a responder's | `resume`: the responder takes over the ledger row and raises the ticket, which lists every alert. The ticket's comment replaces the one that said no ticket is raised. |
| It is closed | Nothing, because there is no ticket to close. If it is reopened, it is evaluated again as above. |
| A run for it is lost | The sweep re-runs it through the dispatcher once it has a product that its last `skipped` row does not list. |

A change to the list does not reach an open incident immediately. It applies at that incident's next
change, because open incidents are not evaluated again when a product is removed from the list.
Adding a product has no effect on an incident that already has a ticket. That ticket is kept in sync
until it closes.

`03-observability` counts skipped incidents in the tile "Incidents left without a ticket by design,
by product", so the effect of the list stays visible. Its alert for an incident with no ticket does
not fire for a skipped incident, unless that incident has had a product its `skipped` row does not
list for longer than the grace period. A row that `skipped` writes is marked confidential when the
incident has an alert from a confidential responder's product.

### Adding a responder

```hcl
responders = {
  default = {}
  network = {
    priority = 25
    products = ["Azure Firewall"]
  }
}
```

Setting `responders` replaces the whole default. A caller that adds one responder must also list the
others it wants to keep, as `variables.tf` gives them.

The only part that differs between products is one fragment,
`workflows/templates/enrich/<key>.json`. It is a few steps that read the incident's entities and end
with `Compose_-_Product_sections`, a list of headings and lines. A key without its own fragment uses
`default.json`.

Three optional settings change more than the ticket's sections:

| Setting | Effect |
| --- | --- |
| `title_prefix` | Added before the title of every ticket the responder raises (at most 40 characters). If unset, a ticket has the incident's own title. |
| `destination` | The name of the entry in `ticket_destinations` that the responder's tickets are raised in. If unset, a ticket goes to the default location for new tickets. |
| `confidential` | Changes what other tickets receive. `sync` withholds the detail of an alert from this responder's products from a ticket that no confidential responder raised ([How sync handles a change](#how-sync-handles-a-change)). It also marks the incident in the incident table: rows about an incident this responder handles, or one that has an alert from its products, are true in their `Confidential` column ([Audit trail](#audit-trail)). `purview` is the only responder that has it set by default. |

Each product intentionally has its own Logic App. A failure, a change or a run history then belongs
to one product and does not affect the others.

## Ticket systems

The module supports two ticket systems, ServiceNow and Jira. A ticket system is part of the SOAR
when its settings are supplied in `servicenow`, `jira`, or both. Each configured system gets its own
ticket Logic App and its own identity. `ticket_system` selects where new tickets are raised. If it
is unset, the configured system is used. If both are configured, it must be set.

Each SOAR stack passes one ticket system to the module. The module accepts both together so that an
environment can move from one to the other without stranding the tickets already open. No stack here
does that yet.

Responders and `sync` are written against one contract and are not aware of any ticket system. A
ticket Logic App accepts this request:

```json
{
  "operation": "open | note | close | reopen",
  "correlationId": "the incident's resource name",
  "destination": "optional: a destination's name, for a ticket that belongs somewhere else",
  "ticket": { "title": "", "severity": "", "category": "", "summary": "", "sourceUrl": "", "facts": [], "sections": [] },
  "ticketId": "for note, close and reopen",
  "note": "for note and reopen",
  "carryOnIfClosed": "optional, for note: true when the incident is still open, so a ticket someone closed is carried on",
  "resolution": "for close"
}
```

It returns this response:

```json
{ "ticketSystem": "servicenow", "ticketId": "", "ticketNumber": "", "ticketUrl": "", "state": "open | closed", "created": true, "continues": "", "reopened": false, "refused": "" }
```

`state` is the ticket's state in the ticket system after the call, not necessarily the state
requested. The last three fields report what else happened. A ticket Logic App may omit any that do
not apply, so callers treat a missing field as empty or false.

- `continues` is the number of a closed ticket that could not be reopened, when the response is a
  different ticket that continues the incident. This follows a reopen, or a note with
  `carryOnIfClosed`.
- `reopened` is true when a note with `carryOnIfClosed` found its ticket closed and reopened it.
- `refused` contains the ticket system's message when it would not close the ticket. That response
  is still a 200, with `state` set to `open`. A ticket system keeping a ticket open is a valid
  answer, not a fault, and the caller decides what happens next
  ([sync holds the close](#held-closes)).

A note without `carryOnIfClosed` is added to the ticket in its current state, open or closed. Any
other response is an error, `{ "error": { "code": "", "message": "" } }`:

| Status | Code | When |
| --- | --- | --- |
| 400 | `UnknownDestination` | The request specifies a destination that the deployment does not have. |
| 400 | `CorrelationIdRefused`, `TicketIdRefused` | `ticket-servicenow`: the id could change what a query returns or which record a URL points to. Nothing was sent to ServiceNow. |
| 400 | `InvalidRequest` | `ticket-jira`: the app rejects the request, and the message identifies the invalid part. |
| 404 | `TicketNotFound` | `ticket-jira`: Jira has no such issue, or the app is not allowed to see it. |
| 409 | `TicketMismatch` | The specified ticket does not have the request's correlation id, as far as the ticket identity can read. Nothing was changed. |
| 502 | `TicketFailed` | A call to the ticket system failed. The message starts with the call and the status it received. |

A 400, a 404 or a 409 is the same on every attempt, so no caller retries one immediately. When the
request itself is at fault (a 400, a 404 or `TicketMismatch`), the ticket Logic App's run ends as
Succeeded. So does a close or a reopen that the ticket system refused, which is answered as
described above and is not an error. A 502 ends the run as Failed.
[docs/servicenow.md](../../docs/servicenow.md#checks-before-a-ticket-is-updated) describes
what `ticket-servicenow` checks and why.

A responder sends the destination from its entry in `responders`, or none, and records it on the
ledger. `sync` sends the same destination for every later note, close and reopen, so a ticket is
always looked up where it was raised. [Intake](#intake) sends the destination its caller asks for.

`sync` is rendered with a case for every deployed ticket system, and the ledger records which system
each ticket is in. After `ticket_system` changes, a ticket is still updated through the system it
was raised in, so moving new tickets from one system to the other strands no existing ticket.

To add another ticket system, add one more Logic App that implements this contract. It needs a
template (`workflows/templates/ticket-<system>.json.tftpl`), its settings, an entry in
`workflows/main.tf`, and a stack (`stacks/soar-<name>`) that calls the module with them.

### Idempotency and retries

An open must be idempotent, because a run can fail after the ticket exists. Every ticket Logic App
therefore looks for a ticket with the correlation id before it creates one, and does not retry a
create itself.

Retries are decided in one place for each layer, so a single failure is not multiplied by every
layer it passes through:

- A ticket Logic App makes up to three attempts, ten seconds apart, at a call that is safe to
  repeat, and one attempt at a create. Azure waits up to 2 minutes for each attempt, so against a
  ticket system that has stopped responding, an open gives up after about 8 minutes at most.
- A responder and `sync` call their ticket Logic App once. A responder keeps its claim on the
  incident while it waits. `claim_stale_minutes` cannot be less than 10, so a claim always outlasts
  the open it covers and a second responder cannot start alongside the first. The failed run is
  recorded, and the incident is picked up again by the dispatcher once its claim is stale, or by the
  sweep.
- Intake calls once for a ticket request, because its caller is waiting and decides for itself
  whether to retry. Nothing re-runs an alert, so intake retries an alert's open itself when the call
  fails, twice more, ten minutes apart, with either ticket system.
  - The wait is what makes a second open safe. A ticket Logic App gives up on an open within about 8
    minutes, so the previous attempt has ended. Jira's search, which lags a new issue by a moment,
    has also caught up, so the lookup finds a ticket that the earlier attempt created.
  - A rejection (a 400 or a 409) is not retried.
  - After the third attempt the run fails, and the failed run is how people find out. An outage
    longer than about 20 minutes leaves the alert without a ticket, and the only signs are the
    alert's own email and "A ticket could not be raised".
  - The note that intake adds when an alert resolves is sent once, so it cannot be written twice.
    The open just before it has shown that the ticket system is responding, and the ticket Logic App
    makes three attempts at a note itself.

![Libre DevOps - Ticket Sign-in Diagram](../../docs/diagrams/export/soc-accelerator-Ticket-sign-in.svg)

### ServiceNow

`ticket-servicenow` calls the Table API with a token for its managed identity. ServiceNow verifies
the token and maps it to a user. [docs/servicenow.md](../../docs/servicenow.md) covers the setup,
and `scripts/servicenow_setup.py` configures the ServiceNow side.

### Jira

Jira Cloud cannot trust a managed identity directly, so `ticket-jira` calls a small Forge app that
can. The app in [apps/jira](../../apps/jira/README.md) validates the token that Microsoft Entra ID
issued to the Logic App's identity, then acts in Jira under its own identity. The project, the issue
type, the priorities and the statuses are Terraform values sent with each request.
[docs/jira.md](../../docs/jira.md) covers the setup.

## Intake

`intake` raises tickets that are not for a Microsoft Sentinel incident. The source is an Azure
Monitor alert, sent through an action group, or any other caller that needs a ticket. Intake calls
only the ticket Logic Apps. It has no identity and no role, does not read the ledger, and writes no
rows to `SocIncidents_CL`. `sync` and the sweep work from Sentinel's incidents and the ledger, so
they do not see intake's tickets.

Intake accepts two request formats and distinguishes them by `schemaId`, which only an alert has.

A ticket request uses the ticket Logic Apps' own contract, described above, with a `destination`
when the ticket belongs somewhere other than the default for new tickets. Intake forwards the
request unchanged and returns the ticket Logic App's own status and body. That is the ticket, a 400
for a request it could not accept, a 409 for a ticket that the caller may not change or that would
not close, or a 502 with the ticket system's message. Only a response of 500 or more fails intake's
run. A 400 or a 409 is for the caller to correct.

- The caller keeps its correlation id and the ticket id it receives, to note, close or reopen the
  ticket later.
- A correlation id is up to 100 characters, the length of ServiceNow's field. It starts with a
  letter or a digit and contains only letters, digits, full stops, underscores, colons and hyphens.
  Ids are case-insensitive, because ServiceNow's search does not distinguish capital letters from
  small ones.
- Intake rejects an id that has the format of a Microsoft Sentinel incident's id (a GUID), and an id
  that starts with `alert-`. Those tickets belong to `sync` and to intake's own alerts, so a caller
  that has intake's URL cannot open, note, close or reopen them. Azure does not accept patterns in a
  trigger's schema, so the run makes these checks and not the trigger. A rejected id gets a 400,
  `CorrelationIdRefused`, before anything is called. The run ends as Succeeded, so a mistaken
  request does not set off the failure alerts.
- The trigger validates the parts of a ticket: text for the title, severity, category, summary and
  link, a list of facts, and a list of sections whose lines are a list of text. Anything else is
  rejected before a run starts.
- The caller is waiting, so intake does not retry on its own. A caller that receives a 502 decides
  whether to retry, and with Jira it should not retry straight away (see
  [Idempotency and retries](#idempotency-and-retries)).

An Azure Monitor alert comes from an action group, which must send the common alert schema. Anything
else is rejected at the trigger before a run starts, and nothing reports the rejection. Intake
responds with a 202 immediately, then raises a ticket. The ticket is titled after the alert rule. It
has the alert's severity (Sev0 and Sev1 are High, Sev2 Medium, Sev3 Low, Sev4 Informational), its
description, a link to its results or to the alert, and the resources it fired on.

- An alert from a rule that splits its rows by a column has the value it applies to as a dimension,
  and the ticket's title and facts include it. For example, "A Logic App run failed" in
  `03-observability` is split by the Logic App's name, so its ticket reads
  `Azure Monitor alert: A Logic App run failed (Workflow: <the Logic App>)`. Intake reads the
  dimensions from where the common alert schema puts them for a log search alert
  (`data.alertContext.condition.allOf[0].dimensions`, a list of `name` and `value`), and from
  `data.alertContext.Dimensions` for the earlier kind of alert. An alert with no dimensions raises a
  ticket without them.
- The correlation id is `alert-` followed by the alert's own GUID, which is the last part of its
  alert id. Azure Monitor gives each alert, and each value of a split rule, its own id. Each
  therefore gets its own ticket, and the call sent when the alert resolves finds that ticket.
- When the alert resolves, intake adds one note to the ticket stating that Azure Monitor resolved it
  and when, then leaves the ticket open. An alert resolves when its condition stops, which does not
  mean its cause was dealt with, so a person closes the ticket. Intake does not close an alert's
  ticket.
  - If the payload has no resolved time, the note gives the time Azure Monitor called intake.
  - If an alert resolves before it has a ticket, intake opens one so that there is a record, and the
    note explains why the ticket is new.
  - A ticket that someone has already closed is left as it is, with no note.
  - A note that cannot be added fails the run, which "A ticket could not be raised" reports.
- An alert's destination comes from the custom property `destination`, set on the alert rule.
- An alert's id is validated like any other correlation id, because anyone who has intake's URL
  controls what it contains. An id that contains any other character, or is longer than 100
  characters, raises no ticket and fails the run.

With no destination, a ticket goes to the default for new tickets. A destination name that is not
configured is rejected before anything is called. A ticket request gets a 400, `UnknownDestination`,
and an alert's run fails.

An example ticket request, with a placeholder for every value:

```sh
curl -X POST '<intake trigger URL>' \
  -H 'Content-Type: application/json' \
  -d '{
    "operation": "open",
    "correlationId": "<an id of your own for this ticket>",
    "destination": "<a destination name, or leave this line out>",
    "ticket": {
      "title": "<title>",
      "severity": "High",
      "summary": "<what happened>",
      "facts": [ { "name": "<name>", "value": "<value>" } ]
    }
  }'
```

The trigger URL is signed, and anyone who has it can raise tickets, so treat it as a secret. To read
it, call `listCallbackUrl` on the trigger with the resource id and the trigger name from the
module's `intake` output:

```sh
az rest --method post --url '<intake resource id>/triggers/When_called/listCallbackUrl?api-version=2019-05-01' --query value -o tsv
```

Like the dispatcher's trigger, intake's trigger accepts calls from any address by default, and its
signed URL is the access control. `intake_allowed_caller_ips` restricts the callers (for action
groups, to the ranges of the `ActionGroup` service tag). An action group can also sign its calls
with a managed identity, which would let intake accept a Microsoft Entra ID token instead. That
feature is in preview and is not used here.
[docs/intake-secure-webhook.md](../../docs/intake-secure-webhook.md) shows how to do the same now
with a secure webhook, and switch the signed URL off.

`03-observability` reports a failed intake run as "A ticket could not be raised"
([Failure handling](#failure-handling)).

### Destinations

A destination is a named alternative location for tickets: another ServiceNow table, or another Jira
project. `ticket_destinations` defines them. Each entry specifies its ticket system, its location,
and any setting that differs there. Everything else comes from that system's own settings.

```hcl
ticket_destinations = {
  platform-outages = {
    system         = "servicenow"
    table          = "incident"
    field_defaults = { contact_type = "monitoring" }
    severity_field = "impact"
    close_fields   = { state = "6", close_code = "Solution provided" }
    reopen_fields  = { state = "2" }
  }
  service-desk = {
    system  = "jira"
    project = "OPS"
  }
}
```

- A name is lower-case words joined by hyphens, such as `platform-outages`. A destination's system
  must be one that is configured. A ServiceNow destination sets its `table` and a Jira destination
  its `project`, and each accepts only its own system's settings. The plan fails on anything else.
- Intake is given only each destination's name and system. The location and its settings go to that
  system's ticket Logic App, which accepts a `destination` from any caller.
- A responder with a `destination` calls the ticket Logic App for that destination's system, which
  can differ from `ticket_system`. The plan fails if the name is not in `ticket_destinations`.
- State values are specific to each ServiceNow table. In `incident`, 3 is On Hold and not Closed, so
  a destination in that table sets its own `close_fields` and `reopen_fields`, as in the example
  above, and the plan fails on a destination that would close with 3. A stock `incident` table also
  rejects a move to Resolved without a resolution code, so `close_fields` includes a `close_code`
  that the instance has. `just servicenow-choices <table>` lists a table's states, severities and
  close codes.
- The ServiceNow user that the ticket identity signs in as needs a role that can write to the table.
  For `incident` that role is `itil`. `just servicenow-setup --role sn_si.basic --role itil` grants
  it alongside the role the security incident table needs. See
  [docs/servicenow.md](../../docs/servicenow.md) for more.
- When the Jira app's `JIRA_ALLOWED_PROJECTS` is set, a Jira destination's project must be in it.
  See [docs/jira.md](../../docs/jira.md) for more.

#### Destination for confidential tickets

`purview`'s tickets identify a person, so they should go where only staff authorised to see such
cases can read them. In ServiceNow, that means a table and an assignment group that the instance's
access rules restrict to that group. The destination sets the group on every ticket:

```hcl
ticket_destinations = {
  confidential = {
    system         = "servicenow"
    table          = "sn_si_incident"
    field_defaults = { contact_type = "integration", assignment_group = "<sys_id of the restricted group>" }
  }
}
```

In Jira, it means a project whose permission scheme allows only that group to browse it, or an issue
security scheme whose default level does the same:

```hcl
ticket_destinations = {
  confidential = {
    system  = "jira"
    project = "CONF"
  }
}
```

Then set the destination on `purview`, in the complete `responders` map:

```hcl
responders = {
  # ...the other responders, as in variables.tf...
  purview = {
    priority     = 5
    title_prefix = "Confidential: "
    destination  = "confidential"
    products     = ["Microsoft Data Loss Prevention", "Microsoft Purview Data Loss Prevention", "Microsoft Insider Risk Management", "Microsoft 365 Insider Risk Management", "Microsoft Purview Insider Risk Management", "Insider Risk Management"]
  }
}
```

The assignment group, the project and their access rules are managed in the ticket system. The
module only sends the tickets there. The identity the ticket Logic App acts as still has to read and
write the tickets it raises. In ServiceNow it therefore needs the table's role rather than
membership of the group (see [docs/servicenow.md](../../docs/servicenow.md)). In Jira the project's
permission scheme, and any issue security level, must allow the app. If `JIRA_ALLOWED_PROJECTS` is
set, add the project to it.

## Defender portal and cases

Microsoft Sentinel is moving into the Microsoft Defender portal, where an incident is managed as a
case. The module needs no changes for that:

- The dispatcher uses the Microsoft Sentinel incident trigger, which the Defender portal calls the
  case trigger. The rules that run it are standard automation rules, which run in both portals.
- A ticket's title includes the number analysts see: the Defender incident number when the incident
  has one, and the Microsoft Sentinel number otherwise. The ticket's link opens the Defender portal
  when Microsoft Defender XDR provides the incident, and the Azure portal otherwise.
- `ProviderIncidentId` is on every `SocIncidents_CL` row and on the ledger, so an incident can be
  looked up by either number.
- The messages written to tickets refer to the incident, not to a portal.

What to expect once a workspace is onboarded to the Defender portal:

- Automation rules can run several minutes after an incident is created, and changes made close
  together can arrive as one. `sync` compares the incident with what was last synced to the ticket,
  so a merged or late update loses nothing.
- An incident's title can change as Defender correlates alerts into it. The ticket keeps the title
  it was opened with. The correlation id links the two.
- A comment edited through the API is not updated in the Defender portal. A run that fails twice for
  one incident rewrites its single failure comment, so the Defender portal may show the first
  version.
- An incident created manually or through the API in the Azure portal does not appear in the
  Defender portal.
- Microsoft says incidents reach ticketing integrations without their description. An incident
  raised by a scheduled rule did arrive with its alert's description. When an incident has no
  description, the ticket's summary lists the incident's first five alerts instead.
- When Defender merges an incident into another, it closes the merged incident and tags it
  Redirected. `sync` closes that incident's ticket as merged, not as resolved, because the work
  continues under the other incident and its ticket.
- Onboarding changes incident ids, alert ids and links. An incident from before onboarding no longer
  matches its ledger row, so its next change can raise a second ticket. Onboard the workspace before
  the SOAR goes live, or close the earlier tickets manually.
- The case features that are new in the Defender portal (custom fields, case tasks, cases opened
  manually) are available through a Microsoft Graph API that is still in beta, or a connector that
  is in preview. They are not used here. Incident tasks are not among them. Automation rules can add
  them, and `SecurityIncident` contains them.

Two kinds of case do not become tickets: a case opened manually in the Defender portal, and any case
in a tenant that uses the Defender portal with no Microsoft Sentinel workspace. Neither has a
Microsoft Sentinel incident, so no automation rule runs the dispatcher for it.

The Defender portal has a newer permission model for playbooks, which works through a Microsoft
service principal called UnifiedActions. The module grants it Logic App Contributor on this stack's
resource group. The service principal must exist in the tenant first. Some tenants already have it,
and where it is missing the plan fails and says so. [docs/defender.md](../../docs/defender.md)
describes the single step an admin runs, once per tenant.

Microsoft's documentation:
[cases in the Defender portal](https://learn.microsoft.com/defender-xdr/siem-defender-case-management),
[moving Microsoft Sentinel to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender),
[playbooks](https://learn.microsoft.com/en-us/azure/sentinel/automation/create-playbooks) and
[automation rules](https://learn.microsoft.com/en-us/azure/sentinel/create-manage-use-automation-rules).

## Permissions

| Identity | Role | Scope | Why |
| --- | --- | --- | --- |
| dispatcher, responders, skipped, sync | Storage Table Data Contributor | the ledger table | Claim, read and update rows. |
| dispatcher, responders, skipped, sync, sweep | Monitoring Metrics Publisher | the data collection rule | Write rows to `SocIncidents_CL`. |
| dispatcher, responders, skipped, sync, sweep | Microsoft Sentinel Responder | the Sentinel workspace | Read incidents and comment on them. For the sweep, query the workspace and ask Sentinel to run the dispatcher. |
| sweep | Microsoft Sentinel Playbook Operator | dispatcher | Specify the dispatcher as the playbook to run. |
| watch | Microsoft Sentinel Responder | the Sentinel workspace | Query the workspace and ask Sentinel to run the dispatcher on an incident. Watch writes no rows and does not use the ledger, so it needs no role for either. |
| watch | Microsoft Sentinel Playbook Operator | dispatcher | Specify the dispatcher as the playbook to run. |
| Microsoft Sentinel's own service principal | Microsoft Sentinel Automation Contributor | this stack's resource group | Run the dispatcher when an automation rule fires. |
| Microsoft's UnifiedActions service principal | Logic App Contributor | this stack's resource group | For the Defender portal's newer permission model for playbooks. This is the role for Consumption Logic Apps. Logic App Standard would need Website Contributor too. `defender_unified_actions = false` omits it. |
| the ticket identities | none | | Each signs in to its own ticket system only, and to nothing in Azure. |
| intake | none | | It calls the ticket Logic Apps, which needs no role, so it has no identity. |

Each role assignment has its own entry, keyed by the Logic App and the role's purpose, such as
`sweep_sentinel` or `responder_purview_ledger`. Adding or removing a responder therefore does not
move another Logic App's role assignments. For a SOAR applied before the assignments were keyed this
way, with the seven responders the module ships with, `moved.tf` moves the assignments to their new
keys.

A ticket system trusts anything that has its ticket identity, so the identity is restricted in two
ways. Its isolation scope is `Regional`, so it can be assigned only to resources in its own region
(and global ones). An assignment restriction also limits it to resources of type
`Microsoft.Logic/workflows`. Someone who can assign identities in the subscription therefore cannot
attach it to, for example, a virtual machine to borrow its access to the ticket system. The
restriction is by resource type, not by resource, so it does not distinguish one Logic App from
another. Assignment restrictions are an Azure preview feature. They are set with API version
`2025-05-31-preview` through `libre-devops/user-assigned-managed-identity/azapi`, because the
azurerm provider has no such property. `ticket_identity_isolation_scope`,
`ticket_identity_assignment_restrictions` and `ticket_identity_api_version` change or remove either
restriction.

Responders, `skipped`, `sync` and the ticket Logic Apps accept calls only from other Logic Apps. The
sweep's hand-off of a deleted incident to `sync` is one of those calls and needs no role. The
dispatcher's trigger accepts calls from any address by default, and the signed URL that Sentinel has
is the access control, because Sentinel calls from a long list of addresses that changes.
`dispatcher_allowed_caller_ips` restricts the callers. Intake's trigger is open in the same way, and
`intake_allowed_caller_ips` restricts it.

The ledger's storage account has shared key access disabled, and its firewall denies every network.
Each Logic App that reads or writes the ledger (the dispatcher, `skipped`, `sync` and every
responder) is allowed through a resource instance rule for that Logic App, and authenticates with
its own managed identity. `01-platform` creates those rules from its `ledger_logic_apps`. No address
needs to be allowed for these Logic Apps, and no other Logic App gets through. A caller still needs
a data role on the table. When the module is given the firewall's rules in
`platform.ledger_firewall_resource_ids`, as both SOAR stacks do, it fails the plan if one of those
Logic Apps is not listed and reports what to add. When you add a responder here, add it to
`ledger_logic_apps` and apply `01-platform` first.

Those rules apply to the account's public endpoint. When the module is given the account's
`publicNetworkAccess` in `platform.ledger_public_network_access`, as both Consumption stacks give
it, and the value is `Disabled`, it fails the plan on Consumption: no Logic App there could reach
the ledger. On Standard the apps use a private endpoint, and nothing is checked.

## Variables

Required inputs:

| Variable | What it is |
| --- | --- |
| `resource_group_name`, `location` | The resource group the module creates, and the region for everything in it. |
| `name_prefix` | The prefix of every Logic App name, such as `logic-ldo-uks-dev`. |
| `platform` | What the SOAR uses from `01-platform`: the workspace's resource id and its workspace id, the data collection rule, the ledger table's resource id and URL, and the Logs Ingestion URL. |
| `servicenow`, `jira`, or both | A ticket system's settings: its URL, the audience its identity requests a token for, the identity's name, and the rest, each with a default. |

The variables changed most often:

| Variable | Default | What it is |
| --- | --- | --- |
| `responders` | default, purview, identity, endpoint, email, cloud, xdr | The product responders, the alert products each one handles and its priority among the routes. Also a responder's optional `title_prefix` and `destination`, and whether it is `confidential`. See [Routes and responders](#routes-and-responders). |
| `default_responder` | `default` | The responder an incident goes to when no route matches one of its products. |
| `skipped` | no products | The alert products that no ticket is raised for. An incident is skipped only when every one of its products is listed. See [Skipped incidents](#skipped-incidents). |
| `claim_stale_minutes` | `15` | How long a claim can exist with no ticket before another run takes it over. The minimum is 10, so that a claim outlasts the longest open ([Idempotency and retries](#idempotency-and-retries)). |
| `sweep` | every 15 minutes, 7 days back, 20 minutes' grace, 20 incidents a run, waits of up to 4 hours | The sweep's timer and limits. `grace_minutes` must be longer than `claim_stale_minutes`, and `retry_cap_minutes` at least `grace_minutes`. |
| `watch` | every 5 minutes; 5, 15, 35 and 75 minutes after a ticket opens | Watch's timer, and when it re-runs a new ticket's incident through the dispatcher. A shorter interval tracks the offsets more closely and costs more runs. |
| `servicenow.table` | `sn_si_incident` | The table tickets are raised in. |
| `servicenow.field_defaults` | `{}` | Fields set on every new ticket, such as the assignment group. |
| `servicenow.severity_map`, `.close_fields`, `.reopen_fields` | stock values | The instance's own values for severity and state. |
| `jira.issue_type` | `Task` | The type of issue raised. |
| `jira.priority_map` | High, Medium, Low, Lowest | The priority an issue gets for each severity. |
| `jira.labels` | `["sentinel-incident"]` | Labels added to every issue. |
| `jira.close_status`, `.reopen_status`, `.close_resolution` | empty | A status to close or reopen into, and a resolution to close with, to use instead of the workflow's own. |
| `ticket_system` | the configured system | Where new tickets are raised when both systems are configured. |
| `ticket_identity_isolation_scope` | `Regional` | Where a ticket identity can be assigned. |
| `ticket_identity_assignment_restrictions` | `["Microsoft.Logic/workflows"]` | The resource types a ticket identity can be assigned to. An empty list removes the restriction. |
| `dispatcher_allowed_caller_ips` | `[]` | Address ranges allowed to call the dispatcher. |
| `intake_allowed_caller_ips` | `[]` | Address ranges allowed to call intake. |
| `ticket_destinations` | `{}` | Named alternative locations where intake's callers and responders can raise a ticket. See [Destinations](#destinations). |
| `sentinel_automation_principal_object_id` | looked up | Object id of Microsoft Sentinel's service principal, for a deploying identity that cannot read Microsoft Entra ID. |
| `defender_unified_actions` | `true` | Grants Microsoft's UnifiedActions service principal Logic App Contributor on this stack's resource group, for the Defender portal. |
| `defender_unified_actions_object_id` | looked up | Object id of the UnifiedActions service principal, for a deploying identity that cannot read Microsoft Entra ID. |
| `automation_rule_order` | `100` | The order of the two rules among the workspace's automation rules. The rule for a new incident uses this number, and the rule for a changed incident uses the next. |
| `hosting` | `consumption` | Where the Logic Apps run. `standard` is the enterprise tier: one Logic App Standard app for each workflow, built by `modules/soar-standard-hosting`. |
| `standard` | none | Required with `hosting = "standard"`: each app's resource id, its identity's object id and its workflow deployment's id, keyed by the app's name. They are outputs of `modules/soar-standard-hosting`. |
| `app_calls` | `{}` | Only with `hosting = "standard"`: how one app calls another. `authentication` is `signed_url` (the default: the caller asks Azure Resource Manager for the callee's signed callback URL) or `entra_id` (the caller sends a Microsoft Entra ID token for its own identity, which needs `audience`, `api://<application id>`, and `host_suffix`, the apps' domain). `modules/soar-standard-hosting` must be given the same choice. See [Calls between apps](../../docs/enterprise-tier.md#calls-between-apps). |

`variables.tf` describes every variable. The SOAR stacks expose the same settings as flat variables
(`servicenow_table`, `jira_labels`, and so on) and pass on only the ones that are set, so each
default is defined in one place, in this module.

The Logic Apps are deployed through `terraform-azapi-logic-app-workflow`, sourced from its
repository at a released tag (4.6.0) until it is published on the Terraform Registry. On Standard
the automation rules come from `terraform-azapi-sentinel-automation-rules`, sourced the same way
(5.0.0), because the azurerm provider rejects a Standard workflow's id in a rule. The other modules
come from the Registry.

## Offline tests

The definitions are rendered by `./workflows`, a module that creates no resources, so what is
checked is what is deployed.

```sh
just gate        # render every definition, check each one, then run the scenarios
just test        # plan every stack and module with every provider mocked
just test-app    # compile the Jira app and run its tests
```

- `scripts/render_definitions.py` renders each definition with placeholder values and passes it to
  `ldo-go logicapp check`, along with the parameters and connections the stack supplies. It renders
  the same workflows for Logic App Standard as well, once for each way one app calls another
  (`build/standard` and `build/standard-entra`), and holds those to the rules in the
  [enterprise tier design](../../docs/enterprise-tier.md#calls-between-apps). `just gate` runs the
  scenarios against all three.
- `tests/definitions/scenarios.py` runs each rendered definition against a synthetic incident with
  every call mocked, and asserts the path taken and what was sent. The cases include a claim that is
  rejected, a responder that is overtaken, a ticket system that refuses, a ledger that cannot be
  read, an alert that resolves, and a destination that is not configured.
  - The scenarios named "as sent" replay what a deployment's Logic Apps were actually called with,
    stored in `tests/definitions/payloads`. These are what Microsoft Sentinel sent for an incident
    raised by a scheduled rule, what the dispatcher passed to a responder and to sync, and what an
    action group sent for an alert. Every id, name and address of that deployment is replaced, and
    the structure is unchanged.
  - A synthetic incident only tests what its author expected to be sent, and real payloads have
    differed from that. Run the "as sent" scenarios before changing how a payload is read, and add a
    payload when a deployment sends something new.
  - `just payload-save <incident number>` saves a test incident's payloads from run history with the
    replacements made, and prints what remains in them to review before a commit.
- `tests/plan.tftest.hcl` plans the module from scratch and checks what it would create with
  ServiceNow, with Jira and with both. It also checks that settings that cannot work are rejected
  before anything is created. Each SOAR stack has its own tests, which check that it looks up the
  platform by name and passes its inputs on to the module.
- `apps/jira/test` runs the Forge app against mocks of Microsoft Entra ID's signing keys and of
  Jira. It covers the tokens that must be rejected, and each operation.

## Not yet tested in Azure

`just suite` and the rehearsals have run against two deployments, one with ServiceNow and one with
Jira. Both had Consumption Logic Apps and a workspace in the Microsoft Defender portal. The
[root README](../../README.md#testing-a-deployment) lists what each scenario tests. `hosting = "standard"`
has run in one more deployment, on an App Service Environment with ServiceNow:
[the enterprise tier](../../docs/enterprise-tier.md#live-test-results) lists what passed and the
limits found.

The Jira test project's own workflow accepts every close, reopen and priority. Four cases were
therefore produced on the Jira deployment by applying the stack with a setting that Jira rejects:

| Case | Setting | Result |
| --- | --- | --- |
| Jira rejects the priority | `jira_priority_map` named a priority the site does not have | Jira answered 400. The issue was raised without a priority and the app logged a warning |
| Jira rejects the close | `jira_close_resolution` set, for a Jira workflow whose close transition has no resolution field | Jira answered 400. `sync` wrote a `held` row and one comment on the issue, and the issue stayed open. After the setting was removed, the sweep's next scheduled run retried the close and the issue closed |
| A closed issue cannot be moved back | `jira_reopen_status` named a status the Jira workflow does not have | The incident was continued in a new issue, for a reopened incident and for an issue closed in Jira while its incident was open. The closed issue got a comment naming the new one |
| Named statuses | `jira_close_status` set to `Done` and `jira_reopen_status` to `To Do` | The reopen moved the issue to To Do. With the setting empty it moved to In Progress |

The points below are still checked offline only, each because it needs something those deployments
did not have: [Testing with real Microsoft Defender alerts](../../docs/defender-testing.md) lists how to
raise an alert in each product, and what to check.

- Two parts of the Jira path: `jira_close_resolution` on a Jira workflow whose close transition
  requires a resolution, and `JIRA_ALLOWED_PROJECTS` rejecting a request for another project.
- Microsoft's own products, which the rehearsal rules substitute for with alerts that Sentinel
  reports as its own:
  - the product names on real incidents, and therefore whether each route matches its product.
    Microsoft Defender for Endpoint's has been seen, and its route matched
    ([results](../../docs/defender-testing.md#results));
  - a data loss prevention or insider risk alert joining an incident that has an ordinary ticket,
    the product name it has then, and its detail being kept off that ticket;
  - a data loss prevention alert being named after the policy and rule that matched, and an insider
    risk alert's description containing its indicators;
  - a Microsoft Purview alert's time, link and description arriving with it.
- An insider risk incident shared by Defender XDR arriving with no alerts, as Microsoft says it
  does, and so going to the default responder and not to `purview`.
- Two cases of `skipped`, which need alerts from two different products: an incident with alerts
  from a skipped product and from another, and a skipped incident that gains an alert from a
  ticketed product. The other cases have run. On both deployments, an incident was skipped by its
  `route:skipped` label and got its ticket once the label was removed. On the Jira deployment,
  another was skipped because its only alerts came from a listed product, matched
  case-insensitively, and stayed skipped when a second alert from that product joined it. A
  `route:` label for a responder took precedence over the product list, and the alert for
  incidents with no ticket ignored the skipped incident.
- An entity that arrives on its own being listed on the ticket by a run that watch started. Watch
  starting its runs, and `sync` listing an alert that arrived late, have been verified against the
  deployment.
- The Defender portal accepting Logic App Contributor on its own for UnifiedActions on Consumption
  Logic Apps, and where its calls to a playbook come from.
- A lease that `sync` left on a ledger row when its run failed being taken over once it expires.
- A failed `sync` run releasing its lease, and keeping it when a ticket Logic App did not answer.
  Both are covered by the offline scenarios only. What the platform returns in a ticket Logic App's
  place has not been observed in a deployment.
- The failure comment being replaced, not repeated, when a run fails twice.
- An existing table and data collection rule accepting the `Confidential` column in place.
- The trigger's payload containing every alert of an incident that has a very large number of them.
- A ticket raised in a destination, with the destination written to the ledger and read back by
  `sync`, and an alert selecting a destination through its rule's `destination` custom property.
- Two values of a rule split by a column firing at the same time, each with its own alert id. One
  value firing and resolving has been verified against the deployment. "A Logic App run failed"
  reached intake with the Logic App's name in `data.alertContext.condition.allOf[0].dimensions` and
  its own alert id, and its ticket includes the Logic App's name. An hour later, after three
  evaluations found nothing, the same alert id came back resolved, with the time, and was noted on
  that ticket.
- Azure rejecting the ticket identity on a resource type other than a Logic App.
- A restricted assignment group or Jira project keeping `purview`'s tickets from everyone else. That
  is a test of the ticket system's access rules, not of the module.

## Cost

Consumption Logic Apps are billed for each action that runs, so the cost scales with the number of
incidents. With no incidents, the only runs are the sweep (a few actions every fifteen minutes) and
watch. Intake runs only when it is called. The run logs are billed as data in the Sentinel
workspace. The identity, the connection, the role assignments and the automation rules are free.

Watch runs whether or not anything happens. The costs below are at list prices, in US dollars as
Microsoft publishes them and before any free allowance. Each built-in action or trigger that runs
costs US$0.000025. A standard connector action or trigger, such as the dispatcher's Microsoft
Sentinel trigger, costs US$0.000125. Check the price for your region and currency.

| What runs | Billed executions | US$ |
| --- | --- | --- |
| One watch run that finds nothing | 9: its timer's trigger and 8 actions | 0.000225 |
| A month of those, every 5 minutes (the default) | 8,760 runs (12 an hour for 730 hours), 78,840 executions | about 1.97 |
| A month of those, every 15 minutes | 2,920 runs, 26,280 executions | about 0.66 |
| One incident re-run through the dispatcher once | 68 built-in (1 in watch, 18 in the dispatcher, 49 in `sync` with its trigger) and 1 standard connector | about 0.0018 |
| One incident at the four default offsets | 272 built-in and 4 standard connector | about 0.007, a little more when a note is sent |

Every run's log is billed as well, as `AzureDiagnostics` data in the workspace. A watch run that
finds nothing writes about 20 events, which is some 175,000 a month at the default interval. At a
kilobyte or two each, that is a few hundred megabytes, which can cost about as much again as the
runs, depending on the workspace's pricing. `ingestion-by-table.kql` in `03-observability` shows the
actual figure. A longer `watch.interval_minutes` reduces both.
