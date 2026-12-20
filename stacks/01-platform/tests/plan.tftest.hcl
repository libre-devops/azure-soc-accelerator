# Plans the platform with every provider mocked: no Azure sign-in and nothing created. It proves the
# stack plans from nothing in both its shapes, the ledger behind its own firewall (the default) and
# the ledger in a network security perimeter, and that an address a storage firewall would refuse
# is refused before anything is created.

mock_provider "azurerm" {}
mock_provider "azapi" {}
mock_provider "time" {}
mock_provider "external" {}
mock_provider "http" {}

override_data {
  target = data.azurerm_client_config.current
  values = {
    subscription_id = "00000000-0000-0000-0000-000000000000"
    tenant_id       = "11111111-1111-1111-1111-111111111111"
  }
}

# The data collection module warns that its endpoint is public. That is this tier's design, and only
# a warning in a plan, but a test counts it as a failure, so the module's outputs stand in for it
# here: what it builds is not what these tests are about.
override_module {
  target = module.data_collection
  outputs = {
    data_collection_endpoint_ids       = { "dce-ldo-uks-default-001" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionEndpoints/dce-ldo-uks-default-001" }
    data_collection_endpoints          = { "dce-ldo-uks-default-001" = { logs_ingestion_endpoint = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com" } }
    data_collection_rule_ids           = { "dcr-ldo-uks-default-001" = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001" }
    data_collection_rule_immutable_ids = { "dcr-ldo-uks-default-001" = "dcr-0123456789abcdef0123456789abcdef" }
  }
}

run "the_ledger_firewall_by_default" {
  command = plan

  assert {
    condition     = local.ledger_logic_apps == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/*"
    error_message = "The ledger's firewall lets in the Logic Apps of the SOAR stack's resource group, named by the convention, and no others."
  }

  assert {
    condition     = output.ledger_allowed_logic_apps == local.ledger_logic_apps
    error_message = "The stack says which Logic Apps its ledger lets in."
  }

  assert {
    condition     = length(local.ledger_ip_rules) == 0
    error_message = "No address is let through to the ledger unless one is given."
  }

  assert {
    condition     = length(module.nsp) == 0 && output.network_security_perimeter_id == null && output.perimeter_workspace_id == null
    error_message = "No network security perimeter, and no workspace for one, unless network_security_perimeter is on."
  }

  assert {
    condition     = toset(keys(module.log_analytics.workspace_ids)) == toset(["log-ldo-uks-default-001"])
    error_message = "One workspace, the Sentinel one."
  }

  assert {
    condition     = toset(keys(module.diagnostics.diagnostic_setting_names)) == toset(["dcr", "ledger", "ledger-table-logs", "ledger-table-metrics", "workspace"])
    error_message = "The ledger, the workspace and the data collection rule each send their logs and metrics to the Sentinel workspace, and nothing else is planned."
  }
}

run "the_perimeter_when_asked" {
  command = plan

  variables {
    network_security_perimeter = true
  }

  assert {
    condition     = toset(module.nsp[0].names) == toset(["nsp-ldo-uks-default-001"])
    error_message = "network_security_perimeter puts one perimeter around the ledger."
  }

  assert {
    condition     = toset(keys(module.log_analytics.workspace_ids)) == toset(["log-ldo-uks-default-001", "log-ldo-uks-default-002"])
    error_message = "The perimeter brings a second workspace, inside it, for the logs that cannot leave it."
  }

  assert {
    condition     = toset(keys(module.diagnostics.diagnostic_setting_names)) == toset(["dcr", "ledger", "ledger-table-logs", "ledger-table-metrics", "workspace", "nsp", "perimeter-workspace", "perimeter-workspace-metrics"])
    error_message = "With the perimeter on, its access logs and the workspace inside it are sent somewhere too, and the ledger keeps the same settings."
  }
}

run "people_let_through" {
  command = plan

  variables {
    ledger_allowed_address_prefixes = ["203.0.113.0/24", "198.51.100.7", "198.51.100.8/32"]
  }

  assert {
    condition     = tolist(local.ledger_ip_rules) == tolist(["203.0.113.0/24", "198.51.100.7", "198.51.100.8"])
    error_message = "A storage firewall takes a single address without /32."
  }

  assert {
    condition     = tolist(local.perimeter_people_rules["allow-people-inbound"].address_prefixes) == tolist(["203.0.113.0/24", "198.51.100.7/32", "198.51.100.8/32"])
    error_message = "A perimeter rule takes every address as a prefix."
  }
}

run "the_soar_resource_group_can_be_named" {
  command = plan

  variables {
    soar_resource_group_name = "rg-soar-elsewhere"
  }

  assert {
    condition     = local.ledger_logic_apps == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-soar-elsewhere/providers/Microsoft.Logic/workflows/*"
    error_message = "A SOAR resource group named outside the convention is the one the ledger lets in."
  }
}

run "a_31_prefix_is_refused" {
  command = plan

  variables {
    ledger_allowed_address_prefixes = ["203.0.113.0/31"]
  }

  expect_failures = [var.ledger_allowed_address_prefixes]
}

run "a_prefix_must_be_an_address" {
  command = plan

  variables {
    ledger_allowed_address_prefixes = ["not-an-address"]
  }

  expect_failures = [var.ledger_allowed_address_prefixes]
}
