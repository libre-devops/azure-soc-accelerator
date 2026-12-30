# Plans the module for Logic App Standard with every provider mocked. It proves that with
# hosting = "standard" the module creates no Consumption Logic App, describes one app for each
# workflow, and points the automation rules and the roles at the apps it is given. What the
# definitions hold on Standard is checked by `just gate`, not here.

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
  target = data.azuread_service_principal.sentinel[0]
  values = {
    object_id = "33333333-3333-3333-3333-333333333333"
  }
}

override_data {
  target = data.azuread_service_principals.unified_actions[0]
  values = {
    object_ids = ["55555555-5555-5555-5555-555555555555"]
  }
}

variables {
  location            = "uksouth"
  name_prefix         = "logic-ldo-uks-default"
  resource_group_name = "rg-ldo-uks-default-002"

  platform = {
    workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
    workspace_guid     = "22222222-2222-2222-2222-222222222222"
    dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
    ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
    ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
    logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"
  }

  servicenow = {
    instance_url  = "https://example.service-now.com"
    audience      = "api://44444444-4444-4444-4444-444444444444"
    identity_name = "id-ldo-uks-default-001"
  }

  hosting = "standard"

  # What modules/soar-standard-hosting gives back for the fourteen apps the default responders make.
  standard = {
    logic_app_ids = {
      for name in [
        "dispatcher", "intake", "responder-cloud", "responder-default", "responder-email", "responder-endpoint", "responder-identity",
        "responder-purview", "responder-xdr", "skipped", "sweep", "sync", "ticket-servicenow", "watch",
      ] : "logic-ldo-uks-default-${name}" => "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/sites/logic-ldo-uks-default-${name}"
    }
    identity_principal_ids = {
      for name in [
        "dispatcher", "intake", "responder-cloud", "responder-default", "responder-email", "responder-endpoint", "responder-identity",
        "responder-purview", "responder-xdr", "skipped", "sweep", "sync", "watch",
      ] : "logic-ldo-uks-default-${name}" => "77777777-7777-7777-7777-777777777777"
    }
    deployment_ids = {
      for name in [
        "dispatcher", "intake", "responder-cloud", "responder-default", "responder-email", "responder-endpoint", "responder-identity",
        "responder-purview", "responder-xdr", "skipped", "sweep", "sync", "ticket-servicenow", "watch",
      ] : "logic-ldo-uks-default-${name}" => "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/sites/logic-ldo-uks-default-${name}/extensions/ZipDeploy"
    }
  }
}

run "standard_creates_no_consumption_logic_app" {
  command = plan

  assert {
    condition     = output.hosting == "standard" && length(module.workflows) == 0
    error_message = "On Standard the module creates no Consumption Logic App: the apps come from modules/soar-standard-hosting."
  }

  assert {
    condition     = toset(keys(output.standard_apps)) == toset(keys(var.standard.logic_app_ids))
    error_message = "There is one app for each workflow, with the workflow's name."
  }

  assert {
    condition     = output.workflow_ids == var.standard.logic_app_ids
    error_message = "The module's Logic App ids are the apps it was given."
  }
}

run "each_app_says_who_may_call_it_and_what_it_calls" {
  command = plan

  assert {
    condition = (
      output.standard_apps["logic-ldo-uks-default-dispatcher"].inbound_service_tag == "AzureSentinel"
      && output.standard_apps["logic-ldo-uks-default-intake"].inbound_service_tag == "ActionGroup"
      && length([for name, app in output.standard_apps : name if app.inbound_service_tag != null]) == 2
    )
    error_message = "Only the dispatcher and intake are called from outside the network, each from its own service tag."
  }

  assert {
    condition = (
      contains(output.standard_apps["logic-ldo-uks-default-dispatcher"].connections, "azuresentinel")
      && length(flatten([for name, app in output.standard_apps : app.connections])) == 1
    )
    error_message = "Only the dispatcher uses a connection: its trigger from Microsoft Sentinel."
  }

  assert {
    condition = (
      toset(output.standard_apps["logic-ldo-uks-default-sweep"].callees) == toset(["logic-ldo-uks-default-sync"])
      && toset(output.standard_apps["logic-ldo-uks-default-sync"].callees) == toset(["logic-ldo-uks-default-ticket-servicenow"])
      && length(output.standard_apps["logic-ldo-uks-default-watch"].callees) == 0
      && length(output.standard_apps["logic-ldo-uks-default-ticket-servicenow"].callees) == 0
    )
    error_message = "An app's callees are the apps its own definition calls. Watch and the ticket Logic App call no app."
  }

  assert {
    condition = (
      output.standard_apps["logic-ldo-uks-default-ticket-servicenow"].identity.type == "UserAssigned"
      && length([for name, app in output.standard_apps : name if app.identity != null]) == 1
    )
    error_message = "The ticket Logic App signs in as the ticket identity. Every other app has an identity of its own."
  }
}

run "a_request_for_a_callees_address_is_tried_again_for_long_enough" {
  command = plan

  # Azure throttles the request for a whole subscription, for minutes at a time, once many runs
  # ask together. The default policy's four tries were all refused in the live run.
  assert {
    condition = alltrue([
      for name, app in output.standard_apps :
      length(regexall("/listCallbackUrl\"", app.workflow_json)) == length(regexall("\"maximumInterval\":\\s*\"PT3M\"", app.workflow_json))
    ])
    error_message = "Every step that asks Azure Resource Manager for a callee's address carries the long retry policy."
  }

  assert {
    condition = sum([
      for name, app in output.standard_apps : length(regexall("/listCallbackUrl\"", app.workflow_json))
    ]) >= 19
    error_message = "There is a step that asks for a callee's address for every call between apps: at least one for each pair of caller and callee."
  }
}

