# Enterprise tier

The enterprise tier is built and has run in Azure. One estate was built from nothing, tested against
ServiceNow and destroyed in one sitting.

| Part | State |
| --- | --- |
| Logic App definitions for Standard | Built. `modules/soar/workflows` takes `hosting = "standard"`. `just gate` renders them, checks them and runs the scenario tests against them |
| Stack, network, ASE, apps, roles | Built: `stacks/soar-servicenow-oidc-ase`, with `modules/soar-standard-hosting`. Applied in Azure at the first attempt |
| Tests in Azure | `just e2e` passed, and so did every `just suite` scenario that runs on this tier. [Live test results](#live-test-results) has the numbers and the limits found |
| Calls between apps with a Microsoft Entra ID token | Built as `app_call_authentication = "entra_id"`, and tested in Azure on an ASE: `just e2e` passed, all 25 `just suite` scenarios that run on this tier passed in one run, and a caller the called app does not name was refused ([results](#a-call-with-a-microsoft-entra-id-token-in-azure)). It is the stack's default |
| Application Insights for every app | Built: one component on the Sentinel workspace, with no instrumentation key, that each app sends its telemetry to signed in as its identity ([Observability](#observability)). Tested in Azure on an ASE: telemetry arrived from all fourteen apps |
| Azure Monitor through a private endpoint | Built as a setting, `monitor_private_link`, which is off unless chosen ([why](#azure-monitor-no-private-link-scope-by-default)). Tested in Azure by switching it on in a running estate: telemetry, workspace queries and incident rows then went through the private endpoint, after 11 minutes in which rows were refused on and off ([results](#application-insights-and-the-azure-monitor-private-link-scope-in-azure)). Joining a scope the estate already has, `monitor_private_link_scope_id`, is built and tested in Azure in a build from nothing ([results](#joining-a-scope-in-azure)) |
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

### One app per workflow

A Logic App Standard app can hold many workflows, and one app holding all fourteen would cost less.
This tier does not do that. On Standard the identity, the inbound rules and the restart belong to
the app, not to the workflow:

| | One app per workflow (this tier) | One app holding every workflow |
| --- | --- | --- |
| Identity | Each workflow has its own, with only the roles it needs. Only the ticket Logic App can sign in to the ticket system | One identity holds every role, so any workflow can do what any other can |
| Inbound access | Per app: the dispatcher allows only Microsoft Sentinel, intake only action groups, and every other app nothing from outside the network | One set of rules for every workflow |
| Calls between workflows | Cross the network, so the called app checks who is calling ([Calls between apps](#calls-between-apps)) | Stay inside the app. Nothing checks which workflow called which |
| A deployment or a settings change | Restarts one workflow's app | Restarts every workflow |
| The same units as the get-started tier | Yes: the same fourteen names, definitions and tests | No |
| Private endpoints | 54 | 5: three for the one host storage account, the package account and the ledger |

The price is the last row: 49 more private endpoints, about GBP 270 a month ([Cost](#cost)). This
tier is the least-privilege design and accepts that cost. Where cost matters more, use the
get-started tier: its Consumption Logic Apps also have an identity each, and are billed by what they
run.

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
| `ticket-servicenow` | The responders, sync and intake | Its private endpoint only | One Azure role, held by the ticket identity: Monitoring Metrics Publisher on the Application Insights component, to send telemetry. The ticket identity is attached only to this app |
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

| | `entra_id` (the default) | `signed_url` |
| --- | --- | --- |
| Steps in the caller | One: post to the callee's own address with a Microsoft Entra ID token | Two: request the callee's callback URL from Azure Resource Manager, then post to it |
| What the caller proves itself with | A token issued to its own managed identity for each call | The signature in the URL |
| What lets a caller in | The callee's App Service authentication, which accepts the token only from the identities of the apps that call it | A custom role on the callee, for one action (`Microsoft.Web/sites/hostruntime/webhooks/api/workflows/triggers/listCallbackUrl/action`) |
| Requests to Azure Resource Manager for each call | None | One, which Azure throttles for a whole subscription ([Limits found](#limits-found)) |
| What is hidden from run history | Nothing: the address carries no signature | The first step's outputs and the call's inputs, which hold the signed URL |
| Needed before the first apply | An app registration with no secret, from the stack's [prerequisites](../stacks/soar-servicenow-oidc-ase/prerequisites/README.md) | Nothing |
| Limit | 13 callers for one app: Microsoft limits the list of identities to 500 characters | The throttle |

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
| `AzureResourceManager` | The Sentinel API, requests for Sentinel to run the dispatcher, and callback URLs with `signed_url` |
| `AzureConnectors` | The Sentinel connector behind the dispatcher's trigger. Every region's by default, and `connectors_service_tag` narrows it to one |
| `AzureMonitor` | Incident rows through the data collection endpoint, workspace queries and the apps' telemetry. Not made with `monitor_private_link = true` |
| `ticket_system_address_prefixes` | ServiceNow. The stack requires it: the instance's address ranges, or `["Internet"]` for any public address (open question 2) |

All other outbound traffic is denied. A rule applies to the whole ASE subnet, not to a single app.

### Azure Monitor: no private link scope by default

The apps write incident rows, query the workspace and send telemetry to Azure Monitor's public
endpoints, signed in with Microsoft Entra ID, through the one outbound rule for the `AzureMonitor`
service tag. The Application Insights component takes no instrumentation key, and only the apps'
identities hold the roles that can write.

`monitor_private_link = true` builds an Azure Monitor private link scope (AMPLS) and sends that
traffic through its private endpoint instead:

| | `monitor_private_link = false` (default) | `monitor_private_link = true` |
| --- | --- | --- |
| Path to Azure Monitor | The outbound rule for the `AzureMonitor` service tag | A private endpoint in the private endpoint subnet. The outbound rule is not made |
| Private DNS zones | The three storage zones | Those, and `privatelink.monitor.azure.com`, `privatelink.oms.opinsights.azure.com`, `privatelink.ods.opinsights.azure.com` and `privatelink.agentsvc.azure-automation.net` |
| The scope | None | `ampls-<short>-<loc>-<env>-001`, holding the Sentinel workspace, the data collection endpoint and the Application Insights component. Ingestion is Private Only, queries are Open |
| Application Insights | Takes telemetry from public networks | Takes telemetry through the scope only |
| The workspace and the data collection endpoint | As `01-platform` built them | The same: they are linked to the scope, and their own public access is not changed, because Microsoft Sentinel's connectors and anything outside this network still use it |

It is off by default because of what the scope's DNS zones do. They answer for the global and
regional endpoints that every Azure Monitor resource shares, not only for the three resources in
the scope. Use the setting only where this network keeps its private DNS to itself. On shared
private DNS, the usual hub and spoke arrangement, every network on that DNS starts sending its
workspace queries and its telemetry to this scope's endpoint, and in Private Only mode traffic to a
resource that is not in the scope is blocked, in any subscription or tenant. One workload's scope
becomes everyone's. Microsoft's guidance is a single scope for each DNS, and a virtual network can
connect to only one scope
([Design your Azure Private Link setup](https://learn.microsoft.com/en-us/azure/azure-monitor/fundamentals/private-link-design)).

Set it before the first apply. Switched on in a running estate, the data collection endpoint
refused rows on and off for 11 minutes
([results](#application-insights-and-the-azure-monitor-private-link-scope-in-azure)). In a build
from nothing with it on, the first test after the apply recorded every row
([results](#joining-a-scope-in-azure)).

#### Joining a scope the estate already has

By default the setting builds a scope for this stack alone. An estate that already has a scope
names it in `monitor_private_link_scope_id`, and the stack joins that one:

| | A scope of its own (default) | The estate's scope (`monitor_private_link_scope_id`) |
| --- | --- | --- |
| The scope | Built: `ampls-<short>-<loc>-<env>-001`, ingestion Private Only, queries Open | Not built. The estate's is used, and its access modes are left as the estate set them |
| The workspace, the data collection endpoint and Application Insights | Linked to the stack's scope | Linked to the estate's scope, in whichever subscription and resource group it is |
| This network's private endpoint | Connects to the stack's scope | Connects to the estate's scope |
| Private DNS zones and outbound rules | The four Azure Monitor zones, linked to this network only. No rule for `AzureMonitor` | The same |
| What whoever runs Terraform needs | Nothing more | Two permissions on the estate's scope: `Microsoft.Insights/PrivateLinkScopes/ScopedResources/Write` and `Microsoft.Insights/PrivateLinkScopes/PrivateEndpointConnectionsApproval/action` |

Join when the estate's own networks reach Azure Monitor through a scope. In Private Only mode a
scope blocks traffic to a resource that is not in it, so the workspace has to be in the estate's
scope before those networks can query it or send to it. Joined, the estate has one scope to manage.
With a scope of its own, the stack's resources would have to be added to the estate's scope by hand
as well, which Azure allows.

| Microsoft's limit | What it means here |
| --- | --- |
| A virtual network connects to one scope | This network uses the estate's scope or its own, never both |
| A scope connects to up to 10 private endpoints | Joining takes one of the estate scope's ten |
| A resource connects to up to 100 scopes | The workspace can be in the estate's scope and in others |

This network still has its own private endpoint and its own DNS zones. Microsoft's guidance for
networks that are peered or share DNS is one private endpoint on a network the others can reach.
That arrangement is not built: the stack's network is not peered to another and uses no shared DNS.

The stack writes to the estate's scope through a second provider configuration, which takes the
subscription from the scope's resource id. Tested in Azure with a scope in another resource group
of the same subscription ([results](#joining-a-scope-in-azure)). A scope in another subscription is
not tested.

## Data

- The ledger gets a table private endpoint in the ASE network, which the stack creates. The apps
  reach the ledger through it, and the storage account's firewall does not apply to that traffic.
  The account itself stays as `01-platform` built it. By default that leaves its public endpoint
  on, behind a firewall that denies every network.
- `ledger_public_network_access_enabled = false` in `01-platform` turns the ledger's public endpoint
  off, so the private endpoint is the only way in. It is on by default, because a Consumption Logic
  App has no other way to reach the ledger, and a Consumption SOAR stack refuses to plan while it is
  off. With it off the firewall's rules allow nobody, so `01-platform` rejects `allow_runner_ip` and
  `ledger_allowed_address_prefixes` alongside it, and the ledger can be read only from inside the
  network. The switch has not been applied in Azure: the live test ran with the public endpoint on.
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
- Every app is linked to one Application Insights component, `appi-<short>-<loc>-<env>-001`, kept in
  the Sentinel workspace. The component takes no instrumentation key. An app sends its telemetry
  signed in with Microsoft Entra ID, and its identity holds the role Monitoring Metrics Publisher on
  the component. The ticket Logic App has no identity of its own, so it sends as the ticket
  identity. The telemetry leaves through the outbound rule for the `AzureMonitor` service tag, the
  rule the incident rows already use. In the live test the component was added to a running estate:
  all fourteen apps had sent telemetry within eight minutes, 922 rows in all, with no key in any
  app's settings.
- Azure adds two resources of its own beside the component, which are not in the Terraform state:
  an alert rule named `Failure Anomalies - <component>` and an action group named
  `Application Insights Smart Detection`, which by default emails the subscription's Monitoring
  Contributor and Monitoring Reader users. The stack leaves them as Azure made them. Its provider
  lets the resource group's delete remove them, so the stack is still destroyed in one run.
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

`soar-servicenow-oidc` and `soar-jira` are unchanged. The stack's diagrams are listed in its
[README](../stacks/soar-servicenow-oidc-ase/README.md#diagrams).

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

**Azure throttles the request for a callback URL.** With `signed_url`, every call between apps
starts with a request to Azure Resource Manager for the callee's callback URL. The App Service resource provider answers it,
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

The retry does not raise the limit. `app_call_authentication = "entra_id"`, the default, does not
ask Azure Resource Manager at all ([Calls between apps](#calls-between-apps)). With it, on an ASE, all 25
scenarios passed in one run:
[the results](#a-call-with-a-microsoft-entra-id-token-in-azure).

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

`entra_id` was tested twice on 23 December 2026: on an ASE with the whole SOAR, and on an ordinary
plan, where a trigger can be called from outside the network to see each refusal.

#### On an ASE

One estate was built from nothing with `app_call_authentication = "entra_id"`, tested against a
ServiceNow developer instance and destroyed in the same sitting.

| Check | Result |
| --- | --- |
| First apply | 377 resources in 47 minutes, with no error. The ASE took 14 minutes and the plan 16. No custom role and no role assignment for a callback URL was made |
| What each called app accepts | Read from the apps. Each responder and `skipped` name the dispatcher only. `sync` names the dispatcher and the sweep. `ticket-servicenow` names intake, the seven responders and `sync`. No client secret is set |
| The deployed definitions | Read from the apps. 17 steps call another app, across five apps. Each is one HTTP step with the caller's managed identity and the audience. No step asks Azure Resource Manager for a callback URL |
| `just e2e` | Passed at the first attempt, in 70 seconds |
| `just suite` | All 25 scenarios that run on this tier passed in one run of 24 minutes. With `signed_url` no single run had passed all 25 |
| A caller the called app does not name | The dispatcher was taken off one responder's list and an incident was raised. The dispatcher's call was refused (HTTP 403), its run ended Failed and the responder did not run. With the list put back, the next incident was worked |
| A call from the internet | Refused by the app's access restriction (HTTP 403), before any token is checked |
| Throttling | None seen. The run-log table held no step that asks for a callback URL and no throttled call. It began taking rows eleven minutes into the suite, so it covers the later part of that run and the tests after it |

A second estate was later built from nothing with no value set for `app_call_authentication`, so
`entra_id` by default: [Joining a scope, in Azure](#joining-a-scope-in-azure).

A run's inputs and outputs cannot be read from outside the network on an ASE: their links point at
the app's own host, which refuses public callers. A run's status, and each step's status and error,
are read through Azure Resource Manager as before.

#### On an ordinary plan

Three Logic App Standard apps on one WS1 plan, with no ASE and no private endpoint: a caller, a
callee with the authentication settings this tier writes, and a third app with a valid token that
the callee does not name. The caller's step was the step this tier renders. The estate was built,
tested and destroyed in 17 minutes.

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

### Application Insights and the Azure Monitor private link scope, in Azure

Both were added to the running `entra_id` estate on 23 December 2026, with one apply each.

| Step | Result |
| --- | --- |
| Application Insights, with `monitor_private_link = false` | An apply of 2 minutes: 15 resources added and the fourteen apps changed in place. `just e2e` passed after it. All fourteen apps sent telemetry within eight minutes, with no key in any app's settings |
| `monitor_private_link = true` | An apply of 3 minutes: the scope, its three links, its private endpoint and four DNS zones added, and the outbound rule for `AzureMonitor` removed. No app was changed |
| Telemetry after the switch | Kept arriving, with the component refusing telemetry from public networks |
| Workspace queries after the switch | `watch` and the sweep ran on their timers and succeeded |
| Incident rows after the switch | Refused on and off for the first 11 minutes. A write was answered HTTP 403 `PrivateLinkIdNotAllowed` ("Private link Id mismatch") half a minute, 3 minutes and 11 minutes after the apply, and accepted 7 minutes after it. From 16 minutes after the apply no write was refused: fifteen `just e2e` runs in a row passed, with all seven rows each |
| An incident raised while rows were refused | Its ticket was opened and noted on the incident. Its dispatcher and responder runs ended Failed at the row they could not write, and each left a comment on the incident. Half an hour later the sweep drove both such incidents again: the rows were written, and the ticket was found by its correlation id, so no second one was opened |
| Destroy | The first destroy removed 403 of 404 resources in 25 minutes and stopped at the SOAR resource group, which still held the alert rule and action group Azure adds beside the component ([Observability](#observability)). With the provider setting that lets the group's delete take them, the destroy finished |

The refusals came through the private endpoint: the zone already held the data collection
endpoint's own name, and the scope already listed it as linked. The data collection endpoint did not
yet accept the link everywhere. Its own `privateLinkScopedResources` property stayed empty after the
writes worked, so it is not a sign to wait for. This is why the setting belongs in the first apply,
where the link is made about 40 minutes before any app exists.

Not tested: switching it off again. A build from nothing with the scope on, and `just suite` with
it on, are under [Joining a scope, in Azure](#joining-a-scope-in-azure).

### Joining a scope, in Azure

One estate was built from nothing on 23 and 24 December 2026 with `monitor_private_link = true` and
`monitor_private_link_scope_id` naming a scope in another resource group of the same subscription.
That scope had ingestion Private Only and queries Open, and held nothing. `app_call_authentication`
was left at its default, `entra_id`. The workspace was the primary one in the Defender portal.

| Check | Result |
| --- | --- |
| First apply | 403 resources in 44 minutes, with no error and nothing destroyed. The ASE's plan took 16 minutes |
| The scope | None built. The workspace, the data collection endpoint and the component were each added to the named scope in under 15 seconds |
| The private endpoint | Created in 52 seconds and approved by the scope with no manual step. One identity ran Terraform and had Owner over both |
| The scope's access modes | The same after the apply as before it |
| DNS and outbound rules | 12 records in `privatelink.monitor.azure.com` and one in each of the other three zones. No outbound rule for `AzureMonitor` |
| `just e2e` | Passed in the first run, which started half a minute after the apply ended. All seven rows were recorded |
| Telemetry | All fourteen apps had sent telemetry by the end of that run. The component refuses public ingestion |
| Calls between apps | Every call used a Microsoft Entra ID token, with no setting made for it. Ten apps were given a sign-in configuration and no role for a callback URL was made |
| `just suite` | 24 of the 25 scenarios that run on this tier passed in one run of 31 minutes. The other, `rehearsal-identity`, failed in the test tool and not in the apps ([why](defender-testing.md#enterprise-tier-in-a-defender-portal-workspace-24-december-2026)) |
| Ledger | 31 incidents received and 31 tickets opened. 30 closed, and one deleted by its test |
| Calls to the dispatcher | 92, each allowed by its `AzureSentinel` rule, incidents Defender made included. None was refused |
| Destroy | All 403 resources in 23 minutes, with no error, the three links into the scope and the private endpoint included. The scope is not in the stack's state and was left in place |

Not tested: a scope in another subscription, a scope whose owner approves private endpoints by
hand, and taking the setting off again.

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
   It works in Azure on an ASE
   ([results](#a-call-with-a-microsoft-entra-id-token-in-azure)) and is the stack's default. One
   thing is left: a callee still takes its signed URL.
   With `entra_id` no app is given the role to read another app's signed URL, so that leaves
   someone who can both manage the app in Azure and reach it inside the network. Switching the
   signed URL off works, through a property Microsoft does not document for Logic App Standard.
   Whether to depend on it is open.
