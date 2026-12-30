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

# The ledger's storage account is read through Azure Resource Manager. Its own endpoints sit behind
# its firewall, and nothing here needs to pass it. Its firewall's rules are read too, and whether it
# has a public endpoint at all, so the plan stops before a Logic App the ledger would turn away is
# deployed. No key is read.
data "azapi_resource" "ledger" {
  type      = "Microsoft.Storage/storageAccounts@${var.storage_arm_api_version}"
  name      = local.ledger_sa_name
  parent_id = data.azurerm_resource_group.platform.id

  response_export_values = [
    "properties.primaryEndpoints.table",
    "properties.networkAcls.defaultAction",
    "properties.networkAcls.resourceAccessRules",
    "properties.publicNetworkAccess",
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

    # The Logic Apps the ledger's firewall lets in. A firewall that turns nobody away is not checked.
    ledger_firewall_resource_ids = (
      try(data.azapi_resource.ledger.output.properties.networkAcls.defaultAction, "Allow") == "Deny"
      ? [for r in try(data.azapi_resource.ledger.output.properties.networkAcls.resourceAccessRules, []) : r.resourceId]
      : null
    )

    # Whether the account has a public endpoint, which is the only way in for a Consumption Logic
    # App: the SOAR refuses to plan when this says Disabled. An account that does not say is not
    # checked.
    ledger_public_network_access = try(data.azapi_resource.ledger.output.properties.publicNetworkAccess, null)
    logs_ingestion_uri = format(
      "%s/dataCollectionRules/%s/streams/Custom-%s?api-version=%s",
      data.azurerm_monitor_data_collection_endpoint.soc.logs_ingestion_endpoint,
      data.azurerm_monitor_data_collection_rule.soc.immutable_id,
      var.incident_table_name,
      var.logs_ingestion_api_version,
    )
  }
}
