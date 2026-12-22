# The enterprise tier (design)

This is a design for review. Nothing in it is built yet.

The enterprise tier runs the same SOAR on Logic App Standard, in an External App Service Environment
v3 (ASE) inside your own virtual network. The first stack to get it is the ServiceNow one that signs
in with a managed identity, as a new complete stack, `soar-servicenow-oidc-ase`. The get-started
tier, `soar-servicenow-oidc` on Consumption, stays as it is.

## Decided

- **One Logic App Standard app per workflow.** Each app has its own identity, its own roles, its own
  inbound rules and its own run history, exactly as each Consumption Logic App does today.
- **Microsoft Sentinel reaches the dispatcher from its service tag.** Sentinel runs a playbook by
  asking Azure Resource Manager for the trigger's callback URL, then posting to the app's own host
  name, so the dispatcher must answer on a public address. The ASE is External, and the dispatcher
  admits only the `AzureSentinel` service tag. That tag covers every tenant's Sentinel, so the
  trigger's signed URL stays the real gate, as it is today.
- **Live runs are short.** An ASE bills an instance for every hour it exists, so each live run
  builds, proves and destroys in one sitting.
- **Automation rules come from `libre-devops/sentinel-automation-rules/azapi` 5.x.** The azurerm
  provider refuses a Standard workflow's id in a rule's playbook action
  ([hashicorp/terraform-provider-azurerm#22381](https://github.com/hashicorp/terraform-provider-azurerm/issues/22381)).
  The azapi module takes the same input as the azurerm one, plus Standard ids.

## What does not change

The workflow definitions, the ledger, the correlation id, the rows in `SocIncidents_CL` (Stage,
Decision, Responder, Detail), the ServiceNow sign-in (a user-assigned identity, checked by
ServiceNow against Microsoft Entra ID), and the automation rules' conditions. A workflow on Standard
keeps the name its Consumption Logic App has, so run history, rows and dashboards read the same in
either tier.

## The apps

Fourteen apps with the default responders, all on one Isolated v2 plan.

| App | Started by | Comes in through | Its own identity holds |
| --- | --- | --- | --- |
| `dispatcher` | Sentinel automation rules; Sentinel again when sweep or watch ask | Public address, `AzureSentinel` tag only | Ledger, incident rows, Sentinel Responder; may fetch the callback URL of each responder, of skipped and of sync |
| `responder-<key>` (seven) | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder; may fetch the callback URL of `ticket-servicenow` |
| `skipped` | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder. It calls no other app |
| `ticket-servicenow` | The responders, sync and intake | Its private endpoint only | No Azure role. The ticket identity is attached to this app alone |
| `sync` | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder; may fetch the callback URL of `ticket-servicenow` |
| `sweep` | Its timer | Nothing: public access off, no private endpoint | Incident rows, Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher |
| `watch` | Its timer | Nothing | Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher |
| `intake` | The health action group | Public address, `ActionGroup` tag only | May fetch the callback URL of `ticket-servicenow` (it has no identity on Consumption) |

Every app's scm site refuses all traffic. Code arrives through Azure Resource Manager, which the
earlier ASE proof showed works with the scm site closed.

## Calls between apps

On Consumption, one Logic App calls another with the built-in Workflow action. On Standard that
action reaches only workflows in the same app, so with one app per workflow each call becomes two
steps, the pattern the
[private-ase example](https://github.com/libre-devops/terraform-azapi-logic-app-standard-workflows/tree/main/examples/private-ase)
proved:

1. The caller asks Azure Resource Manager for the callee's callback URL, with its own identity. A
   custom role holds that one action
   (`Microsoft.Web/sites/hostruntime/webhooks/api/workflows/triggers/listCallbackUrl/action`) on that
   one callee.
2. It posts to the URL through the callee's private endpoint. Secure inputs and outputs keep the
   signature out of run history.

So no secret is stored, and a callee refuses a call from anything that is not in the network and
holding the role.

The definitions stay one set of templates. A hosting switch in `modules/soar/workflows` renders the
Workflow action as these two steps on Standard, and renders the Sentinel trigger's connection the
way Standard names it (`connections.json`, with an access policy for the dispatcher's identity).
`just render-verify` renders and checks both hostings.

## Identities

- **Each app's own identity** is system-assigned. On Standard the identity belongs to the app, and
  with one workflow per app that is the same as today.
- **Host storage.** An app on an ASE reaches its own storage with a user-assigned identity and no
  key (`libre-devops/logic-app-standard/azapi`, keyless host). That identity is used by the host
  only and holds roles on the host storage alone.
- **The ticket identity** is attached to `ticket-servicenow` only. Its assignment restriction has to
  allow `Microsoft.Web/sites`, which every web app and function app also is, so the fence is wider
  than on Consumption. Who may assign it (Managed Identity Operator on the identity) stays the real
  control, and the README says so.
- **Microsoft Sentinel's own service principal** keeps Microsoft Sentinel Automation Contributor on
  the SOAR resource group. That role already includes the Standard actions it needs.

## Network

One virtual network with two subnets: the ASE's (delegated to `Microsoft.Web/hostingEnvironments`)
and the private endpoints'. The rules are the ones the earlier ASE proof ran with, plus intake's.

Besides what the ASE needs for itself (its load balancer's health probe, and traffic between its own
workers inside its subnet), the ASE subnet's network security group admits HTTPS from outside the
network only from `AzureSentinel` and `ActionGroup`. Each app's access restriction then admits only
its own caller's tag, or the app has public access off. The private endpoint subnet admits HTTPS
only from the ASE subnet.

Going out, besides traffic inside its own subnet, the ASE subnet allows HTTPS, in order, to:

| To | For |
| --- | --- |
| The private endpoint subnet | The ledger, the host storage, the callee apps |
| `AzureActiveDirectory` | Tokens |
| `AzureResourceManager` | The Sentinel API, callback URLs, asking Sentinel to run the dispatcher |
| `AzureConnectors.<region>` | The Sentinel connector behind the dispatcher's trigger |
| `AzureMonitor` | Incident rows through the data collection endpoint, and workspace queries |
| The ServiceNow instance | Tickets, from `ticket-servicenow` only (open question 2) |

and refuses everything else. A rule applies to the whole ASE subnet, not to one app.

## Data

- **The ledger** gets a table private endpoint in the ASE network, and its storage account turns
  public access off. `01-platform` gains the switch. The resource instance rules stay for the
  get-started tier.
- **The data collection endpoint and the workspace** stay public, taking only Microsoft Entra ID
  sign-ins, as in the get-started tier. The Azure Monitor private link scope stays off by default.
- **Host storage** is open question 1.

## Observability

- Standard writes run history to `LogicAppWorkflowRuntime`, not `AzureDiagnostics`. The dashboard's
  run panels, the failed-run alert and the incident journey query read both, so one dashboard covers
  either tier.
- New on this tier: who the dispatcher and intake let in or turned away
  (`AppServiceIPSecAuditLogs`), and the apps' platform logs.

## Stack layout

- New: `stacks/soar-servicenow-oidc-ase`, complete for its shape. It builds the network, the ASE and
  its plan, then calls `modules/soar` with `hosting = "standard"`. An estate with its own network or
  ASE passes their ids instead.
- `modules/soar` gains `hosting` (`consumption` by default) and the inputs Standard needs.
- `01-platform` gains the ledger's private endpoint. `03-observability` reads both run tables.
- Unchanged: `soar-servicenow-oidc`, `soar-jira`.
- Its own diagrams, a page per view, as every stack has.

Modules, from the Registry: `app-service-environment/azurerm`, `logic-app-standard/azapi` and
`logic-app-standard-workflows/azapi`, with the house network modules. `sentinel-automation-rules/azapi`
5.x is being updated now, and goes to the Registry when it is released.

## Cost

UK South retail, pay as you go, before tax, from the
[Azure Retail Prices API](https://prices.azure.com/api/retail/prices):

| | An hour | A month |
| --- | --- | --- |
| ASE v3, one I1v2 instance (an ASE bills one even when empty) | GBP 0.43 | GBP 314 |
| I1mv2 instead, with twice the memory, if fourteen hosts need it | GBP 0.52 | GBP 378 |
| A private endpoint | GBP 0.0076 | GBP 5.55 |

With one shared host storage account there are 14 private endpoints (10 callee apps, the ledger, and
blob, queue and table for the host), about GBP 78 a month. With an account per app there are 53,
about GBP 294. So the tier costs about GBP 390 or GBP 610 a month before logs. A live run of about
two hours costs GBP 1 to 2.

## Proving it

From empty, in one sitting: plan, apply (the ASE took about 11 minutes in the earlier proof, allow
an hour), `servicenow-setup`, the end-to-end test (an incident raises a SIR, status and severity
reach it, closing it closes the SIR), the watch proof, the alert test through intake, then the
access restriction log shows only `AzureSentinel` and `ActionGroup` let in, then destroy and check
nothing is left.

## Open questions

1. **Host storage: one account shared by every app, or one per app?** Shared saves about GBP 200 a
   month and is supported for a load this light, but every app's host identity could then read and
   change every other app's run state. Per app keeps each app's run history to itself. Shared needs
   the keyless host module to accept an account it did not create, an upstream change.
2. **How `ticket-servicenow` reaches ServiceNow.** A rule for the instance's published addresses (a
   list you keep), any HTTPS address, or your own firewall.
3. **Intake on Standard.** Whether an action group's Logic App receiver takes a Standard workflow. If
   not, a webhook receiver with the same signed URL.
4. **The Defender portal.** Which role Microsoft's UnifiedActions principal needs on Standard apps
   (Logic App Contributor covers only Consumption), and whether its playbook calls also come from
   the `AzureSentinel` tag. The first live run checks both.
5. **Memory.** Whether fourteen workflow hosts fit one I1v2 instance. The first live run measures
   it.
