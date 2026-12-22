# soar-servicenow-oidc

The whole SOAR, raising its tickets in ServiceNow. `ticket-servicenow` signs in to the instance with
a managed identity: ServiceNow checks the token Microsoft Entra ID issued to the identity and maps
it to a user, and no password, client secret or connection is stored anywhere.

Everything is built by [modules/soar](../../modules/soar/README.md), which has the design in full.
This stack finds what `01-platform` made, by name, in `upstream.tf`, names everything, and hands the
module the ServiceNow settings.

What the stack builds, what it uses from `01-platform`, and where the SIRs go:

![Libre DevOps - SOAR with ServiceNow Diagram](docs/diagrams/export/soar-servicenow-oidc-Overview.svg)

## How it works

An automation rule runs the dispatcher on each new incident, which claims it on the ledger and calls
the responder for its product, and the responder builds the ticket and has `ticket-servicenow` find
or create the SIR:

![Libre DevOps - SOAR with ServiceNow Incident to Ticket Diagram](docs/diagrams/export/soar-servicenow-oidc-Incident-to-ticket.svg)

Each responder takes the products its route names, lowest priority first, and adds its own sections
to the SIR; `responder-default` takes everything else:

![Libre DevOps - SOAR with ServiceNow Responders Diagram](docs/diagrams/export/soar-servicenow-oidc-Responders.svg)

