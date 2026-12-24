# Microsoft Sentinel content for the workspace 01-platform creates and onboards: Content Hub
# solutions, workbooks, data connectors, the subscription activity log, and one estate-owned analytics
# rule with the watchlist it reads. Nothing here needs a Microsoft Defender XDR licence; everything
# that needs a licence or a directory role is behind an enable_ variable that is off by default.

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

locals {
  # The default is the subscription that holds the workspace, read from the platform resource
  # group's id so the stack needs no subscription id of its own.
  activity_log_subscription_ids = length(var.activity_log_subscription_ids) > 0 ? var.activity_log_subscription_ids : [regex("^/subscriptions/[^/]+", local.upstream.platform_rg_id)]

  # Every connector the stack can create, each behind its own switch. One object shape for all of
  # them, so the map below is uniform; the lookback date is null on every kind that does not take it.
  data_connectors = {
    "entra-id" = {
      enabled       = var.enable_entra_id_connector
      kind          = "azure_active_directory"
      lookback_date = null
    }
    "microsoft-365" = {
      enabled       = var.enable_microsoft_365_connector
      kind          = "office_365"
      lookback_date = null
    }
    "defender-for-cloud" = {
      enabled       = var.enable_defender_for_cloud_connector
      kind          = "azure_security_center"
      lookback_date = null
    }
    "defender-xdr" = {
      enabled       = var.enable_defender_xdr_connector
      kind          = "microsoft_threat_protection"
      lookback_date = null
    }
    "insider-risk" = {
      enabled       = var.enable_insider_risk_connector
      kind          = "office_irm"
      lookback_date = null
    }
    "microsoft-threat-intelligence" = {
      enabled       = var.enable_threat_intelligence_connector
      kind          = "microsoft_threat_intelligence"
      lookback_date = var.threat_intelligence_lookback_date
    }
  }

  role_assignment_query = file("${path.module}/rules/unapproved-role-assignment.kql")
}

module "content_hub" {
  source  = "libre-devops/sentinel-content-hub-solution/azapi"
  version = "~> 1.0"

  # location is left to the module, which reads it from the workspace, so the installs always land
  # in the workspace's own region.
  workspace_id = local.upstream.workspace_id

  solutions = var.content_hub_solutions
}

module "sentinel_workbook" {
  source  = "libre-devops/sentinel-workbook/azurerm"
  version = "~> 5.2"

  resource_group_id = local.upstream.platform_rg_id
  location          = var.location
  tags              = module.tags.tags

  workspace_id = local.upstream.workspace_id

  baseline_enabled   = true
  baseline_overrides = var.workbook_baseline_overrides
  workbooks          = var.workbooks

  # The example incidents would start the SOAR stack's automation rule and open real tickets.
  create_example_incidents = false
}

module "sentinel_data_connector" {
  source  = "libre-devops/sentinel-data-connector/azurerm"
  version = "~> 5.0"

  workspace_id = local.upstream.workspace_id

  data_connectors = {
    for name, c in local.data_connectors : name => {
      kind                                         = c.kind
      microsoft_emerging_threat_feed_lookback_date = c.lookback_date
    } if c.enabled
  }
}

# The activity log reaches the workspace through a subscription diagnostic setting; there is no
# Sentinel connector resource for it. Subscriptions have no metrics, so only log categories are sent.
module "activity_log" {
  source  = "libre-devops/diagnostic-settings/azurerm"
  version = "~> 5.1"

  log_analytics_workspace_id = local.upstream.workspace_id

  diagnostic_settings = {
    for id in local.activity_log_subscription_ids : element(split("/", id), 2) => {
      target_resource_id = id
      name               = local.activity_log_diagnostic_setting_name
      enable_all_logs    = false
      enable_all_metrics = false
      enabled_logs       = [for category in var.activity_log_categories : { category = category }]
    } if var.enable_activity_log
  }
}

# Through azapi, so the apply waits out Sentinel answering "does not exist" for a watchlist it has
# just created, which can go on for a while after the workspace is recreated.
module "sentinel_watchlist" {
  source  = "libre-devops/sentinel-watchlist/azapi"
  version = "~> 5.0"

  workspace_id = local.upstream.workspace_id

