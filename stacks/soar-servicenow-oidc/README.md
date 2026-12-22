# soar-servicenow-oidc

The complete SOAR, with ServiceNow as the ticket system. `ticket-servicenow` signs in to the
instance with a managed identity. ServiceNow validates the token Microsoft Entra ID issued to that
identity and maps it to a user, so no password, client secret or connection is stored.

[modules/soar](../../modules/soar/README.md) builds everything and documents the full design. This
stack looks up what `01-platform` created, by name, in `upstream.tf`. It sets the resource names
and passes the ServiceNow settings to the module.

What the stack builds, what it uses from `01-platform`, and where the SIRs go:

![Libre DevOps - SOAR with ServiceNow Diagram](docs/diagrams/export/soar-servicenow-oidc-Overview.svg)

## How it works

An automation rule runs the dispatcher on each new incident. The dispatcher claims the incident on
the ledger and calls the responder for its product. The responder builds the ticket and calls
`ticket-servicenow`, which finds or creates the SIR:

![Libre DevOps - SOAR with ServiceNow Incident to Ticket Diagram](docs/diagrams/export/soar-servicenow-oidc-Incident-to-ticket.svg)

Routes are checked lowest priority first. Each responder handles the products on its route and adds
its own sections to the SIR. `responder-default` handles everything else:

![Libre DevOps - SOAR with ServiceNow Responders Diagram](docs/diagrams/export/soar-servicenow-oidc-Responders.svg)

