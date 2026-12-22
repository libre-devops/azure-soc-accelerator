# soar-jira

The complete SOAR, with Jira Cloud as the ticket system. Jira cannot trust a managed identity
directly, so `ticket-jira` calls the small Forge app in [apps/jira](../../apps/jira/README.md). The
app validates the token Microsoft Entra ID issued to the ticket identity and then works in Jira as
itself. Neither side stores a secret.

[modules/soar](../../modules/soar/README.md) builds everything and documents the full design. This
stack looks up what `01-platform` created, by name, in `upstream.tf`. It sets the resource names
and passes the Jira settings to the module.

What the stack builds, what it uses from `01-platform`, and where the issues go:

![Libre DevOps - SOAR with Jira Diagram](docs/diagrams/export/soar-jira-Overview.svg)

## How it works

An automation rule runs the dispatcher on each new incident. The dispatcher claims the incident on
the ledger and calls the responder for its product. The responder builds the ticket and calls
`ticket-jira`, which finds or creates the issue through the Forge app:

![Libre DevOps - SOAR with Jira Incident to Ticket Diagram](docs/diagrams/export/soar-jira-Incident-to-ticket.svg)

Routes are checked lowest priority first. Each responder handles the products on its route and adds
its own sections to the issue. `responder-default` handles everything else:

![Libre DevOps - SOAR with Jira Responders Diagram](docs/diagrams/export/soar-jira-Responders.svg)

