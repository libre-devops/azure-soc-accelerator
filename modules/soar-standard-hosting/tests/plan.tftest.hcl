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

# Whatever runs Terraform: it is given the role to upload the workflows.
override_data {
  target = data.azurerm_client_config.current
  values = {
    object_id = "66666666-6666-6666-6666-666666666666"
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
      }
    }
  }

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
