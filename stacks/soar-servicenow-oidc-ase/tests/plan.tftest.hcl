# Plans the stack with every provider mocked: no Azure sign-in and nothing created. It proves the
# stack plans from nothing, finds the platform by the names 01-platform gives things, builds one
# Logic App Standard app for each workflow and lets each app be reached only by its own caller.
# What modules/soar does with its settings is tested in modules/soar/tests.

mock_provider "azurerm" {}
mock_provider "azapi" {}

# The second azurerm configuration, which writes to the Azure Monitor private link scope alone.
mock_provider "azurerm" {
  alias = "monitor_private_link_scope"
}
mock_provider "azuread" {}
mock_provider "time" {}

# The link an app takes its workflow from is signed by the Azure CLI, which a test does not run.
mock_provider "local" {
  mock_ephemeral "local_command" {
    defaults = {
      exit_code = 0
      stdout    = "sv=2025-01-01&sp=r&sig=made-up\n"
    }
  }
}

# The public address of whatever runs Terraform is looked up over the network, which a test does not do.
override_module {
  target = module.runner_ip[0]
  outputs = {
    public_ip_address = "203.0.113.7"
  }
}

# The App Service Environment module warns whenever an environment is External, and a test counts
# a module's warning as a failure that a run cannot say it expects. This environment is External on
# purpose: Microsoft Sentinel calls the dispatcher from outside the network. So the module stands
# in here with the one output the stack reads. terraform validate still checks what it is given.
override_module {
  target = module.app_service_environment
  outputs = {
    ids = {
      "ase-ldo-uks-default-001" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Web/hostingEnvironments/ase-ldo-uks-default-001"
    }
  }
}

override_data {
  target = module.soar.data.azurerm_client_config.current
  values = {
    subscription_id = "00000000-0000-0000-0000-000000000000"
    tenant_id       = "11111111-1111-1111-1111-111111111111"
  }
}

# Two modules check, after a plan, things a mocked plan cannot know: whether each storage endpoint
# found its DNS zone, and how large each workflow's package is. A test counts a check it cannot
# evaluate as a failure, so both stand in here with the outputs the hosting module reads.
# terraform validate still checks what each is given.
override_module {
  target = module.hosting.module.storage_private_endpoints
  outputs = {
    ids = {
      "package-blob" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Network/privateEndpoints/pep-package-blob"
    }
  }
}

override_module {
  target = module.hosting.module.workflows
  outputs = {
    deployment_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/sites/app/extensions/ZipDeploy"
  }
}

# Whatever runs Terraform: it is given the role to upload the workflows.
override_data {
  target = module.hosting.data.azurerm_client_config.current
  values = {
    object_id = "66666666-6666-6666-6666-666666666666"
  }
}

override_data {
  target = module.soar.data.azuread_service_principal.sentinel[0]
  values = {
    object_id = "33333333-3333-3333-3333-333333333333"
  }
}

override_data {
  target = module.soar.data.azuread_service_principals.unified_actions[0]
  values = {
    object_ids = ["55555555-5555-5555-5555-555555555555"]
  }
}

override_data {
  target = data.azurerm_resource_group.platform
  values = {
    id   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001"
    name = "rg-ldo-uks-default-001"
  }
}

override_data {
  target = data.azurerm_log_analytics_workspace.sentinel
  values = {
    id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
    workspace_id = "22222222-2222-2222-2222-222222222222"
  }
}

override_data {
  target = data.azurerm_monitor_data_collection_endpoint.soc
  values = {
    id                      = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionEndpoints/dce-ldo-uks-default-001"
    logs_ingestion_endpoint = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com"
  }
}

override_data {
  target = data.azurerm_monitor_data_collection_rule.soc
  values = {
    id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
    immutable_id = "dcr-0123456789abcdef0123456789abcdef"
  }
}

override_data {
  target = data.azapi_resource.ledger
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001"
    output = {
      properties = {
        primaryEndpoints = { table = "https://saldouksdefault001.table.core.windows.net/" }
      }
    }
  }
}

variables {
  servicenow_instance_url = "https://example.service-now.com"
  servicenow_audience     = "api://44444444-4444-4444-4444-444444444444"

  ticket_system_address_prefixes = ["203.0.113.0/24"]

  # One app calls another with a Microsoft Entra ID token unless the stack is told otherwise, and
  # that needs the audience the prerequisites folder gives.
  app_call_audience = "api://99999999-9999-9999-9999-999999999999"
}

