# Enterprise tier (design)

This is a design for review. The Logic App definitions for it are built and checked offline. No
stack deploys it yet, and none of it has run in Azure.

| Part | State |
| --- | --- |
| Logic App definitions for Standard | Built. `modules/soar/workflows` takes `hosting = "standard"`. `just gate` renders them, checks them and runs the scenario tests against them |
| Stack, network, ASE, apps, roles | Not built |
| A run in Azure | None |

The enterprise tier runs the same SOAR on Logic App Standard, in an External App Service Environment
v3 (ASE) inside your own virtual network. The first stack to get it is the ServiceNow stack that
signs in with a managed identity. It becomes a new, complete stack, `soar-servicenow-oidc-ase`. The
get-started tier, `soar-servicenow-oidc` on Consumption, stays as it is.

## Decisions

- There is one Logic App Standard app per workflow. Each app has its own identity, its own roles,
  its own inbound rules and its own run history, exactly as each Consumption Logic App does today.
- Microsoft Sentinel reaches the dispatcher from its service tag. Sentinel runs a playbook by asking
  Azure Resource Manager for the trigger's callback URL and then posting to the app's own host name,
  so the dispatcher must be reachable on a public address. The ASE is External, and the dispatcher
  allows only the `AzureSentinel` service tag. That tag covers every tenant's Sentinel, so the
  trigger's signed URL remains the real access control, as it is today.
- Live runs are short. An ASE bills an instance for every hour it exists, so each live run builds,
  tests and destroys in one sitting.
