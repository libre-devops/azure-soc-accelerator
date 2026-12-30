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
  jira_web_trigger_url = "https://example.invalid/x1/made-up"
  jira_audience        = "api://55555555-5555-5555-5555-555555555555"
  jira_project         = "SOC"
}

run "plans_from_nothing" {
  command = plan

  assert {
    condition     = output.ticket_system == "jira" && output.workflow_names.tickets == { jira = "logic-ldo-uks-default-ticket-jira" }
    error_message = "This stack raises tickets in Jira and has the one ticket Logic App."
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
    condition     = module.soar.ticket_identities["jira"].name == "id-ldo-uks-default-001" && module.soar.ticket_identities["jira"].isolation_scope == "Regional"
    error_message = "The ticket identity can be assigned only in its own region unless the stack is told otherwise."
  }

  assert {
    condition     = module.soar.ticket_identities["jira"].assignment_restrictions.providers == tolist(["Microsoft.Logic/workflows"])
    error_message = "The ticket identity can be assigned only to a Logic App unless the stack is told otherwise."
  }

  assert {
    condition = jsondecode(module.soar.workflow_definitions["logic-ldo-uks-default-ticket-jira"].parameters.settings.value) == {
      project         = "SOC"
      issueType       = "Task"
      priorityMap     = { High = "High", Medium = "Medium", Low = "Low", Informational = "Lowest" }
      labels          = ["sentinel-incident"]
      closeStatus     = ""
      reopenStatus    = ""
      closeResolution = ""
    }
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
    jira_issue_type           = "Incident"
    jira_labels               = []
    jira_close_status         = "Resolved"
    jira_close_resolution     = "Done"
    claim_stale_minutes       = 10
    sweep                     = { batch_size = 5 }
    watch                     = { offsets_minutes = [10, 40] }
    intake_allowed_caller_ips = ["203.0.113.0/24"]
  }

  assert {
    condition = jsondecode(module.soar.workflow_definitions["logic-ldo-uks-default-ticket-jira"].parameters.settings.value) == {
      project         = "SOC"
      issueType       = "Incident"
      priorityMap     = { High = "High", Medium = "Medium", Low = "Low", Informational = "Lowest" }
      labels          = []
      closeStatus     = "Resolved"
      reopenStatus    = ""
      closeResolution = "Done"
    }
    error_message = "What the stack is given reaches the Jira app, an empty list of labels included, and the rest keeps its default."
  }

  assert {
    condition     = module.soar.workflow_definitions["logic-ldo-uks-default-ticket-jira"].parameters.web_trigger_url.value == "https://example.invalid/x1/made-up"
    error_message = "The ticket Logic App calls the web trigger the stack is given."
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
    condition     = module.soar.ticket_identities["jira"].isolation_scope == "None" && length(module.soar.ticket_identities["jira"].assignment_restrictions.providers) == 0
    error_message = "The stack can lift the region limit and the restriction."
  }
}

run "the_web_trigger_address_must_be_https" {
  command = plan

  variables {
    jira_web_trigger_url = "http://example.invalid/x1/made-up"
  }

  expect_failures = [var.jira_web_trigger_url]
}

run "the_web_trigger_address_is_needed" {
  command = plan

  variables {
    jira_web_trigger_url = ""
  }

  expect_failures = [var.jira_web_trigger_url]
}

run "the_audience_must_not_be_empty" {
  command = plan

  variables {
    jira_audience = " "
  }

  expect_failures = [var.jira_audience]
}

run "the_project_must_be_a_project_key" {
  command = plan

  variables {
    jira_project = "soc"
  }

  expect_failures = [var.jira_project]
}

# Data loss prevention and insider risk tickets kept apart: a project for them, which only the people
# cleared to see them can browse, and the purview responder raising its tickets there.
run "purview_tickets_can_be_raised_in_a_destination_of_their_own" {
  command = plan

  variables {
    ticket_destinations = {
      confidential = { system = "jira", project = "SEC" }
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
    condition     = jsondecode(module.soar.workflow_definitions["logic-ldo-uks-default-ticket-jira"].parameters.destinations.value).confidential.project == "SEC"
    error_message = "A destination given to the stack reaches the ticket Logic App, with its own project."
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
