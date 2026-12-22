# Plans the stack with every provider mocked: no Azure sign-in and nothing created. It proves the
# dashboard pins every resource in the estate once, in order, the SOAR's in a section of their own
# with a row for each role, leaves out what it should, lays its tiles out without overlap inside the
# 18 columns, and adds the Logic App metric charts only once a SOAR stack's Logic Apps exist. It
# proves the alerting too: the SOC health alerts email and post to the SOAR's intake Logic App once
# there is one, and what means tickets may not be raised only emails, so it cannot loop back through
# intake. The Resource Graph answer stands in for the estate.

mock_provider "azurerm" {}
mock_provider "azapi" {}

variables {
  # With no receiver, the action group module's check warns, which a test counts as a failure.
  alert_email_addresses = ["soc@example.com"]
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
  target = data.azurerm_location.this
  values = {
    display_name = "UK South"
  }
}

# intake's trigger URL, read once intake exists. A stand-in: the real one carries a signature.
override_data {
  target = data.azapi_resource_action.intake_callback
  values = {
    sensitive_output = {
      value = "https://example.logic.azure.com/workflows/intake/triggers/When_called/paths/invoke?sig=stand-in"
    }
  }
}

# The estate as Resource Graph gives it once every stack is applied: types in lower case, as it
# writes them, and two of this stack's own resources with their ids in a different case.
override_data {
  target = data.azapi_resource_action.estate
  values = {
    output = {
      totalRecords = 20
      data = [
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-intake", name = "logic-ldo-uks-default-intake", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sweep", name = "logic-ldo-uks-default-sweep", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-watch", name = "logic-ldo-uks-default-watch", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-ticket-servicenow", name = "logic-ldo-uks-default-ticket-servicenow", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher", name = "logic-ldo-uks-default-dispatcher", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sync", name = "logic-ldo-uks-default-sync", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-default", name = "logic-ldo-uks-default-responder-default", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-skipped", name = "logic-ldo-uks-default-skipped", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-001", name = "id-ldo-uks-default-001", type = "microsoft.managedidentity/userassignedidentities" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/connections/azuresentinel", name = "azuresentinel", type = "microsoft.web/connections" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001", name = "saldouksdefault001", type = "microsoft.storage/storageaccounts" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionRules/dcr-ldo-uks-default-001", name = "dcr-ldo-uks-default-001", type = "microsoft.insights/datacollectionrules" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/dataCollectionEndpoints/dce-ldo-uks-default-001", name = "dce-ldo-uks-default-001", type = "microsoft.insights/datacollectionendpoints" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationsManagement/solutions/SecurityInsights(log-ldo-uks-default-001)", name = "SecurityInsights(log-ldo-uks-default-001)", type = "microsoft.operationsmanagement/solutions" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001", name = "log-ldo-uks-default-001", type = "microsoft.operationalinsights/workspaces" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/microsoft.insights/actiongroups/ag-ldo-uks-default-001", name = "ag-ldo-uks-default-001", type = "microsoft.insights/actiongroups" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/microsoft.insights/scheduledqueryrules/sqr-ldo-uks-default-001", name = "sqr-ldo-uks-default-001", type = "microsoft.insights/scheduledqueryrules" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/workbooks/503b9494-0f81-5d7a-ad20-e91a735a9958", name = "503b9494-0f81-5d7a-ad20-e91a735a9958", type = "microsoft.insights/workbooks" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Portal/dashboards/dshbrd-ldo-uks-default-001", name = "dshbrd-ldo-uks-default-001", type = "microsoft.portal/dashboards" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Web/connections/servicenow", name = "servicenow", type = "microsoft.web/connections" },
      ]
    }
  }
}