- Automation rules come from `libre-devops/sentinel-automation-rules/azapi` 5.x. The azurerm
  provider rejects a Standard workflow's id in a rule's playbook action
  ([hashicorp/terraform-provider-azurerm#22381](https://github.com/hashicorp/terraform-provider-azurerm/issues/22381)).
  The azapi module accepts the same input as the azurerm one, plus Standard ids.

## Unchanged from the get-started tier

These are the same in both tiers: the workflow definitions, the ledger, the correlation id, the rows
in `SocIncidents_CL` (Stage, Decision, Responder, Detail) and the automation rules' conditions. The
ServiceNow sign-in is also unchanged (a user-assigned identity, which ServiceNow validates against
Microsoft Entra ID). A workflow on Standard keeps the name of its Consumption Logic App, so run
history, rows and dashboards look the same in either tier.

## Apps

With the default responders there are fourteen apps, all on one Isolated v2 plan.

| App | Triggered by | Inbound access | Roles on its own identity |
| --- | --- | --- | --- |
| `dispatcher` | Sentinel automation rules, and Sentinel again when sweep or watch request a run | Public address, `AzureSentinel` tag only | Ledger, incident rows, Sentinel Responder. Can fetch the callback URL of each responder, of skipped and of sync |
| `responder-<key>` (seven) | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder. Can fetch the callback URL of `ticket-servicenow` |
| `skipped` | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder. It calls no other app |
| `ticket-servicenow` | The responders, sync and intake | Its private endpoint only | No Azure role. The ticket identity is attached only to this app |
| `sync` | The dispatcher and the sweep | Its private endpoint only | Ledger, incident rows, Sentinel Responder. Can fetch the callback URL of `ticket-servicenow` |
| `sweep` | Its timer | None: public access off, no private endpoint | Incident rows, Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher. Can fetch the callback URL of `sync` |
| `watch` | Its timer | None | Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher |
| `intake` | The health action group | Public address, `ActionGroup` tag only | Can fetch the callback URL of `ticket-servicenow` (it has no identity on Consumption) |

Every app's scm site denies all traffic. Code is deployed through Azure Resource Manager, which the
earlier ASE proof showed works with the scm site closed.

## Calls between apps

On Consumption, one Logic App calls another with the built-in Workflow action. On Standard, that
action can reach only workflows in the same app. With one app per workflow, each call therefore
becomes two steps. This is the pattern tested in the
[private-ase example](https://github.com/libre-devops/terraform-azapi-logic-app-standard-workflows/tree/main/examples/private-ase):

1. The caller uses its own identity to request the callee's callback URL from Azure Resource
   Manager. A custom role grants only that action
   (`Microsoft.Web/sites/hostruntime/webhooks/api/workflows/triggers/listCallbackUrl/action`),
   scoped to that callee.
2. The caller posts to the URL through the callee's private endpoint. Secure inputs and outputs keep
   the signature out of run history.

No secret is stored, and a callee accepts calls only from a caller that is inside the network and
has the role.

The definitions remain a single set of templates. A hosting switch in `modules/soar/workflows`
renders the Workflow action as these two steps on Standard, and renders the Sentinel trigger's
connection in the form Standard uses (`connections.json`, with an access policy for the dispatcher's
identity). `just gate` renders and checks both hosting types.

### How the two steps are rendered

| Step | Name | What it hides from run history |
| --- | --- | --- |
| Request the callback URL | `HTTP_-_Callback_URL_for_<call>` | Its outputs, which hold the URL |
| Post to the URL | The call's own name, unchanged | Its inputs, which hold the URL |

The call keeps its name, so every step that reads its result reads it as before.

The callback URL carries a signature that anyone inside the network could call the callee with, so
the gate holds every Standard definition to these rules:

- No Workflow action and no `$connections` parameter is left.
- The first step requests the URL of a rendered app's Request trigger, from Azure Resource Manager,
  as the app's own identity.
- Nothing but the call reads the URL. A Logic App's failure exit records how each call ended; for
  the first step it records the status and the status code, and the response only if the step
  failed.
- Neither step sits directly inside a scope that a `result()` reads, because `result()` returns
  inputs and outputs whether or not they are hidden.
- The app's `workflow.json` and `parameters.json` match the definition.

The module's `standard` output gives, for each app, those two files, the connections it uses and
the apps it calls. The stack takes the role assignments from that list, so a call added to a
template gets its role without a second list to maintain.

The scenario tests run every scenario against the Standard definitions as well, with a made-up
signature in each made-up URL, and fail a scenario if the signature appears anywhere but those two
steps. With the failure exit's rule removed on a copy, 22 scenarios fail.

## Identities

- Each app's own identity is system-assigned. On Standard the identity belongs to the app, which
  with one workflow per app is the same as today.
- For host storage, an app on an ASE uses a user-assigned identity and no key
  (`libre-devops/logic-app-standard/azapi`, keyless host). Only the host uses that identity, and it
  has roles only on the host storage.
- The ticket identity is attached only to `ticket-servicenow`. Its assignment restriction has to
  allow `Microsoft.Web/sites`, a type that also includes every web app and function app, so the
  restriction is broader than on Consumption. The real control remains who can assign the identity
  (Managed Identity Operator on the identity), and the README says so.
- Microsoft Sentinel's own service principal keeps Microsoft Sentinel Automation Contributor on the
  SOAR resource group. That role already includes the Standard actions it needs.

## Network

There is one virtual network with two subnets, one for the ASE (delegated to
`Microsoft.Web/hostingEnvironments`) and one for the private endpoints. The rules are those the
earlier ASE proof ran with, plus the rules for intake.

Apart from what the ASE itself needs (its load balancer's health probe, and traffic between its own
workers inside its subnet), the ASE subnet's network security group allows inbound HTTPS from
outside the network only from `AzureSentinel` and `ActionGroup`. Each app's access restriction then
allows only its own caller's tag, or the app has public access off. The private endpoint subnet
allows HTTPS only from the ASE subnet.

Outbound, apart from traffic inside its own subnet, the ASE subnet allows HTTPS to these
destinations, in this order:

| Destination | Used for |
| --- | --- |
| The private endpoint subnet | The ledger, the host storage, the callee apps |
| `AzureActiveDirectory` | Tokens |
| `AzureResourceManager` | The Sentinel API, callback URLs, and requests for Sentinel to run the dispatcher |
| `AzureConnectors.<region>` | The Sentinel connector behind the dispatcher's trigger |
| `AzureMonitor` | Incident rows through the data collection endpoint, and workspace queries |
| The ServiceNow instance | Tickets, from `ticket-servicenow` only (open question 2) |

All other outbound traffic is denied. A rule applies to the whole ASE subnet, not to a single app.

## Data

- The ledger gets a table private endpoint in the ASE network, and public access is turned off on
  its storage account. `01-platform` gains a switch for this. The resource instance rules stay for
  the get-started tier.
- The data collection endpoint and the workspace stay public and accept only Microsoft Entra ID
  sign-ins, as in the get-started tier. The Azure Monitor private link scope stays off by default.
- Host storage is open question 1.

## Observability

- Standard writes run history to `LogicAppWorkflowRuntime`, not `AzureDiagnostics`. The dashboard's
  run panels, the failed-run alert and the incident journey query read both tables, so one dashboard
  covers either tier.
- New on this tier are the access restriction logs, which show the callers the dispatcher and intake
  allowed or denied (`AppServiceIPSecAuditLogs`), and the apps' platform logs.

## Stack layout

- New: `stacks/soar-servicenow-oidc-ase`, a complete stack for this shape. It builds the network,
  the ASE and its plan, then calls `modules/soar` with `hosting = "standard"`. An estate that
  already has a network or an ASE passes their ids instead.
- `modules/soar` gains `hosting` (`consumption` by default) and the inputs Standard needs.
- `01-platform` gains the ledger's private endpoint. `03-observability` reads both run tables.
- Unchanged: `soar-servicenow-oidc`, `soar-jira`.
- The new stack gets its own diagrams, one page per view, like every other stack.

The modules come from the Registry: `app-service-environment/azurerm`, `logic-app-standard/azapi`
and `logic-app-standard-workflows/azapi`, with the Libre DevOps network modules.
`sentinel-automation-rules/azapi` 5.x is being updated now, and goes to the Registry when it is
released.

## Cost

Prices are UK South retail, pay as you go, before tax, from the
[Azure Retail Prices API](https://prices.azure.com/api/retail/prices):

| | Per hour | Per month |
| --- | --- | --- |
| ASE v3, one I1v2 instance (an ASE bills for one even when empty) | GBP 0.43 | GBP 314 |
| I1mv2 instead, with twice the memory, if fourteen hosts need it | GBP 0.52 | GBP 378 |
| A private endpoint | GBP 0.0076 | GBP 5.55 |

With one shared host storage account there are 14 private endpoints (10 callee apps, the ledger, and
blob, queue and table for the host), which cost about GBP 78 a month. With an account per app there
are 53, at about GBP 294. The tier therefore costs about GBP 390 or GBP 610 a month before logs. A
live run of about two hours costs GBP 1 to 2.

## Live test plan

The live test starts from an empty environment and runs in one sitting:

1. Plan and apply. The ASE took about 11 minutes in the earlier proof, but allow an hour.
2. Run `servicenow-setup`.
3. Run the end-to-end test: an incident raises a SIR, status and severity changes reach it, and
   closing the incident closes the SIR.
4. Run the watch test, then the alert test through intake.
5. Check that the access restriction log shows only `AzureSentinel` and `ActionGroup` were allowed
   in.
6. Check what the offline tests cannot:
   - A ticket call that waits on ServiceNow finishes within the time Standard allows one app to wait
     on another.
   - Sentinel runs the dispatcher when sweep and watch request it by the Standard playbook id (the
     app's id, then `/workflows/` and the workflow's name).
   - A failed call's error text, and the failure exit's steps as run history shows them, do not
     hold the callback URL.
7. Destroy, and check that nothing is left.

## Open questions

1. Host storage: one account shared by every app, or one per app? A shared account saves about GBP
   200 a month and is supported for a load this light, but every app's host identity could then read
   and change every other app's run state. An account per app keeps each app's run history separate.
   A shared account also needs the keyless host module to accept an account it did not create, which
   is an upstream change.
2. How `ticket-servicenow` reaches ServiceNow. The options are a rule for the instance's published
   addresses (a list you maintain), a rule for any HTTPS address, or your own firewall.
3. Intake on Standard. Does an action group's Logic App receiver accept a Standard workflow? If
   not, the fallback is a webhook receiver with the same signed URL.
4. The Defender portal. Which role does Microsoft's UnifiedActions principal need on Standard apps
   (Logic App Contributor covers only Consumption), and do its playbook calls also come from the
   `AzureSentinel` tag? The first live run checks both.
5. Memory. Do fourteen workflow hosts fit on one I1v2 instance? The first live run measures it.
