data "azurerm_client_config" "current" {}

data "azurerm_resource_group" "platform" {
  name = local.platform_rg_name
}

data "azurerm_log_analytics_workspace" "sentinel" {
  name                = local.workspace_name
  resource_group_name = data.azurerm_resource_group.platform.name
}

data "azurerm_monitor_data_collection_endpoint" "soc" {
  name                = local.dce_name
  resource_group_name = data.azurerm_resource_group.platform.name
}

data "azurerm_monitor_data_collection_rule" "soc" {
  name                = local.dcr_name
  resource_group_name = data.azurerm_resource_group.platform.name
}

# The ledger's storage account is read through Azure Resource Manager. Its own endpoints sit behind
# the network security perimeter, and nothing here needs to pass it.
data "azapi_resource" "ledger" {
  type      = "Microsoft.Storage/storageAccounts@${var.storage_arm_api_version}"
  name      = local.ledger_sa_name
  parent_id = data.azurerm_resource_group.platform.id

  response_export_values = ["properties.primaryEndpoints.table"]
}

# Microsoft Sentinel runs playbooks as its own service principal, "Azure Security Insights", which
# has the same application id in every tenant and a different object id in each.
data "azuread_service_principal" "sentinel" {
  count = var.sentinel_automation_principal_object_id == null ? 1 : 0

  client_id = "98785600-1bb7-4fb9-b9fa-19afe2c8a360"
}

locals {
  upstream = {
    platform_rg_id   = data.azurerm_resource_group.platform.id
    workspace_id     = data.azurerm_log_analytics_workspace.sentinel.id
    workspace_guid   = data.azurerm_log_analytics_workspace.sentinel.workspace_id
    dcr_id           = data.azurerm_monitor_data_collection_rule.soc.id
    ledger_id        = data.azapi_resource.ledger.id
    ledger_table_id  = "${data.azapi_resource.ledger.id}/tableServices/default/tables/${var.ledger_table_name}"
    ledger_table_url = "${trimsuffix(data.azapi_resource.ledger.output.properties.primaryEndpoints.table, "/")}/${var.ledger_table_name}"
    logs_ingestion_uri = format(
      "%s/dataCollectionRules/%s/streams/Custom-%s?api-version=%s",
      data.azurerm_monitor_data_collection_endpoint.soc.logs_ingestion_endpoint,
      data.azurerm_monitor_data_collection_rule.soc.immutable_id,
      var.incident_table_name,
      var.logs_ingestion_api_version,
    )
  }

  sentinel_principal_object_id = coalesce(
    var.sentinel_automation_principal_object_id,
    try(data.azuread_service_principal.sentinel[0].object_id, null),
  )
}
