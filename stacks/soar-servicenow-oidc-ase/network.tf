# The network the apps run in: one virtual network with a subnet for the App Service Environment
# and a subnet for private endpoints, a network security group on each, the DNS zones private
# endpoints need, the App Service Environment itself and the ledger's private endpoint. Blocks are
# ordered by dependency, top to bottom.

module "network_rg" {
  source  = "libre-devops/rg/azurerm"
  version = "~> 5.0"

  resource_groups = [{
    name     = local.network_rg_name
    location = var.location
    tags     = merge(module.tags.tags, { "hidden-title" = "SOAR network and App Service Environment" })
  }]
}

module "network" {
  source  = "libre-devops/network/azurerm"
  version = "~> 5.1"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  location          = var.location
  tags              = module.tags.tags

  vnet_name     = local.vnet_name
  address_space = [var.address_space]

  subnets = {
    # The App Service Environment's own subnet: delegated, with nothing else in it.
    (local.snet_ase) = {
      address_prefixes = [var.ase_subnet_prefix]
      delegations      = ["Microsoft.Web/hostingEnvironments"]
    }

    # Every private endpoint. Network policies are on, so the security group below applies to them.
    (local.snet_pep) = {
      address_prefixes                  = [var.private_endpoint_subnet_prefix]
      private_endpoint_network_policies = "Enabled"
    }
  }
}

# The App Service Environment's subnet.
#
# Inbound, apart from what the environment itself needs (its load balancer's health probe, and
# traffic between its own workers), HTTPS from outside the network is let in from two service tags
# only: AzureSentinel, which calls the dispatcher, and ActionGroup, which calls intake. Each app's
# own firewall then lets in its one caller, or nobody.
#
# Outbound, only what is named is allowed, and everything else is denied. A rule here applies to
# the whole subnet, not to a single app.
module "nsg_ase" {
  source  = "libre-devops/nsg/azurerm"
  version = "~> 5.2"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  location          = var.location
  tags              = module.tags.tags

  name                         = local.nsg_ase
  apply_default_outbound_rules = false

