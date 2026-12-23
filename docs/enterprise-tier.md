# Enterprise tier

The enterprise tier is built and has run in Azure. One estate was built from nothing, tested against
ServiceNow and destroyed in one sitting.

| Part | State |
| --- | --- |
| Logic App definitions for Standard | Built. `modules/soar/workflows` takes `hosting = "standard"`. `just gate` renders them, checks them and runs the scenario tests against them |
| Stack, network, ASE, apps, roles | Built: `stacks/soar-servicenow-oidc-ase`, with `modules/soar-standard-hosting`. Applied in Azure at the first attempt |
| Tests in Azure | `just e2e` passed, and so did every `just suite` scenario that runs on this tier. [Live test results](#live-test-results) has the numbers and the limits found |
| Dashboard and alerts on Standard run history | Not built |

The enterprise tier runs the same SOAR on Logic App Standard, in an External App Service Environment
v3 (ASE) inside your own virtual network. The first stack to get it is the ServiceNow stack that
signs in with a managed identity. It is a new, complete stack,
[soar-servicenow-oidc-ase](../stacks/soar-servicenow-oidc-ase/README.md). The get-started tier,
`soar-servicenow-oidc` on Consumption, stays as it is.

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
- Automation rules come from `terraform-azapi-sentinel-automation-rules` 5.0.0, taken from its
  repository at that tag until it is on the Terraform Registry. The azurerm provider rejects a
  Standard workflow's id in a rule's playbook action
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
| `sweep` | Its timer | None: its access restriction allows no address, and it has no private endpoint | Incident rows, Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher. Can fetch the callback URL of `sync` |
| `watch` | Its timer | None | Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher |
| `intake` | The health action group, and any other caller named by address | Public address, the `ActionGroup` tag and the ranges in `intake_allowed_caller_ips` | Can fetch the callback URL of `ticket-servicenow` (it has no identity on Consumption) |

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
outside the network only from `AzureSentinel`, `ActionGroup` and any ranges named in
`intake_allowed_caller_ips`. Each app's access restriction then allows only its own callers, or no
address at all. The private endpoint subnet allows HTTPS
only from the ASE subnet.

Outbound, apart from traffic inside its own subnet, the ASE subnet allows HTTPS to these
destinations, in this order:

| Destination | Used for |
| --- | --- |
| The private endpoint subnet | The ledger, the host storage, the package storage account, the callee apps |
| `AzureActiveDirectory` | Tokens |
| `AzureResourceManager` | The Sentinel API, callback URLs, and requests for Sentinel to run the dispatcher |
| `AzureConnectors` | The Sentinel connector behind the dispatcher's trigger. Every region's by default, and `connectors_service_tag` narrows it to one |
| `AzureMonitor` | Incident rows through the data collection endpoint, and workspace queries |
| `ticket_system_address_prefixes` | ServiceNow. The stack requires it: the instance's address ranges, or `["Internet"]` for any public address (open question 2) |

All other outbound traffic is denied. A rule applies to the whole ASE subnet, not to a single app.

## Data

- The ledger gets a table private endpoint in the ASE network, which the stack creates. The apps
  reach the ledger through it, and the storage account's firewall does not apply to that traffic.
  The account itself stays as `01-platform` built it. A switch in `01-platform` that turns the
  account's public access off is not built.
- The data collection endpoint and the workspace stay public and accept only Microsoft Entra ID
  sign-ins, as in the get-started tier. The Azure Monitor private link scope stays off by default.
- Each app has its own host storage account, with no account key and no public network access
  (open question 1).
- Each workflow is uploaded to a package storage account, and its app fetches it from there through
  a private endpoint. The account allows one public address, that of whatever runs Terraform. A
  storage firewall ignores an address rule for a caller in the account's own region, so a runner
  hosted in that region needs a path inside the network.

## Observability

- Standard writes run history to `LogicAppWorkflowRuntime`, not `AzureDiagnostics`. Each app sends
  its logs to the Sentinel workspace.
- `03-observability` reads only `AzureDiagnostics` today. Its run panels, its failed-run alert and
  the incident journey query still have to read both tables, so that one dashboard covers either
  tier. The live run showed what `LogicAppWorkflowRuntime` holds:

  | Column | Values seen |
  | --- | --- |
  | `OperationName` | `WorkflowRunStarted`, `WorkflowRunCompleted`, `WorkflowTriggerStarted`, `WorkflowTriggerCompleted`, `WorkflowActionStarted`, `WorkflowActionCompleted` |
  | `Status` | `Running`, `Succeeded`, `Failed`, `Skipped`, `Cancelled` |
  | Other columns the queries need | `WorkflowName`, `RunId`, `ClientTrackingId`, `ActionName`, `TriggerName`, `Code`, `Error`, `RetryHistory`, `StartTime`, `EndTime` |

  The table's first rows appeared between 8 and 50 minutes after the first run.
- Each app sends two log categories by default: `WorkflowRuntime` (the run history) and
  `AppServiceIPSecAuditLogs` (what its access restriction allowed or refused). The host's own logs
  (`FunctionAppLogs`) are left out. With fourteen apps under test they came to 133 MB in 50 minutes,
  against 21.5 MB of run history. `diagnostic_log_categories = []` sends every category.
- The health action group does not call intake on this tier yet. `03-observability` looks intake up
  as a Consumption Logic App.
- New on this tier are the access restriction logs, which show the callers each app allowed or
  denied (`AppServiceIPSecAuditLogs`).

The test recipes find the SOAR on either tier. `just e2e`, `just suite`, the rehearsals and
`just incident-trace` read each app's runs through Azure Resource Manager, which works with every
app refusing public callers. `just suite` follows about 25 incidents at once, so on this tier it
reads each app's runs once for all of them, at most every 10 seconds
([Limits found](#limits-found)). `just alert-e2e` and
`just payload-save` do not run on this tier yet: both read what a run was sent, which a Standard app
serves from its own address, inside the network.

## Stack layout

| Part | What it does |
| --- | --- |
| `stacks/soar-servicenow-oidc-ase` | A complete stack for this shape. It builds the network, the ASE and the ledger's private endpoint, then calls the two modules below |
| `modules/soar` | Takes `hosting` (`consumption` by default). With `standard` it renders the Standard definitions, creates no Consumption Logic App, and takes the apps' ids and identities in `standard` for its role assignments and automation rules |
| `modules/soar-standard-hosting` | Builds the plan, the apps, their storage, their private endpoints, the role that lets one app call another, and each app's workflow. It takes the ASE and the network as ids, so an estate that already has them calls it from its own stack |

The hosting is a separate module so that the get-started stacks download none of what Standard
needs. The two modules read each other's outputs: `modules/soar` describes each app, and the hosting
module returns the apps' ids and identities. Terraform orders resources, not module calls, so this
plans as long as neither call has a `depends_on` that names the other.

`soar-servicenow-oidc` and `soar-jira` are unchanged. The new stack's diagrams are still to be
drawn.

The modules come from the Terraform Registry: `app-service-environment/azapi`,
`logic-app-standard/azapi` and `logic-app-standard-workflows/azapi`, with the Libre DevOps network,
storage and private endpoint modules.

## Cost

Prices are UK South retail, pay as you go, before tax, from the
[Azure Retail Prices API](https://prices.azure.com/api/retail/prices):

| | Per hour | Per month |
| --- | --- | --- |
| ASE v3, one I1v2 instance (an ASE bills for one even when empty) | GBP 0.43 | GBP 314 |
| I1mv2 instead, with twice the memory, if fourteen hosts need it | GBP 0.52 | GBP 378 |
| A private endpoint | GBP 0.0076 | GBP 5.55 |

The stack creates 54 private endpoints: blob, queue and table for each of the fourteen apps' host
storage (42), the ten callee apps, the package storage account and the ledger. They cost about GBP
300 a month, so the tier costs about GBP 615 a month before storage and logs, or about GBP 0.85 an
hour. The live test kept the ASE for 2 hours 40 minutes, about GBP 2. With one shared
host storage account there would be 15 private endpoints, at about GBP 83 a month (open question
1).

## Live test results

One estate was built from nothing in UK South on 23 December 2026, tested against a ServiceNow
developer instance and destroyed in the same sitting.

| Check | Result |
| --- | --- |
| First apply | 388 resources in 44 minutes, with no error. The ASE took 11 minutes and the plan 16 |
| A change to the definitions | 4 minutes. Each app whose definition changed got a new package |
| Destroy | 23 minutes, with no error. The ASE itself took 9 |
| `just e2e` | Passed at the first attempt. Sentinel ran the dispatcher by its Standard playbook id, the ticket opened and closed, and all seven rows were recorded |
| `just suite` | Every scenario that runs on this tier passed: 25 of the 26. `alert` does not run on this tier yet. No single run passed all 25, for the reasons under [Limits found](#limits-found) |
| Runs | 824 across the fourteen apps. Six failed, all before the retry change described below. None failed after it |
| Access restrictions (`AppServiceIPSecAuditLogs`) | The dispatcher was called 303 times, each allowed by its `AzureSentinel` rule. Intake was called 27 times, each allowed by a rule for a named address. Every other app was reached only through its private endpoint. No call was refused, because nothing else called |
| Run history through Azure Resource Manager | Read for every app while each app refused public callers |
| A ticket call | `ticket-servicenow` took 3 seconds at the median and 12 at the longest, well inside the time one app waits on another |
| Sentinel running the dispatcher for `sweep` and `watch` | Worked by the Standard playbook id: `held-close` and `deleted` passed, and `watch` re-checked incidents |
| The callback URL's signature | No row of `LogicAppWorkflowRuntime`, `SocIncidents_CL` or the host logs holds one. No call step failed, so a failed call's error text was not seen |
| Memory and CPU | Fourteen apps on one I1v2 instance: memory 46% on average and 61% at its peak, CPU 16% on average |

### Limits found

**Azure throttles the request for a callback URL.** Every call between apps starts with a request to
Azure Resource Manager for the callee's callback URL. The App Service resource provider answers it,
and throttles a whole subscription (HTTP 429, "Endpoint is currently throttled") once too many
requests arrive together, for a minute or more at a time. Microsoft publishes no figure for the
limit. In the first part of the live test 35 of 1,464 requests were throttled. Six of them came in
one burst, with about forty incidents being worked at once: the default retry policy's four tries
were all refused over four minutes, and six `sync` runs failed.

The request now has its own retry policy: twelve more tries, 30 seconds to 3 minutes apart. After
that change 55 of 1,761 requests were throttled and none failed. Each waited one to four minutes,
because Azure asks for about a minute between tries.

| Effect | Detail |
| --- | --- |
| A burst of incidents is worked more slowly | A throttled call waits. It is not lost |
| A caller waiting on intake can time out | Intake answers after `ticket-servicenow` does. The suite's `request` scenario timed out once, after 180 seconds. A request to open a ticket that is sent again with the same correlation id is answered with the same ticket |
| The limit is shared | It is per subscription, so other Logic App Standard use in the subscription draws on it, including the portal's run history pages |

The retry does not raise the limit. Open question 6 describes a design that does not ask Azure
Resource Manager at all.

**Reading run history is throttled in the same way.** A test that followed 25 incidents and listed
fourteen apps' runs for each was throttled within a minute. On this tier `just suite` now reads each
app's runs once for all the incidents it follows, and waits when a read is throttled.

**A change restarts an app.** A new package, or a change to its diagnostic setting, stops the app's
host for a minute or two. Runs in progress carry on afterwards. Until the host is back its run
history cannot be read, and Sentinel's request to run the dispatcher can fail (HTTP 500, seen once).
An apply during a test run failed ten scenarios this way, so apply between test runs, not during
one. The test recipes now wait for a restarting app.

## Open questions

1. Host storage: one account shared by every app, or one per app? The stack is built with one per
   app, which keeps each app's run history separate. A shared account saves about GBP 215 a month
   and is supported for a load this light, but every app's host identity could then read and change
   every other app's run state. A shared account also needs the keyless host module to accept an
   account it did not create, which is an upstream change.
2. How `ticket-servicenow` reaches ServiceNow. The stack is built with one rule whose destination
   has no default: `ticket_system_address_prefixes` takes the instance's published address ranges (a
   list you maintain), or `["Internet"]` for an estate that filters at its own firewall. Whether a
   default would serve better is open.
3. Intake on Standard. Does an action group's Logic App receiver accept a Standard workflow? If
   not, the fallback is a webhook receiver with the same signed URL. Not tested yet: the live run
   called intake only from an address named in `intake_allowed_caller_ips`.
4. The Defender portal. Which role does Microsoft's UnifiedActions principal need on Standard apps
   (Logic App Contributor covers only Consumption)? In the live run the workspace's incidents
   showed Microsoft Defender XDR as their provider, and every call to the dispatcher came through
   the `AzureSentinel` rule. Running a playbook by hand from the Defender portal was not tested.
5. `03-observability` on this tier: the dashboard, the failed-run alert and the alert test through
   intake. The live run gave the table's operation names ([Observability](#observability)).
6. Calls between apps without Azure Resource Manager. Each callee could accept Microsoft Entra ID
   sign-ins on its trigger (App Service authentication), and each caller would send its managed
   identity's token. That removes the request for a callback URL, the throttle that comes with it,
   the signed URL and the custom role. It needs an app registration for the audience,
   authentication settings on the ten callee apps and a live test of its own. Not built.
