# Plans the module with every provider mocked: no Azure sign-in and nothing created. It proves the
# module plans from nothing (no resource address depends on a value only known after apply), that
# the Logic Apps and identities it plans are the ones the design names, and that settings which
# could not work are refused before anything is created.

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
      "logic-ldo-uks-default-responder-purview",
      "logic-ldo-uks-default-responder-xdr",
      "logic-ldo-uks-default-dispatcher",
      "logic-ldo-uks-default-intake",
      "logic-ldo-uks-default-skipped",
      "logic-ldo-uks-default-sweep",
      "logic-ldo-uks-default-sync",
      "logic-ldo-uks-default-ticket-servicenow",
      "logic-ldo-uks-default-watch",
    ])
    error_message = "The module should plan one dispatcher, one intake, one skipped, one sync, one sweep, one watch, one ticket Logic App and one responder per product."
  }

  assert {
    condition     = output.ticket_system == "servicenow"
    error_message = "With one ticket system given settings and none named, new tickets go to the one there is."
  }

  assert {
    condition     = local.ticket_identity_names == { servicenow = "id-ldo-uks-default-001" }
    error_message = "A ticket identity is created for each ticket system that has settings, and for no other."
  }

  assert {
    condition     = keys(local.ticket_identities) == ["id-ldo-uks-default-001"] && local.ticket_identities["id-ldo-uks-default-001"].isolation_scope == "Regional"
    error_message = "A ticket identity can be assigned only in its own region, unless told otherwise."
  }

  assert {
    condition     = local.ticket_identities["id-ldo-uks-default-001"].assignment_restrictions.providers == tolist(["Microsoft.Logic/workflows"])
    error_message = "A ticket identity can be assigned only to a Logic App, unless told otherwise."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-ticket-servicenow"].identity.identity_ids == ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-001"]
    error_message = "The ServiceNow ticket Logic App signs in as ServiceNow's ticket identity."
  }

  assert {
    condition = { for name, parameter in module.definitions.workflows["logic-ldo-uks-default-ticket-servicenow"].parameters : name => parameter.value } == {
      close_fields     = jsonencode({ state = "3" })
      close_note_field = "close_notes"
      field_defaults   = jsonencode({})
      instance_url     = "https://example.service-now.com"
      note_field       = "work_notes"
      reopen_fields    = jsonencode({ state = "16" })
      severity_field   = "severity"
      severity_map     = jsonencode({ High = "1", Informational = "3", Low = "3", Medium = "2" })
      table            = "sn_si_incident"
    }
    error_message = "Settings that are not given take the stock values of Security Incident Response."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-default"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.retryPolicy.type == "none"
    error_message = "A responder asks its ticket Logic App once, whatever the ticket system: it holds the claim while it waits, and a claim must outlast the open."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-servicenow"].definition).actions["Scope_-_Ticket"].actions["Switch_-_Operation"].cases.Open.actions["HTTP_-_Find_ticket"].inputs.retryPolicy == { type = "fixed", count = 2, interval = "PT10S" }
    error_message = "A call that is safe to repeat is tried three times, ten seconds apart, and no more, so an open ends inside the time a claim lasts."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-servicenow"].definition).actions["Scope_-_Ticket"].actions["Switch_-_Operation"].cases.Open.actions["Condition_-_Create"].actions["HTTP_-_Create_ticket"].inputs.retryPolicy.type == "none"
    error_message = "A create is never sent twice: the same request again would make a second ticket."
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

  # The scope is the resource group's id, which is not known until it is created.
  assert {
    condition = (
      toset(keys(local.defender_role_assignments)) == toset(["defender_runs_playbooks"])
      && tolist(local.defender_role_assignments.defender_runs_playbooks.principal_ids) == tolist(["55555555-5555-5555-5555-555555555555"])
      && tolist(local.defender_role_assignments.defender_runs_playbooks.role_names) == tolist(["Logic App Contributor"])
    )
    error_message = "Microsoft's UnifiedActions service principal, as looked up, gets Logic App Contributor and no other role."
  }
}

run "the_defender_role_can_be_left_out" {
  command = plan

  variables {
    defender_unified_actions = false
  }

  assert {
    condition     = length(local.defender_role_assignments) == 0 && length(data.azuread_service_principals.unified_actions) == 0
    error_message = "With the Defender role left out, nothing is looked up and nothing is assigned."
  }
}

run "a_given_unified_actions_object_id_is_not_looked_up" {
  command = plan

  variables {
    defender_unified_actions_object_id = "66666666-6666-6666-6666-666666666666"
  }

  assert {
    condition     = tolist(local.defender_role_assignments.defender_runs_playbooks.principal_ids) == tolist(["66666666-6666-6666-6666-666666666666"]) && length(data.azuread_service_principals.unified_actions) == 0
    error_message = "An object id given for UnifiedActions is used as it is, without reading Microsoft Entra ID."
  }
}

run "a_tenant_without_unified_actions_stops_the_plan" {
  command = plan

  override_data {
    target = data.azuread_service_principals.unified_actions[0]
    values = {
      object_ids = []
    }
  }

  expect_failures = [data.azuread_service_principals.unified_actions]
}

# A timer with no start time fires as its workflow is created, before the workflow's identity holds
# a role. The sweep's first run waits one interval from the plan, and never less than half an hour:
# the apply takes minutes and Azure can take ten more to honour a new role. The plan already shows
# when.
run "the_sweep_first_runs_no_sooner_than_half_an_hour_after_it_is_deployed" {
  command = plan

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sweep"].definition).triggers.Recurrence.recurrence.startTime == timeadd(plantimestamp(), "30m")
    error_message = "The sweep's timer should start half an hour after the plan when its interval (15 minutes by default) is shorter than that, and the plan should know when."
  }

  assert {
    condition = alltrue([
      for line in ["let Lookback = 7d;", "let Grace = 20m;", "let Batch = 20;", "let RetryCap = 240m;"] :
      strcontains(module.definitions.workflows["logic-ldo-uks-default-sweep"].parameters.query.value, line)
    ])
    error_message = "The sweep's query should carry the defaults: 7 days back, 20 minutes' grace, 20 a run, and waits of up to 4 hours between tries of one incident."
  }

  assert {
    condition     = can(regex("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$", jsondecode(module.definitions.workflows["logic-ldo-uks-default-sweep"].definition).triggers.Recurrence.recurrence.startTime))
    error_message = "The sweep's start time should be UTC with no fraction of a second, the form a Recurrence trigger takes without a time zone."
  }
}

# A responder asks its ticket Logic App once, and against a ticket system that has stopped answering
# that one ask can take about 8 minutes. A claim that ran out sooner would let a second responder
# start beside the first, and both could raise a ticket.
run "a_claim_outlasts_the_longest_open" {
  command = plan

  variables {
    claim_stale_minutes = 9
  }

  expect_failures = [var.claim_stale_minutes]
}

