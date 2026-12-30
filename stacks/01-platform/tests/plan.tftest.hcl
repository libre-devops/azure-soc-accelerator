# Plans the platform with every provider mocked: no Azure sign-in and nothing created. It proves the
# stack plans from nothing, with the ledger behind its own firewall and one workspace, and that an
# address a storage firewall would refuse is refused before anything is created.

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
    condition = local.ledger_logic_app_ids == [
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-skipped",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sync",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-cloud",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-default",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-email",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-endpoint",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-identity",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-purview",
      "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-xdr",
    ]
    error_message = "The ledger's firewall lets in each SOAR Logic App that reads or writes it, by its full resource id, named by the convention: the dispatcher, skipped, sync and the seven responders, and no others."
  }

  assert {
    condition     = alltrue([for id in local.ledger_logic_app_ids : !strcontains(id, "*")])
    error_message = "No rule on the ledger's firewall is a wildcard."
  }

  assert {
    condition     = output.ledger_allowed_logic_apps == local.ledger_logic_app_ids
    error_message = "The stack says which Logic Apps its ledger lets in."
  }

  assert {
    condition     = length(local.ledger_ip_rules) == 0
    error_message = "No address is let through to the ledger unless one is given."
  }

  assert {
    condition     = toset(keys(module.log_analytics.workspace_ids)) == toset(["log-ldo-uks-default-001"])
    error_message = "One workspace, the Sentinel one."
  }

  assert {
    condition     = toset(keys(module.diagnostics.diagnostic_setting_names)) == toset(["dcr", "ledger", "ledger-table", "workspace"])
    error_message = "The ledger, its table, the workspace and the data collection rule each send their logs and metrics to the Sentinel workspace, and nothing else is planned."
  }
}

# The incident table's columns are held once and given to both the table and the stream the data
# collection rule takes rows on, so the two cannot drift. A column of a type either refuses, or a
# name given twice, would fail only at apply.
run "the_incident_table_and_its_stream_share_their_columns" {
  command = plan

  assert {
    condition     = length(distinct([for c in local.incident_columns : c.name])) == length(local.incident_columns)
    error_message = "A column is named once."
  }

  assert {
    condition     = alltrue([for c in local.incident_columns : contains(["string", "int", "long", "real", "boolean", "datetime", "dynamic"], c.type)])
    error_message = "A column's type is one both a workspace table and a data collection rule stream take, in the stream's spelling."
  }

  assert {
    condition     = contains([for c in local.incident_columns : "${c.name} ${c.type}"], "Confidential boolean")
    error_message = "A row says whether its incident is confidential in a column of its own, true or false."
  }

  assert {
    condition     = local.incident_columns[0].name == "TimeGenerated" && local.incident_columns[0].type == "datetime"
    error_message = "A table's rows carry the time they were generated."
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
}

run "the_soar_resource_group_can_be_named" {
  command = plan

  variables {
    soar_resource_group_name = "rg-soar-elsewhere"
  }

  assert {
    condition     = alltrue([for id in local.ledger_logic_app_ids : startswith(id, "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-soar-elsewhere/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-")])
    error_message = "A SOAR resource group named outside the convention is the one whose Logic Apps the ledger lets in."
  }
}

run "a_new_responder_is_let_in_by_name" {
  command = plan

  variables {
    ledger_logic_apps = ["dispatcher", "sync", "responder-default", "responder-network"]
  }

  assert {
    condition     = length(local.ledger_logic_app_ids) == 4 && contains(local.ledger_logic_app_ids, "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-network")
    error_message = "Each Logic App named is let in by its own rule, and only those named."
  }
}

run "a_logic_app_named_twice_is_refused" {
  command = plan

  variables {
    ledger_logic_apps = ["dispatcher", "sync", "dispatcher"]
  }

  expect_failures = [var.ledger_logic_apps]
}

run "a_logic_app_named_outside_the_convention_is_refused" {
  command = plan

  variables {
    ledger_logic_apps = ["Dispatcher*"]
  }

  expect_failures = [var.ledger_logic_apps]
}

run "the_ledger_keeps_its_public_endpoint_by_default" {
  command = plan

  assert {
    condition     = var.ledger_public_network_access_enabled
    error_message = "The ledger's public endpoint is on unless it is turned off, so an estate that never set this is not changed, and Consumption Logic Apps still reach the ledger."
  }
}

run "the_ledger_public_endpoint_can_be_turned_off" {
  command = plan

  variables {
    ledger_public_network_access_enabled = false
  }

  assert {
    condition     = length(local.ledger_logic_app_ids) == 10 && length(local.ledger_ip_rules) == 0
    error_message = "With the public endpoint off the stack still plans, with the Logic Apps' rules as they were and no address rule."
  }
}

run "no_address_is_let_in_with_the_public_endpoint_off" {
  command = plan

  variables {
    ledger_public_network_access_enabled = false
    ledger_allowed_address_prefixes      = ["203.0.113.0/24"]
  }

  expect_failures = [var.ledger_public_network_access_enabled]
}

run "the_runner_is_not_let_in_with_the_public_endpoint_off" {
  command = plan

  variables {
    ledger_public_network_access_enabled = false
    allow_runner_ip                      = true
  }

  expect_failures = [var.ledger_public_network_access_enabled]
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
