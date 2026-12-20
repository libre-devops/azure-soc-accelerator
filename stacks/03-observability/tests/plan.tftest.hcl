# Plans the stack with every provider mocked: no Azure sign-in and nothing created. It proves the
# dashboard pins every resource in the estate once, in order, leaves out what it should, lays its
# tiles out without overlap inside the 18 columns, and adds the Logic App metric charts only once a
# SOAR stack's Logic Apps exist. The Resource Graph answer stands in for the estate.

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
    condition     = length(local.pinned) == 18
    error_message = "Eighteen pins: the 17 resources Resource Graph found, less the dashboard and the workbook, less the action group and alert rule it found again, plus this stack's action group and four alert rules."
  }

  assert {
    condition = [for r in local.pinned : r.name] == [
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
      "logic-ldo-uks-default-dispatcher",
      "logic-ldo-uks-default-responder-default",
      "logic-ldo-uks-default-ticket-servicenow",
      "logic-ldo-uks-default-sync",
      "logic-ldo-uks-default-sweep",
      "id-ldo-uks-default-001",
      "azuresentinel",
      "servicenow",
    ]
    error_message = "The pins run along the data path, then the alerting, then the Logic Apps in the order an incident meets them, then the identity and the connections."
  }

  assert {
    condition     = length([for p in local.pin_parts : p if p.metadata.type == "Extension/HubsExtension/PartType/ResourcePart" && p.metadata.inputs[0].name == "id" && p.metadata.asset.idInputName == "id"]) == length(local.pinned)
    error_message = "Every pin is a resource tile bound to its resource id."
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

  assert {
    condition     = output.pinned_resource_ids == [for r in local.pinned : r.id]
    error_message = "The stack says which resources its dashboard pins."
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
