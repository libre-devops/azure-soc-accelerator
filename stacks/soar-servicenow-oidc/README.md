# soar-servicenow-oidc

The whole SOAR, raising its tickets in ServiceNow. `ticket-servicenow` signs in to the instance with
a managed identity: ServiceNow checks the token Microsoft Entra ID issued to the identity and maps
it to a user, and no password, client secret or connection is stored anywhere.

Everything is built by [modules/soar](../../modules/soar/README.md), which has the design in full.
This stack finds what `01-platform` made, by name, in `upstream.tf`, names everything, and hands the
module the ServiceNow settings.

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
left unset takes the module's own default.

Microsoft's UnifiedActions service principal, which the Defender portal's newer permission model
for playbooks works through, has to be in the tenant before the first apply. Some tenants have it
already; `just defender-unified-actions` adds it where it is missing, run once by an admin. See
[docs/defender.md](../../docs/defender.md). `defender_unified_actions = false` leaves its role out.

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
