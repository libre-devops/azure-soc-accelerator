# Plans the stack with every provider mocked: no Azure sign-in and nothing created. It proves the
# dashboard pins every resource in the estate once, in order, the SOAR's in a section of their own
# with a row for each role, leaves out what it should, lays its tiles out without overlap inside the
# 18 columns, and adds the Logic App metric charts only once a SOAR stack's Logic Apps exist. The
# Resource Graph answer stands in for the estate.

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

# The estate as Resource Graph gives it once every stack is applied: types in lower case, as it
# writes them, and two of this stack's own resources with their ids in a different case.
override_data {
  target = data.azapi_resource_action.estate
  values = {
    output = {
      totalRecords = 17
      data = [
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sweep", name = "logic-ldo-uks-default-sweep", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-ticket-servicenow", name = "logic-ldo-uks-default-ticket-servicenow", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-dispatcher", name = "logic-ldo-uks-default-dispatcher", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-sync", name = "logic-ldo-uks-default-sync", type = "microsoft.logic/workflows" },
        { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-002/providers/Microsoft.Logic/workflows/logic-ldo-uks-default-responder-default", name = "logic-ldo-uks-default-responder-default", type = "microsoft.logic/workflows" },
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
    condition     = length(local.pinned) == 18 && length(local.pinned_in_order) == 18
    error_message = "Eighteen pins: the 17 resources Resource Graph found, less the dashboard and the workbook, less the action group and alert rule it found again, plus this stack's action group and four alert rules."
  }

  assert {
    condition = [for r in local.estate_pinned : r.name] == [
      "log-ldo-uks-default-001",
      "SecurityInsights(log-ldo-uks-default-001)",
      "dce-ldo-uks-default-001",
      "dcr-ldo-uks-default-001",
      "saldouksdefault001",
      "ag-ldo-uks-default-001",
      "sqr-ldo-uks-default-001",
      "sqr-ldo-uks-default-002",
      "sqr-ldo-uks-default-003",
      "sqr-ldo-uks-default-004",
    ]
    error_message = "The estate section pins the platform resource group along the data path, then the alerting."
  }

  assert {
    condition = [for g in local.soar_groups : [for r in g.pins : r.name]] == [
      ["logic-ldo-uks-default-dispatcher"],
      ["logic-ldo-uks-default-responder-default"],
      ["logic-ldo-uks-default-ticket-servicenow"],
      ["logic-ldo-uks-default-sync"],
      ["logic-ldo-uks-default-sweep"],
      [],
      ["id-ldo-uks-default-001", "azuresentinel", "servicenow"],
    ]
    error_message = "The Logic Apps section pins the SOAR resource group by role, in the order an incident meets them, then the identity and the connections."
  }

  assert {
    condition     = [for b in local.role_bands : b.parts[0].metadata.settings.content.title if b.parts[0].x == 0] == ["Dispatcher", "Responders", "Ticket systems", "Sync", "Sweep", "Connections and identities"]
    error_message = "Each role's row is led by its label, and a role with nothing in it has no row."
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
    condition     = [for m in local.metric_metadata.logic_app_runs_failed.inputs[0].value.chart.metrics : m.metricVisualization.displayName] == ["dispatcher", "responder-default", "ticket-servicenow", "sync", "sweep"]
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
    condition     = [for r in local.pinned : r.name] == ["log-ldo-uks-default-001", "ag-ldo-uks-default-001", "sqr-ldo-uks-default-001", "sqr-ldo-uks-default-002", "sqr-ldo-uks-default-003", "sqr-ldo-uks-default-004"]
    error_message = "With no SOAR stack, the platform's resources and this stack's own are pinned."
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