run "the_whole_estate_is_pinned_once_in_order" {
  command = plan

  assert {
    condition     = length(local.pinned) == 25 && length(local.pinned_in_order) == 25
    error_message = "Twenty-five pins: the 20 resources Resource Graph found, less the dashboard and the workbook, less the action group and alert rule it found again, plus this stack's two action groups, five alert rules and two activity log alerts."
  }

  assert {
    condition = [for r in local.estate_pinned : r.name] == [
      "log-ldo-uks-default-001",
      "SecurityInsights(log-ldo-uks-default-001)",
      "dce-ldo-uks-default-001",
      "dcr-ldo-uks-default-001",
      "saldouksdefault001",
      "ag-ldo-uks-default-001",
      "ag-ldo-uks-default-002",
      "sqr-ldo-uks-default-001",
      "sqr-ldo-uks-default-002",
      "sqr-ldo-uks-default-003",
      "sqr-ldo-uks-default-004",
      "sqr-ldo-uks-default-005",
      "ala-ldo-uks-default-001",
      "ala-ldo-uks-default-002",
    ]
    error_message = "The estate section pins the platform resource group along the data path, then the alerting."
  }

  assert {
    condition = [for g in local.soar_groups : [for r in g.pins : r.name]] == [
      ["logic-ldo-uks-default-dispatcher"],
      ["logic-ldo-uks-default-responder-default"],
      ["logic-ldo-uks-default-skipped"],
      ["logic-ldo-uks-default-ticket-servicenow"],
      ["logic-ldo-uks-default-sync"],
      ["logic-ldo-uks-default-watch"],
      ["logic-ldo-uks-default-sweep"],
      ["logic-ldo-uks-default-intake"],
      [],
      ["id-ldo-uks-default-001", "azuresentinel", "servicenow"],
    ]
    error_message = "The Logic Apps section pins the SOAR resource group by role, in the order an incident meets them, then intake, then the identity and the connections."
  }

  assert {
    condition     = [for b in local.role_bands : b.parts[0].metadata.settings.content.title if b.parts[0].x == 0] == ["Dispatcher", "Responders", "Skipped", "Ticket systems", "Sync", "Watch", "Sweep", "Intake", "Connections and identities"]
    error_message = "Each role's row is led by its label, and a role with nothing in it has no row."
  }

  assert {
    condition     = length(local.intake_receivers) == 1 && local.intake_receivers[0].name == "soc-intake" && local.intake_receivers[0].resource_id == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-intake" && local.intake_receivers[0].use_common_alert_schema
    error_message = "Once intake exists, the first action group posts each alert to it, in the common alert schema."
  }

  assert {
    condition     = strcontains(nonsensitive(local.intake_receivers[0].callback_url), "/triggers/When_called/") && output.intake_logic_app_id == local.intake_receivers[0].resource_id
    error_message = "The receiver posts to the URL read from intake's When_called trigger."
  }

  assert {
    condition     = issensitive(local.intake_receivers[0].callback_url)
    error_message = "The trigger URL carries its signature, so it stays sensitive all the way into the action group, and this plan proves the module takes a sensitive receiver."
  }

  assert {
    condition     = { for name, rule in local.alert_rules : name => rule.action_group } == { "sqr-ldo-uks-default-001" = "health", "sqr-ldo-uks-default-002" = "health", "sqr-ldo-uks-default-003" = "health", "sqr-ldo-uks-default-004" = "health", "sqr-ldo-uks-default-005" = "outage" }
    error_message = "Every SOC health alert goes to the group that emails and raises a ticket; A ticket could not be raised goes to the email-only group."
  }

  assert {
    condition     = alltrue([for name, props in local.alert_custom_properties : props == null])
    error_message = "With no destination set, no alert asks for one, and intake raises the ticket where the SOAR raises its incidents'."
  }

  assert {
    condition     = endswith(local.alert_rules["sqr-ldo-uks-default-003"].query, "\n| where not(Workflow =~ 'logic-ldo-uks-default-intake' or CorrelationId startswith 'alert-')") && endswith(local.alert_rules["sqr-ldo-uks-default-005"].query, "\n| where Workflow =~ 'logic-ldo-uks-default-intake' or CorrelationId startswith 'alert-'")
    error_message = "The runs that raise tickets for alerts are kept out of A Logic App run failed, which would send their failure back to intake, and are what A ticket could not be raised reads."
  }

  assert {
    condition = local.alert_dimensions == {
      "sqr-ldo-uks-default-001" = []
      "sqr-ldo-uks-default-002" = []
      "sqr-ldo-uks-default-003" = [{ name = "Workflow", operator = "Include", values = ["*"] }]
      "sqr-ldo-uks-default-004" = []
      "sqr-ldo-uks-default-005" = [{ name = "Workflow", operator = "Include", values = ["*"] }]
    }
    error_message = "The two alerts about failed runs split by the Logic App's name, every value of it, so each Logic App has an alert, and a ticket, of its own. The three about the automation as a whole are not split, so an outage raises one ticket, not one per incident it held up."
  }

  assert {
    condition     = alltrue([for name in ["sqr-ldo-uks-default-003", "sqr-ldo-uks-default-005"] : strcontains(local.alert_rules[name].query, "Workflow = resource_workflowName_s")])
    error_message = "The column the failed run alerts split by is one their query gives: the Logic App's name, as Workflow."
  }

  assert {
    condition     = local.activity_log_alerts["ala-ldo-uks-default-001"].criteria.service_health.locations == ["UK South", "Global"] && contains(local.activity_log_alerts["ala-ldo-uks-default-001"].criteria.service_health.services, "Azure Sentinel") && local.activity_log_alerts["ala-ldo-uks-default-001"].criteria.service_health.events == ["Incident"]
    error_message = "The Service Health alert watches incidents in this region and global ones, on the services the SOC runs on, by Service Health's own names."
  }

  assert {
    condition     = local.activity_log_alerts["ala-ldo-uks-default-002"].criteria.resource_ids == ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001", "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Storage/storageAccounts/saldouksdefault001"]
    error_message = "The Resource Health alert watches the Sentinel workspace and the ledger's storage account."
  }

  assert {
    condition = alltrue([
      for p in [for q in local.dashboard_parts : q if q.metadata.type == "Extension/HubsExtension/PartType/ResourcePart"] :
      p.metadata.inputs[0].name == "id" && p.metadata.asset.idInputName == "id" && p.position.colSpan == 2 && p.position.rowSpan == 1
    ])
    error_message = "Every pin is a resource tile, two columns by one row, bound to its resource id."
  }

  assert {
    condition     = [for q in local.dashboard_parts : q.metadata.inputs[0].value if q.metadata.type == "Extension/HubsExtension/PartType/ResourcePart"] == output.pinned_resource_ids
    error_message = "The dashboard shows every pin once, in the order the stack reports them."
  }

  assert {
    condition     = contains([for r in local.pinned : r.id], "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.Insights/actionGroups/ag-ldo-uks-default-001")
    error_message = "This stack's own resources keep the ids it gives them, whatever case Resource Graph writes, so the dashboard does not change between the first apply and the next."
  }

  assert {
    condition     = length([for p in local.dashboard_parts : p if p.metadata.type == "Extension/HubsExtension/PartType/MonitorChartPart"]) == 6
    error_message = "Six metric charts once Logic Apps exist: rows and requests on the data collection rule, the ledger's requests, and runs started, runs failed and billable executions by Logic App."
  }

  assert {
    condition     = [for m in local.metric_metadata.logic_app_runs_failed.inputs[0].value.chart.metrics : m.metricVisualization.displayName] == ["dispatcher", "responder-default", "skipped", "ticket-servicenow", "sync", "watch", "sweep", "intake"]
    error_message = "Each Logic App chart has a series for every Logic App, named without the shared prefix."
  }

  assert {
    condition     = local.metric_metadata.dcr_requests.inputs[0].value.chart.grouping.dimension == "ResponseCode" && !can(local.metric_metadata.dcr_rows.inputs[0].value.chart.grouping)
    error_message = "Only a chart split by a dimension carries a grouping."
  }

  assert {
    condition     = strcontains(local.inventory_query, "resourceGroup in~ ('rg-ldo-uks-default-001', 'rg-ldo-uks-default-002')") && strcontains(local.inventory_query, "subscriptionId =~ '00000000-0000-0000-0000-000000000000'")
    error_message = "The live inventory reads the platform and SOAR resource groups of this subscription."
  }

  assert {
    condition     = alltrue([for p in local.dashboard_parts : p.position.x >= 0 && p.position.x + p.position.colSpan <= 18])
    error_message = "Every tile sits inside the 18 columns."
  }

  assert {
    condition = alltrue(flatten([
      for i, a in local.dashboard_parts : [
        for j, b in local.dashboard_parts :
        i == j || a.position.x + a.position.colSpan <= b.position.x || b.position.x + b.position.colSpan <= a.position.x || a.position.y + a.position.rowSpan <= b.position.y || b.position.y + b.position.rowSpan <= a.position.y
      ]
    ]))
    error_message = "No two tiles overlap."
  }

  assert {
    condition = slice(
      [for p in local.dashboard_parts : try(p.metadata.settings.content.PartTitle, p.metadata.settings.content.title, "")],
      index([for p in local.dashboard_parts : try(p.metadata.settings.content.PartTitle, p.metadata.settings.content.title, "")], "Minutes from incident to ticket, by responder"),
      index([for p in local.dashboard_parts : try(p.metadata.settings.content.PartTitle, p.metadata.settings.content.title, "")], "Minutes from incident to ticket, by responder") + 6
    ) == ["Minutes from incident to ticket, by responder", "Failures by Logic App", "Closes a ticket system is holding", "Incidents the default responder took, by product", "Incidents left without a ticket by design, by product", "Logic Apps"]
    error_message = "The held closes sit under the wait and the failures, and the two tiles of what the routes did with a product, took by default or left by design, close the Incidents section side by side."
  }

  assert {
    condition     = one([for p in local.dashboard_parts : p.position if try(p.metadata.settings.content.PartTitle, "") == "Closes a ticket system is holding"]) == { x = 0, y = one([for p in local.dashboard_parts : p.position.y + p.position.rowSpan if try(p.metadata.settings.content.PartTitle, "") == "Failures by Logic App"]), colSpan = 18, rowSpan = 4 }
    error_message = "The tile of held closes spans the 18 columns, four rows deep, straight under the failures."
  }

  # A held close fails no run and fires no alert, so the tile is the one place it shows.
  assert {
    condition = (
      local.grid_tiles.held_closes.time_range == "P30D"
      && strcontains(output.queries.held_closes, "| where Stage == \"held\"")
      && strcontains(output.queries.held_closes, "Stage in (\"opened\", \"noted\", \"closed\", \"held\", \"deleted\")")
    )
    error_message = "The tile of held closes reads 30 days, and lists an incident while the latest row about its ticket is held."
  }

  assert {
    condition     = one([for p in local.dashboard_parts : p.position if try(p.metadata.settings.content.PartTitle, "") == "Incidents the default responder took, by product"]) == { x = 0, y = one([for p in local.dashboard_parts : p.position.y + p.position.rowSpan if try(p.metadata.settings.content.PartTitle, "") == "Closes a ticket system is holding"]), colSpan = 9, rowSpan = 4 }
    error_message = "The tile of incidents the default responder took is the left half, four rows deep, straight under the held closes."
  }

  assert {
    condition     = one([for p in local.dashboard_parts : p.position if try(p.metadata.settings.content.PartTitle, "") == "Incidents left without a ticket by design, by product"]) == { x = 9, y = one([for p in local.dashboard_parts : p.position.y if try(p.metadata.settings.content.PartTitle, "") == "Incidents the default responder took, by product"]), colSpan = 9, rowSpan = 4 }
    error_message = "The tile of incidents left without a ticket by design is the right half, beside the tile of incidents the default responder took."
  }

  # No ticket by design is a choice someone made, and the tile is where it is counted.
  assert {
    condition = (
      local.grid_tiles.skipped_by_design.time_range == "P30D"
      && strcontains(output.queries.skipped_by_design, "Stage == \"skipped\" and Responder == \"skipped\"")
      && strcontains(output.queries.skipped_by_design, "join kind=leftanti Ticketed")
    )
    error_message = "The tile of incidents left without a ticket by design reads 30 days of the rows that name skipped as their responder, and leaves out an incident that has a ticket after all."
  }

  # An incident left by design is not one that is waiting for a ticket, while its row names every
  # product it has.
  assert {
    condition = (
      strcontains(output.queries.incidents_without_ticket, "Stage == \"skipped\" and Responder == \"skipped\"")
      && strcontains(output.queries.incidents_without_ticket, "| where isnull(Saw) or (array_length(Unseen) > 0 and TimeGenerated < ago(GracePeriod))")
    )
    error_message = "The alert for an incident with no ticket leaves out one left without a ticket by design, until it has held a product its row does not name for longer than the grace period."
  }

  assert {
    condition     = local.grid_tiles.default_responder_products.time_range == "P30D" && strcontains(output.queries.default_responder_products, "let DefaultResponder = \"default\";")
    error_message = "The tile of incidents the default responder took reads 30 days of tickets opened by the responder named default."
  }
}