  watchlists = {
    (local.approved_deployers_watchlist) = {
      item_search_key = "Caller"
      display_name    = "Approved deployers"
      description     = "Identities allowed to write role assignments: a person's sign-in name, or the object id of a service principal or managed identity, as the AzureActivity Caller column shows them."
      labels          = ["azure-soc-accelerator"]
      csv_content     = file("${path.module}/watchlists/approved-deployers.csv")
    }
  }
}

# Sentinel keeps the id of a deleted analytics rule for a while and refuses a new rule with the same
# id, so a destroy then apply against the same workspace would fail on a fixed id. The rule's id is
# derived from when this resource was created, which changes only when the stack is recreated.
resource "time_static" "role_assignment_rule" {}

module "sentinel_alert_rule" {
  source  = "libre-devops/sentinel-alert-rule/azurerm"
  version = "~> 5.0"

  workspace_id = local.upstream.workspace_id

  scheduled_alert_rules = merge(local.rehearsal_rules, {
    (local.role_assignment_rule) = {
      name         = uuidv5("url", "${local.upstream.workspace_id}/${local.role_assignment_rule}/${time_static.role_assignment_rule.rfc3339}")
      display_name = "Role assignment by a caller not on the approved deployers watchlist"
      description  = "A role assignment was written by a caller that is not on the approved deployers watchlist. Role assignments grant access, so one made outside the estate's deployment identities is worth a look. Add expected deployers to the watchlist rather than changing the rule."
      enabled      = var.enable_role_assignment_rule
      severity     = "Medium"
      query        = local.role_assignment_query

      query_frequency   = "PT1H"
      query_period      = "PT2H"
      trigger_operator  = "GreaterThan"
      trigger_threshold = 0

      # Account Manipulation: a new role assignment keeps or widens access.
      tactics    = ["Persistence", "PrivilegeEscalation"]
      techniques = ["T1098"]

      custom_details = {
        PrincipalId      = "PrincipalId"
        PrincipalType    = "PrincipalType"
        RoleDefinitionId = "RoleDefinitionId"
      }

      # Sentinel refuses a format with more than three parameters. The caller is in the name, and the
      # principal's type is a custom detail above.
      alert_details_override = [
        {
          display_name_format = "Role assigned by {{Caller}}, who is not an approved deployer"
          description_format  = "Role {{RoleDefinitionId}} was assigned to {{PrincipalId}} in resource group {{ResourceGroup}}."
        },
      ]

      # The caller is one account: its sign-in name's two halves when it has one, and its object id
      # always. Sentinel drops an entity whose columns are all empty and records the run as only
      # partly successful, which a second account kept just for object ids did on every alert.
      entity_mappings = [
        {
          entity_type = "Account"
          field_mappings = [
            { column_name = "CallerName", identifier = "Name" },
            { column_name = "CallerUpnSuffix", identifier = "UPNSuffix" },
            { column_name = "CallerObjectId", identifier = "AadUserId" },
          ]
        },
        {
          entity_type    = "IP"
          field_mappings = [{ column_name = "CallerIpAddress", identifier = "Address" }]
        },
        {
          entity_type    = "AzureResource"
          field_mappings = [{ column_name = "_ResourceId", identifier = "ResourceId" }]
        },
      ]

      # One alert per role assignment, and one incident per caller over six hours, so a burst of
      # assignments from one identity is one piece of work.
      event_grouping = { aggregation_method = "AlertPerResult" }

      incident = {
        create_incident_enabled = true
        grouping = {
          enabled                = true
          entity_matching_method = "Selected"
          by_entities            = ["Account"]
          lookback_duration      = "PT6H"
        }
      }
    }
  })

  # The rule reads the watchlist, and a rule made from a solution's template needs the solution
  # installed first. Ordering the rules after both also removes the rules first on destroy.
  depends_on = [
    module.content_hub,
    module.sentinel_watchlist,
  ]
}

check "role_assignment_rule_reads_this_stacks_watchlist" {
  assert {
    condition     = strcontains(local.role_assignment_query, "_GetWatchlist('${local.approved_deployers_watchlist}')")
    error_message = "rules/unapproved-role-assignment.kql must read the watchlist this stack creates, _GetWatchlist('${local.approved_deployers_watchlist}'). Change the alias in both places together."
  }
}