  security_rules = merge(
    {
      "AllowAppTrafficFromVirtualNetwork" = {
        priority                   = 100
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_ranges    = ["80", "443"]
        source_address_prefix      = "VirtualNetwork"
        destination_address_prefix = var.ase_subnet_prefix
      }
      "AllowLoadBalancerHealthProbe" = {
        priority                   = 110
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "80"
        source_address_prefix      = "AzureLoadBalancer"
        destination_address_prefix = var.ase_subnet_prefix
      }

      # Microsoft Sentinel runs the dispatcher from this tag. It covers every tenant's Sentinel, so
      # the trigger's signed URL remains the real access control.
      "AllowHttpsFromAzureSentinel" = {
        priority                   = 120
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = "AzureSentinel"
        destination_address_prefix = var.ase_subnet_prefix
      }

      # An Azure Monitor action group calls intake from this tag.
      "AllowHttpsFromActionGroup" = {
        priority                   = 125
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = "ActionGroup"
        destination_address_prefix = var.ase_subnet_prefix
      }

      # TCP 20000 to 30000 between the plan's instances, needed once there is more than one.
      "AllowWorkerTrafficWithinAseSubnet" = {
        priority                   = 130
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "20000-30000"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = var.ase_subnet_prefix
      }

      # Inside the environment's own subnet: instance to instance and its own infrastructure.
      "AllowWithinAseSubnetOutbound" = {
        priority                   = 200
        direction                  = "Outbound"
        access                     = "Allow"
        protocol                   = "*"
        source_port_range          = "*"
        destination_port_range     = "*"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = var.ase_subnet_prefix
      }

      # Every private endpoint: the ledger, each app's host storage, the package account and the
      # apps that are called.
      "AllowPrivateEndpointsOutbound" = {
        priority                   = 210
        direction                  = "Outbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = var.private_endpoint_subnet_prefix
      }

      # Managed identity tokens.
      "AllowEntraIdOutbound" = {
        priority                   = 220
        direction                  = "Outbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = "AzureActiveDirectory"
      }

      # The Microsoft Sentinel API, the callback URL of another app, and the request for Sentinel to
      # run the dispatcher.
      "AllowArmOutbound" = {
        priority                   = 230
        direction                  = "Outbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = "AzureResourceManager"
      }

      # The Microsoft Sentinel connector behind the dispatcher's trigger runs in Microsoft's shared
      # connector service.
      "AllowManagedConnectorsOutbound" = {
        priority                   = 240
        direction                  = "Outbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = var.connectors_service_tag
      }

      # The ticket system. The rule is for the subnet, so every app could reach these addresses,
      # though only the ticket Logic App holds an identity the ticket system accepts. A rule takes
      # one service tag or several address ranges, in different arguments.
      "AllowTicketSystemOutbound" = {
        priority                     = 260
        direction                    = "Outbound"
        access                       = "Allow"
        protocol                     = "Tcp"
        source_port_range            = "*"
        destination_port_range       = "443"
        source_address_prefix        = var.ase_subnet_prefix
        destination_address_prefix   = length(var.ticket_system_address_prefixes) == 1 ? var.ticket_system_address_prefixes[0] : null
        destination_address_prefixes = length(var.ticket_system_address_prefixes) > 1 ? var.ticket_system_address_prefixes : null
      }
    },
    # Incident rows through the data collection endpoint, the workspace queries of the sweep and
    # watch, and the apps' telemetry: a rule to Azure Monitor's public addresses, unless the
    # private link scope takes that traffic.
    local.azure_monitor_outbound_rules,
    length(var.intake_allowed_caller_ips) > 0 ? {
      # Intake's other callers, named by address. Intake's own access restriction names them too.
      "AllowHttpsFromIntakeCallers" = {
        priority                   = 126
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefixes    = var.intake_allowed_caller_ips
        destination_address_prefix = var.ase_subnet_prefix
      }
    } : {},
    var.deny_other_outbound ? {
      # Everything else.
      "DenyAllOutbound" = {
        priority                   = 4096
        direction                  = "Outbound"
        access                     = "Deny"
        protocol                   = "*"
        source_port_range          = "*"
        destination_port_range     = "*"
        source_address_prefix      = "*"
        destination_address_prefix = "*"
      }
    } : {},
  )

  subnet_associations = { (local.snet_ase) = module.network.subnet_ids[local.snet_ase] }
}

# The private endpoint subnet: HTTPS from the App Service Environment's subnet and nothing else.
module "nsg_pep" {
  source  = "libre-devops/nsg/azurerm"
  version = "~> 5.2"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  location          = var.location
  tags              = module.tags.tags

  name                         = local.nsg_pep
  apply_default_outbound_rules = false

  security_rules = merge(
    {
      "AllowHttpsFromAse" = {
        priority                   = 100
        direction                  = "Inbound"
        access                     = "Allow"
        protocol                   = "Tcp"
        source_port_range          = "*"
        destination_port_range     = "443"
        source_address_prefix      = var.ase_subnet_prefix
        destination_address_prefix = var.private_endpoint_subnet_prefix
      }
    },
    var.deny_other_outbound ? {
      "DenyAllOutbound" = {
        priority                   = 4096
        direction                  = "Outbound"
        access                     = "Deny"
        protocol                   = "*"
        source_port_range          = "*"
        destination_port_range     = "*"
        source_address_prefix      = "*"
        destination_address_prefix = "*"
      }
    } : {},
  )

  subnet_associations = { (local.snet_pep) = module.network.subnet_ids[local.snet_pep] }
}

# The zones private endpoints on storage register in, linked to the network. In a hub and spoke
# estate these live in the hub.
module "private_dns_zones" {
  source  = "libre-devops/private-dns-zone/azurerm"
  version = "~> 5.2"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  tags              = module.tags.tags

  private_dns_zones = { for zone in concat(local.storage_private_dns_zones, local.monitor_private_dns_zones) : zone => {} }

  default_vnet_links = {
    (local.vnet_name) = { virtual_network_id = module.network.vnet_id }
  }
}

