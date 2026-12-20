# The platform every other stack builds on: the Microsoft Sentinel workspace and its custom table,
# the ingestion path the Logic Apps write that table through, and the ledger (one row per incident)
# inside a network security perimeter. Blocks are ordered by dependency, top to bottom.
#
# What is public and what is not:
#   - The Sentinel workspace and the data collection endpoint take data on their public endpoints,
#     Microsoft Entra ID only (no workspace keys, no shared keys). A workspace enabled for
#     Microsoft Sentinel cannot sit in a network security perimeter, and the endpoint stays with
#     its workspace because a perimeter blocks data leaving for a resource outside it.
#   - The ledger storage account is inside the perimeter in Enforced mode. Its public endpoint
#     answers only callers that authenticate with a managed identity from this subscription, which
#     is how Consumption Logic Apps, which have no virtual network, reach it.
#   - A second workspace inside the perimeter takes the perimeter's access logs and the ledger's
#     resource logs, so every call to the ledger, allowed or refused, is on record.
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

  resource_groups = [{ name = local.platform_rg_name, location = var.location, tags = module.tags.tags }]
}

# The public egress IP of whatever runs Terraform, looked up only when it is let through the
# perimeter for a test.
module "runner_ip" {
  source  = "libre-devops/get-ip-address/external"
  version = "~> 4.0"
  count   = var.allow_runner_ip ? 1 : 0
}

# Two workspaces. The first is the Microsoft Sentinel workspace, with the custom table the Logic
# Apps write to. The second sits inside the perimeter and takes diagnostic settings only, so its
# ingestion from the internet is off.
module "log_analytics" {
  source  = "libre-devops/log-analytics-workspace/azurerm"
  version = "~> 5.3"

  resource_group_id = module.rg.ids[local.platform_rg_name]
  location          = var.location
  tags              = module.tags.tags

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

