# The platform every other stack builds on: the Microsoft Sentinel workspace and its custom table,
# the ingestion path the Logic Apps write that table through, and the ledger (one row per incident).
# Blocks are ordered by dependency, top to bottom.
#
# What is public and what is not (the get-started tier: Consumption Logic Apps have no virtual
# network, so a public endpoint is how they reach anything):
#   - The Sentinel workspace and the data collection endpoint take data on their public endpoints,
#     Microsoft Entra ID only (no workspace keys, no shared keys).
#   - The ledger storage account's firewall refuses every caller except the SOAR Logic Apps that
#     read or write it, each named in a resource instance rule of its own and known by its own
#     managed identity. Keys are off, so each of them still needs a data role on the table.
#   - Every resource log and metric goes to the one Sentinel workspace.
data "azurerm_client_config" "current" {}

module "tags" {
  source  = "libre-devops/tags/azurerm"
  version = "~> 4.0"

  cost_centre     = var.cost_centre
  owner           = var.owner
  deployed_branch = var.deployed_branch
  deployed_repo   = var.deployed_repo
  additional_tags = { Application = "azure-soc-accelerator" }

  # LastUpdated changes on every plan; left on, every apply would update every resource's tags.
  include_timestamp_tags = false
}

module "rg" {
  source  = "libre-devops/rg/azurerm"
  version = "~> 5.0"

  resource_groups = [{ name = local.platform_rg_name, location = var.location, tags = merge(module.tags.tags, { "hidden-title" = "SOC platform" }) }]
}

# The public egress IP of whatever runs Terraform, looked up only when it is let through the
# ledger's firewall for a test.
module "runner_ip" {
  source  = "libre-devops/get-ip-address/external"
  version = "~> 4.0"
  count   = var.allow_runner_ip ? 1 : 0
}

# The Microsoft Sentinel workspace, with the custom table the Logic Apps write to. It is the only
# workspace: every log and metric in the estate goes to it.
module "log_analytics" {
  source  = "libre-devops/log-analytics-workspace/azurerm"
  version = "~> 5.3"

  resource_group_id = module.rg.ids[local.platform_rg_name]
  location          = var.location
  tags              = merge(module.tags.tags, { "hidden-title" = "Microsoft Sentinel workspace" })

  log_analytics_workspaces = {
    (local.workspace_name) = {
      retention_in_days = var.workspace_retention_days
      daily_quota_gb    = var.workspace_daily_quota_gb

      custom_tables = [
        {
          name        = local.incident_table
          description = "One row per step in an incident's journey from Microsoft Sentinel to a ticket, keyed by CorrelationId."

          # A workspace table spells the type dateTime; a data collection rule stream spells it
          # datetime. The column list is held once, in the stream's spelling.
          columns = [for c in local.incident_columns : {
            name        = c.name
            type        = c.type == "datetime" ? "dateTime" : c.type
            description = c.description
          }]
        }
      ]
    }
  }
}

# Microsoft Sentinel on the first workspace. Its onboarding_id carries the onboarding (and a short
# settle delay) to everything that needs Sentinel present.
module "sentinel" {
  source  = "libre-devops/sentinel/azurerm"
  version = "~> 5.0"

  workspace_id = module.log_analytics.workspace_ids[local.workspace_name]
}

# Health monitoring, so SentinelHealth records each automation rule run and each playbook it
# triggers: the record of whether Sentinel reached the Logic Apps at all, kept by Sentinel and not
# by the Logic Apps. It is a diagnostic setting whose target is the workspace's SentinelHealth
# settings resource, read here from the onboarding id so it waits for Sentinel.
module "sentinel_health" {
  source  = "libre-devops/diagnostic-settings/azurerm"
  version = "~> 5.1"

  log_analytics_workspace_id = module.log_analytics.workspace_ids[local.workspace_name]

  diagnostic_settings = {
    "sentinel-health" = {
      name               = "diag-sentinel-health"
      target_resource_id = "${regex("(?i)^(.*)/providers/Microsoft\\.SecurityInsights/onboardingStates/[^/]+$", module.sentinel.onboarding_id)[0]}/providers/Microsoft.SecurityInsights/settings/SentinelHealth"
      enable_all_metrics = false
    }
  }
}

# The ingestion path for the custom table: a data collection endpoint the Logic Apps post rows to
# and a data collection rule that maps the stream onto the table. A caller needs a Microsoft Entra
# token and the Monitoring Metrics Publisher role on the rule; there is no key. The table has to
# exist before the rule, hence the depends_on.
module "data_collection" {
  source  = "libre-devops/data-collection/azurerm"
  version = "~> 5.2"

  resource_group_id = module.rg.ids[local.platform_rg_name]
  location          = var.location

  # The module tags the endpoint and the rule alike, so they share one title.
  tags = merge(module.tags.tags, { "hidden-title" = "${local.incident_table} ingestion" })

  data_collection_endpoints = {
    (local.dce_name) = {
      description = "Logs ingestion for ${local.incident_table}."
    }
  }

