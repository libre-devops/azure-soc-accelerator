# The Microsoft Defender portal

Microsoft Sentinel is moving into the Microsoft Defender portal, and after 31 March 2027 it is
there only. The SOAR works the same in either portal: automation rules run the dispatcher as
Microsoft Sentinel's own service principal. The Defender portal adds a newer permission model for
playbooks, which works through a second Microsoft service principal, UnifiedActions. The SOAR
stacks give both their roles. The one thing they cannot do is put UnifiedActions in a tenant that
lacks it. That takes an admin, once per tenant, and this page says how.

How incidents behave once a workspace is in the Defender portal (late updates, missing
descriptions, merged incidents, new ids at onboarding, and what never becomes a ticket) is in the
[SOAR module's README](../modules/soar/README.md#the-microsoft-defender-portal-and-cases).

## What the SOAR stacks grant

| Service principal | Application id | Role | Scope | Why |
| --- | --- | --- | --- | --- |
| Azure Security Insights (Microsoft Sentinel) | `98785600-1bb7-4fb9-b9fa-19afe2c8a360` | Microsoft Sentinel Automation Contributor | the SOAR resource group | Automation rules run the dispatcher as it. |
| UnifiedActions | `58131f34-bef7-4935-999e-0c16b96a1de9` | Logic App Contributor | the SOAR resource group | The Defender portal's newer permission model for playbooks. |

Both belong to Microsoft. Each has the same application id in every tenant and a different object
id in each, so the stacks look them up by application id. Logic App Contributor is the role for
Consumption Logic Apps, the only kind the SOAR stacks build. Logic App Standard would need Website
Contributor as well.

Until UnifiedActions holds its role, the Defender portal marks playbooks with a missing permissions
warning. Its own Update permissions button fails while the service principal is missing from the
tenant.

## Before the first apply: add UnifiedActions, once

The SOAR stacks give UnifiedActions its role, but they never create it: that takes a Microsoft
Entra admin role, which the identity that deploys should not hold. Some tenants have it already,
without anyone there having added it. Where it is missing, the plan stops with:

```text
Microsoft's UnifiedActions service principal (application id 58131f34-bef7-4935-999e-0c16b96a1de9) is not in this tenant. Have an admin run `just defender-unified-actions` once (see docs/defender.md), or set defender_unified_actions = false.
```

Someone who is a Cloud Application Administrator or an Application Administrator in the tenant
signs in to the Azure CLI, and runs the recipe:

```sh
az login --tenant <tenant id>
just defender-unified-actions
```

It looks for the service principal first. If it is there, the recipe says so and changes nothing.
If not, it adds it, the same as `az ad sp create --id 58131f34-bef7-4935-999e-0c16b96a1de9`. It can
be run again at any time. The recipe runs `scripts/defender_unified_actions.sh`, which needs only
bash and the Azure CLI.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| `defender_unified_actions` | `true` | `false` leaves the UnifiedActions role out, and nothing is looked up. |
| `defender_unified_actions_object_id` | looked up | UnifiedActions' object id in this tenant. Given, it is used as it is, with no lookup. |
| `sentinel_automation_principal_object_id` | looked up | The same, for Microsoft Sentinel's own service principal. |

Both lookups read Microsoft Entra ID, which a deploying identity may not be allowed to do: a
service principal with no directory role, for one. Give it both object ids instead. Someone who
can read the directory prints each with `az ad sp show --id <application id> --query id -o tsv`.

## People

People who manage the playbooks in the Defender portal need Logic App Contributor on the SOAR
resource group, and the automation permission of Microsoft Defender's unified role-based access
control.

## Automation rules

The SOAR stacks create their automation rules through the Microsoft Sentinel API, as standard
rules, which run in both portals.

Once one workspace in a tenant is connected to the Defender portal, new workspaces in that tenant
are connected too. An incident created through the API then does not appear in the Defender portal.
It does run automation rules: Microsoft Sentinel provides it, under its own number, and the SOAR
raises its ticket with a link to the Azure portal. `just e2e` and most of `just suite` raise their
incidents that way. An incident a rule or a product raises is provided by Microsoft Defender XDR,
which gives it a number of its own and can merge it with others, so `just rehearse` raises its
incidents from analytics rules to prove that path as well.

## Not yet proven

The SOAR has run in a workspace that is in the Defender portal, with both roles granted. Two
points are still not settled:

- whether Logic App Contributor alone clears the Defender portal's missing permissions warning, on
  a resource group of Consumption Logic Apps;
- where the Defender portal's calls to a playbook come from. That matters to the enterprise tier,
  whose Logic Apps take calls only from what their network lets in. The get-started tier's
  dispatcher takes calls from any address, with its signed address as the gate.

Microsoft's pages:
[Microsoft Sentinel in the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/overview?tabs=defender-portal#microsoft-sentinel-in-the-azure-portal-retirement-timeline),
[moving to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender)
and [automation rules](https://learn.microsoft.com/en-us/azure/sentinel/create-manage-use-automation-rules).