    (local.nsp_law_name) = {
      retention_in_days              = var.perimeter_log_retention_days
      internet_ingestion_access_type = "Disabled"
      internet_query_access_type     = "Enabled"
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
      name               = "sentinel-health"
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
  tags              = module.tags.tags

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
# Shared key access is off (the module default) and the account's public network access is
# SecuredByPerimeter, so the perimeter below decides who reaches it. The account's own firewall
# denies everything and names no trusted services: in Learning mode a caller the perimeter does not
# admit falls back to this firewall, and must still be refused. The table is created through the
# management plane, so whatever runs Terraform needs no network path to the account.
module "ledger_storage" {
  source  = "libre-devops/storage-account/azurerm"
  version = "~> 5.4"

  resource_group_id = module.rg.ids[local.platform_rg_name]
  location          = var.location
  tags              = module.tags.tags

  storage_accounts = {
    (local.ledger_sa_name) = {
      secured_by_perimeter = true

      network_rules = {
        default_action = "Deny"
        bypass         = ["None"]
      }

      tables = {
        (var.ledger_table_name) = {}
      }
    }
  }
}

# Who the perimeter lets in from a public network. People and the Terraform runner are optional and
# off by default; managed identities from this subscription are how the Logic Apps reach the ledger.
locals {
  perimeter_people_rules = merge(
    var.allow_runner_ip ? {
      "allow-runner-inbound" = {
        direction        = "Inbound"
        address_prefixes = ["${module.runner_ip[0].public_ip_address}/32"]
      }
    } : {},
    length(var.perimeter_allowed_address_prefixes) > 0 ? {
      "allow-known-networks-inbound" = {
        direction        = "Inbound"
        address_prefixes = var.perimeter_allowed_address_prefixes
      }
    } : {},
  )
}

# The perimeter governs the public endpoints of the ledger account and of the workspace inside it.
# In Enforced mode it replaces each resource's own firewall and trusted-service exceptions.
#
# Two profiles, because the two members need different callers. The ledger admits managed
# identities from this subscription: a caller still needs a data role on the account, so the rule
# decides which network identities may knock, and role assignments decide who gets in. The
# workspace of access logs admits no workload at all, only the people and the runner named above.
# Traffic between the two members needs no rule: it authenticates with their managed identities.
module "nsp" {
  source  = "libre-devops/network-security-perimeter/azurerm"
  version = "~> 5.0"

  resource_group_id = module.rg.ids[local.platform_rg_name]
  location          = var.location
  tags              = module.tags.tags

  network_security_perimeters = {
    (local.nsp_name) = {
      profiles = {
        "ledger" = {
          access_rules = merge(local.perimeter_people_rules, {
            "allow-subscription-inbound" = {
              direction        = "Inbound"
              subscription_ids = ["/subscriptions/${data.azurerm_client_config.current.subscription_id}"]
            }
          })
          associations = {
            "ledger" = { resource_id = module.ledger_storage.ids[local.ledger_sa_name], access_mode = var.nsp_access_mode }
          }
        }

        "logs" = {
          access_rules = local.perimeter_people_rules
          associations = {
            "workspace" = { resource_id = module.log_analytics.workspace_ids[local.nsp_law_name], access_mode = var.nsp_access_mode }
          }
        }
      }
    }
  }
}

# Diagnostics, split by what a network security perimeter lets through. A member's resource logs
# need a destination in the same perimeter, so:
#   - the workspace inside the perimeter takes the perimeter's access logs (NSPAccessLogs, which
#     Microsoft samples every 30 minutes), the ledger's table logs and its own audit logs;
#   - the Sentinel workspace takes everything else: every metric (storage metrics are not
#     delivered to a workspace inside a perimeter) and every resource that is not a member.
# Sent the other way, these stop arriving once the perimeter is enforced.
#
# A storage account exposes Capacity and Transaction, not AllMetrics, and keeps its resource logs
# on each service, so the table service is named and its categories are listed.
locals {
  nsp_law_id       = module.log_analytics.workspace_ids[local.nsp_law_name]
  ledger_sa_id     = module.ledger_storage.ids[local.ledger_sa_name]
  ledger_table_svc = "${local.ledger_sa_id}/tableServices/default"

  storage_metrics        = [{ category = "Capacity" }, { category = "Transaction" }]
  storage_log_categories = [for c in ["StorageRead", "StorageWrite", "StorageDelete"] : { category = c }]
}

module "diagnostics" {
  source  = "libre-devops/diagnostic-settings/azurerm"
  version = "~> 5.1"

  # The default destination is the Sentinel workspace, outside the perimeter.
  log_analytics_workspace_id = module.log_analytics.workspace_ids[local.workspace_name]

  diagnostic_settings = {
    # Into the workspace inside the perimeter.
    "nsp" = {
      target_resource_id         = module.nsp.ids[local.nsp_name]
      log_analytics_workspace_id = local.nsp_law_id
      enable_all_metrics         = false
    }
    "ledger-table-logs" = {
      name                       = "diag-table-logs"
      target_resource_id         = local.ledger_table_svc
      log_analytics_workspace_id = local.nsp_law_id
      enable_all_logs            = false
      enabled_logs               = local.storage_log_categories
      enable_all_metrics         = false
    }
    "perimeter-workspace" = {
      target_resource_id         = local.nsp_law_id
      log_analytics_workspace_id = local.nsp_law_id
      enable_all_metrics         = false
    }

    # Into the Sentinel workspace.
    "ledger" = {
      target_resource_id = local.ledger_sa_id
      enable_all_logs    = false
      enable_all_metrics = false
      enabled_metrics    = local.storage_metrics
    }
    "ledger-table-metrics" = {
      name               = "diag-table"
      target_resource_id = local.ledger_table_svc
      enable_all_logs    = false
      enable_all_metrics = false
      enabled_metrics    = local.storage_metrics
    }
    "perimeter-workspace-metrics" = {
      name               = "diag-${local.nsp_law_name}-metrics"
      target_resource_id = local.nsp_law_id
      enable_all_logs    = false
    }
    "workspace" = {
      target_resource_id = module.log_analytics.workspace_ids[local.workspace_name]
    }
    "dcr" = {
      target_resource_id = module.data_collection.data_collection_rule_ids[local.dcr_name]
    }
  }
}
