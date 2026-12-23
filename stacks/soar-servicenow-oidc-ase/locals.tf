locals {
  env = terraform.workspace

  # What 01-platform created, found by name.
  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"
  dce_name         = "dce-${var.short}-${var.loc}-${local.env}-001"
  dcr_name         = "dcr-${var.short}-${var.loc}-${local.env}-001"
  ledger_sa_name   = "sa${var.short}${var.loc}${local.env}001"

  # What this stack creates. Every SOAR stack uses these names, so a second one cannot be applied
  # beside the first: an environment has one SOAR, and its incidents go to one place.
  soar_rg_name         = "rg-${var.short}-${var.loc}-${local.env}-002"
  workflow_name_prefix = "logic-${var.short}-${var.loc}-${local.env}"
  ticket_identity_name = "id-${var.short}-${var.loc}-${local.env}-001"

  # The network and the App Service Environment, in a resource group of their own: they outlive any
  # one app, and they are what costs money by the hour.
  network_rg_name = "rg-${var.short}-${var.loc}-${local.env}-003"
  vnet_name       = "vnet-${var.short}-${var.loc}-${local.env}-001"
  snet_ase        = "snet-ase-${local.vnet_name}"
  snet_pep        = "snet-pep-${local.vnet_name}"
  nsg_ase         = "nsg-ase-${var.short}-${var.loc}-${local.env}-001"
  nsg_pep         = "nsg-pep-${var.short}-${var.loc}-${local.env}-001"
  ase_name        = "ase-${var.short}-${var.loc}-${local.env}-001"
  plan_name       = "asp-${var.short}-${var.loc}-${local.env}-001"
  appi_name       = "appi-${var.short}-${var.loc}-${local.env}-001"
  ampls_name      = "ampls-${var.short}-${var.loc}-${local.env}-001"

  # A variable of the deploy workflow that is not set reaches Terraform as an empty string, so an
  # empty audience counts as none.
  app_call_audience = var.app_call_audience == "" ? null : var.app_call_audience

  # An External App Service Environment's domain: every app's host name is <app>.<this>.
  app_host_suffix = "${local.ase_name}.p.azurewebsites.net"

  # What every storage account this stack creates starts with: an app's host storage and the
  # account the workflows are uploaded to. The ledger's own account is 01-platform's.
  storage_account_name_prefix = "sa${var.short}${var.loc}${local.env}"

  storage_private_dns_zones = [
    "privatelink.blob.core.windows.net",
    "privatelink.queue.core.windows.net",
    "privatelink.table.core.windows.net",
  ]

  # The Azure Monitor zones, with the private link scope only. Without the scope they must not
  # exist: a zone that is there answers for every Azure Monitor resource, scope or no scope.
  monitor_private_dns_zones = var.monitor_private_link ? [
    "privatelink.agentsvc.azure-automation.net",
    "privatelink.monitor.azure.com",
    "privatelink.ods.opinsights.azure.com",
    "privatelink.oms.opinsights.azure.com",
  ] : []

  # Without the private link scope the data collection endpoint, the workspace and Application
  # Insights are reached on their public addresses, and this is the rule that lets the apps out to
  # them. With the scope the same traffic goes to a private endpoint, and the rule is not made.
  azure_monitor_outbound_rules = var.monitor_private_link ? {} : {
    "AllowAzureMonitorOutbound" = {
      priority                   = 250
      direction                  = "Outbound"
      access                     = "Allow"
      protocol                   = "Tcp"
      source_port_range          = "*"
      destination_port_range     = "443"
      source_address_prefix      = var.ase_subnet_prefix
      destination_address_prefix = "AzureMonitor"
    }
  }
}