run "the_sweep_must_leave_a_run_in_progress_alone" {
  command = plan

  variables {
    claim_stale_minutes = 30
  }

  expect_failures = [var.sweep]
}

run "a_sweep_with_a_longer_interval_first_runs_one_interval_after_it_is_deployed" {
  command = plan

  variables {
    sweep = {
      interval_minutes  = 45
      retry_cap_minutes = 60
    }
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sweep"].definition).triggers.Recurrence.recurrence.startTime == timeadd(plantimestamp(), "45m")
    error_message = "A sweep that runs less often than every half hour should first run one interval after the plan."
  }

  assert {
    condition     = strcontains(module.definitions.workflows["logic-ldo-uks-default-sweep"].parameters.query.value, "let RetryCap = 60m;")
    error_message = "The sweep's query should take the longest wait between tries it is given."
  }
}

# The sweep's first wait after a try that changed nothing is its grace, and the waits only grow from
# there, so a longest wait shorter than the grace would mean nothing.
run "the_sweeps_longest_wait_is_no_shorter_than_its_first" {
  command = plan

  variables {
    sweep = { retry_cap_minutes = 10 }
  }

  expect_failures = [var.sweep]
}

# Watch follows each new ticket for its first hour or so, running its incident through the
# dispatcher again so sync can name what arrived since. It is timed like the sweep, and its query
# keeps time with its timer.
run "watch_first_runs_no_sooner_than_half_an_hour_after_it_is_deployed" {
  command = plan

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-watch"].definition).triggers.Recurrence.recurrence.startTime == timeadd(plantimestamp(), "30m")
    error_message = "Watch's timer should start half an hour after the plan when its interval (5 minutes by default) is shorter than that, and the plan should know when."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-watch"].definition).triggers.Recurrence.recurrence.interval == 5
    error_message = "Watch should run every 5 minutes by default."
  }

  assert {
    condition = alltrue([
      for line in [
        "let Offsets = dynamic([5, 15, 35, 75]);",
        "let Interval = 5m;",
        "let Anchor = datetime(${timeadd(plantimestamp(), "1650s")});",
        "let Lookback = 140m;",
      ] : strcontains(module.definitions.workflows["logic-ldo-uks-default-watch"].parameters.query.value, line)
    ])
    error_message = "Watch's query should look 5, 15, 35 and 75 minutes back by default, in windows one interval long that keep time with the timer (half an interval before each run), and read rows back 140 minutes."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-watch"].enabled
    error_message = "Watch should run unless it is turned off."
  }
}

run "watch_takes_its_interval_and_offsets" {
  command = plan

  variables {
    watch = {
      interval_minutes = 10
      offsets_minutes  = [10, 30]
    }
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-watch"].definition).triggers.Recurrence.recurrence.interval == 10
    error_message = "Watch's timer should take the interval given."
  }

  assert {
    condition = alltrue([
      for line in ["let Offsets = dynamic([10, 30]);", "let Interval = 10m;", "let Lookback = 100m;"] :
      strcontains(module.definitions.workflows["logic-ldo-uks-default-watch"].parameters.query.value, line)
    ])
    error_message = "Watch's query should take the offsets and interval given, and read back the longest offset, an interval and an hour more."
  }
}

run "watch_can_be_turned_off" {
  command = plan

  variables {
    watch = { enabled = false }
  }

  assert {
    condition     = !module.definitions.workflows["logic-ldo-uks-default-watch"].enabled && contains(keys(module.definitions.workflows), "logic-ldo-uks-default-watch")
    error_message = "Watch turned off is still deployed, with its timer stopped."
  }
}

run "each_logic_app_holds_its_roles_in_entries_of_its_own" {
  command = plan

  assert {
    condition     = alltrue([for e in values(local.workflow_role_assignments) : length(e.principal_ids) == 1 && length(e.role_names) == 1])
    error_message = "Each Logic App holds each role in an entry of its own. The role assignment module keys an entry's assignments by each principal's place in its list, so a list shared by several Logic Apps moves their assignments whenever one is added."
  }

  assert {
    condition = toset(keys(local.workflow_role_assignments)) == toset(flatten([
      for holder in ["dispatcher", "skipped", "sync", "sweep", "responder_cloud", "responder_default", "responder_email", "responder_endpoint", "responder_identity", "responder_purview", "responder_xdr"] : concat(
        ["${holder}_incident_rows", "${holder}_sentinel"],
        holder == "sweep" ? [] : ["${holder}_ledger"],
      )
    ]))
    error_message = "The roles are labelled by the Logic App that holds them and what they are for, and every Logic App but the sweep writes to the ledger."
  }

  assert {
    condition = (
      local.workflow_role_assignments.responder_purview_ledger.scope == var.platform.ledger_table_id
      && tolist(local.workflow_role_assignments.responder_purview_ledger.role_names) == tolist(["Storage Table Data Contributor"])
      && local.workflow_role_assignments.sweep_incident_rows.scope == var.platform.dcr_id
      && tolist(local.workflow_role_assignments.sweep_incident_rows.role_names) == tolist(["Monitoring Metrics Publisher"])
      && local.workflow_role_assignments.dispatcher_sentinel.scope == var.platform.workspace_id
      && tolist(local.workflow_role_assignments.dispatcher_sentinel.role_names) == tolist(["Microsoft Sentinel Responder"])
    )
    error_message = "The ledger role is on the ledger table, the row role on the data collection rule, and the Sentinel role on the workspace."
  }
}

run "fewer_responders_leave_the_others_roles_where_they_were" {
  command = plan

  variables {
    responders = {
      default = {}
      xdr     = { priority = 90, products = ["Microsoft Defender XDR", "Microsoft 365 Defender"] }
    }
  }

  assert {
    condition = toset(keys(local.workflow_role_assignments)) == toset(flatten([
      for holder in ["dispatcher", "skipped", "sync", "sweep", "responder_default", "responder_xdr"] : concat(
        ["${holder}_incident_rows", "${holder}_sentinel"],
        holder == "sweep" ? [] : ["${holder}_ledger"],
      )
    ]))
    error_message = "A Logic App's roles keep their labels whichever other responders there are, so removing or adding one moves no other Logic App's assignments."
  }
}