run "each_alert_rule_reads_the_workspace_through_an_entry_of_its_own" {
  command = plan

  assert {
    condition     = toset(keys(module.alert_rule_reader.role_assignment_ids)) == toset([for n in ["001", "002", "003", "004", "005"] : "sqr_${n}_reads_workspace|r0|p0"])
    error_message = "Each alert rule reads the workspace through an entry of its own, labelled by the number its name ends in, so adding or removing a rule moves no other rule's assignment."
  }
}

run "before_a_soar_stack" {
  command = plan

  override_data {
    target = data.azapi_resource_action.estate
    values = {
      output = {
        totalRecords = 1
        data = [
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001", name = "log-ldo-uks-default-001", type = "microsoft.operationalinsights/workspaces" },
        ]
      }
    }
  }

  assert {
    condition     = [for r in local.pinned : r.name] == ["log-ldo-uks-default-001", "ag-ldo-uks-default-001", "ag-ldo-uks-default-002", "sqr-ldo-uks-default-001", "sqr-ldo-uks-default-002", "sqr-ldo-uks-default-003", "sqr-ldo-uks-default-004", "sqr-ldo-uks-default-005", "ala-ldo-uks-default-001", "ala-ldo-uks-default-002"]
    error_message = "With no SOAR stack, the platform's resources and this stack's own are pinned."
  }

  assert {
    condition     = length(local.intake_receivers) == 0 && output.intake_logic_app_id == null
    error_message = "With no intake Logic App, the first action group only emails, and its trigger URL is not read."
  }

  assert {
    condition     = length(local.role_bands) == 0
    error_message = "With no SOAR stack, the Logic Apps section has no rows of pins."
  }

  assert {
    condition     = length([for p in local.dashboard_parts : p if p.metadata.type == "Extension/HubsExtension/PartType/MonitorChartPart"]) == 3
    error_message = "With no Logic App to chart, the Logic App metric charts are left out rather than drawn empty."
  }

  assert {
    condition = alltrue(flatten([
      for i, a in local.dashboard_parts : [
        for j, b in local.dashboard_parts :
        i == j || a.position.x + a.position.colSpan <= b.position.x || b.position.x + b.position.colSpan <= a.position.x || a.position.y + a.position.rowSpan <= b.position.y || b.position.y + b.position.rowSpan <= a.position.y
      ]
    ]))
    error_message = "No two tiles overlap with the Logic App band left out."
  }
}

