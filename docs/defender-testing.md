# Testing with real Microsoft Defender alerts

`just suite` and `just rehearse` test the SOAR with incidents the tools create and with alerts that
Microsoft Sentinel reports as its own. They cannot show what an alert from Microsoft Defender XDR or
Microsoft Purview contains, or which product name it has. This page lists how to raise a harmless
alert in each product, how long Microsoft says each step takes, and what to check afterwards.

The steps and times come from Microsoft's documentation, linked in each table. The Microsoft Defender
for Endpoint test has been run in this repository's own environment: see [Results](#results). The
others have not.
[Not yet tested in Azure](../modules/soar/README.md#not-yet-tested-in-azure) lists what the results
would settle.

## Prerequisites

| What | Why |
| --- | --- |
| Microsoft 365 E5, or the products on their own | Each product raises alerts only where it is licensed. |
| A deployment that passes `just e2e` | A fault in the SOAR should be found before a product is involved. |
| The workspace connected to the Microsoft Defender portal as the tenant's [primary workspace](defender.md#primary-workspace), or `enable_defender_xdr_connector` in [stacks/02-content](../stacks/02-content/README.md#feature-flags) | Either one brings Defender XDR incidents into the workspace. In the Defender portal, only the primary workspace receives them. |
| A device running Windows 10 or Windows 11 that you can onboard | Microsoft Defender for Endpoint raises alerts only for onboarded devices. |
| A licensed user with an Exchange Online mailbox | The Defender for Office 365 test reports a message from it. It can be your own account. |
| A test account that is not registered for multifactor authentication | Microsoft's Entra ID Protection simulation needs one. |

Two licensing points affect a test:

- Microsoft 365 E5 does not license servers. Microsoft's
  [requirements page](https://learn.microsoft.com/en-us/defender-endpoint/minimum-requirements) says
  "Defender for Endpoint Plan 1 and Plan 2 don't include server licenses". A Windows Server or Linux
  server needs Microsoft Defender for Servers or a Defender for Endpoint server licence as well.
- A trial licence does not cover everything. Microsoft's unified RBAC page says that unified RBAC
  for Microsoft Defender for Office 365 needs Plan 2 licences and that trial licences are not
  supported. This matters if you also test [stacks/urbac](../stacks/urbac/README.md).

## Starting with a new licence

In a tenant that has not used these products before, work in this order. The steps that take
longest to take effect come first.

1. Assign a licence to the user whose mailbox the Defender for Office 365 test will use. This can
   be your own account, so one licence is enough. Assigning it creates the mailbox, which needs at
   least 24 hours to propagate. Microsoft's
   [onboarding error messages](https://learn.microsoft.com/en-us/defender-endpoint/troubleshoot-onboarding-error-messages)
   page says the Defender portal shows "No subscriptions found" when the Microsoft Entra ID used
   to sign in has no licence for Defender for Endpoint.
2. Open the Defender portal and select any item, such as Incidents & alerts. Defender XDR turns on
   when an eligible administrator first visits the portal
   ([turn on Defender XDR](https://learn.microsoft.com/en-us/defender-xdr/m365d-enable)). Microsoft
   gives no time for this step.
3. Check that auditing is on. Microsoft says to verify it in a new organisation. In Exchange Online
   PowerShell, `Get-AdminAuditLogConfig | Format-List UnifiedAuditLogIngestionEnabled` shows `True`
   when it is on ([turn auditing on or off](https://learn.microsoft.com/en-us/purview/audit-log-enable-disable)).
   Defender for Cloud Apps and insider risk management both need it.
4. Deploy this repository and run `just e2e`.
5. Check that the workspace is the tenant's [primary workspace](defender.md#primary-workspace).
6. Turn on [UEBA](defender.md#ueba-and-the-behaviours-layer). No test on this page needs it, but
   every deployment should have it on.
7. Sign in to Microsoft Defender for Cloud Apps once, then connect Microsoft 365 to it
   ([connect Microsoft 365](https://learn.microsoft.com/en-us/defender-cloud-apps/protect-office-365)).
   Microsoft's page on turning on Defender XDR says the integration needs that first sign-in.
8. Change the settings listed under [Defaults that stop a test](#defaults-that-stop-a-test).
9. Onboard the Windows device. On the portal's onboarding page (Settings, Endpoints, Onboarding),
   choose "Windows 10 and 11" under step 1 to get the Group Policy package. The entry "Windows"
   opens the Defender deployment tool, which has no such package. The
   [`libre_devops.mde_detection_test`](https://github.com/libre-devops/ansible-role-mde-detection-test)
   Ansible role has a playbook that runs the package's script on a device and waits until the device
   reports as onboarded, and the role itself runs the detection test.
10. Raise the alerts in [A harmless alert from each product](#a-harmless-alert-from-each-product).

## Lead times

Start the slowest steps first. The times are Microsoft's own figures.

| Allow | Step | Microsoft's page |
| --- | --- | --- |
| Up to 48 hours | Insider risk analytics results. Analytics is optional | [Get started with insider risk management](https://learn.microsoft.com/en-us/purview/insider-risk-management-configure) |
| At least 24 hours | A new Exchange Online mailbox propagates | [Create user mailboxes](https://learn.microsoft.com/en-us/exchange/recipients-in-exchange-online/create-user-mailboxes) |
| Up to 24 hours | An alert policy can raise alerts after it is created or changed. The default policies are already on | [Alert policies](https://learn.microsoft.com/en-us/defender-xdr/alert-policies) |
| Several hours | A user added to an insider risk policy with "Start scoring activity for users" appears. Microsoft gives no figure for the first alert | [Insider risk policies](https://learn.microsoft.com/en-us/purview/insider-risk-management-policies) |
| Up to 3 hours | Alerts after a data loss prevention policy's alert settings are created or changed | [Get started with DLP alerts](https://learn.microsoft.com/en-us/purview/dlp-alerts-get-started) |
| Up to 2 hours | Microsoft Purview solutions appear in the portal after a trial starts | [Microsoft Purview trial](https://learn.microsoft.com/en-us/purview/purview-trial) |
| Typically 60 to 90 minutes | An audit record is available after the activity. Defender for Cloud Apps needs auditing to see Microsoft 365 activity | [Search the audit log](https://learn.microsoft.com/en-us/purview/audit-search) |
| About 1 hour | A data loss prevention policy takes effect | [Learn about DLP](https://learn.microsoft.com/en-us/purview/dlp-learn-about-dlp) |
| Up to 1 hour | Audit logging takes effect after it is turned on. Insider risk management requires it | [Turn auditing on or off](https://learn.microsoft.com/en-us/purview/audit-log-enable-disable) |
| 1 hour | Insider risk alerts are exported for the data connector, every 60 minutes | [Share insider risk data](https://learn.microsoft.com/en-us/purview/insider-risk-management-settings-share-data) |
| 30 minutes | An insider risk alert reaches the Defender portal | [Investigate insider risk threats in the Defender portal](https://learn.microsoft.com/en-us/defender-xdr/irm-investigate-alerts-defender) |
| Up to 15 minutes | A Microsoft Defender for Cloud Apps activity policy is deployed | [Activity policies](https://learn.microsoft.com/en-us/defender-cloud-apps/user-activity-policies) |
| 10 to 15 minutes | An anonymous IP address sign-in shows in Entra ID Protection | [Simulate risk detections](https://learn.microsoft.com/en-us/entra/id-protection/howto-identity-protection-simulate-risk) |
| About 10 minutes | The Defender for Endpoint detection test raises its alert | [Run a detection test](https://learn.microsoft.com/en-us/defender-endpoint/run-detection-test) |
| Up to 10 minutes | An automation rule runs after an alert changes an incident in the Defender portal | [Move to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender) |
| Several minutes | An onboarded device appears in the device inventory | [Onboard with a local script](https://learn.microsoft.com/en-us/defender-endpoint/configure-endpoints-script) |
| Up to 5 minutes | A Defender incident appears in Microsoft Sentinel | [Move to the Defender portal](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender) |

Some detections cannot be raised in a short test:

| Detection | Why |
| --- | --- |
| Entra ID Protection, unfamiliar sign-in properties | Needs 30 days of sign-in history. |
| Entra ID Protection, atypical travel | Needs a sign-in history of 14 days or 10 logins. |
| Defender for Cloud Apps anomaly detection | Has a learning period of seven days. |
| Microsoft Defender for Identity | Every alert comes from a sensor on a domain controller. Microsoft's own simulation uses an isolated Active Directory domain controller. |

## Defaults that stop a test

Each row is something Microsoft sets up, or leaves off, in a tenant. Until it is changed, the test
raises no incident, or raises one the SOAR does not ticket. The alert tuning rules are in the
Defender portal under System, Settings, Microsoft Defender XDR, Alert tuning.

| Product | Default | Effect on the test | What to change | Microsoft's page |
| --- | --- | --- | --- | --- |
| Microsoft Entra ID Protection | Defender XDR raises alerts for high-risk detections only | A sign-in that is not rated high risk raises no alert. Microsoft does not say which risk level an anonymous IP address sign-in gets | Under Settings, Microsoft Defender XDR, Alert service settings, choose "All detections" | [Investigate alerts](https://learn.microsoft.com/en-us/defender-xdr/investigate-alerts) |
| Microsoft Defender for Office 365 | Microsoft's built-in alert tuning rule "Auto-Resolve - Email reported by user as malware or phish" | With the rule on, the alert and its incident are created already resolved. The SOAR raises no ticket for an incident that is closed when it arrives | Disable the rule | [Alert tuning](https://learn.microsoft.com/en-us/defender-xdr/alert-tuning) |
| Microsoft Purview Data Loss Prevention | Microsoft's built-in alert tuning rule "Set-As-Behavior - Data Loss Prevention (DLP) Alerts" | With the rule on, a match is recorded as a behaviour and raises no alert, so no incident arrives | Disable the rule, and turn alerts on in the policy | [Investigate DLP alerts in the Defender portal](https://learn.microsoft.com/en-us/defender-xdr/dlp-investigate-alerts-defender) |
| Microsoft Defender for Cloud Apps | Microsoft 365 is not connected. An activity policy raises alerts only for activity after the policy is created | The test activity is never seen, or is seen by no policy | Connect Microsoft 365, check auditing is on, and create the policy before the activity | [Connect Microsoft 365](https://learn.microsoft.com/en-us/defender-cloud-apps/protect-office-365) |
| Microsoft Defender for Cloud | Informational alerts are not sent to the Defender portal. Without a Defender for Cloud data connector in Microsoft Sentinel, the incidents "appear empty" | An informational alert raises no incident. Other incidents arrive without their alerts and entities | Connect "Tenant-based Microsoft Defender for Cloud (Preview)" in the primary workspace (see below) | [Defender XDR integration](https://learn.microsoft.com/en-us/azure/sentinel/microsoft-365-defender-sentinel-integration) |
| Microsoft Defender for Endpoint | The local onboarding script stops at "Press any key to continue..." | The script waits for a key before it finishes | Run it at a console, or use the Group Policy package. Microsoft's steps run its script, `WindowsDefenderATPOnboardingScript.cmd`, from a task as `SYSTEM` | [Onboard with Group Policy](https://learn.microsoft.com/en-us/defender-endpoint/configure-endpoints-gp) |

Microsoft also provides built-in alert tuning rules for Defender for Endpoint. If the detection test
raises an alert and no incident, look for a rule that matches it under Alert tuning.

For a workspace in the Defender portal, Microsoft's
[onboarding page](https://learn.microsoft.com/en-us/unified-secops/microsoft-sentinel-onboard) says
to connect the tenant-based Defender for Cloud connector in the primary workspace and to disconnect
the subscription-based one from every workspace. `enable_defender_for_cloud_connector` creates the
subscription-based connector. This repository does not create the tenant-based one, so connect it in
the portal and leave the setting off.

## A harmless alert from each product

| Product | Responder | How to raise an alert | Microsoft's page |
| --- | --- | --- | --- |
| Microsoft Defender for Endpoint | `endpoint` | Onboard a Windows device, then run Microsoft's detection test command on it from a Command Prompt opened as an administrator. | [Run a detection test](https://learn.microsoft.com/en-us/defender-endpoint/run-detection-test) |
| Microsoft Entra ID Protection | `identity` | Sign in with the Tor Browser as the test account. This raises an anonymous IP address detection. | [Simulate risk detections](https://learn.microsoft.com/en-us/entra/id-protection/howto-identity-protection-simulate-risk) |
| Microsoft Defender for Office 365 | `email` | Report a message as phishing from a mailbox. The default alert policy "Email reported by user as malware or phish" raises a low severity alert. | [Alert policies](https://learn.microsoft.com/en-us/defender-xdr/alert-policies) |
| Microsoft Defender for Cloud Apps | `cloud` | Create an activity policy that matches something you can do yourself, with an alert, then do it. | [Activity policies](https://learn.microsoft.com/en-us/defender-cloud-apps/user-activity-policies) |
| Microsoft Defender for Cloud | `cloud` | Use the sample alerts button on the security alerts page. | [Alert validation](https://learn.microsoft.com/en-us/azure/defender-for-cloud/alert-validation) |
| Microsoft Purview Data Loss Prevention | `purview` | Create a policy that matches test content and has alerts turned on, then share or send that content. | [Create and deploy a DLP policy](https://learn.microsoft.com/en-us/purview/dlp-create-deploy-policy) |
| Microsoft Purview Insider Risk Management | `purview` | Create a policy, add a test user with "Start scoring activity for users", then do what the policy watches for. | [Insider risk policies](https://learn.microsoft.com/en-us/purview/insider-risk-management-policies) |

Leave time between tests on the same account or device. Defender XDR adds an alert to an existing
incident when it judges the two related
([alert correlation](https://learn.microsoft.com/en-us/defender-xdr/alerts-incidents-correlation)),
so a second test can raise no new incident. `watch` and `sync` then add a note about the new alert
to the first incident's ticket.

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
| A Microsoft Defender for Cloud incident | The ticket has the incident's alerts and entities. Microsoft says the incident is empty without a Defender for Cloud data connector. |
| `skipped` with a product listed in `skipped.products` | An incident with only that product gets no ticket. One that also has, or later gains, an alert from another product gets its ticket. |
| A reported message with the "Auto-Resolve" rule left on | Whether the incident arrives closed. If it does, the next row applies. |
| An incident that is already closed when it arrives | No ticket is raised. Its rows end in `skipped`, with the detail "The incident was closed before a ticket was raised". This has run with an incident created closed through the API. |

## Results

### Microsoft Defender for Endpoint, 22 December 2026

Run on the get-started tier (`soar-servicenow-oidc`), with one Windows 11 device that was onboarded
and tested over WinRM by the `libre_devops.mde_detection_test` role.

| Step | Result |
| --- | --- |
| Onboard the device with the Group Policy script | The device reported as onboarded 39 seconds after the playbook started. |
| Run the detection test | Defender raised one incident 79 seconds later. Its product name was "Microsoft Defender Advanced Threat Protection", which the `endpoint` route lists. |
| Incident to ticket | `dispatcher`, `responder-endpoint` and `ticket-servicenow` ran. The ticket was open 20 seconds after the incident was created. |
| Alerts | Five. One was Microsoft's test alert (informational). Defender raised the other four (three medium, one high) about how the test was run: PowerShell over WinRM, and a process started through WMI. |
| The incident changed after the ticket opened | Within three minutes Defender took it from 3 alerts to 5, from Medium to High, and renamed it. `sync` added one note with the severity change, the two alerts and the new entities. |
| `watch` | Its checks about 8 and 18 minutes after the ticket opened found nothing new and added no note. |

The test alert arrived with four others, so this run does not show whether an informational alert
raises an incident by itself.

The run showed four things about real entities that the offline tests had not modelled. Each is
fixed, and has a scenario in `tests/definitions/scenarios.py`:

| What Defender sent | What the ticket does now |
| --- | --- |
| The same entity once for every alert it appears in | A product section lists each line once. |
| Processes with a process id and no command line, beside the same process with its command line | They are not listed, and not counted as new entities. |
| A command line of 4,101 characters (an encoded PowerShell command) | A process line, and any entity line in a note, is cut at 500 characters and gives the full length. |
| Command lines that hold web addresses | The Processes section writes `http` as `hxxp`, as notes already did. |

The ticket keeps the title and the severity it was opened with. The note records the severity
change. It does not record the new title.

### Enterprise tier in a Defender-portal workspace, 24 December 2026

Run on the enterprise tier (`soar-servicenow-oidc-ase`), with the same Windows 11 device. The
workspace was new that evening and had been the primary one in the Defender portal for about 40
minutes when the tests started.

| Step | Result |
| --- | --- |
| Run the detection test again, a day after the first | Defender added to the incident it had raised the day before, and sent that incident to the new primary workspace within three minutes. |
| Incident to ticket | `dispatcher`, `responder-endpoint` and `ticket-servicenow` ran on the ASE. The ticket was open 5 seconds after the dispatcher started. It is a second ticket for the same Defender incident, because the incident has a new name in a new workspace and the ticket is keyed by that name. |
| Close the incident in Microsoft Sentinel | `dispatcher`, `sync` and `ticket-servicenow` ran and the ticket closed, within two minutes. |
| Where the calls came from | Every call to the dispatcher was allowed by its `AzureSentinel` rule, for incidents Defender made as for those Sentinel made: 92 calls, none refused. |
| `just suite` | 24 of the 25 scenarios that run on this tier passed. |

Two things were seen that had not been seen before:

| What happened | What it means |
| --- | --- |
| For four of the seven rehearsal rules, Microsoft Sentinel made the incident for the rule's first alert, and five minutes later Defender made a second incident for the rule's next alert. Each incident got a ticket. For the other three rules Defender made the only incident | Soon after a workspace becomes the primary one (here, about 40 minutes after), one detection can raise two incidents and so two tickets. How long this lasts was not measured. The rehearsal closes the first with its ticket and carries on with the second |
| An incident Defender made named its provider "Microsoft 365 Defender" at first and "Microsoft XDR" later. One still had the older name 24 minutes after it was made | The Logic Apps accept both names. The test tool knew only the newer one, so the `rehearsal-identity` scenario did not see Defender's incident and gave up after 30 minutes. Both of that rule's incidents had been ticketed and kept up to date by the apps. The tool now accepts both names |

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