run "watch_reads_and_runs_but_writes_nothing_and_never_touches_the_ledger" {
  command = plan

  assert {
    condition     = !contains(local.ledger_workflows, "logic-ldo-uks-default-watch") && !contains(local.row_writers, "logic-ldo-uks-default-watch") && !contains(keys(local.principal_ids), "logic-ldo-uks-default-watch")
    error_message = "Watch reads and writes no ledger row and writes no incident row, so it is in none of the lists that give those roles."
  }

  assert {
    condition = (
      toset(keys(local.watch_role_assignments)) == toset(["watch_sentinel", "watch_runs_dispatcher"])
      && tolist(local.watch_role_assignments.watch_sentinel.role_names) == tolist(["Microsoft Sentinel Responder"])
      && local.watch_role_assignments.watch_sentinel.scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      && tolist(local.watch_role_assignments.watch_runs_dispatcher.role_names) == tolist(["Microsoft Sentinel Playbook Operator"])
      && length(local.watch_role_assignments.watch_sentinel.principal_ids) == 1
      && length(local.watch_role_assignments.watch_runs_dispatcher.principal_ids) == 1
    )
    error_message = "Watch holds two roles, in entries of its own: Microsoft Sentinel Responder on the workspace, to query it and run a playbook on an incident, and Microsoft Sentinel Playbook Operator on the dispatcher, the playbook it names."
  }

  assert {
    condition = length(setintersection(
      toset(keys(module.definitions.workflows["logic-ldo-uks-default-watch"].parameters)),
      toset(["ledger_table_url", "logs_ingestion_uri", "storage_api_version"])
    )) == 0
    error_message = "Watch is given no ledger address and no way to write incident rows."
  }

  assert {
    condition     = !contains(keys(local.ledger_workflow_ids), "logic-ldo-uks-default-watch")
    error_message = "The ledger's firewall need not let watch in."
  }
}

run "watch_needs_a_whole_interval_of_an_hour_or_less" {
  command = plan

  variables {
    watch = { interval_minutes = 0 }
  }

  expect_failures = [var.watch]
}

run "watch_offsets_are_different_whole_minutes" {
  command = plan

  variables {
    watch = { offsets_minutes = [5, 5] }
  }

  expect_failures = [var.watch]
}

run "watch_needs_an_offset" {
  command = plan

  variables {
    watch = { offsets_minutes = [] }
  }

  expect_failures = [var.watch]
}

run "watch_looks_back_a_day_at_most" {
  command = plan

  variables {
    watch = { offsets_minutes = [5, 1441] }
  }

  expect_failures = [var.watch]
}

# Two rules run the dispatcher: one for an incident created, and one for an incident changed in any
# way its ticket is told of. That one is a Boolean Or, so a change that is two of them at once starts
# one run. An alert added is among them because it changes none of the other three.
run "one_rule_runs_the_dispatcher_for_every_change_the_ticket_is_told_of" {
  command = plan

  assert {
    condition = toset(keys(module.automation_rules.automation_rules)) == toset([
      "logic-ldo-uks-default-incident-created",
      "logic-ldo-uks-default-incident-updated",
    ])
    error_message = "The module should plan two automation rules: one for a new incident and one for a changed one."
  }

  assert {
    condition = (
      module.automation_rules.automation_rules["logic-ldo-uks-default-incident-created"].order == 100
      && module.automation_rules.automation_rules["logic-ldo-uks-default-incident-created"].triggers_when == "Created"
      && module.automation_rules.automation_rules["logic-ldo-uks-default-incident-created"].condition_json == null
    )
    error_message = "The first rule runs on every incident created, at the order given, with no condition."
  }

  assert {
    condition = jsondecode(module.automation_rules.automation_rules["logic-ldo-uks-default-incident-updated"].condition_json) == jsondecode(jsonencode([{
      conditionType = "Boolean"
      conditionProperties = {
        operator = "Or"
        innerConditions = [
          { conditionType = "PropertyChanged", conditionProperties = { propertyName = "IncidentStatus", changeType = "ChangedTo", operator = "Equals", propertyValues = ["New", "Active", "Closed"] } },
          { conditionType = "PropertyChanged", conditionProperties = { propertyName = "IncidentSeverity", changeType = "ChangedTo", operator = "Equals", propertyValues = ["High", "Medium", "Low", "Informational"] } },
          { conditionType = "PropertyChanged", conditionProperties = { propertyName = "IncidentOwner" } },
          { conditionType = "PropertyArrayChanged", conditionProperties = { arrayType = "Alerts", changeType = "Added" } },
        ]
      }
    }]))
    error_message = "The second rule should run when the status, the severity or the owner changes, or an alert is added: one condition, any of the four."
  }

  assert {
    condition = (
      module.automation_rules.automation_rules["logic-ldo-uks-default-incident-updated"].order == 101
      && module.automation_rules.automation_rules["logic-ldo-uks-default-incident-updated"].triggers_on == "Incidents"
      && module.automation_rules.automation_rules["logic-ldo-uks-default-incident-updated"].triggers_when == "Updated"
    )
    error_message = "The second rule runs on an incident updated, one after the order given."
  }

  # Which playbook each runs is the dispatcher's id, which is not known until it is created.
  assert {
    condition     = alltrue([for rule in module.automation_rules.automation_rules : length(rule.action_playbook) == 1])
    error_message = "Each rule should run one playbook and nothing else."
  }
}

run "the_two_rules_need_room_below_the_last_order" {
  command = plan

  variables {
    automation_rule_order = 1000
  }

  expect_failures = [var.automation_rule_order]
}

run "the_two_rules_fit_at_the_last_order_but_one" {
  command = plan

  variables {
    automation_rule_order = 999
  }

  assert {
    condition     = module.automation_rules.automation_rules["logic-ldo-uks-default-incident-updated"].order == 1000
    error_message = "The second rule takes the order after the one given, which may be the last an automation rule can have."
  }
}

