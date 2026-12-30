# soar-servicenow-oidc-ase

The complete SOAR on the enterprise tier, with ServiceNow as the ticket system. It runs the same
Logic Apps as [soar-servicenow-oidc](../soar-servicenow-oidc/README.md), from the same definitions.
Each one is the single workflow of a Logic App Standard app, in an External App Service Environment
v3 (ASE) inside a virtual network that this stack builds. `ticket-servicenow` signs in to the
instance with a managed identity, and no secret is stored.

The stack has been applied in Azure, tested against ServiceNow and destroyed.
[docs/enterprise-tier.md](../../docs/enterprise-tier.md) has the design, the
[live test results](../../docs/enterprise-tier.md#live-test-results), the limits found and the open
questions.

![Libre DevOps - Enterprise SOAR with ServiceNow Diagram](docs/diagrams/export/soar-servicenow-oidc-ase-Overview.svg)

## How it differs from soar-servicenow-oidc

| | soar-servicenow-oidc | soar-servicenow-oidc-ase |
| --- | --- | --- |
| Hosting | Consumption Logic Apps | One Logic App Standard app for each workflow, on one Isolated v2 plan |
| Network | Microsoft's shared service | Your virtual network, with a network security group on each subnet |
| Who can call the dispatcher | Any address, with the trigger's signed URL | The `AzureSentinel` service tag, with the signed URL |
| Who can call intake | Any address, with the trigger's signed URL | The `ActionGroup` service tag and any address ranges you name, with the signed URL |
| One Logic App calling another | The built-in Workflow action | An HTTPS request to the called app's private endpoint. By default the caller sends a Microsoft Entra ID token for its own identity. With `app_call_authentication = "signed_url"` it first reads the called app's signed callback URL instead. See [Calls between apps](#calls-between-apps) |
| The ledger | Through its firewall, one rule for each Logic App | Through a private endpoint in this network |
| Outbound traffic | From addresses shared with every Consumption Logic App in the region | From the ASE subnet, to named destinations only |
| Cost with no incidents | A few US dollars a month | About GBP 0.85 an hour, for as long as the ASE exists |

The workflow definitions, the ledger, the correlation id, the rows in `SocIncidents_CL`, the
automation rules' conditions and the ServiceNow sign-in are the same in both. An app has the name
its Consumption Logic App has, so run history and rows read the same on either tier.

## What it builds

`network.tf` builds the network. [modules/soar](../../modules/soar/README.md) renders the workflows
and creates the ticket identity, the role assignments and the automation rules.
[modules/soar-standard-hosting](../../modules/soar-standard-hosting/README.md) builds the apps.
`upstream.tf` looks up what `01-platform` created, by name.

| Resource | Name | Purpose |
| --- | --- | --- |
| Resource group | `rg-<short>-<loc>-<env>-002` | The apps, their storage, the ticket identity and the connection. Every SOAR stack uses this name. |
| Resource group | `rg-<short>-<loc>-<env>-003` | The network and the ASE. |
| Virtual network | `vnet-<short>-<loc>-<env>-001` | Two subnets: one delegated to the ASE, one for private endpoints. |
| Network security groups | `nsg-ase-...`, `nsg-pep-...` | One for each subnet. See [Network rules](#network-rules). |
| Private DNS zones | `privatelink.blob`, `.queue` and `.table.core.windows.net` | For the storage private endpoints. In a hub and spoke estate these belong in the hub. |
| ASE | `ase-<short>-<loc>-<env>-001` | External, with private endpoints allowed on its apps. |
| Private endpoint | `ledger-table` | How the apps reach the ledger that `01-platform` owns. The apps do not use the ledger's public endpoint, which `ledger_public_network_access_enabled = false` in `01-platform` turns off. |
| Application Insights | `appi-<short>-<loc>-<env>-001` | Every app's telemetry, kept in the Sentinel workspace. Azure adds an alert rule (`Failure Anomalies - <component>`) and an action group (`Application Insights Smart Detection`) beside it, which this stack does not manage. |
| Azure Monitor private link scope and its private endpoint | `ampls-<short>-<loc>-<env>-001` | Only with `monitor_private_link = true`: the apps then reach the workspace, the data collection endpoint and Application Insights through a private endpoint. Off by default, for [this reason](../../docs/enterprise-tier.md#azure-monitor-no-private-link-scope-by-default). With `monitor_private_link_scope_id` no scope is built: the endpoint connects to a scope the estate already has, and the three are added to it. |
| Plan, apps and what each app needs | | Fourteen apps with the default responders. [modules/soar-standard-hosting](../../modules/soar-standard-hosting/README.md#what-it-deploys) lists them. |
| Ticket identity, role assignments, automation rules | | As on the get-started tier. |

## Network rules

The ASE subnet accepts HTTPS from outside the network from two service tags only. Each app's own
access restriction then allows its one caller, or nobody.

| Direction | Allowed | Used for |
| --- | --- | --- |
| Inbound | `VirtualNetwork` on 80 and 443 | Traffic from inside the network |
| Inbound | `AzureLoadBalancer` on 80 | The ASE's health probe |
| Inbound | `AzureSentinel` on 443 | Microsoft Sentinel running the dispatcher |
| Inbound | `ActionGroup` on 443 | An Azure Monitor action group calling intake |
| Inbound | `intake_allowed_caller_ips` on 443, when set | Intake's other callers |
| Inbound | The ASE subnet on 20000 to 30000 | Traffic between the plan's instances |
| Outbound | The ASE subnet | The ASE's own traffic |
| Outbound | The private endpoint subnet on 443 | The ledger, host storage, the package account and the called apps |
| Outbound | `AzureActiveDirectory` on 443 | Managed identity tokens |
| Outbound | `AzureResourceManager` on 443 | The Sentinel API, requests for Sentinel to run the dispatcher, and callback URLs with `signed_url` |
| Outbound | `AzureConnectors` on 443 | The Sentinel connector behind the dispatcher's trigger |
| Outbound | `AzureMonitor` on 443, unless `monitor_private_link` is true | Rows for `SocIncidents_CL`, the workspace queries of the sweep and watch, and the apps' telemetry |
| Outbound | `ticket_system_address_prefixes` on 443 | ServiceNow |

All other outbound traffic is denied. An outbound rule applies to the whole ASE subnet, not to one
app. The private endpoint subnet accepts HTTPS from the ASE subnet only.

`ticket_system_address_prefixes` has no default, so the one rule that lets traffic leave for the
internet is a decision. Name the address ranges ServiceNow publishes for your instance.
`["Internet"]` allows any public address, for an estate that filters outbound traffic at its own
firewall.

![Libre DevOps - Enterprise SOAR with ServiceNow Network Ingress Diagram](docs/diagrams/export/soar-servicenow-oidc-ase-Network-ingress.svg)

![Libre DevOps - Enterprise SOAR with ServiceNow Network Egress Diagram](docs/diagrams/export/soar-servicenow-oidc-ase-Network-egress.svg)

## Calls between apps

`app_call_authentication` chooses how an app knows which app is calling it. No secret is stored
either way. [docs/enterprise-tier.md](../../docs/enterprise-tier.md#calls-between-apps) has the
design of both.

| | `entra_id` (the default) | `signed_url` |
| --- | --- | --- |
| How a call is made | The caller posts to the called app's own address with a Microsoft Entra ID token for its own managed identity | The caller asks Azure Resource Manager for the called app's signed callback URL, then posts to it |
| What lets a caller in | The called app's App Service authentication, which accepts a token only from the apps that call it | A custom role on the called app, for that one action |
| Under a burst of incidents | Nothing is asked of Azure Resource Manager | Azure throttles the request for the URL for a whole subscription, so a call can wait for minutes |
| Needed first | `app_call_audience`, from this stack's [prerequisites](prerequisites/README.md): an app registration with no secret | Nothing |
| Limit | An app can be called by at most 13 apps | The throttle |

Both have been tested in Azure on an ASE
([results](../../docs/enterprise-tier.md#a-call-with-a-microsoft-entra-id-token-in-azure)).
`entra_id` is the default because it asks nothing of Azure Resource Manager: with `signed_url` no
single run of the test suite passed every scenario, and with `entra_id` one did. With `entra_id` a
called app still accepts its signed URL as well. Changing from one to the other is one apply. It
restarts the apps, so apply between test runs, not during one.

![Libre DevOps - Enterprise SOAR with ServiceNow Calls Between Apps Diagram](docs/diagrams/export/soar-servicenow-oidc-ase-Calls-between-apps.svg)

## Requirements

[docs/servicenow.md](../../docs/servicenow.md) covers the ServiceNow setup, in order. The stack
uses the same app registration as `soar-servicenow-oidc`, created by that stack's
[prerequisites](../soar-servicenow-oidc/prerequisites/README.md). Someone who can create app
registrations applies them once for each environment. Calls between apps need an app registration
too, with no secret, from this stack's own [prerequisites](prerequisites/README.md). The stack has
four variables to set:

| Variable | What it is |
| --- | --- |
| `servicenow_instance_url` | The instance URL, such as `https://example.service-now.com`, with no trailing slash. |
| `servicenow_audience` | The audience the ticket identity requests a Microsoft Entra ID token for: `api://<application id>` of that app registration. It is the prerequisites' `servicenow_audience` output. |
| `ticket_system_address_prefixes` | Where the apps may reach ServiceNow on HTTPS: the instance's address ranges, such as `["203.0.113.0/24"]`, or one service tag. See [Network rules](#network-rules). |
| `app_call_audience` | The audience one app requests a Microsoft Entra ID token for to call another: `api://<application id>`, the `app_call_audience` output of this stack's prerequisites. Not needed with `app_call_authentication = "signed_url"`. |

Whatever runs Terraform also needs:

| Requirement | Why |
| --- | --- |
| The Azure CLI, signed in as the same identity | It signs the read-only link each app takes its workflow from. `package_sas_type = "service"` signs with an account key instead. |
| A public address the package storage account can allow | The runner uploads each workflow. `allow_runner_ip` (on by default) looks the address up and allows it. |

A storage firewall ignores an address rule for a caller in the account's own region. A runner hosted
in the estate's region needs a path inside the network, with `allow_runner_ip = false`.

Microsoft's UnifiedActions service principal must be in the tenant before the first apply, as on the
get-started tier. See [docs/defender.md](../../docs/defender.md).
`defender_unified_actions = false` leaves its role out.

## Deployment

Apply it after the numbered stacks. An ASE takes one write at a time, so the fourteen apps are
created one after another. The first apply took 44 minutes in the live test, and a change to the
definitions took 4. If the plan has not finished in about 30 minutes, its create may have been
left unfinished by a gateway timeout: [Limits found](../../docs/enterprise-tier.md#limits-found)
says how to tell and how to recover without rebuilding the ASE. A change restarts the apps it
touches, so apply between test runs, not during one.

```sh
just soar=servicenow-oidc apply prerequisites       # run once, first: the app registration for ServiceNow
just soar=servicenow-oidc-ase apply prerequisites   # run once: the app registration for calls between apps
just soar=servicenow-oidc-ase apply soar
just servicenow-setup                               # the instance accepts the new ticket identity
```

To tear it down: `just soar=servicenow-oidc-ase destroy soar`.

An environment can have only one SOAR stack at a time, because the SOAR stacks give their resources
the same names. To move an environment from the get-started tier, destroy `soar-servicenow-oidc`
first. The ticket identity is created again with a new object id, so run `just servicenow-setup`
after the apply, and `just servicenow-teardown` to deactivate the user of the old identity.

## Cost

Prices are UK South retail, pay as you go, before tax.

| | Per hour | Per month |
| --- | --- | --- |
| ASE v3, one I1v2 instance | GBP 0.43 | GBP 314 |
| 54 private endpoints | GBP 0.41 | GBP 300 |

The ASE bills for one instance for every hour it exists, whether or not an incident arrives. Host
storage and logs are extra. Destroy a test environment in the same sitting.

## Variables

Every variable has a default except the three above. The ServiceNow variables, `responders`,
`skipped`, `ticket_destinations`, `sweep`, `watch` and `automation_rule_order` are the same as in
[soar-servicenow-oidc](../soar-servicenow-oidc/README.md#requirements). These are specific to this
stack:

| Variable | Default | What it is |
| --- | --- | --- |
| `address_space` | `10.40.0.0/22` | Address space of the virtual network. |
| `application_insights_daily_data_cap_gb` | none | The most the apps' Application Insights component takes in a day, in GB. With none, only the workspace's daily cap applies. |
| `ase_subnet_prefix` | `10.40.0.0/24` | The ASE's subnet. Microsoft recommends a /24. |
| `private_endpoint_subnet_prefix` | `10.40.1.0/24` | The private endpoint subnet. |
| `plan_sku_name` | `I1v2` | Size of the plan. `I1mv2` has twice the memory. |
| `connectors_service_tag` | `AzureConnectors` | The service tag for Microsoft's managed connectors. `AzureConnectors.UKSouth`, for example, allows one region only. |
| `deny_other_outbound` | `true` | Denies every outbound destination the rules do not name. |
| `allow_runner_ip` | `true` | Allows the public address of whatever runs Terraform to upload to the package storage account. |
| `app_call_authentication` | `entra_id` | How one app calls another: `entra_id` or `signed_url`. See [Calls between apps](#calls-between-apps). |
| `app_call_audience` | none | `api://<application id>` of the app registration that stands for calls between the apps: the prerequisites' `app_call_audience` output. Required with `entra_id`. |
| `intake_allowed_caller_ips` | `[]` | Address ranges allowed to call intake as well as Azure Monitor's action groups. Empty lets in nobody else. |
| `package_sas_type` | `user_delegation` | How the link an app takes its workflow from is signed. |
| `diagnostic_log_categories` | `["WorkflowRuntime", "AppServiceIPSecAuditLogs"]` | The log categories each app sends to the workspace: the run history and the firewall log. Empty sends all of them, which adds the host's own logs (about six times the size of the run history). |
| `monitor_private_link` | `false` | Build an Azure Monitor private link scope and send incident rows, workspace queries and telemetry through its private endpoint, with no outbound rule to Azure Monitor's public addresses. Use `true` only where this network keeps its private DNS to itself, and set it before the first apply ([why](../../docs/enterprise-tier.md#azure-monitor-no-private-link-scope-by-default)). |
| `monitor_private_link_scope_id` | none | With `monitor_private_link = true`: the resource id of an Azure Monitor private link scope the estate already has, in any subscription. The stack joins it and builds none of its own. See [Joining a scope the estate already has](../../docs/enterprise-tier.md#joining-a-scope-the-estate-already-has). |
| `ticket_identity_assignment_restrictions` | `["Microsoft.Web/sites"]` | The resource types the ticket identity can be assigned to. |

`Microsoft.Web/sites` is the type of every web app and function app as well as a Logic App Standard
app, so this restriction is broader than on the get-started tier. Who can assign the identity
(Managed Identity Operator on it) is the control that matters.

## Outputs

| Output | What it is |
| --- | --- |
| `ticket_identity_principal_id` | The ticket identity's object id. ServiceNow maps this value to a user. |
| `ticket_identity_client_id`, `ticket_identity_id` | The same identity's client id and resource id. |
| `ticket_identity_assignment_restrictions` | The resource types the identity can be assigned to, as Azure returns them. |
| `workflow_names`, `workflow_ids` | The apps. Each holds one workflow of the same name. |
| `dispatcher_playbook_id` | The id Microsoft Sentinel runs the dispatcher by: the app's id, then `/workflows/` and the workflow's name. |
| `default_hostnames` | Each app's host name. |
| `app_call_authentication` | How one app calls another: `entra_id` or `signed_url`. |
| `app_callers` | For each app another app calls, the apps that call it. With `entra_id` these are the only identities it lets in. |
| `callee_private_ip_addresses` | The private address of each app another app calls. |
| `app_telemetry_identities`, `application_insights_id` | What each app sends its telemetry as, and the Application Insights component it sends it to. |
| `automation_rule_ids` | The automation rules that run the dispatcher. |
| `monitor_private_link_scope_id` | The Azure Monitor private link scope the apps reach Azure Monitor through: the one the stack built, or the estate's. Null unless `monitor_private_link` is true. |
| `app_service_environment_id`, `virtual_network_id` | The ASE and the network. |
| `resource_group_name`, `resource_group_id`, `network_resource_group_name` | The resource groups. |

## Observability

Each app sends its logs to the Sentinel workspace. Run history is in `LogicAppWorkflowRuntime`, and
what each app's access restriction allowed or denied is in `AppServiceIPSecAuditLogs`.

Each app is also linked to one Application Insights component, `appi-<short>-<loc>-<env>-001`, kept
in the same workspace. The component takes no instrumentation key: an app sends its telemetry signed
in as its identity ([Observability](../../docs/enterprise-tier.md#observability)).

`03-observability` reads Consumption run history only. Its dashboard panels and its failed-run alert
do not read `LogicAppWorkflowRuntime` yet, and its action group does not call intake on this tier.

## Diagrams

The diagrams are draw.io pages in [docs/diagrams/soar-servicenow-oidc-ase.drawio](docs/diagrams/soar-servicenow-oidc-ase.drawio).
Edit the file in draw.io, then run `just diagrams` to export each page to `docs/diagrams/export` as
an SVG with the diagram embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/soar-servicenow-oidc-ase-Overview.svg) | What the stack builds: the 14 apps in the ASE subnet, the private endpoints, the storage accounts and the two automation rules. Also what it uses from `01-platform`, and where the SIRs go. |
| [Incident to ticket](docs/diagrams/export/soar-servicenow-oidc-ase-Incident-to-ticket.svg) | How one incident becomes a SIR, call by call, and what the dispatcher decides. |
| [Responders](docs/diagrams/export/soar-servicenow-oidc-ase-Responders.svg) | Which responder app handles which product, in what order, what each adds to the SIR, and which incidents go to `skipped`, which raises no SIR. |
| [Sync and sweep](docs/diagrams/export/soar-servicenow-oidc-ase-Sync-and-sweep.svg) | How a change to the incident reaches the SIR, what `sync` sends to ServiceNow, and how the two timers re-run an incident. |
| [Ticket sign-in](docs/diagrams/export/soar-servicenow-oidc-ase-Ticket-sign-in.svg) | How `ticket-servicenow` signs in with no secret, what ServiceNow trusts, how the identity is restricted, and who sets up each part. |
| [Permissions](docs/diagrams/export/soar-servicenow-oidc-ase-Permissions.svg) | Every role assignment the stack creates, with its principal and scope, and the roles only this tier needs. |
| [Network ingress](docs/diagrams/export/soar-servicenow-oidc-ase-Network-ingress.svg) | What can reach each app: Microsoft Sentinel to the dispatcher, action groups and named ranges to intake, and one app to another at a private endpoint. Everything else is refused. |
| [Network egress](docs/diagrams/export/soar-servicenow-oidc-ase-Network-egress.svg) | What the apps can reach outbound, by NSG rule, and the Azure Monitor private link scope, an option that is off by default. |
| [Calls between apps](docs/diagrams/export/soar-servicenow-oidc-ase-Calls-between-apps.svg) | How one app calls another, for each value of `app_call_authentication`: `entra_id` and `signed_url`, side by side. |