run "with_a_microsoft_entra_id_token_a_call_asks_azure_resource_manager_for_nothing" {
  command = plan

  variables {
    app_calls = {
      authentication = "entra_id"
      audience       = "api://88888888-8888-8888-8888-888888888888"
      host_suffix    = "ase-ldo-uks-default-001.p.azurewebsites.net"
    }
  }

  assert {
    condition = alltrue([
      for name, app in output.standard_apps :
      length(regexall("/listCallbackUrl\"", app.workflow_json)) == 0 && length(regexall("HTTP_-_Callback_URL_for_", app.workflow_json)) == 0
    ])
    error_message = "With entra_id no app asks Azure Resource Manager for another app's address."
  }

  assert {
    condition = alltrue([
      for name, app in output.standard_apps :
      length(regexall("\"uri\":\\s*\"https://logic-ldo-uks-default-[a-z-]+\\.ase-ldo-uks-default-001\\.p\\.azurewebsites\\.net/api/[^\"]+/triggers/[^\"/]+/invoke\"", app.workflow_json))
      == length(regexall("\"audience\":\\s*\"api://88888888-8888-8888-8888-888888888888\"", app.workflow_json))
    ])
    error_message = "Every call to another app posts to that app's own address, and asks for a token for the audience."
  }

  assert {
    condition = sum([
      for name, app in output.standard_apps : length(regexall("\"audience\":\\s*\"api://88888888-8888-8888-8888-888888888888\"", app.workflow_json))
    ]) >= 19
    error_message = "There is a call with a token for every call between apps: at least one for each pair of caller and callee."
  }

  # The pairs are what each callee's authentication is built from, as the role assignments are
  # with a signed callback URL, so the two must agree.
  assert {
    condition = (
      { for name, app in output.standard_apps : name => app.callees }
      == { for name, app in run.each_app_says_who_may_call_it_and_what_it_calls.standard_apps : name => app.callees }
    )
    error_message = "Each app calls the same apps whichever way a callee knows its caller."
  }
}

run "a_microsoft_entra_id_token_needs_an_audience_and_the_apps_domain" {
  command = plan

  variables {
    app_calls = {
      authentication = "entra_id"
      audience       = "api://88888888-8888-8888-8888-888888888888"
    }
  }

  expect_failures = [var.app_calls]
}

run "the_audience_is_an_app_registrations_identifier" {
  command = plan

  variables {
    app_calls = {
      authentication = "entra_id"
      audience       = "https://example.com/soar"
      host_suffix    = "ase-ldo-uks-default-001.p.azurewebsites.net"
    }
  }

  expect_failures = [var.app_calls]
}

run "a_call_is_made_one_of_two_ways" {
  command = plan

  variables {
    app_calls = {
      authentication = "shared_key"
    }
  }

  expect_failures = [var.app_calls]
}

run "the_automation_rules_name_the_dispatchers_workflow_in_its_app" {
  command = plan

  assert {
    condition     = output.dispatcher_playbook_id == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/sites/logic-ldo-uks-default-dispatcher/workflows/logic-ldo-uks-default-dispatcher"
    error_message = "Microsoft Sentinel runs a Standard playbook by the app's id, then /workflows/ and the workflow's name."
  }

  assert {
    condition = (
      length(module.automation_rules.automation_rules) == 0
      && toset(keys(module.automation_rules_standard.automation_rules)) == toset(["logic-ldo-uks-default-incident-created", "logic-ldo-uks-default-incident-updated"])
    )
    error_message = "On Standard both rules come from the azapi module, because the azurerm provider refuses a Standard workflow's id."
  }

  assert {
    condition = (
      local.watch_role_assignments.watch_runs_dispatcher.scope == var.standard.logic_app_ids["logic-ldo-uks-default-dispatcher"]
      && local.watch_role_assignments.watch_runs_dispatcher.principal_ids == ["77777777-7777-7777-7777-777777777777"]
    )
    error_message = "Watch may ask Microsoft Sentinel to run the dispatcher: the role is on the dispatcher's app, held by watch's own identity."
  }
}

# On Standard the apps reach the ledger through a private endpoint, so an account with its public
# endpoint off is the tier's own design and stops nothing.
run "standard_does_not_need_the_ledgers_public_endpoint" {
  command = plan

  variables {
    platform = {
      workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      workspace_guid     = "22222222-2222-2222-2222-222222222222"
      dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
      ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
      ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
      logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"

      ledger_public_network_access = "Disabled"
    }
  }

  assert {
    condition     = length(terraform_data.ledger_firewall) == 0
    error_message = "On Standard a ledger with no public endpoint is not checked: the apps do not use it."
  }
}

run "standard_needs_the_apps" {
  command = plan

  variables {
    standard = null
  }

  expect_failures = [var.standard]
}

run "consumption_describes_no_apps" {
  command = plan

  variables {
    hosting  = "consumption"
    standard = null
  }

  assert {
    condition     = output.hosting == "consumption" && length(output.standard_apps) == 0 && length(module.workflows) == 1
    error_message = "On Consumption the module creates the Logic Apps itself and describes no app for the hosting module."
  }
}
