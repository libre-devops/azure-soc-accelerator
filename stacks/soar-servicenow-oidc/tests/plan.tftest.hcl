# Plans the stack with every provider mocked: no Azure sign-in and nothing created. It proves the
# stack plans from nothing, finds the platform by the names 01-platform gives things, and hands
# modules/soar the one ticket system this stack is for. What the module does with it is tested in
# modules/soar/tests.

mock_provider "azurerm" {}
mock_provider "azapi" {}
mock_provider "azuread" {}
mock_provider "time" {}

override_data {
  target = module.soar.data.azurerm_client_config.current
  values = {
    subscription_id = "00000000-0000-0000-0000-000000000000"
    tenant_id       = "11111111-1111-1111-1111-111111111111"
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

        # As 01-platform builds the account by default: with its public endpoint, behind the firewall.
        publicNetworkAccess = "Enabled"

        # The firewall 01-platform builds by default: one rule for each Logic App that uses the ledger.
        networkAcls = {
          defaultAction = "Deny"
          resourceAccessRules = [
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-skipped" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sync" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-cloud" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-default" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-email" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-endpoint" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-identity" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-purview" },
            { tenantId = "11111111-1111-1111-1111-111111111111", resourceId = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-xdr" },
          ]
        }
      }
    }
  }
}

variables {
  servicenow_instance_url = "https://example.service-now.com"
  servicenow_audience     = "api://44444444-4444-4444-4444-444444444444"
}

run "plans_from_nothing" {
  command = plan

  assert {
    condition     = output.ticket_system == "servicenow" && output.workflow_names.tickets == { servicenow = "logic-ldo-uks-default-ticket-servicenow" }
    error_message = "This stack raises tickets in ServiceNow and has the one ticket Logic App."
  }

  assert {
    condition     = output.workflow_names.watch == "logic-ldo-uks-default-watch" && module.soar.workflow_definitions["logic-ldo-uks-default-watch"].enabled
    error_message = "The stack has watch, running, to follow each new ticket for its first hour or so."
  }

  assert {
    condition     = module.soar.workflow_definitions["logic-ldo-uks-default-intake"].access_control == null
    error_message = "Intake's trigger is open to any address, with its signed URL as the gate, unless the stack is given caller addresses."
  }

  assert {
    condition     = toset(keys(output.workflow_names.responders)) == toset(["default", "identity", "endpoint", "email", "cloud", "purview", "xdr"]) && output.workflow_names.dispatcher == "logic-ldo-uks-default-dispatcher"
    error_message = "With no responders named, the stack has the seven the module comes with."
  }

  assert {
    condition     = output.resource_group_name == "rg-ldo-uks-default-002"
    error_message = "The SOAR's resource group is the second in the environment, after the platform's."
  }

  assert {
    condition     = local.upstream.ledger_table_url == "https://saldouksdefault001.table.core.windows.net/ledger"
    error_message = "The ledger table's address should be the account's table endpoint and the table name."
  }

  assert {
    condition     = local.upstream.logs_ingestion_uri == "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"
    error_message = "The rows address should be the endpoint, the rule's immutable id and the stream."
  }

  assert {
    condition     = local.upstream.ledger_table_id == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
    error_message = "The ledger role is assigned at the one table, not the storage account."
  }

  assert {
    condition     = length(local.upstream.ledger_firewall_resource_ids) == 10 && alltrue([for id in local.upstream.ledger_firewall_resource_ids : strcontains(id, "/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-")])
    error_message = "The ledger firewall's rules are read from the storage account and passed to the SOAR, which checks its Logic Apps against them."
  }

  assert {
    condition     = local.upstream.ledger_public_network_access == "Enabled"
    error_message = "Whether the ledger's account has a public endpoint is read from the account and passed to the SOAR as the account gives it, and the SOAR refuses to plan when it says Disabled."
  }

  assert {
    condition     = module.soar.ticket_identities["servicenow"].name == "id-ldo-uks-default-001" && module.soar.ticket_identities["servicenow"].isolation_scope == "Regional"
    error_message = "The ticket identity can be assigned only in its own region unless the stack is told otherwise."
  }

  assert {
    condition     = module.soar.ticket_identities["servicenow"].assignment_restrictions.providers == tolist(["Microsoft.Logic/workflows"])
    error_message = "The ticket identity can be assigned only to a Logic App unless the stack is told otherwise."
  }

  assert {
    condition     = module.soar.workflow_definitions["logic-ldo-uks-default-ticket-servicenow"].parameters.table.value == "sn_si_incident" && module.soar.workflow_definitions["logic-ldo-uks-default-ticket-servicenow"].parameters.close_fields.value == jsonencode({ state = "3" })
    error_message = "A setting the stack leaves unset takes the module's own default."
  }
}

# An account that does not say whether it has a public endpoint is passed on as saying nothing, and
# the SOAR then checks nothing. What the SOAR does with an account that says Disabled is tested in
# modules/soar/tests: a test here cannot expect a failure from inside the module.
run "an_account_that_does_not_say_whether_it_has_a_public_endpoint" {
  command = plan

  override_data {
    target = data.azapi_resource.ledger
    values = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001"
      output = {
        properties = {
          primaryEndpoints = { table = "https://saldouksdefault001.table.core.windows.net/" }
          networkAcls      = { defaultAction = "Allow" }
        }
      }
    }
  }

  assert {
    condition     = local.upstream.ledger_public_network_access == null && local.upstream.ledger_firewall_resource_ids == null
    error_message = "An account that does not say whether it has a public endpoint is passed on as saying nothing, and one whose firewall turns nobody away is not checked."
  }
}

