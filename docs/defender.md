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
Seen once in this repository's environment, on 23 December 2026: the primary workspace was
destroyed, which purges it, and a workspace built afterwards was shown as connected in the Defender
portal and made the primary one there about 25 minutes later, with no support request. Defender's
incidents arrived in it from the first alert after that.

Microsoft's documentation:
[multiple workspaces in the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/workspaces-defender-portal)
and
[connect Microsoft Sentinel to the Defender portal](https://learn.microsoft.com/en-us/unified-secops/microsoft-sentinel-onboard).

## UEBA and the behaviours layer

Turn on user and entity behaviour analytics (UEBA) in every deployment. Turn on the behaviours layer
as well when the workspace receives one of the data sources it supports. Both give analysts and
rules more to correlate on. Neither is on after a deployment: they are settings in the Defender
portal, and no libre-devops module exposes them yet.

| | UEBA | Behaviours layer |
| --- | --- | --- |
| What it does | Builds a behavioural profile for each user, host, IP address and application, and detects activity that departs from it. | Summarises raw logs into behaviour records that say who did what to whom. |
| Why turn it on | An analyst can pull every anomaly for the users in an incident from the incident graph. Microsoft's advice is to use it in "workbooks, incident workflows, and hunting queries". | Microsoft: behaviours "can be attached to an incident or queried on demand", and "enable new correlation possibilities". |
| Data sources | Sign-in logs, audit logs, Azure Activity and security events. In the Defender portal also managed identity and service principal sign-in logs, device logon events, AWS CloudTrail, Amazon GuardDuty, Okta, GCP audit logs, and `CommonSecurityLog` from Check Point, Fortinet and Zscaler. | `CommonSecurityLog` from CyberArk Vault, Palo Alto Threats and Fortinet, AWS CloudTrail and GCP audit logs. At least one must already send logs to the workspace's analytics tier. |
| Tables | `BehaviorAnalytics`, `IdentityInfo`, `UserPeerAnalytics`, `Anomalies` | `SentinelBehaviorInfo`, `SentinelBehaviorEntities` |
| Cost | No licence and no charge for the feature. The tables are billed as ordinary ingestion. | Each behaviour record is billed as ordinary ingestion. |
| Who can turn it on | Security Administrator in Microsoft Entra ID, with Microsoft Sentinel Contributor on the workspace and Log Analytics Contributor on its resource group. The workspace must have no resource lock. | Security Administrator in Microsoft Entra ID, with Microsoft Sentinel Contributor on the workspace. |

To turn on UEBA, in the Defender portal:

1. Open System, Settings, Microsoft Sentinel, and select the UEBA tab.
2. Turn on "Turn on UEBA feature".
3. Select the directory services: Microsoft Entra ID, and Active Directory if the tenant has
   Microsoft Defender for Identity with its sensor on a domain controller.
4. Select "Connect all data sources", or select the ones you want, then select "Connect".
5. Open Settings, Microsoft Sentinel, SIEM workspaces, select the workspace, select Anomalies and
   check that "Detect Anomalies" is on. In a workspace deployed from this repository the setting
   was already on.

To turn on the behaviours layer, open Settings, Microsoft Sentinel, UEBA, select "New! Behaviors
layer", turn on "Enable Behaviors layer", select the data sources and select "Connect". Microsoft
says to wait 15 to 30 minutes before expecting behaviour records.

What a deployment of this repository gives each of them:

| Data source | Sent to the workspace by this repository | Used by |
| --- | --- | --- |
| Azure Activity | Yes, by `02-content` (`enable_activity_log`, on by default) | UEBA |
| Microsoft Entra ID sign-in and audit logs | No. They need a diagnostic setting on the tenant, which no stack creates. | UEBA |
| Security events | No. The repository deploys no Windows servers. | UEBA |
| Firewall, AWS and GCP logs | No | UEBA and the behaviours layer |

So after a deployment UEBA has Azure Activity to work with, and the behaviours layer has nothing
until one of its data sources is connected. To give UEBA sign-in and audit logs, add a diagnostic
setting on the tenant that sends them to the workspace.

UEBA and the behaviours layer write to tables. The Logic Apps in this repository act on incidents,
so turning either on changes nothing in the SOAR.

Microsoft's documentation:
[enable UEBA](https://learn.microsoft.com/en-us/azure/sentinel/enable-entity-behavior-analytics),
[advanced threat detection with UEBA](https://learn.microsoft.com/en-us/azure/sentinel/identify-threats-with-entity-behavior-analytics)
and [the UEBA behaviours layer](https://learn.microsoft.com/en-us/azure/sentinel/entity-behaviors-layer).

## Role assignments

| Service principal | Application id | Role | Scope | Why |
| --- | --- | --- | --- | --- |
| Azure Security Insights (Microsoft Sentinel) | `98785600-1bb7-4fb9-b9fa-19afe2c8a360` | Microsoft Sentinel Automation Contributor | The SOAR resource group | Automation rules run the dispatcher as this service principal. |
| UnifiedActions | `58131f34-bef7-4935-999e-0c16b96a1de9` | Logic App Contributor | The SOAR resource group | Used by the Defender portal's newer permission model for playbooks. |

Both service principals belong to Microsoft. Each has the same application id in every tenant and a
different object id in each, so the stacks look them up by application id. Logic App Contributor is
the role for Consumption Logic Apps. The enterprise tier's stack grants the same role, and which
role the Defender portal needs on Logic App Standard apps is not known until that tier's first live
run ([docs/enterprise-tier.md](enterprise-tier.md#open-questions), question 4).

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

The SOAR has run in a workspace that is in the Defender portal, with both roles granted. Three
points are still open:

- Whether Logic App Contributor on its own clears the Defender portal's missing permissions warning
  on a resource group of Consumption Logic Apps.
- Where the Defender portal's calls to a playbook come from, when a person runs one by hand from
  an incident there. An automation rule's calls are answered: on the enterprise tier, whose
  dispatcher allows only the `AzureSentinel` service tag, every call was allowed, for incidents
  Defender made as for those Sentinel made
  ([results](defender-testing.md#enterprise-tier-in-a-defender-portal-workspace-24-december-2026)).
- Whether turning on UEBA creates anything outside the workspace's resource group, such as a
  diagnostic setting on the tenant, and what `just destroy` leaves behind when UEBA is on.

Microsoft's documentation:
[Microsoft Sentinel in the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/overview?tabs=defender-portal#microsoft-sentinel-in-the-azure-portal-retirement-timeline),
[moving to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender)
and [automation rules](https://learn.microsoft.com/en-us/azure/sentinel/create-manage-use-automation-rules).
