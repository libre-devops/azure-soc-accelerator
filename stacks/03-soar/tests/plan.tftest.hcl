# Plans the stack with every provider mocked: no Azure sign-in and nothing created. It proves the
# stack plans from nothing (no resource address depends on a value only known after apply) and that
# the Logic Apps, role assignments and automation rules it plans are the ones the design names.

mock_provider "azurerm" {}
mock_provider "azapi" {}
mock_provider "azuread" {}
mock_provider "time" {}

override_data {
  target = data.azurerm_client_config.current
  values = {
    subscription_id = "00000000-0000-0000-0000-000000000000"
    tenant_id       = "11111111-1111-1111-1111-111111111111"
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
    id     = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001"
    output = { properties = { primaryEndpoints = { table = "https://saldouksdefault001.table.core.windows.net/" } } }
  }
}

override_data {
  target = data.azuread_service_principal.sentinel[0]
  values = {
    object_id = "33333333-3333-3333-3333-333333333333"
  }
}

variables {
  servicenow_instance_url = "https://example.service-now.com"
  servicenow_audience     = "api://44444444-4444-4444-4444-444444444444"
}

run "plans_from_nothing" {
  command = plan

  assert {
    condition = toset(keys(module.definitions.workflows)) == toset([
      "logic-ldo-uks-default-responder-cloud",
      "logic-ldo-uks-default-responder-default",
      "logic-ldo-uks-default-responder-email",
      "logic-ldo-uks-default-responder-endpoint",
      "logic-ldo-uks-default-responder-identity",
      "logic-ldo-uks-default-dispatcher",
      "logic-ldo-uks-default-sweep",
      "logic-ldo-uks-default-sync",
      "logic-ldo-uks-default-ticket-servicenow",
    ])
    error_message = "The stack should plan one dispatcher, one sync, one sweep, one ticket Logic App and one responder per product."
  }

  assert {
    condition     = output.ticket_system == "servicenow"
    error_message = "With one ticket system configured and none named, new tickets go to the one there is."
  }

  assert {
    condition     = local.ticket_identity_names == { servicenow = "id-ldo-uks-default-001" }
    error_message = "A ticket identity is created for each ticket system that is configured, and for no other."
  }

  assert {
    condition     = !can(jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-default"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.retryPolicy)
    error_message = "With ServiceNow, a responder's failed open keeps the platform's retries: a second try finds the first try's ticket."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-servicenow"].definition).actions["Scope_-_Ticket"].actions["Switch_-_Operation"].cases.Open.actions["Condition_-_Create"].actions["HTTP_-_Create_ticket"].inputs.retryPolicy.type == "none"
    error_message = "A create is never sent twice: the same request again would make a second ticket."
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
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].definition).actions["Scope_-_Dispatcher"].type == "Scope"
    error_message = "The dispatcher's definition should be known when the plan is made, before the resource group exists."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-dispatcher"].access_control == null
    error_message = "The dispatcher's trigger is open unless caller addresses are given: an empty list would shut Microsoft Sentinel out."
  }

  assert {
    condition     = length(module.definitions.workflows["logic-ldo-uks-default-responder-identity"].access_control.trigger.allowed_ips) == 0
    error_message = "A responder's trigger takes calls from other Logic Apps only."
  }
}

run "the_sweep_must_leave_a_run_in_progress_alone" {
  command = plan

  variables {
    claim_stale_minutes = 30
  }

  expect_failures = [var.sweep]
}