run "settings_reach_the_ticket_logic_app" {
  command = plan

  variables {
    servicenow_table          = "incident"
    servicenow_field_defaults = { contact_type = "integration" }
    servicenow_close_fields   = { state = "7", close_code = "Solved (Permanently)" }
    claim_stale_minutes       = 10
    sweep                     = { batch_size = 5 }
    watch                     = { offsets_minutes = [10, 40] }
    intake_allowed_caller_ips = ["203.0.113.0/24"]
  }

  assert {
    condition = { for name, parameter in module.soar.workflow_definitions["logic-ldo-uks-default-ticket-servicenow"].parameters : name => parameter.value } == {
      close_fields     = jsonencode({ close_code = "Solved (Permanently)", state = "7" })
      close_note_field = "close_notes"
      field_defaults   = jsonencode({ contact_type = "integration" })
      instance_url     = "https://example.service-now.com"
      note_field       = "work_notes"
      reopen_fields    = jsonencode({ state = "16" })
      severity_field   = "severity"
      severity_map     = jsonencode({ High = "1", Informational = "3", Low = "3", Medium = "2" })
      table            = "incident"
    }
    error_message = "What the stack is given reaches the ticket Logic App, and the rest keeps its default."
  }

  assert {
    condition     = strcontains(module.soar.workflow_definitions["logic-ldo-uks-default-sweep"].parameters.query.value, "let Batch = 5;") && strcontains(module.soar.workflow_definitions["logic-ldo-uks-default-sweep"].parameters.query.value, "let Grace = 20m;")
    error_message = "One sweep setting given leaves the others at their defaults."
  }

  assert {
    condition     = strcontains(module.soar.workflow_definitions["logic-ldo-uks-default-watch"].parameters.query.value, "let Offsets = dynamic([10, 40]);") && strcontains(module.soar.workflow_definitions["logic-ldo-uks-default-watch"].parameters.query.value, "let Interval = 5m;")
    error_message = "One watch setting given leaves the others at their defaults."
  }

  assert {
    condition     = module.soar.workflow_definitions["logic-ldo-uks-default-intake"].access_control.trigger.allowed_ips == tolist(["203.0.113.0/24"])
    error_message = "The caller addresses the stack is given reach intake's trigger."
  }
}

run "the_ticket_identity_can_be_let_out" {
  command = plan

  variables {
    ticket_identity_isolation_scope         = "None"
    ticket_identity_assignment_restrictions = []
  }

  assert {
    condition     = module.soar.ticket_identities["servicenow"].isolation_scope == "None" && length(module.soar.ticket_identities["servicenow"].assignment_restrictions.providers) == 0
    error_message = "The stack can lift the region limit and the restriction."
  }
}

run "the_instance_address_must_be_https_with_no_path" {
  command = plan

  variables {
    servicenow_instance_url = "https://example.service-now.com/"
  }

  expect_failures = [var.servicenow_instance_url]
}

run "the_instance_address_is_needed" {
  command = plan

  variables {
    servicenow_instance_url = ""
  }

  expect_failures = [var.servicenow_instance_url]
}

run "the_audience_must_not_be_empty" {
  command = plan

  variables {
    servicenow_audience = " "
  }

  expect_failures = [var.servicenow_audience]
}

# Data loss prevention and insider risk tickets kept apart: a destination for them, which only the
# people cleared to see them can read, and the purview responder raising its tickets there.
run "purview_tickets_can_be_raised_in_a_destination_of_their_own" {
  command = plan

  variables {
    ticket_destinations = {
      confidential = { system = "servicenow", table = "sn_si_incident", field_defaults = { assignment_group = "0f0e0d0c0b0a09080706050403020100" } }
    }
    responders = {
      default = {}
      purview = { priority = 5, title_prefix = "Confidential: ", destination = "confidential", products = ["Microsoft Data Loss Prevention", "Microsoft Insider Risk Management"] }
    }
  }

  assert {
    condition     = module.soar.workflow_definitions["logic-ldo-uks-default-responder-purview"].parameters.destination.value == "confidential" && module.soar.workflow_definitions["logic-ldo-uks-default-responder-purview"].parameters.title_prefix.value == "Confidential: "
    error_message = "A responder's destination and title prefix given to the stack reach the responder."
  }

  assert {
    condition     = jsondecode(module.soar.workflow_definitions["logic-ldo-uks-default-ticket-servicenow"].parameters.destinations.value).confidential.field_defaults == { assignment_group = "0f0e0d0c0b0a09080706050403020100" }
    error_message = "A destination given to the stack reaches the ticket Logic App, with its own fields."
  }
}

# No ticket is raised for an incident whose alerts all come from a product named in skipped. The
# stack only passes the list on, so the rule itself lives in one place, the module.
run "the_products_no_ticket_is_raised_for_reach_the_dispatcher" {
  command = plan

  variables {
    skipped = {
      products = ["Microsoft Cloud App Security", "Microsoft Defender for Cloud Apps"]
    }
  }

  assert {
    condition     = jsondecode(module.soar.workflow_definitions["logic-ldo-uks-default-dispatcher"].parameters.skipped_products.value) == ["microsoft cloud app security", "microsoft defender for cloud apps"]
    error_message = "The products named in the stack's skipped reach the dispatcher."
  }

  assert {
    condition     = output.workflow_names.skipped == "logic-ldo-uks-default-skipped"
    error_message = "The stack gives back the name of the Logic App that records an incident no ticket is raised for."
  }
}

run "nothing_is_left_without_a_ticket_unless_the_stack_is_told" {
  command = plan

  assert {
    condition     = jsondecode(module.soar.workflow_definitions["logic-ldo-uks-default-dispatcher"].parameters.skipped_products.value) == []
    error_message = "With skipped unset the dispatcher is told of no product to leave without a ticket."
  }
}