run "the_soar_resource_group_can_be_named" {
  command = plan

  variables {
    soar_resource_group_name = "rg-soar-elsewhere"
  }

  assert {
    condition     = strcontains(local.inventory_query, "resourceGroup in~ ('rg-ldo-uks-default-001', 'rg-soar-elsewhere')")
    error_message = "The SOAR resource group can be named, as in 01-platform."
  }
}

run "a_ticket_destination_is_asked_for_by_the_health_alerts_only" {
  command = plan

  variables {
    alert_ticket_destination = "operations"
  }

  assert {
    condition     = alltrue([for name in ["sqr-ldo-uks-default-001", "sqr-ldo-uks-default-002", "sqr-ldo-uks-default-003", "sqr-ldo-uks-default-004"] : local.alert_custom_properties[name] == { destination = "operations" }])
    error_message = "Every SOC health alert asks intake for the destination, as its custom property."
  }

  assert {
    condition     = local.alert_custom_properties["sqr-ldo-uks-default-005"] == null
    error_message = "A ticket could not be raised carries no destination: it only emails, and never reaches intake."
  }
}

run "the_default_responder_can_be_named" {
  command = plan

  variables {
    default_responder = "catchall"
  }

  assert {
    condition     = strcontains(output.queries.default_responder_products, "let DefaultResponder = \"catchall\";") && !strcontains(output.queries.default_responder_products, "let DefaultResponder = \"default\";")
    error_message = "The tile counts the tickets of the default responder the stack is told of, matching the SOAR stack's default_responder."
  }
}

