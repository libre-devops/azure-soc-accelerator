# Testing with real Microsoft Defender alerts

`just suite` and `just rehearse` test the SOAR with incidents the tools create and with alerts that
Microsoft Sentinel reports as its own. They cannot show what an alert from Microsoft Defender XDR or
Microsoft Purview contains, or which product name it has. This page lists how to raise a harmless
alert in each product, how long Microsoft says each step takes, and what to check afterwards.

The steps and times come from Microsoft's documentation, linked in each table. None of them has been
run in this repository's own environment yet.
[Not yet tested in Azure](../modules/soar/README.md#not-yet-tested-in-azure) lists what the results
would settle.

## Prerequisites

| What | Why |
| --- | --- |
| Microsoft 365 E5, or the products on their own | Each product raises alerts only where it is licensed. |
| A deployment that passes `just e2e` | A fault in the SOAR should be found before a product is involved. |
| The workspace connected to the Microsoft Defender portal, or `enable_defender_xdr_connector` in [stacks/02-content](../stacks/02-content/README.md#feature-flags) | Either one brings Defender XDR incidents into the workspace. |
| A Windows device or virtual machine you can onboard | Microsoft Defender for Endpoint raises alerts only for onboarded devices. |
| A test account that is not registered for multifactor authentication | Microsoft's Entra ID Protection simulation needs one. |

A trial licence does not cover everything. Microsoft's unified RBAC page says that unified RBAC for
Microsoft Defender for Office 365 needs Plan 2 licences and that trial licences are not supported.
This matters if you also test [stacks/urbac](../stacks/urbac/README.md).

## Lead times

Start the slowest steps first. The times are Microsoft's own figures.

| Allow | Step | Microsoft's page |
| --- | --- | --- |
| Up to 48 hours | Insider risk analytics results. Analytics is optional | [Get started with insider risk management](https://learn.microsoft.com/en-us/purview/insider-risk-management-configure) |
| Several hours | A user added to an insider risk policy with "Start scoring activity for users" appears. Microsoft gives no figure for the first alert | [Insider risk policies](https://learn.microsoft.com/en-us/purview/insider-risk-management-policies) |
| Up to 3 hours | Alerts after a data loss prevention policy's alert settings are created or changed | [Get started with DLP alerts](https://learn.microsoft.com/en-us/purview/dlp-alerts-get-started) |
| Up to 2 hours | Microsoft Purview solutions appear in the portal after a trial starts | [Microsoft Purview trial](https://learn.microsoft.com/en-us/purview/purview-trial) |
| About 1 hour | A data loss prevention policy takes effect | [Learn about DLP](https://learn.microsoft.com/en-us/purview/dlp-learn-about-dlp) |
| Up to 1 hour | Audit logging takes effect after it is turned on. Insider risk management requires it | [Turn auditing on or off](https://learn.microsoft.com/en-us/purview/audit-log-enable-disable) |
| 1 hour | Insider risk alerts are exported for the data connector, every 60 minutes | [Share insider risk data](https://learn.microsoft.com/en-us/purview/insider-risk-management-settings-share-data) |
| 30 minutes | An insider risk alert reaches the Defender portal | [Investigate insider risk threats in the Defender portal](https://learn.microsoft.com/en-us/defender-xdr/irm-investigate-alerts-defender) |
| Up to 15 minutes | A Microsoft Defender for Cloud Apps activity policy is deployed | [Activity policies](https://learn.microsoft.com/en-us/defender-cloud-apps/user-activity-policies) |
| 10 to 15 minutes | An anonymous IP address sign-in shows in Entra ID Protection | [Simulate risk detections](https://learn.microsoft.com/en-us/entra/id-protection/howto-identity-protection-simulate-risk) |
| About 10 minutes | The Defender for Endpoint detection test raises its alert | [Run a detection test](https://learn.microsoft.com/en-us/defender-endpoint/run-detection-test) |
| Up to 10 minutes | An automation rule runs after an alert changes an incident in the Defender portal | [Move to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender) |
| Up to 5 minutes | A Defender incident appears in Microsoft Sentinel | [Move to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender) |

Some detections cannot be raised in a short test:

| Detection | Why |
| --- | --- |
| Entra ID Protection, unfamiliar sign-in properties | Needs 30 days of sign-in history. |
| Entra ID Protection, atypical travel | Needs a sign-in history of 14 days or 10 logins. |
| Defender for Cloud Apps anomaly detection | Has a learning period of seven days. |
| Microsoft Defender for Identity | Every alert comes from a sensor on a domain controller. Microsoft's own simulation uses an isolated Active Directory domain controller. |

## A harmless alert from each product

| Product | Responder | How to raise an alert | Microsoft's page |
| --- | --- | --- | --- |
| Microsoft Defender for Endpoint | `endpoint` | Onboard a Windows device with the local script, then run Microsoft's detection test command on it. | [Run a detection test](https://learn.microsoft.com/en-us/defender-endpoint/run-detection-test) |
| Microsoft Entra ID Protection | `identity` | Sign in with the Tor Browser as the test account. This raises an anonymous IP address detection. | [Simulate risk detections](https://learn.microsoft.com/en-us/entra/id-protection/howto-identity-protection-simulate-risk) |
| Microsoft Defender for Office 365 | `email` | Report a message as phishing from a mailbox. The default alert policy "Email reported by user as malware or phish" raises an alert. | [Alert policies](https://learn.microsoft.com/en-us/defender-xdr/alert-policies) |
| Microsoft Defender for Cloud Apps | `cloud` | Create an activity policy that matches something you can do yourself, with an alert, then do it. | [Activity policies](https://learn.microsoft.com/en-us/defender-cloud-apps/user-activity-policies) |
| Microsoft Defender for Cloud | `cloud` | Use the sample alerts button on the security alerts page. | [Alert validation](https://learn.microsoft.com/en-us/azure/defender-for-cloud/alert-validation) |
| Microsoft Purview Data Loss Prevention | `purview` | Create a policy that matches test content and has alerts turned on, then share or send that content. Disable the alert tuning rule first (see below). | [Create and deploy a DLP policy](https://learn.microsoft.com/en-us/purview/dlp-create-deploy-policy) |
| Microsoft Purview Insider Risk Management | `purview` | Create a policy, add a test user with "Start scoring activity for users", then do what the policy watches for. | [Insider risk policies](https://learn.microsoft.com/en-us/purview/insider-risk-management-policies) |

Two alert tuning rules that Microsoft creates in the Defender portal affect these tests. Both are
under System, Settings, Microsoft Defender XDR, Alert tuning.

| Rule | Effect on the test |
| --- | --- |
| "Set-As-Behavior - Data Loss Prevention (DLP) Alerts" | A data loss prevention match is recorded as a behaviour and raises no alert, so no incident arrives. Disable the rule to test the `purview` responder with data loss prevention. |
| "Auto-Resolve - Email reported by user as malware or phish" | By its name, it resolves the alert for a reported message. Check what state the incident is in when it reaches the SOAR. |

## What to check

`just incident-trace <number>` shows an incident's Logic App runs, comments and rows, which answers
most of these.

| Check | Expected |
| --- | --- |
| The product name on each real alert. Run the query in [Defender XDR coverage](../modules/soar/README.md#defender-xdr-coverage) | Each name is one its responder's route lists. A name that is not listed goes to the default responder, and the route needs it added. |
| The responder each incident went to | The responder in the table above. |
| The ticket's sections | The product's own sections are filled in from the real alert and its entities, and the Alerts section is last. |
| Alerts and entities that arrive after the ticket | `watch` and `sync` add a note for each one the ticket has not seen, and no note twice. |
| A Microsoft Purview incident | The ticket is confidential and has its handling section. |
| A Microsoft Purview alert joining an incident that has an ordinary ticket | The note names that a confidential alert arrived, with its link, and none of its detail. |
| `skipped` with a product listed in `skipped.products` | An incident with only that product gets no ticket. One that also has, or later gains, an alert from another product gets its ticket. |
| An incident that is already closed when it arrives | No ticket is raised. Its rows end in `skipped`, with the detail "The incident was closed before a ticket was raised". This has run with an incident created closed through the API. |

## Insider risk incidents

There are two ways for an insider risk alert to reach Microsoft Sentinel, and Microsoft documents a
problem with the first.

| Route | Setting | What Microsoft says |
| --- | --- | --- |
| Shared with Defender XDR, then synchronised to Microsoft Sentinel with the other Defender incidents | In Insider Risk Management settings, Data sharing, "Sharing data with other Microsoft security solutions" | "Insider risk management incidents don't contain alerts currently, impacting Microsoft Sentinel users." Microsoft's advice for automation on Microsoft Sentinel incidents is to turn this sharing off. |
| The Microsoft 365 Insider Risk Management data connector | `enable_insider_risk_connector` in [stacks/02-content](../stacks/02-content/README.md#feature-flags), and Export alerts in Insider Risk Management settings, which is disabled by default | Alerts are exported every 60 minutes and arrive in `SecurityAlert`. |

An incident with no alerts has no product name, so the SOAR sends it to the default responder as an
ordinary ticket. Test the first route to see whether that still happens: Microsoft's general page on
the Defender XDR integration says incidents include all their alerts, and the two pages disagree.

The connector brings in alerts, not incidents. An analytics rule has to raise an incident for each
alert:

- Microsoft's Content Hub solution "Microsoft Purview Insider Risk Management" has a scheduled rule
  template for this, "Insider Risk_Microsoft Purview Insider Risk Management Alert Observed". It
  reads `SecurityAlert` every 6 hours for the product name `Microsoft 365 Insider Risk Management`.
  This repository installs neither the solution nor a rule made from the template. Add the
  solution's content id to `content_hub_solutions` to install the template.
- On a workspace in the Defender portal, Microsoft incident creation rules are not supported, so a
  scheduled rule is the only kind that works there.
- An incident from a scheduled rule has the product name `Azure Sentinel`, not the insider risk
  name, so it also needs an automation rule that labels it `route:purview`. The
  [rehearsal rules](../stacks/02-content/README.md#feature-flags) do the same for their incidents.

Connecting the connector needs Security Administrator on the workspace's tenant, and Microsoft 365
E5 or the Compliance or Insider Risk Management add-on.

## Unified RBAC

[stacks/urbac](../stacks/urbac/README.md#first-run-in-a-tenant) has its own first-run steps. Three
points from Microsoft's documentation affect a test:

- Microsoft Sentinel is activated in unified RBAC for each workspace separately. It needs Security
  Administrator in Microsoft Entra ID, and either Owner of the subscription, or User Access
  Administrator with Microsoft Sentinel Contributor on the workspace.
- A unified RBAC role cannot be assigned to a service principal. The stack assigns roles to groups.
- Microsoft's API reference is inconsistent about the permission that creating a role definition
  needs. The stack's identity has `RoleManagement.ReadWrite.Defender`. Make creating one role the
  first step, to find out whether that is enough.

Microsoft's documentation:
[manage unified RBAC](https://learn.microsoft.com/en-us/defender-xdr/manage-rbac) and
[activate workloads](https://learn.microsoft.com/en-us/defender-xdr/activate-defender-rbac).