  data_collection_rules = {
    (local.dcr_name) = {
      description              = "Maps the incident journey stream onto ${local.incident_table}."
      data_collection_endpoint = local.dce_name

      stream_declarations = {
        (local.incident_stream) = {
          columns = [for c in local.incident_columns : { name = c.name, type = c.type }]
        }
      }

      destinations = {
        log_analytics = [
          { name = "sentinel", workspace_resource_id = module.log_analytics.workspace_ids[local.workspace_name] }
        ]
      }

      data_flows = [
        {
          streams       = [local.incident_stream]
          destinations  = ["sentinel"]
          transform_kql = "source"
          output_stream = local.incident_stream
        }
      ]
    }
  }

  depends_on = [module.log_analytics]
}

# The ledger: one storage table, one row per incident, holding the correlation id, the claim and
# the ticket the incident became. Inserting the row is the claim (a second insert for the same
# incident is refused), so no decision ever depends on searching a ticket system.
#
# Shared key access is off (the module default), so every call is a Microsoft Entra one and needs a
# data role on the table. The account's firewall refuses every caller except the Logic Apps named
# below, which it knows by their own (system-assigned) managed identities through one resource
# instance rule each, and the people let through below. It names no trusted services. The table
# is created through the management plane, so whatever runs Terraform needs no network path to the
# account.
#
# The account keeps its public endpoint unless ledger_public_network_access_enabled is turned off.
# The firewall's rules are rules on that endpoint, and Consumption Logic Apps have no other way in,
# so it stays on for the get-started tier. With it off only a private endpoint reaches the ledger,
# which is how the enterprise tier's apps reach it, and the rules below let nobody in. They are
# written all the same, so turning the endpoint back on restores what was there.
module "ledger_storage" {
  source  = "libre-devops/storage-account/azurerm"
  version = "~> 5.4"

  resource_group_id = module.rg.ids[local.platform_rg_name]
  location          = var.location
  tags              = merge(module.tags.tags, { "hidden-title" = "Incident ledger" })

  storage_accounts = {
    (local.ledger_sa_name) = {
      public_network_access_enabled = var.ledger_public_network_access_enabled

      network_rules = {
        default_action = "Deny"
        bypass         = ["None"]
        ip_rules       = local.ledger_ip_rules

        private_link_access = [
          for id in local.ledger_logic_app_ids : {
            endpoint_resource_id = id
            endpoint_tenant_id   = data.azurerm_client_config.current.tenant_id
          }
        ]
      }

      tables = {
        (var.ledger_table_name) = {}
      }
    }
  }
}

# Who may reach the ledger.
#   - Each Logic App that reads or writes it, by its own managed identity: one resource instance rule
#     per Logic App, by its full resource id, never a wildcard over the resource group, so a Logic
#     App nobody named here is refused at the firewall whatever role it is given. The ids follow the
#     SOAR stacks' naming convention, so the rules are in place before the Logic Apps exist (storage
#     does not ask whether a rule's resource exists), and a SOAR stack refuses to plan while one of
#     its ledger Logic Apps is missing here. The SOAR stack grants each the data role it needs; a
#     Logic App with no role gets through the firewall and no further.
#   - People and the Terraform runner, by address, optional and off by default. A storage firewall
#     takes a single address without its /32. Neither can be set with the public endpoint off: an
#     address rule would let nobody in.
locals {
  ledger_logic_app_ids = [
    for name in var.ledger_logic_apps :
    "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${local.soar_rg_name}/providers/Microsoft.Logic/workflows/${local.workflow_name_prefix}-${name}"
  ]

  people_prefixes = concat(
    var.allow_runner_ip ? ["${module.runner_ip[0].public_ip_address}/32"] : [],
    var.ledger_allowed_address_prefixes,
  )
  ledger_ip_rules = [for p in local.people_prefixes : trimsuffix(p, "/32")]
}

# Diagnostics. Everything goes to the Sentinel workspace, the ledger's request logs included, so
# the ledger's traffic can be queried beside the incidents. Firewalls and private endpoints do not
# stop a diagnostic setting: Azure Monitor delivers it over its own channel.
#
# A storage account exposes Capacity and Transaction, not AllMetrics, and keeps its resource logs
# on each service, so the table service is named and its categories are listed.
locals {
  sentinel_law_id  = module.log_analytics.workspace_ids[local.workspace_name]
  ledger_sa_id     = module.ledger_storage.ids[local.ledger_sa_name]
  ledger_table_svc = "${local.ledger_sa_id}/tableServices/default"

  storage_metrics        = [{ category = "Capacity" }, { category = "Transaction" }]
  storage_log_categories = [for c in ["StorageRead", "StorageWrite", "StorageDelete"] : { category = c }]
}

module "diagnostics" {
  source  = "libre-devops/diagnostic-settings/azurerm"
  version = "~> 5.1"

  # The default destination is the Sentinel workspace.
  log_analytics_workspace_id = local.sentinel_law_id

  diagnostic_settings = {
    "ledger" = {
      target_resource_id = local.ledger_sa_id
      enable_all_logs    = false
      enable_all_metrics = false
      enabled_metrics    = local.storage_metrics
    }
    "ledger-table" = {
      name               = "diag-table"
      target_resource_id = local.ledger_table_svc
      enable_all_logs    = false
      enabled_logs       = local.storage_log_categories
      enable_all_metrics = false
      enabled_metrics    = local.storage_metrics
    }
    "workspace" = {
      target_resource_id = local.sentinel_law_id
    }
    "dcr" = {
      target_resource_id = module.data_collection.data_collection_rule_ids[local.dcr_name]
    }
  }
}