run "a_default_responder_that_is_not_a_key_is_refused" {
  command = plan

  variables {
    default_responder = "Default; drop"
  }

  expect_failures = [var.default_responder]
}

run "a_destination_that_is_not_a_name_is_refused" {
  command = plan

  variables {
    alert_ticket_destination = "Operations Team"
  }

  expect_failures = [var.alert_ticket_destination]
}

run "a_role_with_more_than_seven_wraps_and_a_logic_app_with_no_role_has_its_own_row" {
  command = plan

  override_data {
    target = data.azapi_resource_action.estate
    values = {
      output = {
        totalRecords = 12
        data = [
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher", name = "logic-ldo-uks-default-dispatcher", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-alpha", name = "logic-ldo-uks-default-responder-alpha", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-bravo", name = "logic-ldo-uks-default-responder-bravo", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-charlie", name = "logic-ldo-uks-default-responder-charlie", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-delta", name = "logic-ldo-uks-default-responder-delta", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-echo", name = "logic-ldo-uks-default-responder-echo", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-foxtrot", name = "logic-ldo-uks-default-responder-foxtrot", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-golf", name = "logic-ldo-uks-default-responder-golf", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-hotel", name = "logic-ldo-uks-default-responder-hotel", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-india", name = "logic-ldo-uks-default-responder-india", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-reporting", name = "logic-ldo-uks-default-reporting", type = "microsoft.logic/workflows" },
          { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-001", name = "id-ldo-uks-default-001", type = "microsoft.managedidentity/userassignedidentities" },
        ]
      }
    }
  }

  assert {
    condition     = [for b in local.role_bands : length(b.parts)] == [2, 8, 2, 2, 2]
    error_message = "Dispatcher, then nine responders on two rows (the label and seven, then two), the Logic App with no role, then the identity."
  }

  assert {
    condition     = local.role_bands[2].parts[0].x == 4 && local.role_bands[2].parts[0].metadata.type == "Extension/HubsExtension/PartType/ResourcePart"
    error_message = "A role's second row has no label of its own: its tiles line up under the first row's."
  }

  assert {
    condition     = local.role_bands[3].parts[0].metadata.settings.content.title == "Other Logic Apps" && local.role_bands[3].parts[1].metadata.inputs[0].value == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-reporting"
    error_message = "A Logic App whose name names no role is pinned in a row of its own, not dropped."
  }

  assert {
    condition     = alltrue([for p in local.dashboard_parts : p.position.x >= 0 && p.position.x + p.position.colSpan <= 18])
    error_message = "Every tile sits inside the 18 columns when a role wraps."
  }

  assert {
    condition = alltrue(flatten([
      for i, a in local.dashboard_parts : [
        for j, b in local.dashboard_parts :
        i == j || a.position.x + a.position.colSpan <= b.position.x || b.position.x + b.position.colSpan <= a.position.x || a.position.y + a.position.rowSpan <= b.position.y || b.position.y + b.position.rowSpan <= a.position.y
      ]
    ]))
    error_message = "No two tiles overlap when a role wraps."
  }
}
