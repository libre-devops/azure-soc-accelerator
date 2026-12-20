data "azurerm_resource_group" "platform" {
  name = local.platform_rg_name
}

data "azurerm_log_analytics_workspace" "sentinel" {
  name                = local.workspace_name
  resource_group_name = data.azurerm_resource_group.platform.name
}

# Every resource in the platform and SOAR resource groups, from Azure Resource Graph, for the
# dashboard's pins. A Resource Graph query rather than a list by resource group, because the SOAR
# resource group does not exist until a SOAR stack is applied: the query then returns the platform's
# resources alone, where a list call would fail.
data "azapi_resource_action" "estate" {
  type        = "Microsoft.ResourceGraph@${var.resource_graph_api_version}"
  resource_id = "/providers/Microsoft.ResourceGraph"
  action      = "resources"
  method      = "POST"

  body = {
    subscriptions = [local.subscription_id]
    query         = "resources | where resourceGroup in~ ('${local.platform_rg_name}', '${local.soar_rg_name}') | project id, name, type"
    options       = { "$top" = 1000, resultFormat = "objectArray" }
  }

  response_export_values = ["data", "totalRecords"]
}

locals {
  subscription_id = split("/", data.azurerm_resource_group.platform.id)[2]

  upstream = {
    platform_rg_id = data.azurerm_resource_group.platform.id
    workspace_id   = data.azurerm_log_analytics_workspace.sentinel.id
    workspace_guid = data.azurerm_log_analytics_workspace.sentinel.workspace_id

    # By the naming convention rather than a data source: 01-platform must exist for this stack
    # anyway, and the storage account data source would copy the ledger's access keys into state.
    dcr_id                  = "${data.azurerm_resource_group.platform.id}/providers/Microsoft.Insights/dataCollectionRules/${local.dcr_name}"
    ledger_account_id       = "${data.azurerm_resource_group.platform.id}/providers/Microsoft.Storage/storageAccounts/${local.ledger_sa_name}"
    ledger_table_service_id = "${data.azurerm_resource_group.platform.id}/providers/Microsoft.Storage/storageAccounts/${local.ledger_sa_name}/tableServices/default"

    estate = data.azapi_resource_action.estate.output.data
  }
}

# The region's display name, the form Azure Service Health names regions in.
data "azurerm_location" "this" {
  location = var.location
}

locals {
  # The SOAR's intake Logic App, found among the estate's resources by its name. Null until a SOAR
  # stack has made one, and then the first action group raises no tickets, only emails.
  intake = try(one([
    for r in local.upstream.estate : r
    if lower(r.type) == "microsoft.logic/workflows" && lower(r.name) == lower(local.intake_name)
  ]), null)
}

# The signed URL of intake's trigger, which the action group posts each alert to, as Azure Monitor
# requires of a Logic App receiver today. It is read as a sensitive value, so no plan or log shows
# it, but it is kept in state, and Azure gives it back to anyone who can read the action group: the
# README says who should hold Reader. The URL changes if intake is recreated, so apply this
# stack again after its SOAR stack, as `all` does. The action group's managed identity, an Azure
# Monitor preview, is what will later let intake take a Microsoft Entra ID token instead.
data "azapi_resource_action" "intake_callback" {
  count = local.intake == null ? 0 : 1

  type        = "Microsoft.Logic/workflows/triggers@${var.logic_app_api_version}"
  resource_id = "${local.intake.id}/triggers/${local.intake_trigger_name}"
  action      = "listCallbackUrl"
  method      = "POST"

  sensitive_response_export_values = ["value"]
}

check "estate_query_complete" {
  assert {
    condition     = data.azapi_resource_action.estate.output.totalRecords <= 1000
    error_message = "The platform and SOAR resource groups hold more than 1,000 resources, more than one Resource Graph page, so the dashboard pins only the first 1,000 (advisory)."
  }
}