There are seven responders. `purview` is checked first (Microsoft Purview's data loss prevention and
insider risk alerts), then identity, endpoint, email and cloud, and `xdr` last. The seventh is the
default. [Routes and responders](../../modules/soar/README.md#routes-and-responders) lists each
responder's products and what it adds. A `purview` issue is titled "Confidential: " and starts with
handling instructions. Send these issues to a project that only authorised staff can browse, as
[Destination for confidential tickets](../../modules/soar/README.md#destination-for-confidential-tickets)
shows.

Not every product needs an issue. `skipped` lists the alert products that no issue is raised for:

```hcl
skipped = {
  products = ["Microsoft Cloud App Security", "Microsoft Defender for Cloud Apps"]
}
```

An incident is skipped only when every one of its alerts comes from a product in that list. The
`skipped` Logic App then records that on the incident and in `SocIncidents_CL`. If even one alert
comes from another product, the incident gets its issue as usual.
[Skipped incidents](../../modules/soar/README.md#skipped-incidents) has the full rule, and
[Defender XDR coverage](../../modules/soar/README.md#defender-xdr-coverage)
lists the product name on each product's alerts.

Once the issue exists, `sync` applies later changes to it: a change of status, severity or owner, or
an alert added to the incident. The sweep picks up any incident whose issue is missing or out of
sync. If the Jira workflow rejects a close, the refusal is noted on the issue once and the close is
retried later. If someone closes an issue while its incident is still open, the issue is reopened.
Where the Jira workflow offers no way back, the incident continues in a new issue.
[How sync handles a change](../../modules/soar/README.md#how-sync-handles-a-change) covers
each case:

![Libre DevOps - SOAR with Jira Sync and Sweep Diagram](docs/diagrams/export/soar-jira-Sync-and-sweep.svg)

Microsoft Sentinel keeps adding alerts and entities to an incident after the issue opens, and an
entity that arrives on its own does not trigger an automation rule. The `watch` timer therefore
re-runs each new issue's incident through the dispatcher 5, 15, 35 and 75 minutes after the issue
opened. `sync` then adds to the issue each alert and entity that is not on it yet, in a form that is
safe to read.
[Late alerts and entities](../../modules/soar/README.md#late-alerts-and-entities)
explains how.

## Requirements

[docs/jira.md](../../docs/jira.md) covers the setup of the app and the site, in order. Before the
first apply, apply [prerequisites](prerequisites/README.md), a separate folder inside this stack. It
creates the app registration that the Forge app accepts tokens for. The stack has three required
variables:

| Variable | What it is |
| --- | --- |
| `jira_web_trigger_url` | The Forge app's web trigger URL, as `forge webtrigger create` prints it. |
| `jira_audience` | The audience the ticket identity requests a Microsoft Entra ID token for: `api://<application id>` of that app registration. It is the prerequisites' `jira_audience` output. |
| `jira_project` | The key of the project issues are raised in, such as `SOC`. |

Every other variable has a default. The Jira variables (`jira_issue_type`, `jira_priority_map`,
`jira_labels`, the statuses and the resolution) are described in `variables.tf` and in the guide. A
variable left unset uses the module's default. The same applies to these:

- `responders` sets the routes and what each responder does with its tickets.
- `skipped` lists the products no issue is raised for.
- `ticket_destinations` lists the other projects a responder or an intake caller can raise an issue
  in, by name. The module passes it to `ticket-jira`.

The two timers, `sweep` and `watch`, are configured the same way. `watch` runs every 5 minutes and
re-runs an incident 5, 15, 35 and 75 minutes after its issue opened (`interval_minutes` and
`offsets_minutes`). `dispatcher_allowed_caller_ips` and `intake_allowed_caller_ips` restrict the
addresses that can call the dispatcher and intake. Both are empty by default, which leaves each
trigger's signed URL as the access control. `automation_rule_order` sets the position of the two
automation rules among the workspace's other rules. The rule for a new incident uses that number,
and the rule for a changed incident uses the next one.

`ticket-jira` signs in to the Forge app as the ticket identity. The identity is restricted to
Logic Apps in its own region and has no Azure role:

![Libre DevOps - SOAR with Jira Sign-in Diagram](docs/diagrams/export/soar-jira-Ticket-sign-in.svg)

Microsoft's UnifiedActions service principal must be in the tenant before the first apply. The
Defender portal's newer permission model for playbooks works through it. Some tenants already have
it. Otherwise an admin adds it once with `just defender-unified-actions`. See
[docs/defender.md](../../docs/defender.md). `defender_unified_actions = false` leaves its role out.

Every role the stack grants, who receives it, and at which scope:

![Libre DevOps - SOAR with Jira Permissions Diagram](docs/diagrams/export/soar-jira-Permissions.svg)

## Deployment

Apply it after the numbered stacks, either with the deploy workflow (`stack` set to `soar` or `all`,
and `soar` set to `jira`) or from your own machine:

```sh
just soar=jira apply prerequisites   # run once, first: creates the app registration
just soar=jira apply soar
```

An environment can have only one SOAR stack at a time, because the SOAR stacks give their resources
the same names. To tear it down, reverse the order: `just soar=jira destroy soar`, then
`just soar=jira destroy prerequisites`.

## Outputs

| Output | What it is |
| --- | --- |
| `ticket_identity_principal_id` | The ticket identity's object id. Set it in the Forge app's `ENTRA_ALLOWED_OBJECT_IDS` so that the app accepts its calls. |
| `ticket_identity_client_id`, `ticket_identity_id` | The same identity's client id and resource id. |
| `ticket_identity_assignment_restrictions` | The resource types the identity can be assigned to, as Azure returns them. |
| `workflow_names`, `workflow_ids` | The Logic Apps. |
| `automation_rule_ids` | The automation rules that run the dispatcher. |
| `resource_group_name`, `resource_group_id` | The SOAR resource group. |

## Diagrams

The diagrams are draw.io pages in [docs/diagrams/soar-jira.drawio](docs/diagrams/soar-jira.drawio).
Edit the file in draw.io, then run `just diagrams` to export each page to `docs/diagrams/export` as
an SVG with the diagram embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/soar-jira-Overview.svg) | What the stack builds in the SOAR resource group and the workspace, what it uses from `01-platform`, and where the issues go. |
| [Incident to ticket](docs/diagrams/export/soar-jira-Incident-to-ticket.svg) | How one incident becomes a Jira issue, call by call, and what the dispatcher decides. |
| [Responders](docs/diagrams/export/soar-jira-Responders.svg) | Which responder handles which product, in what order, what each adds to the issue, and which incidents go to `skipped`, which raises no issue. |
| [Sync and sweep](docs/diagrams/export/soar-jira-Sync-and-sweep.svg) | How a change to the incident reaches the issue, what `sync` sends to Jira, and how the two timers re-run an incident. The sweep covers anything that was missed, and `watch` covers a new issue. |
| [Ticket sign-in](docs/diagrams/export/soar-jira-Ticket-sign-in.svg) | How `ticket-jira` signs in to the Forge app with no secret, what the app checks, how the identity is restricted, and who sets up each part. |
| [Permissions](docs/diagrams/export/soar-jira-Permissions.svg) | Every role assignment the stack creates, with its principal and scope. |
