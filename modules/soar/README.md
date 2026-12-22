# modules/soar

The automation that turns a Microsoft Sentinel incident into a ticket and keeps the two in step,
and raises tickets for Azure Monitor alerts and other callers too, through [intake](#intake). It is
a handful of small Logic Apps, each with one job and, where it needs one, its own managed identity,
and it stores no secret.

A SOAR stack calls it once: [soar-servicenow-oidc](../../stacks/soar-servicenow-oidc/README.md) and
[soar-jira](../../stacks/soar-jira/README.md). The stack finds what `01-platform` made (the Sentinel
workspace, the data collection rule and the ledger table) and hands it over as `platform`, with the
names and the settings of its ticket system. The module puts everything it creates in a resource
group of its own.

## What it deploys

| Resource | Name | What it is for |
| --- | --- | --- |
| Resource group | `resource_group_name`; the stacks name it `rg-<short>-<loc>-<env>-002` | Holds everything below. Microsoft Sentinel and the Defender portal are given their roles over playbooks here and nowhere else. |
| Logic App | `logic-<short>-<loc>-<env>-dispatcher` | The one way in. Sentinel runs it for every incident it creates or changes. |
| Logic Apps | `logic-<short>-<loc>-<env>-responder-<key>` | One for each product. Builds the ticket for an incident that product raised. |
| Logic App | `logic-<short>-<loc>-<env>-skipped` | The responder that raises no ticket. Records that an incident is left without one by design, and says so on the incident. See [No ticket, by design](#no-ticket-by-design). |
| Logic Apps | `logic-<short>-<loc>-<env>-ticket-<system>` | One for each ticket system given settings: `ticket-servicenow`, `ticket-jira`. The only ones that know a ticket system. |
| Logic App | `logic-<short>-<loc>-<env>-sync` | Tells the ticket what changed on the incident, and closes or reopens it. |
| Logic App | `logic-<short>-<loc>-<env>-sweep` | A timer. Finds incidents whose ticket is missing or out of step and sends them through the dispatcher again, and hands an incident someone deleted to `sync`. |
| Logic App | `logic-<short>-<loc>-<env>-watch` | A timer. Sends a new ticket's incident through the dispatcher again a few times in its first hour or so, so the ticket is told of the alerts and entities Microsoft Sentinel adds after it opens. See [Alerts and entities that arrive later](#alerts-and-entities-that-arrive-later). |
| Logic App | `logic-<short>-<loc>-<env>-intake` | The way in for tickets that are not for an incident: Azure Monitor alerts, through an action group, and requests from any other caller. It calls the ticket Logic Apps and nothing else. |
| Managed identities | the `identity_name` in each ticket system's settings; the stacks name it `id-<short>-<loc>-<env>-001` | One for each ticket system given settings: what its ticket Logic App signs in to the ticket system as. It holds no Azure role, and can be assigned only in its own region and only to a Logic App. |
| API connection | `azuresentinel` | The dispatcher's trigger. It signs in with the dispatcher's own identity. |
| Automation rules | two | Run the dispatcher when an incident is created, and when its status, its severity or its owner changes or an alert is added to it. |
| Role assignments | | Each Logic App's own identity is given what that Logic App does, at the narrowest scope that holds it. |

All are Consumption Logic Apps, billed for each action that runs. While no incident arrives only
the sweep's and watch's timers run: see [Cost](#cost).

## How an incident becomes a ticket

1. Sentinel creates an incident and an automation rule runs `dispatcher`.
2. `dispatcher` reads the incident's row in the ledger, an Azure Storage table with one row for each
   incident, and decides what the incident needs:

   | Decision | When | What happens |
   | --- | --- | --- |
   | `open` | The ledger has no row, and the incident is not closed. | The dispatcher claims the incident and calls the product's responder, or `skipped` when no ticket is raised for it. |
   | `resume` | A claim was made, no ticket followed, and the claim is older than `claim_stale_minutes`. Or the incident was left without a ticket by design, and now needs one. | The dispatcher takes the claim over and calls the responder. |
   | `defer` | A claim was made and is still fresh. | Nothing. Another run is raising the ticket. |
   | `sync` | The incident has a ticket. | The dispatcher calls `sync`. |
   | `skip` | The incident was closed before a ticket was raised, or it and its ticket are both closed, or it was left without a ticket by design and is still to be. | Nothing is called. The row says which. |

3. The responder takes the claim, builds the ticket in a form no ticket system owns, and calls the
   ticket Logic App, naming its destination when it has one. It comments on the incident with the
   ticket's number and a link, writes the `opened` row, and last of all writes the ticket's number
   and destination to the ledger. The ledger comes last because every later run reads it first: a
   run that fails part way leaves it saying no ticket is open yet, so the run that takes the claim
   over finds the ticket by its correlation id and records all three again. The comment takes its
   id from the incident's, so it is rewritten, not repeated.
4. The ticket Logic App looks for a ticket that already carries the incident's correlation id, and
   creates one only when there is none.

Later changes take the same way in. A second automation rule runs `dispatcher` again when the
incident's status, severity or owner changes, or an alert is added to it: any of the four, in one
rule, so a change that is two of them at once starts one run. The dispatcher finds the ticket in
the ledger and calls `sync`; `sync` compares the incident with what the ticket was last told and
sends a note, a close or a reopen. A note says what changed and names each alert and entity the
ticket has not been told of. Nothing to tell is a result too, and is recorded.
[What sync does with a change](#what-sync-does-with-a-change) has the rest.

![Libre DevOps - Incident to Ticket Diagram](../../docs/diagrams/export/soc-accelerator-Incident-to-ticket.svg)

### The claim

Sentinel can run a playbook twice for one incident, and two runs must never raise two tickets. The
claim is what prevents it, and it rests on two things Azure Table storage guarantees: an insert of
a row that exists is refused, and an update that names a version of the row is refused when the row
has changed since.

- To open, the dispatcher inserts the row. One run's insert succeeds and every other is refused.
- To resume, the dispatcher updates the stale row, naming the version it read.
- Either way it reads the row back and trusts only that: the run holds the incident when the row
  names this run. A row that names another run means the incident is theirs. Anything else is a
  failure, never a guess.
- The responder takes the claim the same way, with the version the dispatcher confirmed, before it calls the
  ticket system. A responder that was overtaken raises nothing.

The row's partition key is the workspace's id and its row key is the correlation id. It moves
through `claimed`, `opening`, `open` and `closed`, or from `claimed` to `skipped` for an incident
no ticket is raised for, and holds the ticket's system, id, number and
address, the destination it was raised in (`TicketDestination`, empty for where new tickets go),
the responder that raised it, and what the ticket was last told (status, severity, owner, number of
alerts, the alerts and entities it has been told of, and how recently the incident it was told of
had changed). `sync` keeps three more things on it: its lease, a close the ticket system is
holding, and that the ticket was told its incident was deleted
([What sync does with a change](#what-sync-does-with-a-change)).

### One correlation id

The correlation id is the incident's resource name in Microsoft Sentinel, a GUID that never changes.
It is:

- on the ticket, which is how a ticket is found again: the `correlation_id` field in ServiceNow,
  the `socIncident` issue property in Jira;
- the ledger's row key;
- `CorrelationId` on every row in `SocIncidents_CL`;
- the client tracking id of every Logic App run, so the run logs can be searched by it.

Given one id, `03-observability` shows everything that happened to an incident, in order.

### Alerts and entities that arrive later

Microsoft Sentinel goes on adding alerts and entities to an incident after it raises it, often
after the ticket is open; entities in particular arrive late. Two things carry them to the ticket:

- The automation rule for a changed incident runs the dispatcher when an alert is added to it. An
  alert added changes neither the status, the severity nor the owner, so it has a condition of its
  own in that rule. One write that meets two of the rule's conditions, a new severity and a new
  owner say, runs it once, and the payload names both in `incidentUpdates.updatedFields`. Two
  writes run it twice, even half a second apart: each run carries its own change, and the ticket
  is given a note for each, in order.
- `watch`, a timer, runs the incident of each new ticket through the dispatcher again 5, 15, 35 and
  75 minutes after the ticket opened (`watch.offsets_minutes`), because an entity that arrives on
  its own starts no automation rule. It asks Sentinel to run the dispatcher on the incident, as the
  sweep does, and the run carries the incident as it stands then. It finds the tickets from their
  `opened` rows in `SocIncidents_CL`, timed by when each row reached the workspace rather than when
  it was written, so a row that is slow to arrive moves the runs later and is not missed. It leaves
  out an incident whose latest row says it is closed, and one Sentinel says was deleted. Each run
  reads one window of time for each offset, as long as the timer's interval; the windows of one run
  follow on from the last run's, so a ticket is sent through once for each offset (two offsets
  closer together than the interval can fall in one run, which sends it through once for both).
  The windows are set half an interval back from each run, so that a run starting a little early
  or late reads the same ones: a look comes between half an interval and an interval and a half
  after its offset, which with the defaults puts the first between 7.5 and 12.5 minutes after the
  ticket opened.
  Watch writes no row, never touches the ledger and decides nothing: the dispatcher and `sync` runs
  it starts record what they did.

The ledger row keeps a key for each alert and each entity the ticket has been told of
(`SyncedAlertIds` and `SyncedEntityKeys`, each a JSON list of at most 200 keys). The responder
records the ones in the payload it raised the ticket from, in the same write that records the
ticket. When `sync` tells the ticket anything, it names each alert (its name, product and severity)
and each entity (one line, made safe to read as the ticket's sections are) that is not among them,
at most 30 lines and then how many more, and adds their keys once the ticket system has accepted
the note. An alert's key is its own id. An entity's is its kind and what identifies it (an
account's sign-in name, a device's full name, an address, a URL, a file's folder and name, a hash),
lower-cased, so an entity sent again in another order or other capitals is not named twice. A note
that would say nothing is not sent.

- A ledger row written before the ledger kept these lists has neither. `sync` records what the
  incident holds then and names none of it, so an older ticket is not filled with what it already
  shows; the next alert or entity to arrive is the first one named.
- A close names nothing new, since a ticket is closed with its resolution alone. The lists stay as
  they were, and what arrived is named the next time the ticket is told anything, a reopen
  included.
- While an incident holds more alerts, or more entities, than the ledger keeps (200), none of that
  kind is named: one left off a full list could not be told from a new one, and would be named at
  every sync. The note's Alerts line still counts the alerts.
- If the ledger write after a note is lost, the next note names the same alerts and entities again.
  A note told twice is better than one never told.

### What sync does with a change

**One run at a time for an incident.** Two runs for one incident often start within a second of
each other: the automation rule, the sweep and watch can all send the same incident. So before
`sync` compares anything it takes the incident's ledger row for itself, with a lease: the run's
name and a time ten minutes ahead, written against the version of the row it read, so only one of
two runs can write it. A run that finds the row held waits ten seconds and looks again, for a
little longer than a lease lasts, and then compares the incident with what the other run left, so
one change is not told twice. Every way through ends with one write that records what the ticket
was told and gives the lease back. A run that fails keeps its lease until it runs out, so the next
run for that incident can wait up to ten minutes.

**An older picture of the incident tells nothing.** Runs can finish out of order. The ledger keeps
when the incident the ticket was last told of had last changed (`SyncedModified`), and a run that
carries an older incident than that writes a `skipped` row and tells the ticket nothing. Compared
with a newer record it would undo it: reopen the ticket of an incident closed a moment later, say.

**A change is recorded only once it landed.** `sync` records a close or a reopen only when the
answer's `state` says it happened: closed for a close, open for a reopen. A ticket system can take
a request and keep the ticket as it was, and a close recorded that never happened would leave the
ticket open for good, because the ledger would say there was nothing left to close. An answer in
the wrong state, with no reason given for it, leaves the ledger as it was and fails the run with a
`failed` row saying what the ticket answered, and the sweep asks again later.

**Severity is set once.** A ticket's severity field is set when the ticket is raised and is not
written again, so nothing the ticket system or the people working the ticket have made of it since
is overwritten. A change of severity on the incident reaches the ticket as a line in a note
("Severity: High to Low"), and the field is left as it is.

**A close the ticket system refuses is held, not failed.** ServiceNow keeps a security incident
open while it has open response tasks, and a Jira workflow may offer no way to a closed status from
where the issue stands. The ticket Logic App answers such a close with the ticket still open and
the reason, in `refused`. `sync` then adds one note to the ticket, saying the incident is closed in
Microsoft Sentinel, what the ticket system said, and the resolution it would have been closed
with; writes a `held` row; and the run succeeds, because nothing is broken and only a person can
do what the ticket system is waiting for. The ledger keeps when the close was first held
(`CloseHeldSince`), so the ticket is told once, and later tries write a `held` row and say nothing
more on it. The [sweep](#when-something-fails) sees a closed incident whose ticket is open and
asks again on its usual waits, and the close goes through once nothing holds the ticket open.
After `sweep.lookback_days` it stops asking, and the ticket is a person's to close. A held close
fails no run, so no alert fires for it: the `held` rows are its record.

**A ticket closed while its incident is still open is carried on.** Someone can close a ticket in
the ticket system while the incident is open in Microsoft Sentinel. Nothing tells `sync` when
they do, so it finds out the next time the incident changes: a note for an open incident is sent
with `carryOnIfClosed`, and the ticket Logic App treats a closed ticket as a reopen would. The
ticket is reopened where the ticket system allows it. Where it does not (a closed ServiceNow
security incident is final, and a Jira workflow may offer no way back) a new ticket is raised that
continues the closed one, and each of the two names the other. The note lands on the ticket that
carries the incident, and its row says which happened. A closed incident's ticket is never
reopened by a note.

**When the incident moves to another ticket, the incident says so.** When an answer names another
ticket (`continues`), as a reopen or a note carried on in a new ticket does, `sync` first adds a
comment to the incident naming the new ticket and the one it carries on from. Then the ledger
takes that ticket, and every note, close and reopen after goes to it. It is a new comment because
the Microsoft Defender portal does not show an edit made to a comment through the API.

**A confidential alert's detail is kept off an ordinary ticket.** The first responder to take an
incident keeps it, so an alert that joins later lands on whatever ticket the incident already has.
When that alert comes from a product a responder marked `confidential` takes (data loss prevention
and insider risk, as the module comes), and the ticket was raised by a responder that is not,
`sync` names nothing it should not:

- the note says how many confidential alerts arrived, and gives the incident's link for those
  cleared to read them, and names neither the alerts nor their product;
- no new entity is named either, only counted, because an incident's entities do not say which
  alert they came with;
- for as long as the incident holds such an alert, the analyst's closing comment is kept off the
  ticket, with the link in its place: it is free text about the case.

Alerts from other products are named as usual, and the `noted` row counts what was kept back. The
incident itself still shows everything to whoever can read it in Microsoft Sentinel. Two things
this does not do: it does not move the incident to a confidential ticket, and it cannot take back
what a ticket was already given. An incident sent to an ordinary responder by a `route:` label is
raised as an ordinary ticket with everything that responder shows, whatever its products, so
label a confidential incident only for a confidential responder.

**A deleted incident's ticket is told once.** Microsoft Sentinel runs nothing on an incident it no
longer has, so no rule and no dispatcher run can say an incident was deleted. The sweep reads the
last row Sentinel keeps for it and hands it to `sync` itself. `sync` adds one note to the ticket,
that the incident was deleted and the ticket will be told nothing more, records it on the ledger
(`DeletedAt`) and writes a `deleted` row. The ticket is left as it is for a person to finish and
close: a deletion says nothing about whether the work is done. A ticket that is already closed is
told nothing.

## What is recorded

Every Logic App writes a row to `SocIncidents_CL` in the Sentinel workspace at each step. Run
history expires and cannot be queried; the table can.

| Stage | Written by | Meaning |
| --- | --- | --- |
| `received` | dispatcher | A run started for the incident. The row carries the decision. |
| `claimed` | dispatcher | The ledger confirmed this run holds the incident. |
| `dispatched` | dispatcher | The responder, `skipped` or `sync` was called. The row names the incident's products. |
| `duplicate` | dispatcher, responder, skipped | Another run holds the incident, so this one stopped. |
| `skipped` | dispatcher, sync, skipped | Nothing needed doing, and the row says why. A row that names `skipped` as its responder says no ticket is raised for the incident, by design, and ends with the products that was decided on. |
| `opened` | responder | The ticket was raised, or one that already existed was found. The row carries its number and address. |
| `noted` | sync | The ticket was told what changed. |
| `closed` | sync | The ticket was closed. |
| `held` | sync | The incident is closed and the ticket system would not close its ticket. The row says what it answered. |
| `deleted` | sync | The incident was deleted in Microsoft Sentinel, and its ticket was told. |
| `redriven` | sweep | The sweep took the incident up to send it through the dispatcher again, or to hand it to `sync` as deleted, and the row says why, and which try it is after the first. |
| `failed` | any | A run failed, and the row says which call failed and what the other side answered. |

Intake writes no row: its tickets are not for an incident, so the ticket system and its own run
logs are their record. Watch writes none either: the dispatcher and `sync` runs it starts write
their own.

**A row says when its incident is confidential.** The `Confidential` column is true on rows about
an incident whose detail is for cleared readers only, so a query, a workbook or an agent reading the
table can tell these incidents apart without knowing which responders or products are marked
`confidential`:

- the dispatcher's `dispatched` row, when the responder it chose is a confidential one;
- every row a confidential responder writes;
- the rows `skipped` writes for an incident that holds an alert from a confidential responder's
  product;
- the rows `sync` writes when a confidential responder raised the incident's ticket, or when the
  incident holds a confidential alert that joined an ordinary ticket
  ([What sync does with a change](#what-sync-does-with-a-change)).

It is false on every other row, one written before its run could tell included: the dispatcher's
other rows, a `failed` row from a run of `sync` that ended before it had read the ledger and the
alerts, and every row of the sweep's, which reads neither. So an incident is confidential when any
of its rows says so, and one row that says false settles nothing. A row written before the column
existed has no value in it.

## When something fails

- Each Logic App does its work inside one scope, and a run in which that scope fails ends as
  Failed: a broken run never reports success. The dispatcher, a responder and `sync` first write a `failed`
  row and comment on the incident. The sweep writes a `failed` row. The ticket Logic App, which may
  write nowhere but the ticket system, answers its caller with the reason.
- The detail names the call that failed, its status and what the other service said. A refusal from
  the ticket system travels back through the ticket Logic App and the responder and lands on the
  incident.
- A failure to read is never treated as an empty answer. If the ledger cannot be read, the dispatcher stops:
  it does not conclude the incident is new.
- The product's own section of a ticket is the one thing allowed to fail. The ticket is raised
  without it, and the row says so.
- The sweep runs every `sweep.interval_minutes`. It reads Sentinel's own record of its incidents,
  so it finds an incident no Logic App ever ran for, one whose status or severity no longer matches
  what the ticket was told, one that was already closed when its ticket was raised (a claim taken
  over raises the ticket whatever the incident's status), and one with a run that failed after the
  ticket was last told, such as a note that could not be given. It reads the rows of
  `SocIncidents_CL` as far back as the table keeps them, so a ticket opened weeks ago still counts
  when its incident closes today. It sends each through the dispatcher, at most `sweep.batch_size`
  a run, oldest first.
- The sweep does not ask for ever. An incident it has not tried since its ticket was last told is
  due at once. After a try that changes nothing it waits `sweep.grace_minutes`, then twice that,
  doubling up to `sweep.retry_cap_minutes` (four hours), and it stops once the first of those tries
  is older than `sweep.lookback_days`. So an outage of the ticket system is ridden out, and a
  close the ticket system holds, such as a ticket its own rules keep open, is asked for a few
  times a day for a week and then left to a person. The incident's next change, or anyone running
  the dispatcher on it by hand, starts it again. The sweep paces itself by its own `redriven` rows.
  A query does not see a row for a minute or so after it is written, so two runs within a couple
  of minutes of each other, one started by hand just before the timer's, can take up the same
  incident twice. The dispatcher decides from the ledger, not from the workspace, so the second
  is answered with a `skipped` row and nothing is done twice.
- An incident someone deleted cannot go through the dispatcher: Sentinel keeps a last row for it
  in `SecurityIncident` with the status `Deleted`, and will run nothing on an incident it no longer
  has. Watch leaves it out. The sweep takes it up when its ticket is open and has not been told,
  and hands it to `sync` directly, with what that last row says of it;
  [`sync` tells the ticket once](#what-sync-does-with-a-change). A deleted incident with no
  ticket, or one whose ticket is closed, is left alone. That row takes a few minutes to reach the
  workspace, so a run that starts just after a deletion can still try the dispatcher on the
  incident once, and fails on it.
- A query the sweep could not run, or an answer that is not whole, fails the run rather than being
  read as nothing to do. One incident the sweep cannot hand on does not stop the others: it gets a
  `failed` row under its own correlation id saying what it could not do (run the dispatcher on the
  incident, or hand the deleted incident to `sync`) and what was answered, and the run fails once
  all have been tried.
- The sweep's and watch's first runs are one interval after they are first deployed, and never
  sooner than half an hour after: a timer with no start time fires the moment its Logic App is
  created, before the Logic App's own identity holds any role, and that run is refused. A plan
  applied more than half an hour after it was made can still lose its first run that way; the next
  one works.
- Watch runs every `watch.interval_minutes`. A query it could not run, or an answer that is not
  whole (an error beside the table, or no table at all), fails the run rather than being read as
  nothing to do. It sends incidents through one at a time. One it cannot send through does not
  stop the others, and fails the run once all have been tried: the run's error says how many could
  not be run and names the first by its correlation id, with what Sentinel answered. It writes no
  row, so a failed watch run is its own record, and `03-observability` reports it under "A Logic
  App run failed". A ticket a failed run missed is sent through again at its next offset.
- Intake has no incident to comment on and writes no row, so a failed intake run is its own record.
  `03-observability` raises "A ticket could not be raised" when one fails, and that alert only
  emails, so it cannot come back through intake.

## Routes and responders

`responders` maps a short key to the alert products it takes. Every key becomes a Logic App,
`responder-<key>`, rendered from one template (`workflows/templates/responder.json.tftpl`), and every
key with products is a route. The dispatcher sends each incident to one responder:

1. A label `route:<key>` on the incident sends it to that responder, whatever its products, and
   the label `route:skipped` leaves it without a ticket.
2. Otherwise an incident whose alert products are all named in `skipped.products` is left without
   a ticket: see [No ticket, by design](#no-ticket-by-design).
3. Otherwise the routes are tried by `priority`, lowest first, and the first that names one of the
   incident's alert products (`alertProductNames`, matched whatever the case) takes the incident.
4. An incident no route matches goes to `default_responder`.

The first match takes the whole incident. An incident with alerts from several products goes to the
first route one of them matches, never to `xdr` because it spans products: a Defender XDR incident
holding an endpoint alert goes to `endpoint`, and one holding a data loss prevention alert goes to
`purview`, whatever else it holds.

| Priority | Responder | Products | Its sections of the ticket |
| --- | --- | --- | --- |
| 5 | `purview` | Microsoft Data Loss Prevention, Microsoft Purview Data Loss Prevention, Microsoft Insider Risk Management, Microsoft 365 Insider Risk Management, Microsoft Purview Insider Risk Management, Insider Risk Management | Handling first, then subject accounts, insider risk indicators, the policies and rules matched, files, mail, URLs, devices, cloud applications, each alert's link and triage steps. Titled Confidential. |
| 10 | `identity` | Microsoft Entra ID Protection, Azure Active Directory Identity Protection, Microsoft Defender for Identity, Azure Advanced Threat Protection | Accounts and IP addresses. |
| 20 | `endpoint` | Microsoft Defender for Endpoint, Microsoft Defender Advanced Threat Protection, Microsoft Defender for IoT, Azure Security Center for IoT | Devices, accounts, files, file hashes and processes. |
| 30 | `email` | Microsoft Defender for Office 365, Office 365 Advanced Threat Protection | Mail messages, mailboxes and URLs. |
| 40 | `cloud` | Microsoft Defender for Cloud, Azure Security Center, Microsoft Defender for Cloud Apps, Microsoft Cloud App Security, Microsoft Application Protection | Azure resources, cloud applications, accounts and IP addresses. |
| 90 | `xdr` | Microsoft Defender XDR, Microsoft 365 Defender | The Defender incident's id and link, MITRE ATT&CK tactics and techniques, accounts, devices, IP addresses, files, file hashes, URLs and domains. |
| | `default` | any other | The incident's entities and URLs. |

A product's name is the one its alerts carry, and Microsoft renames products, so a route lists the
names an incident may carry, old and new. An incident's names are in `SecurityIncident`, as
`AdditionalData.alertProductNames`, and `03-observability`'s tile "Incidents the default responder
took, by product" lists any that no route names.

### Microsoft Defender XDR, component by component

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
| Microsoft Purview Insider Risk Management | Microsoft says an insider risk incident that Defender XDR shares with Microsoft Sentinel has no alerts. | An incident with no alerts has no product name, so no route matches. It would go to the default responder as an ordinary ticket, not a confidential one. | Use Microsoft's Purview Insider Risk Management data connector for Microsoft Sentinel, whose alerts have the name `purview` matches, and turn off insider risk sharing with Defender XDR. This is untested on a tenant with the product: see [Not yet proven in Azure](#not-yet-proven-in-azure). |

### What every ticket carries

The template builds the ticket: its title, severity, summary and facts, then the product's
sections, then an **Alerts** section, last, for every responder. It lists each alert's name,
product, severity and time, up to 30 alerts, then how many more the incident holds, and the
incident's link in the Microsoft Defender portal when it has one. The ticket's own link opens the
Defender portal too when there is that link, and the Azure portal otherwise.

An incident Microsoft Defender XDR provides has that link, which is every incident a rule or a
product raises once the workspace is in the Defender portal. Microsoft documents the link in the
incident's `additionalData`, and the Microsoft Sentinel API gives it there, but what Sentinel
hands a playbook comes without it: only the provider's name and the Defender incident id. So the
responders and `sync` build the link from that id and the tenant, in the form the API gives
(`https://security.microsoft.com/incident2/<id>/overview?tid=<tenant>`), and use one a payload
does carry as it stands. An incident Microsoft Sentinel itself provides, such as one made through
the API, has no place in the Defender portal, and its ticket links to the Azure portal.

Sentinel sends some values it does not know as an empty string and not as nothing: the senders of
a mail message and a mailbox's sign-in name, as its own rules map them. A ticket says "an unknown
sender" for one, and leaves off a delivery Sentinel calls `Unknown`.

Values a person could click or paste by mistake are made safe in the sections `purview`, `xdr`,
`identity` and `cloud` build, and in the lines `sync` adds for alerts and entities that arrive
later, as the URLs already are in the default and email responders': `hxxp` for `http` and `[.]`
for each dot in URLs, domains and host names; `[.]` and `[:]` in IP addresses; `[@]` and `[.]` in
email addresses and user principal names. Free text, such as an
alert's description, keeps its dots and loses only what makes it a link (`http` and `@`). Links into
Microsoft's portals are left as they are, since they are how the ticket is worked.

### purview

Data loss prevention and insider risk management are one responder: Microsoft Purview's alerts
about what a person did with the organisation's data. Every ticket it raises is confidential,
whichever of the two kinds of alert the incident holds, and whatever else it holds:

- the title starts `Confidential: `, the responder's `title_prefix`, before the incident's number,
  so a ticket list says so before anyone opens it;
- its first section is **Handling**: the ticket is confidential, the subject is not to be contacted
  or alerted, and Microsoft Defender XDR does not pseudonymise this data, so the ticket is shared
  only with people cleared to see it;
- then, for whichever alerts the incident holds, the data loss prevention side (the policies and
  rules matched, as the alerts name them, then files, mail messages, mailboxes, URLs, devices and
  cloud applications) and the insider risk side (the subject accounts, and each alert's indicators
  from its description), each alert's link, and triage steps. A part with nothing in it is left out.

Routing alone hides nothing: a ticket raised where everyone works can be read by everyone. Give
`purview` a `destination` that only the people cleared to see these cases can read (see
[A destination for confidential tickets](#a-destination-for-confidential-tickets)).

`purview` is marked `confidential`, which covers the incident another responder took first. An
incident goes to `purview` only if it holds one of its alerts when the ticket is raised. When a
data loss prevention or insider risk alert joins an incident that already has an ordinary ticket,
that ticket is told that a confidential alert arrived and where to read it, and nothing about it
([What sync does with a change](#what-sync-does-with-a-change)).

### xdr

The last of the routes, at priority 90: an incident whose alerts Defender XDR raised itself, with
none from a product above it. Its sections give the Defender incident's
id and its link, the MITRE ATT&CK tactics and techniques Microsoft Sentinel recorded for the
incident, then the accounts, devices, IP addresses, files, file hashes, URLs and domains among its
entities.

### No ticket, by design

Some products are worked where they raise their alerts, or not at all, and a ticket for each of
their incidents only buries the ones that matter. `skipped` names them:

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
  [the table above](#microsoft-defender-xdr-component-by-component).

Nothing is dropped silently. The dispatcher claims the incident and calls `skipped` as it would a
responder, and `skipped` takes the claim and then:

1. comments on the incident: no ticket is raised for it, by design, why (its products, or its
   label), and that one is raised if an alert from a ticketed product joins it;
2. writes a `skipped` row to `SocIncidents_CL` that names `skipped` as its responder, with the
   reason and the incident's products;
3. marks the ledger row `skipped`, last, so a run that failed part way is taken over and done
   again.

It never closes or changes the incident, which stays in the queue for whoever works it in the
Defender portal. What happens later:

| What happens | What is done |
| --- | --- |
| The incident changes and is still one no ticket is raised for | The dispatcher writes a `skipped` row with the products as they are now. Nothing is called and no second comment is left. |
| An alert from a product that is ticketed joins it, or its label is changed to a responder's | `resume`: the responder takes the ledger row over and raises the ticket, which lists every alert. The ticket's comment replaces the one that said none is raised. |
| It is closed | Nothing: there is no ticket to close. Reopened, it is looked at again as above. |
| A run for it is lost | The sweep sends it through the dispatcher again once it holds a product its last `skipped` row does not name. |

A change to the list itself reaches an open incident at that incident's next change, not at
once: nothing reads the open incidents again when a product is taken off. And naming a product
changes nothing for an incident that already has a ticket, which is kept in step until it closes.

`03-observability` counts what is left out, in the tile "Incidents left without a ticket by
design, by product", so the list stays a choice someone can see. Its alert for an incident with
no ticket does not fire for one left by design, unless that incident has held a product its row
does not name for longer than the grace period. A row `skipped` writes is marked confidential when
the incident holds an alert from a confidential responder's product.

### Adding a product

```hcl
responders = {
  default = {}
  network = {
    priority = 25
    products = ["Azure Firewall"]
  }
}
```

Setting `responders` replaces the whole default, so a caller that adds one responder lists the
others it keeps too, as `variables.tf` gives them.

What differs between products is one fragment, `workflows/templates/enrich/<key>.json`: a few steps
that read the incident's entities and end with `Compose_-_Product_sections`, a list of headings and
lines. A key with no fragment of its own uses `default.json`. Two settings change the ticket rather
than its sections: `title_prefix`, put before the title of every ticket the responder raises (at
most 40 characters), and `destination`, the name of one of `ticket_destinations` its tickets are
raised in. Left unset, a ticket has the incident's own title and goes where new tickets go. A
third, `confidential`, changes what other tickets are told: `sync` keeps the detail of an alert
from this responder's products off a ticket that no confidential responder raised
([What sync does with a change](#what-sync-does-with-a-change)). It also marks the incident in the
incident table: the rows about an incident this responder takes, or one that holds an alert from
its products, say so in their `Confidential` column ([What is recorded](#what-is-recorded)).
`purview` is the one responder that comes with it set.

Each product has a Logic App of its own on purpose. A failure, a change or a run history then
belongs to one product, and the others are untouched.

## Ticket systems

Two come with the module, ServiceNow and Jira, and a ticket system is part of the SOAR when it is
given settings: `servicenow`, `jira`, or both. Each one given settings gets a ticket Logic App and
an identity of its own. `ticket_system` says where new tickets are raised; left unset, it is the one
that has settings, and with both it must be set.

Each SOAR stack gives the module one ticket system. The module takes both at once so that an
environment could move from one to the other without stranding the tickets already open; no stack
here does that yet.

Responders and `sync` know one contract and no ticket system. A ticket Logic App takes:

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

and answers:

```json
{ "ticketSystem": "servicenow", "ticketId": "", "ticketNumber": "", "ticketUrl": "", "state": "open | closed", "created": true, "continues": "", "reopened": false, "refused": "" }
```

`state` is the ticket's state as the ticket system holds it after the call, not the state asked
for. The last three say what else happened, and a ticket Logic App may leave out any that does not
apply, so a caller reads a missing one as empty or false:

- `continues` holds a closed ticket's number when that ticket could not be reopened and the answer
  is another ticket that carries the incident on, after a reopen or a note with `carryOnIfClosed`;
- `reopened` is true when a note with `carryOnIfClosed` found its ticket closed and reopened it;
- `refused` holds what the ticket system said when it would not close the ticket. That answer is
  still a 200, with `state` as `open`: a ticket system keeping a ticket open is an answer, not a
  fault, and the caller decides what follows
  ([sync holds the close](#what-sync-does-with-a-change)).

A note without `carryOnIfClosed` is added to the ticket as it stands, closed or open. Any other
answer is an error, `{ "error": { "code": "", "message": "" } }`:

| Status | Code | When |
| --- | --- | --- |
| 400 | `UnknownDestination` | The request names a destination the deployment does not have. |
| 400 | `CorrelationIdRefused`, `TicketIdRefused` | `ticket-servicenow`: an id that could change what a query finds or which record an address names. Nothing was sent to ServiceNow. |
| 400 | `InvalidRequest` | `ticket-jira`: the app does not take the request, and the message names the part. |
| 404 | `TicketNotFound` | `ticket-jira`: Jira has no such issue, or the app may not see it. |
| 409 | `TicketMismatch` | The ticket named does not carry the request's correlation id, as far as the ticket identity can read. Nothing was changed. |
| 502 | `TicketFailed` | A call to the ticket system failed. The message starts with the call and the status it got. |

A 400, a 404 or a 409 is the same however often it is asked, so no caller asks again at once. A
request the caller got wrong (a 400, a 404 or `TicketMismatch`) ends the ticket Logic App's run
Succeeded, as does a close or a reopen the ticket system refused, which is answered as above and
is no error. A 502 ends it Failed.
[docs/servicenow.md](../../docs/servicenow.md#what-is-checked-before-a-ticket-is-changed) has what
`ticket-servicenow` checks and why.

A responder names the destination its entry in `responders` gives, or none, and records it on the
ledger, and `sync` names the same one for every note, close and reopen after, so a ticket is always
looked for where it was raised. [Intake](#intake) names the one its caller asks for.

`sync` is rendered with a case for every ticket system deployed, and the ledger records which one
holds each ticket. So a ticket goes on being told through the system it was raised in after
`ticket_system` changes, and moving new tickets from one system to the other strands none.

Another ticket system is one more Logic App that keeps this contract: a template,
`workflows/templates/ticket-<system>.json.tftpl`, its settings, its entry in `workflows/main.tf`,
and a stack, `stacks/soar-<name>`, that calls the module with them.

### Asking twice

An open has to be safe to ask for twice, because a run can fail after the ticket exists. Every
ticket Logic App therefore looks for a ticket with the correlation id before it creates one, and
never sends a create a second time by itself.

Who tries again, and how often, is settled in one place each, so one failure is never multiplied
by every layer it passes through:

- **A ticket Logic App** tries a call that is safe to repeat three times, ten seconds apart, and a
  create once. Azure waits up to 2 minutes for each try, so against a ticket system that has
  stopped answering an open gives up after about 8 minutes at most.
- **A responder and `sync`** ask their ticket Logic App once. A responder holds the claim on the
  incident while it waits, and `claim_stale_minutes` can be no shorter than 10, so a claim always
  outlasts the open it covers and a second responder never starts beside the first. The failed
  run is recorded, and the incident is taken up again by the dispatcher once its claim has gone
  quiet, or by the sweep.
- **Intake** asks once for a ticket request, since its caller is waiting and decides for itself.
  Nothing drives an alert through again, so for an alert's open it asks again itself when the
  call fails: twice more, ten minutes apart, whatever the ticket system. The wait is what
  makes a second open safe. A ticket Logic App gives up on an open within about 8 minutes, so the
  try before has ended, and Jira's search, which trails a new issue by a moment, has caught up:
  the lookup finds a ticket the earlier try made. A refusal (a 400 or a 409) is not asked again.
  After the third try the run fails, and the failed run is how people hear of it: an outage
  longer than about 20 minutes leaves the alert without a ticket, with only the alert's own
  email and "A ticket could not be raised" to say so. The note intake adds when an alert
  resolves is asked for once, so it is never written twice: the open just before it has shown
  the ticket system is answering, and the ticket Logic App tries a note three times itself.

![Libre DevOps - Ticket Sign-in Diagram](../../docs/diagrams/export/soc-accelerator-Ticket-sign-in.svg)

### ServiceNow

`ticket-servicenow` calls the Table API with a token for its managed identity, which ServiceNow
verifies and maps to a user. [docs/servicenow.md](../../docs/servicenow.md) sets that up, and
`scripts/servicenow_setup.py` writes the ServiceNow side.

### Jira

Jira Cloud has no way to trust a managed identity itself, so `ticket-jira` calls a small Forge app
that does: the app in [apps/jira](../../apps/jira/README.md) checks the token Microsoft Entra ID
issued to the Logic App's identity, and then works in Jira as itself. The project, the issue type,
the priorities and the statuses are Terraform values that travel with each request.
[docs/jira.md](../../docs/jira.md) sets it up.

## Intake

`intake` raises tickets that are not for a Microsoft Sentinel incident: for an Azure Monitor alert,
through an action group, or for any other caller that wants a ticket. It calls the ticket Logic Apps
and nothing else. It has no identity, holds no role, reads no ledger and writes no row to
`SocIncidents_CL`, so sync and the sweep, which work from Sentinel's incidents and the ledger, never
meet its tickets.

It takes two shapes of request, told apart by `schemaId`, which only an alert carries.

- **A ticket request** is the ticket Logic Apps' own contract, above, with a `destination` when the
  ticket belongs somewhere other than where new tickets go. Intake passes it on as it came and
  answers with the ticket Logic App's own status and body: the ticket, a 400 for a request it
  could not take, a 409 for a ticket that is not the caller's to change or would not close, or a
  502 and what the ticket system said. Only an answer of 500 or more fails intake's run: a 400 or
  a 409 is the caller's to put right.
  - The caller keeps its correlation id and the ticket id it is given, to note, close or reopen
    the ticket later.
  - A correlation id is up to 100 characters, which is what ServiceNow's field holds. It starts
    with a letter or a digit and holds only letters, digits, full stops, underscores, colons and
    hyphens. Capital letters do not make another id: ServiceNow's search does not tell them from
    small ones.
  - Intake refuses an id shaped like a Microsoft Sentinel incident's, a GUID, and one starting
    `alert-`: those tickets are sync's and intake's own alerts', so no caller holding intake's
    address can open, note, close or reopen them. Azure refuses patterns in a trigger's schema,
    so the run makes these checks, not the trigger: a refused id is answered 400,
    `CorrelationIdRefused`, before anything is called, and the run ends Succeeded, so a mistaken
    request does not set off the failure alerts.
  - A ticket's parts are checked at the trigger: text for the title, severity, category, summary
    and link, a list of facts, and a list of sections whose lines are a list of text. Anything
    else is refused before a run starts.
  - The caller is waiting, so intake does not ask again by itself: a caller given a 502 decides
    whether to ask again, and with Jira, not straight away (see [Asking twice](#asking-twice)).
- **An Azure Monitor alert** comes from an action group, which must send the common alert schema:
  anything else is refused at the trigger before a run starts, and nothing reports it. Intake
  answers 202 at once, then raises a ticket titled by the alert rule, with the alert's severity
  (Sev0 and Sev1 are High, Sev2 Medium, Sev3 Low, Sev4 Informational), its description, a link to
  its results or to the alert, and the resources it fired on.
  - An alert from a rule that splits its rows by a column carries the value it is for as a
    dimension, and the ticket's title and facts name it: "A Logic App run failed" in
    `03-observability` is split by the Logic App's name, so its ticket reads
    `Azure Monitor alert: A Logic App run failed (Workflow: <the Logic App>)`. Intake reads the
    dimensions where the common alert schema gives them for a log search alert
    (`data.alertContext.condition.allOf[0].dimensions`, a list of `name` and `value`), and
    `data.alertContext.Dimensions` for one of the earlier kind. An alert with none raises a ticket
    as it would without them.
  - The correlation id is `alert-` and the alert's own GUID, the last part of its alert id. Azure
    Monitor gives each alert, and each value of a split rule, an id of its own, so each is a ticket
    of its own, and the call when it resolves finds that ticket.
  - When the alert resolves, intake adds one note to the ticket saying Azure Monitor resolved it
    and when, and leaves the ticket open: an alert resolves when its condition stops, which does
    not mean its cause was dealt with, so a person closes it. Intake never closes an alert's
    ticket. If the payload gives no time it resolved, the note gives the time Azure Monitor
    told intake. An alert that resolves before it has a ticket gets one opened, so there is a
    record of it, and the note says why the ticket is new. A ticket someone has closed already is
    left as they left it, with no note. A note that cannot be added fails the run, which "A ticket
    could not be raised" reports.
  - An alert names its destination in the custom property `destination`, set on the alert
    rule.
  - An alert's id is checked like any other correlation id, since whoever holds intake's address
    chooses what it says: one that holds another character, or is longer than 100 characters,
    raises no ticket and fails the run.

With no destination named, a ticket goes where new tickets go. A name that is not set up is
refused before anything is called: a ticket request is answered 400, `UnknownDestination`, and an
alert's run fails.

A ticket request, with placeholders for every value:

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

The trigger URL is signed, and anyone who holds it can raise tickets, so keep it as a secret.
`listCallbackUrl` on the trigger reads it, with the resource id and the trigger name from the
module's `intake` output:

```sh
az rest --method post --url '<intake resource id>/triggers/When_called/listCallbackUrl?api-version=2019-05-01' --query value -o tsv
```

Like the dispatcher's, intake's trigger is open to any address by default, with its signed URL as
the gate, and `intake_allowed_caller_ips` narrows it (for action groups, to the ranges of the
`ActionGroup` service tag). An action group can also sign its calls with a managed identity, which
would let intake take a Microsoft Entra ID token instead; that is in preview, and not used here.
[docs/intake-secure-webhook.md](../../docs/intake-secure-webhook.md) shows how to do the same now
with a secure webhook, and switch the signed URL off.

A failed intake run is reported by `03-observability`, as "A ticket could not be raised"
([When something fails](#when-something-fails)).

### Destinations

A destination is a name for another place tickets can go: another ServiceNow table, or another Jira
project. `ticket_destinations` sets them. Each names its ticket system and its place, and any
setting that differs there; the rest comes from that system's own settings.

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
  must be one given settings, a ServiceNow destination names its `table` and a Jira one its
  `project`, and each takes only its own system's settings. The plan stops on anything else.
- Intake knows only each name and its system. The place and its settings go to that system's
  ticket Logic App, which takes a `destination` from any caller.
- A responder given a `destination` calls the ticket Logic App of that destination's system, which
  can differ from `ticket_system`, and the plan stops when the name is not one of
  `ticket_destinations`.
- A ServiceNow table's states are its own. In `incident`, 3 is On Hold and not Closed, so a
  destination there sets its own `close_fields` and `reopen_fields`, as above, and the plan stops
  on one that would close with 3. A stock `incident` table also refuses a move to Resolved without
  a resolution code, so `close_fields` carries a `close_code` the instance has.
  `just servicenow-choices <table>` lists a table's states, severities and close codes.
- The ServiceNow user the ticket identity signs in as needs a role that may write to the table. For
  `incident` that is `itil`: `just servicenow-setup --role sn_si.basic --role itil` grants it beside
  the role the security incident table needs. [docs/servicenow.md](../../docs/servicenow.md) has
  more.
- When the Jira app's `JIRA_ALLOWED_PROJECTS` is set, a Jira destination's project must be in it.
  [docs/jira.md](../../docs/jira.md) has more.

#### A destination for confidential tickets

`purview`'s tickets name a person, so they belong where only the people cleared to see such cases
can read them. In ServiceNow, that is a table and an assignment group the instance's access rules
keep to that group; the destination puts the group on every ticket:

```hcl
ticket_destinations = {
  confidential = {
    system         = "servicenow"
    table          = "sn_si_incident"
    field_defaults = { contact_type = "integration", assignment_group = "<sys_id of the restricted group>" }
  }
}
```

In Jira, it is a project whose permission scheme lets only that group browse it, or an issue
security scheme whose default level does the same:

```hcl
ticket_destinations = {
  confidential = {
    system  = "jira"
    project = "CONF"
  }
}
```

Then give `purview` the destination, in the whole `responders` map:

```hcl
responders = {
  # ...the others, as variables.tf gives them...
  purview = {
    priority     = 5
    title_prefix = "Confidential: "
    destination  = "confidential"
    products     = ["Microsoft Data Loss Prevention", "Microsoft Purview Data Loss Prevention", "Microsoft Insider Risk Management", "Microsoft 365 Insider Risk Management", "Microsoft Purview Insider Risk Management", "Insider Risk Management"]
  }
}
```

The assignment group, the project and their access rules are the ticket system's to keep: the
module only sends the tickets there. The identity the ticket Logic App works as still has to read
and write the tickets it raises, so it needs the table's role rather than membership of the group
(see [docs/servicenow.md](../../docs/servicenow.md)), and in Jira the project's permission scheme,
and any issue security level, must admit the app. With `JIRA_ALLOWED_PROJECTS` set, the project
goes in it.

## The Microsoft Defender portal and cases

Microsoft Sentinel is moving into the Microsoft Defender portal, where an incident is managed as a
case. Nothing here needs changing for that:

- The dispatcher's trigger, the Microsoft Sentinel incident trigger, is the one the Defender portal calls
  the case trigger. The rules that run it are standard automation rules, which run in both portals.
- A ticket's title carries the number analysts see: the Defender incident number when the incident
  has one, and the Microsoft Sentinel number otherwise. Its link opens the Defender portal when
  Microsoft Defender XDR provides the incident, and the Azure portal otherwise.
- `ProviderIncidentId` is on every `SocIncidents_CL` row and on the ledger, so an incident can be
  found by either number.
- The messages written to tickets name the incident, not a portal.

What to expect once a workspace is onboarded to the Defender portal:

- Automation rules can run several minutes after an incident is created, and changes made close
  together can arrive as one. `sync` compares the incident with what the ticket was last told, so
  a merged or late update loses nothing.
- An incident's title can change as Defender correlates alerts into it. The ticket keeps the title
  it was opened with; the correlation id is what ties the two together.
- A comment edited through the API is not updated in the Defender portal. A run that fails twice for
  one incident rewrites its one failure comment, so the Defender portal may show the first.
- An incident created by hand or through the API in the Azure portal does not appear in the
  Defender portal.
- Microsoft says incidents reach ticketing integrations without their description. An incident a
  scheduled rule raised arrived with its alert's. When one has none, the ticket's summary lists
  the incident's first five alerts instead.
- When Defender merges an incident into another, it closes the merged one and tags it Redirected.
  `sync` closes that incident's ticket as merged, not as resolved: the work goes on under the other
  incident and its ticket.
- Onboarding changes incident ids, alert ids and links. An incident from before onboarding no longer
  matches its ledger row, so its next change can raise a second ticket. Onboard the workspace before
  the SOAR goes live, or close the earlier tickets by hand.
- The case features that are new in the Defender portal (custom fields, case tasks, cases opened by
  hand) are reached through a Microsoft Graph API that is still in beta, or a connector that is in
  preview. They are not used here. Incident tasks are not among them: automation rules can add
  them, and `SecurityIncident` holds them.

What never becomes a ticket: a case opened by hand in the Defender portal, and any case in a tenant
that uses the Defender portal with no Microsoft Sentinel workspace. Neither has a Microsoft
Sentinel incident, so no automation rule runs the dispatcher for it.

The Defender portal has a newer permission model for playbooks, which works through a Microsoft
service principal called UnifiedActions. The module gives it Logic App Contributor on this stack's
resource group. It has to be in the tenant first: some tenants have it already, and where it is
missing the plan stops and says so. [docs/defender.md](../../docs/defender.md) has the one step an
admin runs, once per tenant.

Microsoft's pages: [cases in the Defender portal](https://learn.microsoft.com/defender-xdr/siem-defender-case-management),
[moving Microsoft Sentinel to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender),
[playbooks](https://learn.microsoft.com/en-us/azure/sentinel/automation/create-playbooks) and
[automation rules](https://learn.microsoft.com/en-us/azure/sentinel/create-manage-use-automation-rules).

## Who may do what

| Identity | Role | Scope | Why |
| --- | --- | --- | --- |
| dispatcher, responders, skipped, sync | Storage Table Data Contributor | the ledger table | Claim, read and update rows. |
| dispatcher, responders, skipped, sync, sweep | Monitoring Metrics Publisher | the data collection rule | Write rows to `SocIncidents_CL`. |
| dispatcher, responders, skipped, sync, sweep | Microsoft Sentinel Responder | the Sentinel workspace | Read incidents and comment on them; for the sweep, query the workspace and ask Sentinel to run the dispatcher. |
| sweep | Microsoft Sentinel Playbook Operator | dispatcher | Name the dispatcher as the playbook to run. |
| watch | Microsoft Sentinel Responder | the Sentinel workspace | Query the workspace and ask Sentinel to run the dispatcher on an incident. It writes no row and never touches the ledger, so it holds nothing else. |
| watch | Microsoft Sentinel Playbook Operator | dispatcher | Name the dispatcher as the playbook to run. |
| Microsoft Sentinel's own service principal | Microsoft Sentinel Automation Contributor | this stack's resource group | Run the dispatcher when an automation rule fires. |
| Microsoft's UnifiedActions service principal | Logic App Contributor | this stack's resource group | The Defender portal's newer permission model for playbooks. The role for Consumption Logic Apps; Logic App Standard would need Website Contributor too. `defender_unified_actions = false` leaves it out. |
| the ticket identities | none | | Each signs in to its own ticket system and to nothing in Azure. |
| intake | none | | It calls the ticket Logic Apps, which needs no role, so it has no identity at all. |

Each Logic App holds each role through an entry of its own, labelled by the Logic App and the role's
purpose, such as `sweep_sentinel` or `responder_purview_ledger`, so adding or removing a responder
never moves another Logic App's role assignments. `moved.tf` carries the assignments of a SOAR
applied before that, with the seven responders the module comes with, to their new labels.

A ticket system trusts whatever holds its ticket identity, so the identity is fenced in two ways.
Its isolation scope is `Regional`, so it can be assigned only to resources in its own region (and
global ones), and an assignment restriction lets it be assigned only to `Microsoft.Logic/workflows`.
Someone who may assign identities in the subscription then cannot put it on, say, a virtual machine
to borrow its access to the ticket system. The restriction is by resource type, not by resource: it
does not tell one Logic App from another. Assignment restrictions are an Azure preview feature, set
with API version `2025-05-31-preview` through `libre-devops/user-assigned-managed-identity/azapi`,
since the azurerm provider has no such property. `ticket_identity_isolation_scope`,
`ticket_identity_assignment_restrictions` and `ticket_identity_api_version` change or lift either.

Responders, `skipped`, `sync` and the ticket Logic Apps take calls from other Logic Apps only; the sweep's
hand-off of a deleted incident to `sync` is such a call, and needs no role. The dispatcher's
trigger is open to any address by default, with the signed address Sentinel holds as the gate,
because the addresses Sentinel calls from are a long list that changes;
`dispatcher_allowed_caller_ips` narrows it. Intake's is open in the same way, and
`intake_allowed_caller_ips` narrows it.

The ledger's storage account refuses shared keys, and its firewall turns every network away. It
lets in each Logic App that reads or writes the ledger (the dispatcher, `skipped`, `sync` and every
responder)
by its own managed identity, through a resource instance rule naming that Logic App, which
`01-platform` sets from its `ledger_logic_apps`; no address needs to be allowed for them, and no
other Logic App gets through. A caller still needs a data role on the table. Given the firewall's
rules in `platform.ledger_firewall_resource_ids`, as both SOAR stacks give them, the module stops
the plan if one of those Logic Apps is not named, and says what to add: a responder added here is
added to `ledger_logic_apps` and `01-platform` applied first.

## Variables

What a caller has to give:

| Variable | What it is |
| --- | --- |
| `resource_group_name`, `location` | The resource group the module creates, and the region for everything in it. |
| `name_prefix` | What every Logic App name starts with, such as `logic-ldo-uks-dev`. |
| `platform` | What the SOAR takes from `01-platform`: the workspace's resource id and its own id, the data collection rule, the ledger table's resource id and address, and the Logs Ingestion address. |
| `servicenow`, `jira`, or both | A ticket system's settings: its address, the audience its identity asks for a token for, the identity's name, and the rest, each with a default. |

The ones most often changed:

| Variable | Default | What it is |
| --- | --- | --- |
| `responders` | default, purview, identity, endpoint, email, cloud, xdr | The product responders, the alert products each takes and its priority among the routes; a responder's optional `title_prefix` and `destination`, and whether it is `confidential`. See [Routes and responders](#routes-and-responders). |
| `default_responder` | `default` | Where an incident goes when no route names one of its products. |
| `skipped` | no products | The alert products no ticket is raised for. An incident is left without a ticket only when every one of its products is named. See [No ticket, by design](#no-ticket-by-design). |
| `claim_stale_minutes` | `15` | How long a claim may sit with no ticket before another run takes it over. At least 10, so a claim outlasts the longest open ([Asking twice](#asking-twice)). |
| `sweep` | every 15 minutes, 7 days back, 20 minutes' grace, 20 a run, waits of up to 4 hours | The sweep's timer and limits. `grace_minutes` must be longer than `claim_stale_minutes`, and `retry_cap_minutes` at least `grace_minutes`. |
| `watch` | every 5 minutes; 5, 15, 35 and 75 minutes after a ticket opens | Watch's timer, and when it sends a new ticket's incident through again. A shorter interval follows the offsets more closely and costs more runs. |
| `servicenow.table` | `sn_si_incident` | The table tickets are raised in. |
| `servicenow.field_defaults` | `{}` | Fields set on every new ticket, such as the assignment group. |
| `servicenow.severity_map`, `.close_fields`, `.reopen_fields` | stock values | The instance's own values for severity and state. |
| `jira.issue_type` | `Task` | The type of issue raised. |
| `jira.priority_map` | High, Medium, Low, Lowest | The priority an issue takes for each severity. |
| `jira.labels` | `["sentinel-incident"]` | Labels put on every issue. |
| `jira.close_status`, `.reopen_status`, `.close_resolution` | empty | A status to close or reopen into, and a resolution to close with, when the workflow's own are not wanted. |
| `ticket_system` | the one given settings | Where new tickets are raised when both are given. |
| `ticket_identity_isolation_scope` | `Regional` | Where a ticket identity can be assigned. |
| `ticket_identity_assignment_restrictions` | `["Microsoft.Logic/workflows"]` | The resource types a ticket identity can be assigned to. Empty lifts the restriction. |
| `dispatcher_allowed_caller_ips` | `[]` | Address ranges allowed to call the dispatcher. |
| `intake_allowed_caller_ips` | `[]` | Address ranges allowed to call intake. |
| `ticket_destinations` | `{}` | Other places a ticket can be raised, by name, by intake's callers and by responders: see [Destinations](#destinations). |
| `sentinel_automation_principal_object_id` | looked up | Object id of Microsoft Sentinel's service principal, for a deploying identity that may not read Microsoft Entra ID. |
| `defender_unified_actions` | `true` | Give Microsoft's UnifiedActions service principal Logic App Contributor here, for the Defender portal. |
| `defender_unified_actions_object_id` | looked up | Object id of the UnifiedActions service principal, for a deploying identity that may not read Microsoft Entra ID. |
| `automation_rule_order` | `100` | Where the two rules run among the workspace's automation rules: the rule for a new incident takes this number, and the rule for a changed one the next. |

`variables.tf` describes every one. The SOAR stacks take the same settings as flat variables
(`servicenow_table`, `jira_labels`, and so on), and pass on only what is set, so a default lives in
one place, here.

The Logic Apps are deployed through `terraform-azapi-logic-app-workflow`, taken from its repository
at a released tag (4.6.0) until it is published on the Terraform Registry. The other modules come
from the Registry.

## Checking it without Azure

The definitions are rendered by `./workflows`, a module that creates nothing, so what is checked is
what is deployed.

```sh
just gate        # render every definition, check each one, then run the scenarios
just test        # plan every stack and module with every provider mocked
just test-app    # the Jira app's own tests
```

- `scripts/render_definitions.py` renders each definition with made-up values and gives it to
  `ldo-go logicapp check`, along with the parameters and connections the stack supplies.
- `tests/definitions/scenarios.py` runs each rendered definition against a made-up incident with
  every call mocked, and asserts the path taken and what was sent: a claim that is refused, a
  responder that is overtaken, a ticket system that says no, a ledger that cannot be read, an alert
  that resolves, a destination that is not set up. The scenarios named "as sent" run what a
  deployment's Logic Apps were really called with, kept in `tests/definitions/payloads`: what
  Microsoft Sentinel sent for an incident a scheduled rule raised, what the dispatcher handed a
  responder and sync, and what an action group sent for an alert. Every id, name and address of
  that deployment is replaced, and the shapes are as they came. A made-up incident only proves
  what its author expected to be sent, and these have differed: before changing how a payload is
  read, run them, and add a payload when a deployment sends something new.
  `just payload-save <incident number>` saves a test incident's from run history with the
  replacing done, and prints what is left in them to read before a commit.
- `tests/plan.tftest.hcl` plans the module from nothing and checks what it would create, with
  ServiceNow, with Jira and with both, and that settings which could not work are refused before
  anything is created. Each SOAR stack has tests of its own, that it finds the platform by name and
  hands the module what it was given.
- `apps/jira/test` runs the Forge app against stand-ins for Microsoft Entra ID's signing keys and
  for Jira: tokens that must be refused, and each operation.

## Not yet proven in Azure

`just suite` and the rehearsals have run against a deployment: Consumption Logic Apps, ServiceNow,
and a workspace in the Microsoft Defender portal. What each scenario proves is listed with it in
the [root README](../../README.md#proving-it-works). These points are still checked offline only,
each because it needs something that deployment did not have:

- everything about Jira but one thing: Azure's own check accepts the Jira ticket Logic App's
  definition. The sign-in, the Forge app checking a managed identity's token, the issue fields,
  workflow transitions and search, and a closed issue being carried on have run only offline;
- Microsoft's own products, which the rehearsal rules stand in for with alerts Sentinel says are
  its own: the product names real incidents carry, and so whether each route catches its product;
  a data loss prevention or insider risk alert joining an incident that has an ordinary ticket,
  the product name it carries then, and its detail staying off that ticket; a data loss prevention
  alert being named after the policy and rule that matched, and an insider risk alert's
  description holding its indicators; a Microsoft Purview alert's time, link and description
  arriving with it;
- an insider risk incident that Defender XDR shares arriving with no alerts, as Microsoft says it
  does, and so reaching the default responder and not `purview`;
- `skipped`, all of it: an incident left without a ticket, its comment and its row, a second run
  leaving it as it is, and its ticket being raised once it needs one. `just suite --only skipped`
  is written to prove this with an incident labelled `route:skipped`. An incident left for its
  products, and one that gains an alert from a ticketed product, need those products' alerts;
- an entity that arrives on its own being named on the ticket by a run watch started. Watch
  starting its runs, and `sync` naming an alert that arrived late, are proven;
- the Defender portal accepting Logic App Contributor alone for UnifiedActions on Consumption Logic
  Apps, and where its calls to a playbook come from;
- a lease `sync` left on a ledger row when its run failed being taken once it runs out;
- the failure comment being replaced, not repeated, when a run fails twice;
- a table and a data collection rule that already exist taking the `Confidential` column in place;
- the trigger's payload holding every alert of an incident with very many;
- a ticket raised in a destination, with the destination written to the ledger and read back by
  `sync`, and an alert naming one in its rule's `destination` custom property;
- two values of a rule split by a column firing at once, with an alert id each. One value firing
  and resolving is proven: "A Logic App run failed" reached intake with the Logic App's name in
  `data.alertContext.condition.allOf[0].dimensions` and an alert id of its own, its ticket names
  the Logic App, and an hour later, after three evaluations found nothing, the same alert id
  came back resolved, with the time, and was noted on that ticket;
- Azure refusing the ticket identity on a kind of resource other than a Logic App;
- a restricted assignment group or Jira project keeping `purview`'s tickets from everyone else,
  which is the ticket system's access rules, not the module, to prove.

## Cost

Consumption Logic Apps bill for each action that runs, so the cost follows the number of incidents.
With none, what runs is the sweep, a few actions every fifteen minutes, and watch; intake runs
only when it is called. The run logs are billed as data in the Sentinel workspace. The identity,
the connection, the role assignments and the automation rules cost nothing.

Watch is the one that runs whether or not anything happens. Its cost at list prices, in US dollars
as Microsoft publishes them and before any free allowance: US$0.000025 for each built-in action or
trigger that runs, and US$0.000125 for a standard connector's, such as the dispatcher's Microsoft
Sentinel trigger. Check the price for your region and currency.

| What runs | Billed executions | US$ |
| --- | --- | --- |
| One watch run that finds nothing | 9: its timer's trigger and 8 actions | 0.000225 |
| A month of those, every 5 minutes (the default) | 8,760 runs (12 an hour for 730 hours), 78,840 executions | about 1.97 |
| A month of those, every 15 minutes | 2,920 runs, 26,280 executions | about 0.66 |
| One incident sent through once | 68 built-in (1 in watch, 18 in the dispatcher, 49 in `sync` with its trigger) and 1 standard connector | about 0.0018 |
| One incident at the four default offsets | 272 built-in and 4 standard connector | about 0.007, a little more when a note is sent |

Every run's log is billed too, as `AzureDiagnostics` data in the workspace: about 20 events for a
watch run that finds nothing, some 175,000 a month at the default interval. At a kilobyte or two
each that is a few hundred megabytes, which can cost about as much again as the runs, depending on
the workspace's pricing. `ingestion-by-table.kql` in `03-observability` shows the real figure. A
longer `watch.interval_minutes` cuts both.