# The App Service Environment. It is External: its apps answer on a public address, which Microsoft
# Sentinel needs to reach the dispatcher, and each app's own firewall decides who gets in. Apps may
# have private endpoints, which is how one app calls another. 5.0.1 or later, so the plan is
# created only after the environment has finished its own writes.
module "app_service_environment" {
  source  = "libre-devops/app-service-environment/azapi"
  version = "~> 5.0, >= 5.0.1"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  tags              = merge(module.tags.tags, { "hidden-title" = "App Service Environment the SOAR's Logic Apps run in" })

  app_service_environments = {
    (local.ase_name) = {
      subnet_id                              = module.network.subnet_ids[local.snet_ase]
      internal_load_balancing_mode           = "None"
      allow_new_private_endpoint_connections = true
      cluster_settings = {
        "DisableTls1.0" = "1"
      }
    }
  }

  # The environment's own traffic has to be allowed before it is built.
  depends_on = [module.nsg_ase]
}

# The ledger's private endpoint. The ledger stays 01-platform's, behind its own firewall, and the
# apps reach its table through this endpoint, which no firewall rule applies to.
module "ledger_private_endpoint" {
  source  = "libre-devops/private-endpoint/azurerm"
  version = "~> 5.1"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  location          = var.location
  tags              = module.tags.tags

  private_dns_zone_ids_by_name = module.private_dns_zones.private_dns_zone_ids

  private_endpoints = {
    "ledger-table" = {
      subnet_id           = module.network.subnet_ids[local.snet_pep]
      auto_dns_zone_group = true
      private_service_connection = {
        private_connection_resource_id = data.azapi_resource.ledger.id
        subresource_names              = ["table"]
      }
    }
  }
}

# The Azure Monitor private link scope, used only with monitor_private_link = true. Incident rows
# and telemetry go in only through its private endpoint, and queries stay open. The workspace and
# the data collection endpoint are 01-platform's: they are linked to the scope here, and their own
# public access is left as 01-platform set it.
#
# With monitor_private_link_scope_id the scope is one the estate already has. None is built: the
# same three resources are added to that scope, by its name in its own resource group, and its
# access modes are left as the estate set them. It may be in another subscription, which is why
# this module has a provider configuration of its own.
module "monitor_private_link_scope" {
  source  = "libre-devops/monitor-private-link-scope/azurerm"
  version = "~> 5.0"

  count = var.monitor_private_link ? 1 : 0

  providers = {
    azurerm = azurerm.monitor_private_link_scope
  }

  resource_group_id = local.joins_monitor_scope ? local.monitor_scope_resource_group_id : module.network_rg.ids[local.network_rg_name]
  tags              = module.tags.tags

  private_link_scopes = {
    for name in [local.ampls_name] : name => {
      ingestion_access_mode = "PrivateOnly"
      query_access_mode     = "Open"
    } if !local.joins_monitor_scope
  }

  scoped_services = {
    for name, id in local.monitor_scoped_resources : name => {
      scope              = local.joins_monitor_scope ? null : local.ampls_name
      scope_name         = local.joins_monitor_scope ? local.monitor_scope_name : null
      linked_resource_id = id
    }
  }
}

# This network's private endpoint to the scope, registered in the Azure Monitor zones. The zones
# are this network's own and are linked to no other, whichever scope the endpoint connects to.
module "monitor_private_endpoint" {
  source  = "libre-devops/private-endpoint/azurerm"
  version = "~> 5.1"

  resource_group_id = module.network_rg.ids[local.network_rg_name]
  location          = var.location
  tags              = module.tags.tags

  count = var.monitor_private_link ? 1 : 0

  private_dns_zone_ids_by_name = module.private_dns_zones.private_dns_zone_ids

  private_endpoints = {
    "azure-monitor" = {
      subnet_id           = module.network.subnet_ids[local.snet_pep]
      auto_dns_zone_group = true
      private_service_connection = {
        private_connection_resource_id = local.monitor_private_link_scope_id
        subresource_names              = ["azuremonitor"]
      }
    }
  }
}

# The public address of whatever runs Terraform: the one address let in to the account the
# workflows are uploaded to. Not looked up for a machine inside the network.
module "runner_ip" {
  source  = "libre-devops/get-ip-address/external"
  version = "~> 4.0"
  count   = var.allow_runner_ip ? 1 : 0
}
