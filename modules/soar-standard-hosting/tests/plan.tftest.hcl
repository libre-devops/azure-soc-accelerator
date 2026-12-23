# Plans the module with every provider mocked: no Azure sign-in and nothing created. It proves the
# module plans from nothing for two apps, one of which calls the other, that each app's storage
# name, firewall and private endpoint follow from what the app is, and that inputs which could not
# work are refused. stacks/soar-servicenow-oidc-ase/tests plans it with the SOAR's real apps.

mock_provider "azurerm" {}
mock_provider "azapi" {}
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

# Two modules check, after a plan, things a mocked plan cannot know: whether each storage endpoint
# found its DNS zone, and how large each workflow's package is. A test counts a check it cannot
# evaluate as a failure, so both stand in here with the outputs this module reads.
override_module {
  target = module.storage_private_endpoints
  outputs = {
    ids = {
      "package-blob" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Network/privateEndpoints/pep-package-blob"
    }
  }
}

override_module {
  target = module.workflows
  outputs = {
    deployment_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/sites/app/extensions/ZipDeploy"
  }
}

# Whatever runs Terraform: it is given the role to upload the workflows. Its tenant is the one a
# called app accepts tokens from.
override_data {
  target = data.azurerm_client_config.current
  values = {
    object_id = "66666666-6666-6666-6666-666666666666"
    tenant_id = "11111111-1111-1111-1111-111111111111"
  }
}

variables {
  resource_group_id   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002"
  resource_group_name = "rg-ldo-uks-default-002"
  location            = "uksouth"

  apps = {
    "logic-ldo-uks-default-caller" = {
      workflow_json       = "{\"definition\":{},\"kind\":\"Stateful\"}"
      parameters_json     = "{}"
      connections         = ["azuresentinel"]
      callees             = ["logic-ldo-uks-default-callee"]
      title               = "Calls the other app"
      inbound_service_tag = "AzureSentinel"
    }
    "logic-ldo-uks-default-callee" = {
      workflow_json   = "{\"definition\":{},\"kind\":\"Stateful\"}"
      parameters_json = "{}"
      connections     = []
      callees         = []
      title           = "Is called by the other app"
      identity = {
        type         = "UserAssigned"
        identity_ids = ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-001"]
        client_id    = "77777777-7777-7777-7777-777777777777"
        principal_id = "88888888-8888-8888-8888-888888888888"
      }
    }
  }

  application_insights_name = "appi-ldo-uks-default-001"

  app_service_environment_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Web/hostingEnvironments/ase-ldo-uks-default-001"
  app_host_suffix            = "ase-ldo-uks-default-001.p.azurewebsites.net"
  plan_name                  = "asp-ldo-uks-default-001"

  virtual_network_id         = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/virtualNetworks/vnet-ldo-uks-default-001"
  virtual_network_name       = "vnet-ldo-uks-default-001"
  private_endpoint_subnet_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/virtualNetworks/vnet-ldo-uks-default-001/subnets/snet-pep-vnet-ldo-uks-default-001"
  private_dns_zone_ids = {
    "privatelink.blob.core.windows.net"  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/privateDnsZones/privatelink.blob.core.windows.net"
    "privatelink.queue.core.windows.net" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/privateDnsZones/privatelink.queue.core.windows.net"
    "privatelink.table.core.windows.net" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.Network/privateDnsZones/privatelink.table.core.windows.net"
  }

  storage_account_name_prefix = "saldouksdefault"
  log_analytics_workspace_id  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
}

