# What 01-platform created, found by name. Nothing is read from that stack's state.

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

# The ledger's storage account is read through Azure Resource Manager, for its id and the address
# of its table endpoint. No key is read. The apps reach it through a private endpoint this stack
# creates (network.tf), so its firewall's rules are not read: they do not apply to that traffic.
data "azapi_resource" "ledger" {
  type      = "Microsoft.Storage/storageAccounts@${var.storage_arm_api_version}"
  name      = local.ledger_sa_name
  parent_id = data.azurerm_resource_group.platform.id

  response_export_values = [
    "properties.primaryEndpoints.table",
  ]
}

locals {
  # In the shape modules/soar takes as its platform input.
  upstream = {
    workspace_id     = data.azurerm_log_analytics_workspace.sentinel.id
    workspace_guid   = data.azurerm_log_analytics_workspace.sentinel.workspace_id
    dcr_id           = data.azurerm_monitor_data_collection_rule.soc.id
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
}
