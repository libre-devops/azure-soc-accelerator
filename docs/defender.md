# Microsoft Defender portal

Microsoft Sentinel is moving into the Microsoft Defender portal, and after 31 March 2027 it is
available only there. The SOAR works the same way in either portal, because automation rules run the
dispatcher as Microsoft Sentinel's own service principal. The Defender portal adds a newer
permission model for playbooks, which uses a second Microsoft service principal, UnifiedActions. The
SOAR stacks grant both service principals their roles. They cannot create UnifiedActions in a tenant
that does not have it. An admin does that once per tenant, and this page explains how.

The [SOAR module's README](../modules/soar/README.md#defender-portal-and-cases)
covers how incidents behave once a workspace is in the Defender portal: late updates, missing
descriptions, merged incidents, new ids at onboarding, and what never becomes a ticket.

## Primary workspace

A tenant has one primary workspace in the Defender portal. Every other connected workspace is
secondary. Microsoft sends Defender XDR incidents and alerts to the primary workspace only, so a
SOAR deployed to a secondary workspace receives none of them. Its automation rules still run for
the incidents that workspace's own analytics rules raise.

| Question | What Microsoft's documentation says |
| --- | --- |
| Which workspace is primary | The only workspace, if the tenant has one when Microsoft Sentinel is onboarded to the Defender portal. Otherwise the one selected at onboarding. |
| Where to check or change it | In the Defender portal: System, Settings, Microsoft Sentinel, Workspaces. Select the workspace, then "Set as primary". |
| Who can change it | Security Administrator in Microsoft Entra ID, with either Owner of the subscription, or User Access Administrator and Microsoft Sentinel Contributor. |
| What a change does | The Defender XDR connector is connected to the new primary workspace and disconnected from the old one. |
| Which role a new workspace gets when the tenant already has a connected workspace | Not stated. Check after the first apply. |

Check this before testing with alerts from a Defender product. A workspace that is not the primary
shows no error: the incidents do not arrive.

Microsoft's documentation does not say what happens when the primary workspace is deleted. A
moderator's answer on Microsoft Q&A,
[Unable to connect Microsoft Sentinel workspace to Defender portal as Primary workspace](https://learn.microsoft.com/en-in/answers/questions/5894185/unable-to-connect-microsoft-sentinel-workspace-to),
reports that the Defender portal can keep a reference to a workspace that was deleted or recreated,
that the reference stops a new workspace from connecting, and that no documented command clears it.
This repository's environment has not tested what `just destroy` leaves behind when the workspace
is the primary.

Microsoft's documentation:
[multiple workspaces in the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/workspaces-defender-portal)
and
[connect Microsoft Sentinel to the Defender portal](https://learn.microsoft.com/en-us/unified-secops/microsoft-sentinel-onboard).

## Role assignments

| Service principal | Application id | Role | Scope | Why |
| --- | --- | --- | --- | --- |
| Azure Security Insights (Microsoft Sentinel) | `98785600-1bb7-4fb9-b9fa-19afe2c8a360` | Microsoft Sentinel Automation Contributor | The SOAR resource group | Automation rules run the dispatcher as this service principal. |
| UnifiedActions | `58131f34-bef7-4935-999e-0c16b96a1de9` | Logic App Contributor | The SOAR resource group | Used by the Defender portal's newer permission model for playbooks. |

Both service principals belong to Microsoft. Each has the same application id in every tenant and a
different object id in each, so the stacks look them up by application id. Logic App Contributor is
the role for Consumption Logic Apps, the only kind the SOAR stacks build. Logic App Standard would
also need Website Contributor.

Until UnifiedActions has its role, the Defender portal shows a missing permissions warning on
playbooks. The portal's Update permissions button fails while the service principal is missing from
the tenant.

## Prerequisite: create the UnifiedActions service principal

The SOAR stacks grant UnifiedActions its role but do not create the service principal. Creating it
requires a Microsoft Entra admin role, which the deploying identity should not have. Some tenants
already have it, without anyone in the tenant having added it. If it is missing, the plan fails
with:

```text
Microsoft's UnifiedActions service principal (application id 58131f34-bef7-4935-999e-0c16b96a1de9) is not in this tenant. Have an admin run `just defender-unified-actions` once (see docs/defender.md), or set defender_unified_actions = false.
```

A Cloud Application Administrator or an Application Administrator in the tenant signs in to the
Azure CLI and runs the recipe:

```sh
az login --tenant <tenant id>
just defender-unified-actions
```

The recipe first checks whether the service principal exists. If it does, the recipe reports that
and makes no change. If it does not, the recipe creates it, which is equivalent to
`az ad sp create --id 58131f34-bef7-4935-999e-0c16b96a1de9`. It is safe to run again at any time.
The recipe runs `scripts/defender_unified_actions.sh`, which needs only bash and the Azure CLI.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| `defender_unified_actions` | `true` | Set to `false` to skip the UnifiedActions role assignment. No lookup is made. |
| `defender_unified_actions_object_id` | looked up | UnifiedActions' object id in this tenant. If set, it is used as given, with no lookup. |
| `sentinel_automation_principal_object_id` | looked up | The same, for Microsoft Sentinel's own service principal. |

Both lookups read Microsoft Entra ID. A deploying identity may not have permission to do that, for
example a service principal with no directory role. In that case, set both object ids instead.
Someone who can read the directory can get each one with
`az ad sp show --id <application id> --query id -o tsv`.

## Permissions for SOC staff

Anyone who manages the playbooks in the Defender portal needs Logic App Contributor on the SOAR
resource group and the automation permission in Microsoft Defender's unified role-based access
control.

## Automation rules

The SOAR stacks create their automation rules through the Microsoft Sentinel API as standard rules,
which run in both portals.

Once one workspace in a tenant is connected to the Defender portal, new workspaces in that tenant
are connected as well. An incident created through the API then does not appear in the Defender
portal, but it still runs automation rules. Its provider is Microsoft Sentinel, which gives it its
own number, and the SOAR raises its ticket with a link to the Azure portal. `just e2e` and most of
`just suite` raise their incidents this way. An incident raised by a rule or a product is provided
by Microsoft Defender XDR, which gives it a separate number and can merge it with other incidents.
`just rehearse` raises its incidents from analytics rules so that this path is tested as well.

## Not yet tested

The SOAR has run in a workspace that is in the Defender portal, with both roles granted. Two points
are still open:

- Whether Logic App Contributor on its own clears the Defender portal's missing permissions warning
  on a resource group of Consumption Logic Apps.
- Where the Defender portal's calls to a playbook come from. This matters for the enterprise tier,
  whose Logic Apps accept calls only from sources their network allows. The get-started tier's
  dispatcher accepts calls from any address and relies on its signed address for access control.

Microsoft's documentation:
[Microsoft Sentinel in the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/overview?tabs=defender-portal#microsoft-sentinel-in-the-azure-portal-retirement-timeline),
[moving to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender)
and [automation rules](https://learn.microsoft.com/en-us/azure/sentinel/create-manage-use-automation-rules).
