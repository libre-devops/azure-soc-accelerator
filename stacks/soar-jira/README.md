# soar-jira

The whole SOAR, raising its tickets in Jira Cloud. Jira has no way to trust a managed identity
itself, so `ticket-jira` calls the small Forge app in [apps/jira](../../apps/jira/README.md), which
checks the token Microsoft Entra ID issued to the ticket identity and then works in Jira as itself.
No secret is stored on either side.

Everything is built by [modules/soar](../../modules/soar/README.md), which has the design in full.
This stack finds what `01-platform` made, by name, in `upstream.tf`, names everything, and hands the
module the Jira settings.

## What it needs

[docs/jira.md](../../docs/jira.md) sets the app and the site up, in order. The stack needs three
values from it:

| Variable | What it is |
| --- | --- |
| `jira_web_trigger_url` | The web trigger of the Forge app, as `forge webtrigger create` prints it. |
| `jira_audience` | What the ticket identity asks Microsoft Entra ID for a token for: `api://<application id>` of the app registration that stands for the app. |
| `jira_project` | The key of the project issues are raised in, such as `SOC`. |

Everything else has a default. The Jira ones (`jira_issue_type`, `jira_priority_map`, `jira_labels`,
the statuses and the resolution) are described in `variables.tf` and in the guide; a value left
unset takes the module's own default.

Microsoft's UnifiedActions service principal, which the Defender portal's newer permission model
for playbooks works through, has to be in the tenant before the first apply. Some tenants have it
already; `just defender-unified-actions` adds it where it is missing, run once by an admin. See
[docs/defender.md](../../docs/defender.md). `defender_unified_actions = false` leaves its role out.

## Applying it

After the numbered stacks, with the deploy workflow (`stack` set to `soar` or `all`, and `soar` to
`jira`), or from your own machine:

```sh
just soar=jira apply soar
```

An environment has one SOAR stack at a time: the SOAR stacks give their resources the same names.

## What it gives back

| Output | What it is |
| --- | --- |
| `ticket_identity_principal_id` | The ticket identity's object id: the value the Forge app is told to answer (`ENTRA_ALLOWED_OBJECT_IDS`). |
| `ticket_identity_client_id`, `ticket_identity_id` | The same identity's client id and resource id. |
| `ticket_identity_assignment_restrictions` | The resource types the identity can be assigned to, as Azure returns them. |
| `workflow_names`, `workflow_ids` | The Logic Apps. |
| `automation_rule_ids` | The rules that run the dispatcher. |
| `resource_group_name`, `resource_group_id` | Where it all is. |