run "plans_from_nothing" {
  command = plan

  assert {
    condition     = local.callees == toset(["logic-ldo-uks-default-callee"]) && output.callback_readers == { "logic-ldo-uks-default-caller" = tolist(["logic-ldo-uks-default-callee"]) }
    error_message = "The one app that is called gets a private endpoint, and the one app that calls it gets the role to."
  }

  assert {
    condition     = keys(module.callee_dns_zones.private_dns_zone_ids) == ["logic-ldo-uks-default-callee.ase-ldo-uks-default-001.p.azurewebsites.net"]
    error_message = "A called app's DNS zone is named exactly its host name, so no other name in the App Service Environment's domain is taken over."
  }

  assert {
    condition = (
      length(local.ip_restrictions["logic-ldo-uks-default-caller"]) == 1
      && local.ip_restrictions["logic-ldo-uks-default-caller"][0].action == "Allow"
      && local.ip_restrictions["logic-ldo-uks-default-caller"][0].service_tag == "AzureSentinel"
      && local.ip_restrictions["logic-ldo-uks-default-caller"][0].name == "AllowAzureSentinel"
      && length(local.ip_restrictions["logic-ldo-uks-default-caller"][0].description) <= 64
      && length(local.ip_restrictions["logic-ldo-uks-default-callee"]) == 0
    )
    error_message = "An app called from outside the network lets in its caller's service tag, and any other app lets in nothing."
  }

  assert {
    condition = alltrue([
      for name, account in local.host_storage_names :
      can(regex("^saldouksdefault[0-9a-f]{8}$", account)) && length(account) <= 24
    ]) && length(distinct(values(local.host_storage_names))) == 2 && local.package_storage_name == "saldouksdefaultpkg"
    error_message = "Each app's host storage account is the prefix and eight characters of a hash of the app's name: a valid name, and a different one for each app."
  }

  assert {
    condition     = local.callback_role_name == "Logic App Standard callback URL reader (rg-ldo-uks-default-002)"
    error_message = "The role's name carries the resource group's, because a role's name is unique in the tenant."
  }

  assert {
    condition = (
      output.app_call_authentication == "signed_url"
      && length(time_sleep.callback_role) == 1
      && keys(local.callback_reader_assignments) == ["logic-ldo-uks-default-caller_reads_logic-ldo-uks-default-callee"]
    )
    error_message = "Unless told otherwise a caller holds the callback role on the app it calls: one assignment for the pair."
  }

  assert {
    condition = (
      keys(local.app_authentication) == ["logic-ldo-uks-default-callee"]
      && local.app_authentication["logic-ldo-uks-default-callee"].auth_enabled == false
      && local.app_authentication["logic-ldo-uks-default-callee"].active_directory_v2 == null
    )
    error_message = "With a signed callback URL a called app's App Service authentication is written switched off, and an app nothing calls has none."
  }

  assert {
    condition = (
      keys(module.application_insights.ids) == ["appi-ldo-uks-default-001"]
      && local.app_telemetry["logic-ldo-uks-default-caller"].own_identity
      && length(local.app_telemetry["logic-ldo-uks-default-caller"].app_settings) == 0
    )
    error_message = "There is one Application Insights component, and an app with its own identity is given the role to send its telemetry to it, which is what has the sign-in setting written."
  }

  assert {
    condition = (
      !local.app_telemetry["logic-ldo-uks-default-callee"].own_identity
      && length(local.app_telemetry["logic-ldo-uks-default-callee"].app_settings) == 1
      && local.app_telemetry["logic-ldo-uks-default-callee"].app_settings["APPLICATIONINSIGHTS_AUTHENTICATION_STRING"] == "Authorization=AAD;ClientId=77777777-7777-7777-7777-777777777777"
      && output.app_telemetry_identities["logic-ldo-uks-default-caller"] == "SystemAssigned"
      && output.app_telemetry_identities["logic-ldo-uks-default-callee"] == "UserAssigned"
    )
    error_message = "An app that signs in as another identity sends its telemetry as that identity, named by its client id in the app's setting."
  }
}

run "an_app_given_an_identity_needs_its_ids_for_telemetry" {
  command = plan

  variables {
    apps = {
      "logic-ldo-uks-default-ticket" = {
        workflow_json   = "{\"definition\":{},\"kind\":\"Stateful\"}"
        parameters_json = "{}"
        connections     = []
        callees         = []
        title           = "Signs in as another identity, whose ids are not given"
        identity = {
          type         = "UserAssigned"
          identity_ids = ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-001"]
        }
      }
    }
  }

  expect_failures = [var.apps]
}

run "with_a_microsoft_entra_id_token_a_called_app_lets_in_only_its_callers" {
  command = plan

  variables {
    app_call_authentication = "entra_id"
    app_call_audience       = "api://99999999-9999-9999-9999-999999999999"
  }

  assert {
    condition = (
      output.app_call_authentication == "entra_id"
      && output.app_callers == { "logic-ldo-uks-default-callee" = tolist(["logic-ldo-uks-default-caller"]) }
    )
    error_message = "The one app that is called names the one app that calls it."
  }

  assert {
    condition = (
      keys(local.app_authentication) == ["logic-ldo-uks-default-callee"]
      && local.app_authentication["logic-ldo-uks-default-callee"].auth_enabled == true
      && local.app_authentication["logic-ldo-uks-default-callee"].active_directory_v2.client_id == "99999999-9999-9999-9999-999999999999"
      && local.app_authentication["logic-ldo-uks-default-callee"].active_directory_v2.tenant_auth_endpoint == "https://login.microsoftonline.com/11111111-1111-1111-1111-111111111111/v2.0"
      && local.app_authentication["logic-ldo-uks-default-callee"].active_directory_v2.allowed_audiences == ["99999999-9999-9999-9999-999999999999", "api://99999999-9999-9999-9999-999999999999"]
    )
    error_message = "A called app accepts this tenant's version 2 tokens, issued for the app registration that stands for calls between the apps."
  }

  assert {
    condition     = length(local.app_authentication["logic-ldo-uks-default-callee"].active_directory_v2.allowed_identities) == 1
    error_message = "A called app lets in one identity for each app that calls it, and the list is never empty: an empty list would be no restriction."
  }

  assert {
    condition = (
      length(time_sleep.callback_role) == 0
      && length(local.callback_reader_assignments) == 0
      && output.callback_role_definition_id == null
    )
    error_message = "With a Microsoft Entra ID token nothing asks for a callback URL, so there is no role and nobody holds it."
  }
}