run "jira_alone" {
  command = plan

  variables {
    servicenow_instance_url = ""
    servicenow_audience     = ""
    jira_web_trigger_url    = "https://example.invalid/x1/made-up"
    jira_audience           = "api://55555555-5555-5555-5555-555555555555"
    jira_project            = "SOC"
  }

  assert {
    condition = toset(keys(module.definitions.workflows)) == toset([
      "logic-ldo-uks-default-responder-cloud",
      "logic-ldo-uks-default-responder-default",
      "logic-ldo-uks-default-responder-email",
      "logic-ldo-uks-default-responder-endpoint",
      "logic-ldo-uks-default-responder-identity",
      "logic-ldo-uks-default-dispatcher",
      "logic-ldo-uks-default-sweep",
      "logic-ldo-uks-default-sync",
      "logic-ldo-uks-default-ticket-jira",
    ])
    error_message = "With Jira alone, the one ticket Logic App is Jira's."
  }

  assert {
    condition     = output.ticket_system == "jira"
    error_message = "With Jira alone and no ticket system named, new tickets go to Jira."
  }

  assert {
    condition     = local.ticket_identity_names == { jira = "id-ldo-uks-default-002" }
    error_message = "Jira's ticket identity keeps its own number whether or not ServiceNow is configured."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].identity.identity_ids == ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-002"]
    error_message = "The Jira ticket Logic App signs in as Jira's ticket identity."
  }

  assert {
    condition = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].parameters.settings.value) == {
      project         = "SOC"
      issueType       = "Task"
      priorityMap     = { High = "High", Medium = "Medium", Low = "Low", Informational = "Lowest" }
      labels          = ["sentinel-incident"]
      closeStatus     = ""
      reopenStatus    = ""
      closeResolution = ""
    }
    error_message = "The Jira settings reach the app under the names it reads them by."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-default"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.retryPolicy.type == "none"
    error_message = "With Jira, a responder's failed open is not tried again at once: Jira's search trails a new issue, and a second try could make a second."
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-default"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.host.workflow.id, "/logic-ldo-uks-default-ticket-jira")
    error_message = "With Jira alone, the responders raise tickets through the Jira ticket Logic App."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].definition).actions["Scope_-_Ticket"].actions["Condition_-_Open"].actions["HTTP_-_Open_ticket"].inputs.retryPolicy.type == "none"
    error_message = "An open is never sent to the Jira app twice in a row."
  }
}

run "both_ticket_systems" {
  command = plan

  variables {
    jira_web_trigger_url = "https://example.invalid/x1/made-up"
    jira_audience        = "api://55555555-5555-5555-5555-555555555555"
    jira_project         = "SOC"
    ticket_system        = "jira"
  }

  assert {
    condition     = length(keys(module.definitions.workflows)) == 10 && alltrue([for system in ["servicenow", "jira"] : contains(keys(module.definitions.workflows), "logic-ldo-uks-default-ticket-${system}")])
    error_message = "With both configured, each ticket system has its ticket Logic App."
  }

  assert {
    condition     = local.ticket_identity_names == { servicenow = "id-ldo-uks-default-001", jira = "id-ldo-uks-default-002" }
    error_message = "Each ticket system has an identity of its own."
  }

  assert {
    condition     = alltrue([for system in ["servicenow", "jira"] : strcontains(module.definitions.workflows["logic-ldo-uks-default-sync"].definition, "Workflow_-_Ticket_${system}")])
    error_message = "Sync can tell a ticket in either system, whichever one new tickets go to."
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-identity"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.host.workflow.id, "/logic-ldo-uks-default-ticket-jira")
    error_message = "New tickets go to the ticket system that is named."
  }
}

run "with_both_configured_one_must_be_named" {
  command = plan

  variables {
    jira_web_trigger_url = "https://example.invalid/x1/made-up"
    jira_audience        = "api://55555555-5555-5555-5555-555555555555"
    jira_project         = "SOC"
  }

  expect_failures = [var.ticket_system]
}

run "a_ticket_system_is_needed" {
  command = plan

  variables {
    servicenow_instance_url = ""
    servicenow_audience     = ""
  }

  expect_failures = [var.servicenow_instance_url]
}

run "the_ticket_system_named_must_be_configured" {
  command = plan

  variables {
    ticket_system = "jira"
  }

  expect_failures = [var.ticket_system]
}

run "jira_needs_its_audience_and_its_project" {
  command = plan

  variables {
    jira_web_trigger_url = "https://example.invalid/x1/made-up"
    ticket_system        = "servicenow"
  }

  expect_failures = [var.jira_audience, var.jira_project]
}

run "the_jira_address_must_be_https" {
  command = plan

  variables {
    jira_web_trigger_url = "http://example.invalid/x1/made-up"
    jira_audience        = "api://55555555-5555-5555-5555-555555555555"
    jira_project         = "SOC"
    ticket_system        = "servicenow"
  }

  expect_failures = [var.jira_web_trigger_url]
}

run "a_jira_label_holds_no_space" {
  command = plan

  variables {
    jira_labels = ["sentinel incident"]
  }

  expect_failures = [var.jira_labels]
}

run "the_audience_must_not_be_empty" {
  command = plan

  variables {
    servicenow_audience = ""
  }

  expect_failures = [var.servicenow_audience]
}

run "the_instance_address_must_be_https_with_no_path" {
  command = plan

  variables {
    servicenow_instance_url = "https://example.service-now.com/"
  }

  expect_failures = [var.servicenow_instance_url]
}

run "the_default_responder_must_exist" {
  command = plan

  variables {
    default_responder = "nosuch"
  }

  expect_failures = [var.default_responder]
}