run "jira_alone" {
  command = plan

  variables {
    servicenow = null
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-001"
      project         = "SOC"
    }
  }

  assert {
    condition = toset(keys(module.definitions.workflows)) == toset([
      "logic-ldo-uks-default-responder-cloud",
      "logic-ldo-uks-default-responder-default",
      "logic-ldo-uks-default-responder-email",
      "logic-ldo-uks-default-responder-endpoint",
      "logic-ldo-uks-default-responder-identity",
      "logic-ldo-uks-default-responder-purview",
      "logic-ldo-uks-default-responder-xdr",
      "logic-ldo-uks-default-dispatcher",
      "logic-ldo-uks-default-intake",
      "logic-ldo-uks-default-skipped",
      "logic-ldo-uks-default-sweep",
      "logic-ldo-uks-default-sync",
      "logic-ldo-uks-default-ticket-jira",
      "logic-ldo-uks-default-watch",
    ])
    error_message = "With Jira alone, the one ticket Logic App is Jira's."
  }

  assert {
    condition     = output.ticket_system == "jira"
    error_message = "With Jira alone and no ticket system named, new tickets go to Jira."
  }

  assert {
    condition     = local.ticket_identity_names == { jira = "id-ldo-uks-default-001" }
    error_message = "With Jira alone, the one ticket identity is Jira's."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].identity.identity_ids == ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-001"]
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
    error_message = "With Jira too, a responder asks its ticket Logic App once: Jira's search trails a new issue, and a second try could make a second."
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-default"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.host.workflow.id, "/logic-ldo-uks-default-ticket-jira")
    error_message = "With Jira alone, the responders raise tickets through the Jira ticket Logic App."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].definition).actions["Scope_-_Ticket"].actions["Condition_-_May_create_an_issue"].actions["HTTP_-_Ask_once"].inputs.retryPolicy.type == "none"
    error_message = "Whatever may create an issue (an open, a reopen, a note that carries a closed issue on) is never sent to the Jira app twice in a row."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].definition).actions["Scope_-_Ticket"].actions["Condition_-_May_create_an_issue"].else.actions["HTTP_-_Tell_ticket"].inputs.retryPolicy == { type = "fixed", count = 2, interval = "PT10S" }
    error_message = "A note or a close cannot create an issue, so the Jira app may be asked three times."
  }

  assert {
    condition     = strcontains(module.definitions.workflows["logic-ldo-uks-default-intake"].definition, "/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-ticket-jira\"") && !strcontains(module.definitions.workflows["logic-ldo-uks-default-intake"].definition, "-ticket-servicenow")
    error_message = "With Jira alone, intake raises tickets through the Jira ticket Logic App and no other."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-intake"].definition).actions["Scope_-_Intake"].actions["Condition_-_Request_accepted"].actions["Switch_-_Kind"].cases.Alert.actions["Switch_-_Ticket_system_for_alert"].cases.Alert_in_jira.actions["Workflow_-_Open_alert_ticket_jira"].inputs.retryPolicy == { type = "fixed", count = 2, interval = "PT10M" }
    error_message = "With Jira too, intake asks again for an alert's ticket only after ten minutes: Jira's search trails a new issue by a moment, so a second try straight away could make a second, and by ten minutes it has caught up."
  }
}

run "both_ticket_systems" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
    }
    ticket_system = "jira"
  }

  assert {
    condition     = length(keys(module.definitions.workflows)) == 15 && alltrue([for system in ["servicenow", "jira"] : contains(keys(module.definitions.workflows), "logic-ldo-uks-default-ticket-${system}")])
    error_message = "With both given settings, each ticket system has its ticket Logic App."
  }

  assert {
    condition     = local.ticket_identity_names == { servicenow = "id-ldo-uks-default-001", jira = "id-ldo-uks-default-002" }
    error_message = "Each ticket system has an identity of its own."
  }

  assert {
    condition     = alltrue([for identity in values(local.ticket_identities) : identity.isolation_scope == "Regional" && identity.assignment_restrictions.providers == tolist(["Microsoft.Logic/workflows"])])
    error_message = "Every ticket identity is fenced in the same way."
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

# Intake takes Azure Monitor alerts and ticket requests from outside the SOAR. It has no identity, so
# it holds no role, reads no ledger and writes no row.
run "intake_is_a_door_to_the_ticket_logic_apps_and_nothing_else" {
  command = plan

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-intake"].identity.type == "None"
    error_message = "Intake has no identity: it calls nothing but the ticket Logic Apps, which needs none."
  }

  assert {
    condition     = !contains(local.ledger_workflows, "logic-ldo-uks-default-intake") && !contains(local.row_writers, "logic-ldo-uks-default-intake") && !contains(keys(local.principal_ids), "logic-ldo-uks-default-intake")
    error_message = "Intake reads no ledger and writes no row, so it is given no role and is no Logic App the ledger's firewall must let in."
  }

  assert {
    condition     = strcontains(module.definitions.workflows["logic-ldo-uks-default-intake"].definition, "/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-ticket-servicenow\"") && !strcontains(module.definitions.workflows["logic-ldo-uks-default-intake"].definition, "-ticket-jira")
    error_message = "With ServiceNow alone, intake raises tickets through the ServiceNow ticket Logic App and no other."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-intake"].deploy_tier == 1
    error_message = "Intake calls the ticket Logic Apps, which Azure checks exist when intake is deployed, so it deploys after them."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-intake"].access_control == null
    error_message = "Intake's trigger is open unless caller addresses are given: an empty list would shut out every action group."
  }

  assert {
    condition = { for name, parameter in module.definitions.workflows["logic-ldo-uks-default-intake"].parameters : name => parameter.value } == {
      destinations  = jsonencode({})
      severity_map  = jsonencode({ Sev0 = "High", Sev1 = "High", Sev2 = "Medium", Sev3 = "Low", Sev4 = "Informational" })
      ticket_system = "servicenow"
    }
    error_message = "With no destinations, intake raises every ticket where new tickets go, with each alert severity mapped to a ticket's."
  }

  assert {
    condition = alltrue([
      for shape in jsondecode(module.definitions.workflows["logic-ldo-uks-default-intake"].definition).triggers.When_called.inputs.schema.anyOf :
      shape.properties.correlationId.maxLength == 100 if can(shape.properties.correlationId)
    ])
    error_message = "A ticket request's correlation id is refused at the trigger when it is longer than ServiceNow's correlation id field."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-intake"].definition).triggers.When_called.inputs.schema.anyOf[2].properties.data.properties.essentials.properties.monitorCondition.enum == ["Fired", "Resolved"]
    error_message = "Intake takes an alert only when it fires or resolves."
  }

  assert {
    condition     = output.intake.name == "logic-ldo-uks-default-intake" && output.intake.trigger_name == "When_called" && contains(keys(jsondecode(module.definitions.workflows["logic-ldo-uks-default-intake"].definition).triggers), output.intake.trigger_name)
    error_message = "The intake output names intake and the trigger its signed URL is read from."
  }
}

run "intake_callers_can_be_limited_to_given_addresses" {
  command = plan

  variables {
    intake_allowed_caller_ips = ["203.0.113.0/24"]
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-intake"].access_control.trigger.allowed_ips == tolist(["203.0.113.0/24"])
    error_message = "Given caller addresses, intake's trigger takes calls from those and no others."
  }
}

