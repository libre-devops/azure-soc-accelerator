data "azurerm_resource_group" "platform" {
  name = local.platform_rg_name
}

data "azurerm_log_analytics_workspace" "sentinel" {
  name                = local.workspace_name
  resource_group_name = data.azurerm_resource_group.platform.name
}

locals {
  upstream = {
    platform_rg_id = data.azurerm_resource_group.platform.id
    workspace_id   = data.azurerm_log_analytics_workspace.sentinel.id
    workspace_guid = data.azurerm_log_analytics_workspace.sentinel.workspace_id
  }
}