run "plans_from_nothing" {
  command = plan

  assert {
    condition     = module.soar.hosting == "standard" && output.ticket_system == "servicenow"
    error_message = "This stack runs the SOAR on Logic App Standard and raises tickets in ServiceNow."
  }

  assert {
    condition     = length(module.soar.standard_apps) == 14 && length(module.soar.workflow_definitions) == 14
    error_message = "With no responders named there are fourteen apps, one for each workflow: the dispatcher, seven responders, skipped, sync, sweep, watch, intake and the ticket Logic App."
  }

  assert {
    condition     = output.resource_group_name == "rg-ldo-uks-default-002" && output.network_resource_group_name == "rg-ldo-uks-default-003"
    error_message = "The apps go in the environment's second resource group, as every SOAR stack's Logic Apps do, and the network and the App Service Environment in the third."
  }

  assert {
    condition     = local.app_host_suffix == "ase-ldo-uks-default-001.p.azurewebsites.net"
    error_message = "An app's host name ends in the App Service Environment's name and the suffix of an External environment."
  }

  assert {
    condition = {
      for name, app in module.soar.standard_apps : name => app.inbound_service_tag if app.inbound_service_tag != null
      } == {
      "logic-ldo-uks-default-dispatcher" = "AzureSentinel"
      "logic-ldo-uks-default-intake"     = "ActionGroup"
    }
    error_message = "Only the dispatcher and intake are called from outside the network, each from its own service tag."
  }

  assert {
    condition = module.hosting.callback_readers == {
      "logic-ldo-uks-default-dispatcher" = tolist([
        "logic-ldo-uks-default-responder-cloud", "logic-ldo-uks-default-responder-default", "logic-ldo-uks-default-responder-email", "logic-ldo-uks-default-responder-endpoint",
        "logic-ldo-uks-default-responder-identity", "logic-ldo-uks-default-responder-purview", "logic-ldo-uks-default-responder-xdr", "logic-ldo-uks-default-skipped", "logic-ldo-uks-default-sync",
      ])
      "logic-ldo-uks-default-intake"             = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-cloud"    = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-default"  = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-email"    = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-endpoint" = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-identity" = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-purview"  = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-responder-xdr"      = tolist(["logic-ldo-uks-default-ticket-servicenow"])
      "logic-ldo-uks-default-sweep"              = tolist(["logic-ldo-uks-default-sync"])
      "logic-ldo-uks-default-sync"               = tolist(["logic-ldo-uks-default-ticket-servicenow"])
    }
    error_message = "Each app calls the apps its own definition calls, and no other."
  }

  assert {
    condition     = output.app_call_authentication == "entra_id" && module.hosting.callback_role_definition_id == null
    error_message = "Unless the stack is told otherwise one app calls another with a Microsoft Entra ID token, and there is no role to read a callback URL."
  }

  assert {
    condition     = length(module.hosting.callee_private_ip_addresses) == 10 && !contains(keys(module.hosting.callee_private_ip_addresses), "logic-ldo-uks-default-dispatcher")
    error_message = "Each of the ten apps another app calls has a private endpoint. The dispatcher, intake, the sweep and watch have none: no app calls them."
  }

  assert {
    condition     = module.soar.standard_apps["logic-ldo-uks-default-ticket-servicenow"].identity.type == "UserAssigned" && module.soar.standard_apps["logic-ldo-uks-default-dispatcher"].identity == null
    error_message = "The ticket Logic App signs in as the ticket identity and has no identity of its own. Every other app has its own."
  }

  assert {
    condition     = module.soar.ticket_identities["servicenow"].assignment_restrictions.providers == tolist(["Microsoft.Web/sites"])
    error_message = "The ticket identity can be assigned only to an app, the type a Logic App Standard app has, unless the stack is told otherwise."
  }

  assert {
    condition     = local.upstream.ledger_table_url == "https://saldouksdefault001.table.core.windows.net/ledger"
    error_message = "The ledger table's address should be the account's table endpoint and the table name."
  }

  assert {
    condition     = output.dispatcher_playbook_id != null
    error_message = "The automation rules name the dispatcher by its app and its workflow."
  }

  assert {
    condition = (
      length(output.app_telemetry_identities) == 14
      && length([for name, sender in output.app_telemetry_identities : name if sender == "SystemAssigned"]) == 13
      && output.app_telemetry_identities["logic-ldo-uks-default-ticket-servicenow"] != "SystemAssigned"
    )
    error_message = "Every app is linked to the one Application Insights component: thirteen send their telemetry as themselves, and the ticket Logic App as the ticket identity."
  }

  assert {
    condition = (
      length(local.monitor_private_dns_zones) == 0
      && length([for zone in keys(module.private_dns_zones.private_dns_zone_ids) : zone if !endswith(zone, ".core.windows.net")]) == 0
      && contains(keys(local.azure_monitor_outbound_rules), "AllowAzureMonitorOutbound")
      && length(module.monitor_private_link_scope) == 0
      && length(module.monitor_private_endpoint) == 0
      && output.monitor_private_link_scope_id == null
    )
    error_message = "Unless it is asked for there is no Azure Monitor private link scope, no endpoint for one and none of its DNS zones, which would answer for every Azure Monitor resource. The apps reach Azure Monitor through the outbound rule for its service tag."
  }
}