run "a_destination_reaches_the_ticket_logic_app_of_its_system" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
    }
    ticket_system = "servicenow"
    ticket_destinations = {
      platform-outages = { system = "servicenow", table = "incident", close_fields = { state = "6" } }
      service-desk     = { system = "jira", project = "OPS" }
    }
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-intake"].parameters.destinations.value) == { platform-outages = "servicenow", service-desk = "jira" }
    error_message = "Intake knows each destination by name and the system it is in, and nothing more."
  }

  assert {
    condition     = alltrue([for system in ["servicenow", "jira"] : strcontains(module.definitions.workflows["logic-ldo-uks-default-intake"].definition, "/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-ticket-${system}\"")])
    error_message = "With both ticket systems, intake can raise a ticket through either."
  }

  assert {
    condition = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-servicenow"].parameters.destinations.value) == {
      platform-outages = {
        table          = "incident"
        field_defaults = {}
        severity_field = "severity"
        severity_map   = { High = "1", Medium = "2", Low = "3", Informational = "3" }
        close_fields   = { state = "6" }
        reopen_fields  = { state = "16" }
      }
    }
    error_message = "A ServiceNow destination takes its own table and close fields, and ServiceNow's settings for everything it leaves unset."
  }

  assert {
    condition = jsondecode(module.definitions.workflows["logic-ldo-uks-default-ticket-jira"].parameters.destinations.value) == {
      service-desk = {
        project         = "OPS"
        issueType       = "Task"
        priorityMap     = { High = "High", Medium = "Medium", Low = "Low", Informational = "Lowest" }
        labels          = ["sentinel-incident"]
        closeStatus     = ""
        reopenStatus    = ""
        closeResolution = ""
      }
    }
    error_message = "A Jira destination takes its own project, and Jira's settings for everything it leaves unset, under the names the app reads them by."
  }
}

run "a_destination_name_is_lower_case_words_joined_by_hyphens" {
  command = plan

  variables {
    ticket_destinations = {
      Platform_Outages = { system = "servicenow", table = "incident", close_fields = { state = "6" } }
    }
  }

  expect_failures = [var.ticket_destinations]
}

run "a_destination_must_be_in_a_ticket_system_that_has_settings" {
  command = plan

  variables {
    ticket_destinations = {
      service-desk = { system = "jira", project = "OPS" }
    }
  }

  expect_failures = [var.ticket_destinations]
}

run "a_servicenow_destination_names_its_table" {
  command = plan

  variables {
    ticket_destinations = {
      platform-outages = { system = "servicenow" }
    }
  }

  expect_failures = [var.ticket_destinations]
}

run "a_jira_destination_names_its_project_by_key" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
    }
    ticket_system = "servicenow"
    ticket_destinations = {
      service-desk = { system = "jira", project = "ops" }
    }
  }

  expect_failures = [var.ticket_destinations]
}

run "a_destination_gives_only_its_own_systems_settings" {
  command = plan

  variables {
    ticket_destinations = {
      platform-outages = { system = "servicenow", table = "incident", close_fields = { state = "6" }, project = "OPS" }
    }
  }

  expect_failures = [var.ticket_destinations]
}

# Tried against a developer instance: in the incident table state 3 is On Hold, so a ticket closed
# there with the default of Security Incident Response would be put on hold and recorded as closed.
run "a_destination_in_the_incident_table_cannot_close_with_the_default_state" {
  command = plan

  variables {
    ticket_destinations = {
      platform-outages = { system = "servicenow", table = "incident" }
    }
  }

  expect_failures = [var.ticket_destinations]
}

run "servicenow_in_the_incident_table_cannot_close_with_the_default_state" {
  command = plan

  variables {
    servicenow = {
      instance_url  = "https://example.service-now.com"
      audience      = "api://44444444-4444-4444-4444-444444444444"
      identity_name = "id-ldo-uks-default-001"
      table         = "incident"
    }
  }

  expect_failures = [var.servicenow]
}

run "an_identity_with_no_restriction" {
  command = plan

  variables {
    ticket_identity_assignment_restrictions = []
    ticket_identity_isolation_scope         = "None"
  }

  assert {
    condition     = local.ticket_identities["id-ldo-uks-default-001"].isolation_scope == "None"
    error_message = "Regional isolation can be lifted."
  }

  assert {
    condition     = local.ticket_identities["id-ldo-uks-default-001"].assignment_restrictions != null && length(local.ticket_identities["id-ldo-uks-default-001"].assignment_restrictions.providers) == 0
    error_message = "An empty list is sent as an empty list, which is how Azure is told to take a restriction off an identity."
  }
}

run "an_api_version_before_restrictions_sends_none" {
  command = plan

  variables {
    ticket_identity_api_version             = "2024-11-30"
    ticket_identity_assignment_restrictions = []
  }

  assert {
    condition     = local.ticket_identities["id-ldo-uks-default-001"].assignment_restrictions == null
    error_message = "An API version with no assignment restriction is never sent one."
  }

  assert {
    condition     = local.ticket_identities["id-ldo-uks-default-001"].isolation_scope == "Regional"
    error_message = "Regional isolation does not need the preview API version, so it stays on."
  }
}

run "a_restriction_needs_an_api_version_that_has_it" {
  command = plan

  variables {
    ticket_identity_api_version = "2024-11-30"
  }

  expect_failures = [var.ticket_identity_assignment_restrictions]
}

run "the_isolation_scope_must_be_one_azure_has" {
  command = plan

  variables {
    ticket_identity_isolation_scope = "Zonal"
  }

  expect_failures = [var.ticket_identity_isolation_scope]
}

run "with_both_given_settings_one_must_be_named" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
    }
  }

  expect_failures = [var.ticket_system]
}

run "a_ticket_system_is_needed" {
  command = plan

  variables {
    servicenow = null
  }

  expect_failures = [var.servicenow]
}

run "the_ticket_system_named_must_have_settings" {
  command = plan

  variables {
    ticket_system = "jira"
  }

  expect_failures = [var.ticket_system]
}

run "the_ticket_system_named_must_be_one_there_is" {
  command = plan

  variables {
    ticket_system = "remedy"
  }

  expect_failures = [var.ticket_system]
}

run "jira_needs_its_audience_and_its_project" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = ""
      identity_name   = "id-ldo-uks-default-002"
      project         = ""
    }
    ticket_system = "servicenow"
  }

  expect_failures = [var.jira]
}

run "the_jira_address_must_be_https" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "http://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
    }
    ticket_system = "servicenow"
  }

  expect_failures = [var.jira]
}

run "a_jira_label_holds_no_space" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
      labels          = ["sentinel incident"]
    }
    ticket_system = "servicenow"
  }

  expect_failures = [var.jira]
}

run "the_audience_must_not_be_empty" {
  command = plan

  variables {
    servicenow = {
      instance_url  = "https://example.service-now.com"
      audience      = ""
      identity_name = "id-ldo-uks-default-001"
    }
  }

  expect_failures = [var.servicenow]
}

run "the_instance_address_must_be_https_with_no_path" {
  command = plan

  variables {
    servicenow = {
      instance_url  = "https://example.service-now.com/"
      audience      = "api://44444444-4444-4444-4444-444444444444"
      identity_name = "id-ldo-uks-default-001"
    }
  }

  expect_failures = [var.servicenow]
}

run "the_default_responder_must_exist" {
  command = plan

  variables {
    default_responder = "nosuch"
  }

  expect_failures = [var.default_responder]
}