There are seven responders. `purview` is checked first (Microsoft Purview's data loss prevention and
insider risk alerts), then identity, endpoint, email and cloud, and `xdr` last. The seventh is the
default. [Routes and responders](../../modules/soar/README.md#routes-and-responders) lists each
responder's products and what it adds. A `purview` SIR is titled "Confidential: " and starts with
handling instructions. Send these SIRs to a table and an assignment group that only authorised staff
can read, as
[Destination for confidential tickets](../../modules/soar/README.md#destination-for-confidential-tickets)
shows.

Not every product needs a SIR. `skipped` lists the alert products that no SIR is raised for:

```hcl
skipped = {
  products = ["Microsoft Cloud App Security", "Microsoft Defender for Cloud Apps"]
}
```

An incident is skipped only when every one of its alerts comes from a product in that list. The
`skipped` Logic App then records that on the incident and in `SocIncidents_CL`. If even one alert
comes from another product, the incident gets its SIR as usual.
[Skipped incidents](../../modules/soar/README.md#skipped-incidents) has the full rule, and
[Defender XDR coverage](../../modules/soar/README.md#defender-xdr-coverage)
lists the product name on each product's alerts.

Once the SIR exists, `sync` applies later changes to it: a change of status, severity or owner, or
an alert added to the incident. The sweep picks up any incident whose SIR is missing or out of sync.
If ServiceNow rejects a close (a SIR with an open response task, for example), the refusal is noted
on the SIR once and the close is retried later. If someone closes a SIR while its incident is still
open, the incident continues in a new SIR, because a closed SIR is final.
[How sync handles a change](../../modules/soar/README.md#how-sync-handles-a-change) covers
each case:

![Libre DevOps - SOAR with ServiceNow Sync and Sweep Diagram](docs/diagrams/export/soar-servicenow-oidc-Sync-and-sweep.svg)

Microsoft Sentinel keeps adding alerts and entities to an incident after the SIR opens, and an
entity that arrives on its own does not trigger an automation rule. The `watch` timer therefore
re-runs each new SIR's incident through the dispatcher 5, 15, 35 and 75 minutes after the SIR
opened. `sync` then adds to the SIR each alert and entity that is not on it yet, in a form that is
safe to read.
[Late alerts and entities](../../modules/soar/README.md#late-alerts-and-entities)
explains how.

## Requirements

[docs/servicenow.md](../../docs/servicenow.md) covers the ServiceNow setup, in order. Before the
first apply, apply [prerequisites](prerequisites/README.md), a separate folder inside this stack. It
creates the app registration that represents the instance. Someone who can create app registrations
applies it once for each environment. The stack has two required variables:

| Variable | What it is |
| --- | --- |
| `servicenow_instance_url` | The instance URL, such as `https://example.service-now.com`, with no trailing slash. |
| `servicenow_audience` | The audience the ticket identity requests a Microsoft Entra ID token for: `api://<application id>` of that app registration. It is the prerequisites' `servicenow_audience` output. |

Every other variable has a default. The ServiceNow variables (`servicenow_table`,
`servicenow_severity_map`, `servicenow_close_fields` and the rest) are described in `variables.tf`
and in the guide. A variable left unset uses the module's default. The same applies to these:

- `responders` sets the routes and what each responder does with its tickets.
- `skipped` lists the products no SIR is raised for.
- `ticket_destinations` lists the other tables a responder or an intake caller can raise a SIR in,
  by name. The module passes it to `ticket-servicenow`.

The two timers, `sweep` and `watch`, are configured the same way. `watch` runs every 5 minutes and
re-runs an incident 5, 15, 35 and 75 minutes after its SIR opened (`interval_minutes` and
`offsets_minutes`). `dispatcher_allowed_caller_ips` and `intake_allowed_caller_ips` restrict the
addresses that can call the dispatcher and intake. Both are empty by default, which leaves each
trigger's signed URL as the access control. `automation_rule_order` sets the position of the two
automation rules among the workspace's other rules. The rule for a new incident uses that number,
and the rule for a changed incident uses the next one.

`ticket-servicenow` signs in as the ticket identity, which ServiceNow maps to a user. The identity
is restricted to Logic Apps in its own region and has no Azure role:

![Libre DevOps - SOAR with ServiceNow Sign-in Diagram](docs/diagrams/export/soar-servicenow-oidc-Ticket-sign-in.svg)

Microsoft's UnifiedActions service principal must be in the tenant before the first apply. The
Defender portal's newer permission model for playbooks works through it. Some tenants already have
it. Otherwise an admin adds it once with `just defender-unified-actions`. See
[docs/defender.md](../../docs/defender.md). `defender_unified_actions = false` leaves its role out.

Every role the stack grants, who receives it, and at which scope:

![Libre DevOps - SOAR with ServiceNow Permissions Diagram](docs/diagrams/export/soar-servicenow-oidc-Permissions.svg)

## Deployment

Apply it after the numbered stacks, either with the deploy workflow (`stack` set to `soar` or `all`,
and `soar` set to `servicenow-oidc`) or from your own machine:

```sh
just apply prerequisites   # run once, first: creates the app registration
just apply soar            # servicenow-oidc is the default SOAR
```

To tear it down, reverse the order: `just destroy soar`, then `just destroy prerequisites`.

An environment can have only one SOAR stack at a time, because the SOAR stacks give their resources
the same names.

## Outputs

| Output | What it is |
| --- | --- |
| `ticket_identity_principal_id` | The ticket identity's object id. ServiceNow maps this value to a user. |
| `ticket_identity_client_id`, `ticket_identity_id` | The same identity's client id and resource id. |
| `ticket_identity_assignment_restrictions` | The resource types the identity can be assigned to, as Azure returns them. |
| `workflow_names`, `workflow_ids` | The Logic Apps. |
| `automation_rule_ids` | The automation rules that run the dispatcher. |
| `resource_group_name`, `resource_group_id` | The SOAR resource group. |

## Diagrams

The diagrams are draw.io pages in [docs/diagrams/soar-servicenow-oidc.drawio](docs/diagrams/soar-servicenow-oidc.drawio).
Edit the file in draw.io, then run `just diagrams` to export each page to `docs/diagrams/export` as
an SVG with the diagram embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/soar-servicenow-oidc-Overview.svg) | What the stack builds in the SOAR resource group and the workspace, what it uses from `01-platform`, and where the SIRs go. |
| [Incident to ticket](docs/diagrams/export/soar-servicenow-oidc-Incident-to-ticket.svg) | How one incident becomes a SIR, call by call, and what the dispatcher decides. |
| [Responders](docs/diagrams/export/soar-servicenow-oidc-Responders.svg) | Which responder handles which product, in what order, what each adds to the SIR, and which incidents go to `skipped`, which raises no SIR. |
| [Sync and sweep](docs/diagrams/export/soar-servicenow-oidc-Sync-and-sweep.svg) | How a change to the incident reaches the SIR, what `sync` sends to ServiceNow, and how the two timers re-run an incident. The sweep covers anything that was missed, and `watch` covers a new SIR. |
| [Ticket sign-in](docs/diagrams/export/soar-servicenow-oidc-Ticket-sign-in.svg) | How `ticket-servicenow` signs in with no secret, what ServiceNow trusts, how the identity is restricted, and who sets up each part. |
| [Permissions](docs/diagrams/export/soar-servicenow-oidc-Permissions.svg) | Every role assignment the stack creates, with its principal and scope. |