run "with_the_azure_monitor_private_link_scope_nothing_leaves_for_azure_monitors_public_addresses" {
  command = plan

  variables {
    monitor_private_link = true
  }

  # The scope checks that what it is given is the id of a workspace, a data collection endpoint or
  # an Application Insights component, and a mocked component's id is a random word. So the
  # component stands in here, with the two outputs the hosting module reads.
  override_module {
    target = module.hosting.module.application_insights
    outputs = {
      ids                = { "appi-ldo-uks-default-001" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Insights/components/appi-ldo-uks-default-001" }
      connection_strings = { "appi-ldo-uks-default-001" = "InstrumentationKey=00000000-0000-0000-0000-000000000000;IngestionEndpoint=https://uksouth-1.in.applicationinsights.azure.com/" }
    }
  }

  # The private endpoint module checks, after a plan, that its endpoint found its DNS zones, which a
  # mocked plan cannot know. So it stands in here as well, with the one output the stack reads.
  override_module {
    target = module.monitor_private_endpoint[0]
    outputs = {
      ids = { "azure-monitor" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/privateEndpoints/pep-azure-monitor" }
    }
  }

  assert {
    condition = toset(keys(module.private_dns_zones.private_dns_zone_ids)) == toset([
      "privatelink.agentsvc.azure-automation.net",
      "privatelink.blob.core.windows.net",
      "privatelink.monitor.azure.com",
      "privatelink.ods.opinsights.azure.com",
      "privatelink.oms.opinsights.azure.com",
      "privatelink.queue.core.windows.net",
      "privatelink.table.core.windows.net",
    ])
    error_message = "With the scope the network has the four Azure Monitor zones as well as the three storage zones."
  }

  assert {
    condition     = length(local.azure_monitor_outbound_rules) == 0
    error_message = "With the scope there is no outbound rule to Azure Monitor's public addresses: that traffic goes to the scope's private endpoint."
  }

  assert {
    condition = (
      keys(module.monitor_private_link_scope[0].private_link_scope_ids) == ["ampls-ldo-uks-default-001"]
      && toset(keys(module.monitor_private_link_scope[0].scoped_service_ids)) == toset(["appi-ldo-uks-default-001", "dce-ldo-uks-default-001", "log-ldo-uks-default-001"])
      && keys(module.monitor_private_endpoint[0].ids) == ["azure-monitor"]
    )
    error_message = "The scope has one private endpoint and holds the three things the apps reach in Azure Monitor: the workspace, the data collection endpoint and the Application Insights component."
  }
}

# The default: nothing is set here but what the whole file sets.
run "joining_a_private_link_scope_the_estate_has_builds_none" {
  command = plan

  variables {
    monitor_private_link          = true
    monitor_private_link_scope_id = "/subscriptions/77777777-7777-7777-7777-777777777777/resourceGroups/rg-hub-monitor/providers/Microsoft.Insights/privateLinkScopes/ampls-estate"
  }

  # As in the run above: the component and the private endpoint stand in, each with the outputs
  # that are read from it.
  override_module {
    target = module.hosting.module.application_insights
    outputs = {
      ids                = { "appi-ldo-uks-default-001" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Insights/components/appi-ldo-uks-default-001" }
      connection_strings = { "appi-ldo-uks-default-001" = "InstrumentationKey=00000000-0000-0000-0000-000000000000;IngestionEndpoint=https://uksouth-1.in.applicationinsights.azure.com/" }
    }
  }

  override_module {
    target = module.monitor_private_endpoint[0]
    outputs = {
      ids = { "azure-monitor" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/privateEndpoints/pep-azure-monitor" }
    }
  }

  assert {
    condition = (
      length(module.monitor_private_link_scope[0].private_link_scope_ids) == 0
      && toset(keys(module.monitor_private_link_scope[0].scoped_service_ids)) == toset(["appi-ldo-uks-default-001", "dce-ldo-uks-default-001", "log-ldo-uks-default-001"])
    )
    error_message = "Joining a scope builds none, and adds to the estate's the same three things: the workspace, the data collection endpoint and the Application Insights component."
  }

  assert {
    condition = (
      local.monitor_scope_subscription_id == "77777777-7777-7777-7777-777777777777"
      && local.monitor_scope_resource_group_id == "/subscriptions/77777777-7777-7777-7777-777777777777/resourceGroups/rg-hub-monitor"
      && local.monitor_scope_name == "ampls-estate"
    )
    error_message = "The three are added to the estate's scope where it is: its own subscription, its own resource group and its own name, read from its resource id."
  }

  assert {
    condition = (
      output.monitor_private_link_scope_id == var.monitor_private_link_scope_id
      && local.monitor_private_link_scope_id == var.monitor_private_link_scope_id
      && keys(module.monitor_private_endpoint[0].ids) == ["azure-monitor"]
    )
    error_message = "This network's one private endpoint connects to the estate's scope."
  }

  assert {
    condition = (
      length(local.azure_monitor_outbound_rules) == 0
      && length([for zone in keys(module.private_dns_zones.private_dns_zone_ids) : zone if !endswith(zone, ".core.windows.net")]) == 4
    )
    error_message = "Joined or built, the scope is reached the same way: no outbound rule to Azure Monitor's public addresses, and the four Azure Monitor zones in this network."
  }
}

run "a_private_link_scope_to_join_needs_the_private_link_setting" {
  command = plan

  variables {
    monitor_private_link_scope_id = "/subscriptions/77777777-7777-7777-7777-777777777777/resourceGroups/rg-hub-monitor/providers/Microsoft.Insights/privateLinkScopes/ampls-estate"
  }

  expect_failures = [var.monitor_private_link_scope_id]
}

run "a_private_link_scope_to_join_is_named_by_its_resource_id" {
  command = plan

  variables {
    monitor_private_link          = true
    monitor_private_link_scope_id = "ampls-estate"
  }

  expect_failures = [var.monitor_private_link_scope_id]
}

# The portal and the Azure CLI do not always write an id's fixed words in the same case.
run "a_private_link_scope_id_is_read_in_any_case" {
  command = plan

  variables {
    monitor_private_link          = true
    monitor_private_link_scope_id = "/subscriptions/77777777-7777-7777-7777-777777777777/resourcegroups/rg-hub-monitor/providers/microsoft.insights/privatelinkscopes/ampls-estate"
  }

  override_module {
    target = module.hosting.module.application_insights
    outputs = {
      ids                = { "appi-ldo-uks-default-001" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Insights/components/appi-ldo-uks-default-001" }
      connection_strings = { "appi-ldo-uks-default-001" = "InstrumentationKey=00000000-0000-0000-0000-000000000000;IngestionEndpoint=https://uksouth-1.in.applicationinsights.azure.com/" }
    }
  }

  override_module {
    target = module.monitor_private_endpoint[0]
    outputs = {
      ids = { "azure-monitor" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/privateEndpoints/pep-azure-monitor" }
    }
  }

  assert {
    condition     = local.monitor_scope_name == "ampls-estate" && local.monitor_scope_resource_group_id == "/subscriptions/77777777-7777-7777-7777-777777777777/resourceGroups/rg-hub-monitor"
    error_message = "An id written in lower case names the same scope."
  }
}

run "with_a_microsoft_entra_id_token_no_app_asks_for_a_callback_url" {
  command = plan

  assert {
    condition     = output.app_call_authentication == "entra_id" && length(output.app_callers) == 10
    error_message = "Each of the ten apps another app calls names its callers."
  }

  assert {
    condition = (
      output.app_callers["logic-ldo-uks-default-ticket-servicenow"] == tolist([
        "logic-ldo-uks-default-intake", "logic-ldo-uks-default-responder-cloud", "logic-ldo-uks-default-responder-default", "logic-ldo-uks-default-responder-email",
        "logic-ldo-uks-default-responder-endpoint", "logic-ldo-uks-default-responder-identity", "logic-ldo-uks-default-responder-purview", "logic-ldo-uks-default-responder-xdr",
        "logic-ldo-uks-default-sync",
      ])
      && output.app_callers["logic-ldo-uks-default-skipped"] == tolist(["logic-ldo-uks-default-dispatcher"])
      && output.app_callers["logic-ldo-uks-default-sync"] == tolist(["logic-ldo-uks-default-dispatcher", "logic-ldo-uks-default-sweep"])
    )
    error_message = "A called app lets in the apps whose definitions call it, and no other: the ticket Logic App its nine callers, skipped the dispatcher, sync the dispatcher and the sweep."
  }

  assert {
    condition = alltrue([
      for name, app in module.soar.standard_apps :
      length(regexall("/listCallbackUrl\"", app.workflow_json)) == 0
    ])
    error_message = "With a Microsoft Entra ID token no app asks Azure Resource Manager for another app's callback URL."
  }

  assert {
    condition = alltrue([
      for name, app in module.soar.standard_apps :
      length(regexall("\"uri\":\\s*\"https://logic-ldo-uks-default-[a-z-]+\\.ase-ldo-uks-default-001\\.p\\.azurewebsites\\.net/api/", app.workflow_json))
      == length(regexall("\"audience\":\\s*\"api://99999999-9999-9999-9999-999999999999\"", app.workflow_json))
    ])
    error_message = "Every call to another app posts to that app's host name in this App Service Environment, and asks for a token for the audience the stack was given."
  }
}

run "with_a_signed_url_each_caller_reads_the_callback_url_of_the_apps_it_calls" {
  command = plan

  variables {
    app_call_authentication = "signed_url"
    app_call_audience       = null
  }

  assert {
    condition     = output.app_call_authentication == "signed_url"
    error_message = "signed_url is a choice the stack can still be given, and it needs no audience."
  }

  assert {
    condition = (
      sum([for name, app in module.soar.standard_apps : length(regexall("/listCallbackUrl\"", app.workflow_json))]) >= 19
      && alltrue([for name, app in module.soar.standard_apps : length(regexall("\"audience\":\\s*\"api://99999999", app.workflow_json)) == 0])
    )
    error_message = "With a signed URL every call first asks Azure Resource Manager for the callee's callback URL, at least once for each of the nineteen pairs, and none asks for a token for the apps' audience."
  }

  # The pairs are the same whichever way a callee knows its caller.
  assert {
    condition     = module.hosting.callback_readers == run.plans_from_nothing.callback_readers
    error_message = "Each app calls the same apps with a signed callback URL as with a Microsoft Entra ID token."
  }
}

run "a_microsoft_entra_id_token_needs_the_audience" {
  command = plan

  variables {
    app_call_audience = null
  }

  expect_failures = [var.app_call_authentication]
}

# A variable of the deploy workflow that is not set reaches Terraform as an empty string.
run "an_empty_audience_is_no_audience" {
  command = plan

  variables {
    app_call_audience = ""
  }

  expect_failures = [var.app_call_authentication]
}

run "a_signed_url_plans_with_an_empty_audience" {
  command = plan

  variables {
    app_call_authentication = "signed_url"
    app_call_audience       = ""
  }

  assert {
    condition     = output.app_call_authentication == "signed_url" && local.app_call_audience == null
    error_message = "An empty audience is treated as none, so a deploy workflow with no audience set can still choose signed_url."
  }
}

run "the_ticket_systems_addresses_must_be_named" {
  command = plan

  variables {
    ticket_system_address_prefixes = []
  }

  expect_failures = [var.ticket_system_address_prefixes]
}

run "any_public_address_is_a_choice_that_has_to_be_made" {
  command = plan

  variables {
    ticket_system_address_prefixes = ["Internet"]
  }

  assert {
    condition     = var.ticket_system_address_prefixes == tolist(["Internet"])
    error_message = "One service tag on its own is accepted."
  }
}

run "a_service_tag_cannot_be_mixed_with_address_ranges" {
  command = plan

  variables {
    ticket_system_address_prefixes = ["Internet", "203.0.113.0/24"]
  }

  expect_failures = [var.ticket_system_address_prefixes]
}

run "intakes_other_callers_are_let_in_by_address" {
  command = plan

  variables {
    intake_allowed_caller_ips = ["203.0.113.0/24"]
  }

  assert {
    condition = (
      module.soar.standard_apps["logic-ldo-uks-default-intake"].inbound_ip_addresses == tolist(["203.0.113.0/24"])
      && module.soar.standard_apps["logic-ldo-uks-default-intake"].inbound_service_tag == "ActionGroup"
      && length(module.soar.standard_apps["logic-ldo-uks-default-dispatcher"].inbound_ip_addresses) == 0
    )
    error_message = "Addresses named for intake are let in to intake as well as its service tag, and to no other app."
  }
}

run "an_intake_caller_is_an_address_range" {
  command = plan

  variables {
    intake_allowed_caller_ips = ["ActionGroup"]
  }

  expect_failures = [var.intake_allowed_caller_ips]
}

run "no_public_path_to_the_package_account_for_a_runner_inside_the_network" {
  command = plan

  variables {
    allow_runner_ip = false
  }

  assert {
    condition     = length(module.runner_ip) == 0
    error_message = "With allow_runner_ip off, no public address is looked up or let in."
  }
}