# Skipped is the responder that raises no ticket. It is always there, and does nothing until a
# product is named for it or an incident is labelled route:skipped.
run "skipped_is_always_there_and_takes_nothing_until_a_product_is_named" {
  command = plan

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.skipped_products.value) == []
    error_message = "With no product named, the dispatcher is told of none to leave without a ticket."
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].definition).actions["Scope_-_Dispatcher"].actions["Condition_-_Needs_a_ticket"].actions["Switch_-_Claim_state"].cases.Ours.actions["Switch_-_Responder"].cases.Skipped.actions["Workflow_-_Skipped"].inputs.host.workflow.id, "/logic-ldo-uks-default-skipped")
    error_message = "The dispatcher hands an incident no ticket is raised for to skipped, as it hands any other to its responder."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-skipped"].access_control.trigger.allowed_ips == []
    error_message = "Only another Logic App may call skipped, as with a responder."
  }

  assert {
    condition     = tolist(jsondecode(module.definitions.workflows["logic-ldo-uks-default-skipped"].parameters.confidential_products.value)) == tolist(jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_products.value))
    error_message = "Skipped is told which products are confidential, so its rows say so for an incident that holds one."
  }
}

run "the_products_no_ticket_is_raised_for_reach_the_dispatcher_in_small_letters" {
  command = plan

  variables {
    skipped = {
      products = ["Microsoft Cloud App Security", " Microsoft Defender for Cloud Apps ", "microsoft cloud app security"]
    }
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.skipped_products.value) == ["microsoft cloud app security", "microsoft defender for cloud apps"]
    error_message = "A product's name is compared whatever capitals it arrives in, so the dispatcher is given each once, trimmed and in small letters."
  }

  assert {
    condition     = contains(jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value)[4].products, "microsoft cloud app security")
    error_message = "A product can be on a route and be skipped at once: its route still decides for an incident that also holds a product a ticket is raised for."
  }
}

run "a_product_no_ticket_is_raised_for_has_a_name" {
  command = plan

  variables {
    skipped = {
      products = ["Microsoft Cloud App Security", " "]
    }
  }

  expect_failures = [var.skipped]
}

run "skipped_is_no_name_for_a_responder" {
  command = plan

  variables {
    responders = {
      default = {}
      skipped = { products = ["Microsoft Cloud App Security"] }
    }
  }

  expect_failures = [var.responders]
}

# Every component of Microsoft Defender XDR that raises alerts has a route, under each name its
# alerts are known to carry in an incident, so each can be ticketed by a responder of its own kind or
# left without a ticket by naming it in skipped. The names are the ones modules/soar/README.md lists.
run "every_defender_xdr_component_has_a_route" {
  command = plan

  assert {
    condition = alltrue([
      for component, expected in {
        "Defender for Endpoint"   = { responder = "endpoint", products = ["Microsoft Defender Advanced Threat Protection", "Microsoft Defender for Endpoint"] }
        "Defender for IoT"        = { responder = "endpoint", products = ["Azure Security Center for IoT", "Microsoft Defender for IoT"] }
        "Defender for Office 365" = { responder = "email", products = ["Office 365 Advanced Threat Protection", "Microsoft Defender for Office 365"] }
        "Defender for Identity"   = { responder = "identity", products = ["Azure Advanced Threat Protection", "Microsoft Defender for Identity"] }
        "Entra ID Protection"     = { responder = "identity", products = ["Azure Active Directory Identity Protection", "Microsoft Entra ID Protection"] }
        "Defender for Cloud Apps" = { responder = "cloud", products = ["Microsoft Cloud App Security", "Microsoft Defender for Cloud Apps"] }
        "App governance"          = { responder = "cloud", products = ["Microsoft Application Protection"] }
        "Defender for Cloud"      = { responder = "cloud", products = ["Azure Security Center", "Microsoft Defender for Cloud"] }
        "Purview DLP"             = { responder = "purview", products = ["Microsoft Data Loss Prevention", "Microsoft Purview Data Loss Prevention"] }
        "Purview insider risk"    = { responder = "purview", products = ["Microsoft 365 Insider Risk Management", "Microsoft Purview Insider Risk Management", "Microsoft Insider Risk Management", "Insider Risk Management"] }
        "Defender XDR"            = { responder = "xdr", products = ["Microsoft 365 Defender", "Microsoft Defender XDR"] }
        } : alltrue([
          for product in expected.products : contains(
            one([for route in jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value) : route.products if route.responder == expected.responder]),
            lower(product),
          )
      ])
    ])
    error_message = "Each Defender XDR component's product names are on the route of the responder that takes it. A name taken off a route sends that component's incidents to the default responder."
  }

  assert {
    condition = length(flatten([
      for route in jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value) : route.products
      ])) == length(distinct(flatten([
        for route in jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value) : route.products
    ])))
    error_message = "No product name is on two routes: the first would always win, and the second would never be told."
  }

  assert {
    condition = !contains(flatten([
      for route in jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value) : route.products
    ]), "azure sentinel")
    error_message = "Microsoft Sentinel's own analytics rules are on no route: their incidents go to the default responder, which is what it is for."
  }
}

# First match wins: purview is tried before every other route and xdr after them all, so an incident
# that spans products goes to the first route one of them matches and never to xdr for spanning them.
run "the_routes_are_tried_purview_first_and_xdr_last" {
  command = plan

  assert {
    condition     = [for route in jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value) : route.responder] == ["purview", "identity", "endpoint", "email", "cloud", "xdr"]
    error_message = "The dispatcher tries purview first and xdr last, the others in between by priority; the default responder has no route of its own."
  }

  assert {
    condition = jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.routes.value)[0].products == [
      "microsoft data loss prevention",
      "microsoft purview data loss prevention",
      "microsoft insider risk management",
      "microsoft 365 insider risk management",
      "microsoft purview insider risk management",
      "insider risk management",
    ]
    error_message = "Purview takes both data loss prevention and insider risk alerts, under every name they are known by."
  }
}

# Sync keeps the detail of an alert from a confidential product off a ticket no confidential
# responder raised. It is told which responders are confidential and which products they take, in
# small letters, since a product's name is compared whatever capitals it arrives in.
run "sync_is_told_which_responders_and_products_are_confidential" {
  command = plan

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_responders.value) == ["purview"]
    error_message = "Of the responders the module comes with, purview alone is confidential."
  }

  assert {
    condition = tolist(jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_products.value)) == sort([
      for product in var.responders.purview.products : lower(product)
    ])
    error_message = "The confidential products are the ones the purview responder takes, in small letters."
  }

  assert {
    condition = alltrue([
      for product in jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_products.value) : product == lower(product)
    ]) && length(jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_products.value)) > 0
    error_message = "The module's purview responder should take at least one product, each given to sync in small letters."
  }
}

