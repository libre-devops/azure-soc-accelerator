# Enterprise tier

The enterprise tier is built and has run in Azure. One estate was built from nothing, tested against
ServiceNow and destroyed in one sitting.

| Part | State |
| --- | --- |
| Logic App definitions for Standard | Built. `modules/soar/workflows` takes `hosting = "standard"`. `just gate` renders them, checks them and runs the scenario tests against them |
| Stack, network, ASE, apps, roles | Built: `stacks/soar-servicenow-oidc-ase`, with `modules/soar-standard-hosting`. Applied in Azure at the first attempt |
| Tests in Azure | `just e2e` passed, and so did every `just suite` scenario that runs on this tier. [Live test results](#live-test-results) has the numbers and the limits found |
| Calls between apps with a Microsoft Entra ID token | Built as a setting, `app_call_authentication = "entra_id"`. The call, the refusals and the settings were tested in Azure on three apps on an ordinary plan ([results](#a-call-with-a-microsoft-entra-id-token-in-azure)). Not run on an ASE yet, so the default is `signed_url`, the method the ASE test used |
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
| `dispatcher` | Sentinel automation rules, and Sentinel again when sweep or watch request a run | Public address, `AzureSentinel` tag only | Ledger, incident rows, Sentinel Responder. Calls each responder, skipped and sync |
| `responder-<key>` (seven) | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder. Calls `ticket-servicenow` |
| `skipped` | The dispatcher | Its private endpoint only | Ledger, incident rows, Sentinel Responder. It calls no other app |
| `ticket-servicenow` | The responders, sync and intake | Its private endpoint only | No Azure role. The ticket identity is attached only to this app |
| `sync` | The dispatcher and the sweep | Its private endpoint only | Ledger, incident rows, Sentinel Responder. Calls `ticket-servicenow` |
| `sweep` | Its timer | None: its access restriction allows no address, and it has no private endpoint | Incident rows, Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher. Calls `sync` |
| `watch` | Its timer | None | Sentinel Responder, Microsoft Sentinel Playbook Operator on the dispatcher |
| `intake` | The health action group, and any other caller named by address | Public address, the `ActionGroup` tag and the ranges in `intake_allowed_caller_ips` | Calls `ticket-servicenow` (it has no identity on Consumption) |

An app that calls another is let in by that app in one of two ways, described under
[Calls between apps](#calls-between-apps): a role to fetch its callback URL, or its own identity on
that app's list of allowed callers.

Every app's scm site denies all traffic. Code is deployed through Azure Resource Manager, which the
earlier ASE proof showed works with the scm site closed.

## Calls between apps

On Consumption, one Logic App calls another with the built-in Workflow action. On Standard, that
action can reach only workflows in the same app. With one app per workflow, each call is therefore
an HTTPS request to the callee's trigger, through the callee's private endpoint. The stack's
`app_call_authentication` chooses how the callee knows its caller. No secret is stored either way.

| | `signed_url` (the default) | `entra_id` |
| --- | --- | --- |
| Steps in the caller | Two: request the callee's callback URL from Azure Resource Manager, then post to it | One: post to the callee's own address with a Microsoft Entra ID token |
| What the caller proves itself with | The signature in the URL | A token issued to its own managed identity for each call |
| What lets a caller in | A custom role on the callee, for one action (`Microsoft.Web/sites/hostruntime/webhooks/api/workflows/triggers/listCallbackUrl/action`) | The callee's App Service authentication, which accepts the token only from the identities of the apps that call it |
| Requests to Azure Resource Manager for each call | One, which Azure throttles for a whole subscription ([Limits found](#limits-found)) | None |
| What is hidden from run history | The first step's outputs and the call's inputs, which hold the signed URL | Nothing: the address carries no signature |
| Needed before the first apply | Nothing | An app registration with no secret, from the stack's [prerequisites](../stacks/soar-servicenow-oidc-ase/prerequisites/README.md) |
| Limit | The throttle | 13 callers for one app: Microsoft limits the list of identities to 500 characters |

`signed_url` is the pattern tested in the
[private-ase example](https://github.com/libre-devops/terraform-azapi-logic-app-standard-workflows/tree/main/examples/private-ase).

The definitions remain a single set of templates. A hosting switch in `modules/soar/workflows`
renders the Workflow action in one of these two forms on Standard, and renders the Sentinel
trigger's connection in the form Standard uses (`connections.json`, with an access policy for the
dispatcher's identity). `just gate` renders and checks Consumption and both Standard forms.

### A call with a Microsoft Entra ID token

The caller posts to `https://<app>.<ASE domain>/api/<workflow>/triggers/<trigger>/invoke`, signed in
as its own identity for the audience `api://<application id>`. The call keeps its name, so every
step that reads its result reads it as before.

Each app another app calls has App Service authentication set by `modules/soar-standard-hosting`:

| Setting | Value | Why |
| --- | --- | --- |
| Issuer | `https://login.microsoftonline.com/<tenant id>/v2.0` | Only this tenant's version 2 tokens |
| Audience | The app registration's id, and `api://<application id>` | Only tokens issued for calls between the apps |
| Allowed identities | The object ids of the apps that call this one, read from the definitions | Microsoft Entra ID gives any identity in the tenant a token for an audience. This list is what refuses the others |
| Client secret | None | Checking a token needs only Microsoft's public signing keys |
| Unauthenticated requests | Passed to the Logic Apps runtime, which refuses a call that has neither a token nor a signature | With App Service refusing them first, run history cannot be read. This is the setting Microsoft's Logic Apps team gives |

The list is never empty, because a callee is by definition an app something calls. App Service
authentication reads an empty list as no restriction. The dispatcher and intake keep their signed
URL: Microsoft Sentinel and an action group call them that way on both tiers.

The gate holds every definition of this form to these rules: no step asks Azure Resource Manager for
an address, each call posts to the Request trigger of a rendered app's own workflow as the caller's
own identity, every call names the one audience, no address carries a signature, and the apps a
definition calls are the apps the module says it calls.

### How the two steps of a signed call are rendered

| Step | Name | What it hides from run history |
| --- | --- | --- |
| Request the callback URL | `HTTP_-_Callback_URL_for_<call>` | Its outputs, which hold the URL |
| Post to the URL | The call's own name, unchanged | Its inputs, which hold the URL |

The call keeps its name, so every step that reads its result reads it as before.

The callback URL carries a signature that anyone inside the network could call the callee with, so
the gate holds every definition of this form to these rules:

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
the apps it calls. The stack takes the role assignments, or each callee's list of allowed
identities, from that list, so a call added to a template is let in without a second list to
maintain.

The scenario tests run every scenario against both forms of the Standard definitions as well. For
the signed form each made-up URL carries a made-up signature, and a scenario fails if the signature
appears anywhere but those two steps. With the failure exit's rule removed on a copy, 22 scenarios
fail.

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
requests arrive together, for a minute or more at a time. No published figure for the limit was
found. In the first part of the live test 35 of 1,464 requests were throttled. Six of them came in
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

The retry does not raise the limit. `app_call_authentication = "entra_id"` does not ask Azure
Resource Manager at all ([Calls between apps](#calls-between-apps)). It has run in Azure on an
ordinary plan and not yet on an ASE: see
[the results](#a-call-with-a-microsoft-entra-id-token-in-azure) and open question 6.

**Reading run history is throttled in the same way.** A test that followed 25 incidents and listed
fourteen apps' runs for each was throttled within a minute. On this tier `just suite` now reads each
app's runs once for all the incidents it follows, and waits when a read is throttled.

**A change restarts an app.** A new package, or a change to its diagnostic setting, stops the app's
host for a minute or two. Runs in progress carry on afterwards. Until the host is back its run
history cannot be read, and Sentinel's request to run the dispatcher can fail (HTTP 500, seen once).
An apply during a test run failed ten scenarios this way, so apply between test runs, not during
one. The test recipes now wait for a restarting app.

**A plan's create can be left unfinished.** In the first build the ASE took 11 minutes and its App
Service plan 16. In a second build the ASE again took 11 minutes, and the plan never finished:

| Time (UTC) | Activity log |
| --- | --- |
| 09:32:10 | The ASE's networking configuration is written |
| 09:32:11 | The request to create the plan starts |
| 09:33:11 | It fails with `GatewayTimeout`: Azure's gateway had no answer from App Service in 60 seconds |
| 09:33:12 | Terraform sends the request again, and Azure accepts it |
| 11:01:58 | The plan is still at "Creating" with no worker. It is deleted, in 3 seconds |

A plan left like this does not finish. The module that creates the plan waits 60 minutes and then
ends the apply with "context deadline exceeded", and the ASE bills for all of that time. Do not wait
it out:

1. If the plan has not finished in about 30 minutes, look in the resource group's activity log for
   a failed `Microsoft.Web/serverfarms/write`.
2. If there is one, stop the apply and delete the plan. Nothing runs on it yet.
3. Apply again. The ASE stays as it is, so only the plan and what follows it are built.

The cause is not established. The plan's request was sent one second after the write to the ASE's
networking configuration returned, in both builds, and only the second one timed out.

### A call with a Microsoft Entra ID token, in Azure

The build meant to test `entra_id` on an ASE never got a plan to run its apps on (see above). The
call was tested instead on three Logic App Standard apps on one WS1 plan, with no ASE and no private
endpoint: a caller, a callee with the authentication settings this tier writes, and a third app
with a valid token that the callee does not name. The caller's step was the step this tier renders.
The estate was built, tested and destroyed in 17 minutes.

| Call to the callee's trigger | Answer |
| --- | --- |
| From the app the callee names, with its managed identity's token | HTTP 200. The callee ran, and saw the caller's object id |
| From the third app, with a valid token for the same audience | HTTP 403 from App Service. No run started |
| With no token and no signature | HTTP 401 `DirectApiAuthorizationRequired`, from the Logic Apps runtime |
| With a token that is not one | HTTP 401 `DirectApiInvalidAuthorizationScheme` |
| With the callee's signed URL | HTTP 200. Checking tokens does not switch the signed URL off |
| With the signed URL and a token together | HTTP 400 `DirectApiRequestHasMoreThanOneAuthorization` |

| Other result | Detail |
| --- | --- |
| The settings | Azure accepted them as the module writes them, and a second apply did not change them |
| Run history | Read through Azure Resource Manager as before, for all three apps |
| A trigger's api-version | The signed URL Azure gives out names `2022-05-01`, the version the calls use |
| The settings switched off | The callee stopped checking tokens and took its signed URL as before. A call with a token was then refused (HTTP 401) |
| The signed URL switched off | One property on the app, `logicAppsAccessControlConfiguration.triggers.sasAuthenticationPolicy.state = "Disabled"`, made the callee refuse its signed URL (HTTP 401) while the named app's token still worked. The next apply rewrote the app without the property and the signed URL worked again, so the property has to be part of what Terraform writes. Microsoft does not document it for Logic App Standard, and the resource schema Terraform checks an app against does not have it, so the module does not set it |

Not tested: the same call through a private endpoint to an app's host name in an ASE.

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
6. Calls between apps with a Microsoft Entra ID token (`app_call_authentication = "entra_id"`).
   The call, the refusals and the settings work in Azure on an ordinary plan
   ([results](#a-call-with-a-microsoft-entra-id-token-in-azure)). Two things are left. The call
   has not run through a private endpoint in an ASE. And a callee still takes its signed URL.
   With `entra_id` no app is given the role to read another app's signed URL, so that leaves
   someone who can both manage the app in Azure and reach it inside the network. Switching the
   signed URL off works, through a property Microsoft does not document for Logic App Standard.
   Whether to depend on it is open. `signed_url` stays the default until the ASE run is done.