run "a_microsoft_entra_id_token_needs_an_audience" {
  command = plan

  variables {
    app_call_authentication = "entra_id"
  }

  expect_failures = [var.app_call_authentication]
}

run "the_audience_is_an_app_registrations_identifier" {
  command = plan

  variables {
    app_call_authentication = "entra_id"
    app_call_audience       = "https://example.com/soar"
  }

  expect_failures = [var.app_call_audience]
}

run "a_called_app_can_name_at_most_thirteen_callers" {
  command = plan

  variables {
    app_call_authentication = "entra_id"
    app_call_audience       = "api://99999999-9999-9999-9999-999999999999"

    # Fourteen apps that all call one: Microsoft limits the list of identities to 500 characters,
    # and fourteen object ids are 504.
    apps = merge(
      {
        "logic-ldo-uks-default-callee" = {
          workflow_json   = "{\"definition\":{},\"kind\":\"Stateful\"}"
          parameters_json = "{}"
          connections     = []
          callees         = []
          title           = "Is called by every other app"
        }
      },
      {
        for number in range(14) : format("logic-ldo-uks-default-caller-%02d", number) => {
          workflow_json   = "{\"definition\":{},\"kind\":\"Stateful\"}"
          parameters_json = "{}"
          # One of them is the dispatcher, whose connection needs an identity to name.
          connections = number == 0 ? ["azuresentinel"] : []
          callees     = ["logic-ldo-uks-default-callee"]
          title       = "Calls the one app"
        }
      },
    )
  }

  expect_failures = [output.app_callers]
}

run "an_apps_other_callers_are_let_in_by_address" {
  command = plan

  variables {
    apps = {
      "logic-ldo-uks-default-caller" = {
        workflow_json        = "{\"definition\":{},\"kind\":\"Stateful\"}"
        parameters_json      = "{}"
        connections          = ["azuresentinel"]
        callees              = ["logic-ldo-uks-default-callee"]
        title                = "Is called from outside the network"
        inbound_service_tag  = "ActionGroup"
        inbound_ip_addresses = ["203.0.113.0/24", "198.51.100.7/32"]
      }
      "logic-ldo-uks-default-callee" = {
        workflow_json   = "{\"definition\":{},\"kind\":\"Stateful\"}"
        parameters_json = "{}"
        connections     = []
        callees         = []
        title           = "Is called by the other app"
      }
    }
  }

  assert {
    condition = (
      [for rule in local.ip_restrictions["logic-ldo-uks-default-caller"] : rule.service_tag] == ["ActionGroup", null, null]
      && [for rule in local.ip_restrictions["logic-ldo-uks-default-caller"] : rule.ip_address] == [null, "198.51.100.7/32", "203.0.113.0/24"]
      && [for rule in local.ip_restrictions["logic-ldo-uks-default-caller"] : rule.priority] == [100, 200, 201]
      && [for rule in local.ip_restrictions["logic-ldo-uks-default-caller"] : rule.name] == ["AllowActionGroup", "Caller 198.51.100.7/32", "Caller 203.0.113.0/24"]
      && length(local.ip_restrictions["logic-ldo-uks-default-callee"]) == 0
    )
    error_message = "The service tag is let in first, then each address range in sorted order, each under a name of its own. An app given none lets in nothing."
  }
}

run "an_address_that_is_not_a_range_is_refused" {
  command = plan

  variables {
    apps = {
      "logic-ldo-uks-default-caller" = {
        workflow_json        = "{\"definition\":{},\"kind\":\"Stateful\"}"
        parameters_json      = "{}"
        connections          = []
        callees              = []
        title                = "Is called from outside the network"
        inbound_ip_addresses = ["Internet"]
      }
    }
  }

  expect_failures = [var.apps]
}

run "a_callee_must_be_one_of_the_apps" {
  command = plan

  variables {
    apps = {
      "logic-ldo-uks-default-caller" = {
        workflow_json   = "{\"definition\":{},\"kind\":\"Stateful\"}"
        parameters_json = "{}"
        connections     = []
        callees         = ["logic-ldo-uks-default-missing"]
        title           = "Calls an app that is not there"
      }
    }
  }

  expect_failures = [var.apps]
}

run "the_storage_prefix_leaves_room_for_the_hash" {
  command = plan

  variables {
    storage_account_name_prefix = "saldouksdefault0123"
  }

  expect_failures = [var.storage_account_name_prefix]
}

run "the_package_link_is_signed_one_of_two_ways" {
  command = plan

  variables {
    package_sas_type = "account"
  }

  expect_failures = [var.package_sas_type]
}