There are seven: `purview` first (Microsoft Purview's data loss prevention and insider risk
alerts), then identity, endpoint, email and cloud, `xdr` last, and the default.
[Routes and responders](../../modules/soar/README.md#routes-and-responders) lists the products each
takes and what it adds. A `purview` SIR is titled "Confidential: " and opens with how to handle it;
give it a table and an assignment group only the people cleared to see it can read, as
[A destination for confidential tickets](../../modules/soar/README.md#a-destination-for-confidential-tickets)
shows.

Not every product needs a SIR. `skipped` names the alert products none is raised for:

```hcl
skipped = {
  products = ["Microsoft Cloud App Security", "Microsoft Defender for Cloud Apps"]
}
```

An incident is left without a SIR only when every one of its alerts comes from a product named
there, and the `skipped` Logic App then says so on the incident and in `SocIncidents_CL`; one alert
from any other product and the incident gets its SIR as usual.
[No ticket, by design](../../modules/soar/README.md#no-ticket-by-design) has the rule in full, and
[Microsoft Defender XDR, component by component](../../modules/soar/README.md#microsoft-defender-xdr-component-by-component)
the name each product's alerts carry.

Once the SIR exists, a change of status, severity or owner, or an alert added to the incident,
reaches it through `sync`, and the sweep drives any incident whose SIR is missing or out of step.
A close ServiceNow will not make (a SIR with an open response task, say) is noted on the SIR once
and asked for again later, and a SIR someone closed while its incident was open is carried on in a
new one, since a closed SIR is final.
[What sync does with a change](../../modules/soar/README.md#what-sync-does-with-a-change) has each
case:

![Libre DevOps - SOAR with ServiceNow Sync and Sweep Diagram](docs/diagrams/export/soar-servicenow-oidc-Sync-and-sweep.svg)

Microsoft Sentinel goes on adding alerts and entities to an incident after the SIR opens, and an
entity arriving on its own starts no automation rule. So `watch`, a timer, sends each new SIR's
incident through the dispatcher again 5, 15, 35 and 75 minutes after the SIR opened, and `sync`
names on the SIR each alert and entity it has not been told of, made safe to read.
[Alerts and entities that arrive later](../../modules/soar/README.md#alerts-and-entities-that-arrive-later)
says how.

## What it needs

[docs/servicenow.md](../../docs/servicenow.md) sets ServiceNow up, in order. Before the first
apply, [prerequisites](prerequisites/README.md), a folder of its own inside this one, makes the app
registration that stands for the instance, once for each environment, applied by someone who may
create app registrations. The stack needs two values:

| Variable | What it is |
| --- | --- |
| `servicenow_instance_url` | The instance, such as `https://example.service-now.com`, with no trailing slash. |
| `servicenow_audience` | What the ticket identity asks Microsoft Entra ID for a token for: `api://<application id>` of that app registration, the prerequisites' `servicenow_audience` output. |

Everything else has a default. The ServiceNow ones (`servicenow_table`, `servicenow_severity_map`,
`servicenow_close_fields` and the rest) are described in `variables.tf` and in the guide; a value
left unset takes the module's own default. So do `responders`, the routes and what each responder
does with its tickets, `skipped`, the products no SIR is raised for, and `ticket_destinations`, the other tables a responder or an intake caller
can raise a SIR in by name, which the module passes to `ticket-servicenow`.

The two timers are set the same way: `sweep`, and `watch`, which runs every 5 minutes and sends an
incident through 5, 15, 35 and 75 minutes after its SIR opened (`interval_minutes` and
`offsets_minutes`). `dispatcher_allowed_caller_ips` and `intake_allowed_caller_ips` narrow the
addresses that may call the dispatcher and intake; empty, the default, leaves each trigger's signed
URL as the gate. `automation_rule_order` places the two automation rules among the workspace's
others: the rule for a new incident takes that number, and the rule for a changed one the next.

`ticket-servicenow` signs in as the ticket identity, which ServiceNow maps to a user, and which is
fenced to Logic Apps in its own region and holds no Azure role:

![Libre DevOps - SOAR with ServiceNow Sign-in Diagram](docs/diagrams/export/soar-servicenow-oidc-Ticket-sign-in.svg)

Microsoft's UnifiedActions service principal, which the Defender portal's newer permission model
for playbooks works through, has to be in the tenant before the first apply. Some tenants have it
already; `just defender-unified-actions` adds it where it is missing, run once by an admin. See
[docs/defender.md](../../docs/defender.md). `defender_unified_actions = false` leaves its role out.

Every role the stack grants, to whom, and at which scope:

![Libre DevOps - SOAR with ServiceNow Permissions Diagram](docs/diagrams/export/soar-servicenow-oidc-Permissions.svg)

## Applying it

After the numbered stacks, with the deploy workflow (`stack` set to `soar` or `all`, and `soar` to
`servicenow-oidc`), or from your own machine:

```sh
just apply prerequisites   # once, first: the app registration
just apply soar            # servicenow-oidc is the SOAR just takes unless told otherwise
```

To take it away, the other way round: `just destroy soar`, then `just destroy prerequisites`.

An environment has one SOAR stack at a time: the SOAR stacks give their resources the same names.

## What it gives back

| Output | What it is |
| --- | --- |
| `ticket_identity_principal_id` | The ticket identity's object id: the value ServiceNow maps to a user. |
| `ticket_identity_client_id`, `ticket_identity_id` | The same identity's client id and resource id. |
| `ticket_identity_assignment_restrictions` | The resource types the identity can be assigned to, as Azure returns them. |
| `workflow_names`, `workflow_ids` | The Logic Apps. |
| `automation_rule_ids` | The rules that run the dispatcher. |
| `resource_group_name`, `resource_group_id` | Where it all is. |

## Diagrams

The pages are draw.io's, in [docs/diagrams/soar-servicenow-oidc.drawio](docs/diagrams/soar-servicenow-oidc.drawio).
Edit the file in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG
with the diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/soar-servicenow-oidc-Overview.svg) | What the stack builds in the SOAR resource group and the workspace, what it uses from `01-platform`, and where the SIRs go. |
| [Incident to ticket](docs/diagrams/export/soar-servicenow-oidc-Incident-to-ticket.svg) | One incident to a SIR, call by call, and what the dispatcher decides. |
| [Responders](docs/diagrams/export/soar-servicenow-oidc-Responders.svg) | Which responder takes which product, in what order, what each adds to the SIR, and which incidents `skipped` takes, raising none. |
| [Sync and sweep](docs/diagrams/export/soar-servicenow-oidc-Sync-and-sweep.svg) | How a change to the incident reaches the SIR, what `sync` tells ServiceNow, and how the two timers send an incident through again: the sweep for what was missed, `watch` for a new SIR. |
| [Ticket sign-in](docs/diagrams/export/soar-servicenow-oidc-Ticket-sign-in.svg) | How `ticket-servicenow` signs in with no secret, what ServiceNow trusts, what fences the identity, and who sets up each part. |
| [Permissions](docs/diagrams/export/soar-servicenow-oidc-Permissions.svg) | Every role assignment the stack makes: who holds it, and at which scope. |