# A row says in its Confidential column when the incident is one for cleared readers only, so
# whoever reads the incident table need not know which responders are confidential. The dispatcher
# is told which they are, for its dispatched row, and each responder is told of itself.
run "the_dispatcher_and_each_responder_are_told_what_is_confidential" {
  command = plan

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.confidential_responders.value) == ["purview"]
    error_message = "The dispatcher is given the same list of confidential responders sync is."
  }

  assert {
    condition = {
      for key in keys(var.responders) : key => module.definitions.workflows["logic-ldo-uks-default-responder-${key}"].parameters.confidential
      } == {
      for key, responder in var.responders : key => { type = "Bool", value = responder.confidential ? "true" : "false" }
    }
    error_message = "Each responder is told whether it is confidential, as a Bool."
  }

  assert {
    condition = [
      for key in keys(var.responders) : key if module.definitions.workflows["logic-ldo-uks-default-responder-${key}"].parameters.confidential.value == "true"
    ] == ["purview"]
    error_message = "Of the responders the module comes with, purview alone writes rows that say an incident is confidential."
  }
}

run "any_responder_can_be_marked_confidential" {
  command = plan

  variables {
    responders = {
      default = {}
      legal = {
        enrich       = "default"
        priority     = 5
        products     = ["Contoso Legal Hold", "Microsoft Data Loss Prevention"]
        title_prefix = "Privileged: "
        confidential = true
      }
      hr = {
        enrich       = "default"
        priority     = 6
        products     = ["Contoso HR Monitor", "Microsoft Data Loss Prevention"]
        confidential = true
      }
      xdr = { priority = 90, products = ["Microsoft Defender XDR", "Microsoft 365 Defender"] }
    }
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_responders.value) == ["hr", "legal"]
    error_message = "Every responder marked confidential is one whose tickets may be told everything."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_products.value) == ["contoso hr monitor", "contoso legal hold", "microsoft data loss prevention"]
    error_message = "The confidential products are those of every confidential responder, each once, in small letters."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.confidential_responders.value) == ["hr", "legal"]
    error_message = "The dispatcher's dispatched row says an incident is confidential for every responder marked so."
  }

  assert {
    condition = {
      for key in ["default", "hr", "legal", "xdr"] : key => module.definitions.workflows["logic-ldo-uks-default-responder-${key}"].parameters.confidential.value
    } == { default = "false", hr = "true", legal = "true", xdr = "false" }
    error_message = "A responder marked confidential is told so, and no other is."
  }
}

run "with_no_confidential_responder_nothing_is_kept_off_a_ticket" {
  command = plan

  variables {
    responders = {
      default = {}
      xdr     = { priority = 90, products = ["Microsoft Defender XDR", "Microsoft 365 Defender"] }
    }
  }

  assert {
    condition = (
      jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_responders.value) == []
      && jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].parameters.confidential_products.value) == []
    )
    error_message = "With no responder marked confidential, sync is given two empty lists, and names every alert."
  }

  assert {
    condition = (
      jsondecode(module.definitions.workflows["logic-ldo-uks-default-dispatcher"].parameters.confidential_responders.value) == []
      && module.definitions.workflows["logic-ldo-uks-default-responder-xdr"].parameters.confidential.value == "false"
    )
    error_message = "With no responder marked confidential, no row the dispatcher or a responder writes says an incident is."
  }
}

# Sync takes an incident's ledger row for itself before it tells a ticket anything. A run that finds
# the row held looks again until the lease has run out, and a little longer.
run "a_waiting_sync_outlasts_the_lease_it_waits_for" {
  command = plan

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].definition).actions["Scope_-_Sync"].actions["Until_-_Lease_settled"].limit == { count = 105, timeout = "PT25M" }
    error_message = "The loop that takes the lease should look 105 times at most, and for 25 minutes at most."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].definition).actions["Scope_-_Sync"].actions["Until_-_Lease_settled"].actions["Switch_-_Lease_before"].cases.Held_by_another_run.actions["Wait_-_For_the_run_that_holds_the_incident"].inputs.interval == { count = 10, unit = "Second" }
    error_message = "A run that finds the row held should wait ten seconds before it looks again: 105 looks then take longer than the fifteen minutes a lease lasts."
  }

  assert {
    condition     = strcontains(jsondecode(module.definitions.workflows["logic-ldo-uks-default-sync"].definition).actions["Scope_-_Sync"].actions["Until_-_Lease_settled"].actions["Switch_-_Lease_before"].default.actions["HTTP_-_Take_sync_lease"].inputs.body.SyncLeaseUntil, "addMinutes(utcNow(), 15)")
    error_message = "A lease should last fifteen minutes: longer than the 12 minutes 40 seconds a ticket Logic App can take over a read and a note."
  }
}

# The sweep hands an incident someone deleted straight to sync, so Azure checks sync exists when the
# sweep is deployed, and the sweep needs the workspace's id, which is the ledger's partition.
run "the_sweep_deploys_after_sync_and_knows_its_workspace" {
  command = plan

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-sweep"].deploy_tier == 2 && module.definitions.workflows["logic-ldo-uks-default-sync"].deploy_tier == 1
    error_message = "The sweep calls sync, so it deploys after it."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-sweep"].parameters.workspace_id.value == var.platform.workspace_guid
    error_message = "The sweep should be given the workspace's id: the one Sentinel sends with an incident, and so the ledger's partition for it."
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-sweep"].definition).actions["Scope_-_Sweep"].actions["For_each_-_Incident"].actions["Condition_-_Incident_deleted"].actions["Workflow_-_Tell_sync_incident_deleted"].inputs.host.workflow.id, "/logic-ldo-uks-default-sync")
    error_message = "A deleted incident should be handed to sync."
  }
}

run "purview_tickets_are_confidential_and_the_others_are_not" {
  command = plan

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-responder-purview"].parameters.title_prefix.value == "Confidential: "
    error_message = "Every ticket the purview responder raises has a title that starts Confidential."
  }

  assert {
    condition = alltrue([
      for k in ["default", "identity", "endpoint", "email", "cloud", "xdr"] :
      module.definitions.workflows["logic-ldo-uks-default-responder-${k}"].parameters.title_prefix.value == "" && module.definitions.workflows["logic-ldo-uks-default-responder-${k}"].parameters.destination.value == ""
    ])
    error_message = "A responder with no title_prefix and no destination is given both empty: no prefix, and where new tickets go."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-responder-purview"].parameters.destination.value == ""
    error_message = "With no destination given, the purview responder raises its tickets where new tickets go."
  }
}

