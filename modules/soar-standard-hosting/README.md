# soar-standard-hosting

Hosts the SOAR's Logic Apps on Logic App Standard: one app for each workflow, on one Isolated v2
plan in an App Service Environment v3 (ASE). Only an enterprise tier stack calls this module. The
get-started stacks do not, so they download none of its modules.

[modules/soar](../soar/README.md) renders the workflows and creates everything that does not depend
on where they run: the ticket identity, the role assignments and the automation rules. Its
`standard_apps` output describes each app. This module builds the apps from that description and
returns their ids and identities, which `modules/soar` takes back in its `standard` input.
[docs/enterprise-tier.md](../../docs/enterprise-tier.md) has the design.

The module's tests are plans with mocked providers. It has been applied in Azure with the ASE stack
([live test results](../../docs/enterprise-tier.md#live-test-results)).

## Usage

```hcl
module "soar" {
  source = "../../modules/soar"

  # ...the same inputs as on the get-started tier, and:
  hosting = "standard"
  standard = {
    logic_app_ids          = module.hosting.logic_app_ids
    identity_principal_ids = module.hosting.identity_principal_ids
    deployment_ids         = module.hosting.deployment_ids
  }
}

module "hosting" {
  source = "../../modules/soar-standard-hosting"

  resource_group_id   = module.soar.resource_group_id
  resource_group_name = "rg-ldo-uks-dev-002"
  location            = "uksouth"

  apps = module.soar.standard_apps

  app_service_environment_id = module.app_service_environment.ids["ase-ldo-uks-dev-001"]
  app_host_suffix            = "ase-ldo-uks-dev-001.p.azurewebsites.net"
  plan_name                  = "asp-ldo-uks-dev-001"

  virtual_network_id         = module.network.vnet_id
  virtual_network_name       = "vnet-ldo-uks-dev-001"
  private_endpoint_subnet_id = module.network.subnet_ids["snet-pep-vnet-ldo-uks-dev-001"]
  private_dns_zone_ids       = module.private_dns_zones.private_dns_zone_ids

  storage_account_name_prefix = "saldouksdev"
  log_analytics_workspace_id  = local.upstream.workspace_id
}
```

The two modules read each other's outputs. Terraform orders resources, not module calls, so this
plans as long as neither call has a `depends_on` that names the other.
[stacks/soar-servicenow-oidc-ase](../../stacks/soar-servicenow-oidc-ase/README.md) is the complete
example, with the network and the ASE.

## What it deploys

Counts are for the seven default responders, which make fourteen apps.

| Resource | Count | Purpose |
| --- | --- | --- |
| App Service plan | 1 | The Isolated v2 plan every app shares. |
| Logic App Standard apps | 14 | One for each workflow, with the workflow's name. Each has its own identity, except the ticket Logic App, which signs in as the ticket identity. |
| Host storage accounts | 14 | One for each app, for its run state. No account key, and closed to the public network. |
| Host storage identities | 14 | `id-<app>-host-storage`, which the app's host uses to reach its storage. The `logic-app-standard` module creates them. |
| Package storage account | 1 | Where each workflow is uploaded before its app takes it. Closed to the public network except for the addresses in `package_allowed_ip_addresses`. |
| Private endpoints | 53 | Blob, queue and table for each host storage account (42), blob for the package account (1), and one for each app another app calls (10). |
| Private DNS zones | 10 | One for each called app, named exactly its host name and linked to the network. |
| API connection | 1 | `azuresentinel`, in the form Standard uses (V2), with an access policy for the dispatcher's identity. |
| App Service authentication settings | 10 | One for each app another app calls. With `app_call_authentication = "entra_id"` it accepts a Microsoft Entra ID token from the apps that call this one and from no other identity. With `signed_url` it is written switched off. |
| Custom role | 1 | With `signed_url` only. Reads a workflow trigger's callback URL, and nothing else. |
| Role assignments | 34 | With `signed_url`, the custom role for each caller on each app it calls (19). Storage Blob Data Contributor on the package account for whatever runs Terraform (1). Monitoring Metrics Publisher on the Application Insights component for each app's own identity (13) and for the ticket identity (1). |
| Diagnostic settings | 14 | Each app's logs to the workspace. |
| Application Insights component | 1 | Every app's telemetry, kept in the workspace. It takes no instrumentation key: an app sends its telemetry signed in as its identity. |
| Workflow deployments | 14 | Each app's `workflow.json`, `parameters.json` and, for the dispatcher, `connections.json`. |

## Inbound access

Each app keeps its public address, behind an access restriction that denies by default.

| App | Allowed from outside the network |
| --- | --- |
| `dispatcher` | The `AzureSentinel` service tag |
| `intake` | The `ActionGroup` service tag, and any address ranges in its `inbound_ip_addresses` |
| Every other app | Nothing |

An app that another app calls has a private endpoint. The access restriction does not apply to
traffic through a private endpoint, so a called app is reached from inside the network only. Being
inside the network is not enough to call it. With `signed_url` the caller also needs the custom role
on that app to read its callback URL. With `entra_id` the caller's identity has to be on that app's
list of allowed identities. The pairs come from the definitions (each app's `callees`), so a call
added to a template is let in, and gets its private endpoint, without a second list to maintain.
Every app's scm site denies all traffic.

## Requirements

| Requirement | Why |
| --- | --- |
| An External ASE v3 that allows private endpoints on its apps | Microsoft Sentinel calls the dispatcher from outside the network. |
| Private DNS zones for blob, queue and table storage, linked to the network | The apps reach their host storage and the package account by private endpoint. |
| `storage_use_azuread = true` on the azurerm provider | The package account has no account key by default. |
| The Azure CLI, signed in as whatever runs Terraform | It signs the read-only link an app takes its workflow from (`package_sas_type = "user_delegation"`). Set `service` to sign with the account key instead. |
| A network path from the runner to the package account | The runner uploads each workflow. Name its public address in `package_allowed_ip_addresses`, or run inside the network. |

A storage firewall ignores an address rule for a caller in the account's own region. A runner hosted
in that region needs a path inside the network.

An ASE takes one write at a time, so the apps are created one after another. Allow about an hour
for the first apply.

## Variables

Required inputs:

| Variable | What it is |
| --- | --- |
| `resource_group_id`, `resource_group_name` | The SOAR resource group that `modules/soar` creates: its id, and its name, which the custom role carries in its own name. |
| `location` | The region of the ASE. |
| `apps` | The apps to build: the `standard_apps` output of `modules/soar`. |
| `application_insights_name` | Name of the Application Insights component every app sends its telemetry to. |
| `app_service_environment_id` | Resource id of the ASE. |
| `app_host_suffix` | What follows an app's name in its host name. For an External ASE it is `<ASE name>.p.azurewebsites.net`. |
| `plan_name` | Name of the App Service plan. |
| `virtual_network_id`, `virtual_network_name` | The network each called app's DNS zone is linked to. |
| `private_endpoint_subnet_id` | The subnet the private endpoints go in. |
| `private_dns_zone_ids` | Resource ids of the storage private DNS zones, keyed by zone name. |
| `storage_account_name_prefix` | What every storage account name starts with, such as `saldouksdev`. At most 16 lowercase letters and digits. |
| `log_analytics_workspace_id` | The workspace the apps' logs go to. |

Optional inputs:

| Variable | Default | What it is |
| --- | --- | --- |
| `app_call_authentication` | `signed_url` | How an app another app calls knows its caller: `signed_url` (a role to read its callback URL) or `entra_id` (a Microsoft Entra ID token, checked by App Service authentication). It must be the choice `modules/soar` was given in `app_calls`. With `entra_id` an app can have at most 13 callers. |
| `app_call_audience` | none | `api://<application id>` of the app registration that stands for calls between the apps. Required with `entra_id`. |
| `application_insights_daily_data_cap_gb` | none | The most the Application Insights component takes in a day, in GB. With none, only the workspace's daily cap applies. |
| `application_insights_internet_ingestion_enabled` | `true` | Whether the component takes telemetry from public networks. `false` only when it is linked to an Azure Monitor private link scope the apps reach through a private endpoint. |
| `microsoft_entra_authority` | `https://login.microsoftonline.com` | What the issuer a called app accepts tokens from is built from. Change it only for a national cloud. |
| `plan_sku_name` | `I1v2` | Size of the plan. `I1mv2` has twice the memory. |
| `package_allowed_ip_addresses` | `[]` | Public addresses allowed to upload to the package account. Empty turns its public network access off. |
| `package_sas_type` | `user_delegation` | How the link an app takes its workflow from is signed. |
| `diagnostic_log_categories` | `["WorkflowRuntime", "AppServiceIPSecAuditLogs"]` | The log categories each app sends to the workspace: the run history and the firewall log. Empty sends all of them, which adds the host's own logs (about six times the size of the run history). |
| `dependency_ids` | `[]` | Resource ids the apps wait for before their first start, such as the DNS zones' links to the network. |
| `sentinel_connection_name` | `azuresentinel` | Name of the dispatcher's connection. |
| `app_settle_wait` | `60s` | The wait between an app's diagnostic setting and its workflow deployment. Creating the setting restarts the app's deployment service. |
| `package_role_wait` | `180s` | The wait between the runner's role on the package account and the first upload. |
| `tags` | `{}` | Tags for every resource. |

`variables.tf` describes each one in full.

## Storage account names

A storage account name holds at most 24 lowercase letters and digits, which an app's name does not
fit. Each host storage account is named `storage_account_name_prefix` plus eight characters of a
hash of the app's name, so the name stays the same for as long as the app keeps its name, and adding
a responder does not rename another app's account. The account's title in the portal says which app
it belongs to. The package account is the prefix plus `pkg`.

## Outputs

| Output | What it is |
| --- | --- |
| `logic_app_ids`, `identity_principal_ids`, `deployment_ids` | Each app's resource id, its own identity's object id and its workflow deployment's id, keyed by the app's name. `modules/soar` takes these in `standard`. |
| `app_call_authentication` | How an app another app calls knows its caller. |
| `app_callers` | For each called app, the apps that call it. |
| `app_telemetry_identities` | What each app sends its telemetry as: `SystemAssigned` for its own identity, `UserAssigned` for the identity it signs in as. |
| `application_insights_id` | Resource id of the Application Insights component. |
| `callback_readers` | For each caller, the apps it calls. |
| `callback_role_definition_id` | The custom role. Null with `entra_id`. |
| `callee_private_ip_addresses` | The private address of each called app. |
| `default_hostnames` | Each app's host name. |
| `host_storage_account_ids`, `package_storage_account_id` | The storage accounts. |
| `sentinel_connection_id` | The dispatcher's connection. |
| `service_plan_id` | The App Service plan. |

## Modules used

All come from the Terraform Registry, under `libre-devops`:

| Module | Version | Used for |
| --- | --- | --- |
| `logic-app-standard/azapi` | `~> 5.1` | The plan, the apps, their host storage and their authentication settings |
| `logic-app-standard-workflows/azapi` | `~> 5.4` | Each app's workflow |
| `application-insights/azurerm` | `~> 5.1` | The Application Insights component |
| `storage-account/azurerm` | `~> 5.4` | The package account |
| `private-endpoint/azurerm` | `~> 5.1` | The private endpoints |
| `private-dns-zone/azurerm`, `private-dns-records/azurerm` | `~> 5.2`, `~> 5.0` | Each called app's zone and record |
| `api-connection/azapi` | `~> 5.1` | The dispatcher's connection |
| `role-assignment/azurerm` | `~> 5.1` | The custom role and its assignments, the package account's role, and the ticket identity's role on the Application Insights component |
| `diagnostic-settings/azurerm` | `~> 5.1` | The apps' logs |