# A destination is a place in one ticket system, so a responder that names one raises its tickets
# through that system's ticket Logic App, whichever system new tickets go to.
run "a_responder_raises_its_tickets_through_its_destinations_system" {
  command = plan

  variables {
    jira = {
      web_trigger_url = "https://example.invalid/x1/made-up"
      audience        = "api://55555555-5555-5555-5555-555555555555"
      identity_name   = "id-ldo-uks-default-002"
      project         = "SOC"
    }
    ticket_system = "servicenow"
    ticket_destinations = {
      confidential = { system = "jira", project = "SEC" }
    }
    responders = {
      default = {}
      purview = { priority = 5, title_prefix = "Confidential: ", destination = "confidential", products = ["Microsoft Data Loss Prevention"] }
    }
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-purview"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.host.workflow.id, "/logic-ldo-uks-default-ticket-jira")
    error_message = "A responder whose destination is in Jira raises its tickets through the Jira ticket Logic App."
  }

  assert {
    condition     = jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-purview"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.retryPolicy.type == "none"
    error_message = "A responder raising its tickets in Jira asks once, as every responder does."
  }

  assert {
    condition     = module.definitions.workflows["logic-ldo-uks-default-responder-purview"].parameters.destination.value == "confidential"
    error_message = "The responder is given its destination's name, which it sends with the open and records on the ledger."
  }

  assert {
    condition     = endswith(jsondecode(module.definitions.workflows["logic-ldo-uks-default-responder-default"].definition).actions["Scope_-_Responder"].actions["Switch_-_Take_state"].cases.Ours.actions["Workflow_-_Open_ticket"].inputs.host.workflow.id, "/logic-ldo-uks-default-ticket-servicenow")
    error_message = "A responder with no destination raises its tickets where new tickets go."
  }
}

run "a_responder_destination_must_be_one_of_ticket_destinations" {
  command = plan

  variables {
    responders = {
      default = {}
      purview = { destination = "nowhere", products = ["Microsoft Data Loss Prevention"] }
    }
  }

  expect_failures = [var.responders]
}

run "a_title_prefix_is_short" {
  command = plan

  variables {
    responders = {
      default = {}
      purview = { title_prefix = "Confidential, insider risk and data loss prevention: ", products = ["Microsoft Data Loss Prevention"] }
    }
  }

  expect_failures = [var.responders]
}

run "the_ledger_firewall_is_not_checked_unless_its_rules_are_given" {
  command = plan

  assert {
    condition     = length(terraform_data.ledger_firewall) == 0
    error_message = "A caller that does not pass the ledger firewall's rules is not checked against them."
  }
}

run "the_ledger_firewall_lets_in_every_ledger_logic_app" {
  command = plan

  variables {
    platform = {
      workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      workspace_guid     = "22222222-2222-2222-2222-222222222222"
      dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
      ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
      ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
      logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"

      ledger_firewall_resource_ids = [
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-skipped",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sync",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-cloud",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-default",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-email",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-endpoint",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-identity",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-purview",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/RG-LDO-UKS-DEFAULT-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-xdr",
      ]
    }
  }

  assert {
    condition     = length(terraform_data.ledger_firewall) == 1 && length(local.ledger_workflows_refused) == 0
    error_message = "Every Logic App that reads or writes the ledger is let in, and resource ids are compared without regard to case, as Azure compares them."
  }

  assert {
    condition     = toset(keys(local.ledger_workflow_ids)) == toset([for n in ["dispatcher", "skipped", "sync", "responder-cloud", "responder-default", "responder-email", "responder-endpoint", "responder-identity", "responder-purview", "responder-xdr"] : "logic-ldo-uks-default-${n}"])
    error_message = "The dispatcher, skipped, sync and every responder use the ledger; the sweep and the ticket Logic Apps do not, so the firewall need not let them in."
  }
}

run "a_ledger_logic_app_the_firewall_would_refuse_stops_the_plan" {
  command = plan

  variables {
    platform = {
      workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      workspace_guid     = "22222222-2222-2222-2222-222222222222"
      dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
      ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
      ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
      logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"

      ledger_firewall_resource_ids = [
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-skipped",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sync",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-default",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-email",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-endpoint",
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-identity",
      ]
    }
  }

  expect_failures = [terraform_data.ledger_firewall]
}

# The firewall's rules are rules on the ledger account's public endpoint, which is the only way in
# for a Consumption Logic App. With that endpoint off the ledger turns every one of them away, so the
# plan stops, whatever the rules say.
run "a_ledger_with_no_public_endpoint_stops_the_plan_though_its_firewall_names_every_logic_app" {
  command = plan

  variables {
    platform = {
      workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      workspace_guid     = "22222222-2222-2222-2222-222222222222"
      dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
      ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
      ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
      logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"

      ledger_firewall_resource_ids = [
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
      ledger_public_network_access = "Disabled"
    }
  }

  expect_failures = [terraform_data.ledger_firewall]
}

run "a_ledger_with_no_public_endpoint_stops_the_plan_when_no_rules_are_given" {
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

  expect_failures = [terraform_data.ledger_firewall]
}

run "a_ledger_that_has_its_public_endpoint_is_held_to_its_rules_alone" {
  command = plan

  variables {
    platform = {
      workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      workspace_guid     = "22222222-2222-2222-2222-222222222222"
      dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
      ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
      ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
      logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"

      ledger_firewall_resource_ids = [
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
      ledger_public_network_access = "Enabled"
    }
  }

  assert {
    condition     = length(terraform_data.ledger_firewall) == 1 && !local.ledger_public_endpoint_off && length(local.ledger_workflows_refused) == 0
    error_message = "A ledger with its public endpoint on, whose firewall names every ledger Logic App, plans."
  }
}

run "a_ledger_that_has_its_public_endpoint_and_gives_no_rules_is_not_checked" {
  command = plan

  variables {
    platform = {
      workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
      workspace_guid     = "22222222-2222-2222-2222-222222222222"
      dcr_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001"
      ledger_table_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001/tableServices/default/tables/ledger"
      ledger_table_url   = "https://saldouksdefault001.table.core.windows.net/ledger"
      logs_ingestion_uri = "https://dce-ldo-uks-default-001-abcd.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-0123456789abcdef0123456789abcdef/streams/Custom-SocIncidents_CL?api-version=2023-01-01"

      ledger_public_network_access = "Enabled"
    }
  }

  assert {
    condition     = length(terraform_data.ledger_firewall) == 0
    error_message = "Saying the ledger has its public endpoint adds no check: with no rules given there is still nothing to hold the Logic Apps to."
  }
}

run "the_ticket_identity_is_titled_by_its_ticket_system" {
  command = plan

  assert {
    condition     = local.ticket_identities["id-ldo-uks-default-001"].tags["hidden-title"] == "ServiceNow ticket Logic App's sign-in identity"
    error_message = "The ticket identity's title says which ticket Logic App signs in with it, which its name does not."
  }
}
